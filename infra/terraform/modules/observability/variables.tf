variable "prefix" {
  type = string
}

variable "env" {
  type = string
}

variable "stream_name" {
  type = string
}

variable "on_failure_queue_name" {
  type = string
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
