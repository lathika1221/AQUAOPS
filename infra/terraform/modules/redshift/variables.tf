variable "prefix" {
  type = string
}

variable "enabled" {
  type    = bool
  default = false
}

variable "database_name" {
  type    = string
  default = "aquaops"
}

variable "role_arn" {
  type = string
}

variable "subnet_ids" {
  type = list(string)
}

variable "security_group_id" {
  type = string
}

variable "base_rpu" {
  description = "8 RPU is the smallest base capacity"
  type        = number
  default     = 8
}

variable "max_rpu" {
  type    = number
  default = 8
}

variable "max_query_seconds" {
  type    = number
  default = 600
}

variable "daily_rpu_hour_limit" {
  type    = number
  default = 4
}

variable "tags" {
  type    = map(string)
  default = {}
}
