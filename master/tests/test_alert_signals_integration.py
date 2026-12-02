"""Las señales de las alertas salen del código real: WalletClient y la conciliación del cierre.

Los tests de la conciliación usan Postgres y se saltan sin base (fixture `database`).
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy import text

from app import metrics
from app.config import get_settings
from app.models import CycleLedger, WalletBalance
from app.wallet.client import WalletClient

pytestmark = pytest.mark.integration


@pytest.fixture
def recorded(monkeypatch) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    monkeypatch.setattr(metrics, "sink", lambda kind, attributes: events.append((kind, attributes)))
    return events


async def test_wallet_client_tags_each_write_with_its_idpk(recorded, monkeypatch) -> None:
    monkeypatch.setattr("app.wallet.client.asyncio.sleep", AsyncMock())

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/balance"):
            return httpx.Response(200, json={"assets": {}, "asOf": "2026-12-01T00:00:00Z"})
        return httpx.Response(202, json={"swapId": "s-1", "status": "accepted"})

    async with WalletClient(
        "https://wallet.example/v1", "signals-test", transport=httpx.MockTransport(handler)
    ) as client:
        with metrics.wallet_call_context(cycle_id="cycle-7"):
            await client.accept_swap("s-1", "bid-1")
        await client.get_balance()

    accept, balance = (attributes for kind, attributes in recorded if kind == "WalletCall")
    assert accept["idpk"] == "bid-1" and accept["swapId"] == "s-1"
    assert accept["cycleId"] == "cycle-7" and accept["endpoint"] == "/swaps/{swapId}/accept"
    assert "idpk" not in balance and "cycleId" not in balance


# --- Conciliación del cierre ----------------------------------------------------------------


@pytest.fixture
async def signals_db(session):
    await session.execute(
        text(
            "TRUNCATE wallet_balance, wallet_statements, wallet_reconciliations, "
            "wallet_sync_state, cycle_ledger, ledger_events RESTART IDENTITY"
        )
    )
    await session.commit()
    return session


def fake_wallet(monkeypatch, *, kwh_available=45, failure: Exception | None = None):
    """WalletClient de mentira con los saldos de GET /balance; run_due_work no se ejecuta."""
    balance = {
        "assets": {
            "CR": {"available": 1000, "held": 0},
            "KWH": {"available": kwh_available, "held": 0},
        },
        "asOf": datetime.now(UTC).isoformat(),
    }
    wallet = SimpleNamespace(
        get_balance=AsyncMock(side_effect=failure) if failure else AsyncMock(return_value=balance),
        get_statement=AsyncMock(return_value={"entries": [], "nextCursor": None}),
    )

    class FakeClient:
        async def __aenter__(self):
            return wallet

        async def __aexit__(self, *_):
            return None

    monkeypatch.setattr("app.wallet.scheduler.WalletClient", lambda *_: FakeClient())
    monkeypatch.setattr("app.cycle_repository.run_due_work", AsyncMock())
    return wallet


async def seed_closed_cycle(db) -> None:
    """Un ciclo cuyo reporte ya venció, y un ledger local con 50 kWh disponibles."""
    now = datetime.now(UTC)
    db.add(
        CycleLedger(
            cycle_id="cycle-close",
            opened=True,
            energy_balance=Decimal(0),
            budget_delta=Decimal(0),
            report_due_at=now - timedelta(minutes=1),
            created_at=now - timedelta(minutes=20),
        )
    )
    db.add(WalletBalance(asset="CR", available=Decimal(1000), held=Decimal(0)))
    db.add(WalletBalance(asset="KWH", available=Decimal(50), held=Decimal(0)))
    await db.commit()


def wallet_settings():
    return get_settings().model_copy(
        update={
            "wallet_enabled": True,
            "wallet_base_url": "https://fake.invalid/v1",
            "wallet_api_key": "local-test",
        }
    )


def reconciliations(recorded) -> list[dict]:
    return [attributes for kind, attributes in recorded if kind == "LedgerReconciliation"]


async def test_closing_reconciliation_flags_the_deviation(
    signals_db, recorded, monkeypatch, caplog
) -> None:
    from app.wallet.scheduler import reconcile_due

    await seed_closed_cycle(signals_db)
    fake_wallet(monkeypatch, kwh_available=45)

    await reconcile_due(wallet_settings())

    (attributes,) = reconciliations(recorded)
    assert attributes["cycleId"] == "cycle-close"
    assert attributes["atClose"] is True and attributes["outcome"] == "ok"
    assert attributes["deviated"] is True
    assert attributes["kwhAvailableDelta"] == -5.0 and attributes["crDeltaAbs"] == 0.0
    assert "Ledger desviado al cierre: cycleId=cycle-close" in caplog.text


async def test_periodic_reconciliation_is_not_the_closing_one(
    signals_db, recorded, monkeypatch
) -> None:
    from app.wallet.scheduler import reconcile_due

    await seed_closed_cycle(signals_db)
    fake_wallet(monkeypatch, kwh_available=50)
    await reconcile_due(wallet_settings())
    # La siguiente conciliación periódica: ya pasó el intervalo y el cierre ya se concilió.
    await signals_db.execute(
        text("UPDATE wallet_sync_state SET attempted_at = now() - interval '1 hour'")
    )
    await signals_db.commit()
    await reconcile_due(wallet_settings())

    closing, periodic = reconciliations(recorded)
    assert closing["atClose"] is True and closing["deviated"] is False
    assert periodic["atClose"] is False and periodic["deviated"] is False


async def test_failed_closing_reconciliation_is_reported(signals_db, recorded, monkeypatch) -> None:
    from app.wallet.scheduler import reconcile_due

    await seed_closed_cycle(signals_db)
    fake_wallet(monkeypatch, failure=RuntimeError("wallet caída"))

    await reconcile_due(wallet_settings())

    (attributes,) = reconciliations(recorded)
    assert attributes == {
        "cycleId": "cycle-close",
        "atClose": True,
        "outcome": "error",
        "error": "RuntimeError",
    }
