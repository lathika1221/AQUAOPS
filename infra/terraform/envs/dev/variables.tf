variable "env" {
  type    = string
  default = "dev"
}

variable "region" {
  description = "Deployment region. The SQS-first MVP and its cost model target Asia Pacific (Sydney)."
  type        = string
  default     = "ap-southeast-2"
}

variable "allowed_account_ids" {
  description = "The single AWS account approved for this environment. Required, so a wrong profile fails at plan."
  type        = list(string)
  validation {
    condition     = length(var.allowed_account_ids) == 1
    error_message = "Set exactly one approved account id."
  }
}

variable "az_count" {
  type    = number
  default = 3
}

variable "kinesis_shards" {
  type    = number
  default = 1
}

variable "lambda_image_uri" {
  description = "Shared image for BOTH consumer paths (kept for the Kinesis stages 2-4). Used only where kinesis_lambda_image_uri or sqs_lambda_image_uri is empty; empty everywhere creates no functions."
  type        = string
  default     = ""
}

variable "kinesis_lambda_image_uri" {
  description = "Image for the Kinesis consumers (raw-archiver, stream-processor). Empty falls back to lambda_image_uri."
  type        = string
  default     = ""
}

variable "sqs_lambda_image_uri" {
  description = "Image for the SQS FIFO consumer (sqs-stream-processor). Empty falls back to lambda_image_uri."
  type        = string
  default     = ""
}

# ---- transport and service switches (each independently optional) ----
variable "enable_kinesis" {
  description = "Kinesis Data Stream (bills per shard-hour while it exists, even idle) and its alarms"
  type        = bool
  default     = true
}

variable "enable_kinesis_consumers" {
  description = "Kinesis Lambda consumers, their roles, log groups and on-failure queue; needs enable_kinesis"
  type        = bool
  default     = true
  validation {
    condition     = !var.enable_kinesis_consumers || var.enable_kinesis
    error_message = "enable_kinesis_consumers needs enable_kinesis = true."
  }
}

variable "enable_sqs" {
  description = "SQS FIFO telemetry queue + FIFO dead-letter queue (pay per request; nothing bills while no request is made)"
  type        = bool
  default     = true
}

variable "enable_sqs_consumer" {
  description = "SQS Lambda consumer, its role and alarms; needs enable_sqs. The function is created only when an SQS image URI is set."
  type        = bool
  default     = true
  validation {
    condition     = !var.enable_sqs_consumer || var.enable_sqs
    error_message = "enable_sqs_consumer needs enable_sqs = true."
  }
}

variable "sqs_event_source_enabled" {
  description = "State of the SQS event source mapping. While enabled, Lambda long-polls the queue and every empty receive is a billed SQS request; set false outside a test window."
  type        = bool
  default     = true
}

variable "enable_glue" {
  description = "Glue Data Catalog databases/tables, crawlers, ETL jobs and the Data Quality ruleset (jobs bill only when run)"
  type        = bool
  default     = true
}

variable "enable_emr" {
  description = "EMR Serverless application, its ECR repository and runtime role (bills only while jobs run)"
  type        = bool
  default     = true
}

variable "enable_network" {
  description = "Private VPC (no NAT) with the free S3 gateway endpoint. Only Aurora, DMS and Redshift use it, and they force it on."
  type        = bool
  default     = true
}

variable "emr_image_uri" {
  description = "Custom EMR Serverless image (docker/emr.Dockerfile) pushed to ECR"
  type        = string
  default     = ""
}

variable "enable_aurora" {
  description = "Aurora Serverless v2 (ACU-hours while active; storage and backups always)"
  type        = bool
  default     = false
}

variable "aurora_max_acu" {
  type    = number
  default = 2
}

variable "enable_dms" {
  description = "DMS replication instance + task (bills per instance-hour while it exists); needs enable_aurora"
  type        = bool
  default     = false
}

variable "enable_redshift" {
  description = "Redshift Serverless namespace and workgroup (RPU-hours while queries run, storage always)"
  type        = bool
  default     = false
}

variable "disposable" {
  description = "true lets destroy empty buckets and skip final snapshots (test environments only)"
  type        = bool
  default     = true
}

variable "alert_emails" {
  description = "Recipients of budget and alarm notifications. Each must confirm the SNS subscription email before the test window starts."
  type        = list(string)
  default     = []
  validation {
    condition     = length(var.alert_emails) > 0 || var.allow_no_alert_recipients
    error_message = "Set at least one alert_emails recipient (the budget only alerts; it is not a spend cap), or set allow_no_alert_recipients = true to deploy knowingly without notifications."
  }
}

variable "allow_no_alert_recipients" {
  description = "Explicit opt-out: deploy with nobody receiving budget or alarm notifications"
  type        = bool
  default     = false
}

variable "monthly_budget_usd" {
  type    = number
  default = 50
}

variable "extra_tags" {
  type    = map(string)
  default = {}
}

variable "lambda_trust_require_source_account" {
  description = "aws:SourceAccount condition on the Lambda execution-role trust policies. Lambda does not document sending this key; set false only if the first apply reports that Lambda cannot assume the role."
  type        = bool
  default     = true
}
