-- Redshift Serverless: read the lake in place (no copy) through Spectrum external schemas
-- over the Glue Data Catalog. Run once per environment as the namespace admin, after
-- terraform apply with enable_redshift = true. Replace the placeholders from terraform output.
-- NOT RUN in P2: no AWS account was available. The same dbt models were run against a
-- PostgreSQL stand-in that copies these tables (aquaops_aws.warehouse.load_local).

CREATE EXTERNAL SCHEMA IF NOT EXISTS lake_silver
FROM DATA CATALOG
DATABASE 'aquaops_dev_silver'                 -- glue_databases["silver"]
IAM_ROLE default                              -- namespace default role (module.iam.redshift_role_arn)
REGION 'us-east-1';

CREATE EXTERNAL SCHEMA IF NOT EXISTS lake_gold
FROM DATA CATALOG
DATABASE 'aquaops_dev_gold'
IAM_ROLE default
REGION 'us-east-1';

-- dbt connects as an IAM-mapped database user (no stored password)
CREATE USER "IAMR:aquaops-dbt" PASSWORD DISABLE;
CREATE SCHEMA IF NOT EXISTS analytics;
GRANT USAGE ON SCHEMA lake_silver, lake_gold TO "IAMR:aquaops-dbt";
GRANT ALL ON SCHEMA analytics TO "IAMR:aquaops-dbt";
