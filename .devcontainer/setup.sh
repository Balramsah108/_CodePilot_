#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

# The builds only need public packages and images.
unset GEMINI_API_KEY CODEPILOT_GEMINI_API_KEY CODEPILOT_GITHUB_TOKEN GITHUB_TOKEN GH_TOKEN
mkdir -p .tools
curl -fsSL --retry 3 https://github.com/astral-sh/uv/releases/download/0.13.14/uv-x86_64-unknown-linux-gnu.tar.gz -o .tools/uv.tar.gz
echo "7102a7a85acbd33cd847451ead0b1e955ce28029e17ddb6bcc2bbc35f8fa2595  .tools/uv.tar.gz" | sha256sum -c -
tar -xzf .tools/uv.tar.gz -C .tools --strip-components=1 uv-x86_64-unknown-linux-gnu/uv
.tools/uv sync --locked --python 3.12 --no-dev
(
  cd frontend
  npm ci --no-audit --no-fund
  VITE_CODESPACES=true npm run build
)
docker build -t codepilot-pytest:local -f backend/Dockerfile.pytest backend
docker pull node:24-bookworm-slim
