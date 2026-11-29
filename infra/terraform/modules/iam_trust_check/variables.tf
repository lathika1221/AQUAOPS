variable "role_name" {
  description = "Role name, used in error messages"
  type        = string
}

variable "policy_json" {
  description = "The role's trust (assume-role) policy document, as JSON text"
  type        = string
}

variable "service" {
  description = "The only service principal allowed to assume the role"
  type        = string
  default     = "dms.amazonaws.com"
}

variable "account_id" {
  description = "The account the service may act for (aws:SourceAccount), normally the caller's account"
  type        = string
  validation {
    condition     = can(regex("^[0-9]{12}$", var.account_id))
    error_message = "account_id must be a 12-digit AWS account id."
  }
}
