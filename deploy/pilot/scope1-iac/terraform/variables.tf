variable "ssh_user" {
  type    = string
  default = "opsadmin"
}

variable "lab_subnet" {
  type    = string
  default = "192.168.92.0/24"
}

variable "lab_gateway" {
  type    = string
  default = "192.168.92.2"
}

variable "pod_cidr" {
  type    = string
  default = "10.244.0.0/16"
}

variable "service_cidr" {
  type    = string
  default = "10.96.0.0/12"
}

variable "k8s_minor_version" {
  type    = string
  default = "1.36"
}

variable "metallb_pool" {
  type    = string
  default = "192.168.92.80-192.168.92.89"
}

variable "k8s_nodes" {
  type = map(object({
    ip     = string
    role   = string
    vcpus  = number
    ram_gb = number
  }))
  default = {
    "k8s-cp-01"     = { ip = "192.168.92.21", role = "control-plane", vcpus = 4, ram_gb = 6 }
    "k8s-infra-01"  = { ip = "192.168.92.31", role = "infra",         vcpus = 6, ram_gb = 14 }
    "k8s-worker-01" = { ip = "192.168.92.50", role = "app",           vcpus = 8, ram_gb = 14 }
  }
}

variable "devops_nodes" {
  type = map(object({
    ip     = string
    role   = string
    vcpus  = number
    ram_gb = number
  }))
  default = {
    "mgmt-01"   = { ip = "192.168.92.10", role = "mgmt",   vcpus = 2, ram_gb = 2 }
    "devops-01" = { ip = "192.168.92.60", role = "devops", vcpus = 4, ram_gb = 12 }
  }
}
