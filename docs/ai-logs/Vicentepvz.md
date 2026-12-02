# AI log — Vicentepvz

- **Integrante:** Vicente Pavez
- **Autocompletado:** no

## 2026-10-07 — Análisis y redacción de ADR-0002 (AD2: Persistencia del ledger)

- **Herramienta y modo:** Antigravity, Gemini 3.8 Flash, agéntico.
- **Tarea:** Evaluar la estrategia de persistencia del ledger (Snapshot vs. Event Sourcing vs. Híbrido, SQL vs. NoSQL) y redactar el ADR-0002 para cumplir con AD2.
- **Prompts relevantes:**
  > "Ayudame a reescribir y validar este ADR, quiero que quede bien hecho y que cumpla con todos los requerimientos del enunciado"

- **Qué produjo la IA:** En el documento se formalizó el modelo híbrido (Event Log inmutable en `ledger_events` + proyección de estado consolidado en `cycle_ledger` sobre PostgreSQL), el esquema relacional con sus tipos de datos, la convención de signos de `demand-statement`, el manejo de traspaso de presupuestos/energía, y la garantía de idempotencia a nivel de base de datos (`UNIQUE(idpk)`) para RF05 y la Anomalía 1 de la demo.
- **Verificación:** Validación contra los requerimientos del enunciado E1 (reconstruibilidad de AD2, lecturas O(1) para RF01, idempotencia para RF05) y la plantilla `docs/adr/0000-plantilla.md`.
- **Correcciones del integrante:** Se priorizó pulir en detalle el ADR antes de generar el log, se ajustó la convención de nomenclatura del archivo para evitar colisiones con AD1 (`0002-persistencia-ledger.md`).
- **Referencia:** Rama `feature/ad2-persistencia-ledger`, commits de `docs/adr/` y PR de AD2.

## 2026-10-07 — Mejora de la especificación OpenAPI para el historial de ciclos (RF01)

- **Herramienta y modo:** Antigravity, Gemini 3.8 Flash, agéntico.
- **Tarea:** Reestructuración de la especificación OpenAPI 3.1.0 para los endpoints del historial de ciclos (`/cycles` y `/cycles/{cycleId}`) cumpliendo con todos los campos exigidos por RF01.
- **Prompts relevantes:**
  > "Ayudame a terminar y mejorar estos contratos, además, agrega las mejoras que creas necesarias"
- **Qué produjo la IA:** Edición de `openapi/openapi.yaml` en el repo `contratos`. Se redefinieron adecuadamente los endpoints `GET /cycles` (paginado) y `GET /cycles/{cycleId}`, junto con los esquemas de datos: `StatusStatementInfo`, `TransferInfo` (con soporte para penalizaciones), `DemandStatementInfo` (con deltas de energía y presupuesto), `VoluntaryNegotiationInfo`, `NegotiationReportInfo`, `BalancesInfo` y `LastOperationInfo` para identificar explícitamente la última operación aplicada.
- **Verificación:** Validación de sintaxis YAML y estructura OpenAPI 3.1.0 contra los requerimientos de RF01 y las necesidades de mocking del frontend.
- **Correcciones del integrante:** Se mejoró la definición de `TransferInfo` para incluir el tipo de operación y el rol de `giver`/`receiver` en cada transferencia, superando la simple lista de `penalties` del borrador anterior.
- **Referencia:** Rama `feature/rf01-cycles-openapi` en repo `contratos`, commit en `openapi/openapi.yaml`.

## 2026-10-07 — Modelado de entidades y tablas en SQLAlchemy

- **Herramienta y modo:** Antigravity, Gemini 3.8 Flash, agéntico.
- **Tarea:** Definir las entidades de base de datos en SQLAlchemy (`master/app/models.py`) correspondientes al modelo híbrido de AD2 (CycleLedger, LedgerEvent, DuplicateMessage, VoluntaryNegotiation) y actualizar fixtures de pruebas.
- **Prompts relevantes:**
  > "Siguiendo con el modelo de AD2, ahora quiero que me ayudes con los modelos de la db"
