#!/usr/bin/env bash
set -euo pipefail

if [[ ${1:-} == --help || ${1:-} == -h ]]; then
  printf 'Использование: %s [каталог проекта]\n' "$0"
  printf 'По умолчанию веб-интерфейс доступен на http://127.0.0.1:8765/\n'
  exit 0
fi

if (( $# > 1 )); then
  printf 'Использование: %s [каталог проекта]\n' "$0" >&2
  exit 2
fi

repo_dir="$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
app_dir="$repo_dir/aconsole_prototype"
python="$repo_dir/.venv/bin/python"

export ACONSOLE_SETTINGS_DB="${ACONSOLE_SETTINGS_DB:-$repo_dir/data/settings.db}"
export ACONSOLE_CLIENT_DIR="${ACONSOLE_CLIENT_DIR:-$app_dir/pack/presentation}"
export ACONSOLE_PORT="${ACONSOLE_PORT:-8765}"
export ACONSOLE_LOCAL_AGENTS="${ACONSOLE_LOCAL_AGENTS:-1}"
export PYTHON_GIL="${PYTHON_GIL:-1}"

if (( $# == 1 )); then
  if [[ ! -d $1 ]]; then
    printf 'Каталог проекта не найден: %s\n' "$1" >&2
    exit 2
  fi
  export ACONSOLE_PROJECT_ROOT="$(CDPATH= cd -- "$1" && pwd -P)"
fi

if [[ ! -x $python ]]; then
  printf 'Интерпретатор не найден: %s\n' "$python" >&2
  exit 1
fi

if [[ ! -f $ACONSOLE_CLIENT_DIR/index.html ]]; then
  printf 'Веб-пакет не найден: %s/index.html\n' "$ACONSOLE_CLIENT_DIR" >&2
  printf 'Из корня репозитория выполни: bash aconsole_prototype/scripts/build.sh\n' >&2
  exit 1
fi

if ! "$python" -c 'import keyring' 2>/dev/null; then
  printf 'В .venv не загружается keyring. Из корня репозитория выполни:\n' >&2
  printf '  .venv/bin/python -m ensurepip\n  .venv/bin/python -m pip install keyring\n' >&2
  printf 'Для новой базы затем задай ключ: .venv/bin/python -m keyring set aconsole settings-db\n' >&2
  exit 1
fi

exec "$python" "$app_dir/main.py"
