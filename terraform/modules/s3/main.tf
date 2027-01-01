variable "environment" { type = string }
variable "tags" { type = map(string) }
variable "account_id" { type = string }
variable "data_bucket" { type = string }
variable "logs_bucket" { type = string }
variable "scripts_bucket" { type = string }

resource "aws_s3_bucket" "store" {
  for_each      = { data = var.data_bucket, scripts = var.scripts_bucket, logs = var.logs_bucket }
  bucket        = each.value
  force_destroy = false
  tags          = var.tags
  lifecycle {
    prevent_destroy = true
    precondition {
      condition     = endswith(each.value, var.account_id)
      error_message = "Bucket must be scoped to this account."
    }
  }
}
resource "aws_s3_bucket_versioning" "enabled" {
  for_each = aws_s3_bucket.store
  bucket   = each.value.id
  versioning_configuration { status = "Enabled" }
}
resource "aws_s3_bucket_public_access_block" "block" {
  for_each                = aws_s3_bucket.store
  bucket                  = each.value.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}
resource "aws_s3_bucket_ownership_controls" "private" {
  for_each = aws_s3_bucket.store
  bucket   = each.value.id
  rule { object_ownership = "BucketOwnerEnforced" }
}
resource "aws_s3_bucket_server_side_encryption_configuration" "encrypted" {
  for_each = aws_s3_bucket.store
  bucket   = each.value.id
  rule {
    apply_server_side_encryption_by_default { sse_algorithm = "AES256" }
  }
}
resource "aws_s3_bucket_policy" "tls" {
  for_each = aws_s3_bucket.store
  bucket   = each.value.id
  policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Effect    = "Deny", Principal = "*", Action = "s3:*", Resource = [each.value.arn, "${each.value.arn}/*"],
    Condition = { Bool = { "aws:SecureTransport" = "false" } }
  }] })
}

output "data_bucket_name" { value = aws_s3_bucket.store["data"].bucket }
output "scripts_bucket_name" { value = aws_s3_bucket.store["scripts"].bucket }
output "logs_bucket_name" { value = aws_s3_bucket.store["logs"].bucket }
