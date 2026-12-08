# Хронология пилотного проекта (`pilot`): что сделано, зачем нужен каждый этап и как эволюционировала система

> Документ фиксирует полную фактическую историю построения локального продакшен-прототипа (`VMware Workstation + Ubuntu 26.04.1 LTS + kubeadm v1.36.7`) по состоянию на **2026-12-08**: от голых виртуальных машин до сквозного DevSecOps GitOps-контура, CPU LLM-сервиса и зашифрованного Service Mesh на базе `Istio 1.32.1`.

---

## 1. Карта стенда и распределение ресурсов

Сеть лаборатории: **VMware NAT (`VMnet8`) — `192.168.92.0/24`**, шлюз и локальный DNS: `192.168.92.2`.  
Пул внешних IP-адресов сервисов (**MetalLB `v0.14.9`**): `192.168.92.80–192.168.92.89`.

| Узел | IP | Роль и метка | Что фактически развёрнуто и работает |
|---|---|---|---|
| **`mgmt-01`** | `192.168.92.10` | Bastion / Deploy | `terraform 1.17.3` (state в S3), `ansible 13.1.0`, `kubectl v1.36.7`, `helm v4.3.0`, `istioctl 1.32.1` |
| **`k8s-cp-01`** | `192.168.92.21` | Control Plane (`v1.36.7`) | `etcd`, `kube-apiserver`, `kube-controller-manager`, `kube-scheduler`, `CoreDNS`, `containerd 2.2.2` |
| **`k8s-infra-01`** | `192.168.92.31` | Инфраструктура (`role=infra`) | S3 **`pgsty/silo`** (`.85`), **`kube-prometheus-stack-94.5.0`** (Grafana `.81`), **`ArgoCD v3.6.4`** (`.82`), **`Istio 1.32.1`** (`istiod` + `istio-ingressgateway` `.80`), **`Kiali v2.34.1`** (`.83:20001`) |
| **`k8s-worker-01`** | `192.168.92.50` | Нагрузка (`role=app`) | **`llama-cpu`** (`Qwen2.5-0.5B-Instruct`, `2/2 Running`), **`llm-gateway-api-v1` / `v2`** (`2/2 Running` с Envoy sidecar) |
| **`devops-01`** | `192.168.92.60` | Внешний CI/CD | **`Docker 29.1.3`**, **`GitLab CE 17.8.1`** (`:80`), **Container Registry** (`:5050`), **`GitLab Runner 19.6.2`** (`docker` executor) |

### Карта опубликованных адресов (MetalLB + DevOps)

| Сервис | Адрес | Назначение |
|---|---|---|
| **Istio IngressGateway** | `http://192.168.92.80` | Единая точка входа в сервис перевода (`Canary 90/10`) |
| **Grafana** | `http://192.168.92.81` | Дашборды кластера, нод, Prometheus и `llm-gateway-api` |
| **ArgoCD** | `http://192.168.92.82` | GitOps-контроллер (`llm-app`: `Synced / Healthy`) |
| **Kiali** | `http://192.168.92.83:20001` | Живой граф трафика Service Mesh и статус `mTLS` |
| **S3 (`pgsty/silo`)** | `http://192.168.92.85:9000` (UI `:9001`) | Хранение `terraform.tfstate` и весов моделей (`models/qwen2.5-0.5b.gguf`) |
| **GitLab + Registry** | `http://192.168.92.60` / `:5050` | Код, CI/CD-пайплайны (SAST/Kaniko/Trivy) и локальный Registry образов |

---

## 2. Поэтапная история: что сделали, функционал и необходимость

### Этап 0. Базовый шаблон ОС и клонирование 5 ВМ (VMware Workstation + Netplan)
- **Что сделано:**
  - Создана эталонная ВМ `ubuntu-26.04-base` (`vhv.enable = "FALSE"` для совместимости с WSL2/Hyper-V, минимальный `Ubuntu Server 26.04.1 LTS`, `opsadmin`, `OpenSSH`, без LVM/Snap, очищен `/etc/machine-id`).
  - Сделаны 5 linked-клонов, на каждом убрана привязка к старому MAC в `/etc/netplan/00-installer-config.yaml`, отключена сетевая перегенерация `cloud-init`, настроена статика `/etc/netplan/50-lab-static.yaml` с DNS `[192.168.92.2, 8.8.8.8]`, перегенерированы `machine-id` и SSH host-ключи.
