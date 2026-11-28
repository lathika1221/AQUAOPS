# AWS DMS full load + CDC from Aurora (ops schema) to S3 Parquet under cdc/aurora/.
# The replication instance bills every hour it exists, whether or not the task runs,
# so it is gated by var.enabled and removed by the teardown plan. The task is created
# stopped (start_replication_task = false); an operator starts it for a measured window.
# CDC lag is measured (CDCLatencySource/Target and the ops.cdc_heartbeat table); DMS is
# not zero-latency.
resource "aws_iam_role" "dms_vpc" {
  count = var.enabled && var.create_dms_vpc_role ? 1 : 0
  name  = "dms-vpc-role" # fixed name required by DMS (account-wide)
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "dms.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
  tags = var.tags
}

resource "aws_iam_role_policy_attachment" "dms_vpc" {
  count      = var.enabled && var.create_dms_vpc_role ? 1 : 0
  role       = aws_iam_role.dms_vpc[0].name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonDMSVPCManagementRole"
}

resource "aws_dms_replication_subnet_group" "this" {
  count                                = var.enabled ? 1 : 0
  replication_subnet_group_id          = "${var.prefix}-dms"
  replication_subnet_group_description = "AQUAOPS DMS"
  subnet_ids                           = var.subnet_ids
  tags                                 = var.tags
  depends_on                           = [aws_iam_role_policy_attachment.dms_vpc]
}

resource "aws_dms_replication_instance" "this" {
  count                       = var.enabled ? 1 : 0
  replication_instance_id     = "${var.prefix}-dms"
  replication_instance_class  = var.instance_class
  allocated_storage           = 20
  engine_version              = var.engine_version
  multi_az                    = false
  publicly_accessible         = false
  replication_subnet_group_id = aws_dms_replication_subnet_group.this[0].id
  vpc_security_group_ids      = [var.security_group_id]
  auto_minor_version_upgrade  = true
  apply_immediately           = true
  tags                        = var.tags
}

resource "aws_dms_endpoint" "source" {
  count                           = var.enabled ? 1 : 0
  endpoint_id                     = "${var.prefix}-aurora-source"
  endpoint_type                   = "source"
  engine_name                     = "aurora-postgresql"
  database_name                   = var.database_name
  secrets_manager_arn             = var.source_secret_arn
  secrets_manager_access_role_arn = var.source_secret_role_arn
  ssl_mode                        = "require"
  postgres_settings {
    plugin_name                  = "test-decoding" # same plugin as the local emulator; pglogical would need shared_preload_libraries
    slot_name                    = "aquaops_dms"
    heartbeat_enable             = true
    heartbeat_frequency          = 1
    capture_ddls                 = false
    fail_tasks_on_lob_truncation = true
  }
  tags = var.tags
}

resource "aws_dms_s3_endpoint" "target" {
  count                            = var.enabled ? 1 : 0
  endpoint_id                      = "${var.prefix}-lake-cdc"
  endpoint_type                    = "target"
  bucket_name                      = var.lake_bucket
  bucket_folder                    = "cdc/aurora"
  service_access_role_arn          = var.s3_role_arn
  data_format                      = "parquet"
  parquet_version                  = "parquet-2-0"
  compression_type                 = "GZIP"
  encryption_mode                  = "SSE_S3"
  include_op_for_full_load         = true
  timestamp_column_name            = "dms_commit_ts"
  parquet_timestamp_in_millisecond = false
  cdc_inserts_and_updates          = false # deletes must arrive as Op=D tombstones
  cdc_max_batch_interval           = var.cdc_max_batch_interval_s
  cdc_min_file_size                = 32000 # KB: fewer, larger files (no small-file flood)
  preserve_transactions            = false
  add_column_name                  = true
  date_partition_enabled           = true # CDC files under <table>/<YYYYMMDD>/ (the reader lists recursively)
  date_partition_sequence          = "YYYYMMDD"
  tags                             = var.tags
}

resource "aws_dms_replication_task" "ops" {
  count                     = var.enabled ? 1 : 0
  replication_task_id       = "${var.prefix}-ops-cdc"
  migration_type            = "full-load-and-cdc"
  replication_instance_arn  = aws_dms_replication_instance.this[0].replication_instance_arn
  source_endpoint_arn       = aws_dms_endpoint.source[0].endpoint_arn
  target_endpoint_arn       = aws_dms_s3_endpoint.target[0].endpoint_arn
  start_replication_task    = false
  table_mappings            = templatefile("${path.module}/templates/table_mappings.json.tftpl", { schema = var.schema, tables = var.tables })
  replication_task_settings = templatefile("${path.module}/templates/task_settings.json.tftpl", { log_group = "dms-tasks-${var.prefix}" })
  tags                      = var.tags
  lifecycle {
    ignore_changes = [replication_task_settings] # DMS adds defaults on read
  }
}
