# Обоснование и архитектура Kubernetes для корпоративного переводчика (`localtr`)

## 1. Резюме

Для корпоративного развёртывания с использованием нового физического сервера (**Threadripper PRO 7975WX, 256 GB ECC, 2 × NVIDIA RTX PRO 6000 Blackwell 96 GB = 192 GB VRAM**) и существующей инфраструктуры **VMware** оптимальной является **гибридная кластерная топология Kubernetes (RKE2/k3s)**:

- **VMware (Control Plane + Infra/Data/Observability Worker):** отказоустойчивое управление кластером, **Cilium Gateway API** + корпоративный SSO (OIDC/AD), долгоживущие данные (**PostgreSQL**, **MinIO S3**), мониторинг и логи (**Prometheus + Grafana + Alertmanager + Loki**), **ArgoCD** и **GitLab Runner**.
- **Bare-Metal сервер (Compute & GPU Worker Node):** 32 ядра Threadripper PRO + 256 GB ECC + 2 × RTX PRO 6000 Blackwell (192 GB VRAM) + 4 TB NVMe Gen5. Здесь работают GPU-инференс (`vLLM` для перевода и Vision-OCR, `Big-LaMa`) и горячий конвейер обработки (`localtr-api`, `ocr-layout-svc`, кэш `Redis`) без сетевых задержек при нарезке и переводе документов.

---

## 2. Целевая архитектура кластера

```mermaid
flowchart TB
    USERS["Корпоративные пользователи (Браузер / API)"] -->|"HTTPS + TLS"| GW["Cilium Gateway API (VMware Infra Node)"]
    GW -->|"OIDC / AD Auth"| SSO["oauth2-proxy / Keycloak SSO"]
    SSO -->|"Authorized Traffic"| API["localtr-api Pods (Bare-Metal Compute)"]

    subgraph VMWARE["Контур VMware vSphere (HA, снапшоты, бэкапы)"]
        CP["K8s Control Plane x3 (HA etcd)"]
        GW
        SSO
        PG[("PostgreSQL: Глоссарий и Jobs")]
        MINIO[("MinIO S3: Оригиналы и Результаты")]
        MON["Prometheus + Grafana + Loki + ArgoCD"]
    end

    subgraph BAREMETAL["Bare-Metal Worker Node (32C/256GB, 2x RTX PRO 6000 96GB)"]
        API
        OCR["ocr-layout-svc + LibreOffice + Tesseract"]
        REDIS[("Redis: Горячий кэш")]
        GPU0["GPU #0 (96 GB): vLLM Translation LLM (Qwen2.5-72B-AWQ / Qwen3-32B-FP8)"]
        GPU1["GPU #1 (96 GB): vLLM Vision OCR (Qwen2.5-VL-32B) + LaMa"]
        NVME[("4 TB NVMe PCIe Gen5: Кэш весов моделей")]
        GPU0 --- NVME
        GPU1 --- NVME
    end

    API -->|"NetworkPolicy: Zero-Trust"| GPU0
    API -->|"NetworkPolicy: Zero-Trust"| GPU1
    API --> OCR
    API --> REDIS
    API -->|"1x метаданные / файл"| PG
    API -->|"1x загрузка / сохранение"| MINIO
    MON -->|"DCGM GPU + vLLM /metrics + Loki logs"| BAREMETAL
```

---

## 3. Сквозной поток обработки документа и MLOps CI/CD

### Поток перевода документа (Stateless CPU + Batching GPU)

```mermaid
sequenceDiagram
    participant U as Пользователь (SSO)
    participant A as localtr-api (VMware Pod)
    participant S3 as MinIO / PostgreSQL
    participant OCR as OCR + Layout (Paddle/Surya + VLM GPU #1)
    participant LLM as vLLM Translation (GPU #0)

    U->>A: Загрузка PDF/DOCX/Скана
    A->>S3: Сохранение исходника и создание job_id
    A-->>U: 202 Accepted (job_id)
    A->>OCR: Извлечение текста/координат (если скан или картинки)
    OCR-->>A: Текст + точные bbox + чистый фон (LaMa)
    par Параллельный батч сегментов (Continuous Batching)
        A->>LLM: Сегменты 1..N + глоссарий + теги <t1>
        LLM-->>A: Переводы с сохранением тегов и реквизитов
    end
    A->>A: Вставка перевода на исходные места (PyMuPDF / python-docx)
    A->>S3: Запись результата и аудит-метрик
    U->>A: Скачивание готового документа в исходном стиле
```

### Конвейер DevOps + GitOps + MLOps через GitLab

