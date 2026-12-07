# Hybrid Cloud Edge: Yandex Cloud + nic.ru + WireGuard + On-Premise Kubernetes

Архитектура для безопасной публикации локального сервиса перевода (и Kubernetes на ноутбуке/рабочей станции с GPU) на собственный домен с HTTPS без покупки дорогих GPU-инстансов в облаке и без «проброса» домашних портов.

```mermaid
flowchart LR
    USER["Браузер / Интервьюер"] -->|"HTTPS :443 (nic.ru + Let's Encrypt)"| EDGE
    subgraph YC["Yandex Cloud (грант, 2 vCPU / 2 GB RAM)"]
        EDGE["Edge VM: Nginx + Certbot + UFW + Fail2ban + WireGuard (10.100.0.1)"]
    end
    subgraph LAPTOP["Ноутбук / Рабочая станция (за домашним NAT)"]
        WG["WireGuard Client (10.100.0.2, PersistentKeepalive=25)"]
        K8S["Kubernetes / Ingress / Gateway API (:30080)"]
        APP["localtr / llm-gateway / GPU LLM"]
        WG --> K8S --> APP
    end
    EDGE <-->|"UDP :51820 WireGuard Tunnel"| WG
```

### Почему выбрана схема Hybrid Edge, а не «облачный `kubelet` к домашнему Control Plane»
1. **Работает за любым NAT и Wi-Fi:** ноутбук сам держит исходящий UDP-туннель WireGuard (`PersistentKeepalive = 25`), не требуется белый IP от домашнего провайдера.
2. **Устойчивость к обрывам:** если закрыть крышку ноута, Edge-ВМ в Yandex Cloud за 3 секунды (`proxy_connect_timeout 3s`) отдаёт аккуратную fallback-страницу с описанием архитектуры вместо сырой ошибки `502 Bad Gateway`.
3. **Экономия гранта и безопасность:** в облаке работает только лёгкий DMZ-периметр (`core_fraction = 20`, 2 GB RAM, 1 статический IP), а админки (`Grafana`, `ArgoCD`, `Kiali`) не торчат в интернет.

---

## Пошаговое развёртывание

### Шаг 1. Подготовьте домен на `nic.ru` и грант Yandex Cloud
1. Купите домен на `nic.ru` (например, `example-devops.ru`).
2. **Рекомендуемый вариант DNS:** в настройках домена на `nic.ru` смените NS-серверы на **`ns1.yandexcloud.net`** и **`ns2.yandexcloud.net`** (`manage_dns = true` в Terraform) — тогда DNS-записи будут полностью управляться из Terraform.  
   *(Если оставляете DNS на стороне `nic.ru`, задайте `manage_dns = false`, а после `terraform apply` создайте A-запись на `edge_public_ip` в панели `nic.ru`.)*

### Шаг 2. Поднимите инфраструктуру в Yandex Cloud через Terraform
```powershell
cd deploy/hybrid-yc/terraform
cp terraform.tfvars.example terraform.tfvars
# Заполните yc_cloud_id, yc_folder_id, domain_name, admin_cidr (ваш IP/32), ssh_public_key

$env:YC_TOKEN = (yc iam create-token)
terraform init
terraform plan
terraform apply
```
Terraform создаст VPC, подсеть, Security Group (`22` только с `admin_cidr`, `80/443` TCP, `51820` UDP), статический публичный IP, ВМ на Ubuntu 24.04, DNS-записи (при `manage_dns = true`) и автоматически сгенерирует `../ansible/inventory.ini`.

### Шаг 3. Сгенерируйте ключи WireGuard на ноутбуке
Установите официальный клиент **WireGuard** на ноутбук/Windows (или `wireguard-tools` в WSL/Linux) и создайте новый пустой туннель — скопируйте его **PublicKey**.

### Шаг 4. Настройте Edge-ВМ через Ansible
```bash
cd ../ansible
cp group_vars/all.yml.example group_vars/all.yml
# Впишите edge_domain, letsencrypt_email, wg_laptop_public_key, k8s_upstream_port

# Если DNS ещё распространяется, сначала запустите с -e issue_tls_cert=false,
# а после проверки `nslookup demo.yourdomain.ru` повторите с issue_tls_cert=true:
ansible-playbook playbook-edge.yml
```
В самом конце плейбук выведет **`Server WireGuard PublicKey`**.

### Шаг 5. Подключите туннель и привяжите сервис на ноутбуке
1. Заполните конфиг WireGuard на ноутбуке по шаблону [`laptop/wg0-laptop.conf.example`](laptop/wg0-laptop.conf.example), подставив `PublicKey` сервера из Ansible и статический IP из `terraform output edge_public_ip`.
2. Активируйте туннель и проверьте связность:
   ```powershell
   ping 10.100.0.1
   ```
3. Убедитесь, что локальный Kubernetes Ingress / сервис слушает на WireGuard-адресе **`10.100.0.2:30080`** (пример для быстрого теста без публикации на домашний Wi-Fi):
   ```powershell
   # Для Ingress/Gateway или любого сервиса в локальном K8s:
   kubectl -n llm-app port-forward --address 10.100.0.2 svc/llm-gateway 30080:80
   # Либо напрямую для локального сервера переводчика на порту 8080:
   # (укажите k8s_upstream_port: 8080 в group_vars/all.yml и слушайте на 10.100.0.2)
   ```

### Шаг 6. Проверка для собеседования
- **Когда ноут включён и туннель поднят:** `https://demo.<вашдомен>.ru` открывает ваш сервис с валидным TLS-сертификатом Let's Encrypt.
- **Когда ноут выключен:** `https://demo.<вашдомен>.ru/edge-health` отвечает `200 OK`, а главная страница показывает чистую архитектурную fallback-заглушку (`@laptop_offline`).
- **Что НЕ выставлять наружу без авторизации:** `Grafana`, `ArgoCD`, `Kiali`, `Jaeger` оставляйте доступными только локально / через `oauth2-proxy` и показывайте на демонстрации экрана.
