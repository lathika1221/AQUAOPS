variable "prefix" {
  type = string
}

variable "visibility_timeout_seconds" {
  description = "At least 6x the consumer Lambda timeout (AWS guidance for SQS event sources)"
  type        = number
  default     = 720
}

variable "max_receive_count" {
  description = "Receives before a message moves to the FIFO DLQ (AWS recommends at least 5 for Lambda consumers)"
  type        = number
  default     = 5
  validation {
    condition     = var.max_receive_count >= 1 && var.max_receive_count <= 1000
    error_message = "max_receive_count must be 1..1000."
  }
}

variable "message_retention_seconds" {
  type    = number
  default = 1209600
}

variable "tags" {
  type    = map(string)
  default = {}
}
