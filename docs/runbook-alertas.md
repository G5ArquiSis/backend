# Runbook de alertas (RDOC04)

Qué hacer cuando suena cada alerta de [alertas.md](alertas.md). Cada entrada dice qué significa,
dónde mirar primero (en ese orden), cuál es la primera acción, cuándo se da por resuelta y cómo
ensayarla en local. El nombre de cada condición en New Relic es el título de su entrada, así que
el asunto del correo o la fila del feed llevan directo a ella.

La regla de oro es no tocar datos a mano. El ledger se corrige solo con la conciliación, la
outbox se vacía sola cuando vuelve el broker y los reintentos usan la misma `Idempotency-Key`, así
que reintentar o reiniciar un contenedor es seguro. Borrar una fila de la outbox, editar un saldo
o insertar un mensaje a mano no lo es.

## Antes de empezar

**El panel.** La pestaña *En vivo* muestra las alertas en la categoría *Alerta* junto con todo lo
demás. Un clic en un `swap`, `idpk` o `ciclo` filtra el feed por ese valor y deja a la vista el
recorrido completo: bid, saga, wallet y outbox.

**New Relic.** *Alerts → Issues* tiene la alerta abierta, y *Query your data* corre las NRQL de
abajo. Todas filtran por `appName = 'EnergyShark E1'`.

**La EC2.** Se entra por *AWS → EC2 → la instancia → Connect → Session Manager*. Una vez dentro,
este alias evita repetir los archivos del compose:

```bash
cd /opt/energyshark
alias dc='sudo docker compose --env-file .env --env-file release.env -f docker-compose.prod.yml'
dc ps                                                 # los cuatro contenedores deben estar (healthy)
dc logs --since 30m master-1 master-2 | grep <swapId|idpk|cycleId>
sudo docker exec -it energyshark-e1-postgres-1 psql -U energyshark -d energyshark
```

**La API.** Con el JWT del panel (DevTools → Network → header `Authorization` de cualquier
llamada a `api.melchort.me`): `curl -H "Authorization: Bearer $JWT" https://api.melchort.me/...`.

**Step Functions.** *AWS → Step Functions → la máquina del vendedor o del comprador →
Executions*. El nombre de cada ejecución es el `idpk` del mensaje que la inició, el mismo que
aparece en el feed, en los logs y en `WalletCall`.

## Wallet lenta

**Qué significa.** El p95 de las llamadas a la wallet pasó los 5 segundos durante 5 minutos.
Con la wallet lenta, la saga del comprador deja de aceptar porque no alcanza antes de
`closesAt` (`RevisarPlazo`) y los swaps del vendedor empiezan a vencer.

**Dónde mirar.**

1. Si es un endpoint o son todos, y con qué respuesta:
   ```sql
   SELECT percentile(durationMs, 50, 95, 99), count(*) FROM WalletCall
   WHERE appName = 'EnergyShark E1' FACET endpoint, status SINCE 30 minutes ago
   ```
2. Si hay muchos `status = 429`, el problema somos nosotros: pasamos el límite de 120
   escrituras por minuto, casi siempre por varias sagas reintentando a la vez. Si son lentos
   todos los endpoints, incluido `GET /balance`, que solo usa la conciliación, el lento es la
   wallet y le pasa a todas las ciudades.
3. Las llamadas más lentas, con su swap:
   ```sql
   SELECT durationMs, endpoint, status, swapId, idpk, cycleId FROM WalletCall
   WHERE appName = 'EnergyShark E1' AND durationMs > 5000 SINCE 30 minutes ago LIMIT 20
   ```
   Con el `idpk` se abre la ejecución en Step Functions para ver cuántas veces reintentó.
   Las llamadas hechas desde las Lambdas están en los logs:
   `SELECT * FROM Log WHERE event = 'WalletCall' AND numeric(durationMs) > 5000`.

**Primera acción.**

- Si son 429 de una o pocas ejecuciones que reintentan sin parar, es un bug de la política de
  reintentos y además cuenta como abuso para el curso. Se apaga el flag de la saga, que vuelve
  al flujo de la E2, y se abre un issue con los `idpk`.
- Si la wallet está lenta para todos, no se reinicia nada: no ayuda, y los reintentos con la
  misma `Idempotency-Key` son seguros. Se avisa en el canal del curso y se vigila que al cierre no
  queden reservas retenidas (alerta "Saga atascada").

**Resuelta** cuando el p95 vuelve bajo el umbral y New Relic cierra el issue, que aparece como
`CLOSED` en el feed.

**Ensayo.** `python3 scripts/demo_anomalia_7.py --segundos 6 --minutos 6` con el stack local y
la wallet falsa (`scripts/ensayos/README.md`).

## Consumidor detenido o atrasado

Agrupa cuatro condiciones: silencio en `city.TAL`, silencio en `market.TAL`, atraso y connector
que no late.

