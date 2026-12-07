# Corporate Kubernetes + DevOps/MLOps Deployment Kit (`localtr`)

Изолированный комплект инфраструктуры как кода (IaC), контейнерных образов, Kubernetes/GitOps-манифестов, GitLab CI/CD + MLOps-пайплайнов и архитектурной документации для корпоративного развёртывания локального переводчика документов.

> **Важно:** Локальный экземпляр сервиса в корне репозитория этим каталогом **не затрагивается**.

## Топология

- **VMware vSphere (Control Plane + Infra/Data/Observability):** Kubernetes Control Plane (3 VM для HA etcd или 1 VM для старта) + Infra/Data Worker (Cilium **Gateway API**, `oauth2-proxy` SSO, **PostgreSQL**, **MinIO S3**, **Prometheus + Grafana + Alertmanager + Loki**, ArgoCD, GitLab Runner).
- **Bare-Metal сервер (Compute & GPU Worker Node):** Ubuntu 24.04/26.04 LTS, AMD Ryzen Threadripper PRO 7975WX (32C/64T), 256 GB DDR5 ECC, **2 × NVIDIA RTX PRO 6000 Blackwell 96 GB (192 GB VRAM)**, 1 TB + 4 TB NVMe Gen5. На ноде работают GPU-нагрузки и горячий конвейер перевода (`vLLM` на GPU #0/#1, `ocr-layout-svc`, `localtr-api`, `Redis` кэш).

## Структура каталога

- [`docs/K8S_ARCHITECTURE_AND_BENEFITS.md`](docs/K8S_ARCHITECTURE_AND_BENEFITS.md) — обоснование и преимущества Kubernetes в данной топологии (с архитектурными схемами и графиками).
- [`docs/KUBEADM_PRODUCTION_CLUSTER_GUIDE.md`](docs/KUBEADM_PRODUCTION_CLUSTER_GUIDE.md) — пошаговая инструкция развёртывания боевого кластера через **`kubeadm`** (по официальной документации Kubernetes) под нашу задачу с 2×RTX PRO 6000 Blackwell.
- [`docs/MODELS_AND_LAYOUT_OCR_GUIDE.md`](docs/MODELS_AND_LAYOUT_OCR_GUIDE.md) — выбор моделей под 2 × 96 GB Blackwell для максимального качества перевода, OCR на картинках/сканах и сохранения вёрстки.
- [`docs/TECH_STACK_INVENTORY.md`](docs/TECH_STACK_INVENTORY.md) — полный перечень используемых технологий, языков, библиотек и сервисов.
- [`docs/FULL_FILE_BY_FILE_GUIDE.md`](docs/FULL_FILE_BY_FILE_GUIDE.md) — подробное руководство по каждому файлу ядра `localtr/` и комплекта `deploy/`.
- [`docker/`](docker/) — production-образы (`app-cpu.Dockerfile`, `gpu-llama-blackwell.Dockerfile`, `ocr-vision-service.Dockerfile`).
- [`iac/terraform/`](iac/terraform/) — Terraform для развёртывания ВМ в VMware vSphere.
- [`iac/ansible/`](iac/ansible/) — Ansible-плейбуки настройки Ubuntu + NVIDIA Blackwell (`CUDA 12.8+`, драйвер `570+`) + RKE2/Cilium + GPU Operator.
- [`k8s/`](k8s/) — Kustomize-манифесты (`base` с **Gateway API** + `overlays/staging` + `overlays/prod`).
- [`gitops/`](gitops/) — ArgoCD `Application` манифесты.
- [`gitlab/`](gitlab/) — `.gitlab-ci.yml` (DevOps + MLOps пайплайн) и инструкция по раннерам/переменным.
- [`mlops/`](mlops/) — реестр моделей (`models_registry.yaml`), автоматический MLOps Quality Gate (`eval_gate.py`) и алерты Prometheus/Grafana.
- [`pilot/`](pilot/README.md) — **пилотный прототип** будущей продакшен-платформы на **VMware Workstation** (5 ВМ Ubuntu 26.04.1 LTS, `mgmt-01`, `kubeadm` v1.36, `Calico`, `Istio`, `GitLab`, `ArgoCD`, `OTel/Jaeger/Loki`).
- [`hybrid-yc/`](hybrid-yc/README.md) — **гибридный периметр в Yandex Cloud** (Terraform VPC/DNS/VM + Ansible WireGuard + Nginx + Let's Encrypt TLS + graceful fallback при выключенном локальном GPU/K8s-узле).

## Быстрый старт (порядок внедрения)

1. Подготовить ВМ на VMware: `cd iac/terraform && terraform init && terraform apply`.
2. Настроить ОС, драйверы NVIDIA Blackwell и кластер RKE2: `cd iac/ansible && ansible-playbook -i inventory.ini playbook-gpu-worker.yml && ansible-playbook -i inventory.ini playbook-k8s-cluster.yml`.
3. Настроить секреты на базе `k8s/base/secrets.example.yaml` (рекомендуется SealedSecrets / External Secrets).
4. Подключить GitLab CI/CD (`gitlab/.gitlab-ci.yml`) и ArgoCD (`gitops/`).
5. Прогнать MLOps Quality Gate (`mlops/eval_gate.py`) при выборе или обновлении весов моделей.
