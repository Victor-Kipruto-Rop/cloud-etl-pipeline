# Only mocked plans. No apply run and no real AWS identities.
mock_provider "aws" {
  mock_data "aws_region" {
    defaults = { name = "us-east-1" }
  }
  mock_data "aws_availability_zones" {
    defaults = { names = ["us-east-1a", "us-east-1b"] }
  }
}
mock_provider "archive" {}

variables {
  environment      = "dev"
  aws_account_id   = "123456789012"
  alert_topic_arn  = "arn:aws:sns:us-east-1:123456789012:alerts"
  glue_release     = "glue/releases/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  processing_image = "123456789012.dkr.ecr.us-east-1.amazonaws.com/features@sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
}
run "development" {
  command = plan
  assert {
    condition     = length(output.glue_job_names) == 5 && output.glue_job_names["sports"] == "dev-sports-transform-job"
    error_message = "The dev job contract is incomplete."
  }
  assert {
    condition     = length(output.glue_crawler_names) == 5 && length(output.step_function_arns) == 5
    error_message = "Expected a crawler and state machine per domain."
  }
}
run "production_names" {
  command = plan
  variables { environment = "prod" }
  assert {
    condition     = output.glue_job_names["ecommerce"] == "ecommerce-transform-job" && output.glue_crawler_names["climate"] == "climate-crawler"
    error_message = "Preserve existing production names."
  }
}
run "reject_unknown_domain" {
  command = plan
  variables { domains = ["unknown"] }
  expect_failures = [var.domains]
}
