# 天翼云部署镜像：API 和写作进程共用。构建上下文是 git archive 导出的干净代码，
# 外加 .deploy/opencode（Linux x64 版 OpenCode，由 deploy.sh 放进来）。
# 国内服务器：基础镜像走 Docker 镜像加速，apt / PyPI / npm 都换国内源。

FROM node:22-bookworm-slim AS web
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --registry=https://registry.npmmirror.com --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim-bookworm
ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    UV_DEFAULT_INDEX=https://mirrors.aliyun.com/pypi/simple/ \
    UV_HTTP_TIMEOUT=300 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    VIRTUAL_ENV=/opt/venv \
    PATH=/opt/venv/bin:$PATH \
    PRESALES_OPENCODE_BINARY=/opt/opencode/opencode
RUN sed -i 's|deb.debian.org|mirrors.aliyun.com|g' /etc/apt/sources.list.d/debian.sources \
 && apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates nodejs npm fonts-noto-cjk \
      libreoffice-writer-nogui libreoffice-calc-nogui libreoffice-impress-nogui \
 && rm -rf /var/lib/apt/lists/* \
 && pip install --no-cache-dir -i https://mirrors.aliyun.com/pypi/simple/ uv
WORKDIR /app
# uv.lock 里记的是官方 PyPI 地址，国内服务器下载会超时：
# 先按锁定版本导出清单，再从阿里云镜像装（版本不变）；项目本身以可编辑方式装（配置按源码目录找）。
COPY pyproject.toml uv.lock ./
RUN uv venv /opt/venv \
 && uv export --frozen --no-dev --no-hashes --no-emit-project -o /tmp/requirements.txt \
 && uv pip install -r /tmp/requirements.txt
COPY . .
RUN uv pip install --no-deps -e . \
 && npm --prefix vendor/harness ci --registry=https://registry.npmmirror.com --no-audit --no-fund \
 && install -D -m 755 .deploy/opencode /opt/opencode/opencode && rm -rf .deploy \
 && useradd --create-home --uid 1000 app && mkdir -p .runtime && chown -R app:app /app
COPY --from=web --chown=app:app /src/frontend/dist frontend/dist
USER app
EXPOSE 8771
CMD ["presales", "serve", "--host", "0.0.0.0", "--port", "8771"]