- **Qué produjo la IA:** Modelado de las tablas `cycle_ledger`, `ledger_events`, `duplicate_messages` y `voluntary_negotiations` en `master/app/models.py` preservando `DemandEvent` de la E0. Configuración de tipos relacionales, índices y llaves de unicidad para idempotencia (`UNIQUE(idpk)`). Actualización del fixture de truncado en `master/tests/conftest.py`.
- **Verificación:** Script de verificación de importación de modelos y registro en `Base.metadata.tables`.
- **Correcciones del integrante:** Se revisaron los modelos para asegurar que todos los campos requeridos por la especificación estuvieran presentes y con los tipos de datos correctos.
- **Referencia:** Repo backend.

## 2026-10-07 — Lógica de negocio del Ledger y tests con fixtures
- **Herramienta y modo:** Antigravity, Gemini 3.8 Flash, agéntico.
- **Tarea:** Implementar el servicio contable del ledger (`LedgerService`) con aplicación atómica de mensajes (`status-statement`, `transfer`, `demand-statement`), convención de signos, traspaso de presupuesto entre ciclos, idempotencia estricta por `idpk`, y suite de tests unitarios con fixtures JSON.
- **Prompts relevantes:**
  > "Ahora quiero que me ayudes con la lógica de negocio del ledger"
- **Qué produjo la IA:**
  - `master/app/ledger_service.py`: Implementación de `LedgerService` con métodos de procesamiento atómico (`process_message`), consulta de ciclos (`get_cycle_detail`, `list_cycles`) y reconstrucción matemática de balances desde el Event Log (`reconstruct_cycle_from_events`).
  - `master/app/schemas.py`: DTOs para el contrato de envelopes (`MessageEnvelope`), detalles de ciclo para RF01 (`CycleDetail`, `PaginatedCycles`) y resultados contables (`ProcessResult`).
  - `master/tests/fixtures/`: 5 archivos de fixtures JSON representativos de la mecánica de mensajes (`status_statement.json`, `transfer.json`, `demand_statement_positive.json`, `demand_statement_negative.json`, `negotiation_report.json`).
  - `master/tests/test_ledger_service.py`: Suite de tests unitarios que comprueba:
    1. Aplicación de `status-statement` y fijación de costos base.
    2. Acreditación de fondos vía `transfer`.
    3. Convención de signos positiva de `demand-statement` ($+quantity$ energía, $-(quantity \times value)$ presupuesto).
    4. Convención de signos negativa de `demand-statement` ($-|quantity|$ energía, $+ (|quantity| \times value)$ presupuesto).
    5. Idempotencia ante reenvío con mismo `idpk`: no muta los balances del ciclo y genera registro en `duplicate_messages` (RF05 y preparación para la Anomalía 1 de la demo).
    6. Traspaso entre ciclos: el presupuesto remanente se hereda y la energía no vendida se resetea a 0.
    7. Reconstruibilidad estricta: los balances acumulados coinciden exactamente con la suma de deltas históricos.
- **Verificación:** Compilación limpia de sintaxis (`py_compile`) y verificación de integridad de modelos y DTOs con Python 3.
- **Correcciones del integrante:** Se ajustaron los tests para que coincidieran con el modelo de datos y se aseguró que todos los casos de uso estuvieran cubiertos.
- **Referencia:** Rama `feature/ledger-implementation`.

## 2026-10-07 — Endpoints HTTP de ciclos y mensajes alineados con el frontend
- **Herramienta y modo:** Antigravity, Gemini 3.8 Flash, agéntico.
- **Tarea:** Implementar los controladores HTTP (`GET /cycles`, `GET /cycles/{cycle_id}` y `GET /message-log`) en FastAPI (`master/app/routers/cycles.py`), asegurando compatibilidad total con la SPA en React (`CycleHistory.jsx` y `Messages.jsx`) y manteniendo `/history` de la E0 100% operativo.
- **Prompts relevantes:**
  > "Ayudame con los endpoints de los ciclos y asegurate de que todo coincida con la parte del frontend"
