# Solo el contenedor: el valor lo carga el grupo con `aws secretsmanager put-secret-value`
# y nunca pasa por el código ni por el estado de Terraform.
resource "aws_secretsmanager_secret" "wallet_api_key" {
  name                    = "energyshark/wallet-api-key"
  description             = "API key de la wallet del curso para las Lambdas de la saga"
  recovery_window_in_days = 7
}
