# 环境档位与镜像运维

本文维护当前环境编辑器 V2、Legacy basic 兼容和不可变镜像的运行约束。首次启动按[部署指南](deployment.md)执行，资源规模按[容量验证](school-capacity.md)实测；不再保留未实施的 300 / 500 人硬件规划、Redis 压力调度或三节点集群方案。

## 1. 档位、草稿与版本

管理员编辑 Profile 下的 Draft，构建产生不可变 Version，发布更新 `current_version_id`。新建草稿默认为 Python 3.12、256 MB；平台运行器、ipykernel 与 pytest 不由管理员任意删除。

| 状态 | 操作与可见性 |
| --- | --- |
| editing | 编辑草稿，教师不可选 |
| building | 编辑锁定，等待构建 |
| failed | 根据 capability 修改或重试，保留日志 |
| ready / available 候选 | 构建成功不等于发布，须管理员确认 |
| 当前已发布版本 | 教师新选择仅显示本 Profile 当前版本 |
| 历史已发布版本 | 已绑定记录继续使用；满足条件时可回滚 |

发布、回滚、归档 Profile 不批量改写已有任务、提交和实验的环境版本。回滚只更新 current pointer 和审计，目标须是同 Profile 的历史发布版本且镜像可用；有草稿时先处理草稿。

开启 `DAI_ENVIRONMENT_EDITOR_V2_ENABLED=true` 前先完成迁移、API 与 Builder 准备；默认关闭。关闭后恢复旧控制面读写；开启后旧包目录和版本创建写入口返回 `LEGACY_ENVIRONMENT_API_DISABLED`，历史读取保留。不能通过删除旧表、绑定或镜像“完成切换”。

## 2. digest 与首次 basic

| 用途 | 保存 / 使用形式 |
| --- | --- |
| Legacy basic seed | `DAI_BASIC_ENVIRONMENT_IMAGE_DIGEST` 为目标 daemon 可解析的裸 image ID：`sha256:…` |
| V2 环境版本 | 完整 Registry 引用：`repository@sha256:…` |
| 生产 Judge / Kernel | 完整 Registry digest 引用，不是裸本机 ID 或可变 tag |

不能把 Registry manifest digest 与本机 image ID 混用。Legacy 记录迁到另一 daemon 时，要导入对应产物并重新核对；V2 则在运行节点按完整引用回拉。数据库中的字符串不是镜像备份。

全新库统一调用 `scripts/bootstrap_database.py` 或生产 `migrate`，完成 `base → b4c5d6e7f890 → basic seed → head`。`c5d6e7f8a901` 的旧业务绑定迁移要求 basic 前置；V2 历史迁移 `20260820_0001`—`20260820_0003` 不是当前仓库终点。不得跳过 seed 直接 upgrade head。

