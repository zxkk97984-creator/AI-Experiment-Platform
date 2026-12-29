# 项目文档导航

[快速启动](../README.md#快速开始) · [教学与教务](teaching-guide.md) · [生产化优化计划](production-readiness-plan.md) · [生产证据清单](production-evidence-checklist.md)

## 开发与运行

| 用途 | 入口 |
| --- | --- |
| 了解系统 | [架构与数据流](架构设计总览.md) · [教学身份与权限](架构设计总览.md#教学身份权限与历史数据) |
| 开发与排查 | [本地开发与测试](development.md) · [三端界面规范](development.md#三端界面规范) · [日志与排障](deployment.md#日志与排障) |
| 准备演示数据 | [轻量演示](demo-data.md) · [多班仿真](demo-data.md#仿真测试数据) · [仿真账号与演示路线](realistic-demo-accounts.md) |
| 验证教学功能 | [人工验收与评分样例](development.md#人工验收与评分样例) · [教学规则回归](development.md#教学规则回归) |

## 教学与管理

| 用途 | 入口 |
| --- | --- |
| 建班与授课 | [教学与教务操作](teaching-guide.md) · [账号与名单管理](account-management.md) · [课程资料权限](架构设计总览.md#课程资料上传与下载边界) |
| 实验与备课 | [实验教学与自动评测](lab-learning.md) · [Notebook 分关规格](notebook-staged-learning-spec.md) · [Python 示例](../backend/lesson_content/python-variables.ipynb) |
| 评分与发布 | [AI 代码评分规则](ai-code-grading-v1.md) · [任务发布与反馈](teaching-guide.md#3-教师发布与学生入口) · [课程成绩簿](teaching-guide.md#课程成绩簿) |

## 发布与安全

[生产化优化计划](production-readiness-plan.md)按专项跟踪待办和验收场景。[生产证据清单](production-evidence-checklist.md)记录目标环境的实测结果与发布条件。

| 用途 | 入口 |
| --- | --- |
| 部署与恢复 | [生产部署](deployment.md) · [环境档位与镜像](environment-profiles.md) · [备份恢复](backup-restore.md) · [学校容量验证](school-capacity.md) |
| 运行隔离与数据 | [Docker Socket 隔离](security/docker-socket-isolation.md) · [TLS 与反向代理](security/tls-topology.md) · [AI 数据治理](ai-data-governance.md) |
| 依赖审计 | [审计命令与规则](deployment.md#依赖安全审计) · [Python 风险接受配置](security/sca-accepted.json) |

## 架构决策

[行政班与课程教学班](decisions/0001-administrative-class-course-separation.md) · [教师账号委派](decisions/0002-teacher-account-delegation.md)及[权限修订](decisions/0003-teacher-teaching-admin-delegation.md) · [Notebook 分关学习](decisions/0004-notebook-staged-learning.md)

- [生产化实施记录](production-readiness-runlog.md)：48 项任务的实现、测试与现场验收状态。
- [试点验收记录模板](pilot-acceptance-log.template.md)：真实课堂试点记录格式（现场保存，脱敏摘要入仓）。
