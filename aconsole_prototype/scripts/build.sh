#!/usr/bin/env bash
# Build the daemon wheel and the presentation bundle from a clean tree.
#
# Both products are written below pack/ and share one build ID. The script
# installs the locked browser dependencies when node_modules is absent or
# older than package-lock.json, then writes pack/SHA256SUMS for verification.
#
# Optional environment:
#   PYTHON  interpreter with hatchling (default: ../.venv/bin/python, then python3)
#   NPM     npm executable (default: npm)
set -euo pipefail

APP="$(cd "$(dirname "$0")/.." && pwd)"
REPO="$(cd "$APP/.." && pwd)"
PACK="$APP/pack"
CLIENT="$APP/src/presentation/client"

resolve_python() {
  if [[ -n "${PYTHON:-}" ]]; then
    printf '%s\n' "$PYTHON"
    return
  fi
  if [[ -x "$REPO/.venv/bin/python" ]]; then
    printf '%s\n' "$REPO/.venv/bin/python"
    return
  fi
  command -v python3 || command -v python
}

PY="$(resolve_python)"
NPM="${NPM:-npm}"

if ! "$PY" -c 'import hatchling' >/dev/null 2>&1; then
  printf 'build: %s cannot import hatchling; set PYTHON to the project venv\n' "$PY" >&2
  exit 1
fi

cd "$APP"
VERSION="$("$PY" -c 'import pathlib, tomllib; print(tomllib.loads(pathlib.Path("pyproject.toml").read_text(encoding="utf-8"))["project"]["version"])')"

echo "build: starter extensions"
PYTHONPATH="$APP/src:$APP/scripts" "$PY" "$APP/scripts/build_extensions.py"

# A candidate build starts with no wheel, no bundle, and no old checksums.
rm -rf "$PACK/presentation"
rm -f "$PACK"/*.whl "$PACK/SHA256SUMS" "$PACK/build.json" "$PACK/BUILD_ID"
mkdir -p "$PACK"

lock="$CLIENT/package-lock.json"
installed="$CLIENT/node_modules/.package-lock.json"
if [[ ! -x "$CLIENT/node_modules/.bin/vite" || ! -f "$installed" || "$lock" -nt "$installed" ]]; then
  echo "build: npm ci from package-lock.json"
  (
    cd "$CLIENT"
    PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 "$NPM" ci --no-audit --no-fund
  )
fi

echo "build: wheel aconsole ${VERSION}"
ACONSOLE_BUILD_EXTENSIONS="$PACK/extensions" "$PY" -m hatchling build -t wheel -d "$PACK"

echo "build: presentation bundle"
(
  cd "$CLIENT"
  "$CLIENT/node_modules/.bin/vite" build
)

echo "build: build id and checksums"
"$PY" "$APP/scripts/build_metadata.py" --pack "$PACK" --version "$VERSION"
