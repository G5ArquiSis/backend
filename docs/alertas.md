# Alertas del nodo (I5, RNF01 de la E3)

Este documento es la interfaz I5 del reparto de la E3. Fija, para cada una de las cinco alertas
que pide el enunciado, qué señal la alimenta, de dónde sale, con qué condición y umbral se
dispara, en cuánto tiempo debe avisar y a quién. El rol 1 crea las condiciones en New Relic a
partir de esto; cada rol expone sus propias señales. Qué hacer cuando suena cada una queda en el
runbook (RDOC04).

Los umbrales salen de lo que el nodo hizo durante la E2. `scripts/umbrales_e2.sql` los calcula
desde la base de producción y la sección final tiene las consultas NRQL para lo que solo está en
New Relic. Mientras no se corran, rige el valor propuesto de cada tabla, que está elegido con el
mismo criterio y se ajusta cuando lleguen los datos.

## Resumen

| Alerta | Señal | La expone | Umbral propuesto | Detección objetivo | Prioridad |
|---|---|---|---|---|---|
| Wallet lenta | `WalletCall.durationMs` (master) y `WalletCallDuration` (Lambdas) | Rol 4 | p95 > 5000 ms durante 5 min | ≤ 8 min | Alta |
| Consumidor detenido o atrasado | `InboundMessage` por cola y salud del contenedor de connector | Rol 3 (ya existe desde la E2) | sin mensajes 25 min, o `lagMs` p95 > 30 s durante 5 min, o connector no `healthy` 5 min | ≤ 28 min el silencio, ≤ 8 min lo demás | Crítica |
| Ledger desviado | `LedgerReconciliation` con `atClose` | Rol 4 | cualquier diferencia en la conciliación del cierre | ≤ 4 min desde el cierre | Crítica |
| Saga atascada o fallando | `SagaCycleSummary` y métricas de Step Functions | Rol 2 (y rol 1 la integración) | alguna ejecución abierta o reserva retenida 60 s después de `closesAt`; o fallas sobre 30 % en un ciclo | ≤ 4 min desde `closesAt` + 60 s | Crítica |
| Outbox con atraso | `OutboxLag.oldestPendingAgeSeconds` | Rol 3 | > 30 s durante 2 min, o sin señal 3 min | ≤ 5 min | Crítica |

## Lo común a todas

Las condiciones van en una política nueva, "EnergyShark E3", con una incidencia por condición,
igual que en la E2. Todas las consultas filtran por `appName = 'EnergyShark E1'`, el
`NEW_RELIC_APP_NAME` de producción, para que un ensayo local con la license key no las dispare.
Las de eventos usan ventanas de 60 segundos con 120 segundos de retraso, que es lo que tarda en
llegar un evento propio a New Relic, y las de pérdida de señal cierran la violación cuando la
señal vuelve.

Un workflow de la política notifica a dos destinos. El primero es el correo del grupo, que ya
existe desde la E2. El segundo es un webhook a `https://melchort.me/internal/alerts` con el
template por defecto y el header `Authorization: Bearer <ALERTS_WEBHOOK_TOKEN>`; por ahí cada
alerta disparada y cerrada aparece en el feed del panel (docs/feed-tiempo-real.md).

El tiempo de detección objetivo se mide desde que empieza la falla hasta que llega el aviso.
Suma la espera que impone la condición, la ventana de agregación y el retraso de New Relic.

## Wallet lenta

Detecta que la wallet responde más lento de lo normal. Importa porque la saga del comprador
decide en `RevisarPlazo` si alcanza a aceptar antes de `closesAt` con la latencia que le conoce
a la wallet: si esa latencia crece, los swaps empiezan a vencer.

