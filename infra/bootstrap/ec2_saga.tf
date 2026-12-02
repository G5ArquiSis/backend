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
