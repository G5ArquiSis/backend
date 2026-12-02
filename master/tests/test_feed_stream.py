"""El loop del stream SSE y la reconexión (RF01 de la E3). Tests puros: sin base ni red.

El lector es de mentira y el reloj avanza solo cuando el stream "duerme", así que los plazos
(keepalive, duración máxima) se prueban sin esperar de verdad.
"""

import json
from datetime import UTC, datetime, timedelta

from app.feed.cursor import MARKET_IN, OUTBOX, WALLET, FeedCursor
from app.feed.events import FeedEvent
from app.feed.stream import StreamLimits, StreamSlots, assemble, event_stream

T0 = datetime(2026, 12, 1, 15, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class ScriptedReader:
    """Devuelve los lotes en orden; después, lotes vacíos. Puede fallar a pedido."""

    def __init__(self, batches=(), fail_on_read: int | None = None, fail_prepare=False) -> None:
        self.batches = list(batches)
        self.reads = 0
        self.fail_on_read = fail_on_read
        self.fail_prepare = fail_prepare

    async def prepare(self, cursor: FeedCursor) -> None:
        if self.fail_prepare:
            raise ConnectionError("sin base")

    async def read(self, cursor: FeedCursor):
        self.reads += 1
        if self.reads == self.fail_on_read:
            raise ConnectionError("sin base")
        if self.batches:
            return self.batches.pop(0)
        return [], False


def event(source: str, source_id: int, seconds: float = 0) -> FeedEvent:
    return FeedEvent(
        source=source,
        source_id=source_id,
        category="market",
        type="bid",
        at=T0 + timedelta(seconds=seconds),
    )


async def run(reader, limits, *, disconnect_after: int | None = None, slots=None):
    clock = Clock()
    slots = slots or StreamSlots()
    checks = 0

    async def is_disconnected() -> bool:
        nonlocal checks
        checks += 1
        return disconnect_after is not None and checks > disconnect_after

    frames = [
        frame
        async for frame in event_stream(
            reader,
            FeedCursor(),
            limits,
            is_disconnected,
            slots=slots,
            clock=clock,
            sleep=clock.sleep,
        )
    ]
    return frames, clock, slots


def names(frames: list[str]) -> list[str]:
    """Qué es cada frame: retry, comentario, o el nombre del evento."""
    found = []
    for frame in frames:
        if frame.startswith("retry:"):
            found.append("retry")
        elif frame.startswith(":"):
            found.append(frame.strip(": \n"))
        else:
            line = next(item for item in frame.split("\n") if item.startswith("event: "))
            found.append(line.removeprefix("event: "))
    return found


LIMITS = StreamLimits(poll_seconds=1, keepalive_seconds=15, max_seconds=60)


async def test_stream_emits_events_and_closes_with_session_expired() -> None:
    first = assemble([[event(OUTBOX, 1), event(OUTBOX, 2)]], FeedCursor())
    reader = ScriptedReader([(first, False)])

    frames, clock, slots = await run(reader, StreamLimits(1, 100, 5))

    assert names(frames) == ["retry", "feed conectado", "market", "market", "session-expired"]
    assert frames[2].startswith("id: ob:1\n") and frames[3].startswith("id: ob:2\n")
    assert clock.now >= 5
    assert slots.active == 0


async def test_idle_stream_sends_keepalives() -> None:
    frames, _, _ = await run(ScriptedReader(), StreamLimits(1, 15, 46))
    assert names(frames).count("keepalive") == 3
    assert names(frames)[-1] == "session-expired"


async def test_read_error_ends_with_feed_error_and_frees_the_slot() -> None:
    slots = StreamSlots()
    frames, _, slots = await run(ScriptedReader(fail_on_read=2), LIMITS, slots=slots)
    assert names(frames)[-1] == "feed-error"
    assert slots.active == 0


async def test_prepare_error_ends_with_feed_error() -> None:
    frames, _, _ = await run(ScriptedReader(fail_prepare=True), LIMITS)
    assert names(frames) == ["retry", "feed-error"]


async def test_disconnect_ends_the_stream_quietly() -> None:
    frames, _, slots = await run(ScriptedReader(), LIMITS, disconnect_after=3)
    assert "session-expired" not in names(frames)
    assert slots.active == 0


async def test_more_rows_pending_reads_again_without_sleeping() -> None:
    batch = assemble([[event(WALLET, 1)]], FeedCursor())
    reader = ScriptedReader([(batch, True), ([], False)])
    _, clock, _ = await run(reader, LIMITS, disconnect_after=2)
    assert reader.reads == 2
    assert clock.sleeps == [1]  # solo después de la segunda lectura, que no dejó pendientes


def test_assemble_orders_by_time_but_never_reorders_a_source() -> None:
    """Entre fuentes manda el momento; dentro de una fuente, el id, aunque los momentos no
    vengan en orden (created_at es el inicio de la transacción, no el commit)."""
    outbox = [event(OUTBOX, 1, seconds=5), event(OUTBOX, 2, seconds=1)]
    market = [event(MARKET_IN, 7, seconds=3)]

    emitted = assemble([outbox, market], FeedCursor())

    order = [(item.source, item.source_id) for _, item in emitted]
    assert order.index((OUTBOX, 1)) < order.index((OUTBOX, 2))
    assert [event_id for event_id, _ in emitted][-1] == "mk:7,ob:2"


def test_reconnecting_from_any_event_loses_nothing_and_repeats_nothing() -> None:
    """Se corta después de cada evento posible; el stream siguiente parte del último id."""
    tables = {
        OUTBOX: [event(OUTBOX, i, seconds=i) for i in (1, 2, 5)],
        MARKET_IN: [event(MARKET_IN, i, seconds=i + 0.5) for i in (1, 3)],
        WALLET: [event(WALLET, i, seconds=i + 0.2) for i in (2, 4)],
    }

    def read_from(cursor: FeedCursor):
        batches = [
            [row for row in rows if row.source_id > (cursor.position(source) or 0)]
            for source, rows in tables.items()
        ]
        return assemble(batches, cursor)

    everything = read_from(FeedCursor())
    expected = [(item.source, item.source_id) for _, item in everything]
    for cut in range(len(everything)):
        last_id = everything[cut][0]
        rest = read_from(FeedCursor.parse(last_id))
        seen = expected[: cut + 1] + [(item.source, item.source_id) for _, item in rest]
        assert sorted(seen) == sorted(expected), f"corte después de {last_id}"


def test_event_ids_are_valid_json_free_text() -> None:
    """El id no lleva saltos de línea ni llega a la línea de data."""
    emitted = assemble([[event(OUTBOX, 3)]], FeedCursor.parse("wl:9"))
    event_id, item = emitted[0]
    assert event_id == "ob:3,wl:9"
    assert "\n" not in event_id
    assert json.loads(json.dumps(item.to_json()))["sourceId"] == 3
