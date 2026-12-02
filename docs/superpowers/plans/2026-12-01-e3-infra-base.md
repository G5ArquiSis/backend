# E3 · Base de IaC (Rol 1, iteración 1) · Plan de implementación

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** dejar Terraform (bootstrap / live / recreate) con estado en S3, un CI que aplica `live`
al mergear, una saga de humo en Step Functions desplegada desde código, el adaptador
`SagaGateway` (I2) en connector y el reporte inicial de Prowler.

**Architecture:** tres stacks de Terraform en `backend/infra/`. `bootstrap` se aplica a mano y
crea el bucket del estado, el rol OIDC del CI, el permissions boundary y la política de Step
Functions del rol de la EC2. `live` lo aplica el CI y contiene todo lo nuevo de la E3. `recreate`
solo describe lo existente y el CI solo lo valida. connector gana un puerto `SagaGateway` con
implementación boto3 y fake en memoria.

**Tech Stack:** Terraform ≥ 1.10 (provider `hashicorp/aws ~> 6.0`, `hashicorp/archive ~> 2.7`),
AWS Step Functions Standard, Lambda python3.12, boto3/botocore, pytest, GitHub Actions con OIDC,
Prowler v5.

**Spec:** `docs/superpowers/specs/2026-12-01-e3-infra-base-design.md`

## Global Constraints

- Región `us-east-2`; cuenta `242627333688`; perfil local `energyshark` (`AWS_PROFILE=energyshark`).
- Todo recurso nuevo con prefijo `energyshark-`; roles de cargas de trabajo con prefijo `energyshark-saga-`.
- `default_tags`: `Project=energyshark`, `ManagedBy=terraform`, `Stack=<bootstrap|live|recreate>`.
- Estado: bucket `energyshark-tfstate-<account_id>`, keys `bootstrap.tfstate`, `live.tfstate`, `recreate.tfstate`, `use_lockfile = true`, `encrypt = true`.
- OIDC `sub` del backend: `repo:G5ArquiSis@334693360/backend@1391425536:ref:refs/heads/main`.
- Ningún secreto en código, en `.tfvars` versionados ni en `.env` versionados. El valor de la API key de la wallet lo carga **el usuario**, nunca el agente.
- Docs, commits y comentarios en español. Commits sin `Co-Authored-By` ni "Generated with Claude Code".
- Nunca `CORSMiddleware` ni headers CORS en el backend.
- Python 3.12, ruff con `line-length = 100`.
- Toda acción que cambie la cuenta AWS (apply, modificar la EC2) o configuración de GitHub se confirma con el usuario antes de ejecutarla.
- El AI log (`docs/ai-logs/Melchort.md`) se escribe pero **no** se le hace stage ni commit.

## Mapa de archivos

| Archivo | Responsabilidad |
|---|---|
| `docs/prowler/inicial/` | Reporte inicial de Prowler (HTML + CSV) |
| `connector/saga_gateway.py` | Puerto `SagaGateway`, `Boto3SagaGateway`, `FakeSagaGateway`, `TokenVencido`, `arn_ejecucion` |
| `connector/tests/test_saga_gateway.py` | Tests del adaptador con `botocore.Stubber` y del fake |
| `connector/config.py` | Nuevas settings `aws_region`, `saga_smoke_arn` |
| `connector/requirements.txt` | `boto3` |
| `pyproject.toml` | `saga_gateway` en `known-first-party` |
| `.env.example` | `AWS_REGION`, `SAGA_SMOKE_ARN` |
| `.gitignore` | Artefactos de Terraform |
| `infra/bootstrap/*.tf` | Bucket de estado, boundary, rol CI, política EC2 → Step Functions |
| `infra/live/*.tf`, `infra/live/asl/saga-smoke.asl.json` | Secreto, budget, saga de humo |
| `saga/smoke/handler.py` | Lambda de humo (registra el task token) |
| `infra/recreate/*.tf`, `terraform.tfvars.example` | Descripción de EC2, ECR, IAM, API Gateway, frontend |
| `.github/workflows/infra.yml` | Validación en PR, apply de `live` en `main` |
| `.github/workflows/deploy.yml` | Ignorar `infra/**` y `saga/**` |
| `scripts/smoke_saga.py` | Prueba de humo real del callback |
| `infra/README.md`, `docs/infraestructura.md` | Runbook |

---

### Task 0: Herramientas y permisos (sin cambios en la cuenta)

**Files:** ninguno.

- [ ] **Step 1: Verificar Terraform**

Run: `terraform version`
Si no existe o es < 1.10: **pedir al usuario** que lo instale (`sudo apt install terraform` desde el
repositorio oficial de HashiCorp) o que autorice descargar el binario oficial desde
`releases.hashicorp.com` a `~/.local/bin`. No descargar sin autorización.

- [ ] **Step 2: Verificar permisos de lectura del usuario CLI para Prowler**

Run:
```bash
AWS_PROFILE=energyshark aws iam list-attached-user-policies --user-name melchort-cli
AWS_PROFILE=energyshark aws iam list-groups-for-user --user-name melchort-cli
```
Expected: `AdministratorAccess`, o bien `SecurityAudit` + `ViewOnlyAccess`. Si no alcanza,
detenerse y consultar al usuario antes de ampliar permisos.

- [ ] **Step 3: Preparar el venv de Prowler en el scratchpad (pedir confirmación para instalar desde PyPI)**

```bash
python3.12 -m venv "$SCRATCH/prowler-venv"
"$SCRATCH/prowler-venv/bin/pip" install --quiet prowler
"$SCRATCH/prowler-venv/bin/prowler" --version
```
`$SCRATCH` = directorio scratchpad de la sesión. Expected: `Prowler 5.x`.

---

### Task 1: Reporte inicial de Prowler (antes de tocar la cuenta)

**Files:**
- Create: `docs/prowler/inicial/prowler-inicial.html`, `docs/prowler/inicial/prowler-inicial.csv`, `docs/prowler/README.md`

- [ ] **Step 1: Correr Prowler en segundo plano (tarda 20–40 min)**

```bash
cd backend
AWS_PROFILE=energyshark "$SCRATCH/prowler-venv/bin/prowler" aws \
  -f us-east-2 \
  --output-formats csv html \
  -o "$SCRATCH/prowler-inicial" -F prowler-inicial
```
Mientras corre, avanzar con la Task 2 (no toca la cuenta).

- [ ] **Step 2: Revisar que el reporte no tenga secretos**

```bash
grep -E -c 'AKIA[0-9A-Z]{16}|-----BEGIN|aws_secret_access_key' "$SCRATCH"/prowler-inicial/*.csv || true
```
Expected: `0`. Si aparece algo, detenerse y consultar al usuario.

- [ ] **Step 3: Copiar el reporte y escribir el README**

```bash
mkdir -p docs/prowler/inicial
cp "$SCRATCH"/prowler-inicial/prowler-inicial.html "$SCRATCH"/prowler-inicial/prowler-inicial.csv docs/prowler/inicial/
```

`docs/prowler/README.md`:
```markdown
# Prowler (RNF03 · G05)

| Reporte | Fecha | Alcance |
|---|---|---|
| [`inicial/`](inicial/) | <fecha del escaneo> | Cuenta del grupo, `us-east-2` + servicios globales, antes de cualquier cambio de la E3 |

Comando (Prowler 5, perfil con `SecurityAudit` + `ViewOnlyAccess` como mínimo):

    prowler aws -f us-east-2 --output-formats csv html -o <dir> -F <nombre>

## Resumen del reporte inicial

| Severidad | FAIL |
|---|---|
| critical | <n> |
| high | <n> |
| medium | <n> |

Los 3 hallazgos a reparar (severidad media o superior) se eligen y documentan en la
iteración de reparaciones, con evidencia y el reporte posterior.
```
Reemplazar `<fecha del escaneo>` y los `<n>` con los valores reales:
```bash
python3 - <<'EOF'
import csv, collections, glob
f = glob.glob("docs/prowler/inicial/*.csv")[0]
c = collections.Counter()
for r in csv.DictReader(open(f), delimiter=";"):
    if r.get("STATUS") == "FAIL":
        c[r.get("SEVERITY")] += 1
print(c)
EOF
```

- [ ] **Step 4: Commit**

```bash
git add docs/prowler
git commit -m "docs: reporte inicial de Prowler (E3, RNF03)"
```

---

### Task 2: Adaptador `SagaGateway` (I2)

**Files:**
- Create: `connector/saga_gateway.py`, `connector/tests/test_saga_gateway.py`
- Modify: `connector/requirements.txt`, `connector/config.py` (clase `Settings`), `pyproject.toml` (`known-first-party`), `.env.example`

**Interfaces:**
- Produces (lo usan el Rol 3 y `scripts/smoke_saga.py`):
  - `class TokenVencido(Exception)`
  - `def arn_ejecucion(state_machine_arn: str, name: str) -> str`
  - `class SagaGateway(Protocol)`: `start(state_machine_arn: str, name: str, payload: dict[str, Any]) -> str`, `resume(task_token: str, output: dict[str, Any]) -> None`, `fail(task_token: str, error: str, cause: str) -> None`
  - `class Boto3SagaGateway(client=None, region: str | None = None)`
  - `class FakeSagaGateway` con atributos `ejecuciones: dict[str, dict]`, `reanudados: list[tuple[str, dict]]`, `fallados: list[tuple[str, str, str]]`, `tokens_vencidos: set[str]`

