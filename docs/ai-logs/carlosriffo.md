# AI log — <carlosriffo>

- **Integrante:** Carlos Riffo
- **Autocompletado:** no

## 2026-10-07 — Frontend

- **herramienta y modo:** chatgpt, gpt-5.6 luna (chat).
- **tarea:** conectar la vista de conectividad con el endpoint real del backend.
- **prompts relevantes:**
  > "conecta el frontend con el endpoint get connectivity del backend usando auth0 y muestra los datos reales en la view de conectividad."
- **que produjo la ia:** codigo para consumir el endpoint de conectividad usando autenticacion auth0 y mostrar los datos reales en la vista.
- **verificacion:** prueba manual de la vista y comprobacion de la respuesta del endpoint protegido.
- **correcciones del integrante:** se ajusto la implementacion a la estructura real de respuesta del backend.

---

- **herramienta y modo:** chatgpt, gpt-5.6 luna (chat).
- **tarea:** conectar la vista de historial y detalle de ciclos con el backend real.
- **prompts relevantes:**
  > "conecta el frontend con los endpoints get cycles y get cycles/{cycle_id} del backend usando auth0 y muestra el historial y detalle de los ciclos."
- **que produjo la ia:** codigo para obtener el historial de ciclos y consultar el detalle de un ciclo mediante los endpoints reales, usando el token de auth0.
- **verificacion:** prueba manual con datos reales del backend, comprobando que se mostraran ciclos y su detalle.
- **correcciones del integrante:** se ajusto la implementacion a la respuesta real entregada por el backend.

---

- **herramienta y modo:** chatgpt, gpt-5.6 luna (chat).
- **tarea:** corregir la configuracion de la api de produccion del frontend.
- **prompts relevantes:**
  > "dime como corregir el url de la api del frontend para ubicarlo en api.melchort.me"
- **que produjo la ia:** indicaciones para configurar VITE_API_URL apuntando a la api de produccion y reiniciar el servidor de desarrollo.
- **verificacion:** prueba manual de las vistas y comprobacion de que las solicitudes dejaron de apuntar al backend local y llegaron a la api de produccion.
- **correcciones del integrante:** se reemplazo la url local por https://api.melchort.me.

---

- **herramienta y modo:** chatgpt, gpt-5.6 luna (chat).
- **tarea:** conectar la vista de negociaciones con los endpoints reales y permitir crear y seguir propuestas.
- **prompts relevantes:**
  > "conecta el frontend con get negotiations y post negotiations usando auth0 para gestionar las negociaciones reales."
  >
  > "crea propuestas, muestra su historial y sigue automaticamente sus estados hasta confirmada, pagada, expirada o rechazada."
  >
  > "debes corregir la ui para mostrar el boton de crear propuesta en el formulario de nueva negociacion"
- **que produjo la ia:** codigo para consultar y crear negociaciones usando auth0, mostrar el historial y actualizar automaticamente el estado de las negociaciones pendientes.
- **verificacion:** prueba manual de la creacion y consulta de negociaciones. se comprobo tambien la respuesta 409 del backend cuando no existia una ventana de negociacion abierta.
- **correcciones del integrante:** se agrego y ajusto el boton para crear propuestas y se mantuvo el comportamiento real del backend ante una ventana de negociacion cerrada.

---

- **herramienta y modo:** chatgpt, gpt-5.6 luna (chat).
- **tarea:** conectar la vista de mensajes con el registro real del backend.
- **prompts relevantes:**
  > "conecta la vista de mensajes del frontend con get /message-log usando auth0 y muestra duplicados, descartados y nack con filtros y paginacion."
- **que produjo la ia:** codigo para consultar el registro de mensajes usando auth0, filtrar por categoria y mostrar los resultados con paginacion.
- **verificacion:** revision de la respuesta real del backend y prueba manual de la vista.
- **correcciones del integrante:** se ajusto la vista a la estructura real de respuesta del endpoint.

---

- **herramienta y modo:** chatgpt, gpt-5.6 luna (chat).
- **tarea:** corregir la autenticacion del frontend para proteger las vistas que consumen la api.
- **prompts relevantes:**
  > "corrige la autenticacion del frontend para que las vistas protegidas requieran login de auth0 antes de llamar a la api."
- **que produjo la ia:** propuesta de manejo de autenticacion mediante auth0 y uso de tokens bearer para las solicitudes protegidas.
- **verificacion:** prueba manual del login y de las solicitudes autenticadas a los endpoints protegidos.
- **correcciones del integrante:** se mantuvo la validacion de autenticacion en la infraestructura existente y no se agrego cors ni validacion jwt adicional al backend fastapi.

---

## 2026-11-30 — Panel en vivo con el feed SSE (RF01 E3)

- **Herramienta y modo:** Claude, Claude Opus 5.5, agéntico. La IA entregó un parche que se revisó, se aplicó en una rama propia y se probó en local antes del PR.
- **Tarea:** agregar al panel la vista "En vivo" que consume el feed SSE del backend.
- **Prompts relevantes:**
  > Implementa un hook src/liveFeed.js para conectarse al flujo de eventos SSE, solicitando previamente un ticket de acceso y gestionando la reconexión automática.

  > "Ajusta src/liveFeed.js para implementar una espera incremental entre reconexiones y retomar la transmisión desde el último ID de evento recibido."
