# Полное описание проекта-полигона и обоснование целесообразности

## 1. Описание проекта

Данный проект (`k8s-mlops-lab`) — это **полнофункциональный предпродовой учебно-инженерный полигон** корпоративной AI-платформы перевода (`localtr`), разворачиваемый прямо на текущей рабочей станции (**Intel Core i9-14900K, 24 ядра / 32 потока, 128 GB RAM, 778 GB свободного NVMe, VMware Workstation 26**) **без вмешательства в уже запущенный сервис на RTX 5080 (порт 80)**.

Цель полигона — воспроизвести **максимально близкую к будущему продакшену архитектуру** (разделение Control Plane, отдельной Infra/Observability/Data-ноды, рабочей App-ноды и внешнего сервера GitLab CI/CD) и отработать на практике весь современный стек Cloud Native, DevOps, DevSecOps и MLOps до ввода физического сервера **Threadripper PRO 7975WX + 2 × RTX PRO 6000 Blackwell 96 GB**.

### Архитектурная схема стенда (5 ВМ Ubuntu 26.04.1 LTS в VMware Workstation)

```mermaid
flowchart TB
    HOST["Windows Host (i9-14900K, 128GB RAM, RTX 5080 :80 не затронут)"]
    DEV["Браузер / Админ -> mgmt-01 (.10) или LB VIP (.80)"]

    subgraph VMWARE_NET["Сеть VMware Workstation: 192.168.92.0/24 (nftables + /etc/hosts)"]
        MGMT["mgmt-01 (192.168.92.10): Terraform + Ansible + kubectl v1.34 + Helm"]
        CP["k8s-cp-01 (192.168.92.21): kubeadm Control Plane (etcd, apiserver, scheduler, controller-manager)"]

        subgraph INFRA["k8s-infra-01 (192.168.92.31) — Аналог VMware Infra VM"]
            GW["Gateway API / Istio Ingress + MetalLB VIP (.80..89)"]
            DATA[("PostgreSQL + MinIO S3 (и Terraform tfstate)")]
            OBS["Prometheus + Grafana + Alertmanager + Loki + Jaeger + OTel"]
            GITOPS["ArgoCD + Kiali + SealedSecrets"]
        end

        subgraph WORKER["k8s-worker-01 (192.168.92.50) — Аналог Compute/GPU Worker"]
            APP["CPU LLM (llama-cpu) + llm-gateway-api (v1/v2) + Envoy Sidecar"]
            BRIDGE["Опц. EndpointSlice Bridge -> Host LLM / Mock"]
        end

        DEVOPS["devops-01 (192.168.92.60): GitLab CE + Registry + Runner (Kaniko/Trivy/Eval)"]
    end

    MGMT -->|"Ansible SSH / kubectl"| CP
    DEV -->|"HTTP/HTTPS"| GW
    GW --> APP
    APP --> DATA
    APP --> BRIDGE
    BRIDGE -.->|"Опционально: 192.168.92.1:80"| HOST
    DEVOPS -->|"GitOps Push"| GITOPS
    OBS -->|"Scrape Metrics, Logs & Traces"| WORKER
```

### Охват инструментов практики

| Слой | Инструменты на стенде | Практическая ценность для будущего прода |
|---|---|---|
| **Виртуализация и IaC** | `VMware Workstation 26`, `vmrun.exe`, `cloud-init`, `Ansible` | Повторяемое создание и настройка нод с нуля без ручных ошибок. |
| **Сеть и безопасность хоста** | `netplan`, `/etc/hosts`, `nftables` | Чёткое разделение: `netplan` задаёт IP, `nftables` защищает порты, а CNI рулит трафиком подов. |
| **Кластер и CNI** | `RKE2`, `Cilium` (`eBPF`, `kubeProxyReplacement`), `Hubble UI`, `CoreDNS` | Настоящий без-kube-proxy кластер и визуальная отладка сетевых пакетов через Hubble. |
| **Вход и сертификаты** | `Kubernetes Gateway API` (`Gateway`, `HTTPRoute`), `Cilium L2 VIP`, `cert-manager` | Отработка таймаутов `900s`, загрузки файлов `512Mi` и внутреннего корпоративного TLS. |
| **Данные и хранение** | `PostgreSQL`, `Redis`, `MinIO S3`, `local-path` PV/PVC | Полный вынос состояния на отдельную ноду с нулевым риском потери данных при падении воркера. |
| **Observability** | `Prometheus`, `Grafana`, `Alertmanager`, `Loki`, `Promtail`, `OpenTelemetry Collector`, `Tempo` | Единое окно: метрики → алерты → JSON-логи → распределённые трейсы (`trace_id`). |
| **DevSecOps & MLOps** | `GitLab CE`, `Kaniko`, `Trivy Operator`, `SealedSecrets`, `Keycloak`, `NetworkPolicy`, `ArgoCD`, `eval_gate.py` | Полный корпоративный цикл от коммита в Git и проверки качества LLM до автосинхронизации в K8s. |

