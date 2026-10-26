# 项目文档维护核查清单

> 核查日期：2026-10-26。起点为本地与远程一致的 `50af4d4`；核查期间分支上另有授课详情、课程管理整合与导航调整提交。本清单核对文档与当前代码的一致性，但不把这些功能提交当作已由文档核查独立验收。
>
> “已核对”表示已把文字与当前源码、配置、脚本或既有记录逐项对照，不表示本次重新完成了生产验收。

## 核查范围与方法

本轮覆盖：

- 根目录 `README.md`、`DAI智能代码评分方案_V1.md`；
- `docs/` 下全部 Markdown，包括安全、ADR 与历史验收记录；
- `backend/lesson_content/` 的 8 篇课程讲义。

事实来源包括 `backend/app/config.py`、`docker-compose.prod.yml`、`.env.example`、`start.sh`、`scripts/`、Alembic 迁移、API Router、服务层、Worker、自动化测试和当前 Vue 组件。文档中的历史测试数量、验收日期和签字状态保持原范围，不因本轮编辑改成“当前已通过”。

## 逐篇覆盖

| 文档 | 状态 | 本轮重点与边界 |
| --- | --- | --- |
| `README.md` | 已重写并复核 | 角色能力、快速启动、开发入口、生产边界和文档导航；明确 Fixture 不等于真实执行。 |
| `docs/README.md` | 已核对 | 全量专题入口、历史记录阅读方式和本清单链接。 |
| `docs/documentation-audit.md` | 本次新增 | 逐篇覆盖、实际检查、未执行边界和后续维护规则。 |
| `docs/development.md` | 已重写并复核 | 本地配置、密钥、手动与一键启动、完整 Worker 清单、隔离测试、Demo 与真实 basic 的区别。 |
| `docs/deployment.md` | 已重写并复核 | 生产配置、Judge / Kernel 镜像、首个 basic、bootstrap、服务职责、升级和证据边界。 |
| `docs/observability.md` | 已重写并复核 | 开发 / 生产日志入口、管理员日志来源、常见故障与单机日志边界。 |
| `docs/架构设计总览.md` | 已实质更新 | 行政班与课程教学班事实关系、生产拓扑、Kernel / Practice / Lab 职责、可信逐例隔离评分与结果恢复。 |
| `docs/dai-design-system-v2.md` | 已实质更新 | 搜索栏、实验统计、排序框与教务弹窗的当前界面约定；不改写既有设计系统总体规范。 |
| `docs/account-management.md` | 已实质更新 | 独立账号加密密钥、Account Worker、备份所需历史密钥与隔离测试前置条件。 |
| `docs/school-teaching-upgrade.md` | 已实质更新 | 现行教务 / 授课流程；领域迁移号不再被误写成全仓库 head；保留历史试点证据范围。 |
| `docs/administrative-class-course-decoupling-spec.md` | 已补充维护说明 | 业务不变量不变；原阶段记录保留；补充隔离测试环境和当前 Worker / UI 入口。 |
| `docs/administrative-class-course-decoupling-acceptance.md` | 已补充阅读说明 | 原测试数量、迁移号和未提交声明保留为 2026-10-21 时点，不当作当前终点。 |
| `docs/decisions/0001-administrative-class-course-separation.md` | 已复核 | ADR 决定和日期不变，仅增加后续维护不取代原决定的说明。 |
| `docs/gradebook.md` | 已实质更新 | 课程默认模板与显式恢复、成绩 API、发布快照和隔离测试命令。 |
| `docs/lab-learning.md` | 已实质更新 | Kernel / Lab 分工、迁移 head、真实 basic 流程、注册脚本和资源租约。 |
| `docs/course-material-validation.md` | 已实质更新 | 实际校验模块、上传限额与 TTL 配置、Nginx 边界、备份和验证入口。 |
| `docs/demo-data.md` | 已实质更新 | Fixture 的证明边界、占位 basic、`--force-fixture`、重置范围和规模数据的历史属性。 |
| `docs/ai-data-governance.md` | 已实质更新 | 开发 / 生产 AI 默认差异、数据流、关闭路径、Practice 独立 AI 队列和审批边界。 |
| `docs/手动测试数据与AI判题指南.md` | 已实质更新 | 可信评分版本门禁、静态转换、一键启用、AI 状态检查、考试终态和可转换用例示例。 |
| `docs/pre-release-assessment.md` | 已补充维护对照 | 保留 2026-08-22 历史结论；单独说明当前 Worker、SCA、评分版本和外部证据差异。 |
| `docs/production-evidence-checklist.md` | 已实质更新 | 配置文件占位写法、当前 Worker / 评分版本 / SCA 复核项；不代签外部门禁。 |
| `docs/environment-profiles.md` | 已实质更新 | 迁移段与全仓库 head 区分、Socket 持有者、Redis 配置更新、Registry digest、seed 行为和容量规划边界。 |
| `docs/backup-restore.md` | 已实质更新 | 异步任务与租约、Legacy / V2 镜像、账号密钥、Redis 会话和恢复演练边界。 |
| `docs/school-capacity.md` | 已实质更新 | 负载脚本的写入边界、行政榜 / 多班场景、Judge / Kernel / Practice / Lab 分别验收。 |
| `docs/security/docker-socket-isolation.md` | 已实质更新 | Practice Worker 的 Socket 与独立 AI 队列；不把专用 AI Worker 的权限概括到所有进程。 |
| `docs/security/tls-topology.md` | 已核对 | 内层安全头与外部 TLS 终止责任、可信代理、API 文档默认关闭。 |
| `docs/security/sca-acceptances.md` | 已核对 | 当前接受清单为空；保留 2026-10-08 清理记录，未延长旧例外。 |
| `docs/practice-ui-20261018.md` | 已补充阅读说明 | 测试数、截图和命令属于 2026-10-18 历史记录；当前入口与测试方式另见现行指南。 |
| `DAI智能代码评分方案_V1.md` | 已补充实现关系 | 保留 F60 / A20 / R10 / Q10 设计；增加可信版本、隔离用例、人工修订和治理边界。 |

