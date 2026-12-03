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
  description = "Kinesis stream ARN; null when Kinesis is disabled"
  type        = string
  default     = null
}

variable "kinesis_consumers_enabled" {
  type    = bool
  default = true
}

variable "sqs_consumer_enabled" {
  type    = bool
  default = true
}

variable "glue_enabled" {
  type    = bool
  default = true
}

variable "emr_enabled" {
  type    = bool
  default = true
}

variable "dms_enabled" {
  description = "DMS S3-target role (only with Aurora + DMS)"
  type        = bool
  default     = false
}

variable "redshift_enabled" {
  description = "Redshift Serverless COPY/Spectrum role"
  type        = bool
  default     = false
}

variable "state_table_arn" {
  type = string
}

variable "ledger_table_arn" {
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

variable "dms_restrict_source_arn" {
  description = "Also require aws:SourceArn = a DMS endpoint of this account/region on the secret-access role. Verified by `aws dms test-connection` on first deployment; set false only if DMS does not send the key."
  type        = bool
  default     = true
}

variable "sqs_queue_arn" {
  description = "FIFO telemetry queue consumed by the SQS Lambda; null when SQS is disabled"
  type        = string
  default     = null
}

variable "lambda_trust_require_source_account" {
  description = "Keep aws:SourceAccount in the Lambda execution-role trust policies (unverified on AWS; see main.tf)"
  type        = bool
  default     = true
}
