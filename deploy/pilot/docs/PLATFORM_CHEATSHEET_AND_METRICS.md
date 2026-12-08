# Шпаргалка по платформе: все внедрённые сервисы слой за слоем, команды и ключевые метрики Observability

> Справочник «на одном экране» по фактически развёрнутому стеку (`Этапы 0–7`): **зачем каждый сервис**, **где работает**, **ключевые команды управления/диагностики** и **главные метрики SRE / Observability**.

---

## 1. Все внедрённые сервисы слой за слоем

### Слой 0. Виртуализация и ОС (`VMware Workstation` + `Ubuntu 26.04.1 LTS` + `Netplan`)
- **Состав:** 5 ВМ в подсети `192.168.92.0/24` (шлюз/DNS `192.168.92.2`): `mgmt-01` (`.10`), `k8s-cp-01` (`.21`), `k8s-infra-01` (`.31`), `k8s-worker-01` (`.50`), `devops-01` (`.60`).
- **Предназначение:** изолированная инфраструктура с постоянными IP и уникальными `machine-id`/SSH-ключами.
- **Ключевые команды:**
  ```bash
  ip -br a                              # IP-адреса и статус интерфейсов (ens160 UP)
  sudo netplan apply                    # применить сетевой конфиг /etc/netplan/50-lab-static.yaml
  hostnamectl                           # проверить hostname и machine-id
  ssh opsadmin@192.168.92.50            # вход на нужную ВМ с mgmt-01 / Windows
  ```

### Слой 1. IaC и системная подготовка нод (`Terraform 1.17.3` + `Ansible 13.1.0` + `containerd 2.2.2`)
- **Состав:** `mgmt-01` (`.10`) + системная обвязка всех K8s-нод.
- **Предназначение:** воспроизводимая генерация inventory (`Terraform`, state в S3 с `use_lockfile = true`) и подготовка Linux под Kubernetes (`swap off`, `overlay`/`br_netfilter`, `sysctl`, `containerd` с `SystemdCgroup = true` и `certs.d` для HTTP Registry, пакеты `v1.36.7` на `hold`).
- **Ключевые команды:**
  ```bash
  terraform plan                        # проверка расхождений IaC и S3-состояния
  ansible all -m ping                   # проверка доступности всех нод
  ansible-playbook playbook-01-kubeadm-prep.yml
  sudo systemctl status kubelet containerd
  sudo crictl ps -a                     # контейнеры на ноде напрямую (если упал API)
  ```

### Слой 2. Ядро Kubernetes, сеть, диски, балансировка и S3 (`kubeadm v1.36.7`, `Calico v3.33.1`, `local-path v0.0.30`, `MetalLB v0.14.9`, `pgsty/silo`)
- **Предназначение:**
  - `kubeadm` (`.21`): Control Plane (`etcd`, `apiserver`, `scheduler`, `controller-manager`, `CoreDNS`).
  - `Calico` (`10.244.0.0/16`, `Iptables`): L3/L4-сеть между подами разных нод.
  - `local-path`: автоматическая выдача локальных томов (`PVC`).
  - `MetalLB` (пул `.80–.89`): выдача внешних IP сервисам `type: LoadBalancer`.
  - `pgsty/silo` (`.85:9000/:9001`): S3-хранилище для `tfstate` и весов моделей.
- **Ключевые команды:**
  ```bash
  kubectl get nodes -o wide
  kubectl get pods,svc,pvc -A
  kubectl -n <ns> describe pod <имя>    # главная диагностика: Events внизу
  kubectl -n <ns> logs <имя> --previous # логи упавшего контейнера
  kubectl get apiservices               # здоровье агрегированных API (например Calico)
  ```

