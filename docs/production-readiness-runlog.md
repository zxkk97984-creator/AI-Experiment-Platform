<!-- 版本: 1.0.0; 提交: 4fbbe97,883c8c9,a56d25f,44344d9,8f3cc9e,04da6b7,95d4592,649d283,2a0c14e; 分支: feat/production-readiness; 环境: 本地开发环境（Windows, Python 3.12, SQLite, 独立 MySQL 8.0.45, fakeredis；Docker daemon 不可用）; 生成时间: 2026-12-29 -->

# 生产化优化实施记录（48 项）

> 本记录与 `docs/production-readiness-plan.md` 的 48 个编号一一对应。状态列取值：
> 实现状态 `已完成/进行中/待开始/阻塞`；自动化测试 `通过/失败/未运行/不适用`；
> 隔离集成验证 `通过/部分通过/待现场/未运行/不适用`；现场验收 `待现场/通过/不适用/失败`。
> 当前环境没有可用的 Docker daemon、独立 MySQL/Redis 实例或学校真实网络；涉及真实容器、目标服务器、异机备份、容量压测与真实课堂试点的验收标记为「待现场」，配套脚本、配置、模板和离线/模拟测试已交付。所有“通过”均来自本次实际执行的命令输出（见文末测试记录），未以占位或削弱断言代替。

