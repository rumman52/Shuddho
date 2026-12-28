#!/usr/bin/env bash
# Local-only contract test. Auth, Temporal and model fixtures use disposable data.
set -euo pipefail
cd "$(dirname "$0")/.."
export SHUDDHO_BROWSER_TESTS=true
SHUDDHO_TEST_WORKDIR=$(mktemp -d)
export SHUDDHO_TEST_WORKDIR
pids=()
cleanup() {
  for pid in "${pids[@]}"; do kill "$pid" 2>/dev/null || true; done
  for pid in "${pids[@]}"; do wait "$pid" 2>/dev/null || true; done
  rm -rf -- "$SHUDDHO_TEST_WORKDIR"
}
trap cleanup EXIT
PYTHONPATH=. .venv/bin/python tests/coworker_browser_server.py &
pids+=("$!")
(cd apps/web-editor && exec ../../node_modules/.bin/vite --host 127.0.0.1 --port 5173 --strictPort) &
pids+=("$!")
for _ in {1..120}; do
  for pid in "${pids[@]}"; do kill -0 "$pid" || exit 1; done
  if [[ -s "$SHUDDHO_TEST_WORKDIR/sessions.json" ]] &&
     curl --noproxy '*' --max-time 1 -fs http://127.0.0.1:8000/health >/dev/null &&
     curl --noproxy '*' --max-time 1 -fs http://127.0.0.1:5173/backend/health >/dev/null; then
    node_modules/.bin/esbuild scripts/test-rukh-proxy.ts --bundle --platform=node --format=esm --outfile="$SHUDDHO_TEST_WORKDIR/check.mjs"
    node "$SHUDDHO_TEST_WORKDIR/check.mjs"
    .venv/bin/python - "$SHUDDHO_TEST_WORKDIR/report.docx" <<'PYTHON'
import sys
from docx import Document

text = "\n".join(paragraph.text for paragraph in Document(sys.argv[1]).paragraphs)
assert any("\u0980" <= char <= "\u09ff" for char in text), "No Bangla output found"
print("PASS parsed DOCX with Bangla paragraphs")
PYTHON
    exit 0
  fi
  sleep 1
done
echo "Local proxy fixture failed to become ready" >&2
exit 1
