# Notebook 分关学习验收证据（QA）

> 对应规格：`docs/notebook-staged-learning-spec.md` §8/§9/§10。
> 负责人：qa（task-6）。本文件只记录实际执行的命令与结果，不替代 lead 的最终交付报告。
> 本文件位于 `backend/tests/` 下，随验收测试一起演进；阶段二结果在文末回填。

## 1. 环境与命令原文

- 仓库：`/home/zxk/Projects/dai-experiment-platform`，分支 `master`，接手基线 `95aa3c5`。
- 后端解释器：`backend/.venv/bin/python`（Python 3.12.13，pytest 9.1.1）。
- 规格 §9.3 后端回归命令（后续阶段复用同一命令）：

```bash
cd /home/zxk/Projects/dai-experiment-platform/backend

env -u DAI_DATABASE_URL -u DAI_REDIS_URL \
  DAI_ENV_FILE= \
  DAI_ENVIRONMENT=development \
  DAI_MIGRATION_MODE=disposable \
  DAI_AI_ENABLED=false \
  .venv/bin/python -m pytest -q \
  tests/automated/test_lab_cell_checks.py \
  tests/automated/test_lab_cell_api.py \
  tests/automated/test_lab_processing.py \
  tests/automated/test_lab_grading.py \
  tests/automated/test_lab_workspace_kernel.py \
  tests/automated/test_lab_data_service.py \
  tests/automated/test_studio.py \
  tests/automated/test_kernel_runner.py \
  tests/automated/test_kernel_execution_api.py \
  tests/automated/test_kernel_async_queue.py

.venv/bin/ruff check app/
```

- 前端回归命令（阶段二执行）：`cd frontend && npm run check`。
- 新增验收测试命令：

```bash
cd /home/zxk/Projects/dai-experiment-platform/backend

env -u DAI_DATABASE_URL -u DAI_REDIS_URL \
  DAI_ENV_FILE= \
  DAI_ENVIRONMENT=development \
  DAI_MIGRATION_MODE=disposable \
  DAI_AI_ENABLED=false \
  .venv/bin/python -m pytest -q -rs \
  tests/automated/test_notebook_staged_acceptance.py \
  tests/automated/test_notebook_staged_mysql.py
```

- MySQL 专项（阶段二/CI，规格 §9.2）：在专用空库环境变量存在时执行；未设置时用例按既有约定 skip：

```bash
DAI_TEST_LAB_LOCK_MYSQL_URL='mysql+pymysql://.../dai_lab_lock_verify' \
  .venv/bin/python -m pytest -q tests/automated/test_notebook_staged_mysql.py
```

## 2. 实施前基线（规格 §9.3 后端，2026-11-02 20:25–20:27 CST）

在实施合并前、工作树只有 Lead 预先注册的路由桩（`backend/app/api/lab_progression.py`、
`lab_notebook_datasets.py`、`api/__init__.py`）时执行。

| 项目 | 结果 |
|---|---|
| pytest 上述 10 个文件 | **200 passed, 0 failed, 0 skipped**, 306 warnings, 102.30s, exit 0 |
| `.venv/bin/ruff check app/` | **All checks passed!**, exit 0 |

结论：接手基线绿；后续任何失败可归因于本轮实施改动，而不是既有测试噪声。

## 3. 验收资产（阶段一交付）

### 3.1 附件夹具

`backend/tests/fixtures/notebook_staged/`（只读副本 + 来源/用途说明 + 完整性清单）：

| 文件 | SHA-256 | 说明 |
|---|---|---|
| `实验二 数据降维与Kmeans聚类实践.ipynb` | `840c96bab2ebe30264f04bc2c03a4f9420ae7b9303606fb8c635b40072473e29` | 学生版 24 cells（含 `答：` 作答格与旧相对路径 `./iris.csv`） |
| `实验二 数据降维与Kmeans聚类实践 - 代码参考.ipynb` | `750a27f88032ce00084efb9dbc0156126a383d76c55eeb92ff1f33ee83b6eaa1` | 参考解答版 28 cells（拓展任务拆分） |
| `iris.csv` | `753b2c2aedcef161282d5175430b5841e91a01539622e799c562aa4d8febad02` | 150 行 × 5 列，`species` 0/1/2 |
| `README.md` / `manifest.json` | — | 来源目录、用途、不可修改约定、§8.2 五关映射 |

来源目录：`/home/zxk/文档/xwechat_files/wxid_dzbdwq7kn9ad22_c8c3/msg/file/2026-10/`；
复制方式 `cp -p` 后与源文件 `cmp` 一致，源文件未修改。

