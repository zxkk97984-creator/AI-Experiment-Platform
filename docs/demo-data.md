# Demo 演示数据

Demo 用于隔离开发、跨机器演示和页面联调。真实模型关系会落库，但 Fixture 分数不是实际学生、真实 AI 或 Docker 评测证据。事实源为 `backend/app/seed_demo/` 与 `app.cli`；不再固化旧版本表数量、测试通过数或修复流水账。

## 1. 前置条件与执行

先按[开发指南](development.md)启动隔离数据库和所需服务。Windows 可执行 `scripts\ensure_dev_environment.py`，Linux 可执行 `scripts/ensure_dev_environment.py`；它会把 disposable 迁移占位替换为真实本地 basic 镜像。

```bash
# backend/；仅确认过的隔离开发数据库
.venv/bin/python ../scripts/bootstrap_database.py
.venv/bin/python ../scripts/ensure_dev_environment.py
.venv/bin/python -m app.cli seed-demo --force-fixture --reference-date now
```

`start.ps1` / `start.sh` 已自动执行 bootstrap 和开发环境镜像补全；首次启动后只需再执行 seed 命令。

| 参数 | 行为 |
| --- | --- |
| `seed-demo` | 幂等生成；可用时对选定核心样例真实判题，其余仍可能为 Fixture |
| `--force-fixture` | 历史提交使用明确标记的 Fixture；新的 API 提交仍按已启用评分版本真实判题 |
| `--reference-date now` | 使用运行当日时间，使未来考试和截止随演示日变化 |
| `--reset-demo` | 按 Demo 所有权登记清理后重建，会修改数据库 |
| `--skip-env-check` | 测试专用，不能替代正常环境前置或生产门禁 |

默认参考日期为 **2026-12-07**，随机种子固定；这不是系统当前时间。同一 commit、参数和种子生成可复现的样例。记录演示日期、模式与实际输出，不复制旧数量作为新证据。

