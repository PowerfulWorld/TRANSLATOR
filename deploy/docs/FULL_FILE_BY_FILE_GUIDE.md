# Полное руководство по всем файлам проекта (`localtr/` + `deploy/`)

Документ описывает **каждый файл** как работающего приложения в `localtr/`, так и нового комплекта развёртывания в `deploy/` (Docker, Terraform, Ansible, Kubernetes/Kustomize, ArgoCD, GitLab CI/CD, MLOps): **что внутри** и **почему реализовано именно так**.

---

## Часть I. Работающее приложение (`localtr/` и корневые файлы)

### 1. Точка входа, конфигурация, логи и старый деплой

#### [`localtr/__init__.py`](../../localtr/__init__.py)
- **Что внутри:** Метаданные пакета — `__version__ = "1.0.0"` и `APP_NAME = "LocalTranslator"`.
- **Почему так:** `APP_NAME` используется в `config.py` для выбора пользовательской папки конфигурации (`%APPDATA%\LocalTranslator` на Windows и `~/.config/LocalTranslator` на Linux), чтобы настройки переживали обновления кода.

#### [`localtr/config.py`](../../localtr/config.py)
- **Что внутри:** Словарь `DEFAULTS`, рекурсивное слияние `_deep_merge`, потокобезопасный класс `Config` с `threading.RLock()` и синглтон `get_config()`. Определяет пути (`upload_dir`, `output_dir`, `glossary_db`, `log_dir`), параметры сервера, модели (`n_ctx`, `type_k`, `type_v`, `backend`), сэмплинга, глоссария, документов и OCR.
- **Почему так:**
  - Многоуровневые настройки (`DEFAULTS` + пользовательский JSON) гарантируют, что при добавлении новых опций в коде старый `settings.json` не упадёт по `KeyError`.
  - Атомарная запись в `save()` через временный `.tmp` + `replace()` защищает JSON от повреждения при аварийном завершении.
  - Значения по умолчанию (`n_ctx=8192`, `type_k/v=q8_0`, `temperature=0.1`, `repeat_penalty=1.05`) откалиброваны под 16 GB VRAM RTX 5080 и строгую повторяемость юридических терминов.

#### [`localtr/logging_setup.py`](../../localtr/logging_setup.py)
- **Что внутри:** `JsonFormatter`, `setup_logging()` с `RotatingFileHandler` (5 MB × 5 файлов) и `StreamHandler` (с принудительной перекодировкой консоли Windows в UTF-8).
- **Почему так:** Файл лога пишется построчно в JSON (чтобы автоматика могла агрегировать поля `format`, `seconds`, `literals_altered`, `ocr_pages`), а консоль остаётся человекочитаемой. `sys.stderr.reconfigure(encoding="utf-8")` предотвращает `UnicodeEncodeError` в Windows `cp1252`/`cp866`.

#### [`run_server.py`](../../run_server.py)
- **Что внутри:** CLI-обёртка запуска сервера (`--host`, `--port`, `--model`, `--backend`, `--debug`), пробрасывающая аргументы в `Config` и вызывающая `localtr.server.app.run()`.
- **Почему так:** Позволяет запускать один и тот же сервер и из командной строки/systemd/Docker, и как дочерний процесс из Tkinter GUI.

#### [`requirements.txt`](../../requirements.txt)
- **Что внутри:** Зависимости веб-слоя (`Flask`, `flask-cors`, `waitress`), документов (`python-docx`, `pymupdf`, `pdfplumber`, `pypdf`, `odfpy`, `openpyxl`, `python-pptx`, `beautifulsoup4`, `lxml`), OCR (`pytesseract`, `pillow`, `pdf2image`), морфологии (`pymorphy3`), GUI (`tkinterdnd2`) и тестов (`pytest`).
- **Почему так:** `llama-cpp-python` намеренно **исключён** из `requirements.txt` — при обычном `pip install` он скачивает колесо без ядер `sm_120` (Blackwell), что даёт молчаливый откат на CPU или ошибку CUDA.

#### Корневые [`Dockerfile`](../../Dockerfile), [`docker-compose.yml`](../../docker-compose.yml), [`localtr.service`](../../localtr.service)
- **Что внутри:** Черновые шаблоны одиночного контейнера/systemd-юнита под `llama-cpp-python`.
- **Почему в новом контуре заменены на `deploy/`:** Корневой `Dockerfile` базируется на `cuda:12.6.3` (не поддерживает Blackwell `sm_120`), ссылается на `python3.10/dist-packages` и несуществующий `/api/status`. Новые production-образы вынесены в `deploy/docker/`.

---

### 2. Серверный слой, веб-интерфейс и настольный GUI

