# 仿真测试数据（seed-realistic）

面向系统功能测试、UI 演示、答辩展示与回归验证的高校教学仿真数据。所有学生、教师、课程、提交、成绩、AI/Docker 评分结果均为**合成 Fixture**，不来自真实学校、真实用户或真实生产数据库。

事实源：`backend/app/seed_realistic/` 与 `python -m app.cli seed-realistic`。原有 `seed-demo` 机制及其账号、数据与测试保持不变。

## 1. 安全边界

- 默认只允许写入**隔离开发/演示/测试库**：拒绝 `DAI_ENVIRONMENT=production`；MySQL 主机必须是本机地址（`localhost`/`127.0.0.1`/`::1`），数据库名需包含 `realistic/demo/test/qa/dev/tmp`，否则需显式设置 `DAI_SEED_REALISTIC_ALLOW_DB=<库名>`（远程主机需 `DAI_SEED_REALISTIC_ALLOW_REMOTE=1`）。
- 目标库必须为空库或只包含本工具登记的 realistic 批次；如果存在未知业务数据（users/courses/terms 等），生成直接拒绝，绝不覆盖 `seed-demo`、人工数据或其他业务数据。
- 本工具不调用外部 AI、不投递判题/练习/Lab 队列任务、不发送任何真实通知/邮件、不执行 Docker。历史判题/AI 成绩在 `result_details`/`ai_result`/`CodeGrade.static_analysis` 中明确带 `seed_fixture: true` 与 `fixture_source: realistic_seed_reference_variant` 标记；代码变体为生成器自有的可信模板，不执行外部或学生输入。
- 本机隔离库建议使用独立数据库（例如 `dai_realistic_demo`），不要指向日常 `dai_platform`。

### 所有权与批次

- 批次登记表：`realistic_seed_batches`（batch_id / seed / scale / reference_date / status / config_hash / summary_json）。
- 行所有权表：`realistic_seed_marks`（batch_id, table_name, row_id；覆盖生成器创建的全部业务表行，包括服务自动产生的审计、统计、快照、评分等派生行）。
- 批次 ID 由 `catalog_version + seed + scale + reference_date` 哈希得到；相同参数重复执行直接返回已完成的 summary（幂等 no-op）。
- 重置只按 marks 删除本批次行，先扫描**未登记行通过外键引用本批次数据**的情况，若存在则安全失败并列出引用关系，不级联误删。清理业务数据与生成新数据分开提交：清理先提交，后续生成失败不回滚清理结果（与 `seed-demo --reset-demo` 一致）。

## 2. 命令与参数

在 `backend` 目录下使用项目虚拟环境（Windows）：

```bat
.venv\Scripts\python.exe -m app.cli seed-realistic --help
```

| 参数 | 说明 |
| --- | --- |
| `--scale small\|standard\|large` | 规模，默认 `standard`；`large` 仅按需执行 |
| `--seed N` | 固定随机种子，默认 `20261223`；按 seed + 模块/实体稳定 key 派生独立随机源 |
| `--reference-date now\|YYYY-MM-DD` | 时间锚点，默认 `now`（当前时刻，保证有正在进行的活动）；固定日期可复现验收 |
| `--dry-run` | 只预览规模、批次与将清理内容，不写任何业务数据、不建登记表 DDL |
| `--verify` | 生成后输出完整只读一致性校验报告（生成前始终执行校验，失败整体回滚） |
| `--verify-only [--batch-id ID]` | 只读校验已有批次，不写入 |
| `--reset-realistic` | 先按所有权 marks 安全清理既有 realistic 批次，再重新生成 |
| `--reset-only [--batch-id ID]` | 只清理 realistic 批次，不生成；`--dry-run` 可预览清理范围与阻塞引用 |
| `--force-fixture` | 显式声明并记录历史判题/AI 成绩使用合成 Fixture（生成器始终为合成 Fixture，不调用真实 AI/Docker/判题队列；推荐演示/验收命令携带） |

参考日期落在寒暑假/学期外时自动使用“模拟教学周”模式（第 10 周附近），批次 summary 的 `simulated_term` 会记录该状态，业务时间与当前活动仍保持连续有效。

