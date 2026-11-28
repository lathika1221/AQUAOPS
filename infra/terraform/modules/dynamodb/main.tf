# Same keys as aquaops_aws.state.dynamo.table_definitions (tested against Moto).
# On-demand billing: no charge while idle except storage.
resource "aws_dynamodb_table" "state" {
  name         = "${var.prefix}-state"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "pk"
  range_key    = "sk"

  attribute {
    name = "pk"
    type = "S"
  }
  attribute {
    name = "sk"
    type = "S"
  }
  attribute {
    name = "site"
    type = "S"
  }

  global_secondary_index {
    name            = "by_site"
    projection_type = "ALL"
    key_schema {
      attribute_name = "site"
      key_type       = "HASH"
    }
    key_schema {
      attribute_name = "sk"
      key_type       = "RANGE"
    }
  }

  point_in_time_recovery {
    enabled = var.point_in_time_recovery
  }
  server_side_encryption {
    enabled = true
  }
  deletion_protection_enabled = var.deletion_protection
  tags                        = var.tags
}

resource "aws_dynamodb_table" "ledger" {
  name         = "${var.prefix}-event-ledger"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "event_id"

  attribute {
    name = "event_id"
    type = "S"
  }

  ttl {
    attribute_name = "expires_at"
    enabled        = true
  }
  server_side_encryption {
    enabled = true
  }
  deletion_protection_enabled = var.deletion_protection
  tags                        = var.tags
}
