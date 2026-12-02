"""Capa de datos del feed: consultas de solo lectura a cada fuente, tickets y alertas.

Las consultas a las fuentes están escritas en SQL explícito a propósito. El feed lee tablas
que son de otros módulos (outbox y message_log del ciclo, wallet_events de la wallet,
cycle_market_messages del mercado, saga_transitions del rol 2), y con las columnas a la vista
es fácil ver de qué depende y probar cada consulta en `psql`. Todas recorren la clave primaria
(`id > :after ORDER BY id LIMIT :limit`), así que cuestan lo mismo con la tabla vacía o llena.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, select, text, update
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.feed.cursor import ALERT, MARKET_IN, MESSAGE_LOG, OUTBOX, SAGA, WALLET
from app.feed.models import Alert, FeedTicket

TABLES = {
    MARKET_IN: "cycle_market_messages",
    OUTBOX: "outbox",
    MESSAGE_LOG: "message_log",
    WALLET: "wallet_events",
    SAGA: "saga_transitions",
    ALERT: "alerts",
}

# `at` es el momento de la fila; ordena el feed entre fuentes y decide si un hueco ya asentó.
SOURCE_QUERIES = {
    MARKET_IN: (
        "SELECT id, created_at AS at, idpk, cycle_id, payload"
        " FROM cycle_market_messages WHERE id > :after ORDER BY id LIMIT :limit"
    ),
    OUTBOX: (
        "SELECT id, created_at AS at, payload, exchange, routing_key, sent_at"
        " FROM outbox WHERE id > :after ORDER BY id LIMIT :limit"
    ),
    MESSAGE_LOG: (
        "SELECT id, received_at AS at, category, idpk, msg_id, message_type, cycle_id, reason,"
        " sender_city, raw_content"
        " FROM message_log WHERE id > :after ORDER BY id LIMIT :limit"
    ),
    WALLET: (
        "SELECT id, received_at AS at, idpk, cycle_id, swap_id, event_type, operation_idpk,"
        " payload"
        " FROM wallet_events WHERE id > :after ORDER BY id LIMIT :limit"
    ),
    # Las columnas de saga_transitions las fija el rol 2 (I4); de ellas el feed exige `id`
    # (autoincremental) y `ts`. El resto lo interpreta events.saga_event.
    SAGA: "SELECT * FROM saga_transitions WHERE id > :after ORDER BY id LIMIT :limit",
    ALERT: (
        "SELECT id, received_at AS at, source, issue_id, title, state, priority,"
        " condition_names, issue_url"
        " FROM alerts WHERE id > :after ORDER BY id LIMIT :limit"
    ),
}

# Los tickets vencidos se guardan un rato para auditoría y después se borran.
_TICKET_RETENTION = timedelta(hours=1)


async def database_clock(session: AsyncSession) -> datetime:
    """La hora de Postgres, con la que se mide la antigüedad de cada fila."""
    return (await session.execute(text("SELECT clock_timestamp()"))).scalar_one()


async def saga_table_exists(session: AsyncSession) -> bool:
    """saga_transitions la crea el rol 2: hasta que exista, esa fuente simplemente no está."""
    found = await session.execute(text("SELECT to_regclass('saga_transitions') IS NOT NULL"))
    return bool(found.scalar_one())


async def max_id(session: AsyncSession, source: str) -> int:
    found = await session.execute(text(f"SELECT COALESCE(MAX(id), 0) FROM {TABLES[source]}"))
    return int(found.scalar_one())


async def fetch_rows(
    session: AsyncSession, source: str, after: int, limit: int
) -> list[dict[str, Any]]:
    found = await session.execute(text(SOURCE_QUERIES[source]), {"after": after, "limit": limit})
    return [dict(row) for row in found.mappings().all()]


# --- Tickets ------------------------------------------------------------------------------


@dataclass(frozen=True)
class TicketOwner:
    """Quién pidió un ticket válido. `subject` puede ser None si el JWT no traía `sub`."""

    subject: str | None


async def issue_ticket(
    session: AsyncSession, ticket_hash: str, subject: str | None, now: datetime, ttl_seconds: int
) -> datetime:
    """Guarda el hash de un ticket nuevo y devuelve cuándo vence."""
    expires_at = now + timedelta(seconds=ttl_seconds)
    await session.execute(delete(FeedTicket).where(FeedTicket.expires_at < now - _TICKET_RETENTION))
    session.add(
        FeedTicket(token_hash=ticket_hash, subject=subject, created_at=now, expires_at=expires_at)
    )
    await session.commit()
    return expires_at


async def consume_ticket(
    session: AsyncSession, ticket_hash: str, now: datetime
) -> TicketOwner | None:
    """Marca el ticket como usado si está vigente y sin usar; None si no sirve.

    Es un UPDATE condicional: si dos requests (o las dos réplicas) presentan el mismo ticket a
    la vez, la base deja pasar a una sola.
    """
    used = await session.execute(
        update(FeedTicket)
        .where(
            FeedTicket.token_hash == ticket_hash,
            FeedTicket.used_at.is_(None),
            FeedTicket.expires_at > now,
        )
        .values(used_at=now)
        .returning(FeedTicket.subject)
    )
    row = used.one_or_none()
    await session.commit()
    return None if row is None else TicketOwner(subject=row.subject)


# --- Alertas ------------------------------------------------------------------------------


async def record_alert(session: AsyncSession, values: dict[str, Any]) -> tuple[int | None, bool]:
    """Inserta la alerta; devuelve su id y si ya estaba (reintento de New Relic)."""
    inserted = await session.execute(
        postgres_insert(Alert)
        .values(**values)
        .on_conflict_do_nothing(index_elements=["dedupe_key"])
        .returning(Alert.id)
    )
    alert_id = inserted.scalar_one_or_none()
    await session.commit()
    if alert_id is not None:
        return alert_id, False
    existing = await session.execute(
        select(Alert.id).where(Alert.dedupe_key == values["dedupe_key"])
    )
    return existing.scalar_one_or_none(), True
