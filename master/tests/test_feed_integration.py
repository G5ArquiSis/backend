"""Feed SSE contra Postgres y por HTTP (RF01 de la E3).

Sin Postgres, los tests que usan la base se saltan (fixture `database` de conftest.py).
"""

import json
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from sqlalchemy import func, select, text

from app.config import get_settings
from app.cycle_repository import record_unapplied_message
from app.database import new_session
from app.feed import events as feed_events
from app.feed.auth import hash_ticket
from app.feed.cursor import OUTBOX, SAGA, FeedCursor
from app.feed.models import Alert
from app.feed.reader import FeedReader
from app.feed.repository import consume_ticket, issue_ticket, saga_table_exists
from app.models import WalletEvent
from app.outbox import Destination, enqueue_publish
from app.wallet import eventos
from app.wallet.history import MARKET_TYPES, record_market_message

pytestmark = pytest.mark.integration

WEBHOOK_TOKEN = "token-de-prueba-del-webhook"
FEED_TABLES = (
    "outbox, message_log, wallet_events, cycle_market_messages, wallet_swap_cycles, "
    "alerts, feed_tickets"
)
ALERT_BODY = {
    "id": "issue-1",
    "title": "Outbox con atraso",
    "priority": "CRITICAL",
    "state": "ACTIVATED",
    "issueUrl": "https://one.newrelic.com/issue-1",
    "alertConditionNames": ["ES-05 Outbox con atraso"],
    "alertPolicyNames": ["EnergyShark E3"],
    "createdAt": 1764601200000,
    "updatedAt": 1764601200000,
}


def envelope(kind: str, data: dict, city: str, idpk: str) -> dict:
    return {
        "idpk": idpk,
        "msgId": f"msg-{idpk}",
        "type": kind,
        "timestamp": "2026-12-01T15:00:00Z",
        "cityId": city,
        "cycleId": "cycle-feed",
        "data": data,
    }


@pytest.fixture
async def feed_session(session):
    """Tablas del feed vacías; saga_transitions solo se toca si no era de la app."""
    await session.execute(text(f"TRUNCATE {FEED_TABLES} RESTART IDENTITY"))
    await session.commit()
    preexisting = await saga_table_exists(session)
    yield session
    await session.rollback()
    if not preexisting:
        await session.execute(text("DROP TABLE IF EXISTS saga_transitions"))
        await session.commit()


@pytest.fixture
def feed_settings(app):
    settings = get_settings().model_copy(
        update={
            "feed_poll_seconds": 0.05,
            "feed_max_stream_seconds": 0.4,
            "feed_settle_seconds": 3.0,
            "feed_backfill_per_source": 25,
            "alerts_webhook_token": WEBHOOK_TOKEN,
        }
    )
    app.dependency_overrides[get_settings] = lambda: settings
    yield settings
    app.dependency_overrides.pop(get_settings, None)


def parse_sse(body: str) -> list[dict]:
    """Bloques SSE como diccionarios; los comentarios (keepalive) se descartan."""
    blocks = []
    for raw in body.split("\n\n"):
        fields = {}
        for line in raw.split("\n"):
            if not line or line.startswith(":"):
                continue
            name, _, value = line.partition(": ")
            fields[name] = value
        if "data" in fields:
            fields["data"] = json.loads(fields["data"])
        if fields:
            blocks.append(fields)
    return blocks


async def open_stream(client, last_event_id: str | None = None) -> list[dict]:
    ticket = (await client.post("/feed/ticket")).json()["ticket"]
    params = {"ticket": ticket}
    if last_event_id:
        params["lastEventId"] = last_event_id
    response = await client.get("/feed/stream", params=params)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["x-accel-buffering"] == "no"
    return [block for block in parse_sse(response.text) if "id" in block]


# --- Sin base -----------------------------------------------------------------------------


def test_feed_knows_the_same_message_types_as_the_app() -> None:
    """events.py copia estos conjuntos para no importar SQLAlchemy; deben seguir iguales."""
    assert feed_events.MARKET_TYPES == MARKET_TYPES
    assert feed_events.WALLET_TYPES == eventos.EVENTOS


def test_openapi_documents_the_feed(app) -> None:
    paths = app.openapi()["paths"]
    stream = paths["/feed/stream"]["get"]
    assert "text/event-stream" in stream["responses"]["200"]["content"]
    assert {param["name"] for param in stream["parameters"]} == {"lastEventId", "Last-Event-ID"}
    assert "post" in paths["/feed/ticket"]
    assert "/internal/alerts" in paths  # el exportador lo saca del contrato público


