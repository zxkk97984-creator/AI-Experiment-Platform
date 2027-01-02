# 生产部署与升级

本指南承接[项目 README](../README.md)，用于部署方在真实主机准备、演练和发布。命令未执行即不构成验收证据；[生产证据清单](production-evidence-checklist.md)中的外部门禁必须另行完成。

## 部署约定

- 生产使用 `docker-compose.prod.yml`，只运行 CI 发布并验证过的后端 / 前端 digest 镜像。
- `docker-compose.build.yml` 只用于 CI、E2E 和隔离源码验收，不能加载到正式生产发布。
- 数据库迁移由一次性 `migrate` 服务执行，API 启动不会自动升级数据库。
- 操作在仓库根目录执行；仓库中的 Compose、迁移和 bootstrap 脚本应与待发布镜像版本一致。
- 当前方案有持有 Docker Socket 的可信调度服务。应使用专用执行主机，不承载其他敏感业务；具体风险见 [Socket 隔离](security/docker-socket-isolation.md)。

## 1. 准备配置与秘密

复制根目录模板，填写真实值后才能运行后续 Compose 命令：

```bash
cp .env.example .env
chmod 600 .env
mkdir -p /opt/dai/judge-work
```

| 配置组 | 必须核对 |
| --- | --- |
| 应用 | `DAI_ENVIRONMENT=production`、`DAI_MIGRATION_MODE=production`、独立随机 `DAI_SECRET_KEY` |
| 数据库与 Redis | `DAI_DB_USER`、`DAI_DB_PASSWORD`、`DAI_DB_ROOT_PASSWORD`、`DAI_REDIS_PASSWORD` |
| Web 边界 | 真实 `DAI_CORS_ORIGINS`、`DAI_TRUSTED_PROXY_CIDRS`、TLS 与证书；默认保持 `DAI_API_DOCS_ENABLED=false` |
| 应用镜像 | `DAI_BACKEND_IMAGE`、`DAI_FRONTEND_IMAGE` 为 CI 发布的完整 `repository@sha256:...` |
| 运行镜像 | 审核后的 `DAI_MYSQL_IMAGE`、`DAI_REDIS_IMAGE`、Judge / Kernel 引用；不得依赖可变标签 |
| basic 引导 | 全新库使用真实 `DAI_BASIC_ENVIRONMENT_IMAGE_DIGEST`；基础镜像 `DAI_ENV_BASE_IMAGE` 也要真实固定 |
| 主机目录 | `DAI_JUDGE_HOST_WORK_DIR` 是 daemon 所在主机的绝对路径，与实际创建的目录一致 |
| 账号与文件 | 账号凭据使用独立 `DAI_ACCOUNT_SECURITY_KEYS`；Storage、卷、密钥纳入备份 |
| Registry | `DAI_ENV_REGISTRY_DOCKER_CONFIG_FILE` 指向受控、只读、包含真实凭据的 Docker config 文件 |
| AI | 审批完成前保持 `DAI_AI_ENABLED=false`，不启动 `ai` profile |

V2 环境编辑器还有 Python 版本映射、包索引、快照源、Registry 与构建资源配置，见[环境档位运维手册](environment-profiles.md)。不要把示例 digest、空凭据或开发默认密码当成可发布配置。

生产 Compose 只发布 Nginx 的 `${FRONTEND_PORT:-8080}`，不发布 MySQL、Redis 和 API 的宿主端口。TLS 由实际网关 / 代理拓扑完成，不能把本地 HTTP smoke 当成 TLS 验收。

### 可信代理与登录限流

API 只有在直接代理 peer 和必要中间跳可信时才解析 X-Forwarded-For，否则使用直连 peer。生产校验拒绝空配置、`0.0.0.0/0` 与 `::/0`。

Compose 默认 CIDR 覆盖 Docker bridge 的 `172.16.0.0/12`，部署时应按实际网络收窄或替换。启动基础设施后可检查网络（自定义 `-p` 时替换项目名前缀）：

