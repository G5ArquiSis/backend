# Contratos E3 v1 — ROL 2

I1: tareas `handler(event) -> JSON` asíncronas en app.saga.tasks; adaptador Lambda
síncrono `app.saga.lambda_handler.handler(event, context)`. `task` enum:
Reservar, Proponer, Avisar, Verificar, RevisarPlazo, Aceptar, Reconciliar,
Cancelar, Compensar, Resultado, Transicion.
Input común: version=1, task, idpk (UUID iniciador = nombre de ejecución),
cycleId, role=seller|buyer, closesAt ISO UTC. `operationKeys`: propose/accept/cancel
UUID persistidos; reintentos preservan todo el input. Proponer: give/take,
expiresAt <= now+60, memo. Avisar: mensaje bid-accepted completo y buyerCity.
Verificar: swapToken, swapId, seller, quantity, amount, offerId.
RevisarPlazo: expiresAt, minimumRemainingSeconds (configuración medida, default 5).
Callback: taskToken y callbackKey=data.idpk para propuesta/accept; swapId para
esperar cierre. La tarea registra token mediante I3 del rol 3 antes del HTTP.
Respuesta: copia del input + result; result.status (accepted/proposed/settled/
expired/cancelled/rejected/ready/too_late), lastEvent si viene de wallet.
`accepted` HTTP no es liquidación. Ninguna tarea modifica el ledger.
Errores Retry: SagaRateLimited (retryAfterSeconds), SagaWalletTransient,
SagaTransportError. Catch sin retry: SagaUnauthorized, SagaNotFound,
SagaIdempotencyMismatch, SagaMalformedRequest, SagaInvalidToken,
SagaContractError. SWAP_NOT_PROPOSED y rechazos de negocio regresan status=rejected,
reason y demandCovered=false; no se tratan como errores técnicos.
429 conserva clave y expone Retry-After: ASL debe usar Wait SecondsPath (no solo
Retry fijo). 5xx y transporte: backoff limitado; después Reconciliar. 401/404/422
no se reintentan. Máximo recomendado 4 intentos por tarea. El rol 1 define ASL.

I3 ROL2 endpoints internos (solo red privada; bloquear /internal en Nginx):
POST /internal/saga/reserve: {idpk, bidIdpk, cycleId, role:seller}; adopta reserva
E2 ya aceptada sin descontar dos veces. Se rechaza si el bid no está reservado.
POST /internal/saga/compensate: {idpk, status:cancelled|expired|rejected, reason?};
requiere evidencia terminal persistida, libera remaining y encola actualización.
POST /internal/saga/result: {idpk,status:settled|rejected|compensated,reason?,swapId?};
registra resultado y notifica demanda no cubierta del comprador.
POST /internal/saga/transition: {idpk, cycleId, role, state, terminal, swapId?, eventId};
eventId estable por transición lógica. Idempotente; conflictos devuelven 409.
POST /internal/saga/rate-permit: {kind:read|write}; devuelve granted/retryAfterSeconds.
GET /internal/saga/signals?now=ISO: conteos por ciclo, abiertos después de closesAt,
reservas retenidas y proporción de terminales antes de cierre.
I3 ROL3: POST /internal/saga/tokens con {executionId,operationKey?,swapId?,taskToken,
expiresAt}; persistencia y callback del rol 3, no de ROL2. Debe confirmar guardado
antes de que la Lambda continúe. POST /internal/saga/start es contrato del rol 3,
no se implementa como un StartExecution directo en ROL2.

I4 tabla saga_transitions: id bigint monótono, event_id único, idpk, cycle_id, role,
state, terminal, swap_id nullable, ts timestamptz. El feed del rol 4 la lee, no escribe.
No contiene tokens, claves de API ni JWT. SagaRun almacena reserva y resultado.
Flag: SAGA_ENABLED=false por defecto. Rol 3 debe escribir start-execution junto
con la reserva y llamar a la fábrica de input del rol 2. Activarlo solo con ASL,
relay y callbacks integrados; las tareas están disponibles para tests sin AWS.

### Precisiones del contrato implementado
Todos los comandos I3 salvo rate-permit requieren idpk, cycleId y role.
Reservar devuelve el input durable; el orquestador debe agregar task y taskToken
sin cambiar operationKeys ni expiresAt. Resultado/Compensar reciben status;
Transicion recibe state, terminal y eventId. /notify recibe el comando común y
obtiene los términos del evento swap-proposed persistido, no del caller.
POST /observation guarda una respuesta wallet observada (campo observation) en
SagaRun para reconciliar/compensar aunque se haya perdido el evento AMQP. Este
registro no aplica el ledger ni acredita liquidación AD5.
Cada salida conserva input + result: ASL debe copiar result.swapId y expiresAt
al contexto antes del siguiente estado. 200 de escritura con lastEvent continúa
por status, 202 pasa a espera callback. No invocar Proponer tras su expiresAt.
Para EsperarCierre: registrar token por swapId ANTES de Avisar, y timeout dinámico
expiresAt+5s; si el evento ya existe, el rol 3 debe completar inmediatamente.
Los errores técnicos de master 409 requieren consultar el resultado persistido,
no reintentar en bucle. El idpk de execution/start es UUID del mensaje iniciador.
El outbox E3 usa exchange='saga', routing_key=seller|buyer y type=start-execution;
el rol 3 debe interceptarlo: nunca publicarlo a RabbitMQ como mensaje de mercado.

