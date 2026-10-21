# 2026-10-16 缺陷修复与验收记录

代码在 `Xiaoxiao/fix-review-20261015` 分支中，尚未部署。不新增数据库列，不重算已发布成绩簿快照。

## 修复范围

| 问题 | 实现位置 | 修复行为及验收 |
| --- | --- | --- |
| root worker 创建的输入对 UID 1000 不可读 | `backend/app/worker/judge_worker.py` | 逐例目录固定 0755、输入固定 0644；真实 Docker 以 root/umask 077 worker 调用生产执行器，UID 1000 正确解 100、错误解 0，保持只读、禁网、丢弃 capabilities，并检查清理。 |
| 练习目录无法映射 Docker 宿主路径 | `backend/app/worker/practice_worker.py` | 在共享目录创建临时文件，按相对路径映射宿主目录；成功和异常均清理，真实 Docker 验证 Compose 式不同路径。 |
| Redis 字节消息未正确分派 | `backend/app/worker/practice_worker.py` | 使用 decode_responses=True；通过实际 main 循环验证普通练习、AI 与完整试判消息，保留数据库认领和轮询。 |
| 关闭教学上下文后仍可改分 | `backend/app/services/grading_mutation.py`、`backend/app/api/exams.py`、`backend/app/services/appeal_service.py` | 用户评分动作先锁定并核实当前账号、任务和授课权限；教师/管理员 × 学期/班级/实例关闭 × 人工评分/覆盖/重试/整题重评回归。系统异步结算不增加用户写权限门禁。 |
| 考试答案、总分与 ExamGrade 不一致 | `backend/app/services/exam_grading.py`、`backend/app/services/ai_grading_queue.py` | 父提交优先锁定；事务内刷新答案、总分和 ExamGrade，一位小数 HALF_UP；验证已完成考试改分、真实 MySQL 并发改两题、审计失败回滚。 |
| 人工最终分被旧 AI 复核状态遮蔽 | `backend/app/services/submission_status.py`、`gradebook_service.py`、`dashboard_service.py`、`unified_submission_service.py` | 有效人工最终分优先参与学生结果、教师提交中心、待办和成绩簿草稿；保留原 AI 状态与失败证据。 |
| AI 成功后无法再次申诉重评 | `backend/app/services/ai_grading_source.py`、`ai_grading_service.py`、`backend/app/api/ai_grading.py` | JSON source.accepted_result_revision 与正式结果同事务推进，原始来源不变；旧数据严格验证后补齐，人工覆盖推进目标修订号并使旧来源失效。退役且仍绑定的版本可用于历史重评。连续两轮申诉经过真实服务和 worker，外部 AI 使用固定响应替身。 |
| 申诉重评内部提前提交 | `backend/app/services/ai_grading_queue.py`、`appeal_service.py` | enqueue 的 commit=False 只 flush；申诉、兼容补齐和数据库入队一起提交，之后才唤醒 Redis。先复现通知失败后状态不能回滚，再验证整个事务回滚。考试异议展示采用正式答案的一位小数分。 |
| 复制任务丢失评分版本/Rubric | `backend/app/services/grading_version_service.py`、`backend/app/api/offerings.py`、`assignments.py`、`exams.py` | 锁源题与版本，独立复制合格 v2 基线和锁定 Rubric，重新计算摘要并记录来源；副本保持草稿。无合格基线可复制但首次发布返回 GRADING_VERSION_REQUIRED，不自动修补存量副本。测试复制→发布→提交/开考→自动出分和源/副本独立。草稿删除先清版本再清 Rubric，覆盖作业与考试。 |
| 课程实验打开错误入口 | `frontend/src/views/student/CourseDetailView.vue` | StudentNotebook 命名路由携带课程、课时和已有 offering_id。真实浏览器进入对应课时 Notebook，控制台无报错。 |
| 不同满分混用导致统计错误 | `backend/app/services/exam_statistics_query.py`、`statistics_service.py`、`backend/app/api/exams.py`、教师统计视图 | SQLite json_each / MySQL JSON_TABLE 先按提交聚合冻结满分，再做分页、筛选和统计。未知/损坏/空快照不猜测当前试卷满分，增加未知桶；保留原始分字段，增加百分制均分、分类人数和及格人数。验证 40/100/200 满分、60/80/90/100% 边界和异常快照。 |
| CI 关键测试被静默跳过 | `.github/workflows/ci.yml` | 为账号、认领、成绩簿、权限、只读并发分别创建专用空 MySQL schema，显式运行五组并用 JUnit 检查非零收集、零失败和零跳过。Docker 门禁调用生产执行器。 |