| 编号 | 任务 | 实现状态 | 自动化测试 | 隔离集成验证 | 现场验收 | 关联提交 | 剩余问题 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 01.1 | 统一服务状态 | 已完成 | 通过（test_monitoring_center：服务三态/采样状态/零值未知/Worker 心跳分类与生命周期） | 部分通过（SQLite API + fakeredis；真 Docker 状态需现场 daemon） | 待现场 | 883c8c9 | 目标机 Docker 与真实副本心跳需现场采样 |
| 01.2 | 接口性能与业务结果历史趋势 | 已完成 | 通过（test_monitoring_center：分钟/小时汇总、跨整点、分位、缺失区间、批次去重与落库失败计数） | 部分通过（SQLite 落库；独立 MySQL 8.0.45 功能回归通过，生产高并发采样待现场） | 待现场 | 883c8c9,04da6b7 | 生产保留期清理需现场核对磁盘增长 |
| 01.3 | 服务器与数据层指标 | 已完成 | 通过（test_monitoring_center：基础设施采样、采集失败保留最后有效、MySQL 池计数、慢查询摘要、历史序列） | 部分通过（本机采集/替身；Linux /proc 与真实 MySQL 全局状态待现场） | 待现场 | 883c8c9 | Windows 本机缺少 /proc，Linux 目标机需复核采集值 |
| 01.4 | 统一队列与 Worker 视图 | 已完成 | 通过（test_monitoring_center：队列积压/最久等待/Redis 深度口径/Worker 副本详情；test_alerts_and_recovery：judge_stall 规则） | 部分通过（SQLite + 模拟队列；真实 Redis List/PubSub 待现场） | 待现场 | 883c8c9 | 现场核对各 Worker 实际队列名与副本数 |
| 01.5 | 实验资源余量 | 已完成 | 通过（test_monitoring_center：租约/容器归属/过期待回收/未知归属；LabRuntimePanel kernel 标签前端测试） | 部分通过（模拟容器；真实 Docker 容器与 GPU 租约待现场） | 待现场 | 883c8c9,a56d25f | GPU 档位需逐卡现场验证 |
| 01.6 | 管理员操作路径 | 已完成 | 通过（MonitoringCenterView.spec 7 项；Playwright three-roles-acceptance 桌面/移动/窄屏 3 项；全量 Vitest 2584 项） | 部分通过（浏览器桩数据与真实路由；真实后端联合浏览器待现场） | 待现场 | a56d25f,8f3cc9e | 生产网关下复核窄屏与局部加载失败 |
| 01.7 | 验收判题积压场景 | 已完成 | 通过（test_scenario_scripts：积压评估断言；test_monitoring_center 队列归因） | 待现场（脚本已实现离线评估与现场驱动模式，需隔离运行环境暂停真实 Worker） | 待现场 | 8f3cc9e | 需在专用隔离环境执行 `verify_judge_backlog_scenario.py` 完整场景 |
| 02.1 | 分级告警 | 已完成 | 通过（test_alerts_and_recovery：默认规则、登录中断生命周期、考试保存异常、迁移字段/预算/备份规则） | 部分通过（SQLite 规则评估；真实故障触发与现场阈值校准待现场） | 待现场 | 883c8c9 | 05 容量数据出来后需现场校准阈值 |
| 02.2 | 独立通知渠道 | 已完成 | 通过（test_alerts_and_recovery：Webhook 签名/企微/钉钉/飞书/SMTP 适配、静默抑制与恢复、重试退避耗尽、渠道配置校验；test_production_environment_scripts：站外探测状态机与 watchdog） | 部分通过（模拟 HTTP/SMTP；真实渠道与主站停机独立探测待现场） | 待现场 | 883c8c9,8f3cc9e | 需部署独立站外探针与真实渠道凭据环境变量 |
| 02.3 | 请求、执行尝试与回执关联 | 已完成 | 通过（test_alerts_and_recovery：请求追踪链路/入队关联/日志脱敏；test_monitoring_center：日志按请求/任务/时间筛选） | 部分通过（SQLite 追踪与日志文件；多 Worker 真实链路待现场） | 待现场 | 883c8c9 | 需现场核对多副本日志汇聚 |
| 02.4 | 分类恢复任务与权限 | 已完成 | 通过（test_alerts_and_recovery：分类、预览、幂等、冲突、人工定分保护、细分权限；test_scenario_scripts：评分中断恢复评估） | 部分通过（SQLite 任务表；MySQL 并发恢复与 Kafka? 无，MySQL 行锁待专用库） | 待现场 | 883c8c9,8f3cc9e | MySQL 并发恢复需独立可丢弃库补充实测 |
| 02.5 | 验证降级与恢复 | 已完成 | 通过（test_scenario_scripts：五类故障观测评估与缺失/失败识别） | 待现场（需隔离环境注入 redis/db/worker/容器/通知故障） | 待现场 | 8f3cc9e | 需按 `verify_degradation_recovery.py --config` 现场执行并归档观测 |
| 02.6 | 验收评分中断与恢复 | 已完成 | 通过（test_scenario_scripts：人工分保持、告警送达、资源回收、迟到拒绝、三方一致评估） | 待现场（需真实实验评分任务与同批人工调分样本） | 待现场 | 8f3cc9e | 现场执行 `verify_grading_interruption_recovery.py` 并保留回执 |
| 03.1 | 可复现部署清单 | 已完成 | 通过（test_production_environment_scripts：模板校验、严格校验、占位/架构/预算/路径冲突/实例冲突、staging 隔离校验） | 通过（模板与 staging compose 离线校验；实际部署路径/端口重叠需现场） | 待现场 | 8f3cc9e | 现场填入真实摘要/备份目的地/资源复核值 |
| 03.2 | 网关与访问边界 | 已完成 | 通过（test_production_environment_scripts：Nginx 模板/安全头/匿名内部端点/版本实例头/伪造来源探测模拟） | 待现场（需要真实学校网关、证书与校园网实测） | 待现场 | 8f3cc9e | 证书续期告警与 HSTS 在真实终止层确认 |
| 03.3 | 代码执行隔离 | 已完成 | 通过（test_docker_socket_isolation 静态断言；沙箱容器/卷新增实例、任务与执行标签；verify_host_isolation 静态检查本地运行通过） | 待现场（当前 Docker daemon 不可用，缺三类真实容器样本） | 待现场 | 883c8c9,8f3cc9e | 需在独立 Docker 主机执行 `verify_host_isolation.sh --require-live-containers` 与 GPU 逐卡验证 |
| 03.4 | 镜像供应与重建 | 已完成 | 通过（test_production_environment_scripts：镜像解析/evaluate_supply 缺镜像/错架构/摘要不符/回退不可用；环境版本 Legacy 本机 ID 与 V2 仓库摘要校验） | 待现场/CI（CI publish-images 已扩展来源标签、Registry 登录、回拉与运行；本地无 Docker/Registry 实测） | 待现场 | 8f3cc9e | 需在 CI/学校 Registry 实际 build/push/pull-back 并记录 digest 与架构 |
| 03.5 | 初始化与升级 | 已完成 | 通过（`scripts/verify_db_init_and_upgrade.py` SQLite 全流程：空库 bootstrap、单头 20261229_0003、ORM 零漂移、basic 可用、中断重入、历史副本前后计数一致；独立 MySQL 8.0.45 空库 bootstrap 与 `alembic check` 无漂移通过） | 部分通过（SQLite 全流程 + 独立 MySQL 空库 bootstrap/零漂移实测；MySQL 历史副本升级与中断重入待现场） | 待现场 | 883c8c9,8f3cc9e,04da6b7 | 需在独立 MySQL 执行历史库副本升级与对账 |
| 03.6 | 验收全新部署 | 已完成 | 通过（test_scenario_scripts：全新部署 HTTP 流程模拟、版本/实例漂移检测） | 待现场（需独立新环境与专用身份执行真实接口全流程） | 待现场 | 8f3cc9e | 现场运行 `verify_clean_deployment.py` 并保存清单/回执 |
| 04.1 | 数据保护目标 | 已完成 | 不适用（设计目标定义于 docs/backup-restore.md 与部署清单） | 不适用（设计指标；由 04.6 演练实测） | 待现场 | 8f3cc9e | 需在现场按故障类型填报实测 RPO/RTO |
| 04.2 | 建立一致备份 | 已完成 | 通过（test_backup_and_restore_tools：AES-256-GCM 加密恢复点、清单校验和、文件/DB 归档、Redis 策略标记） | 部分通过（本地 SQLite 加密快照实测；MySQL binlog 一致快照待现场） | 待现场 | 8f3cc9e | 需在目标机验证 mysqldump/binlog 坐标、真实卷枚举与密钥历史 |
| 04.3 | 验证备份可用性 | 已完成 | 通过（test_backup_and_restore_tools：本地同步/校验/损坏与缺文件与错误密钥检测/增量链/上一恢复点清理；备份心跳 API 测试） | 部分通过（本地目标实测；S3/SFTP 异机与真实加密存储待现场） | 待现场 | 883c8c9,8f3cc9e | 需配置学校 S3/SFTP 与独立密钥并实测保留策略 |
| 04.4 | 演练整机恢复 | 已完成 | 通过（test_backup_and_restore_tools：错误目标拒绝、隔离恢复、旧会话失效审计、失败重跑拒绝） | 部分通过（SQLite 恢复 + 文件校验实测；MySQL/Redis/容器恢复待现场） | 待现场 | 8f3cc9e | 现场验证 Redis 恢复或整体会话失效、容器/租约清理 |
| 04.5 | 对账教学数据 | 已完成 | 通过（test_backup_and_restore_tools：缺失/版本回退/状态冲突/重复/文件摘要/允许损失窗口与修复复测；reconcile_storage 摘要入口） | 部分通过（合成快照与本地 SQLite 实测；生产数据规模待现场） | 待现场 | 8f3cc9e | 现场按真实基准执行并归档差异明细 |
| 04.6 | 验收异机恢复 | 已完成 | 通过（test_backup_and_restore_tools：离线恢复演练、RPO/RTO 计算与阈值判定） | 部分通过（本地异机目录演练；真实原机不可用场景待现场） | 待现场 | 8f3cc9e | 需在独立恢复机执行 `verify_offsite_restore.py` 并记录实测 RPO/RTO |
| 05.1 | 分级负载场景 | 已完成 | 通过（test_capacity_scripts：场景准备、账号/授课/环境/记录预检、脱敏报告与凭据隔离） | 部分通过（SQLite 小规模生成实测；200 人规模需现场） | 待现场 | 8f3cc9e | 需在专用测试班与独立账号上准备 40/100/200 场景 |
| 05.2 | 完整混合负载 | 已完成 | 通过（test_capacity_scripts：报告分位/交卷确认/评分完成/未知结果/预期拒绝字段；test_capacity_verifier 保留） | 待现场（需目标服务器 200 人 30 分钟真实压测） | 待现场 | 8f3cc9e | 需现场执行 `verify_school_capacity.py` 并保存报告/telemetry |
| 05.3 | 测定实验执行上限 | 已完成 | 通过（test_capacity_scripts：并发阶梯评估与 MockTransport 压测、拒绝/错误分类/释放探测） | 待现场（需真实 Docker/GPU 资源与实验任务） | 待现场 | 8f3cc9e | 现场运行 `verify_lab_execution_limits.py` 并逐卡给出 GPU 结论 |
| 05.4 | 教师与管理端并发 | 已完成 | 通过（test_capacity_scripts：并发教工/MockTransport 分页总数、跨班拒绝、快照可见与学生最终可见） | 待现场（需真实 HTTP/MySQL 与独立会话） | 待现场 | 8f3cc9e | 现场执行 `verify_staff_concurrent_load.py` |
| 05.5 | 定位瓶颈并复测 | 已完成 | 通过（test_capacity_scripts：报告可比性判断/差异列出、多轮稳定性泄漏与未回收识别） | 待现场（需实测前后报告与 telemetry.json 对比及多轮稳定性运行） | 待现场 | 8f3cc9e | 现场完成优化前后对比并归档 |
| 05.6 | 多班并行实验课 | 已完成 | 通过（test_capacity_scripts：回执-任务对账覆盖零样本/缺学生/全失败/中断/未知/混合不足） | 待现场（需目标服务器多班并行实验课与全量终态核对） | 待现场 | 8f3cc9e | 现场产出容量报告与可安排班级规模建议 |
| 06.1 | 统一截止时间与并发裁决 | 已完成 | 通过（test_exam_assurance：锁前/锁后跨截止的延时、换机、保存/批量、扫描竞争 SQLite 分支；test_exam_deadline_mysql_concurrency：在独立可丢弃 MySQL 8.0.45 上 4 项全部通过、零跳过） | 通过（独立临时 MySQL 实例 127.0.0.1:3307 真实行锁并发验证；数据已隔离） | 待现场（生产 MySQL 版本/隔离级别与 CI MySQL job 待目标环境确认） | 883c8c9,44344d9,04da6b7 | 本地隔离 MySQL 已通过；CI MySQL 套件需流水线复核 |
| 06.2 | 考试保障视图与保存异常 | 已完成 | 通过（test_exam_assurance：异常记录/计数器/恢复/截止拒绝/保障统计与权限；ExamAssuranceView.spec 4 项；Playwright 教师保障页 1 项） | 部分通过（SQLite API + 浏览器模拟；真实考试数据与教师范围待现场） | 待现场 | 883c8c9,a56d25f | 大名单分页与长时间运行明细归档需现场核对 |
| 06.3 | 集中开考与自动保存 | 已完成 | 通过（test_capacity_verifier 保留；verify_exam_capacity --scenario 集中读取/换机实现并编译检查） | 待现场（30/100/200 名独立学生真实负载待现场） | 待现场 | 8f3cc9e | 现场按 30/100/200 阶梯采集 P95/P99 与逐人版本 |
| 06.4 | 交卷高峰 | 已完成 | 通过（verify_exam_capacity --scenario full-exam 实现交卷幂等/换机/重复请求路径） | 待现场（需真实评分服务重启与故障注入） | 待现场 | 8f3cc9e | 现场执行全流程并区分预期拒绝与正常错误 |
| 06.5 | 成绩变更核对 | 已完成 | 通过（test_capacity_scripts：成绩对账检测答案丢失/版本回退/重复计分/快照篡改/导出不一致；既有成绩/异议回归保留） | 部分通过（合成记录 + 本地 SQLite 对账；补考/重评/重新发布现场样本待验证） | 待现场 | 8f3cc9e | 现场抽取真实补考/调分/异议发布版本对账 |
| 06.6 | 整场模拟考试验收 | 已完成 | 通过（test_scenario_scripts 验收脚本回归；test_exam_assurance 保障与 ID 幂等） | 待现场（需目标规模整场模拟考试与逐人官方成绩核对） | 待现场 | 8f3cc9e | 现场运行 `verify_exam_gradebook_reconciliation.py` 并归档 |
| 07.1 | 核对启用范围 | 已完成 | 通过（test_ai_cost_and_degradation：关闭零外呼/四模块拦截/策略审计/模块允许清单；test_ai_governance_gate 状态接口） | 部分通过（模拟传输层零外呼；真实服务无请求验证待现场） | 待现场 | 44344d9 | 需现场审批与供应方范围确认 |
| 07.2 | 用量与成本台账 | 已完成 | 通过（test_ai_cost_and_degradation：计价版本/变价保留原值/台账尝试去重/计量缺失/未知费用/写失败缓冲补录/预算提醒/账单核对与调整） | 部分通过（SQLite + MockTransport；真实供应方账单抽样待现场） | 待现场 | 44344d9 | 需在开放范围后用真实账单抽样核对 |
| 07.3 | 评分质量与积压监控 | 已完成 | 通过（test_ai_cost_and_degradation：ai-overview 汇总/失败与未知费用/质量统计；frontend lint/build/Vitest 全量通过） | 部分通过（后端聚合与页面构建；真实队列与事件待现场） | 待现场 | 44344d9,a56d25f | 需现场观察真实模型/规则版本异常增长 |
| 07.4 | 服务降级 | 已完成 | 通过（test_ai_cost_and_degradation：超时/限流降级、失败分类、人工分保护与补录；既有 AI 降级回归保留） | 部分通过（MockTransport 模拟；真实超时/额度耗尽待现场） | 待现场 | 44344d9 | 需在审批后使用隔离模拟供应方完成现场演练 |
| 07.5 | AI 评分与人工接管验收 | 已完成 | 通过（test_ai_cost_and_degradation 9 项通过；test_ai_rubrics/test_ai_governance_gate 13 项通过；新增 `scripts/verify_ai_grading_degradation.py` 评估器与 test_release_maintenance_and_manifest 验收回归） | 待现场（需学校选定 AI 范围与模拟/真实调用验收；观测字段包含实际尝试、台账、回执、复核状态与最终成绩） | 待现场 | 44344d9,04da6b7 | 真实外部 AI 调用需审批授权，本环境未进行付费调用 |
| 08.1 | 固定发布版本与证据 | 已完成 | 通过（test_release_maintenance_and_manifest：发布清单关联提交/CI/迁移/镜像/备份/健康副本与队列/版本差异识别） | 部分通过（本地仓库/测试库；真实 Registry 与生产副本核对待现场） | 待现场 | 8f3cc9e | 需在发布候选版生成 release-manifest 并归档 CI 结果 |
| 08.2 | 演练停写、升级与回退 | 已完成 | 通过（test_alerts_and_recovery 维护状态机与停写；test_release_maintenance_and_manifest 升级/回退路径与新提交保护；verify_release_and_rollback 实现） | 部分通过（SQLite + ASGI 状态机实测；真实服务切换/迁移中断待现场） | 待现场 | 883c8c9,8f3cc9e | 现场执行 `verify_release_and_rollback.py` 并核对在途任务 |
| 08.3 | 验证三端业务 | 已完成 | 通过（test_release_maintenance_and_manifest：三端验收脚本框架/跨班边界/历史样本模拟；Playwright three-roles-acceptance 3 项通过；全量前端 Vitest 2584 项通过） | 部分通过（浏览器模拟数据；真实 API+转班/重修样本+真实手机待现场） | 待现场 | a56d25f,8f3cc9e | 需在目标环境运行 `verify_three_roles_acceptance.py --with-browser` |
| 08.4 | 完成试点班验收 | 已完成 | 不适用（真实课堂试点依赖现场执行；已交付 `docs/pilot-acceptance-log.template.md`） | 待现场 | 待现场 | 8f3cc9e | 需真实课程试点并填写验收记录 |
| 08.5 | 确定开放范围 | 已完成 | 通过（test_release_maintenance_and_manifest：48 项追溯规则、缺失/额外/未完成/缺提交识别；test_production_environment_scripts：清单/镜像/网关校验） | 待现场（需结合现场容量、恢复与试点结果填写证据清单） | 待现场 | 8f3cc9e | 现场更新 `production-evidence-checklist.md` 签字门禁 |
| 08.6 | 完成生产化总体验收 | 已完成 | 通过（本地：48 项实施记录追溯、全量后端 3685 passed/135 skipped/0 failed、全量前端 2584 passed、构建/浏览器回归与隔离脚本验证；独立 MySQL 并发与功能回归通过） | 待现场（需同一发布版本从独立环境重建到真实试点） | 待现场 | 8f3cc9e,2a0c14e | 需学校目标环境完成最终现场总体验收 |

