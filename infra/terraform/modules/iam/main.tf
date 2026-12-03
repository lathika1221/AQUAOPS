# Least-privilege roles, one per workload. Every policy is scoped to this environment's
# resources by ARN or prefix. No IAM users and no access keys are created.
data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}

locals {
  account = data.aws_caller_identity.current.account_id
  part    = data.aws_partition.current.partition
  lake    = var.lake_bucket_arn
  glue_catalog_arns = [
    "arn:${local.part}:glue:${var.region}:${local.account}:catalog",
    "arn:${local.part}:glue:${var.region}:${local.account}:database/${var.glue_db_prefix}_*",
    "arn:${local.part}:glue:${var.region}:${local.account}:table/${var.glue_db_prefix}_*/*",
  ]
  log_group_arn = "arn:${local.part}:logs:${var.region}:${local.account}:log-group:/aquaops/${var.env}/*"
}

data "aws_iam_policy_document" "assume" {
  for_each = {
    lambda   = "lambda.amazonaws.com"
    glue     = "glue.amazonaws.com"
    emr      = "emr-serverless.amazonaws.com"
    dms      = "dms.amazonaws.com"
    redshift = "redshift.amazonaws.com"
  }
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = [each.value]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account]
    }
  }
}

# ---------- Lambda: raw archiver and stream processor ----------
resource "aws_iam_role" "lambda" {
  for_each           = toset(["raw-archiver", "stream-processor", "sqs-stream-processor"])
  name               = "${var.prefix}-${each.key}"
  assume_role_policy = data.aws_iam_policy_document.assume["lambda"].json
  tags               = var.tags
}

data "aws_iam_policy_document" "lambda_common" {
  statement {
    sid       = "ReadStream"
    actions   = ["kinesis:DescribeStream", "kinesis:DescribeStreamSummary", "kinesis:GetRecords", "kinesis:GetShardIterator", "kinesis:ListShards", "kinesis:SubscribeToShard"]
    resources = [var.stream_arn]
  }
  statement {
    sid       = "ListStreams"
    actions   = ["kinesis:ListStreams"]
    resources = ["*"]
  }
  statement {
    sid       = "Logs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${local.log_group_arn}:*", "arn:${local.part}:logs:${var.region}:${local.account}:log-group:/aws/lambda/${var.prefix}-*:*"]
  }
  statement {
    sid       = "OnFailureDestination"
    actions   = ["sqs:SendMessage"]
    resources = ["arn:${local.part}:sqs:${var.region}:${local.account}:${var.prefix}-stream-on-failure"]
  }
}

data "aws_iam_policy_document" "raw_archiver" {
  source_policy_documents = [data.aws_iam_policy_document.lambda_common.json]
  statement {
    sid       = "WriteRaw"
    actions   = ["s3:PutObject"]
    resources = ["${local.lake}/raw/telemetry/*"]
  }
}

data "aws_iam_policy_document" "stream_processor" {
  source_policy_documents = [data.aws_iam_policy_document.lambda_common.json]
  statement {
    sid       = "WriteProcessed"
    actions   = ["s3:PutObject"]
    resources = ["${local.lake}/processed/stream/*"]
  }
  statement {
    sid = "StateTables"
    actions = ["dynamodb:GetItem", "dynamodb:BatchGetItem", "dynamodb:Query", "dynamodb:PutItem", "dynamodb:UpdateItem",
    "dynamodb:BatchWriteItem", "dynamodb:ConditionCheckItem", "dynamodb:TransactWriteItems"]
    resources = [var.state_table_arn, "${var.state_table_arn}/index/*", var.ledger_table_arn]
  }
  dynamic "statement" {
    for_each = var.aurora_enabled ? [1] : []
    content {
      sid       = "IncidentsViaDataApi"
      actions   = ["rds-data:ExecuteStatement", "rds-data:BatchExecuteStatement"]
      resources = [var.aurora_cluster_arn]
    }
  }
  dynamic "statement" {
    for_each = var.aurora_enabled ? [1] : []
    content {
      sid       = "IncidentWriterSecret"
      actions   = ["secretsmanager:GetSecretValue"]
      resources = [var.aurora_secret_arn]
    }
  }
}

resource "aws_iam_role_policy" "raw_archiver" {
  role   = aws_iam_role.lambda["raw-archiver"].id
  policy = data.aws_iam_policy_document.raw_archiver.json
}

resource "aws_iam_role_policy" "stream_processor" {
  role   = aws_iam_role.lambda["stream-processor"].id
  policy = data.aws_iam_policy_document.stream_processor.json
}

