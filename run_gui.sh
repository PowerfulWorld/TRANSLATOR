#!/usr/bin/env bash
# ==============================================================================
# run_gui.sh - Запуск графического интерфейса переводчика на Linux
# ==============================================================================
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_PYTHON="${ROOT_DIR}/.venv/bin/python3"

if [[ -z "${DISPLAY:-}" && -z "${WAYLAND_DISPLAY:-}" ]]; then
    echo "Предупреждение: Графический дисплей ($DISPLAY / $WAYLAND_DISPLAY) не обнаружен." >&2
    echo "Если вы работаете по SSH без X11 forwarding, используйте веб-интерфейс:" >&2
    echo "  ./run_server.sh --port 8765" >&2
    echo "и откройте в браузере http://<IP-сервера>:8765/" >&2
    echo ""
fi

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
exec "${PYTHON_EXEC}" "${ROOT_DIR}/run_gui.py" "$@"