#### [`localtr/server/app.py`](../../localtr/server/app.py)
- **Что внутри:** Flask REST API (`create_app()`, `run()` через Waitress `threads=8, channel_timeout=1200`). Эндпоинты: `/api/health`, `/api/model/load|unload|status`, `/api/translate`, `/api/detect`, `/api/alternatives`, `/api/refine`, `/api/document`, `/api/jobs*`, `/api/glossary*`, `/api/config`, `/api/shutdown` и раздача статики `localtr/web/`.
- **Почему так и известные ограничения:**
  - `Waitress` выбран как простой кроссплатформенный WSGI-сервер, работающий на Windows без `gunicorn`/`uwsgi`.
  - Документы выполняются асинхронно (`202 Accepted` + `job_id`), так как перевод многостраничного PDF превышает любой HTTP-таймаут.
  - **Текущие долги для K8s:** `get_translator()` инициализирует только `MockBackend` или `LlamaBackend` (без `ServerBackend`), в `/api/document` есть `importlib.reload()` и заглушка `is_complex = False`, а JSON-режим `{"path": ...}` разрешает чтение произвольного файла с сервера без аутентификации.

#### [`localtr/server/jobs.py`](../../localtr/server/jobs.py)
- **Что внутри:** `Job` (состояние, прогресс `0..1`, `stage`, `threading.Event` для отмены) и `JobRegistry` (хранит последние 50 задач в словаре `_jobs` в памяти, запускает каждую задачу в отдельном daemon-потоке).
- **Почему так:** Для локального односерверного запуска не требовалась внешняя БД. Для Kubernetes с несколькими репликами это нужно переносить в Redis/PostgreSQL.

#### [`localtr/web/index.html`](../../localtr/web/index.html), [`app.js`](../../localtr/web/app.js), [`i18n.js`](../../localtr/web/i18n.js), [`styles.css`](../../localtr/web/styles.css)
- **Что внутри:** Автономный SPA-интерфейс (без React/сборщика, 0 обращений к внешним CDN): вкладки «Текст», «Документы», «Глоссарий», polling статуса (`/api/health` каждые 3.5 с, `/api/jobs/<id>` каждые 600 мс), двуязычный интерфейс RU/EN.
- **Почему так:** По требованиям офлайн-контура веб-интерфейс не должен тянуть ни шрифты Google, ни внешние JS-библиотеки (проверяется тестом `test_no_external_resources`).

#### [`localtr/gui/app.py`](../../localtr/gui/app.py), [`client.py`](../../localtr/gui/client.py), [`i18n.py`](../../localtr/gui/i18n.py)
- **Что внутри:** Настольное приложение на Tkinter (`TranslatorApp` с 4 вкладками), `ApiClient` (HTTP-клиент к Flask API) и `ServerProcess` (автозапуск/остановка локального сервера).
- **Почему так:** Десктоп и браузер работают через **единый REST API** — это гарантирует общие настройки, глоссарий и отсутствие второй копии модели в VRAM.

---

### 3. Движок перевода (`localtr/engine/`)

#### [`localtr/engine/pipeline.py`](../../localtr/engine/pipeline.py)
- **Что внутри:** Центральный оркестратор `Translator` (`translate_text`, `translate_items`, `alternatives`, `refine`), `TextItem`, `Stats` и кэш `_cache`.
- **Почему так:** Единая точка входа для всех форматов. `ThreadPoolExecutor(pipeline_workers=4)` параллельно прогоняет поиск по глоссарию, проверку кэша и фильтрацию пустых/цифровых сегментов, в то время как сам вызов `LlamaBackend` сериализуется внутри бэкенда.

#### [`localtr/engine/prompt.py`](../../localtr/engine/prompt.py)
- **Что внутри:** Системные шаблоны `SYSTEM_TEMPLATE_RU_EN` / `SYSTEM_TEMPLATE_EN_RU`, стили (`legal`, `technical`, `business`, `general`), построители сообщений для перевода, альтернатив, перефразирования и `clean_output()` (очистка `<think>`, преамбул и маркеров `<<<TEXT>>>`).
- **Почему так:** Делимитеры `<<<TEXT>>> ... <<<END>>>` и жёсткие инструкции снижают болтовню 7B–14B моделей. Доменно-специфичные термины выносятся в SQLite-глоссарий.

#### [`localtr/engine/chunker.py`](../../localtr/engine/chunker.py)
- **Что внутри:** Потеря-свободный сплиттер `split_sentences()` (учитывает `RU_ABBREV`, `EN_ABBREV`, `WEAK_ABBREV`, инициалы и нумерацию `1.`), оценщик токенов `estimate_tokens()` и `build_chunks()`.
- **Почему так:** Вместо классического RAG-перекрытия чанков (где одно предложение переводится дважды по-разному и ломает склейку), предыдущие предложения передаются как **непереводимый контекст**, а сами чанки склеиваются простой конкатенацией.