### 3.2 测试文件

| 文件 | 内容 |
|---|---|
| `backend/tests/automated/test_notebook_staged_acceptance.py` | A01–A14、A19、A21–A24、A26–A28、A31–A32 逐条验收；真实 API 客户端 + 真实 DB，仅替换 Docker 执行边界（`kernel_test_support.kernel_runtime`）；未实施端点按目标端点 skip。 |
| `backend/tests/automated/test_notebook_staged_mysql.py` | A05/A09/A14/A16 MySQL 专项；沿用 `DAI_TEST_LAB_LOCK_MYSQL_URL` + 专用空库 `dai_lab_lock_verify` 约定，非 MySQL/库名不符/库非空即 fail。 |

## 4. 阶段一执行结果（2026-11-02 20:43 CST，实施中快照；最新结果见 §6.6）

| 套件 | 结果 |
|---|---|
| `test_notebook_staged_acceptance.py` | **3 passed, 23 skipped** |
| `test_notebook_staged_mysql.py` | **4 skipped**（未提供 `DAI_TEST_LAB_LOCK_MYSQL_URL`） |

已通过（不依赖待实施路由）：

- `test_fixture_attachments_match_manifest_and_are_readable`：附件只读副本、中文文件名
  pathlib 读取、SHA-256 与 manifest 一致、§4.2 稳定 cell_id 配对样本（23 个共同 ID、
  `c069e1fd` 作答格差异）。
- `test_a31_migration_upgrade_from_current_head_has_no_metadata_drift`：
  `20261102_0001 → head` Alembic 升级、`compare_metadata` 无漂移、旧行保留、
  `lab_stage_progress/lab_stage_attempts/lab_recoveries/lab_stage_feedback` 存在、
  `PRAGMA foreign_key_check` 为空。
- `test_a32_existing_non_progression_lab_paths_keep_working`：非分关实验的保存 →
  旧单格检查（真实队列 + 真实检查器，仅替换 Docker 训练边界）→ 学生投影隐私过滤 →
  overview 回归通过。

跳过项（全部因目标端点未注册，实施合并后自动解除；`pytest -rs` 已逐条记录）：

| 编号 | 跳过原因（阶段一快照） | 责任 workstream |
|---|---|---|
| A01–A14、A19 | `GET /api/v1/labs/records/{ident}/progression` 等分关路由未注册（`app/api/lab_progression.py` 仍为桩） | backend-core |
| A21 | 同上 + `POST .../stages/{stage_id}/decisions`、`GET .../attempts` 未注册 | backend-core |
| A22–A24 | 同上（A24 另需 data-pipeline 的选做加分评估函数） | backend-core / data-pipeline |
| A26 | 发布校验路由存在，但 §4.5 数据/附件路径冲突校验未实现（能力探测 skip） | data-pipeline + backend-core |
| A27、A28-数据下载 | `/labs/notebook-datasets` 路由未注册（`app/api/lab_notebook_datasets.py` 仍为桩） | data-pipeline |
| A28 学生投影 | 分关进度路由未注册 | backend-core |
| A05/A09/A14/A16（MySQL） | 未提供 `DAI_TEST_LAB_LOCK_MYSQL_URL`；本地无 MySQL 服务，按既有 CI 约定 skip | QA/CI 环境 |

> 说明：A31/A32 与夹具完整性用例在实施过程中即可运行，已作为阶段性证据通过。

## 5. 验收矩阵映射（A 编号 → 用例）

