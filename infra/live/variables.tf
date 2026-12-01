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
