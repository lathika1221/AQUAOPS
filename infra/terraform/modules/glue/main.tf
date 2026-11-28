# Glue Data Catalog (databases + tables), the crawler that only *reports* schema drift,
# the PySpark jobs and the Data Quality ruleset. Table schemas come from
# infra/glue/tables/*.json, which aquaops_aws.catalog generates from the P1 contract, so a
# column change is a reviewed diff in git, not something a crawler decides.
locals {
  zones = toset(["raw", "bronze", "silver", "gold", "ops_cdc"])
  tables = {
    for f in fileset(var.table_dir, "*.json") :
    trimsuffix(f, ".json") => jsondecode(file("${var.table_dir}/${f}"))
  }
  hive_tables    = { for k, t in local.tables : k => t if t.format == "parquet" }
  iceberg_tables = { for k, t in local.tables : k => t if t.format == "iceberg" }
  lake_uri       = "s3://${var.lake_bucket}"
  art            = "s3://${var.artifacts_bucket}"
  common_args = {
    "--job-language"                     = "python"
    "--enable-metrics"                   = "true"
    "--enable-observability-metrics"     = "true"
    "--enable-continuous-cloudwatch-log" = "true"
    "--continuous-log-logGroup"          = aws_cloudwatch_log_group.glue.name # own group, not the shared /aws-glue/* defaults
    "--enable-glue-datacatalog"          = "true"
    "--TempDir"                          = "${local.lake_uri}/_glue_tmp/"
    "--extra-py-files"                   = "${local.art}/pkg/aquaops_src.zip"
    "--additional-python-modules"        = "pyarrow==17.0.0"
    "--lake-root"                        = local.lake_uri
    "--runtime"                          = "glue"
    "--datalake-formats"                 = "iceberg" # catalog settings: aquaops_aws.spark.session.iceberg_conf
  }
}

resource "aws_cloudwatch_log_group" "glue" {
  name              = "/aquaops/${var.env}/glue"
  retention_in_days = var.log_retention_days
  tags              = var.tags
}

resource "aws_glue_catalog_database" "zone" {
  for_each    = local.zones
  name        = "${var.db_prefix}_${each.key}"
  description = "AQUAOPS ${each.key} zone (synthetic facility data)"
  # no location_uri: each table carries its own location
}

resource "aws_glue_catalog_table" "hive" {
  for_each      = local.hive_tables
  database_name = aws_glue_catalog_database.zone[split(".", each.key)[0]].name
  name          = split(".", each.key)[1]
  table_type    = "EXTERNAL_TABLE"
  parameters = {
    classification   = "parquet"
    "synthetic_data" = "true"
    "schema_source"  = "aquaops_aws.catalog"
  }

  dynamic "partition_keys" {
    for_each = each.value.partition_keys
    content {
      name    = partition_keys.value.Name
      type    = partition_keys.value.Type
      comment = partition_keys.value.Comment
    }
  }

  storage_descriptor {
    location      = "${local.lake_uri}/${each.value.location}"
    input_format  = "org.apache.hadoop.hive.ql.io.parquet.MapredParquetInputFormat"
    output_format = "org.apache.hadoop.hive.ql.io.parquet.MapredParquetOutputFormat"
    ser_de_info {
      serialization_library = "org.apache.hadoop.hive.ql.io.parquet.serde.ParquetHiveSerDe"
    }
    dynamic "columns" {
      for_each = each.value.columns
      content {
        name    = columns.value.Name
        type    = columns.value.Type
        comment = columns.value.Comment
      }
    }
  }
}

# Iceberg tables: Glue creates the initial metadata; jobs evolve them with MERGE/ALTER.
resource "aws_glue_catalog_table" "iceberg" {
  for_each      = local.iceberg_tables
  database_name = aws_glue_catalog_database.zone[split(".", each.key)[0]].name
  name          = split(".", each.key)[1]
  table_type    = "EXTERNAL_TABLE"

  open_table_format_input {
    iceberg_input {
      metadata_operation = "CREATE"
      version            = "2"
    }
  }

  storage_descriptor {
    location = "${local.lake_uri}/${each.value.location}"
    dynamic "columns" {
      for_each = concat(each.value.columns, each.value.partition_keys)
      content {
        name    = columns.value.Name
        type    = columns.value.Type
        comment = columns.value.Comment
      }
    }
  }

  lifecycle {
    # Iceberg owns its metadata pointer and schema after creation; Terraform must not reset it
    ignore_changes = [parameters, storage_descriptor]
  }
}

