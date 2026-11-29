provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      Project   = "ecs-fargate-private-service"
      ManagedBy = "terraform"
    }
  }
}
