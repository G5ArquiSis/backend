"""De fila a evento del feed y formato SSE (RF01 de la E3). Tests puros, sin base."""

import json
from datetime import UTC, datetime

from app.feed.cursor import ALERT, MARKET_IN, MESSAGE_LOG, OUTBOX, SAGA, WALLET
from app.feed.events import (
    REDACTED,
    FeedEvent,
    alert_event,
    market_in_event,
    message_log_event,
    outbox_event,
    redact,
    saga_event,
    sse_control,
    sse_event,
    wallet_event,
)

AT = datetime(2026, 12, 1, 15, 4, 5, tzinfo=UTC)
JWT = "eyJhbGciOiJFUzI1NiJ9.eyJzdWIiOiJzd2FwLTEifQ.firma-de-prueba"


def envelope(kind: str, data: dict, city: str = "ARI", **extra) -> dict:
    return {
        "idpk": "idpk-1",
        "msgId": "msg-1",
        "type": kind,
        "timestamp": "2026-12-01T15:04:05Z",
        "cityId": city,
        "cycleId": "cycle-9",
        "data": data,
        **extra,
    }


def parse_frame(frame: str) -> dict:
    """Campos de un evento SSE; `data` ya decodificado."""
    assert frame.endswith("\n\n")
    fields = dict(line.split(": ", 1) for line in frame.strip("\n").split("\n"))
    fields["data"] = json.loads(fields["data"])
    return fields


def test_incoming_bid_is_a_market_event_with_its_correlation_keys() -> None:
    row = {
        "id": 4,
        "at": AT,
        "idpk": "idpk-1",
        "cycle_id": "cycle-9",
        "payload": envelope("bid", {"offerId": "TAL-1", "quantity": 7}),
    }

    event = market_in_event(row)

    assert (event.source, event.source_id, event.category) == (MARKET_IN, 4, "market")
    assert (event.type, event.direction, event.cycle_id, event.idpk) == (
        "bid",
        "in",
        "cycle-9",
        "idpk-1",
    )
    assert event.summary == "bid de ARI por 7 kWh"


def test_outgoing_bid_accepted_hides_the_swap_token() -> None:
    data = {"offerId": "TAL-1", "quantity": 7, "swapId": "abcdef123456", "swapToken": JWT}
    row = {
        "id": 31,
        "at": AT,
        "payload": envelope("bid-accepted", data, city="TAL"),
        "exchange": "energy.x",
        "routing_key": "city.ARI",
        "sent_at": None,
    }

    event = outbox_event(row)

    assert (event.source, event.category, event.direction) == (OUTBOX, "market", "out")
    assert event.swap_id == "abcdef123456"
    assert event.detail["data"]["swapToken"] == REDACTED
    assert event.detail["pending"] is True
    assert JWT not in json.dumps(event.to_json())
    assert event.summary == "aceptamos el bid de ARI por 7 kWh (swap abcdef12)"


def test_outbox_report_and_saga_start_get_their_own_category() -> None:
    report = {
        "id": 1,
        "at": AT,
        "payload": envelope(
            "negotiation-report", {"budgetBalance": 10, "energyBalance": -2}, city="TAL"
        ),
        "routing_key": "central",
        "sent_at": AT,
    }
    start = {
        "id": 2,
        "at": AT,
        "payload": {"type": "start-execution", "idpk": "idpk-7", "data": {"swapId": "s-1"}},
        "routing_key": "stepfunctions",
    }

    assert outbox_event(report).category == "cycle"
    assert outbox_event(report).detail["pending"] is False
    assert outbox_event(start).category == "saga"
    assert outbox_event(start).summary == "inicio de saga (swap s-1)"


def test_payload_stored_as_text_is_still_read() -> None:
    """Sin el codec JSONB de asyncpg, la columna llega como texto: igual se interpreta."""
    row = {"id": 1, "at": AT, "payload": json.dumps(envelope("offer-withdrawn", {}))}
    assert market_in_event(row).summary == "ARI retira su oferta"


def test_message_log_entry_redacts_tokens_even_in_raw_text() -> None:
    raw = f"no es json pero trae {JWT} adentro"
    row = {
        "id": 8,
        "at": AT,
        "category": "discarded",
        "idpk": None,
        "message_type": None,
        "cycle_id": None,
        "reason": "JSON inválido",
        "sender_city": None,
        "raw_content": raw,
    }

    event = message_log_event(row)

    assert (event.source, event.category, event.type) == (MESSAGE_LOG, "cycle", "desconocido")
    assert JWT not in event.detail["raw"] and REDACTED in event.detail["raw"]
    assert event.summary == "discarded mensaje: JSON inválido"