```bash
docker network ls --filter label=com.docker.compose.project=dai-experiment-platform
docker network inspect dai-experiment-platform_internal --format '{{(index .IPAM.Config 0).Subnet}}'
```

仓库 Nginx 用 `$remote_addr` 覆盖客户端 XFF，不直接追加用户提交的链。外层 LB / TLS 代理的真实客户端恢复与验证见 [TLS 拓扑](security/tls-topology.md)，需要用不同客户端确认不会共用同一限流桶。

## 2. 准备 Judge / Kernel 镜像

在批准的镜像构建环境登录学校 Registry，替换下方示例仓库与基础镜像值；占位字符串不能直接执行发布：

```bash
RELEASE_TAG="$(git rev-parse --short=12 HEAD)"
JUDGE_TAG="registry.school.example/dai/judge:${RELEASE_TAG}"
KERNEL_TAG="registry.school.example/dai/kernel:${RELEASE_TAG}"
JUDGE_BASE_REF='python:3.12-slim@sha256:<真实多架构digest>'
KERNEL_BASE_REF='python:3.12-slim@sha256:<真实多架构digest>'

docker build --build-arg DAI_JUDGE_BASE_IMAGE="$JUDGE_BASE_REF" -t "$JUDGE_TAG" backend/docker/judge
docker run --rm --network none "$JUDGE_TAG" python -c 'import pytest, numpy, pandas, sklearn'
docker push "$JUDGE_TAG"
docker image inspect "$JUDGE_TAG" --format '{{index .RepoDigests 0}}'

docker build --build-arg DAI_KERNEL_BASE_IMAGE="$KERNEL_BASE_REF" -t "$KERNEL_TAG" backend/docker/kernel
docker run --rm --network none "$KERNEL_TAG" python -c 'import ipykernel, numpy, pandas, sklearn, matplotlib'
docker push "$KERNEL_TAG"
docker image inspect "$KERNEL_TAG" --format '{{index .RepoDigests 0}}'
```

将两条完整 Registry 引用写入生产 `.env` 的 `DAI_JUDGE_IMAGE` / `DAI_KERNEL_IMAGE`，在目标 daemon 上按 digest `docker pull`、`docker image inspect` 并再次执行 smoke。保存构建、推送、回拉和 smoke 输出。

## 3. 准备首个 basic 环境

**两种 digest 不能混用**：

- Legacy basic seed 的 `DAI_BASIC_ENVIRONMENT_IMAGE_DIGEST` 保存目标 Docker daemon 可解析的本机 image ID，即裸 `sha256:...`。
- V2 环境版本使用完整 `repository@sha256:...` Registry 引用。
- Judge / Kernel 生产配置也要求完整 Registry 引用，不接受裸本机 ID 或 `latest`。

首个 Legacy basic 可在**全新、隔离、无业务数据**的 disposable Compose 项目构建、smoke 并导出，在目标机导入后读取 image ID。`scripts/build-basic-environment-ci.sh` 会读取隔离库中的首个环境版本并回写结果，绝不能指向既有开发业务库或生产库。

先将候选配置保存到仓库外（示例路径不要含空格）：

```bash
mkdir -p "$HOME/.config/dai"
cp .env.example "$HOME/.config/dai/basic-build.env"
chmod 600 "$HOME/.config/dai/basic-build.env"
```

编辑该文件：设置独立数据库 / Redis 密码、工作目录、真实 Judge / Kernel 与基础镜像引用，同时设置：

```dotenv
DAI_ENVIRONMENT=development
DAI_MIGRATION_MODE=disposable
DAI_AI_ENABLED=false
DAI_BACKEND_IMAGE=dai-backend:basic-build
DAI_FRONTEND_IMAGE=dai-frontend:basic-build
```

然后在隔离项目执行：