#### [`localtr/engine/inline.py`](../../localtr/engine/inline.py)
- **Что внутри:** `Run`, `InlineText`, `pack()`, `unpack()`, `tags_match()`, `repair()`.
- **Почему так:** Переводить каждый `Run` (полужирный, курсив, цветной фрагмент) отдельно нельзя — теряется контекст предложения. Поэтому абзац упаковывается в одну строку с тегами `<t1>...</t1>`, а самый длинный (доминантный) стиль остаётся без тегов — модель ошибается намного реже. Непереводимые объекты (поля, сноски, картинки) прячутся в `<x1/>`.

#### [`localtr/engine/literals.py`](../../localtr/engine/literals.py)
- **Что внутри:** Детектор и защита реквизитов (`protect()`, `restore()`, `append_missing()`), а также `audit()` — поиск гомоглифов (`mixed_script`, `inconsistent_script`, `altered`).
- **Почему так:** LLM систематически «исправляют» кириллическую `БП-002151` на латинскую `BP-002151` или путают гомоглифы (`А`, `В`, `Е`, `К`, `М`, `Н`, `О`, `Р`, `С`, `Т`, `Х`). Поэтому реквизиты вырезаются в `<c1/>` до модели и вставляются обратно побайтово.

#### [`localtr/engine/acronyms.py`](../../localtr/engine/acronyms.py)
- **Что внутри:** `PROTECTED_ACRONYMS` (`VIN`, `PIN`, `ПТС`, `ПСМ`, `ИНН`, `ОГРН`, `ООО` и др.), таблица транслитерации по **ГОСТ 7.79-2000 (система Б)**, исключения `TRANSLITERATION_OVERRIDES` и класс `AcronymShield` (маркер `<a{n}/>`).
- **Почему так:** Модели часто заменяют редкий `PIN` на статистически более частый `VIN` или `ПТС` на `VIN`. `AcronymShield` скрывает их от модели на время перевода.

#### [`localtr/engine/glossary.py`](../../localtr/engine/glossary.py)
- **Что внутри:** `Glossary` поверх SQLite с потокобезопасной блокировкой, лемматизатор `lemma()` на `pymorphy3` (и суффиксным фолбэком для английского) и три режима: `prompt`, `placeholder` (`<g7/>`), `hybrid`.
- **Почему так:** Без лемматизации термин «договор» не найдётся в формах «договора», «договором». Гибридный режим совмещает естественность (промпт) и обязательность (пост-проверка).

#### [`localtr/engine/consistency.py`](../../localtr/engine/consistency.py)
- **Что внутри:** `build_document_glossary()` — предварительный сбор повторяющихся терминов документа (2–4 слова, частота ≥ 2), их однократный перевод и аудит расхождений (`Divergence`).
- **Почему так:** Чтобы «зав. №» в одном документе не переводился на 1-й странице как `factory number`, а на 10-й как `serial number` при независимом переводе сегментов.

#### [`localtr/engine/verification.py`](../../localtr/engine/verification.py)
- **Что внутри:** `verify_and_heal_pipeline()` — 4-этапная постобработка: лечение потерянных `<tN>`-тегов через двуязычный словарь `DICTIONARY_RU_TO_EN`/`EN_TO_RU`, зачистка утечек исходного алфавита, выравнивание границ пунктуации и проверка паритета чисел.
- **Почему так:** Страховка для 7B–14B моделей, которые иногда роняют закрывающий тег или оставляют непереведённое служебное слово внутри `<t1>`.

#### `localtr/engine/backends/`: [`base.py`](../../localtr/engine/backends/base.py), [`llama.py`](../../localtr/engine/backends/llama.py), [`server.py`](../../localtr/engine/backends/server.py), [`mock.py`](../../localtr/engine/backends/mock.py)
- **Что внутри:** Абстракция `Backend` и 3 реализации:
  - `LlamaBackend` — встроенный `llama-cpp-python` с `RLock`, маппингом `flash_attn_type` под форк `0.3.49` и `q8_0` KV-кэшем.
  - `ServerBackend` — OpenAI-compatible HTTP-клиент (поддерживает и текстовый чат, и multimodal `describe_image` для VLM OCR).
  - `MockBackend` — детерминированная заглушка, транслитерирующая текст с сохранением тегов (для 228 автотестов без GPU).
- **Почему так:** Единый интерфейс позволяет тестировать весь документный конвейер на CPU в CI, а в проде переключаться на внешний сервер моделей (`vLLM` / `llama-server`).

---