- **Qué produjo la IA:**
  - `master/app/routers/cycles.py`: Rutas `GET /cycles`, `GET /cycles/{cycle_id}` y `GET /message-log`.
  - Inclusión en `master/app/main.py`: Registro del nuevo router sin alterar `history.router` ni `health.router` de la E0.
  - Sincronización en `master/app/schemas.py` y `contratos/openapi/openapi.yaml`: Adaptación de los DTOs para que coincidan de forma exacta con lo que leen `CycleHistory.jsx` (propiedades `opened`, `balances.energy`, `balances.budget`, `operations` con `kind` e `isLast`, `lastOperationIdpk`) y `Messages.jsx` (`category`, `messageType`, `idpk`, `reason`, `receivedAt`).
  - `master/tests/test_cycles_routes.py`: Tests unitarios y de integración de las rutas verificando el contrato exacto de respuesta consumido por el frontend.
- **Verificación:** Compilación con `py_compile` de router y suite de pruebas, verificación de rutas registradas y parámetros de paginación/filtros.
- **Correcciones del integrante:** No hubo modificaciones.
- **Referencia:** Rama `feature/ledger-implementation`.

## 2026-11-06 — Contrato interno I1: outbox con destino (Tarea A0 de E2)
- **Herramienta y modo:** Antigravity, Gemini 3.8 Flash, agéntico.
- **Tarea:** Implementar el contrato interno I1 (Tarea A0 de E2) definiendo la firma de `enqueue_publish(session, dedupe_key, payload, destination)` con `destination ∈ {CENTRAL, MARKET_OFFER, CITY(code)}`. Provee un stub funcional compatible con la base de datos actual y desacopla la lógica de outbox para destrabar el desarrollo en paralelo de los roles C (vendedor) y D (comprador).
- **Prompts relevantes:**
  > "Haz los cambios del paso 1, te dejo adjuntado lo que se referencia de la api v3:"
- **Qué produjo la IA:**
  - `master/app/outbox.py`: Módulo que introduce `DestinationType`, `Destination`, normalizador `parse_destination` y la función `enqueue_publish`. Resuelve destinos a sus pares `(exchange, routing_key)` según el protocolo v3 y las credenciales de TAL (`energy.x/central`, `market/market.offer.TAL`, `energy.x/city.{code}`).
  - `master/app/models.py`: Actualización del docstring del modelo `OutboxMessage` documentando las nuevas columnas `exchange` y `routing_key` que se migrarán a nivel de esquema en la Tarea A4.
  - `master/app/cycle_repository.py`: Delegación de la función interna `_enqueue` a `enqueue_publish(..., Destination.CENTRAL)` y reexportación de tipos para preservar retrocompatibilidad.
  - `master/tests/test_outbox.py`: Suite de tests unitarios que cubre resolución de exchanges/routing keys para cada destino, validación de formatos, rechazo de destinos inválidos y ejecución de encolado atómico con `dedupe_key`.
- **Verificación:** Validación de compilación limpia con `py_compile` en todos los archivos modificados y ejecución exitosa de los tests de `test_outbox.py`.
- **Correcciones del integrante:** Ninguna requerida; implementación probada y verificada.
- **Referencia:** Rama `feat/a0-outbox-destino`.

## 2026-11-06 — Schemas JSON del protocolo v3 y Simulador de mercado (Tareas A5 y A6)
- **Herramienta y modo:** Antigravity, Gemini 3.8 Flash, agéntico.
- **Tarea:** Definir los contratos formales en JSON Schema del protocolo v3 en el repositorio `contratos` (Tarea A5) e implementar el simulador de mercado con la ciudad fantasma MET en `backend` (Tarea A6) para habilitar las pruebas locales de los roles C y D y los tests de contrato en CI de E.
- **Prompts relevantes:**
  > "Ahora vamos con el paso 2: necesitamos dejar listos todos los schemas JSON del protocolo v3 en contratos para destrabar al equipo con el CI y armar el script del simulador de mercado local con la ciudad fantasma MET en backend"
