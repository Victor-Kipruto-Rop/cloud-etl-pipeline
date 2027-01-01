variable "account_id" { type = string }
variable "domains" { type = list(string) }
variable "catalog" { type = string }
variable "environment" { type = string }
variable "tags" { type = map(string) }
variable "data_bucket" { type = string }
variable "scripts_bucket" { type = string }
variable "logs_bucket" { type = string }

data "aws_region" "current" {}
locals {
  region  = data.aws_region.current.name
  account = var.account_id
  services = {
    glue           = ["glue.amazonaws.com"]
    lambda         = ["lambda.amazonaws.com"]
    redshift       = ["redshift.amazonaws.com"]
    mwaa           = ["airflow.amazonaws.com", "airflow-env.amazonaws.com"]
    step_functions = ["states.amazonaws.com"]
    sagemaker      = ["sagemaker.amazonaws.com"]
  }
  data    = "arn:aws:s3:::${var.data_bucket}"
  scripts = "arn:aws:s3:::${var.scripts_bucket}"
  glue    = "arn:aws:glue:${local.region}:${local.account}"
  prefix  = var.environment == "prod" ? "" : "${var.environment}-"
  logs    = { Effect = "Allow", Action = ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents", "logs:GetLogEvents", "logs:GetLogRecord", "logs:GetLogGroupFields", "logs:GetQueryResults"], Resource = "arn:aws:logs:${local.region}:${local.account}:log-group:*" }
  eni     = { Effect = "Allow", Action = ["ec2:CreateNetworkInterface", "ec2:DeleteNetworkInterface", "ec2:DescribeNetworkInterfaces", "ec2:DescribeSecurityGroups", "ec2:DescribeSubnets", "ec2:DescribeVpcs", "ec2:CreateNetworkInterfacePermission", "ec2:DeleteNetworkInterfacePermission", "ec2:AssignPrivateIpAddresses", "ec2:UnassignPrivateIpAddresses"], Resource = "*" }
  list    = { Effect = "Allow", Action = ["s3:ListBucket", "s3:GetBucketLocation"], Resource = [local.data, local.scripts] }
  read    = { Effect = "Allow", Action = ["s3:GetObject", "s3:GetObjectVersion"], Resource = ["${local.data}/processed/*"] }
  statements = {
    glue = [local.list, local.read, local.logs,
      { Effect = "Allow", Action = ["s3:GetObject"], Resource = ["${local.data}/raw/*", "${local.data}/temporary/*", "${local.scripts}/glue/releases/*"] },
      { Effect = "Allow", Action = ["s3:PutObject", "s3:AbortMultipartUpload", "s3:DeleteObject"], Resource = ["${local.data}/processed/*", "${local.data}/temporary/*"] },
      { Effect = "Allow", Action = ["glue:GetDatabase*", "glue:GetTable*", "glue:CreateTable", "glue:UpdateTable", "glue:GetPartition*", "glue:BatchGetPartition", "glue:BatchCreatePartition", "glue:BatchUpdatePartition", "glue:CreatePartition", "glue:UpdatePartition"], Resource = ["${local.glue}:catalog", "${local.glue}:database/${var.catalog}", "${local.glue}:table/${var.catalog}/*"] },
    { Effect = "Allow", Action = ["cloudwatch:PutMetricData", "logs:AssociateKmsKey"], Resource = "*" }]
    lambda = [local.list, local.logs, local.eni,
    { Effect = "Allow", Action = ["glue:StartCrawler", "glue:GetCrawler", "glue:ListCrawls"], Resource = [for d in var.domains : "${local.glue}:crawler/${local.prefix}${d}-crawler"] }]
    redshift = [local.list, local.read]
    step_functions = [
      { Effect = "Allow", Action = ["glue:StartJobRun", "glue:GetJobRun", "glue:GetJobRuns", "glue:BatchStopJobRun"], Resource = [for d in var.domains : "${local.glue}:job/${local.prefix}${d}-transform-job"] },
    { Effect = "Allow", Action = ["lambda:InvokeFunction"], Resource = "arn:aws:lambda:${local.region}:${local.account}:function:etl-${var.environment}-guard" }]
    mwaa = [local.logs,
      { Effect = "Allow", Action = ["s3:GetObject*", "s3:GetBucket*", "s3:List*"], Resource = [local.scripts, "${local.scripts}/*"] },
      { Effect = "Allow", Action = ["airflow:PublishMetrics"], Resource = "arn:aws:airflow:${local.region}:${local.account}:environment/*" },
      { Effect = "Allow", Action = ["cloudwatch:PutMetricData", "logs:DescribeLogGroups"], Resource = "*" },
      { Effect = "Allow", Action = ["sqs:ChangeMessageVisibility", "sqs:DeleteMessage", "sqs:GetQueueAttributes", "sqs:GetQueueUrl", "sqs:ReceiveMessage", "sqs:SendMessage"], Resource = "arn:aws:sqs:${local.region}:*:airflow-celery-*" },
      { Effect = "Allow", Action = ["kms:Decrypt", "kms:DescribeKey", "kms:GenerateDataKey*", "kms:Encrypt"], Resource = "*", Condition = { StringEquals = { "kms:ViaService" = "sqs.${local.region}.amazonaws.com" } } },
    { Effect = "Allow", Action = ["states:StartExecution"], Resource = "arn:aws:states:${local.region}:${local.account}:stateMachine:etl-${var.environment}-*" }]
    sagemaker = [local.list, local.logs, local.eni,
      { Effect = "Allow", Action = ["s3:GetObject"], Resource = "${local.data}/processed/healthcare/*" },
      { Effect = "Allow", Action = ["s3:PutObject"], Resource = "${local.data}/features/healthcare/*" },
      { Effect = "Allow", Action = ["sagemaker:CreateProcessingJob", "sagemaker:DescribeProcessingJob", "sagemaker:StopProcessingJob", "sagemaker:AddTags"], Resource = "arn:aws:sagemaker:${local.region}:${local.account}:processing-job/*" },
      { Effect = "Allow", Action = ["iam:PassRole"], Resource = aws_iam_role.service["sagemaker"].arn, Condition = { StringEquals = { "iam:PassedToService" = "sagemaker.amazonaws.com" } } },
      { Effect = "Allow", Action = ["ecr:GetAuthorizationToken"], Resource = "*" },
    { Effect = "Allow", Action = ["ecr:BatchCheckLayerAvailability", "ecr:GetDownloadUrlForLayer", "ecr:BatchGetImage"], Resource = "arn:aws:ecr:${local.region}:${local.account}:repository/*" }]
  }
}
resource "aws_iam_role" "service" {
  for_each           = local.services
  name               = "cloud-etl-${var.environment}-${each.key}"
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = each.value } }] })
  tags               = var.tags
}
resource "aws_iam_role_policy" "service" {
  for_each = local.services
  name     = "service"
  role     = aws_iam_role.service[each.key].id
  policy   = jsonencode({ Version = "2012-10-17", Statement = local.statements[each.key] })
}

output "glue_service_role_arn" { value = aws_iam_role.service["glue"].arn }
output "redshift_role_arn" { value = aws_iam_role.service["redshift"].arn }
output "lambda_role_arn" { value = aws_iam_role.service["lambda"].arn }
output "step_functions_role_arn" { value = aws_iam_role.service["step_functions"].arn }
output "mwaa_execution_role_arn" { value = aws_iam_role.service["mwaa"].arn }
output "sagemaker_role_arn" { value = aws_iam_role.service["sagemaker"].arn }
