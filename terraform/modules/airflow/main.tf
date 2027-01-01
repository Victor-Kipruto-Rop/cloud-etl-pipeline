variable "environment" { type = string }
variable "tags" { type = map(string) }
variable "vpc_id" { type = string }
variable "subnet_ids" { type = list(string) }
variable "security_group_ids" { type = list(string) }
variable "environment_name" { type = string }
variable "airflow_version" { type = string }
variable "environment_class" { type = string }
variable "dags_bucket" { type = string }
variable "dags_s3_path" { type = string }
variable "execution_role_arn" { type = string }
variable "max_workers" { type = number }
variable "min_workers" { type = number }
variable "schedulers" { type = number }

resource "aws_mwaa_environment" "etl" {
  name                  = var.environment_name
  airflow_version       = var.airflow_version
  environment_class     = var.environment_class
  execution_role_arn    = var.execution_role_arn
  source_bucket_arn     = "arn:aws:s3:::${var.dags_bucket}"
  dag_s3_path           = var.dags_s3_path
  webserver_access_mode = "PRIVATE_ONLY"
  max_workers           = var.max_workers
  min_workers           = var.min_workers
  schedulers            = var.schedulers
  network_configuration {
    subnet_ids         = var.subnet_ids
    security_group_ids = var.security_group_ids
  }
  logging_configuration {
    task_logs {
      enabled   = true
      log_level = "INFO"
    }
    scheduler_logs {
      enabled   = true
      log_level = "WARNING"
    }
  }
  tags = var.tags
}

output "environment_name" { value = aws_mwaa_environment.etl.name }
output "webserver_url" { value = aws_mwaa_environment.etl.webserver_url }