- **Qué produjo la IA:** `src/liveFeed.js` (hook que pide el ticket, abre el `EventSource`, reconecta con espera creciente y retoma desde el último id), `src/pages/LiveFeed.jsx` con filtros por fuente y `src/pages/LiveFeed.css`, y la sección del feed en el README.
- **Verificación:** `npm install`, `npm run lint` y `npm run build` sin errores en local.
- **Correcciones del integrante:** no se modificó el código propuesto.
- **Referencia:** PR de `feat/e3-feed-sse` en `frontend`.


## 2026-11-07 — Administración del mercado (C6)

- **herramienta y modo:** ChatGPT, GPT-6 (chat).
- **tarea:** implementar la interfaz de administración del mercado para configurar la estrategia y la oferta, y consultar los swaps en curso.
- **prompts relevantes:**
  > "Implementa una página de administración del mercado en `src/pages/MarketAdmin.jsx`, siguiendo la estructura y los componentes que ya usa el frontend. Debe permitir consultar y editar la estrategia del mercado, configurar la oferta y mostrar los swaps en curso."
  >
  > "Conecta la página con los endpoints reales del backend: `GET /strategy`, `PUT /strategy`, `GET /strategy/offer`, `PATCH /strategy/offer` y `GET /strategy/swaps?limit=50`. Usa `useApi` y `usePolling` que ya existen, y respeta los nombres de campos y formatos que entrega la API."
  >
  > "Revisa si basta con agregar `MarketAdmin.jsx` a `src/pages` para que aparezca en la navegación. Comprueba cómo se registran las páginas y qué `meta` debe declarar el componente."
  >
  > "Revisa la implementación y dime qué validaciones se pudieron hacer y cuáles quedan pendientes. No afirmes que funciona contra el backend si no se ejecutó una prueba real."
- **que produjo la ia:** implementación de `src/pages/MarketAdmin.jsx`, con consulta de estrategia (`GET /strategy`), configuración de oferta (`GET /strategy/offer`), consulta de swaps (`GET /strategy/swaps?limit=50`), actualización de estrategia (`PUT /strategy`) y actualización parcial de oferta (`PATCH /strategy/offer`). La página reutiliza `useApi` y `usePolling`, permite editar parámetros de precio, cantidad y políticas, y muestra los swaps en una tabla. También se revisó el registro automático de páginas y la propiedad `meta`.
- **verificacion:** `npm run lint` terminó con 0 errores y 2 advertencias en `src/pages/CycleHistory.jsx` y `src/pages/Negotiations.jsx`. No se ejecutó una validación funcional manual ni se confirmó el flujo completo contra el backend; la integración queda pendiente de esa prueba.
- **correcciones del integrante:** se incorporó `MarketAdmin.jsx` en `src/pages/`. Se decidió preparar la Pull Request sin pruebas manuales adicionales por falta de tiempo, dejando explícita la validación funcional pendiente.
- **referencia:** rama `feature/c6-market-admin`; Pull Request de la rama `feature/c6-market-admin` (sin número registrado).

## 2026-11-06 — Backend (C2: ciclo de oferta)

- **herramienta y modo:** ChatGPT (chat).
- **tarea:** revisar y validar la implementación del ciclo de oferta del vendedor en el backend.
- **prompts relevantes:**
  > "Revisa los tests de `test_market_seller.py` y ayúdame a ejecutar la validación del ciclo de oferta con PostgreSQL en Docker. Identifica si los fallos son del código o del entorno de pruebas."
  >
  > "Analiza el error de conexión de asyncpg durante los tests y propone cómo ejecutarlos dentro del contenedor Linux sin modificar código innecesariamente."
- **que produjo la ia:** diagnóstico del resultado de los tests y orientación para ejecutar la suite en un entorno Linux/Docker, considerando el problema de conexión entre Windows y PostgreSQL.
- **verificacion:** se ejecutaron 15 tests; 3 pasaron y 12 quedaron omitidos debido al cierre de la conexión PostgreSQL (`connection was closed in the middle of operation`). La integración no quedó validada completamente.
- **correcciones del integrante:** se revisó la ejecución con Docker y se intentó corregir la invocación desde Git Bash. No se registró un cambio de código derivado de esta asistencia.

---

## 2026-11-07 — Backend (C4: eventos y rechazo de swaps)

- **herramienta y modo:** ChatGPT (chat).
- **tarea:** corregir la recuperación del motivo de rechazo de swaps y la correlación de eventos de wallet con el ciclo correspondiente.
- **prompts relevantes:**
  > "Revisa `app/wallet/history.py` para recuperar correctamente el motivo de rechazo de un swap y correlacionarlo con los eventos de wallet."
  >
  > "Ajusta `app/wallet/eventos.py` para asociar el evento con el ciclo y `last_operation_idpk`, y actualiza los tests de `tests/test_market_bids.py` para cubrir el payload de swaps rechazados."
  >
  > "Comprueba la sintaxis y ejecuta los tests relevantes; informa claramente si no se pueden correr por falta del entorno backend."
