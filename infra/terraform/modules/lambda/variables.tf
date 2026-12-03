variable "prefix" {
  type = string
}

variable "kinesis_consumers_enabled" {
  description = "Kinesis consumers (raw-archiver, stream-processor), their log groups and the on-failure queue"
  type        = bool
  default     = true
}

variable "kinesis_image_uri" {
  description = "ECR image URI for the Kinesis consumers (repo:tag or repo@sha256:...). Empty = no Kinesis functions."
  type        = string
  default     = ""
}

variable "role_arns" {
  description = "function key (raw-archiver, stream-processor, sqs-stream-processor) -> execution role ARN"
  type        = map(string)
}

variable "stream_arn" {
  description = "Kinesis stream ARN; null when Kinesis is disabled"
  type        = string
  default     = null
  validation {
    condition     = var.stream_arn == null || can(regex("^arn:[^:]+:kinesis:", var.stream_arn))
    error_message = "stream_arn must be a Kinesis stream ARN or null."
  }
}

variable "stream_name" {
  type    = string
  default = null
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
  description = "Kinesis event source mappings can be disabled to pause consumption without deleting state"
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

variable "sqs_consumer_enabled" {
  description = "SQS FIFO consumer (sqs-stream-processor)"
  type        = bool
  default     = true
}

variable "sqs_image_uri" {
  description = "ECR image URI for the SQS consumer. Empty = no SQS function."
  type        = string
  default     = ""
}

variable "sqs_role_arn" {
  type    = string
  default = null
}

variable "sqs_queue_arn" {
  type    = string
  default = null
}

variable "sqs_queue_name" {
  type    = string
  default = null
}

variable "sqs_event_source_enabled" {
  description = "false keeps the SQS event source mapping but stops it polling (no empty-receive requests)"
  type        = bool
  default     = true
}

variable "sqs_memory_mb" {
  type    = number
  default = 1024
}

variable "sqs_timeout_seconds" {
  type    = number
  default = 120
}

variable "sqs_visibility_timeout_seconds" {
  description = "The queue's visibility timeout, checked against 6x sqs_timeout_seconds"
  type        = number
  default     = 720
}

variable "sqs_max_concurrency" {
  description = "Event source mapping maximum concurrency of the SQS consumer (2 is the SQS minimum); the function itself is unreserved"
  type        = number
  default     = 2
  validation {
    condition     = var.sqs_max_concurrency >= 2 && var.sqs_max_concurrency <= 10
    error_message = "sqs_max_concurrency must be 2..10 (2 is the SQS event source minimum)."
  }
}