```bash
docker compose -p dai-basic-build --env-file "$HOME/.config/dai/basic-build.env" \
  -f docker-compose.prod.yml -f docker-compose.build.yml up -d --wait mysql redis
docker compose -p dai-basic-build --env-file "$HOME/.config/dai/basic-build.env" \
  -f docker-compose.prod.yml -f docker-compose.build.yml run --rm migrate

# 密码与 base digest 必须和隔离配置及 basic v1 的 base_image_ref 一致
DAI_BASIC_BUILD_RELEASE=true \
DAI_BASIC_IMAGE_ARCHIVE="$HOME/.local/share/dai/dai-env-basic.tar" \
DAI_DB_ROOT_PASSWORD='<隔离库root密码>' \
DAI_ENV_BASE_IMAGE='python:3.12-slim@sha256:<真实多架构digest>' \
COMPOSE_FILES="-p dai-basic-build --env-file $HOME/.config/dai/basic-build.env -f docker-compose.prod.yml -f docker-compose.build.yml" \
bash scripts/build-basic-environment-ci.sh
```

脚本发布模式要求真实基础镜像 digest，且必须设置镜像归档或 Registry 输出。将归档安全传到目标机后执行：

```bash
docker load -i /path/to/dai-env-basic.tar
docker image inspect dai-env-basic:ci --format '{{.Id}}'
docker run --rm --network none dai-env-basic:ci python -c "import ipykernel, pytest; print('basic image smoke: ok')"
```

把目标机返回的裸 image ID 写入生产 `DAI_BASIC_ENVIRONMENT_IMAGE_DIGEST`。不要把脚本可选 Registry 输出填入这个 Legacy 字段；禁止全 0、全 1、disposable 或其他示例值。归档只包含镜像，不包含数据库、上传文件或秘密。

## 4. 生产 bootstrap 与启动

所有镜像与配置准备好后：

```bash
docker compose -f docker-compose.prod.yml config --quiet
docker compose -f docker-compose.prod.yml pull
docker compose -f docker-compose.prod.yml up -d --wait mysql redis
docker compose -f docker-compose.prod.yml run --rm migrate
docker compose -f docker-compose.prod.yml up -d --wait
docker compose -f docker-compose.prod.yml ps
```

统一 bootstrap 按 `base → b4c5d6e7f890 → basic seed → head` 执行；新库或部分迁移库必须使用此入口。运行前确认数据库 URL 和备份，不要以 `create-admin` 的建表行为代替 Alembic。

### 服务职责

| 服务 | 职责 |
| --- | --- |
| `api` / `frontend` | FastAPI / Nginx SPA 与 API 反代 |
| `worker` | 正式作业、考试判题及恢复 |
| `kernel-worker` | Notebook 异步执行，与 API 共享对应 daemon、工作目录和存储 |
| `practice-worker` | 自主练习队列与独立容量限制 |
| `lab-worker` | 实验训练、推理、评分和租约恢复 |
| `environment-builder` | 环境镜像构建、Registry 验证 |
| `account-worker` | 名单导入、账号和密码后台任务 |
| `ai-worker` | 可选 AI 队列消费者，默认 `ai` profile 不启动 |
| `migrate` | 一次性数据库 bootstrap |

生产编排包含 `lab-worker`；不要把本地脚本按开关启动的规则套用到全部 Compose 服务。各功能开关与资源预算以 Compose 和 Settings 为准。

Practice Worker 消费独立练习确定性 / AI 队列；正式 `ai-worker` 及一键配置 / 完整试判的 AI 阶段不能与它混为一谈。更新 AI 配置时也须协调重启实际使用该配置的 Practice / Lab 等服务，不能只重启正式 Judge。

审批完成并配置有效 AI 服务后，才可显式启用：

```bash
docker compose -f docker-compose.prod.yml --profile ai up -d ai-worker
```

仅开启 profile 不会替代 `DAI_AI_ENABLED` 配置。AI Worker 不挂载 Docker Socket、judge-work 或 Registry Secret。

### 验证与首个账号

```bash
# 8080 仅为默认本机健康检查端口，实际浏览器使用批准的 HTTPS 入口
curl -fsS http://localhost:8080/api/v1/health/live
curl -fsS http://localhost:8080/api/v1/health/ready
docker compose -f docker-compose.prod.yml logs --tail=200 kernel-worker practice-worker environment-builder
BASE_URL=http://localhost:8080 ./scripts/check_security_headers.sh
./scripts/verify_host_isolation.sh
```

