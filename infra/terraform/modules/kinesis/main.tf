# One provisioned stream. Partition key = facility_id|cooling_mode (the P1 stream key),
# so per-stream ordering is preserved within a shard. Provisioned mode with a small,
# explicit shard count is cheaper than on-demand for a short test window; both bill
# per hour while the stream exists, so the teardown plan deletes it after each run.
resource "aws_kinesis_stream" "telemetry" {
  name             = "${var.prefix}-telemetry"
  retention_period = var.retention_hours
  encryption_type  = "KMS"
  kms_key_id       = "alias/aws/kinesis"

  stream_mode_details {
    stream_mode = var.on_demand ? "ON_DEMAND" : "PROVISIONED"
  }
  shard_count = var.on_demand ? null : var.shard_count

  shard_level_metrics = var.enhanced_shard_metrics ? ["IncomingRecords", "IteratorAgeMilliseconds", "WriteProvisionedThroughputExceeded", "ReadProvisionedThroughputExceeded"] : []
  tags                = var.tags
}
