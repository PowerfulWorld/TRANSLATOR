variable "yc_cloud_id" {
  type        = string
  description = "Yandex Cloud ID"
}

variable "yc_folder_id" {
  type        = string
  description = "Yandex Cloud Folder ID"
}

variable "yc_zone" {
  type        = string
  default     = "ru-central1-a"
  description = "Зона доступности Yandex Cloud"
}

variable "project_name" {
  type        = string
  default     = "localtr-hybrid-edge"
  description = "Префикс имён ресурсов в Yandex Cloud"
}

variable "domain_name" {
  type        = string
  description = "Базовый домен, купленный на nic.ru (например, example-devops.ru)"
}

variable "edge_subdomain" {
  type        = string
  default     = "demo"
  description = "Поддомен сервиса (например, demo -> demo.example-devops.ru)"
}

variable "manage_dns" {
  type        = bool
  default     = true
  description = "true — создать зону и A-записи в Yandex Cloud DNS (делегировать NS на nic.ru); false — управлять A-записями вручную в nic.ru"
}

variable "admin_cidr" {
  type        = string
  description = "Ваш белый IP в формате CIDR для доступа по SSH (например, 203.0.113.10/32)"
}

variable "ssh_user" {
  type        = string
  default     = "opsadmin"
  description = "Административный SSH-пользователь на Edge-ВМ"
}

variable "ssh_public_key" {
  type        = string
  description = "Содержимое вашего публичного SSH-ключа (id_ed25519.pub)"
}

variable "image_family" {
  type        = string
  default     = "ubuntu-2404-lts"
  description = "Семейство образа Ubuntu в Yandex Cloud"
}

variable "vm_cores" {
  type        = number
  default     = 2
  description = "Количество vCPU для Edge-ВМ"
}

variable "vm_core_fraction" {
  type        = number
  default     = 20
  description = "Доля vCPU (20 или 50 — экономичный вариант для гранта, 100 — гарантированная)"
}

variable "vm_memory_gb" {
  type        = number
  default     = 2
  description = "RAM (GB) для Edge-ВМ"
}

variable "vm_disk_gb" {
  type        = number
  default     = 20
  description = "Размер загрузочного диска (GB)"
}

variable "vm_preemptible" {
  type        = bool
  default     = false
  description = "false — не прерываемая ВМ (для стабильного демо на собеседовании)"
}

variable "subnet_cidr" {
  type        = string
  default     = "10.20.0.0/24"
  description = "Внутренняя подсеть VPC в Yandex Cloud"
}
