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
