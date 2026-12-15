#!/usr/bin/env bash
# CI gate for AConsole. This is the check a GitHub Actions job runs.
# Log markers (::group::, ::error::) are the GitHub workflow command format.
set -euo pipefail

APP="$(cd "$(dirname "$0")/.." && pwd)"
REPO="$(cd "$APP/.." && pwd)"
cd "$APP"

export PYTHONPATH="${APP}/src:${APP}/scripts${PYTHONPATH:+:$PYTHONPATH}"

PY="${REPO}/.venv/bin/python"
RUFF="${REPO}/.venv/bin/ruff"
PYRIGHT="${REPO}/.venv/bin/basedpyright"
LINT_IMPORTS="${REPO}/.venv/bin/lint-imports"
TSC="${APP}/src/presentation/client/node_modules/.bin/tsc"
CLIENT="${APP}/src/presentation/client"

run() {
  local name="$1"
  shift
  echo "::group::${name}"
  if ! "$@"; then
    echo "::error title=${name}::check failed"
    echo "::endgroup::"
    exit 1
  fi
  echo "::endgroup::"
}

asyncio_preflight() {
  local phase
  for phase in socket callback executor; do
    if ! timeout -k 1s 5s "$PY" -u scripts/probe_asyncio.py "$phase"; then
      printf 'ENV_UNQUALIFIED asyncio phase=%s\n' "$phase" >&2
      return 1
    fi
  done
}

run "asyncio-preflight" asyncio_preflight
run "gil" env PYTHON_GIL=0 "$PY" -c 'import sys; assert not sys._is_gil_enabled()'
run "ruff" "$RUFF" check src tests scripts main.py extensions/*/bin/run
run "basedpyright" "$PYRIGHT"
run "lint-imports" "$LINT_IMPORTS"
run "granularity" "$PY" "$APP/scripts/check_granularity.py" --baseline scripts/granularity-baseline.txt
run "no-raw-sql" "$PY" "$APP/scripts/check_no_raw_sql.py"
run "no-js" "$PY" "$APP/scripts/check_no_js.py"
run "tsc" "$TSC" --noEmit --strict --pretty false --project "$CLIENT/tsconfig.json"
settings_tests=(
  tests/acceptance/g2/test_parallel_settings.py
  tests/acceptance/g2/test_d02.py
  tests/acceptance/g2/test_d03.py
  tests/acceptance/g2/test_d23.py
)
settings_ignores=()
for settings_test in "${settings_tests[@]}"; do
  settings_ignores+=("--ignore=$settings_test")
done
run "pytest-free-threaded" env PYTHON_GIL=0 "$PY" -m pytest --parallel-threads=auto \
  tests/unit tests/acceptance "${settings_ignores[@]}" \
  --ignore=tests/unit/bootstrap/test_starter_extensions.py  # checked below, on the packages of this build
run "pytest-sqlcipher" env PYTHON_GIL=1 "$PY" -m pytest "${settings_tests[@]}"
run "pytest-release-g1" env PYTHON_GIL=0 "$PY" -m pytest tests/release/test_g1_kernel.py
run "client-tests" npm --prefix "$CLIENT" run test
run "client-e2e" npm --prefix "$CLIENT" run test:e2e
run "build" bash scripts/build.sh
run "starter-extensions" env PYTHON_GIL=0 "$PY" -m pytest tests/unit/bootstrap/test_starter_extensions.py
# The wheel and the bundle of this build, not the checkout, serve the browser scenario.
candidate_e2e() {
  local site
  site="$(mktemp -d)"
  "$PY" -m zipfile -e "$APP"/pack/aconsole-*.whl "$site" &&
    ACONSOLE_E2E_SITE="$site" ACONSOLE_E2E_CLIENT="$APP/pack/presentation" \
      npm --prefix "$CLIENT" run test:e2e -- 'project_state|starter_extensions|web_tasks|web_companion|web_concept'
  local status=$?
  rm -rf "$site"
  return "$status"
}
run "candidate-e2e" candidate_e2e
release_status=0
for gate in tests/release/test_g*.py tests/release/test_release_smoke.py; do
  if [[ "$gate" == tests/release/test_g1_kernel.py ]]; then
    continue
  fi
  if ! (run "$gate" env PYTHON_GIL=1 "$PY" -m pytest "$gate"); then
    release_status=1
  fi
done
exit "$release_status"