### 默认隔离库运行示例（Windows CMD）

先确保使用独立库（不是 `dai_platform`），例如在隔离实例 `dai_realistic_demo` 上设置：

```bat
cd backend
set "DAI_ENVIRONMENT=development"
set "DAI_MIGRATION_MODE=disposable"
set "DAI_DATABASE_URL=mysql+pymysql://dai:<本地密码>@localhost:3306/dai_realistic_demo"

rem 首次：迁移 + 开发 basic 镜像绑定（已有可用版本会跳过）
.venv\Scripts\python.exe ..\scripts\bootstrap_database.py
.venv\Scripts\python.exe ..\scripts\ensure_dev_environment.py

rem 1) 预览
.venv\Scripts\python.exe -m app.cli seed-realistic --scale standard --dry-run

rem 2) 小规模（开发/回归）
.venv\Scripts\python.exe -m app.cli seed-realistic --scale small --reference-date 2026-12-23 --force-fixture

rem 3) 标准规模（答辩/演示可用 now 锚点）
.venv\Scripts\python.exe -m app.cli seed-realistic --scale standard --seed 20261223 --reference-date now --force-fixture --verify

rem 4) 固定种子/参考日期复现
.venv\Scripts\python.exe -m app.cli seed-realistic --scale standard --seed 20261223 --reference-date 2026-12-23 --reset-realistic --force-fixture --verify

rem 5) 只读校验
.venv\Scripts\python.exe -m app.cli seed-realistic --verify-only

rem 6) 安全清理（可加 --dry-run 预览）
.venv\Scripts\python.exe -m app.cli seed-realistic --reset-only
```

> 本地 MySQL 密码来自你自己的 `backend/.env`，本文不保存任何真实凭据。默认开发 `.env` 指向 `dai_platform`，请在命令行显式设置隔离库 URL；不要对日常演示库执行 `--reset-realistic`。
>
> 若在生成器进程中覆盖了 `DAI_MATERIAL_STORAGE_PATH`，请确保 API 进程使用相同的 `DAI_MATERIAL_STORAGE_PATH`，否则课程资料元数据存在但下载/预览找不到物理文件。

重新计算自主练习统计（幂等；对应管理端 `POST /api/v1/practice/social/recalculate` 同一服务入口）：

```powershell
# 在 backend 目录、指向隔离库的 PowerShell 中执行
$env:DAI_DATABASE_URL = "mysql+pymysql://dai:<本地密码>@localhost:3306/dai_realistic_demo"
.venv\Scripts\python.exe -c "from app.database import SessionLocal; from app.services.practice_stats_service import recompute_all; db=SessionLocal(); print(recompute_all(db, commit=True)); db.close()"
```

重新生成指定种子 / 参考日期（先清理本工具批次再生成）：

```bat
.venv\Scripts\python.exe -m app.cli seed-realistic --scale standard --seed 20261223 --reference-date 2026-12-23 --reset-realistic --force-fixture --verify
```

## 3. 数据覆盖

按约 20 个生成阶段（同事务，失败整体回滚）：

