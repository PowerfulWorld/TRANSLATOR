#!/usr/bin/env bash
# ==============================================================================
# run_server.sh - Запуск HTTP/REST сервера перевода на Linux
# ==============================================================================
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_PYTHON="${ROOT_DIR}/.venv/bin/python3"

if [[ ! -f "${VENV_PYTHON}" ]]; then
    if command -v python3 &>/dev/null; then
        PYTHON_EXEC="python3"
    else
        echo "Ошибка: виртуальное окружение .venv не найдено. Запустите ./setup.sh" >&2
        exit 1
    fi
else
    PYTHON_EXEC="${VENV_PYTHON}"
fi

export PYTHONPATH="${ROOT_DIR}:${PYTHONPATH:-}"
exec "${PYTHON_EXEC}" "${ROOT_DIR}/run_server.py" "$@"
