# Auditoría de atomicidad ROL3

| Cambio local | Mensaje durable | Punto de escritura / commit |
|---|---|---|
| Posición y campos del reporte | negotiation-report | cycle_repository._enqueue_report llama _enqueue; run_due_work confirma la misma sesión |
| Oferta nueva/modificada/retirada | offer/offer-updated/offer-withdrawn | market.seller._publish llama enqueue_publish sin commit propio; el caller confirma estado y mensaje juntos |
| Bid y reserva AD4 | start-execution | saga.integration.enqueue_start crea SagaRun/outbox en la sesión del handler/arbitraje; no llama a AWS allí |
| Aviso de swap | bid-accepted | saga.repository.notify encola envelope estable; respuesta queued no significa publicado |
| Liberación de reserva | offer-updated | saga.repository.compensate y restore_offer_remaining comparten sesión y commit; después de lastOfferAt no publicar fuera de ventana |

Outbox guarda payload completo, msgId/idpk, destino, claimed_at y sent_at.
SKIP LOCKED y lease20s coordinan masters. El reenvío no regenera el envelope.
serve_city_queue habilita confirm_delivery; publish_pending confirma a master
solo al regresar basic_publish. Nack/Unroutable no confirma sent_at.
StartExecution se separa antes del publish y se confirma en master tras la respuesta.
ACK/NACK de recepción quedan fuera de outbox, según ADR-0008.

Pruebas: test_saga_integration (rollback reserva/inicio y liberación única),
test_saga_callbacks (inicio aceptado con commit perdido, callbacks tempranos/tardíos),
test_saga_relay (inicio nunca AMQP, error no confirmado), tests previos de outbox.
Ensayo real local: scripts/chaos_outbox_e3.py; proceso writer termina después de
commit, RabbitMQ se detiene y se reinicia, el relay de ensayo conserva identidad.
Este ensayo usa un writer/relay instrumentado, no una caída de EC2 ni la máquina
ASL de producción. Los ensayos de mercado completos existentes están en
scripts/ensayos/README.md y deben repetirse en el stack integrado.
