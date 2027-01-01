variable "environment" { type = string }
variable "tags" { type = map(string) }
variable "vpc_id" { type = string }
variable "subnet_ids" { type = list(string) }
variable "security_group_ids" { type = list(string) }
variable "sagemaker_role_arn" { type = string }
variable "data_bucket" { type = string }
variable "image_uri" { type = string }

# The approved private processing image reads /opt/ml/processing/input
# and writes validated features into /opt/ml/processing/output.
resource "aws_sagemaker_pipeline" "features" {
  pipeline_name         = "etl-${var.environment}-healthcare-features"
  pipeline_display_name = "Healthcare features"
  role_arn              = var.sagemaker_role_arn
  pipeline_definition = jsonencode({
    Version    = "2020-12-01"
    Parameters = [{ Name = "DataDate", Type = "String" }]
    Steps = [{
      Name = "BuildFeatures", Type = "Processing",
      Arguments = {
        RoleArn             = var.sagemaker_role_arn
        AppSpecification    = { ImageUri = var.image_uri }
        ProcessingResources = { ClusterConfig = { InstanceCount = 1, InstanceType = "ml.m5.large", VolumeSizeInGB = 30 } }
        NetworkConfig       = { EnableNetworkIsolation = true, EnableInterContainerTrafficEncryption = true, VpcConfig = { Subnets = var.subnet_ids, SecurityGroupIds = var.security_group_ids } }
        StoppingCondition   = { MaxRuntimeInSeconds = 3600 }
        ProcessingInputs = [{ InputName = "diagnoses", S3Input = {
          S3Uri     = { "Std:Join" = { On = "/", Values = ["s3://${var.data_bucket}/processed/healthcare", { Get = "Parameters.DataDate" }, "fact_diagnoses"] } }
          LocalPath = "/opt/ml/processing/input", S3DataType = "S3Prefix", S3InputMode = "File"
        } }]
        ProcessingOutputConfig = { Outputs = [{ OutputName = "features", S3Output = {
          S3Uri     = { "Std:Join" = { On = "/", Values = ["s3://${var.data_bucket}/features/healthcare", { Get = "Execution.PipelineExecutionId" }] } }
          LocalPath = "/opt/ml/processing/output", S3UploadMode = "EndOfJob"
        } }] }
      }
    }]
  })
  tags = var.tags
}

output "execution_role_arn" { value = var.sagemaker_role_arn }
output "pipeline_arn" { value = aws_sagemaker_pipeline.features.arn }
