# Demo 演示数据

Demo 用于隔离开发、跨机器演示和页面联调。真实模型关系会落库，但 Fixture 分数不是实际学生、真实 AI 或 Docker 评测证据。事实源为 `backend/app/seed_demo/` 与 `app.cli`；不再固化旧版本表数量、测试通过数或修复流水账。

## 1. 前置条件与执行

先按[开发指南](development.md)启动隔离数据库和所需服务，并运行统一 bootstrap。basic 的 available 记录是 seed 前置，但 disposable 占位不能证明真实镜像可运行。

```bash
# backend/；仅确认过的隔离开发数据库
.venv/bin/python ../scripts/bootstrap_database.py
.venv/bin/python -m app.cli seed-demo --force-fixture
```

| 参数 | 行为 |
| --- | --- |
| `seed-demo` | 幂等生成；可用时对选定核心样例真实判题，其余仍可能为 Fixture |
| `--force-fixture` | 明确不执行真实 Docker 判题，推荐用于纯业务演示 |
| `--reference-date now` | 使用运行当日时间，使未来考试和截止随演示日变化 |
| `--reset-demo` | 按 Demo 所有权登记清理后重建，会修改数据库 |
| `--skip-env-check` | 测试专用，不能替代正常环境前置或生产门禁 |

默认参考日期为 **2026-12-07**，随机种子固定；这不是系统当前时间。同一 commit、参数和种子生成可复现的样例。记录演示日期、模式与实际输出，不复制旧数量作为新证据。

真实判题要求目标 daemon 能解析绑定的真实 basic image ID，Judge / Kernel 与各 Worker 配置匹配。缺失或占位镜像会降级为 seed_fixture，不应把它当“真实运行通过”。`seed-environments --enqueue` 不会重建已 available 的占位 basic，首个真实 basic 见[隔离构建与导入](deployment.md#3-准备首个-basic-环境)，禁止手工覆盖旧绑定 digest。

## 2. 演示账号

默认密码 `Demo1234!`，可用 `DAI_DEMO_PASSWORD` 覆盖；只用于隔离环境，不向生产播种固定密码账号。

| 用户名 | 角色 / 演示用途 |
| --- | --- |
| `demo_admin` | 管理员：教务、用户、授课与环境 |
| `teacher_zhang` | 旗舰课程、作业、考试与 AI 复核 |
| `teacher_chen` | 第二课程与章节测验 |
| `teacher_zhao` | 草稿与受限课程边界 |
| `demo_student_elite` | 全勤、高分样例 |
| `demo_student_average` | 普通学习与反馈样例 |
| `demo_student_struggling` | 缺交、多次修改与待复核 |
| `demo_student_new` | 新加入、较少记录与未开始内容 |

背景学生与学号由种子生成，不占用 CI 常用 `admin/teacher/student` 用户名。不能因此把 Demo 与真实教学库混用。

## 3. 数据链路与权限

- 旗舰 Python 课程串联章节进度、普通与 AI 作业、期中成绩、未来考试及教师复核。
- Notebook 模板关联课时与模块，提供已开始、提交、已复核及待处理状态；模块待办遗漏等已知缺陷见[问题清单](business-logic-audit-2026-10-28.md)。
- 全局 / 课程公告及已读回执用于验证首页和通知，不靠静态假统计。
- 行政班为“大数据专业”、2024 级长期班；课程教学班名单独立，合班不建立持续同步。固定学生的行政归属可在个人中心核对。
- 白名单课程仍须真实 `OfferingEnrollment`；旧可见性或白名单演示行不能替代管理员授课安排。
- Fixture AI 成绩与人工触发真实 AI 是两种来源；真实 AI 测试另须[审批](ai-data-governance.md)及有效消费者。

## 4. 重置与数据保护

`demo_seed_marks` 只登记 Demo 自建行。重置按外键依赖处理，未登记业务行不删除，外键阻断时回滚；未知登记表名导致失败，不静默跳过。它不 DROP DATABASE、不重置环境控制面，也不清理 E2E 数据。

引用 Demo 用户 / 成绩的通知、已读、改分与汇总等派生记录可能随重置清理；具体以 reset 实现和审计为准。当前工作树已移除服务端展示偏好，不能继续把旧偏好表当 seed / reset 依赖。真实学生给 Demo 任务新增的提交可能阻止重置，不能为了成功而手工删除。

当前 seed 主要写数据库与明确的 data URI，不负责复制另一台机器的上传文件、镜像、Registry Secret 或真实数据库。手工上传的封面、视频、Studio 资源不因账号像 Demo 就自动成为可清理对象。行政班的既有其他归属也不会在重复 seed 时被静默覆盖。

## 5. 验证边界

按[隔离测试命令](development.md#测试与质量检查)运行 `backend/tests/automated/test_seed_demo.py`。演示时另核对账号登录、授课名单、页面状态、未授权拒绝和实际模式；使用 `--reference-date now` 时日期与默认样例不同属于正常行为。

验证真实判题要记录 `seed_fixture=false`、实际环境与执行结果；验证 AI、Notebook、模型实验和生产容量需分别执行，不把演示种子生成成功或 API ready 当成全部执行链路通过。
