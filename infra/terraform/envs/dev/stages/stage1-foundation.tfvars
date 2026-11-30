# P2 Stage 1: foundation only. Use with the owner's git-ignored terraform.tfvars:
#   terraform plan -var-file=terraform.tfvars -var-file=stages/stage1-foundation.tfvars -out=stage1.tfplan
# No credentials, account ids, emails or image URIs belong in this file.
# Creates: VPC (no NAT), lake buckets, Kinesis (1 shard), DynamoDB, ECR repositories, Glue catalog/jobs
# (not run), EMR Serverless application (no image; nothing runs), IAM roles, alarms, budget.
# Lambda functions are NOT created while lambda_image_uri is empty.
kinesis_shards   = 1
lambda_image_uri = ""
emr_image_uri    = ""
enable_aurora    = false
enable_dms       = false
enable_redshift  = false
disposable       = true
