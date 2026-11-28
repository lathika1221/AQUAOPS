variable "prefix" {
  type = string
}

variable "shard_count" {
  type    = number
  default = 1
}

variable "on_demand" {
  type    = bool
  default = false
}

variable "retention_hours" {
  description = "24 h is the base price; longer retention bills extra per shard-hour"
  type        = number
  default     = 24
}

variable "enhanced_shard_metrics" {
  description = "Shard-level CloudWatch metrics bill as custom metrics"
  type        = bool
  default     = false
}

variable "tags" {
  type    = map(string)
  default = {}
}