## 课程讲义

8 篇讲义均已阅读。`06-searching.md` 与 `07-linear-algebra.md` 核对后未发现需要修改的知识错误；其余 6 篇只修正明确问题，不重写课程体系：

- `01-python-intro.md`：解释器与字节码表述；运行位置改为平台隔离内核。
- `02-variables-types.md`：Unicode 标识符和整数受内存限制。
- `03-functions.md`：模块顶层变量与函数局部作用域。
- `04-lists-dicts.md`：字典示例输出与查找复杂度条件。
- `05-sorting.md`：快速排序切片实现的空间复杂度、冒泡提前终止条件。
- `08-probability.md`：古典概型适用条件、条件概率分母、中心极限定理前提。

## 本轮实际执行的检查

- 检查全部项目 Markdown 的本地链接与标题锚点，跳过外部 URL；检查围栏代码块是否闭合。
- 对 Bash 代码块执行 `bash -n` 语法检查，对讲义和文档中的 Python 示例执行 `compile()`；仅做静态语法检查，不运行示例。
- 静态核对文档引用的关键配置名、Worker 入口、npm scripts、迁移目录和源码路径。
- 运行 `git diff --check` 和仓库秘密扫描；不读取或输出真实秘密。
- 前端运行 ESLint、全量 Vitest 和生产构建；教务弹窗、授课列表 / 详情、成绩簿与资料等隔离 Fixture 浏览器回归通过。浏览器回归只证明对应 Fixture 下的界面行为，不替代真实后端授权与数据验收。

具体通过数量以本次命令输出为准，不在文档中固化易过期数字。历史测试数量仍属于原验收记录。

## 未执行或未确认

- 未运行数据库迁移、Demo 播种、镜像构建、真实 Docker 判题、Notebook 执行或生产部署。
- 未调用付费 AI，未重评历史成绩，未修改生产配置或学校数据。
- 未完成目标服务器容量、TLS、备份恢复、Registry 回拉、监控告警和外部 AI 审批。
- 未重跑后端全量回归、完整 E2E 或目标环境业务链路；这些不能由文档静态检查替代。
- 授课详情、课程管理整合与导航调整已由并行提交进入当前分支；本轮运行了相关隔离 Fixture 浏览器回归，但没有执行完整 E2E 或真实后端链路验收。

## 维护规则

1. 代码、配置、迁移和 CI 与文档冲突时，以实际实现为准，并在同一变更中修正文档。
2. 新增或修改 Worker、队列、配置项、迁移、发布门禁或界面约定时，同步专题文档与本索引。
3. 历史验收记录只追加时点说明，不把旧测试数、旧迁移 head 或旧签字改写成当前证据。
4. 生产证据必须由责任方在真实环境回填；文档通过、单元测试通过和本地浏览器通过都不能代替生产验收。