La señal es la duración de cada intento HTTP a la wallet, reintentos incluidos. En master es el
evento `WalletCall`, que existe desde la E2 y ahora además trae `swapId`, `idpk` y `cycleId`
cuando se conocen. En las Lambdas de la saga no hay agente de New Relic: si las tareas usan
`WalletClient` (código de la E2, `master/app/wallet/client.py`), cada llamada sale sola como una
línea JSON en el log, en formato EMF, que CloudWatch convierte en la métrica
`EnergyShark/WalletCallDuration` sin otra llamada. Si una tarea no usa `WalletClient`, llama
a `metrics.wallet_call_hook` después de cada request.

| | |
|---|---|
| Condición en master | `SELECT percentile(durationMs, 95) FROM WalletCall WHERE appName = 'EnergyShark E1'` |
| Condición en la saga | `SELECT percentile(numeric(WalletCallDuration), 95) FROM Log WHERE event = 'WalletCall'` si los logs de Lambda llegan a New Relic; si no, `SELECT average(aws.energyshark.WalletCallDuration) FROM Metric` (el nombre exacto se confirma con `SELECT uniques(metricName) FROM Metric WHERE metricName LIKE '%WalletCallDuration%'`) |
| Umbral | p95 sobre 5000 ms durante 5 minutos seguidos |
| Dato de la E2 | p95 y p99 de `WalletCall.durationMs` por endpoint (NRQL al final). El umbral es el mayor entre el doble del p95 y el p99 de la E2 |
| Detección objetivo | ≤ 8 minutos |
| Canal | correo y feed, prioridad alta |

## Consumidor detenido o atrasado

Detecta que connector dejó de procesar una de las dos colas de la ciudad, que procesa con
atraso, o que perdió la conexión con el broker. Sin consumidor no llegan eventos de la wallet, y
sin ellos las sagas no se reanudan.

No hace falta una señal nueva. `InboundMessage` registra en master cada mensaje que connector
entrega, con `feed` igual a `market` para lo que llega por `market.TAL` y a `cycle` o `wallet`
para `city.TAL`, y con `lagMs`, el atraso desde que el emisor fechó el mensaje. La conexión al
broker se ve en la salud del contenedor: cada consumidor late en su archivo de heartbeat solo
mientras su bucle corre, y si uno deja de latir Docker marca a connector como `unhealthy`. El
rol 3 mantiene ese comportamiento al tocar el consumidor para reanudar las sagas.

| | |
|---|---|
| Silencio en `city.TAL` | `SELECT count(*) FROM InboundMessage WHERE appName = 'EnergyShark E1' AND feed IN ('cycle', 'wallet')`, pérdida de señal a los 25 minutos |
| Silencio en `market.TAL` | `SELECT count(*) FROM InboundMessage WHERE appName = 'EnergyShark E1' AND feed = 'market'`, pérdida de señal a los 25 minutos |
| Atraso | `SELECT percentile(lagMs, 95) FROM InboundMessage WHERE appName = 'EnergyShark E1'` sobre 30000 ms durante 5 minutos |
| Desconectado | la condición "Connector no late" de la E2 (`ContainerSample`, `status` sin `(healthy)` durante 5 minutos) se mueve a esta política |
| Umbral | 25 minutos es un ciclo (20) con margen, que es lo que pide el enunciado. 30 segundos de atraso es una cota provisional que se reemplaza por el doble del p99 de `lagMs` de la E2 |
| Dato de la E2 | huecos entre ciclos y ciclos de mercado sin ofertas (`umbrales_e2.sql`, parte 2); p95 y p99 de `lagMs` por `feed` (NRQL) |
| Detección objetivo | ≤ 28 minutos el silencio; ≤ 8 minutos el atraso y la desconexión |
| Canal | correo y feed, prioridad crítica |

## Ledger desviado

Detecta que, al cierre del ciclo, el saldo local de master no coincide con lo que dice la
wallet en `GET /balance`. Significa que un evento de la wallet se aplicó mal, dos veces o no se
aplicó, y que lo que el nodo cree tener (y reporta) está mal.

