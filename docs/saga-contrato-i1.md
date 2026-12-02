# Mapeo infraestructura <-> código de la saga (I1)

> **Superado por el [ADR 0007](adr/0007-saga-orquestada.md) y el código del Rol 2**
> (`master/app/saga/`, `master/app/wallet/`). La propuesta original de este documento (una Lambda
> por tarea en `saga/tareas/*`, secretos del token interno y del broker) ya no aplica. Aquí queda
> solo lo que efectivamente despliega `infra/live` y cómo se conecta con ese código.

## Qué se despliega

- **Una Lambda**, `energyshark-saga-tareas` (Python 3.12, 512 MB, 30 s), handler
  `saga_handler.handler`. El zip trae `app/` (copia de `master/app` sin `migrations` ni
  `routers`) y el wrapper `infra/live/lambda/saga_handler.py`; las dependencias van en el layer
  `energyshark-saga-deps` (httpx y PyJWT con cryptography, `infra/live/saga-layer-requirements.txt`).
  `scripts/build_saga_lambda.sh` arma ambos antes del `apply` (lo corre el CI).
- **Wrapper** (`saga_handler.py`, del lado de infra): en el cold start
  lee el valor de `energyshark/wallet-api-key` con `WALLET_API_KEY_SECRET_ARN` y lo expone como
  `WALLET_API_KEY`; igual con `energyshark/saga-internal-token`
  (`SAGA_INTERNAL_TOKEN_SECRET_ARN` -> `SAGA_MASTER_TOKEN`). Luego delega en
  `app.saga.lambda_handler.handler`. Además aplana el evento del ASL
  (ver "Evento").
- **Dos máquinas Standard**: `energyshark-saga-vendedor` y `energyshark-saga-comprador`
  (`infra/live/asl/saga-*.asl.json`, ARN de la Lambda por `templatefile`). Logging a CloudWatch
  (`level = ERROR`, sin datos de ejecución, para no escribir tokens en los logs).
- Todo detrás de `saga_enabled` (`false` por defecto). Los secretos `energyshark/saga-internal-token`
  y `energyshark/broker-city`: el primero guarda el token bearer de master (ADR 0010, ver
  "Conectividad Lambda -> master"); `broker-city` sigue siendo un contenedor vacío, sin uso.

### Variables de entorno de la Lambda (las define Terraform)

| Variable | Origen | Quién la lee |
|---|---|---|
| `WALLET_BASE_URL` | variable Terraform `wallet_base_url` (con `/v1`) | `app.saga.lambda_handler` |
| `SAGA_MASTER_URL` | variable Terraform `saga_master_url` (base de `/internal/saga/`) | `app.saga.lambda_handler` |
| `WALLET_API_KEY_SECRET_ARN` | ARN del secreto `energyshark/wallet-api-key` | el wrapper |
| `WALLET_API_KEY` | la fija el wrapper en runtime (nunca en la configuración) | `app.saga.lambda_handler` |
| `SAGA_INTERNAL_TOKEN_SECRET_ARN` | ARN del secreto `energyshark/saga-internal-token` | el wrapper |
| `SAGA_MASTER_TOKEN` | la fija el wrapper en runtime; va como `Authorization: Bearer` a master | `app.saga.lambda_handler` |

El rol de la Lambda (`energyshark-saga-tareas-lambda`, con el boundary `energyshark-boundary`) solo
puede escribir sus logs y hacer `secretsmanager:GetSecretValue` sobre los secretos de la wallet y
del token de master. `SAGA_MASTER_URL` es solo de la Lambda: no va en el `.env` de la EC2; lo que
sí va en ese `.env` es `SAGA_INTERNAL_TOKEN` (mismo valor que el secreto).

### Conectividad Lambda -> master (resuelta por ADR 0010)

La Lambda llama a `https://melchort.me/internal/saga/*` (`saga_master_url`). Nginx
(`energyshark-tls.conf`) expone solo ese prefijo con `location ^~ /internal/saga/`, que gana a
`location /internal/` (404). Master exige `Authorization: Bearer <SAGA_INTERNAL_TOKEN>` en todo el
router: sin token o con uno distinto responde 401, y si `SAGA_INTERNAL_TOKEN` está vacío en master
responde 503. Connector, que llama a `POST /internal/saga/start/{id}` por la red de Docker, manda
el mismo token (misma variable del `.env` compartido). El archivo sin TLS (`energyshark.conf`) no
expone la ruta. Cómo cargar el token: `infra/README.md`, "Encender la saga".

## Evento y tareas

El ASL invoca la Lambda con
`{"task": "<Tarea>", "event": <estado de la ejecución>, "taskToken": ..., "overrides": {...}}` y el
wrapper lo convierte en el evento plano que espera el Rol 2 (`{**estado, **overrides, "task",
"taskToken"}`). `taskToken` solo viaja a las tareas con callback. El estado de la ejecución es el
payload de `reserve` (campos `version`, `idpk`, `role` = `seller`/`buyer`, `cycleId`, `closesAt`,
`operationKeys`, `expiresAt`, `give`/`take`, etc.), más pocas claves que agrega el ASL con
`ResultPath` (`propuesta`, `swapId`, `reconciliacion`, `plazo`, `aceptacion`, `error`).

