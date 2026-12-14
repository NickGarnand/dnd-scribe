#!/usr/bin/env bash
# Start DND Session Scribe (macOS/Linux). Ctrl+C stops it and saves any recording.
set -euo pipefail
cd "$(dirname "$0")/.."
get_env() { grep -E "^$1=" .env 2>/dev/null | head -1 | cut -d= -f2- || true; }
[ -f .env ] || { echo "Run ./scripts/setup.sh first."; exit 1; }
PORT="$(get_env WEB_PORT)"; PORT="${PORT:-8000}"
URL="http://localhost:$PORT"

open_browser() { (sleep 4; command -v open >/dev/null && open "$URL" || xdg-open "$URL" >/dev/null 2>&1 || true) & }

if [ "$(get_env RUN_MODE)" = "docker" ]; then
  docker compose up -d && echo "Scribe is running at $URL (stop it with: docker compose down)"
  open_browser
  exit 0
fi

export PATH="$HOME/.local/bin:$PATH"
echo "Starting the Discord recorder and Scribe… (press Ctrl+C to stop)"
(cd recorder && node dist/index.js) &
REC_PID=$!
(cd scribe && uv run --no-dev scribe serve) &
WEB_PID=$!
# On Ctrl+C, stop the recorder first so it can finish writing audio files.
trap 'echo; echo "Stopping…"; kill -INT $REC_PID 2>/dev/null; wait $REC_PID 2>/dev/null; kill $WEB_PID 2>/dev/null; exit 0' INT TERM
open_browser
wait
