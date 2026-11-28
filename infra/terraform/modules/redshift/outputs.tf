output "workgroup_name" {
  value = try(aws_redshiftserverless_workgroup.this[0].workgroup_name, null)
}

output "namespace_name" {
  value = try(aws_redshiftserverless_namespace.this[0].namespace_name, null)
}

output "endpoint" {
  value = try(aws_redshiftserverless_workgroup.this[0].endpoint[0].address, null)
}
