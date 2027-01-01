variable "environment" { type = string }
variable "tags" { type = map(string) }
variable "database_name" { type = string }
variable "data_bucket" { type = string }
variable "scripts_bucket" { type = string }
variable "glue_service_role" { type = string }
variable "domains" { type = list(string) }
variable "release" { type = string }

locals {
  domains = toset(var.domains)
  prefix  = var.environment == "prod" ? "" : "${var.environment}-"
  scripts = "s3://${var.scripts_bucket}/${var.release}"
}
resource "aws_glue_catalog_database" "catalog" {
  name = var.database_name
}
resource "aws_glue_security_configuration" "encrypted" {
  name = "etl-${var.environment}-encryption"
  encryption_configuration {
    s3_encryption { s3_encryption_mode = "SSE-S3" }
    cloudwatch_encryption { cloudwatch_encryption_mode = "DISABLED" }
    job_bookmarks_encryption { job_bookmarks_encryption_mode = "DISABLED" }
  }
}

resource "aws_glue_job" "transform" {
  for_each               = local.domains
  name                   = "${local.prefix}${each.key}-transform-job"
  role_arn               = var.glue_service_role
  glue_version           = "5.0"
  security_configuration = aws_glue_security_configuration.encrypted.name
  worker_type            = "G.1X"
  number_of_workers      = each.key == "finance" ? 10 : 5
  max_retries            = 0
  timeout                = each.key == "finance" ? 90 : 60
  execution_property { max_concurrent_runs = 1 }
  command {
    name            = "glueetl"
    python_version  = "3"
    script_location = "${local.scripts}/${each.key}_transform.py"
  }
  default_arguments = {
    "--extra-py-files"      = "${local.scripts}/common.zip"
    "--job-bookmark-option" = "job-bookmark-disable"
    "--enable-metrics"      = "true"
    "--TempDir"             = "s3://${var.data_bucket}/temporary/${each.key}/"
  }
  tags = var.tags
}
resource "aws_glue_crawler" "catalog" {
  for_each      = local.domains
  name          = "${local.prefix}${each.key}-crawler"
  role          = var.glue_service_role
  database_name = aws_glue_catalog_database.catalog.name
  table_prefix  = "${each.key}_"
  s3_target { path = "s3://${var.data_bucket}/processed/${each.key}/" }
  schema_change_policy {
    delete_behavior = "LOG"
    update_behavior = "UPDATE_IN_DATABASE"
  }
  tags = var.tags
}

output "database_name" { value = aws_glue_catalog_database.catalog.name }
output "glue_job_names" { value = { for k, j in aws_glue_job.transform : k => j.name } }
output "glue_crawler_names" { value = { for k, c in aws_glue_crawler.catalog : k => c.name } }
