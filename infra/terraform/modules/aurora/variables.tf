variable "prefix" {
  type = string
}

variable "subnet_ids" {
  type = list(string)
}

variable "security_group_id" {
  type = string
}

variable "engine_version" {
  description = "Aurora PostgreSQL 16.x that supports Serverless v2 auto-pause (min 0 ACU)"
  type        = string
  default     = "16.6"
}

variable "database_name" {
  type    = string
  default = "aquaops"
}

variable "min_acu" {
  type    = number
  default = 0
}

variable "max_acu" {
  type    = number
  default = 2
}

variable "auto_pause_seconds" {
  type    = number
  default = 600
}

variable "backup_retention_days" {
  type    = number
  default = 1
}

variable "deletion_protection" {
  type    = bool
  default = false
}

variable "skip_final_snapshot" {
  type    = bool
  default = true
}

variable "tags" {
  type    = map(string)
  default = {}
}
