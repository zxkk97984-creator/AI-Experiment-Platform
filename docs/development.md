# 本地开发与测试

本指南用于隔离开发库。首次安装与 Linux / WSL2 一键启动见[项目 README](../README.md#快速开始)；生产部署使用[独立指南](deployment.md)，不要运行开发 bootstrap 或 Demo seed 操作真实业务库。

## 环境与约定

- Python 3.12、Node.js 20、Docker Engine / Desktop、Docker Compose v2。
- 原生 Windows 使用根目录 `start.ps1` / `start.bat`；Linux / WSL2 一键脚本还需要 `curl`、`setsid`、`ps` 和 `/proc`。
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

开发模板默认关闭 AI，API Key 留空。需要运行 AI Worker 时，先配置有效凭据，再显式开启 AI。`DAI_API_DOCS_ENABLED` 默认为 `false`，开启后可访问 `/docs`、`/redoc` 和 `/openapi.json`。

JWT 密钥应替换为自己的随机值。账号批次、密码策略和凭据交付另需独立 Fernet 密钥，不能复用 JWT 密钥：

```bash
# 在 backend/ 执行；输出放入本机秘密配置，不要提交
.venv/bin/python -c 'import secrets; print(secrets.token_hex(32))'
.venv/bin/python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
```

两条输出分别用于 `DAI_SECRET_KEY` 和 `DAI_ACCOUNT_SECURITY_KEYS`；密钥轮换与备份见[账号管理](account-management.md)。

## 一键启动与停止

Windows（PowerShell，仓库根目录）：

```powershell
.\start.ps1 --no-browser
.\start.ps1 status
.\start.ps1 logs api
.\start.ps1 restart
.\start.ps1 stop
```

Linux / WSL2：

```bash
./start.sh --no-browser
./start.sh status
./start.sh logs api
./start.sh logs kernel
./start.sh logs practice
./start.sh restart
./start.sh stop
```

不带参数启动会尝试打开浏览器。支持的日志名为 `api`、`frontend`、`judge`、`envbuilder`、`accounts`、`kernel`、`practice`、`lab`、`ai`。Windows 的 `start.bat` 只是 `start.ps1` 的薄包装。

启动入口的实际顺序：

1. 检查依赖和 Docker 权限，启动并等待 MySQL / Redis 健康。
2. 固定 `DAI_ENVIRONMENT=development`、`DAI_MIGRATION_MODE=disposable`，执行统一 bootstrap。
3. 运行 `scripts/ensure_dev_environment.py`：检测 basic 环境版本；若只有 disposable 占位 digest 或镜像已丢失，则真实构建镜像并回写 digest；已可用时跳过。
4. 缺少本地 Judge / Kernel 镜像时构建它们。
5. 启动 API、Judge、Environment Builder、Account、Kernel、Practice Worker；按配置启动 Lab / AI Worker。
6. 启动 Vite，检查进程存活、API ready 和前端 HTTP。

固定 disposable 模式不代表可以连接生产库：数据库 URL 仍必须是隔离开发库。启动脚本不会自动播种 Demo 数据；使用 `seed-demo` 显式执行。停止入口保留 MySQL / Redis 数据卷。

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

全新库必须经过 `base → b4c5d6e7f890 → basic seed → head`，不要跳过中间种子直接 `alembic upgrade head`。basic 的 disposable 记录本身只是迁移占位；紧接着运行 `scripts/ensure_dev_environment.py` 构建并回写真实本地镜像，或使用一键启动入口自动完成。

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
python -m venv backend/.venv
backend/.venv/Scripts/python.exe -m pip install -r backend/requirements-dev.txt
Copy-Item backend/.env.example backend/.env
# 编辑 backend/.env：关闭 AI，按需开启本地 API 文档
docker compose up -d --wait mysql redis
cd backend
$env:DAI_ENVIRONMENT = 'development'
$env:DAI_MIGRATION_MODE = 'disposable'
.venv/Scripts/python.exe ../scripts/bootstrap_database.py
.venv/Scripts/python.exe ../scripts/ensure_dev_environment.py
.venv/Scripts/python.exe -m uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

Worker 用相同的解释器逐个启动；设置角色时用 `$env:DAI_WORKER_ROLE = 'kernel'` 或 `'practice'`。前端在独立终端的 `frontend/` 中执行 `npm ci` 和 `npm run dev`。PowerShell 更改代理用 `$env:VITE_API_PROXY_TARGET = 'http://localhost:8001'`。

### 端口

| 服务 | 本地默认地址 |
| --- | --- |
| Vite | `http://localhost:5173` |
| API | `http://localhost:8000` |
| MySQL | `127.0.0.1:3306` |
| Redis（开发专用） | `127.0.0.1:6380` |
| Legacy Jupyter | `127.0.0.1:8888`，仅 `legacy-jupyter` profile 启动 |

Vite 会代理 `/api`。API 的 live 只检查存活，ready 还检查 MySQL 和 Redis；它们不验证判题镜像或所有 Worker 的可用性。

## Demo 与真实执行环境

```bash
# backend/；先完成 bootstrap
.venv/bin/python -m app.cli seed-demo --force-fixture --reference-date now
```

`--force-fixture` 让种子历史提交使用明确标记的 Fixture；Demo 同时保留一个已启用可信评分版本的拓展题，新的真实提交会走绑定版本的自动判题。`--reset-demo` 只清理登记过的 Demo 数据，但仍会修改数据库；不要对业务库运行。账号、默认密码、参考日期和重置约束见 [Demo 文档](demo-data.md)。

真实执行另需：

1. 当前 Docker daemon 有 Judge / Kernel 镜像；一键脚本只在缺失时构建，不自动重建旧镜像。
2. `scripts/ensure_dev_environment.py` 已把 basic 迁移占位记录替换为真实可解析的本地镜像 digest。生产仍须使用[隔离构建与导入流程](deployment.md#3-准备首个-basic-环境)，不要手工改写已有绑定版本。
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
npm test -- --maxWorkers=2 --testTimeout=15000
npm run build
# 或一次执行以上三项（高并发机器建议给 npm test 同样加 --maxWorkers=2）
npm run check
```

CodeMirror 和页面测试在高并发下容易超时。遇到此类问题时可用上面的并发与超时参数复测，并核对具体失败用例。

Playwright 配置不会自动启动服务，默认 `baseURL` 为 `http://localhost:8080`。首次运行需安装浏览器：

```bash
# frontend/；以下专项使用路由 Fixture，不向业务后端写入
npx playwright install chromium
E2E_BASE_URL=http://localhost:5173 npx playwright test e2e/academic-dialog-ui.spec.js
```

完整 E2E 会写入答卷、作业、课时进度与实验记录。**只使用专用的可丢弃测试环境**。分别为浏览器测试和 pytest 准备数据库，避免 pytest 的清表夹具影响正在运行的 API。

1. 准备临时 MySQL、独立 Redis、测试存储和本地执行镜像。检查 Docker 上的 `dai-kernel-rec-*` 容器和记录 ID，避免与同一 daemon 上的其他环境冲突。按 [CI 的 E2E job](../.github/workflows/ci.yml)完成 bootstrap 和 basic 环境绑定，启动 API、Judge、Kernel 及所需 Worker。
2. 显式设置进程变量 `DAI_ENVIRONMENT=development`、`DAI_MIGRATION_MODE=disposable`、`DAI_DATABASE_URL`。最后一项指向测试 API 的专用库，不允许使用日常开发库。缺少上述设置时播种脚本会拒绝执行。进入 `backend/` 运行 `.venv/bin/python ../scripts/seed_e2e.py`，Windows CMD 下使用 `.venv\Scripts\python.exe ..\scripts\seed_e2e.py`。
3. 播种会重置测试学生的历史提交、考试、进度和实验记录，另建仅教师可见的实验草稿来验证翻页。运行 `npm run e2e` 前确认 `E2E_BASE_URL` 指向测试前端。共享账号的用例串行执行，重跑整套用例前重新播种。
4. 若需第二个前端，复用 `vite.config.js` 和环境变量。以下命令在 `frontend/` 的两个独立 CMD 窗口中执行，假设测试后端监听 8010，且已把前端来源加入测试环境 CORS。

```bat
set "VITE_API_PROXY_TARGET=http://127.0.0.1:8010"
npm.cmd run dev -- --host 127.0.0.1 --port 5174 --strictPort
```

```bat
set "E2E_BASE_URL=http://127.0.0.1:5174"
npm.cmd run e2e
```

部分界面测试用 Playwright 拦截 API 来构造错误、长文本与迟到响应。验证真实执行链时，另核对 `assignment-flow.spec.js`、`exam-flow.spec.js`、`experiment-flow.spec.js` 的最终状态和 Worker 日志。

### 后端

默认 `pytest` 只收集 `tests/automated`。在 `backend/` 使用隔离设置（Unix）：

```bash
env -u DAI_DATABASE_URL -u DAI_REDIS_URL DAI_ENV_FILE= DAI_ENVIRONMENT=development DAI_MIGRATION_MODE=disposable DAI_AI_ENABLED=false .venv/bin/python -m pytest -q
.venv/bin/ruff check app/
```

Windows CMD 中 `set "DAI_ENV_FILE="` 会移除变量，从而恢复默认读取 .env。README 中等号后的空格会被 Settings 去除，达到禁用自动读取的效果。

原生 HTTP 组显式启动独立 Uvicorn 和临时 SQLite。默认使用 TCP fakeredis。要接入真实 Redis，先启动独立测试实例，再用下方命令指定实际地址。

```bash
DAI_ENV_FILE= DAI_ENVIRONMENT=development DAI_MIGRATION_MODE=disposable DAI_DATABASE_URL= DAI_NATIVE_HTTP_REDIS_URL=redis://127.0.0.1:6381/0 DAI_AI_ENABLED=false .venv/bin/python -m pytest -q tests/native_http
```

自动化组的共享夹具会清表并在退出时删除测试表。仅对可丢弃的外部测试库同时设置 `DAI_ENVIRONMENT=development`、`DAI_MIGRATION_MODE=disposable`、`DAI_ALLOW_TEST_DB_RESET=1` 和 `DAI_DATABASE_URL`。不要在通用终端配置或开发 .env 中长期启用重置授权。

混合判题容量测试 `test_practice_social_capacity_mysql.py` 还需要独立的真实 Redis。将 `DAI_CAPACITY_REDIS_URL` 指向本机一次性实例中的非零空库，例如 `redis://127.0.0.1:6379/14`。测试写入正式与练习队列，结束后随测试容器回收数据。重复运行时使用新的空库。

CI 按测试文件并行运行 SQLite 和 MySQL，各组使用独立的运行器和结果文件。MySQL 关键并发用例单独执行一次并检查零跳过。排查单个分组时，可按对应 CI 步骤设置 `DAI_PYTEST_SHARD=1/4` 并沿用该步骤的 pytest 参数。本地全量测试保持该变量未设置。

独立的 MySQL 并发测试使用各自的 `DAI_TEST_*MYSQL_URL`，不受共享夹具的重置开关保护。每项需独立空库，变量、授权和零跳过检查以 CI 为准。SQLite / fakeredis 的结果不能替代 MySQL 锁、真实 Redis 或 Docker 执行证据。`alembic check` 需要已迁移的专用数据库，不要拿业务库做自动化测试。

安全工具另外执行：

```bash
# 根目录；check_sca.py 需要执行它的 Python 环境已安装 pip-audit
backend/.venv/bin/python scripts/check_secrets.py
backend/.venv/bin/python scripts/check_sca.py
```

## 三端界面规范

先按路由和当前身份定位组件。以下路径相对于 `frontend/src/`。

| 范围 | 入口 | 核对重点 |
| --- | --- | --- |
| 布局与图标 | `components/layout/AppLayout.vue`、`components/ui/AppIcon.vue`、`components/ui/icon-map.js` | 内容宽度、侧栏、移动端标题和语义图标 |
| 学生 | `components/student/layout/`、`stores/studentContext.js` | 学期、课程、教学班、最近学习和公告 |
| 教师 | `components/teacher/layout/`、`stores/teacherContext.js`、`styles/teacher-a01.css` | 选班、待办、批改、成绩簿和未保存变更 |
| 管理员 | `components/admin/layout/`、`stores/adminContext.js` | 教务、课程、评分、题库和系统管理 |
| 学生与管理员共享 | `components/workspace/`、`styles/workspace-shell.css` | 菜单、选择框、弹窗、抽屉、分页和焦点恢复 |
| 全局与兼容样式 | `style.css`、`styles/dai-ds-v2.css`、`styles/teacher-management.css`、`styles/account-management.css` | 登录页、欢迎页、通用控件和图标留白 |

教师页用 `--ta-*`，学生和管理员用 `--ws-*`。主色 `#136548`，正文 `#222a29`，侧栏 `#f7f7f3`。标题用衬线字体，表单和表格用无衬线字体，代码与对齐的数值用等宽字体。

| 区域 | 桌面基准 | 窄屏行为 |
| --- | --- | --- |
| 导航 | 顶栏 70 px、侧栏 275 px | ≤ 1120 px 时侧栏转为抽屉并阻止背景交互。教师最大 300 px，学生和管理员最大 304 px，均不超过视口宽度的 86% |
| 内容 | 常规最大宽度 1680 px，宽屏横向内边距 52 px，编辑、实验及评阅可全宽 | 宽表在自身容器内横向滚动或转为带列名的堆叠行。操作按钮在单元格内另设布局容器 |
| 控件 | 正文 14 px，输入框最小高度 40 px，按钮基准 37 px | ≤ 720 px 时主要触控区优先使用 44 px，核对安全区和软键盘遮挡 |
| 学生与管理员弹窗 | 确认、表单、宽版分别以 520、620、820 px 为基准 | ≤ 720 px 时共享弹窗全屏，标题与操作区保留，正文独立滚动 |

### 交互与浏览器回归

在[前端测试环境](#前端)按下表选择 `frontend/e2e/` 中的用例。桌面与窄屏均检查空状态、失败重试和异步响应顺序。

| 场景 | 用例 | 核对结果 |
| --- | --- | --- |
| 切学期、选课、切班 | `student-task-scope.spec.js`、`teacher-navigation.spec.js` | 同名课程按教学班编号区分。地址、侧栏与工作台同步，切班前的慢请求不会写回旧状态 |
| 搜索与选择 | `management-searchbox.spec.js`、`layout-regression.spec.js` | 图标与正文不重叠，组词期间不发半句查询。只保留一个清空入口，清空后刷新结果和页码。选择框具备名称，支持方向键、Home、End、Enter 和 Escape |
| 弹窗、抽屉、保存 | `academic-dialog-ui.spec.js`、`profile-save-before-leave.spec.js` | 320–1440 px 下操作区可达。打开后移入焦点，关闭后焦点归还。保存中防重复，失败时保留输入，动画遵循减少动态效果设置 |
| 成绩、复核、导出 | `gradebook-response-isolation.spec.js`、`teacher-zip-regressions.spec.js` | 人工评定和 AI 复核入口分开，返回保留页码和焦点。切班后丢弃旧表格与导出响应，未公开、待评分、系统异常和零分各有文字标识 |

实验与作业编辑页切换视图时保留输入，离开前处理未保存内容。手机端分别核对「实验内容」和「运行记录」。自主练习榜与课程总评分开，历史 AI 建议不能覆盖教师最终分。

## 常见问题

| 现象 | 检查方向 |
| --- | --- |
| `docker info` 无权限 | 修正 Docker 用户组 / socket 配置，不要 `chmod 666` 或开放裸 TCP API |
| API 端口被占用 | `./start.sh status` 检查已有进程；改端口时使用 `DAI_DEV_API_PORT` 并同步代理 |
| `/docs` 返回 404 | 确认 `DAI_API_DOCS_ENABLED=true`，重启 API |
| Notebook / 练习一直排队 | 检查 Kernel / Practice Worker、对应日志、数据库和真实环境镜像 |
| API ready 失败 | 检查本地 MySQL / Redis、连接配置与迁移日志 |
| 登录或刷新返回 503 | 认证依赖 Redis，故障时拒绝放行，不能靠跳过限流解决 |

更多日志位置、关联字段和生产排障见[部署指南的日志与排障](deployment.md#日志与排障)。

## 人工验收与评分样例

本节承接手动测试指南中的必要流程与样例。仅使用专用测试课程、教学班、账号与记录；人工操作会写入任务、答案和成绩。普通演示账号、Fixture 与重置边界见[Demo](demo-data.md)，完整教学流程见[教学指南](teaching-guide.md)。不要在真实课堂数据上重复录入这些样例。

### 确定性路径

1. 管理员建立测试课程教学班并预览、确认学生名单；仅发布课程或设置 `all_enrolled` 不会自动授予学生访问。
2. 教师创建章节和 Markdown 课时，再创建测试作业。选择实际可执行环境，先使用 `legacy` 评分，不启用外部 AI。
3. 新代码题即使是 legacy，也须把测试草稿转换为可信数据版本，核对所有断言、入口函数、比较方式、独立用例语义并**确认、启用**；仅填 hidden_tests 不足以发布。不可转换的表达式先改写，不忽略转换失败。
4. 发布前核对授课范围、环境与当前版本；`GRADING_VERSION_REQUIRED` 应补版本，不绕过检查。已开始考试和历史提交不随新标准自动换版。
5. 学生运行公开自测、提交正确 / 错误代码并查看原提交结果；教师核对成绩与来源。公开样例不是隐藏评分用例的替代物。

可用“统计元音字母”作为最小例子。参考解法：

```python
def count_vowels(text):
    return sum(1 for ch in text.lower() if ch in "aeiou")
```

教师测试草稿示例（不是由学生进程自报分数的执行协议）：

```python
import user_code

def test_lowercase():
    assert user_code.count_vowels("hello") == 2

def test_uppercase():
    assert user_code.count_vowels("PYTHON IS FUN") == 3

def test_empty():
    assert user_code.count_vowels("") == 0
```

删除解法中的 `.lower()` 可产生可解释的错误对照。legacy 按该版本的全通过口径计分；测试通过数以转换后的数据用例为准，不直接把 pytest 函数数目当作全部用例数。

### AI 评分对照

仅在[数据治理审批](ai-data-governance.md)完成、AI 状态就绪且独立 AI Worker 已启动的隔离环境进行。`/health/ready` 不证明 AI Key、供应商或消费者可用。生产还须显式开启 `ai` profile；修改配置后协调所有实际使用 AI 的进程。

可使用 `two_sum(nums, target)`：返回和为目标的两个原数组下标、升序排列，无解返回 `[]`。若要验证算法约束，应在题干和标准中明确“必须使用哈希表 O(n)”，不能把偏好或参考答案风格当硬性要求。

```python
def two_sum(nums, target):
    seen = {}
    for index, value in enumerate(nums):
        if target - value in seen:
            return [seen[target - value], index]
        seen[value] = index
    return []
```

数据用例至少覆盖 `[2,7,11,15],9 → [0,1]`、`[3,3],6 → [0,1]`、负数、空列表与无解。F 组总分 60、R 组总分 10；使用字面量调用和明确期望值，检查转换报告，避免动态表达式或跨调用共享状态。

操作顺序：保存题目与参考解法 → 生成 / 编辑 Rubric 和 F/R 草稿 → 核对逐项分值、入口与完整性 → 用参考及错误解法试判 → 教师显式“保存并启用” → 发布。生成成功不等于启用，改草稿后旧修订启用请求不能继续使用。

- `shadow`：正式分保持 legacy 口径，AI 只作对比；仍需完整标准和可信版本。
- `active`：正式分为 F60 + A20 + R10 + Q10，考试再按该题冻结满分折算。
- 对照暴力循环、遗漏边界和正确解法，分别验证算法证据、确定性扣分与合分；不保证 AI 为某份解法固定给 100 分。
- 合法 AI 终态可自动汇总；无效证据、故障或待复核走人工补救，不把未完成或系统错误当学生零分。

### 跨角色验收清单

| 范围 | 必查行为 |
| --- | --- |
| 课程与学习 | 发布后仅授权学生可访问；课时进度正确；超过一页的章节仍可达 |
| 作业 | 可信版本发布、正确 / 错误解法、自测与隐藏评分、提交记录及幂等回执 |
| 考试 | 单选、多选、填空、代码题；合法时间与冻结分值；保存、交卷、终态和可见性 |
| 实验 | 发布到本班，真实 Kernel 单元可执行；评分实验另验参考试评、训练 / 推理 / 复核 |
| 名单与榜单 | 行政转班不改课程成绩；课程转班保留本人历史；教师整班榜不泄露源码 |
| 多班与历史 | URL 刷新 / 前进后退、重修和快速切换不混用班级；旧请求不覆盖新选择 |
| 人工补救 | 模拟 AI / Worker 故障、待评分与重评，确认人工最终分不被晚到任务覆盖 |

考试测试可包含单选 10 + 单选 10 + 多选 15 + 填空 15 + 代码 50，共 100 分；代码题同样先启用可信版本。填空题 `____` 数量和 blank ID 必须与配置匹配。先使用当前可入场的时间窗口，再单独验证未开始 / 已结束拒绝，而不是把所有考试时间改为过去绕过检查。

### 教学规则回归

在隔离环境运行 `python -m pytest -q tests/automated/test_business_logic_audit_fixes.py`。该组检查考试成绩隐藏和延迟公开后的申诉期限、在考保护、分页外课时、学生在籍保护、开班模板、跨学期重修、模块待办和截止后的同键回执。

- 通知与教师队列另跑 `test_student_notifications.py`、`test_exam_integrity.py`。总分公开后还要验证逐题讲评开关、隐藏后再次读取和旁路通知。
- 在 `frontend` 运行 `npm test -- CourseDetailView ChapterManageView experiment.spec`，检查翻页、切换教学班、考试开始时间和重复提交。浏览器验收需另外核对数据库中的提交行、扣次和任务数。
- 在 `backend` 运行 `python -m pytest -q tests/automated/test_lab_migration.py tests/automated/test_teaching_migration.py tests/automated/test_assignment_schedule_migration.py`，检查历史数据升级、外键和发布时刻。旧版本的降级仅在隔离副本的对应历史节点验证。
