# 前端面板安装与升级指南（`v2` 分支）

前端面板基于 ThinkPHP 6 构建，负责账号管理、代理池管理、分享页与分享 API 分发，以及向后端任务端下发任务配置。

## 环境要求

- PHP >= 7.4（建议 8.0+，需开启 `pdo_mysql` 扩展；运行本地单元测试需 `pdo_sqlite`）
- MySQL >= 5.7 / 8.0
- Nginx 或 Apache（网站运行目录指向 `public/`）
- Composer

## 全新安装

1. **拉取代码并安装依赖**：
   ```bash
   git clone -b v2 https://github.com/loadinghtml/appleid_auto.git
   cd appleid_auto
   composer install --no-dev
   ```

2. **导入初始数据库**：
   使用最新完整结构文件 `db/db.sql`（已包含分享页访问控制与冷却状态字段，**无需再执行** `db/update/` 下的增量脚本）：
   ```bash
   mysql -u 用户名 -p 数据库名 < db/db.sql
   ```

3. **配置 `.env`**：
   ```bash
   cp .example.env .env
   ```
   按实际情况修改 `.env` 中的核心配置：
   - **顶层配置（务必放在 `[BACKEND]` 之前）**：
     - `APP_DEBUG = false`：生产环境保持关闭
     - `ENABLE_REGISTER = false`：不需要公开注册时关闭
     - `API_KEY`：随机强密钥，需与后端任务端一致
     - `WEBDRIVER`：Selenium WebDriver 地址（如 `http://127.0.0.1:4444`，公网部署务必限制访问来源 IP）
     - `ENABLE_PROXY_POOL` / `PROXY_AUTO_DISABLE`：是否启用代理池及异常自动禁用
     - `SHARE_RANDOM = true`：分享页是否随机排序
     - `SHARE_COOLDOWN_KEEP_STATUS = false`：Apple 503 限流冷却期间，分享 API 对“上次检测正常”的账号是否保留布尔 `status=true`（对接仅认布尔状态的下游面板时可设为 `true`）
     - `COOKIE_SECURE = true`：HTTPS 部署时建议开启
   - **`[BACKEND]`**：启用后端管理 API 时的监听地址与 `TOKEN`
   - **`[DATABASE]`**：MySQL 连接信息
   - **`[APP]`**：`DEFAULT_TIMEZONE = Asia/Shanghai`

4. **配置 Web 服务器**：
   - 将网站根目录指向 `public/`，并配置 ThinkPHP 伪静态规则（Nginx 示例）：
     ```nginx
     location / {
         if (!-e $request_filename) {
             rewrite ^(.*)$ /index.php?s=$1 last;
             break;
         }
     }
     ```
   - 确认 `runtime/` 目录对 PHP 运行用户可写。

5. **创建管理员账号**：
   ```bash
   php think register
   ```

## 已有面板升级

1. **备份数据库**，然后拉取最新 `v2` 代码（保留原有 `.env`）：
   ```bash
   cd /你的面板目录
   git pull origin v2
   ```

2. **按需执行数据库增量迁移**（每个脚本仅执行一次）：
   - 升级分享页启停开关与 API 白名单（若之前未执行）：
     ```bash
     mysql -u 用户名 -p 数据库名 < db/update/share_access_controls.sql
     ```
   - 升级 HTTP 503 结构化冷却字段（推荐；未执行也可自动降级从 `message` 解析）：
     ```bash
     mysql -u 用户名 -p 数据库名 < db/update/account_cooldown_status.sql
     ```

3. **清理模板与运行时缓存（必做）**：
   ```bash
   rm -rf runtime/temp/* runtime/cache/*
   ```

## 回归验证

```bash
# 分享页访问控制与 CORS 白名单测试（需 pdo_sqlite）
php tests/share_access.php

# HTTP 503 冷却状态解析与前后端协议对齐测试
php tests/account_status_alignment.php
```
