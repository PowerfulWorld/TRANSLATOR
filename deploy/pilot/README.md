# Pilot: Пилотный прототип продакшен-платформы (`VMware Workstation`)

Локальный **пилотный прототип (`pilot`)** будущей промышленной Kubernetes/DevOps/MLOps-инфраструктуры на рабочей станции (`Intel i9-14900K`, `128 GB RAM`, `VMware Workstation 26`) **без вмешательства в работающий сервис на порту 80**.

## Состав пилота (5 ВМ Ubuntu 26.04.1 LTS)

| ВМ | IP | vCPU / RAM / Disk | Роль |
|---|---|---|---|
| `mgmt-01` | `192.168.92.10` | 2 vCPU / 2 GB / 25 GB | Admin / Bastion: `terraform`, `ansible`, `kubectl v1.36`, `helm`, `istioctl` |
| `k8s-cp-01` | `192.168.92.21` | 4 vCPU / 6 GB / 40 GB | Control Plane (`kubeadm` v1.36): `etcd`, `kube-apiserver`, `kube-controller-manager`, `kube-scheduler` |
| `k8s-infra-01` | `192.168.92.31` | 6 vCPU / 14 GB / 80 GB | Infra/Data/Observability (`role=infra`): PostgreSQL, MinIO, Prometheus, Grafana, Alertmanager, Loki, Jaeger, OTel, ArgoCD, Kiali, MetalLB |
| `k8s-worker-01` | `192.168.92.50` | 8 vCPU / 14 GB / 60 GB | App Worker (`role=app`): CPU LLM (`llama-cpu`), `llm-gateway-api` (`v1`/`v2`), `localtr-api`, sidecar `istio-proxy` |
| `devops-01` | `192.168.92.60` | 4 vCPU / 12 GB / 60 GB | Внешний CI/CD контур: GitLab CE, Container Registry, GitLab Runner (Kaniko/Trivy) |

## Две траектории в этом каталоге

1. **Основной пошаговый практикум (`kubeadm` v1.36 + `Calico` + `Istio` + `OTel/Jaeger/Loki`):**
   - [`scope1-iac/`](scope1-iac/terraform/main.tf) — **Скоуп 1**: Terraform (с заделом под миграцию `tfstate` в S3 MinIO), [`bootstrap-mgmt.sh`](scope1-iac/bootstrap-mgmt.sh) и Ansible [`playbook-01-kubeadm-prep.yml`](scope1-iac/ansible/playbook-01-kubeadm-prep.yml).
   - [`llm-gateway/`](llm-gateway/app.py) — DevSecOps-микросервис (FastAPI, `pytest`, `ruff`, `bandit`, non-root `Dockerfile`, `.gitlab-ci.yml` с `Kaniko`/`Trivy` и [`argocd-app.yaml`](llm-gateway/argocd-app.yaml)).
   - [`k8s-istio/`](k8s-istio/istio-security-and-canary-gateway-api.yaml) — манифесты Service Mesh (`PeerAuthentication STRICT`, `AuthorizationPolicy`, `Gateway` + `HTTPRoute` Canary 90/10, `Telemetry`) и стека наблюдаемости (`OTel Collector`, `Grafana Loki + Jaeger`).
   - [`exercises/KUBEADM_ISTIO_FULL_ROADMAP.md`](exercises/KUBEADM_ISTIO_FULL_ROADMAP.md) — **полное пошаговое мастер-руководство** от настройки сети и `kubeadm` до Istio Service Mesh, GitLab/ArgoCD GitOps и сквозной трассировки.
2. **Альтернативный быстрый трек (`RKE2` + `Cilium Gateway API`):**
   - [`ansible/`](ansible/inventory.lab.ini) + [`k8s/`](k8s/gateway-api-cilium-l2.yaml) + [`exercises/PRACTICE_RUNBOOK.md`](exercises/PRACTICE_RUNBOOK.md) — полностью автоматизированная сборка RKE2 + Cilium eBPF (ближе к боевому `deploy/iac/`).

## Общие файлы

- [`docs/LAB_PROJECT_AND_FEASIBILITY.md`](docs/LAB_PROJECT_AND_FEASIBILITY.md) — описание проекта-полигона и обоснование целесообразности.
- [`docs/ARCHITECTURE_AND_STAGE_CHRONICLE.md`](docs/ARCHITECTURE_AND_STAGE_CHRONICLE.md) — **полная хронология этапов (0–7)**: что сделано, функционал и зачем каждый этап нужен в проекте + карта IP/портов.
- [`docs/PLATFORM_CHEATSHEET_AND_METRICS.md`](docs/PLATFORM_CHEATSHEET_AND_METRICS.md) — **шпаргалка-справочник**: все сервисы слой за слоем, ключевые команды и главные метрики PromQL / LogQL.
- [`docs/LAB_PROGRESS_AND_TROUBLESHOOTING.md`](docs/LAB_PROGRESS_AND_TROUBLESHOOTING.md) — живой журнал прогресса, все встреченные ошибки («грабли») и исправленная шпаргалка для оставшихся клонов.
- [`docs/GIT_AND_HABR_PUBLISHING_PLAN.md`](docs/GIT_AND_HABR_PUBLISHING_PLAN.md) — пошаговый план публикации в публичный Git (теги `step-00`–`step-07`), матрица галочек установщика Ubuntu 26.04.1 и структура статьи для Habr.
- [`.gitignore.example`](.gitignore.example) — шаблон `.gitignore` для публичного учебного репозитория.
- [`vmware/`](vmware/create_lab_vms.ps1) — автоматизация создания/остановки 5 ВМ в VMware Workstation через `vmrun.exe`.
