variable "env" {
  type = string
}

variable "log_retention_days" {
  type    = number
  default = 14
}

variable "prefix" {
  type = string
}

variable "db_prefix" {
  type = string
}

variable "lake_bucket" {
  type = string
}

variable "artifacts_bucket" {
  type = string
}

variable "logs_bucket" {
  type = string
}

variable "role_arn" {
  type = string
}

variable "table_dir" {
  description = "Directory of generated table definitions (infra/glue/tables)"
  type        = string
}

variable "dqdl_file" {
  type = string
}

variable "etl_workers" {
  description = "G.1X workers (2 is the minimum); each bills 1 DPU-hour per hour, per second with a 1-minute minimum"
  type        = number
  default     = 2
}

variable "tags" {
  type    = map(string)
  default = {}
}

variable "cdc_tables" {
  type    = list(string)
  default = ["locations", "facilities", "cooling_systems", "incidents", "incident_actions", "audit_log", "cdc_heartbeat"]
}
