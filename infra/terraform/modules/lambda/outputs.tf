output "ecr_repository_url" {
  value = aws_ecr_repository.lambda.repository_url
}

output "on_failure_queue_arn" {
  value = aws_sqs_queue.on_failure.arn
}

output "on_failure_queue_url" {
  value = aws_sqs_queue.on_failure.url
}

output "function_names" {
  value = { for k, f in aws_lambda_function.fn : k => f.function_name }
}
