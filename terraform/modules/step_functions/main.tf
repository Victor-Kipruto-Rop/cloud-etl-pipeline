variable "environment" { type = string }
variable "tags" { type = map(string) }
variable "step_functions_role" { type = string }
variable "glue_jobs" { type = map(string) }
variable "lambda_functions" { type = map(string) }
variable "domains" { type = list(string) }

resource "aws_sfn_state_machine" "etl" {
  for_each = toset(var.domains)
  name     = "etl-${var.environment}-${each.key}"
  role_arn = var.step_functions_role
  definition = jsonencode({
    StartAt = "Prepare", TimeoutSeconds = 7800,
    States = {
      Prepare   = { Type = "Task", Resource = var.lambda_functions["guard"], Parameters = { op = "prepare", domain = each.key, "date.$" = "$.date" }, Next = "Transform" }
      Transform = { Type = "Task", Resource = "arn:aws:states:::glue:startJobRun.sync", Parameters = { JobName = var.glue_jobs[each.key], "Arguments.$" = "$.args" }, ResultPath = null, Next = "Crawl" }
      Crawl     = { Type = "Task", Resource = var.lambda_functions["guard"], Parameters = { op = "crawl", domain = each.key, "date.$" = "$.date" }, Next = "Pause" }
      Pause     = { Type = "Wait", Seconds = 20, Next = "Poll" }
      Poll      = { Type = "Task", Resource = var.lambda_functions["guard"], Parameters = { op = "poll", domain = each.key, "date.$" = "$.date", "start.$" = "$.start" }, Next = "Check" }
      Check     = { Type = "Choice", Choices = [{ Variable = "$.done", BooleanEquals = true, Next = "Complete" }], Default = "Pause" }
      Complete  = { Type = "Succeed" }
    }
  })
  tags = var.tags
}

output "state_machine_arns" { value = { for k, v in aws_sfn_state_machine.etl : k => v.arn } }
