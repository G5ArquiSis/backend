variable "region" {
  type    = string
  default = "us-east-2"
}

variable "github_oidc_sub" {
  description = "Unico sub de GitHub que puede asumir el rol del CI de Terraform (main del repo backend)."
  type        = string
  default     = "repo:G5ArquiSis@334693360/backend@1391425536:ref:refs/heads/main"
}

variable "create_github_oidc_provider" {
  description = "true solo en una cuenta limpia: en la del grupo el proveedor ya existe (lo usa el deploy)."
  type        = bool
  default     = false
}

variable "ec2_role_name" {
  description = "Rol de la EC2 al que se le da acceso a Step Functions."
  type        = string
  default     = "energyshark-ec2"
}

variable "attach_ec2_saga_policy" {
  description = "false en el primer apply de una cuenta limpia, antes de que recreate cree el rol de la EC2."
  type        = bool
  default     = true
}

variable "newrelic_account_id" {
  description = "ID de la cuenta de New Relic; se usa como ExternalId al asumir el rol de la integración con AWS."
  type        = string
  default     = "8591548"
}
