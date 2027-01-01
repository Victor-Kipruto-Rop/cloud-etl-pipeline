variable "environment" { type = string }
variable "tags" { type = map(string) }
variable "streams" { type = map(object({ shard_count = number, retention_period = number })) }

resource "aws_kinesis_stream" "events" {
  for_each            = var.streams
  name                = "etl-${var.environment}-${each.key}"
  shard_count         = each.value.shard_count
  retention_period    = each.value.retention_period
  encryption_type     = "KMS"
  kms_key_id          = "alias/aws/kinesis"
  shard_level_metrics = ["IncomingRecords", "WriteProvisionedThroughputExceeded"]
  tags                = var.tags
}

output "stream_arns" { value = { for k, v in aws_kinesis_stream.events : k => v.arn } }