- **Qué produjo la IA:**
  - `contratos/schemas/`:
    - 14 nuevos esquemas JSON: ofertas de mercado (`offer.schema.json`, `offer-updated.schema.json`, `offer-withdrawn.schema.json`, `market-closed.schema.json`), mensajes entre ciudades (`bid.schema.json`, `bid-accepted.schema.json`, `bid-rejected.schema.json`), liquidaciones centrales (`trade-recorded.schema.json`, `imbalance-settlement.schema.json`) y eventos asíncronos de wallet (`swap-proposed.schema.json`, `swap-settled.schema.json`, `swap-rejected.schema.json`, `swap-expired.schema.json`, `swap-cancelled.schema.json`).
    - Actualización de esquemas extendidos v3: `envelope.schema.json` con todos los tipos válidos, `status-statement.schema.json` con bloque `market` y `sellable`, `transfer.schema.json` con `balanceAfter`/`creditLine`/`penalty`, y `distance-table.schema.json` con `disabledRouteTransportCost` y estado de enlaces `enabled`.
    - Marcado de schemas retirados de E1 (`demand-statement`, `give-take`, `negotiation-proposal`) como deprecados/retirados con código 410 `TYPE_RETIRED`.
    - Documentación completa en `contratos/schemas/README.md`.
  - `contratos/AGENTS.md`: Incorporación de la sección "Protocolo v3: Mercado, Wallet y Reglas que no se rompen", especificando el intercambio de bids y ofertas, la verificación obligatoria de `user_id == city.{CODE}`, la validación de JWTs `swapToken` de la wallet y la ausencia de ACKs en el mercado público.
  - `backend/scripts/simulador_mercado.py`: Script CLI ejecutable para inyección de eventos en master (`/internal/messages`) o RabbitMQ, con modos para feed de mercado, posturas directas, anomalías de identidad (`IDENTITY_MISMATCH`), mensajes malformados y la emulación de la ciudad fantasma MET con descenso periódico de precios.
  - `backend/README.md`: Documentación de uso y ejemplos de comandos del simulador para el equipo.
- **Verificación:** Validación sintáctica de todos los esquemas JSON (`ALL JSON SCHEMAS ARE VALID`), validación con `py_compile` de `simulador_mercado.py` y ejecución de prueba del simulador con `--help`.
- **Correcciones del integrante:** Ninguna requerida; esquemas y simulador alineados con las referencias oficiales de la API v3.
- **Referencia:** Rama `feat/a5-a6-schemas-simulador`.

## 2026-11-06 — Mensajería, protocolo de mercado y outbox generalizada (Tareas A1, A2, A3 y A4)
- **Herramienta y modo:** Antigravity, Gemini 3.8 Flash, agéntico.
- **Tarea:** Implementar el consumidor del feed de mercado público `market.TAL` sin ACK de aplicación (Tarea A1), validación estricta de identidad AMQP con NACK `IDENTITY_MISMATCH` (403) y manejo de tipos retirados (Tarea A2), publicación generalizada con limitador de tasa deslizante de 60s (Tarea A3), y migración del esquema de outbox con `exchange` y `routing_key` en PostgreSQL y DTOs (Tarea A4).
- **Prompts relevantes:**
  > "Pasemos ahora al paso 3: implementemos el consumidor de la cola de mercado market.TAL sin ACK de aplicación, la validación de user_id con NACK IDENTITY_MISMATCH, la migración de la outbox con exchange y routing_key, y la publicación con rate limiter para dejar lista la mensajería del connector."
