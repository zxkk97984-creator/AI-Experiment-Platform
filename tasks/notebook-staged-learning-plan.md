# Notebook 分关学习实施计划与进度

> 对应规格：`docs/notebook-staged-learning-spec.md`（唯一验收依据）。
> 接手基线：`master` @ `95aa3c5`，迁移 head `20261102_0001`，工作树干净。
> 本文件记录批次进度、实际命令、测试结果和待验收项，由 Lead 持续更新。

## 1. 团队与写入边界

| 成员 | 职责 | 写入范围 |
|---|---|---|
| Lead | 规格/计划落盘、路由桩、接口集成、迁移与回归、最终报告 | `docs/notebook-staged-learning-spec.md`、`tasks/`、`backend/app/api/__init__.py`、集成修复 |
| architect | progression 契约、模型、迁移、ADR-004、schema 单测 | `backend/app/models/lab.py`、`kernel_exec.py`、`models/__init__.py`、`schemas/lab_progression.py`、`schemas/lab.py`、`backend/alembic/versions/`、`docs/decisions/0004-*.md`、`tests/automated/test_lab_progression_schema.py` |
| backend-core | 进度/检查/恢复服务与 API、提交闸门、失效规则 | `backend/app/services/lab_progression*.py`、`lab_stage_check*.py`、`lab_recovery*.py`、`lab_cell_checks.py`、`lab_processing.py`、`lab_submission_service.py`、`backend/app/api/lab_progression.py`、`api/experiments.py`、`worker/lab_worker.py`、`tests/automated/test_lab_stage_*.py` |
| kernel-runtime | runner 消息关联/截止时间/证据、GPU 持久内核、租约 | `backend/docker/kernel/kernel_runner.py`、`kernel_manager.py`、`kernel_queue.py`、`lab_resources.py`、`lab_runtime.py`、`lab_workspace.py`、`worker/kernel_worker.py`、`tests/automated/test_kernel_*.py` |
| data-pipeline | Notebook 数据上传/校验/挂载、选做加分评分 | `backend/app/services/lab_data_service.py`、`lab_archive.py`、`lab_image_validation.py`、`lab_grading.py`、`backend/app/api/lab_notebook_datasets.py`、`tests/automated/test_lab_notebook_data.py` |
| frontend | Studio 分关编辑、学生分关学习 UI、接口客户端 | `frontend/src/**` |
| qa | 验收矩阵测试、MySQL/并发、回归证据 | `backend/tests/automated/test_notebook_staged_*.py` |

共享文件约定：`backend/app/api/__init__.py` 只由 Lead 修改；新路由由 Lead 预先注册桩模块，成员只填充自己的路由文件。`backend/app/schemas/lab.py` 的 `LabAssessmentConfig.progression` 字段由 architect 添加，其他成员只读引用。

## 2. 纵向批次进度

| 批次 | 状态 | 负责人 | 证据 |
|---|---|---|---|
| P0 基线与契约 | 完成 | Lead + architect | 迁移 20261102_0002；schema 56 passed；迁移升降与无漂移验证；ruff 通过 |
| P1 普通数据闭环 | 完成（服务/API） | data-pipeline | `test_lab_notebook_data.py` 17 passed；4 条数据集路由；A27/A28 通过；真实 /course 挂载由真实 Docker 测试验证 |
| P2 单关完整闭环 | 完成 | backend-core + kernel + frontend | progression 8 路由；execute_cell→证据→自动 stage_check；真实 Docker 内核证据 6 passed |
| P3 多关与失效 | 完成 | backend-core + frontend | A01–A14、A19 通过；锁/幂等/失效/版本冲突测试 25 passed |
| P4 教师备课 | 完成（AI 简化） | architect + backend-core + frontend | 参考配对/发布校验/人工放行 A21–A22 通过；AI 反馈仅降级路径（待真实 AI 验收） |
| P5 长训练与恢复 | 代码完成 + 真实 Docker 部分验证 | kernel-runtime + backend-core | 35s 静默/5s 超时/取消实测；恢复计划/游标/取消单测；>1800s 专项待验收 |
| P6 设备能力 | 代码完成（GPU 待硬件） | kernel-runtime | GPU 租约 16 passed；A29 通过；A30 实机待验收 |
| P7 正式评分 | 完成（AI 评分待实测） | data-pipeline + backend-core | bonus 公式 16 passed；A24 通过；提交快照/闸门接线完成 |
| P8 综合验收 | 完成（本地）| Lead + qa | QA 26 passed / 4 MySQL skipped；QA §9.3 232 passed；Lead 全量 340 passed；真实 Docker 11 passed；前端 1594 tests；ruff/diff-check 干净 |

## 3. 契约要点（实施中确认后回填）

- `progression` 配置：`schema_version=1`、`mode=linear`、`stages[]`、`checks[]`、`feedback`、`bonus_criteria[]`、`runtime`、`reference`；字段定义以 `backend/app/schemas/lab_progression.py` 为准。
- 证据结构（KernelExecution.evidence）：`{"schema_version":1,"cell_id","status","kernel_generation","execution_time_ms","truncated","error_code","error_message","observations":[{id,kind,ok,value?,error?}],"recorded_at"}`；evidence_digest = sha256(规范化 JSON)。
- observations 通道：API 冻结进 `KernelExecution.context["observations"]`，worker 读出传给 runner stdin。
- 新错误码按规格 6.4 实现，不新增同义错误码。
- 分关启用后，旧 `cell_checks` 路径保持兼容；非分关实验走原路径。

## 4. 执行命令与结果

