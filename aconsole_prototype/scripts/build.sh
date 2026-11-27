#!/usr/bin/env bash
# Compile the daemon wheel and the presentation client into pack/.
set -euo pipefail

APP="$(cd "$(dirname "$0")/.." && pwd)"
REPO="$(cd "$APP/.." && pwd)"
PACK="$APP/pack"
CLIENT="$APP/src/presentation/client"

mkdir -p "$PACK"
cd "$APP"

"$REPO/.venv/bin/python" -m hatchling build -t wheel -d "$PACK"
( cd "$CLIENT" && "$CLIENT/node_modules/.bin/vite" build )