- [ ] **Step 1: Agregar boto3 y el módulo a ruff**

`connector/requirements.txt`, agregar al final:
```
boto3>=1.35,<2.0
```
`pyproject.toml`, en `known-first-party` agregar `"saga_gateway"`:
```toml
known-first-party = [
  "app", "config", "consumer", "events", "heartbeat", "master_client", "fake_wallet",
  "saga_gateway",
]
```
Run: `source .venv/bin/activate && pip install -r connector/requirements.txt`

- [ ] **Step 2: Escribir los tests (fallan)**

`connector/tests/test_saga_gateway.py`:
```python
"""Tests del adaptador SagaGateway (interfaz I2 de la E3)."""

import json
from datetime import UTC, datetime

import boto3
import pytest
from botocore.exceptions import ClientError
from botocore.stub import Stubber
from saga_gateway import Boto3SagaGateway, FakeSagaGateway, TokenVencido, arn_ejecucion

MAQUINA = "arn:aws:states:us-east-2:123456789012:stateMachine:energyshark-saga-smoke"
EJECUCION = "arn:aws:states:us-east-2:123456789012:execution:energyshark-saga-smoke:bid-1"


@pytest.fixture
def cliente():
    return boto3.client(
        "stepfunctions",
        region_name="us-east-2",
        aws_access_key_id="test",
        aws_secret_access_key="test",
    )


def test_arn_ejecucion_cambia_el_tipo_y_agrega_el_nombre():
    assert arn_ejecucion(MAQUINA, "bid-1") == EJECUCION


def test_start_envia_nombre_e_input_y_devuelve_el_arn(cliente):
    with Stubber(cliente) as stub:
        stub.add_response(
            "start_execution",
            {"executionArn": EJECUCION, "startDate": datetime(2026, 12, 1, tzinfo=UTC)},
            {"stateMachineArn": MAQUINA, "name": "bid-1", "input": json.dumps({"a": 1})},
        )
        assert Boto3SagaGateway(client=cliente).start(MAQUINA, "bid-1", {"a": 1}) == EJECUCION


def test_start_repetido_devuelve_la_ejecucion_existente(cliente):
    with Stubber(cliente) as stub:
        stub.add_client_error(
            "start_execution", service_error_code="ExecutionAlreadyExists", http_status_code=400
        )
        assert Boto3SagaGateway(client=cliente).start(MAQUINA, "bid-1", {"a": 1}) == EJECUCION


def test_start_propaga_otros_errores(cliente):
    with Stubber(cliente) as stub:
        stub.add_client_error(
            "start_execution", service_error_code="StateMachineDoesNotExist", http_status_code=400
        )
        with pytest.raises(ClientError):
            Boto3SagaGateway(client=cliente).start(MAQUINA, "bid-1", {})


def test_resume_envia_el_output_serializado(cliente):
    with Stubber(cliente) as stub:
        stub.add_response(
            "send_task_success", {}, {"taskToken": "tok", "output": json.dumps({"ok": True})}
        )
        Boto3SagaGateway(client=cliente).resume("tok", {"ok": True})
        stub.assert_no_pending_responses()


@pytest.mark.parametrize("codigo", ["TaskTimedOut", "InvalidToken", "TaskDoesNotExist"])
def test_resume_con_token_vencido_lanza_token_vencido(cliente, codigo):
    with Stubber(cliente) as stub:
        stub.add_client_error("send_task_success", service_error_code=codigo)
        with pytest.raises(TokenVencido):
            Boto3SagaGateway(client=cliente).resume("tok", {})


def test_fail_envia_error_y_causa(cliente):
    with Stubber(cliente) as stub:
        stub.add_response(
            "send_task_failure",
            {},
            {"taskToken": "tok", "error": "SwapRechazado", "cause": "SWAP_EXPIRED"},
        )
        Boto3SagaGateway(client=cliente).fail("tok", "SwapRechazado", "SWAP_EXPIRED")
        stub.assert_no_pending_responses()


def test_fail_con_token_vencido_lanza_token_vencido(cliente):
    with Stubber(cliente) as stub:
        stub.add_client_error("send_task_failure", service_error_code="TaskTimedOut")
        with pytest.raises(TokenVencido):
            Boto3SagaGateway(client=cliente).fail("tok", "E", "c")


def test_fake_no_crea_una_segunda_ejecucion_con_el_mismo_nombre():
    fake = FakeSagaGateway()
    primera = fake.start(MAQUINA, "bid-1", {"intento": 1})
    segunda = fake.start(MAQUINA, "bid-1", {"intento": 2})
    assert primera == segunda == EJECUCION
    assert fake.ejecuciones == {EJECUCION: {"intento": 1}}


def test_fake_registra_resume_y_fail_y_simula_tokens_vencidos():
    fake = FakeSagaGateway()
    fake.resume("a", {"ok": True})
    fake.fail("b", "E", "c")
    fake.tokens_vencidos.add("viejo")
    assert fake.reanudados == [("a", {"ok": True})]
    assert fake.fallados == [("b", "E", "c")]
    with pytest.raises(TokenVencido):
        fake.resume("viejo", {})
    with pytest.raises(TokenVencido):
        fake.fail("viejo", "E", "c")
```

- [ ] **Step 3: Verificar que fallan**

Run: `pytest connector/tests/test_saga_gateway.py -q`
Expected: error de colección `ModuleNotFoundError: No module named 'saga_gateway'`.

- [ ] **Step 4: Implementar el adaptador**

`connector/saga_gateway.py`:
```python
"""Puerto hacia AWS Step Functions: iniciar y reanudar sagas (interfaz I2 de la E3).

Lo usan el relay del outbox (inicio de la saga) y el consumidor (reanudación cuando llega el
evento de la wallet que la ejecución esperaba). El nombre de la ejecución es el idpk del mensaje
que la inicia: Step Functions no crea una segunda ejecución con un nombre ya usado, así que un
mensaje reenviado no produce una segunda saga.

boto3 se importa solo al construir `Boto3SagaGateway`: connector corre con poca memoria y no
debe cargarlo si la saga está apagada.
"""

from __future__ import annotations

import json
from typing import Any, Protocol

from botocore.exceptions import ClientError

# Errores de SendTask* que significan que la ejecución ya no espera ese token.
_ERRORES_TOKEN_VENCIDO = {"TaskTimedOut", "InvalidToken", "TaskDoesNotExist"}


class TokenVencido(Exception):
    """La ejecución ya no espera este token: venció, terminó o el token no es válido."""


def arn_ejecucion(state_machine_arn: str, name: str) -> str:
    """ARN de la ejecución `name` de una máquina de estados."""
    return state_machine_arn.replace(":stateMachine:", ":execution:", 1) + ":" + name


class SagaGateway(Protocol):
    def start(self, state_machine_arn: str, name: str, payload: dict[str, Any]) -> str: ...

    def resume(self, task_token: str, output: dict[str, Any]) -> None: ...

    def fail(self, task_token: str, error: str, cause: str) -> None: ...


class Boto3SagaGateway:
    """Implementación real. En la EC2 usa el rol de la instancia; en local, el perfil."""

    def __init__(self, client: Any = None, region: str | None = None) -> None:
        if client is None:
            import boto3
            from botocore.config import Config

            client = boto3.client(
                "stepfunctions",
                region_name=region,
                config=Config(retries={"mode": "standard", "max_attempts": 5}),
            )
        self._client = client

    def start(self, state_machine_arn: str, name: str, payload: dict[str, Any]) -> str:
        try:
            respuesta = self._client.start_execution(
                stateMachineArn=state_machine_arn, name=name, input=json.dumps(payload)
            )
        except ClientError as error:
            if error.response["Error"]["Code"] == "ExecutionAlreadyExists":
                return arn_ejecucion(state_machine_arn, name)
            raise
        return respuesta["executionArn"]

    def resume(self, task_token: str, output: dict[str, Any]) -> None:
        self._enviar(self._client.send_task_success, taskToken=task_token,
                     output=json.dumps(output))

    def fail(self, task_token: str, error: str, cause: str) -> None:
        self._enviar(self._client.send_task_failure, taskToken=task_token, error=error,
                     cause=cause)

    @staticmethod
    def _enviar(operacion: Any, **parametros: Any) -> None:
        try:
            operacion(**parametros)
        except ClientError as error:
            if error.response["Error"]["Code"] in _ERRORES_TOKEN_VENCIDO:
                raise TokenVencido(error.response["Error"]["Code"]) from error
            raise


class FakeSagaGateway:
    """Doble en memoria para tests: mismo contrato, sin AWS."""

    def __init__(self) -> None:
        self.ejecuciones: dict[str, dict[str, Any]] = {}
        self.reanudados: list[tuple[str, dict[str, Any]]] = []
        self.fallados: list[tuple[str, str, str]] = []
        self.tokens_vencidos: set[str] = set()

    def start(self, state_machine_arn: str, name: str, payload: dict[str, Any]) -> str:
        arn = arn_ejecucion(state_machine_arn, name)
        self.ejecuciones.setdefault(arn, payload)
        return arn

    def resume(self, task_token: str, output: dict[str, Any]) -> None:
        if task_token in self.tokens_vencidos:
            raise TokenVencido(task_token)
        self.reanudados.append((task_token, output))

    def fail(self, task_token: str, error: str, cause: str) -> None:
        if task_token in self.tokens_vencidos:
            raise TokenVencido(task_token)
        self.fallados.append((task_token, error, cause))
```
Nota: `botocore` viene con `boto3`; importarlo arriba es liviano (no carga los clientes).

