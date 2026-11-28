output "cluster_arn" {
  value = aws_rds_cluster.this.arn
}

output "cluster_endpoint" {
  value = aws_rds_cluster.this.endpoint
}

output "database_name" {
  value = aws_rds_cluster.this.database_name
}

output "master_secret_arn" {
  description = "Secrets Manager secret created by RDS (value never appears in Terraform state)"
  value       = aws_rds_cluster.this.master_user_secret[0].secret_arn
}