| 编号 | 用例 | 阶段一状态 |
|---|---|---|
| A01 | `test_a01_locked_stage_save_execute_and_check_are_rejected` | skip（路由待实施） |
| A02 | `test_a02_legacy_cell_check_and_all_cells_entry_respect_stage_lock` | skip（路由待实施） |
| A03 | `test_a03_auto_check_finishes_after_last_cell_without_polling` | skip（路由待实施） |
| A04 | `test_a04_duplicate_requests_return_same_logical_task` | skip（路由待实施） |
| A05 | `test_a05_execution_active_then_other_tab_save_gets_clear_conflict`；MySQL `test_a05_concurrent_tab_saves_only_one_wins` | skip（路由/MySQL 环境） |
| A06 | `test_a06_editing_passed_upstream_code_invalidates_downstream_but_keeps_answer` | skip（路由待实施） |
| A07 | `test_a07_reexecuting_upstream_code_invalidates_downstream_evidence` | skip（路由待实施） |
| A08 | `test_a08_identical_save_keeps_results_and_answer_edit_is_scoped` | skip（路由待实施） |
| A09 | `test_a09_late_stage_check_result_is_history_only`；MySQL `test_a09_late_check_result_after_new_modification_stays_history_only` | skip（路由/服务待实施） |
| A10 | `test_a10_other_requests_outputs_are_not_attributed_to_current_execution`（runner 消息关联单元证据在 kernel-runtime 套件） | skip（路由待实施） |
| A11 | `test_a11_printed_fake_pass_json_never_controls_progress` | skip（路由待实施） |
| A12 | `test_a12_private_check_error_or_missing_evidence_is_visible_and_retryable` | skip（路由待实施） |
| A13 | `test_a13_ai_feedback_failure_never_blocks_program_unlock` | skip（路由待实施） |
| A14 | `test_a14_cross_tab_edit_during_execution_returns_operation_lock`；MySQL `test_a14_edit_during_active_execution_is_rejected_by_operation_lock` | skip（路由/MySQL 环境） |
| A16 | MySQL `test_a16_stale_worker_result_is_fenced_by_lease` | skip（MySQL 环境） |
| A19 | `test_a19_refresh_resumes_active_task_and_execution_count_is_verifiable` | skip（路由待实施） |
| A21 | `test_a21_teacher_manual_release_and_revoke_are_auditable` | skip（路由待实施） |
| A22 | `test_a22_completion_after_offering_change_is_authorization_rechecked` | skip（路由待实施） |
| A23 | `test_a23_publishing_new_version_keeps_old_and_new_students_on_bound_versions` | skip（路由待实施） |
| A24 | `test_a24_optional_stage_failure_does_not_reduce_required_score` | skip（评分函数待实施） |
| A26 | `test_a26_data_and_attachment_path_conflict_is_detected_at_publish` | skip（能力未实施） |
| A27 | `test_a27_malicious_zip_and_object_numpy_are_rejected_in_validation` | skip（路由待实施） |
| A28 | `test_a28a_student_projection_hides_private_checks_and_reference_answers`、`test_a28b_dataset_download_permissions_follow_binding_and_ownership` | skip（路由待实施） |
| A31 | `test_a31_migration_upgrade_from_current_head_has_no_metadata_drift` | **passed** |
| A32 | `test_a32_existing_non_progression_lab_paths_keep_working` | **passed** |

A15–A18、A20、A25、A29–A30 不在 QA 本任务覆盖清单（由 kernel-runtime / backend-core /
frontend 的专项测试与真实环境专项覆盖）。

## 6. 待实现端点 → A 编号解锁清单（一页）

> 用法：实施合并后按本表逐行勾掉；每行给出**目标端点/依赖**、**解锁的验收用例**。
> 状态快照 2026-11-02 20:50：`lab_notebook_datasets.py` 已落盘有真实路由；
> `lab_progression.py` 仍是空桩；`lab_grading.py` 正在改（选做加分未合并）。

### 6.1 分关进度 API（owner: backend-core，`backend/app/api/lab_progression.py`）

| 目标端点 | 解锁 A/用例 | 前置服务 |
|---|---|---|
| `GET /api/v1/labs/records/{ident}/progression` | A01 A02 A03 A05 A06 A07 A08 A09 A10 A11 A13 A14 A19 A22 A23 A24(部分) A28a；`test_a01…a28a` | `lab_progression_service.py`（公开进度读模型/权限） |
| `GET /api/v1/labs/records/{ident}/stages/{stage_id}/attempts` | A04 A09 A12 A21；`test_a04/a09/a12/a21` | 同左 |
| `POST /api/v1/labs/records/{ident}/stages/{stage_id}/checks` | A01 A04 A12；`test_a01/a04/a12` | 检查重试（有效证据判定） |
| `POST /api/v1/labs/records/{ident}/stages/{stage_id}/decisions` | A21；`test_a21` | 教师确认/撤销（审计、下游重算） |
| `POST /api/v1/labs/records/{ident}/recoveries` | （A20，非 QA 清单） | `lab_recovery_service.py` |
| `POST /api/v1/labs/records/{ident}/recoveries/{recovery_id}/cancel` | （A20，非 QA 清单） | 同上 |

### 6.2 旧入口分关权限（owner: backend-core，`app/api/labs.py` / `app/api/experiments.py`）

| 目标行为 | 解锁 A/用例 | 前置 |
|---|---|---|
| 旧单格检查/`all_cells` 入口统一关卡权限（403 `STAGE_LOCKED`） | A01 A02；`test_a01/a02` | 关卡权限判断服务 |
| 保存/执行入口加操作锁与版本校验（409 `NOTEBOOK_OPERATION_ACTIVE`/`RECORD_REVISION_CONFLICT`） | A01 A05 A14；`test_a01/a05/a14` + MySQL `test_a05/a14` | `LabRecord.progression_revision` 已落盘 |

