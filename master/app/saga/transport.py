"""Señales persistidas del transporte para alertas ROL1/4."""

from datetime import datetime

from sqlalchemy import Boolean, DateTime, String, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Mapped, mapped_column

from app.models import Base


class TransportState(Base):
    __tablename__ = "transport_state"
    feed: Mapped[str] = mapped_column(String(16), primary_key=True)
    connected: Mapped[bool] = mapped_column(Boolean, default=False)
    last_seen: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_processed: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


async def record_transport(session, feed, now, connected=None, processed=False):
    values = {"feed": feed}
    updates = {}
    if connected is not None:
        values.update(connected=connected, last_seen=now)
        updates.update(connected=connected, last_seen=now)
    if processed:
        values["last_processed"] = now
        updates["last_processed"] = now
    await session.execute(
        insert(TransportState)
        .values(**values)
        .on_conflict_do_update(index_elements=["feed"], set_=updates)
    )


async def transport_signals(session, now):
    rows = (await session.execute(select(TransportState))).scalars().all()
    return {
        "feeds": {
            r.feed: {
                "connected": r.connected,
                "lastSeen": r.last_seen,
                "lastProcessed": r.last_processed,
                "heartbeatAgeSeconds": (now - r.last_seen).total_seconds() if r.last_seen else None,
            }
            for r in rows
        }
    }