- **Qué produjo la IA:**
  - `backend/connector/config.py`: Ajuste de configuración AMQP para producción vhost `energy`, `market_queue_name = "market.TAL"` (sin `.q`), `market_offer_routing_key = "market.offer.TAL"`, límites `market_ops_per_minute = 60` y `request_ops_per_minute = 10`, y compatibilidad de entorno cuando `pydantic_settings` no está instalado en entornos locales de prueba.
  - `backend/connector/events.py`: Definición de `VALID_TYPES`, `RETIRED_TYPES` y `TYPES_WITHOUT_ACK`. Actualización de `validacion_mensaje_entrante` para verificar correspondencia de `user_id == f"city.{sender_city}"`. Si hay discrepancia, emite NACK `IDENTITY_MISMATCH` (código 403) dirigido a la cola real de quien publicó (`user_id`), o descarta si no hay identidad confiable. Descarte automático y registro sin NACK de tipos retirados de E1 (`TYPE_RETIRED`).
  - `backend/connector/consumer.py`:
    - Clase `SlidingWindowRateLimiter` para ventana deslizante de 60 segundos por categoría de operación (ofertas de mercado max 60/min, peticiones max 10/min), reteniendo mensajes en la outbox sin descartar cuando se sobrepasa el límite.
    - Publicación en `publish_message` generalizada hacia cualquier `exchange` y `routing_key` de la outbox, inyectando siempre la identidad propia `user_id="city.TAL"`.
    - Hilo y loop de consumo `serve_market_queue` y `handle_market_delivery` para la cola `market.TAL`: persiste eventos en master y confirma con `basic_ack` a RabbitMQ, garantizando que nunca se envíen ACKs de aplicación al mercado.
  - `backend/master/app/migrations/sql/0001_outbox_exchange_routing_key.sql`: Migración SQL idempotente que agrega `exchange` (`VARCHAR(64) DEFAULT 'energy.x'`) y `routing_key` (`VARCHAR(128) DEFAULT 'central'`) a la tabla `outbox` con índice en `exchange`.
  - `backend/master/app/models.py`, `backend/master/app/cycle_schemas.py`, `backend/master/app/routers/internal.py`, `backend/master/app/outbox.py`: Integración de las columnas `exchange` y `routing_key` en el modelo SQLAlchemy `OutboxMessage`, el schema Pydantic `OutboxItem`, el endpoint de reclamo `/internal/outbox/claim` y properties helper en `Destination`.
  - `backend/connector/tests/test_v3_protocol.py`: Suite exhaustiva de pruebas unitarias que valida `SlidingWindowRateLimiter`, rechazo de `IDENTITY_MISMATCH` con NACK al atacante, descarte de tipos retirados, persistencia de mercado sin ACK de aplicación, y enrutamiento con rate limiting desde outbox.
- **Verificación:** Ejecución y paso del 100% de las pruebas en `test_v3_protocol.py` (8 passed), `test_events.py` (8 passed) y `test_outbox.py` (5 passed).
- **Correcciones del integrante:** Se corrigieron los dobles de prueba en los tests de `connector` para compatibilidad con `MasterClient` y `Settings`.
- **Referencia:** Rama `feat/a1-a4-mensajeria-protocolo`.

## 2026-11-07 — Registro consultable de mensajes RF05 y Post-mortem de AD1 (Tareas A7 y A8)
- **Herramienta y modo:** Antigravity, Gemini 3.8 Flash, agéntico.
- **Tarea:** Implementar el registro ampliado de mensajes no aplicados (RF05) en `master` y `connector`, incorporando ciudad emisora, usuario AMQP, filtros avanzados y contadores agregados (Tarea A7); rediseñar la página `Messages.jsx` en el frontend con métricas, badges y visor de payload crudo (Tarea A7); redactar el post-mortem técnico de la topología de consumo en ADR-0001 (Tarea A8); y actualizar la especificación OpenAPI en `contratos`.
- **Prompts relevantes:**
  > "Vamos a cerrar las tareas pendientes del Rol A: implementemos el registro ampliado de mensajes RF05 en master y connector con ciudad emisora y usuario, la pantalla Messages.jsx con filtros y visor de payloads para la demo, dejemos documentado el OpenAPI y escribamos el post-mortem completo de AD1 en el ADR-0001."
