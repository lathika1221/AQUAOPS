variable "prefix" {
  type = string
}

variable "force_destroy" {
  description = "Allow terraform destroy to empty the buckets. true only for disposable dev/test environments."
  type        = bool
  default     = false
}

variable "kms_key_arn" {
  description = "Customer-managed KMS key; null uses SSE-S3 (no per-request KMS charges)"
  type        = string
  default     = null
}

variable "retention_days" {
  description = "prefix -> expiration days; keep in sync with aquaops_aws.lake.RETENTION_DAYS"
  type        = map(number)
  default = {
    "raw/telemetry"        = 90
    "processed/stream"     = 90
    "quarantine/telemetry" = 180
    "cdc/aurora"           = 90
    "bronze/telemetry"     = 180
    "reports"              = 365
  }
}

variable "silver_ia_after_days" {
  type    = number
  default = 90
}

variable "log_retention_days" {
  type    = number
  default = 30
}

variable "tags" {
  type    = map(string)
  default = {}
}