| Tarea (`task`) | Usa | Callback | Qué hace (código del Rol 2) | El ASL guarda |
|---|---|---|---|---|
| `Reservar` | ambos | no | `POST reserve`: adopta la reserva (idempotente; master ya la creó al encolar el inicio) | nada |
| `Proponer` | vendedor | **sí** | permiso de rate, guarda el token en `POST tokens`, `propose_swap` con la clave estable | la salida del callback en `$.propuesta` |
| `Avisar` | vendedor | no | `POST notify`: encola `bid-accepted` desde el `swap-proposed` persistido | nada |
| `Verificar` | comprador | no | firma ES256 del `swapToken` y términos contra el bid (`SagaInvalidToken`) | nada |
| `RevisarPlazo` | comprador | no | `ready` / `too_late` según `min(expiresAt, closesAt)` | `$.plazo.status` |
| `Aceptar` | comprador | **sí** | permiso, token en `POST tokens`, `accept_swap` | la salida del callback en `$.aceptacion` |
| `Reconciliar` | ambos | no | `GET /swaps/{swapId}` (permiso de lectura); registra la observación | `$.reconciliacion.status` |
| `Cancelar` | vendedor | no | `cancel_swap` (un rechazo `SWAP_NOT_PROPOSED` no es error) | `$.cancelacion.status` |
| `Compensar` | vendedor | no | libera la reserva solo con evidencia terminal de la wallet; 409 si falta | `$.compensacion.status` |
| `Resultado` | ambos | no | `POST result` (`settled` exige el evento o la observación oficial; `rejected` marca el bid del comprador) | nada |
| `Transicion` | ambos | no | registra una transición (lo usa `RegistrarFallo`) | nada |

`Proponer` y `Aceptar` son las únicas con `waitForTaskToken`; la Lambda retorna sin esperar y la
ejecución sigue cuando el relay del Rol 3 llama `SendTaskSuccess`/`SendTaskFailure`. El ASL no
depende de la forma de la salida del callback, salvo que la de `Proponer` incluya `swapId`
(ver pendientes).

### Reintentos y errores

El nombre de la clase Python es el `ErrorEquals` del ASL.

| Error | Tratamiento en el ASL |
|---|---|
| `SagaWalletTransient`, `SagaTransportError` (5xx, red) | Retry: 2 s, x2, 4 intentos, máx. 30 s, jitter FULL |
| `SagaRateLimited` (429 o permiso denegado; el mensaje trae `retryAfterSeconds`) | Retry: 5 s, x1.5, 6 intentos, máx. 30 s, jitter FULL (la tarea no duerme) |
| `HTTPStatusError` (master respondió 409/5xx; p. ej. `Compensar` sin evidencia aún, `Avisar` sin `swap-proposed`) | Retry solo en `Reservar`, `Avisar`, `Resultado`, `Compensar`: 3 s, x1.5, 6 intentos |
| `Lambda.ServiceException`, `AWSLambdaException`, `SdkClientException`, `TooManyRequestsException` | Retry: 1 s, x2, 3 intentos |
| `SagaInvalidToken` (comprador, `Verificar`) | Catch -> `RechazarTokenInvalido` (rechazo normal) |
| `SagaUnauthorized`, `SagaNotFound`, `SagaIdempotencyMismatch`, `SagaMalformedRequest`, `SagaContractError` | sin Retry; Catch `States.ALL` al destino del paso (compensar / reconciliar / `Fallo`) |
| `States.Timeout` | ver "Plazos" |

Las reejecuciones nunca generan claves nuevas: `operationKeys` viaja en el estado.

## Flujo del vendedor

```
Reservar -> Proponer(callback, 60 s) -> FijarSwapId -> Avisar -> EsperarCierre(Wait 60 s)
   -> Reconciliar -> settled -> Resultado(settled) -> [Liquidado]
                  -> proposed -> Cancelar -> ReconciliarTrasCancelar -> EvaluarFinal
                  -> accepted -> Wait 15 s -> ReconciliarFinal -> EvaluarFinal
                  -> cancelled | expired | rejected -> Compensar -> [Compensado]
EvaluarFinal: settled -> Resultado; cancelled|expired|rejected -> Compensar; otro -> RegistrarFallo
Proponer: Timeout o cualquier error -> Compensar. Avisar con error -> Cancelar.
Cualquier otro error, o Compensar/Resultado agotando reintentos -> RegistrarFallo -> [Fallo]
```

## Flujo del comprador

```
Reservar -> Verificar -> RevisarPlazo -> EvaluarPlazo -> ready -> Aceptar(callback, 90 s)
   -> Reconciliar (también si Aceptar falló o venció) -> settled -> Resultado(settled) -> [Liquidado]
      -> accepted -> Wait 15 s -> ReconciliarFinal -> settled | cancelled|expired|rejected
      -> proposed | cancelled | expired | rejected -> Resultado(rejected) -> [Rechazado]
Verificar con SagaInvalidToken -> Resultado(rejected, TOKEN_INVALIDO) -> [Rechazado]
RevisarPlazo too_late -> Resultado(rejected, SIN_PLAZO) -> [Rechazado]
Sin resolver (accepted tras ReconciliarFinal) u otros errores -> RegistrarFallo -> [Fallo]
```

