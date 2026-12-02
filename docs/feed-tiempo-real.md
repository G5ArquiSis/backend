# Feed en tiempo real del panel (RF01 de la E3)

El panel de administración recibe por Server-Sent Events lo que pasa en el nodo, sin recargar y
sin polling. La decisión de diseño y sus alternativas están en
[ADR 0009](adr/0009-feed-sse.md). Este documento es la referencia para usarlo, operarlo y
probarlo. El código vive en `master/app/feed/` y en `master/app/routers/feed.py` y
`master/app/routers/alerts.py`.

## Cómo se conecta el panel

```
panel ──POST /feed/ticket (JWT)──► API Gateway ──► Nginx ──► master   guarda el hash del ticket
panel ──GET /feed/stream?ticket=…──────────────► Nginx ──► master   valida y gasta el ticket,
                                                                     y transmite el stream
New Relic ──POST /internal/alerts (Bearer)─────► Nginx ──► master   guarda la alerta en `alerts`
```

El ticket sirve una sola vez y vence en 30 segundos. El stream se corta a los 15 minutos con el
aviso `session-expired`, y para seguir se pide otro ticket con el JWT. Al reconectarse por
cualquier motivo, el panel pide un ticket nuevo y manda en `lastEventId` el último `id` que
recibió. El navegador también reintenta solo, con el header `Last-Event-ID`, pero ese intento
lleva el ticket ya usado y recibe 401, así que conviene que el panel cierre el `EventSource` ante
cualquier error y se reconecte por su cuenta con espera creciente.

```js
// Esquema de la reconexión (la vista del panel es la tarea de frontend del rol 4)
let last = null
async function abrir() {
  const { ticket, streamUrl } = await api.post('/feed/ticket')
  const url = new URL(streamUrl, window.location.origin)
  url.searchParams.set('ticket', ticket)
  if (last) url.searchParams.set('lastEventId', last)
  const source = new EventSource(url)
  for (const tipo of ['market', 'wallet', 'saga', 'alert', 'cycle']) {
    source.addEventListener(tipo, (e) => { last = e.lastEventId; mostrar(JSON.parse(e.data)) })
  }
  const reabrir = () => { source.close(); setTimeout(abrir, espera()) }
  source.addEventListener('session-expired', reabrir)
  source.addEventListener('feed-error', reabrir)
  source.onerror = reabrir
}
```

## Contrato

`POST /feed/ticket` entra por API Gateway con el JWT de Auth0 y responde 201.

```json
{ "ticket": "Qm9…43 caracteres", "expiresAt": "2026-12-01T15:00:30Z", "streamUrl": "https://melchort.me/feed/stream" }
```

`GET /feed/stream?ticket=…[&lastEventId=…]` responde `text/event-stream`, con 401 si el ticket
no existe, venció o ya se usó, y con 503 y `Retry-After` si la réplica ya tiene el máximo de
streams abiertos. Cada evento lleva tres campos.

```
id: mk:12,ob:45,ml:3,wl:67,sg:8,al:2
event: market
data: {"source":"outbox","sourceId":45,"category":"market","type":"bid","direction":"out","at":"2026-12-01T15:04:05Z","cycleId":"…","swapId":null,"idpk":"…","summary":"bid a ARI por 3 kWh","detail":{…}}
```

El `id` es el cursor completo, con la última fila emitida de cada fuente. El `event` es la
categoría, que es lo que el panel filtra. Además llegan comentarios `: keepalive` cada 15
segundos sin eventos, que el navegador descarta, y dos avisos sin `id` (`session-expired` y
`feed-error`), para que el navegador conserve el último cursor.

| Fuente (`source`) | Tabla | Categorías | Qué muestra |
|---|---|---|---|
| `market-in` | `cycle_market_messages` | `market` | ofertas vistas, bids recibidos, respuestas a nuestros bids |
| `outbox` | `outbox` | `market`, `cycle`, `saga` | bids y respuestas enviados, nuestra oferta, el reporte, el inicio de una saga |
| `message-log` | `message_log` | según el tipo | duplicados, descartados y NACK (RF05 de la E2) |
| `wallet` | `wallet_events` | `wallet` | eventos de la wallet ya aplicados al ledger |
| `saga` | `saga_transitions` | `saga` | transiciones, con `detail.phase` igual a `start`, `step`, `compensation` o `terminal` |
| `alert` | `alerts` | `alert` | alertas de New Relic (ACTIVATED, ACKNOWLEDGED, CLOSED) |