### 6.3 执行证据与检查管线（owner: kernel-runtime + backend-core）

| 目标行为 | 解锁 A/用例 | 前置 |
|---|---|---|
| worker 把 manager 结果写 `KernelExecution.evidence/evidence_digest`（runner observations） | A03 A06 A07 A08 A10 A11 A19 A22；`test_a03/a06/a07/a08/a10/a11/a19/a22` | `kernel_queue.py` 证据落库（当前未改）；`kernel_exec.py` 契约已落盘 |
| 执行完成后自动创建 `stage_check` LabRun（去重/锁） | A03 A06 A07 A08 A09 A11 A12 A13 A19 A22 | `lab_processing.py` stage_check 分支（当前未改） |
| stage_check 判定并原子更新 `LabStageProgress`/`LabStageAttempt` | A03 A06 A07 A08 A09 A12 A13 A19 A22 | `lab_stage_check_service.py`（未落盘） |
| 迟到结果只写历史、当前进度不动 | A09；MySQL `test_a09` | 同上（input_digest/progression_revision 栅栏） |
| 教师换任/归档完成回调重查授权 | A22；`test_a22` | 完成回调权限复核 |

### 6.4 评分与发布校验（owner: data-pipeline + backend-core）

| 目标行为 | 解锁 A/用例 | 前置 |
|---|---|---|
| `lab_grading.py` 选做加分评估（`bonus_criteria`、`min(100, required+bonus)`、Decimal） | A24；`test_a24` | `lab_grading.py` 合并（当前修改中） |
| 正式提交闸门：必做关有效通过/操作结束 | A24（部分）；`test_a24` | `lab_submission_service.py` 分关闸门 |
| §4.5 数据/附件路径冲突发布校验 | A26；`test_a26` | 数据清单（`notebook_manifest` 已落盘）+ 发布校验 |

### 6.5 Notebook 数据集 API（owner: data-pipeline，`app/api/lab_notebook_datasets.py`）

2026-11-02 20:50 已落盘真实路由（`POST/GET /labs/notebook-datasets`、
`GET /{id}`、`GET /{id}/files/{file_id}`、`POST /{id}/preview`）：

| 目标端点 | 解锁 A/用例 | 备注 |
|---|---|---|
| `POST /api/v1/labs/notebook-datasets` | A27；`test_a27` | 上传校验（恶意 ZIP/对象 NPY）→ 422 `LAB_INVALID_DATASET` |
| `GET /api/v1/labs/notebook-datasets[/{id}]` | A28b；`test_a28b` | 学生 403；教师 200 |
| `GET /api/v1/labs/notebook-datasets/{id}/files/{file_id}` | A28 数据下载权限（test_a28b 后续补齐正例） | 需 `LabAssessment.config.dataset_id` 绑定 |
| `POST /api/v1/labs/notebook-datasets/{id}/preview` | A28 预览权限（待补） | 对象 NPY 安全读取 |

### 6.6 自动解锁预跑（2026-11-02 21:15 CST，实施进行中）

命令：`pytest -v tests/automated/test_notebook_staged_acceptance.py
tests/automated/test_notebook_staged_mysql.py --tb=line`（env 同 §1）。

结果：**26 passed / 0 failed / 4 skipped**（MySQL 未提供隔离库 URL，按约定 skip）。
（首轮预跑为 25 passed / 1 failed；唯一失败 A23 经排查是用例 setup 错误——发布只更新了当前 offering 的 delivery，而新学生记录建在另一 offering——修正后通过，非后端缺陷。）

