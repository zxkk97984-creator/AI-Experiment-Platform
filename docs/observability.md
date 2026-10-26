# 日志与排障

本指南覆盖当前单机开发 / Compose 部署。启动方式见[开发指南](development.md)，发布流程见[生产部署](deployment.md)。

## 日志入口

| 场景 | 入口 | 内容 |
| --- | --- | --- |
| Linux 一键开发栈 | `./start.sh logs <name>` | 各进程控制台输出；默认目录 `/tmp/dai-dev`，可用 `DAI_DEV_RUN_DIR` 覆盖 |
| 后端结构化文件 | `backend/logs/` | 已配置文件日志的 API / Worker JSON 行和轮转副本 |
| 生产控制台 | `docker compose -f docker-compose.prod.yml logs <service>` | 对应容器 stdout / stderr |
| 生产应用文件 | `app_logs` 卷的 `/app/logs` | 挂载该卷并启用文件日志的进程输出，不等于所有服务的日志 |
| 管理员页面 | `/admin/logs` | 当前仅支持 API 与 Judge Worker 两种文件来源 |

开发日志名：`api`、`frontend`、`judge`、`envbuilder`、`accounts`、`kernel`、`practice`、`lab`、`ai`。不要把脚本名 `kernel` 与生产 Compose 服务名 `kernel-worker` 混用。

```bash
# 根目录；按实际启动模式选择，不必两组都运行
./start.sh logs kernel
./start.sh logs practice
docker compose -f docker-compose.prod.yml logs --tail=200 api worker kernel-worker practice-worker
```

## 结构化文件日志

实现位于 `backend/app/logging_config.py`：

- 文件始终采用 JSON 行；控制台在开发环境可读、生产环境使用 JSON。
- 基本字段为 `ts`、`level`、`logger`、`rid`、`message`，按需附带操作、用量、尝试次数和异常 `exc`。
- API 接收 / 生成请求 ID；关联异步任务时还应核对业务任务 ID，不要假定全部 Worker 自动继承 HTTP 上下文。
- `DAI_LOG_DIR` 为空时禁用文件日志；默认 `logs`。`DAI_LOG_MAX_BYTES` 默认 20 MiB，`DAI_LOG_BACKUP_COUNT` 默认 10 份轮转副本。
- 文件不可写时降级为控制台，不阻断启动。因此“API 正常但日志页为空”应检查目录、权限和卷，而不只是检查 HTTP 状态。
- JSON formatter 剔除名称包含 API Key、密码、Secret、Authorization、Cookie 等敏感键的附加字段；这不等于自动清洗任意消息。业务代码仍不得记录秘密或学生源码原文。

API 文件为 `dai-api.log`，Judge / AI 入口使用 `dai-worker.log`。Practice Worker 配置了独立 `dai-practice-worker.log`，但管理员日志 API 目前不提供该来源。其他 Worker 应先查各自控制台，不要假定它们都有同名应用文件。

## 管理员系统日志页

管理员侧栏“系统 → 系统日志”提供：

- API / Judge Worker 来源切换及轮转副本选择。
- 级别下限、消息 / logger / request_id 关键词过滤。
- AI 事件过滤、结构化字段与异常堆栈展开、可选 10 秒刷新。

对应接口为 `GET /api/v1/admin/logs` 和 `GET /api/v1/admin/logs/files`。后端同样要求 admin 角色，来源只允许 `api` / `worker`，路径限制在配置目录内；这不是任意文件浏览器。

## 常见故障

| 现象 / 日志 | 排查方向 |
| --- | --- |
| API ready 失败 | MySQL / Redis 连接、权限和迁移；ready 不检查全部 Worker |
| 登录 / 刷新返回 503 | Redis 故障时认证 fail-closed，先恢复依赖，不要跳过认证或限流 |
| Notebook 长时间排队 | `kernel-worker`、数据库执行状态、环境版本与 daemon / Storage 一致性 |
| 自主练习长时间排队 | `practice-worker`、独立并发上限和相关队列；正式 Judge 不代替它 |
| 账号导入不推进 | `account-worker`、独立加密密钥、任务租约与批次明细 |
| `finish_reason=length` | AI completion 预算耗尽，结合操作名检查 `ai_client.py` 的预算；不要未经回归直接调高 |
| `ai_retries_exhausted` | AI 重试耗尽，检查上游、配置和人工复核路径 |
| AI 401 / 403 | 在秘密管理中核对 Key 与权限，不把 Key 放进日志或截图 |
| AI timeout / 5xx | 上游服务或网络问题，核对有界重试与复核状态 |
| `review_required` | 需要人工处理，不能直接将平台故障按学生 0 分结算 |
| 环境构建失败 | `environment-builder`、真实 digest、Registry 权限、push / pull-back 及资源限制 |

## 运维边界

Compose stdout 使用 `json-file` 的 50 MiB × 5 份限制，应用文件随 `app_logs` 卷生命周期保留。二者不是同一份日志，也不是业务备份。

当前管理员页面是单机文件视图，不提供集中式多副本日志或主动告警。多副本部署、错误率 / 队列积压告警和长期保留策略需要另外接入并验收。生产排障导出应最小化范围、保护个人信息，不提交日志、密钥、Cookie 或源码到 Git。