Todos los eventos llevan `cycleId`, `swapId` e `idpk` cuando existen, las mismas llaves de los
logs, para ir del feed a la ejecución de la saga. En los de la wallet, `idpk` es el de la
operación HTTP, que es con el que se nombra la ejecución. El `swapToken`, los task tokens, API
keys y cualquier JWT dentro de un texto salen tapados como `[redactado]`, porque son
credenciales al portador y el panel no las necesita.

## Webhook de alertas

`POST /internal/alerts` recibe el cuerpo por defecto de un destino webhook de New Relic, sin
editar el template. Exige `Authorization: Bearer <ALERTS_WEBHOOK_TOKEN>` y, sin ese token
configurado, responde 503. Una misma notificación reenviada responde `{"duplicate": true}` y no
deja otra fila, mientras que un cambio de estado del mismo issue sí la deja. Los únicos campos
obligatorios son `id` (el issueId) y `state`, y el resto se guarda tal cual en `alerts.payload`.

## Configuración

| Variable | Por defecto | Para qué |
|---|---|---|
| `FEED_STREAM_URL` | `/feed/stream` | URL del stream que se entrega con el ticket; en producción `https://melchort.me/feed/stream` |
| `FEED_TICKET_TTL_SECONDS` | 30 | vida del ticket |
| `FEED_MAX_STREAM_SECONDS` | 900 | duración máxima de un stream antes de pedir otro ticket |
| `FEED_MAX_STREAMS` | 20 | streams abiertos a la vez por réplica |
| `ALERTS_WEBHOOK_TOKEN` | vacío | secreto compartido con el webhook de New Relic |

`FEED_POLL_SECONDS` (1), `FEED_KEEPALIVE_SECONDS` (15), `FEED_BACKFILL_PER_SOURCE` (25) y
`FEED_SETTLE_SECONDS` (3) también se pueden cambiar, pero no hace falta.

## Lo que necesita cada rol

El rol 1 no tiene que tocar API Gateway, porque el ticket entra por la ruta `/{proxy+}` que ya
existe y el stream no pasa por el gateway. Le corresponde poner en el `.env` de la EC2
`FEED_STREAM_URL=https://melchort.me/feed/stream` y un `ALERTS_WEBHOOK_TOKEN` aleatorio, y crear
en New Relic el destino webhook hacia `https://melchort.me/internal/alerts` con ese token como
Bearer, asociado al workflow de las cinco alertas. Los cambios de Nginx de esta tarea están en
`deploy/nginx/energyshark-tls.conf` y se instalan con el deploy normal, que los descarta si no
pasan `nginx -t`.

El rol 2 debe incluir en `saga_transitions` (I4) una columna `id` autoincremental y una columna
`ts` con zona horaria, porque el feed retoma por `id` y ordena y asienta por `ts`. Los nombres
del resto pueden ir en inglés o en español (`role` o `rol`, `state` o `estado`), y las columnas
extra aparecen en `detail`. Mientras la tabla no exista, esa fuente simplemente no está, y si sus
columnas no calzan se pierde solo esa fuente, no el feed.

El rol 3 escribe la fila de outbox que inicia una saga. Si su `type` no es `start-execution`,
hay que agregarlo a `SAGA_START_TYPES` en `master/app/feed/events.py` para que salga en la
categoría `saga`.

## Probarlo en local

Con el stack levantado (`docker compose up`), sin gateway ni JWT.

```bash
TICKET=$(curl -s -X POST http://127.0.0.1:8001/feed/ticket | python3 -c 'import sys,json; print(json.load(sys.stdin)["ticket"])')
curl -N "http://127.0.0.1:8001/feed/stream?ticket=$TICKET"

# En otra terminal, una alerta de prueba (con ALERTS_WEBHOOK_TOKEN=local en el .env)
curl -s -X POST http://127.0.0.1:8001/internal/alerts -H 'Authorization: Bearer local' \
  -H 'content-type: application/json' -d '{"id":"prueba-1","state":"ACTIVATED","title":"Wallet lenta","priority":"HIGH"}'
```

Para ver la reconexión, se corta el `curl`, se copia el último `id:` y se abre otro stream con un
ticket nuevo y `&lastEventId=<ese id>`. Solo llegan los eventos posteriores.

Los tests están en `master/tests/test_feed_*.py`. Los de cursor, eventos, stream y alertas no
necesitan base; `test_feed_integration.py` usa Postgres y prueba el ticket de un solo uso, el
stream completo por HTTP con su reanudación, el hueco que asienta y la tabla de sagas que aparece
o deja de calzar.
