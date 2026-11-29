output "database_names" {
  value = { for k, d in aws_glue_catalog_database.zone : k => d.name }
}

output "job_names" {
  value = { telemetry_etl = aws_glue_job.telemetry_etl.name, cdc_apply = aws_glue_job.cdc_apply.name }
}

output "crawler_name" {
  value = aws_glue_crawler.cdc.name
}