### Слой 3. Прикладная нагрузка LLM (`llama-cpu` + `llm-gateway-api`)
- **Где:** `k8s-worker-01` (`.50`, `role=app`, namespace `llm-app`).
- **Предназначение:**
  - `llama-cpu`: CPU-сервер инференса `Qwen2.5-0.5B-Instruct`, забирает модель из S3 `pgsty/silo`.
  - `llm-gateway-api` (`v1`/`v2`, FastAPI): API-шлюз `/healthz`, `/translate`, `/metrics` с non-root `UID 10001`, JSON-логами и генерацией `trace_id`.
- **Ключевые команды:**
  ```bash
  kubectl -n llm-app get pods,svc -o wide
  kubectl -n llm-app logs deploy/llm-gateway-api-v1 -c api
  curl -s http://192.168.92.84/healthz
  curl -s -X POST http://192.168.92.84/translate -H 'Content-Type: application/json' -d '{"text":"Проверка"}'
  ```

### Слой 4. DevSecOps CI/CD и GitOps (`GitLab CE 17.8.1`, `Registry :5050`, `Runner 19.6.2`, `Kaniko`, `Trivy`, `ArgoCD v3.6.4`)
- **Где:** `devops-01` (`.60`) + `ArgoCD` на `k8s-infra-01` (`.82`).
- **Предназначение:**
  - `GitLab CI` + `Runner`: линтинг (`ruff`), SAST (`bandit`), тесты (`pytest`), безrootная сборка образа (`Kaniko`), скан уязвимостей (`Trivy`), автокоммит тега образа в Git (`[skip ci]`).
  - `ArgoCD`: Pull-доставка из Git в кластер с `selfHeal` (у CI нет `kubeconfig`).
- **Ключевые команды:**
  ```bash
  kubectl -n argocd get application llm-app
  kubectl -n argocd describe application llm-app
  kubectl -n argocd annotate application llm-app argocd.argoproj.io/refresh=hard --overwrite
  sudo gitlab-runner verify             # на devops-01: проверка связи Runner с GitLab
  ```

### Слой 5. Service Mesh и современный вход (`Istio 1.32.1`, `Kubernetes Gateway API v1.7.0`, `Kiali v2.34.1`)
- **Где:** `istiod`, `k8s-llm-gateway-istio` (`.84`), `Kiali` (`.83:20001`) на `k8s-infra-01`; `istio-proxy` sidecar (`2/2`) в `llm-app`.
- **Предназначение:** прозрачное шифрование **`mTLS STRICT`** (`portLevelMtls 8000 PERMISSIVE` для скрапа метрик), контроль доступа к `llama-cpu` (`AuthorizationPolicy`), Canary **`90/10`** через стандартный **`HTTPRoute`**, живая карта меша в `Kiali`.
- **Ключевые команды:**
  ```bash
  istioctl proxy-status                 # синхронизация конфигов всех Envoy-сайдкаров
  kubectl -n istio-system get gtw,pods,svc -o wide
  kubectl -n llm-app get httproute,pa,authorizationpolicies
  ```

### Слой 6. Observability: Метрики, Логи и Трейсы (`Prometheus + Grafana + Alertmanager`, `Loki 3.6.11 + Promtail 6.17.1`, `OTel Collector 0.166.0 + Jaeger 2.17.0`)
- **Где:** базы/UI и коллектор на `k8s-infra-01` (`Grafana` `.81`, `Jaeger` `.86/jaeger`); `Promtail` DaemonSet — на всех 3 нодах K8s.
- **Предназначение:**
  - `Prometheus` + `Alertmanager`: сбор метрик и алерты.
  - `Promtail` → `Loki`: централизованный сбор и хранение логов с метками K8s (сохраняются при смерти воркера).
  - `OTel Collector` → `Jaeger`: единая точка приёма спанов от Python и Istio, waterfall-трейсы задержек.
  - `Grafana`: единое окно (`Метрики ↔ Логи по trace_id ↔ Трейсы Jaeger`).
- **Ключевые команды:**
  ```bash
  helm list -A
  kubectl -n monitoring get pods,servicemonitor,podmonitor
  kubectl -n istio-system edit telemetry mesh-tracing   # изменить % сэмплинга (100% -> 5%)
  ```

