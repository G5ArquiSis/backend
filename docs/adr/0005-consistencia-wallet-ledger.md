# ADR-0005: Consistencia entre ledger local y wallet v3

Estado: Propuesto (documentación previa a la implementación completa).

## Contexto

En v3 la wallet es la autoridad de saldos CR y KWH. El nodo conserva un ledger
append-only para trazabilidad y decisiones, pero el stream AMQP puede entregar
eventos duplicados, atrasados o fuera de orden; un HTTP 202 no es liquidación.

## Alternativas

1. Confiar sólo en la proyección local: rápido, pero no detecta las pérdidas de eventos
   o snapshots fuera de orden.
2. Consultar la wallet en cada operación: saldo correcto al instante de la lectura, pero
   consume cuota para consultar el historial, aumenta latencia y no preserva explicación histórica.
3. Eventos idempotentes más reconciliación periódica: proyección rápida, auditoría
   completa y recuperación desde balance y statement oficiales.

## Decisión

Elegimos la tercera alternativa. 

Se decide utilizar PostgreSQL para almacenar los eventos recibidos de la Wallet, manteniendo un 
registro de cada uno y evitando duplicados mediante la restricción `UNIQUE(idpk)`. Es importante 
distinguir este identificador de `data.idpk`, ya que este último corresponde a la operación HTTP 
original y puede aparecer en distintos eventos.

Para mantener la consistencia de los saldos, los snapshots solo se actualizan cuando llega 
información más reciente. Además, se utiliza un bloqueo transaccional compartido para evitar que 
distintos procesos modifiquen los saldos simultáneamente, incluso cuando todavía no existe un 
registro previo. En el caso de los swaps, su estado se determina a partir de los eventos recibidos,
considerando que un error al aceptar una operación no significa necesariamente que el swap haya 
sido rechazado.

También se decide implementar un mecanismo de reconciliación entre el ledger local y la Wallet, 
que es la fuente oficial de los saldos. Para esto, se consultan todas las páginas de 
`GET /statement` y se almacenan sus movimientos utilizando `entryId` para evitar duplicados, 
incluyendo ajustes (`adjustment`) y penalizaciones (`penalty`). Luego, se comparan los saldos 
locales con los obtenidos mediante `GET /balance`, registrando los valores anteriores, los 
oficiales y sus diferencias. Si se detectan discrepancias, se actualizan los saldos disponibles 
(`available`) y retenidos (`held`) según la información de la Wallet. De esta forma, se evita 
contabilizar nuevamente operaciones como `transfer` o `trade-recorded`.

La reconciliación se ejecuta automáticamente cada 180 segundos y después del cierre de cada ciclo,
 aprovechando el mecanismo existente de consulta de la outbox. Para evitar que las solicitudes 
 HTTP a la Wallet retrasen el envío de mensajes, se utiliza un worker con su propia sesión de base
  de datos. Además, PostgreSQL permite coordinar las distintas réplicas del sistema para evitar 
  ejecuciones simultáneas. Si ocurre algún error, este queda registrado y la operación se vuelve
   a intentar después de un intervalo definido, evitando generar ciclos de reintentos continuos.

Finalmente, se mantiene el formato y la ventana de envío de `negotiation-report` establecidos 
por el protocolo v3, asegurando que los cambios en la gestión de saldos no alteren el 
funcionamiento del cierre de cada ciclo.

## Consecuencias

La wallet siempre prevalece para mostrar el saldo autoritativo. La proyección
local puede divergir temporalmente, pero el delta debe ser visible y explicable.
Los cupos locales son compartidos dentro del proceso, por lo que la reconciliación 
debe respetar 300 lecturas/minuto y manejar los errores 429/503.

Los timestamps no constituyen secuencias globales, por lo que empates o eventos ausentes
se resuelven consultando el balance. 
Una paginación incompleta nunca publica una corrección parcial.

## Escenario AD5

Fuente: wallet. Estímulo: swap-settled duplicado, trade-recorded anterior al
settled, y 202 perdido. Ambiente: operación normal. Artefacto: aplicación de
eventos y ledger. Respuesta: aplicar cada evento una vez, tolerar desorden y
reconciliar. Medida: saldo al cierre igual a GET /balance o delta explicado.

## Post-mortem (después de la demo)

### Qué prometía el escenario

El escenario combinaba tres estímulos de la wallet, un `swap-settled` duplicado, un `trade-recorded` que llega antes que su `swap-settled` y un 202 cuya respuesta se pierde. La respuesta prometida era aplicar cada evento una sola vez, tolerar el desorden y reconciliar, y la medida era que el saldo al cierre fuera igual al de `GET /balance` o que la diferencia quedara explicada.

### Qué pasó en la E2

