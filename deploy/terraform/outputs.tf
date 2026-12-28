output "node_private_ips" {
  value = aws_instance.ysbase_node[*].private_ip
}

output "worm_backup_bucket" {
  value = aws_s3_bucket.worm_backups.id
}

output "mesh_security_group_id" {
  value = aws_security_group.ysbase_mesh.id
}
