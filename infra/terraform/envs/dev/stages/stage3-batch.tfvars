# P2 Stage 3: Glue ETL/Data Quality runs and the EMR Serverless backfill. Both image URIs on the command line:
#   terraform plan -var-file=terraform.tfvars -var-file=stages/stage3-batch.tfvars \
#     -var lambda_image_uri=<lambda digest URI> -var emr_image_uri=<emr digest URI> -out=stage3.tfplan
kinesis_shards  = 1
enable_aurora   = false
enable_dms      = false
enable_redshift = false
disposable      = true
