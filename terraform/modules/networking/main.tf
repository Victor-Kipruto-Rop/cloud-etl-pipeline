variable "environment" { type = string }
variable "tags" { type = map(string) }
variable "availability_zones" { type = list(string) }
variable "vpc_cidr" { type = string }

resource "aws_vpc" "etl" {
  cidr_block           = var.vpc_cidr
  enable_dns_support   = true
  enable_dns_hostnames = true
  tags                 = merge(var.tags, { Name = "etl-${var.environment}" })
}
resource "aws_internet_gateway" "gateway" {
  vpc_id = aws_vpc.etl.id
  tags   = var.tags
}
resource "aws_route_table" "public" {
  vpc_id = aws_vpc.etl.id
  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.gateway.id
  }
  tags = var.tags
}
resource "aws_subnet" "public" {
  count                   = 2
  vpc_id                  = aws_vpc.etl.id
  cidr_block              = cidrsubnet(var.vpc_cidr, 4, count.index + 0)
  availability_zone       = var.availability_zones[count.index]
  map_public_ip_on_launch = false
  tags                    = merge(var.tags, { Name = "etl-${var.environment}-public-${count.index}" })
}
resource "aws_route_table_association" "public" {
  count          = 2
  subnet_id      = aws_subnet.public[count.index].id
  route_table_id = aws_route_table.public.id
}
resource "aws_subnet" "private" {
  count                   = 2
  vpc_id                  = aws_vpc.etl.id
  cidr_block              = cidrsubnet(var.vpc_cidr, 4, count.index + 2)
  availability_zone       = var.availability_zones[count.index]
  map_public_ip_on_launch = false
  tags                    = merge(var.tags, { Name = "etl-${var.environment}-private-${count.index}" })
}
resource "aws_route_table_association" "private" {
  count          = 2
  subnet_id      = aws_subnet.private[count.index].id
  route_table_id = aws_route_table.private[count.index].id
}
resource "aws_eip" "nat" {
  count  = 2
  domain = "vpc"
  tags   = var.tags
}
resource "aws_nat_gateway" "nat" {
  count         = 2
  allocation_id = aws_eip.nat[count.index].id
  subnet_id     = aws_subnet.public[count.index].id
  depends_on    = [aws_internet_gateway.gateway]
  tags          = var.tags
}
resource "aws_route_table" "private" {
  count  = 2
  vpc_id = aws_vpc.etl.id
  route {
    cidr_block     = "0.0.0.0/0"
    nat_gateway_id = aws_nat_gateway.nat[count.index].id
  }
  tags = var.tags
}
resource "aws_security_group" "service" {
  for_each = toset(["redshift", "lambda", "mwaa", "sagemaker"])
  name     = "etl-${var.environment}-${each.key}"
  vpc_id   = aws_vpc.etl.id
  tags     = var.tags
}
resource "aws_security_group_rule" "egress" {
  for_each          = aws_security_group.service
  type              = "egress"
  from_port         = 0
  to_port           = 0
  protocol          = "-1"
  cidr_blocks       = ["0.0.0.0/0"]
  security_group_id = each.value.id
}
resource "aws_security_group_rule" "self" {
  for_each          = toset(["mwaa", "sagemaker"])
  type              = "ingress"
  protocol          = "-1"
  from_port         = 0
  to_port           = 0
  self              = true
  security_group_id = aws_security_group.service[each.key].id
}
resource "aws_security_group_rule" "warehouse" {
  for_each                 = toset(["mwaa", "lambda"])
  type                     = "ingress"
  protocol                 = "tcp"
  from_port                = 5439
  to_port                  = 5439
  source_security_group_id = aws_security_group.service[each.key].id
  security_group_id        = aws_security_group.service["redshift"].id
}

output "vpc_id" { value = aws_vpc.etl.id }
output "private_subnet_ids" { value = aws_subnet.private[*].id }
output "public_subnet_ids" { value = aws_subnet.public[*].id }
output "redshift_security_group_id" { value = aws_security_group.service["redshift"].id }
output "lambda_security_group_id" { value = aws_security_group.service["lambda"].id }
output "mwaa_security_group_id" { value = aws_security_group.service["mwaa"].id }
output "sagemaker_security_group_id" { value = aws_security_group.service["sagemaker"].id }
