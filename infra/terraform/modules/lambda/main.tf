# Container-image Lambdas (the stream processor needs numpy/pandas and the committed
# P1 models, which exceed the zip limit). Build and push with scripts/p2_build_lambda_image.sh,
# then set image_uri; until then only the ECR repository and the failure queue exist.
resource "aws_ecr_repository" "lambda" {
  name                 = "${var.prefix}-lambda"
  image_tag_mutability = "IMMUTABLE"
  force_delete         = var.force_delete_images
  image_scanning_configuration {
    scan_on_push = true
  }
  tags = var.tags
}

resource "aws_ecr_lifecycle_policy" "lambda" {
  repository = aws_ecr_repository.lambda.name
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "keep the last 5 images"
      selection    = { tagStatus = "any", countType = "imageCountMoreThan", countNumber = 5 }
      action       = { type = "expire" }
    }]
  })
}

# Batches that still fail after retries and bisection: metadata (shard, sequence range)
# goes here; the records stay in Kinesis for the retention period and can be replayed.
resource "aws_sqs_queue" "on_failure" {
  name                      = "${var.prefix}-stream-on-failure"
  message_retention_seconds = 1209600
  sqs_managed_sse_enabled   = true
  tags                      = var.tags
}

locals {
  deploy = var.image_uri != ""
  functions = {
    raw-archiver = {
      command = ["aquaops_aws.lambdas.raw_archiver.handler"]
      memory  = 512
      timeout = 60
      batch   = 1000
      window  = 5
      env     = { AQUAOPS_LAKE_ROOT = "s3://${var.lake_bucket}" }
    }
    stream-processor = {
      command = ["aquaops_aws.lambdas.stream_processor.handler"]
      memory  = 1024
      timeout = 120
      batch   = 500
      window  = 5
      env = merge({
        AQUAOPS_LAKE_ROOT      = "s3://${var.lake_bucket}"
        AQUAOPS_STATE_TABLE    = var.state_table
        AQUAOPS_LEDGER_TABLE   = var.ledger_table
        AQUAOPS_KINESIS_STREAM = var.stream_name
        AQUAOPS_PIPELINE       = "aws-stream-processor-v1"
        }, var.aurora_enabled ? {
        AQUAOPS_AURORA_CLUSTER_ARN = var.aurora_cluster_arn
        AQUAOPS_AURORA_SECRET_ARN  = var.aurora_secret_arn
        AQUAOPS_AURORA_DATABASE    = var.aurora_database
      } : {})
    }
  }
}

resource "aws_cloudwatch_log_group" "fn" {
  for_each          = local.functions
  name              = "/aws/lambda/${var.prefix}-${each.key}"
  retention_in_days = var.log_retention_days
  tags              = var.tags
}

resource "aws_lambda_function" "fn" {
  for_each      = { for k, v in local.functions : k => v if local.deploy }
  function_name = "${var.prefix}-${each.key}"
  role          = var.role_arns[each.key]
  package_type  = "Image"
  image_uri     = var.image_uri
  architectures = ["x86_64"]
  memory_size   = each.value.memory
  timeout       = each.value.timeout
  image_config {
    command = each.value.command
  }
  environment {
    variables = each.value.env
  }
  logging_config {
    log_format = "Text"
    log_group  = aws_cloudwatch_log_group.fn[each.key].name
  }
  # one concurrent invocation per shard is what Kinesis gives anyway; the cap protects
  # Aurora's Data API and the account concurrency pool if parallelization_factor is raised
  reserved_concurrent_executions = var.reserved_concurrency
  tags                           = var.tags
}

resource "aws_lambda_event_source_mapping" "kinesis" {
  for_each                           = aws_lambda_function.fn
  function_name                      = each.value.arn
  event_source_arn                   = var.stream_arn
  starting_position                  = "TRIM_HORIZON"
  batch_size                         = local.functions[each.key].batch
  maximum_batching_window_in_seconds = local.functions[each.key].window
  parallelization_factor             = 1 # >1 would break per-key ordering assumptions
  bisect_batch_on_function_error     = true
  maximum_retry_attempts             = var.max_retry_attempts
  maximum_record_age_in_seconds      = var.max_record_age_seconds
  enabled                            = var.consumers_enabled
  destination_config {
    on_failure {
      destination_arn = aws_sqs_queue.on_failure.arn
    }
  }
}


resource "aws_cloudwatch_log_group" "sqs_processor" {
  count             = local.deploy ? 1 : 0
  name              = "/aws/lambda/${var.prefix}-sqs-stream-processor"
  retention_in_days = var.log_retention_days
  tags              = var.tags
}

resource "aws_lambda_function" "sqs_processor" {
  count         = local.deploy ? 1 : 0
  function_name = "${var.prefix}-sqs-stream-processor"
  role          = var.sqs_role_arn
  package_type  = "Image"
  image_uri     = var.image_uri
  architectures = ["x86_64"]
  memory_size   = 1024
  timeout       = 120

  image_config {
    command = ["aquaops_aws.lambdas.sqs_processor.handler"]
  }

  environment {
    variables = merge({
      AQUAOPS_LAKE_ROOT      = "s3://${var.lake_bucket}"
      AQUAOPS_STATE_TABLE    = var.state_table
      AQUAOPS_LEDGER_TABLE   = var.ledger_table
      AQUAOPS_PIPELINE       = "aws-sqs-stream-processor-v1"
      AQUAOPS_SQS_QUEUE_NAME = var.sqs_queue_name
      }, var.aurora_enabled ? {
      AQUAOPS_AURORA_CLUSTER_ARN = var.aurora_cluster_arn
      AQUAOPS_AURORA_SECRET_ARN  = var.aurora_secret_arn
      AQUAOPS_AURORA_DATABASE    = var.aurora_database
    } : {})
  }

  logging_config {
    log_format = "Text"
    log_group  = aws_cloudwatch_log_group.sqs_processor[0].name
  }

  reserved_concurrent_executions = 2
  tags                           = var.tags
}

resource "aws_lambda_event_source_mapping" "sqs" {
  count                   = local.deploy ? 1 : 0
  event_source_arn        = var.sqs_queue_arn
  function_name           = aws_lambda_function.sqs_processor[0].arn
  batch_size              = 10
  function_response_types = ["ReportBatchItemFailures"]
  enabled                 = var.consumers_enabled

  scaling_config {
    maximum_concurrency = 2
  }
}