- **Функционал:** изолированные, воспроизводимые Linux-узлы с постоянными IP-адресами и доступом по SSH без ручной работы в консоли гипервизора.
- **Необходимость в проекте:** любая автоматизация (Terraform, Ansible, Kubernetes `kubeadm`) ломается при плавающих DHCP-адресах, одинаковых `machine-id` (клоны начинают получать дублирующиеся lease/идентификаторы) или «прибитых» к чужому MAC сетевых интерфейсах.

### Этап 1. IaC и системная подготовка нод (`mgmt-01` + Terraform + Ansible)
- **Что сделано:**
  - Настроен узел управления `mgmt-01` (`bootstrap-mgmt.sh`; установка `helm v4.3.0` переведена на `apt`-репозиторий из-за обрывов SSL при curl через NAT).
  - [`scope1-iac/terraform/main.tf`](../scope1-iac/terraform/main.tf) генерирует `inventory.ini` (`join`) и `group_vars/all.yml` (`yamlencode` — исправлено после поломки отступов в heredoc) как единый источник топологии.
  - Ansible [`playbook-01-kubeadm-prep.yml`](../scope1-iac/ansible/playbook-01-kubeadm-prep.yml) прогнан с `failed=0` на все узлы: прописаны `/etc/hosts`, выключен `swap`, загружены модули ядра `overlay` и `br_netfilter`, настроены `sysctl`-параметры маршрутизации, поднят `containerd 2.2.2` с `SystemdCgroup = true`, поставлены `kubeadm/kubelet/kubectl v1.36.7` (`apt-mark hold`).
- **Функционал:** унифицированная подготовка ОС и воспроизводимое управление конфигурациями через код (Infrastructure as Code).
- **Необходимость в проекте:** `kubelet` физически отказывается стартовать со включённым `swap` или рассинхронизированным cgroup-драйвером (`SystemdCgroup`), а ручная настройка 5 серверов не масштабируется и не повторяется при восстановлении.

### Этап 2. Базовый кластер Kubernetes `v1.36.7`, сеть, диски и S3 для `tfstate`
- **Что сделано:**
  - Выполнен `kubeadm init` на `k8s-cp-01` (Pod CIDR `10.244.0.0/16`) и `kubeadm join` для `k8s-infra-01` и `k8s-worker-01` (все 3 ноды `Ready`), проставлены метки `role=infra` и `role=app`.
  - Установлен CNI **Calico `v3.33.1`** (отдельная установка `operator-crds.yaml` перед `custom-resources.yaml`, dataplane `Iptables`).
  - Установлен **`local-path-provisioner` (`v0.0.30`)** как `StorageClass` по умолчанию.
  - Установлен **`MetalLB` (`v0.14.9`)** в L2-режиме с пулом `.80–.89`.
  - В namespace `storage` поднят S3 **`pgsty/silo`** (замена удалённого с Docker Hub `minio/minio`) на `.85:9000/:9001`; локальный `terraform.tfstate` мигрирован в S3-бакет `terraform-state` с блокировками `use_lockfile = true`.
- **Функционал:**
  - `Calico` даёт L3/L4-сеть между подами разных нод;
  - `local-path` даёт постоянные тома (`PVC`) для баз, Prometheus, S3 и GitLab;
  - `MetalLB` эмулирует облачный `LoadBalancer` в локальном bare-metal / VMware-кластере;
  - S3 хранит общее состояние Terraform и артефакты моделей.
- **Необходимость в проекте:** без CNI поды не выходят из `ContainerCreating` и не видят друг друга; без `StorageClass` ни Prometheus, ни S3 не получат диски; без `MetalLB` сервисы доступны только по костыльным `NodePort`/`port-forward`; без удалённого S3-бэкенда `tfstate` не защищён от потери и гонок.

### Этап 3. Инфраструктурный мониторинг (`Prometheus + Grafana + Alertmanager`)
- **Что сделано:**
  - На `k8s-infra-01` (`role=infra`) установлен **`kube-prometheus-stack-94.5.0`** (из локально скачанного `.tgz`-архива в обход таймаутов `helm repo add`), Grafana опубликована на `192.168.92.81`.
