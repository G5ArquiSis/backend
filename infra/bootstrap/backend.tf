# Se agrega después del primer apply (el bucket no existía antes). El bucket se pasa con
# -backend-config porque depende de la cuenta.
terraform {
  backend "s3" {
    key          = "bootstrap.tfstate"
    region       = "us-east-2"
    use_lockfile = true
    encrypt      = true
  }
}
