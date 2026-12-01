# Contrato de las tareas de la saga (I1)

> Propuesta del Rol 1; el Rol 2 la ajusta en su ADR de AD7.

Infraestructura: `infra/live/saga.tf` y las plantillas `infra/live/asl/saga-vendedor.asl.json` y
`saga-comprador.asl.json`. Se activa con `saga_enabled = true` en Terraform (cuando exista
`saga/tareas/*`). Los ARN de las máquinas salen como `saga_vendedor_arn` y `saga_comprador_arn`.

## Convenciones

- Una Lambda por tarea: `energyshark-saga-<nombre-con-guiones>`, módulo `saga/tareas/<nombre>.py`,
  handler `tareas.<nombre>.handler` (`handler(event, context)`).
- **Entrada uniforme**: `{"rol": "vendedor" | "comprador", "estado": {...}}`, donde `estado` es el
  estado completo de la ejecución (payload inicial más lo que acumularon los pasos anteriores, ver
  "Estado acumulado"). Las tareas callback reciben además `"taskToken"`.
- **Tarea callback** (`lambda:invoke.waitForTaskToken`): guarda el `taskToken` vía master
  (`/internal/...`) **antes** de llamar a la wallet y retorna sin esperar. La ejecución queda
  detenida hasta que el consumidor (Rol 3) llame `SendTaskSuccess` o `SendTaskFailure`. El retorno
  de la Lambda se ignora.
- **Tarea normal** (`lambda:invoke`): el retorno se guarda en el estado en la ruta indicada.
- El nombre de la ejecución es el idpk del mensaje que la inicia (idempotencia del inicio).
- Todo estado que espera lleva timeout; todo swap termina en un terminal explícito.

## Tareas

| Nombre lógico | Función | Módulo | Usa | Tipo | Entrada (`estado` relevante) | Salida |
|---|---|---|---|---|---|---|
| proponer | `energyshark-saga-proponer` | `saga/tareas/proponer.py` | vendedor | callback | `bidIdpk, offerId, comprador, give, take, closesAt`; `POST /swaps` con `Idempotency-Key` derivada de `bidIdpk` | callback `swap-proposed` -> `{swapId, swapToken, expiresAt}`; `swap-rejected` -> Failure `SwapRechazado` |
| avisar | `energyshark-saga-avisar` | `saga/tareas/avisar.py` | vendedor | normal | `propuesta.{swapId, swapToken, expiresAt}`, `comprador`, `offerId` | `{publicado: bool, esperaCierreSegundos: int}` (= expiresAt - ahora + 60, mínimo 60). Publica `bid-accepted` al comprador |
| esperar_cierre | `energyshark-saga-esperar-cierre` | `saga/tareas/esperar_cierre.py` | vendedor | callback | `propuesta.swapId` | solo guarda el token vía master; el callback trae `{evento: "swap-settled" \| "swap-expired" \| "swap-cancelled", ...}` |
| reconciliar | `energyshark-saga-reconciliar` | `saga/tareas/reconciliar.py` | ambos | normal | vendedor: `propuesta.swapId` (puede faltar si Proponer venció: buscar por llave de idempotencia/`bidIdpk`); comprador: `swapId` | `{status: "settled" \| "proposed" \| "expired" \| "cancelled" \| "rejected"}` (`GET /swaps/{swapId}`) |
| cancelar | `energyshark-saga-cancelar` | `saga/tareas/cancelar.py` | vendedor | normal | `propuesta.swapId` | `{cancelado: bool}` (`POST /swaps/{id}/cancel`; si ya no está `proposed`, `false`, sin error) |
| compensar | `energyshark-saga-compensar` | `saga/tareas/compensar.py` | vendedor | normal | `bidIdpk, offerId`, `error` (si vino de un Catch) | `{liberado: bool, offerActualizada: bool}`: libera la reserva local vía master y publica `offer-updated`. Idempotente |
| registrar | `energyshark-saga-registrar` | `saga/tareas/registrar.py` | ambos | normal | estado completo | `{registrado: true}`: anota el resultado en master (consume la reserva si es vendedor) |
| verificar | `energyshark-saga-verificar` | `saga/tareas/verificar.py` | comprador | normal | `swapToken, vendedor` | `{valido: true}` o lanza `TokenInvalido` (firma contra JWKS) |
| revisar_plazo | `energyshark-saga-revisar-plazo` | `saga/tareas/revisar_plazo.py` | comprador | normal | `expiresAt, closesAt` | `{alcanza: bool}` (no lanza; ver decisión abajo) |
| aceptar | `energyshark-saga-aceptar` | `saga/tareas/aceptar.py` | comprador | callback | `swapId, swapToken, bidAcceptedIdpk`; `POST /swaps/{id}/accept` | callback `swap-settled` -> `{evento: "swap-settled"}`; `swap-rejected` -> Failure `SwapRechazado` |
| avisar_rechazo | `energyshark-saga-avisar-rechazo` | `saga/tareas/avisar_rechazo.py` | comprador | normal | `error` (si vino de un Catch), `plazo`, `reconciliacion` | `{avisado: true}`: avisa a la estrategia (resultado normal, no error) |

