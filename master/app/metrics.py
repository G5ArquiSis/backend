"""Eventos propios para New Relic (RNF05 de la E2 y RNF01 de la E3): feed del mercado, llamadas
a la wallet, ciclos con o sin reporte y conciliación del ledger. Las consultas, el dashboard y
las alertas que los usan están en `docs/monitoreo.md` y `docs/alertas.md`.

- `WalletCall`: cada intento HTTP del `WalletClient`, reintentos incluidos. Atributos:
  `method`, `endpoint`, `status` (0 si no hubo respuesta), `outcome` y `durationMs`, más
  `swapId`, `idpk` y `cycleId` cuando se conocen (ver `wallet_call_context`).
- `InboundMessage`: cada mensaje que connector entrega a `POST /internal/messages`. Atributos:
  `type`, `feed` (market, wallet o cycle), `sender`, `outcome` y `lagMs`.
- `CycleClosed`: una vez por ciclo, cuando vence su ventana (`validUntil`). Atributos:
  `cycleId`, `owedReport`, `reportSent`, `reportError`, `reportDelaySeconds` y `energyBalance`.
- `LedgerReconciliation`: cada conciliación con `GET /balance`. Atributos: `cycleId`,
  `atClose` (la del cierre del ciclo), `outcome`, `deviated`, las diferencias por activo y
  `entriesImported`. Es la señal de la alerta "Ledger desviado".

Sin agente (desarrollo local, CI, sin `NEW_RELIC_LICENSE_KEY`) registrar no hace nada. Dentro
de una Lambda (la saga de la E3) no hay agente: el evento sale como una línea JSON en el log, y
`WalletCall` además en formato EMF, que CloudWatch convierte en la métrica
`EnergyShark/WalletCallDuration` sin otra llamada. Nunca lanza: una falla de la observabilidad
no puede tumbar el ciclo.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
from decimal import Decimal, InvalidOperation

logger = logging.getLogger(__name__)

# Tipos que llegan por la cola market.{CODE} y eventos de la wallet que la central reenvía
# a city.{CODE}. El resto es protocolo del ciclo (status-statement, transfer, ack, ...).
MARKET_TYPES = frozenset({"offer", "offer-updated", "offer-withdrawn", "market-closed"})
WALLET_TYPES = frozenset(
    {
        "swap-proposed",
        "swap-settled",
        "swap-rejected",
        "swap-cancelled",
        "swap-expired",
    }
)

_UUID_SEGMENT = re.compile(r"/[^/]+(?=/|$)")


def _send_to_new_relic(event_type: str, attributes: dict) -> None:
    import newrelic.agent

    application = newrelic.agent.application()
    newrelic.agent.record_custom_event(event_type, attributes, application=application)


# Espacio de nombres de las métricas que CloudWatch arma con las líneas EMF.
EMF_NAMESPACE = "EnergyShark"


def in_lambda() -> bool:
    """AWS define esta variable en toda Lambda; en master y en los tests no existe."""
    return bool(os.environ.get("AWS_LAMBDA_FUNCTION_NAME"))


def log_line(event_type: str, attributes: dict) -> str:
    """El evento como una línea JSON. `WalletCall` lleva además el bloque EMF.

    En EMF solo la dimensión `Service` crea métrica (una sola, para no pagar una por endpoint);
    el resto de los atributos queda en el log para buscar por `swapId` o `idpk`.
    """
    line = {"event": event_type, **attributes}
    if event_type == "WalletCall" and "durationMs" in attributes:
        line["Service"] = "wallet"
        line["WalletCallDuration"] = attributes["durationMs"]
        line["_aws"] = {
            "Timestamp": int(time.time() * 1000),
            "CloudWatchMetrics": [
                {
                    "Namespace": EMF_NAMESPACE,
                    "Dimensions": [["Service"]],
                    "Metrics": [{"Name": "WalletCallDuration", "Unit": "Milliseconds"}],
                }
            ],
        }
    return json.dumps(line, default=str, ensure_ascii=False)


def _default_sink(event_type: str, attributes: dict) -> None:
    if in_lambda():
        # print y no logging: CloudWatch solo interpreta EMF si la línea es JSON puro.
        print(log_line(event_type, attributes), flush=True)
    else:
        _send_to_new_relic(event_type, attributes)


# Reemplazable en los tests.
sink: Callable[[str, dict], None] = _default_sink


def record(event_type: str, attributes: dict) -> None:
    """Registra un evento propio. Los atributos `None` se omiten (New Relic los rechaza)."""
    clean = {key: value for key, value in attributes.items() if value is not None}
    try:
        sink(event_type, clean)
    except Exception:
        logger.warning("No se pudo registrar el evento %s en New Relic", event_type, exc_info=True)


# --- Wallet ---------------------------------------------------------------------------------

# Llaves de correlación de la llamada en curso. Las pone `wallet_call_context` y las lee
# `wallet_call_hook`, así la firma del hook (y los hooks de los tests) no cambia.
_CALL_CONTEXT: ContextVar[dict[str, str] | None] = ContextVar("wallet_call_context", default=None)
_CONTEXT_NAMES = {"cycle_id": "cycleId", "swap_id": "swapId", "idpk": "idpk"}


@contextmanager
def wallet_call_context(**keys: str | None) -> Iterator[None]:
    """Agrega `cycle_id`, `swap_id` o `idpk` a los `WalletCall` registrados dentro del bloque.

    `WalletClient` pone solo el `idpk` (la Idempotency-Key) de cada escritura. Quien conoce el
    ciclo, como una tarea de la saga, lo agrega envolviendo su llamada:

        with metrics.wallet_call_context(cycle_id=cycle_id, swap_id=swap_id):
            await client.accept_swap(swap_id, idpk)
    """
    unknown = set(keys) - set(_CONTEXT_NAMES)
    if unknown:
        raise TypeError(f"llaves de correlación desconocidas: {sorted(unknown)}")
    added = {_CONTEXT_NAMES[key]: value for key, value in keys.items() if value}
    token = _CALL_CONTEXT.set({**(_CALL_CONTEXT.get() or {}), **added})
    try:
        yield
    finally:
        _CALL_CONTEXT.reset(token)


def wallet_swap_id(path: str) -> str | None:
    """`swaps/0b6f.../accept` → `0b6f...`; None si la ruta no es de un swap concreto."""
    parts = path.strip("/").split("/")
    return parts[1] if len(parts) >= 2 and parts[0] == "swaps" and parts[1] else None


def wallet_endpoint(path: str) -> str:
    """`swaps/0b6f.../accept` → `/swaps/{swapId}/accept`: agrupa sin un valor por swap."""
    path = "/" + path.strip("/")
    if path.startswith("/swaps/"):
        return "/swaps/{swapId}" + _UUID_SEGMENT.sub("", path[len("/swaps") :], count=1)
    return path


def wallet_outcome(status: int | None) -> str:
    if status is None:
        return "no_response"
    if status < 400:
        return "ok"
    if status in (429, 502, 503, 504):
        return "retryable"
    return "client_error" if status < 500 else "server_error"


def wallet_call_hook(method: str, path: str, status: int | None, elapsed_seconds: float) -> None:
    """Hook para `WalletClient(..., hook=wallet_call_hook)`. Es la señal de "Wallet lenta"."""
    record(
        "WalletCall",
        {
            "method": method,
            "endpoint": wallet_endpoint(path),
            "status": status or 0,
            "outcome": wallet_outcome(status),
            "durationMs": round(elapsed_seconds * 1000, 1),
            "swapId": wallet_swap_id(path),
            **(_CALL_CONTEXT.get() or {}),
        },
    )


# --- Mensajes entrantes ---------------------------------------------------------------------


def message_feed(message_type: str) -> str:
    if message_type in MARKET_TYPES:
        return "market"
    if message_type in WALLET_TYPES:
        return "wallet"
    return "cycle"


def _parse_instant(value) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def record_inbound_message(message: dict, outcome: str, now: datetime) -> None:
    """`outcome`: applied, duplicate, ignored o malformed. `lagMs` es cuánto tardó el mensaje
    desde que su emisor lo fechó hasta que master lo procesó (cola + connector + master)."""
    message_type = str(message.get("type", "unknown"))
    sent_at = _parse_instant(message.get("timestamp"))
    data = message.get("data") if isinstance(message.get("data"), dict) else {}
    record(
        "InboundMessage",
        {
            "type": message_type,
            "feed": message_feed(message_type),
            "sender": message.get("sender") or message.get("cityId") or data.get("cityId"),
            "outcome": outcome,
            "lagMs": round((now - sent_at).total_seconds() * 1000) if sent_at else None,
        },
    )


# --- Ciclos ---------------------------------------------------------------------------------


def cycle_closed_attributes(cycle) -> dict:
    """Atributos de `CycleClosed` para un `CycleLedger` cuya ventana ya venció. Se arman antes
    del commit (después, el ORM ya no tiene los valores cargados) y se registran después, para
    no informar un cierre que terminó en rollback."""
    delay = None
    if cycle.report_sent_at is not None and cycle.report_due_at is not None:
        delay = round((cycle.report_sent_at - cycle.report_due_at).total_seconds(), 1)
    return {
        "cycleId": cycle.cycle_id,
        # Sin status-statement la ciudad no debe reporte: no cuenta como ciclo sin reporte.
        "owedReport": bool(cycle.opened),
        "reportSent": cycle.report_sent_at is not None,
        "reportError": cycle.report_error,
        "reportDelaySeconds": delay,
        "energyBalance": float(cycle.energy_balance) if cycle.energy_balance is not None else None,
    }


# --- Conciliación del ledger con la wallet ---------------------------------------------------


def _delta_number(value) -> float | None:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return float(number) if number.is_finite() else None


def ledger_reconciliation_attributes(
    delta: dict, *, cycle_id: str | None, at_close: bool, entries_imported: int
) -> dict:
    """Atributos de `LedgerReconciliation` a partir del `delta` de `reconcile`.

    `delta` es lo que `GET /balance` tiene de más respecto del saldo local, por activo y
    campo: `{"CR": {"available": "0", "held": "-5"}, "KWH": {...}}`. Los montos son exactos
    (NUMERIC), así que cualquier diferencia distinta de cero es un desvío: `deviated` no lleva
    tolerancia. El umbral de la alerta, si se quiere uno, va en New Relic sobre `crDeltaAbs` o
    `kwhDeltaAbs`.
    """
    attributes: dict = {
        "cycleId": cycle_id,
        "atClose": at_close,
        "outcome": "ok",
        "entriesImported": entries_imported,
    }
    magnitudes = {}
    for asset, prefix in (("CR", "cr"), ("KWH", "kwh")):
        fields = delta.get(asset) if isinstance(delta.get(asset), dict) else {}
        values = {}
        for field in ("available", "held"):
            number = _delta_number(fields.get(field, 0))
            if number is not None:
                values[field] = number
                attributes[f"{prefix}{field.capitalize()}Delta"] = number
        magnitudes[prefix] = max((abs(value) for value in values.values()), default=0.0)
        attributes[f"{prefix}DeltaAbs"] = magnitudes[prefix]
    attributes["deviated"] = any(value > 0 for value in magnitudes.values())
    return attributes


def ledger_reconciliation_failed(cycle_id: str | None, *, at_close: bool, error: str) -> dict:
    """La conciliación no se pudo hacer (wallet caída, statement incompleto...)."""
    return {"cycleId": cycle_id, "atClose": at_close, "outcome": "error", "error": error}