data "aws_iam_policy_document" "sqs_stream_processor" {
  statement {
    sid       = "ConsumeTelemetryQueue"
    actions   = ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes"]
    resources = [var.sqs_queue_arn]
  }

  statement {
    sid     = "WriteTelemetryLake"
    actions = ["s3:PutObject"]
    resources = [
      "${local.lake}/raw/telemetry/*",
      "${local.lake}/processed/stream/*"
    ]
  }

  statement {
    sid = "StateAndEventLedger"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:BatchGetItem",
      "dynamodb:Query",
      "dynamodb:PutItem",
      "dynamodb:UpdateItem",
      "dynamodb:ConditionCheckItem",
      "dynamodb:TransactWriteItems"
    ]
    resources = [
      var.state_table_arn,
      "${var.state_table_arn}/index/*",
      var.ledger_table_arn
    ]
  }

  statement {
    sid     = "SQSProcessorLogs"
    actions = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = [
      "arn:${local.part}:logs:${var.region}:${local.account}:log-group:/aws/lambda/${var.prefix}-sqs-stream-processor:*"
    ]
  }

  dynamic "statement" {
    for_each = var.aurora_enabled ? [1] : []
    content {
      sid = "IncidentsViaDataApi"
      actions = [
        "rds-data:ExecuteStatement",
        "rds-data:BeginTransaction",
        "rds-data:BatchExecuteStatement",
        "rds-data:CommitTransaction",
        "rds-data:RollbackTransaction"
      ]
      resources = [var.aurora_cluster_arn]
    }
  }

  dynamic "statement" {
    for_each = var.aurora_enabled ? [1] : []
    content {
      sid       = "IncidentWriterSecret"
      actions   = ["secretsmanager:GetSecretValue"]
      resources = [var.aurora_secret_arn]
    }
  }
}

resource "aws_iam_role_policy" "sqs_stream_processor" {
  role   = aws_iam_role.lambda["sqs-stream-processor"].id
  policy = data.aws_iam_policy_document.sqs_stream_processor.json
}
# ---------- Glue jobs and crawler ----------
resource "aws_iam_role" "glue" {
  name               = "${var.prefix}-glue"
  assume_role_policy = data.aws_iam_policy_document.assume["glue"].json
  tags               = var.tags
}

data "aws_iam_policy_document" "glue" {
  statement {
    sid       = "ReadInputs"
    actions   = ["s3:GetObject"]
    resources = ["${local.lake}/raw/*", "${local.lake}/processed/*", "${local.lake}/landing/*", "${local.lake}/cdc/*", "${var.artifacts_bucket_arn}/*"]
  }
  statement {
    sid       = "ReadWriteCurated"
    actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
    resources = ["${local.lake}/bronze/*", "${local.lake}/quarantine/*", "${local.lake}/silver/*", "${local.lake}/gold/*", "${local.lake}/reports/*", "${local.lake}/_glue_tmp/*"]
  }
  statement {
    sid       = "List"
    actions   = ["s3:ListBucket", "s3:GetBucketLocation"]
    resources = [local.lake, var.artifacts_bucket_arn]
  }
  statement {
    sid = "Catalog"
    actions = ["glue:GetDatabase", "glue:GetDatabases", "glue:GetTable", "glue:GetTables", "glue:UpdateTable", "glue:CreateTable",
      "glue:GetPartition", "glue:GetPartitions", "glue:BatchGetPartition", "glue:CreatePartition", "glue:BatchCreatePartition",
    "glue:UpdatePartition", "glue:BatchUpdatePartition", "glue:DeletePartition", "glue:BatchDeletePartition"]
    resources = local.glue_catalog_arns
  }
  statement {
    sid       = "DataQualityResults"
    actions   = ["glue:PublishDataQuality", "glue:GetDataQualityRuleset", "glue:StartDataQualityRulesetEvaluationRun", "glue:GetDataQualityResult"]
    resources = ["*"]
  }
  statement {
    sid     = "Logs"
    actions = ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents", "logs:AssociateKmsKey"]
    # continuous logs go to /aquaops/<env>/glue; Glue still writes its driver output and error
    # streams to the shared /aws-glue/jobs/* groups, which this role may append to but never delete
    resources = ["${local.log_group_arn}:*", "arn:${local.part}:logs:${var.region}:${local.account}:log-group:/aws-glue/*"]
  }
  statement {
    sid       = "JobMetrics"
    actions   = ["cloudwatch:PutMetricData"]
    resources = ["*"]
    condition {
      test     = "StringEquals"
      variable = "cloudwatch:namespace"
      values   = ["Glue", "AQUAOPS/${var.env}"]
    }
  }
}

resource "aws_iam_role_policy" "glue" {
  role   = aws_iam_role.glue.id
  policy = data.aws_iam_policy_document.glue.json
}

# ---------- EMR Serverless job runtime role ----------
resource "aws_iam_role" "emr" {
  name               = "${var.prefix}-emr-runtime"
  assume_role_policy = data.aws_iam_policy_document.assume["emr"].json
  tags               = var.tags
}

