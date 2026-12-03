variable "region" {
  description = "Region the provider talks to. The IAM roles in this stack are global."
  type        = string
  default     = "ap-southeast-2"
}

variable "allowed_account_ids" {
  description = "The single AWS account approved for this stack. Required, so a wrong profile fails at plan."
  type        = list(string)
  validation {
    condition     = length(var.allowed_account_ids) == 1 && can(regex("^[0-9]{12}$", var.allowed_account_ids[0]))
    error_message = "Set exactly one 12-digit approved account id."
  }
}

variable "adopt_existing_roles" {
  description = <<-EOT
    Account-level DMS roles that already exist in the account (check first with
    `aws iam get-role --role-name <name>`). Listed roles are imported into this stack's
    state instead of created, together with their managed-policy attachment; the plan then
    shows any change Terraform would make to them (trust policy, tags) for review before an
    apply. A role that exists but is not listed here makes an apply fail with
    EntityAlreadyExists, so it is never silently replaced.
  EOT
  type        = set(string)
  default     = []
  validation {
    condition     = alltrue([for r in var.adopt_existing_roles : contains(["dms-vpc-role", "dms-cloudwatch-logs-role"], r)])
    error_message = "Only dms-vpc-role and dms-cloudwatch-logs-role can be adopted."
  }
}