def test_message_log_duplicate_keeps_the_parsed_message() -> None:
    message = envelope("bid-accepted", {"swapId": "s-2", "swapToken": JWT})
    row = {
        "id": 9,
        "at": AT,
        "category": "duplicate",
        "idpk": "idpk-1",
        "message_type": "bid-accepted",
        "cycle_id": "cycle-9",
        "reason": None,
        "sender_city": "ARI",
        "raw_content": json.dumps(message),
    }

    event = message_log_event(row)

    assert event.category == "market"
    assert event.swap_id == "s-2"
    assert event.detail["message"]["data"]["swapToken"] == REDACTED
    assert event.summary == "duplicate bid-accepted de ARI"


def test_wallet_event_correlates_by_the_operation_idpk() -> None:
    row = {
        "id": 3,
        "at": AT,
        "idpk": "evento-1",
        "cycle_id": "cycle-9",
        "swap_id": "123456789",
        "event_type": "swap-rejected",
        "operation_idpk": "op-1",
        "payload": envelope("swap-rejected", {"swapId": "123456789", "reason": "SWAP_EXPIRED"}),
    }

    event = wallet_event(row)

    assert (event.source, event.category, event.idpk) == (WALLET, "wallet", "op-1")
    assert event.detail["eventIdpk"] == "evento-1"
    assert event.summary == "swap 12345678 rejected: SWAP_EXPIRED"


def test_saga_transition_accepts_spanish_columns_and_marks_the_phase() -> None:
    row = {
        "id": 5,
        "at": AT,
        "ts": AT,
        "swap_id": "s-9",
        "idpk": "idpk-3",
        "cycle_id": "cycle-9",
        "rol": "vendedor",
        "estado": "Compensar",
        "terminal": False,
        "execution_name": "idpk-3",
        "task_token": "AAAA-secreto",
    }

    event = saga_event(row)

    assert (event.source, event.category, event.type) == (SAGA, "saga", "Compensar")
    assert event.detail["phase"] == "compensation"
    assert event.detail["role"] == "vendedor"
    assert event.detail["execution_name"] == "idpk-3"
    # Con el task token cualquiera reanuda la saga: no sale al navegador.
    assert event.detail["task_token"] == REDACTED
    assert event.summary == "saga vendedor · Compensar · swap s-9"


def test_saga_terminal_state_with_english_columns() -> None:
    row = {"id": 6, "at": AT, "role": "comprador", "state": "Liquidado", "terminal": True}
    event = saga_event(row)
    assert event.detail["phase"] == "terminal"
    assert event.summary == "saga comprador · Liquidado (terminal)"


def test_saga_start_state() -> None:
    row = {"id": 7, "at": AT, "role": "vendedor", "state": "Reservar", "terminal": False}
    assert saga_event(row).detail["phase"] == "start"


def test_alert_event() -> None:
    row = {
        "id": 2,
        "at": AT,
        "source": "newrelic",
        "issue_id": "issue-1",
        "title": "Outbox con atraso",
        "state": "ACTIVATED",
        "priority": "CRITICAL",
        "condition_names": ["ES-05 Outbox con atraso"],
        "issue_url": "https://one.newrelic.com/x",
    }

    event = alert_event(row)

    assert (event.source, event.category, event.type) == (ALERT, "alert", "ACTIVATED")
    assert event.summary == "[CRITICAL] Outbox con atraso · ACTIVATED"
    assert event.detail["conditions"] == ["ES-05 Outbox con atraso"]


def test_redact_walks_nested_structures() -> None:
    value = {
        "a": [{"swapToken": "x"}, {"Authorization": "Bearer y"}, {"X-Api-Key": "k"}],
        "b": f"tok {JWT}",
        "swapId": "visible",
    }
    assert redact(value) == {
        "a": [{"swapToken": REDACTED}, {"Authorization": REDACTED}, {"X-Api-Key": REDACTED}],
        "b": f"tok {REDACTED}",
        "swapId": "visible",
    }


def test_sse_frame_has_id_category_and_a_single_data_line() -> None:
    event = FeedEvent(
        source=OUTBOX,
        source_id=1,
        category="cycle",
        type="negotiation-report",
        at=AT,
        summary="dos\nlíneas",
    )

    frame = sse_event("mk:1,ob:1", event)
    fields = parse_frame(frame)

    assert frame.count("\n") == 4  # id, event, data y la línea en blanco
    assert fields["id"] == "mk:1,ob:1"
    assert fields["event"] == "cycle"
    assert fields["data"]["summary"] == "dos\nlíneas"
    assert fields["data"]["at"] == "2026-12-01T15:04:05Z"
    assert fields["data"]["source"] == "outbox"


def test_control_messages_carry_no_id() -> None:
    """Sin `id`, el navegador conserva el último cursor que recibió."""
    frame = sse_control("session-expired", {"reason": "x"})
    assert not frame.startswith("id:") and "\nid:" not in frame
    assert parse_frame(frame)["event"] == "session-expired"