Proponer reejecutado conserva el expiresAt original incluso si ya pasó: permite
recuperar 200 de una operación previamente aceptada con respuesta perdida. No
reemplazar expiresAt ni la clave para "arreglar" una expiración; un 422 se captura
sin retry y se reconcilia según la operación observada. El input se genera cerca
del inicio y no debe dejarse en cola más de su plazo.
Las tareas registran entered/completed y errores técnicos en saga_transitions.
ROL3 añade las transiciones Timeout de esperas y los estados de callback.

SagaRateLimited.errorMessage contiene JSON `{"retryAfterSeconds": N}` (entero,
redondeado hacia arriba). Lambda encapsula esto en Cause.errorMessage: en ASL,
un Pass decodifica Cause con States.StringToJson y otro decodifica errorMessage;
el Wait usa SecondsPath a retryAfterSeconds. Se mantiene la MISMA operación.
Resultado settled puede confirmarse por swap-settled persistido O una observación
GET oficial settled: así la ejecución termina aunque el evento AMQP se pierda.
Esto no sintetiza un evento de ledger; AD5 recupera el saldo por reconciliación.
El presupuesto distribuido del ROL2 es 60 writes/150 reads por minuto. El rol 1
coordina concurrencia/cupos con los clientes E2 y la reconciliación; el permiso no
mide clientes externos que no lo soliciten, por lo que no certifica el agregado
por ciudad hasta que todos los escritores usen el mismo control.
Avisar devuelve status=queued: confirma outbox durable, no publicación AMQP.
Cancelar con 202 pasa a Reconciliar con espera acotada, no a Compensar directo.
Cada tarea tiene salida result; los estados terminales no deben inferirse del
éxito técnico de una Lambda ni del status=accepted de HTTP.
Compensación tras lastOfferAt: corrige el remaining local y registra la transición,
pero no publica una actualización fuera de la ventana v3. El cierre retira la oferta.
reservationsAtClose mide reservas locales que no tenían resultado terminal al
instante closesAt (incluye las liberadas tarde); no es solamente el conteo actual.

## ROL3: implementación de I2 y reanudación

Puerto async en app.saga.gateway.SagaGateway. ROL1 entrega un objeto con async
start(machine,name,input), resume(token,output), fail(token,error); si usa boto3
síncrono, ejecutarlo fuera del event loop (p.ej. asyncio.to_thread).
SAGA_GATEWAY_FACTORY=paquete.modulo:factory configura el adaptador por proceso.
No se configura un fake por defecto: sin factory, el inicio responde 503 y la
outbox queda pendiente. ExecutionAlreadyExists debe distinguir input idéntico
(reenvío normal) de input diferente (error permanente); nunca regenerar input.
TokenClosed es solo un token confirmado como ya cerrado/vencido por el proveedor;
no convertir errores de red/autorización/servicio en TokenClosed.

POST /internal/saga/start/{outbox_id} inicia la fila durable, valida name=idpk y
confirma sent_at solo tras respuesta. Lo llama connector, no el handler del bid.
POST /internal/saga/tokens implementado: executionId, taskToken, expiresAt y
operationKey o swapId. Busca eventos ya persistidos al registrarse; para el cierre
la llave es swapId (swap-expired no tiene data.idpk). Devuelve callbackId, nunca token.
El claim de outbox dispara el worker de callbacks; sus reintentos usan lease de
20s y backoff hasta30s, con 8 intentos máximos. Después queda failed durable y
requiere diagnóstico de operador; no se descarta el registro. No activar flag
sin garantizar Wait/Timeout de ASL y disponibilidad del adaptador.
GET /internal/saga/callback-signals: cantidades waiting/pending/delivered/failed/
timed_out/closed, sin datos sensibles. GET /internal/saga/relay-signals: backlog y
edad de la fila pendiente más antigua.
POST/GET /internal/transport-state: feed=city|market|observer, connected, lastSeen,
lastProcessed. Consumer reporta conexión y latido cada10s; interpretar connected
junto a heartbeatAgeSeconds (un proceso muerto no puede reportar desconexión).

Callbacks se entregan después del commit AD5. El output mantiene input+result y
agrega swapId; proposed incorpora swapToken/expiresAt. Un rechazo es una salida
normal result.status=rejected para que ASL decida compensar/reportar demanda,
no un fallo técnico SendTaskFailure. Timeout sin evento usa fail(SagaTimeout).
Un evento duplicado puede disparar un nuevo match pero no repite el ledger.
