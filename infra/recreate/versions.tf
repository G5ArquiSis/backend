# Describe la infraestructura creada a mano en la E1/E2 para recrearla en una cuenta limpia.
# NO se aplica en la cuenta del grupo: ahí estos recursos ya existen y no se importan.
terraform {
  required_version = ">= 1.10"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }

  backend "s3" {
    key          = "recreate.tfstate"
    region       = "us-east-2"
    use_lockfile = true
    encrypt      = true
  }
}

provider "aws" {
  region = var.region

  default_tags {
    tags = {
      Project   = "energyshark"
      ManagedBy = "terraform"
      Stack     = "recreate"
    }
  }
}

data "aws_caller_identity" "current" {}

locals {
  account_id = data.aws_caller_identity.current.account_id
}