---

## 2. Полное обоснование целесообразности данного мероприятия

Поднятие учебного предпродового полигона на VMware Workstation — это **инженерно и экономически строго целесообразный шаг** перед развёртыванием боевого сервера.

### Причина 1. Снижение цены ошибки с «миллионов рублей и простоя отдела» до «нуля»
На реальном сервере (Threadripper PRO + 2×RTX PRO 6000 Blackwell) каждая ошибка конфигурации стоит времени простоя дорогого оборудования и срыва сроков внедрения. Полигон позволяет **заранее и бесплатно** отловить 7 самых частых проблем гибридного Kubernetes:
1. Конфликт `nftables` с eBPF/Cilium или `kube-proxy` на Ubuntu 24.04.
2. Потерю `HTTP 413` / обрыв длинных загрузок при настройке `Gateway API` (таймауты `900s` и body limit).
3. Ошибки `Read-only file system` при записи настроек приложения в смонтированный `ConfigMap`.
4. Поведение `Prometheus + Alertmanager + Loki` при реальном аварийном выключении `k8s-worker-01` (проверка, что мониторинг и данные на `k8s-infra-01` действительно выживают).
5. Настройку `OpenTelemetry` сквозь `ThreadPoolExecutor` и фоновые очереди задач.
6. Подключение `Keycloak` + `oauth2-proxy` + `cert-manager` без реального корпоративного домена на этапе отладки.
7. Отладку полного конвейера `GitLab CI → Kaniko → Trivy → ArgoCD` до подключения корпоративного GitLab.

### Причина 2. Идеальная достаточность локального железа (без риска для текущей работы)
Текущая рабочая станция имеет **127.7 GB RAM** (свободно **106.4 GB**) и **778.7 GB** на диске при 32 потоках `i9-14900K`.
- Весь 4-нодовый стенд потребляет **~42–44 GB RAM** (остаётся >60 GB свободной памяти для Windows и IDE).
- Используются **linked clones** в VMware Workstation: все 4 ВМ занимают на диске в 3–4 раза меньше места, чем полные копии, и поднимаются за секунды.
- Работающий переводчик на RTX 5080 вообще не затрагивается.

### Причина 3. Профессиональный рост и отчуждаемость артефактов
Когда один специалист закрывает роли Python/AI-инженера и DevOps/MLOps-платформы, тренировка на собственном полигоне:
- **Ускоряет боевой запуск в 3–4 раза:** все Ansible-плейбуки, K8s-манифесты и CI/CD-шаблоны уже обкатаны на живом Ubuntu 24.04 + RKE2 + Cilium, а на реальный сервер остаётся лишь накатить драйвер NVIDIA Blackwell 570+ и `vLLM`.
- **Создаёт готовое портфолио компетенций** (RKE2, Cilium eBPF, Gateway API, Loki, OTel/Tempo, Keycloak, SealedSecrets, ArgoCD) — реальную основу для аргументации Senior/Lead-компенсации.

### Оценка рисков и времени (Cost vs Benefit)

```mermaid
xychart-beta
    title "Трудозатраты на отладку до прода vs на боевом сервере (часы простоев и правок)"
    x-axis ["Сеть/nftables/Cilium", "Gateway API/SSO", "Loki/OTel/Prometheus", "GitLab->ArgoCD", "Отказы и бэкапы"]
    y-axis "Трудозатраты / риск срыва (часы)" 0 --> 30
    bar [4, 5, 6, 6, 4]
    line [14, 18, 16, 22, 26]
```
*(Столбцы — спокойная отработка на локальном полигоне VMware Workstation; линия — отладка «по живому» на боевом контуре с горящими сроками и ИБ.)*

### Когда полигон НЕ нужен (честная граница)
- Если в компании есть готовый выделенный Dev-кластер Kubernetes с GPU и отдельная команда DevOps, которая всё настраивает сама — дублировать стенд локально не нужно.
- Но в твоём случае (кластера в компании пока нет, ты строишь всё один с нуля и ждёшь закупку железа) **поднятие такого полигона на VMware Workstation — максимально рациональное и окупаемое решение**.