- [ ] **Step 5: Verificar que pasan**

Run: `pytest connector/tests/test_saga_gateway.py -q && ruff check connector`
Expected: `12 passed`, ruff sin errores. Si ruff reformatea las llamadas multilínea de
`_enviar`, aceptar su formato.

- [ ] **Step 6: Settings y `.env.example`**

En `connector/config.py`, dentro de `Settings`, después de `market_enabled`:
```python
    # E3: saga en Step Functions. En la EC2 boto3 usa el rol de la instancia (sin claves).
    aws_region: str = "us-east-2"
    # ARN de la máquina de humo (salida smoke_state_machine_arn de infra/live). Solo pruebas.
    saga_smoke_arn: str = ""
```
Al final de `.env.example`:
```bash
# --- E3: saga en Step Functions (Rol 1) ---
# Región de las máquinas de estados. En la EC2, connector usa el rol de la instancia: sin claves.
AWS_REGION=us-east-2
# ARN de la máquina de humo (salida smoke_state_machine_arn de infra/live). Solo para pruebas.
SAGA_SMOKE_ARN=
```

- [ ] **Step 7: Suite completa y commit**

Run: `ruff check . && pytest -q`
Expected: todo pasa (los de integración se saltan sin Postgres).
```bash
git add connector/saga_gateway.py connector/tests/test_saga_gateway.py connector/requirements.txt connector/config.py pyproject.toml .env.example
git commit -m "feat(connector): adaptador SagaGateway hacia Step Functions (E3, I2)"
```

---

### Task 3: Stack `bootstrap`

**Files:**
- Create: `infra/bootstrap/versions.tf`, `variables.tf`, `main.tf`, `state.tf`, `boundary.tf`, `ci_role.tf`, `ec2_saga.tf`, `outputs.tf`, luego `backend.tf`
- Modify: `.gitignore`

**Interfaces:**
- Produces: bucket `energyshark-tfstate-<account_id>`; política `arn:aws:iam::<account_id>:policy/energyshark-boundary`; rol `energyshark-ci-terraform`; política inline `energyshark-ec2-saga` en el rol `energyshark-ec2`. Outputs `state_bucket`, `ci_role_arn`, `boundary_arn`.

- [ ] **Step 1: `.gitignore`**

Agregar al final:
```gitignore

# Terraform: el estado vive en S3; nunca versionar estado ni variables con valores reales.
.terraform/
*.tfstate
*.tfstate.*
*.tfvars
!*.tfvars.example
crash.log
infra/live/build/
```

- [ ] **Step 2: Escribir el stack**

`infra/bootstrap/versions.tf`:
```hcl
terraform {
  required_version = ">= 1.10"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}

provider "aws" {
  region = var.region

  default_tags {
    tags = {
      Project   = "energyshark"
      ManagedBy = "terraform"
      Stack     = "bootstrap"
    }
  }
}
```

`infra/bootstrap/variables.tf`:
```hcl
variable "region" {
  type    = string
  default = "us-east-2"
}

variable "github_oidc_sub" {
  description = "Unico sub de GitHub que puede asumir el rol del CI de Terraform (main del repo backend)."
  type        = string
  default     = "repo:G5ArquiSis@334693360/backend@1391425536:ref:refs/heads/main"
}

variable "create_github_oidc_provider" {
  description = "true solo en una cuenta limpia: en la del grupo el proveedor ya existe (lo usa el deploy)."
  type        = bool
  default     = false
}

variable "ec2_role_name" {
  description = "Rol de la EC2 al que se le da acceso a Step Functions."
  type        = string
  default     = "energyshark-ec2"
}

variable "attach_ec2_saga_policy" {
  description = "false en el primer apply de una cuenta limpia, antes de que recreate cree el rol de la EC2."
  type        = bool
  default     = true
}
```

`infra/bootstrap/main.tf`:
```hcl
data "aws_caller_identity" "current" {}

locals {
  account_id      = data.aws_caller_identity.current.account_id
  github_oidc_url = "token.actions.githubusercontent.com"
  github_oidc_arn = (
    var.create_github_oidc_provider
    ? aws_iam_openid_connect_provider.github[0].arn
    : "arn:aws:iam::${local.account_id}:oidc-provider/${local.github_oidc_url}"
  )
}

resource "aws_iam_openid_connect_provider" "github" {
  count          = var.create_github_oidc_provider ? 1 : 0
  url            = "https://${local.github_oidc_url}"
  client_id_list = ["sts.amazonaws.com"]
}
```

`infra/bootstrap/state.tf`:
```hcl
# Estado de Terraform de los tres stacks. Privado, cifrado, versionado y solo por TLS.
resource "aws_s3_bucket" "tfstate" {
  bucket = "energyshark-tfstate-${local.account_id}"
}

resource "aws_s3_bucket_public_access_block" "tfstate" {
  bucket                  = aws_s3_bucket.tfstate.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_versioning" "tfstate" {
  bucket = aws_s3_bucket.tfstate.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "tfstate" {
  bucket = aws_s3_bucket.tfstate.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "tfstate" {
  bucket = aws_s3_bucket.tfstate.id
  rule {
    id     = "versiones-antiguas"
    status = "Enabled"
    filter {}
    noncurrent_version_expiration {
      noncurrent_days = 90
    }
  }
}

resource "aws_s3_bucket_policy" "tfstate" {
  bucket = aws_s3_bucket.tfstate.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "SoloTLS"
      Effect    = "Deny"
      Principal = "*"
      Action    = "s3:*"
      Resource  = [aws_s3_bucket.tfstate.arn, "${aws_s3_bucket.tfstate.arn}/*"]
      Condition = { Bool = { "aws:SecureTransport" = "false" } }
    }]
  })
  depends_on = [aws_s3_bucket_public_access_block.tfstate]
}
```

`infra/bootstrap/boundary.tf`:
```hcl
# Techo de permisos de todo rol que cree el CI (Lambdas y maquinas de la saga). Aunque el CI
# escriba una politica amplia, el rol nunca puede tocar IAM ni la cuenta.
resource "aws_iam_policy" "boundary" {
  name        = "energyshark-boundary"
  description = "Permissions boundary de los roles de la saga creados por Terraform"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "CargasDeTrabajo"
        Effect = "Allow"
        Action = [
          "states:*",
          "lambda:InvokeFunction",
          "logs:*",
          "xray:PutTraceSegments",
          "xray:PutTelemetryRecords",
          "cloudwatch:PutMetricData",
        ]
        Resource = "*"
      },
      {
        Sid      = "SecretosDelProyecto"
        Effect   = "Allow"
        Action   = ["secretsmanager:GetSecretValue", "secretsmanager:DescribeSecret"]
        Resource = "arn:aws:secretsmanager:${var.region}:${local.account_id}:secret:energyshark/*"
      },
      {
        Sid      = "NuncaAdministrarLaCuenta"
        Effect   = "Deny"
        Action   = ["iam:*", "organizations:*", "account:*", "aws-portal:*", "billing:*", "sts:AssumeRole"]
        Resource = "*"
      },
    ]
  })
}
```

