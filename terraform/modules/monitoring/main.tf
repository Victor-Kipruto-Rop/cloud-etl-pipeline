variable "environment" { type = string }
variable "tags" { type = map(string) }
variable "sns_topic_arn" { type = string }
variable "glue_jobs" { type = map(string) }
variable "lambda_functions" { type = map(string) }
variable "redshift_cluster" { type = string }
variable "step_functions" { type = map(string) }

data "aws_region" "current" {}
locals {
  metrics = merge(
    { for k, v in var.lambda_functions : "lambda-${k}" => { ns = "AWS/Lambda", metric = "Errors", dims = { FunctionName = v } } },
    { for k, v in var.step_functions : "states-${k}" => { ns = "AWS/States", metric = "ExecutionsFailed", dims = { StateMachineArn = v } } },
    { for k, v in var.glue_jobs : "glue-${k}" => { ns = "Glue", metric = "glue.driver.aggregate.numFailedTasks", dims = { JobName = v, JobRunId = "ALL", Type = "count" } } },
    { warehouse = { ns = "AWS/Redshift", metric = "HealthStatus", dims = { ClusterIdentifier = var.redshift_cluster } } }
  )
}
resource "aws_cloudwatch_metric_alarm" "failure" {
  for_each            = local.metrics
  alarm_name          = "etl-${var.environment}-${each.key}"
  namespace           = each.value.ns
  metric_name         = each.value.metric
  dimensions          = each.value.dims
  statistic           = each.key == "warehouse" ? "Minimum" : "Sum"
  period              = 300
  evaluation_periods  = 1
  comparison_operator = each.key == "warehouse" ? "LessThanThreshold" : "GreaterThanOrEqualToThreshold"
  threshold           = 1
  treat_missing_data  = "notBreaching"
  alarm_actions       = [var.sns_topic_arn]
  tags                = var.tags
}
resource "aws_cloudwatch_dashboard" "etl" {
  dashboard_name = "etl-${var.environment}"
  dashboard_body = jsonencode({
    widgets = [for key, alarm in aws_cloudwatch_metric_alarm.failure : {
      type = "metric", width = 12, height = 6, properties = { region = data.aws_region.current.name, title = key, annotations = { alarms = [alarm.arn] } }
    }]
  })
}

output "sns_topic_arn" { value = var.sns_topic_arn }
output "dashboard_names" { value = [aws_cloudwatch_dashboard.etl.dashboard_name] }
