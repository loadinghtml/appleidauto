# AppleAuto Backend（`backend` 分支）

此分支存放 Apple ID 自动化管理的后端服务与任务执行器源码，对应两个多架构 Docker 镜像（`linux/amd64`、`linux/arm64`）：

- `backend/`：管理端容器源码（镜像 `loadinghtml/appleidauto-manager:latest`），负责同步面板任务并管理任务容器生命周期，包含 `docker-compose.yml`、`.env.example` 与一键安装脚本 `unblocker.sh`。
- `unblocker/`：任务端容器源码（镜像 `loadinghtml/appleidauto-unblocker:latest`），负责通过 Selenium WebDriver 检测账号锁定与二步验证、自动解锁改密，并支持 Apple HTTP 503 熔断与按代理出口隔离的退避冷却。
- `embed/`：第三方系统（SSPanel-Metron、V2Board）嵌入参考代码。

## 一键部署（Docker Compose）

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/loadinghtml/appleidauto/backend/backend/unblocker.sh)
```

## 手动 Docker Compose 部署

```bash
mkdir -p /opt/appleauto && cd /opt/appleauto
curl -fsSL https://raw.githubusercontent.com/loadinghtml/appleidauto/backend/backend/docker-compose.yml -o docker-compose.yml
curl -fsSL https://raw.githubusercontent.com/loadinghtml/appleidauto/backend/backend/.env.example -o .env
chmod 600 .env
# 编辑 .env 填写 API_URL 与 API_KEY 后启动：
docker compose up -d
# 如需同机启动 Selenium WebDriver：
# docker compose --profile webdriver up -d
```

## 常用维护命令

```bash
# 更新任务端镜像并重建任务容器
docker pull loadinghtml/appleidauto-unblocker:latest
docker rm -f $(docker ps -aq --filter ancestor=loadinghtml/appleidauto-unblocker:latest)
docker compose -f /opt/appleauto/docker-compose.yml restart appleauto

# 重置单个任务容器的 HTTP 503 冷却并立即重试
docker exec apple-auto_1 rm -rf /app/errors/state/cooldown-*.json
docker restart apple-auto_1
```

详细文档与前端面板请切换至 [`v2`](https://github.com/loadinghtml/appleidauto/tree/v2) 分支查看。