Según `docs/gates-e2.md`, al 6 de noviembre `MARKET_ENABLED` y `WALLET_ENABLED` seguían apagados en producción, así que lo que sigue se apoya sobre todo en el código y sus pruebas, y la tabla de evidencia muestra lo que alcanzó a correr con datos reales. La parte de los eventos funcionó como se diseñó. `wallet_events` tiene `UNIQUE(idpk)` y un evento repetido queda en `message_log` como duplicado sin volver a aplicarse. Los saldos se toman de `balancesAfter` solo cuando el evento es más reciente que el snapshot guardado, con un desempate fijo cuando dos timestamps coinciden. La prueba `test_permutations_duplicates_and_cycleless_events` aplica los tres eventos de un swap dos veces cada uno, en cinco órdenes aleatorios, y siempre termina con el mismo saldo y tres eventos aplicados. Para el 202 perdido, el cliente de la wallet reintenta con la misma `Idempotency-Key` y `reconcile_pending_swap_proposals` asocia un `swap-proposed` que llegó antes que la respuesta HTTP. La reconciliación corre cada 180 segundos y una vez por cierre, protegida con un advisory lock para que solo una réplica llame a la wallet.

Donde la decisión quedó corta fue en la segunda mitad de la medida. `reconcile` guarda en `wallet_reconciliations` el saldo local anterior, el oficial y la diferencia, y después copia el oficial sobre el snapshot local. Con eso el saldo queda igual al de `GET /balance` por construcción, así que esa parte de la medida se cumple siempre y no dice mucho. Lo que importa es la diferencia antes de copiar, y ahí el sistema la deja visible (aparece en el detalle de cada ciclo) pero no la explica. Nada relaciona un delta con su causa, sea un evento perdido, una multa (`penalty`), un `adjustment` o un evento que todavía no llega. El campo `entries_imported` cuenta los asientos nuevos de `/statement` en esa misma pasada y sirve de pista, pero no de explicación.

Hubo además dos efectos que no se vieron al escribir el ADR. El primero es el orden entre la reconciliación del cierre y el reporte. Ambas se disparan desde `/outbox/claim`, pero el reporte se arma dentro de la petición (`run_due_work`) y la reconciliación corre como tarea de fondo después de responder. En el retiro en que vence `report_due_at`, el `negotiation-report` sale con el snapshot local y la reconciliación llega después. Si esta cambia los saldos, `_correct_stale_reports` manda un segundo reporte con otro `idpk` antes de `validUntil`. El reporte final queda bien, pero cuesta mensajes extra y depende de que el ciclo siga abierto. El segundo efecto es que cada reconciliación vuelve a leer `/statement` completo desde el principio, con un techo de 100 páginas de 100 asientos. El costo crece con el historial, y si la wallet devuelve el historial completo, cuando este pase ese techo la reconciliación va a fallar siempre sin corregir nada.

### Evidencia

Los valores salen de `scripts/evidencia_postmortems.sql` corrido contra la base de producción con el periodo de operación de la E2. Los asientos de AD5.6 son los que la wallet devolvió en `GET /statement`.

| Medida | Consulta | Valor en la E2 |
|---|---|---|
| Eventos de la wallet aplicados, por tipo | AD5.1 | _por completar_ |
| Eventos repetidos que llegaron y no se aplicaron de nuevo | AD5.2 | _por completar_ |
| Swaps con `trade-recorded` recibido antes que `swap-settled` | AD5.3 | _por completar_ |
| Conciliaciones del cierre con diferencia distinta de cero, sobre el total | AD5.4 | _por completar_ |
| Detalle de cada diferencia del cierre y su explicación | AD5.5 | _por completar_ |
| Asientos de `/statement` por tipo (`swap`, `transfer`, `penalty`, `adjustment`) | AD5.6 | _por completar_ |
| Ciclos que debían reporte, con reporte enviado sin error, corregido por un cambio de saldo y reenviado tras `REPORT_TOO_EARLY` | AD5.7 | _por completar_ |

### Qué cambiaríamos

Se mantendría la idempotencia por `idpk` y el uso de `balancesAfter`, que resolvieron los duplicados y el desorden sin lógica especial por tipo de evento. Lo que cambiaría es que la reconciliación explique su propia diferencia. Al importar `/statement`, se sumarían por activo los asientos nuevos que no tienen un evento aplicado en `wallet_events` (multas, ajustes, transferencias de la central) y se guardaría como "delta explicado". Lo que sobre sería el "delta sin explicar", que es el único número que debería alertar. En la E3 esta señal ya existe como evento `LedgerReconciliation` y alimenta la alerta de ledger desviado al cierre (I5, `docs/alertas.md`), con su entrada en el runbook. También se invertiría el orden del cierre, de modo que el reporte espere a que la reconciliación del ciclo termine (o se arme con su resultado) en vez de corregirse después, y se leería `/statement` filtrado por `cycleId`, que el cliente de la wallet ya permite, en vez de leerlo entero cada vez. Con la saga de la E3 la aplicación de eventos sigue igual y además reanuda la ejecución que esperaba ese evento, así que un delta sin explicar al cierre pasa a ser también la señal de que alguna ejecución quedó esperando un evento que nunca llegó.
