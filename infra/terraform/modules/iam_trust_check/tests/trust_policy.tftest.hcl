# terraform test for the DMS trust-policy check. Pure Terraform (no provider, no AWS):
#   terraform -chdir=infra/terraform/modules/iam_trust_check init && terraform -chdir=... test
# Each run plans the module with one trust policy and asserts on output.errors.

variables {
  role_name  = "dms-cloudwatch-logs-role"
  account_id = "123456789012"
}

run "correct_policy_passes" {
  command = plan
  variables {
    policy_json = jsonencode({
      Version = "2012-10-17"
      Statement = [{
        Sid       = "DmsServiceForThisAccountOnly"
        Effect    = "Allow"
        Principal = { Service = "dms.amazonaws.com" }
        Action    = "sts:AssumeRole"
        Condition = { StringEquals = { "aws:SourceAccount" = "123456789012" } }
      }]
    })
  }
  assert {
    condition     = output.valid && length(output.errors) == 0
    error_message = "a correct policy was rejected: ${join("; ", output.errors)}"
  }
}

run "aws_documented_key_casing_passes" {
  command = plan
  variables {
    # The DMS user guide writes the key as "AWS:SourceAccount"; condition keys are case-insensitive.
    policy_json = jsonencode({
      Version = "2012-10-17"
      Statement = [{ Effect = "Allow", Principal = { Service = "dms.amazonaws.com" }, Action = "sts:AssumeRole",
      Condition = { StringEquals = { "AWS:SourceAccount" = "123456789012" } } }]
    })
  }
  assert {
    condition     = output.valid
    error_message = join("; ", output.errors)
  }
}

run "correct_policy_in_list_and_single_object_forms_passes" {
  command = plan
  variables {
    # Statement as one object; Service, Action and the condition value as one-element lists;
    # an extra Deny and an extra, narrower condition are fine.
    policy_json = <<-JSON
      {"Version":"2012-10-17","Statement":[
        {"Effect":"Allow","Principal":{"Service":["dms.amazonaws.com"]},"Action":["sts:AssumeRole"],
         "Condition":{"StringEquals":{"aws:SourceAccount":["123456789012"]},
                      "ArnLike":{"aws:SourceArn":"arn:aws:dms:us-east-1:123456789012:*"}}},
        {"Effect":"Deny","Principal":"*","Action":"sts:AssumeRole"}]}
    JSON
  }
  assert {
    condition     = output.valid
    error_message = join("; ", output.errors)
  }
}

run "single_statement_object_passes" {
  command = plan
  variables {
    policy_json = "{\"Version\":\"2012-10-17\",\"Statement\":{\"Effect\":\"Allow\",\"Principal\":{\"Service\":\"dms.amazonaws.com\"},\"Action\":\"sts:AssumeRole\",\"Condition\":{\"StringEquals\":{\"aws:SourceAccount\":\"123456789012\"}}}}"
  }
  assert {
    condition     = output.valid
    error_message = join("; ", output.errors)
  }
}

run "wrong_account_id_fails" {
  command = plan
  variables {
    policy_json = jsonencode({
      Version = "2012-10-17"
      Statement = [{ Effect = "Allow", Principal = { Service = "dms.amazonaws.com" }, Action = "sts:AssumeRole",
      Condition = { StringEquals = { "aws:SourceAccount" = "999999999999" } } }]
    })
  }
  assert {
    condition     = !output.valid && anytrue([for e in output.errors : strcontains(e, "aws:SourceAccount = 123456789012")])
    error_message = "wrong account id not reported: ${join("; ", output.errors)}"
  }
}

run "one_wrong_value_among_accounts_fails" {
  command = plan
  variables {
    policy_json = jsonencode({
      Version = "2012-10-17"
      Statement = [{ Effect = "Allow", Principal = { Service = "dms.amazonaws.com" }, Action = "sts:AssumeRole",
      Condition = { StringEquals = { "aws:SourceAccount" = ["123456789012", "999999999999"] } } }]
    })
  }
  assert {
    condition     = !output.valid
    error_message = "a second account in SourceAccount was accepted"
  }
}