La señal es el evento `LedgerReconciliation` de master, que sale en cada conciliación con la
wallet (cada 3 minutos y al cierre de cada ciclo). Lleva `atClose`, que vale `true` en la del
cierre, es decir, la primera después de que venció el reporte del ciclo; `deviated`, si hubo
cualquier diferencia; y la diferencia de cada activo y campo (`crAvailableDelta`,
`kwhHeldDelta`...), más `crDeltaAbs` y `kwhDeltaAbs`, el tamaño mayor por activo. Si la
conciliación falla, sale con `outcome = 'error'`. Además master deja en el log la línea
`Ledger desviado al cierre: cycleId=... delta=...`.

| | |
|---|---|
| Desvío | `SELECT count(*) FROM LedgerReconciliation WHERE appName = 'EnergyShark E1' AND atClose IS TRUE AND deviated IS TRUE`, mayor que 0 al menos una vez en 5 minutos |
| Sin verificar | `SELECT count(*) FROM LedgerReconciliation WHERE appName = 'EnergyShark E1' AND atClose IS TRUE AND outcome = 'error'`, mayor que 0 al menos una vez en 5 minutos (prioridad alta) |
| Umbral | cualquier diferencia: los saldos son NUMERIC exactos, así que una diferencia distinta de cero no es ruido de redondeo |
| Dato de la E2 | cuántas conciliaciones del cierre encontraron diferencias y de qué tamaño (`umbrales_e2.sql`, parte 3). Si en la E2 hubo diferencias chicas y frecuentes al cierre por eventos en tránsito, el umbral pasa a `crDeltaAbs` o `kwhDeltaAbs` sobre ese tamaño |
| Detección objetivo | ≤ 4 minutos desde el cierre: la conciliación del cierre corre en el primer retiro de la outbox después de vencido el reporte (unos 5 segundos), más la ventana y el retraso |
| Canal | correo y feed, prioridad crítica |

## Saga atascada o fallando

Detecta dos cosas distintas. Una ejecución que sigue abierta después de `closesAt`, o una
reserva local que no se liberó, rompen la medida de AD7 (ninguna ejecución abierta 60 segundos
después de `closesAt` y ninguna reserva retenida al cierre) y dejan la oferta publicada con un
`remaining` que no existe. Una tasa de fallas alta en un ciclo indica un bug o una wallet con
problemas.

La señal principal la expone el rol 2 como un evento `SagaCycleSummary`, una vez por ciclo,
60 segundos después de `closesAt` (por ejemplo desde `run_due_work`). Sus atributos son
`cycleId`, `started`, `settled`, `rejected`, `compensated`, `failed` y `timedOut` (ejecuciones
de ese ciclo por estado terminal), `openAfterClose` (ejecuciones sin estado terminal en ese
momento) y `retainedReservations` (reservas locales sin liberar). Un rechazo de negocio, como
`SWAP_NOT_PROPOSED` o `SWAP_EXPIRED`, cuenta en `rejected` y no en `failed`: `failed` y
`timedOut` son ejecuciones que terminaron en el estado de falla de la máquina. La señal de
respaldo son las métricas de Step Functions (`ExecutionsStarted`, `ExecutionsFailed`,
`ExecutionsTimedOut`) que llegan por la integración con CloudWatch que configura el rol 1.

| | |
|---|---|
| Atascada | `SELECT max(openAfterClose) + max(retainedReservations) FROM SagaCycleSummary WHERE appName = 'EnergyShark E1'`, mayor que 0 al menos una vez en 5 minutos |
| Fallando | `SELECT sum(failed + timedOut) / sum(started) * 100 FROM SagaCycleSummary WHERE appName = 'EnergyShark E1' AND started >= 3` sobre 30 en una ventana de 20 minutos (prioridad alta) |
| Respaldo | `SELECT (sum(aws.states.ExecutionsFailed) + sum(aws.states.ExecutionsTimedOut)) / sum(aws.states.ExecutionsStarted) * 100 FROM Metric` sobre 30 en 20 minutos (confirmar los nombres con `SELECT uniques(metricName) FROM Metric WHERE metricName LIKE 'aws.states.%'`) |
| Umbral | 0 para lo atascado, porque es la medida de AD7. 30 % de fallas está sobre lo que no se liquidó por error en la E2 y deja fuera los rechazos normales |
| Dato de la E2 | porcentaje de swaps no liquidados por ciclo y swaps que quedaron sin estado final (`umbrales_e2.sql`, parte 4) |
| Detección objetivo | ≤ 4 minutos desde `closesAt` + 60 s |
| Canal | correo y feed, prioridad crítica (la tasa de fallas, alta) |