`infra/bootstrap/ci_role.tf`:
```hcl
locals {
  r = var.region
  a = local.account_id
}

# Rol que asume el CI (solo desde main de backend) para aplicar infra/live.
resource "aws_iam_role" "ci_terraform" {
  name                 = "energyshark-ci-terraform"
  max_session_duration = 3600
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Federated = local.github_oidc_arn }
      Action    = "sts:AssumeRoleWithWebIdentity"
      Condition = {
        StringEquals = {
          "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com"
          "token.actions.githubusercontent.com:sub" = var.github_oidc_sub
        }
      }
    }]
  })
}

resource "aws_iam_role_policy" "ci_terraform" {
  name = "terraform-live"
  role = aws_iam_role.ci_terraform.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Sid = "EstadoListar", Effect = "Allow", Action = "s3:ListBucket", Resource = aws_s3_bucket.tfstate.arn },
      {
        Sid      = "EstadoLeerEscribir"
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
        Resource = "${aws_s3_bucket.tfstate.arn}/*"
      },
      {
        Sid    = "StepFunctions"
        Effect = "Allow"
        Action = "states:*"
        Resource = [
          "arn:aws:states:${local.r}:${local.a}:stateMachine:energyshark-*",
          "arn:aws:states:${local.r}:${local.a}:execution:energyshark-*:*",
        ]
      },
      { Sid = "Lambda", Effect = "Allow", Action = "lambda:*", Resource = "arn:aws:lambda:${local.r}:${local.a}:function:energyshark-*" },
      {
        Sid    = "LogsDelProyecto"
        Effect = "Allow"
        Action = "logs:*"
        Resource = [
          "arn:aws:logs:${local.r}:${local.a}:log-group:/aws/lambda/energyshark-*",
          "arn:aws:logs:${local.r}:${local.a}:log-group:/aws/lambda/energyshark-*:*",
          "arn:aws:logs:${local.r}:${local.a}:log-group:/aws/vendedlogs/states/energyshark-*",
          "arn:aws:logs:${local.r}:${local.a}:log-group:/aws/vendedlogs/states/energyshark-*:*",
        ]
      },
      {
        # Step Functions exige estas acciones (sin restriccion por recurso) para configurar logging.
        Sid    = "LogsEntregaYDescubrimiento"
        Effect = "Allow"
        Action = [
          "logs:DescribeLogGroups",
          "logs:CreateLogDelivery",
          "logs:GetLogDelivery",
          "logs:UpdateLogDelivery",
          "logs:DeleteLogDelivery",
          "logs:ListLogDeliveries",
          "logs:PutResourcePolicy",
          "logs:DescribeResourcePolicies",
        ]
        Resource = "*"
      },
      {
        # Administra el contenedor del secreto; nunca lee ni escribe su valor.
        Sid    = "SecretosContenedor"
        Effect = "Allow"
        Action = [
          "secretsmanager:CreateSecret",
          "secretsmanager:DeleteSecret",
          "secretsmanager:DescribeSecret",
          "secretsmanager:GetResourcePolicy",
          "secretsmanager:UpdateSecret",
          "secretsmanager:RestoreSecret",
          "secretsmanager:TagResource",
          "secretsmanager:UntagResource",
        ]
        Resource = "arn:aws:secretsmanager:${local.r}:${local.a}:secret:energyshark/*"
      },
      { Sid = "Alarmas", Effect = "Allow", Action = "cloudwatch:*", Resource = "arn:aws:cloudwatch:${local.r}:${local.a}:alarm:energyshark-*" },
      { Sid = "Budgets", Effect = "Allow", Action = "budgets:*", Resource = "arn:aws:budgets::${local.a}:budget/energyshark-*" },
      {
        # Solo crea o modifica roles que lleven el boundary: nunca mas poderosos que el boundary.
        Sid    = "RolesDeLaSagaConBoundary"
        Effect = "Allow"
        Action = [
          "iam:CreateRole",
          "iam:DeleteRole",
          "iam:PutRolePolicy",
          "iam:DeleteRolePolicy",
          "iam:AttachRolePolicy",
          "iam:DetachRolePolicy",
        ]
        Resource  = "arn:aws:iam::${local.a}:role/energyshark-saga-*"
        Condition = { StringEquals = { "iam:PermissionsBoundary" = aws_iam_policy.boundary.arn } }
      },
      {
        Sid    = "RolesDeLaSagaLeer"
        Effect = "Allow"
        Action = [
          "iam:GetRole",
          "iam:GetRolePolicy",
          "iam:ListRolePolicies",
          "iam:ListAttachedRolePolicies",
          "iam:ListInstanceProfilesForRole",
          "iam:TagRole",
          "iam:UntagRole",
          "iam:UpdateRoleDescription",
        ]
        Resource = "arn:aws:iam::${local.a}:role/energyshark-saga-*"
      },
      {
        Sid       = "PasarRolesDeLaSaga"
        Effect    = "Allow"
        Action    = "iam:PassRole"
        Resource  = "arn:aws:iam::${local.a}:role/energyshark-saga-*"
        Condition = { StringEquals = { "iam:PassedToService" = ["lambda.amazonaws.com", "states.amazonaws.com"] } }
      },
      {
        Sid    = "NoTocarBoundaries"
        Effect = "Deny"
        Action = [
          "iam:DeleteRolePermissionsBoundary",
          "iam:PutRolePermissionsBoundary",
          "iam:CreatePolicyVersion",
          "iam:DeletePolicy",
          "iam:SetDefaultPolicyVersion",
        ]
        Resource = "*"
      },
    ]
  })
}
```

`infra/bootstrap/ec2_saga.tf`:
```hcl
# La EC2 (connector: relay y consumidor) inicia y reanuda sagas. Vive aqui y no en live para
# que el CI nunca escriba IAM sobre un rol sin boundary.
resource "aws_iam_role_policy" "ec2_saga" {
  count = var.attach_ec2_saga_policy ? 1 : 0
  name  = "energyshark-ec2-saga"
  role  = var.ec2_role_name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "IniciarSagas"
        Effect   = "Allow"
        Action   = "states:StartExecution"
        Resource = "arn:aws:states:${local.r}:${local.a}:stateMachine:energyshark-*"
      },
      {
        Sid      = "ConsultarEjecuciones"
        Effect   = "Allow"
        Action   = "states:DescribeExecution"
        Resource = "arn:aws:states:${local.r}:${local.a}:execution:energyshark-*:*"
      },
      {
        # SendTask* no admite restriccion por recurso: el token es la credencial.
        Sid      = "ReanudarSagas"
        Effect   = "Allow"
        Action   = ["states:SendTaskSuccess", "states:SendTaskFailure", "states:SendTaskHeartbeat"]
        Resource = "*"
      },
    ]
  })
}
```

`infra/bootstrap/outputs.tf`:
```hcl
output "state_bucket" {
  value = aws_s3_bucket.tfstate.bucket
}

output "ci_role_arn" {
  value = aws_iam_role.ci_terraform.arn
}

output "boundary_arn" {
  value = aws_iam_policy.boundary.arn
}
```

- [ ] **Step 3: fmt y validate**

Run:
```bash
cd infra/bootstrap && terraform fmt && terraform init -backend=false -input=false && terraform validate
```
Expected: `Success! The configuration is valid.` (`terraform fmt` puede realinear; aceptar).

- [ ] **Step 4: Plan contra la cuenta**

Run: `rm -rf .terraform && AWS_PROFILE=energyshark terraform init -input=false && AWS_PROFILE=energyshark terraform plan -out=bootstrap.tfplan`
Expected: `Plan: 10 to add, 0 to change, 0 to destroy` (bucket + 5 configuraciones del bucket,
boundary, rol, política del rol y política de la EC2).
Revisar que **no** haya `change` ni `destroy` sobre nada existente.

- [ ] **Step 5: Confirmar con el usuario y aplicar**

Mostrar el resumen del plan al usuario y esperar su "sí". Luego:
Run: `AWS_PROFILE=energyshark terraform apply bootstrap.tfplan && rm bootstrap.tfplan`
Expected: `Apply complete!` y los tres outputs.

- [ ] **Step 6: Migrar el estado de bootstrap al bucket**

`infra/bootstrap/backend.tf`:
```hcl
# Se agrega después del primer apply (el bucket no existía antes). El bucket se pasa con
# -backend-config porque depende de la cuenta.
terraform {
  backend "s3" {
    key          = "bootstrap.tfstate"
    region       = "us-east-2"
    use_lockfile = true
    encrypt      = true
  }
}
```
Run:
```bash
AWS_PROFILE=energyshark terraform init -migrate-state -force-copy \
  -backend-config="bucket=$(terraform output -raw state_bucket)"
AWS_PROFILE=energyshark terraform plan
```
Expected: `No changes.` Luego `rm -f terraform.tfstate terraform.tfstate.backup`.

- [ ] **Step 7: Commit**

```bash
cd ../.. && git add .gitignore infra/bootstrap
git status --short infra   # confirmar que no aparece ningún .tfstate
git commit -m "feat(infra): stack bootstrap con estado en S3, rol de CI y boundary (E3, RNF02)"
```
`.terraform.lock.hcl` debe quedar incluido.

---

### Task 4: Stack `live` con la saga de humo

**Files:**
- Create: `saga/smoke/handler.py`, `infra/live/versions.tf`, `variables.tf`, `main.tf`, `secrets.tf`, `budget.tf`, `saga_smoke.tf`, `outputs.tf`, `infra/live/asl/saga-smoke.asl.json`

**Interfaces:**
- Consumes: política `energyshark-boundary` (Task 3), bucket de estado.
- Produces: máquina `energyshark-saga-smoke`, Lambda `energyshark-saga-smoke`, grupo de logs
  `/aws/lambda/energyshark-saga-smoke`, secreto `energyshark/wallet-api-key`. Outputs
  `smoke_state_machine_arn`, `wallet_api_key_secret_arn`. La Lambda imprime una línea JSON
  `{"evento": "saga-smoke", "nombre": <input.nombre>, "taskToken": <token>}`.

- [ ] **Step 1: La Lambda de humo**

`saga/smoke/handler.py`:
```python
"""Lambda de humo de la saga (E3): deja el task token en su log para que alguien lo reanude.

Solo prueba el patrón de callback (waitForTaskToken). Se elimina cuando existan las máquinas
reales de vendedor y comprador.
"""

import json


def handler(event, context):
    entrada = event.get("input") or {}
    print(json.dumps({
        "evento": "saga-smoke",
        "nombre": entrada.get("nombre"),
        "taskToken": event["taskToken"],
    }))
    return {}
```