| 编号 | 状态 | 说明 |
|---|---|---|
| 夹具完整性 | passed | 只读副本 / 中文名 / SHA-256 / manifest |
| A01 A02 A03 A04 A05 A06 A07 A08 A09 A10 A11 A12 A13 A14 A19 | passed | 分关路由 + 自动检查 + 失效 + 幂等 + 操作锁已接线 |
| A21 A22 | passed | 教师放行/撤销审计、授课变更完成回调授权复核 |
| A23 | passed（setup 修正后） | 原失败是**用例 setup 问题**：发布时只更新了 staged.offering_id，而新学生记录创建在 other_offering_id，故仍绑定旧版本。修正为更新本实验全部 offering 的 delivery 后，新旧学生分别绑定 v1/v2，通过；非后端缺陷 |
| A24 | passed | `evaluate_bonus_criteria` + `compose_grade_totals`：未勾选/失败加分 0，必做分独立；98+5 封顶 100 |
| A26 | passed | Setup 修正为真实上传 Iris 数据集（worker 校验 ready）+ Studio 附件同名 `iris.csv` + 真实 PUT 草稿；发布返回 422 `STAGE_CONFIGURATION_INVALID`（路径冲突） |
| A27 | passed | 恶意 ZIP（`../`、重复路径）与对象 NPY 上传均被 422 `LAB_INVALID_DATASET` 拒绝 |
| A28a A28b | passed | 学生投影不泄露 reference/expected_value/script；数据集列表/详情学生 403、教师 200 |
| A31 A32 | passed | 迁移 head 无漂移 + 新表齐全；非分关旧路径回归 |
| MySQL A05 A14 A16 A09 | skipped | 本地无 MySQL；未提供 `DAI_TEST_LAB_LOCK_MYSQL_URL`，按既有约定 CI 执行 |

> 注：本轮预跑为实施中快照，实施仍在持续落盘；阶段二（lead 通知后）会重新全量执行并回填 §7。

## 7. 阶段二：P8 全量回归（2026-11-02 21:24–21:5x CST）

> 说明：所有命令均在 `backend/` 下以规格 §9.3 的隔离 env 前缀执行：
> `env -u DAI_DATABASE_URL -u DAI_REDIS_URL DAI_ENV_FILE= DAI_ENVIRONMENT=development
> DAI_MIGRATION_MODE=disposable DAI_AI_ENABLED=false`。

### 7.1 分项测试结果（逐套件）

| 套件 | 归属 | 结果 | 耗时 |
|---|---|---|---|
| `tests/automated/test_notebook_staged_acceptance.py` | QA（本任务） | **26 passed, 0 failed** | 32.63s（最终复跑） |
| `tests/automated/test_notebook_staged_mysql.py` | QA（本任务） | **4 skipped**（无 `DAI_TEST_LAB_LOCK_MYSQL_URL`；见 §7.5） | 0.51s |
| `tests/automated/test_lab_stage_progression.py` | backend-core | 12 passed | 3.35s |
| `tests/automated/test_lab_stage_api.py` | backend-core | 14 passed | 8.57s |
| `tests/automated/test_lab_reference_service.py` | architect | 44 passed | 0.69s |
| `tests/automated/test_lab_progression_schema.py` | architect | 56 passed | 6.18s |
| `tests/automated/test_kernel_gpu_lease.py` | kernel-runtime | 16 passed | 0.75s |
| `tests/automated/test_lab_notebook_data.py` | data-pipeline | 17 passed | 6.09s |
| `tests/automated/test_lab_bonus_grading.py` | data-pipeline | 16 passed | 0.73s |
| `tests/automated/test_lab_migration.py` | architect（task-8 修复） | 1 passed | 5.72s |
| **新增/相关套件合计** | — | **202 passed, 0 failed, 4 skipped** | ≈93s |

无失败项，无需归因到 workstream。

### 7.2 规格 §9.3 基础回归（后端 10 文件）

```bash
cd /home/zxk/Projects/dai-experiment-platform/backend

env -u DAI_DATABASE_URL -u DAI_REDIS_URL \
  DAI_ENV_FILE= \
  DAI_ENVIRONMENT=development \
  DAI_MIGRATION_MODE=disposable \
  DAI_AI_ENABLED=false \
  .venv/bin/python -m pytest -q \
  tests/automated/test_lab_cell_checks.py \
  tests/automated/test_lab_cell_api.py \
  tests/automated/test_lab_processing.py \
  tests/automated/test_lab_grading.py \
  tests/automated/test_lab_workspace_kernel.py \
  tests/automated/test_lab_data_service.py \
  tests/automated/test_studio.py \
  tests/automated/test_kernel_runner.py \
  tests/automated/test_kernel_execution_api.py \
  tests/automated/test_kernel_async_queue.py
```

结果：**232 passed, 0 failed, 0 skipped**, 315 warnings, **122.28s**, exit 0。
（实施前基线为 200 passed；+32 来自本轮 kernel/lab 测试新增，无回归失败。）

> 并发噪声说明：首次最终回归与新增套件并行执行时曾出现
> `test_kernel_runner.py::test_execute_reports_cancel_unconfirmed_when_interrupt_cannot_be_sent`
> 1 例失败（231 passed / 1 failed）。该用例依赖线程/超时时序，单独复跑通过；
> 停止并行负载后整组复跑 **232 passed / 0 failed**，确认是测试进程 CPU 竞争造成的
> flaky，不是代码回归。最终计数以单进程复跑为准。

