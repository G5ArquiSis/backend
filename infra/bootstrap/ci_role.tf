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
      {
        # Terraform valida la definicion ASL antes de crear la maquina; la accion se evalua
        # contra stateMachine:* (aun no existe el ARN), asi que no admite restriccion por nombre.
        Sid      = "ValidarDefiniciones"
        Effect   = "Allow"
        Action   = "states:ValidateStateMachineDefinition"
        Resource = "*"
      },
      {
        Sid    = "Lambda"
        Effect = "Allow"
        Action = "lambda:*"
        Resource = [
          "arn:aws:lambda:${local.r}:${local.a}:function:energyshark-*",
          "arn:aws:lambda:${local.r}:${local.a}:layer:energyshark-*",
          "arn:aws:lambda:${local.r}:${local.a}:layer:energyshark-*:*",
        ]
      },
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
