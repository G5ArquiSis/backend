# Infraestructura como código (E3, RNF02)

Terraform ≥ 1.10, región `us-east-2`. Tres stacks con estados separados en el bucket
`energyshark-tfstate-<cuenta>` (locking nativo de S3, sin DynamoDB).

| Stack | Qué contiene | Quién lo aplica |
|---|---|---|
| `bootstrap/` | Bucket del estado, rol `energyshark-ci-terraform` (OIDC, solo `main`), permissions boundary `energyshark-boundary`, política `energyshark-ec2-saga` del rol de la EC2 | A mano, con un perfil administrador |
| `live/` | Todo lo nuevo de la E3: secreto de la wallet (sin valor), budget de Step Functions + Lambda, saga de humo, alertas en New Relic; después, las máquinas reales | El CI (`.github/workflows/infra.yml`) al mergear a `main` |
| `recreate/` | EC2, SG, ECR, IAM, API Gateway y frontend creados a mano en la E1/E2 | Nadie en esta cuenta: el CI solo lo valida. Sirve para recrear todo en una cuenta limpia |

## Reglas

- **Nunca aplicar `recreate` en la cuenta del grupo**: crearía una segunda EC2, otro API, etc.
- **Ningún secreto en código ni en el estado.** El valor de la API key de la wallet se carga una
  vez, a mano:

      aws secretsmanager put-secret-value --secret-id energyshark/wallet-api-key --secret-string '<valor>'

- **El CI solo puede crear roles `energyshark-saga-*` con el boundary.** Un rol de una Lambda o
  máquina nueva debe llamarse así y declarar `permissions_boundary = local.boundary_arn`, o el
  apply falla por permisos.
- Los permisos de la EC2 hacia Step Functions viven en `bootstrap` (el CI no escribe IAM sobre
  roles existentes).
- Un cambio en `live` se revisa en el PR como cualquier código: al mergear se aplica solo.

## Uso local

    cd infra/<stack>
    AWS_PROFILE=energyshark terraform init -backend-config="bucket=energyshark-tfstate-242627333688"
    AWS_PROFILE=energyshark terraform plan    # live necesita -var='budget_emails=["..."]'

## Variables del repo en GitHub (Actions → Variables)

| Variable | Valor |
|---|---|
| `TF_STATE_BUCKET` | salida `state_bucket` de `bootstrap` |
| `TF_ROLE_ARN` | salida `ci_role_arn` de `bootstrap` |
| `BUDGET_EMAILS` | lista JSON, por ejemplo `["a@x.cl","b@x.cl"]` |
| `NEW_RELIC_ACCOUNT_ID` | ID numérico de la cuenta de New Relic |

Secretos (Actions → Secrets): `NEW_RELIC_API_KEY` (User key de New Relic, no la license key) y
`ALERTS_WEBHOOK_TOKEN` (el mismo token Bearer que valida `/internal/alerts` en master).

## New Relic (alertas de la E3)

`live/newrelic.tf` gestiona la integración AWS de New Relic (métricas de Lambda y Step Functions
por polling), la política "EnergyShark E3" con sus condiciones (la especificación está en
`docs/alertas.md`), los destinos (correo del grupo y webhook al feed del panel), sus canales y el
workflow que los une. El rol `energyshark-newrelic-integration` que New Relic asume sale de
`bootstrap`: **hay que aplicar `bootstrap` antes del merge**, o el link de la cuenta falla. En
PR, `validar` corre con una `NEW_RELIC_API_KEY` ficticia (el provider la exige hasta para validar).

## Encender la saga

La saga (máquinas de estado y Lambda) está apagada: `saga_enabled` vale `false` por defecto. Hay
**una sola Lambda**, `energyshark-saga-tareas`, con el código del Rol 2 (`master/app/saga`, handler
`app.saga.lambda_handler.handler`, que despacha por `event["task"]`) detrás de un wrapper
(`live/lambda/saga_handler.py`) que lee la API key de la wallet desde Secrets Manager.

Antes de encender: cargar el valor de `energyshark/wallet-api-key` y el token de master
(conectividad Lambda -> master: ADR 0010, `docs/saga-contrato-i1.md`). Lo corre una persona, sin
dejar el valor en el historial ni en el repo:

```bash
# 1. Generar el token (32 bytes aleatorios) y guardarlo en Secrets Manager.
TOKEN="$(openssl rand -base64 32 | tr '+/' '-_' | tr -d '=\n')"
aws secretsmanager put-secret-value --region us-east-2 \
  --secret-id energyshark/saga-internal-token --secret-string "$TOKEN"
# 2. En la EC2 (SSM), agregar SAGA_INTERNAL_TOKEN=<mismo valor> a /opt/energyshark/.env y
#    reiniciar master y connector (docker compose ... up -d). Nunca commitear ese valor.
unset TOKEN
```

Además, en el `.env` de la EC2 (salidas `saga_vendedor_arn` y `saga_comprador_arn` de `live`):
`SAGA_VENDEDOR_ARN`, `SAGA_COMPRADOR_ARN`, `AWS_REGION=us-east-2` y
`SAGA_GATEWAY_FACTORY=app.saga.aws_gateway:crear_gateway`; master las lee para iniciar ejecuciones y
reanudar callbacks con el rol de la instancia.

Para rotarlo se repiten los dos pasos (y se reinicia master y connector; la Lambda toma el nuevo
valor en su próximo cold start). Luego `saga_enabled = true` en
`live`: la variable del repo `SAGA_ENABLED=true` (Settings → Variables) llega al job como
`TF_VAR_saga_enabled`; se aplica en el próximo `aplicar-live` (merge a main o reejecución). El CI corre
`scripts/build_saga_lambda.sh`, que deja el código en `infra/live/build/package` y las dependencias
(httpx y PyJWT, `live/saga-layer-requirements.txt`) en `infra/live/build/layer/python`. Para probar
el empaquetado en local basta correr ese script.

Permisos del Rol 3: el rol de la EC2 ya recibe de `bootstrap/ec2_saga.tf` `states:StartExecution`
(máquinas `energyshark-*`), `DescribeExecution` y `SendTaskSuccess/Failure/Heartbeat`; no hay nada
que agregar en `live`.

## Recrear desde una cuenta limpia

1. `bootstrap` con estado local y
   `-var create_github_oidc_provider=true -var attach_ec2_saga_policy=false` (sin `backend.tf`);
   luego restaurar `backend.tf` y migrar su estado al bucket (`terraform init -migrate-state`).
2. Crear el parámetro SSM `/energyshark/gateway-secret` (SecureString) y los certificados de ACM
   (us-east-2 para el API, us-east-1 para CloudFront).
3. `recreate` con un `terraform.tfvars` basado en `terraform.tfvars.example`; agregar en el DNS
   los CNAME de las salidas.
4. `bootstrap` otra vez, sin variables (adjunta `energyshark-ec2-saga`).
5. Cargar las variables de GitHub y mergear: el CI aplica `live`.
6. Cargar el valor del secreto de la wallet y el `.env` de la EC2 (ver `docs/infraestructura.md`).

## Prueba de humo de la saga

Desde local (prueba el patrón de callback):

    AWS_PROFILE=energyshark python scripts/smoke_saga.py todo

Desde la EC2 (prueba el rol real de la instancia). Usa un contenedor aparte con la imagen de
connector, no `docker exec` en el contenedor en marcha: este tiene 128 MB y boto3 no cabe junto
al consumidor.

    cd /opt/energyshark && source release.env
    sudo docker run --rm "$CONNECTOR_IMAGE" python -c "from saga_gateway import Boto3SagaGateway as G; print(G(region='us-east-2').start('<arn de la máquina>', 'smoke-ec2-1', {'nombre': 'smoke-ec2-1'}))"
    # en local:
    AWS_PROFILE=energyshark python scripts/smoke_saga.py token smoke-ec2-1
    # en la EC2, con ese token:
    sudo docker run --rm "$CONNECTOR_IMAGE" python -c "from saga_gateway import Boto3SagaGateway as G; G(region='us-east-2').resume('<token>', {'ok': True})"
    # en local: debe imprimir SUCCEEDED
    AWS_PROFILE=energyshark python scripts/smoke_saga.py estado smoke-ec2-1