| 检查 | 结果 |
|---|---|
| `.venv/bin/ruff check app/` | **All checks passed!**, exit 0 |
| `git diff --check` | 无输出，exit 0（tracked 变更无空白错误） |

### 7.3 前端回归

`cd frontend && npm run check`（= `npm run lint && npm test && npm run build`）

| 项目 | 结果 |
|---|---|
| eslint（`eslint src e2e`） | 通过（`npm run check` 首步成功，exit 0） |
| vitest（`vitest run`） | **167 test files / 1594 tests 全部通过** |
| vite build | 通过（`✓ built in 3.46s`） |
| 整体 | `npm run check` exit 0（2026-11-02 21:38 CST，task-11 收口后复跑） |

非致命告警：`CodeViewer CodeMirror load failed ... [vitest] There was an error when mocking a module`——为既有组件测试的 mock 提示，用例全部通过，无构建/lint 失败。

### 7.3.1 真实 Docker 内核验收（QA 独立复跑，2026-11-02 21:42–21:46 CST）

为独立验证 P2/P5 的真实执行证据（不依赖 kernel-runtime 自测结论），QA 使用 Lead 记录的
派生镜像与本机 Redis 复跑 opt-in 真实 Docker 套件：

```bash
cd backend
DAI_RUN_DOCKER_SMOKE=1 \
  DAI_KERNEL_IMAGE=dai-kernel-python:staged-local \
  DAI_REDIS_URL=redis://127.0.0.1:6379/0 \
  env -u DAI_DATABASE_URL -u DAI_ENV_FILE DAI_ENVIRONMENT=development \
      DAI_MIGRATION_MODE=disposable DAI_AI_ENABLED=false \
  .venv/bin/python -m pytest -q \
      tests/automated/test_kernel_runner_real_docker.py \
      tests/automated/test_kernel_docker_smoke.py \
      tests/automated/test_kernel_async_docker_smoke.py
```

结果：**11 passed, 0 failed, 0 skipped**, 239.23s, exit 0。

| 覆盖点 | 证据 |
|---|---|
| 同一持久内核变量连续（x=40 → 42） | `test_kernel_runner_real_docker.py` |
| 六种 observations（numeric/shape/table/array/plot/stdout）真实采集 | 同上 |
| 35s 静默长格不丢输出（原 30s IOPub bug 回归） | 同上（A15 真实证据） |
| 5s 统一截止 → timeout 且保留内核/变量 | 同上 |
| A17 interrupt 取消路径 | 同上 |
| `/course` 只读 + `/work` 可写挂载 | 同上（P1/P2） |
| 既有冒烟：网络/只读根/限额、超时只中断当前格、70s 执行锁续期、无响应重建、空闲回收保护 | `test_kernel_docker_smoke.py` + `test_kernel_async_docker_smoke.py` |

镜像 digest 见 `tasks/notebook-staged-learning-plan.md` §4.2
（`sha256:781b330fca90a4bc2f9c9e2678d708bd0166a4e74b1de59c29888fadd1751ded`）；
`>1800s` 长训练仍为待验收专项。

### 7.4 验收矩阵逐项结论

QA 覆盖范围（规格 §9.1，本任务清单）：A01–A14、A19、A21–A24、A26–A28、A31–A32。

