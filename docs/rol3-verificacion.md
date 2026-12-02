# Entrega 3 — ROL3: implementación, auditoría y verificación

Fecha: 2026-11-30. Repositorio modificado: Desktop/Entrega 3/backend.
Se preservaron los cambios ROL2 previamente presentes, sin commits, PRs ni despliegue.
No se modificaron frontend ni los contratos JSON del ROL2 en esta tarea.

## Resultado ejecutado

- Suite completa con PostgreSQL 16 aislado, schemas oficiales v3.0.2 y del grupo: **619 passed, 15 skipped, 1 xfailed, 1 warning in 56.99s**.
- Pruebas focalizadas finales: **9 passed**, sin omisiones.
- Ruff de todo backend: aprobado. git diff --check: aprobado.
- Servidor Uvicorn real: startup/lifespan y esquema aprobados en base separada.
- HTTP: health 200, escritura/lectura de estado de transporte 200, señales relay/callback 200 y registro de token para ejecución desconocida 409 controlado.
- Caos local real con PostgreSQL y RabbitMQ: proceso writer terminó con código 23 después de commit; broker detenido/reiniciado; **0 mensajes perdidos**, idpk/msgId conservados, recuperación en **29.74 s**, backlog del cambio de prueba en cero y reporte dentro del plazo sintético de 120s.
- El script usa un writer/relay instrumentado sobre la tabla real de outbox. No equivale a detener EC2, a un mercado completo en producción ni a probar AWS Step Functions.
- Los 15 skips son pruebas heredadas de E1 ya desactivadas; el xfail previo cubre la propuesta retirada de E1. La advertencia AsyncMock en test_message_log es previa a ROL3.

## Matriz de cumplimiento

| Requerimiento ROL3 | Implementación | Archivos | Verificación | Estado |
|---|---|---|---|---|
| ADR-0008 / RDOC03 | Alternativas, alcance de outbox, garantía al menos una vez, leases, callbacks y medidas AD8 | docs/adr/0008-publicacion-outbox.md | Documento escrito antes del código ROL3; sin commits creados | Parcialmente cumplido: falta commit documental previo a implementación y revisión grupal |
| Auditar outbox y G04 | Reporte/ofertas/inicio en la misma transacción que el estado; envelopes estables | docs/auditoria-outbox-e3.md; outbox y hooks ROL2 reutilizados | Pruebas previas de rollback, reservas y outbox; inspección de puntos de commit | Cumplido localmente; despliegue integrado pendiente |
| Inicio por relay | Interceptar start-execution antes de AMQP, llamar puerto y confirmar solo al responder; serialización por fila | connector/consumer.py, master_client.py; saga/relay.py; saga/router.py | Inicio con respuesta perdida/repetición crea una sola ejecución en fake; error no confirma | Cumplido localmente |
| Puerto I2 | SagaGateway async, fake idempotente y factory configurable; sin boto3 | saga/gateway.py | Pruebas con fake y falla controlada | Cumplido; adaptador AWS corresponde a ROL1 |
| Tokens durables I3 | Registro privado por operationKey/swapId, hash como ID, validación de ejecución y reutilización | saga/callbacks.py, saga/router.py, main.py | Callback temprano y tardío; expiración sin data.idpk | Cumplido |
| Reanudación tras AD5 | Match después del commit, entrega pendiente durable y worker con sesiones propias; recuperación por polling | routers/internal.py, saga/callbacks.py | Falla del gateway conserva entrega; retry recupera; no repite ledger | Cumplido localmente; SendTaskSuccess/Failure real depende de ROL1 |
| Reintentos, timeout y concurrencia | Lease20s, SKIP LOCKED, backoff hasta30s, máximo8 intentos y estado failed conservado; no pisar lease renovada | saga/callbacks.py | Errores, recuperación, timeout y deduplicación focalizados | Cumplido localmente |
| Logs correlacionables | ciclo/swap/idpk en ingreso, publicación, inicio y callback; ARN si gateway lo devuelve; sin tokens en logs | routers/internal.py, connector/consumer.py, saga/relay.py, callbacks.py | Inspección de logging y regresión | Cumplido para caminos nuevos/instrumentados; revisar agregación New Relic con ROL1/4 |
| Señales de outbox | Backlog y edad de fila pendiente más antigua | saga/relay.py; GET relay-signals | API HTTP real | Cumplido |
| Señales de consumidor | Conexión, latido y último mensaje procesado por feed city/market; interpretar frescura | saga/transport.py; connector/consumer.py; routers/internal.py | Escritura/lectura HTTP y regresión de consumidores | Cumplido localmente |
| Pruebas de caos AD8 | Writer muere tras commit, corte RabbitMQ, recuperación y misma identidad | scripts/chaos_outbox_e3.py | Evidencia JSON adjunta: 29.74s, cero pérdida en caso local | Parcialmente cumplido: falta repetir sobre stack completo/producción con el grupo |

