variable "prefix" {
  type = string
}

variable "env" {
  type = string
}

variable "region" {
  type = string
}

variable "glue_db_prefix" {
  type = string
}

variable "lake_bucket_arn" {
  type = string
}

variable "artifacts_bucket_arn" {
  type = string
}

variable "logs_bucket_arn" {
  type = string
}

variable "stream_arn" {
  type = string
}

variable "state_table_arn" {
  type = string
}

variable "ledger_table_arn" {
  type = string
}

variable "lambda_dlq_arn" {
  type = string
}

variable "aurora_enabled" {
  description = "Known at plan time (counts cannot depend on ARNs created in the same apply)"
  type        = bool
  default     = false
}

variable "aurora_cluster_arn" {
  type    = string
  default = null
}

variable "aurora_secret_arn" {
  type    = string
  default = null
}

variable "tags" {
  type    = map(string)
  default = {}
}
