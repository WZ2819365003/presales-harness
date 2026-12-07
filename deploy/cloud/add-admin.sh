#!/usr/bin/env bash
# 在天翼云上建管理员账号（网页上只能建成员）。按提示输入账号和密码；密码不经过命令行参数，也不会显示。
set -euo pipefail
read -rp "管理员账号（和 Mini 上用同一个即可）: " user
if [[ -z "$user" || ! "$user" =~ ^[A-Za-z0-9._@+-]+$ ]]; then
  echo "账号只能用字母、数字和 . _ @ + -" >&2
  exit 1
fi
ssh -t -J mac-mini-dev tianyi "cd ~/presales && docker compose exec api presales user add '$user' --role admin"
