variable "region" {
  type    = string
  default = "us-east-2"
}

variable "instance_type" {
  type    = string
  default = "t3.micro"
}

variable "ssh_cidr" {
  description = "CIDR permitido para SSH; null (por defecto) deja el puerto 22 cerrado y la EC2 se opera por SSM."
  type        = string
  default     = null
}

variable "key_name" {
  description = "Par de claves EC2 para SSH; null para operar solo por SSM."
  type        = string
  default     = null
}

variable "backend_origin" {
  type    = string
  default = "https://melchort.me"
}

variable "api_domain" {
  type    = string
  default = "api.melchort.me"
}

variable "api_certificate_arn" {
  description = "Certificado de ACM en la región del API para api_domain."
  type        = string
}

variable "cors_origins" {
  type    = list(string)
  default = ["https://app.melchort.me", "http://localhost:5173"]
}

variable "auth0_domain" {
  description = "Dominio del tenant de Auth0, sin https://."
  type        = string
}

variable "auth0_audience" {
  type    = string
  default = "https://api.melchort.me"
}

variable "gateway_secret_parameter" {
  description = "Parámetro SSM SecureString con el x-gateway-secret (se crea antes del stack)."
  type        = string
  default     = "/energyshark/gateway-secret"
}

variable "app_domain" {
  type    = string
  default = "app.melchort.me"
}

variable "app_certificate_arn_us_east_1" {
  description = "Certificado de ACM en us-east-1 (CloudFront solo acepta esa región) para app_domain."
  type        = string
}
