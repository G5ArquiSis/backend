terraform {
  required_version = ">= 1.10"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    archive = {
      source  = "hashicorp/archive"
      version = "~> 2.7"
    }
  }

  # El bucket se pasa con -backend-config="bucket=..." (depende de la cuenta).
  backend "s3" {
    key          = "live.tfstate"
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
      Stack     = "live"
    }
  }
}
