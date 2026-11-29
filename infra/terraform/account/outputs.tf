output "dms_vpc_role_arn" {
  value = aws_iam_role.dms_vpc.arn
}

output "dms_cloudwatch_logs_role_arn" {
  value = aws_iam_role.dms_cloudwatch_logs.arn
}
