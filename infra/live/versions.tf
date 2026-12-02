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
    newrelic = {
      source  = "newrelic/newrelic"
      version = "~> 3.0"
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

# La API key (User key) llega por la variable de entorno NEW_RELIC_API_KEY; no se pasa por variables.
provider "newrelic" {
  account_id = var.newrelic_account_id
  region     = "US"
}
