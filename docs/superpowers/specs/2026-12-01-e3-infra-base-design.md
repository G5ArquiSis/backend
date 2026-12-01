# E3 · Base de infraestructura como código (Rol 1, iteración 1)

Estado: diseño aprobado en conversación el 2026-12-01. Fuente de requisitos: enunciado E3
(§ 1 Saga, § 3 Operación, § 4 Requisitos: RNF02, RNF03, G03, G05).

## Objetivo

Dejar el camino de infraestructura de la E3 funcionando de punta a punta antes de que lleguen el
contrato de tareas de la saga (I1, Rol 2) y la especificación de alertas (I5, Rol 4), de modo
que lo que venga después sea cambiar contenido y no infraestructura:

1. Reporte inicial de Prowler tomado **antes** de cualquier cambio en la cuenta.
2. Terraform con estado remoto compartido y un CI que aplica lo nuevo al mergear a `main`.
3. Una saga de humo (Step Functions Standard + Lambda + callback) desplegada desde código.
4. El adaptador `SagaGateway` (I2) que usarán el relay y el consumidor de connector.

Queda **fuera** de esta iteración: máquinas reales de vendedor y comprador, alertas de New
Relic e integración con CloudWatch, ruta SSE en API Gateway y reparaciones de Prowler.

## Decisiones

| Decisión | Elección | Motivo |
|---|---|---|
| Herramienta IaC | Terraform | Describe recursos existentes sin importarlos; la ASL se carga como JSON |
| Estado | S3 con `use_lockfile` (Terraform ≥ 1.10) | Compartido por grupo y CI, sin tabla de DynamoDB |
| Quién aplica | El CI al mergear a `main` (solo el stack `live`) | Consistente con el deploy automático actual |
| Estructura | Tres stacks: `bootstrap`, `live`, `recreate` | Un merge no puede duplicar la infraestructura existente |
| Frontend (S3 + CloudFront) | Descrito en `backend/infra/recreate` | Un solo lugar desde donde recrear la cuenta |

Alternativas descartadas: un stack con interruptor `crear_base` (cambiar una variable recrea
producción) e importar lo existente (el enunciado lo desaconseja y arriesga modificar producción).

## Estructura

```
backend/infra/
  README.md        uso de cada stack; forma parte del runbook
  bootstrap/       estado LOCAL (en .gitignore); se aplica una vez, a mano, con el perfil energyshark
  live/            backend S3, key live.tfstate; el CI lo aplica en main
  recreate/        backend S3, key recreate.tfstate; el CI solo valida; nunca se aplica en esta cuenta
```

Todos los stacks: región `us-east-2`, `default_tags` con `Project=energyshark`,
`ManagedBy=terraform` y `Stack=<nombre>`. Todo recurso creado lleva prefijo `energyshark-`.

### `bootstrap/`

- **Bucket de estado** `energyshark-tfstate-<account_id>`: bloqueo de acceso público, cifrado
  SSE-S3, versionado, política que niega todo acceso sin TLS (`aws:SecureTransport = false`).
- **Permissions boundary** `energyshark-boundary` (política administrada): permite los servicios
  que usan las cargas de trabajo (Step Functions, Lambda, CloudWatch Logs, Secrets Manager de
  `energyshark/*`, X-Ray) y niega IAM, Organizations, Account y Billing.
- **Rol `energyshark-ci-terraform`**: trust OIDC de GitHub con
  `sub = repo:G5ArquiSis@334693360/backend@1391425536:ref:refs/heads/main` y `aud = sts.amazonaws.com`
  (mismo proveedor OIDC que ya usa `energyshark-ci-backend`). Permisos:
  - lectura y escritura del estado (`s3:GetObject/PutObject/DeleteObject` en el bucket, para el lockfile);
  - administrar `states`, `lambda`, `logs`, `secretsmanager`, `cloudwatch` y `budgets` solo sobre
    recursos `energyshark-*` de la cuenta y la región;
  - `iam:CreateRole`/`PutRolePolicy`/`AttachRolePolicy` solo con la condición
    `iam:PermissionsBoundary = energyshark-boundary` y sobre roles `energyshark-*`;
    `iam:PassRole` solo sobre roles `energyshark-*` hacia `lambda.amazonaws.com` y `states.amazonaws.com`;
  - nada sobre IAM de roles existentes.
