# ADR-0009: Feed en tiempo real del panel por SSE, con ticket de un solo uso

- **Estado:** aceptado
- **Fecha:** 2026-11-30
- **Responsable:** Rol 4 de la E3
- **Área del enunciado:** RF01 de la E3 (feed del panel), con la ruta autenticada que pide 3 · Operación

> Este ADR se commitea antes que los commits que implementan la decisión.

## Contexto

El enunciado pide que el panel de administración muestre en tiempo real los mensajes del
mercado, los eventos de la wallet, las transiciones de las sagas y las alertas disparadas, sin
recargar y sin polling desde el navegador, usando Server-Sent Events. Un cliente que se
reconecta debe retomar desde el último evento que vio (`Last-Event-ID`) sin perder los
intermedios, y el feed es solo para usuarios autenticados.

Hay tres restricciones del sistema que ya tenemos. La API está detrás de una HTTP API de API
Gateway, que junta la respuesta completa antes de enviarla y corta la integración a los 30
segundos, así que un stream no puede pasar por ahí. AWS agregó streaming de respuestas en
noviembre de 2025, pero solo para REST APIs. La segunda es que `EventSource` no deja poner el
header `Authorization`, de modo que el JWT de Auth0 no viaja con la conexión. La tercera es que
lo que el feed debe mostrar ya está guardado en tablas de otros módulos (outbox, message_log,
wallet_events, cycle_market_messages, y saga_transitions del rol 2), cada una con su `id`
autoincremental, y que hay dos réplicas de master detrás de Nginx.

## Alternativas consideradas

Para la ruta y la autenticación se evaluaron cuatro caminos. Migrar la API a una REST API con
streaming dejaría todo detrás del gateway, pero obliga a rehacer rutas, autorizador y dominio a
mitad de entrega, en el área del rol 1 y con el mercado de producción corriendo. Servir el
stream directo por Nginx con el JWT en la URL es simple, pero deja un token que dura horas en
logs e historiales, y master tendría que validar firmas de Auth0 por su cuenta, duplicando lo
que hace el gateway. Una cookie de sesión no sirve bien porque el panel también se sirve desde el
dominio de CloudFront, que es otro sitio, y además trae el problema de CSRF. La opción elegida
es servir el stream directo por Nginx y autenticarlo con un ticket de un solo uso que el panel
obtiene por el gateway con su JWT.

Para leer las fuentes se evaluaron otras tres. Una tabla única de eventos llenada por triggers
daría un solo `id` correlativo, pero acopla el feed a tablas ajenas y agrega escrituras en el
camino del mercado, y además una secuencia sigue sin respetar el orden de los commits. LISTEN y
NOTIFY de Postgres avisan al instante, pero no guardan historia, así que no permiten retomar
tras un corte. La opción elegida es leer cada tabla por su `id` con un cursor compuesto.

## Decisión

El panel pide `POST /feed/ticket` por API Gateway, como cualquier ruta protegida. Master genera
un ticket aleatorio, guarda solo su hash en `feed_tickets` con una vida de 30 segundos y lo
devuelve junto con la URL del stream. El navegador abre
`https://melchort.me/feed/stream?ticket=...` directo contra Nginx, y master marca el ticket como
usado con un UPDATE condicional, de modo que si se presenta dos veces o en las dos réplicas a la
vez solo una conexión pasa. Nginx agrega en esa única ruta el CORS que en las demás pone el
gateway, desactiva el buffering y limita los intentos por IP. El stream dura a lo más 15 minutos
y termina con un aviso `session-expired`, y para seguir el panel debe pedir otro ticket con su
JWT, lo que hace que un token vencido deje de recibir eventos dentro de ese plazo.

El `id` de cada evento SSE es el cursor completo, con la última posición emitida de cada fuente
(por ejemplo `mk:12,ob:45,ml:3,wl:67,sg:8,al:2`). Al reconectarse, el stream sigue desde esa
posición en cada tabla. Como los `id` salen de una secuencia, puede aparecer un hueco que todavía
no hace commit o uno que nunca se va a llenar (rollback o `ON CONFLICT DO NOTHING`, que la outbox
y wallet_events usan siempre). Por eso una fila que viene justo después de la anterior se emite
de inmediato, y una que viene después de un hueco espera hasta tener 3 segundos de antigüedad,
momento en que el hueco se da por definitivo. Cada lectura abre una sesión corta, así un stream
abierto no retiene una conexión del pool.

Las alertas llegan por un webhook de New Relic a `POST /internal/alerts`, protegido con un token
compartido, y quedan en la tabla `alerts`, que el feed lee igual que las demás. Es la única ruta
de `/internal/` que Nginx deja pasar.

## Consecuencias y tradeoffs

Se gana un feed que no necesita cambios en AWS ni escribe nada en el camino del mercado. Si el
feed falla, el nodo sigue operando igual, y reconectarse no pierde eventos porque la historia ya
está en las tablas.

Se paga con latencia, que es de hasta un segundo por el intervalo de lectura y de hasta tres
más cuando hay un hueco en una tabla. Cada stream abierto hace alrededor de diez consultas por
segundo, todas sobre claves primarias, y por eso hay un tope de 20 streams por réplica. Una transacción que
tarde más de 3 segundos entre tomar su `id` y hacer commit puede quedar fuera del feed (no de su
tabla), un riesgo que se acepta porque las transacciones del nodo duran milisegundos y la regla
de la saga es guardar el task token antes de llamar a la wallet. El orden es exacto dentro de
cada fuente y aproximado por tiempo entre fuentes.

También quedan dos excepciones explícitas a reglas del grupo. El CORS de `/feed/stream` lo pone
Nginx y no API Gateway, y una ruta de la API queda fuera del gateway y de su throttling, que en
su lugar es un `limit_req` por IP en Nginx. Las dos están acotadas a una sola ruta y documentadas
en `deploy/nginx/energyshark-tls.conf`.

## Post-mortem (después de la demo)

Pendiente.
