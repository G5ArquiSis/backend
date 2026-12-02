"""Inicio idempotente desde la fila outbox, nunca desde el handler de bid."""

import logging
from datetime import UTC, datetime

from sqlalchemy import func, select

from app.models import OutboxMessage
from app.saga.gateway import get_gateway
from app.saga.repository import Conflict

logger = logging.getLogger(__name__)


async def start_outbox(session, message_id, *, gateway=None):
    row = await session.get(OutboxMessage, message_id, with_for_update=True)
    if row is None or row.payload.get("type") != "start-execution":
        raise Conflict("fila no es un inicio de saga")
    data = row.payload["data"]
    if data["name"] != row.payload["idpk"]:
        raise Conflict("nombre de ejecución distinto de idpk")
    if row.sent_at:
        return {"status": "sent"}
    result = await (gateway or get_gateway()).start(data["machine"], data["name"], data["input"])
    row.sent_at = datetime.now(UTC)
    logger.info(
        "saga-start cycleId=%s swapId=%s idpk=%s execution=%s",
        row.payload.get("cycleId"),
        data["input"].get("swapId"),
        data["name"],
        result.get("executionArn") if isinstance(result, dict) else None,
    )
    return {"status": "sent", "execution": result}


async def outbox_signals(session, now):
    oldest = (
        await session.execute(
            select(func.min(OutboxMessage.created_at)).where(OutboxMessage.sent_at.is_(None))
        )
    ).scalar_one()
    count = (
        await session.execute(
            select(func.count()).select_from(OutboxMessage).where(OutboxMessage.sent_at.is_(None))
        )
    ).scalar_one()
    return {
        "pending": count,
        "oldestPendingAgeSeconds": max(0, (now - oldest).total_seconds()) if oldest else 0,
    }