- **que produjo la ia:** análisis y propuesta de cambios en `app/wallet/history.py`, `app/wallet/eventos.py` y `tests/test_market_bids.py` para identificar el rechazo, enlazar los eventos con el ciclo/operación y validar el payload correspondiente.
- **verificacion:** se identificaron los archivos modificados, pero no se ejecutaron los tests porque el entorno Compose del backend no estaba disponible. La validación funcional quedó pendiente.
- **correcciones del integrante:** se trabajó sobre `master/app/market/seller.py`, `master/app/market/swaps.py`, `master/app/wallet/eventos.py`, `master/app/wallet/history.py` y `master/tests/test_market_bids.py`. No se afirma que la suite haya pasado.

---

## 2026-11-30 — Especificación de alertas (I5) y señales de wallet lenta y ledger desviado (RNF01 E3)

- **Herramienta y modo:** Claude, Claude Opus 5.5, agéntico.
- **Tarea:** especificar las cinco alertas para el rol 1 y exponer en New Relic las dos señales que le tocan al rol 4.
- **Prompts relevantes:**
  > "Define las señales de alerta del sistema en docs/alertas.md, especificando su fuente, condición de activación, umbral, tiempo de detección y canal de notificación. Implementa el evento WalletCall incorporando los identificadores swapId, idpk y cycleId para permitir la trazabilidad de las operaciones."
  > "Agrega métricas EMF para su visualización en CloudWatch cuando el código se ejecute en Lambda e incorpora el evento LedgerReconciliation al cierre del ciclo."
- **Qué produjo la IA:** `docs/alertas.md` con la señal, fuente, condición, umbral, tiempo de detección y canal de cada alerta, el evento `WalletCall` con `swapId`, `idpk` y `cycleId`, las líneas EMF para CloudWatch cuando el código corre en Lambda, el evento `LedgerReconciliation` al cierre, `scripts/umbrales_e2.sql`, la sección nueva de `docs/monitoreo.md` y los tests `test_alert_signals*.py`.
- **Verificación:** ruff sin errores y pytest en local con 299 tests en verde (las mismas 4 fallas de Windows de antes).
- **Correcciones del integrante:** se aplicó en la rama `feat/e3-alertas` (distinta de la que proponían los parches) y se dejó pendiente la columna "Medido en la E2" hasta correr `scripts/umbrales_e2.sql` en la EC2.
- **Referencia:** PR de `feat/e3-alertas`.

---

## 2026-11-30 — Feed SSE del panel en tiempo real, backend y contrato (RF01 E3)

- **Herramienta y modo:** Claude, Claude Opus 5.5, agéntico.
- **Tarea:** implementar el feed en tiempo real del panel con SSE y documentarlo en el OpenAPI de `contratos`.
- **Prompts relevantes:**
  >"Diseña el módulo master/app/feed/ para implementar un feed de eventos en tiempo real, incluyendo tickets de un solo uso, cursores compuestos y lectura de las distintas fuentes de eventos."
  >"Implementa los routers /feed/ticket y /feed/stream, junto con /internal/alerts, asegurando la validación de tickets, la transmisión de eventos y la protección de tokens sensibles."
  >"Configura nginx para soportar el stream SSE, incorporando CORS en el borde y límites de peticiones. Agrega tests para validar los endpoints y el comportamiento del feed."
  >"Documenta la arquitectura del feed mediante un ADR y docs/feed-tiempo-real.md. Actualiza los contratos correspondientes en contratos/openapi.yaml, respetando las implementaciones pendientes de saga y outbox y sin modificar los registros de IA del integrante."
- **Qué produjo la IA:** el ADR 0009 del feed, el módulo `master/app/feed/` (ticket de un solo uso, cursor compuesto, lectura de las fuentes, redacción de tokens y stream), los routers `/feed/ticket`, `/feed/stream` e `/internal/alerts`, la configuración de nginx para el stream (CORS en el borde y límite de peticiones), los tests `test_feed_*.py`, `docs/feed-tiempo-real.md` y los cambios de `/feed/ticket` y `/feed/stream` en `contratos/openapi.yaml`.
- **Verificación:** pytest en local, con los tests del feed en verde (4 fallas de `test_remote_deploy` propias de Windows y ajenas al feed). El CI del backend falló en la comparación del OpenAPI porque el PR de `contratos` todavía no estaba mezclado. El YAML generado coincidía con el del PR.
- **Correcciones del integrante:** se pidió tener en cuenta que las partes de los otros roles (saga y outbox) todavía no estaban hechas. Se rechazó que la IA agregara archivos en `docs/ai-logs/`, porque los logs los escribe el integrante. Se identificó que la falla del CI venía del PR de `contratos` pendiente y no del código.
- **Referencia:** PR de `feat/e3-feed-sse` en `backend` y PR del OpenAPI en `contratos`.