**Qué significa.** connector dejó de procesar una cola, la procesa con atraso o perdió el broker.
Sin `city.TAL` no llegan los eventos de la wallet: las sagas no se reanudan, el ledger no se
actualiza y falta el `status-statement` del ciclo. Sin `market.TAL` el comprador no ve ofertas.

**Dónde mirar.**

1. El contenedor y cuál consumidor está atrasado:
   ```bash
   dc ps
   sudo docker inspect --format '{{json .State.Health.Log}}' energyshark-e1-connector-1
   ```
   El healthcheck nombra al consumidor sin señal de vida: `observer`, `ciudad` o `mercado`.
2. El log de connector. Un bucle de `reintentando en N s` indica que no llega al broker, un
   `ACCESS_REFUSED` o un 403 son las credenciales, y `Escuchando la cola ...` confirma que se
   conectó:
   ```bash
   dc logs --since 30m connector | tail -100
   ```
3. Qué cola se calló y desde cuándo:
   ```sql
   SELECT count(*), max(lagMs) FROM InboundMessage WHERE appName = 'EnergyShark E1'
   FACET feed TIMESERIES 1 minute SINCE 1 hour ago
   ```
4. Si connector está sano y conectado pero `city.TAL` no trae nada, puede ser la central: se
   pregunta en el canal del curso si a otras ciudades les pasa lo mismo.
5. Si el problema es el atraso con connector sano, el lento es master: *APM → Transactions →
   `POST /internal/messages`* y la base en *Databases*.

**Primera acción.**

- Con connector `unhealthy` o sin consumir: `dc restart connector`. Es seguro, porque los
  mensajes sin ACK vuelven a la cola y master descarta los repetidos por `idpk`. Después se
  confirma en el log que dice `Escuchando la cola city.TAL.q` y, con el mercado encendido,
  `Escuchando el feed de mercado en la cola market.TAL`.
- Con un error de credenciales, no se reinicia en bucle: se revisa `CITY_BROKER_PASSWORD` en el
  `.env` con el rol 1.
- Con master lento, se reinicia la réplica trabada (`dc restart master-1`); Nginx manda el
  tráfico a la otra mientras tanto.

Al volver, las sagas que esperaban un evento pudieron haber llegado a su timeout y pasado por
`Reconciliar`. Se revisa que la alerta "Saga atascada" no se dispare al cierre.

**Resuelta** cuando las dos colas vuelven a tener mensajes, el p95 de `lagMs` baja del umbral y
connector queda `(healthy)`.

**Ensayo.** `python3 scripts/demo_anomalia_5.py --modo broker` corta el broker local unos
segundos.

## Ledger desviado

Agrupa dos condiciones: desvío al cierre y sin verificar.

**Qué significa.** En la conciliación del cierre, el saldo local no coincidía con
`GET /balance`. La conciliación ya dejó los saldos locales iguales a los de la wallet, que es la
fuente de verdad (AD5), así que el nodo sigue bien hacia adelante. Lo que importa es encontrar el
evento que se perdió o se aplicó dos veces, y saber si el reporte de ese ciclo salió con los
números equivocados.

**Dónde mirar.**

1. La línea del log, que trae el `cycleId` y la diferencia por activo:
   ```bash
   dc logs --since 1h master-1 master-2 | grep "Ledger desviado al cierre"
   ```
2. El detalle de la última conciliación, con `localBefore`, `wallet` y `delta`, en
   `GET /wallet/balance-status`.
3. Qué evento falta, comparando lo que recibimos con lo que dice la wallet para ese ciclo:
   ```sql
   SELECT event_type, count(*) FROM wallet_events WHERE cycle_id = '<cycleId>' GROUP BY 1;
   SELECT kind, asset, sum(amount) FROM wallet_statements WHERE cycle_id = '<cycleId>' GROUP BY 1, 2;
   ```
   En el feed, filtrado por ese ciclo, se ve cada swap con sus eventos. Si la diferencia está en
   `held`, casi siempre hay un swap que quedó propuesto y cuyo `swap-expired` o `swap-cancelled`
   no se aplicó.
4. Los eventos de la wallet que llegaron y no se aplicaron (duplicados o descartados) aparecen en
   `GET /message-log?message_type=swap-settled`, y lo mismo con los otros tipos.
5. El reporte del ciclo, en `GET /cycles/<cycleId>`, para compararlo con lo que dice la wallet.

**Primera acción.** No se corrige ningún saldo a mano: la conciliación ya lo hizo. Si el evento
nunca llegó, la causa está en el consumidor (ver la entrada anterior). Si llegó y se aplicó mal o
dos veces, es un bug: se abre un issue con el `cycleId`, el `delta` y el evento.

Con la condición **sin verificar**, la conciliación falló. `GET /wallet/balance-status` muestra el
error en `synchronization.error`. Se reintenta sola cada 3 minutos; si el error es de la wallet,
corresponde mirar la entrada "Wallet lenta".

**Resuelta** cuando la conciliación siguiente sale con `deviated` en false y la causa está
identificada.

## Saga atascada o fallando

