# Rol que New Relic asume para leer las métricas de CloudWatch de Lambda y Step Functions
# (integración AWS por polling, E3). Lo vincula `infra/live/newrelic.tf` con
# `newrelic_cloud_aws_link_account`, por eso este rol debe existir antes de mergear a main.
resource "aws_iam_role" "newrelic_integration" {
  name = "energyshark-newrelic-integration"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { AWS = "arn:aws:iam::754728514883:root" } # cuenta de New Relic
      Action    = "sts:AssumeRole"
      Condition = {
        # El ExternalId evita que otra cuenta de New Relic use este rol (confused deputy).
        StringEquals = { "sts:ExternalId" = var.newrelic_account_id }
      }
    }]
  })
}

# Solo lectura. Estas APIs de listado y de métricas no admiten restringir por recurso, por eso
# Resource es "*"; no hay ninguna acción de escritura.
resource "aws_iam_role_policy" "newrelic_integration" {
  name = "lectura-cloudwatch-lambda-states"
  role = aws_iam_role.newrelic_integration.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid    = "LecturaParaPolling"
      Effect = "Allow"
      Action = [
        "cloudwatch:GetMetricData",
        "cloudwatch:GetMetricStatistics",
        "cloudwatch:ListMetrics",
        "tag:GetResources",
        "lambda:ListFunctions",
        "lambda:ListAliases",
        "lambda:ListTags",
        "lambda:GetFunctionConfiguration",
        "lambda:ListEventSourceMappings",
        "states:ListStateMachines",
        "states:DescribeStateMachine",
        "states:ListTagsForResource",
        "states:ListActivities",
        "iam:ListAccountAliases",
        "config:BatchGetResourceConfig",
      ]
      Resource = "*"
    }]
  })
}