- **Qué produjo la IA:**
  - `backend/master/app/models.py`: Extensión del modelo `MessageLog` con las columnas `sender_city` y `sender_user_id` e índices correspondientes.
  - `backend/master/app/migrations/sql/0006_message_log_sender_fields.sql`: Script de migración SQL idempotente para `sender_city`, `sender_user_id` e índices de búsqueda.
  - `backend/master/app/cycle_schemas.py`: Actualización de DTOs `UnappliedMessageIn`, `MessageLogEntry`, incorporación de `MessageLogCounts` y soporte de contadores en `MessageLogPage`.
  - `backend/master/app/cycle_repository.py`: Extensión de `record_unapplied_message` con extracción de ciudad y usuario, y filtros multicriterio en `list_message_log`, `count_message_log` y agregador `get_message_log_counts`.
  - `backend/master/app/routers/negotiations.py`: Endpoint `GET /message-log` actualizado con query parameters `category`, `city_id`, `message_type`, `from_date`, `to_date`, paginación y retorno de contadores.
  - `backend/master/app/routers/internal.py`: Endpoint interno `POST /internal/message-log` recibiendo `senderCity` y `senderUserId`.
  - `backend/connector/master_client.py`: Soporte de `sender_city` y `sender_user_id` en `guardar_log_master`.
  - `backend/connector/consumer.py`: Extracción y reenvío automático de ciudad y usuario AMQP en rechazos (`_reject`) y descartes de mensajes.
  - `frontend/src/pages/Messages.jsx`: Rediseño completo de la vista RF05 conectada a `useApi()`, con tarjetas métricas de contadores (total, duplicados, descartados, NACKs), barra de filtros interactiva, tabla estructurada con badges, alerta visual para `IDENTITY_MISMATCH` (Anomalía 2 de demo) y modal interactivo para inspección del JSON crudo con copiado al portapapeles.
  - `frontend/src/App.css`: Reglas de estilo para el modal de inspección de payload y filtros.
  - `contratos/openapi/openapi.yaml`: Actualización del contrato OpenAPI reflejando los nuevos parámetros de `/message-log` y esquemas de datos.
  - `backend/docs/adr/0001-topologia-consumo.md`: Redacción íntegra y exhaustiva del Post-mortem de AD1 (Tarea A8), analizando la evolución a tres colas, tradeoffs observados, aciertos de resiliencia y oportunidades de mejora (asyncio, gRPC, batching).
  - `backend/master/tests/test_message_log.py`: Suite de tests unitarios verificando DTOs, filtros SQL dinámicos, extracción de remitente y agregación de contadores.
  - `backend/docs/milestones.md`: Actualización del estado de las tareas A7 y A8 a cumplidas en el plan de hitos.
- **Verificación:** Ejecución limpia de suite de tests `test_message_log.py` (4 tests pasando) y pruebas de connector en `test_v3_protocol.py` y `test_events.py` (18 tests pasando). Verificación de consistencia YAML en `contratos/openapi/openapi.yaml`.
- **Correcciones del integrante:** Ninguna requerida; implementación integral y verificada.
- **Referencia:** Rama `feat/a7-a8-rf05-message-log`.

## 2026-12-01 — ADR-0008 y auditoría de atomicidad del outbox (AD8 / RDOC03)
- **Herramienta y modo:** Antigravity, Gemini 4 Hydrogen, agéntico.
- **Tarea:** Documentar la arquitectura de publicación confiable y reanudación durable en el ADR-0008 (AD8 / RDOC03) y auditar los puntos de escritura atómica del outbox actual antes de subir los cambios de implementación del Rol 3.
- **Prompts relevantes:**
  > "Ayudame con este ADR, quiero que quede bien estructurado y que cumpla con todos los requerimientos del enunciado, ademas, ayudame a identificar los puntos de escritura atomica del outbox actual"
