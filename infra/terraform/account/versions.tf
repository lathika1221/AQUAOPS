terraform {
  required_version = ">= 1.9.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }

  # Separate state from every environment (envs/*). Teardown of an environment never
  # touches this stack. For a shared account, use an S3 backend with its own key.
}

provider "aws" {
  region = var.region

  # Refuse to run against any account other than the one that was approved.
  allowed_account_ids = var.allowed_account_ids

  default_tags {
    tags = {
      project    = "aquaops"
      scope      = "account"
      managed_by = "terraform/infra/terraform/account"
    }
  }
}
