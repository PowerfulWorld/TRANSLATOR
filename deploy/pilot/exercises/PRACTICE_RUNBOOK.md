# Пошаговый практикум на VMware Workstation (Альтернативный трек RKE2 + Cilium)

> Для основного ручного трека на `kubeadm` v1.36 + `Calico` + `Istio` + `OTel/Jaeger/Loki` используй [`KUBEADM_ISTIO_FULL_ROADMAP.md`](KUBEADM_ISTIO_FULL_ROADMAP.md).

## Шаг 0. Подготовка базового шаблона Ubuntu 26.04.1 LTS (1 раз, ~20 мин)
1. Используй скачанный ISO **Ubuntu 26.04.1 LTS Server** (`ubuntu-26.04.1-live-server-amd64.iso`).
2. В VMware Workstation проверь подсеть NAT (`Edit → Virtual Network Editor → VMnet8 NAT`), установи подсеть `192.168.92.0 / 255.255.255.0` (шлюз хоста `192.168.92.1`, NAT gateway `192.168.92.2`).
3. Создай одну ВМ `ubuntu-26.04-base` (2 vCPU, 4 GB RAM, 60 GB Thin disk, адаптер NAT):
   - Установи Ubuntu Server minimized с пользователем `opsadmin`, включи OpenSSH Server и `open-vm-tools`.
   - Добавь `opsadmin ALL=(ALL) NOPASSWD:ALL` в `/etc/sudoers.d/opsadmin`.
   - Выключи ВМ и сделай снапшот с точным именем **`base-clean`**.
4. Запусти создание 5 связанных клонов из PowerShell:
   ```powershell
   cd .\deploy\pilot\vmware
   .\create_lab_vms.ps1 -StartVms
   ```
5. Назначь статические IP (`192.168.92.10`, `.21`, `.31`, `.50`, `.60`) в `/etc/netplan/50-cloud-init.yaml` на каждой ВМ и настрой `mgmt-01` через [`bootstrap-mgmt.sh`](../scope1-iac/bootstrap-mgmt.sh).

---

## Лабораторная 1. Инфраструктура как код, `/etc/hosts` и `nftables`
- С машины управления `mgmt-01` запусти:
  ```bash
  cd ~/lab/ansible
  ansible-playbook -i inventory.lab.ini playbook-lab-prep.yml
  ```
- **Что проверяем:**
  - `sudo nft list ruleset` — убедись, что входящие порты снаружи закрыты, а внутри `192.168.92.0/24` всё ходит свободно.
  - `ping k8s-infra-01` и `ping k8s-worker-01` с любой ВМ работают даже без внешнего DNS.

## Лабораторная 2. RKE2 + Cilium eBPF + CoreDNS + Gateway API (L2 VIP)
- Запусти установку кластера:
  ```bash
  ansible-playbook -i inventory.lab.ini playbook-lab-rke2-cilium.yml
  ```
- Скопируй `/etc/rancher/rke2/rke2.yaml` к себе на Windows (`~/.kube/config`), заменив `127.0.0.1` на `192.168.92.21`.
- Проверь ноды и сетевой плагин:
  ```powershell
  kubectl get nodes -o wide
  kubectl -n kube-system get pods
  ```
- Примени `Gateway API + Cilium L2 + cert-manager`:
  ```powershell
  kubectl apply -f .\deploy\pilot\k8s\gateway-api-cilium-l2.yaml
  ```
- Добавь на Windows в `C:\Windows\System32\drivers\etc\hosts` строку `192.168.92.80 translator.lab.local` и открой в браузере — проверь, что Gateway API отдаёт TLS-сертификат.

## Лабораторная 3. Полная Observability на отдельной `k8s-infra-01`
- Запусти установку стека:
  ```bash
  ansible-playbook -i inventory.lab.ini playbook-lab-platform-stack.yml
  ```
- Примени связку `Loki ↔ Tempo`:
  ```powershell
  kubectl apply -f .\deploy\pilot\k8s\observability-otel-loki-tempo.yaml
  ```
- **Проверка:** убедись через `kubectl get pods -A -o wide`, что `prometheus`, `grafana`, `loki`, `tempo`, `argocd` все приземлились строго на `k8s-infra-01`, а `promtail` (DaemonSet) крутится на обеих рабочих нодах и шлёт логи.

## Лабораторная 4. Имитация отказа Worker-ноды (проверка смысла разделения!)
- Выключи ВМ `k8s-worker-01` через `vmrun stop ... soft` (имитация перегрева/перезагрузки физического GPU-сервера).
- **Что наблюдаем в Grafana (`k8s-infra-01`):**
  1. `Prometheus`, `Grafana`, `Loki` и `PostgreSQL/MinIO` **продолжают работать без сбоев**.
  2. Через 40–60 секунд нода `k8s-worker-01` переходит в `NotReady`, а `Alertmanager` фиксирует алерт.
  3. Все логи до момента падения доступны в **Loki**.
- Включи `k8s-worker-01` обратно и убедись в автовосстановлении подов.

## Лабораторная 5. Безопасность: Zero-Trust NetworkPolicy + Keycloak + SealedSecrets
- Примени [`security-keycloak-vault.yaml`](../k8s/security-keycloak-vault.yaml).
- **Тест изоляции:** запусти временный под `curlimages/curl` в namespace `localtr` без метки `app: localtr-api` и попробуй подключиться к `postgres:5432` или `minio:9000` — соединение должно **блокироваться на уровне eBPF Cilium** (`cilium hubble observe` покажет `DROPPED`).
- Зашифруй секрет через `kubeseal` и проверь, что контроллер `sealed-secrets` расшифровывает его в кластере.

## Лабораторная 6. Полный GitLab CI/CD → Kaniko → Trivy → ArgoCD → Мост на хост
- На `devops-01` подними GitLab CE (Omnibus или Docker Compose) и GitLab Runner.
- Запушь копию репозитория на `devops-01`, настрой `deploy/gitlab/.gitlab-ci.yml` и подключи **ArgoCD** на `k8s-infra-01` к этому GitLab.
- Примени [`host-gpu-bridge.yaml`](../k8s/host-gpu-bridge.yaml), чтобы поды в K8s для теста могли обращаться к твоему живому инференсу/серверу на хосте Windows (`192.168.92.1`).
- Измени любую строку конфигурации, закоммить в GitLab и проследи весь путь:
  `GitLab Push → Lint/Test → Kaniko Build → Trivy Scan → Kustomize Tag Bump → ArgoCD Auto-Sync → Pod Rollout`.