`esperar_cierre` es una tarea adicional a las diez del enunciado: `waitForTaskToken` exige una
Lambda que reciba el token, y el timeout de la espera depende de lo que devuelve `avisar`.

## Payload de entrada de cada máquina

Ejecución nombrada con el idpk del mensaje que la inicia.

```json
// vendedor (nombre = bidIdpk)
{
  "bidIdpk": "string",
  "cycleId": "string",
  "offerId": "string",
  "comprador": "string",
  "give": {"asset": "string", "amount": 0},
  "take": {"asset": "string", "amount": 0},
  "closesAt": "string (ISO 8601)"
}

// comprador (nombre = bidAcceptedIdpk)
{
  "bidAcceptedIdpk": "string",
  "cycleId": "string",
  "offerId": "string",
  "vendedor": "string",
  "swapId": "string",
  "swapToken": "string (JWT)",
  "expiresAt": "string (ISO 8601)",
  "closesAt": "string (ISO 8601)"
}
```

`give`/`take` siguen la forma de `bid` del contrato de mercado; si difiere, manda `contratos/`.

## Estado acumulado (rutas que escribe el ASL)

Vendedor: `$.propuesta`, `$.aviso`, `$.cierre`, `$.reconciliacion`, `$.cancelacion`,
`$.compensacion`, `$.registro`, `$.error`. Comprador: `$.verificacion`, `$.plazo`, `$.aceptacion`,
`$.reconciliacion`, `$.registro`, `$.rechazo`, `$.error`. Los Catch dejan en `$.error` el objeto
`{Error, Cause}`; en `compensar` y `avisar_rechazo` sirve como motivo.

## Callbacks del consumidor (Rol 3)

| Espera | Evento | Llamada |
|---|---|---|
| Proponer | `swap-proposed` | `SendTaskSuccess` con `{swapId, swapToken, expiresAt}` |
| Proponer / Aceptar | `swap-rejected` | `SendTaskFailure(error="SwapRechazado", cause=<código de la wallet>)` |
| EsperarCierre | `swap-settled` / `swap-expired` / `swap-cancelled` | `SendTaskSuccess` con `{evento: "<tipo del evento>", ...}` |
| Aceptar | `swap-settled` | `SendTaskSuccess` con `{evento: "swap-settled"}` |

Si el token ya no es válido (`TaskTimedOut`, `InvalidToken`), el gateway lo trata como
`TokenVencido` y no reintenta.

## Errores que lanzan las tareas

Excepción Python con el nombre de la clase = `errorType` en Lambda = nombre de error en el ASL.

| Error | Cuándo | ASL |
|---|---|---|
| `WalletReintentable` | 429, 502, 503, 504. En 429 la tarea duerme `Retry-After` (acotado, p. ej. a 10 s) antes de lanzar y reusa la misma llave | Retry: 2 s, x2, 4 intentos, jitter FULL, máx. 30 s |
| `WalletBug` | 422 `IDEMPOTENCY_MISMATCH` | sin reintento; vendedor -> Compensar, comprador -> Fallo |
| `WalletNoAutorizado` | 401, 404 | sin reintento; igual que `WalletBug` |
| `SwapRechazado` | error del callback (`cause` = código de la wallet) | vendedor -> Compensar; comprador -> AvisarRechazo |
| `TokenInvalido` | `verificar`: firma inválida o token mal formado | comprador -> AvisarRechazo |

