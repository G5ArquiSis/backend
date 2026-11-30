"""Feed en tiempo real del panel de administración (RF01 de la E3).

Lee en modo solo lectura las tablas donde el nodo ya deja constancia de lo que pasa y lo
entrega al navegador por Server-Sent Events. No agrega escrituras al camino del mercado: si el
feed falla, el nodo sigue operando igual.

- `cursor.py`: posición del cliente en cada fuente (el `id` del evento SSE) y la regla que
  decide cuándo una fila ya se puede emitir sin saltarse una que todavía no hace commit.
- `events.py`: de fila a evento, con los secretos tapados, y el formato SSE.
- `sources.py`: las consultas a cada tabla.
- `stream.py`: el loop del stream (keepalive, tope de duración, cierre).
- `tickets.py`: el ticket de un solo uso con que el navegador abre el stream.
- `alerts.py`: la tabla `alerts` que llena el webhook de New Relic.

Diseño y contrato: docs/adr/0009-feed-sse.md y docs/feed-tiempo-real.md.
"""