### 4. Обработчики документов и OCR (`localtr/docs/`)

#### [`localtr/docs/base.py`](../../localtr/docs/base.py) и [`service.py`](../../localtr/docs/service.py)
- **Что внутри:** Контракт `DocumentHandler` (`load` → `extract` → `apply` → `save`), `Segment`, правила именования выходных файлов (`output_suffix_for` с направлением и таймстампом), маршрутизатор `translate_document()` и статистика `DocumentResult`.
- **Почему так:** Таймстамп и языковой тег в имени файла предотвращают перезапись оригинала или предыдущего перевода.

#### [`localtr/docs/pdf_handler.py`](../../localtr/docs/pdf_handler.py)
- **Что внутри:** Самый крупный модуль (1 462 строки). Группирует спаны в строки и логические юниты без пересечения границ колонок, определяет таблицы/ячейки/буллеты, на OCR-страницах вычищает векторные глифы (`strip_vector_glyphs` через парсинг content stream и Form XObjects), затирает старый текст redaction-аннотациями или `cv2.inpaint`, вычисляет `_target_rect()` с обходом соседей и рисует HTML-боксы через `pymupdf` с авто-уменьшением шрифта (до `pdf_min_font_scale=0.45`) и перепривязкой гиперссылок.
- **Почему так:** Единственный способ сохранить векторные таблицы, графику и геометрию PDF без пересборки «с нуля».

#### [`localtr/docs/ocr.py`](../../localtr/docs/ocr.py)
- **Что внутри:** Детектор повреждённого текстового слоя (`needs_ocr`: PUA-символы, `\ufffd`, битая кодировка), `ocr_page_units()` и `ocr_image_boxes()` на базе **Tesseract (300 DPI)** и **RapidOCR (`onnxruntime` с кириллической моделью)**, плюс `_clean_ocr_text()`.
- **Почему так:** Правка PDF на месте требует точных word/line bounding boxes. Обычная VLM их не отдаёт, поэтому используются Tesseract и RapidOCR.

#### [`localtr/docs/docx_handler.py`](../../localtr/docs/docx_handler.py), [`xlsx_handler.py`](../../localtr/docs/xlsx_handler.py), [`pptx_handler.py`](../../localtr/docs/pptx_handler.py), [`odt_handler.py`](../../localtr/docs/odt_handler.py), [`html_handler.py`](../../localtr/docs/html_handler.py), [`text_handler.py`](../../localtr/docs/text_handler.py)
- **Что внутри:** Формат-специфичные in-place обработчики (XML `w:r` в DOCX, `xl/sharedStrings.xml` в XLSX, параграфы и SmartArt в PPTX, `odfpy` текстовые узлы в ODT, BeautifulSoup DOM в HTML, сохранение кодировки/CRLF в TXT/MD/CSV).
- **Почему так:** Редактирование исходного XML/DOM гарантирует сохранность формул, диаграмм, макросов, колонтитулов, стилей и нумерации списков.

#### [`localtr/docs/image_handler.py`](../../localtr/docs/image_handler.py), [`images.py`](../../localtr/docs/images.py), [`fonts.py`](../../localtr/docs/fonts.py), [`convert.py`](../../localtr/docs/convert.py)
- **Что внутри:**
  - `image_handler.py` и `images.py` — OCR картинок (отдельных или встроенных в документ), закрашивание старого текста через `cv2.inpaint(INPAINT_TELEA)` и отрисовка перевода через `PIL` с автоподбором размера.
  - `fonts.py` — упаковка bundled-шрифтов `Liberation` (OFL-1.1) в `pymupdf.Archive` для CSS `@font-face` внутри `insert_htmlbox`. Оригинальные сабсет-шрифты PDF почти никогда не содержат одновременно и кириллицу, и латиницу, а `Liberation` метрически совпадает с Times New Roman / Arial / Courier New.
  - `convert.py` — конвертация устаревших бинарных `.doc`/`.xls`/`.ppt` через LibreOffice `--headless` (или Word COM на Windows для DOCX→PDF) и сборка альтернативных выходных форматов (`pdf_to_docx`, `blocks_to_html`).

---

## Часть II. Новый комплект для Kubernetes, IaC и MLOps (`deploy/`)

### 1. Документация и навигация (`deploy/`)

#### [`deploy/README.md`](../README.md)
- **Что внутри:** Точка входа в комплект, схема разделения VMware ↔ Bare-Metal и пошаговый порядок развёртывания.
- **Почему так:** Даёт инженеру карту всех подсистем без смешивания с работающим Windows-окружением в корне.

