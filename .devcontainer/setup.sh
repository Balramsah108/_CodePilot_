#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

# The builds only need public packages and images.
unset GEMINI_API_KEY CODEPILOT_GEMINI_API_KEY CODEPILOT_GITHUB_TOKEN GITHUB_TOKEN GH_TOKEN

# Codespaces can still be freeing image layers on the 32 GB disk at first boot.
for attempt in {1..60}; do
  if (( $(df -Pk . | awk 'END {print $4}') >= 2097152 )); then
    break
  fi
  if (( attempt == 60 )); then
    echo "Less than 2 GiB free. Retry setup after the workspace finishes initializing." >&2
    exit 1
  fi
  echo "Waiting for 2 GiB of free space on the workspace disk..."
  sleep 5
done
scratch="$(mktemp -d /tmp/codepilot-build.XXXXXXXX)"
trap 'rm -rf -- "$scratch"' EXIT
curl -fsSL --retry 3 https://github.com/astral-sh/uv/releases/download/0.13.14/uv-x86_64-unknown-linux-gnu.tar.gz -o "$scratch/uv.tar.gz"
echo "7102a7a85acbd33cd847451ead0b1e955ce28029e17ddb6bcc2bbc35f8fa2595  $scratch/uv.tar.gz" | sha256sum -c -
tar -xzf "$scratch/uv.tar.gz" -C "$scratch" --strip-components=1 uv-x86_64-unknown-linux-gnu/uv
"$scratch/uv" sync --no-cache --locked --python 3.12 --no-dev
(
  cd frontend
  npm ci --cache "$scratch/npm" --no-audit --no-fund
  VITE_CODESPACES=true npm run build
)
docker build -t codepilot-pytest:local -f backend/Dockerfile.pytest backend
docker pull node:24-bookworm-slim
