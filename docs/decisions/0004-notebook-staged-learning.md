# ADR-004：Notebook 分关学习 P0 契约

## 状态与日期

**Accepted**。决定日期为 2026-11-02。本文固定[Notebook 分关学习与实验数据管理实施规格](../notebook-staged-learning-spec.md)（下称「规格」）§3、§6、§7 在 P0 批次的代码契约：配置 schema、持久化对象、状态常量、证据结构与数据库迁移。

本文是**契约文档**，不证明 P1～P8 的业务验收、真实内核执行、MySQL 并发或部署环境通过。实现进度与实测证据记录在 `tasks/notebook-staged-learning-plan.md`。

## 背景

规格要求教师把 Notebook 划分为有序关卡、学生按程序检查逐关推进，并支持失效重验、长训练恢复、选做加分与独立最终评分。落地前必须先固定三类共享契约，否则前端（Studio 编辑/学生进度）、backend-core（API/服务）、kernel-runtime（执行与证据采集）会各自发明字段：

1. 评测配置里 `progression` 的 JSON 结构（教师保存什么、校验什么）。
2. 学习进度、检查尝试、恢复批次、学习反馈的持久化对象与唯一约束（谁去重、谁指向「当前通过」）。
3. 执行证据的 JSON 结构与摘要算法（检查器读什么、什么算证据失效）。

P0 只交付契约与失败用例，不实现 API、Service、Worker 行为。

## 决定

### 1. 配置契约：`LabAssessmentConfig.progression`

`backend/app/schemas/lab_progression.py` 是唯一事实源，全部为 pydantic `StrictModel`（`extra="forbid"`）。`LabAssessmentConfig.progression: LabProgression | None = None`；缺失或 `null` 时走原实验路径，旧实验与旧快照无需迁移。

| 对象 | 字段 | 关键校验 |
| --- | --- | --- |
| `LabProgression` | `schema_version=1`、`mode="linear"`、`stages`（1～30）、`checks`（≤200）、`reference`、`feedback`、`bonus_criteria`、`runtime` | ≥1 必做关；必做关全部排列在选做关之前；stage/check/加分项 ID 唯一；每关 `check_ids` 与本关 `checks` 双向一致；每必做关 ≥1 必做检查；`cell_ids` 跨关不重叠 |
| `LabStage` | `id`、`title`、`cell_ids`、`required`、`check_ids`、`report_cell_ids`、`timeout_seconds` | `cell_ids` 非空且不重复；`report_cell_ids ⊆ cell_ids` |
| `LabStageCheckRule` | `id`、`stage_id`、`cell_id`、`kind`、`required`、`variable`、`minimum`、`maximum`、`expected_value`、`tolerance`、`shape`、`expected_output`、`stdout_mode`、`table_columns`、`minimum_rows`、`maximum_rows`、`expected_dtypes`、`array_kind`、`expected_length`、`expected_unique`、`plot_kind`、`expected_annotations`、`script`、`message_pass`、`message_fail`、`student_hint` | `kind` ∈ `numeric_range / numeric_close / shape / stdout / table / array / plot / python`；按 kind 校验判据自洽（沿用 `LabCellCheck.coherent()` 语义）；`check.cell_id ∈ stage.cell_ids`、`check.stage_id` 必须存在 |
| `LabStageReference` | `status`（`pending/matched/needs_review`）、`cell_map[{stage_id, reference_cell_ids}]`、`candidates[{cell_id, title, similarity}]` | `cell_map.stage_id` 必须存在且不重复；候选 cell 不重复；原始参考 cells 仍用 `reference_cells`，不在此重复定义 |
| `LabFeedbackConfig` | `enabled=False`、`criteria` | 维度 ID 唯一 |
| `LabBonusCriterion` | `id`、`name`、`description`、`stage_id`、`max_score`、`levels` | 必须绑定选做关；`max_score` 总额 ≤100；等级非空时须含 0 分与满分 |
| `LabRuntime` | `timeout_seconds=7200`、`idle_reclaim_seconds=900`、`device="cpu"｜"gpu"`、`environment_version_id` | 受管理员限额约束 |

互斥规则（`LabAssessmentConfig.coherent()`）：

- `progression` 仅允许 `task_type="notebook"`（关卡依赖 Studio 稳定 `cell_id`）。
- `progression` 与旧 `cell_checks` 不可混用：旧检查会重跑前置代码，与「使用本次执行证据」的分关检查冲突。
- `progression` 下不允许 `source="cell"` 的旧评分项。

检查触发块由服务端用 `resolve_trigger_cell_id(stage, code_cell_ids)`（关内按 Notebook 顺序最后一个可执行代码格）计算，不写入配置，避免草稿与发布版本出现两份事实。`cell_ids` 的顺序即 Notebook 顺序。

### 2. 状态机与常量

常量随模型导出，服务层不得写字面量：