首次真实 basic 的隔离构建、smoke、导出 / 导入见[部署指南](deployment.md#3-准备首个-basic-环境)。开发启动脚本在 bootstrap 后运行 `scripts/ensure_dev_environment.py`，把 disposable 占位 basic 替换为真实本地镜像；生产仍须使用已验证 digest。`seed-environments --enqueue` 仅处理 draft / failed 且无活动任务的版本，不修复 disposable bootstrap 已标为 available 的占位 basic。已有绑定版本禁止手工覆盖 digest。

## 3. 配置与 Registry

配置名与范围以 `backend/app/config.py`、根 `.env.example` 和生产 Compose 为准。生产 V2 必须同时提供三个受支持 Python 的固定基础镜像：

```dotenv
DAI_ENVIRONMENT_EDITOR_V2_ENABLED=true
DAI_ENV_PYTHON_BASE_IMAGES={"3.10":"python:3.10-slim-bookworm@sha256:<真实64位hex>","3.11":"python:3.11-slim-bookworm@sha256:<真实64位hex>","3.12":"python:3.12-slim-bookworm@sha256:<真实64位hex>"}
DAI_ENV_REGISTRY_REPOSITORY=registry.school.example/dai-env
DAI_ENV_REGISTRY_DOCKER_CONFIG=/run/secrets/config.json
DAI_ENV_REGISTRY_ALLOW_ANONYMOUS=false
```

这些是配置形态示例，不可把占位 digest 直接发布。V2 关闭时生产校验改用 `DAI_ENV_BASE_IMAGE` 的固定 digest；不是省略全部基础镜像配置。

Compose 的 `DAI_ENV_REGISTRY_DOCKER_CONFIG_FILE` 指向真实宿主秘密文件，挂载到容器内 `DAI_ENV_REGISTRY_DOCKER_CONFIG`。仅允许标准 `auths` 及其 `auth` / `identitytoken`，拒绝 credsStore、credHelpers 和 proxies，不能携带宿主全部 Docker 配置。匿名 Registry 须明确批准并设置 allow-anonymous，不隐式放行。

| 配置 | 默认 / 作用 |
| --- | --- |
| `DAI_ENV_BUILD_QUEUE_NAME` | `environment:build:queue`，仅用于唤醒 |
| `DAI_ENV_BUILD_TIMEOUT_SECONDS` | 3600 秒，可配置 60–86400 |
| `DAI_ENV_BUILD_LOG_MAX_BYTES` | 61440 字节，尾部脱敏日志 |
| `DAI_ENV_BUILD_CPU_LIMIT` / `DAI_ENV_BUILD_MEMORY_MB` | 2 CPU / 4096 MB |
| `DAI_ENV_BUILD_PIDS_LIMIT` / `DAI_ENV_BUILD_MAX_IMAGE_BYTES` | 512 / 20 GiB |
| `DAI_ENV_BUILDER_HEARTBEAT_TTL_SECONDS` / `DAI_ENV_BUILDER_HEARTBEAT_INTERVAL_SECONDS` | 30 / 10 秒 |
| `DAI_ENV_BUILD_NETWORK_MODE` | default；host 只可经批准用于构建安装阶段 |
| `DAI_ENV_BUILD_HTTP_PROXY` | 显式构建代理，不隐式继承宿主环境 |
| `DAI_ENV_PIP_INDEX_URL` / `DAI_ENV_APT_SNAPSHOT_SOURCES` | 平台包源和 Debian 快照，由运维维护 |

管理员不能上传 Dockerfile、shell、任意包源、URL / VCS 依赖或替换平台运行器。空包版本表示构建时解析兼容稳定版本；从已解析版本克隆时固定直接依赖版本。解析、锁定、smoke 和最终镜像审计都需要实际证据。

## 4. 构建与发布验收

```text
管理员保存草稿 → 数据库 build job queued → Redis 唤醒
→ Builder 认领与续租 → 解析依赖 / Docker 构建
→ 离线 import、pip check、runner smoke 与锁定结果
→ V2 Registry push / 按 digest pull-back → 候选 available
→ 管理员单独发布 → 教师可选当前版本
```

Builder 是可信调度服务，持有 Docker Socket 与 Registry Secret，不挂学生工作目录；完整权限见[隔离说明](security/docker-socket-isolation.md)。DB 是任务事实源，Redis 丢消息不等于删除任务。失败 / 超时只影响当前候选；恢复按租约与任务状态处理，不把未知执行结果写成成功。

V2 的 `GET /api/v1/environments/build-readiness` 检查配置、Registry 凭据配置和 Builder 的 Redis heartbeat；它不是 `/health/ready`，也不证明真实构建或 Registry 推送 / 回拉已成功。运行着一个容器不等于 Worker 有消费能力。构建网络连接不到 `localhost` 代理时，应配置可达的显式代理，不开放学生运行网络。

现场至少记录：

1. Docker daemon 和受控 Socket 可用；实际 Registry Secret 可读且未泄露。
2. Builder heartbeat 正常，job 从 queued 到 running，再到成功或明确失败。
3. Python / 系统依赖解析、离线 smoke、pip check 及锁定报告。
4. V2 推送并按完整远端 digest 回拉，数据库引用与实际镜像一致。
5. 构建后必须发布；新任务选当前版本、旧任务仍运行原版本。
6. 发布 / 回滚并发保护、历史版本和三种受支持 Python 真实构建，按学校需求验证浏览器全链路。

受限开发环境的 Socket permission denied、占位 Registry、模拟成功或 Fixture 不证明上述任一真实运行结果。

## 5. API 与排障

路由前缀 `/api/v1/environments`：

| 接口 | 用途 |
| --- | --- |
| `GET /editor-options`、`GET /build-readiness` | 编辑候选和构建准备情况 |
| `GET/POST /profiles`、`GET/PATCH /profiles/{id}` | 档位列表、创建和单档位管理 |
| `POST/GET/PUT/DELETE /profiles/{id}/draft` | 从版本创建草稿、读取、保存和放弃 |
| `POST /profiles/{id}/draft/builds` | 创建构建候选 |
| `GET /profiles/{id}/versions`、`POST /profiles/{id}/publications` | 历史、发布和回滚 |
| `GET /builds/{id}`、`GET /builds/{id}/log`、`POST /builds/{id}/retry` | 状态、脱敏日志、合法重试 |
| `GET /available`、`GET /versions/{id}/summary` | 当前可选与已有绑定摘要，不向学生暴露 digest / 源地址 |

| 错误 / 现象 | 处理 |
| --- | --- |
| `DRAFT_REVISION_CONFLICT` | 刷新修订，再应用修改 |
| `DRAFT_BUILD_ACTIVE` / `NO_ENVIRONMENT_CHANGES` | 等待当前构建，或保存实际变化 |
| `PIP_PACKAGE_NOT_FOUND` / `PIP_RESOLUTION_FAILED` / `DEPENDENCY_CONFLICT` | 核对名称、版本与目标基础镜像中的解析结果 |
| `APT_PACKAGE_DENIED` / `APT_PACKAGE_NOT_FOUND` | 检查平台限制和快照，不绕过 denylist |
| `BUILD_PROXY_UNREACHABLE` | 配置容器网络可达代理；host 模式仅限批准的构建阶段 |
| `VERSION_NOT_PUBLISHABLE` / `CURRENT_VERSION_CONFLICT` | 核对 ready 候选或合法历史版本及最新 current pointer |
| seed 后一直 draft | 核对 Builder、唤醒队列、数据库状态和 Docker |
| smoke 缺模块 | 修改 V2 草稿并建新版本；不把旧包目录维护当 V2 修复入口 |
| system_error / 镜像丢失 | 按绑定引用 inspect，恢复对应 image ID 或 Registry 产物，不换成最新版本 |

重试按钮由 capability 决定，只能重试仍属于当前草稿、最新 attempt、未成功且未被修改的候选；旧失败日志和版本保留。草稿变更后应产生新版本，而非覆盖旧结果。

## 6. 运行、恢复与容量

课前在实际运行节点准备已绑定镜像并做离线 import smoke；不要依赖学生请求在线拉取缺失镜像。不同 digest 独立验证，软件环境版本不等于主机资源预算。

- 当前准入由 `lab_resources.py` 的数据库事务与资源租约管理，约束 Kernel 数量、CPU / 内存、交互保留和训练并发。过期租约不等于旧容器已停止。
- 200 人在线不等于 200 个容器并行；目前没有可直接承诺的 300 / 500 人硬件最低表或已实施多节点调度。
- `DAI_LAB_MAX_KERNELS`、`DAI_LAB_TOTAL_CPUS`、`DAI_LAB_TOTAL_MEMORY_MB`、`DAI_LAB_INTERACTIVE_RESERVED_MEMORY_MB` 与训练预算按目标服务器实测设置，预留 API、数据库、判题和构建开销。
- Redis 密码更新要协调 Redis 与所有客户端，包括 API、Judge、Kernel、Practice、Lab、Account、Builder 及已开启 AI；只改密码或只改 URL 都会中断连接。
- 日志和操作入口见[部署指南](deployment.md#日志与排障)，规模与故障恢复证据见[容量验证](school-capacity.md)。

生产默认 forward migration，不执行环境降级删除版本或绑定。回滚应用前确认数据库、评分协议和消费者兼容，必要时停 Builder、处理草稿、关闭 V2 并协调所有相关服务；不删除历史镜像。仅隔离一次性库可在恰好相应迁移段设置 `DAI_ALLOW_ENVIRONMENT_V2_DOWNGRADE=true` 做测试，不能拿当前 head 直接退回旧起点。

### 镜像备份与清理

Legacy image ID 的对应产物需有可恢复镜像归档；V2 保存 Registry 产物与完整引用，并验证保留策略、权限和回拉。必要时额外备份 Docker 数据，不能只备份 DB 中的 digest 文本。

恢复 Legacy 比较本机 `.Id`，恢复 V2 比较 Registry 引用 / RepoDigests；不要拿两种 digest 直接比较。`docker save` / `load` 后仍需验证实际解析方式，不能假定本地 tag 会重建 Registry 身份。

禁止全局 `docker image prune -a` / `docker system prune -a`。清理前查环境版本、任务和提交的全部引用，只有确认未引用的具体产物才可按生命周期删除；构建缓存清理也需受控，不能清理业务卷或正式模型。完整数据与密钥要求见[备份恢复](backup-restore.md)。

## 镜像供应与环境版本核对（03.4）

- 环境版本记录的基础镜像摘要、构建版本与运行时镜像必须与部署清单及镜像仓库一致；`scripts/verify_image_supply.py` 可离线检查固定摘要、平台架构与回退版本，也可在线执行拉取与最小运行 smoke。
- Legacy 环境本机镜像以 `docker image inspect` 的本地镜像 ID 核对；V2 环境以 Registry 仓库摘要（`Repository@sha256:...`）核对，二者不混用。构建任务在 V2 启用时必须推送并回拉验证 Registry digest，未通过不得标记环境构建成功。
- 详见 [部署清单与发布验收](deployment.md#生产化部署清单与发布验收03--08)。