- [ ] **Step 2: La definición ASL**

`infra/live/asl/saga-smoke.asl.json`:
```json
{
  "Comment": "Saga de humo: prueba el patron de callback de punta a punta",
  "StartAt": "EsperarCallback",
  "States": {
    "EsperarCallback": {
      "Type": "Task",
      "Resource": "arn:aws:states:::lambda:invoke.waitForTaskToken",
      "Parameters": {
        "FunctionName": "${lambda_arn}",
        "Payload": {
          "taskToken.$": "$$.Task.Token",
          "input.$": "$"
        }
      },
      "TimeoutSeconds": 300,
      "Catch": [
        {
          "ErrorEquals": ["States.ALL"],
          "Next": "Fallo"
        }
      ],
      "Next": "Listo"
    },
    "Listo": {
      "Type": "Succeed"
    },
    "Fallo": {
      "Type": "Fail",
      "Error": "SmokeFallido",
      "Cause": "Timeout o error esperando el callback"
    }
  }
}
```

- [ ] **Step 3: El stack**

`infra/live/versions.tf`:
```hcl
terraform {
  required_version = ">= 1.10"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    archive = {
      source  = "hashicorp/archive"
      version = "~> 2.7"
    }
  }

  # El bucket se pasa con -backend-config="bucket=..." (depende de la cuenta).
  backend "s3" {
    key          = "live.tfstate"
    region       = "us-east-2"
    use_lockfile = true
    encrypt      = true
  }
}

provider "aws" {
  region = var.region

  default_tags {
    tags = {
      Project   = "energyshark"
      ManagedBy = "terraform"
      Stack     = "live"
    }
  }
}
```

`infra/live/variables.tf`:
```hcl
variable "region" {
  type    = string
  default = "us-east-2"
}

variable "budget_emails" {
  description = "Correos que reciben los avisos del budget. En CI vienen de la variable BUDGET_EMAILS (lista JSON)."
  type        = list(string)
}

variable "budget_limit_usd" {
  description = "Tope mensual de Step Functions + Lambda, en USD."
  type        = string
  default     = "5"
}
```

`infra/live/main.tf`:
```hcl
data "aws_caller_identity" "current" {}

locals {
  account_id   = data.aws_caller_identity.current.account_id
  boundary_arn = "arn:aws:iam::${local.account_id}:policy/energyshark-boundary"
}

data "aws_iam_policy_document" "assume_lambda" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

data "aws_iam_policy_document" "assume_states" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["states.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }
  }
}
```

`infra/live/secrets.tf`:
```hcl
# Solo el contenedor: el valor lo carga el grupo con `aws secretsmanager put-secret-value`
# y nunca pasa por el código ni por el estado de Terraform.
resource "aws_secretsmanager_secret" "wallet_api_key" {
  name                    = "energyshark/wallet-api-key"
  description             = "API key de la wallet del curso para las Lambdas de la saga"
  recovery_window_in_days = 7
}
```

`infra/live/budget.tf`:
```hcl
resource "aws_budgets_budget" "serverless" {
  name         = "energyshark-serverless"
  budget_type  = "COST"
  limit_amount = var.budget_limit_usd
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  cost_filter {
    name   = "Service"
    values = ["AWS Step Functions", "AWS Lambda"]
  }

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 80
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = var.budget_emails
  }

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "FORECASTED"
    subscriber_email_addresses = var.budget_emails
  }
}
```

`infra/live/saga_smoke.tf`:
```hcl
# Saga de humo: valida callback, empaquetado de Lambdas e IAM antes de las máquinas reales.

data "archive_file" "smoke" {
  type        = "zip"
  source_dir  = "${path.module}/../../saga/smoke"
  output_path = "${path.module}/build/saga-smoke.zip"
  excludes    = ["__pycache__"]
}

resource "aws_cloudwatch_log_group" "smoke_lambda" {
  name              = "/aws/lambda/energyshark-saga-smoke"
  retention_in_days = 14
}

resource "aws_iam_role" "smoke_lambda" {
  name                 = "energyshark-saga-smoke-lambda"
  assume_role_policy   = data.aws_iam_policy_document.assume_lambda.json
  permissions_boundary = local.boundary_arn
}

resource "aws_iam_role_policy" "smoke_lambda" {
  name = "logs"
  role = aws_iam_role.smoke_lambda.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
      Resource = "${aws_cloudwatch_log_group.smoke_lambda.arn}:*"
    }]
  })
}

resource "aws_lambda_function" "smoke" {
  function_name    = "energyshark-saga-smoke"
  role             = aws_iam_role.smoke_lambda.arn
  runtime          = "python3.12"
  handler          = "handler.handler"
  filename         = data.archive_file.smoke.output_path
  source_code_hash = data.archive_file.smoke.output_base64sha256
  timeout          = 10
  memory_size      = 128

  depends_on = [aws_cloudwatch_log_group.smoke_lambda, aws_iam_role_policy.smoke_lambda]
}

resource "aws_cloudwatch_log_group" "smoke_sfn" {
  name              = "/aws/vendedlogs/states/energyshark-saga-smoke"
  retention_in_days = 14
}

resource "aws_iam_role" "smoke_sfn" {
  name                 = "energyshark-saga-smoke-sfn"
  assume_role_policy   = data.aws_iam_policy_document.assume_states.json
  permissions_boundary = local.boundary_arn
}

resource "aws_iam_role_policy" "smoke_sfn" {
  name = "invocar-y-loguear"
  role = aws_iam_role.smoke_sfn.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = "lambda:InvokeFunction"
        Resource = [aws_lambda_function.smoke.arn, "${aws_lambda_function.smoke.arn}:*"]
      },
      {
        # Entrega de logs de Step Functions: AWS exige Resource "*".
        Effect = "Allow"
        Action = [
          "logs:CreateLogDelivery",
          "logs:GetLogDelivery",
          "logs:UpdateLogDelivery",
          "logs:DeleteLogDelivery",
          "logs:ListLogDeliveries",
          "logs:PutResourcePolicy",
          "logs:DescribeResourcePolicies",
          "logs:DescribeLogGroups",
        ]
        Resource = "*"
      },
    ]
  })
}

resource "aws_sfn_state_machine" "smoke" {
  name     = "energyshark-saga-smoke"
  type     = "STANDARD"
  role_arn = aws_iam_role.smoke_sfn.arn
  definition = templatefile("${path.module}/asl/saga-smoke.asl.json", {
    lambda_arn = aws_lambda_function.smoke.arn
  })

  logging_configuration {
    log_destination        = "${aws_cloudwatch_log_group.smoke_sfn.arn}:*"
    include_execution_data = false
    level                  = "ERROR"
  }

  depends_on = [aws_iam_role_policy.smoke_sfn]
}
```

`infra/live/outputs.tf`:
```hcl
output "smoke_state_machine_arn" {
  value = aws_sfn_state_machine.smoke.arn
}

output "wallet_api_key_secret_arn" {
  value = aws_secretsmanager_secret.wallet_api_key.arn
}
```

- [ ] **Step 4: fmt y validate**

Run: `cd infra/live && terraform fmt && terraform init -backend=false -input=false && terraform validate`
Expected: `Success! The configuration is valid.`

- [ ] **Step 5: Plan contra la cuenta (sin aplicar: aplica el CI al mergear)**

Run:
```bash
rm -rf .terraform
AWS_PROFILE=energyshark terraform init -input=false \
  -backend-config="bucket=energyshark-tfstate-242627333688"
AWS_PROFILE=energyshark terraform plan -var='budget_emails=["ejemplo@example.com"]'
```
Expected: `Plan: 10 to add, 0 to change, 0 to destroy` (secreto, budget, 2 grupos de logs,
2 roles, 2 políticas, Lambda y máquina). Sin errores de permisos.

- [ ] **Step 6: Commit**

```bash
cd ../.. && git add saga infra/live
git status --short infra   # sin .tfstate ni build/
git commit -m "feat(infra): stack live con secreto, budget y saga de humo (E3, RNF02)"
```

---

### Task 5: Stack `recreate`

**Files:**
- Create: `infra/recreate/versions.tf`, `variables.tf`, `ec2.tf`, `ecr.tf`, `iam.tf`, `apigateway.tf`, `frontend.tf`, `outputs.tf`, `terraform.tfvars.example`

**Interfaces:**
- Consumes: `deploy/ec2-setup.sh`, `deploy/iam/ci-backend-trust.json`, `deploy/iam/ci-backend-policy.json` (con placeholders `ACCOUNT_ID`, `REGION`, `INSTANCE_ID`).
- Produces: nada que consuma otro stack. Nunca se aplica en la cuenta del grupo.

- [ ] **Step 1: Escribir el stack**

`infra/recreate/versions.tf`:
```hcl
# Describe la infraestructura creada a mano en la E1/E2 para recrearla en una cuenta limpia.
# NO se aplica en la cuenta del grupo: ahí estos recursos ya existen y no se importan.
terraform {
  required_version = ">= 1.10"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }

  backend "s3" {
    key          = "recreate.tfstate"
    region       = "us-east-2"
    use_lockfile = true
    encrypt      = true
  }
}

provider "aws" {
  region = var.region

  default_tags {
    tags = {
      Project   = "energyshark"
      ManagedBy = "terraform"
      Stack     = "recreate"
    }
  }
}

data "aws_caller_identity" "current" {}

locals {
  account_id = data.aws_caller_identity.current.account_id
}
```