Agrupa dos condiciones: atascada después de `closesAt` y tasa de fallas.

**Qué significa.** Con la condición **atascada**, una ejecución siguió abierta 60 segundos
después de `closesAt` o quedó una reserva local sin liberar. Se rompe la medida de AD7 y la
oferta publicada muestra un `remaining` que ya no existe. Con la condición **fallando**, más del
30 % de las ejecuciones del ciclo terminaron en falla o timeout, sin contar los rechazos normales
como `SWAP_NOT_PROPOSED`.

**Dónde mirar.**

1. El resumen del ciclo:
   ```sql
   SELECT * FROM SagaCycleSummary WHERE appName = 'EnergyShark E1' SINCE 1 hour ago
   ```
   Interesan `cycleId`, `openAfterClose`, `retainedReservations`, `failed` y `timedOut`.
2. En Step Functions, filtrar por *Running* en las dos máquinas. En el historial de cada
   ejecución abierta se ve en qué estado espera y desde cuándo.
3. Si espera un evento (`EsperarCierre` o `Proponer`) más allá de su timeout, se busca ese
   `swapId` en el feed. Si el evento de la wallet llegó pero la saga no se reanudó, el consumidor
   no encontró el task token: `dc logs --since 1h connector master-1 master-2 | grep <swapId>`.
4. Para la condición **fallando**, el filtro es *Failed*, y el error del último `Catch` dice la
   causa. Un `IDEMPOTENCY_MISMATCH` (422) es un bug, un 401 es la API key de la wallet, un 404 es
   un swap que no existe y `States.Timeout` es la wallet lenta o un evento que no llegó.

**Primera acción.**

- **Atascada:** si una ejecución quedó colgada más allá de sus timeouts, es un bug. Se detiene
  desde la consola (*Stop execution*) y se libera su reserva con el endpoint de compensación de
  master (I3, documentado por el rol 2 en `docs/ciclo-negociacion.md`). Se confirma en el feed
  que salió un `offer-updated` con el `remaining` real.
- **Fallando** con 401: la API key de la wallet, que está en Secrets Manager (rol 1). Con 422:
  se apaga el flag de la saga para volver al flujo de la E2 y se abre un issue. Con 429 o 5xx:
  ver "Wallet lenta".

**Resuelta** cuando el resumen del ciclo siguiente trae `openAfterClose` y
`retainedReservations` en 0 y la tasa de fallas baja del 30 %.

## Outbox con atraso

Agrupa dos condiciones: atraso y sin retiros.

**Qué significa.** Hay mensajes comprometidos que no salen. Si entre ellos está el
`negotiation-report` y el periodo de cierre está abierto, hay 50 000 créditos en juego. Si es un
mensaje de la oferta, el mercado ve una oferta que ya no existe; si es un inicio de saga, el
swap no arranca.

**Dónde mirar.**

1. Qué está pendiente y desde cuándo:
   ```sql
   SELECT id, payload ->> 'type' AS tipo, routing_key, created_at, claimed_at,
          now() - created_at AS edad
   FROM outbox WHERE sent_at IS NULL ORDER BY id LIMIT 20;
   ```
   Lo primero es saber si hay un `negotiation-report`.
2. Si `claimed_at` está vacío, nadie retira la outbox: es connector (ver "Consumidor detenido").
   Si tiene fecha y es vieja (más de 60 segundos), connector retira pero no logra publicar. El
   log de connector dice si falla la confirmación del broker o la conexión. Si la fila es un
   inicio de saga, el error está en el log del relay que la publica en Step Functions (un
   `AccessDenied` es un permiso de IAM).
3. La evolución:
   ```sql
   SELECT max(oldestPendingAgeSeconds), max(pending) FROM OutboxLag
   WHERE appName = 'EnergyShark E1' TIMESERIES 1 minute SINCE 1 hour ago
   ```

**Primera acción.**

- Con connector caído o `unhealthy`: `dc restart connector`. Las filas siguen ahí y salen al
  volver, con el mismo `idpk` (AD8).
- Con el broker inalcanzable, nada local lo arregla. Si el reporte está pendiente y `validUntil`
  se acerca, se avisa en el canal del curso con el `cycleId`.
- Con un `AccessDenied` de Step Functions, el permiso `states:StartExecution` del relay (rol 1).
- Nunca se borra una fila ni se marca `sent_at` a mano: el mensaje se perdería.

**Resuelta** cuando `oldestPendingAgeSeconds` vuelve a 0, que AD8 promete en 60 segundos tras
recuperarse, y el reporte del ciclo tiene `reportSentAt` en `GET /cycles/<cycleId>`.

**Ensayo.** `python3 scripts/ensayo_caida_contenedor.py` y las pruebas de caos de AD8 del rol 3.

## Después de cada alerta

Se anota en el issue o en el canal del grupo la hora, el `cycleId`, qué se vio, la causa y la
acción. Es el material de los post-mortems y de la pregunta de la demo sobre qué cambiarían.
