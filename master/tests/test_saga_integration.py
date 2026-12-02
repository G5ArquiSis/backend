"""ROL2 contra PostgreSQL desechable, nunca contra producción."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text

from app.saga.models import SagaRun, SagaTransition
from app.saga.repository import (
    Conflict,
    observation,
    rate_permit,
    result,
    signals,
    stable_key,
    transition,
)

pytestmark = pytest.mark.integration


@pytest.fixture
async def saga_db(session):
    await session.execute(
        text("TRUNCATE saga_runs, saga_transitions, saga_wallet_permits RESTART IDENTITY")
    )
    await session.commit()
    return session


async def test_transition_deduplicates_and_rejects_mismatch(saga_db):
    data = {
        "idpk": str(uuid4()),
        "cycleId": "c",
        "role": "seller",
        "state": "Inicio",
        "terminal": False,
        "eventId": "logical-event",
    }
    await transition(saga_db, data)
    await transition(saga_db, data)
    await saga_db.commit()
    assert (await saga_db.execute(select(func.count()).select_from(SagaTransition))).scalar() == 1
    with pytest.raises(Conflict):
        await transition(saga_db, {**data, "state": "Otro"})


async def test_result_cannot_claim_settled_without_ledger_event(saga_db):
    key = str(uuid4())
    saga_db.add(
        SagaRun(
            idpk=key,
            cycle_id="c",
            role="buyer",
            bid_idpk=key,
            closes_at=datetime.now(UTC) + timedelta(minutes=1),
            input={},
        )
    )
    await saga_db.commit()
    with pytest.raises(Conflict, match="swap-settled"):
        await result(saga_db, {"idpk": key, "status": "settled", "swapId": "missing"})


async def test_permits_shared_and_bounded(saga_db):
    now = datetime.now(UTC)
    for _ in range(60):
        assert (await rate_permit(saga_db, "write", now))["granted"]
        await saga_db.flush()
    denied = await rate_permit(saga_db, "write", now)
    assert not denied["granted"] and denied["retryAfterSeconds"] >= 60
    assert (await rate_permit(saga_db, "write", now + timedelta(seconds=61)))["granted"]


async def test_signal_counts_and_terminal_observation_monotonic(saga_db):
    now = datetime.now(UTC)
    key = str(uuid4())
    saga_db.add(
        SagaRun(
            idpk=key,
            cycle_id="c",
            role="seller",
            bid_idpk=key,
            closes_at=now - timedelta(seconds=65),
            reserved=10,
            input={},
        )
    )
    await saga_db.commit()
    await observation(saga_db, {"idpk": key, "observation": {"status": "cancelled", "swapId": "s"}})
    await observation(saga_db, {"idpk": key, "observation": {"status": "proposed", "swapId": "s"}})
    row = await saga_db.get(SagaRun, key)
    assert row.input["walletObservation"]["status"] == "cancelled"
    data = await signals(saga_db, now)
    assert data["cycles"]["c"]["openAfterClose60"] == 1
    assert data["cycles"]["c"]["reservationsAtClose"] == 10


def test_operation_keys_are_stable_and_distinct():
    key = str(uuid4())
    assert stable_key(key, "propose") == stable_key(key, "propose")
    assert stable_key(key, "propose") != stable_key(key, "cancel")


async def test_compensation_repeated_never_restores_twice(saga_db):
    from app.config import get_settings
    from app.market.models import SellerBid, SellerOffer
    from app.saga.repository import compensate

    key = str(uuid4())
    now = datetime.now(UTC)
    cycle = "saga-comp-" + key[:8]
    saga_db.add(
        SellerOffer(
            cycle_id=cycle,
            offer_id=cycle,
            quantity=100,
            remaining=60,
            price_per_energy=10,
            last_offer_at=now + timedelta(minutes=5),
            status="active",
        )
    )
    saga_db.add(
        SellerBid(
            idpk=key,
            msg_id="msg",
            cycle_id=cycle,
            offer_id=cycle,
            buyer_city="HGW",
            quantity=40,
            status="reserved",
            payload={},
        )
    )
    saga_db.add(
        SagaRun(
            idpk=key,
            cycle_id=cycle,
            role="seller",
            bid_idpk=key,
            closes_at=now + timedelta(minutes=1),
            reserved=40,
            input={},
            swap_id="comp-swap",
        )
    )
    await saga_db.commit()
    await observation(
        saga_db, {"idpk": key, "observation": {"swapId": "comp-swap", "status": "expired"}}
    )
    settings = get_settings().model_copy(update={"market_enabled": True})
    first = await compensate(saga_db, {"idpk": key, "swapId": "comp-swap"}, settings)
    second = await compensate(saga_db, {"idpk": key, "swapId": "comp-swap"}, settings)
    assert first["released"] and not second["released"]
    offer = (
        await saga_db.execute(select(SellerOffer).where(SellerOffer.cycle_id == cycle))
    ).scalar_one()
    assert offer.remaining == 100
    from app.models import OutboxMessage

    updates = (
        (
            await saga_db.execute(
                select(OutboxMessage).where(OutboxMessage.payload["cycleId"].astext == cycle)
            )
        )
        .scalars()
        .all()
    )
    assert len(updates) == 1 and updates[0].payload["type"] == "offer-updated"


async def test_compensation_refuses_unknown_wallet_outcome(saga_db):
    from app.config import get_settings
    from app.saga.repository import compensate

    key = str(uuid4())
    saga_db.add(
        SagaRun(
            idpk=key,
            cycle_id="c",
            role="seller",
            bid_idpk=key,
            closes_at=datetime.now(UTC),
            reserved=10,
            input={"operationKeys": {"propose": stable_key(key, "propose")}},
        )
    )
    await saga_db.commit()
    with pytest.raises(Conflict, match="incierta"):
        await compensate(saga_db, {"idpk": key, "status": "rejected"}, get_settings())


async def test_reservation_and_start_are_atomic_and_idempotent(saga_db):
    from app.config import get_settings
    from app.market.models import SellerBid, SellerOffer
    from app.models import LedgerEvent, OutboxMessage
    from app.saga.integration import enqueue_start

    key = str(uuid4())
    cycle = "start-" + key[:8]
    now = datetime.now(UTC)
    saga_db.add(
        SellerOffer(
            cycle_id=cycle,
            offer_id=cycle,
            quantity=100,
            remaining=60,
            price_per_energy=10,
            status="active",
        )
    )
    saga_db.add(
        SellerBid(
            idpk=key,
            msg_id=str(uuid4()),
            cycle_id=cycle,
            offer_id=cycle,
            buyer_city="HGW",
            quantity=40,
            status="reserved",
            price_per_energy=10,
            payload={},
        )
    )
    saga_db.add(
        LedgerEvent(
            idpk="status-" + key,
            cycle_id=cycle,
            kind="status-statement",
            payload={"data": {"market": {"closesAt": (now + timedelta(minutes=5)).isoformat()}}},
        )
    )
    await saga_db.commit()
    settings = get_settings().model_copy(update={"saga_enabled": True})
    one = await enqueue_start(
        saga_db, idpk=key, bid_idpk=key, cycle_id=cycle, role="seller", settings=settings
    )
    await saga_db.flush()
    two = await enqueue_start(
        saga_db, idpk=key, bid_idpk=key, cycle_id=cycle, role="seller", settings=settings
    )
    assert one == two
    offer = (
        await saga_db.execute(select(SellerOffer).where(SellerOffer.cycle_id == cycle))
    ).scalar_one()
    assert offer.remaining == 60  # reserva ya hecha por AD4, no descontar de nuevo
    await saga_db.rollback()
    assert await saga_db.get(SagaRun, key) is None
    assert (
        await saga_db.execute(
            select(OutboxMessage).where(OutboxMessage.dedupe_key == f"saga:start:{key}")
        )
    ).scalar_one_or_none() is None


async def test_http_contract_flag_and_validation(app, client):
    from app.config import get_settings

    settings = get_settings().model_copy(update={"saga_internal_token": "t", "saga_enabled": False})
    app.dependency_overrides[get_settings] = lambda: settings
    auth = {"Authorization": "Bearer t"}
    try:
        key = str(uuid4())
        response = await client.post(
            "/internal/saga/reserve",
            json={"idpk": key, "cycleId": "c", "role": "seller", "bidIdpk": key},
            headers=auth,
        )
        assert response.status_code == 409 and "false" in response.json()["detail"]
        invalid = await client.post(
            "/internal/saga/transition",
            json={"idpk": "not-uuid", "cycleId": "c", "role": "seller"},
            headers=auth,
        )
    finally:
        app.dependency_overrides.pop(get_settings, None)
    assert invalid.status_code == 422


async def test_lost_settlement_event_can_finish_from_official_observation(saga_db):
    key = str(uuid4())
    saga_db.add(
        SagaRun(
            idpk=key,
            cycle_id="lost-event",
            role="buyer",
            bid_idpk=key,
            closes_at=datetime.now(UTC) + timedelta(minutes=1),
            input={},
        )
    )
    from app.market.models import MarketBid

    saga_db.add(
        MarketBid(
            idpk=key,
            cycle_id="lost-event",
            offer_id="lost-offer",
            seller="HGW",
            quantity=10,
            price_per_energy=10,
            transport_per_energy=0,
            state="proposed",
        )
    )
    await saga_db.commit()
    await observation(
        saga_db, {"idpk": key, "observation": {"status": "settled", "swapId": "s-lost"}}
    )
    answer = await result(saga_db, {"idpk": key, "status": "settled", "swapId": "s-lost"})
    assert answer["demandCovered"] is True
