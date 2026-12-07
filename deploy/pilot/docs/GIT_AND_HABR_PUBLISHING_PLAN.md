# План поэтапной публикации пилотного прототипа (`pilot`) в Git и статьи для Habr

Этот документ фиксирует **пошаговую структуру публичного репозитория пилота** — прототипа будущей продакшен-платформы (от запуска первого PowerShell-скрипта и каждой галочки установщика Ubuntu до GitOps, Istio и OpenTelemetry) — и план коммитов/тегов, чтобы читатели с Habr могли воспроизвести архитектуру шаг за шагом (`git checkout step-01`, `step-02` и т. д.).

> **Важно перед публикацией в открытый Git:** в публичный учебный репозиторий выносится только папка стенда (`vmware/`, `scope1-iac/`, `k8s/`, `llm-gateway/`, `docs/`) **без** корпоративных названий, реальных внутренних IP-адресов компании, паролей и `terraform.tfstate`.

---

## 1. Рекомендуемый `.gitignore` для публичного учебного репозитория

Готовый шаблон лежит рядом: [`.gitignore.example`](../.gitignore.example). Обязательно исключаем:
- `.terraform/`, `*.tfstate`, `*.tfstate.*`, `*.tfvars` (состояние Terraform и пароли);
- `kubeconfig`, `*.pem`, `*.key`, `id_ed25519*`, `.env`;
- временные ISO-образы и каталоги ВМ (`*.iso`, `*.vmdk`, `*.vmx`).

---

## 2. Пошаговая карта этапов и Git-коммитов (с тегами)

### Коммит 1 (`tag: step-00-vmware-base`) — Скрипты VMware Workstation и создание эталонной ВМ
**Что коммитим:** `vmware/new_base_vm.ps1`, `vmware/create_lab_vms.ps1`, `vmware/destroy_lab_vms.ps1`, `README.md`, `.gitignore`.  
**Что описываем в статье (до каждой галочки):**
1. Зачем на Windows с включённым WSL2/Hyper-V в `.vmx` прописано `vhv.enable = "FALSE"` (отключение nested virtualization для совместимости с WHP).
2. Почему диск создаётся через `vmware-vdiskmanager.exe -t 0` (тонкий growable `.vmdk` — занимает ~4–5 GB вместо 60 GB на старте).
3. Подключение ISO и пошаговый разбор всех экранов установщика **Ubuntu 26.04.1 LTS Server**:

| № | Экран установщика (`subiquity`) | Что выбираем | Почему именно так (объяснение для читателей) |
|---|---|---|---|
| 1 | `Language` | `English` | Исключает проблемы с кодировками, локалями и логами системных служб. |
| 2 | `Installer update` | `Continue without updating` | Ускоряет установку шаблона; пакеты обновим централизованно через Ansible. |
| 3 | `Keyboard` | `English (US)` | Стандарт для серверных консолей. |
| 4 | `Type of install` | `[X] Ubuntu Server (minimized)` | Минимальный образ без лишних демонов и snap-утилит — меньше потребление RAM. |
| 5 | `Network connections` | `ens33` → `DHCPv4` | На базовой ВМ берём интернет по DHCP VMware NAT, а статику зададим каждому клону отдельно. |
| 6 | `Proxy / Mirror` | По умолчанию | Прямой доступ к зеркалам Ubuntu. |
| 7 | `Storage configuration` | `Use an entire disk`, **`[ ] Set up as LVM` снято** | На учебном стенде простая таблица (`/boot/efi` + `/` ext4) без LVM понятнее при разборе дисков. |
| 8 | `Profile setup` | Name/Username: `opsadmin` | Единый сервисный пользователь для Ansible на всех нодах. |
| 9 | `Ubuntu Pro` | `Skip for now` | Для локального учебного полигона подписка не нужна. |
| 10 | `SSH Setup` | **`[X] Install OpenSSH server`** | Вся дальнейшая работа (Ansible, `scp`, `ssh`) идёт без графической консоли VMware. |
| 11 | `Featured Server Snaps` | **Ничего не отмечать** | Не ставим `microk8s`/`docker` из Snap — ставим чистые `containerd` и `kubeadm` руками. |
| 12 | Первый запуск | Нажать `Enter` после генерации host-ключей SSH | Первый старт выводит отпечатки `/etc/ssh/ssh_host_*` поверх `login:`. |
| 13 | Финал шаблона | `sudoers` без пароля, `open-vm-tools`, **`truncate -s 0 /etc/machine-id`**, снять `Connect at power on` у CD/DVD, снапшот `base-clean` | **Очистка `machine-id` критична:** иначе в Ubuntu 24/26 все linked-клоны получат одинаковый DHCP-адрес! |

---

### Коммит 2 (`tag: step-01-iac-mgmt-prep`) — `mgmt-01`, Terraform (local state) и Ansible-подготовка под `kubeadm`
**Что коммитим:** `scope1-iac/bootstrap-mgmt.sh`, `scope1-iac/terraform/*.tf`, `scope1-iac/ansible/ansible.cfg`, `scope1-iac/ansible/playbook-01-kubeadm-prep.yml`.  
**Что описываем в статье:**
- Зачем выделена отдельная ВМ `mgmt-01` (`192.168.92.10`, 2 GB RAM) внутри сети `192.168.92.0/24` (Bastion/Deploy-узел без проблем NAT между WSL2 и VMware).
- Зачем `Terraform` на локальном Workstation генерирует `inventory.ini` и `group_vars/all.yml` (единый источник правды).
- Что делает `playbook-01-kubeadm-prep.yml` и почему каждый шаг обязателен:
  - `/etc/hosts` (независимость от внешнего DNS),
  - `swapoff -a` + `fstab` (требование `kubelet`),
  - `overlay` + `br_netfilter` + `sysctl` (`ip_forward`, `inotify`),
  - `nftables` (только хостовый фаервол, без ручного NAT),
  - `containerd` с **`SystemdCgroup = true`**,
  - `pkgs.k8s.io` (`v1.36`) + `apt-mark hold`.