run "missing_source_account_fails" {
  command = plan
  variables {
    policy_json = jsonencode({
      Version   = "2012-10-17"
      Statement = [{ Effect = "Allow", Principal = { Service = "dms.amazonaws.com" }, Action = "sts:AssumeRole" }]
    })
  }
  assert {
    condition     = !output.valid && anytrue([for e in output.errors : strcontains(e, "aws:SourceAccount")])
    error_message = "missing SourceAccount not reported: ${join("; ", output.errors)}"
  }
}

run "source_account_with_wrong_operator_or_malformed_condition_fails" {
  command = plan
  variables {
    # StringLike would allow wildcards; a Condition that is not an object is malformed.
    policy_json = jsonencode({
      Version = "2012-10-17"
      Statement = [
        { Effect = "Allow", Principal = { Service = "dms.amazonaws.com" }, Action = "sts:AssumeRole",
        Condition = { StringLike = { "aws:SourceAccount" = "123456789012" } } },
        { Effect = "Allow", Principal = { Service = "dms.amazonaws.com" }, Action = "sts:AssumeRole", Condition = "aws:SourceAccount" },
      ]
    })
  }
  assert {
    condition     = length([for e in output.errors : e if strcontains(e, "aws:SourceAccount")]) == 2
    error_message = "StringLike or malformed condition accepted: ${join("; ", output.errors)}"
  }
}

run "wrong_service_principal_fails" {
  command = plan
  variables {
    policy_json = jsonencode({
      Version = "2012-10-17"
      Statement = [{ Effect = "Allow", Principal = { Service = "ec2.amazonaws.com" }, Action = "sts:AssumeRole",
      Condition = { StringEquals = { "aws:SourceAccount" = "123456789012" } } }]
    })
  }
  assert {
    condition     = !output.valid && anytrue([for e in output.errors : strcontains(e, "principal must be exactly Service = dms.amazonaws.com")])
    error_message = "wrong principal not reported: ${join("; ", output.errors)}"
  }
}

run "extra_principal_alongside_dms_fails" {
  command = plan
  variables {
    policy_json = jsonencode({
      Version = "2012-10-17"
      Statement = [{ Effect = "Allow", Principal = { Service = ["dms.amazonaws.com", "ec2.amazonaws.com"], AWS = "*" },
      Action = "sts:AssumeRole", Condition = { StringEquals = { "aws:SourceAccount" = "123456789012" } } }]
    })
  }
  assert {
    condition     = !output.valid
    error_message = "extra principals were accepted"
  }
}

run "missing_assume_role_action_fails" {
  command = plan
  variables {
    policy_json = jsonencode({
      Version = "2012-10-17"
      Statement = [{ Effect = "Allow", Principal = { Service = "dms.amazonaws.com" }, Action = "sts:TagSession",
      Condition = { StringEquals = { "aws:SourceAccount" = "123456789012" } } }]
    })
  }
  assert {
    condition     = !output.valid && anytrue([for e in output.errors : strcontains(e, "must allow sts:AssumeRole and no other action")])
    error_message = "missing AssumeRole not reported: ${join("; ", output.errors)}"
  }
}

run "tag_session_alongside_assume_role_fails" {
  command = plan
  variables {
    # The DMS user guide's trust policies grant sts:AssumeRole only; session tagging is not
    # part of the DMS service-role contract, so it is rejected rather than tolerated.
    policy_json = jsonencode({
      Version = "2012-10-17"
      Statement = [{ Effect = "Allow", Principal = { Service = "dms.amazonaws.com" }, Action = ["sts:AssumeRole", "sts:TagSession"],
      Condition = { StringEquals = { "aws:SourceAccount" = "123456789012" } } }]
    })
  }
  assert {
    condition     = !output.valid && anytrue([for e in output.errors : strcontains(e, "must allow sts:AssumeRole and no other action")])
    error_message = "sts:TagSession was accepted: ${join("; ", output.errors)}"
  }
}