#### [`deploy/docs/K8S_ARCHITECTURE_AND_BENEFITS.md`](K8S_ARCHITECTURE_AND_BENEFITS.md)
- **Что внутри:** Обоснование гибридного Kubernetes (VMware Control Plane + CPU-воркеры + Bare-Metal GPU Worker), 3 архитектурных/потоковых Mermaid-диаграммы и 3 сравнительных графика (`xychart-beta`).
- **Почему так:** Готовый материал для защиты проекта перед ИТ, ИБ и руководством.

#### [`deploy/docs/MODELS_AND_LAYOUT_OCR_GUIDE.md`](MODELS_AND_LAYOUT_OCR_GUIDE.md)
- **Что внутри:** Распределение 192 GB VRAM (2 × RTX PRO 6000 Blackwell), сравнение моделей перевода (`Qwen2.5-72B-Instruct-AWQ`, `Qwen3-32B-FP8`, `Gemma-3-27B-IT`, `Qwen3-235B-A22B-FP8`), и трёхуровневый OCR-конвейер (`PaddleOCR/Surya` + `Qwen2.5-VL-32B` + `Big-LaMa`) + график бюджета VRAM.
- **Почему так:** Объясняет, почему одна VLM без координатного детектора ломает вёрстку и как гарантировать точность на сканах и картинках.

---

### 2. Контейнерные образы (`deploy/docker/`)

#### [`deploy/docker/app-cpu.Dockerfile`](../docker/app-cpu.Dockerfile)
- **Что внутри:** Multi-stage образ на `python:3.12-slim-bookworm`. Собирает колёса + `gunicorn`, `psycopg`, `redis`, `boto3`, `opencv-python-headless`, `rapidocr-onnxruntime`; ставит системные `tesseract-ocr` (`rus+eng`), `libreoffice-*`, `poppler-utils`, `fonts-liberation`. Запускается от непривилегированного `USER 10001:10001` на порту `8080`, `HEALTHCHECK` на `/api/health`.
- **Почему так:** Поды приложения живут на **VMware CPU-нодах** и общаются с GPU по сети; им не нужны гигабайты CUDA Toolkit, что делает образ лёгким, быстрым и безопасным по Pod Security Standards.

#### [`deploy/docker/gpu-llama-blackwell.Dockerfile`](../docker/gpu-llama-blackwell.Dockerfile)
- **Что внутри:** Multi-stage образ на `nvidia/cuda:12.8.1-devel-ubuntu24.04` → `runtime-ubuntu24.04`. Компилирует `llama-cpp-python==0.3.16` с флагами `-DGGML_CUDA=on -DCMAKE_CUDA_ARCHITECTURES=120 -DGGML_CUDA_FA_ALL_QUANTS=ON`.
- **Почему так:** Blackwell (`sm_120`) требует **CUDA ≥ 12.8**. Образ оставлен как запасной вариант на случай, если потребуется запускать конкретные GGUF-веса (`HY-MT2`), пока основным движком выступает `vLLM`.

#### [`deploy/docker/ocr-vision-service.Dockerfile`](../docker/ocr-vision-service.Dockerfile)
- **Что внутри:** Образ на `nvidia/cuda:12.8.1-runtime-ubuntu24.04` с PyTorch `cu128`, `fastapi`, `uvicorn`, `surya-ocr`, `paddleocr`, `simple-lama-inpainting`.
- **Почему так:** Выносит тяжёлый координатный OCR и нейросетевое удаление текста (`LaMa`) в отдельный масштабируемый микросервис, не утяжеляя основной веб-бэкенд `localtr-api`. *(Примечание: сам код `ocr_service.py` ещё нужно добавить при реализации сервиса.)*

---

### 3. Infrastructure as Code (`deploy/iac/`)

#### Terraform (`VMware vSphere`): [`main.tf`](../iac/terraform/main.tf), [`variables.tf`](../iac/terraform/variables.tf), [`outputs.tf`](../iac/terraform/outputs.tf), [`terraform.tfvars.example`](../iac/terraform/terraform.tfvars.example)
- **Что внутри:** Декларативное создание в vSphere двух групп ВМ из шаблона Ubuntu 24.04 LTS:
  - `k8s-cp-01..03` (3 ВМ по 4 vCPU / 8 GB RAM / 80 GB — Control Plane + HA etcd);
  - `k8s-cpu-01..02` (2 ВМ по 16 vCPU / 32 GB RAM / 250 GB — CPU-воркеры под веб, OCR, LibreOffice и БД).
- **Почему так:** Размещение Control Plane (3 ноды для кворума etcd) и stateful-сервисов на VMware даёт снапшоты, vMotion и отказоустойчивость, не требуя проброса GPU в гипервизор. `lifecycle { ignore_changes = [clone[0].template_uuid] }` защищает существующие ВМ от пересоздания при обновлении шаблона ОС.

