output "lake_bucket" {
  value = aws_s3_bucket.this["lake"].id
}

output "lake_bucket_arn" {
  value = aws_s3_bucket.this["lake"].arn
}

output "artifacts_bucket" {
  value = aws_s3_bucket.this["artifacts"].id
}

output "artifacts_bucket_arn" {
  value = aws_s3_bucket.this["artifacts"].arn
}

output "logs_bucket" {
  value = aws_s3_bucket.this["logs"].id
}

output "logs_bucket_arn" {
  value = aws_s3_bucket.this["logs"].arn
}
