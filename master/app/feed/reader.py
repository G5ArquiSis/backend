"""Lee lo nuevo de cada fuente desde el cursor y lo entrega como eventos del feed.

Cada lectura abre una sesión, consulta y la suelta: un stream dura minutos y no puede retener
una conexión del pool mientras espera.
"""

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.feed import repository
from app.feed.cursor import (
    ALERT,
    MARKET_IN,
    MESSAGE_LOG,
    OUTBOX,
    SAGA,
    SOURCES,
    WALLET,
    FeedCursor,
    RowAge,
    settled_count,
)
from app.feed.events import (
    ALERT_CATEGORY,
    CYCLE,
    EVENT_BUILDERS,
    MARKET,
    SAGA_CATEGORY,
    WALLET_CATEGORY,
    FeedEvent,
)
from app.feed.stream import assemble

logger = logging.getLogger(__name__)

# Filas por fuente en cada lectura. Si una fuente llena el lote, el stream vuelve a leer sin
# esperar: así un panel que se reconecta tras un rato se pone al día rápido.
BATCH_SIZE = 100

_FALLBACK_CATEGORY = {
    MARKET_IN: MARKET,
    OUTBOX: CYCLE,
    MESSAGE_LOG: MARKET,
    WALLET: WALLET_CATEGORY,
    SAGA: SAGA_CATEGORY,
    ALERT: ALERT_CATEGORY,
}
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

Batch = tuple[list[tuple[str, FeedEvent]], bool]


class FeedReader:
    def __init__(self, session_factory: Callable[[], AsyncSession], settings: Settings) -> None:
        self._session_factory = session_factory
        self._settings = settings

    async def prepare(self, cursor: FeedCursor) -> None:
        """Ajusta el cursor al abrir el stream.

        Una fuente que el cliente no traía parte con las últimas `feed_backfill_per_source`
        filas; una posición por delante de la tabla (base recreada) se baja al final real.
        """
        async with self._session_factory() as session:
            for source in await self._sources(session):
                last = await repository.max_id(session, source)
                cursor.clamp(source, last)
                cursor.initialize(source, last, self._settings.feed_backfill_per_source)

    async def read(self, cursor: FeedCursor) -> Batch:
        """Eventos nuevos, cada uno con el cursor que queda después de emitirlo.

        Devuelve además si alguna fuente quedó con más filas por leer. Mueve `cursor`.
        """
        batches: list[list[FeedEvent]] = []
        more = False
        async with self._session_factory() as session:
            now = await repository.database_clock(session)
            for source in await self._sources(session):
                if cursor.position(source) is None:
                    # saga_transitions apareció con el stream abierto.
                    last = await repository.max_id(session, source)
                    cursor.initialize(source, last, self._settings.feed_backfill_per_source)
                after = cursor.position(source)
                rows = await self._fetch(session, source, after)
                settled = settled_count(_ages(rows, now), after, self._settings.feed_settle_seconds)
                ready = rows[:settled]
                more = more or (len(rows) == BATCH_SIZE and settled == len(rows))
                batches.append([_build(source, row) for row in ready])
        return assemble(batches, cursor), more

    async def _sources(self, session: AsyncSession) -> list[str]:
        if await repository.saga_table_exists(session):
            return list(SOURCES)
        return [source for source in SOURCES if source != SAGA]

    async def _fetch(self, session: AsyncSession, source: str, after: int) -> list[dict[str, Any]]:
        if source != SAGA:
            rows = await repository.fetch_rows(session, source, after, BATCH_SIZE)
        else:
            # Las columnas de saga_transitions no son nuestras: si no calzan con I4, se pierde
            # esa fuente en esta lectura y no el stream entero. El savepoint deja la sesión
            # usable después del error.
            try:
                async with session.begin_nested():
                    rows = await repository.fetch_rows(session, source, after, BATCH_SIZE)
            except Exception:  # noqa: BLE001 - cualquier error de esa tabla se aísla igual
                logger.exception("feed: no se pudo leer saga_transitions")
                return []
            for row in rows:
                row.setdefault("at", row.get("ts") or row.get("created_at"))
        for row in rows:
            row["at"] = _aware(row.get("at"))
        return rows


def _ages(rows: list[dict[str, Any]], now: datetime) -> list[RowAge]:
    return [RowAge(row["id"], (now - row["at"]).total_seconds()) for row in rows]


def _build(source: str, row: dict[str, Any]) -> FeedEvent:
    """Una fila que no se puede interpretar igual sale (y mueve el cursor), marcada como tal.

    Si se saltara en silencio, o si su error cortara el stream, el panel quedaría atascado en
    ella cada vez que se reconecta.
    """
    try:
        return EVENT_BUILDERS[source](row)
    except Exception as error:  # noqa: BLE001 - una fila rara no debe tumbar el feed
        logger.warning("feed: fila %s de %s ilegible: %r", row.get("id"), source, error)
        return FeedEvent(
            source=source,
            source_id=row["id"],
            category=_FALLBACK_CATEGORY[source],
            type="ilegible",
            at=row["at"],
            summary=f"fila {row.get('id')} de {repository.TABLES[source]} ilegible",
            detail={"error": repr(error)[:200]},
        )


def _aware(moment: Any) -> datetime:
    """Momento con zona. Una fila sin momento legible cuenta como vieja: no retiene a las demás."""
    if isinstance(moment, str):
        try:
            moment = datetime.fromisoformat(moment.replace("Z", "+00:00"))
        except ValueError:
            moment = None
    if not isinstance(moment, datetime):
        return _EPOCH
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)