`infra/recreate/variables.tf`:
```hcl
variable "region" {
  type    = string
  default = "us-east-2"
}

variable "instance_type" {
  type    = string
  default = "t3.micro"
}

variable "ssh_cidr" {
  description = "CIDR desde el que se permite SSH (por ejemplo, la IP del administrador /32)."
  type        = string
}

variable "key_name" {
  description = "Par de claves EC2 para SSH; null para operar solo por SSM."
  type        = string
  default     = null
}

variable "backend_origin" {
  type    = string
  default = "https://melchort.me"
}

variable "api_domain" {
  type    = string
  default = "api.melchort.me"
}

variable "api_certificate_arn" {
  description = "Certificado de ACM en la región del API para api_domain."
  type        = string
}

variable "cors_origins" {
  type    = list(string)
  default = ["https://app.melchort.me", "http://localhost:5173"]
}

variable "auth0_domain" {
  description = "Dominio del tenant de Auth0, sin https://."
  type        = string
}

variable "auth0_audience" {
  type    = string
  default = "https://api.melchort.me"
}

variable "gateway_secret_parameter" {
  description = "Parámetro SSM SecureString con el x-gateway-secret (se crea antes del stack)."
  type        = string
  default     = "/energyshark/gateway-secret"
}

variable "app_domain" {
  type    = string
  default = "app.melchort.me"
}

variable "app_certificate_arn_us_east_1" {
  description = "Certificado de ACM en us-east-1 (CloudFront solo acepta esa región) para app_domain."
  type        = string
}
```

`infra/recreate/ec2.tf`:
```hcl
data "aws_vpc" "default" {
  default = true
}

data "aws_ami" "ubuntu" {
  most_recent = true
  owners      = ["099720109477"] # Canonical

  filter {
    name   = "name"
    values = ["ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04-amd64-server-*"]
  }
}

resource "aws_security_group" "backend" {
  name        = "energyshark-backend"
  description = "HTTP y HTTPS publicos; SSH solo desde ssh_cidr"
  vpc_id      = data.aws_vpc.default.id
}

resource "aws_vpc_security_group_ingress_rule" "ssh" {
  security_group_id = aws_security_group.backend.id
  cidr_ipv4         = var.ssh_cidr
  ip_protocol       = "tcp"
  from_port         = 22
  to_port           = 22
}

resource "aws_vpc_security_group_ingress_rule" "web" {
  for_each          = toset(["80", "443"])
  security_group_id = aws_security_group.backend.id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = tonumber(each.key)
  to_port           = tonumber(each.key)
}

resource "aws_vpc_security_group_egress_rule" "todo" {
  security_group_id = aws_security_group.backend.id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "-1"
}

resource "aws_instance" "backend" {
  ami                    = data.aws_ami.ubuntu.id
  instance_type          = var.instance_type
  iam_instance_profile   = aws_iam_instance_profile.ec2.name
  vpc_security_group_ids = [aws_security_group.backend.id]
  key_name               = var.key_name
  user_data              = file("${path.module}/../../deploy/ec2-setup.sh")

  # IMDSv2 obligatorio; hop limit 2 para que los contenedores (connector con boto3) lleguen al
  # rol de la instancia.
  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 2
  }

  root_block_device {
    volume_type = "gp3"
    volume_size = 20
    encrypted   = true
  }

  tags = {
    Name = "energyshark-backend"
  }
}

resource "aws_eip" "backend" {
  instance = aws_instance.backend.id
  domain   = "vpc"
}
```

`infra/recreate/ecr.tf`:
```hcl
resource "aws_ecr_repository" "servicio" {
  for_each             = toset(["energyshark-master", "energyshark-connector"])
  name                 = each.key
  image_tag_mutability = "MUTABLE" # el deploy publica <sha> y latest

  image_scanning_configuration {
    scan_on_push = true
  }
}

resource "aws_ecr_lifecycle_policy" "servicio" {
  for_each   = aws_ecr_repository.servicio
  repository = each.value.name
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Conservar las ultimas 10 imagenes"
      selection = {
        tagStatus   = "any"
        countType   = "imageCountMoreThan"
        countNumber = 10
      }
      action = { type = "expire" }
    }]
  })
}
```

`infra/recreate/iam.tf`:
```hcl
resource "aws_iam_role" "ec2" {
  name = "energyshark-ec2"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ec2.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "ec2" {
  for_each = toset([
    "arn:aws:iam::aws:policy/AmazonEC2ContainerRegistryReadOnly",
    "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore",
  ])
  role       = aws_iam_role.ec2.name
  policy_arn = each.key
}

resource "aws_iam_instance_profile" "ec2" {
  name = "energyshark-ec2"
  role = aws_iam_role.ec2.name
}

# Rol del deploy de imágenes. Reutiliza los JSON del runbook (una sola fuente de verdad).
resource "aws_iam_role" "ci_backend" {
  name = "energyshark-ci-backend"
  assume_role_policy = replace(
    file("${path.module}/../../deploy/iam/ci-backend-trust.json"), "ACCOUNT_ID", local.account_id
  )
}

resource "aws_iam_role_policy" "ci_backend" {
  name = "ci-backend"
  role = aws_iam_role.ci_backend.id
  policy = replace(
    replace(
      replace(file("${path.module}/../../deploy/iam/ci-backend-policy.json"), "ACCOUNT_ID", local.account_id),
      "REGION", var.region
    ),
    "INSTANCE_ID", aws_instance.backend.id
  )
}
```

`infra/recreate/apigateway.tf`:
```hcl
# HTTP API delante de Nginx (RNF01) con autorizador JWT de Auth0 (RNF02 de la E1).
# Equivale a deploy/api-gateway/crear.sh + autorizador.sh.

data "aws_ssm_parameter" "gateway_secret" {
  name            = var.gateway_secret_parameter
  with_decryption = true
}

resource "aws_apigatewayv2_api" "api" {
  name          = "energyshark-api"
  protocol_type = "HTTP"

  # El CORS vive solo aquí: el backend nunca agrega headers CORS.
  cors_configuration {
    allow_origins = var.cors_origins
    allow_methods = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
    allow_headers = ["authorization", "content-type"]
    max_age       = 600
  }
}

resource "aws_apigatewayv2_integration" "proxy" {
  api_id                 = aws_apigatewayv2_api.api.id
  integration_type       = "HTTP_PROXY"
  integration_method     = "ANY"
  integration_uri        = "${var.backend_origin}/{proxy}"
  payload_format_version = "1.0"
  timeout_milliseconds   = 29000

  request_parameters = {
    "overwrite:header.x-gateway-secret" = data.aws_ssm_parameter.gateway_secret.value
  }
}

resource "aws_apigatewayv2_integration" "health" {
  api_id                 = aws_apigatewayv2_api.api.id
  integration_type       = "HTTP_PROXY"
  integration_method     = "GET"
  integration_uri        = "${var.backend_origin}/health"
  payload_format_version = "1.0"
}

resource "aws_apigatewayv2_authorizer" "auth0" {
  api_id           = aws_apigatewayv2_api.api.id
  name             = "energyshark-auth0"
  authorizer_type  = "JWT"
  identity_sources = ["$request.header.Authorization"]

  jwt_configuration {
    audience = [var.auth0_audience]
    issuer   = "https://${var.auth0_domain}/"
  }
}

# Una ruta por método y no ANY: así el preflight OPTIONS lo responde el gateway.
resource "aws_apigatewayv2_route" "proxy" {
  for_each           = toset(["GET", "POST", "PUT", "PATCH", "DELETE"])
  api_id             = aws_apigatewayv2_api.api.id
  route_key          = "${each.key} /{proxy+}"
  target             = "integrations/${aws_apigatewayv2_integration.proxy.id}"
  authorization_type = "JWT"
  authorizer_id      = aws_apigatewayv2_authorizer.auth0.id
}

resource "aws_apigatewayv2_route" "health" {
  api_id    = aws_apigatewayv2_api.api.id
  route_key = "GET /health"
  target    = "integrations/${aws_apigatewayv2_integration.health.id}"
}

resource "aws_apigatewayv2_stage" "default" {
  api_id      = aws_apigatewayv2_api.api.id
  name        = "$default"
  auto_deploy = true

  default_route_settings {
    throttling_burst_limit = 100
    throttling_rate_limit  = 50
  }
}

resource "aws_apigatewayv2_domain_name" "api" {
  domain_name = var.api_domain

  domain_name_configuration {
    certificate_arn = var.api_certificate_arn
    endpoint_type   = "REGIONAL"
    security_policy = "TLS_1_2"
  }
}

resource "aws_apigatewayv2_api_mapping" "api" {
  api_id      = aws_apigatewayv2_api.api.id
  domain_name = aws_apigatewayv2_domain_name.api.id
  stage       = aws_apigatewayv2_stage.default.id
}
```

