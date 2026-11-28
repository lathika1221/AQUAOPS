variable "prefix" {
  type = string
}

variable "enabled" {
  description = "Create the replication instance, endpoints and task (the instance bills hourly)"
  type        = bool
  default     = false
}

variable "create_dms_vpc_role" {
  description = "false if the account already has dms-vpc-role"
  type        = bool
  default     = true
}

variable "instance_class" {
  type    = string
  default = "dms.t3.micro"
}

variable "engine_version" {
  type    = string
  default = "3.5.4"
}

variable "subnet_ids" {
  type = list(string)
}

variable "security_group_id" {
  type = string
}

variable "database_name" {
  type = string
}

variable "source_secret_arn" {
  type = string
}

variable "source_secret_role_arn" {
  type = string
}

variable "lake_bucket" {
  type = string
}

variable "s3_role_arn" {
  type = string
}

variable "schema" {
  type    = string
  default = "ops"
}

variable "tables" {
  description = "Replicated tables; every one has a primary key (aquaops_aws.cdc.tables.PRIMARY_KEYS)"
  type        = list(string)
  default     = ["locations", "facilities", "cooling_systems", "incidents", "incident_actions", "audit_log", "cdc_heartbeat"]
}

variable "cdc_max_batch_interval_s" {
  description = "Upper bound on how long DMS buffers changes before writing an S3 file; a floor on observed lag"
  type        = number
  default     = 60
}

variable "tags" {
  type    = map(string)
  default = {}
}
