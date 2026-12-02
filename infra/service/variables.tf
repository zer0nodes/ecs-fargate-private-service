variable "aws_region" {
  type    = string
  default = "eu-north-1"
}

variable "allowed_cidrs" {
  type    = list(string)
  default = ["0.0.0.0/0"]
}
