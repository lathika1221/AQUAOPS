output "lambda_role_arns" {
  value = { for k, r in aws_iam_role.lambda : k => r.arn }
}

output "glue_role_arn" {
  value = try(aws_iam_role.glue[0].arn, null)
}

output "emr_runtime_role_arn" {
  value = try(aws_iam_role.emr[0].arn, null)
}

output "dms_s3_role_arn" {
  value = try(aws_iam_role.dms_s3[0].arn, null)
}

output "dms_secret_role_arn" {
  value = try(aws_iam_role.dms_secret[0].arn, null)
}

output "redshift_role_arn" {
  value = try(aws_iam_role.redshift[0].arn, null)
}