data "aws_iam_policy_document" "emr" {
  statement {
    sid       = "ReadInputs"
    actions   = ["s3:GetObject"]
    resources = ["${local.lake}/landing/*", "${local.lake}/processed/*", "${local.lake}/bronze/*", "${local.lake}/gold/*", "${var.artifacts_bucket_arn}/*"]
  }
  statement {
    sid       = "WriteBackfillAndReports"
    actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
    resources = ["${local.lake}/silver/*", "${local.lake}/reports/*"]
  }
  statement {
    sid       = "WriteLogs"
    actions   = ["s3:PutObject"]
    resources = ["${var.logs_bucket_arn}/emr-serverless/*"]
  }
  statement {
    sid       = "List"
    actions   = ["s3:ListBucket", "s3:GetBucketLocation"]
    resources = [local.lake, var.artifacts_bucket_arn, var.logs_bucket_arn]
  }
  statement {
    sid = "Catalog"
    actions = ["glue:GetDatabase", "glue:GetDatabases", "glue:GetTable", "glue:GetTables", "glue:UpdateTable", "glue:CreateTable",
    "glue:GetPartition", "glue:GetPartitions", "glue:BatchGetPartition", "glue:BatchCreatePartition"]
    resources = local.glue_catalog_arns
  }
  statement {
    sid       = "Logs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogGroups", "logs:DescribeLogStreams"]
    resources = ["${local.log_group_arn}:*"]
  }
}

resource "aws_iam_role_policy" "emr" {
  role   = aws_iam_role.emr.id
  policy = data.aws_iam_policy_document.emr.json
}

# ---------- DMS: S3 target role (account-level DMS roles are in infra/terraform/account) ----------
resource "aws_iam_role" "dms_s3" {
  name               = "${var.prefix}-dms-s3-target"
  assume_role_policy = data.aws_iam_policy_document.assume["dms"].json
  tags               = var.tags
}

data "aws_iam_policy_document" "dms_s3" {
  statement {
    actions   = ["s3:PutObject", "s3:DeleteObject", "s3:PutObjectTagging"]
    resources = ["${local.lake}/cdc/aurora/*"]
  }
  statement {
    actions   = ["s3:ListBucket"]
    resources = [local.lake]
    condition {
      test     = "StringLike"
      variable = "s3:prefix"
      values   = ["cdc/aurora/*"]
    }
  }
}

resource "aws_iam_role_policy" "dms_s3" {
  role   = aws_iam_role.dms_s3.id
  policy = data.aws_iam_policy_document.dms_s3.json
}

resource "aws_iam_role" "dms_secret" {
  count              = var.aurora_enabled ? 1 : 0
  name               = "${var.prefix}-dms-source-secret"
  assume_role_policy = data.aws_iam_policy_document.assume_dms_regional.json
  tags               = var.tags
}

# DMS reads Secrets Manager through a regional service principal. Confused-deputy guard:
# only DMS acting for this account, and only for DMS endpoints in this account and region
# (endpoint ARNs end in a random id, so the source ARN is matched by pattern).
data "aws_iam_policy_document" "assume_dms_regional" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["dms.${var.region}.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account]
    }
    dynamic "condition" {
      for_each = var.dms_restrict_source_arn ? [1] : []
      content {
        test     = "ArnLike"
        variable = "aws:SourceArn"
        values   = ["arn:${local.part}:dms:${var.region}:${local.account}:endpoint:*"]
      }
    }
  }
}

resource "aws_iam_role_policy" "dms_secret" {
  count = var.aurora_enabled ? 1 : 0
  role  = aws_iam_role.dms_secret[0].id
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = ["secretsmanager:GetSecretValue"], Resource = var.aurora_secret_arn }]
  })
}

# ---------- Redshift Serverless: COPY / Spectrum over the lake ----------
resource "aws_iam_role" "redshift" {
  name               = "${var.prefix}-redshift"
  assume_role_policy = data.aws_iam_policy_document.assume["redshift"].json
  tags               = var.tags
}

data "aws_iam_policy_document" "redshift" {
  statement {
    actions   = ["s3:GetObject", "s3:ListBucket", "s3:GetBucketLocation"]
    resources = [local.lake, "${local.lake}/silver/*", "${local.lake}/gold/*", "${local.lake}/cdc/*"]
  }
  statement {
    actions   = ["glue:GetDatabase", "glue:GetDatabases", "glue:GetTable", "glue:GetTables", "glue:GetPartition", "glue:GetPartitions", "glue:BatchGetPartition"]
    resources = local.glue_catalog_arns
  }
}

resource "aws_iam_role_policy" "redshift" {
  role   = aws_iam_role.redshift.id
  policy = data.aws_iam_policy_document.redshift.json
}