`infra/recreate/frontend.tf`:
```hcl
# SPA del frontend: bucket privado servido solo por CloudFront (OAC).

resource "aws_s3_bucket" "frontend" {
  bucket = "energyshark-frontend-${local.account_id}"
}

resource "aws_s3_bucket_public_access_block" "frontend" {
  bucket                  = aws_s3_bucket.frontend.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "frontend" {
  bucket = aws_s3_bucket.frontend.id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_cloudfront_origin_access_control" "frontend" {
  name                              = "energyshark-frontend"
  origin_access_control_origin_type = "s3"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}

data "aws_cloudfront_cache_policy" "optimized" {
  name = "Managed-CachingOptimized"
}

data "aws_cloudfront_response_headers_policy" "security" {
  name = "Managed-SecurityHeadersPolicy"
}

resource "aws_cloudfront_distribution" "frontend" {
  enabled             = true
  default_root_object = "index.html"
  aliases             = [var.app_domain]
  price_class         = "PriceClass_100"

  origin {
    domain_name              = aws_s3_bucket.frontend.bucket_regional_domain_name
    origin_id                = "s3-frontend"
    origin_access_control_id = aws_cloudfront_origin_access_control.frontend.id
  }

  default_cache_behavior {
    target_origin_id           = "s3-frontend"
    viewer_protocol_policy     = "redirect-to-https"
    allowed_methods            = ["GET", "HEAD"]
    cached_methods             = ["GET", "HEAD"]
    cache_policy_id            = data.aws_cloudfront_cache_policy.optimized.id
    response_headers_policy_id = data.aws_cloudfront_response_headers_policy.security.id
    compress                   = true
  }

  # Rutas del lado del cliente de la SPA.
  custom_error_response {
    error_code         = 403
    response_code      = 200
    response_page_path = "/index.html"
  }

  custom_error_response {
    error_code         = 404
    response_code      = 200
    response_page_path = "/index.html"
  }

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }

  viewer_certificate {
    acm_certificate_arn      = var.app_certificate_arn_us_east_1
    ssl_support_method       = "sni-only"
    minimum_protocol_version = "TLSv1.2_2021"
  }
}

resource "aws_s3_bucket_policy" "frontend" {
  bucket = aws_s3_bucket.frontend.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "SoloCloudFront"
      Effect    = "Allow"
      Principal = { Service = "cloudfront.amazonaws.com" }
      Action    = "s3:GetObject"
      Resource  = "${aws_s3_bucket.frontend.arn}/*"
      Condition = { StringEquals = { "AWS:SourceArn" = aws_cloudfront_distribution.frontend.arn } }
    }]
  })
  depends_on = [aws_s3_bucket_public_access_block.frontend]
}
```

`infra/recreate/outputs.tf`:
```hcl
output "backend_public_ip" {
  value = aws_eip.backend.public_ip
}

output "api_dns_target" {
  description = "Destino del CNAME de api_domain."
  value       = aws_apigatewayv2_domain_name.api.domain_name_configuration[0].target_domain_name
}

output "cloudfront_domain" {
  description = "Destino del CNAME de app_domain."
  value       = aws_cloudfront_distribution.frontend.domain_name
}
```

`infra/recreate/terraform.tfvars.example`:
```hcl
# Copiar a terraform.tfvars (ignorado por git) solo en una cuenta limpia.
ssh_cidr                      = "203.0.113.10/32"
key_name                      = null
api_certificate_arn           = "arn:aws:acm:us-east-2:111111111111:certificate/xxxxxxxx"
app_certificate_arn_us_east_1 = "arn:aws:acm:us-east-1:111111111111:certificate/xxxxxxxx"
auth0_domain                  = "tenant.us.auth0.com"
```

- [ ] **Step 2: fmt y validate**

Run: `cd infra/recreate && terraform fmt && terraform init -backend=false -input=false && terraform validate`
Expected: `Success! The configuration is valid.`

- [ ] **Step 3: Commit**

```bash
cd ../.. && git add infra/recreate
git commit -m "feat(infra): stack recreate que describe la infraestructura existente (E3, RNF02)"
```

---

### Task 6: CI de infraestructura

**Files:**
- Create: `.github/workflows/infra.yml`
- Modify: `.github/workflows/deploy.yml` (`on.push.paths-ignore`)

- [ ] **Step 1: Workflow**

`.github/workflows/infra.yml`:
```yaml
# Terraform (E3, RNF02). En PR valida los tres stacks; en main aplica infra/live.
# bootstrap se aplica a mano y recreate nunca se aplica en esta cuenta (ver infra/README.md).
name: Infra (Terraform)

on:
  pull_request:
    paths:
      - "infra/**"
      - "saga/**"
      - ".github/workflows/infra.yml"
  push:
    branches: [main]
    paths:
      - "infra/**"
      - "saga/**"
      - ".github/workflows/infra.yml"

permissions:
  contents: read

env:
  TF_VERSION: "1.10.5"
  TF_IN_AUTOMATION: "true"

jobs:
  validar:
    runs-on: ubuntu-latest
    strategy:
      matrix:
        stack: [bootstrap, live, recreate]
    steps:
      - uses: actions/checkout@v4
      - uses: hashicorp/setup-terraform@v3
        with:
          terraform_version: ${{ env.TF_VERSION }}
      - run: terraform fmt -check -recursive
        working-directory: infra/${{ matrix.stack }}
      - run: terraform init -backend=false -input=false
        working-directory: infra/${{ matrix.stack }}
      - run: terraform validate
        working-directory: infra/${{ matrix.stack }}

  aplicar-live:
    needs: validar
    if: github.event_name == 'push'
    runs-on: ubuntu-latest
    # Nunca dos applies en paralelo (el lockfile de S3 es la segunda defensa).
    concurrency:
      group: terraform-live
      cancel-in-progress: false
    permissions:
      contents: read
      id-token: write
    env:
      TF_VAR_budget_emails: ${{ vars.BUDGET_EMAILS }}
    defaults:
      run:
        working-directory: infra/live
    steps:
      - uses: actions/checkout@v4
      - uses: hashicorp/setup-terraform@v3
        with:
          terraform_version: ${{ env.TF_VERSION }}
      - uses: aws-actions/configure-aws-credentials@v4
        with:
          role-to-assume: ${{ vars.TF_ROLE_ARN }}
          aws-region: us-east-2
      - run: terraform init -input=false -backend-config="bucket=${{ vars.TF_STATE_BUCKET }}"
      - run: terraform plan -input=false -out=tfplan
      - run: terraform apply -input=false tfplan
```
Antes de commitear, verificar que `TF_VERSION` sea igual o anterior a la versión instalada en
local (`terraform version`); si la local es más nueva, usar esa versión exacta.

- [ ] **Step 2: Que el deploy de imágenes ignore la infraestructura**

En `.github/workflows/deploy.yml`, `on.push.paths-ignore`:
```yaml
    paths-ignore:
      - "docs/**"
      - "**.md"
      - "infra/**"
      - "saga/**"
```

- [ ] **Step 3: Validar sintaxis YAML**

Run: `python3 -c "import yaml,sys; [yaml.safe_load(open(f)) for f in sys.argv[1:]]; print('ok')" .github/workflows/infra.yml .github/workflows/deploy.yml`
Expected: `ok`

- [ ] **Step 4: Commit**

```bash
git add .github/workflows/infra.yml .github/workflows/deploy.yml
git commit -m "ci: workflow de Terraform que valida en PR y aplica live en main (E3, RNF02)"
```

---

### Task 7: Script de humo

**Files:**
- Create: `scripts/smoke_saga.py`

**Interfaces:**
- Consumes: `Boto3SagaGateway`, `arn_ejecucion` (Task 2); máquina y grupo de logs de la Task 4; línea JSON de la Lambda con `nombre` y `taskToken`.

- [ ] **Step 1: Escribir el script**

