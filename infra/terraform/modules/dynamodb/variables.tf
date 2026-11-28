variable "prefix" {
  type = string
}

variable "point_in_time_recovery" {
  description = "PITR bills per GB-month; off for disposable test environments"
  type        = bool
  default     = false
}

variable "deletion_protection" {
  type    = bool
  default = false
}

variable "tags" {
  type    = map(string)
  default = {}
}
