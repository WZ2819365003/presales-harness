#!/bin/zsh
# 启动本地 App。优先使用 uv 管理的项目环境（Python 3.12），没有 uv 时退回系统 python3。
set -euo pipefail
cd -- "${0:A:h}"
if command -v uv >/dev/null; then
  exec uv run python app.py "$@"
fi
exec python3 app.py "$@"
