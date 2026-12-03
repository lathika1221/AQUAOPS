variable "prefix" {
  type = string
}

variable "image_uri" {
  description = "ECR image URI (repo:tag or repo@sha256:...). Empty = create ECR repo and queue only."
  type        = string
  default     = ""
}

variable "role_arns" {
  description = "function key (raw-archiver, stream-processor) -> execution role ARN"
  type        = map(string)
}

variable "stream_arn" {
  type = string
}

variable "stream_name" {
  type = string
}

variable "lake_bucket" {
  type = string
}

variable "state_table" {
  type = string
}

variable "ledger_table" {
  type = string
}

variable "aurora_enabled" {
  type    = bool
  default = false
}

variable "aurora_cluster_arn" {
  type    = string
  default = null
}

variable "aurora_secret_arn" {
  type    = string
  default = null
}

variable "aurora_database" {
  type    = string
  default = "aquaops"
}

variable "reserved_concurrency" {
  type    = number
  default = 4
}

variable "max_retry_attempts" {
  type    = number
  default = 5
}

variable "max_record_age_seconds" {
  type    = number
  default = 21600
}

variable "consumers_enabled" {
  description = "Event source mappings can be disabled to pause consumption without deleting state"
  type        = bool
  default     = true
}

variable "force_delete_images" {
  type    = bool
  default = false
}

variable "log_retention_days" {
  type    = number
  default = 14
}

variable "tags" {
  type    = map(string)
  default = {}
}

variable "sqs_role_arn" {
  type = string
}

variable "sqs_queue_arn" {
  type = string
}

variable "sqs_queue_name" {
  type = string
}
