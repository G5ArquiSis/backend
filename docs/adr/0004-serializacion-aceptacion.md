# ADR-0004: Serialización de la aceptación de bids

- **Estado:** propuesto
- **Fecha:** 2026-11-06
- **Responsable:** Rol C
- **Área del enunciado:** AD4

## Contexto

El mercado permite que varias ciudades envíen bids simultáneamente a una misma oferta. El vendedor debe procesar estas solicitudes sin comprometer más energía de la que tiene disponible.

El escenario de AD4 considera bids cuya cantidad combinada supera el `remaining` de una oferta, con 40 ms de diferencia.

La respuesta esperada es que los bids se procesen secuencialmente por oferta. Cada bid se acepta o rechaza entero: se acepta únicamente si su cantidad cabe en el `remaining` disponible; de lo contrario, se rechaza con `QUANTITY_UNAVAILABLE` e informa `available`, para que el comprador pueda solicitar el resto mediante un segundo bid. Nunca deben existir dos swaps contra la misma cantidad.

El backend opera con dos réplicas de `master` sobre PostgreSQL. Por lo tanto, un mecanismo de sincronización en memoria no garantiza coordinación entre ambas.

## Alternativas consideradas

1. **Bloqueo de fila en PostgreSQL (`SELECT FOR UPDATE`).**
   - Ventajas: coordina transacciones entre réplicas mediante la base compartida.
   - Desventajas: requiere persistir el estado necesario para administrar las cantidades comprometidas y las reservas.

2. **Actualización condicional atómica en PostgreSQL.**
   - Ventajas: permite validar y modificar una cantidad mediante una operación atómica.
   - Desventajas: requiere diseñar cuidadosamente las transiciones y la recuperación de reservas.

3. **Cola de procesamiento por oferta.**
   - Ventajas: permite procesar bids secuencialmente.
   - Desventajas: requiere coordinación entre réplicas y manejo de la propiedad de la cola.

4. **Serialización en memoria.**
   - Ventajas: implementación sencilla dentro de un proceso.
   - Desventajas: no coordina las dos réplicas y no ofrece persistencia ante reinicios.

## Decisión

Se propone adoptar el bloqueo por oferta en PostgreSQL, acompañado de reservas persistidas por bid.

Cada oferta tendrá un registro persistido que permitirá coordinar las solicitudes concurrentes. Todas las aceptaciones de bids sobre una misma oferta deberán utilizar el mismo mecanismo de bloqueo.

El flujo será el siguiente:

1. Iniciar una transacción y comprobar si el bid ya fue procesado, identificándolo por su `idpk`. Si existe, devolver la misma decisión sin generar otra reserva.
2. Bloquear el registro de la oferta mediante `SELECT ... FOR UPDATE`.
3. Calcular la cantidad disponible considerando el `remaining` y las reservas activas de otros bids.
4. Si la cantidad solicitada no cabe completa, rechazar el bid con `QUANTITY_UNAVAILABLE` e informar `available`. No se aceptan bids parcialmente.
5. Si la cantidad cabe, registrar una reserva persistente asociada al bid y confirmar la transacción.
6. Fuera de la transacción, proponer el swap a la wallet mediante `POST /swaps`. Los reintentos de esta operación deben utilizar la misma `Idempotency-Key`.
7. Cuando llegue `swap-proposed`, confirmar la propuesta y enviar `bid-accepted` al comprador con el `swapId` y el `swapToken`.
8. Si la wallet rechaza la propuesta antes de confirmarla, liberar la reserva y responder `bid-rejected`.
9. Si un swap ya propuesto termina rechazado, cancelado o expirado, liberar la reserva. Si se liquida (`swap-settled`), consumirla, actualizar el `remaining` y publicar `offer-updated`.

Las reservas deben gestionarse mediante transiciones persistidas e idempotentes, para evitar liberarlas o consumirlas más de una vez ante eventos duplicados.

Las llamadas HTTP a la wallet se realizarán fuera de la transacción de PostgreSQL. Así evitamos mantener bloqueada una oferta durante una operación de red potencialmente lenta.

Ante un timeout o error ambiguo al proponer un swap, la reserva se conservará hasta conocer el resultado. No se debe liberar energía cuya situación todavía no está resuelta.

## Consecuencias y tradeoffs

- Los bids sobre una misma oferta se procesan secuencialmente.
- Las ofertas diferentes pueden procesarse en paralelo.
- El bloqueo y las reservas persistidas permiten coordinar las dos réplicas de `master`.
- Los bids duplicados no generan aceptaciones, reservas ni swaps adicionales.
- Se agrega complejidad por la persistencia de reservas y el manejo de sus estados.
- La implementación debe contemplar la recuperación de operaciones pendientes después de reinicios o fallas de comunicación con la wallet.
- El `remaining` solo se actualiza cuando el swap se liquida. Las reservas activas se consideran al calcular la cantidad disponible.

## Post-mortem (después de la demo)

### Qué prometía el escenario

El escenario de AD4 pedía que dos bids sobre una misma oferta, separados por 40 ms y con una cantidad combinada mayor que el `remaining`, se resolvieran uno después del otro. El que cabe se acepta entero y el otro se rechaza con `QUANTITY_UNAVAILABLE` informando `available`, sin que existan nunca dos swaps contra la misma cantidad. De ahí salen dos medidas que se pueden revisar con datos, que lo liquidado en cada oferta nunca supere lo ofrecido y que toda reserva termine consumida o liberada antes de que cierre su ciclo.

