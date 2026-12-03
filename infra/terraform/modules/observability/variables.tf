variable "prefix" {
  type = string
}

variable "env" {
  type = string
}

variable "stream_name" {
  description = "Kinesis stream; null = no Kinesis alarms"
  type        = string
  default     = null
}

variable "on_failure_queue_name" {
  description = "Kinesis on-failure queue; null = no alarm"
  type        = string
  default     = null
}

variable "sqs_queue_name" {
  description = "SQS FIFO telemetry queue; null = no SQS alarms"
  type        = string
  default     = null
}

variable "sqs_dlq_name" {
  type    = string
  default = null
}

variable "lambda_function_names" {
  type    = list(string)
  default = []
}

variable "dms_instance_id" {
  type    = string
  default = null
}

variable "dms_task_id" {
  type    = string
  default = null
}

variable "alert_emails" {
  type    = list(string)
  default = []
}

variable "monthly_budget_usd" {
  description = "0 disables the budget. The cost-allocation tag 'project' must be activated in Billing for the filter to match."
  type        = number
  default     = 50
}

variable "log_retention_days" {
  type    = number
  default = 14
}

variable "tags" {
  type    = map(string)
  default = {}
}
