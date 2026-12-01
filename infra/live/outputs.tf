output "smoke_state_machine_arn" {
  value = aws_sfn_state_machine.smoke.arn
}

output "wallet_api_key_secret_arn" {
  value = aws_secretsmanager_secret.wallet_api_key.arn
}
