# ADR-0006: Estrategia de mercado como configuración versionada



- **Estado:** propuesto

- **Fecha:** 2026-11-06

- **Responsable:** Rol C

- **Área del enunciado:** AD6



## Contexto



El comportamiento del mercado depende de distintos parámetros de estrategia: precio y cantidad de la oferta, política de aceptación de bids, tiempo de espera de compra (`span`) y política de selección de ofertas.



Estos parámetros son utilizados tanto por el lado vendedor como por el comprador. El contrato interno `StrategyConfig` y la función `get_active_strategy(cycle_id)` permiten que ambos lados consulten una configuración común: C utiliza el precio, la cantidad y la política de aceptación; D utiliza el `span` y la política de selección.



El requisito AD6 considera que durante la ejecución del sistema se pueden modificar parámetros de estrategia, incluso a mitad de un ciclo. Los cambios deben aplicarse en el siguiente ciclo, sin redeploy ni reinicio, y debe quedar registrado qué estrategia se utilizó en cada ciclo.



Esta trazabilidad también es necesaria para el experimento RF06, que debe relacionar los resultados de cada ciclo con el `span` efectivamente utilizado.



## Alternativas consideradas



1. **Configuración definida en código o variables de entorno.**

  - Ventajas: implementación sencilla y fácil de mantener.

  - Desventajas: los cambios requieren modificar el código o el entorno y desplegar o reiniciar el servicio. No satisface el requisito de administración dinámica.



2. **Configuración mutable única, consultada en cada operación.**

  - Ventajas: permite modificar parámetros mediante una API sin redeploy.

  - Desventajas: una modificación a mitad de ciclo podría provocar que distintas operaciones utilicen configuraciones diferentes. Además, dificulta reconstruir qué estrategia se ejecutó durante un ciclo.



3. **Configuraciones versionadas con activación por ciclo y snapshot persistido.**

  - Ventajas: permite modificar parámetros sin reiniciar el sistema, mantener una estrategia consistente durante cada ciclo y registrar qué versión se utilizó.

  - Desventajas: requiere persistir versiones de configuración, administrar su activación y guardar un snapshot asociado a cada ciclo.



## Decisión



Se propone utilizar configuraciones de estrategia versionadas y persistidas en PostgreSQL, separando las políticas de mercado del mecanismo que las ejecuta.



Cada configuración contendrá los parámetros definidos por el contrato `StrategyConfig`: precio o fórmula de la oferta, cantidad, política de aceptación de bids, `span` de espera de compra y política de selección de ofertas.



Las políticas se representarán mediante identificadores y parámetros validados. Su lógica de ejecución permanecerá implementada en el backend, evitando almacenar o ejecutar código arbitrario como configuración.



El funcionamiento será el siguiente:



1. Los cambios realizados desde la API de administración se guardarán como una nueva versión de la estrategia.

2. La configuración modificada no alterará los ciclos que ya se encuentran en ejecución.

3. Al iniciar un nuevo ciclo, se seleccionará la última configuración disponible para ese ciclo.

4. La configuración seleccionada se persistirá como un snapshot asociado al `cycle_id`.

5. Durante ese ciclo, las operaciones de mercado utilizarán el snapshot correspondiente, sin volver a consultar una configuración que pueda cambiar a mitad de la ejecución.

6. La función `get_active_strategy(cycle_id)` permitirá obtener la configuración correspondiente al ciclo. C y D utilizarán la misma versión.

7. Los cambios efectuados durante un ciclo quedarán disponibles para el siguiente, sin requerir redeploy ni reinicio del backend.



El snapshot conservará los parámetros efectivamente utilizados, especialmente el `span`, para permitir reconstruir la estrategia aplicada en cada ciclo y relacionarla con los resultados del experimento RF06.



## Consecuencias y tradeoffs



- Los parámetros de estrategia podrán modificarse desde la API de administración sin desplegar nuevamente el backend.

- Los cambios tendrán efecto a partir del siguiente ciclo, evitando alterar operaciones en curso.

- C y D utilizarán una configuración común y consistente para cada ciclo.

- Los snapshots permitirán identificar qué estrategia se ejecutó en cada ciclo.

- RF06 podrá atribuir los resultados del experimento al `span` efectivamente utilizado.

- Se agrega complejidad por la persistencia, versionamiento y administración de configuraciones.

- La incorporación de una política algorítmica completamente nueva seguirá requiriendo implementar su mecanismo en el backend; la configuración permitirá seleccionar entre las políticas que ya estén implementadas.



## Post-mortem (después de la demo)

### Qué prometía el escenario

AD6 pedía poder cambiar la estrategia mientras el sistema corre, incluso a mitad de un ciclo, con el cambio aplicado desde el ciclo siguiente, sin redeploy ni reinicio, y dejando registrado qué estrategia se usó en cada ciclo. Esa trazabilidad era la base del experimento RF06, que tenía que atribuir los resultados de cada ciclo al `span` realmente usado.

