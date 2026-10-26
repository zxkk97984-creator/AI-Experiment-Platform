# 项目文档导航

本文是当前项目的文档入口。快速了解和启动项目请先阅读[根目录 README](../README.md)。

## 开发与运行

| 文档 | 内容 |
| --- | --- |
| [本地开发与测试](development.md) | 环境配置、手动启动、Worker、Demo 与测试 |
| [生产部署](deployment.md) | 镜像准备、数据库 bootstrap、Compose 与发布检查 |
| [日志与排障](observability.md) | 启动日志、结构化日志、管理员日志页与常见故障 |
| [架构设计总览](架构设计总览.md) | 服务边界、数据关系、队列和关键业务流程 |
| [Demo 数据](demo-data.md) | 演示账号、数据故事线、播种与重置边界 |

## 教学与管理

| 文档 | 内容 |
| --- | --- |
| [单校教学操作](school-teaching-upgrade.md) | 教务建档、授课安排、任务发布与试点顺序 |
| [账号与名单管理](account-management.md) | 批量导入、临时密码、凭据交付及账号 Worker |
| [行政班与课程教学班实施规格](administrative-class-course-decoupling-spec.md) | 长期行政归属、课程授权、排行榜和个人中心的规则 |
| [行政班解耦验收记录](administrative-class-course-decoupling-acceptance.md) | 已记录的实施与回归证据，不替代生产验收 |
| [行政班与课程教学班 ADR](decisions/0001-administrative-class-course-separation.md) | 数据与权限边界的决策依据 |
| [课程成绩簿](gradebook.md) | 配置、预览、发布快照与导出 |
| [实验教学与自动评测](lab-learning.md) | 实验数据、训练、推理、自动评测与运行预算 |
| [课程资料验证](course-material-validation.md) | 私有资料、上传下载与访问控制验证 |
| [手动测试与 AI 判题](手动测试数据与AI判题指南.md) | 教学主链路操作和评分示例 |
| [AI 代码评分方案](../DAI智能代码评分方案_V1.md) | 评分公式、Rubric 与设计依据；运行行为以代码为准 |

## 界面规范

- [设计系统 V2](dai-design-system-v2.md)：颜色、排版、布局、组件和交互规范。
- [自主练习 UI 验收记录](practice-ui-20261018.md)：2026-10-18 的专项实现和验证记录。

## 发布与安全

- [生产证据清单](production-evidence-checklist.md)：真实环境的发布阻断项与责任方。
- [环境档位运维](environment-profiles.md)：环境版本、Registry、迁移、资源与回滚。
- [备份恢复](backup-restore.md)：MySQL、Redis、Storage、密钥和恢复演练。
- [容量验证](school-capacity.md)：专用测试班、混合负载和证据要求。
- [AI 数据治理](ai-data-governance.md)：外部 AI 调用的审批、告知和关闭路径。
- [Docker Socket 隔离](security/docker-socket-isolation.md)：宿主机风险与隔离边界。
- [TLS 拓扑](security/tls-topology.md)：反向代理、证书和客户端地址信任链。
- [依赖风险接受记录](security/sca-acceptances.md)：以实际有效期和审计结果为准。

## 如何理解文档状态

当前运行说明以源码、配置模板、脚本和 CI 为事实来源。带日期的验收记录只证明当时执行过的检查；[上线前评估](pre-release-assessment.md)保留历史判断，不代表当前测试结果或已获生产批准。逐篇覆盖与验证边界见[文档维护核查清单](documentation-audit.md)。

更新启动脚本、Worker、配置项或 UI 时，应同步相应专题文档和本索引。不要把开发 Fixture、占位 digest、旧测试数量或未签字清单写成生产已验收的证据。
