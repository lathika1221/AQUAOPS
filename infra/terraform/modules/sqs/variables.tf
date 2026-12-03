variable "prefix" {
  type = string
}

variable "visibility_timeout_seconds" {
  type    = number
  default = 720
}

variable "max_receive_count" {
  type    = number
  default = 5
}

variable "message_retention_seconds" {
  type    = number
  default = 1209600
}

variable "tags" {
  type    = map(string)
  default = {}
}
