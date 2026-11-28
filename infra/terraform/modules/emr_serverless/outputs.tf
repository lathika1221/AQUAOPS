output "application_id" {
  value = aws_emrserverless_application.spark.id
}

output "application_arn" {
  value = aws_emrserverless_application.spark.arn
}

output "log_group" {
  value = aws_cloudwatch_log_group.emr.name
}

output "ecr_repository_url" {
  value = aws_ecr_repository.emr.repository_url
}
