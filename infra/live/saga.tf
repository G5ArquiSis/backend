# Sagas del vendedor y del comprador (E3): una Lambda con todas las tareas + dos máquinas Standard.
#
# El código de las tareas es del Rol 2 (`master/app/saga`, ADR 0007): un único handler que despacha
# por `event["task"]`. Aquí se empaqueta `master/app` junto con el wrapper
# `infra/live/lambda/saga_handler.py` (lee la API key de la wallet desde Secrets Manager y aplana
# el evento del ASL). `scripts/build_saga_lambda.sh` arma `build/layer` y `build/package` antes del
# apply. Los secretos se crean siempre (solo el contenedor; el valor se carga a mano con
# `aws secretsmanager put-secret-value`); el resto se activa con `saga_enabled = true`.
# Mapeo infra <-> código: docs/saga-contrato-i1.md.

variable "saga_enabled" {
  description = "Crea la Lambda y las máquinas de las sagas. Se activa cuando master/app/saga esté desplegable y estén cargados los secretos (ADR 0010, docs/saga-contrato-i1.md)."
  type        = bool
  default     = false
}

variable "wallet_base_url" {
  description = "URL base de la wallet de la central, con /v1 (se pasa a la Lambda como WALLET_BASE_URL)."
  type        = string
  default     = "https://wallet.iic2173.org/v1"
}

variable "saga_master_url" {
  description = "Base de los endpoints /internal/saga/ de master (se pasa a la Lambda como SAGA_MASTER_URL). Nginx la expone con un token bearer (ADR 0010, docs/saga-contrato-i1.md)."
  type        = string
  default     = "https://melchort.me/internal/saga"
}

locals {
  saga_lambda_name = "energyshark-saga-tareas"
  saga_log_delivery_actions = [
    "logs:CreateLogDelivery",
    "logs:GetLogDelivery",
    "logs:UpdateLogDelivery",
    "logs:DeleteLogDelivery",
    "logs:ListLogDeliveries",
    "logs:PutResourcePolicy",
    "logs:DescribeResourcePolicies",
    "logs:DescribeLogGroups",
  ]
}

# --- Secretos (siempre) ---

# saga_internal_token: token bearer con el que la Lambda llama a /internal/saga/ de master
# (ADR 0010); el mismo valor va en SAGA_INTERNAL_TOKEN del .env de la EC2. broker_city sigue sin
# uso (la saga no publica al broker desde la Lambda): contenedor vacío por si hace falta.
resource "aws_secretsmanager_secret" "saga_internal_token" {
  name                    = "energyshark/saga-internal-token"
  description             = "Token bearer de la Lambda de la saga ante /internal/saga/ de master (ADR 0010)"
  recovery_window_in_days = 7
}

resource "aws_secretsmanager_secret" "broker_city" {
  name                    = "energyshark/broker-city"
  description             = "Reservado: credenciales del broker de la ciudad para la saga (aún sin uso)"
  recovery_window_in_days = 7
}

# --- Código y dependencias de la Lambda ---

# `scripts/build_saga_lambda.sh` deja el código en build/package (app/ de master + saga_handler.py).
data "archive_file" "saga" {
  count       = var.saga_enabled ? 1 : 0
  type        = "zip"
  source_dir  = "${path.module}/build/package"
  output_path = "${path.module}/build/saga.zip"
}

# El mismo script deja las dependencias en build/layer/python (Lambda exige ese prefijo).
data "archive_file" "saga_layer" {
  count       = var.saga_enabled ? 1 : 0
  type        = "zip"
  source_dir  = "${path.module}/build/layer"
  output_path = "${path.module}/build/saga-layer.zip"
}

resource "aws_lambda_layer_version" "saga_deps" {
  count               = var.saga_enabled ? 1 : 0
  layer_name          = "energyshark-saga-deps"
  filename            = data.archive_file.saga_layer[0].output_path
  source_code_hash    = data.archive_file.saga_layer[0].output_base64sha256
  compatible_runtimes = ["python3.12"]
}

# --- Lambda de las tareas ---

