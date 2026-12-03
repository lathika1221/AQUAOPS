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
  value = try(module.kinesis[0].stream_name, null)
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
  value = try(module.glue[0].database_names, null)
}

output "glue_jobs" {
  value = try(module.glue[0].job_names, null)
}

output "emr_application_id" {
  value = try(module.emr_serverless[0].application_id, null)
}

output "emr_ecr_repository_url" {
  value = try(module.emr_serverless[0].ecr_repository_url, null)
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
  value = try(module.sqs[0].queue_name, null)
}

output "sqs_queue_url" {
  value = try(module.sqs[0].queue_url, null)
}

output "sqs_dead_letter_queue_url" {
  value = try(module.sqs[0].dead_letter_queue_url, null)
}

output "sqs_processor_function_name" {
  value = module.lambda.sqs_processor_function_name
}

output "sqs_dead_letter_queue_name" {
  value = try(module.sqs[0].dead_letter_queue_name, null)
}

output "lambda_function_names" {
  description = "Every consumer function this plan creates (Kinesis and SQS paths)"
  value = merge(module.lambda.function_names,
  module.lambda.sqs_processor_function_name == null ? {} : { "sqs-stream-processor" = module.lambda.sqs_processor_function_name })
}

output "transport_flags" {
  description = "Effective transport switches (what this plan actually creates)"
  value = {
    kinesis           = var.enable_kinesis
    kinesis_consumers = local.kinesis_consumers_enabled
    sqs               = var.enable_sqs
    sqs_consumer      = local.sqs_consumer_enabled
    sqs_polling       = local.sqs_consumer_enabled && var.sqs_event_source_enabled
    network           = local.network_enabled
    glue              = var.enable_glue
    emr               = var.enable_emr
  }
}

output "sqs_producer_policy_json" {
  description = "Least-privilege policy for whoever runs aquaops_aws.ingest.sqs_producer (sqs:SendMessage on the telemetry queue only)"
  value       = try(module.sqs[0].producer_policy_json, null)
}
