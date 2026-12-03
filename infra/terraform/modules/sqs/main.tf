resource "aws_sqs_queue" "dead_letter" {
  name                        = "${var.prefix}-telemetry-dlq.fifo"
  fifo_queue                  = true
  content_based_deduplication = false
  message_retention_seconds   = var.message_retention_seconds
  sqs_managed_sse_enabled     = true
  tags                        = var.tags
}

resource "aws_sqs_queue" "telemetry" {
  name                        = "${var.prefix}-telemetry.fifo"
  fifo_queue                  = true
  content_based_deduplication = false
  message_retention_seconds   = var.message_retention_seconds
  visibility_timeout_seconds  = var.visibility_timeout_seconds
  receive_wait_time_seconds   = 20
  sqs_managed_sse_enabled     = true

  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.dead_letter.arn
    maxReceiveCount     = var.max_receive_count
  })

  tags = var.tags
}

# Only the telemetry queue may redrive into the DLQ.
resource "aws_sqs_queue_redrive_allow_policy" "dead_letter" {
  queue_url = aws_sqs_queue.dead_letter.id
  redrive_allow_policy = jsonencode({
    redrivePermission = "byQueue"
    sourceQueueArns   = [aws_sqs_queue.telemetry.arn]
  })
}

# TLS only. No Allow statements: access comes from identity policies in this account
# (the producer's principal and the SQS Lambda execution role), never from this policy.
data "aws_iam_policy_document" "tls_only" {
  for_each = {
    telemetry   = aws_sqs_queue.telemetry.arn
    dead_letter = aws_sqs_queue.dead_letter.arn
  }
  statement {
    sid       = "DenyInsecureTransport"
    effect    = "Deny"
    actions   = ["sqs:*"]
    resources = [each.value]
    principals {
      type        = "*"
      identifiers = ["*"]
    }
    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}

resource "aws_sqs_queue_policy" "tls_only" {
  for_each  = data.aws_iam_policy_document.tls_only
  queue_url = each.key == "telemetry" ? aws_sqs_queue.telemetry.id : aws_sqs_queue.dead_letter.id
  policy    = each.value.json
}
