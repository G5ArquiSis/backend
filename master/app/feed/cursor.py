"""Posición del cliente en el feed y la regla para emitir sin saltarse filas.

El feed junta seis tablas, cada una con su propio `id` autoincremental. Un solo número no
alcanza para retomar, así que el `id` de cada evento SSE es el cursor completo: el último `id`
emitido de cada fuente, por ejemplo `mk:12,ob:45,ml:3,wl:67,sg:8,al:2`. El navegador lo devuelve
al reconectarse (header `Last-Event-ID`, o el parámetro `lastEventId` si abre un EventSource
nuevo) y el stream sigue desde ahí en cada fuente, sin perder ni repetir eventos.

Leer "lo que tenga id mayor al último" tiene una trampa: los `id` salen de una secuencia, y la
secuencia no respeta el orden de los commits. Si una transacción toma el 10, otra toma el 11 y
hace commit primero, quien lea en ese instante ve el 11, avanza el cursor y nunca verá el 10. Al
revés, muchos huecos son definitivos: un rollback o un `INSERT ... ON CONFLICT DO NOTHING` (la
outbox y wallet_events lo usan) consumen un número que nunca aparecerá.

`settled_count` resuelve los dos casos con un periodo de asentamiento: una fila que viene
justo después de la anterior se emite al tiro; una que viene después de un hueco espera a tener
`settle_seconds` de antigüedad, y recién entonces el hueco se da por definitivo. Una
transacción que tarde más que eso en hacer commit se puede perder en el feed (sigue en su
tabla). Es el mismo criterio de "high water mark" con plazo que usan los lectores de event
stores.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

# Orden fijo de las fuentes en el cursor. El código corto es lo que viaja en el `id` SSE.
MARKET_IN = "mk"  # cycle_market_messages: mensajes del mercado que llegaron y se aplicaron
OUTBOX = "ob"  # outbox: todo lo que el nodo decidió publicar
MESSAGE_LOG = "ml"  # message_log: duplicados, descartados y NACK (RF05 de la E2)
WALLET = "wl"  # wallet_events
SAGA = "sg"  # saga_transitions (I4, la llena la saga del rol 2)
ALERT = "al"  # alerts (webhook de New Relic)

SOURCES: tuple[str, ...] = (MARKET_IN, OUTBOX, MESSAGE_LOG, WALLET, SAGA, ALERT)

# Un Last-Event-ID más largo que esto no salió de este servidor.
MAX_CURSOR_LENGTH = 256
_PART = re.compile(r"^([a-z]{2}):(\d{1,18})$")


@dataclass
class FeedCursor:
    """Último `id` emitido por fuente. Una fuente sin posición todavía no se inicializa."""

    positions: dict[str, int] = field(default_factory=dict)

    @classmethod
    def parse(cls, raw: str | None) -> FeedCursor:
        """Lee un `id` SSE. Lo que no se entiende se ignora: esa fuente parte de cero.

        Ignorar y no rechazar es a propósito: un cursor viejo (de antes de agregar una fuente)
        o dañado no debe impedir que el panel se conecte.
        """
        positions: dict[str, int] = {}
        if not raw or len(raw) > MAX_CURSOR_LENGTH:
            return cls(positions)
        for part in raw.strip().split(","):
            match = _PART.match(part.strip())
            if match and match.group(1) in SOURCES:
                positions[match.group(1)] = int(match.group(2))
        return cls(positions)

    def format(self) -> str:
        return ",".join(
            f"{source}:{self.positions[source]}" for source in SOURCES if source in self.positions
        )

    def position(self, source: str) -> int | None:
        return self.positions.get(source)

    def advance(self, source: str, row_id: int) -> None:
        """Mueve la fuente a `row_id`. Nunca retrocede."""
        current = self.positions.get(source)
        if current is None or row_id > current:
            self.positions[source] = row_id

    def initialize(self, source: str, max_id: int, backfill: int) -> None:
        """Fija el punto de partida de una fuente que el cliente no traía.

        Parte `backfill` filas antes del final, para que un panel recién abierto muestre lo
        último que pasó y no una pantalla vacía.
        """
        if source not in self.positions:
            self.positions[source] = max(max_id - backfill, 0)

    def clamp(self, source: str, max_id: int) -> None:
        """Un cursor por delante de la tabla (base recreada) se baja al final real."""
        current = self.positions.get(source)
        if current is not None and current > max_id:
            self.positions[source] = max_id


@dataclass(frozen=True)
class RowAge:
    """Lo que la regla de asentamiento necesita saber de una fila."""

    id: int
    age_seconds: float


def settled_count(rows: Sequence[RowAge], after: int, settle_seconds: float) -> int:
    """Cuántas de `rows` (en orden de `id`, todas mayores que `after`) se pueden emitir ya.

    Se emite un prefijo, nunca filas sueltas: si una fila espera, las que vienen detrás también,
    porque emitirlas movería el cursor por encima del hueco.
    """
    expected = after + 1
    count = 0
    for row in rows:
        if row.id != expected and row.age_seconds < settle_seconds:
            break
        count += 1
        expected = row.id + 1
    return count
