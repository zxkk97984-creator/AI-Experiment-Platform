# Production evidence checklist

本清单把仓库内可复现的代码/CI 证据与部署方必须在真实环境提供的证据分开。
仓库测试、disposable Compose smoke 或占位 digest **不能替代**生产证据；未勾选的外部门禁保持 NO-GO。

准备与发布顺序见[生产部署指南](deployment.md)，开发检查见[本地开发与测试](development.md)，运行日志见[排障章节](deployment.md#日志与排障)。文档更新不改变下列外部门禁的签字状态。

教学功能、迁移和试点步骤见[教学操作](teaching-guide.md)。200名独立学生、30分钟混合负载的准备和运行方法见[容量验收](school-capacity.md)，本地只读smoke不计入该门禁。

## 仓库内可复现证据

- [x] 空库 bootstrap 使用统一的两阶段入口：迁移到 `b4c5d6e7f890`、写入真实 basic 环境、再迁移到 head。
- [x] production seed 对缺失、占位或格式错误的 `DAI_BASIC_ENVIRONMENT_IMAGE_DIGEST` fail-closed。
- [x] 运行镜像只安装 `backend/requirements.txt`；测试/质量工具在 `requirements-dev.txt`。
- [x] 确定性 Judge/Exam Worker 与可选 AI Worker 使用互斥队列；AI profile 默认不启动。
- CI、前端测试、Compose 配置和 disposable smoke 均有执行入口；本次是否通过必须提供待发布 commit 的实际结果，不以本条标记替代运行。

发布前按[教学规则回归](development.md#教学规则回归)核验成绩保密、在考保护、名单与重复提交。保留实际环境的执行结果。

## 语义边界与验证命令

| 语义 | 可以证明什么 | 不能证明什么 |
| --- | --- | --- |
| 本地开发 | 代码、SQLite/本地依赖和开发流程可运行 | 生产主机、Registry、TLS、容量或备份恢复 |
| CI | 固定 runner 上的 pytest/Ruff、前端门禁和 disposable smoke | 真实生产数据、真实密钥和外部审批 |
| disposable smoke | Compose wiring、空库 bootstrap、健康检查和安全头 | 生产镜像推送/回拉、真实外部服务或容量 |
| production | 只有部署方证据完整且签字后才可标记通过 | 不能由本清单或受限开发环境代签 |

仓库内验证入口：

```bash
cd backend
env -u DAI_DATABASE_URL -u DAI_REDIS_URL DAI_ENV_FILE= DAI_ENVIRONMENT=development DAI_MIGRATION_MODE=disposable DAI_AI_ENABLED=false .venv/bin/python -m pytest -q
.venv/bin/ruff check app/
cd ../frontend
npm run lint
npm test
npm run build
npm audit --omit=dev --audit-level=high --registry=https://registry.npmjs.org
```

Compose 配置检查必须使用部署方批准的真实环境文件；不要把 `.env`、Registry Secret 或生产凭据写入仓库，也不要用假 digest 代替配置：

```bash
PRODUCTION_ENV_FILE='/secure/path/dai-production.env'
docker compose --env-file "$PRODUCTION_ENV_FILE" \
  -f docker-compose.prod.yml config --quiet
# 生产只拉取 CI 发布并验证过的应用镜像，不在部署机源码构建
docker compose --env-file "$PRODUCTION_ENV_FILE" \
  -f docker-compose.prod.yml pull
```

将 `PRODUCTION_ENV_FILE` 替换为已批准的真实配置文件路径；文件必须包含 `DAI_BACKEND_IMAGE`、`DAI_FRONTEND_IMAGE` 的完整
`repository@sha256:...` 引用（CI 发布 job summary 会给出可复制行）；生产编排不允许 `build:`，
源码构建只能通过 `docker-compose.build.yml` override 在 CI/E2E/本地验收中使用。

## 外部生产门禁（部署方填写）

以下条目由责任方在真实部署环境填写证据路径、日期和签字；当前均未由本次仓库修改验证，属于待部署方门禁。

### 备份恢复 — NO-GO

- [ ] 责任方：运维/DBA；证据路径：待回填；阻断条件：没有加密备份、校验和、隔离恢复日志、RPO/RTO 和签字。
- 参考：[`docs/backup-restore.md`](backup-restore.md)

### TLS/证书 — NO-GO

- [ ] 责任方：部署方/网关负责人；证据路径：待回填；阻断条件：TLS 终止位置、HSTS、证书续期和告警未在真实边界确认。
- 参考：[`docs/security/tls-topology.md`](security/tls-topology.md)

### Docker 主机与 Socket — NO-GO

- [ ] 责任方：运维；证据路径：待回填；阻断条件：专机、Socket 权限、2375/2376 未监听和风险接受未现场验证。
- 参考：[`docs/security/docker-socket-isolation.md`](security/docker-socket-isolation.md)

### Registry 与环境镜像 — NO-GO

- [ ] 责任方：发布/平台运维；证据路径：待回填；阻断条件：3.10/3.11/3.12 的真实 digest build、push、pull-back 和运行 smoke 不完整。
- 生产 `DAI_BASIC_ENVIRONMENT_IMAGE_DIGEST` 必须来自已验证产物；禁止 `000...`、`111...` 或 disposable 值。
- 参考：[`docs/environment-profiles.md`](environment-profiles.md)

### 容量与告警 — NO-GO

- [ ] 责任方：运维/性能负责人；证据路径：待回填；阻断条件：目标并发阶梯、Kernel 准入、队列/内存/磁盘阈值和告警未实测。

### AI 数据治理 — 未批准则保持关闭

- [ ] 责任方：信息安全/业务负责人；证据路径：待回填；阻断条件：治理审批、供应商/模型、数据流和责任签字未完成。
- 在审批证据完成前必须保持 `DAI_AI_ENABLED=false`，不要启动 Compose 的 `ai` profile。
- 参考：[`docs/ai-data-governance.md`](ai-data-governance.md)

## 教学数据与界面证据

- 记录迁移 head、行政班/成员/旧教学班/授课名单/正式成绩升级前后计数及校验查询。
- 保存管理员建档与合班选人、教师行政班榜、学生个人中心与班内榜的桌面和手机截图，注明真实账号、API、数据库和时间。
- 记录旧格式在途批次处理结果、未确认预览、未分班学生数量及处理入口；不得以“结构迁移成功”代替归属确认。
- 保存 MySQL 约束/并发命令、结果和专用测试库名称；仓库内 SQLite 结果只作为功能回归证据。
- 记录真实浏览器控制台无应用错误、移动端页面无横向溢出、练习排行榜前三名/本人窗口与课程成绩隔离检查。

## 每次发布的复核要求

- 记录待发布 commit 的完整迁移 head，而非沿用历史评估的旧终点；新编程任务核对可信评分版本、逐例隔离确认和历史基线保留。
- 分别检查 Judge / Kernel / Practice / Lab / Account / Environment Builder，含练习独立 AI 队列及已启用的正式 AI Worker。API ready 不替代这些检查。
- 当前 Python 风险接受清单为空；不得复用已于 2026-10-08 移除的过期例外。最终镜像和运行依赖仍需本次审计证据。
- 文档和 UI 检查不改变任何外部门禁勾选，不代替生产镜像、数据恢复、TLS、容量或审批签字。
- Python 接受配置与审计规则见[依赖安全审计](deployment.md#依赖安全审计)，工具失败保持未验证。不要把旧审计结果、空接受表或单元测试当成最终镜像无漏洞的证明。

## 生产化实施记录

48 项任务的实现状态、自动化/隔离/现场验收列、关联提交与剩余问题见 [`production-readiness-runlog.md`](production-readiness-runlog.md)。发布候选版可用 `scripts/verify_readiness_traceability.py` 核对计划、实施记录与 `release-manifest.json` 的一致性；实施记录中的“待现场”项仍属于上述部署方门禁，不改变 NO-GO 状态。
