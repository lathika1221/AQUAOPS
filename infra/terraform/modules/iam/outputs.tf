output "lambda_role_arns" {
  value = { for k, r in aws_iam_role.lambda : k => r.arn }
}

output "glue_role_arn" {
  value = aws_iam_role.glue.arn
}

output "emr_runtime_role_arn" {
  value = aws_iam_role.emr.arn
}

output "dms_s3_role_arn" {
  value = aws_iam_role.dms_s3.arn
}

output "dms_secret_role_arn" {
  value = try(aws_iam_role.dms_secret[0].arn, null)
}

output "redshift_role_arn" {
  value = aws_iam_role.redshift.arn
}
