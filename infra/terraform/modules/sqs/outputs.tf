output "queue_name" {
  value = aws_sqs_queue.telemetry.name
}

output "queue_arn" {
  value = aws_sqs_queue.telemetry.arn
}

output "queue_url" {
  value = aws_sqs_queue.telemetry.url
}

output "dead_letter_queue_arn" {
  value = aws_sqs_queue.dead_letter.arn
}

output "dead_letter_queue_url" {
  value = aws_sqs_queue.dead_letter.url
}

output "dead_letter_queue_name" {
  value = aws_sqs_queue.dead_letter.name
}

output "producer_policy_json" {
  description = "Least-privilege identity policy for the producer principal (attach it yourself; Terraform creates no IAM user or key)"
  value = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid      = "SendTelemetry"
      Effect   = "Allow"
      Action   = ["sqs:SendMessage"] # SendMessageBatch is authorised as sqs:SendMessage
      Resource = aws_sqs_queue.telemetry.arn
    }]
  })
}
