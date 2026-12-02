# ADR-0010: Conexión de la Lambda de la saga con master por Nginx y token bearer

- **Estado:** aceptado
- **Fecha:** 2026-12-01
- **Responsable:** Rol 1 de la E3
- **Área del enunciado:** AD1 (saga orquestada en Step Functions) y 3 · Operación

> Este ADR se commitea antes que los commits que implementan la decisión.

## Contexto

La Lambda `energyshark-saga-tareas` ejecuta las tareas de las sagas (ADR 0007) y, para
reservar, compensar, registrar transiciones o pedir permisos de tasa, llama a los endpoints
`/internal/saga/*` de master (`SAGA_MASTER_URL`). Hoy esas llamadas no pueden llegar: Nginx
responde 404 a todo `/internal/` porque esas rutas son de connector y viajan por la red de
Docker. La única excepción es `/internal/alerts`, el webhook de New Relic, que Nginx deja pasar
con una `location` exacta y que master protege con un token compartido en `Authorization: Bearer`.

La Lambda además necesita salir a la wallet de la central, que está en internet. Sin esto la
saga no puede encenderse (`saga_enabled = true`), y el pendiente quedó anotado en
`docs/saga-contrato-i1.md`.

## Alternativas consideradas

1. **Lambda dentro de la VPC de la EC2.** Llegaría a master por la IP privada sin exponer nada.
   Pero una Lambda en VPC pierde la salida a internet: para hablar con la wallet haría falta un
   NAT Gateway (costo fijo por hora, más tráfico) o un NAT en la propia EC2, que es otra pieza
   que mantener. Además hay que abrir el security group de la EC2 y master escucha solo en
   loopback detrás de Nginx.
2. **API Gateway privado o VPC Link hacia master.** Es la forma más aislada, pero exige un
   balanceador interno (NLB/ALB, también con costo fijo) y rehacer rutas y autorización del
   gateway, que hoy es una HTTP API pública pensada para el panel.
3. **Exponer solo `/internal/saga/` por Nginx con un token bearer compartido.** Repite el patrón
   ya probado de `/internal/alerts`: una `location` más específica que `/internal/` y un secreto
   que master compara en tiempo constante. Sin costo fijo y sin tocar la red; el riesgo es que
   la superficie queda en internet y depende del secreto.

## Decisión

Se elige la alternativa 3.

- **Nginx** (`energyshark-tls.conf`): `location ^~ /internal/saga/` proxea a master. El modificador
  `^~` hace que gane a `location /internal/` (que sigue devolviendo 404 al resto de `/internal/`).
  Solo se expone el prefijo con barra final, no `/internal/outbox`, `/internal/messages` ni
  `/internal/alerts` más allá de lo que ya estaba. En el archivo sin TLS (`energyshark.conf`) no
  se expone: tampoco está `/internal/alerts` allí, y un secreto bearer por HTTP plano se
  filtraría; ese archivo es solo el arranque previo al certificado.
- **master**: todo el router `/internal/saga` exige `Authorization: Bearer <SAGA_INTERNAL_TOKEN>`,
  comparado con `hmac.compare_digest` (mismo helper que el webhook de alertas). Token ausente o
  distinto responde 401; si `SAGA_INTERNAL_TOKEN` está vacío en master responde 503, de modo que
  la ruta nunca queda abierta. La verificación corre antes de validar el cuerpo.
- **Quien más llama a esas rutas** es connector (`POST /internal/saga/start/{id}`, relay del
  Rol 3) por la red de Docker. No se distingue "desde afuera" por IP o por header (Nginx y la red
  interna no dan una señal confiable); en cambio, el token se exige a todos y connector lo manda
  también, leyéndolo de la misma variable del `.env` compartido.
- **Lambda**: el wrapper lee en el cold start el secreto `energyshark/saga-internal-token`
  (`SAGA_INTERNAL_TOKEN_SECRET_ARN`) y lo expone como `SAGA_MASTER_TOKEN`; el cliente HTTP de
  `app.saga.lambda_handler` lo manda como bearer. El valor nunca queda en la configuración de la
  Lambda ni en el estado de Terraform. El mismo valor se carga en el `.env` de la EC2.

## Consecuencias y tradeoffs

- No hay costo fijo nuevo ni cambios de red; la Lambda mantiene su salida a internet hacia la
  wallet.
- La seguridad descansa en un único secreto compartido y en TLS. Rotarlo exige actualizar el
  secreto en Secrets Manager y el `.env` de la EC2 (y reiniciar master y connector). Un token
  filtrado permite operar el ledger de la saga, por lo que se genera aleatorio (32 bytes) y no
  se versiona.
- Las rutas de la saga pasan a ser alcanzables desde internet (protegidas): ya no valen las
  suposiciones "solo la red de Docker" de `/internal/saga/*`. Nginx limita el prefijo y master
  rechaza sin token antes de tocar la base.
- Si `SAGA_INTERNAL_TOKEN` queda vacío con la saga encendida, connector no podrá iniciar sagas
  (master responde 503) y la falla es visible en vez de silenciosa.
- Si más adelante conviene aislar la saga del internet público, esta decisión se puede
  reemplazar por la alternativa 1 o 2 sin cambiar el código de las tareas.

## Post-mortem (después de la demo)

Pendiente.
