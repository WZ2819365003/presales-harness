#!/usr/bin/env bash
# 把某个版本部署到天翼云（默认仅回环，有单独的 HTTPS 演示模式）。在 MacBook 上运行，全程经 Mini 跳转：
#   deploy/cloud/deploy.sh v0.0.6 [opencode-linux-x64-2.4.3.tar.gz]
# - 代码取自 Mini 上仓库的这个引用（先 git push mini），用 git archive 导出，不带 .env 和本地数据；
# - OpenCode Linux 版第一次要给出 tar.gz（GitHub v2.4.3 的 opencode-linux-x64.tar.gz），之后缓存在云上；
# - 云上目录 ~/presales：compose.yml、.env（从 Mini 拷来，600）、src（当前代码，rsync 只传改动）。
#   回退：镜像按提交号打标签，改 .env 里的 PRESALES_TAG 再 docker compose up -d。
set -euo pipefail
REF=${1:?用法：deploy.sh <git 引用> [opencode tar.gz]}
OPENCODE_TGZ=${2:-}
REPO='~/Developer/projects/presales-harness/repo'
cloud() { ssh -o BatchMode=yes -o ServerAliveInterval=15 -o ServerAliveCountMax=4 -J mac-mini-dev tianyi "$@"; }

TAG=$(ssh mac-mini-dev "cd $REPO && git rev-parse --short=12 '$REF^{commit}'")
SRC="presales/src"
echo "部署 $REF（$TAG）"

cloud "test -f ~/presales/.env" || { echo "云上缺 ~/presales/.env，先按 deploy/cloud/README.md 建好。" >&2; exit 1; }
if [ -n "$OPENCODE_TGZ" ]; then
  tar -xzOf "$OPENCODE_TGZ" opencode | cloud "mkdir -p ~/presales/bin && umask 022 && cat > ~/presales/bin/opencode && chmod 755 ~/presales/bin/opencode"
fi
cloud "test -x ~/presales/bin/opencode" || { echo "云上还没有 OpenCode，第二个参数给 tar.gz。" >&2; exit 1; }

# 代码：Mini 上 git archive 导出到本机临时目录，再 rsync 到云上（只传有变化的文件）
STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
ssh mac-mini-dev "cd $REPO && git archive '$REF'" | tar -x -C "$STAGE"
rsync -a --checksum --delete --exclude .deploy \
  -e "ssh -o BatchMode=yes -o ServerAliveInterval=15 -J mac-mini-dev" "$STAGE/" "tianyi:$SRC/"
# 构建和重启在云上后台跑（连接断了也继续），本地只轮询结果
cloud "rm -f ~/presales/deploy.status"
cloud "nohup bash ~/$SRC/deploy/cloud/remote-up.sh $TAG >/dev/null 2>&1 &"
while :; do
  sleep 30
  state=$(cloud "cat ~/presales/deploy.status" 2>/dev/null || echo unreachable)
  case $state in
    ok) cloud "tail -8 ~/presales/deploy.log"; echo "应用已启动；HTTPS 模式仍需按部署手册从外网独立验收。"; exit 0 ;;
    failed) cloud "grep -n 'ERROR\|error:' ~/presales/deploy.log | tail -15"; echo "失败，完整日志在云上 ~/presales/deploy.log" >&2; exit 1 ;;
    *) echo "$(date +%H:%M:%S) $state：$(cloud "grep -E '^#[0-9]+ \\[' ~/presales/deploy.log | tail -1 | cut -c1-90" 2>/dev/null)" ;;
  esac
done