resource "aws_iam_role" "saga_tareas" {
  count                = var.saga_enabled ? 1 : 0
  name                 = "energyshark-saga-tareas-lambda"
  assume_role_policy   = data.aws_iam_policy_document.assume_lambda.json
  permissions_boundary = local.boundary_arn
}

resource "aws_iam_role_policy" "saga_tareas" {
  count = var.saga_enabled ? 1 : 0
  name  = "logs-y-secretos"
  role  = aws_iam_role.saga_tareas[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.tareas[0].arn}:*"
      },
      {
        # Solo la API key de la wallet y el token de master, que el wrapper lee en el cold start.
        Effect = "Allow"
        Action = "secretsmanager:GetSecretValue"
        Resource = [
          aws_secretsmanager_secret.wallet_api_key.arn,
          aws_secretsmanager_secret.saga_internal_token.arn,
        ]
      },
    ]
  })
}

resource "aws_cloudwatch_log_group" "tareas" {
  count             = var.saga_enabled ? 1 : 0
  name              = "/aws/lambda/${local.saga_lambda_name}"
  retention_in_days = 14
}

resource "aws_lambda_function" "tareas" {
  count            = var.saga_enabled ? 1 : 0
  function_name    = local.saga_lambda_name
  role             = aws_iam_role.saga_tareas[0].arn
  runtime          = "python3.12"
  handler          = "saga_handler.handler"
  filename         = data.archive_file.saga[0].output_path
  source_code_hash = data.archive_file.saga[0].output_base64sha256
  layers           = [aws_lambda_layer_version.saga_deps[0].arn]
  timeout          = 30
  memory_size      = 512 # cryptography tarda en importar con menos CPU

  environment {
    variables = {
      WALLET_BASE_URL                = var.wallet_base_url
      SAGA_MASTER_URL                = var.saga_master_url
      WALLET_API_KEY_SECRET_ARN      = aws_secretsmanager_secret.wallet_api_key.arn
      SAGA_INTERNAL_TOKEN_SECRET_ARN = aws_secretsmanager_secret.saga_internal_token.arn
    }
  }

  depends_on = [aws_cloudwatch_log_group.tareas, aws_iam_role_policy.saga_tareas]
}

# --- Máquinas de estados ---

locals {
  saga_maquinas = toset(["vendedor", "comprador"])
}

resource "aws_cloudwatch_log_group" "saga_sfn" {
  for_each          = var.saga_enabled ? local.saga_maquinas : toset([])
  name              = "/aws/vendedlogs/states/energyshark-saga-${each.key}"
  retention_in_days = 14
}

resource "aws_iam_role" "saga_sfn" {
  for_each             = var.saga_enabled ? local.saga_maquinas : toset([])
  name                 = "energyshark-saga-${each.key}-sfn"
  assume_role_policy   = data.aws_iam_policy_document.assume_states.json
  permissions_boundary = local.boundary_arn
}

resource "aws_iam_role_policy" "saga_sfn" {
  for_each = var.saga_enabled ? local.saga_maquinas : toset([])
  name     = "invocar-y-loguear"
  role     = aws_iam_role.saga_sfn[each.key].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = "lambda:InvokeFunction"
        Resource = [aws_lambda_function.tareas[0].arn, "${aws_lambda_function.tareas[0].arn}:*"]
      },
      {
        # Entrega de logs de Step Functions: AWS exige Resource "*".
        Effect   = "Allow"
        Action   = local.saga_log_delivery_actions
        Resource = "*"
      },
    ]
  })
}

resource "aws_sfn_state_machine" "saga" {
  for_each = var.saga_enabled ? local.saga_maquinas : toset([])
  name     = "energyshark-saga-${each.key}"
  type     = "STANDARD"
  role_arn = aws_iam_role.saga_sfn[each.key].arn
  definition = templatefile("${path.module}/asl/saga-${each.key}.asl.json", {
    lambda_tareas = aws_lambda_function.tareas[0].arn
  })

  logging_configuration {
    log_destination        = "${aws_cloudwatch_log_group.saga_sfn[each.key].arn}:*"
    include_execution_data = false
    level                  = "ERROR"
  }

  depends_on = [aws_iam_role_policy.saga_sfn]
}
