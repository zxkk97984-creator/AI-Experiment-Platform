# TLS 责任层与安全响应头（TASK-030 / F-20）

> 状态：**拓扑待确认**——仓库内已完成的头部均属于 HTTP 内层职责；
> HSTS 与证书管理属于真实 HTTPS 终止层（仓库外），待部署方确认后回填 §3。

2026-10-26 对照 `frontend/nginx.conf`、`backend/app/config.py` 和安全头脚本核对了职责；当前仍是 HTTP 内层 + 外部 TLS 终止，不因文档更新确认外部拓扑。部署入口见[生产指南](../deployment.md)。

## 1. 当前拓扑与头部责任层（代码事实，2026-08-14 核查）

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
此时必须在内层 nginx 的 `http` 块配置 `real_ip`（`set_real_ip_from` 外层代理 CIDR +
`real_ip_header X-Forwarded-For` 或 `X-Real-IP`），并同步把外层代理 CIDR 加入
`DAI_TRUSTED_PROXY_CIDRS`；否则登录限流会将全体用户归并到外层代理的单一 IP 桶。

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
| 2 | 在终止层配置 HSTS：`max-age=31536000; includeSubDomains`（preload 视需要评估） | 部署方 | 待执行 |
| 3 | 证书签发/续期与到期监控责任方 | 部署方 | 待确认 |
| 4 | 若存在上游 CDN/缓存层，确认缓存键不受安全头影响（`Vary` 需要时补充） | 部署方 | 待确认 |
| 5 | 学校门户是否要求 iframe 嵌入本平台（影响 frame 策略，见 §2） | 学校教务 | 待确认 |

## 4. 回归护栏与演练记录

- `scripts/check_security_headers.sh`：对 `/`、`/login`、`/api/v1/health/live`、
  `/api/v1/media/x` 断言四头存在且 **HSTS 不存在**（内层越界即失败）；
- CI `docker-smoke` job 在 compose 栈上运行该脚本（TASK-030）。

演练记录（2026-08-14，隔离 compose 项目 `dai-t030`，`FRONTEND_PORT=18080`）：
- 全新 MySQL 卷两步迁移（`upgrade b4c5d6e7f890` → basic 种子 → `upgrade head`）成功，
  全栈 6 容器 healthy；
- `check_security_headers.sh` 4 条路径全部通过，HSTS 断言通过（内层无 HSTS）；
- 浏览器实测（Playwright）：登录页渲染正常、admin 登录成功进入 `/admin/users`、
  控制台 0 错误 0 警告——CSP report-only 无功能阻断（截图 `t030-admin-dashboard.png`）；
- 功能回归：登录/Notebook/媒体路径由 e2e 套件守护（CSP 为 report-only，
  按设计不产生任何阻断）。