- **Política `energyshark-ec2-saga`** adjunta al rol existente `energyshark-ec2` (no modifica lo
  que el rol ya tiene): `states:StartExecution` y `states:DescribeExecution` sobre
  `stateMachine:energyshark-*` y `execution:energyshark-*:*`; `states:SendTaskSuccess`,
  `SendTaskFailure` y `SendTaskHeartbeat` sobre `*` (no admiten restricción por recurso).
  Vive en `bootstrap` para que el CI nunca escriba IAM sobre un rol sin boundary.

Salidas: nombre del bucket y ARN del rol del CI (se cargan como variables del repo en GitHub).

### `live/` (iteración 1)

- **Secreto** `energyshark/wallet-api-key`: solo el contenedor (`aws_secretsmanager_secret`,
  sin `secret_version`). El valor se carga una vez con `aws secretsmanager put-secret-value` y
  nunca pasa por código ni por estado.
- **Budget** `energyshark-serverless`: mensual, filtrado a los servicios Step Functions y Lambda,
  avisos al 80 % real y 100 % proyectado. Correos en la variable `budget_emails`, que el CI recibe
  de una variable de GitHub (no en el repo).
- **Saga de humo**:
  - Lambda `energyshark-saga-smoke` (python3.12, código en `backend/saga/smoke/handler.py`,
    empaquetado con `archive_file`): registra en su log el task token y el input, devuelve `{}`.
  - Rol `energyshark-saga-smoke-lambda` con boundary: solo escribir su grupo de logs.
  - Grupo de logs `/aws/lambda/energyshark-saga-smoke`, retención 14 días.
  - Máquina Standard `energyshark-saga-smoke`: un estado `Task` con recurso
    `arn:aws:states:::lambda:invoke.waitForTaskToken`, `TimeoutSeconds = 300`, que termina en
    `Succeeded`; ante `States.Timeout` o error termina en `Fail`. Logging de nivel `ERROR` a su grupo
    de logs (retención 14 días).
  - Rol `energyshark-saga-smoke-sfn` con boundary: `lambda:InvokeFunction` solo sobre esa Lambda,
    permisos de entrega de logs de Step Functions.
- La saga de humo se reemplaza por las máquinas reales cuando exista I1.

### `recreate/`

Describe lo creado a mano en la E1/E2 para recrearlo en una cuenta limpia. No se aplica aquí;
el CI solo corre `fmt` y `validate` (`terraform init -backend=false`).

- Red y EC2: VPC por defecto (data source), security group (22 restringido por variable, 80, 443),
  instancia `t3.micro` Ubuntu 24.04 con el perfil `energyshark-ec2`, IMDSv2 obligatorio, volumen cifrado.
- ECR: `energyshark-master` y `energyshark-connector`, escaneo al push, lifecycle de 10 imágenes.
- IAM: rol `energyshark-ec2` (ECR read-only + SSM core) y rol `energyshark-ci-backend`
  (equivalente a `deploy/iam/*.json`).
- API Gateway HTTP `energyshark-api`: integración `HTTP_PROXY` a `https://melchort.me/{proxy}`,
  rutas por método (no `ANY`), `GET /health` pública, autorizador JWT de Auth0, stage `$default`
  con throttling 50/100, CORS, dominio `api.melchort.me` con certificado de ACM.
  El header `x-gateway-secret` se lee de un parámetro SSM `SecureString` que se crea antes del stack.
- Frontend: bucket S3 privado + CloudFront con OAC, dominio `app.melchort.me`.

Los valores dependientes de la cuenta (dominios, ARN de certificados, issuer y audience de Auth0)
son variables con ejemplo en `recreate/terraform.tfvars.example`.

## CI: `.github/workflows/infra.yml`

Workflow separado del deploy de imágenes.

- **Pull request** que toque `infra/**` o `saga/**`: `terraform fmt -check -recursive` y
  `validate` de los tres stacks, sin credenciales.
- **Push a `main`** que toque `infra/live/**` o `saga/**`: `init` + `plan` + `apply -auto-approve`
  de `live` asumiendo `energyshark-ci-terraform` por OIDC. `concurrency` de grupo único para no
  aplicar dos veces en paralelo (el lockfile es la segunda defensa).
- Versión de Terraform fijada (`hashicorp/setup-terraform`, `~> 1.10`); `.terraform.lock.hcl`
  commiteado.
- Variables de GitHub nuevas: `TF_STATE_BUCKET`, `TF_ROLE_ARN`, `BUDGET_EMAILS`.

## Adaptador `SagaGateway` (I2)

Archivo `connector/saga_gateway.py` (connector aloja al relay y al consumidor, que son quienes
inician y reanudan sagas). Se agrega `boto3` a `connector/requirements.txt`.

