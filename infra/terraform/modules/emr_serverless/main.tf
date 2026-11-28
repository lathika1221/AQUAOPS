# EMR Serverless Spark application for backfill/reconciliation. No pre-initialized
# capacity (that bills while idle); auto-stop after 5 idle minutes; hard capacity cap.
resource "aws_emrserverless_application" "spark" {
  name          = "${var.prefix}-backfill"
  release_label = var.release_label
  type          = "spark"
  architecture  = "X86_64"

  maximum_capacity {
    cpu    = "${var.max_vcpu} vCPU"
    memory = "${var.max_memory_gb} GB"
    disk   = "${var.max_disk_gb} GB"
  }

  auto_start_configuration {
    enabled = true
  }

  auto_stop_configuration {
    enabled              = true
    idle_timeout_minutes = 5
  }

  dynamic "image_configuration" {
    for_each = var.image_uri == "" ? [] : [1]
    content {
      image_uri = var.image_uri
    }
  }

  interactive_configuration {
    livy_endpoint_enabled = false
    studio_enabled        = false
  }

  monitoring_configuration {
    cloudwatch_logging_configuration {
      enabled                = true
      log_group_name         = aws_cloudwatch_log_group.emr.name
      log_stream_name_prefix = "backfill"
    }
    s3_monitoring_configuration {
      log_uri = "s3://${var.logs_bucket}/emr-serverless/"
    }
  }

  runtime_configuration {
    classification = "spark-defaults"
    properties = {
      "spark.sql.adaptive.enabled"                       = "true"
      "spark.sql.adaptive.coalescePartitions.enabled"    = "true"
      "spark.sql.adaptive.skewJoin.enabled"              = "true"
      "spark.sql.sources.partitionOverwriteMode"         = "dynamic"
      "spark.sql.parquet.filterPushdown"                 = "true"
      "spark.hadoop.hive.metastore.client.factory.class" = "com.amazonaws.glue.catalog.metastore.AWSGlueDataCatalogHiveClientFactory"
    }
  }

  tags = var.tags
}

resource "aws_cloudwatch_log_group" "emr" {
  name              = "/aquaops/${var.env}/emr"
  retention_in_days = var.log_retention_days
  tags              = var.tags
}

# Repository for the custom application image; EMR Serverless pulls it with this policy.
resource "aws_ecr_repository" "emr" {
  name                 = "${var.prefix}-emr"
  image_tag_mutability = "IMMUTABLE"
  force_delete         = var.force_delete_images
  image_scanning_configuration {
    scan_on_push = true
  }
  tags = var.tags
}

resource "aws_ecr_repository_policy" "emr_pull" {
  repository = aws_ecr_repository.emr.name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "EmrServerlessPull"
      Effect    = "Allow"
      Principal = { Service = "emr-serverless.amazonaws.com" }
      Action    = ["ecr:BatchGetImage", "ecr:DescribeImages", "ecr:GetDownloadUrlForLayer"]
      Condition = { StringEquals = { "aws:SourceArn" = aws_emrserverless_application.spark.arn } }
    }]
  })
}
