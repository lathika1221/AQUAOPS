# P2 Stage 2: Kinesis -> Lambda consumers. Same flags as stage 1; the Lambda image is passed on the
# command line from the pushed digest (scripts/p2_build_image.sh lambda --push <repo> prints it):
#   terraform plan -var-file=terraform.tfvars -var-file=stages/stage2-lambda.tfvars \
#     -var lambda_image_uri=<account>.dkr.ecr.<region>.amazonaws.com/aquaops-dev-lambda@sha256:<digest> -out=stage2.tfplan
kinesis_shards  = 1
emr_image_uri   = ""
enable_aurora   = false
enable_dms      = false
enable_redshift = false
disposable      = true
