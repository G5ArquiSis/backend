"""
El relay interpreta start-execution y usa SagaGateway; no hay StartExecution aquí.
"""

from sqlalchemy import select

from app.models import OutboxMessage
from app.saga.repository import reserve, stable_key


async def enqueue_start(session, *, idpk, bid_idpk, cycle_id, role, settings):
    if not settings.saga_enabled:
        return None
    payload = await reserve(
        session, {"idpk": idpk, "bidIdpk": bid_idpk,
                  "cycleId": cycle_id, "role": role}, settings
    )
    key = f"saga:start:{idpk}"
    exists = (
        await session.execute(select(OutboxMessage.id).where(OutboxMessage.dedupe_key == key))
    ).scalar_one_or_none()
    if exists is None:
        session.add(
            OutboxMessage(
                dedupe_key=key,
                payload={
                    "type": "start-execution",
                    "idpk": idpk,
                    "msgId": stable_key(idpk, "start-msg"),
                    "cycleId": cycle_id,
                    "data": {"machine": role, "name": idpk, "input": payload},
                },
                exchange="saga",
                routing_key=role,
            )
        )
    return payload
