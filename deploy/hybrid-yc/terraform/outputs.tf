output "edge_public_ip" {
  value       = yandex_vpc_address.edge_ip.external_ipv4_address[0].address
  description = "Статический публичный IP Edge-ВМ (указать в A-записи nic.ru, если manage_dns = false)"
}

output "service_url" {
  value       = "https://${local.fqdn}"
  description = "Публичный URL сервиса после настройки Nginx + Let's Encrypt"
}

output "wireguard_endpoint" {
  value       = "${yandex_vpc_address.edge_ip.external_ipv4_address[0].address}:51820"
  description = "Endpoint WireGuard для подключения ноутбука"
}

output "ssh_command" {
  value       = "ssh ${var.ssh_user}@${yandex_vpc_address.edge_ip.external_ipv4_address[0].address}"
  description = "Команда SSH-подключения к Edge-ВМ"
}

output "nicru_ns_records" {
  value       = var.manage_dns ? ["ns1.yandexcloud.net", "ns2.yandexcloud.net"] : []
  description = "NS-серверы, которые нужно прописать в панели nic.ru при manage_dns = true"
}