#### Ansible: [`inventory.ini.example`](../iac/ansible/inventory.ini.example), [`group_vars/all.yml`](../iac/ansible/group_vars/all.yml), [`playbook-gpu-worker.yml`](../iac/ansible/playbook-gpu-worker.yml), [`playbook-k8s-cluster.yml`](../iac/ansible/playbook-k8s-cluster.yml)
- **Что внутри:**
  - `playbook-gpu-worker.yml` готовит физический сервер (Ubuntu 24.04): отключает `swap`, настраивает `sysctl` (`ip_forward`, `inotify`, `vm.swappiness=1`), ставит серверный драйвер **NVIDIA 570+**, включает `nvidia-persistenced`, форматирует в **XFS** (`noatime,nodiratime`) и монтирует 4 TB PCIe Gen5 NVMe в `/mnt/nvme-models`.
  - `playbook-k8s-cluster.yml` ставит кластер **RKE2 v1.31.4** с **Cilium CNI** (отключая встроенный ingress), маркирует VMware-воркеры меткой `workload-type=cpu`, а на bare-metal GPU-ноду вешает метку `accelerator=nvidia-rtx-pro-6000-blackwell` и **taint `nvidia.com/gpu=present:NoSchedule`**.
- **Почему так:**
  - `RKE2` — лёгкий корпоративный дистрибутив с фокусом на безопасность (CIS benchmark), проще в поддержке, чем `kubeadm` с нуля.
  - `nvidia-persistenced` не даёт драйверу выгружать состояние GPU в простое (мгновенный отклик).
  - Taint `NoSchedule` жёстко гарантирует, что обычные CPU-поды никогда не попадут на дорогой GPU-сервер и не отберут у него память/ядра.

---

### 4. Kubernetes и GitOps манифесты (`deploy/k8s/` и `deploy/gitops/`)

#### [`deploy/k8s/base/namespaces.yaml`](../k8s/base/namespaces.yaml)
- **Что внутри:** 3 пространства имён (`localtr`, `ai-inference`, `monitoring`) с профилями **Pod Security Standards** (`enforce: baseline`, `warn: restricted`).
- **Почему так:** Разделяет веб/прикладной слой и GPU-инференс для `NetworkPolicy`, квот и разграничения прав доступа (RBAC).

#### [`deploy/k8s/base/storage-nvme.yaml`](../k8s/base/storage-nvme.yaml)
- **Что внутри:** `StorageClass` `nvme-gen5-local` (`WaitForFirstConsumer`, `Retain`), статический `PersistentVolume` (2 TiB) на `/mnt/nvme-models/hf-cache` с `nodeAffinity` к GPU-ноде и `PersistentVolumeClaim` `pvc-gpu-models-cache` (`ReadWriteMany`).
- **Почему так:** Веса моделей (40–100 GB) не должны заново качаться по сети при каждом рестарте пода `vLLM`, а `nodeAffinity` гарантирует, что под привяжется строго к физической ноде с NVMe Gen5.

#### [`deploy/k8s/base/configmap-app.yaml`](../k8s/base/configmap-app.yaml) и [`secrets.example.yaml`](../k8s/base/secrets.example.yaml)
- **Что внутри:** Переменные окружения и JSON-настройки (`backend: "server"`, адреса `vllm-translation:8000`, `vllm-vision-ocr:8001`, `ocr-layout-svc:8090`, PostgreSQL, Redis, MinIO) + шаблон секретов под `SealedSecrets`/`Vault`.
- **Почему так:** Отделяет конфигурацию среды от образа. *(При переносе кода `localtr` нужно учесть, что монтируемый ConfigMap доступен только для чтения — запись через `cfg.save()` должна быть отключена в контейнерном режиме.)*

#### [`deploy/k8s/base/postgres-redis-minio.yaml`](../k8s/base/postgres-redis-minio.yaml)
- **Что внутри:** `StatefulSet` PostgreSQL 16 (50 Gi) и `StatefulSet` MinIO S3 (200 Gi) на VMware (`workload-type: cpu`), плюс `Deployment` Redis 7 (`appendonly yes`) на Bare-Metal ноде рядом с `localtr-api` и `vLLM`.
- **Почему так:** Долгоживущие данные (глоссарий, оригиналы, результаты) защищены бэкапами VMware, а горячий кэш перевода `Redis` работает без сетевых задержек на одном сервере с движком.

