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