# Crawler over DMS output: discovers new CDC tables but never changes or deletes schema
# (LOG only), so drift is visible in the crawler log and handled by a reviewed change.
resource "aws_glue_crawler" "cdc" {
  name          = "${var.prefix}-cdc-discovery"
  role          = var.role_arn
  database_name = aws_glue_catalog_database.zone["ops_cdc"].name
  s3_target {
    path = "${local.lake_uri}/cdc/aurora/"
  }
  schema_change_policy {
    update_behavior = "LOG"
    delete_behavior = "LOG"
  }
  recrawl_policy {
    recrawl_behavior = "CRAWL_NEW_FOLDERS_ONLY"
  }
  configuration = jsonencode({
    Version  = 1.0
    Grouping = { TableGroupingPolicy = "CombineCompatibleSchemas" }
  })
  tags = var.tags
}

# CDC snapshots written by the cdc-apply job (silver/ops_<table>/, one Parquet file per
# table): the crawler only adds missing tables, so Redshift Spectrum can read them.
resource "aws_glue_crawler" "ops_snapshots" {
  name          = "${var.prefix}-ops-snapshots"
  role          = var.role_arn
  database_name = aws_glue_catalog_database.zone["silver"].name
  dynamic "s3_target" {
    for_each = toset(var.cdc_tables)
    content {
      path = "${local.lake_uri}/silver/ops_${s3_target.value}/"
    }
  }
  schema_change_policy {
    update_behavior = "LOG"
    delete_behavior = "LOG"
  }
  configuration = jsonencode({
    Version  = 1.0
    Grouping = { TableLevelConfiguration = 3 }
  })
  tags = var.tags
}

resource "aws_glue_job" "telemetry_etl" {
  name              = "${var.prefix}-telemetry-etl"
  role_arn          = var.role_arn
  glue_version      = "5.0"
  worker_type       = "G.1X"
  number_of_workers = var.etl_workers
  timeout           = 30
  max_retries       = 1
  execution_class   = "STANDARD"
  command {
    name            = "glueetl"
    python_version  = "3"
    script_location = "${local.art}/jobs/glue_telemetry_etl.py"
  }
  default_arguments = merge(local.common_args, {
    "--table-format"          = "iceberg"
    "--glue-db-silver"        = aws_glue_catalog_database.zone["silver"].name
    "--job-bookmark-option"   = "job-bookmark-disable" # incrementality is by explicit ingest-date partitions
    "--enable-auto-scaling"   = "false"
    "--enable-spark-ui"       = "true"
    "--spark-event-logs-path" = "s3://${var.logs_bucket}/glue-spark-ui/"
  })
  execution_property {
    max_concurrent_runs = 1 # one writer per partition set
  }
  tags = var.tags
}

resource "aws_glue_job" "cdc_apply" {
  name              = "${var.prefix}-cdc-apply"
  role_arn          = var.role_arn
  glue_version      = "5.0"
  worker_type       = "G.1X"
  number_of_workers = 2
  timeout           = 20
  max_retries       = 1
  command {
    name            = "glueetl"
    python_version  = "3"
    script_location = "${local.art}/jobs/glue_cdc_apply.py"
  }
  default_arguments = merge(local.common_args, {
    "--mode"                = "incremental"
    "--job-bookmark-option" = "job-bookmark-disable"
  })
  execution_property {
    max_concurrent_runs = 1
  }
  tags = var.tags
}

resource "aws_glue_data_quality_ruleset" "silver_telemetry" {
  name        = "${var.prefix}-silver-telemetry"
  description = "Hard rules of aquaops_aws.spark.quality (generated DQDL)"
  ruleset     = file(var.dqdl_file)
  target_table {
    database_name = aws_glue_catalog_database.zone["silver"].name
    table_name    = "telemetry"
  }
  depends_on = [aws_glue_catalog_table.iceberg]
  tags       = var.tags
}
