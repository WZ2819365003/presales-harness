#!/usr/bin/env bash
# 在天翼云上执行（deploy.sh 用 nohup 启动它，连接断了也继续）：构建镜像并重启服务。
# 进度写 ~/presales/deploy.log，结果写 ~/presales/deploy.status（running / ok / failed）。
set -uo pipefail
TAG=${1:?}
cd ~/presales || exit 1
echo running > deploy.status
{
  set -e
  cd ~/presales/releases/$TAG/src
  mkdir -p .deploy && cp ~/presales/bin/opencode .deploy/opencode
  docker build --progress=plain -f deploy/cloud/Dockerfile -t presales-app:$TAG .
  cp deploy/cloud/compose.yml ~/presales/compose.yml
  cd ~/presales
  sed -i '/^PRESALES_TAG=/d' .env && echo "PRESALES_TAG=$TAG" >> .env
  docker compose up -d --remove-orphans
  sleep 15
  docker compose ps --format '{{.Service}}\t{{.Status}}'
} > ~/presales/deploy.log 2>&1 && echo ok > ~/presales/deploy.status || echo failed > ~/presales/deploy.status
