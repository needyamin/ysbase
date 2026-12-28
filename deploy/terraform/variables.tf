variable "cluster_name" {
  type    = string
  default = "ysbase-prod"
}

variable "vpc_cidr" {
  type    = string
  default = "10.10.0.0/16"
}

variable "node_count" {
  type    = number
  default = 9
}

variable "instance_type" {
  type    = string
  default = "i4i.4xlarge"
}

variable "nvme_volume_gb" {
  type    = number
  default = 4000
}

variable "ami_id" {
  type = string
}

variable "subnet_ids" {
  type = list(string)
}

variable "backup_worm_retention_days" {
  type    = number
  default = 365
}