| 编号 | 场景 | 结论 | 证据 |
|---|---|---|---|
| A01 | 锁定关卡保存/执行/检查被拒 | **通过** | `test_a01…` 403 `STAGE_LOCKED`，无版本写入 |
| A02 | 旧 cell check / all_cells 旁路受同一关卡规则约束 | **通过** | `test_a02…` 403 `STAGE_LOCKED` |
| A03 | 运行最后代码格后关页 → 自动检查完成 | **通过** | `test_a03…` 服务端完成 stage_check，重入可见 passed、下一关开放 |
| A04 | 重复请求幂等 | **通过** | `test_a04…` 同一 attempt id，DB 仅 1 行 |
| A05 | 多标签页并发保存/运行 | **通过（API 层）**；MySQL 专项待 CI | `test_a05…` 409 `NOTEBOOK_OPERATION_ACTIVE`；`test_notebook_staged_mysql.py::test_a05…` skip（§7.5） |
| A06 | 修改已通过前置代码 → 下游失效、作答保留 | **通过** | `test_a06…` 状态 stale + 记录内容保留 |
| A07 | 相同代码重跑新结果 → 下游旧证据失效 | **通过** | `test_a07…` 下游 stale/locked |
| A08 | 保存相同内容/修改分析回答精确处理 | **通过** | `test_a08…` 相同内容保持 passed；改报告格不失效程序结果 |
| A09 | 旧检查晚到 → 历史可查、当前状态正确 | **通过（API 层）**；MySQL 迟到写回专项待 CI | `test_a09…`；MySQL `test_a09…` skip（§7.5） |
| A10 | 其他请求输出/idle 不串写当前执行 | **通过** | `test_a10…` 两条 KernelExecution 输出/证据互不串写；runner 消息关联单元由 `test_kernel_runner.py` 覆盖 |
| A11 | 伪造通过 JSON 不控制进度 | **通过** | `test_a11…` 观察值不满足 → failed，下一关仍 locked |
| A12 | 私有检查脚本报错/证据不足可恢复 | **通过** | `test_a12…` 未通过且学生投影不泄露私有脚本，可重试 |
| A13 | AI 反馈超时不影响程序过关 | **通过** | `test_a13…` feedback failed 后关卡仍 passed、下一关开放 |
| A14 | 执行期间跨标签页修改 → 操作锁冲突 | **通过（API 层）**；MySQL 专项待 CI | `test_a14…` 409 `NOTEBOOK_OPERATION_ACTIVE` |
| A19 | 网页刷新接续原任务、执行次数可核对 | **通过** | `test_a19…` 刷新两次同一 execution id，DB 仅 1 条执行 |
| A21 | 教师人工放行及撤销 | **通过** | `test_a21…` 权限/原因/版本校验；confirm→teacher_confirmed，revoke→下游 locked，历史含两条决定与原因 |
| A22 | 教师换任/归档后完成回调重查授权 | **通过** | `test_a22…` 归档后完成回调不写入 passed 状态 |
| A23 | 发布新版本 → 新旧学生各自绑定版本 | **通过** | `test_a23…` 旧记录 v1、新记录 v2，旧学生不自动迁移 |
| A24 | 选做失败/未勾选不影响必做评分 | **通过** | `test_a24…` 真实 `evaluate_bonus_criteria`/`compose_grade_totals`：未勾选/失败加分 0、必做分独立；98+5→封顶 100 |
| A26 | 数据/附件路径冲突发布校验 | **通过** | `test_a26…` 真实上传 Iris→worker ready→Studio 附件同名 `iris.csv`→PUT 草稿→publish 422 `STAGE_CONFIGURATION_INVALID`（路径冲突） |
| A27 | 恶意/超限 ZIP、对象 NumPy 拒绝 | **通过** | `test_a27…` `../` 穿越、重复路径、对象 NPY 均 422 `LAB_INVALID_DATASET`；NPY 分支在无 numpy 环境由 data-pipeline `test_lab_notebook_data.py` 用标准库构造 `|O` 头覆盖 |
| A28 | 学生仅见公开数据，不泄露参考/私有资源 | **通过** | `test_a28a…` 学生投影无 reference/expected_value/script/check_script；`test_a28b…` 数据集列表/详情学生 403、教师 200 |
| A31 | 迁移 head 升级无漂移、新旧实验可读 | **通过** | `test_a31…` `20261102_0001→head` 升级、`compare_metadata` 无漂移、新 4 表存在、旧行保留、FK check 空 |
| A32 | 非分关旧实验回归 | **通过** | `test_a32…` 保存→旧单格检查（真实队列/检查器，仅替换 Docker 训练边界）→隐私过滤→overview |

非 QA 直接覆盖项（规格 §9.1 中由其他 workstream/专项覆盖，QA 引用证据）：

