# 分享页与分享 API 文档

## 分享页访问控制

用户中心与管理员面板的分享页编辑页面提供以下访问控制项：
- **启用分享页**：独立控制普通分享页（`/share/{link}`）与页面手动解锁入口；关闭后不影响分享 API 开关。
- **启用分享 API**：独立控制分享 API（`/shareapi/{link}`）接口调用；可关闭普通分享页而仅开放分享 API（需执行 `db/update/share_api_switch.sql`）。
- **有效期**：超过有效期后自动拒绝访问。
- **分享密码**：可选；设置后页面和 API 均需提供正确密码。
- **API 域名白名单**：每行填写一个完整来源（协议 + 域名 + 非默认端口），例如：
  ```text
  https://example.com
  https://app.example.com:8443
  ```
  - 仅限制分享 API，不限制普通分享页。
  - 不支持通配符、路径或用户信息；白名单为空、无 `Origin` 或不匹配时均返回 HTTP 403。
  - 若反向代理配置了全局 `Access-Control-Allow-Origin: *`，请对 `/shareapi/` 移除该覆盖并禁用缓存。

## 分享页状态与冷却保护

分享页与后台统一支持三态展示：
- **正常（绿色）**：最近检测为“正常”且未超过 `check_interval + 2` 分钟。
- **冷却中 / 暂不可用（黄色）**：后端遇到 Apple HTTP 503 限流进入冷却期，页面展示预计恢复检测时间，并**前后端双重禁用“手动解锁”按钮**以防重复触发限流。
- **异常（红色）**：账号检测失败、超时未检或冷却结束后仍未恢复。

## 分享 API

### 请求方式

- 无密码：`GET /shareapi/{分享代码}`
- 有密码：`GET /shareapi/{分享代码}/{分享密码}`
- 浏览器跨域调用支持 `GET`、`POST` 与 `OPTIONS` 预检：

```javascript
const response = await fetch('https://share.example.com/shareapi/分享代码/分享密码', {
  credentials: 'omit'
});
if (!response.ok) throw new Error('分享 API 访问被拒绝');
const data = await response.json();
```

### 响应示例

```json
{
  "code": 200,
  "msg": "获取成功",
  "status": true,
  "accounts": [
    {
      "id": 1,
      "username": "example@icloud.com",
      "password": "********",
      "status": false,
      "account_state": "cooldown",
      "status_label": "暂不可用（冷却中，上次检测正常）",
      "cooldown_until": "2026-12-12 18:20:30",
      "cooldown_until_ts": 1797070830,
      "last_check": "2026-12-12 18:00:00",
      "remark": "美区共享"
    }
  ]
}
```

### 账号字段说明

| 字段 | 类型 | 说明 |
| :--- | :--- | :--- |
| `id` | int | 账号 ID |
| `username` | string | Apple ID 用户名 |
| `password` | string | Apple ID 密码 |
| `status` | bool | 兼容旧版客户端的布尔状态（默认冷却期为 `false`；在 `.env` 开启 `SHARE_COOLDOWN_KEEP_STATUS = true` 时，上次检测正常的账号在冷却期内保持 `true`） |
| `account_state` | string | 精确状态枚举：`normal`（正常）、`cooldown`（503 冷却中）、`error`（异常） |
| `status_label` | string | 面向访客的中文状态描述 |
| `cooldown_until` | string \| null | 预计恢复检测时间（`Y-m-d H:i:s`），非冷却期为 `null` |
| `cooldown_until_ts` | int \| null | 预计恢复检测的 Unix 秒级时间戳，便于前端按本地时区渲染 |
| `last_check` | string | 最近一次检测时间 |
| `remark` | string | 前端备注 |
