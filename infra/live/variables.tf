variable "region" {
  type    = string
  default = "us-east-2"
}

variable "budget_emails" {
  description = "Correos que reciben los avisos del budget. En CI vienen de la variable BUDGET_EMAILS (lista JSON)."
  type        = list(string)
}

variable "budget_limit_usd" {
  description = "Tope mensual de Step Functions + Lambda, en USD."
  type        = string
  default     = "5"
}

variable "newrelic_account_id" {
  description = "ID de la cuenta de New Relic. En CI viene de la variable NEW_RELIC_ACCOUNT_ID (TF_VAR_newrelic_account_id)."
  type        = number
}

variable "alerts_webhook_token" {
  description = "Token Bearer con el que New Relic llama al webhook del feed. En CI viene del secreto ALERTS_WEBHOOK_TOKEN."
  type        = string
  sensitive   = true
}

variable "newrelic_app_name" {
  description = "NEW_RELIC_APP_NAME de producción; todas las alertas filtran por él."
  type        = string
  default     = "EnergyShark E1"
}

variable "alerts_webhook_url" {
  description = "Endpoint de master que recibe las alertas para el feed del panel."
  type        = string
  default     = "https://melchort.me/internal/alerts"
}