## Decisiones y límites materiales

1. El relay se conserva en connector para AMQP. Para AWS, connector llama el endpoint privado de master; la lógica app.saga.relay invoca SagaGateway y confirma sent_at en su transacción. Esto evita acoplar el transporte pika a boto3 y conserva el puerto del reparto.
2. La entrega es al menos una vez. Un corte después de la aceptación externa y antes del commit local puede repetir publish/start/callback. El envelope, name=idpk y token permanecen estables; el adaptador debe reconocer repeticiones válidas.
3. AD5 no cambió: se aplica el ledger antes de preparar/entregar callbacks. Si el match posterior falla, el broker puede reenviar el mensaje; se deduplica y se vuelve a intentar el match.
4. El registro de tokens consulta eventos ya persistidos, evitando perder un evento que llegó antes del token. Para propuesta/accept se usa operationKey; para cierre se usa swapId, porque expired no tiene data.idpk y settled/cancelled pueden traer una clave ajena al vendedor.
5. Los tokens se guardan solo en saga_callbacks, accesible por red privada, no en transiciones, señales o logs. El feed ROL4 no debe leer esa columna.
6. Un rechazo wallet se devuelve como result.status=rejected: es un resultado de negocio para ASL, no necesariamente un SendTaskFailure técnico. Timeout sin evento usa fail(SagaTimeout).
7. Si el gateway permanece caído, tras8 intentos la entrega queda failed durable. No se borra ni se afirma que se entregó. Revisar callback-signals y AWS antes de rearmar una entrega; un token vencido necesita la ruta de reconciliación de ASL, no reintentos infinitos.
8. Connected debe interpretarse junto con heartbeatAgeSeconds. Si el proceso muere abruptamente no puede reportar disconnected. LastProcessed es el último mensaje persistido con éxito, no un contador de mensajes en broker.
9. Lease de outbox por defecto bajó de60 a20s para permitir recuperación en el objetivo AD8. El valor real del entorno debe coincidir; un .env antiguo puede sobrescribir el default.
10. El ADR se escribió antes del código de esta sesión, pero no hay commits nuevos. Hacer primero el commit del ADR y luego el de implementación. No se falsifican fechas ni historial.

## Dependencia con ROL1

Implementar el adaptador de SagaGateway e inyectarlo con:

```text
SAGA_GATEWAY_FACTORY=mi_paquete.mi_modulo:crear_gateway
```

La factory devuelve objeto con async start(machine,name,input), resume(token,output), fail(token,error).
Si usa boto3 síncrono, ejecutar llamadas fuera del event loop. Machine es seller o buyer;
ROL1 lo traduce a ARN de sus máquinas. ExecutionAlreadyExists con input idéntico es
reenvío normal; input diferente es un error. TokenClosed solo significa que el proveedor
confirma token cerrado/vencido; no convertir errores de red/IAM/servicio en esa clase.
Sin factory configurada, start responde503, no marca outbox enviada, y callbacks se
mantienen pendientes/reintentables hasta su límite. No hay fake habilitado por defecto.
Configurar ASL Standard, IAM mínimo, callbacks, timeouts y despliegue antes de encender
SAGA_ENABLED. La ronda de producción G03 y su evidencia AWS siguen pendientes.

## Integración con ROL2 y ROL4

ROL2: se reutilizan enqueue_start y sus filas start-execution. Las Lambdas llaman
POST /internal/saga/tokens antes del HTTP. EsperarCierre registra por swapId antes de Avisar.
La salida callback mantiene input+result; proposed agrega swapToken/expiresAt. Conservar
las rutas de reconciliación y compensación, sin inferir liquidación de un202.

