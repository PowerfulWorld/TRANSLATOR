locals {
  fqdn = "${var.edge_subdomain}.${var.domain_name}"
}

data "yandex_compute_image" "ubuntu" {
  family = var.image_family
}

# 1. Изолированная VPC-сеть и подсеть
resource "yandex_vpc_network" "edge_net" {
  name = "${var.project_name}-vpc"
}

resource "yandex_vpc_subnet" "edge_subnet" {
  name           = "${var.project_name}-subnet"
  zone           = var.yc_zone
  network_id     = yandex_vpc_network.edge_net.id
  v4_cidr_blocks = [var.subnet_cidr]
}

# 2. Статический белый IP (не меняется при перезапуске ВМ)
resource "yandex_vpc_address" "edge_ip" {
  name = "${var.project_name}-ip"

  external_ipv4_address {
    zone_id = var.yc_zone
  }
}

# 3. Security Group: открыты только HTTP/HTTPS, WireGuard (UDP) и SSH с вашего IP
resource "yandex_vpc_security_group" "edge_sg" {
  name        = "${var.project_name}-sg"
  network_id  = yandex_vpc_network.edge_net.id
  description = "Firewall rules for Hybrid Edge VM (HTTPS, WireGuard, restricted SSH)"

  ingress {
    protocol       = "TCP"
    description    = "HTTP (ACME Let's Encrypt & redirect to HTTPS)"
    v4_cidr_blocks = ["0.0.0.0/0"]
    port           = 80
  }

  ingress {
    protocol       = "TCP"
    description    = "HTTPS ingress"
    v4_cidr_blocks = ["0.0.0.0/0"]
    port           = 443
  }

  ingress {
    protocol       = "UDP"
    description    = "WireGuard tunnel from home/laptop Kubernetes"
    v4_cidr_blocks = ["0.0.0.0/0"]
    port           = 51820
  }

  ingress {
    protocol       = "TCP"
    description    = "SSH restricted to admin IP"
    v4_cidr_blocks = [var.admin_cidr]
    port           = 22
  }

  egress {
    protocol       = "ANY"
    description    = "Allow all outbound traffic"
    v4_cidr_blocks = ["0.0.0.0/0"]
    from_port      = 0
    to_port        = 65535
  }
}

# 4. Лёгкая Edge-ВМ в Yandex Cloud (минимум расхода гранта)
resource "yandex_compute_instance" "edge_vm" {
  name        = "${var.project_name}-01"
  platform_id = "standard-v3"
  zone        = var.yc_zone

  resources {
    cores         = var.vm_cores
    core_fraction = var.vm_core_fraction
    memory        = var.vm_memory_gb
  }

  scheduling_policy {
    preemptible = var.vm_preemptible
  }

  boot_disk {
    initialize_params {
      image_id = data.yandex_compute_image.ubuntu.id
      size     = var.vm_disk_gb
      type     = "network-hdd"
    }
  }

  network_interface {
    subnet_id          = yandex_vpc_subnet.edge_subnet.id
    nat                = true
    nat_ip_address     = yandex_vpc_address.edge_ip.external_ipv4_address[0].address
    security_group_ids = [yandex_vpc_security_group.edge_sg.id]
  }

  metadata = {
    user-data = <<-EOF
      #cloud-config
      users:
        - name: ${var.ssh_user}
          groups: [sudo]
          shell: /bin/bash
          sudo: ["ALL=(ALL) NOPASSWD:ALL"]
          ssh_authorized_keys:
            - ${var.ssh_public_key}
      package_update: true
      ssh_pwauth: false
    EOF
  }
}

# 5. Опционально: управление DNS в Yandex Cloud DNS (делегируйте NS с nic.ru на ns1/ns2.yandexcloud.net)
resource "yandex_dns_zone" "public_zone" {
  count       = var.manage_dns ? 1 : 0
  name        = replace(var.domain_name, ".", "-")
  zone        = "${var.domain_name}."
  public      = true
  description = "Public DNS zone delegated from nic.ru"
}

resource "yandex_dns_recordset" "edge_a" {
  count   = var.manage_dns ? 1 : 0
  zone_id = yandex_dns_zone.public_zone[0].id
  name    = "${local.fqdn}."
  type    = "A"
  ttl     = 300
  data    = [yandex_vpc_address.edge_ip.external_ipv4_address[0].address]
}

resource "yandex_dns_recordset" "root_a" {
  count   = var.manage_dns ? 1 : 0
  zone_id = yandex_dns_zone.public_zone[0].id
  name    = "${var.domain_name}."
  type    = "A"
  ttl     = 300
  data    = [yandex_vpc_address.edge_ip.external_ipv4_address[0].address]
}

# 6. Автогенерация inventory.ini для Ansible из вывода Terraform
resource "local_file" "ansible_inventory" {
  filename        = "${path.module}/../ansible/inventory.ini"
  file_permission = "0644"
  content         = <<-EOF
    [hybrid_edge]
    edge-01 ansible_host=${yandex_vpc_address.edge_ip.external_ipv4_address[0].address} ansible_user=${var.ssh_user} ansible_become=true ansible_python_interpreter=/usr/bin/python3
  EOF
}