1. **组织与学期**：3 个学期（closed 历史 / active 当前 / planned 未来，small 为 2 个）；6 个专业（small 3 个）；标准 21 个行政班（20 个活跃班 + 1 个归档历史班），含平行班、人数差异、转入转出历史与归档班历史成员。
2. **用户与账号状态**：3 个管理员（small 2）、20 个教师（small 6）、600 个学生（small 100）。自然中文姓名、两字/三字/复姓混合、少量合法同名；用户名/学号唯一；学生覆盖活跃、停用历史账号、需首次改密、临时凭据有效/过期、新导入未满班、无课程账号等；昵称有/无/缩写/中英文/数字混合。
3. **学生画像**（生成器内部，不新增业务表）：10 类原型（比例 8/12/25/24/10/8/6/4/2/1%）、22 个重点人物（15+ 重点学生与实验/双胞胎并列账号）及 6 个边界覆盖学生；含能力、成长曲线、拖延、自律、考试焦虑、练习倾向、课程兴趣、活跃时段等，驱动后续所有学习行为。
4. **课程体系**：22 门课程（去重标题），含旗舰《Python 与 AI 实验全流程》16 章 64 课时（概念/讲解/Notebook 实验/易错点）、其余课程精简章节保证章节 100–180、课时 350–600；讲义为结构化中文 Markdown，含目标/示例代码/易错点/练习。课程覆盖同名跨学期重修、不同教师平行班、草稿课程（Web API）、白名单限选课程（AI 创新实践）、有内容暂无任务的教学班。
5. **教学班与选课**：标准 52 个课程教学班（历史 12 / 当前 35 / 未来 5），名单独立于行政班；覆盖合班、同课多班、重修、新加入、转班移出、限选 8 人小班、未来计划班（无学生提交）。
6. **课时学习进度**：按画像/课程兴趣/当前教学周（不学习未发布章节）/入班时间采样，区分 completed / in_progress / 未开始；保留跳课、延迟学习、低活跃历史等。
7. **正式作业与编程题**：题库 277 道生成器自有任务（45% easy / 40% medium / 15% hard），每题含参考实现、隐藏用例、错误变体；作业覆盖已截止已评分、已截止有待复核、进行中（24h/3d/7d 内截止）、未开始、草稿、限选 12 人拓展、历史归档。约 1/3 题目为 active AI 综合评分 Fixture，其余 legacy 确定性判题 Fixture。
8. **真实做题轨迹**：同一学生同一题多次提交的代码来自变体演进（缩进错误/语法错误/空输入边界失败/部分用例通过/最终通过/仍失败），错误变体由生成器真实求值得到逐例通过数；legacy 100/0、active F60+R10+A20+Q10 与 `CodeGrade` 字段一致；含待人工评定 `review_required`、AI 待复核 `needs_teacher_review`、已复核调分（`GradeOverride` + `ManualScoreAudit`）。
9. **自主练习**：277 道题（含 8 道 AI 综合评分、草稿/归档、`from_assignment`/`ai_generated` 来源、6 道历史旧评分版本）；约 6 万条提交轨迹，含多版本、分数递增/回落、最高分、部分通过、失败后放弃、隔天重试、AI 待复核等；由正式 `practice_stats_service.recompute_all` 重算 `practice_student_stats` / 榜单口径；徽章按当前计榜版本与真实首次通过日期计算获得时间；覆盖 9/10/49/50 题与连续 6/7/14/21/30 天、断签、全部徽章、opt-in 与未公开高分账号。
10. **考试与补考**：正式考试（期中/期末）、随堂/章节测验（已结束混合状态、已评分公开、即将开始、进行中公开测验、草稿）、补考（`makeup_for_id` + `capped` 规则）。题目覆盖 single_choice / multi_choice / true_false / fill_blank / code（AI active 评分版本）；逐题作答先构造答案再由正式 `score_non_code_answer` / `finalize_if_ready` 计算总分与 `ExamGrade`；含缺考（无伪造答卷）、未完成题目、自动收卷、`review_required`、待评分；开放测验 `ExamEvent` 含 blur/focus/reconnect/device_switch/warning/autosave_rejected（合成脱敏指纹，唯一 dedupe）。
11. **Notebook 与实验**：50 个 Notebook 模板（含 v2 不可变版本）、50 个实验模块（其中 10 个分关式 6 关实验）、`OfferingExperiment` 发布、课时 Notebook 与模块实验记录、实验提交/评分/复核历史；分关 `LabAssessment`、`LabRecord`、`LabStageProgress`（locked/available/in_progress/failed/passed/teacher_confirmed/stale）、`LabStageAttempt`、`LabSubmission`、`LabGradeRevision`。
12. **成绩簿**：仅通过正式 `gradebook_service`（save_config / update_entries / calculate / publish / adjust / archive）生成；闭学期 7 本（多门课程权重比例不同；部分两次发布 + 归档快照；确认缺交、免修、人工调分），当前 3 本（期中阶段发布 + 未发布草稿修改；一门保留阻塞草稿）；闭学期总评优先绑定正考期末考试，使已关联补考按正式成绩簿服务规则自动合并（capped/replace）；闭学期生成时临时将学期状态切回 active 以通过服务只读校验，完成后恢复 closed。
13. **课程资料**：按 `materials_target` 生成课程资料元数据与真实可读文件（standard 130 项 / small 24 项，覆盖 lecture/guide/template/dataset/case，`.md`/`.py`/`.csv` 文本内容，含 published/draft/archived 状态、章节关联、作者与创建时间）；文件真实写入 `storage_objects`（namespace=`course-materials`，记录 size_bytes 与 sha256）及配置的本地材料存储目录（MySQL 使用 `settings.material_storage_path`，SQLite 隔离测试使用临时目录），支持页面下载/预览；校验阶段核对物理文件存在、大小与 SHA-256，清理时仅删除本批次 marks 登记对象对应的隔离文件。
14. **公告、通知、异议**：90 条公告（全局/课程/教学班；当前有效、刚发布、未来定时、已过期、归档；优先级混合）；公告已读回执仅对可见受众生成且时间晚于发布；通知通过平台正式 notification_service 按当前可见作业/成绩/异议/教师工作项与公告派生并物化，再生成按画像区分的已读/未读回执（真实 API 打开通知中心/工作台不会额外懒插入未登记通知行）；成绩异议覆盖 submission / exam_answer / practice_submission / lab_submission 与 pending/withdrawn/upheld/adjusted/regrading/rejected，调整项写回 `GradeOverride`/`ManualScoreAudit`/`score` 并保留原始/调整后分数与处理回复。
15. **管理数据**：账号批次（成功导入/教学班导入/预览含重复/失败无效行/过期/停用状态变更；不存明文密码）、业务审计事件（只使用项目真实支持的 action 与目标，不伪造登录/运行日志）。
16. **统计与校验**：自动生成计数、分布摘要与一致性检查（覆盖组织/账号/课程/进度/作业/提交评分/练习统计与徽章/考试/实验分关/课程资料文件/成绩簿/公告通知异议/批次审计/时间边界等）；任一检查失败整体回滚并输出阶段/对象/原因/回滚结果。

