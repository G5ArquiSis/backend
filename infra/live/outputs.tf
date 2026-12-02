output "smoke_state_machine_arn" {
  value = aws_sfn_state_machine.smoke.arn
}

output "wallet_api_key_secret_arn" {
  value = aws_secretsmanager_secret.wallet_api_key.arn
}

output "saga_vendedor_arn" {
  description = "ARN de la máquina del vendedor; null si saga_enabled = false."
  value       = try(aws_sfn_state_machine.saga["vendedor"].arn, null)
}

output "saga_comprador_arn" {
  description = "ARN de la máquina del comprador; null si saga_enabled = false."
  value       = try(aws_sfn_state_machine.saga["comprador"].arn, null)
}

output "saga_internal_token_secret_arn" {
  value = aws_secretsmanager_secret.saga_internal_token.arn
}

output "broker_city_secret_arn" {
  value = aws_secretsmanager_secret.broker_city.arn
}

output "newrelic_policy_id" {
  value = newrelic_alert_policy.e3.id
}
