"""Tokens y entregas durables. No modifica saldos AD5."""

import logging
from datetime import UTC, datetime, timedelta
from hashlib import sha256

from sqlalchemy import DateTime, Integer, String, Text, select, text
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.orm import Mapped, mapped_column

from app.models import Base, WalletEvent
from app.saga.gateway import TokenClosed, get_gateway
from app.saga.models import SagaRun
from app.saga.repository import Conflict, transition

logger = logging.getLogger(__name__)


class SagaCallback(Base):
    __tablename__ = "saga_callbacks"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    execution_id: Mapped[str] = mapped_column(String(64), index=True)
    operation_key: Mapped[str | None] = mapped_column(String(64), index=True)
    swap_id: Mapped[str | None] = mapped_column(String(128), index=True)
    token: Mapped[str] = mapped_column(Text)  # acceso exclusivamente interno
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16), default="waiting")
    output: Mapped[dict | None] = mapped_column(JSONB)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(String(128))


def relevant(row, event):
    data = event.payload.get("data", {})
    if row.operation_key:
        return data.get("idpk") == row.operation_key and event.event_type in (
            "swap-proposed",
            "swap-rejected",
            "swap-settled",
        )
    return data.get("swapId") == row.swap_id and event.event_type in (
        "swap-settled",
        "swap-expired",
        "swap-cancelled",
        "swap-rejected",
    )


async def match_pending(session):
    # Un mismo lock coordina registro y match con dos masters.
    await session.execute(text("SELECT pg_advisory_xact_lock(21730083)"))
    rows = (
        (
            await session.execute(
                select(SagaCallback).where(SagaCallback.status == "waiting").with_for_update()
            )
        )
        .scalars()
        .all()
    )
    for row in rows:
        query = select(WalletEvent)
        if row.operation_key:
            query = query.where(WalletEvent.operation_idpk == row.operation_key)
        else:
            query = query.where(WalletEvent.swap_id == row.swap_id)
        events = (await session.execute(query.order_by(WalletEvent.id))).scalars().all()
        event = next((e for e in events if relevant(row, e)), None)
        if event:
            # Salida compatible con el input+result de ROL2, sin exponer el token.
            run = await session.get(SagaRun, row.execution_id)
            status = event.event_type.removeprefix("swap-")
            row.output = {
                **(run.input if run else {}),
                "swapId": event.swap_id,
                "result": {
                    "status": status,
                    "swapId": event.swap_id,
                    "lastEvent": event.payload,
                    "demandCovered": status == "settled",
                },
            }
            if status == "proposed":
                row.output.update(
                    swapToken=event.payload["data"].get("token"),
                    expiresAt=event.payload["data"].get("expiresAt"),
                )
            row.status = "pending"


async def register_token(session, data):
    from app.saga.tasks import instant

    if not data.get("operationKey") and not data.get("swapId"):
        raise Conflict("Se requiere operationKey o swapId")
    run = await session.get(SagaRun, data["executionId"])
    if run is None:
        raise Conflict("ejecución inexistente")
    if data.get("operationKey") and data["operationKey"] not in run.input["operationKeys"].values():
        raise Conflict("operationKey no pertenece a ejecución")
    key = sha256(data["taskToken"].encode()).hexdigest()
    await session.execute(
        insert(SagaCallback)
        .values(
            id=key,
            execution_id=run.idpk,
            operation_key=data.get("operationKey"),
            swap_id=data.get("swapId"),
            token=data["taskToken"],
            expires_at=instant(data["expiresAt"]),
            status="waiting",
        )
        .on_conflict_do_nothing()
    )
    existing = await session.get(SagaCallback, key)
    if (
        existing.execution_id != run.idpk
        or existing.operation_key != data.get("operationKey")
        or existing.swap_id != data.get("swapId")
    ):
        raise Conflict("token reutilizado con otra operación")
    await match_pending(session)
    return {"status": "stored", "callbackId": key}


async def dispatch_callbacks(settings, *, gateway=None, session_factory=None, now=None):
    from app.database import _session_factory

    factory = session_factory or _session_factory
    now = now or datetime.now(UTC)
    # No abre una conexión AWS si no hay pendientes o el flag está apagado.
    if not settings.saga_enabled:
        return
    async with factory() as session:
        await match_pending(session)
        rows = (
            (
                await session.execute(
                    select(SagaCallback)
                    .where(
                        SagaCallback.status.in_(("pending", "waiting")),
                        (SagaCallback.claimed_at.is_(None))
                        | (SagaCallback.claimed_at < now - timedelta(seconds=20)),
                        (SagaCallback.next_attempt_at.is_(None))
                        | (SagaCallback.next_attempt_at <= now),
                    )
                    .with_for_update(skip_locked=True)
                    .limit(20)
                )
            )
            .scalars()
            .all()
        )
        ready = []
        for row in rows:
            if row.status == "waiting" and row.expires_at > now:
                continue
            row.claimed_at = now
            ready.append((row.id, row.token, row.output, row.expires_at <= now))
        await session.commit()
    for key, token, output, expired in ready:
        status = "delivered"
        error = None
        try:
            port = gateway or get_gateway()
            if expired and output is None:
                await port.fail(token, "SagaTimeout")
                status = "timed_out"
            else:
                await port.resume(token, output)
        except TokenClosed:
            status = "closed"
        except Exception as exc:
            status = "pending" if output else "waiting"
            error = type(exc).__name__  # nunca token ni texto de proveedor
        async with factory() as session:
            row = await session.get(SagaCallback, key, with_for_update=True)
            if row.claimed_at != now:
                await session.rollback()
                continue  # otra réplica renovó la lease; no pisar su resultado
            row.attempts += 1
            if error and row.attempts >= 8:
                status = "failed"
            row.status = status
            row.error = error
            row.next_attempt_at = now + timedelta(seconds=min(2 ** min(row.attempts, 5), 30))
            row.claimed_at = None
            run = await session.get(SagaRun, row.execution_id)
            if status in ("delivered", "timed_out", "closed") and run:
                await transition(
                    session,
                    {
                        "idpk": run.idpk,
                        "cycleId": run.cycle_id,
                        "role": run.role,
                        "state": "Timeout"
                        if status == "timed_out"
                        else ("CallbackClosed" if status == "closed" else "Callback"),
                        "terminal": False,
                        "swapId": row.swap_id,
                        "eventId": f"callback:{key}",
                    },
                )
            logger.info(
                "saga-callback cycleId=%s swapId=%s idpk=%s status=%s",
                run.cycle_id if run else None,
                row.swap_id,
                row.execution_id,
                status,
            )
            await session.commit()