---

## 2. Ключевые метрики мониторинга и Observability (шпаргалка для прода и собеседований)

В SRE ориентируются на модель **4 Золотых Сигналов (Golden Signals)** + здоровье узлов/подов:

### А. Бизнес- и прикладные метрики (`llm-gateway-api` в Prometheus)
| Сигнал | PromQL-запрос | Что показывает / зачем |
|---|---|---|
| **Traffic (RPS)** | `sum by (version, status) (rate(llm_gateway_requests_total[1m]))` | Нагрузка по версиям (`v1`/`v2` Canary) и кодам ответа |
| **Errors (`502` %)** | `sum(rate(llm_gateway_requests_total{status!="200"}[5m])) / sum(rate(llm_gateway_requests_total[5m])) * 100` | Доля отказов при обращении к `llama-cpu` |
| **Latency (p95, сек)** | `histogram_quantile(0.95, sum by (le, version) (rate(llm_gateway_latency_seconds_bucket[5m])))` | 95% пользователей получают перевод быстрее этого времени |

### Б. Сетевые метрики Service Mesh (`Istio / Envoy` в Prometheus & Kiali)
| Сигнал | PromQL-запрос | Что показывает / зачем |
|---|---|---|
| **RPS по сервисам** | `sum by (destination_workload, response_code) (rate(istio_requests_total{reporter="destination"}[1m]))` | Реальный трафик и `4xx/5xx` на уровне Envoy |
| **p95 задержка в сети** | `histogram_quantile(0.95, sum by (le, destination_workload) (rate(istio_request_duration_milliseconds_bucket{reporter="destination"}[5m])))` | Тормозит ли сетка / конкретный под |
| **Проверка mTLS** | `sum by (connection_security_policy) (istio_requests_total{destination_service_namespace="llm-app"})` | Доказательство, что трафик идёт как `mutual_tls` |

### В. Здоровье кластера, нод и подов (`kube-prometheus-stack`)
| Что проверяем | PromQL-запрос | Когда бьём тревогу |
|---|---|---|
| **Доступность ноды** | `kube_node_status_condition{condition="Ready",status="true"} == 0` | Нода выпала в `NotReady` (как в Chaos-тесте) |
| **CPU ноды (%)** | `100 - (avg by (instance) (rate(node_cpu_seconds_total{mode="idle"}[5m])) * 100)` | Устойчиво `> 85%` (риск деградации CPU LLM) |
| **Свободная RAM ноды (%)** | `(1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes) * 100` | `> 85–90%` (близко к вытеснению подов / OOM) |
| **Диск `/` (%)** | `(1 - node_filesystem_avail_bytes{mountpoint="/"} / node_filesystem_size_bytes{mountpoint="/"}) * 100` | `> 80%` (риск `DiskPressure` и остановки kubelet) |
| **Рестарты / OOMKill** | `increase(kube_pod_container_status_restarts_total[15m]) > 0` и `kube_pod_container_status_terminated_reason{reason="OOMKilled"}` | Падение приложения или нехватка `limits.memory` |
| **Под завис не в Running** | `kube_pod_status_phase{phase=~"Pending|Failed|Unknown"} == 1` | Проблемы с `PVC`, `nodeSelector` или `ImagePull` |

### Г. Логи (`Loki` LogQL) и Трейсы (`Jaeger`)
- **Все логи сервиса:** `{namespace="llm-app", container="api"}`
- **Только ошибки:** `{namespace="llm-app", container="api"} | json | event="error"`
- **Поиск медленных переводов (> 0.5 с):** `{namespace="llm-app", container="api"} | json | duration_s > 0.5`
- **Связка «Лог → Трейс»:** из любого JSON-лога поле `"trace_id"` в Grafana открывает в **Jaeger** полный waterfall `k8s-llm-gateway-istio → llm-gateway-api → llama-cpu` с разбивкой по миллисекундам.