## 4. 同步 Fixture 边界（明确未冒充真实执行）

- 所有历史判题/AI 评分为 **合成 Fixture**，不是真实 Docker、真实 AI 或生产运行证据；`--force-fixture` 为显式声明并在 summary 中记录（生成器不会投递真实判题/AI/实验队列）。
- 真实 API/前端/Worker/Docker 验收记录与未验证项见交付说明与 `docs/realistic-demo-accounts.md`。
- 未新增正式业务表；生成器内部画像/事件模拟仅存在于生成过程，不写入业务库。
- 课程资料为**本地隔离存储的真实合成文件**（非对象存储/CDN、非真实教学资料）：元数据在 `course_materials`，文件对象在 `storage_objects`，物理文件位于隔离材料目录（MySQL 为 `settings.material_storage_path/realistic/<batch_id>/...`）；仅校验文件存在、大小与 SHA-256，不宣称真实外部对象存储上传播放。页面若无下载/预览文件，请先确认 API 进程与生成批次使用同一 `material_storage_path`。

## 5. 重置与保护

```bat
rem 预览清理范围与外部引用阻塞
.venv\Scripts\python.exe -m app.cli seed-realistic --reset-only --dry-run
```

- 只删除当前 realistic 批次登记的行；未登记的独立用户/专业/数据保留。
- 若外部未登记行通过外键引用（例如真实学生向仿真作业新增了提交），清理会失败并提示引用表/列，需先人工处理引用，绝不级联误删。
- 默认验证与测试：`backend/tests/automated/test_seed_realistic.py`（临时 SQLite 隔离库，不连接 MySQL/Redis/Docker）。

## 6. 数据质量快速核对（SQL）

```sql
SELECT COUNT(*) FROM users;
SELECT COUNT(*) FROM course_offerings;
SELECT COUNT(*) FROM submissions WHERE result_details->>'$.seed_fixture' = 'true';
SELECT COUNT(*) FROM practice_submissions;
SELECT MAX(created_at) FROM notifications;
```

更多实际数量与分布以运行时 summary 和 `--verify-only` 输出为准，不在文档中固化易漂移的硬编码数字。