#### [`deploy/k8s/base/vllm-translation.yaml`](../k8s/base/vllm-translation.yaml) и [`vllm-vision-ocr.yaml`](../k8s/base/vllm-vision-ocr.yaml)
- **Что внутри:** Два независимых `Deployment` (`strategy: Recreate`) на bare-metal GPU-ноде с toleration `nvidia.com/gpu=present:NoSchedule` и лимитом `nvidia.com/gpu: "1"` каждый:
  - `vllm-translation` (порт `8000`): `Qwen2.5-72B-Instruct-AWQ`, `--max-model-len 32768`, `--gpu-memory-utilization 0.90`, `--enable-prefix-caching`, `--max-num-seqs 32`, `/dev/shm` 16 Gi, `startupProbe` до 10 минут на загрузку весов.
  - `vllm-vision-ocr` (порт `8001`): `Qwen2.5-VL-32B-Instruct`, `--max-model-len 16384`, `--gpu-memory-utilization 0.75`, `--limit-mm-per-prompt image=4`.
- **Почему так:**
  - `strategy: Recreate` обязательна: при `RollingUpdate` новый под попытался бы захватить ту же GPU до остановки старого и завис бы в `Pending`.
  - `gpu-memory-utilization 0.75` на GPU #1 оставляет ~24 GB VRAM под `PaddleOCR`/`Surya` + `Big-LaMa`.
  - `/dev/shm` увеличен до 16 Gi (стандартных 64 MB в контейнерах не хватает для PyTorch/NCCL shared memory).

#### [`deploy/k8s/base/ocr-layout-service.yaml`](../k8s/base/ocr-layout-service.yaml) и [`localtr-api.yaml`](../k8s/base/localtr-api.yaml)
- **Что внутри:** Stateless-сервисы на Bare-Metal compute/GPU ноде (с toleration к `nvidia.com/gpu=present:NoSchedule`): `ocr-layout-svc` (порт `8090`) и `localtr-api` с `HPA` (2..6 реплик при CPU > 70%), `PodDisruptionBudget` (`minAvailable: 1`) и non-root `securityContext`.
- **Почему так:** Обработка тяжёлых сканов (300 DPI) и обращение к `vLLM`/`Redis` происходят локально внутри 32-ядерного сервера (без перекачки растров через гипервизор VMware).

#### [`deploy/k8s/base/gateway-sso.yaml`](../k8s/base/gateway-sso.yaml) и [`network-policies.yaml`](../k8s/base/network-policies.yaml)
- **Что внутри:**
  - `CiliumLoadBalancerIPPool` + `CiliumL2AnnouncementPolicy` + `Gateway` (`cilium`) + `HTTPRoute` (таймауты `900s`, маршрутизация к `oauth2-proxy` SSO, публикация `translator.corp.local`).
  - `NetworkPolicy` `allow-localtr-to-vllm-only`: разрешает трафик к портам `8000/8001` на GPU-ноде **только** от подов `localtr-api` и `monitoring`.
- **Почему так:** Gateway API заменяет устаревший `Ingress`, а `NetworkPolicy` обеспечивает Zero-Trust изоляцию инференса от пользовательской сети.

#### Kustomize & GitOps: [`kustomization.yaml`](../k8s/base/kustomization.yaml), [`staging`](../k8s/overlays/staging/kustomization.yaml), [`prod`](../k8s/overlays/prod/kustomization.yaml), [`vllm-prod-patch.yaml`](../k8s/overlays/prod/vllm-prod-patch.yaml), [`argocd-app-staging.yaml`](../gitops/argocd-app-staging.yaml), [`argocd-app-prod.yaml`](../gitops/argocd-app-prod.yaml)
- **Что внутри:** Разделение единой базы манифестов на `staging` (1 реплика, автосинк ArgoCD) и `prod` (ручное подтверждение синхронизации ArgoCD + патч `HF_HUB_OFFLINE=1` для полностью закрытого контура).
- **Почему так:** По правилам GitOps продакшн никогда не ходит в интернет за весами и обновляется декларативно из Git.

---

### 5. GitLab CI/CD и MLOps (`deploy/gitlab/` и `deploy/mlops/`)

#### [`deploy/gitlab/.gitlab-ci.yml`](../gitlab/.gitlab-ci.yml) и [`.gitlab-ci-rules.md`](../gitlab/.gitlab-ci-rules.md)
- **Что внутри:** 6-стадийный пайплайн:
  1. `validate-and-test`: `ruff`, `pytest`, `kustomize + kubeconform -strict`, `terraform fmt/validate`.
  2. `build-and-scan`: rootless сборка образа через **Kaniko** + проверка IaC и контейнеров сканером **Trivy**.
  3. `mlops-eval-gate`: запуск `eval_gate.py` на `gpu-eval-runner` против staging `vLLM`.
  4. `infra-iac`: `terraform plan` + ручной `terraform apply`.
  5. `deploy-staging` / `deploy-prod`: обновление тега образа в Kustomize (`kustomize edit set image`) и push в Git для ArgoCD.
