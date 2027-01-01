variable "environment" { type = string }
variable "tags" { type = map(string) }
variable "vpc_id" { type = string }
variable "subnet_ids" { type = list(string) }
variable "security_group_ids" { type = list(string) }
variable "cluster_identifier" { type = string }
variable "database_name" { type = string }
variable "master_username" { type = string }
variable "node_type" { type = string }
variable "number_of_nodes" { type = number }
variable "iam_roles" { type = list(string) }

resource "aws_redshift_subnet_group" "private" {
  name       = "etl-${var.environment}-private"
  subnet_ids = var.subnet_ids
  tags       = var.tags
}
resource "aws_redshift_cluster" "warehouse" {
  cluster_identifier                  = var.cluster_identifier
  database_name                       = var.database_name
  master_username                     = var.master_username
  manage_master_password              = true
  cluster_type                        = var.number_of_nodes == 1 ? "single-node" : "multi-node"
  number_of_nodes                     = var.number_of_nodes
  node_type                           = var.node_type
  cluster_subnet_group_name           = aws_redshift_subnet_group.private.name
  vpc_security_group_ids              = var.security_group_ids
  iam_roles                           = var.iam_roles
  publicly_accessible                 = false
  encrypted                           = true
  enhanced_vpc_routing                = true
  automated_snapshot_retention_period = 7
  skip_final_snapshot                 = false
  final_snapshot_identifier           = "${var.cluster_identifier}-final"
  lifecycle { prevent_destroy = true }
  tags = var.tags
}

output "cluster_endpoint" { value = aws_redshift_cluster.warehouse.endpoint }
output "cluster_id" { value = aws_redshift_cluster.warehouse.cluster_identifier }
output "database_name" { value = aws_redshift_cluster.warehouse.database_name }
