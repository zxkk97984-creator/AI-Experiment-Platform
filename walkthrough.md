# Notebook 分关学习 Phase 5–6 验收说明

2026-12-10 在当前 Windows 工作区复验学生和教师的分关流程。

## 页面验收

| 入口 | 实际结果 |
| --- | --- |
| 学生课程 Notebook | 原始 Iris 讲义 `068822c8` 的 PNG 在浏览器中解码。运行全部顺序通过必做和选做关。取消选做后刷新进度，勾选状态仍保留。 |
| 学生提交与成绩 | 从分关面板提交空选做清单，再从菜单提交勾选的选做关。两次请求都带当前作答版本，并返回独立回执。第二次评测为必做 100 分、选做 20 分，封顶前 120 分，最终 100 分。页面展示提交次数、分项理由、排行榜和教师复核入口。 |
| 教师班级教学任务 | 选中已发布的实验，矩阵显示真实测试学生、必做进度和每关状态，与学生端一致。 |
| 教师提交详情 | 学生改动选做代码后，教师查看尝试历史，填写原因并确认，再填写原因撤销。后端接收每次的作答版本和分关进度版本，历史显示操作及原因。 |
| 教师 Studio | 将 Iris 中以「答：」开头的代码格内容转为学生可写的 Markdown 并绑定所属关卡。选做分值、反馈维度和上传的 `.py` 规则一同保存。重新进入页面后报告格仍已绑定。 |

会话未提供 Browser 插件，因此使用 Playwright 和桌面 Chromium（1440 × 960）验收。本机回环运行 Vite 和 FastAPI，仓库迁移创建临时 SQLite。学生和教师通过登录页面进入，提交、计分、放行和草稿写入测试库。Redis、Docker 内核和运行检查脚本使用本地替身，AI 保持关闭。仓库另有两条拦截 API 的 Playwright 回归，两条均通过。

## 本轮补齐

- 学生作答 store 保留服务端下发的 Markdown 附件。Vitest 另覆盖位图渲染及拒绝 SVG 附件。
- 自动刷新进度时保留当前运行的等待状态，避免「运行全部」在第一关后中断。AI 反馈在排队和生成期间继续刷新，完成后展示亮点与建议。
- 选做总分校验使用未舍入的分值，沿用服务端的 100 分上限。教师尝试历史显示确认与撤销动作。检查项编号的表单校验兼容 Chromium 的正则语法。
- 四个旧考试异议用例显式构造已公开分数，继续验证冻结分值与改分断言。未公开成绩的拒绝路径由 F01 回归验证。

## 门禁结果

| 检查 | 结果 |
| --- | --- |
| 后端核心 pytest | 9 个测试文件 156 项通过，覆盖业务审计、迁移、分关 schema、程序检查、选做加分、Studio 和 Notebook 验收。考试异议另有 4 项定向复跑通过。 |
| 后端静态与迁移 | `python -m ruff check app/` 通过，`python -m alembic heads` 只有 `20261208_0001`。临时 SQLite 通过仓库的两段式初始化流程完成迁移。 |
| 前端门禁 | ESLint、全量 Vitest 168 个文件 1,609 项、Vite 生产构建通过。Vitest 使用 `--maxWorkers=2 --testTimeout=15000` 复跑。默认参数试跑分别遇到 CodeMirror 等待超限和教师题目编辑页的 5 秒超时。 |
| 前端分关专项 | 4 个测试文件 44 项通过，覆盖版本化提交、选做、附件、成绩、关后反馈、备课、班级矩阵与教师决定。 |
| 工作区检查 | `python scripts/check_secrets.py` 的已跟踪源码扫描和 `git diff --check` 均通过。 |

后端核心集包含 `test_nginx_upload_rules.py`、`test_business_logic_audit_fixes.py`、`test_notebook_staged_closure.py`、`test_lab_migration.py`、`test_lab_progression_schema.py`、`test_lab_bonus_grading.py`、`test_lab_cell_checks.py`、`test_studio.py` 和 `test_notebook_staged_acceptance.py`。全量后端收集到 3,024 项，运行到发现旧考试异议夹具问题后转入核心集和定向复跑，完整套件尚未跑完。

## 验收边界

目标 MySQL 并发、Docker 守护进程下的实际内核运行和真实 DeepSeek 调用仍待环境验收。工作区保留既有改动，验收前后 `start.ps1` 和 `scripts/seed_test_scenario.py` 的哈希一致，只读夹具目录的 Git 状态无变化。夹具测试在内存中处理 Windows 检出的 CRLF，再核对原始清单中的字节数和 SHA-256。
