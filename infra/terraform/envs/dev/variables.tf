variable "env" {
  type    = string
  default = "dev"
}

variable "region" {
  type    = string
  default = "us-east-1"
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
  description = "Set after scripts/p2_build_lambda_image.sh pushes the image; empty creates no functions"
  type        = string
  default     = ""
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

variable "create_dms_vpc_role" {
  type    = bool
  default = true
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
  type    = list(string)
  default = []
}

variable "monthly_budget_usd" {
  type    = number
  default = 50
}

variable "extra_tags" {
  type    = map(string)
  default = {}
}
