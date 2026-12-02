data "aws_availability_zones" "available" {
  state = "available"
}

locals {
  zones = slice(data.aws_availability_zones.available.names, 0, 2)

  subnets = {
    "public-a"  = { cidr = "10.20.0.0/24", zone = 0, public = true }
    "public-b"  = { cidr = "10.20.1.0/24", zone = 1, public = true }
    "private-a" = { cidr = "10.20.10.0/24", zone = 0, public = false }
    "private-b" = { cidr = "10.20.11.0/24", zone = 1, public = false }
  }

  private_subnet_ids = [for name, subnet in aws_subnet.this : subnet.id if !local.subnets[name].public]
}

resource "aws_vpc" "main" {
  cidr_block           = "10.20.0.0/16"
  enable_dns_support   = true
  enable_dns_hostnames = true

  tags = {
    Name = "ecs-fargate-private-service"
  }
}

resource "aws_subnet" "this" {
  for_each = local.subnets

  vpc_id            = aws_vpc.main.id
  cidr_block        = each.value.cidr
  availability_zone = local.zones[each.value.zone]

  tags = {
    Name = each.key
  }
}

resource "aws_internet_gateway" "main" {
  vpc_id = aws_vpc.main.id

  tags = {
    Name = "ecs-fargate-private-service"
  }
}

resource "aws_route_table" "public" {
  vpc_id = aws_vpc.main.id

  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.main.id
  }

  tags = {
    Name = "public"
  }
}

resource "aws_route_table" "private" {
  vpc_id = aws_vpc.main.id

  tags = {
    Name = "private"
  }
}

resource "aws_route_table_association" "this" {
  for_each = aws_subnet.this

  subnet_id      = each.value.id
  route_table_id = local.subnets[each.key].public ? aws_route_table.public.id : aws_route_table.private.id
}
