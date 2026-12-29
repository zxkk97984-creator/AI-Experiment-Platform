# TLS 拓扑、代理信任与安全响应头

> 状态：**拓扑待确认**——仓库内已完成的头部均属于 HTTP 内层职责；
> HSTS 与证书管理属于真实 HTTPS 终止层（仓库外），待部署方确认后回填 §3。

实现入口为 `frontend/nginx.conf`、`backend/app/config.py` 与 `scripts/check_security_headers.sh`。当前仓库提供 HTTP 内层，真实 TLS 终止及证书责任待部署方确认。部署见[生产指南](../deployment.md)，未回填本文件待办不代表拓扑已批准。

## 1. 当前拓扑与头部责任层

```
浏览器 ──HTTPS──> [真实 TLS 终止层：学校网关/云 LB/Ingress——外部事实，见 §3]
                        │ HTTP
                        ▼
              frontend nginx（本仓库，listen 80，纯 HTTP 内层）
                        │ proxy_pass
                        ▼
              api（FastAPI，无 TLS 监听）
```

| 头部 | 责任层 | 状态 |
| --- | --- | --- |
| `X-Content-Type-Options: nosniff` | 内层 nginx（`always`，含错误响应） | ✅ 已实施 |
| `Referrer-Policy: strict-origin-when-cross-origin` | 内层 nginx | ✅ 已实施 |
| `X-Frame-Options: SAMEORIGIN` | 内层 nginx | ✅ 已实施 |
| `Content-Security-Policy-Report-Only`（基线见 §2） | 内层 nginx | ✅ 已实施（仅报告，不阻断） |
| `Strict-Transport-Security` | **仅真实 HTTPS 终止层** | ⛔ 内层禁止（回归脚本断言其不存在）；待 §3 确认后由部署方在边界配置 |
| `X-Forwarded-For` / `X-Real-IP` | 内层 nginx（覆盖为 `$remote_addr`） | ✅ 已实施；拒绝客户端提交的伪造 XFF |

### 1.1 客户端 IP 与代理链

内层 nginx 对所有 API location 使用 `proxy_set_header X-Forwarded-For $remote_addr`，
**覆盖**而不是追加客户端提交的 XFF。API 只在直接 peer 命中 `DAI_TRUSTED_PROXY_CIDRS`
时解析该头；生产启动校验要求白名单非空、可解析为 IP/CIDR，并拒绝 `0.0.0.0/0`、`::/0`。

当部署拓扑存在外层 TLS 终止代理（§3）时，`$remote_addr` 会变成外层代理地址。
此时必须按实际拓扑在内层 nginx 的 `http` 块配置 `real_ip`（`set_real_ip_from` 仅信任外层代理 CIDR，
`real_ip_header` 使用外层受控的客户端地址头）。外层应清洗客户端伪造头；未恢复真实客户端时，
登录限流会将用户归并到外层代理的单一 IP 桶。API 的 `DAI_TRUSTED_PROXY_CIDRS` 只信任直连 nginx
及实际传递链中需要信任的代理，不因某代理位于外层就无条件扩大白名单。当前内层覆盖 XFF 为恢复后的单个客户端地址，不保留外层代理链。

## 2. CSP 收紧路径

当前基线（report-only，与真实资源使用一致：Google Fonts 外链、Vue 运行时
内联样式、Notebook 同源 iframe、media blob）：

```
default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com;
font-src 'self' https://fonts.gstatic.com data:; img-src 'self' data: blob:;
connect-src 'self'; media-src 'self' blob:; frame-src 'self'; object-src 'none';
base-uri 'self'; form-action 'self'; frame-ancestors 'self'
```

收紧步骤（禁止跳过观察直接强制）：观察浏览器控制台违规 ≥ 2 周 →
替换 `style-src 'unsafe-inline'`（如可行）→ 移除 Report-Only 改为强制 →
如学校门户需要 iframe 嵌入本平台，`frame-ancestors`/`X-Frame-Options`
须同步放宽并评审（当前按“禁止非预期 frame”处理）。

API 文档默认关闭；开放 `/docs` / `/openapi.json` 时应单独评审 `DAI_API_DOCS_ENABLED`、访问范围和代理规则。CORS 不是鉴权，不能用放宽 CORS 代替授课权限或可信代理配置。

## 3. 外部待办（部署方确认后回填并签字）

| # | 待确认事实 | 负责方 | 状态 |
| --- | --- | --- | --- |
| 1 | TLS 终止位置（学校网关/云 LB/Ingress 具体产品与配置入口） | 部署方 | 待确认 |
| 2 | 在终止层配置 HSTS；`max-age=31536000` 须评估，`includeSubDomains` / preload 仅在所有覆盖子域可持续使用 HTTPS 且获批准后启用 | 部署方 | 待执行 |
| 3 | 证书签发/续期与到期监控责任方 | 部署方 | 待确认 |
| 4 | 若存在上游 CDN/缓存层，确认缓存键不受安全头影响（`Vary` 需要时补充） | 部署方 | 待确认 |
| 5 | 学校门户是否要求 iframe 嵌入本平台（影响 frame 策略，见 §2） | 学校教务 | 待确认 |

## 4. 回归护栏与现场验收

- `scripts/check_security_headers.sh`：对 `/`、`/login`、`/api/v1/health/live`、
  `/api/v1/media/x` 断言四头存在且 **HSTS 不存在**（内层越界即失败）；
- CI `docker-smoke` 在隔离 Compose 栈运行该脚本；不验证学校外层证书。

现场分别记录内层 HTTP 与外层 HTTPS 的响应头，验证有效证书、续期与到期告警。使用两个真实客户端及伪造 XFF 请求检查 IP 恢复和限流桶，不通过放宽可信 CIDR 让测试“成功”。

浏览器验证登录、Notebook、媒体、外部字体、blob 和门户嵌入要求，保存 CSP 违规与控制台结果。Report-Only 不阻断页面，不等于没有违规或已经具备强制 CSP。旧隔离容器数量、旧截图和本机 HTTP 成功均不能证明真实 TLS 边界通过。

## 生产化网关渲染与边界验证（03.2）

- 前端镜像入口脚本 `frontend/docker-entrypoint.d/30-dai-gateway.sh` 读取 `DAI_TRUSTED_GATEWAY_CIDRS`，仅在显式登记可信网关网段时渲染 `real_ip_header X-Forwarded-For` / `set_real_ip_from`；未登记时保持 Nginx 默认直连来源记录，避免任意客户端伪造真实 IP。模板见 `frontend/nginx.conf.template`。
- 应用同时校验 `DAI_TRUSTED_PROXY_CIDRS` 与导出响应头 `X-API-Version`、`X-Instance-Id`；`scripts/verify_gateway_boundary.py --base-url https://...` 校验证书、外部终止层 HSTS、内层安全头、匿名内部端点边界、伪造 `X-Forwarded-For` 与内部端口暴露。SSE/WebSocket 在网关代理下需保持 `proxy_http_version 1.1` 与 `Upgrade` 头（见前端模板）。
