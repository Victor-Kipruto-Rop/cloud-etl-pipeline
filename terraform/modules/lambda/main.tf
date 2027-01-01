variable "environment" { type = string }
variable "tags" { type = map(string) }
variable "vpc_id" { type = string }
variable "subnet_ids" { type = list(string) }
variable "security_group_ids" { type = list(string) }
variable "scripts_bucket" { type = string }
variable "data_bucket" { type = string }
variable "lambda_role_arn" { type = string }
variable "domains" { type = list(string) }

terraform {
  required_providers {
    archive = {
      source  = "hashicorp/archive"
      version = "2.7.1"
    }
  }
}
data "archive_file" "guard" {
  type        = "zip"
  source_file = "${path.module}/guard.py"
  output_path = "${path.root}/.etl-guard.zip"
}
resource "aws_lambda_function" "guard" {
  function_name    = "etl-${var.environment}-guard"
  filename         = data.archive_file.guard.output_path
  source_code_hash = data.archive_file.guard.output_base64sha256
  role             = var.lambda_role_arn
  handler          = "guard.handler"
  runtime          = "python3.12"
  timeout          = 60
  vpc_config {
    subnet_ids         = var.subnet_ids
    security_group_ids = var.security_group_ids
  }
  environment {
    variables = { BUCKET = var.data_bucket, DOMAINS = join(",", var.domains), PREFIX = var.environment == "prod" ? "" : "${var.environment}-" }
  }
  tags = var.tags
}

output "lambda_function_arns" { value = { guard = aws_lambda_function.guard.arn } }
output "lambda_function_names" { value = { guard = aws_lambda_function.guard.function_name } }
