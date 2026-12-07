terraform {
  required_version = ">= 1.7.0"
  required_providers {
    vsphere = {
      source  = "hashicorp/vsphere"
      version = "~> 2.10"
    }
    local = {
      source  = "hashicorp/local"
      version = "~> 2.5"
    }
  }

  # После поднятия MinIO переключишь state в S3:
  # backend "s3" {
  #   bucket   = "terraform-state"
  #   key      = "vsphere-k8s/terraform.tfstate"
  #   region   = "us-east-1"
  #   endpoints = { s3 = "http://10.50.10.31:9000" }
  #   skip_credentials_validation = true
  #   skip_metadata_api_check     = true
  #   skip_requesting_account_id  = true
  #   skip_region_validation      = true
  #   use_path_style              = true
  #   use_lockfile                = true
  # }
}

provider "vsphere" {
  user                 = var.vsphere_user
  password             = var.vsphere_password
  vsphere_server       = var.vsphere_server
  allow_unverified_ssl = var.vsphere_insecure
}

data "vsphere_datacenter" "dc" {
  name = var.vsphere_datacenter
}

data "vsphere_compute_cluster" "cluster" {
  name          = var.vsphere_cluster
  datacenter_id = data.vsphere_datacenter.dc.id
}

data "vsphere_datastore" "datastore" {
  name          = var.vsphere_datastore
  datacenter_id = data.vsphere_datacenter.dc.id
}

data "vsphere_network" "network" {
  name          = var.vsphere_network
  datacenter_id = data.vsphere_datacenter.dc.id
}

data "vsphere_virtual_machine" "ubuntu_template" {
  name          = var.ubuntu_template_name
  datacenter_id = data.vsphere_datacenter.dc.id
}

locals {
  prefix_len = tonumber(split("/", var.node_cidr)[1])

  control_plane_nodes = {
    for i in range(var.control_plane_count) :
    "k8s-cp-${format("%02d", i + 1)}" => {
      ip     = cidrhost(var.node_cidr, var.cp_ip_start + i)
      vcpus  = var.cp_vcpus
      mem_mb = var.cp_memory_mb
      disk   = var.cp_disk_gb
      role   = "control-plane"
    }
  }

  infra_worker_nodes = {
    for i in range(var.cpu_worker_count) :
    "k8s-infra-${format("%02d", i + 1)}" => {
      ip     = cidrhost(var.node_cidr, var.cpu_ip_start + i)
      vcpus  = var.cpu_worker_vcpus
      mem_mb = var.cpu_worker_memory_mb
      disk   = var.cpu_worker_disk_gb
      role   = "infra"
    }
  }

  mgmt_nodes = var.create_mgmt_vm ? {
    "mgmt-01" = {
      ip     = cidrhost(var.node_cidr, var.mgmt_ip_offset)
      vcpus  = 2
      mem_mb = 4096
      disk   = 40
      role   = "mgmt"
    }
  } : {}

  all_vms = merge(local.mgmt_nodes, local.control_plane_nodes, local.infra_worker_nodes)
}

# Создание всех ВМ на VMware vSphere через официальный cloud-init (guestinfo.userdata/metadata).
# Это не требует Perl внутри Ubuntu-шаблона и сразу настраивает static IP, SSH-ключ и отключает swap.
resource "vsphere_virtual_machine" "k8s_vms" {
  for_each = local.all_vms

  name             = each.key
  resource_pool_id = data.vsphere_compute_cluster.cluster.resource_pool_id
  datastore_id     = data.vsphere_datastore.datastore.id
  folder           = var.vsphere_folder

  num_cpus         = each.value.vcpus
  memory           = each.value.mem_mb
  guest_id         = data.vsphere_virtual_machine.ubuntu_template.guest_id
  scsi_type        = data.vsphere_virtual_machine.ubuntu_template.scsi_type
  enable_disk_uuid = true # Обязательно для работы Kubernetes Storage/CSI в vSphere

  network_interface {
    network_id   = data.vsphere_network.network.id
    adapter_type = data.vsphere_virtual_machine.ubuntu_template.network_interface_types[0]
  }

  disk {
    label            = "disk0"
    size             = each.value.disk
    thin_provisioned = true
  }

  clone {
    template_uuid = data.vsphere_virtual_machine.ubuntu_template.id
  }

  extra_config = {
    "guestinfo.metadata" = base64encode(yamlencode({
      instance-id    = each.key
      local-hostname = each.key
      network = {
        version = 2
        ethernets = {
          ens192 = {
            dhcp4       = false
            addresses   = ["${each.value.ip}/${local.prefix_len}"]
            routes      = [{ to = "default", via = var.gateway_ip }]
            nameservers = { addresses = var.dns_servers }
          }
        }
      }
    }))
    "guestinfo.metadata.encoding" = "base64"

    "guestinfo.userdata" = base64encode(<<-EOF
      #cloud-config
      users:
        - name: ${var.ssh_user}
          groups: [sudo, adm]
          shell: /bin/bash
          sudo: ["ALL=(ALL) NOPASSWD:ALL"]
          ssh_authorized_keys:
            - ${var.ssh_public_key}
      package_update: false
      packages:
        - open-vm-tools
        - curl
        - nftables
      runcmd:
        - swapoff -a
        - sed -i '/\sswap\s/s/^/#/' /etc/fstab
        - systemctl enable --now open-vm-tools
    EOF
    )
    "guestinfo.userdata.encoding" = "base64"
  }

  lifecycle {
    ignore_changes = [clone[0].template_uuid, extra_config]
  }
}
