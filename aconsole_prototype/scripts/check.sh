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

1. static checks side by side: asyncio preflight, GIL, ruff, basedpyright, lint-imports,
   granularity, reachable modules, requirements lock, raw SQL, no JS, tsc
2. free-threaded pytest in three parts
3. SQLCipher tests, release gates G0-G2, client tests, then the shutdown bounds alone
4. browser tests
5. build, starter packages, release smoke and browser tests of the built candidate

A zero exit closes Gate 0 and Gate 1+6: one free-threaded CPython 3.15t
environment, a pure `domain/` package, msgspec contracts
generated into `aconsole_prototype/src/presentation/client/src/contracts/`,
and an E0 import that does not load a project database or a CLI adapter.
EOF
