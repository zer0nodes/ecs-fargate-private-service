output "private_subnet_ids" {
  value = local.private_subnet_ids
}

output "task_security_group_id" {
  value = aws_security_group.task.id
}
