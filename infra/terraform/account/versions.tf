terraform {
  required_version = ">= 1.9.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }

  # Separate state from every environment (envs/*). Teardown of an environment never
  # touches this stack. Local state by default; for real use, copy backend.tf.example to
  # backend.tf (S3 backend, key aquaops/account/terraform.tfstate) before the first init.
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