### Qué pasó en la E2

La decisión se implementó como se propuso y es, de las tres, la que menos se apartó del ADR. Las versiones de `strategy_versions` no se modifican nunca, y tanto `PUT /strategy` como `PATCH /strategy/offer` solo crean una versión nueva. El snapshot del ciclo se guarda en `cycle_strategy_snapshots` la primera vez que se llama a `get_active_strategy(cycle_id)`, lo que ocurre al recibir el status-statement a través de `ensure_offer_for_cycle`, incluso si TAL no tiene energía para vender. Vendedor y comprador leen el mismo snapshot, y el comprador además guarda en cada bid el `span_seconds` con que lo envió. La prueba `test_cycle_snapshot_is_immutable_and_new_cycle_uses_latest_version` crea una versión, abre un ciclo, crea otra versión y comprueba que el ciclo abierto conserva la primera y el siguiente toma la segunda.

La mejor evidencia de que la decisión sirvió es el propio experimento de span (`docs/experimento-span.md`). En la corrida controlada del 7 de noviembre se cambió el span entre 10, 30 y 90 segundos con `PUT /strategy` entre ciclos, sin reiniciar `master`, durante nueve ciclos. Como cada bid llevaba el span del snapshot de su ciclo, `GET /experiments/span` pudo agrupar los resultados por span sin anotaciones a mano. Con span 10 se cubrió el 66,7 % del déficit, con un costo efectivo de 0,755 veces el baseline y 21 bids en 55 mensajes, mientras que con 30 y 90 segundos se cubrió el 83,3 % a 0,656 veces el baseline, con 8 y 6 bids respectivamente. Esa corrida fue en el stack local con una contraparte simulada, porque a la fecha de ese informe el comprador seguía apagado en la EC2 y la corrida con ciclos reales quedó pendiente.

Lo que salió peor fue más sutil. El snapshot no lo crea la apertura del ciclo sino la primera lectura de la estrategia, que con el mercado encendido ocurre dentro de la misma transacción del status-statement. Pero `ensure_offer_for_cycle` no hace nada si `MARKET_ENABLED` está apagado, y tampoco llega a leer la estrategia si el status-statement viene sin el bloque de mercado completo. Al menos hasta el 6 de noviembre el mercado estuvo apagado en producción (`docs/gates-e2.md`). En esos casos el ciclo se abre sin snapshot, y la primera lectura posterior (un bid que llega o el comprador) toma la versión vigente en ese momento, aunque se haya creado después de abrir el ciclo. La consulta AD6.3 revisa cuántos ciclos con mercado tienen snapshot y cuántos lo tomaron dentro de los 5 segundos siguientes al status-statement. Además, las versiones guardan qué cambió y cuándo, pero no quién lo cambió ni por qué, así que la trazabilidad responde a "qué estrategia se usó" y no a "por qué se usó esa".

### Evidencia

Los valores salen de `scripts/evidencia_postmortems.sql` corrido contra la base de producción con el periodo de operación de la E2. Los del experimento local son los de `docs/experimento-span.md`.

| Medida | Fuente | Valor |
|---|---|---|
| Versiones creadas en el periodo, con su span y el primer ciclo que la usó | AD6.1 | _por completar_ |
| Versiones creadas con un ciclo abierto que terminaron aplicándose a ese mismo ciclo (debe ser 0) | AD6.2 | _por completar_ |
| Ciclos con mercado, con snapshot y con snapshot tomado al llegar el status-statement | AD6.3 | _por completar_ |
| Bids cuyo span no coincide con el del snapshot de su ciclo (debe ser 0) | AD6.4 | _por completar_ |
| Déficit cubierto y costo sobre el baseline por span, corrida local | `docs/experimento-span.md` | 66,7 % y 0,755 con 10 s, 83,3 % y 0,656 con 30 s y con 90 s |

### Qué cambiaríamos

Se mantendría el modelo de versiones inmutables con snapshot por ciclo, que permitió hacer el experimento sin redeploy y sin anotar a mano qué span correspondía a cada ciclo. Lo que cambiaría es tomar el snapshot siempre al aplicar el status-statement, con el mercado encendido o apagado, para que el ciclo quede ligado a su versión desde el primer instante y no dependa de quién lea primero. También se agregaría a cada versión el usuario que la creó (el `sub` del token de Auth0) y un motivo corto, y se mostraría la versión usada en el historial de ciclos. En la E3 la estrategia sigue decidiendo y la saga solo ejecuta, así que la versión del snapshot debería viajar en la entrada de cada ejecución de la saga. Así una ejecución que termine mal se puede atribuir a la estrategia que la originó. Por último, quedaría hacer la corrida del experimento con ciclos reales, que es la única forma de saber si la ventaja de los spans largos se mantiene con vendedores reales y no con uno simulado.
