variable "prefix" {
  type = string
}

variable "region" {
  type = string
}

variable "cidr_block" {
  type    = string
  default = "10.42.0.0/20"
}

variable "az_count" {
  description = "Aurora, DMS and Redshift Serverless need subnets in at least 2 AZs (Redshift Serverless: 3 in some regions)"
  type        = number
  default     = 3
  validation {
    condition     = var.az_count >= 2 && var.az_count <= 4
    error_message = "az_count must be between 2 and 4."
  }
}

variable "enable_secretsmanager_endpoint" {
  description = "Interface endpoint for DMS to read the Aurora secret. Bills per AZ-hour while it exists."
  type        = bool
  default     = true
}

variable "tags" {
  type    = map(string)
  default = {}
}