- **Функционал:** сбор метрик с нод (`node-exporter`), API Kubernetes и приложений (`ServiceMonitor` / `PodMonitor`), визуализация в Grafana и маршрутизация алертов в Alertmanager.
- **Необходимость в проекте:** наблюдаемость вынесена на выделенную ноду `k8s-infra-01` **до** запуска бизнес-приложений. Это гарантирует, что при перегрузке или полном падении рабочей ноды `k8s-worker-01` мониторинг не упадёт вместе с ней, а зафиксирует отказ и поднимет алерт.

### Этап 4. Рабочая нагрузка: CPU LLM-сервер и микросервис `llm-gateway-api`
- **Что сделано:**
  - **4.1 (`llama-cpu`):** скачаны квантованные веса `Qwen2.5-0.5B-Instruct-Q4_K_M.gguf` (`491 400 032` байт), загружены в бакет `models` локального S3 `pgsty/silo`; развёрнут `ghcr.io/ggml-org/llama.cpp:server` на `k8s-worker-01`, проверен живой инференс (`~107.8–110.7 tok/s` на CPU).
  - **4.2 (`llm-gateway`):** написан собственный сервис [`llm-gateway/app.py`](../llm-gateway/app.py) на FastAPI с эндпоинтами `/healthz`, `/translate`, `/metrics` (Prometheus `Counter`/`Histogram`), JSON-логами и OpenTelemetry (`trace_id`), тестами [`tests/test_app.py`](../llm-gateway/tests/test_app.py) и non-root [`Dockerfile`](../llm-gateway/Dockerfile) (`UID 10001`).
- **Функционал:** разделение тяжёлого ML-инференса (`llama-cpu`) и API-шлюза (`llm-gateway-api`), паттерн локального **Model Registry в S3** вместо выкачивания моделей с HuggingFace при каждом старте пода.
- **Необходимость в проекте:** наглядная прикладная нагрузка (перевод текста RU→EN), на которой дальше проверяются CI/CD, Canary-релизы, mTLS, трассировка и деградация под нагрузкой.

### Этап 5. Полный DevSecOps-пайплайн и GitOps-доставка (`GitLab + Kaniko + Trivy + ArgoCD`)
- **Что сделано:**
  - На `devops-01` (`192.168.92.60`) подняты **GitLab CE `17.8.1`** (`:80`), **Container Registry** (`:5050`) и **GitLab Runner `19.6.2`** (`docker` executor, `--docker-network-mode "host"`).
  - На всех K8s-нодах в `containerd 2.2.2` включён `config_path = '/etc/containerd/certs.d'` и разрешён HTTP-pull из `192.168.92.60:5050`.
  - Отлажен 4-стадийный пайплайн [`.gitlab-ci.yml`](../llm-gateway/.gitlab-ci.yml) (Pipeline `#3` полностью `success`):
    1. `lint_sast_and_unit_tests`: `ruff` + `bandit` (SAST) + `python -m pytest`;
    2. `build_with_kaniko`: безrootная сборка образа без опасного Docker-in-Docker;
    3. `scan_image_with_trivy`: аудит уязвимостей образа (`0 CRITICAL`, `54 HIGH` в системном слое Debian и `starlette`);
    4. `update_gitops_manifest`: автокоммит нового тега (`87dcd74f`) в `k8s/llm-gateway-k8s.yaml` с меткой `[skip ci]` (`Pipeline #4` корректно `skipped`).
  - На `k8s-infra-01` установлен **`ArgoCD v3.6.4`** (`192.168.92.82`); исправлен конфликт кэша с `Calico v3.33.1` (`Profile.projectcalico.org` через `resource.exclusions` в `argocd-cm`); приложение [`argocd-app.yaml`](../llm-gateway/argocd-app.yaml) выкатило `llm-gateway-api-v1` и `v2`, выполнен e2e-тест `/healthz` и `/translate` (`166 ms`).
- **Функционал:** автоматический цикл «коммит разработчика → проверка качества и безопасности → сборка и скан образа → обновление Git-манифеста → автосинхронизация кластера».
- **Необходимость в проекте:** реализует **Pull-модель GitOps** — у CI-сервера нет `kubeconfig` и админских прав в Kubernetes (повышение безопасности), а любое ручное «подкручивание» в кластере мгновенно устраняется `selfHeal: true`.

