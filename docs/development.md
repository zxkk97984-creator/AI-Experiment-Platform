# 本地开发与测试

本指南用于隔离开发库。首次安装与 Linux / WSL2 一键启动见[项目 README](../README.md#快速开始)；生产部署使用[独立指南](deployment.md)，不要运行开发 bootstrap 或 Demo seed 操作真实业务库。

## 环境与约定

- Python 3.12、Node.js 20、Docker Engine / Desktop、Docker Compose v2。
- Linux 一键脚本还需要 `curl`、`setsid`、`ps` 和 `/proc`。macOS 与原生 Windows 使用手动方式；Windows 推荐 WSL2。
- 下文命令会注明工作目录。Unix 使用 `.venv/bin/python`；PowerShell 对应 `.venv\Scripts\python.exe`。
- Python 依赖：`backend/requirements-dev.txt`；前端使用 `npm ci`，不要跳过锁文件。

## 配置文件与密钥

| 文件 | 使用者 |
| --- | --- |
| `backend/.env.example` → `backend/.env` | 宿主机 API 和 Worker；通常在 `backend/` 目录运行 |
| 根目录 `.env.example` → 根目录 `.env` | 生产 Compose，不是本地后端模板 |
| `frontend/vite.config.js` | `/api` 默认代理到 `http://localhost:8000` |

配置来自 `backend/app/config.py`，环境变量优先于 `.env`。`DAI_ENV_FILE` 可显式指定文件；设为空可禁止自动读取 `.env`，适合测试隔离。

开发配置至少确认数据库、Redis、CORS、密钥，以及以下两项：

```dotenv
DAI_ENVIRONMENT=development
DAI_AI_ENABLED=false
DAI_API_DOCS_ENABLED=true
```

当前开发模板开启了 AI 开关，但未提供 API Key。首次运行应显式关闭；不要依赖缺 Key 作为关闭机制。一键脚本仅根据开关决定是否启动 AI Worker。`DAI_API_DOCS_ENABLED` 默认 `false`，不开启时 `/docs`、`/redoc` 和 `/openapi.json` 不提供服务。

JWT 密钥应替换为自己的随机值。账号批次、密码策略和凭据交付另需独立 Fernet 密钥，不能复用 JWT 密钥：

```bash
# 在 backend/ 执行；输出放入本机秘密配置，不要提交
.venv/bin/python -c 'import secrets; print(secrets.token_hex(32))'
.venv/bin/python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
```

两条输出分别用于 `DAI_SECRET_KEY` 和 `DAI_ACCOUNT_SECURITY_KEYS`；密钥轮换与备份见[账号管理](account-management.md)。

## 一键启动与停止

在仓库根目录执行：

```bash
./start.sh --no-browser
./start.sh status
./start.sh logs api
./start.sh logs kernel
./start.sh logs practice
./start.sh restart
./start.sh stop
```

不带参数的 `./start.sh` 还会尝试打开浏览器。支持的日志名为 `api`、`frontend`、`judge`、`envbuilder`、`accounts`、`kernel`、`practice`、`lab`、`ai`。

`scripts/dev-up.sh` 的实际顺序：

1. 检查依赖和 Docker 权限，启动并等待 MySQL / Redis 健康。
2. 固定 `DAI_ENVIRONMENT=development`、`DAI_MIGRATION_MODE=disposable`，执行统一 bootstrap。
3. 缺少本地 Judge / Kernel 镜像时构建它们。
4. 启动 API、Judge、Environment Builder、Account、Kernel、Practice Worker；按配置启动 Lab / AI Worker。
5. 启动 Vite，检查进程存活、API ready 和前端 HTTP。

固定 disposable 模式不代表可以连接生产库：数据库 URL 仍必须是隔离开发库。脚本不会自动创建管理员、播种 Demo 或完成真实 basic 环境镜像构建。停止入口保留 MySQL / Redis 数据卷。

| 变量 | 默认值 | 用途 |
| --- | --- | --- |
| `DAI_PYTHON` | `backend/.venv/bin/python` | 后端解释器 |
| `DAI_DEV_API_PORT` | `8000` | API 端口，同时传给 Vite 代理 |
| `DAI_DEV_RUN_DIR` | `/tmp/dai-dev` | PID、控制台日志和端口记录 |
| `DAI_DEV_NO_BROWSER` | 未设置 | `1` 时不自动打开浏览器 |

## 手动启动

### 初始化数据库与管理员

先在根目录启动基础设施，再在 `backend/` 完成迁移：

```bash
docker compose up -d --wait mysql redis
cd backend
DAI_ENVIRONMENT=development DAI_MIGRATION_MODE=disposable .venv/bin/python ../scripts/bootstrap_database.py
.venv/bin/python -m alembic current
.venv/bin/python -m alembic heads
```

全新库必须经过 `base → b4c5d6e7f890 → basic seed → head`，不要跳过中间种子直接 `alembic upgrade head`。basic 的 disposable 记录不代表镜像已经可执行。

如不使用 Demo 管理员，可手动创建（Bash，仍在 `backend/`）：

```bash
read -r -s -p '管理员密码：' ADMIN_PASSWORD
printf '\n'
.venv/bin/python -m app.cli create-admin --username admin --password "$ADMIN_PASSWORD" --real-name Administrator
unset ADMIN_PASSWORD
```

该命令会更新同名已存在账号的密码和管理员身份，不是只读检查；只对确认过的本地账号执行。密码参数仍可能短暂出现在本机进程列表中。

### 启动 API 与各类 Worker

以下每条在独立终端的 `backend/` 目录执行：

| 服务 | 命令 | 职责 |
| --- | --- | --- |
| API | `.venv/bin/python -m uvicorn app.main:app --reload --host 0.0.0.0 --port 8000` | HTTP 与后台扫描 |
| Judge | `.venv/bin/python -m app.worker.judge_worker` | 正式作业 / 考试判题和恢复 |
| Kernel | `DAI_WORKER_ROLE=kernel .venv/bin/python -m app.worker.kernel_worker` | Notebook 异步单元执行 |
| Practice | `DAI_WORKER_ROLE=practice .venv/bin/python -m app.worker.practice_worker` | 自主练习独立队列 |
| Environment Builder | `.venv/bin/python -m app.worker.environment_builder_worker` | 环境镜像构建 |
| Account | `.venv/bin/python -m app.worker.account_worker` | 名单和账号后台任务 |
| Lab | `.venv/bin/python -m app.worker.lab_worker` | 启用 `DAI_LAB_ENABLED` 时的训练 / 推理 / 评分 |

AI Worker 仅在已完成相应数据治理审批、配置有效 Key 并显式启用 AI 后启动，角色必须为 `ai`；它不代替 Judge Worker。具体边界见[AI 数据治理](ai-data-governance.md)。

```bash
# backend/；仅在已完成审批并配置 AI 后执行，不属于默认启动步骤
DAI_WORKER_ROLE=ai DAI_AI_ENABLED=true .venv/bin/python -m app.worker.judge_worker
```

前端另开终端，在 `frontend/` 执行 `npm run dev`。手动修改 API 端口时同步代理：

```bash
# frontend/
VITE_API_PROXY_TARGET=http://localhost:8001 npm run dev
```

PowerShell 安装及手动命令示例：

```powershell
# 仓库根目录：尚未安装依赖时执行
py -3.12 -m venv backend/.venv
backend/.venv/Scripts/python.exe -m pip install -r backend/requirements-dev.txt
Copy-Item backend/.env.example backend/.env
# 编辑 backend/.env：关闭 AI，按需开启本地 API 文档
docker compose up -d --wait mysql redis
cd backend
$env:DAI_ENVIRONMENT = 'development'
$env:DAI_MIGRATION_MODE = 'disposable'
.venv/Scripts/python.exe ../scripts/bootstrap_database.py
.venv/Scripts/python.exe -m uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

Worker 用相同的解释器逐个启动；设置角色时用 `$env:DAI_WORKER_ROLE = 'kernel'` 或 `'practice'`。前端在独立终端的 `frontend/` 中执行 `npm ci` 和 `npm run dev`。PowerShell 更改代理用 `$env:VITE_API_PROXY_TARGET = 'http://localhost:8001'`。

### 端口

| 服务 | 本地默认地址 |
| --- | --- |
| Vite | `http://localhost:5173` |
| API | `http://localhost:8000` |
| MySQL | `127.0.0.1:3306` |
| Redis | `127.0.0.1:6379` |
| Legacy Jupyter | `127.0.0.1:8888`，仅 `legacy-jupyter` profile 启动 |

Vite 会代理 `/api`。API 的 live 只检查存活，ready 还检查 MySQL 和 Redis；它们不验证判题镜像或所有 Worker 的可用性。

## Demo 与真实执行环境

```bash
# backend/；先完成 bootstrap
.venv/bin/python -m app.cli seed-demo --force-fixture
```

Fixture 用于跨机器演示业务页面，不调用真实 Docker 判题。`--reset-demo` 只清理登记过的 Demo 数据，但仍会修改数据库；不要对业务库运行。账号、默认密码、参考日期和重置约束见 [Demo 文档](demo-data.md)。

真实执行另需：

1. 当前 Docker daemon 有 Judge / Kernel 镜像；一键脚本只在缺失时构建，不自动重建旧镜像。
2. basic 环境存在真实可解析的 `available` 版本。`seed-environments --enqueue` 只构建 draft / failed，不会替换 disposable bootstrap 已标为 available 的占位 basic；首个真实 basic 使用[隔离构建与导入流程](deployment.md#3-准备首个-basic-环境)，不要手工改写已有绑定版本。
3. Kernel、Judge、Practice、Lab Worker 与当前数据库、Docker daemon、Storage 和工作目录配置一致。

手动构建本地镜像（根目录）：

```bash
docker build -t dai-judge-python:latest backend/docker/judge
docker build -t dai-kernel-python:latest backend/docker/kernel
```

镜像和绑定问题按[环境档位指南](environment-profiles.md)排查，不要把其他机器的 image ID 直接写入本机数据库。

## 测试与质量检查

### 前端

```bash
# frontend/
npm run lint
npm test
npm run build
# 或一次执行以上三项
npm run check
```

Playwright 配置不会自动启动服务，默认 `baseURL` 为 `http://localhost:8080`。首次运行需安装浏览器：

```bash
# frontend/；以下专项使用路由 Fixture，不向业务后端写入
npx playwright install chromium
E2E_BASE_URL=http://localhost:5173 npx playwright test e2e/academic-dialog-ui.spec.js
```

完整 E2E 中存在真实账号、提交、考试和进度写入，**只能运行在专用可丢弃环境**。先准备所需服务、真实执行镜像与 Worker，再使用 `scripts/seed_e2e.py` 播种；宿主机方式在 `backend/` 执行 `.venv/bin/python ../scripts/seed_e2e.py`。脚本的数据库 URL 必须和测试 API 相同。Compose 方式、basic 镜像构建和测试顺序以 [CI 的 E2E job](../.github/workflows/ci.yml)为准。

### 后端

默认 `pytest` 只收集 `tests/automated`。在 `backend/` 使用隔离设置（Unix）：

```bash
env -u DAI_DATABASE_URL -u DAI_REDIS_URL DAI_ENV_FILE= DAI_ENVIRONMENT=development DAI_MIGRATION_MODE=disposable DAI_AI_ENABLED=false .venv/bin/python -m pytest -q
.venv/bin/ruff check app/
```

原生 HTTP 组必须显式运行，先启动专用 Redis；不使用业务 Redis。下方 `6381` 是示例测试端口，须替换成实际专用实例：

```bash
DAI_ENV_FILE= DAI_ENVIRONMENT=development DAI_MIGRATION_MODE=disposable DAI_DATABASE_URL= DAI_REDIS_URL=redis://127.0.0.1:6381/0 DAI_AI_ENABLED=false .venv/bin/python -m pytest -q tests/native_http
```

MySQL 并发测试需各自的专用空库，变量、授权和零跳过检查以 CI 为准。SQLite / fakeredis 的结果不能替代 MySQL 锁、真实 Redis 或 Docker 执行证据。`alembic check` 需要已迁移的专用数据库，不要拿业务库做自动化测试。

安全工具另外执行：

```bash
# 根目录；check_sca.py 需要执行它的 Python 环境已安装 pip-audit
backend/.venv/bin/python scripts/check_secrets.py
backend/.venv/bin/python scripts/check_sca.py
```

## 常见问题

| 现象 | 检查方向 |
| --- | --- |
| `docker info` 无权限 | 修正 Docker 用户组 / socket 配置，不要 `chmod 666` 或开放裸 TCP API |
| API 端口被占用 | `./start.sh status` 检查已有进程；改端口时使用 `DAI_DEV_API_PORT` 并同步代理 |
| `/docs` 返回 404 | 确认 `DAI_API_DOCS_ENABLED=true`，重启 API |
| Notebook / 练习一直排队 | 检查 Kernel / Practice Worker、对应日志、数据库和真实环境镜像 |
| API ready 失败 | 检查本地 MySQL / Redis、连接配置与迁移日志 |
| 登录或刷新返回 503 | 认证依赖 Redis，故障时拒绝放行，不能靠跳过限流解决 |

更多日志位置、关联字段和生产排障见[日志与排障](observability.md)。
