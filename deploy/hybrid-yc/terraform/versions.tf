terraform {
  required_version = ">= 1.7.0"

  required_providers {
    yandex = {
      source  = "yandex-cloud/yandex"
      version = "~> 0.130"
    }
    local = {
      source  = "hashicorp/local"
      version = "~> 2.5"
    }
  }
}

provider "yandex" {
  cloud_id  = var.yc_cloud_id
  folder_id = var.yc_folder_id
  zone      = var.yc_zone
  # Авторизация через YC CLI / IAM-токен или ключ сервисного аккаунта:
  #   export YC_TOKEN=$(yc iam create-token)
  #   либо export YC_SERVICE_ACCOUNT_KEY_FILE=/path/to/authorized_key.json
}
