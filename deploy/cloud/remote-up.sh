#!/usr/bin/env bash
# 在天翼云上执行（deploy.sh 用 nohup 启动它，连接断了也继续）：构建镜像并重启服务。
# 进度写 ~/presales/deploy.log，结果写 ~/presales/deploy.status（running / ok / failed）。
set -uo pipefail
TAG=${1:?}
cd ~/presales || exit 1
echo running > deploy.status
# 不要把构建命令放在 && / || 链上，否则 Bash 会忽略 set -e。
trap 'rc=$?; if (( rc == 0 )); then echo ok; else echo failed; fi > ~/presales/deploy.status' EXIT
set -e
{
  # 只读这一项，不 source .env（里面是给 Compose 的配置，不是 shell 脚本）。
  mode=$(sed -n 's/^PRESALES_DEPLOY_MODE=//p' .env)
  compose=(docker compose --env-file .env -f ./src/deploy/cloud/compose.yml --project-directory "$PWD")
  case "${mode:-local}" in
    local) ;;
    https)
      host=$(sed -n 's/^PRESALES_DEMO_HOST=//p' .env)
      if [[ ! $host =~ ^([a-zA-Z0-9]([a-zA-Z0-9-]*[a-zA-Z0-9])?\.)+[a-zA-Z]([a-zA-Z0-9-]*[a-zA-Z0-9])?$ ]]; then
        echo "PRESALES_DEMO_HOST 必须是未加引号的域名（不含协议、端口、通配符）。" >&2
        exit 1
      fi
      compose+=(-f ./src/deploy/cloud/compose.https.yml)
      ;;
    *) echo "PRESALES_DEPLOY_MODE 只接受 local 或 https。" >&2; exit 1 ;;
  esac
  unset PRESALES_DEMO_HOST PRESALES_DEMO_RUN_IDS
  export PRESALES_TAG="$TAG"
  "${compose[@]}" config --quiet
  if [[ $mode == https ]]; then
    "${compose[@]}" run --rm --no-deps caddy caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
  fi
  cd ~/presales/src
  mkdir -p .deploy && cp ~/presales/bin/opencode .deploy/opencode
  docker build --progress=plain -f deploy/cloud/Dockerfile -t presales-app:$TAG .
  cp deploy/cloud/compose.yml ~/presales/compose.yml
  cd ~/presales
  sed -i '/^PRESALES_TAG=/d' .env && echo "PRESALES_TAG=$TAG" >> .env
  if [[ $mode == https ]]; then
    # Caddy 禁用管理接口；重新创建容器以加载更新后的配置。
    "${compose[@]}" up -d --remove-orphans --force-recreate api worker migrate caddy
  else
    "${compose[@]}" up -d --remove-orphans
  fi
  sleep 15
  curl --silent --show-error --fail --retry 10 --retry-connrefused --max-time 5 \
    http://127.0.0.1:18085/api/about -o /dev/null
  "${compose[@]}" ps --format '{{.Service}}\t{{.Status}}'
} > ~/presales/deploy.log 2>&1
