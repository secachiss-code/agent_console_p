#!/usr/bin/env bash
set -euo pipefail

usage='Использование: %s [--restart] [каталог проекта]\n'

if [[ ${1:-} == --help || ${1:-} == -h ]]; then
  printf "$usage" "$0"
  printf 'По умолчанию веб-интерфейс доступен на http://127.0.0.1:8765/\n'
  printf -- '--restart  остановить AConsole, уже занявший порт, и запустить заново\n'
  exit 0
fi

restart=0
if [[ ${1:-} == --restart ]]; then
  restart=1
  shift
fi

if (( $# > 1 )); then
  printf "$usage" "$0" >&2
  exit 2
fi

if (( EUID == 0 )); then
  printf 'Не запускай AConsole через sudo: под root недоступна связка ключей пользователя.\n' >&2
  printf 'Запусти без sudo: %s\n' "$0" >&2
  exit 1
fi

repo_dir="$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
app_dir="$repo_dir/aconsole_prototype"
python="$repo_dir/.venv/bin/python"

export ACONSOLE_SETTINGS_DB="${ACONSOLE_SETTINGS_DB:-$repo_dir/data/settings.db}"
export ACONSOLE_CLIENT_DIR="${ACONSOLE_CLIENT_DIR:-$app_dir/pack/presentation}"
export ACONSOLE_BUNDLED_EXTENSIONS_DIR="${ACONSOLE_BUNDLED_EXTENSIONS_DIR:-$app_dir/pack/extensions}"
export ACONSOLE_PORT="${ACONSOLE_PORT:-8765}"
export ACONSOLE_LOCAL_AGENTS="${ACONSOLE_LOCAL_AGENTS:-1}"
export PYTHON_GIL="${PYTHON_GIL:-0}"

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

host="${ACONSOLE_HOST:-127.0.0.1}"
port_busy() { (exec 3<>"/dev/tcp/$host/$ACONSOLE_PORT") 2>/dev/null; }
# Демон запускается этим скриптом как «python …/aconsole_prototype/main.py» или командой aconsoled.
is_aconsole() {
  local arg
  while IFS= read -r -d '' arg; do
    [[ $arg == */aconsole_prototype/main.py || $arg == */aconsoled || $arg == aconsoled ]] && return 0
  done 2>/dev/null <"/proc/$1/cmdline"
  return 1
}

# Ждать завершения процессов из pids, а не освобождения порта: порт закрывается раньше баз.
wait_stopped() {
  local deadline=$(( SECONDS + $1 )) pid alive
  while :; do
    alive=0
    for pid in "${pids[@]}"; do
      if is_aconsole "$pid"; then alive=1; fi
    done
    (( alive )) || return 0
    (( SECONDS < deadline )) || return 1
    sleep 0.1
  done
}

if port_busy; then
  if (( restart )); then
    read -ra pids <<<"$(fuser "$ACONSOLE_PORT/tcp" 2>/dev/null || true)"
    if (( ${#pids[@]} == 0 )); then
      printf 'Не удалось определить процесс на порту %s. Возможно, он запущен под другим пользователем.\n' \
        "$ACONSOLE_PORT" >&2
      exit 1
    fi
    for pid in "${pids[@]}"; do
      if ! is_aconsole "$pid"; then
        printf 'Порт %s занят не AConsole (PID %s): %s\n' "$ACONSOLE_PORT" "$pid" \
          "$(tr '\0' ' ' 2>/dev/null <"/proc/$pid/cmdline" || true)" >&2
        printf 'Останови его сам или выбери другой порт: ACONSOLE_PORT=8766 %s\n' "$0" >&2
        exit 1
      fi
    done
    printf 'Останавливаю AConsole на порту %s…\n' "$ACONSOLE_PORT"
    # Демон сам закрывает агентов и базы за 10 с; запас — на последние операции после дедлайна.
    kill -TERM "${pids[@]}" 2>/dev/null || true
    if ! wait_stopped "${ACONSOLE_STOP_TIMEOUT:-15}"; then
      printf 'AConsole не завершился вовремя, останавливаю принудительно.\n' >&2
      for pid in "${pids[@]}"; do
        if is_aconsole "$pid"; then kill -KILL "$pid" 2>/dev/null || true; fi
      done
      wait_stopped 5 || true
    fi
    if port_busy; then
      printf 'Порт %s всё ещё занят.\n' \
        "$ACONSOLE_PORT" >&2
      exit 1
    fi
  else
    printf 'Порт %s уже занят: AConsole, вероятно, уже запущен — открой http://%s:%s/\n' \
      "$ACONSOLE_PORT" "$host" "$ACONSOLE_PORT" >&2
    printf 'Перезапуск: %s --restart   Другой порт: ACONSOLE_PORT=8766 %s\n' "$0" "$0" >&2
    exit 1
  fi
fi

exec "$python" "$app_dir/main.py"