## 本地验证记录（2026-12-29）

| 验证项 | 命令/范围 | 结果 |
| --- | --- | --- |
| 后端 lint | `.venv/Scripts/python.exe -m ruff check app/` | 通过（All checks passed） |
| 新增/更新后端专项测试 | `pytest tests/automated/test_monitoring_center.py test_alerts_and_recovery.py test_ai_cost_and_degradation.py test_backup_and_restore_tools.py test_capacity_scripts.py test_production_environment_scripts.py test_release_maintenance_and_manifest.py test_scenario_scripts.py` | 65 passed（2026-12-29 修复后复跑） |
| 前端 lint | `npx eslint src e2e` | 通过 |
| 前端全量单测 | `npx vitest run --maxWorkers=2 --testTimeout=15000` | 230 files / 2584 tests passed |
| 前端构建 | `npm run build` | 通过（echarts 按需分包） |
| 前端依赖审计 | `npm audit --omit=dev --audit-level=high` | 无高危漏洞；存在 1 项 ECharts 5.6.0 中危 XSS 通告（GHSA-fgmj-fm8m-jvvx），记录为风险（升级官方修复版本需联网重新安装，当前环境网络不稳定） |
| 浏览器回归（模拟 API） | `npx playwright test e2e/three-roles-acceptance.spec.js`（Vite dev server 8080） | 3 passed（管理员监控桌面/移动、教师考试保障桌面/窄屏） |
| 数据库初始化/升级 | `scripts/verify_db_init_and_upgrade.py`（临时 SQLite） | 通过（空库/中断重入/历史副本计数一致） |
| 部署清单验证 | `scripts/verify_deployment_manifest.py --allow-template deploy/deployment-manifest.template.yaml` | 通过（ok=true，模板模式） |
| 宿主隔离静态检查 | `bash scripts/verify_host_isolation.sh` | 通过（Docker daemon 不可用，未加 `--require-live-containers`；容器实时检查待现场） |
| MySQL 并发测试 | `tests/automated/test_exam_deadline_mysql_concurrency.py`（独立临时 MySQL 8.0.45 端口 3307） | 4 passed（零跳过，真实行锁跨截止/换机/批量/扫描竞争） |
| MySQL 运维/AI 功能回归 | monitoring_center + alerts_and_recovery + ai_cost_and_degradation（独立 MySQL） | 33 passed |
| MySQL 初始化/漂移 | verify_db_init_and_upgrade 空库 + `alembic check`（独立 MySQL） | 通过（head 20261229_0003，单头，零漂移，basic 可用） |
| 独立审查修复回归 | 新增权限/心跳/缓冲补录/400 降级/备份安全/追溯/批次无提交等用例 | 通过（见 test_ai_cost_and_degradation、test_alerts_and_recovery、test_backup_and_restore_tools、test_release_maintenance_and_manifest、test_scenario_scripts、test_exam_assurance） |
| 考试/审计/AI 回归 | `pytest tests/automated/test_exam_assurance.py test_production_audit_exam.py test_ai_cost_and_degradation.py test_exam_deadline_mysql_concurrency.py`（SQLite 环境） | 17 passed, 4 skipped（MySQL 用例已由独立 MySQL 运行 4 passed） |
| 全量后端 SQLite 套件 | 20 组并行、各自 `--basetemp` / 独立日志，覆盖 `tests/automated` 全部 359 个测试文件 | 3685 passed, 135 skipped, 0 failed（含 DB/容器环境门控跳过；6 项首次失败均为测试替身签名/Windows 编码/旧请求编号/辅助会话计数兼容问题，修复后逐项复跑及未完成 4 组复跑全部通过；维护/发布 18 项复跑通过） |
| Docker/Compose 演练 | `docker info` | Docker daemon 不可用；容器、镜像、容量与异机演练待现场 |
| Playwright 既有回归 | `layout-regression.spec.js`、`dashboard-overflow.spec.js` | 36 passed / 5 failed（均为学生端既有页面，与本次改动文件无关；需现场/后续排查，记录为已知风险） |

