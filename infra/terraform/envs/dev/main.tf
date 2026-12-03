# AQUAOPS P2, dev environment. Feature flags keep every hourly-billed service off by
# default (see docs/p2/COST.md): a plain apply creates only pay-per-use resources plus
# the Kinesis stream. Each transport is independently optional: the SQS-first MVP
# (stages/mvp-sqs-only.tfvars.example) creates no Kinesis, VPC, Glue or EMR resource.
# Nothing here controls facility equipment: all outputs are advisory.
locals {
  prefix = "aquaops-${var.env}"
  tags = merge({
    project     = "aquaops"
    environment = var.env
    phase       = "p2"
    data        = "synthetic"
    managed_by  = "terraform"
  }, var.extra_tags)
  repo_root = abspath("${path.root}/../../../..")

  # Effective switches. Aurora, DMS and Redshift are the only users of the VPC.
  network_enabled           = var.enable_network || var.enable_aurora || var.enable_dms || var.enable_redshift
  kinesis_consumers_enabled = var.enable_kinesis && var.enable_kinesis_consumers
  sqs_consumer_enabled      = var.enable_sqs && var.enable_sqs_consumer
  kinesis_image_uri         = var.kinesis_lambda_image_uri != "" ? var.kinesis_lambda_image_uri : var.lambda_image_uri
  sqs_image_uri             = var.sqs_lambda_image_uri != "" ? var.sqs_lambda_image_uri : var.lambda_image_uri
  kinesis_functions         = local.kinesis_consumers_enabled && local.kinesis_image_uri != "" ? ["raw-archiver", "stream-processor"] : []
  sqs_visibility_timeout    = 720 # 6x the SQS consumer timeout (120 s)
  sqs_functions             = local.sqs_consumer_enabled && local.sqs_image_uri != "" ? ["sqs-stream-processor"] : []
}

# Modules that became optional keep their state addresses (nothing has been applied yet,
# but an existing local state from an earlier plan/apply would otherwise be destroyed).
moved {
  from = module.network
  to   = module.network[0]
}

moved {
  from = module.kinesis
  to   = module.kinesis[0]
}

moved {
  from = module.sqs
  to   = module.sqs[0]
}

moved {
  from = module.glue
  to   = module.glue[0]
}

moved {
  from = module.emr_serverless
  to   = module.emr_serverless[0]
}

module "network" {
  count                          = local.network_enabled ? 1 : 0
  source                         = "../../modules/network"
  prefix                         = local.prefix
  region                         = var.region
  az_count                       = var.az_count
  enable_secretsmanager_endpoint = var.enable_dms
}

module "lake" {
  source        = "../../modules/lake"
  prefix        = local.prefix
  force_destroy = var.disposable
}

module "kinesis" {
  count       = var.enable_kinesis ? 1 : 0
  source      = "../../modules/kinesis"
  prefix      = local.prefix
  shard_count = var.kinesis_shards
}

module "sqs" {
  count                      = var.enable_sqs ? 1 : 0
  source                     = "../../modules/sqs"
  prefix                     = local.prefix
  visibility_timeout_seconds = local.sqs_visibility_timeout
  max_receive_count          = 5
  tags                       = local.tags
}

module "dynamodb" {
  source = "../../modules/dynamodb"
  prefix = local.prefix
}

module "aurora" {
  count               = var.enable_aurora ? 1 : 0
  source              = "../../modules/aurora"
  prefix              = local.prefix
  subnet_ids          = module.network[0].private_subnet_ids
  security_group_id   = module.network[0].data_security_group_id
  max_acu             = var.aurora_max_acu
  skip_final_snapshot = var.disposable
}

module "iam" {
  source               = "../../modules/iam"
  prefix               = local.prefix
  env                  = var.env
  region               = var.region
  glue_db_prefix       = replace(local.prefix, "-", "_")
  lake_bucket_arn      = module.lake.lake_bucket_arn
  artifacts_bucket_arn = module.lake.artifacts_bucket_arn
  logs_bucket_arn      = module.lake.logs_bucket_arn
  state_table_arn      = module.dynamodb.state_table_arn
  ledger_table_arn     = module.dynamodb.ledger_table_arn
  aurora_enabled       = var.enable_aurora

  kinesis_consumers_enabled = local.kinesis_consumers_enabled
  stream_arn                = try(module.kinesis[0].stream_arn, null)
  sqs_consumer_enabled      = local.sqs_consumer_enabled
  sqs_queue_arn             = try(module.sqs[0].queue_arn, null)
  glue_enabled              = var.enable_glue
  emr_enabled               = var.enable_emr
  dms_enabled               = var.enable_dms && var.enable_aurora
  redshift_enabled          = var.enable_redshift

