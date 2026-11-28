output "alerts_topic_arn" {
  value = aws_sns_topic.alerts.arn
}

output "pipeline_log_group" {
  value = aws_cloudwatch_log_group.pipeline.name
}
