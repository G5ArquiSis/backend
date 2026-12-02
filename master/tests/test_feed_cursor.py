"""Cursor del feed y regla de asentamiento (RF01 de la E3). Tests puros, sin base."""

from app.feed.cursor import (
    ALERT,
    MARKET_IN,
    MAX_CURSOR_LENGTH,
    OUTBOX,
    SAGA,
    WALLET,
    FeedCursor,
    RowAge,
    settled_count,
)


def rows(*pairs: tuple[int, float]) -> list[RowAge]:
    return [RowAge(row_id, age) for row_id, age in pairs]


# --- Formato del id SSE ---------------------------------------------------------------


def test_cursor_round_trip_keeps_canonical_order() -> None:
    cursor = FeedCursor.parse("al:2,ob:45,mk:12")
    assert cursor.format() == "mk:12,ob:45,al:2"
    assert FeedCursor.parse(cursor.format()) == cursor


def test_cursor_ignores_what_it_does_not_understand() -> None:
    """Un cursor viejo o dañado no impide conectarse: esas fuentes parten de cero."""
    cursor = FeedCursor.parse("mk:12,zz:9,ob:-3,wl:abc,sg:7,basura")
    assert cursor.positions == {MARKET_IN: 12, SAGA: 7}


def test_cursor_rejects_absurd_lengths() -> None:
    assert FeedCursor.parse("mk:1," * MAX_CURSOR_LENGTH).positions == {}
    assert FeedCursor.parse(None).positions == {}
    assert FeedCursor.parse("").positions == {}


def test_advance_never_goes_back() -> None:
    cursor = FeedCursor()
    cursor.advance(OUTBOX, 10)
    cursor.advance(OUTBOX, 7)
    assert cursor.position(OUTBOX) == 10


def test_initialize_backfills_only_new_sources() -> None:
    cursor = FeedCursor.parse("ob:5")
    cursor.initialize(OUTBOX, max_id=100, backfill=25)
    cursor.initialize(WALLET, max_id=100, backfill=25)
    cursor.initialize(ALERT, max_id=3, backfill=25)
    assert cursor.positions == {OUTBOX: 5, WALLET: 75, ALERT: 0}


def test_clamp_lowers_a_cursor_ahead_of_the_table() -> None:
    cursor = FeedCursor.parse("ob:500,wl:3")
    cursor.clamp(OUTBOX, 40)
    cursor.clamp(WALLET, 40)
    assert cursor.positions == {OUTBOX: 40, WALLET: 3}


# --- Asentamiento ----------------------------------------------------------------------


def test_contiguous_rows_are_emitted_immediately() -> None:
    assert settled_count(rows((11, 0.0), (12, 0.0), (13, 0.1)), after=10, settle_seconds=3) == 3


def test_fresh_row_after_a_hole_waits() -> None:
    """El 11 está, el 12 no: el 13 recién llegado espera, y todo lo que viene detrás también."""
    found = rows((11, 0.1), (13, 0.2), (14, 0.2))
    assert settled_count(found, after=10, settle_seconds=3) == 1


def test_old_row_after_a_hole_means_the_hole_is_permanent() -> None:
    """Un rollback o un ON CONFLICT gastó el 12: pasado el plazo, se sigue de largo."""
    found = rows((11, 9.0), (13, 4.0), (14, 0.0))
    assert settled_count(found, after=10, settle_seconds=3) == 3


def test_late_commit_is_not_skipped() -> None:
    """Una transacción toma el 10 y otra el 11, que hace commit primero.

    Leer "id > 9" en ese momento trae solo el 11. Si se emitiera, el cursor quedaría en 11 y
    el 10 no saldría nunca. Con la regla, el 11 espera y sale junto al 10 en la lectura
    siguiente, en orden.
    """
    assert settled_count(rows((11, 0.05)), after=9, settle_seconds=3) == 0
    assert settled_count(rows((10, 0.0), (11, 1.05)), after=9, settle_seconds=3) == 2


def test_backfill_over_old_holes_does_not_wait() -> None:
    """Al reconectarse, los huecos viejos (de hace minutos) no demoran nada."""
    found = rows((3, 600.0), (7, 580.0), (8, 570.0), (20, 100.0))
    assert settled_count(found, after=0, settle_seconds=3) == 4


def test_no_rows_no_events() -> None:
    assert settled_count([], after=10, settle_seconds=3) == 0


def test_zero_settle_disables_the_wait() -> None:
    assert settled_count(rows((15, 0.0)), after=10, settle_seconds=0) == 1