ROL4: leer saga_transitions para el feed y las señales de outbox/transport/callback.
No transmitir tokens ni la tabla saga_callbacks al SSE. Incorporar alertas de failed,
backlog y heartbeat vencido con ROL1. La medición local no sustituye señales de AWS.

## Ejecutar pruebas

Desde backend con Python3.12 y venv:

```bash
python -m pip install -r master/requirements.txt -r connector/requirements.txt
python -m pip install pytest pytest-asyncio ruff jsonschema rfc3339-validator
```

Base desechable (las fixtures truncan tablas; nunca producción):

```bash
docker run --name energyshark-e3-role3-tests --rm -d \
  -e POSTGRES_USER=energyshark -e POSTGRES_PASSWORD=local-tests \
  -e POSTGRES_DB=energyshark -p 127.0.0.1:55434:5432 postgres:16-alpine
export TEST_DATABASE_URL='postgresql+asyncpg://energyshark:local-tests@127.0.0.1:55434/energyshark'
export DATABASE_URL="$TEST_DATABASE_URL"
python -m pytest master/tests/test_saga_callbacks.py connector/tests/test_saga_relay.py -q
```

Para suite completa sin omitir contratos oficiales:

```bash
export ENERGYSHARK_CONTRACTS_DIR=/ruta/checkout-oficial-v3.0.2
export GROUP_CONTRACTS_DIR=/ruta/Entrega3/contratos
export CONTRACTS_REQUIRED=1
python -m pytest -q -rs
ruff check .
```

Ensayo de caos, usando otra base para no interferir con pytest:

```bash
docker exec energyshark-e3-role3-tests createdb -U energyshark role3_chaos
docker run --name energyshark-e3-role3-broker -d \
  -p 127.0.0.1:5674:5672 rabbitmq:3.13-alpine
export DATABASE_URL='postgresql+asyncpg://energyshark:local-tests@127.0.0.1:55434/role3_chaos'
python scripts/chaos_outbox_e3.py
```

No usar --rm en el broker para este ensayo: docker stop debe permitir reiniciarlo.
El script rechaza bases no locales y otro nombre de contenedor; las credenciales guest
son solo del broker aislado. DOCKER_BIN permite especificar la ruta del ejecutable.
Los ensayos del stack completo están documentados en scripts/ensayos/README.md.

## Variables y endpoints

- SAGA_ENABLED=false por defecto; mantener apagado hasta integrar AWS.
- SAGA_GATEWAY_FACTORY: adaptador ROL1, nunca una factory fake de producción.
- OUTBOX_REDELIVERY_SECONDS=20; OUTBOX_POLL_SECONDS y conectividad según configuración existente.
- DATABASE_URL/TEST_DATABASE_URL: separar servicio, pruebas y ensayo de caos.
- /internal/saga/start/{id}: inicio de fila durable.
- /internal/saga/tokens: registro de token (no retorna el token).
- /internal/saga/relay-signals: edad/backlog.
- /internal/saga/callback-signals: counts por estado.
- /internal/transport-state POST/GET: estado y actividad de city/market.

Las tablas saga_callbacks y transport_state son nuevas; create_all las crea con el
lock de arranque existente. No se alteraron tablas de E2 ni se agregó ruta pública,
CORS o cambios de Nginx. Los endpoints internos siguen bloqueados externamente.

## Inventario exclusivo de ROL3

Los archivos ROL2 ya estaban modificados/sin commit al iniciar. Esta lista distingue
los cambios nuevos de esta tarea; no subir los parches ROL2 como si fueran solo ROL3.

Archivos creados:

- `docs/adr/0008-publicacion-outbox.md`
- `docs/auditoria-outbox-e3.md`
- `docs/rol3-verificacion.md`
- `master/app/saga/gateway.py`
- `master/app/saga/callbacks.py`
- `master/app/saga/relay.py`
- `master/app/saga/transport.py`
- `master/tests/test_saga_callbacks.py`
- `connector/tests/test_saga_relay.py`
- `scripts/chaos_outbox_e3.py`

Archivos modificados:

- `.env.example`
- `docs/ai-logs/CatalinaBO.md`
- `docs/ciclo-negociacion.md`
- `docs/saga-contract-v1.md`
- `master/app/config.py`
- `master/app/main.py`
- `master/app/saga/router.py`
- `master/app/routers/internal.py`
- `connector/consumer.py`
- `connector/master_client.py`
