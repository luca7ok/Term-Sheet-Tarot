#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

uv sync --locked --inexact  # keep optional extras such as embed installed
uv run ruff check
uv run ruff format --check
uv run mypy src/
uv run pytest
(
  cd web
  npm ci
  npm run types -- --check  # fails if api-types.ts is out of date with the API
  npm run lint
  npm run typecheck
  npm test
  npm run build
)
echo "==> ALL GATES GREEN"