# --- Tickets ------------------------------------------------------------------------------


async def test_ticket_is_single_use_and_expires(client, feed_session, feed_settings) -> None:
    token = jwt.encode({"sub": "auth0|panel"}, "clave-de-prueba-de-32-bytes-o-mas", "HS256")
    response = await client.post("/feed/ticket", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 201
    body = response.json()
    assert body["streamUrl"] == feed_settings.feed_stream_url
    now = datetime.now(UTC)
    owner = await consume_ticket(feed_session, hash_ticket(body["ticket"]), now)
    assert owner is not None and owner.subject == "auth0|panel"
    assert await consume_ticket(feed_session, hash_ticket(body["ticket"]), now) is None

    await issue_ticket(feed_session, hash_ticket("viejo"), None, now - timedelta(minutes=5), 30)
    assert await consume_ticket(feed_session, hash_ticket("viejo"), now) is None


async def test_stream_rejects_missing_unknown_and_reused_tickets(
    client, feed_session, feed_settings
) -> None:
    assert (await client.get("/feed/stream")).status_code == 401
    assert (await client.get("/feed/stream", params={"ticket": "x" * 43})).status_code == 401

    ticket = (await client.post("/feed/ticket")).json()["ticket"]
    assert (await client.get("/feed/stream", params={"ticket": ticket})).status_code == 200
    assert (await client.get("/feed/stream", params={"ticket": ticket})).status_code == 401


# --- Stream -------------------------------------------------------------------------------


async def test_stream_delivers_every_source_and_resumes(
    client, feed_session, feed_settings
) -> None:
    await record_market_message(
        feed_session, envelope("bid", {"offerId": "TAL-1", "quantity": 4}, "ARI", "in-1")
    )
    await enqueue_publish(
        feed_session,
        "bid:out-1",
        envelope("bid", {"offerId": "ARI-1", "quantity": 3}, "TAL", "out-1"),
        Destination.city("ARI"),
    )
    feed_session.add(
        WalletEvent(
            idpk="evento-1",
            cycle_id="cycle-feed",
            swap_id="swap-1",
            event_type="swap-settled",
            operation_idpk="op-1",
            payload=envelope("swap-settled", {"swapId": "swap-1"}, "central", "evento-1"),
        )
    )
    await feed_session.commit()
    await record_unapplied_message(
        feed_session,
        "nack",
        json.dumps(envelope("bid", {"offerId": "TAL-1"}, "XXX", "malo-1")),
        "IDENTITY_MISMATCH",
    )
    headers = {"Authorization": f"Bearer {WEBHOOK_TOKEN}"}
    assert (
        await client.post("/internal/alerts", json=ALERT_BODY, headers=headers)
    ).status_code == 202

    first = await open_stream(client)

    assert sorted(block["data"]["source"] for block in first) == [
        "alert",
        "market-in",
        "message-log",
        "outbox",
        "wallet",
    ]
    assert {block["event"] for block in first} == {"market", "wallet", "alert"}
    by_source = {block["data"]["source"]: block["data"] for block in first}
    assert by_source["wallet"]["idpk"] == "op-1"
    assert by_source["outbox"]["summary"] == "bid a ARI por 3 kWh"

    await enqueue_publish(
        feed_session,
        "bid:out-2",
        envelope("bid", {"offerId": "ARI-1", "quantity": 1}, "TAL", "out-2"),
        Destination.city("ARI"),
    )
    await feed_session.commit()

    resumed = await open_stream(client, last_event_id=first[-1]["id"])

    assert [(b["data"]["source"], b["data"]["idpk"]) for b in resumed] == [("outbox", "out-2")]


async def test_reader_waits_for_a_fresh_hole_and_then_skips_it(feed_session, feed_settings) -> None:
    """Un id gastado sin fila (rollback, ON CONFLICT) retiene lo que sigue hasta que asienta."""
    message = envelope("negotiation-report", {"budgetBalance": 1, "energyBalance": 0}, "TAL", "r")
    await enqueue_publish(feed_session, "report:1", message)
    await feed_session.commit()
    await feed_session.execute(text("SELECT nextval(pg_get_serial_sequence('outbox', 'id'))"))
    await enqueue_publish(feed_session, "report:2", message | {"idpk": "r2"})
    await feed_session.commit()

    reader = FeedReader(new_session, feed_settings)
    cursor = FeedCursor()
    await reader.prepare(cursor)

    first, _ = await reader.read(cursor)
    assert [event.source_id for _, event in first if event.source == OUTBOX] == [1]

    await feed_session.execute(
        text("UPDATE outbox SET created_at = now() - interval '10 seconds' WHERE id = 3")
    )
    await feed_session.commit()
    second, _ = await reader.read(cursor)
    assert [event.source_id for _, event in second if event.source == OUTBOX] == [3]
    assert cursor.position(OUTBOX) == 3


async def test_saga_source_appears_later_and_its_errors_stay_isolated(
    feed_session, feed_settings
) -> None:
    if await saga_table_exists(feed_session):
        pytest.skip("saga_transitions ya existe en la app: adaptar este test a las columnas de I4")
    reader = FeedReader(new_session, feed_settings)
    cursor = FeedCursor()
    await reader.prepare(cursor)
    assert cursor.position(SAGA) is None

    # Una tabla con la forma de I4, con los nombres en español.
    await feed_session.execute(
        text(
            "CREATE TABLE saga_transitions (id SERIAL PRIMARY KEY, swap_id VARCHAR(128),"
            " idpk VARCHAR(64), cycle_id VARCHAR(64), rol VARCHAR(16), estado VARCHAR(32),"
            " terminal BOOLEAN NOT NULL DEFAULT false, ts TIMESTAMPTZ NOT NULL DEFAULT now())"
        )
    )
    await feed_session.execute(
        text(
            "INSERT INTO saga_transitions (swap_id, idpk, cycle_id, rol, estado, terminal) VALUES"
            " ('s-1', 'bid-1', 'cycle-feed', 'vendedor', 'Reservar', false),"
            " ('s-1', 'bid-1', 'cycle-feed', 'vendedor', 'Liquidado', true)"
        )
    )
    await feed_session.commit()

    batch, _ = await reader.read(cursor)
    saga = [event for _, event in batch if event.source == SAGA]
    assert [event.detail["phase"] for event in saga] == ["start", "terminal"]
    assert cursor.position(SAGA) == 2

    # Si la tabla deja de calzar con I4, se pierde esa fuente y no el feed.
    await feed_session.execute(text("ALTER TABLE saga_transitions RENAME COLUMN id TO otro_id"))
    await enqueue_publish(feed_session, "report:3", envelope("request", {}, "TAL", "q-1"))
    await feed_session.commit()
    batch, _ = await reader.read(cursor)
    assert [event.source for _, event in batch] == [OUTBOX]


# --- Webhook de alertas -------------------------------------------------------------------


async def test_alert_webhook_requires_its_token_and_is_idempotent(
    app, client, feed_session, feed_settings
) -> None:
    unconfigured = feed_settings.model_copy(update={"alerts_webhook_token": None})
    app.dependency_overrides[get_settings] = lambda: unconfigured
    assert (await client.post("/internal/alerts", json=ALERT_BODY)).status_code == 503
    app.dependency_overrides[get_settings] = lambda: feed_settings

    # El token se revisa antes que el cuerpo: sin token no se informa qué campos faltan.
    wrong = {"Authorization": "Bearer otro"}
    assert (await client.post("/internal/alerts", json={}, headers=wrong)).status_code == 401

    right = {"Authorization": f"Bearer {WEBHOOK_TOKEN}"}
    first = await client.post("/internal/alerts", json=ALERT_BODY, headers=right)
    again = await client.post("/internal/alerts", json=ALERT_BODY, headers=right)
    closed = await client.post(
        "/internal/alerts", json=ALERT_BODY | {"state": "CLOSED"}, headers=right
    )

    assert first.status_code == 202 and first.json() == {"id": 1, "duplicate": False}
    assert again.json() == {"id": 1, "duplicate": True}
    # Otra transición del mismo issue sí es una fila nueva. (Su id no es 2: el ON CONFLICT
    # del reintento ya gastó ese número, uno de los huecos que el feed sabe saltar.)
    assert closed.status_code == 202 and closed.json()["duplicate"] is False
    count = await feed_session.execute(select(func.count(Alert.id)))
    assert count.scalar_one() == 2
