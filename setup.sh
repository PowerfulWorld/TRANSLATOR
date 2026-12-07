#!/usr/bin/env bash
# ==============================================================================
# setup.sh - Настройка локального переводчика документов на Linux
# ==============================================================================
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_DIR="${ROOT_DIR}/.venv"
PYTHON_BIN="${VENV_DIR}/bin/python3"
PIP_BIN="${VENV_DIR}/bin/pip"

OFFLINE=false
CREATE_SHORTCUT=false
CUSTOM_PYTHON=""

# Цвета для терминала
CYAN='\033[0;36m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

write_step() { echo -e "\n${CYAN}=== $1 ===${NC}"; }
write_ok()   { echo -e "  ${GREEN}[ok]${NC} $1"; }
write_warn() { echo -e "  ${YELLOW}[!]${NC}  $1"; }
write_bad()  { echo -e "  ${RED}[x]${NC}  $1"; }

# Разбор аргументов
while [[ $# -gt 0 ]]; do
    case "$1" in
        --offline|-o) OFFLINE=true; shift ;;
        --shortcut|-s) CREATE_SHORTCUT=true; shift ;;
        --python|-p) CUSTOM_PYTHON="$2"; shift 2 ;;
        -h|--help)
            echo "Использование: ./setup.sh [опции]"
            echo "  --offline, -o     Установка из локальной папки wheelhouse без интернета"
            echo "  --shortcut, -s    Создать ярлык запуска на рабочем столе (~/.local/share/applications)"
            echo "  --python <path>   Указать конкретный исполняемый файл Python 3.10-3.12"
            exit 0
            ;;
        *) echo "Неизвестный параметр: $1"; exit 1 ;;
    esac
done

# ---------------------------------------------------------------- Python
write_step "Поиск интерпретатора Python"
SYS_PYTHON=""
if [[ -n "${CUSTOM_PYTHON}" && -x "${CUSTOM_PYTHON}" ]]; then
    SYS_PYTHON="${CUSTOM_PYTHON}"
else
    for candidate in python3.12 python3.11 python3.10 python3; do
        if command -v "${candidate}" &>/dev/null; then
            ver=$("${candidate}" -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')")
            major=$(echo "${ver}" | cut -d. -f1)
            minor=$(echo "${ver}" | cut -d. -f2)
            if [[ "${major}" -eq 3 && "${minor}" -ge 10 && "${minor}" -le 13 ]]; then
                SYS_PYTHON=$(command -v "${candidate}")
                break
            fi
        fi
    done
fi

if [[ -z "${SYS_PYTHON}" ]]; then
    write_bad "Python 3.10–3.12 не найден."
    echo "Установите Python 3.11 или 3.12:"
    echo "  Ubuntu/Debian: sudo apt update && sudo apt install -y python3 python3-venv python3-pip"
    echo "  RHEL/CentOS/Rocky: sudo dnf install -y python3.11 python3.11-pip"
    exit 1
fi
write_ok "$("${SYS_PYTHON}" --version) (${SYS_PYTHON})"

# ---------------------------------------------------------------- venv
write_step "Виртуальное окружение"
if [[ -f "${PYTHON_BIN}" ]]; then
    write_ok "Уже существует: ${VENV_DIR}"
else
    "${SYS_PYTHON}" -m venv "${VENV_DIR}"
    write_ok "Создано: ${VENV_DIR}"
fi
"${PYTHON_BIN}" -m pip install --upgrade pip --quiet
write_ok "pip обновлен"

# ---------------------------------------------------------------- packages
write_step "Установка зависимостей"
REQUIREMENTS="${ROOT_DIR}/requirements.txt"
WHEELHOUSE="${ROOT_DIR}/wheelhouse"

if [[ "${OFFLINE}" == true || -d "${WHEELHOUSE}" ]]; then
    if [[ ! -d "${WHEELHOUSE}" ]]; then
        write_bad "--offline указан, но директория wheelhouse отсутствует."
        exit 1
    fi
    echo "  Установка из локального каталога wheelhouse (без интернета)..."
    "${PYTHON_BIN}" -m pip install --no-index --find-links "${WHEELHOUSE}" -r "${REQUIREMENTS}" --quiet
else
    "${PYTHON_BIN}" -m pip install -r "${REQUIREMENTS}" --quiet
fi
write_ok "Основные зависимости установлены"

# ---------------------------------------------------------------- checks
write_step "Проверка окружения и оборудования"

# GPU
if command -v nvidia-smi &>/dev/null; then
    gpu_info=$(nvidia-smi --query-gpu=name,memory.total --format=csv,noheader 2>/dev/null || true)
    if [[ -n "${gpu_info}" ]]; then
        write_ok "NVIDIA GPU: ${gpu_info}"
    else
        write_warn "nvidia-smi найден, но информация о GPU не получена"
    fi
else
    write_warn "NVIDIA GPU не обнаружен. Переводчик будет работать на CPU"
fi

# llama-cpp-python CUDA поддержка
cuda_support=$("${PYTHON_BIN}" -c "
try:
    import llama_cpp
    fn = getattr(llama_cpp, 'llama_supports_gpu_offload', getattr(llama_cpp, 'llama_backend_supports_gpu_offload', None))
    print('CUDA' if fn and fn() else 'CPU')
except ImportError:
    print('MISSING')
" 2>/dev/null || echo "ERROR")

case "${cuda_support}" in
    CUDA) write_ok "llama-cpp-python собран с поддержкой CUDA GPU" ;;
    CPU)  write_warn "llama-cpp-python работает только на CPU. Для сборки с CUDA запустите ./tools/build_llama_linux.sh" ;;
    MISSING) write_warn "llama-cpp-python не установлен. Соберите его через ./tools/build_llama_linux.sh или установите CPU версию" ;;
    *) write_warn "Не удалось определить статус сборки llama-cpp-python" ;;