## Outbox con atraso

Detecta que hay mensajes comprometidos que no salen al broker o a Step Functions. Es la alerta
que avisa antes de perder un `negotiation-report` (50 000 créditos) o de dejar al mercado viendo
una oferta que ya no existe.

La señal la expone el rol 3 como un evento `OutboxLag`, que master registra en cada
`POST /internal/outbox/claim` (connector lo llama cada 5 segundos). Sus atributos son
`oldestPendingAgeSeconds`, la edad de la fila sin `sent_at` más antigua (0 si no hay ninguna), y
`pending`, cuántas hay. Si connector o master se detienen, no hay retiros y el evento deja de
llegar; por eso la condición también vigila la pérdida de señal.

| | |
|---|---|
| Atraso | `SELECT max(oldestPendingAgeSeconds) FROM OutboxLag WHERE appName = 'EnergyShark E1'` sobre 30 durante 2 minutos |
| Sin retiros | la misma consulta con pérdida de señal a los 3 minutos |
| Umbral | en operación normal un mensaje sale en el siguiente retiro, a lo más unos segundos; un mensaje retirado y no confirmado se vuelve a ofrecer a los 60 segundos. 30 segundos sostenidos ya no se explican por ninguna de las dos cosas, y AD8 promete volver a 0 en 60 segundos tras recuperarse |
| Dato de la E2 | p95, p99 y máximo de lo que tardó cada mensaje entre encolarse y confirmarse, y cuántos nunca se confirmaron (`umbrales_e2.sql`, parte 1) |
| Detección objetivo | ≤ 5 minutos |
| Canal | correo y feed, prioridad crítica |

## Cómo se fijan los umbrales con datos de la E2

La base de producción se consulta con `scripts/umbrales_e2.sql`, que solo lee (instrucciones en
su encabezado). Lo que solo existe en New Relic se consulta en *Query your data*, con el periodo
de la E2.

```sql
-- Wallet lenta: latencia por endpoint durante la E2
SELECT percentile(durationMs, 50, 95, 99), max(durationMs), count(*) FROM WalletCall
WHERE appName = 'EnergyShark E1' FACET endpoint SINCE '2026-10-20' UNTIL '2026-11-21'

-- Consumidor atrasado: atraso de los mensajes por cola
SELECT percentile(lagMs, 50, 95, 99), max(lagMs) FROM InboundMessage
WHERE appName = 'EnergyShark E1' FACET feed SINCE '2026-10-20' UNTIL '2026-11-21'
```

| Umbral | Dato que lo respalda | Medido en la E2 | Valor final |
|---|---|---|---|
| Wallet lenta, p95 | p95 y p99 de `durationMs` | completar | 5000 ms hasta medir |
| Consumidor, silencio | p99 y máximo del hueco entre ciclos; ciclos de mercado sin ofertas | completar | 25 min |
| Consumidor, atraso | p95 y p99 de `lagMs` | completar | 30 s |
| Ledger desviado | conciliaciones del cierre con diferencia y su tamaño | completar | cualquier diferencia |
| Saga fallando | porcentaje de swaps no liquidados por ciclo (p50 y p90) | completar | 30 % |
| Outbox con atraso | p99 y máximo de encolado a confirmación | completar | 30 s |
