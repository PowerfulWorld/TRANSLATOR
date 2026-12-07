terraform {
  required_version = ">= 1.7.0"

  required_providers {
    local = {
      source  = "hashicorp/local"
      version = "~> 2.5"
    }
  }

  # ============================================================================
  # ШАГ НА БУДУЩЕЕ (после развёртывания MinIO на k8s-infra-01):
  # Раскомментируй этот блок и выполни `terraform init -migrate-state`, чтобы
  # перенести локальный terraform.tfstate в S3-бакет MinIO!
  # ============================================================================
  # backend "s3" {
  #   bucket = "terraform-state"
  #   key    = "k8s-lab/terraform.tfstate"
  #   region = "us-east-1"
  #
  #   endpoints = {
  #     s3 = "http://192.168.92.85:9000" # VIP MinIO от MetalLB
  #   }
  #   skip_credentials_validation = true
  #   skip_metadata_api_check     = true
  #   skip_requesting_account_id  = true
  #   skip_region_validation      = true
  #   use_path_style              = true
  #   use_lockfile                = true # Встроенная S3-блокировка state (Terraform 1.10+)
  # }
}

locals {
  all_nodes = merge(var.k8s_nodes, var.devops_nodes)

  cp_hosts    = [for name, n in var.k8s_nodes : "${name} ansible_host=${n.ip} node_ip=${n.ip} k8s_role=${n.role}" if n.role == "control-plane"]
  infra_hosts = [for name, n in var.k8s_nodes : "${name} ansible_host=${n.ip} node_ip=${n.ip} k8s_role=${n.role}" if n.role == "infra"]
  app_hosts   = [for name, n in var.k8s_nodes : "${name} ansible_host=${n.ip} node_ip=${n.ip} k8s_role=${n.role}" if n.role == "app"]
  devops_list = [for name, n in var.devops_nodes : "${name} ansible_host=${n.ip} node_ip=${n.ip}" if n.role == "devops"]
  mgmt_list   = [for name, n in var.devops_nodes : "${name} ansible_host=${n.ip} node_ip=${n.ip} ansible_connection=local" if n.role == "mgmt"]
}

# 1. Генерируем Ansible inventory напрямую из декларативного описания в Terraform
resource "local_file" "ansible_inventory" {
  filename = "${path.module}/../ansible/inventory.ini"
  content = join("\n", flatten([
    "[k8s_control_plane]",
    local.cp_hosts,
    "",
    "[k8s_infra_workers]",
    local.infra_hosts,
    "",
    "[k8s_app_workers]",
    local.app_hosts,
    "",
    "[k8s_cluster:children]",
    "k8s_control_plane",
    "k8s_infra_workers",
    "k8s_app_workers",
    "",
    "[devops_hosts]",
    local.devops_list,
    "",
    "[mgmt_hosts]",
    local.mgmt_list,
    "",
    "[all:vars]",
    "ansible_user=${var.ssh_user}",
    "ansible_become=true",
    "ansible_python_interpreter=/usr/bin/python3",
    ""
  ]))
}

# 2. Генерируем общие переменные для Ansible (подсети, VIP, версия Kubernetes) через yamlencode
resource "local_file" "ansible_group_vars" {
  filename = "${path.module}/../ansible/group_vars/all.yml"
  content = "---\n${yamlencode({
    lab_subnet        = var.lab_subnet
    lab_gateway       = var.lab_gateway
    pod_cidr          = var.pod_cidr
    service_cidr      = var.service_cidr
    k8s_minor_version = var.k8s_minor_version
    metallb_pool      = var.metallb_pool
    cluster_nodes = [
      for name in sort(keys(local.all_nodes)) : {
        name = name
        ip   = local.all_nodes[name].ip
        role = local.all_nodes[name].role
      }
    ]
  })}"
}