`Liquidado`, `Compensado` y `Rechazado` son `Succeed` (resultados normales); `Fallo` es `Fail`
y marca lo que requiere revisión manual (reserva posiblemente retenida o swap sin resolver).
`Reconciliar` es siempre la fuente de verdad del resultado: ni un `SendTaskSuccess` ni el retorno
de una Lambda deciden por sí solos (ADR 0007).

## Plazos (nada queda sin plazo)

- Máquinas: `TimeoutSeconds = 600`. Tareas normales: 40 s (la Lambda corta a los 30 s).
- `Proponer`: 60 s. El payload de `reserve` fija `expiresAt = min(inicio + 55 s, closesAt)` y la
  tarea rechaza `expiresAt` a más de 60 s, así que a los 60 s el swap ya no puede estar vigente.
  Vencido -> `Compensar` (que espera la evidencia terminal reintentando).
- Espera del cierre del vendedor: `Wait` de 60 s = `expiresAt + 5 s` con `expiresAt = inicio + 55 s`,
  y luego `Reconciliar`. **No usa callback** (ver pendientes): el ASL no puede sumar 5 s a un
  timestamp dinámico y ninguna tarea del Rol 2 registra un token para esa espera.
- `Aceptar`: 90 s (el swap del comprador vive a lo más hasta `closesAt`). Vencido -> `Reconciliar`.
- Sin `HeartbeatSeconds`: requeriría que el relay envíe `SendTaskHeartbeat`, y no está acordado.

## Pendientes (requieren Rol 2, Rol 3 o bootstrap)

1. ~~Conectividad Lambda -> master~~ **Resuelta por ADR 0010** (Nginx `^~ /internal/saga/` + token
   bearer; ver "Conectividad Lambda -> master"). Queda cargar el token antes de encender.
2. ~~`POST /internal/saga/tokens`~~ ya existe en `master/app/saga/router.py` (relay y callbacks del
   Rol 3).
3. **Forma del callback (Rol 3).** `Proponer` debe reanudar con `SendTaskSuccess` cuya salida incluya
   `swapId` (el ASL lo sube a `$.swapId` para `Cancelar` y `Reconciliar`); si falta, el paso falla y
   se compensa. `Aceptar` acepta cualquier salida (se reconcilia igual). Un `SendTaskFailure` en
   cualquiera de las dos lleva a reconciliar/compensar, no a `Fallo`. Si el Retry reinvoca la tarea,
   la Lambda vuelve a guardar el token recibido; el relay debe usar el último guardado.
4. **Seguimiento de la espera del vendedor (Rol 2/3, opcional).** Si se quiere cerrar apenas llegue
   `swap-settled` en lugar de esperar 60 s, hace falta una tarea que registre el token de esa espera
   (como `tokens`) y el callback correspondiente; entonces el `Wait` pasa a `waitForTaskToken` con
   `TimeoutSeconds` cercano a `expiresAt + 5 s`.
5. `Aceptar` devuelve `rejected/MARKET_CLOSED` sin guardar token cuando `closesAt` ya pasó; como el
   retorno de una tarea `waitForTaskToken` se ignora, esa ejecución espera hasta el timeout de 90 s
   (acotado por `RevisarPlazo`, que exige más de 5 s de margen).
6. `Proponer` exige `expiresAt <= ahora + 60 s`: el relay debe iniciar la ejecución en los segundos
   siguientes al `reserve`, o `SagaContractError` y compensación.
7. **Permisos del Rol 3:** el rol de la EC2 ya tiene `states:StartExecution` sobre
   `stateMachine:energyshark-*`, `DescribeExecution` y `SendTaskSuccess/Failure/Heartbeat`
   (`infra/bootstrap/ec2_saga.tf`, `attach_ec2_saga_policy = true`); no hace falta cambiar
   `bootstrap`. `SAGA_VENDEDOR_ARN` y `SAGA_COMPRADOR_ARN` (salidas de `live` con la saga
   encendida) van en el `.env`, **pero el código mergeado todavía no las lee**: el relay del Rol 3
   corre en master (`app.saga.relay.start_outbox`, llamado por connector vía
   `POST /internal/saga/start/{id}`) y obtiene el adaptador con `SAGA_GATEWAY_FACTORY`
   (`app/saga/gateway.py`, interfaz async con `machine = seller|buyer`), del que no existe una
   implementación real; `connector/saga_gateway.py` (`Boto3SagaGateway`, síncrono y por ARN) no
   está conectado a ese puerto. Falta el adaptador que traduzca `seller`/`buyer` a
   `vendedor`/`comprador` (ARN) y use `AWS_REGION`; master tampoco incluye boto3.
8. **Costo:** esta máquina hace unas 10 transiciones por swap sin contar reintentos (ADR 0007
   estimó 12); medir antes de encender, con el budget de `live/budget.tf`.
