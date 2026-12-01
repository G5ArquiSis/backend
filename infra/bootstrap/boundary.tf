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
        Resource = "arn:aws:secretsmanager:${local.r}:${local.a}:secret:energyshark/*"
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
