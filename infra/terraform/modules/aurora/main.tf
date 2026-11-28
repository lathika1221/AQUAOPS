# Aurora PostgreSQL Serverless v2 for the operational (advisory-only) schema in
# db/aurora/migrations. min_capacity 0 lets the cluster auto-pause when idle, but an
# active DMS replication slot or open connection keeps it running and billing ACU-hours;
# storage, backups and the Secrets Manager secret bill regardless.
resource "aws_db_subnet_group" "this" {
  name       = "${var.prefix}-aurora"
  subnet_ids = var.subnet_ids
  tags       = var.tags
}

resource "aws_rds_cluster_parameter_group" "this" {
  name        = "${var.prefix}-aurora-pg16"
  family      = "aurora-postgresql16"
  description = "Logical replication for DMS CDC"

  parameter {
    name         = "rds.logical_replication"
    value        = "1"
    apply_method = "pending-reboot"
  }
  parameter {
    # DMS fails over to WAL heartbeats when tables are idle, so slot LSNs keep moving
    name  = "wal_sender_timeout"
    value = "0"
  }
  parameter {
    name  = "rds.force_ssl"
    value = "1"
  }
  tags = var.tags
}

resource "aws_rds_cluster" "this" {
  cluster_identifier                  = "${var.prefix}-ops"
  engine                              = "aurora-postgresql"
  engine_mode                         = "provisioned"
  engine_version                      = var.engine_version
  database_name                       = var.database_name
  master_username                     = "aquaops_admin"
  manage_master_user_password         = true # password lives only in Secrets Manager
  db_subnet_group_name                = aws_db_subnet_group.this.name
  vpc_security_group_ids              = [var.security_group_id]
  db_cluster_parameter_group_name     = aws_rds_cluster_parameter_group.this.name
  storage_encrypted                   = true
  enable_http_endpoint                = true # RDS Data API, used by the stream-processor Lambda
  iam_database_authentication_enabled = true
  backup_retention_period             = var.backup_retention_days
  copy_tags_to_snapshot               = true
  deletion_protection                 = var.deletion_protection
  skip_final_snapshot                 = var.skip_final_snapshot
  final_snapshot_identifier           = var.skip_final_snapshot ? null : "${var.prefix}-ops-final"
  enabled_cloudwatch_logs_exports     = ["postgresql"]

  serverlessv2_scaling_configuration {
    min_capacity             = var.min_acu
    max_capacity             = var.max_acu
    seconds_until_auto_pause = var.min_acu == 0 ? var.auto_pause_seconds : null
  }
  tags = var.tags
}

resource "aws_rds_cluster_instance" "writer" {
  identifier                   = "${var.prefix}-ops-writer"
  cluster_identifier           = aws_rds_cluster.this.id
  instance_class               = "db.serverless"
  engine                       = aws_rds_cluster.this.engine
  engine_version               = aws_rds_cluster.this.engine_version
  db_subnet_group_name         = aws_db_subnet_group.this.name
  publicly_accessible          = false
  performance_insights_enabled = false
  tags                         = var.tags
}
