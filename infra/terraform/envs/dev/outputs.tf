# Exported to the AQUAOPS_* environment variables by scripts/p2_env_from_terraform.sh
output "env" {
  value = var.env
}

output "region" {
  value = var.region
}

output "lake_bucket" {
  value = module.lake.lake_bucket
}

output "artifacts_bucket" {
  value = module.lake.artifacts_bucket
}

output "logs_bucket" {
  value = module.lake.logs_bucket
}

output "kinesis_stream" {
  value = module.kinesis.stream_name
}

output "state_table" {
  value = module.dynamodb.state_table
}

output "ledger_table" {
  value = module.dynamodb.ledger_table
}

output "ecr_repository_url" {
  value = module.lambda.ecr_repository_url
}

output "glue_databases" {
  value = module.glue.database_names
}

output "glue_jobs" {
  value = module.glue.job_names
}

output "emr_application_id" {
  value = module.emr_serverless.application_id
}

output "emr_ecr_repository_url" {
  value = module.emr_serverless.ecr_repository_url
}

output "emr_runtime_role_arn" {
  value = module.iam.emr_runtime_role_arn
}

output "aurora_cluster_arn" {
  value = try(module.aurora[0].cluster_arn, null)
}

output "aurora_secret_arn" {
  value = try(module.aurora[0].master_secret_arn, null)
}

output "dms_task_arn" {
  value = module.dms.replication_task_arn
}

output "redshift_workgroup" {
  value = module.redshift.workgroup_name
}

output "alerts_topic_arn" {
  value = module.observability.alerts_topic_arn
}

output "alert_recipients" {
  description = "Empty means NO ONE receives budget or alarm notifications"
  value       = var.alert_emails
}

output "glue_role_arn" {
  description = "Role for Glue jobs and Data Quality evaluation runs (docs/P2_AWS_DEPLOYMENT_STAGES.md, stage 3)"
  value       = module.iam.glue_role_arn
}

output "sqs_queue_name" {
  value = module.sqs.queue_name
}

output "sqs_queue_url" {
  value = module.sqs.queue_url
}

output "sqs_dead_letter_queue_url" {
  value = module.sqs.dead_letter_queue_url
}

output "sqs_processor_function_name" {
  value = module.lambda.sqs_processor_function_name
}
