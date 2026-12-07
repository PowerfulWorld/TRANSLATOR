#!/usr/bin/env bash
# ==============================================================================
# build_llama_linux.sh - Сборка llama-cpp-python с аппаратным ускорением CUDA под Linux
# ==============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
VENV_DIR="${ROOT_DIR}/.venv"
PYTHON_BIN="${VENV_DIR}/bin/python3"

LLAMA_VERSION="0.3.16"
ARCH=""
NO_CACHE=true

CYAN='\033[0;36m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

fail() { echo -e "\n${RED}ОШИБКА:${NC} $1" >&2; exit 1; }
step() { echo -e "\n${CYAN}=== $1 ===${NC}"; }
note() { echo -e "   $1"; }

while [[ $# -gt 0 ]]; do
    case "$1" in
        --arch|-a) ARCH="$2"; shift 2 ;;
        --version|-v) LLAMA_VERSION="$2"; shift 2 ;;
        --keep-cache) NO_CACHE=false; shift ;;
        -h|--help)
            echo "Использование: ./tools/build_llama_linux.sh [опции]"
            echo "  --arch, -a <sm>     Архитектура CUDA (например: 80, 89, 90, 120). По умолчанию: автоопределение"
            echo "  --version, -v <ver> Версия llama-cpp-python (по умолчанию: 0.3.16)"
            echo "  --keep-cache        Не использовать флаг --no-cache-dir при сборке"
            exit 0
            ;;
        *) echo "Неизвестный параметр: $1"; exit 1 ;;
    esac
done

step "Проверка окружения и сборочного тулчейна"

if [[ ! -f "${PYTHON_BIN}" ]]; then
    fail "Виртуальное окружение не найдено в ${VENV_DIR}. Сначала запустите ./setup.sh"
fi

if ! command -v nvcc &>/dev/null; then
    fail "nvcc (CUDA Compiler) не найден в PATH.\nУстановите CUDA Toolkit:\n  Ubuntu: sudo apt install nvidia-cuda-toolkit (или официальный репозиторий NVIDIA)\n  RHEL: sudo dnf install cuda-toolkit"
fi

NVCC_VER=$(nvcc --version | grep -oP "release \K[0-9]+\.[0-9]+" || echo "")
note "CUDA Toolkit версия: ${NVCC_VER}"

if ! command -v cmake &>/dev/null; then
    fail "cmake не найден. Установите cmake: sudo apt install -y cmake или sudo dnf install -y cmake"
fi

if ! command -v gcc &>/dev/null || ! command -v g++ &>/dev/null; then
    fail "gcc / g++ не найдены. Установите: sudo apt install -y build-essential"
fi

# Автоопределение архитектуры GPU, если не передана явно
if [[ -z "${ARCH}" ]]; then
    if command -v nvidia-smi &>/dev/null; then
        GPU_NAME=$(nvidia-smi --query-gpu=name --format=csv,noheader | head -n 1 || true)
        note "Обнаружен GPU: ${GPU_NAME}"
        case "${GPU_NAME}" in
            *5090*|*5080*|*5070*|*Blackwell*) ARCH="120" ;;
            *4090*|*4080*|*4070*|*4060*|*L40*|*Ada*) ARCH="89" ;;
            *H100*|*H800*|*H200*) ARCH="90" ;;
            *A100*|*A800*|*A10*|*A30*|*A40*|*3090*|*3080*|*3070*|*3060*|*Ampere*) ARCH="80;86" ;;
            *T4*|*2080*|*2070*|*2060*|*Turing*) ARCH="75" ;;
            *V100*) ARCH="70" ;;
            *)
                note "Не удалось точно определить SM архитектуру по имени. Используем 'native' (автоматически под текущую карту)"
                ARCH="native"
                ;;
        esac
    else
        ARCH="native"
    fi
fi
note "Целевая архитектура CMAKE_CUDA_ARCHITECTURES=${ARCH}"

step "Удаление предыдущей версии llama-cpp-python"
"${PYTHON_BIN}" -m pip uninstall -y llama-cpp-python &>/dev/null || true

step "Компиляция и сборка llama-cpp-python ${LLAMA_VERSION} с CUDA"
note "Процесс может занять от 3 до 15 минут в зависимости от числа ядер процессора."

export CMAKE_ARGS="-DGGML_CUDA=on -DCMAKE_CUDA_ARCHITECTURES=${ARCH}"
export FORCE_CMAKE=1

# Использование нескольких ядер для компиляции
NPROC=$(nproc || echo 4)
export CMAKE_BUILD_PARALLEL_LEVEL="${NPROC}"

PIP_FLAGS=("-m" "pip" "install" "llama-cpp-python==${LLAMA_VERSION}" "--verbose")
if [[ "${NO_CACHE}" == true ]]; then
    PIP_FLAGS+=("--no-cache-dir")
fi

"${PYTHON_BIN}" "${PIP_FLAGS[@]}"

step "Проверка активации аппаратного ускорения GPU"
if [[ -f "${SCRIPT_DIR}/check_cuda.py" ]]; then
    "${PYTHON_BIN}" "${SCRIPT_DIR}/check_cuda.py"
fi

echo -e "\n${GREEN}Сборка успешно завершена!${NC}"
echo -e "Теперь модель будет загружаться напрямую в видеопамять NVIDIA GPU."
