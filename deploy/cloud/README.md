# 天翼云部署

默认运行内部工作台：网页/API 只绑定服务器回环 `127.0.0.1:18085`，PostgreSQL 和 Redis 不映射主机端口。管理员在可信网络内用 SSH 转发，不通过公网演示入口登录。

## 第一次

1. 建 `~/presales/.env`：从内部部署的配置中拷所需参数，去掉本机地址类配置，数据库另设凭证。权限 600，不进 Git。
2. 部署：`deploy/cloud/deploy.sh <Git 引用> [opencode-linux-x64-2.4.3.tar.gz]`（MacBook 上运行；第一次部署给出 OpenCode 压缩包）。先把目标引用推上 Mini。
3. 建管理员（网页上只能建成员）：

   ```bash
   ssh -t -J mac-mini-dev tianyi 'cd ~/presales && docker compose exec api presales user add 管理员账号 --role admin'
   ```

4. 管理工作台和下载日志：

   ```bash
   ssh -N -L 18085:127.0.0.1:18085 -J mac-mini-dev tianyi
   # 然后本机打开 http://127.0.0.1:18085
   ssh -J mac-mini-dev tianyi 'cd ~/presales && docker compose logs --tail 100 api worker'
   ```

## 可选：开放 HTTPS 只读演示

切换后，原先的公网 `http://<主机公网 IP>:18085` 不再可访问（不会自动跳转）。演示验收通过后，将对外链接替换为新域名的 HTTPS 地址。

1. 先在内部工作台核对准备展示的运行：标题、附件、整理单与原文、版本链、事件、输出节点、画图和可下载 Word 均须脱敏。只加入确认可公开的演示编号；不加入旧问题数据，原运行不必删除。建议从专用的合成数据演示实例发布，避免和工作台共用真实客户资料。
2. 用一个你控制的域名（如 `demo.example.com`），将 DNS 的 A/AAAA 记录指向正确公网地址；若主机未配置 IPv6，不添加 AAAA。证书使用 TLS-ALPN 验证：域名应直连可达的 TCP 443，不需要开放 TCP 80。不要将不透传该验证的 CDN/代理置于本配置前。
3. 在云侧安全组和主机防火墙封闭公网 18085、8771、80 和所有数据库/缓存端口；管理 SSH 仅限可信来源。确认没有其他公网反代绕过演示入口。先在仅验收来源可访问的环境部署；签发公网证书时 TCP 443 须对 ACME 验证服务可达。
4. 在云主机的 `~/presales/.env` 中加如下三项，每项只定义一次，不加引号，无行尾注释：

   ```dotenv
   PRESALES_DEPLOY_MODE=https
   PRESALES_DEMO_HOST=demo.example.com
   PRESALES_DEMO_RUN_IDS=
   ```

   空的发布列表不展示任何运行。将通过第 1 步核对的运行编号以逗号分隔填入，不要填客户名或邮箱。重跑部署脚本。Compose 会验证配置并启动 Caddy；本地健康检查成功只代表后端已启动，不等于公网 HTTPS 已就绪。

5. 从外网无痕浏览器验证：证书正确、主页与指定演示正常、历史回放和 Word 均能打开；未指定的历史不显示、无法通过已知旧地址读取。再检查错误文本和历史数据不含个人账号信息。下列命令应直接使用 HTTPS（不要加 `-k`）：

   ```bash
   BASE=https://demo.example.com
   curl --fail-with-body "$BASE/api/about"
   curl --fail-with-body "$BASE/api/runs"
   curl --fail-with-body "$BASE/api/intakes"
   curl --fail-with-body "$BASE/api/auth/me"  # {"user":null,"demo":true}
   # 下列均应返回 404；不发送登录信息。
   for path in /api/admin/accounts /api/llm/confs /docs /openapi.json /mcp; do
     curl -sS -o /dev/null -w '%{http_code}\n' "$BASE$path"
   done
   curl -sS -o /dev/null -w '%{http_code}\n' -X POST "$BASE/api/runs"
   ```

   公网入口只转发演示需要的 GET/HEAD，并移除请求中的登录头及 Cookie。不公开管理、登录、配置、API 文档、写入和 MCP。完成外网验收后才分享演示链接；不会开放内部工作台。

## 维护与回退

常规升级先把目标引用推到 Mini，再运行 `deploy/cloud/deploy.sh <Git 引用>`。撤下某条演示时，从 `PRESALES_DEMO_RUN_IDS` 移除编号后重新部署；撤下整个入口时关闭公网 TCP 443，将 `PRESALES_DEPLOY_MODE` 改为 `local` 再部署。回滚到早期镜像前先关闭公网入口，以免恢复旧配置的非脱敏数据和端口映射。不要删除数据库或演示证书卷来回滚。
