variable "vsphere_server" { type = string }
variable "vsphere_user" { type = string }
variable "vsphere_password" {
  type      = string
  sensitive = true
}
variable "vsphere_insecure" {
  type    = bool
  default = true
}

variable "vsphere_datacenter" { type = string }
variable "vsphere_cluster" { type = string }
variable "vsphere_datastore" { type = string }
variable "vsphere_network" { type = string }
variable "vsphere_folder" {
  type    = string
  default = "AI-Platform"
}
variable "ubuntu_template_name" {
  type    = string
  default = "ubuntu-26.04-cloudimg-template"
}

variable "ssh_user" {
  type    = string
  default = "opsadmin"
}
variable "ssh_public_key" {
  type        = string
  description = "Your SSH public key (~/.ssh/id_ed25519.pub)"
}

variable "node_cidr" {
  type    = string
  default = "10.50.10.0/24"
}
variable "gateway_ip" { type = string }
variable "dns_servers" {
  type    = list(string)
  default = ["10.50.1.10", "10.50.1.11"]
}

variable "create_mgmt_vm" {
  type    = bool
  default = true
}
variable "mgmt_ip_offset" {
  type    = number
  default = 10
}

variable "control_plane_count" {
  type    = number
  default = 1 # Поставь 3 для отказоустойчивого HA etcd
}
variable "cp_ip_start" {
  type    = number
  default = 21
}
variable "cp_vcpus" {
  type    = number
  default = 4
}
variable "cp_memory_mb" {
  type    = number
  default = 8192
}
variable "cp_disk_gb" {
  type    = number
  default = 80
}

variable "cpu_worker_count" {
  type    = number
  default = 1 # Infra/Data/Monitoring VM (PostgreSQL, MinIO, Prometheus/Grafana/Loki, ArgoCD)
}
variable "cpu_ip_start" {
  type    = number
  default = 31
}
variable "cpu_worker_vcpus" {
  type    = number
  default = 8
}
variable "cpu_worker_memory_mb" {
  type    = number
  default = 24576
}
variable "cpu_worker_disk_gb" {
  type    = number
  default = 250
}
