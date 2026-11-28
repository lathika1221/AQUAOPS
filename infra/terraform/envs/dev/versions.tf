terraform {
  required_version = ">= 1.9.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }

  # Local state by default. For a shared environment, copy backend.tf.example to
  # backend.tf (S3 backend with native lockfile) before the first init.
}

provider "aws" {
  region = var.region

  # Refuse to run against any account other than the one that was approved.
  allowed_account_ids = var.allowed_account_ids

  default_tags {
    tags = local.tags
  }
}
