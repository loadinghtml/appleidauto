# 后端部署与镜像构建指南（`backend` 分支）

后端由两部分 Docker 容器组成：
- **`appleauto`（管理端，`ghcr.io/loadinghtml/appleidauto-manager:latest`）**：定时从面板同步任务列表，负责创建、重启、清理任务容器。
- **`unblocker`（任务端，`ghcr.io/loadinghtml/appleidauto-unblocker:latest`）**：每个账号对应一个独立容器（如 `apple-auto_1`），通过 Selenium WebDriver 执行检测、解锁与关闭二步验证。

## 方式一：一键安装脚本（Docker Compose）

推荐直接使用最新安装脚本，会自动生成 `docker-compose.yml` 与 `600` 权限的 `.env`，并支持从旧版 `docker run` 容器平滑迁移与失败自动回滚：

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/loadinghtml/appleidauto/backend/backend/unblocker.sh)
```

脚本会交互式询问：
- 部署目录（默认 `/opt/appleauto`）
- 面板 `API_URL` 与 `API_KEY`
- 是否开启自动更新、同步周期（分钟）
- 是否同机部署 Selenium WebDriver 容器

## 方式二：手动 Docker Compose 部署

参考 `backend` 分支下的 `backend/docker-compose.yml` 与 `backend/.env.example`：

```bash
mkdir -p /opt/appleauto && cd /opt/appleauto
curl -fsSL https://raw.githubusercontent.com/loadinghtml/appleidauto/backend/backend/docker-compose.yml -o docker-compose.yml
curl -fsSL https://raw.githubusercontent.com/loadinghtml/appleidauto/backend/backend/.env.example -o .env
chmod 600 .env
# 编辑 .env 填入 API_URL 和 API_KEY
docker compose up -d
```

如需同机启动 Selenium WebDriver，附带 `--profile webdriver`：
```bash
docker compose --profile webdriver up -d
```

## 单独构建与发布镜像（GitHub Actions）

在仓库页面进入 **Actions → Build AppleIDAuto Images → Run workflow**：
- `target` 下拉选项支持按需构建：
  - `both`：同时编译并推送 `unblocker` 和 `manager`
  - `unblocker`：仅编译推送任务端 `ghcr.io/loadinghtml/appleidauto-unblocker:latest`
  - `manager`：仅编译推送管理端 `ghcr.io/loadinghtml/appleidauto-manager:latest`
  - `prune`：不编译，直接清理 GHCR 上的历史无标签旧镜像
- `diagnostic_logs`：是否开启任务端详细诊断日志（生产排障时可临时开启）。

## 后端更新与日常运维

### 方式一：脚本一键更新（推荐）

自动拉取最新管理端、任务端与 WebDriver 镜像，保留现有 `.env` 配置并重建旧镜像任务容器：

```bash
# 默认更新 /opt/appleauto
curl -fsSL https://raw.githubusercontent.com/loadinghtml/appleidauto/backend/backend/unblocker.sh | bash -s -- update

# 如部署在其他目录，可在末尾追加目录路径
curl -fsSL https://raw.githubusercontent.com/loadinghtml/appleidauto/backend/backend/unblocker.sh | bash -s -- update /你的部署目录
```

直接运行 `bash unblocker.sh` 也会弹出交互菜单，选择 `2` 即可一键更新。

### 方式二：手动更新与查看日志

```bash
# 更新管理端镜像
cd /opt/appleauto && docker compose pull && docker compose up -d

# 更新任务端镜像并重建任务容器
docker pull ghcr.io/loadinghtml/appleidauto-unblocker:latest
docker rm -f $(docker ps -aq --filter name=^/apple-auto_)
docker compose -f /opt/appleauto/docker-compose.yml restart appleauto

# 查看日志
docker logs -f --tail 50 apple-auto_1
```

## Apple HTTP 503 限流冷却机制与重置

当任务端检测到 Apple 返回 HTTP 503 时：
1. 立即熔断当前账号的后续操作（不解锁、不改密、不误禁账号或代理），并将 `account_state=unknown` 与 `cooldown_until` 上报至面板。
2. 启动指数退避冷却（10 → 20 → 40 → 60 分钟，叠加 10%～25% 随机抖动防止多容器同时惊群；若响应头含 `Retry-After` 则优先遵循）。
3. 冷却状态按 **任务 + 代理出口** 维度持久化在容器内 `/app/errors/state/cooldown-*.json`：同一代理在冷却期内自动跳过且不启动浏览器；在面板更换新代理后可立即尝试。

如需手动清空某容器的冷却并立即重试（也可直接在面板账号列表点击“重置冷却”）：
```bash
docker exec apple-auto_1 rm -rf /app/errors/state
docker restart apple-auto_1
```
