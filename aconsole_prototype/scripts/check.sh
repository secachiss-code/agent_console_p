#!/usr/bin/env bash
# Local gate. Runs the CI checks, then refreshes the phase-1 report.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"

bash "$HERE/ci.sh"

mkdir -p "$REPO/.project/docs/iterations"
cat > "$REPO/.project/docs/iterations/ITER-F1.md" <<'EOF'
# ITER-F1

Phase 1 gate for AConsole 0.2.x. `aconsole_prototype/scripts/ci.sh` runs, in order:

1. asyncio-preflight
2. free-threaded GIL check
3. ruff
4. basedpyright (typeCheckingMode = all)
5. lint-imports
6. aconsole_prototype/scripts/check_granularity.py
7. aconsole_prototype/scripts/check_no_raw_sql.py
8. aconsole_prototype/scripts/check_no_js.py
9. tsc --noEmit --strict
10. pytest (free-threaded, SQLCipher, release G1)
11. client tests and e2e
12. build
13. release gates G0–G10

A zero exit closes Gate 0 and Gate 1+6: one free-threaded CPython 3.15t
environment, a pure `domain/` package, five aggregates, msgspec contracts
generated into `aconsole_prototype/src/presentation/client/src/contracts/`,
and an E0 import that does not load a project database or a CLI adapter.
EOF
