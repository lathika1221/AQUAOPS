# P2 Stage 4 (optional, time-boxed): Aurora Serverless v2, DMS full load + CDC, Redshift Serverless.
# enable_dms needs the account-level DMS roles: apply infra/terraform/account first (separately approved).
# These bill while idle (DMS instance, Secrets Manager interface endpoint): see docs/DEPLOYMENT_COST_MODEL.md.
#   terraform plan -var-file=terraform.tfvars -var-file=stages/stage4-optional.tfvars \
#     -var lambda_image_uri=<lambda digest URI> -var emr_image_uri=<emr digest URI> -out=stage4.tfplan
kinesis_shards  = 1
enable_aurora   = true
enable_dms      = true
enable_redshift = true
aurora_max_acu  = 2
disposable      = true