ready 成功证明 API、MySQL、Redis 和账号凭据加密密钥就绪。还需真实账号走通单元执行、正式提交、自主练习、实验、账号批次与成绩发布。在受控终端使用 `app.cli create-admin` 创建管理员。同名管理员将被启用、更新姓名并重置密码，同名学生或教师会阻止操作。不要向生产播种固定密码的 Demo / E2E 账号。

## 5. 升级、备份与回滚

API 与 Worker 通过 `create_engine_from_url` 建立 MySQL 连接时设置会话时区为 UTC。此设置不修改数据库全局时区，也不转换现有 DATETIME 数据。如果旧环境使用本地时间，升级前先完成在途账号批次，核对历史时间字段和任务租约。外部 SQL 工具与独立迁移连接需要单独确认时区，不能给全部历史记录统一加减固定小时数。

1. 固定待发布 commit / 镜像引用，备份数据库、Redis、Storage、对应凭据密钥和镜像证据。
2. 在隔离副本演练迁移和恢复，核对行政班、授课名单、提交、评分版本和正式成绩快照。
3. 协调暂停 / 重启相关旧消费者，按迁移要求完成 bootstrap 后启动同版本服务，避免新旧协议混跑。
4. 验证健康、数据对账和完整业务路径，再逐步开放使用。

Judge 消息 `RPUSH` 入队、`BLPOP` 消费，升级不能与旧 `BRPOP` 消费者混跑，也不能清空现有消息。成绩与任务结果依赖认领栅栏和修订号，不能只升级 API 而长期保留旧 Worker。

学期关闭、旧班归档或授课实例停用遇到 `409 EXAMS_IN_PROGRESS` 时，应先完成收卷；超时但仍 `started` 的考试也会阻止关闭。共享课程仍有在考答卷时，下架或归档返回 `409 COURSE_HAS_ACTIVE_EXAMS`。关闭后的历史读取与已受理评分不应被误当成新学生写入。

生产以 forward migration 为默认；不要把 `downgrade` 当业务回滚。具体依赖[备份恢复](backup-restore.md)、[环境回滚约束](environment-profiles.md)和[教学操作与迁移](teaching-guide.md)。不得递归删除业务目录、执行全局镜像 prune 或删除持久卷来“重置发布”。

历史测试计数回填在确认过的数据库上先 dry-run（`backend/`）：

```bash
.venv/bin/python ../scripts/backfill_test_counts.py --dry-run
# 审核 dry-run 后再决定是否去掉 --dry-run
```

## 6. 发布证据与限制

必须分别记录应用与运行镜像、Registry、TLS、Socket、备份恢复、目标容量、监控告警和 AI 审批的责任方、时间与输出。源码构建 smoke、Fixture 数据、页面截图和旧测试数不能替代这些证据。