| 维度 | 取值 | 载体 |
| --- | --- | --- |
| 学习进度 | `locked / available / in_progress / failed / passed / teacher_confirmed / stale` | `LabStageProgress.status`（`STAGE_PROGRESS_STATUSES`） |
| 检查尝试 | `pending / running / passed / failed / error / superseded` | `LabStageAttempt.status`（`STAGE_ATTEMPT_STATUSES`） |
| 尝试来源 | `auto / manual / teacher` | `LabStageAttempt.source`（`STAGE_ATTEMPT_SOURCES`） |
| 教师决定 | `NULL / confirm / revoke` | `LabStageAttempt.decision` |
| 恢复批次 | `queued / running / succeeded / failed / cancelled` | `LabRecovery.status`（`RECOVERY_STATUSES`） |
| 学习反馈 | `queued / running / ready / failed / stale` | `LabStageFeedback.status`（`STAGE_FEEDBACK_STATUSES`） |
| 运行环境 | `none / ready / restore_required / unavailable` | `LabRecord.runtime_state`（`RUNTIME_STATES`） |
| 任务类型 | `stage_check / stage_feedback` | `LabRun.kind`（`LAB_RUN_STAGE_CHECK / LAB_RUN_STAGE_FEEDBACK`） |

失效语义（规格 §3.4）：前置代码或依赖摘要变化时，当前关及下游 `LabStageProgress.status` 转 `stale`，`passed_attempt_id` 保留为历史依据但不再作为通过凭证；代码/依赖无内容变化的保存只推进 `record_revision`，不失效。`LabRecord.progression_revision` 是进度并发控制版本，涉及进度决定的写请求携带 `expected_progression_revision`。

### 3. 持久化对象与唯一约束

| 对象 / 表 | 职责 | 唯一与去重约束 |
| --- | --- | --- |
| `LabStageAttempt` / `lab_stage_attempts` | 每次检查尝试、输入摘要、证据引用、教师决定；只追加 | `uq_lab_stage_attempt_auto (execution_id, stage_id, input_digest)` 自动检查去重；`uq_lab_stage_attempt_request (actor_id, client_request_id)` 手工请求幂等 |
| `LabStageProgress` / `lab_stage_progress` | 每关当前有效状态与通过依据 | `uq_lab_stage_progress_record_stage (record_id, stage_id)`；`passed_attempt_id` 指向确定的尝试 |
| `LabRecovery` / `lab_recoveries` | 恢复计划、执行游标、取消与终态 | `uq_lab_recovery_request (record_id, client_request_id)`；`uq_lab_recovery_active_record (active_record_id)` 同一记录仅一个活动批次（终态置 NULL） |
| `LabStageFeedback` / `lab_stage_feedback` | AI 学习反馈缓存与过期 | `uq_lab_stage_feedback_digest (record_id, stage_id, input_digest)`；`is_current` 标记每关最新一代 |
| `LabRecord` 扩展 | 进度版本、内核代次、运行状态、活动恢复 | `progression_revision=0`、`kernel_generation=0`、`runtime_state='none'`、`active_recovery_id`（逻辑引用，避免与 `LabRecovery.record_id` 成环） |
| `KernelExecution` 扩展 | 分关上下文与证据 | `stage_id`、`evidence`、`evidence_digest` |
| `LabRun` 扩展 | 任务类型常量，无 DDL | `kind` 为自由字符串，新增 `stage_check / stage_feedback` |

历史结果追加保存：旧结果晚到、教师放行与撤销都新增 `LabStageAttempt` 行，不覆盖已通过依据。「当前通过」的唯一性由 `LabStageProgress` 唯一行表达。

### 4. 执行证据结构

`KernelExecution.evidence`（单次单元格执行、终态写入）：

```json
{
  "schema_version": 1,
  "cell_id": "c2",
  "status": "succeeded | error | timeout | cancelled | kernel_lost",
  "kernel_generation": 0,
  "execution_time_ms": 1234,
  "truncated": false,
  "error_code": null,
  "error_message": null,
  "observations": [
    {"id": "k1", "kind": "numeric_range", "ok": true, "value": 150},
    {"id": "k2", "kind": "python", "ok": false, "error": "……", "error_type": "ValueError"}
  ],
  "recorded_at": "2026-11-02T20:00:00+08:00"
}
```

- `evidence_digest = sha256(canonical JSON)`，规范化方式 `sort_keys=True`、`separators=(",", ":")`。
- 上限：每次关卡结构化证据 1 MiB、文本观察 32 KiB（`KERNEL_EVIDENCE_MAX_BYTES / KERNEL_EVIDENCE_TEXT_LIMIT`）。超限时截断并置 `truncated=true`，依赖完整数据的规则进入证据不足状态，而不是静默通过。
- 证据只由服务端/Worker 写入，API 不接受学生上传的「已通过」结果或证据。
- `evidence` 数据库列可空：给已有 `kernel_executions` 行加 JSON NOT NULL 需要跨 SQLite/MySQL 都不存在的 JSON server default；ORM 侧 `default=dict` 保证新行写入 `{}`，读取方把 `NULL` 视为「无证据」。
- 证据与 `LabStageAttempt.kernel_generation` / `LabRecord.kernel_generation` 绑定：代次不一致即证据作废，需恢复后重新采集。

