output "ecr_repository_url" {
  value = aws_ecr_repository.lambda.repository_url
}

output "on_failure_queue_arn" {
  value = try(aws_sqs_queue.on_failure[0].arn, null)
}

output "on_failure_queue_url" {
  value = try(aws_sqs_queue.on_failure[0].url, null)
}

output "function_names" {
  value = { for k, f in aws_lambda_function.fn : k => f.function_name }
}

output "sqs_processor_function_name" {
  value = try(aws_lambda_function.sqs_processor[0].function_name, null)
}
