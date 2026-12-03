# Terraform state

There are two Terraform roots, each with its own state:

| Root | Holds | State key (S3 backend) |
|---|---|---|
| `infra/terraform/account` | account-wide DMS roles (`dms-vpc-role`, `dms-cloudwatch-logs-role`) | `aquaops/account/terraform.tfstate` |
| `infra/terraform/envs/dev` | everything for the dev environment | `aquaops/dev/terraform.tfstate` |

Separate keys mean an environment `init`, `plan` or `destroy` (including
`scripts/p2_teardown.sh`) never reads, locks or overwrites the account stack's state.
`tests/p2/test_p2_infra.py` checks that the two keys differ.

**Status: no remote state exists.** Neither backend has been initialised, no bucket was
created and no state was migrated (no AWS account was available). Both roots use local
state until `backend.tf` is created as below.

## Backend configuration

Each root has a committed `backend.tf.example` with an S3 backend:

```hcl
terraform {
  backend "s3" {
    bucket       = "REPLACE-with-a-pre-created-state-bucket"
    key          = "aquaops/account/terraform.tfstate"   # envs/dev: aquaops/dev/terraform.tfstate
    region       = "ap-southeast-2"   # the organisation SCP allows regional requests only here
    encrypt      = true   # SSE on the state object
    use_lockfile = true   # native S3 locking (.tflock object); no DynamoDB table
  }
}
```

The bucket is a placeholder. `backend.tf` is git-ignored (`infra/terraform/**/backend.tf`),
so the real bucket name and any account details stay out of the repository. The backend
block contains no credentials; Terraform takes them from the AWS profile or SSO session.

## Prerequisites (on AWS, after approval)

1. Credentials for exactly the approved account (`aws sts get-caller-identity`).
2. A state bucket created outside Terraform (state cannot hold its own bucket), in
   `ap-southeast-2`, with versioning (to recover an earlier state), default encryption,
   Block Public Access, and a bucket policy that limits access to the people who run
   Terraform. One bucket can hold both keys. The region is fixed by the organisation's
   service control policy, which denies regional requests outside `ap-southeast-2`: a
   bucket or backend in `us-east-1` would fail with an explicit deny. The bucket's
   region, the backend `region` and the provider `region` (both roots default to
   `ap-southeast-2`) must all match.
3. Terraform >= 1.11 for `use_lockfile` (experimental in 1.10; CI and local runs use 1.17.2).
4. Least-privilege S3 permissions for whoever runs Terraform on a root (account stack
   shown; for `envs/dev` use the `aquaops/dev/` key):

   | Action | Resource | Why |
   |---|---|---|
   | `s3:ListBucket` | `arn:aws:s3:::<state-bucket>` (optionally limited with an `s3:prefix` condition to the key) | the backend checks whether the state exists |
   | `s3:GetObject`, `s3:PutObject` | `arn:aws:s3:::<state-bucket>/aquaops/account/terraform.tfstate` | read and write the state |
   | `s3:GetObject`, `s3:PutObject`, `s3:DeleteObject` | `arn:aws:s3:::<state-bucket>/aquaops/account/terraform.tfstate.tflock` | take, inspect and release the lock |

   Do **not** grant `s3:DeleteObject` on the state object itself: Terraform does not need
   it to plan, apply or destroy (only to delete a workspace, which this project does not use), and without it nobody running Terraform can delete the
   state. With bucket versioning on, an overwritten state can still be recovered from an
   earlier version. Removing a state file entirely is an administrator's action, outside
   Terraform.

## Creating the state bucket (owner step, not done yet)

Run by the owner, once, after approving it. Nothing below has been run. Replace
`<state-bucket>` with a globally unique name (do not commit it):

```bash
P="--profile aquaops-terraform --region ap-southeast-2"
aws s3api create-bucket --bucket <state-bucket> $P   --create-bucket-configuration LocationConstraint=ap-southeast-2
aws s3api put-bucket-versioning --bucket <state-bucket> $P --versioning-configuration Status=Enabled
aws s3api put-bucket-encryption --bucket <state-bucket> $P --server-side-encryption-configuration   '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"},"BucketKeyEnabled":true}]}'
aws s3api put-public-access-block --bucket <state-bucket> $P --public-access-block-configuration   BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
aws s3api put-bucket-tagging --bucket <state-bucket> $P   --tagging 'TagSet=[{Key=project,Value=aquaops},{Key=purpose,Value=terraform-state}]'
```

SSE-S3 (`AES256`) avoids a KMS key and KMS request charges. Then attach the
least-privilege permissions in the table above to the identity that runs Terraform.

**Cost**: the state objects are a few KB each, kept in versions; Terraform makes a handful
of S3 requests (list, get, put, lock put/delete) per `init`, `plan` or `apply`. At
ap-southeast-2 prices (S3 Standard $0.025/GB-month, PUT/LIST $0.0055 per 1,000, GET
$0.00044 per 1,000) this is well under one cent a month; the SQS MVP cost model
(`scripts/p2_sqs_mvp_cost.py`) carries it as its own lines.

## Safe initialisation

For each root, before its first `terraform init`:

```bash
cd infra/terraform/account                      # or infra/terraform/envs/dev
cp backend.tf.example backend.tf                # set bucket; keep the key as committed
terraform init                                  # creates the remote state
terraform plan -var 'allowed_account_ids=["<approved id>"]'
```

* If the root already has a local `terraform.tfstate` (for example from an earlier
  local trial), `terraform init` offers to copy it to S3. Read that prompt; answer yes
  only if that local state is the one you mean to keep. Never run
  `terraform init -migrate-state -force-copy` blindly, and never point two roots at the
  same key.
* After init, `terraform state list` shows what the remote state tracks. For the account
  stack, a fresh state lists nothing until roles are created or adopted
  (`adopt_existing_roles`, see [CDC.md](CDC.md)).
* `allowed_account_ids` makes plan fail if the credentials belong to another account.

Nothing in this document has been run against AWS.
