# Sagas del vendedor y del comprador (E3): Lambdas por tarea + dos máquinas Standard.
#
# Los secretos se crean siempre (solo el contenedor; el valor se carga a mano con
# `aws secretsmanager put-secret-value`). El resto se activa con `saga_enabled = true`, cuando el
# Rol 2 tenga `saga/tareas/*`. Contrato de las tareas: docs/saga-contrato-i1.md.

variable "saga_enabled" {
  description = "Crea las Lambdas y las máquinas de las sagas. Se activa cuando el Rol 2 tenga saga/tareas/*."
  type        = bool
  default     = false
}

variable "wallet_base_url" {
  description = "URL base de la wallet de la central, con /v1 (se pasa a las Lambdas como WALLET_BASE_URL)."
  type        = string
  default     = "https://wallet.iic2173.net"
}

variable "master_internal_url" {
  description = "URL de master para /internal/* (se pasa a las Lambdas como MASTER_INTERNAL_URL)."
  type        = string
  default     = "https://melchort.me"
}

locals {
  # Nombre lógico = módulo Python saga/tareas/<nombre>.py. La función se llama con guiones.
  tareas = toset([
    "proponer",
    "avisar",
    "esperar_cierre",
    "reconciliar",
    "cancelar",
    "compensar",
    "registrar",
    "verificar",
    "revisar_plazo",
    "aceptar",
    "avisar_rechazo",
  ])

  saga_lambda_name = { for t in local.tareas : t => "energyshark-saga-${replace(t, "_", "-")}" }
  saga_lambda_arns = { for t, f in aws_lambda_function.tarea : t => f.arn }
  saga_secret_arns = [
    aws_secretsmanager_secret.wallet_api_key.arn,
    aws_secretsmanager_secret.saga_internal_token.arn,
    aws_secretsmanager_secret.broker_city.arn,
  ]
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

resource "aws_secretsmanager_secret" "saga_internal_token" {
  name                    = "energyshark/saga-internal-token"
  description             = "Token con el que las Lambdas de la saga llaman a /internal/* de master"
  recovery_window_in_days = 7
}

resource "aws_secretsmanager_secret" "broker_city" {
  name                    = "energyshark/broker-city"
  description             = "Credenciales del broker de la ciudad para publicar bid-accepted desde las Lambdas"
  recovery_window_in_days = 7
}

# --- Código y dependencias de las Lambdas ---

data "archive_file" "saga" {
  count       = var.saga_enabled ? 1 : 0
  type        = "zip"
  source_dir  = "${path.module}/../../saga"
  output_path = "${path.module}/build/saga.zip"
  excludes    = ["__pycache__", "smoke", "requirements.txt"]
}

# El CI llena infra/live/build/layer antes de `terraform apply`:
#   pip install -r saga/requirements.txt -t infra/live/build/layer/python
# (Lambda exige que las librerías de un layer de Python estén bajo `python/`.)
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

# --- Lambdas de las tareas ---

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
        Resource = [for g in aws_cloudwatch_log_group.tarea : "${g.arn}:*"]
      },
      {
        Effect   = "Allow"
        Action   = "secretsmanager:GetSecretValue"
        Resource = local.saga_secret_arns
      },
    ]
  })
}

resource "aws_cloudwatch_log_group" "tarea" {
  for_each          = var.saga_enabled ? local.tareas : toset([])
  name              = "/aws/lambda/${local.saga_lambda_name[each.key]}"
  retention_in_days = 14
}

resource "aws_lambda_function" "tarea" {
  for_each         = var.saga_enabled ? local.tareas : toset([])
  function_name    = local.saga_lambda_name[each.key]
  role             = aws_iam_role.saga_tareas[0].arn
  runtime          = "python3.12"
  handler          = "tareas.${each.key}.handler"
  filename         = data.archive_file.saga[0].output_path
  source_code_hash = data.archive_file.saga[0].output_base64sha256
  layers           = [aws_lambda_layer_version.saga_deps[0].arn]
  timeout          = 30
  memory_size      = 256

  environment {
    variables = {
      WALLET_BASE_URL                = var.wallet_base_url
      WALLET_API_KEY_SECRET_ARN      = aws_secretsmanager_secret.wallet_api_key.arn
      MASTER_INTERNAL_URL            = var.master_internal_url
      SAGA_INTERNAL_TOKEN_SECRET_ARN = aws_secretsmanager_secret.saga_internal_token.arn
      BROKER_SECRET_ARN              = aws_secretsmanager_secret.broker_city.arn
      CITY_CODE                      = "TAL"
    }
  }

  depends_on = [aws_cloudwatch_log_group.tarea, aws_iam_role_policy.saga_tareas]
}

# --- Máquinas de estados ---

locals {
  # Tareas que usa cada máquina (para limitar lambda:InvokeFunction).
  saga_tareas_vendedor  = ["proponer", "avisar", "esperar_cierre", "reconciliar", "cancelar", "compensar", "registrar"]
  saga_tareas_comprador = ["verificar", "revisar_plazo", "aceptar", "reconciliar", "registrar", "avisar_rechazo"]
  saga_maquinas = {
    vendedor  = local.saga_tareas_vendedor
    comprador = local.saga_tareas_comprador
  }
}

resource "aws_cloudwatch_log_group" "saga_sfn" {
  for_each          = var.saga_enabled ? local.saga_maquinas : {}
  name              = "/aws/vendedlogs/states/energyshark-saga-${each.key}"
  retention_in_days = 14
}

resource "aws_iam_role" "saga_sfn" {
  for_each             = var.saga_enabled ? local.saga_maquinas : {}
  name                 = "energyshark-saga-${each.key}-sfn"
  assume_role_policy   = data.aws_iam_policy_document.assume_states.json
  permissions_boundary = local.boundary_arn
}

resource "aws_iam_role_policy" "saga_sfn" {
  for_each = var.saga_enabled ? local.saga_maquinas : {}
  name     = "invocar-y-loguear"
  role     = aws_iam_role.saga_sfn[each.key].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = "lambda:InvokeFunction"
        Resource = flatten([
          for t in each.value : [local.saga_lambda_arns[t], "${local.saga_lambda_arns[t]}:*"]
        ])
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
  for_each = var.saga_enabled ? local.saga_maquinas : {}
  name     = "energyshark-saga-${each.key}"
  type     = "STANDARD"
  role_arn = aws_iam_role.saga_sfn[each.key].arn
  definition = templatefile("${path.module}/asl/saga-${each.key}.asl.json", {
    for t in each.value : "lambda_${t}" => local.saga_lambda_arns[t]
  })

  logging_configuration {
    log_destination        = "${aws_cloudwatch_log_group.saga_sfn[each.key].arn}:*"
    include_execution_data = false
    level                  = "ERROR"
  }

  depends_on = [aws_iam_role_policy.saga_sfn]
}
