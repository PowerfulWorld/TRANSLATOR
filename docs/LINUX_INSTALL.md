# Развертывание и эксплуатация LocalTR на Linux

Настоящее руководство описывает перенос, установку и запуск локального переводчика документов `localtr` на операционных системах семейства Linux (Ubuntu 22.04 / 24.04, Debian 12, Astra Linux, ALT Linux, Rocky Linux / RHEL 9).

---

## 1. Системные требования

- **Операционная система**: 64-битный дистрибутив Linux с версией ядра 5.15+ (glibc 2.31+).
- **Интерпретатор Python**: Python 3.10, 3.11 или 3.12 (рекомендуется 3.11/3.12).
- **Аппаратное ускорение (рекомендуется)**:
  - Видеокарта NVIDIA (серии RTX 30xx, 40xx, 50xx, A100, H100, L40 и др.).
  - Установленные драйверы NVIDIA (версия 535+ для CUDA 12.x, 570+ для карт архитектуры Blackwell RTX 50xx).
  - CUDA Toolkit 12.2+ (для сборки llama-cpp-python с аппаратным ускорением).
- **Оперативная память**:
  - Минимум 16 ГБ RAM (при наличии GPU с 8+ ГБ VRAM).
  - 32 ГБ RAM (при работе в режиме CPU-only).
- **Дисковое пространство**: 10–20 ГБ для окружения, системных утилит и моделей GGUF.

---

## 2. Установка системных пакетов

### Для Ubuntu / Debian / Astra Linux:
```bash
sudo apt update && sudo apt install -y \
    python3 \
    python3-venv \
    python3-pip \
    build-essential \
    cmake \
    git \
    curl \
    tesseract-ocr \
    tesseract-ocr-rus \
    tesseract-ocr-eng \
    poppler-utils \
    fonts-liberation \
    libreoffice-core \
    libreoffice-writer \
    libreoffice-calc
```

### Для RHEL / Rocky Linux / AlmaLinux:
```bash
sudo dnf install -y epel-release
sudo dnf install -y \
    python3.11 \
    python3.11-pip \
    gcc \
    gcc-c++ \
    cmake \
    git \
    curl \
    tesseract \
    tesseract-langpack-rus \
    tesseract-langpack-eng \
    poppler-utils \
    liberation-serif-fonts \
    libreoffice
```

---

## 3. Быстрая установка (Native окружение)

1. **Клонируйте или скопируйте проект в рабочую директорию**:
   ```bash
   cd /opt
   # Либо скопируйте архив проекта
   cd localtr
   chmod +x setup.sh run_server.sh run_gui.sh tools/*.sh
   ```

2. **Запустите автоматическую настройку**:
   ```bash
   ./setup.sh
   ```
   Скрипт создаст виртуальное окружение `.venv`, установит все зависимости и проверит окружение.

3. **Сборка ускорения CUDA (при наличии NVIDIA GPU)**:
   ```bash
   ./tools/build_llama_linux.sh
   ```
   *Скрипт автоматически определит архитектуру вашей видеокарты (Ampere, Ada Lovelace, Blackwell, Hopper) и скомпилирует `llama-cpp-python` с поддержкой вычислений на GPU.*

4. **Размещение модели GGUF**:
   Поместите файл модели (например, `Hy-MT2-7B-Q4_K_M.gguf`) в один из каталогов:
   - `./models/` (внутри каталога проекта)
   - `~/models/`
   - `/opt/models/`

---

## 4. Способы запуска

### Вариант А: Запуск в режиме сервера (REST API + Веб-интерфейс)
Сервер подходит для headless-серверов или совместной работы пользователей в локальной сети компании.
```bash
./run_server.sh --host 0.0.0.0 --port 80
```
После запуска:
- **Веб-интерфейс переводчика**: `http://<IP_сервера>:80/`
- **REST API документация**: `http://<IP_сервера>:80/api/status`

### Вариант Б: Запуск в режиме десктопного приложения (Tkinter GUI)
Для локальных рабочих станций с графической оболочкой (GNOME, KDE, XFCE):
```bash
./run_gui.sh
```

---

## 5. Автозапуск как системный сервис (systemd)

Для постоянной работы сервиса на Linux-сервере настройте `systemd`:

1. Создайте системного пользователя (при необходимости):
   ```bash
   sudo useradd -r -s /bin/false localtr || true
   sudo chown -R localtr:localtr /opt/localtr
   ```

2. Скопируйте unit-файл:
   ```bash
   sudo cp localtr.service /etc/systemd/system/
   ```

3. Активируйте и запустите сервис:
   ```bash
   sudo systemctl daemon-reload
   sudo systemctl enable --now localtr
   ```

4. Проверка статуса и просмотр логов:
   ```bash
   sudo systemctl status localtr
   journalctl -u localtr -f
   ```

---

## 6. Запуск в Docker / Docker Compose

В проект включены готовые `Dockerfile` и `docker-compose.yml`.

1. **Предварительные требования**:
   - Установленный Docker и [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html).

2. **Запуск**:
   ```bash
   # Разместите модели в папке ./models
   docker compose up -d --build
   ```

3. **Проверка**:
   ```bash
   docker compose logs -f
   curl http://localhost:80/api/status
   ```

---

## 7. Диагностика и устранение неполадок

| Проблема | Причина | Решение |
| :--- | :--- | :--- |
| **CUDA out of memory** | Недостаточно VRAM для полного контекста | Уменьшите `backend.gpu_layers` в `localtr.yaml` или используйте квантование Q4_K_M вместо Q8_0 |
| **OCR unavailable for PDF** | Tesseract не установлен или нет языкового пакета | Выполните `sudo apt install tesseract-ocr-rus tesseract-ocr-eng` |
| **Не конвертируются старые .doc / .xls** | Отсутствует LibreOffice | Установите пакет `libreoffice` |
| **Графический интерфейс не открывается** | Сессия SSH без X11 / Wayland | Используйте запуск веб-сервера `./run_server.sh` и браузер |