run "wildcard_action_fails" {
  command = plan
  variables {
    policy_json = jsonencode({
      Version = "2012-10-17"
      Statement = [{ Effect = "Allow", Principal = { Service = "dms.amazonaws.com" }, Action = ["sts:AssumeRole", "sts:*"],
      Condition = { StringEquals = { "aws:SourceAccount" = "123456789012" } } }]
    })
  }
  assert {
    condition     = !output.valid
    error_message = "sts:* was accepted"
  }
}

run "malformed_json_fails" {
  command = plan
  variables {
    policy_json = "{\"Version\":\"2012-10-17\",\"Statement\":[{\"Effect\":\"Allow\","
  }
  assert {
    condition     = !output.valid && anytrue([for e in output.errors : strcontains(e, "not valid JSON")])
    error_message = "malformed JSON not reported: ${join("; ", output.errors)}"
  }
}

run "no_allow_statement_fails" {
  command = plan
  variables {
    policy_json = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Deny", Principal = "*", Action = "sts:AssumeRole" }] })
  }
  assert {
    condition     = !output.valid && anytrue([for e in output.errors : strcontains(e, "no Allow statement")])
    error_message = "policy without Allow not reported: ${join("; ", output.errors)}"
  }
}

run "additional_unrestricted_allow_statement_fails" {
  command = plan
  variables {
    # A correct DMS statement plus a second Allow that lets anyone assume the role.
    policy_json = jsonencode({
      Version = "2012-10-17"
      Statement = [
        { Sid = "Dms", Effect = "Allow", Principal = { Service = "dms.amazonaws.com" }, Action = "sts:AssumeRole",
        Condition = { StringEquals = { "aws:SourceAccount" = "123456789012" } } },
        { Sid = "Anyone", Effect = "Allow", Principal = { AWS = "*" }, Action = "sts:AssumeRole" },
      ]
    })
  }
  assert {
    condition = (!output.valid
      && anytrue([for e in output.errors : strcontains(e, "Allow statement Anyone")])
    && !anytrue([for e in output.errors : strcontains(e, "Allow statement Dms")]))
    error_message = "the unrestricted statement was not singled out: ${join("; ", output.errors)}"
  }
}

run "additional_dms_allow_without_condition_fails" {
  command = plan
  variables {
    # Same principal and action, but no SourceAccount: it would bypass the restricted statement.
    policy_json = jsonencode({
      Version = "2012-10-17"
      Statement = [
        { Effect = "Allow", Principal = { Service = "dms.amazonaws.com" }, Action = "sts:AssumeRole",
        Condition = { StringEquals = { "aws:SourceAccount" = "123456789012" } } },
        { Effect = "Allow", Principal = { Service = "dms.amazonaws.com" }, Action = "sts:AssumeRole" },
      ]
    })
  }
  assert {
    condition     = !output.valid && anytrue([for e in output.errors : strcontains(e, "Allow statement #2 must have Condition")])
    error_message = "the bypassing statement was not reported: ${join("; ", output.errors)}"
  }
}

run "not_principal_and_not_action_fail" {
  command = plan
  variables {
    policy_json = jsonencode({
      Version = "2012-10-17"
      Statement = [{ Effect = "Allow", NotPrincipal = { Service = "ec2.amazonaws.com" }, NotAction = "iam:*",
      Condition = { StringEquals = { "aws:SourceAccount" = "123456789012" } } }]
    })
  }
  assert {
    condition     = length(output.errors) == 2
    error_message = "NotPrincipal/NotAction accepted: ${join("; ", output.errors)}"
  }
}