## 验证结果

- 后端全量扫描分成两个互斥文件分片：2603 项，初次合计 2464 通过、60 失败、79 条件跳过。60 项失败均在修复后逐项映射到最终回归 JUnit，全部通过；最终受影响回归组 **195 通过、零失败、零跳过**。未把初次全量扫描写成零失败。
- 真实 MySQL 8.4 五组：**32 通过、零失败、零跳过**，JUnit 非空/零跳过检查通过，含两题并发改分。
- 冻结满分统计的真实 MySQL 组：**5 通过**。
- 真实 Docker runner 组：**8 通过**，包含 root worker/UID 1000/宿主路径/正确与错误解/清理。
- 原生 HTTP/Uvicorn 组：**5 通过**。
- 前端 `npm run check`：lint、**147 文件/1288 测试**、Vite 构建通过。
- 后端 `ruff check app/`、`git diff --check`、CI YAML 解析通过。
- 评分队列及申诉原子性增量组：**13 通过**。最终评分相关组：**130 通过、1 条件跳过**；跳过项为需开启真实 Docker 的 root worker 用例，已在上述独立 Docker 门禁实测通过。

本机原始日志与 JUnit：`/tmp/dai-review-final-shard{0,1}.{log,xml}`、`/tmp/dai-review-regressions-final.{log,xml}`、`/tmp/dai-review-mysql-final.{log,xml}`、`/tmp/dai-review-statistics-mysql-final.log`、`/tmp/dai-review-docker-final.log`、`/tmp/dai-review-native-final.log`、`/tmp/dai-review-frontend.log`、`/tmp/dai-review-grading-final.{log,xml}`。

## 复验命令

从 backend 目录使用项目虚拟环境；SQLite 用例须 unset DAI_DATABASE_URL，不要设为空字符串。

```bash
env -u DAI_DATABASE_URL DAI_ENV_FILE='' DAI_LOG_DIR='' \
  ../.runtime/school-security-venv/bin/python -m pytest -q -p no:cacheprovider \
  tests/automated/test_review_grading_closure.py \
  tests/automated/test_appeals_flow.py \
  tests/automated/test_offering_task_grading_copy.py \
  tests/automated/test_exam_percentage_statistics.py \
  tests/automated/test_runtime_worker_regressions.py
```

真实 MySQL 必须分别配置 CI 所列五个 DAI_TEST_*_MYSQL_URL 到专用空库，运行 CI 列出的五组，再执行 `python ../scripts/check_runtime_junit.py <junit.xml>`。统计组另用 DAI_DATABASE_URL 指向专用空库。

Docker 门禁使用 `DAI_RUN_DOCKER_SMOKE=1`、可用的 `DAI_DOCKER_WORKER_IMAGE` 与 `DAI_JUDGE_IMAGE`，显式运行 test_runtime_worker_regressions.py、test_data_grading.py，筛选 `-k 'real and not pytorch'`。不要在业务数据库运行会创建/删除测试表的夹具。

## 待外部验收边界

- 未调用真实外部 AI 服务；AI 解析、入队、重评、正式落分与申诉状态使用固定合法响应验证。
- 已本地验证 CI YAML、命令与实际 MySQL/Docker 门禁，但未触发远端 GitHub Actions。
- 全量扫描中的其他 opt-in 门禁（完整 PyTorch/Kernel/Nginx、200 并发压力、专用迁移等）未因本次修复而宣称通过；本次列出的五组 MySQL 和 runner 门禁已单独实测。
- 未部署到生产，未自动回填存量缺基线副本，未改动历史已发布成绩簿快照。