### 5. 数据库迁移与回滚

- 迁移编号 **`20261102_0002`**，父节点 `20261102_0001`（`backend/alembic/versions/20261102_0002_lab_progression_contract.py`）。
- 纯增量：新建 4 张表、扩展 2 张表；不新增数据回填、不改已有行。历史实验 `progression` 为空，读取路径不变。
- SQLite 与 MySQL 兼容：JSON 列、MySQL `MEDIUMTEXT` 变体、`batch_alter_table` 增删列沿用既有迁移写法；SQLite 历史 `BIGINT` 类型差异不在本迁移处理（由 `migration_stage_support` 的已知清单覆盖）。
- 回滚顺序与创建相反：先删 `lab_stage_progress`（引用 attempts），再删 feedback、attempts、recoveries，最后删扩展列。`downgrade` 不尝试恢复任何业务数据。

## 未采用的方案

| 方案 | 未采用原因 |
| --- | --- |
| 把学生进度/尝试写进 `LabAssessment.config` JSON | 配置随评测版本冻结、只读；进度需要行级唯一约束、并发 CAS 与历史追加，JSON 无法表达 |
| 触发块 `trigger_cell_id` 持久化到配置 | Notebook 单元格类型属于 Studio 版本；双份事实会在草稿/发布/复制教学班时漂移 |
| 单独建 `lab_stage_checks` 表 | 检查规则随发布配置冻结、按版本整体读取；拆表会引入配置与规则两处事务边界，且无在线编辑需求 |
| `LabRecord.active_recovery_id` 建真实外键 | `LabRecovery.record_id` 反向引用同一记录，FK 会成环并让删除/迁移顺序复杂化；沿用 `LabSubmission.current_run_id` 的逻辑引用先例 |
| `KernelExecution.evidence` 建 NOT NULL | JSON 列无法跨 SQLite/MySQL 提供可用的 server default，只能回填或改默认，违反「迁移不改已有数据」；改由 ORM 默认 + 读取侧空值语义处理 |
| 把参考 Notebook 原始 cells 放进 `progression.reference` | 原始参考内容已由 `LabAssessmentConfig.reference_cells` 版本化保存，重复定义会产生两份来源；`reference` 只存配对状态 |
| 用 AI 判断直接控制过关 | 规格 §2.1 明确要求重新确认；首期过关只由程序检查或教师决定驱动 |

## 影响

### 代码边界

- **已交付（P0）**：`backend/app/schemas/lab_progression.py`；`backend/app/schemas/lab.py`（`progression` 字段与互斥校验）；`backend/app/models/lab.py`、`kernel_exec.py`、`models/__init__.py`；迁移 `20261102_0002`；本 ADR；`backend/tests/automated/test_lab_progression_schema.py`。
- **待后端实现（P1～P7）**：`GET /labs/records/{id}/progression` 等接口在 `progression` 缺失时保持原路径；record 详情增加 `progression_enabled: bool`（由响应模型从评测配置推导）；检查、失效、恢复、反馈与最终评分的服务层与 Worker。
- **前端**：`progression` 原样随评测草稿 PUT 保存；检查字段白名单以 `lab_progression.py` 为准，多余字段会被 `422 STAGE_CONFIGURATION_INVALID` 拒绝。

### 兼容性

- 未启用分关的既有实验：配置无 `progression`，模型新列均有默认值或可空，保存/执行/评分路径不受影响。
- 迁移后旧行：`progression_revision=0`、`kernel_generation=0`、`runtime_state='none'`、`evidence IS NULL`。
- 新迁移必须接在 `20261102_0002` 之后，避免出现第二个 head。

### 验证

```bash
cd /home/zxk/Projects/dai-experiment-platform/backend
env -u DAI_DATABASE_URL -u DAI_REDIS_URL DAI_ENV_FILE= DAI_ENVIRONMENT=development \
  DAI_MIGRATION_MODE=disposable DAI_AI_ENABLED=false \
  .venv/bin/python -m pytest -q tests/automated/test_lab_progression_schema.py
.venv/bin/ruff check app/
```

测试覆盖：合法/非法配置（含上限、互斥、引用一致性）、模型与常量导入、迁移 revision 链、隔离 SQLite 上 `upgrade → downgrade → upgrade` 与 ORM 元数据一致性、临时库全链迁移后新 revision 的往返。MySQL 并发与真实内核证据分别由后续批次的专项测试覆盖。

## 相关文档

- 规格：[Notebook 分关学习与实验数据管理实施规格](../notebook-staged-learning-spec.md)
- 既有决策：[ADR-001](0001-administrative-class-course-separation.md)、[ADR-002](0002-teacher-account-delegation.md)、[ADR-003](0003-teacher-teaching-admin-delegation.md)