---

### Коммит 3 (`tag: step-02-kubeadm-calico-s3`) — Кластер `kubeadm`, `Calico`, `local-path`, `MetalLB`, `MinIO` и перенос `tfstate` в S3
**Что коммитим:** `k8s/infra/metallb-pool.yaml`, `k8s/infra/minio.yaml`, обновлённый `scope1-iac/terraform/main.tf` с раскомментированным `backend "s3"`.  
**Что описываем в статье:**
- Разбор 7 фаз `kubeadm init`, static pods в `/etc/kubernetes/manifests/`, почему на Control Plane тоже работают `kubelet` и `kube-proxy`.
- `kubeadm join`, метки `role=infra` и `role=app`.
- Зачем нужен `Calico` (`10.244.0.0/16` вместо пересекающегося `192.168.0.0/16`), `local-path-provisioner` (иначе PVC в `Pending`) и `MetalLB` (L2 VIP `.80–.89`).
- Живая миграция локального `terraform.tfstate` в бакет `MinIO` на `k8s-infra-01` (`terraform init -migrate-state`).

---

### Коммит 4 (`tag: step-03-monitoring`) — `Prometheus + Grafana + Alertmanager` на выделенной `k8s-infra-01`
**Что коммитим:** `k8s/monitoring/values-prometheus.yaml`, `k8s/monitoring/alerts.yaml`.  
**Что описываем в статье:** почему наблюдатель нельзя ставить на ту же ноду, где крутится рабочая нагрузка (проверяем на реальном выключении `k8s-worker-01`).

---

### Коммит 5 (`tag: step-04-cpu-llm-service`) — Сервис с LLM на CPU (`llama-cpu` + `llm-gateway-api`)
**Что коммитим:** `llm-gateway/app.py`, `llm-gateway/Dockerfile`, `k8s/llm-app/llama-cpu.yaml`, `k8s/llm-app/llm-gateway-k8s.yaml`.  
**Что описываем в статье:** как `initContainer` скачивает `Qwen2.5-0.5B-Instruct-Q4_K_M.gguf` на PVC, как Python FastAPI отдаёт `/metrics`, пишет JSON-логи и готовится к OpenTelemetry.

---

### Коммит 6 (`tag: step-05-gitlab-argocd-gitops`) — `GitLab CE` (`devops-01`) + `ArgoCD` (`k8s-infra-01`)
**Что коммитим:** `devops/docker-compose.yml`, `.gitlab-ci.yml` (тест + Kaniko build + обновление тега), `gitops/argocd-app.yaml`.  
**Что описываем в статье:** Pull-модель GitOps (почему у CI нет `kubeconfig` от продакшена) и настройка `containerd/certs.d` для локального Registry.

---

### Коммит 7 (`tag: step-06-istio-mesh`) — `Istio Service Mesh` + `Kiali`
**Что коммитим:** `k8s/istio/peer-auth-strict.yaml`, `k8s/istio/authz-policy.yaml`, `k8s/istio/gateway-canary-vs.yaml`.  
**Что описываем в статье:** разница между `Calico` (L3/L4) и `Istio` (L7 Envoy sidecar `2/2`), почему важно имя порта `name: http` в `Service`, `mTLS STRICT` и Canary-выкатка `90/10` в Kiali.

---

### Коммит 8 (`tag: step-07-loki-otel-jaeger`) — Финал: `Loki + OpenTelemetry + Jaeger` + Chaos-тест
**Что коммитим:** `k8s/monitoring/values-loki.yaml`, `k8s/monitoring/values-otel.yaml`, `k8s/monitoring/grafana-datasources.yaml`.  
**Что описываем в статье:** единая связка `Prometheus (метрики) ↔ Loki (логи с trace_id) ↔ Jaeger (водопад спанов)`, демонстрация одного запроса от входа в Istio до `llama-cpu` и итоговый тест с выключением `k8s-worker-01`.

---

## 3. Структура будущей статьи на Habr (готовый скелет)
1. **Зачем я собрал локальный пилот (`pilot`) перед запуском реального продакшена** *(прототип архитектуры, проверка гипотез, схема и экономный бюджет ресурсов на VMware Workstation)*.
2. **Подготовка 5 ВМ в 2 скрипта + ловушка с `machine-id` и `vhv.enable`**.
3. **Terraform (с миграцией state в свой MinIO S3) + Ansible + разбор `kubeadm` без магии**.
4. **Сеть по полочкам:** зачем `netplan`, что делает `nftables`, почему `Calico` + `MetalLB` + `CoreDNS`.
5. **Запускаем живой LLM-сервис на CPU и настраиваем GitLab + Kaniko + ArgoCD GitOps**.
6. **Добавляем Istio Service Mesh: зачем Envoy sidecar поверх Calico, mTLS и Canary 90/10**.
7. **Закрываем Observability:** `Prometheus + Grafana + Loki + OpenTelemetry + Jaeger` + краш-тест выключением воркера.
8. **Итоги, грабли, на которые я наступил, и ссылка на GitHub/GitLab.**
