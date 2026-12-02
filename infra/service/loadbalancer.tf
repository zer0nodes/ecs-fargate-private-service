resource "aws_lb" "main" {
  name            = "shortener"
  security_groups = [aws_security_group.alb.id]
  subnets         = [for name, subnet in aws_subnet.this : subnet.id if local.subnets[name].public]
}

resource "aws_lb_target_group" "app" {
  name                 = "shortener"
  vpc_id               = aws_vpc.main.id
  target_type          = "ip"
  protocol             = "HTTP"
  port                 = 8080
  deregistration_delay = 30

  health_check {
    path                = "/health"
    interval            = 10
    healthy_threshold   = 2
    unhealthy_threshold = 3
  }
}

resource "aws_lb_listener" "http" {
  load_balancer_arn = aws_lb.main.arn
  protocol          = "HTTP"
  port              = 80

  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.app.arn
  }
}