真实判题要求目标 daemon 能解析绑定的真实 basic image ID，Judge / Kernel 与各 Worker 配置匹配。开发脚本已把 basic v1 更新为真实镜像；生产仍须按[隔离构建与导入](deployment.md#3-准备首个-basic-环境)准备已审计 digest，禁止把本地镜像 ID 写入生产。`seed-demo` 为拓展题建立并启用一个可信逐例隔离评分版本，新提交可通过真实 Judge Worker 完成 Docker 判题；历史 Fixture 仍明确标记 `seed_fixture`，两者不混称。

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

- 演示库含 9 门课程和 11 个教学班，覆盖同名课程、不同教师的平行班和跨学期重修。旗舰 Python 课程串联章节进度、普通与 AI 作业、期中成绩、未来考试及教师复核。
- 当前数据包含：12 个作业（含 12 人限定发布范围的拓展题、草稿/已发布/即将截止/已截止）、3 场正式考试、1 场补考、1 场草稿考试和 1 场运行时开放的随堂测验。补考仅安排正考未及格的演示学生。教师创建补考时可调整建议名单。期中正考与补考使用 `capped` 规则；补考及格封顶 60，补考未及格保留正考与补考较高分，补考缺考保留正考。
- 成绩册使用正式服务发布两个历史版本：60 人、自动作业/期中来源、人工实验与课堂参与、缺交确认、免修、单学生人工调分；历史快照只纳入已截止且提交已完成评分的作业。仍开放或待评分的任务进入下一版草稿，教师处理阻塞项后才能再次发布。未安排拓展题的 48 名学生在同一栏目内自动重分配权重。
- 4 个班级实验模块已发布到旗舰授课实例，包含班级截止时间、已开始/已提交/已评分和“只写评语未给分”的记录。
- Notebook 模板关联课时与模块；学生可创建记录、通过真实 Kernel 运行单元格并保存结果。教师可从首页待办进入实验批改。
- 全局 / 课程公告及已读回执用于验证首页和通知，不靠静态假统计。
- 行政班为“大数据专业”、2024 级长期班；课程教学班名单独立，合班不建立持续同步。固定学生的行政归属可在个人中心核对。
- 白名单课程仍须真实 `OfferingEnrollment`；旧可见性或白名单演示行不能替代管理员授课安排。
- Fixture AI 成绩与人工触发真实 AI 是两种来源；真实 AI 测试另须[审批](ai-data-governance.md)及有效消费者。

<a id="refresh"></a>
### 刷新本机演示活动

先启动项目并初始化演示数据。在 Windows 的 `backend` 目录执行以下命令。

```bat
.venv\Scripts\python.exe -m app.seed_demo.refresh --lab
```

命令复用尚未结束的随堂测验，过期后另建一场 90 分钟的测验，保留原场次和答卷。学生自行进入新场次。过期的拓展挑战延长 7 天，若已没有限时开放的实验，则将第二个演示实验延期 5 天。

加上 `--lab` 时，需要可运行的 basic 镜像和 Lab Worker。首次执行会用参考代码试评拟合直线和预测两关，通过后发布到旗舰教学班。再次执行复用已发布的实验。省略该参数只刷新活动时间。重建演示库后需重新执行此命令才会生成分关实验。

## 4. 重置与数据保护

播种时先准备登记表，再在同一业务事务中写入课程、任务、答卷与成绩。提交前校验评分版本、冻结快照和考试成绩。失败时先看报错中的阶段、对象与回滚结果。若使用了 `--reset-demo`，先前已完成的清理与后续播种分开提交，后续失败不会恢复清理掉的旧样例。

演示前可用新学生完成一次作业自测与正式提交，核对教师工作台和学生端的最终结果。需要数据分析依赖的题目要核对环境档位与实际镜像。查看考试讲评时核对学生答案、标准答案、题目分值和总分，避免把历史样例的分数当作本次实测。

`demo_seed_marks` 只登记 Demo 自建行。重置按外键依赖处理，未登记业务行不删除，外键阻断时回滚；未知登记表名导致失败，不静默跳过。它不 DROP DATABASE、不重置环境控制面，也不清理 E2E 数据；成绩册 UUID 快照按已登记 gradebook 清理，补考自引用会先解除再删除考试。

引用 Demo 用户 / 成绩的通知、已读、改分与汇总等派生记录可能随重置清理；具体以 reset 实现和审计为准。当前工作树已移除服务端展示偏好，不能继续把旧偏好表当 seed / reset 依赖。真实学生给 Demo 任务新增的提交可能阻止重置，不能为了成功而手工删除。

当前 seed 主要写数据库与明确的 data URI，不负责复制另一台机器的上传文件、镜像、Registry Secret 或真实数据库。手工上传的封面、视频、Studio 资源不因账号像 Demo 就自动成为可清理对象。行政班的既有其他归属也不会在重复 seed 时被静默覆盖。

## 4.1 仿真测试数据（seed-realistic）

除轻量 Demo 外，仓库提供独立的多学期大规模仿真数据生成器 `python -m app.cli seed-realistic`，只写隔离测试库，支持 small/standard/large、固定种子与参考日期、dry-run、只读校验和按所有权 marks 安全清理；详见[仿真测试数据](realistic-demo-data.md)与[重点演示账号索引](realistic-demo-accounts.md)。该生成器的历史判题/AI 成绩同样为显式 `seed_fixture` 合成数据，不替代真实执行证据。

## 5. 验证边界

按[隔离测试命令](development.md#测试与质量检查)运行 `backend/tests/automated/test_seed_demo.py`。演示时另核对账号登录、授课名单、页面状态、未授权拒绝和实际模式；使用 `--reference-date now` 时日期与默认样例不同属于正常行为。

验证真实判题要记录 `seed_fixture=false`、实际环境与执行结果；验证 AI、Notebook、模型实验和生产容量需分别执行，不把演示种子生成成功或 API ready 当成全部执行链路通过。
