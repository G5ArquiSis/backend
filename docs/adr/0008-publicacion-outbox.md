# ADR-0008: Publicación confiable y reanudación durable

Fecha: 2026-11-30. Estado: propuesta para revisión grupal. Responsable: ROL3.

## Escenario AD8
Fuente: caída del backend o del broker. Estímulo: interrupción entre commit y
publicación. Ambiente: mercado abierto/cierre. Artefacto: PostgreSQL outbox y relay.
Respuesta: recuperar el mismo envelope sin regenerar idpk/msgId; confirmar solo
tras publisher confirm o StartExecution. Medidas: cero cambios sin mensaje,
cero mensajes perdidos, backlog cero en <=60s desde recuperación; reporte dentro
de validUntil si la recuperación deja margen. Medir con scripts de caos locales
(y repetir en producción bajo coordinación del grupo), no confundir con tests unitarios.

## Alternativas y decisión
Publicar antes/después de commit deja una doble escritura sin atomicidad. Una
transacción distribuida con RabbitMQ/AWS no está disponible. Elegimos outbox
transaccional existente, polling y claims con SKIP LOCKED. La garantía es al menos
una vez; no exactamente una vez. Un fallo tras publicación y antes de confirmar
puede repetir el mensaje, siempre con el envelope original. Los receptores deduplican
por idpk. La ejecución Standard se identifica por name=idpk y conserva input estable.

## Alcance
Reportes, offer/offer-updated/offer-withdrawn e inicios de saga pasan por outbox.
También bid/bid-accepted/bid-rejected por consistencia con E2 y tareas ROL2.
ACK/NACK de transporte no necesitan outbox: confirmar al broker ocurre después de
persistir en master; su redelivery se maneja por protocolo. No se cambia AD5.
El relay intercepta start-execution: nunca lo publica como AMQP.

## Callbacks
Tokens en PostgreSQL, nunca logs/feed. Eventos wallet ya persistidos se buscan
al registrar un token (callback temprano). Se registra una entrega pendiente y
se envía después del commit AD5. Si AWS falla, queda pendiente; si se pierde su
respuesta se reintenta el mismo token, y un token ya completado es benigno solo
cuando el adaptador distingue ese estado. Timeout se registra explícitamente.
No se confirma el callback antes de la respuesta del gateway.

## Fronteras
SagaGateway es un puerto con start(machine,name,input), resume(token,output),
fail(token,error). Fake local para pruebas. ROL1 provee adaptador AWS e IAM;
no introducir boto3 en lógica de negocio. No activar SAGA_ENABLED sin adaptador.
Claims tienen lease; la recuperación no garantiza 60s si el lease/poll/configuración
o el corte exceden el margen. Configurar lease <60s y probar con dos réplicas.

## Proceso
Documento escrito antes del código ROL3 de esta sesión. Sin commits creados:
versionar el ADR primero, luego implementación, siguiendo Gitflow y dos revisiones.