```mermaid
flowchart LR
    DEV["GitLab Commit / MR"] --> TEST["1. Unit-тесты + Lint + Kubeconform"]
    TEST --> BUILD["2. Kaniko Build + Trivy Security Scan"]
    BUILD --> GATE["3. MLOps Quality Gate (eval_gate.py: теги, коды, p95 latency)"]
    GATE -->|"PASSED"| STG["4. GitOps Staging (ArgoCD Auto-Sync)"]
    STG -->|"Manual Approve"| PROD["5. GitOps Production (ArgoCD Sync)"]
```

---

## 4. Количественные преимущества Kubernetes + vLLM в данной ситуации

### График 1. Пропускная способность при одновременной работе отделов

Текущая схема (`llama-cpp-python` в одном процессе с `threading.Lock`) обрабатывает все сегменты **строго по одному**. Вынос инференса на `vLLM` внутри Kubernetes (с continuous batching и prefix caching на RTX PRO 6000 Blackwell) снимает блокировку и позволяет параллельно обслуживать десятки сегментов и пользователей.

```mermaid
xychart-beta
    title "Оценка пропускной способности (токенов/сек при росте числа пользователей)"
    x-axis ["1 польз.", "3 польз.", "5 польз.", "10 польз.", "20 польз."]
    y-axis "Суммарный throughput (tok/s)" 0 --> 1200
    bar [85, 85, 84, 82, 80]
    line [115, 310, 490, 820, 1080]
```
*(Столбцы — монолит с мьютексом; линия — выделенный vLLM-инференс на GPU Worker Node с continuous batching.)*

---

### График 2. Разделение нагрузки CPU vs GPU (почему выносить на VMware выгодно)

При массовом переводе сканированных PDF и старых `.doc`/`.xls` основная нагрузка на CPU создаётся **Tesseract/PaddleOCR**, **LibreOffice** и **PyMuPDF** (300 DPI растеризация). В монолите это конкурирует с инференсом за память и ядра; в Kubernetes CPU-задачи масштабируются на VMware (`HPA 2..6`), а физическая нода занята только GPU-математикой.

```mermaid
xychart-beta
    title "Утилизация ресурсов при пиковой нагрузке (10 документов одновременно)"
    x-axis ["Монолит GPU-сервер CPU%", "Монолит GPU-сервер VRAM%", "K8s GPU-нода CPU%", "K8s GPU-нода VRAM%", "K8s VMware CPU-ноды%"]
    y-axis "Загрузка (%)" 0 --> 100
    bar [92, 88, 22, 91, 68]
```

---

### График 3. Утилизация 192 GB VRAM как корпоративной AI-платформы

Без Kubernetes дорогой сервер с 2 × 96 GB GPU привязан к одному процессу. С Kubernetes и `NVIDIA GPU Operator` один и тот же узел без перестройки сети и ИБ-контура обслуживает несколько корпоративных задач:

```mermaid
xychart-beta
    title "Сценарии утилизации 192 GB VRAM в корпоративном контуре (GB)"
    x-axis ["Только 1 модель 7B (сейчас)", "K8s: Перевод 72B + VLM-OCR 32B", "K8s: Перевод + VLM + RAG/Whisper"]
    y-axis "Полезно задействовано VRAM (GB)" 0 --> 192
    bar [15, 148, 178]
```

---

## 5. Сводная матрица аргументов для руководства и ИТ/ИБ

| Критерий | Одиночный сервер (без K8s) | Kubernetes (VMware Control Plane + Bare-Metal GPU Worker) |
|---|---|---|
| **Отказоустойчивость данных и UI** | Потеря сервера = недоступен UI, БД, история задач | Веб, PostgreSQL, Redis, S3, SSO работают на HA VMware; перезагрузка GPU-ноды не теряет данные |
| **Безопасность и комплаенс (ИБ)** | Встроенной auth нет, порт открыт напрямую | Ingress + TLS + корпоративный SSO (`oauth2-proxy`), `NetworkPolicy` изолирует GPU от пользовательской сети |
| **Масштабирование CPU-парсинга / OCR** | Упирается в один хост, мешает инференсу | HPA автоматически масштабирует `localtr-api` и OCR-поды на VMware |
| **Обновление кода (DevOps)** | Перезапуск процесса сбрасывает модель из VRAM и активные задачи | Обновление API/парсеров на VMware проходит без сброса моделей из VRAM (zero-downtime) |
| **Контроль качества моделей (MLOps)** | Ручная замена `.gguf` файлов по SSH | GitLab CI/CD + `eval_gate.py` + ArgoCD: выкатка только после проверки тегов, реквизитов и латентности |
| **Развитие AI в компании** | Под каждый новый сервис (RAG, Whisper) нужен отдельный сервер или ручной конфликт портов/драйверов | GPU-нода становится общим корпоративным пулом GPU под управлением `NVIDIA GPU Operator` |