### 4.1 后端

```bash
cd backend
env -u DAI_DATABASE_URL -u DAI_REDIS_URL DAI_ENV_FILE= DAI_ENVIRONMENT=development \
  DAI_MIGRATION_MODE=disposable DAI_AI_ENABLED=false \
  .venv/bin/python -m pytest -q <files>
```

- §9.3 10 文件回归（Lead 实测）：**228 passed, 119.53s**（基线 200 passed）。
- 扩展回归（含 schema/migration/reference/stage suites）：**355 passed**（backend-core）。
- QA 验收矩阵：`test_notebook_staged_acceptance.py` **26 passed**；MySQL 专项 **4 skipped**（无 `DAI_TEST_LAB_LOCK_MYSQL_URL`）。
- QA 阶段二 §9.3：**232 passed**（122.28s）；Lead 最终 14 文件全量：**340 passed**（162.85s），ruff 干净。
- 已知时序敏感 flaky（仅在并行负载下偶发，静默复跑通过）：`test_kernel_runner.py::test_execute_reports_cancel_unconfirmed_when_interrupt_cannot_be_sent`，已在 evidence 记录。
- 新增套件：test_lab_stage_api 14、test_lab_stage_progression 11、test_lab_notebook_data 17、test_lab_bonus_grading 16、test_lab_reference_service 44、test_lab_progression_schema 56、test_kernel_gpu_lease 16。
- `ruff check app/`：All checks passed；`git diff --check`：无输出。

### 4.2 真实 Docker 内核（opt-in）

镜像：基于 `dai-kernel-python:latest` 离线派生 `dai-kernel-python:staged-local`
（digest `sha256:781b330fca90a4bc2f9c9e2678d708bd0166a4e74b1de59c29888fadd1751ded`，覆盖新 runner）。

```bash
DAI_RUN_DOCKER_SMOKE=1 DAI_KERNEL_IMAGE=dai-kernel-python:staged-local \
  DAI_REDIS_URL=redis://127.0.0.1:6379/0 \
  .venv/bin/python -m pytest -q tests/automated/test_kernel_runner_real_docker.py \
  tests/automated/test_kernel_docker_smoke.py tests/automated/test_kernel_async_docker_smoke.py
```

- `test_kernel_runner_real_docker.py`：**6 passed**（变量连续、六种 observations、35s 静默、5s 超时保留变量、A17 interrupt 取消、/course:ro+/work:rw）。
- 既有冒烟：**5 passed**（网络/只读根/限额、超时只中断当前格、70s 执行锁续期、无响应重建、空闲回收保护）。
- 真实 Docker 发现的 3 处缺陷已修复：numeric 观察表达式 `__import__('float')`、超时后内核活性探测、`_send_interrupt` 无 kill 二进制。
- >1800s 长训练专项未执行（时间/环境成本），准备条件见 §5。

### 4.3 前端

```bash
cd frontend && npm run check
```

- lint + vitest **167 files / 1594 tests 全部通过** + vite build 成功（task-10/task-11 后最终计数）。


## 5. 待验收项

- MySQL 并发专项（A05/A09/A14/A16）：本机无 MySQL 隔离库，提供 `DAI_TEST_LAB_LOCK_MYSQL_URL` 后执行 `tests/automated/test_notebook_staged_mysql.py`，约定见 evidence §7.5。
- 真实 AI（备课/学习反馈/正式评分 A25）：配置 AI 服务后执行 AI 专项；当前仅验证禁用/降级路径。
- GPU 实机（A30）：需 NVIDIA Container Toolkit + `DAI_LAB_GPU_ENABLED`/`DAI_LAB_GPU_DEVICES` + CUDA 已验证内核镜像。
- 真实浏览器角色流程：需可丢弃环境与专用账号；Iris 附件备课→学生逐关→刷新接续。
- >1800s 真实长训练专项 与 内核丢失后的恢复端到端：需独立专项环境。
- 部署验收（镜像重建携带新 runner、反代读超时、容量）：需目标服务器。

- GPU 实际硬件验证（P6）：需管理员完成 GPU 环境验证后开放。
- 真实 AI 服务调用（P4/P7）：需配置 AI 服务。
- 超过 1800 秒的真实长训练（P5）：需独立专项环境。
- 浏览器角色流程与部署机验收（P8）：需可丢弃环境与专用账号。

## 6. 2026-12-10 分关闭环与验收

- [x] 学生端：两个提交入口共用分关提交逻辑；按作答版本提交；只携带勾选且已通过的选做关。保留评测、提交历史与申诉路径；展示成绩封顶、图片附件与关后反馈。
- [x] 教师备课：选做加分项及分值上限、关后 AI 反馈维度、作答代码格转学生报告格、按实验入口导入检查脚本、基线逐关结果。
- [x] 教师查看：班级矩阵与学生明细、分页尝试历史、带原因和两个版本号的确认通过或撤销。
- [x] 分关核心后端回归通过，覆盖附件往返、基线与反例验证、选做隔离、成绩明细和班级汇总。
- [x] 在临时 SQLite 上用真实 API 验证学生 Notebook 提交、教师班级矩阵、确认与撤销，以及 Studio 草稿保存。Docker 执行边界使用测试替身。
- [x] 相关 Vitest、仓库两条 Playwright 回归、ESLint 和生产构建通过。
- [ ] 目标 MySQL 并发、真实 Docker 内核及生产数据联合验收（本轮不操作真实数据）。

本轮的实际测试结果、已有差异与复核途径见 [walkthrough.md](../walkthrough.md)。
