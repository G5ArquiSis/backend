"""El loop de un stream SSE: leer, emitir, mantener viva la conexión y cerrar a tiempo.

No toca la base ni FastAPI: recibe un lector (`reader.FeedReader` en producción) y funciones
para el reloj y la espera, así se prueba completo sin Postgres y sin dormir de verdad.

El stream termina por cuatro caminos, y en ninguno se pierde un evento: el siguiente stream
retoma desde el último `id` que recibió el navegador.

- El cliente se desconecta.
- Se cumple `feed_max_stream_seconds`: `event: session-expired`, y el panel pide otro ticket.
- La base no responde: `event: feed-error`, y el panel reintenta con espera.
- El proceso se reinicia (deploy): se corta la conexión y el panel reintenta igual.
"""

import asyncio
import heapq
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from dataclasses import dataclass
from typing import Protocol

from app.feed.cursor import FeedCursor
from app.feed.events import FeedEvent, sse_comment, sse_control, sse_event, sse_retry

logger = logging.getLogger(__name__)

# Espera que el navegador aplica antes de reconectarse solo (campo `retry` de SSE).
RETRY_MILLISECONDS = 3000


def assemble(batches: Iterable[list[FeedEvent]], cursor: FeedCursor) -> list[tuple[str, FeedEvent]]:
    """Junta los lotes de cada fuente y le asigna a cada evento su `id` SSE.

    Cada lote viene en orden de `id` y heapq.merge respeta ese orden dentro de cada uno, así
    que el cursor de una fuente nunca pasa por encima de una fila suya sin emitir. Entre
    fuentes, el orden es por momento de la fila. El `id` de cada evento es el cursor completo
    después de emitirlo: si la conexión se corta justo ahí, el siguiente stream sigue con el
    evento que venía. Mueve `cursor`.
    """
    emitted = []
    for event in heapq.merge(*batches, key=lambda item: item.at):
        cursor.advance(event.source, event.source_id)
        emitted.append((cursor.format(), event))
    return emitted


class BatchReader(Protocol):
    async def prepare(self, cursor: FeedCursor) -> None: ...

    async def read(self, cursor: FeedCursor) -> tuple[list[tuple[str, FeedEvent]], bool]: ...


@dataclass(frozen=True)
class StreamLimits:
    poll_seconds: float
    keepalive_seconds: float
    max_seconds: float


class StreamSlots:
    """Streams abiertos en esta réplica. El router rechaza uno nuevo si ya hay demasiados.

    El contador sube y baja dentro del mismo generador, en su try/finally: un stream que nunca
    llegó a empezar no deja un cupo tomado.
    """

    def __init__(self) -> None:
        self.active = 0


SLOTS = StreamSlots()


async def event_stream(
    reader: BatchReader,
    cursor: FeedCursor,
    limits: StreamLimits,
    is_disconnected: Callable[[], Awaitable[bool]],
    slots: StreamSlots = SLOTS,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> AsyncIterator[str]:
    slots.active += 1
    try:
        yield sse_retry(RETRY_MILLISECONDS)
        try:
            await reader.prepare(cursor)
        except Exception:  # noqa: BLE001 - sin base no hay feed; el panel reintenta
            logger.exception("feed: no se pudo preparar el cursor")
            yield sse_control("feed-error", {"reason": "No se pudo leer la base; reintentar"})
            return
        # Primer byte de inmediato: el navegador da la conexión por abierta (onopen).
        yield sse_comment("feed conectado")

        started = last_write = clock()
        while True:
            if await is_disconnected():
                return
            try:
                events, more = await reader.read(cursor)
            except Exception:  # noqa: BLE001
                logger.exception("feed: falló una lectura")
                yield sse_control("feed-error", {"reason": "No se pudo leer la base; reintentar"})
                return

            for event_id, event in events:
                yield sse_event(event_id, event)
            if events:
                last_write = clock()

            if clock() - started >= limits.max_seconds:
                yield sse_control(
                    "session-expired", {"reason": "Pedir un ticket nuevo y reconectar"}
                )
                return
            if clock() - last_write >= limits.keepalive_seconds:
                yield sse_comment("keepalive")
                last_write = clock()
            if not more:
                await sleep(limits.poll_seconds)
    finally:
        slots.active -= 1
