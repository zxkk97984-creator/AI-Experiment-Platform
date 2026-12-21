# 项目文档导航

本文是现行文档入口。快速启动见[根目录 README](../README.md)；按用途维护单一说明，不把旧实施计划、历史测试数或未实施规划当成当前能力。

## 开发与运行

| 文档 | 内容 |
| --- | --- |
| [本地开发与测试](development.md) | 环境配置、手动启动、Worker、Demo 与测试 |
| [生产部署](deployment.md) | 镜像准备、数据库 bootstrap、Compose 与发布检查 |
| [日志与排障](deployment.md#日志与排障) | 开发 / 生产日志入口、管理员日志页和常见故障 |
| [架构设计总览](架构设计总览.md) | 服务边界、数据关系、队列和关键业务流程 |
| [Demo 数据](demo-data.md) | 演示账号、数据故事线、播种与重置边界 |

## 教学与管理

| 文档 | 内容 |
| --- | --- |
| [教学与教务操作](teaching-guide.md) | 建档、授课名单、建号入班、转班、任务发布、旧归属核对与试点 |
| [账号与名单管理](account-management.md) | 批量导入、自动建班、建号入班、临时密码、凭据交付、教师授权及账号 Worker |
| [教学身份与权限](架构设计总览.md#教学身份权限与历史数据) | 业务不变量、权限矩阵、行政榜、成长、迁移与回归边界 |
| [行政班与课程教学班 ADR](decisions/0001-administrative-class-course-separation.md) | 数据与权限边界的决策依据 |
| [Notebook 分关学习 ADR](decisions/0004-notebook-staged-learning.md) | 分关配置、证据、状态机与迁移的决策依据 |
| [教师账号委派 ADR](decisions/0002-teacher-account-delegation.md) | 生产无管理员时的建号入班、行政归属导入、复核与审计边界（经 ADR-003 修订） |
| [教师教学与账号管理包 ADR](decisions/0003-teacher-teaching-admin-delegation.md) | 教师建行政班、建号解耦、批量自动建班与本人课程教学班边界 |
| [课程成绩簿](gradebook.md) | 配置、预览、发布快照与导出 |
| [实验教学与自动评测](lab-learning.md) | 实验数据、训练、推理、自动评测、分关学习与运行预算 |
| [分关学习实施规格](notebook-staged-learning-spec.md) | 关卡/检查/证据/恢复/评分公式的完整实施与验收规格 |
| [课程资料上传安全](架构设计总览.md#课程资料上传与下载边界) | 文件限制、结构校验、私有下载与替换事务 |
| [人工验收与评分样例](development.md#人工验收与评分样例) | 专用测试班、可信版本、正确 / 错误解法和跨角色验收 |
| [Python 教学示例](../backend/lesson_content/python-variables.ipynb) | 适合首次导入 Studio 的变量与数据类型课时 |
| [AI 代码评分设计依据](ai-code-grading-v1.md) | V1 公式与示例。实际启用、复核及公开规则见[教学指南](teaching-guide.md#3-教师发布与学生入口) |

## 界面规范

- [三端工作台与设计系统](dai-design-system-v2.md)说明布局入口、响应式断点、通用控件与浏览器验收。

## 发布与安全

- [教学规则回归](development.md#教学规则回归)覆盖成绩公开、开班、重修和提交重试。
- [生产证据清单](production-evidence-checklist.md)：真实环境的发布阻断项与责任方。
- [环境档位运维](environment-profiles.md)：环境版本、Registry、迁移、资源与回滚。
- [备份恢复](backup-restore.md)：MySQL、Redis、Storage、密钥和恢复演练。
- [容量验证](school-capacity.md)：专用测试班、混合负载和证据要求。
- [AI 数据治理](ai-data-governance.md)：外部 AI 调用的审批、告知和关闭路径。
- [Docker Socket 隔离](security/docker-socket-isolation.md)：宿主机风险与隔离边界。
- [TLS 拓扑](security/tls-topology.md)：反向代理、证书和客户端地址信任链。
- [依赖安全审计](deployment.md#依赖安全审计)：审计命令、例外审批与最终镜像要求。
- [Python 风险接受配置](security/sca-accepted.json)：安全脚本直接读取，当前无批准例外；不是可随意删除的文档。

## 如何理解文档状态

当前运行说明以源码、配置模板、脚本和 CI 为事实来源。历史检查只证明对应版本执行过的验证，不代表当前测试结果或已获生产批准；本次发布必须重新核验[生产证据清单](production-evidence-checklist.md)。

更新启动脚本、Worker、配置项或 UI 时，应同步相应专题文档和本索引。不要把开发 Fixture、占位 digest、旧测试数量或未签字清单写成生产已验收的证据。

日志和依赖策略已合入部署指南，行政班规格与资料校验已合入架构 / 教学指南，人工测试流程已合入开发指南。维护时修改承接章节，不恢复并行的旧版本说明。业务规则变更仍需明确决定和影响，已知缺陷不能通过删文档取消。
