output "replication_task_arn" {
  value = try(aws_dms_replication_task.ops[0].replication_task_arn, null)
}

output "replication_instance_id" {
  value = try(aws_dms_replication_instance.this[0].replication_instance_id, null)
}
