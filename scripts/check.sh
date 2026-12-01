#!/bin/zsh
# 一件事“做完”之前跑一遍（开发规范第 12 条）。任何一步失败即停止。
set -euo pipefail
cd -- "${0:A:h}/.."
echo "== Ruff 代码检查";   uv run ruff check src tests
echo "== Ruff 格式检查";   uv run ruff format --check src tests
echo "== Pyright 类型检查"; uv run pyright
echo "== 分层依赖检查";     uv run lint-imports
echo "== 测试";            uv run pytest -q
if [[ -d frontend/node_modules ]]; then
  echo "== 前端类型与测试"; npm --prefix frontend run --silent check
fi
echo "全部通过。"
