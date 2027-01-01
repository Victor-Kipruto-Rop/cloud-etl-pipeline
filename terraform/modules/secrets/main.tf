variable "environment" { type = string }
variable "tags" { type = map(string) }

# Secret contents are provisioned separately and never written into Terraform state.
resource "aws_secretsmanager_secret" "kaggle" {
  name                    = "cloud-etl/${var.environment}/kaggle"
  recovery_window_in_days = 30
  tags                    = var.tags
  lifecycle { prevent_destroy = true }
}

output "kaggle_arn" { value = aws_secretsmanager_secret.kaggle.arn }
