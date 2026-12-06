# 天翼云部署（端口 18085）

整套服务用 Docker 跑在天翼云服务器上：网页和 API（`api`）、写作进程（`worker`）、PostgreSQL、Redis。对外只开 18085。

## 第一次

1. 建 `~/presales/.env`：从 Mini 的 `.env` 拷 API Key 等配置，去掉本机地址类配置，数据库密码另生成一个。文件权限 600，不进 Git。
2. 部署：

   ```bash
   deploy/cloud/deploy.sh v0.0.6 opencode-linux-x64-2.4.3.tar.gz
   ```

3. 建管理员（网页上只能建成员）：

   ```bash
   ssh -t -J mac-mini-dev tianyi 'cd ~/presales && docker compose exec api presales user add 管理员账号 --role admin'
   ```

## 以后升级

先 `git push mini <分支或标签>`，再 `deploy/cloud/deploy.sh <标签>`。镜像按提交号打标签，回退就是用旧标签再跑一次。

## 常用

```bash
ssh -J mac-mini-dev tianyi 'cd ~/presales && docker compose logs --tail 100 api worker'
```
