# 人工智能基础实验平台

面向校内人工智能、机器学习与 Python 编程教学的全栈平台，将课程内容、在线实验、作业考试、自动判题与成绩反馈放在同一条教学链路中。

```text
管理员建档与授课安排 → 教师发布课程和任务 → 学生学习、运行与提交
                                              ↓
                       成绩簿与学习反馈 ← 自动评测 / AI 辅助 / 教师复核
```

[快速开始](#快速开始) · [开发与测试](#开发与测试) · [生产部署](#生产部署) · [文档导航](docs/README.md)

> **使用边界**：本地演示、自动化测试与生产验收是不同的事情。真实镜像、数据库迁移与恢复、TLS、宿主机隔离、容量和外部 AI 审批，必须由部署方按[生产证据清单](docs/production-evidence-checklist.md)核验。本文不代表生产已验收。

## 功能概览

登录后按身份进入工作台。使用同名课程或跨学期重修数据时，先核对学期、任课教师与教学班编号。

| 入口 | 先做什么 | 在哪里核对结果 |
| --- | --- | --- |
| 学生 `/student` | 在侧栏选课，或用「全部课程概览」查看本学期任务 | 「学习反馈」看单次提交，「课程成绩」看教师已发布的本人总评 |
| 教师 `/teacher` | 选择学期和教学班，查看待批改与待复核份数 | 分别打开人工评定和 AI 待复核名单，通过「成绩簿」核对当前班 |
| 管理员 `/admin` | 建立专业、行政班、学期与账号，再安排授课 | 「课程资料」管理共享内容，「成绩簿」按所选教学班查看快照 |

第一次使用可按[三端教学流程](docs/teaching-guide.md)操作。准备在线实验时，可下载 [Python 变量与数据类型示例](backend/lesson_content/python-variables.ipynb)导入 Studio，再按[实验教学指南](docs/lab-learning.md)配置与发布。

| 角色 | 主要能力 |
| --- | --- |
| 学生 | 课程与课时学习、课程资料、Notebook 在线实验、作业与考试、自主练习、排行榜、成绩与反馈、个人中心 |
| 教师 | 课程与章节编辑、实验模板 Studio、班级任务、统一提交中心、自动评分与人工复核、课程成绩簿、任课学员与练习统计、学生账号与名单、建号入班、密码重置与凭据发放、行政班建档（专业只读）、本人课程教学班创建 |
| 管理员 | 教师 / 管理员账号与安全策略、全部名单批次与凭据导出、专业 / 行政班 / 学期（含行政班修改归档）、授课安排与教师分配、课程与实验管理、环境档位、练习题库与用量、评分复核、系统日志、旧数据迁移 |

### 教学与权限边界

- **行政班**是学生跨学期的长期归属；**课程教学班（CourseOffering）**有独立课程、学期、教师、编码和名单。
- 学生课程访问以有效授课成员关系为准。按行政班加入课程时固定当次学生集合，后续行政转班不会自动改写课程名单。
- 课程任务、提交和正式成绩按课程教学班隔离；行政班练习榜不授予跨班读取源码或成绩的权限。
- 学期关闭或授课实例归档后，教学数据只读；已有提交和已发布成绩快照保留。
- 教师可在已建档专业下创建行政班，为学生建号（行政班必填，可选同事务加入本人教学班）、批量导入并自动创建缺失行政班，维护本人可写教学班名单、重置密码并发放凭据，还可为本人负责的课程创建教学班。专业创建 / 修改、行政班修改 / 归档、行政成员直连、教师账号与角色、学生身份字段修改、环境档位、题库和旧数据迁移仍仅管理员。生产可在完成一次性初始化后无管理员值守。

操作入口见[教学指南](docs/teaching-guide.md)，规则与迁移依据见[教学身份与权限](docs/架构设计总览.md#教学身份权限与历史数据)和[架构决策](docs/decisions/0001-administrative-class-course-separation.md)、[教师账号委派决策](docs/decisions/0002-teacher-account-delegation.md)、[教师教学与账号管理包决策](docs/decisions/0003-teacher-teaching-admin-delegation.md)。

### 评测与实验

- Python 代码自测、隐藏用例、异步判题、考试自动收卷和受控重评。
- 内置 Notebook Player 与 Studio，支持模板草稿、不可变版本、资源和导入导出。
- 实验训练、推理与评分由独立 Worker 执行；交互单元格和自主练习也有各自的执行队列。
- AI 辅助评分支持 `legacy` / `shadow` / `active` 模式、结构化输出校验与教师终审。
- 环境档位支持草稿、镜像构建、发布与版本绑定；已绑定记录不随新版本发布而改变环境。

## 技术栈与架构

| 层次 | 实现 |
| --- | --- |
| 前端 | Vue 3、Vite 6、Pinia、Vue Router、CodeMirror 6 |
| 后端 | Python 3.12、FastAPI、SQLAlchemy 2、Pydantic Settings |
| 数据与队列 | MySQL、Redis、Alembic；自动化测试使用隔离 SQLite / MySQL |
| 执行与存储 | Docker 沙箱、ipykernel、local / S3-compatible Storage |
| 质量保障 | pytest、Ruff、ESLint、Vitest、Vue Test Utils、Playwright、GitHub Actions |

具体依赖版本以 [Python 依赖文件](backend/requirements.txt)和 [npm 锁文件](frontend/package-lock.json)为准。

前端通过 Google Fonts 加载 IBM Plex Sans 和 JetBrains Mono，两者采用 SIL Open Font License 1.1。[IBM Plex 许可](https://github.com/IBM/plex/blob/master/LICENSE.txt) · [JetBrains Mono 许可](https://github.com/JetBrains/JetBrainsMono/blob/master/OFL.txt)

```text
浏览器 → Vite（开发）/ Nginx（生产）→ FastAPI
                                      ├─ MySQL：业务、任务与结果事实源
                                      ├─ Redis：认证状态、限流与队列唤醒
                                      ├─ Judge / Kernel / Practice / Lab Worker → Docker
                                      ├─ Account Worker → 账号与名单后台任务
                                      ├─ Environment Builder → Docker / Registry
                                      └─ 可选 AI Worker → 外部 AI 服务
```

服务、数据流与兼容路径详见[架构设计总览](docs/架构设计总览.md)。

## 快速开始

以下开发路径需要 Python 3.12、Node.js 20.19+、22.13+ 或 24+、Docker Engine / Desktop 和 Docker Compose v2；当前用户必须能直接执行 `docker info`。

- **原生 Windows（推荐）**：使用根目录 `start.ps1`（或 `start.bat`），不依赖 bash / setsid / /proc。
- **Linux / WSL2**：使用 `start.sh`，另需 `curl`、`setsid`、`ps` 和 Linux `/proc`。

不要将本地开发入口指向生产数据库。

### 1. 获取源码并安装依赖

Linux / WSL2：

```bash
git clone https://github.com/zxkk97984-creator/AI-Experiment-Platform.git
cd AI-Experiment-Platform
python3.12 -m venv backend/.venv
backend/.venv/bin/python -m pip install --upgrade pip
backend/.venv/bin/python -m pip install -r backend/requirements-dev.txt
test -f backend/.env || cp backend/.env.example backend/.env
cd frontend
npm ci
cd ..
```

Windows PowerShell（在仓库根目录）：

```powershell
python -m venv backend\.venv
backend\.venv\Scripts\python.exe -m pip install --upgrade pip
backend\.venv\Scripts\python.exe -m pip install -r backend\requirements-dev.txt
if (-not (Test-Path backend\.env)) { Copy-Item backend\.env.example backend\.env }
cd frontend
npm.cmd ci
cd ..
```

部署或复现指定版本时，使用实际交付的 tag / commit，不依赖临时开发分支。

### 2. 检查开发配置

编辑 `backend/.env`，确认使用本地数据库和 Redis，并设置：

```dotenv
DAI_ENVIRONMENT=development
DAI_DATABASE_URL=mysql+pymysql://dai:dai_password@localhost:3306/dai_platform
DAI_REDIS_URL=redis://localhost:6380/0
DAI_AI_ENABLED=false
DAI_API_DOCS_ENABLED=true
```

开发模板默认关闭 AI。配置有效凭据并设置 `DAI_AI_ENABLED=true` 后，一键脚本才会启动 AI Worker。API 的 `/docs`、`/redoc`、`/openapi.json` 默认关闭，上面的配置仅为本地调试开启它们。生产 AI 启用前必须完成[数据治理审批](docs/ai-data-governance.md)。

密钥、账号凭据加密和更多配置见[本地开发指南](docs/development.md#配置文件与密钥)。不要提交真实 `.env` 或 API Key。

### 3. 启动并准备演示数据

Windows（PowerShell，仓库根目录）：

```powershell
.\start.ps1 --no-browser
cd backend
.venv\Scripts\python.exe -m app.cli seed-demo --force-fixture --reference-date now
cd ..
```

Linux / WSL2：

```bash
./start.sh --no-browser
cd backend
.venv/bin/python -m app.cli seed-demo --force-fixture --reference-date now
cd ..
```

脚本会启动 MySQL / Redis，通过统一入口 `scripts/bootstrap_database.py` 完成数据库引导，再用 `scripts/ensure_dev_environment.py` 构建并绑定真实可运行的 basic 环境镜像，按需构建 Judge / Kernel 镜像并启动 API、各类 Worker 和 Vite。首次运行需要网络和镜像构建时间；Lab、AI Worker 是否启动由配置决定。

`--force-fixture` 只生成确定性的演示结果，**不证明真实 Docker 判题或 Notebook 执行可用**。实际运行还需准备可用的 basic 环境镜像，见[开发指南](docs/development.md#demo-与真实执行环境)。

随堂测验过期后，在已启动的本机开发环境进入 `backend`，执行 `.venv\Scripts\python.exe -m app.seed_demo.refresh`。追加 `--lab` 可通过 Lab Worker 试评并发布两关实验。详见[演示数据说明](docs/demo-data.md#refresh)。

| 入口 | 地址 / 账号 |
| --- | --- |
| 前端 | <http://localhost:5173> |
| API 文档（显式开启后） | <http://localhost:8000/docs> |
| MySQL | `127.0.0.1:3306` |
| Redis（开发专用） | `127.0.0.1:6380` |
| 存活 / 就绪 | `/api/v1/health/live` / `/api/v1/health/ready` |
| 演示管理员 | `demo_admin` |
| 演示教师 | `teacher_zhang` |
| 演示学生 | `demo_student_elite`、`demo_student_average` |

Demo 默认密码为 `Demo1234!`，可用 `DAI_DEMO_PASSWORD` 覆盖；仅供隔离开发环境使用。演示数据包含成绩册两个正式版本、正考/补考合并、未安排学生权重重分配、缺交确认、免修和人工调分；完整账号与重置边界见 [Demo 文档](docs/demo-data.md)。

## 开发与测试

默认后端测试从进程读取数据库变量。运行前清除 `DAI_DATABASE_URL` 和全部 `DAI_TEST_*MYSQL_URL`，避免测试夹具清空已有数据库。使用独立开发环境，关闭外部 AI。Windows CMD 可在新终端从仓库根目录执行以下 SQLite 回归（先确认没有设置 MySQL 专项变量）。

```bat
cd backend
set "DAI_DATABASE_URL="
set "DAI_ENV_FILE= "
set "DAI_ENVIRONMENT=development"
set "DAI_AI_ENABLED=false"
.venv\Scripts\python.exe -m pytest -q
cd ..\frontend
npm.cmd run check
```

默认 pytest 只收集 `tests/automated`。真实 HTTP、MySQL 并发、Docker 和浏览器测试另见[开发指南](docs/development.md#测试与质量检查)。

Playwright 的 `scripts/seed_e2e.py` 会重置专用账号的提交、答卷、进度和实验记录。仅对可丢弃的独立测试库运行。日常教学演示使用上方的 `seed-demo` 命令。

开发栈管理命令在仓库根目录执行：

```bash
./start.sh status
./start.sh logs api
./start.sh logs kernel
./start.sh logs practice
./start.sh stop
```

| 工作目录 | 命令 | 用途 |
| --- | --- | --- |
| `frontend/` | `npm run dev` | Vite 开发服务器 |
| `frontend/` | `npm run check` | ESLint、单元测试和生产构建 |
| `frontend/` | `npm run e2e` | Playwright；默认连接 `http://localhost:8080`，需先准备测试服务和数据 |
| `backend/` | `.venv/bin/python -m pytest -q` | 默认自动化组；只在隔离测试配置中运行 |
| `backend/` | `.venv/bin/python -m pytest -q tests/native_http` | 真实 Uvicorn，默认使用隔离的 TCP fakeredis，可指定专用 Redis |
| `backend/` | `.venv/bin/ruff check app/` | 后端高信号静态检查 |

隔离配置、MySQL / Docker 测试和连接 Vite 的 E2E 命令见[开发与测试指南](docs/development.md#测试与质量检查)。CI 定义见 [`.github/workflows/ci.yml`](.github/workflows/ci.yml)。

## 生产部署

生产与本地开发使用不同的配置和入口：

| 场景 | 配置 / 编排 | 原则 |
| --- | --- | --- |
| 本地开发 | `backend/.env` + `docker-compose.yml` | MySQL / Redis 在 Docker，API / Worker / Vite 在宿主机 |
| 生产 | 根目录 `.env` + `docker-compose.prod.yml` | 只运行已发布、已验证的 digest 应用镜像 |
| CI / 隔离源码验收 | 生产编排 + `docker-compose.build.yml` | 允许从源码构建，不等于生产验收 |

完整步骤见[生产部署指南](docs/deployment.md)，包括 Judge / Kernel 镜像、首个 basic 环境、统一 bootstrap、可信代理、健康检查和升级顺序。

发布前必须确认：

- MySQL / Redis 密码、生产密钥、CORS、可信代理 CIDR 与真实拓扑一致。
- 应用、Judge / Kernel 与环境镜像的 digest 已实际验证；不使用示例或占位值。
- 数据库、Storage、Redis 与必要密钥完成备份恢复演练。
- Docker 执行主机专用、Socket 权限受控，不开放未经保护的 Docker API。
- AI 审批未完成时保持关闭；未完成的外部门禁仍按 NO-GO 处理。

Git 不携带业务数据库、上传文件、镜像、生产密钥或 Registry 凭据；迁移机器不能只复制仓库或重新播种 Demo。

## 仓库结构

```text
backend/       FastAPI、模型、服务、Worker、Alembic、Python 测试与运行镜像
frontend/      Vue 页面、组件、API 客户端、单元测试和 Playwright E2E
scripts/       开发启动、数据库 bootstrap、播种、回填和发布检查
docs/          架构、教学操作、设计规范、安全与运维文档
deploy/        不含真实凭据的部署示例
docker/        legacy Jupyter 兼容配置
.github/       CI、镜像发布等自动化工作流
start.sh       Linux / WSL2 开发栈统一入口
start.ps1      原生 Windows 开发栈统一入口
start.bat      Windows 入口薄包装（转发到 start.ps1）
```

业务数据目录、Docker 数据卷和 `judge-work/` 不是缓存，不要用递归删除或全局 prune 清理它们。

## 文档与维护

- [完整文档导航](docs/README.md)
- [本地开发与测试](docs/development.md) · [生产部署](docs/deployment.md) · [日志与排障](docs/deployment.md#日志与排障)
- [架构](docs/架构设计总览.md) · [设计系统](docs/dai-design-system-v2.md) · [生产证据](docs/production-evidence-checklist.md)

修改时保持当前角色权限和数据归属边界，先运行受影响的检查，再按需要运行完整门禁。新增或修改配置、Worker、迁移及界面约定时，同步专题文档；不要用历史测试数量或本地 Fixture 结果代替本次验证。

## Copyright & Usage

Copyright © 2026 [Copyright Holder]. All Rights Reserved.

This repository is publicly available for viewing and evaluation on GitHub.

Except as permitted by applicable law and GitHub's Terms of Service, no license or other permission is granted to use, reproduce, modify, distribute, sublicense, or commercially exploit any part of this repository without prior written permission from the copyright holder.

For commercial licensing or other permissions, please contact the copyright holder.

Third-party components remain subject to their respective licenses.

## 版权与使用声明

Copyright © 2026 [版权持有人]. 保留所有权利。

本仓库公开用于项目展示、技术交流和学习参考。

除适用法律及 GitHub 平台条款允许的范围外，未经版权持有人事先书面许可，任何个人或组织均不得擅自复制、修改、分发、再许可或将本项目代码及相关原创内容用于商业用途。

如需商业授权或其他使用许可，请事先联系版权持有人。

本项目中涉及的第三方组件、依赖和素材，仍遵循其各自适用的许可证及授权协议。
