# Account-level IAM roles that AWS DMS looks up by fixed name. They are shared by every
# DMS user in the account, so they live in this stack (own state), not in an environment:
#   dms-vpc-role              DMS uses it to manage ENIs for replication instances
#   dms-cloudwatch-logs-role  DMS uses it to write task logs (task settings: EnableLogging)
# Both trust only the DMS service, and only on behalf of this account (aws:SourceAccount,
# confused-deputy protection). prevent_destroy keeps `terraform destroy` from deleting
# them; removing them is a deliberate edit, never a side effect of an environment
# teardown. Nothing here bills.

data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}

locals {
  account_id = data.aws_caller_identity.current.account_id
  partition  = data.aws_partition.current.partition

  dms_roles = {
    "dms-vpc-role" = {
      policy_arn  = "arn:${local.partition}:iam::aws:policy/service-role/AmazonDMSVPCManagementRole"
      description = "AWS DMS: manage VPC resources for replication instances (account-level, shared)"
    }
    "dms-cloudwatch-logs-role" = {
      policy_arn  = "arn:${local.partition}:iam::aws:policy/service-role/AmazonDMSCloudWatchLogsRole"
      description = "AWS DMS: write replication task logs to CloudWatch Logs (account-level, shared)"
    }
  }
}

data "aws_iam_policy_document" "dms_trust" {
  statement {
    sid     = "DmsServiceForThisAccountOnly"
    effect  = "Allow"
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["dms.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }
  }
}

# The trust policy this stack writes must pass the same semantic check that envs/dev
# applies when it reads the roles back.
module "dms_trust_check" {
  source      = "../modules/iam_trust_check"
  role_name   = "dms account roles"
  policy_json = data.aws_iam_policy_document.dms_trust.json
  account_id  = local.account_id
}

resource "aws_iam_role" "dms_vpc" {
  name               = "dms-vpc-role" # fixed name DMS looks up
  description        = local.dms_roles["dms-vpc-role"].description
  assume_role_policy = data.aws_iam_policy_document.dms_trust.json
  lifecycle {
    prevent_destroy = true
    precondition {
      condition     = module.dms_trust_check.valid
      error_message = join("; ", module.dms_trust_check.errors)
    }
  }
}

resource "aws_iam_role_policy_attachment" "dms_vpc" {
  role       = aws_iam_role.dms_vpc.name
  policy_arn = local.dms_roles["dms-vpc-role"].policy_arn
  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_iam_role" "dms_cloudwatch_logs" {
  name               = "dms-cloudwatch-logs-role" # fixed name DMS looks up
  description        = local.dms_roles["dms-cloudwatch-logs-role"].description
  assume_role_policy = data.aws_iam_policy_document.dms_trust.json
  lifecycle {
    prevent_destroy = true
    precondition {
      condition     = module.dms_trust_check.valid
      error_message = join("; ", module.dms_trust_check.errors)
    }
  }
}

resource "aws_iam_role_policy_attachment" "dms_cloudwatch_logs" {
  role       = aws_iam_role.dms_cloudwatch_logs.name
  policy_arn = local.dms_roles["dms-cloudwatch-logs-role"].policy_arn
  lifecycle {
    prevent_destroy = true
  }
}

# Adopt roles that already exist instead of creating them (see var.adopt_existing_roles).
import {
  for_each = contains(var.adopt_existing_roles, "dms-vpc-role") ? toset(["dms-vpc-role"]) : toset([])
  to       = aws_iam_role.dms_vpc
  id       = each.key
}

import {
  for_each = contains(var.adopt_existing_roles, "dms-vpc-role") ? toset(["dms-vpc-role"]) : toset([])
  to       = aws_iam_role_policy_attachment.dms_vpc
  id       = "${each.key}/${local.dms_roles[each.key].policy_arn}"
}

import {
  for_each = contains(var.adopt_existing_roles, "dms-cloudwatch-logs-role") ? toset(["dms-cloudwatch-logs-role"]) : toset([])
  to       = aws_iam_role.dms_cloudwatch_logs
  id       = each.key
}

import {
  for_each = contains(var.adopt_existing_roles, "dms-cloudwatch-logs-role") ? toset(["dms-cloudwatch-logs-role"]) : toset([])
  to       = aws_iam_role_policy_attachment.dms_cloudwatch_logs
  id       = "${each.key}/${local.dms_roles[each.key].policy_arn}"
}