- **Почему так:** Kaniko не требует опасного Docker-in-Docker (`--privileged`), Trivy ловит уязвимости до выкатки, а Quality Gate не пропускает в прод деградировавшие промпты или модели.

#### [`deploy/mlops/models_registry.yaml`](../mlops/models_registry.yaml) и [`eval_gate.py`](../mlops/eval_gate.py)
- **Что внутри:** Декларативный реестр профилей моделей, порогов качества (`max_chatter_leak_rate: 0.0`, `min_tag_preservation_rate: 0.99`, `min_literal_preservation_rate: 1.00`, `max_latency_p95_seconds: 8.0`) и Python-скрипт автооценки эталонных тест-кейсов (теги `<t1>`, `БП-002151`, `PIN` vs `VIN`, отсутствие `<think>` и преамбул).
- **Почему так:** Внедряет главный принцип MLOps — новая модель или изменение системного промпта проверяются на сохранение разметки и реквизитов автоматически до попадания к пользователям.

#### [`deploy/mlops/prometheus-monitoring.yaml`](../mlops/prometheus-monitoring.yaml)
- **Что внутри:** `ServiceMonitor` для сбора `/metrics` с подов `vLLM` каждые 15 с и 4 алерта `PrometheusRule`: перегрев Blackwell GPU (`> 82°C` — критично для 2×Workstation карт в стойке 750R), заполнение VRAM (`> 96%`), очередь ожидания `vLLM` (`> 20` запросов) и высокая латентность первого токена (`TTFT p95 > 5s`).
- **Почему так:** Даёт раннее предупреждение о троттлинге охлаждения или нехватке пропускной способности GPU до того, как пользователи начнут жаловаться на зависания.

#### [`deploy/docs/TECH_STACK_INVENTORY.md`](TECH_STACK_INVENTORY.md)
- **Что внутри:** Полный реестр языков, веб-серверов, AI-движков, библиотек документов/OCR, БД (включая `Loki` и опциональный Phase 2 `OpenTelemetry/Jaeger`) и DevOps/MLOps-стека.

---

### 6. Пилотный прототип продакшена на VMware Workstation (`deploy/pilot/`)
- [`deploy/pilot/README.md`](../pilot/README.md) — обзор 5-нодового пилотного стенда (`mgmt-01`, `k8s-cp-01`, `k8s-infra-01`, `k8s-worker-01`, `devops-01` на **Ubuntu 26.04.1 LTS**).
- [`deploy/pilot/docs/LAB_PROJECT_AND_FEASIBILITY.md`](../pilot/docs/LAB_PROJECT_AND_FEASIBILITY.md) — описание пилотного проекта и обоснование целесообразности.
- [`deploy/pilot/docs/LAB_PROGRESS_AND_TROUBLESHOOTING.md`](../pilot/docs/LAB_PROGRESS_AND_TROUBLESHOOTING.md) — живой журнал прогресса и встреченных ошибок.
- [`deploy/pilot/docs/GIT_AND_HABR_PUBLISHING_PLAN.md`](../pilot/docs/GIT_AND_HABR_PUBLISHING_PLAN.md) — пошаговый план публикации пилота в открытый Git и статьи для Habr.
- [`deploy/pilot/scope1-iac/`](../pilot/scope1-iac/terraform/main.tf) — **Скоуп 1**: Terraform (`local_file` + готовый блок `backend "s3"` под будущую миграцию в MinIO), [`bootstrap-mgmt.sh`](../pilot/scope1-iac/bootstrap-mgmt.sh) и Ansible [`playbook-01-kubeadm-prep.yml`](../pilot/scope1-iac/ansible/playbook-01-kubeadm-prep.yml).
- [`deploy/pilot/exercises/KUBEADM_ISTIO_FULL_ROADMAP.md`](../pilot/exercises/KUBEADM_ISTIO_FULL_ROADMAP.md) — подробное пошаговое мастер-руководство: `kubeadm` v1.36 → `Calico` → `Prometheus/Grafana` → `CPU LLM` → `GitLab + ArgoCD` → `Istio + Kiali` → `Loki + OpenTelemetry + Jaeger`.
- [`deploy/pilot/vmware/`](../pilot/vmware/create_lab_vms.ps1), [`deploy/pilot/ansible/`](../pilot/ansible/inventory.lab.ini), [`deploy/pilot/k8s/`](../pilot/k8s/gateway-api-cilium-l2.yaml), [`deploy/pilot/exercises/PRACTICE_RUNBOOK.md`](../pilot/exercises/PRACTICE_RUNBOOK.md) — альтернативный RKE2+Cilium трек и общие скрипты клонирования ВМ.
