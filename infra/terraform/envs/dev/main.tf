# AQUAOPS P2, dev environment. Feature flags keep every hourly-billed service off by
# default (see docs/p2/COST.md): a plain apply creates only pay-per-use resources plus
# the Kinesis stream. Nothing here controls facility equipment: all outputs are advisory.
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
}

module "network" {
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
  source      = "../../modules/kinesis"
  prefix      = local.prefix
  shard_count = var.kinesis_shards
}

module "sqs" {
  source                     = "../../modules/sqs"
  prefix                     = local.prefix
  visibility_timeout_seconds = 720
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
  subnet_ids          = module.network.private_subnet_ids
  security_group_id   = module.network.data_security_group_id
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
  stream_arn           = module.kinesis.stream_arn
  state_table_arn      = module.dynamodb.state_table_arn
  ledger_table_arn     = module.dynamodb.ledger_table_arn
  sqs_queue_arn        = module.sqs.queue_arn
  aurora_enabled       = var.enable_aurora
  aurora_cluster_arn   = try(module.aurora[0].cluster_arn, null)
  aurora_secret_arn    = try(module.aurora[0].master_secret_arn, null)
}

module "lambda" {
  source              = "../../modules/lambda"
  prefix              = local.prefix
  image_uri           = var.lambda_image_uri
  role_arns           = module.iam.lambda_role_arns
  sqs_role_arn        = module.iam.lambda_role_arns["sqs-stream-processor"]
  sqs_queue_arn       = module.sqs.queue_arn
  sqs_queue_name      = module.sqs.queue_name
  stream_arn          = module.kinesis.stream_arn
  stream_name         = module.kinesis.stream_name
  lake_bucket         = module.lake.lake_bucket
  state_table         = module.dynamodb.state_table
  ledger_table        = module.dynamodb.ledger_table
  aurora_enabled      = var.enable_aurora
  aurora_cluster_arn  = try(module.aurora[0].cluster_arn, null)
  aurora_secret_arn   = try(module.aurora[0].master_secret_arn, null)
  force_delete_images = var.disposable
}

module "glue" {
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
  subnet_ids             = module.network.private_subnet_ids
  security_group_id      = module.network.data_security_group_id
  database_name          = try(module.aurora[0].database_name, "aquaops")
  source_secret_arn      = try(module.aurora[0].master_secret_arn, "")
  source_secret_role_arn = module.iam.dms_secret_role_arn == null ? "" : module.iam.dms_secret_role_arn
  lake_bucket            = module.lake.lake_bucket
  s3_role_arn            = module.iam.dms_s3_role_arn
}

module "redshift" {
  source            = "../../modules/redshift"
  prefix            = local.prefix
  enabled           = var.enable_redshift
  role_arn          = module.iam.redshift_role_arn
  subnet_ids        = module.network.private_subnet_ids
  security_group_id = module.network.data_security_group_id
}

module "observability" {
  source                = "../../modules/observability"
  prefix                = local.prefix
  env                   = var.env
  stream_name           = module.kinesis.stream_name
  on_failure_queue_name = "${local.prefix}-stream-on-failure"
  lambda_function_names = [for k in ["raw-archiver", "stream-processor", "sqs-stream-processor"] : "${local.prefix}-${k}" if var.lambda_image_uri != ""]
  dms_instance_id       = module.dms.replication_instance_id
  dms_task_id           = var.enable_dms && var.enable_aurora ? "${local.prefix}-ops-cdc" : null
  alert_emails          = var.alert_emails
  monthly_budget_usd    = var.monthly_budget_usd
}
