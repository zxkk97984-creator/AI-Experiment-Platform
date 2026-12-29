# 演示与仿真数据

两套数据分别使用独立的开发库和存储目录。生成前核对数据库、运行模式与存储位置。

| 需要的场景 | 生成器 | 使用说明 |
| --- | --- | --- |
| 快速联调、演示课程和刷新随堂测验 | [seed-demo](../backend/app/seed_demo/__init__.py) | [启动与生成](#1-前置条件与执行) · [演示账号](#2-演示账号) · [刷新活动](#refresh) |
| 多学期、多班级、历史成绩与大规模练习记录 | [seed-realistic](../backend/app/seed_realistic/__init__.py) | [仿真测试数据](#仿真测试数据) · [重点账号与演示路线](realistic-demo-accounts.md) |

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

通知、已读状态、调分和汇总等派生记录可能随 Demo 批次清理。若真实学生向 Demo 任务提交了作业，保留提交并另建隔离环境。

当前 seed 主要写数据库与明确的 data URI，不负责复制另一台机器的上传文件、镜像、Registry Secret 或真实数据库。手工上传的封面、视频、Studio 资源不因账号像 Demo 就自动成为可清理对象。行政班的既有其他归属也不会在重复 seed 时被静默覆盖。

## 仿真测试数据

仿真数据覆盖跨学期重修、转班、补考、分关实验、练习榜、徽章、成绩异议、人工调分与正式快照。历史判题和 AI 评分带有 `seed_fixture` 标记，生成时不调用外部 AI、Docker 或判题队列。实际分布以生成摘要和校验结果为准。

### 准备与生成

选用独立测试库，例如 `dai_realistic_demo`。按[开发指南](development.md#初始化数据库与管理员)完成迁移与 basic 环境准备，仿真库的账号由生成器统一创建。生成器校验实际会话绑定的数据库，拒绝生产环境和已含业务数据但无仿真批次的库。[目标校验与规模配置](../backend/app/seed_realistic/config.py)列出了主机、库名及各档位的限制。

在 `backend/` 激活虚拟环境后，选择一个规模。小规模回归用 `small`，多班演示用 `standard`，大规模数据验证用 `large`。下面以标准规模为例。

```sh
python -m app.cli seed-realistic --scale standard --dry-run
python -m app.cli seed-realistic --scale standard --seed 20261223 --reference-date now --force-fixture --verify
```

- `--dry-run` 只预览目标、批次与预计写入范围。`--force-fixture` 记录合成评分模式。
- `--reference-date now` 使用当前时间。固定复现时改用 `YYYY-MM-DD`，并保留相同种子、规模和生成器版本。学期外的模拟教学周见摘要中的 `simulated_term`。
- `realistic_seed_batches` 记录批次与摘要。已完成且配置一致的批次可重复运行，切换规模或日期时另用空库，或按下节处理旧批次。
- 课程资料由生成器写入本地存储。API 与生成器使用同一 `DAI_MATERIAL_STORAGE_PATH`。资料下载异常时核对对象绑定、文件大小与 SHA-256。另开前端端口时按[前端测试说明](development.md#前端)配置代理与允许来源。

### 校验与清理

已有批次可单独核对组织、名单、成绩、练习统计、资料文件与批次归属。以下命令只校验或预览。

```sh
python -m app.cli seed-realistic --verify-only
python -m app.cli seed-realistic --reset-only --dry-run
```

`--verify-only` 和 `--reset-only` 可配合 `--batch-id` 指定批次。`realistic_seed_marks` 登记行的归属。清理仅涉及登记的数据和对应资料文件，存在外部引用时会列出阻塞项。

| 操作 | 选项与影响 |
| --- | --- |
| 只清理 | `--reset-only` 去掉 `--dry-run` 后执行实际清理 |
| 清理并重建 | 生成命令加 `--reset-realistic`，先提交清理再生成。生成失败时已清理的旧批次不会恢复 |
| 核对生成结果 | 生成提交前执行一致性检查，`--verify` 另输出校验结果。详见[校验器](../backend/app/seed_realistic/verify.py)和[隔离回归](../backend/tests/automated/test_seed_realistic.py) |

## 5. 验证边界

按[隔离测试命令](development.md#测试与质量检查)运行 `backend/tests/automated/test_seed_demo.py`。演示时另核对账号登录、授课名单、页面状态、未授权拒绝和实际模式；使用 `--reference-date now` 时日期与默认样例不同属于正常行为。

验证真实判题要记录 `seed_fixture=false`、实际环境与执行结果；验证 AI、Notebook、模型实验和生产容量需分别执行，不把演示种子生成成功或 API ready 当成全部执行链路通过。