  lambda_trust_require_source_account = var.lambda_trust_require_source_account
  aurora_cluster_arn                  = try(module.aurora[0].cluster_arn, null)
  aurora_secret_arn                   = try(module.aurora[0].master_secret_arn, null)
}

module "lambda" {
  source = "../../modules/lambda"
  prefix = local.prefix

  kinesis_consumers_enabled = local.kinesis_consumers_enabled
  kinesis_image_uri         = local.kinesis_image_uri
  role_arns                 = module.iam.lambda_role_arns
  stream_arn                = try(module.kinesis[0].stream_arn, null)
  stream_name               = try(module.kinesis[0].stream_name, null)

  sqs_consumer_enabled           = local.sqs_consumer_enabled
  sqs_image_uri                  = local.sqs_image_uri
  sqs_role_arn                   = try(module.iam.lambda_role_arns["sqs-stream-processor"], null)
  sqs_queue_arn                  = try(module.sqs[0].queue_arn, null)
  sqs_queue_name                 = try(module.sqs[0].queue_name, null)
  sqs_event_source_enabled       = var.sqs_event_source_enabled
  sqs_visibility_timeout_seconds = local.sqs_visibility_timeout

  lake_bucket         = module.lake.lake_bucket
  state_table         = module.dynamodb.state_table
  ledger_table        = module.dynamodb.ledger_table
  aurora_enabled      = var.enable_aurora
  aurora_cluster_arn  = try(module.aurora[0].cluster_arn, null)
  aurora_secret_arn   = try(module.aurora[0].master_secret_arn, null)
  force_delete_images = var.disposable
}

module "glue" {
  count            = var.enable_glue ? 1 : 0
  source           = "../../modules/glue"
  env              = var.env
  prefix           = local.prefix
  db_prefix        = replace(local.prefix, "-", "_")
  lake_bucket      = module.lake.lake_bucket
  artifacts_bucket = module.lake.artifacts_bucket
  logs_bucket      = module.lake.logs_bucket
  role_arn         = module.iam.glue_role_arn
  table_dir        = "${local.repo_root}/infra/glue/tables"
  dqdl_file        = "${local.repo_root}/infra/glue/dq/silver_telemetry.dqdl"
}

module "emr_serverless" {
  count       = var.enable_emr ? 1 : 0
  source      = "../../modules/emr_serverless"
  prefix      = local.prefix
  env         = var.env
  logs_bucket = module.lake.logs_bucket
  image_uri   = var.emr_image_uri

  force_delete_images = var.disposable
}

module "dms" {
  source                 = "../../modules/dms"
  prefix                 = local.prefix
  enabled                = var.enable_dms && var.enable_aurora
  subnet_ids             = try(module.network[0].private_subnet_ids, [])
  security_group_id      = try(module.network[0].data_security_group_id, "")
  database_name          = try(module.aurora[0].database_name, "aquaops")
  source_secret_arn      = try(module.aurora[0].master_secret_arn, "")
  source_secret_role_arn = module.iam.dms_secret_role_arn == null ? "" : module.iam.dms_secret_role_arn
  lake_bucket            = module.lake.lake_bucket
  s3_role_arn            = module.iam.dms_s3_role_arn == null ? "" : module.iam.dms_s3_role_arn
}

module "redshift" {
  source            = "../../modules/redshift"
  prefix            = local.prefix
  enabled           = var.enable_redshift
  role_arn          = module.iam.redshift_role_arn == null ? "" : module.iam.redshift_role_arn
  subnet_ids        = try(module.network[0].private_subnet_ids, [])
  security_group_id = try(module.network[0].data_security_group_id, "")
}

module "observability" {
  source                = "../../modules/observability"
  prefix                = local.prefix
  env                   = var.env
  stream_name           = try(module.kinesis[0].stream_name, null)
  on_failure_queue_name = local.kinesis_consumers_enabled ? "${local.prefix}-stream-on-failure" : null
  sqs_queue_name        = try(module.sqs[0].queue_name, null)
  sqs_dlq_name          = try(module.sqs[0].dead_letter_queue_name, null)
  lambda_function_names = [for k in concat(local.kinesis_functions, local.sqs_functions) : "${local.prefix}-${k}"]
  dms_instance_id       = module.dms.replication_instance_id
  dms_task_id           = var.enable_dms && var.enable_aurora ? "${local.prefix}-ops-cdc" : null
  alert_emails          = var.alert_emails
  monthly_budget_usd    = var.monthly_budget_usd
}