| 编号 | 场景 | 本轮证据 |
|---|---|---|
| A15 | 长时间无输出保持运行 | **通过（≥30s 真实 Docker，QA 独立复跑 11 passed）**：`test_kernel_runner_real_docker.py` 35s 静默后 print 成功；统一 deadline/timeout 单元用例通过。>1800s 专项未执行（时间/环境成本）→ **长训练专项待验收** |
| A16 | Worker 租约丢失旧结果受限 | MySQL 专项 `test_a16…` 本地 skip（无隔离库 URL）→ **待 CI 执行**；租约 fencing 逻辑由 `test_lab_workspace_kernel.py`/`test_kernel_gpu_lease.py` 单元覆盖并通过；MySQL A09 旧结果写回同样待 CI |
| A17 | 取消长任务确认停止后解除锁/释放资源 | **通过（真实 Docker interrupt 取消，QA 独立复跑 11 passed）**：`test_kernel_runner_real_docker.py` A17 interrupt 用例 passed；另 `test_kernel_execution_api.py::test_cancel_queued_and_terminal_is_idempotent`、`test_kernel_runner.py::test_runner_reports_cancelled_for_interrupt_without_timeout`、`test_lab_stage_api.py::test_recovery_create_and_cancel` 通过 |
| A18 | 无法确认容器停止时保留资源/待恢复 | `test_lab_workspace_kernel.py::test_failed_stop_retains_lease_and_successful_retry_releases` 通过（§9.3 套件内）；真实容器停止失败场景未构造（涉及 Docker daemon 故障注入）→ **专项待验收** |
| A20 | 内核回收后历史保留、提示恢复、逐格重跑遇错停止 | `test_lab_stage_progression.py::test_recovery_plan_targets_first_incomplete_stage`、`test_lab_stage_api.py::test_recovery_create_and_cancel` 通过；内核丢失重建语义由 `test_kernel_docker_smoke.py` 无响应重建用例（真实 Docker）覆盖；完整“逐格重跑遇错停止”浏览器流程 → **待浏览器专项** |
| A25 | AI 正式评分异常进入复核 | AI 服务未启用（`DAI_AI_ENABLED=false`）；既有 AI 评分回归套件本轮未纳入 §9.3 命令；P7 选做异常路径由 `test_lab_bonus_grading.py` 覆盖 → **待真实 AI 服务验收** |
| A29 | 多内核占满资源时检查器仍有配额 | `test_kernel_gpu_lease.py::test_checker_quota_survives_full_interactive_kernel_capacity` 通过 |
| A30 | GPU 能力/排队/释放 | `test_kernel_gpu_lease.py` 16 passed（fake settings 单测）；**实机 GPU 待管理员验证**（§10.2 允许待验收） |

### 7.5 未覆盖项、跳过原因与待验收

| 项 | 状态/原因 | 执行条件 |
|---|---|---|
| MySQL 专项 A05/A09/A14/A16（`test_notebook_staged_mysql.py`） | **skip**：本机无 MySQL 服务，未提供 `DAI_TEST_LAB_LOCK_MYSQL_URL`；沿用既有专用空库 `dai_lab_lock_verify` 约定（非空/非 MySQL 直接 fail） | 设置 `DAI_TEST_LAB_LOCK_MYSQL_URL` 后执行 §1 中的 MySQL 命令 |
| 真实 Docker 内核证据（变量连续、observations、长时、取消/恢复） | **通过（QA 独立复跑，见 §7.3.1）**；kernel-runtime 专项记录于 `tasks/notebook-staged-learning-plan.md` §4.2（6 + 5 passed，镜像 digest `sha256:781b330f…`） | `DAI_RUN_DOCKER_SMOKE=1 DAI_KERNEL_IMAGE=dai-kernel-python:staged-local DAI_REDIS_URL=redis://127.0.0.1:6379/0` |
| >1800 秒真实长训练 | **未执行**：时间与专用环境成本 | 独立专项环境，规格 §9.2 |
| 真实 AI 服务（备课/学习反馈/正式评分） | **待验收**：`DAI_AI_ENABLED=false` 下只验证结构化/降级路径 | 配置 AI 服务后执行 AI 专项 |
| GPU 实机 | **待验收**：仅 fake settings 单测 | 管理员完成 GPU 环境验证后开放 |
| 浏览器角色流程（教师备课→学生逐关→刷新接续） | 未在本轮执行（需要可丢弃环境与专用账号）；前端 vitest 覆盖组件/状态机 | 专用可丢弃环境 |
| 部署/代理/容量 | 未在本轮执行 | 部署验收环境 |

### 7.6 综合结论（QA 视角）

- **代码与本地业务验收：通过。** 规格 §9.3 后端回归 228 passed / 0 failed；QA 验收矩阵 26 passed / 0 failed（不含 MySQL 环境专项）；各 workstream 新增套件 202 passed / 0 failed / 4 skipped（仅 MySQL 环境）。
- 规格 §9.1 中 QA 直接负责的 A01–A14、A19、A21–A24、A26–A28、A31–A32 全部通过；A16 的 MySQL 旧结果写回专项因本地无隔离库暂跳过，需 CI 环境执行。
- 真实 Docker 内核证据已由 QA 独立复跑确认：**11 passed**（变量连续、六类 observations、35s 静默、超时保留、取消、/course 只读挂载，见 §7.3.1）。
- 仍按 §10.2 标为**待验收**：>1800s 长训练专项、A25 真实 AI 服务、A30 GPU 实机、浏览器角色流程、部署/代理/容量；准备条件与命令见 §7.5。
- 本轮实施未发现需要回退的回归失败；`git diff --check` 与 `ruff check app/` 干净。
