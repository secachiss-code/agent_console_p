#!/usr/bin/env bash
# CI gate for AConsole. Every check runs even when another one failed; the summary at the
# end lists them all and the exit code is that of the whole gate.
#
# Independent checks of one stage run side by side, each with its own log and its own short
# TMPDIR (a long one breaks the limit of a Unix socket path). Tests that measure time run
# alone. Log markers (::group::, ::error::) are the GitHub workflow command format.
set -uo pipefail

APP="$(cd "$(dirname "$0")/.." && pwd)"
REPO="$(cd "$APP/.." && pwd)"
cd "$APP"

export PYTHONPATH="${APP}/src:${APP}/scripts${PYTHONPATH:+:$PYTHONPATH}"

BIN="${REPO}/.venv/bin"
PY="${BIN}/python"
CLIENT="${APP}/src/presentation/client"
WORK="$(mktemp -d /tmp/aci.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT
names=()

# start NAME COMMAND…: run a check in the background of the present stage.
start() {
  local name="$1"
  shift
  names+=("$name")
  mkdir -p "$WORK/$name.t"
  (
    TMPDIR="$WORK/$name.t" "$@" >"$WORK/$name.log" 2>&1
    echo $? >"$WORK/$name.code"
    rm -rf "$WORK/$name.t"
  ) &
}

shown=0
# finish: wait for the stage and show its logs, whole for a failed check.
finish() {
  wait
  local name code
  for name in "${names[@]:shown}"; do
    code="$(cat "$WORK/$name.code" 2>/dev/null || echo 1)"
    echo "::group::${name}"
    if [[ "$code" == 0 ]]; then
      tail -n 5 "$WORK/$name.log"
    else
      cat "$WORK/$name.log"
      echo "::error title=${name}::check failed with ${code}"
    fi
    echo "::endgroup::"
  done
  shown=${#names[@]}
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

free_threaded() { env PYTHON_GIL=0 "$PY" -m pytest "$@"; }
with_gil() { env PYTHON_GIL=1 "$PY" -m pytest "$@"; }

start asyncio-preflight asyncio_preflight
start gil env PYTHON_GIL=0 "$PY" -c 'import sys; assert not sys._is_gil_enabled()'
start ruff "$BIN/ruff" check src tests scripts main.py extensions/*/bin/run
start basedpyright "$BIN/basedpyright"
start lint-imports "$BIN/lint-imports"
start granularity "$PY" scripts/check_granularity.py --baseline scripts/granularity-baseline.txt
start reachable "$PY" scripts/check_reachable.py
start requirements-lock "$PY" scripts/lock_requirements.py --check
start no-raw-sql "$PY" scripts/check_no_raw_sql.py
start no-js "$PY" scripts/check_no_js.py
start tsc npm --prefix "$CLIENT" run typecheck
finish

settings_tests=(tests/acceptance/g2/test_{parallel_settings,d02,d03,d23}.py)
timed=tests/acceptance/g10/test_b05_bounds.py
packaged=tests/unit/bootstrap/test_starter_extensions.py  # checked on the packages of this build
start unit-bootstrap free_threaded --parallel-threads=auto tests/unit/bootstrap \
  "--ignore=$packaged"
start unit-other free_threaded --parallel-threads=auto tests/unit --ignore=tests/unit/bootstrap
start acceptance free_threaded --parallel-threads=auto tests/acceptance "--ignore=$timed" \
  "${settings_tests[@]/#/--ignore=}"
finish
start sqlcipher with_gil "${settings_tests[@]}"
start release-kernel free_threaded tests/release/test_g0_baseline.py tests/release/test_g1_kernel.py
start release-persistence with_gil tests/release/test_g2_persistence.py
start client-tests npm --prefix "$CLIENT" run test
finish
start shutdown-bounds free_threaded "$timed"
finish

start client-e2e npm --prefix "$CLIENT" run test:e2e
finish
start build bash scripts/build.sh
finish
# The wheel and the bundle of this build, not the checkout, serve the browser scenarios.
candidate_e2e() {
  local site="$WORK/site"
  "$PY" -m zipfile -e "$APP"/pack/aconsole-*.whl "$site" &&
    ACONSOLE_E2E_SITE="$site" ACONSOLE_E2E_CLIENT="$APP/pack/presentation" \
      npm --prefix "$CLIENT" run test:e2e -- \
      'project_state|starter_extensions|web_tasks|web_companion|web_concept'
}
start starter-extensions free_threaded "$packaged"
start release-smoke with_gil tests/release/test_release_smoke.py
finish
start candidate-e2e candidate_e2e
finish

failed=0
echo "summary:"
for name in "${names[@]}"; do
  if [[ "$(cat "$WORK/$name.code" 2>/dev/null)" == 0 ]]; then
    printf '  ok      %s\n' "$name"
  else
    printf '  FAILED  %s\n' "$name"
    failed=1
  fi
done
exit "$failed"
