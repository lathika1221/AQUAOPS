# Semantic check of an IAM role trust policy for an AWS service role that must be
# assumable only by one service principal, only via sts:AssumeRole, and only on behalf of
# one account (aws:SourceAccount, StringEquals). Pure Terraform: no provider, no API call,
# so it runs offline and under `terraform test`. It only reports; callers fail the plan
# with a precondition on `errors` (see modules/dms).
#
# A policy passes when it is valid JSON, has at least one Allow statement, and EVERY Allow
# statement is restricted: Principal is exactly {Service: <service>} (no "*", AWS,
# Federated or CanonicalUser principal, no NotPrincipal), Action is exactly sts:AssumeRole
# (no wildcard, no NotAction, no other action such as sts:TagSession: the AWS DMS trust
# policies in the DMS user guide grant sts:AssumeRole only), and Condition.StringEquals has
# aws:SourceAccount equal to the account id and nothing else. Deny statements only remove
# access, so they are allowed. IAM element names are case-sensitive; actions, condition
# operators and keys are compared case-insensitively, as IAM does.

locals {
  service    = lower(var.service)
  account_id = var.account_id

  parsed    = try(jsondecode(var.policy_json), null)
  valid_doc = local.parsed != null && can(keys(local.parsed))

  # Statement may be one object or a list of objects.
  statement_raw = try(local.parsed["Statement"], null)
  # Wrap a single object in a list by re-encoding (keeps the conditional's result type a string).
  raw_statements = try([for s in jsondecode(
    can(keys(local.statement_raw)) ? "[${jsonencode(local.statement_raw)}]" : jsonencode(local.statement_raw)
  ) : s], [])
  statements = [for s in local.raw_statements : s if can(keys(s))]

  allow = [for s in local.statements : s if try(s["Effect"], "") == "Allow"]

  # Each Allow statement, normalised. try() makes a missing or wrongly typed element read as
  # "absent" instead of an evaluation error (HCL && and || do not short-circuit).
  normalised = [for i, s in local.allow : {
    label            = try(s["Sid"], "") != "" ? "Allow statement ${s["Sid"]}" : "Allow statement #${i + 1}"
    not_principal    = can(s["NotPrincipal"])
    not_action       = can(s["NotAction"])
    principal_keys   = try(join(",", sort(keys(s["Principal"]))), "") # "" when "*", missing or not an object
    services         = try([for v in flatten([s["Principal"]["Service"]]) : lower(v)], [])
    actions          = try([for a in flatten([s["Action"]]) : lower(a)], [])
    condition_is_map = can(keys(s["Condition"]))
    source_accounts = try(flatten([
      for op, kv in s["Condition"] : [
        for k, v in kv : flatten([v]) if lower(k) == "aws:sourceaccount"
      ] if lower(op) == "stringequals"
    ]), [])
  }]

  checks = [for n in local.normalised : {
    label        = n.label
    principal_ok = !n.not_principal && n.principal_keys == "Service" && join(",", n.services) == local.service
    action_ok    = !n.not_action && length(n.actions) > 0 && alltrue([for a in n.actions : a == "sts:assumerole"])
    source_account_ok = (n.condition_is_map && length(n.source_accounts) > 0 &&
    alltrue([for v in n.source_accounts : v == local.account_id]))
  }]

  errors = concat(
    local.parsed == null ? ["${var.role_name}: trust policy is not valid JSON"] : [],
    local.parsed != null && !local.valid_doc ? ["${var.role_name}: trust policy is not a JSON object"] : [],
    local.valid_doc && length(local.statements) != length(local.raw_statements) ? ["${var.role_name}: a Statement entry is not an object"] : [],
    local.valid_doc && length(local.allow) == 0 ? ["${var.role_name}: trust policy has no Allow statement"] : [],
    flatten([for c in local.checks : concat(
      c.principal_ok ? [] : ["${var.role_name}: ${c.label} principal must be exactly Service = ${local.service}"],
      c.action_ok ? [] : ["${var.role_name}: ${c.label} must allow sts:AssumeRole and no other action"],
      c.source_account_ok ? [] : ["${var.role_name}: ${c.label} must have Condition StringEquals aws:SourceAccount = ${local.account_id}"],
    )]),
  )
}