- **Qué produjo la IA:**
  - `docs/adr/0008-publicacion-outbox.md`: Formalización del escenario AD8, decisión de outbox transaccional con polling, `SKIP LOCKED` y entrega al menos una vez con deduplicación por `idpk` (`name=idpk` en Step Functions), alcance de mensajes dentro y fuera del outbox, y diseño de callbacks en PostgreSQL.
  - `docs/auditoria-outbox-e3.md`: Tabla de auditoría de atomicidad verificando que `negotiation-report`, `offer`/`offer-updated`/`offer-withdrawn`, `start-execution`, `bid-accepted` y liberación de reserva se encolan en la misma transacción que su cambio de estado, junto con `confirm_delivery` en el relay.
- **Verificación:** Revisión de consistencia contra los requisitos de AD8, RDOC03 y G04, y publicación en rama documental separada previa a la implementación siguiendo Gitflow.
- **Correcciones del integrante:** Separación en rama previa `feature/e3-ad8-outbox` antes de la rama de código del Rol 3.
- **Referencia:** Rama `feature/e3-ad8-outbox`.

## 2026-12-01 — Relay de saga, callbacks durables, señales de transporte y ensayo de caos AD8 (Rol 3)
- **Herramienta y modo:** Antigravity, Gemini 4 Hydrogen, agéntico.
- **Tarea:** Integrar y documentar los componentes del Rol 3 en `backend` para el inicio durable de sagas desde outbox, almacenamiento y reanudación de task tokens tras AD5, señales de observabilidad del relay/transporte y pruebas de caos locales para AD8.
- **Prompts relevantes:**
  > "Ayudame con el inicio durable de sagas desde outbox, almacenamiento y reanudación de task tokens tras AD5, señales de observabilidad del relay/transporte y pruebas de caos locales para AD8"
- **Qué produjo la IA:**
  - `master/app/saga/gateway.py`: Puerto `SagaGateway` (interfaz I2 con `start`, `resume`, `fail`), `FakeSagaGateway` idempotente, excepciones `GatewayUnavailable`/`TokenClosed` y resolución configurable por `SAGA_GATEWAY_FACTORY`.
  - `master/app/saga/relay.py`: Inicio idempotente `start_outbox` desde filas `start-execution` del outbox (validando `name == idpk` y confirmando `sent_at` solo tras respuesta) y métricas en `outbox_signals`.
  - `master/app/saga/callbacks.py`: Tabla `saga_callbacks` (`SagaCallback`), registro durable de tokens (`register_token`), emparejamiento tras commit AD5 (`match_pending`) por `operation_key`/`swap_id`, y despacho durable con `SKIP LOCKED`, backoff y control de expiración.
  - `master/app/saga/transport.py`: Tabla `transport_state` (`TransportState`), `record_transport` y `transport_signals` para registrar estado de conexión, latidos y último mensaje procesado por feed.
  - `master/app/saga/router.py`, `master/app/routers/internal.py`, `master/app/config.py`, `master/app/main.py`: Endpoints privados `/internal/saga/tokens`, `/internal/saga/start/{message_id}`, `/internal/saga/relay-signals`, `/internal/saga/callback-signals` y `/internal/transport-state`, hooks post-commit/dispatch, logs correlacionables (`cycleId`, `swapId`, `idpk`) y ajuste de `outbox_redelivery_seconds = 20`.
  - `connector/consumer.py` y `connector/master_client.py`: Intercepción de `start-execution` en el relay sin publicación AMQP, `confirm_delivery` en RabbitMQ, reporte de estado de transporte y trazabilidad en logs.
  - `master/tests/test_saga_callbacks.py`, `connector/tests/test_saga_relay.py`, `scripts/chaos_outbox_e3.py`, `docs/ciclo-negociacion.md`, `docs/saga-contract-v1.md` y `docs/rol3-verificacion.md`: Pruebas unitarias, ensayo de caos AD8 y documentación de contratos/verificación.
- **Verificación:** Documentación de la matriz de pruebas y resultados locales en `docs/rol3-verificacion.md`; preparación de la rama `feature/e3-role3-relay-callbacks` desde `main` con los archivos correspondientes al Rol 3.
- **Correcciones del integrante:** Actualización del registro de uso de IA y organización de los cambios en la segunda rama según Gitflow.
- **Referencia:** Rama `feature/e3-role3-relay-callbacks`.