**Decisión sobre el plazo**: `revisar_plazo` devuelve `{alcanza: false}` en vez de lanzar
`SinPlazo`; el ASL lo decide con un Choice (`EvaluarPlazo`). No existe `SinPlazo` como error.

Errores de la plataforma Lambda (`Lambda.ServiceException`, `Lambda.AWSLambdaException`,
`Lambda.SdkClientException`, `Lambda.TooManyRequestsException`) se reintentan 3 veces (1 s, x2).
Los reintentos están acotados por el límite de 120 escrituras/min de la wallet. Cada tarea que
escribe en la wallet usa siempre la misma `Idempotency-Key` en sus reintentos.

## Variables de entorno (las define Terraform)

`WALLET_BASE_URL`, `WALLET_API_KEY_SECRET_ARN`, `MASTER_INTERNAL_URL`,
`SAGA_INTERNAL_TOKEN_SECRET_ARN`, `BROKER_SECRET_ARN`, `CITY_CODE` (`TAL`). Los `*_ARN` apuntan a
Secrets Manager (`energyshark/wallet-api-key`, `energyshark/saga-internal-token`,
`energyshark/broker-city`); la tarea los lee con `GetSecretValue` y los cachea en el contenedor.
Los dos secretos nuevos nacen vacíos: el grupo carga el valor con `put-secret-value`.

## Despliegue

- Un solo paquete con todo `saga/` (sin `smoke/`); las tareas comparten código en `saga/comun/`.
- Dependencias en `saga/requirements.txt`, publicadas como Lambda Layer `energyshark-saga-deps`: el
  CI corre `pip install -r saga/requirements.txt -t infra/live/build/layer/python` antes de aplicar.
- Se activa con `saga_enabled = true`. Cada tarea: Python 3.12, timeout 30 s, 256 MB.
- Una máquina Standard por rol (`energyshark-saga-vendedor`, `energyshark-saga-comprador`),
  timeout global 1800 s. Si vence el global, la ejecución falla con `States.Timeout` (red de
  seguridad; los timeouts por estado son menores).

## Máquinas

### Vendedor

```
Proponer --ok--> Avisar --> EsperarCierre --> EvaluarCierre --swap-settled--> Registrar --> [Liquidado]
   |                |            |                 |otro evento
   |timeout         |error       |timeout/error    v
   +--------+-------+------------+-----> Reconciliar --settled--> Registrar
   |        |                                |proposed --> Cancelar --> Compensar
   |SwapRechazado/Bug/NoAutorizado/ALL       |otro estado ---------------^
   +------------------------------------> Compensar --> [Compensado]
                                              |error al compensar
                                              v
                                           [Fallo]  (Fail; tambien si falla Registrar)
```

### Comprador

```
Verificar --> RevisarPlazo --> EvaluarPlazo --alcanza--> Aceptar --ok--> Registrar --> [Liquidado]
   |TokenInvalido                  |no alcanza            |timeout --> Reconciliar --settled--> Registrar
   |SwapRechazado                  v                      |SwapRechazado          |otro estado
   +--------------------------> AvisarRechazo <-----------+-----------------------+
                                   |
                                   v
                              [Rechazado]      Bug/NoAutorizado/ALL en cualquier paso --> [Fallo]
```

Reglas de diseño: en el vendedor todo camino que no liquida pasa por Compensar (libera la reserva
y publica `offer-updated`); un rechazo del comprador (SWAP_NOT_PROPOSED, SWAP_EXPIRED,
INSUFFICIENT_ASSET, MARKET_CLOSED) es resultado normal y termina en `Rechazado`, no en `Fallo`.
`Fallo` queda para bugs del contrato (`WalletBug`, `WalletNoAutorizado`) y fallos al compensar,
registrar o avisar.
