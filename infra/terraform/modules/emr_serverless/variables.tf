variable "prefix" {
  type = string
}

variable "env" {
  type = string
}

variable "logs_bucket" {
  type = string
}

variable "release_label" {
  description = "EMR release with Spark 3.5 (matches the local PySpark 3.5 used in tests)"
  type        = string
  default     = "emr-7.5.0"
}

variable "max_vcpu" {
  type    = number
  default = 16
}

variable "max_memory_gb" {
  type    = number
  default = 64
}

variable "max_disk_gb" {
  type    = number
  default = 200
}

variable "log_retention_days" {
  type    = number
  default = 14
}

variable "tags" {
  type    = map(string)
  default = {}
}

variable "image_uri" {
  description = "Custom image from docker/emr.Dockerfile (Python 3.12 + pinned packages); required before running the backfill job"
  type        = string
  default     = ""
}

variable "force_delete_images" {
  type    = bool
  default = false
}