```python
class SagaGateway(Protocol):
    def start(self, state_machine_arn: str, name: str, payload: dict) -> str: ...
    def resume(self, task_token: str, output: dict) -> None: ...
    def fail(self, task_token: str, error: str, cause: str) -> None: ...
```

- `Boto3SagaGateway`: cliente `stepfunctions` con la región de `AWS_REGION`; credenciales del rol
  de la instancia (en EC2) o del perfil local.
  - `start` llama a `StartExecution` con `name` = idpk y devuelve el `executionArn`.
    `ExecutionAlreadyExists` se trata como éxito y devuelve el ARN de la ejecución existente
    (`arn:...:execution:<máquina>:<name>`): un mensaje reenviado no crea una segunda saga.
  - `resume`/`fail` llaman a `SendTaskSuccess`/`SendTaskFailure`. `TaskTimedOut` y
    `InvalidToken` se propagan como `TokenVencido` (la saga ya no espera ese evento; el consumidor
    lo registra y sigue).
  - Errores de throttling o 5xx: los reintenta botocore (modo `standard`); si persisten, se propagan.
- `FakeSagaGateway`: en memoria, registra llamadas y simula `ExecutionAlreadyExists`; para los
  tests del Rol 3.
- Nuevas variables de entorno de connector, documentadas en `.env.example`: `AWS_REGION` y los ARN
  de las máquinas (`SAGA_SMOKE_ARN` en esta iteración).

## Prowler inicial

Antes de aplicar `bootstrap`: Prowler v5 en un venv aislado del scratchpad, proveedor `aws`,
perfil `energyshark`, región `us-east-2` más los servicios globales. Salidas HTML y CSV a
`backend/docs/prowler/inicial/`. Se revisa que el reporte no contenga secretos antes de
commitearlo. Si el usuario `melchort-cli` no tiene permisos de lectura suficientes
(`SecurityAudit` + `ViewOnlyAccess`), se reporta y se decide con el usuario antes de ampliar permisos.

## Verificación

- **Tests unitarios** (`connector/tests/test_saga_gateway.py`): `botocore.stub.Stubber` cubre
  `start` normal, `ExecutionAlreadyExists`, `resume`, `fail` y `TaskTimedOut` → `TokenVencido`;
  el fake cumple el protocolo. Corren en el CI actual (ruff + pytest).
- **Terraform**: `fmt -check` y `validate` de los tres stacks en local y en CI; `plan` de `live`
  revisado antes del primer merge.
- **Humo real** (`scripts/smoke_saga.py`): con el adaptador hace `start`, lee el token del log de
  la Lambda (CloudWatch Logs), hace `resume` y comprueba `SUCCEEDED` con `DescribeExecution`;
  repite `start` con el mismo nombre y comprueba que no se crea otra ejecución. Se corre una vez en
  local y una vez en la EC2 dentro del contenedor connector (prueba el rol real).

## Riesgos

- **Task tokens fuera de IaC.** El enunciado incluye su almacenamiento en lo que debe salir de
  IaC; el reparto los deja en Postgres. Lo justifican los ADR de AD7/AD8; si no se acepta,
  una tabla DynamoDB en `live` es un cambio acotado.
- **Rol de CI poderoso.** Mitigado con prefijo, región, boundary obligatorio, trust solo sobre
  `main` y sin IAM sobre roles existentes. Se revisa en el Prowler posterior.
- **Costo.** Standard cobra por transición; la saga de humo solo corre a mano. El budget cubre
  Step Functions y Lambda.
- **Memoria de connector.** Tiene `mem_limit: 128m`; boto3 se importa de forma diferida y la
  prueba en la EC2 usa un contenedor aparte. Cuando el Rol 3 lo use en el consumidor, medir y
  ajustar el límite.
- **IMDSv2 desde contenedores.** Con hop limit 1 un contenedor no llega al rol de la instancia;
  hay que subirlo a 2 en la EC2 actual (cambio en producción, se confirma antes) y `recreate`
  ya lo declara.

## Notas de implementación (agregadas al planificar)

- `recreate/` se organiza en archivos por área (`ec2.tf`, `ecr.tf`, `iam.tf`, `apigateway.tf`,
  `frontend.tf`) en vez de módulos: no hay reutilización que los justifique.
- `bootstrap` tiene dos variables solo para una cuenta limpia: `create_github_oidc_provider`
  (en la del grupo el proveedor ya existe) y `attach_ec2_saga_policy` (el rol de la EC2 lo crea
  `recreate`, que necesita el bucket de `bootstrap`).
- `recreate` reutiliza `deploy/iam/ci-backend-*.json` y `deploy/ec2-setup.sh` como fuente única.