### Этап 6 (шаги 6.1–6.3). Умная сеть и Zero-Trust безопасность (`Istio 1.32.1 + Kiali`)
- **Что сделано:**
  - Установлен **Istio `1.32.1`** (выбрана актуальная ветка с поддержкой K8s `1.33–1.37`, `istiod` и `istio-ingressgateway` размещены на `k8s-infra-01`, внешний IP **`192.168.92.80`**).
  - Подключён **`PodMonitor`** Envoy с исправленной меткой `release: monitoring` (иначе Prometheus игнорировал метрики прокси); установлен **`Kiali v2.34.1`** (`192.168.92.83:20001`), привязанный к Prometheus.
  - В namespace `llm-app` включён `istio-injection=enabled`; все 3 пода (`llama-cpu`, `llm-gateway-api-v1`, `v2`) пересозданы с нативным `istio-proxy` (**`2/2 Running`**).
  - Применены mesh-политики:
    - `PeerAuthentication: STRICT` на `llm-app` (плюс `portLevelMtls: 8000: PERMISSIVE` для скрапа `/metrics` Prometheus без sidecar);
    - `AuthorizationPolicy` для `llama-cpu` (доступ разрешён только SPIFFE ID `cluster.local/ns/llm-app/sa/default`);
    - `Gateway` + `DestinationRule` + `VirtualService` (**Canary 90/10** между `v1` и `v2`, таймаут `60s`, 2 ретрая).
  - Выполнена живая проверка через `http://192.168.92.80`: распределение **`29 v1 / 1 v2`**, перевод текста через всю цепочку за **`102–188 ms`** с генерацией `trace_id`.
- **Функционал:** прозрачное шифрование межсервисного трафика (**mTLS**), авторизация сервисов на уровне L7, управляемые Canary-релизы без правки кода, единая визуальная карта трафика в Kiali.
- **Необходимость в проекте:** до Istio трафик между `llm-gateway-api` и `llama-cpu` ходил по сети Calico открытым незашифрованным HTTP и был доступен любому поду в кластере. Istio закрывает это на уровне платформы без единого изменения в коде Python или `llama.cpp`.

---

## 3. Эволюция пути запроса (как менялась архитектура)

```text
[Этап 4.2]  kubectl port-forward ──► Pod llm-gateway-api (1/1) ──HTTP (без TLS)──► Pod llama-cpu (1/1)

[Этап 5b]   GitLab CI (Ruff/Bandit/Pytest -> Kaniko -> Trivy -> [skip ci]) ──► ArgoCD ──► Поды в K8s

[Этап 6.3]  Клиент ──HTTP──► MetalLB (.80) / Istio IngressGateway (k8s-infra-01)
                                   │ Canary 90% v1 / 10% v2
                                   ▼ [mTLS STRICT по сети Calico]
                             llm-gateway-api (2/2: api + Envoy, k8s-worker-01)
                                   │ [mTLS STRICT + SPIFFE ID sa/default]
                                   ▼ [AuthorizationPolicy]
                             llama-cpu (2/2: llama.cpp + Envoy, k8s-worker-01)
```

---

## 4. Что запланировано дальше (дорожная карта продолжения)

1. **Шаг 6.4 (опционально прямо сейчас):** переключение точки входа с классического Istio `VirtualService` на современный стандарт **Kubernetes Gateway API (`Gateway` + `HTTPRoute`)** для сравнения двух подходов.
2. **Этап 7 (финал базового стенда):** `Loki + Promtail` (централизованный сбор JSON-логов с `trace_id`), `OpenTelemetry Collector + Jaeger` (полный waterfall-трейс `Ingress → FastAPI → llama-cpu`) и **Chaos-тест** (отключение `k8s-worker-01`).
3. **Этап 8 (продвинутая платформа, по желанию):** перевод манифестов на `Kustomize` / `Argo Rollouts` (`Blue-Green` + автооткат), асинхронные очереди LLM на **`RabbitMQ` / `Kafka (Redpanda)` + `KEDA`**, хранение секретов (`Vault` / `ESO`), admission-политики (`Kyverno`), `cert-manager` (TLS), `CloudNativePG`, бэкапы в наш S3 через **`Velero`** и сравнение/подключение **`VictoriaMetrics`**.