esac

# Tesseract OCR
if command -v tesseract &>/dev/null; then
    tess_langs=$(tesseract --list-langs 2>&1 | tail -n +2 || true)
    missing_langs=""
    for lang in rus eng; do
        if ! echo "${tess_langs}" | grep -qw "${lang}"; then
            missing_langs="${missing_langs} ${lang}"
        fi
    done
    if [[ -n "${missing_langs}" ]]; then
        write_warn "Tesseract установлен, но отсутствуют языковые пакеты:${missing_langs}"
        echo "    Установите: sudo apt install -y tesseract-ocr-rus tesseract-ocr-eng"
    else
        write_ok "Tesseract OCR с поддержкой rus + eng найден"
    fi
else
    write_warn "Tesseract не найден. Распознавание сканированных PDF будет недоступно."
    echo "    Установите: sudo apt install -y tesseract-ocr tesseract-ocr-rus tesseract-ocr-eng"
fi

# LibreOffice (для DOC, XLS, PPT)
if command -v soffice &>/dev/null; then
    write_ok "LibreOffice установлен (конвертация устаревших .doc/.xls/.ppt доступна)"
else
    write_warn "LibreOffice не установлен. Для поддержки старых .doc/.xls установите libreoffice"
fi

# Модели
models_found=0
for mod_dir in "${ROOT_DIR}/models" "${HOME}/models" "/opt/models" "/models"; do
    if [[ -d "${mod_dir}" ]]; then
        for gguf in "${mod_dir}"/*.gguf; do
            if [[ -f "${gguf}" ]]; then
                size_gb=$(du -h "${gguf}" | cut -f1)
                write_ok "Модель: $(basename "${gguf}") (${size_gb}) в ${mod_dir}"
                models_found=$((models_found + 1))
            fi
        done
    fi
done
if [[ "${models_found}" -eq 0 ]]; then
    write_warn "GGUF-модели не найдены. Поместите модель Hy-MT2 в каталог ./models или ~/models"
fi

# Шрифты
if [[ -f "${ROOT_DIR}/assets/fonts/LiberationSerif-Regular.ttf" ]]; then
    write_ok "Шрифты Liberation на месте"
else
    write_bad "Отсутствует assets/fonts/LiberationSerif-Regular.ttf - PDF экспорт может быть некорректным"
fi

# ---------------------------------------------------------------- self test
write_step "Запуск тестов целостности"
set +e
"${PYTHON_BIN}" -m pytest "${ROOT_DIR}/tests" -q --no-header | tail -n 3
test_exit=$?
set -e
if [[ "${test_exit}" -eq 0 ]]; then
    write_ok "Все тесты успешно пройдены"
else
    write_warn "Некоторые тесты завершились с предупреждением (см. вывод выше)"
fi

# ---------------------------------------------------------------- shortcut
if [[ "${CREATE_SHORTCUT}" == true ]]; then
    write_step "Создание ярлыка рабочего стола"
    DESKTOP_DIR="${HOME}/.local/share/applications"
    mkdir -p "${DESKTOP_DIR}"
    SHORTCUT_FILE="${DESKTOP_DIR}/localtr.desktop"
    cat <<EOF > "${SHORTCUT_FILE}"
[Desktop Entry]
Name=Локальный переводчик
Comment=Локальный переводчик документов (DOCX, PDF, PPTX, XLSX)
Exec=${ROOT_DIR}/run_gui.sh
Icon=${ROOT_DIR}/assets/icon.png
Terminal=false
Type=Application
Categories=Office;Utility;
EOF
    chmod +x "${SHORTCUT_FILE}"
    write_ok "Ярлык создан: ${SHORTCUT_FILE}"
fi

echo -e "\n${CYAN}Готово к работе!${NC}"
echo -e "  Запуск веб-сервера / API: ${GREEN}./run_server.sh${NC}"
echo -e "  Запуск графического интерфейса: ${GREEN}./run_gui.sh${NC}\n"