`scripts/smoke_saga.py`:
```python
"""Prueba de humo de la saga (E3, Rol 1): callback de Step Functions de punta a punta.

Uso (con credenciales del perfil o del rol de la instancia):
  AWS_PROFILE=energyshark python scripts/smoke_saga.py todo
  AWS_PROFILE=energyshark python scripts/smoke_saga.py token <nombre>
  AWS_PROFILE=energyshark python scripts/smoke_saga.py estado <nombre>

`todo` inicia una ejecución, toma el task token del log de la Lambda, la reanuda, espera
SUCCEEDED y comprueba que repetir el nombre no crea otra ejecución. `token` y `estado` sirven
para la prueba desde la EC2 (ver infra/README.md).
"""

import argparse
import json
import sys
import time
import uuid
from pathlib import Path

import boto3

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "connector"))
from saga_gateway import Boto3SagaGateway, arn_ejecucion  # noqa: E402

REGION = "us-east-2"
MAQUINA = "energyshark-saga-smoke"
GRUPO_LOGS = "/aws/lambda/energyshark-saga-smoke"


def arn_maquina() -> str:
    cuenta = boto3.client("sts", region_name=REGION).get_caller_identity()["Account"]
    return f"arn:aws:states:{REGION}:{cuenta}:stateMachine:{MAQUINA}"


def esperar_token(nombre: str, plazo: float = 90) -> str:
    logs = boto3.client("logs", region_name=REGION)
    fin = time.monotonic() + plazo
    while time.monotonic() < fin:
        respuesta = logs.filter_log_events(logGroupName=GRUPO_LOGS, filterPattern=f'"{nombre}"')
        for evento in respuesta.get("events", []):
            try:
                datos = json.loads(evento["message"])
            except json.JSONDecodeError:
                continue
            if datos.get("nombre") == nombre:
                return datos["taskToken"]
        time.sleep(3)
    raise SystemExit(f"No apareció el token de {nombre} en {plazo:.0f} s")


def esperar_fin(arn: str, plazo: float = 60) -> str:
    sfn = boto3.client("stepfunctions", region_name=REGION)
    fin = time.monotonic() + plazo
    estado = "RUNNING"
    while time.monotonic() < fin:
        estado = sfn.describe_execution(executionArn=arn)["status"]
        if estado != "RUNNING":
            break
        time.sleep(2)
    return estado


def todo() -> int:
    gateway = Boto3SagaGateway(region=REGION)
    maquina = arn_maquina()
    nombre = f"smoke-{uuid.uuid4().hex[:12]}"
    arn = gateway.start(maquina, nombre, {"nombre": nombre})
    print(f"iniciada: {arn}")
    gateway.resume(esperar_token(nombre), {"ok": True})
    estado = esperar_fin(arn)
    print(f"estado final: {estado}")
    repetida = gateway.start(maquina, nombre, {"nombre": nombre})
    print(f"repetir el nombre devuelve la misma ejecución: {repetida == arn}")
    return 0 if estado == "SUCCEEDED" and repetida == arn else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="comando", required=True)
    sub.add_parser("todo")
    sub.add_parser("token").add_argument("nombre")
    sub.add_parser("estado").add_argument("nombre")
    args = parser.parse_args()
    if args.comando == "todo":
        return todo()
    if args.comando == "token":
        print(esperar_token(args.nombre))
        return 0
    print(esperar_fin(arn_ejecucion(arn_maquina(), args.nombre)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 2: Lint y ayuda**

Run: `ruff check scripts/smoke_saga.py && python scripts/smoke_saga.py --help`
Expected: ruff sin errores; la ayuda lista `todo`, `token`, `estado`.

- [ ] **Step 3: Commit**

```bash
git add scripts/smoke_saga.py
git commit -m "feat(scripts): prueba de humo del callback de la saga (E3)"
```

---

### Task 8: Runbook y AI log

**Files:**
- Create: `infra/README.md`
- Modify: `docs/infraestructura.md` (sección nueva al final de "Configuración (una sola vez)", antes de "## Rollback"), `docs/ai-logs/Melchort.md` (sin stage)

- [ ] **Step 1: `infra/README.md`**

```markdown
# Infraestructura como código (E3, RNF02)

Terraform ≥ 1.10, región `us-east-2`. Tres stacks con estados separados en el bucket
`energyshark-tfstate-<cuenta>` (locking nativo de S3, sin DynamoDB).

| Stack | Qué contiene | Quién lo aplica |
|---|---|---|
| `bootstrap/` | Bucket del estado, rol `energyshark-ci-terraform` (OIDC, solo `main`), permissions boundary `energyshark-boundary`, política `energyshark-ec2-saga` del rol de la EC2 | A mano, con un perfil administrador |
| `live/` | Todo lo nuevo de la E3: secreto de la wallet (sin valor), budget de Step Functions + Lambda, saga de humo; después, las máquinas reales | El CI (`.github/workflows/infra.yml`) al mergear a `main` |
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

## Recrear desde una cuenta limpia

1. `bootstrap` con estado local y
   `-var create_github_oidc_provider=true -var attach_ec2_saga_policy=false`; luego migrar su
   estado al bucket (`backend.tf` + `terraform init -migrate-state`).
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
```

- [ ] **Step 2: Sección en `docs/infraestructura.md`**

Insertar antes de `## Rollback`:
```markdown
### 12. Infraestructura como código y saga (E3)

Desde la E3 la infraestructura se describe con Terraform en [`infra/`](../infra/README.md):
`bootstrap` (a mano), `live` (lo aplica el CI de `.github/workflows/infra.yml` al mergear a
`main`) y `recreate` (lo existente, solo descrito). Lo de esta sección se hace una sola vez:

1. Aplicar `infra/bootstrap` con un perfil administrador y cargar en GitHub las variables
   `TF_STATE_BUCKET`, `TF_ROLE_ARN` y `BUDGET_EMAILS` (ver `infra/README.md`).
2. Cargar el valor del secreto `energyshark/wallet-api-key` con `put-secret-value`.
3. Subir el hop limit de IMDSv2 de la instancia a 2, para que los contenedores lleguen al rol de
   la instancia:

       aws ec2 modify-instance-metadata-options --instance-id <id> \
         --http-tokens required --http-put-response-hop-limit 2
```

- [ ] **Step 3: Commit de la documentación**

```bash
git add infra/README.md docs/infraestructura.md
git commit -m "docs: runbook de la infraestructura como código de la E3"
```

- [ ] **Step 4: Entrada del AI log (sin stage)**

Agregar al final de `docs/ai-logs/Melchort.md`, con el formato de `contratos/AGENTS.md`:
```markdown
## 2026-12-01 — E3, Rol 1: base de IaC, saga de humo y Prowler inicial

- **Herramienta y modo:** Claude Code, Claude Opus 5.5, agéntico.
- **Tarea:** leer el enunciado de la E3, repartirlo en 4 roles y, como Rol 1 (AWS y New Relic),
  dejar la base de infraestructura como código y el reporte inicial de Prowler.
- **Prompts relevantes:**
  > "Divide las tareas de manera equitativa para 4 roles. Todas las tareas relacionadas a AWS o new relic deben ser asignadas al mismo rol."

  > "Mi rol es el 1. Comencemos"
- **Qué produjo la IA:**
  - Spec y plan en `docs/superpowers/` (Terraform en tres stacks, CI que aplica `live`).
  - `infra/bootstrap`, `infra/live` (secreto, budget, saga de humo) e `infra/recreate`.
  - `.github/workflows/infra.yml`; `connector/saga_gateway.py` (I2) con tests;
    `scripts/smoke_saga.py`; runbook en `infra/README.md`.
  - Reporte inicial de Prowler en `docs/prowler/inicial/`.
- **Verificación:** <resultados reales: pytest, terraform validate de los tres stacks, plan de
  bootstrap y live, apply de bootstrap>.
- **Correcciones del integrante:** eligió Terraform, estado en S3 con lockfile y que el CI aplique
  al mergear (la IA recomendaba aplicar en local).
- **Referencia:** rama `feat/e3-infra`.
```
Reemplazar `<resultados reales…>` con lo observado. **No** hacer `git add` de este archivo.

---

### Task 9: Después del merge (requiere al usuario)

**Files:** ninguno.

- [ ] **Step 1:** Abrir el PR de `feat/e3-infra` (un PR para todo el repo backend). Esperar 2
  aprobaciones y el merge (lo hace el grupo).
- [ ] **Step 2:** El usuario carga las variables `TF_STATE_BUCKET`, `TF_ROLE_ARN` y
  `BUDGET_EMAILS` en GitHub (o autoriza explícitamente hacerlo con `gh variable set`). Esto debe
  estar **antes** del merge, o el primer apply falla y hay que re-ejecutarlo.
- [ ] **Step 3:** Verificar el run de `Infra (Terraform)` en `main`: `aplicar-live` en verde.
- [ ] **Step 4:** El usuario carga el valor del secreto de la wallet (`put-secret-value`). El
  agente no maneja ese valor.
- [ ] **Step 5:** Humo local: `AWS_PROFILE=energyshark python scripts/smoke_saga.py todo` → exit 0,
  `estado final: SUCCEEDED`, `repetir el nombre devuelve la misma ejecución: True`.
- [ ] **Step 6:** Consultar el hop limit actual
  (`aws ec2 describe-instances --instance-ids <id> --query 'Reservations[0].Instances[0].MetadataOptions'`);
  si es 1, **confirmar con el usuario** y subirlo a 2 (cambia la EC2 de producción, sin reinicio).
- [ ] **Step 7:** Humo desde la EC2 según `infra/README.md` (los comandos se envían con
  `aws ssm send-command --document-name AWS-RunShellScript` o los corre el usuario en una sesión
  de SSM). Expected: `SUCCEEDED`.
- [ ] **Step 8:** Avisar al Rol 3 que `SagaGateway` está listo (I2) y al Rol 2 que la saga de
  humo es la plantilla de despliegue de sus Lambdas.

## Notas para quien ejecute

- Task 1 (Prowler) corre en segundo plano y puede solaparse con la Task 2; la Task 3 (primer
  cambio en la cuenta) **no** empieza hasta que el reporte inicial esté guardado.
- Riesgo de memoria: connector tiene `mem_limit: 128m`. Cuando el Rol 3 use `SagaGateway` en el
  proceso del consumidor, revisar el consumo con boto3 cargado (el import es diferido justo por
  esto) y, si hace falta, subir el límite en `deploy/docker-compose.prod.yml`.
