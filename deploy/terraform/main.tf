terraform {
  required_version = ">= 1.5.0"
}

resource "aws_vpc" "ysbase" {
  cidr_block           = var.vpc_cidr
  enable_dns_hostnames = true
  tags                 = { Name = "${var.cluster_name}-vpc" }
}

resource "aws_security_group" "ysbase_mesh" {
  name   = "${var.cluster_name}-mesh"
  vpc_id = aws_vpc.ysbase.id

  ingress {
    description = "pgwire v3 client traffic"
    from_port   = 5432
    to_port     = 5432
    protocol    = "tcp"
    cidr_blocks = [var.vpc_cidr]
  }

  ingress {
    description = "Private Raft RPC mesh"
    from_port   = 7000
    to_port     = 7000
    protocol    = "tcp"
    self        = true
  }

  ingress {
    description = "Prometheus scrape / readiness"
    from_port   = 9090
    to_port     = 9090
    protocol    = "tcp"
    cidr_blocks = [var.vpc_cidr]
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_s3_bucket" "worm_backups" {
  bucket              = "${var.cluster_name}-worm-backups"
  object_lock_enabled = true
}

resource "aws_s3_bucket_object_lock_configuration" "worm_policy" {
  bucket = aws_s3_bucket.worm_backups.id
  rule {
    default_retention {
      mode = "COMPLIANCE"
      days = var.backup_worm_retention_days
    }
  }
}

resource "aws_instance" "ysbase_node" {
  count         = var.node_count
  ami           = var.ami_id
  instance_type = var.instance_type
  subnet_id     = var.subnet_ids[count.index % length(var.subnet_ids)]
  vpc_security_group_ids = [aws_security_group.ysbase_mesh.id]

  root_block_device {
    volume_type = "gp3"
    volume_size = var.nvme_volume_gb
    encrypted   = true
  }

  tags = {
    Name    = "${var.cluster_name}-n${count.index + 1}"
    Cluster = var.cluster_name
    AZIndex = tostring(count.index % length(var.subnet_ids))
  }
}
