# ADR-0007: Saga orquestada del swap

Fecha: 2026-11-30
Estado: conversado y aprobado por el grupo

## Decisión y alternativas
El flujo E2 distribuye llamadas, esperas y recuperación entre workers y handlers.
Conservar esa coreografía minimiza cambios, pero dificulta seguir y limitar una
operación. Una transacción distribuida con wallet/broker no está disponible.
Elegimos dos máquinas Standard de Step Functions (infraestructura del rol 1),
con tareas Python reutilizables y callbacks del consumidor (rol 3).
La estrategia AD6 decide, la saga ejecuta. AD5 sigue aplicando el ledger a partir
de eventos, nunca desde un HTTP 202 ni desde el resultado de una Lambda.
El flag SAGA_ENABLED mantiene E2 como camino por defecto. La reserva, su inicio
por outbox y su liberación deben ser transaccionales; rol 3 conecta el inicio.

## Escenario en seis partes
Fuente: contraparte y wallet. Estímulo: propuesta lenta, comprador ausente o evento
perdido. Ambiente: mercado abierto con dos masters y tareas reejecutables.
Artefacto: sagas vendedor/comprador y persistencia de reservas.
Respuesta: liquidado, rechazado o compensado; las reservas no liquidadas se liberan
una sola vez, y cada mensaje iniciador identifica una ejecución única.
Medida: cero ejecuciones abiertas a closesAt+60s; cero reservas retenidas al cierre.
Objetivos adicionales por ciclo: >=99% de operaciones terminales antes de closesAt;
0 compensaciones dobles; 0 operaciones HTTP con una clave distinta al reintentarse.
La API de señales entrega numeradores, denominadores y muestras; no se presume
cumplimiento sin datos reales. El rol 1 mide además ejecuciones AWS efectivas.

## Fronteras y compensación
La compensación no revierte un swap liquidado: libera solamente reservas locales
no liquidadas, después de confirmar un resultado terminal de wallet. Un timeout
solo no autoriza restaurar energía. Si GET devuelve proposed, primero cancelar;
accepted requiere esperar/reconciliar. Cada espera tiene timeout y debe conducir
a reconciliación; EsperarCierre vence en expiresAt+5s, nunca queda sin plazo.
El rol 3 guarda el task token ANTES de la escritura HTTP. Una tarea reejecutada
conserva el input, sus claves y el expiresAt original. Callback temprano se resuelve
con el registro durable del rol 3. Los tokens no aparecen en transiciones públicas.

## Costos y cuotas
Estimación parametrizada: 72 ciclos/día * swaps/ciclo * transiciones/swap * precio
por transición, más invocaciones y GB-segundos Lambda. Para 2 swaps/ciclo y 12
transiciones: 1 728 transiciones/día, 51 840 en 30 días; no incluye reintentos.
El rol 1 debe completar precio de región, free tier y duración/memoria medidas antes
de activar; no se afirma un precio AWS sin verificar. Esperas Standard no consumen
Lambda. Los cupos wallet son por ciudad: las tareas usan un permiso distribuido en
master; no basta un limitador en memoria de cada Lambda.

## Proceso
Este ADR se crea antes del código de saga de esta sesión. El requisito de commit
anterior exige versionarlo antes de la implementación; no se altera el historial
ni se afirma que exista un commit que aún no se creó.


Ejemplo orientativo verificado contra https://aws.amazon.com/step-functions/pricing/
(consulta 2026-11-30): Standard en US East N. Virginia usa USD 0.000025 por
transición y 4 000 transiciones mensuales gratuitas. 51 840 transiciones darían
(51 840-4 000)*0.000025 = USD 1.196/mes solo en Step Functions, si el free tier
está disponible. Lambda y transferencia se suman; la región real y el uso efectivo
los valida ROL1. No es una medición de nuestra cuenta ni una promesa de costo.