## 已知风险与待现场事项

1. **Docker daemon、Registry、学校网络与真实备份设施在本机不可用**：03.2-03.4、03.6、04.2-04.4、04.6、05.2-05.6、06.3-06.4、06.6、08.2、08.3、08.4、08.6 的真实容器/目标服务器环境验收保持“待现场”。所有对应脚本、配置、模板、单元/模拟测试已交付。
2. **MySQL**：临时隔离 MySQL 8.0.45 已完成并发组（4 passed）、运维/AI 功能回归（33 passed）、空库初始化与 `alembic check` 零漂移；正式 CI MySQL 套件、历史库副本升级与 Redis 实机仍需在流水线/目标环境复核。
3. **容器化验收**：`verify_clean_deployment.py`、`verify_host_isolation.sh --require-live-containers`、`verify_image_supply.py --pull --smoke`、`verify_grading_interruption_recovery.py` 等需在隔离 Docker 主机与真实环境执行。
4. **外部 AI**：生产默认关闭；`/api/v1/ai-grading/status` 与 `AiGovernanceCostView.vue` 已展示受影响模块。任何真实付费调用需审批，本环境未进行。
5. **既有前端 e2e**：学生首页溢出与练习作答页 5 个既有 Playwright 用例失败，非本次页面改动范围，已记录待后续排查；不影响新页面浏览器验收。
6. **前端依赖通告**：ECharts 5.6.0 存在 1 项中危 XSS 通告（GHSA-fgmj-fm8m-jvvx，`npm audit --omit=dev --audit-level=high` 仍通过，未达高危阻断线）。图表仅渲染内部固定接口的数值与受控标签且 tooltip 限制在容器内；后续联网环境应升级到官方修复版本并复测构建与图表用例。
