<h1 align="center">Apple ID 自动化管理</h1>

基于密保问题的自动化 Apple ID 检测与解锁管理系统：
- **`v2` 分支（前端面板）**：ThinkPHP 管理后台，支持多用户权限、账号与代理池管理、账号分享页、分享 API 域名白名单与 HTTP 503 冷却状态展示。
- **`backend` 分支（后端任务端）**：Docker 化的 `appleauto` 管理端 + `unblocker` 任务端，定时检测锁定/二步验证状态、自动解锁改密，并支持 Apple HTTP 503 熔断与按代理出口隔离的退避冷却。

## 文档导航

- [前端面板安装与升级指南](docs/frontend-install.md)
- [后端部署与镜像构建指南](docs/backend-install.md)
- [分享页与分享 API 文档](docs/share-api.md)

## 主要特性

- 多用户管理与权限隔离
- 多账号批量管理、自定义检测间隔与自动删除设备
- 账号分享页：支持启停开关、密码、有效期、自定义 HTML 及 API 域名白名单（CORS）
- 自动解锁账号、关闭二步验证与定时/按需修改密码
- 代理池支持与按代理出口隔离的 HTTP 503 限流退避冷却（含随机抖动）
- 支持 Docker Compose 一键部署与 GitHub Actions 单独构建 `unblocker` / `backend` 镜像
- 分享页支持手动触发解锁（Apple 503 冷却期间自动前后端拦截保护）

## 回归测试

```bash
# 分享页访问控制与 CORS 白名单测试（需 Composer 依赖与 pdo_sqlite）
php tests/share_access.php

# HTTP 503 冷却状态解析与协议对齐测试
php tests/account_status_alignment.php
```
