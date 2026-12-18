#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

mkdir -p .codepilot
if ! curl -fsS --max-time 2 http://127.0.0.1:8000/api/health >/dev/null 2>&1; then
  nohup env -u GITHUB_TOKEN -u GH_TOKEN -u CODEPILOT_GITHUB_TOKEN -u GEMINI_API_KEY \
    .venv/bin/python -m uvicorn --factory backend.app.cloud:create_cloud_app --host 127.0.0.1 --port 8000 \
    </dev/null >.codepilot/server.log 2>&1 &
  server=$!
  for attempt in {1..90}; do
    kill -0 "$server" 2>/dev/null || break
    if curl -fsS --max-time 2 http://127.0.0.1:8000/api/health >/dev/null 2>&1; then
      break
    fi
    sleep 1
  done
fi
if ! curl -fsS --max-time 5 http://127.0.0.1:8000/ >/dev/null; then
  echo "CodePilot failed to start. Check .codepilot/server.log." >&2
  exit 1
fi
echo "CodePilot is ready. Open private port 8000 in the Ports panel."