### Qué pasó en la E2

Según `docs/gates-e2.md`, al 6 de noviembre `MARKET_ENABLED` y `WALLET_ENABLED` seguían apagados en producción, así que lo que sigue se apoya sobre todo en el código y sus pruebas, y la tabla de evidencia muestra lo que alcanzó a correr con datos reales. El núcleo de la decisión se implementó tal como se propuso. `apply_bid_message` (`master/app/market/bids.py`) registra el bid con `INSERT ... ON CONFLICT` sobre su `idpk`, bloquea la fila de `seller_offers` con `SELECT ... FOR UPDATE` y decide dentro de la misma transacción, así que las dos réplicas de `master` quedan serializadas por PostgreSQL y no por memoria. La prueba `test_two_concurrent_bids_cannot_reserve_the_same_remaining` reproduce el estímulo exacto del escenario, con dos bids de 400 kWh contra una oferta de 600, procesados al mismo tiempo en sesiones distintas y con marcas de tiempo separadas por 40 ms, y siempre termina con una sola reserva, un rechazo `QUANTITY_UNAVAILABLE` con `available` 200 y un `remaining` de 200. La llamada a `POST /swaps` quedó fuera de la transacción y sus reintentos usan la misma `Idempotency-Key`, como pedía el ADR.

La implementación se apartó del ADR en dos puntos. El primero es que el `remaining` se descuenta en el momento de reservar y no al liquidar, y un evento terminal fallido (`swap-expired`, `swap-cancelled` o `swap-rejected` por `INSUFFICIENT_ASSET`) lo devuelve. Con un solo contador el cálculo quedó más simple que llevar reservas aparte, y la oferta publicada muestra lo que de verdad está libre, lo que evita bids que igual iban a ser rechazados. El costo es que una reserva que no termina deja esos kWh invisibles para todos. El segundo punto es que un bid repetido con el mismo `idpk` no recibe otra vez la decisión, solo se registra como duplicado en `message_log` (`test_duplicate_rejected_bid_does_not_enqueue_second_response`). Eso cumple lo importante, que no haya una segunda reserva ni un segundo swap, pero si la primera respuesta no le llegó al comprador, este solo se entera cuando vence su propio span.

El problema de fondo apareció en las reservas que no terminan. Cuando la wallet responde a `POST /swaps` con un error que el código considera definitivo, que es cualquiera fuera de 429, 502, 503 y 504 (incluido un 500), el bid pasa a `wallet_error` y la reserva se conserva a propósito, porque el código interpreta que un error de la llamada no equivale a un `swap-rejected`. Pero en ese caso no existe `swapId`, así que nunca llega un evento terminal que la libere, y al cerrar el mercado `close_market` solo marca la oferta como cerrada sin tocar los bids. Lo mismo ocurre con un bid `reserved` cuya propuesta sigue fallando por timeouts o errores 5xx hasta el cierre. El ADR decía que la reserva se mantiene hasta conocer el resultado, pero no definió quién declara el resultado cuando este nunca llega. En la práctica esa energía queda fuera de la oferta el resto del ciclo y el bid aparece para siempre como "en curso" en `GET /strategy/swaps`. La consulta AD4.4 del script de evidencia cuenta exactamente estos casos.

### Evidencia

Los valores salen de `scripts/evidencia_postmortems.sql` corrido contra la base de producción con el periodo de operación de la E2.

| Medida | Consulta | Valor en la E2 |
|---|---|---|
| Bids recibidos por resultado (aceptados, `QUANTITY_UNAVAILABLE`, `wallet_error`, otros) | AD4.1 | _por completar_ |
| Pares de bids de ciudades distintas sobre la misma oferta con menos de 1 s de diferencia, y cuántos terminaron con un rechazo | AD4.2 | _por completar_ |
| Ofertas en que lo liquidado superó lo ofrecido (debe ser 0) | AD4.3 | _por completar_ |
| Bids sin estado terminal después del cierre de su ciclo, y kWh retenidos | AD4.4 | _por completar_ |
| Mediana de segundos entre reserva e intento de propuesta | AD4.5 | _por completar_ |
| Bids repetidos por el comprador que se descartaron como duplicados | AD4.6 | _por completar_ |

### Qué cambiaríamos

Se mantendría el bloqueo de fila, que resolvió la concurrencia entre réplicas sin piezas adicionales. Lo que cambiaría es el final de la reserva, que tiene que tener un dueño. Un 4xx distinto de 429 significa que la wallet no creó el swap, así que la reserva se puede liberar de inmediato y responder `bid-rejected`. Un 500, en cambio, es tan ambiguo como un timeout y debería reintentarse con la misma `Idempotency-Key` igual que un 502. La espera quedaría solo para esos casos ambiguos, con `lastBidAt` como límite, pasado el cual la reserva se libera y se publica el `remaining` real. Esto es justamente lo que agrega la saga del vendedor de la E3 (AD7), donde cada swap termina en un estado explícito y la rama de compensación libera la reserva. La medida de AD7 "ninguna reserva local retenida al cierre del ciclo" es la misma consulta AD4.4, así que sirve para comparar la E2 con la E3. Por último, ante un bid duplicado se reenviaría la decisión ya guardada en `seller_bids` en vez de solo registrarlo, que era lo que prometía el paso 1 del ADR.
