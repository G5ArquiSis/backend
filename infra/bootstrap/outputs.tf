output "state_bucket" {
  value = aws_s3_bucket.tfstate.bucket
}

output "ci_role_arn" {
  value = aws_iam_role.ci_terraform.arn
}

output "boundary_arn" {
  value = aws_iam_policy.boundary.arn
}

output "newrelic_integration_role_arn" {
  value = aws_iam_role.newrelic_integration.arn
}