- [生产证据清单](production-evidence-checklist.md)
- [容量验证](school-capacity.md)
- [安全文档导航](README.md#发布与安全)

## 日志与排障

| 场景 | 入口 | 边界 |
| --- | --- | --- |
| Linux 一键开发栈 | `./start.sh logs <name>` | 控制台日志默认在 `/tmp/dai-dev`，可用 `DAI_DEV_RUN_DIR` 覆盖 |
| 后端文件日志 | `backend/logs/` | 已配置文件日志的进程，JSON 行与轮转副本 |
| 生产控制台 | `docker compose -f docker-compose.prod.yml logs <service>` | 对应容器 stdout / stderr |
| 生产文件日志 | `app_logs` 卷的 `/app/logs` | 仅覆盖挂载该卷并开启文件日志的进程 |
| 管理员页面 | `/admin/logs` | 仅 API / Judge Worker 文件来源，不是任意文件浏览器 |

开发日志名为 `api`、`frontend`、`judge`、`envbuilder`、`accounts`、`kernel`、`practice`、`lab`、`ai`；生产则使用 Compose 服务名，例如 `kernel-worker`。

```bash
# 根目录；选择实际启动模式，不必两组都运行
./start.sh logs kernel
./start.sh logs practice
docker compose -f docker-compose.prod.yml logs --tail=200 api worker kernel-worker practice-worker
```

`backend/app/logging_config.py` 定义文件格式与轮转。基本字段为 `ts`、`level`、`logger`、`rid`、`message`；异步任务还需结合业务任务 ID，不假定所有 Worker 自动继承 HTTP 请求上下文。

- `DAI_LOG_DIR` 默认 `logs`，置空禁用文件日志；`DAI_LOG_MAX_BYTES` 默认 20 MiB，`DAI_LOG_BACKUP_COUNT` 默认 10。
- API 写 `dai-api.log`，Judge / AI 入口写 `dai-worker.log`，Practice 写独立的 `dai-practice-worker.log`；其他 Worker 先查控制台。
- 文件不可写时降级为控制台。因此日志页为空不等于服务没有运行。
- `GET /api/v1/admin/logs` 与 `GET /api/v1/admin/logs/files` 限管理员，来源仅 `api` / `worker`；页面支持轮转、级别、关键词、AI 事件、异常详情和可选刷新。
- 格式器会剔除敏感名称的附加字段，但不会自动清洗任意消息。禁止记录密码、Key、令牌、Cookie 和学生源码原文。
- Compose 控制台日志限制为 50 MiB × 5；文件日志另随卷保留。两者均不能替代业务备份。当前未提供集中式多副本日志或主动告警，需部署方另行接入。

| 现象 | 检查方向 |
| --- | --- |
| API ready 失败 | MySQL / Redis、权限、连接与迁移；不代表全部 Worker 已验证 |
| 登录 / 刷新 503 | 恢复 Redis；不得跳过认证与限流 |
| Notebook / 练习长时间排队 | 各自 Kernel / Practice Worker、数据库状态、绑定镜像和预算 |
| 账号导入不推进 | Account Worker、独立加密密钥、任务租约和批次明细 |
| 实验训练 / 评分失败 | Lab Worker、运行状态、实际镜像、资源及人工复核路径 |
| `finish_reason=length` | AI completion 预算；结合操作名检查，不未经回归直接调高 |
| AI 401 / 403、超时或重试耗尽 | 供应商权限、秘密配置、网络与人工复核；不输出 Key |
| 环境构建失败 | Builder readiness、Registry、digest、推送回拉与构建资源 |

生产导出日志需最小化范围并保护个人信息，不提交日志或凭据到 Git。

## 依赖安全审计

Python 风险接受配置为 [security/sca-accepted.json](security/sca-accepted.json)，当前 `accepted` 为空。它是 `scripts/check_sca.py` 的机器输入，即使没有例外也不能删除。旧临时接受项已于 2026-10-08 移除，不允许沿用其放行结论。

```bash
# 根目录；执行环境需另外安装 pip-audit
backend/.venv/bin/python -m pip_audit -r backend/requirements.txt --format json
backend/.venv/bin/python scripts/check_sca.py
```

```bash
# frontend/；检查锁文件中的生产依赖
npm audit --omit=dev --audit-level=high --registry=https://registry.npmjs.org
```

镜像源不支持 audit 时，不能把工具错误当成零漏洞；可显式使用批准的审计源，不需要改写本机 npm 全局配置。不要自动执行强制升级。

Python 门禁要求所有依赖都有完整的审计结果，未接受的漏洞阻断。即使 pip-audit 退出码为 0，只要某个依赖报告了 `skip_reason`，也不能当作零漏洞放行；先核实该依赖在审计源中的名称、版本和可用性，再重新运行。脚本按包名 / 版本匹配 JSON 中的例外，**不自动验证责任人或到期日**。如需新例外，必须先记录漏洞、版本、可达性论证、补救措施、责任人、批准与到期日，再同步机器配置并按期人工复核；当前没有新增批准。

requirements / 锁文件中的版本和单次审计结果不能证明最终镜像安全，发布仍需对实际安装清单重新审计。网络不可用或审计失败时保持未验证，不复用旧“零漏洞”记录。

## 生产化部署清单与发布验收（03 / 08）

以下工具补齐生产发布清单与现场验收流程；脚本不会自动修改线上服务器，`--plan`/离线模式可在开发环境演练。

| 步骤 | 工具 | 验证内容 |
| --- | --- | --- |
| 部署清单 | `deploy/deployment-manifest.template.yaml`、`scripts/verify_deployment_manifest.py` | 实例身份、镜像固定摘要、资源与连接预算、卷/工作目录冲突、秘密引用、AI 默认关闭 |
| 预发布隔离 | `docker-compose.staging.yml` | 独立项目名、网络、卷、`dai_staging` 库、Redis 逻辑库与 `staging/` 对象前缀 |
| 网关边界 | `frontend/nginx.conf.template` + `frontend/docker-entrypoint.d/30-dai-gateway.sh`、`scripts/verify_gateway_boundary.py` | 仅登记网关 CIDR 渲染 `real_ip`，未登记时保持默认直连；安全头、匿名内部端点边界、版本/实例一致 |
| 镜像供应 | `.github/workflows/ci.yml`（`publish-images`）、`scripts/verify_image_supply.py` | 构建来源标签、Registry 推送（GHCR 或学校 Registry）、回拉、架构核对与 smoke；Legacy basic 本机 ID 与 V2 仓库摘要分别核对 |
| 执行隔离 | `scripts/verify_host_isolation.sh --require-live-containers`、容器 `dai.instance_id`/`dai.task_type`/`dai.execution_id` 标签 | Docker Socket 持有者、2375/2376 未监听、判题/内核/实验三类沙箱隔离参数与归属 |
| 初始化与升级 | `scripts/verify_db_init_and_upgrade.py`、`scripts/bootstrap_database.py` | 空库两阶段 bootstrap、单头、模型零漂移、basic 环境可用、中断重入、历史副本升级前后计数一致 |
| 全新部署验收 | `scripts/verify_clean_deployment.py` | 新实例管理员/教师/学生真实接口闭环、版本/实例/迁移 head/文件摘要/提交回执、其它实例不受影响 |
| 维护与回退 | 管理端 `/api/v1/admin/maintenance/*`、`scripts/verify_release_and_rollback.py` | 持久化维护状态机（freeze_new → in_flight → quiesced → migrating → normal），停写回执、在考保存放行、迁移/恢复命令仅在静止窗口执行 |
| 发布清单 | `scripts/generate_release_manifest.py` | 提交、CI、镜像、迁移 head、配置摘要、服务角色/队列、Worker 心跳副本与版本/队列不一致、最近备份与容量报告 |

- 生产入口必须使用 HTTPS；`scripts/verify_gateway_boundary.py --base-url https://...` 会校验证书、HSTS（外部终止层）、安全头、版本头与内部端点越权。
- 维护接口需要 `maintenance:switch` 运维权限；数据库为唯一事实源，Redis 仅通知缓存。控制面不可用时保留最后已知停写状态。
- 发布清单的 `--require-ok` 需要目标实例的实际 Worker 心跳。设置 `DAI_INSTANCE_ID` 并通过环境变量 `DAI_DATABASE_URL` 提供只读连接，或显式指定 `--database-url`。实例标识区分大小写。每个启用的角色都需要在线副本，在线副本须报告目标版本和完整的预期队列。没有数据库时仍可生成离线草稿，但 `ok` 为 `false`。其他实例的心跳或备份不能代替本实例的证据。
- 发布证据按 `docs/production-evidence-checklist.md` 与 `docs/production-readiness-runlog.md` 归档；仓库内脚本/CI 结果不能替代现场签字。

`verify_clean_deployment.py` 使用配置中的专用身份。建议在 `expected.instance_id` 和 `expected.version` 中指定目标实例与版本；清单、身份或就绪预检失败时不再继续运行学生操作。Notebook 返回 HTTP 202 只表示排队：脚本按记录、单元格和执行 ID 轮询，只有取得成功终态且无内核错误，才会正式提交。可用 `--execution-wait 180` 调整等待上限（秒）；超时或取消均记作验收失败，不自动重提。
