variable "aws_region" {
  type    = string
  default = "eu-north-1"
}

variable "image_tag" {
  type = string
}

variable "fail_healthcheck" {
  type    = bool
  default = false
}

variable "allowed_cidrs" {
  type    = list(string)
  default = ["0.0.0.0/0"]
}
