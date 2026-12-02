"""De fila a evento del feed, y de evento a texto SSE.

Módulo puro: no toca la base ni FastAPI. Cada fuente tiene su `*_event`, que recibe la fila
como diccionario (columnas de `sources.py`) y arma un `FeedEvent` con la misma forma para todas:
categoría, tipo, momento, las llaves de correlación (`cycleId`, `swapId`, `idpk`, las mismas
de los logs) y un resumen legible, útil también para seguir el feed con `curl -N`.

Lo que sale al navegador pasa por `redact`: el `swapToken` es un token al portador (quien lo
tenga acepta el swap), y lo mismo vale para un task token de Step Functions. El panel no los
necesita para nada.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from app.feed.cursor import ALERT, MARKET_IN, MESSAGE_LOG, OUTBOX, SAGA, WALLET

# Categorías: el `event:` de cada mensaje SSE, por las que el panel filtra.
MARKET = "market"
WALLET_CATEGORY = "wallet"
SAGA_CATEGORY = "saga"
ALERT_CATEGORY = "alert"
CYCLE = "cycle"  # lo que no es del mercado: negotiation-report, request, status-statement...

CATEGORIES = (MARKET, WALLET_CATEGORY, SAGA_CATEGORY, ALERT_CATEGORY, CYCLE)

SOURCE_NAMES = {
    MARKET_IN: "market-in",
    OUTBOX: "outbox",
    MESSAGE_LOG: "message-log",
    WALLET: "wallet",
    SAGA: "saga",
    ALERT: "alert",
}

# Copias de app.wallet.history.MARKET_TYPES y app.wallet.eventos.EVENTOS: este módulo no los
# importa para seguir siendo puro (sin SQLAlchemy). test_feed_integration.py comprueba que
# sigan iguales.
MARKET_TYPES = frozenset(
    {"offer", "offer-updated", "offer-withdrawn", "bid", "bid-accepted", "bid-rejected"}
)
WALLET_TYPES = frozenset(
    {
        "swap-proposed",
        "swap-settled",
        "swap-rejected",
        "swap-expired",
        "swap-cancelled",
        "trade-recorded",
        "imbalance-settlement",
        "market-closed",
    }
)
# Tipo de la fila de outbox que inicia una saga (la define el rol 3, AD8).
SAGA_START_TYPES = frozenset({"start-execution"})
# Estados con que arranca cada saga (rol 2, I1). Sirven solo para marcar el inicio en el panel.
SAGA_START_STATES = frozenset({"reservar", "verificar", "inicio", "start", "started"})

REDACTED = "[redactado]"
# Se comparan sin mayúsculas, guiones ni guiones bajos: swapToken, task_token, X-Api-Key...
_SECRET_KEYS = frozenset(
    {"swaptoken", "token", "tasktoken", "apikey", "xapikey", "password", "secret", "authorization"}
)
# Cualquier JWT que haya quedado dentro de un texto (por ejemplo, un mensaje descartado).
_JWT = re.compile(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*")
_RAW_LIMIT = 500


@dataclass(frozen=True)
class FeedEvent:
    """Un evento del feed. `source` y `source_id` dicen de qué fila salió."""

    source: str
    source_id: int
    category: str
    type: str
    at: datetime
    direction: str | None = None
    cycle_id: str | None = None
    swap_id: str | None = None
    idpk: str | None = None
    summary: str = ""
    detail: dict[str, Any] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        return {
            "source": SOURCE_NAMES[self.source],
            "sourceId": self.source_id,
            "category": self.category,
            "type": self.type,
            "direction": self.direction,
            "at": _iso(self.at),
            "cycleId": self.cycle_id,
            "swapId": self.swap_id,
            "idpk": self.idpk,
            "summary": self.summary,
            "detail": self.detail,
        }


# --- Formato SSE ----------------------------------------------------------------------


def sse_event(event_id: str, event: FeedEvent) -> str:
    """Un evento con `id` (el cursor) y `event` (la categoría)."""
    return f"id: {event_id}\nevent: {event.category}\ndata: {_dumps(event.to_json())}\n\n"


def sse_control(name: str, data: dict[str, Any]) -> str:
    """Un aviso del servidor. Va sin `id` para que el navegador conserve el último cursor."""
    return f"event: {name}\ndata: {_dumps(data)}\n\n"


def sse_comment(text: str) -> str:
    """Comentario SSE: el navegador lo descarta; sirve de keepalive."""
    return f": {text}\n\n"


def sse_retry(milliseconds: int) -> str:
    return f"retry: {milliseconds}\n\n"


# --- Una función por fuente -------------------------------------------------------------


def market_in_event(row: dict[str, Any]) -> FeedEvent:
    """Mensaje del mercado que llegó y se aplicó (cycle_market_messages)."""
    message = _as_dict(row["payload"])
    data = _as_dict(message.get("data"))
    return FeedEvent(
        source=MARKET_IN,
        source_id=row["id"],
        category=category_for_type(message.get("type")),
        type=str(message.get("type") or "desconocido"),
        at=row["at"],
        direction="in",
        cycle_id=row.get("cycle_id") or message.get("cycleId"),
        swap_id=data.get("swapId"),
        idpk=row.get("idpk") or message.get("idpk"),
        summary=message_summary(message, "in"),
        detail={"from": message.get("cityId"), "data": redact(data)},
    )


def outbox_event(row: dict[str, Any]) -> FeedEvent:
    """Mensaje que el nodo decidió publicar. `pending` es true mientras no se confirme."""
    message = _as_dict(row["payload"])
    data = _as_dict(message.get("data"))
    message_type = str(message.get("type") or "desconocido")
    category = (
        SAGA_CATEGORY if message_type in SAGA_START_TYPES else category_for_type(message_type)
    )
    routing_key = row.get("routing_key")
    return FeedEvent(
        source=OUTBOX,
        source_id=row["id"],
        category=category,
        type=message_type,
        at=row["at"],
        direction="out",
        cycle_id=message.get("cycleId"),
        swap_id=data.get("swapId"),
        idpk=message.get("idpk"),
        summary=message_summary(message, "out", destination=_city_of(routing_key)),
        detail={
            "exchange": row.get("exchange"),
            "routingKey": routing_key,
            "pending": row.get("sent_at") is None,
            "data": redact(data),
        },
    )


def message_log_event(row: dict[str, Any]) -> FeedEvent:
    """Mensaje que llegó y no se aplicó: duplicado, descartado o respondido con NACK."""
    message_type = row.get("message_type")
    parsed = _parse_json(row.get("raw_content"))
    detail: dict[str, Any] = {
        "category": row.get("category"),
        "reason": row.get("reason"),
        "senderCity": row.get("sender_city"),
    }
    if isinstance(parsed, dict):
        detail["message"] = redact(parsed)
    else:
        detail["raw"] = redact(str(row.get("raw_content") or ""))[:_RAW_LIMIT]
    sender = f" de {row['sender_city']}" if row.get("sender_city") else ""
    reason = f": {row['reason']}" if row.get("reason") else ""
    return FeedEvent(
        source=MESSAGE_LOG,
        source_id=row["id"],
        category=category_for_type(message_type),
        type=str(message_type or "desconocido"),
        at=row["at"],
        direction="in",
        cycle_id=row.get("cycle_id"),
        swap_id=_as_dict(parsed.get("data")).get("swapId") if isinstance(parsed, dict) else None,
        idpk=row.get("idpk"),
        summary=f"{row.get('category')} {message_type or 'mensaje'}{sender}{reason}",
        detail=detail,
    )


def wallet_event(row: dict[str, Any]) -> FeedEvent:
    """Evento de la wallet ya aplicado al ledger local (AD5)."""
    message = _as_dict(row["payload"])
    data = _as_dict(message.get("data"))
    event_type = str(row.get("event_type") or message.get("type") or "desconocido")
    return FeedEvent(
        source=WALLET,
        source_id=row["id"],
        category=WALLET_CATEGORY,
        type=event_type,
        at=row["at"],
        direction="in",
        cycle_id=row.get("cycle_id"),
        swap_id=row.get("swap_id") or data.get("swapId"),
        # El idpk que correlaciona con la saga y los logs es el de la operación HTTP.
        idpk=row.get("operation_idpk") or data.get("idpk"),
        summary=message_summary(message | {"type": event_type}, "in"),
        detail={"eventIdpk": row.get("idpk"), "data": redact(data)},
    )


def saga_event(row: dict[str, Any]) -> FeedEvent:
    """Transición de una saga (tabla saga_transitions, interfaz I4 del rol 2).

    Acepta los nombres de columna en inglés o en español (`role`/`rol`, `state`/`estado`)
    porque I4 los fija el rol 2. Las columnas que no conoce van a `detail`.
    """
    role = _first(row, "role", "rol")
    state = str(_first(row, "state", "estado") or "desconocido")
    terminal = bool(_first(row, "terminal", "is_terminal"))
    swap_id = _first(row, "swap_id", "swapid")
    known = {
        "id", "at", "ts", "role", "rol", "state", "estado", "terminal", "is_terminal",
        "swap_id", "swapid", "idpk", "cycle_id", "cycleid",
    }  # fmt: skip
    extra = {key: value for key, value in row.items() if key not in known}
    phase = saga_phase(state, terminal)
    short = f" · swap {str(swap_id)[:8]}" if swap_id else ""
    return FeedEvent(
        source=SAGA,
        source_id=row["id"],
        category=SAGA_CATEGORY,
        type=state,
        at=row["at"],
        cycle_id=_first(row, "cycle_id", "cycleid"),
        swap_id=swap_id,
        idpk=row.get("idpk"),
        summary=f"saga {role or '?'} · {state}{' (terminal)' if terminal else ''}{short}",
        detail={"role": role, "terminal": terminal, "phase": phase, **redact(extra)},
    )


def alert_event(row: dict[str, Any]) -> FeedEvent:
    priority = row.get("priority")
    conditions = row.get("condition_names") or []
    tag = f"[{priority}] " if priority else ""
    return FeedEvent(
        source=ALERT,
        source_id=row["id"],
        category=ALERT_CATEGORY,
        type=str(row.get("state") or "desconocido"),
        at=row["at"],
        summary=f"{tag}{row.get('title')} · {row.get('state')}",
        detail={
            "issueId": row.get("issue_id"),
            "title": row.get("title"),
            "priority": priority,
            "conditions": conditions,
            "url": row.get("issue_url"),
            "origin": row.get("source"),
        },
    )


EVENT_BUILDERS = {
    MARKET_IN: market_in_event,
    OUTBOX: outbox_event,
    MESSAGE_LOG: message_log_event,
    WALLET: wallet_event,
    SAGA: saga_event,
    ALERT: alert_event,
}


# --- Piezas compartidas ------------------------------------------------------------------


def category_for_type(message_type: str | None) -> str:
    if message_type in MARKET_TYPES:
        return MARKET
    if message_type in WALLET_TYPES:
        return WALLET_CATEGORY
    return CYCLE


def saga_phase(state: str, terminal: bool) -> str:
    """Lo que el enunciado pide distinguir: inicio, compensación y estado terminal."""
    if terminal:
        return "terminal"
    if state.lower().startswith("compens"):
        return "compensation"
    if state.lower() in SAGA_START_STATES:
        return "start"
    return "step"


def message_summary(message: dict[str, Any], direction: str, destination: str | None = None) -> str:
    """Una línea legible para un mensaje del protocolo v3."""
    kind = message.get("type")
    data = _as_dict(message.get("data"))
    city = message.get("cityId")
    swap = f"swap {str(data['swapId'])[:8]}" if data.get("swapId") else "swap"
    reason = data.get("reason") or data.get("code") or message.get("reason")
    because = f": {reason}" if reason else ""
    incoming = direction == "in"

    # En lo que sale, `cityId` es el nuestro: el resumen de una oferta dice quién la publica.
    if kind == "offer":
        return f"{city} ofrece {data.get('quantity')} kWh a {data.get('pricePerEnergy')}"
    if kind == "offer-updated":
        return f"{city} actualiza su oferta: quedan {data.get('remaining')} kWh"
    if kind == "offer-withdrawn":
        return f"{city} retira su oferta"
    if kind == "bid":
        if incoming:
            return f"bid de {city} por {data.get('quantity')} kWh"
        return f"bid a {destination or '?'} por {data.get('quantity')} kWh"
    if kind == "bid-accepted":
        if incoming:
            return f"{city} aceptó nuestro bid por {data.get('quantity')} kWh ({swap})"
        return f"aceptamos el bid de {destination or '?'} por {data.get('quantity')} kWh ({swap})"
    if kind == "bid-rejected":
        if incoming:
            return f"{city} rechazó nuestro bid{because}"
        return f"rechazamos el bid de {destination or '?'}{because}"
    if kind == "negotiation-report":
        return (
            f"negotiation-report: presupuesto {data.get('budgetBalance')}, "
            f"energía {data.get('energyBalance')}"
        )
    if kind in SAGA_START_TYPES:
        return f"inicio de saga ({swap})" if data.get("swapId") else "inicio de saga"
    if kind in WALLET_TYPES and kind.startswith("swap-"):
        return f"{swap} {kind.removeprefix('swap-')}{because}"
    return str(kind or "mensaje")


def redact(value: Any) -> Any:
    """Copia de `value` sin secretos: llaves sensibles y cualquier JWT dentro de un texto."""
    if isinstance(value, dict):
        return {
            key: REDACTED if _is_secret_key(key) else redact(item) for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, str):
        return _JWT.sub(REDACTED, value)
    return value


def _is_secret_key(key: Any) -> bool:
    return str(key).lower().replace("_", "").replace("-", "") in _SECRET_KEYS


def _first(row: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if row.get(key) is not None:
            return row[key]
    return None


def _city_of(routing_key: str | None) -> str | None:
    if routing_key and routing_key.startswith("city."):
        return routing_key.removeprefix("city.")
    return None


def _as_dict(value: Any) -> dict[str, Any]:
    """Los JSONB llegan como dict con asyncpg; como texto, si alguien los leyó sin codec."""
    if isinstance(value, str):
        value = _parse_json(value)
    return value if isinstance(value, dict) else {}


def _parse_json(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except ValueError:
        return None


def _iso(moment: datetime) -> str:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _json_default(value: Any) -> Any:
    if isinstance(value, datetime):
        return _iso(value)
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    return str(value)


def _dumps(data: dict[str, Any]) -> str:
    # Sin saltos de línea: dentro de `data:` un salto partiría el evento.
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=_json_default)
