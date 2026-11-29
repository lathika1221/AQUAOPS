output "errors" {
  description = "Why the trust policy is not acceptable; empty when it is"
  value       = local.errors
}

output "valid" {
  value = length(local.errors) == 0
}
