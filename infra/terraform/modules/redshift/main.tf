# Redshift Serverless for the dbt marts. Bills RPU-hours only while queries run (60 s
# minimum per query burst) plus managed storage; a usage limit caps a runaway run.
# Gated by var.enabled because a single dbt build is the only workload in P2.
resource "aws_redshiftserverless_namespace" "this" {
  count                 = var.enabled ? 1 : 0
  namespace_name        = "${var.prefix}-wh"
  db_name               = var.database_name
  admin_username        = "aquaops_admin"
  manage_admin_password = true # stored in Secrets Manager, never in state
  iam_roles             = [var.role_arn]
  default_iam_role_arn  = var.role_arn
  log_exports           = ["userlog", "connectionlog"]
  tags                  = var.tags
}

resource "aws_redshiftserverless_workgroup" "this" {
  count                = var.enabled ? 1 : 0
  namespace_name       = aws_redshiftserverless_namespace.this[0].namespace_name
  workgroup_name       = "${var.prefix}-wh"
  base_capacity        = var.base_rpu
  max_capacity         = var.max_rpu
  publicly_accessible  = false
  enhanced_vpc_routing = true # COPY/Spectrum to S3 through the VPC gateway endpoint
  subnet_ids           = var.subnet_ids
  security_group_ids   = [var.security_group_id]
  config_parameter {
    parameter_key   = "max_query_execution_time"
    parameter_value = tostring(var.max_query_seconds)
  }
  tags = var.tags
}

resource "aws_redshiftserverless_usage_limit" "compute" {
  count         = var.enabled ? 1 : 0
  resource_arn  = aws_redshiftserverless_workgroup.this[0].arn
  usage_type    = "serverless-compute"
  amount        = var.daily_rpu_hour_limit
  period        = "daily"
  breach_action = "deactivate"
}
