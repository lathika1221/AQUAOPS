# Alarms on the signals the pipeline report already measures (only for the transports that
# exist), an SNS topic for them, and a monthly AWS Budget with an alert at 50/80/100 % of the
# limit. A budget only alerts, hours after the spend; it is NOT a spending cap, which is why
# the teardown plan and the resource-level limits (reserved concurrency, redrive) exist.
resource "aws_sns_topic" "alerts" {
  name              = "${var.prefix}-alerts"
  kms_master_key_id = "alias/aws/sns"
  tags              = var.tags
}

resource "aws_sns_topic_subscription" "email" {
  for_each  = toset(var.alert_emails)
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = each.value
}

resource "aws_cloudwatch_log_group" "pipeline" {
  name              = "/aquaops/${var.env}/pipeline"
  retention_in_days = var.log_retention_days
  tags              = var.tags
}

locals {
  alarms = merge(
    var.stream_name == null ? {} : {
      kinesis-iterator-age = {
        namespace = "AWS/Kinesis", metric = "GetRecords.IteratorAgeMilliseconds", stat = "Maximum",
        dims      = { StreamName = var.stream_name }, threshold = 900000, desc = "Consumers more than 15 min behind the stream"
      }
      kinesis-write-throttled = {
        namespace = "AWS/Kinesis", metric = "WriteProvisionedThroughputExceeded", stat = "Sum",
        dims      = { StreamName = var.stream_name }, threshold = 0, desc = "Producer throttled (retries keep order, but add latency)"
      }
    },
    var.on_failure_queue_name == null ? {} : {
      stream-on-failure = {
        namespace = "AWS/SQS", metric = "ApproximateNumberOfMessagesVisible", stat = "Maximum",
        dims      = { QueueName = var.on_failure_queue_name }, threshold = 0, desc = "A Kinesis batch exhausted its retries"
      }
    },
    var.sqs_dlq_name == null ? {} : {
      sqs-dlq-messages = {
        namespace = "AWS/SQS", metric = "ApproximateNumberOfMessagesVisible", stat = "Maximum",
        dims      = { QueueName = var.sqs_dlq_name }, threshold = 0,
        desc      = "A telemetry message exhausted maxReceiveCount and moved to the FIFO DLQ"
      }
    },
    var.sqs_queue_name == null ? {} : {
      sqs-oldest-message-age = {
        namespace = "AWS/SQS", metric = "ApproximateAgeOfOldestMessage", stat = "Maximum",
        dims      = { QueueName = var.sqs_queue_name }, threshold = 900,
        desc      = "Oldest telemetry message waiting more than 15 min (consumer paused, failing or blocked group)"
      }
    },
    { for f in var.lambda_function_names : "lambda-errors-${f}" => {
      namespace = "AWS/Lambda", metric = "Errors", stat = "Sum", dims = { FunctionName = f }, threshold = 0,
      desc      = "Lambda ${f} returned an error (the batch is retried)"
    } },
    var.dms_task_id == null ? {} : {
      dms-cdc-latency-target = {
        namespace = "AWS/DMS", metric = "CDCLatencyTarget", stat = "Maximum",
        dims      = { ReplicationInstanceIdentifier = var.dms_instance_id, ReplicationTaskIdentifier = var.dms_task_id },
        threshold = 300, desc = "DMS CDC target latency above 5 min"
      }
    }
  )
}

resource "aws_cloudwatch_metric_alarm" "this" {
  for_each            = local.alarms
  alarm_name          = "${var.prefix}-${each.key}"
  alarm_description   = each.value.desc
  namespace           = each.value.namespace
  metric_name         = each.value.metric
  statistic           = each.value.stat
  dimensions          = each.value.dims
  period              = 300
  evaluation_periods  = 1
  threshold           = each.value.threshold
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  tags                = var.tags
}

resource "aws_budgets_budget" "monthly" {
  count        = var.monthly_budget_usd > 0 ? 1 : 0
  name         = "${var.prefix}-monthly"
  budget_type  = "COST"
  limit_amount = tostring(var.monthly_budget_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  cost_filter {
    name   = "TagKeyValue"
    values = ["user:project$aquaops"]
  }

  dynamic "notification" {
    for_each = [50, 80, 100]
    content {
      comparison_operator       = "GREATER_THAN"
      threshold                 = notification.value
      threshold_type            = "PERCENTAGE"
      notification_type         = notification.value == 100 ? "FORECASTED" : "ACTUAL"
      subscriber_sns_topic_arns = [aws_sns_topic.alerts.arn]
    }
  }
}

data "aws_iam_policy_document" "sns_budgets" {
  statement {
    actions   = ["sns:Publish"]
    resources = [aws_sns_topic.alerts.arn]
    principals {
      type        = "Service"
      identifiers = ["budgets.amazonaws.com", "cloudwatch.amazonaws.com"]
    }
  }
}

resource "aws_sns_topic_policy" "alerts" {
  arn    = aws_sns_topic.alerts.arn
  policy = data.aws_iam_policy_document.sns_budgets.json
}
