<!-- 版本: 1.0.0; 提交: 4fbbe97,883c8c9,a56d25f,44344d9,8f3cc9e,04da6b7,95d4592,649d283,2a0c14e,5cc5164,ca1b800,8dd3c0e,b59a41d,ba9b4e6,1a2e0b3,1d20933,94b9b3c,96b7824,81775b4,21f2015,856e182; 分支: fix/readiness-acceptance; 环境: 本地隔离验证环境（Windows, Python 3.12, SQLite, 隔离 Docker MySQL 8.4 + Redis 7.4, 真实后端 + Vite/Playwright 浏览器）; 生成时间: 2026-12-30 -->

# 生产化优化实施记录（48 项）

> 本记录与 `docs/production-readiness-plan.md` 的 48 个编号一一对应。状态列取值：
> 实现状态 `已完成/进行中/待开始/阻塞`；自动化测试 `通过/失败/未运行/不适用`；
> 隔离集成验证 `通过/部分通过/待现场/未运行/不适用`；现场验收 `待现场/通过/不适用/失败`。
> 本地隔离验证已完成全部自动化回归、隔离 Docker MySQL 8.4 + Redis 7.4 集成验证与真实后端 Playwright 浏览器验收；涉及目标服务器硬件/校园网/GPU/异机备份基础设施/真实课堂试点与外部 AI 付费审批的验收保持「待现场」，配套脚本、配置、模板和离线/模拟测试已交付。所有“通过”均来自实际执行的命令输出（见文末测试记录），未以占位或削弱断言代替。

| 编号 | 任务 | 实现状态 | 自动化测试 | 隔离集成验证 | 现场验收 | 关联提交 | 剩余问题 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 01.1 | 统一服务状态 | 已完成 | 通过（test_monitoring_center：服务三态/采样状态/零值未知/Worker 心跳分类与生命周期） | 部分通过（隔离 MySQL 8.4 + Redis 7.4 API 实测；目标机生产副本心跳待现场） | 待现场 | 883c8c9,1d20933 | 目标机 Docker 与真实副本心跳需现场采样 |
| 01.2 | 接口性能与业务结果历史趋势 | 已完成 | 通过（test_monitoring_center：窗口直方图合并后计算分位、采样缺口修正、分钟/小时汇总、跨整点、批次去重与落库失败计数） | 部分通过（隔离 MySQL 8.4 功能回归通过，真实后端浏览器图表验证通过；生产高并发采样待现场） | 待现场 | 883c8c9,04da6b7,5cc5164,ca1b800 | 生产保留期清理需现场核对磁盘增长 |
| 01.3 | 服务器与数据层指标 | 已完成 | 通过（test_monitoring_center：基础设施采样、采集失败保留最后有效、MySQL 池计数、慢查询摘要、历史序列） | 部分通过（隔离 MySQL 8.4 + Redis 7.4 采集；Linux /proc 需目标机核对） | 待现场 | 883c8c9 | Windows 本机缺少 /proc，Linux 目标机需复核采集值 |
| 01.4 | 统一队列与 Worker 视图 | 已完成 | 通过（test_monitoring_center：队列积压/最久等待/Redis 深度口径/Worker 副本详情；test_alerts_and_recovery：judge_stall 规则） | 部分通过（隔离 MySQL 8.4 + Redis 7.4 实测；全副本 Worker 运行态待现场） | 待现场 | 883c8c9 | 现场核对各 Worker 实际队列名与副本数 |
| 01.5 | 实验资源余量 | 已完成 | 通过（test_monitoring_center：租约/容器归属/过期待回收/未知归属；test_sandbox_instance_ownership 实例归属隔离；LabRuntimePanel kernel 标签前端测试） | 部分通过（隔离 MySQL 8.4 实测；真实生产容器与 GPU 租约待现场） | 待现场 | 883c8c9,a56d25f,94b9b3c | GPU 档位需逐卡现场验证 |
| 01.6 | 管理员操作路径 | 已完成 | 通过（MonitoringCenterView.spec；Playwright three-roles-acceptance/dashboard-overflow/layout-regression 46/46 通过；全量 Vitest 2584 项；ECharts 6.1.0 零生产漏洞） | 通过（真实后端 + 隔离 MySQL 8.4 + Redis 7.4 下 10 个管理员视图桌面 1440×900 与移动 390×844 零报错/零溢出/图表排版核验通过） | 待现场 | a56d25f,8f3cc9e,5cc5164,ca1b800 | 生产网关下复核窄屏与局部加载失败 |
| 01.7 | 验收判题积压场景 | 已完成 | 通过（test_scenario_scripts：积压评估断言；test_monitoring_center 队列归因） | 待现场（脚本已实现离线评估与现场驱动模式，需隔离运行环境暂停真实 Worker） | 待现场 | 8f3cc9e | 需在专用隔离环境执行 `verify_judge_backlog_scenario.py` 完整场景 |
| 02.1 | 分级告警 | 已完成 | 通过（test_alerts_and_recovery：默认规则、登录中断生命周期、考试保存异常、迁移字段/预算/备份规则） | 部分通过（SQLite 规则评估；真实故障触发与现场阈值校准待现场） | 待现场 | 883c8c9 | 05 容量数据出来后需现场校准阈值 |
| 02.2 | 独立通知渠道 | 已完成 | 通过（test_alerts_and_recovery：Webhook 签名/飞书 secret_env 签名/trust_env=False/投递前实时维护静默检查/企微/钉钉/SMTP 适配、静默抑制与恢复、重试退避耗尽、渠道配置校验；test_production_environment_scripts：站外探测状态机与 watchdog） | 部分通过（隔离 MySQL 8.4 + 模拟 HTTP/SMTP；真实渠道与主站停机独立探测待现场） | 待现场 | 883c8c9,8f3cc9e,1d20933 | 需部署独立站外探针与真实渠道凭据环境变量 |
| 02.3 | 请求、执行尝试与回执关联 | 已完成 | 通过（test_alerts_and_recovery：请求追踪链路/入队关联/日志脱敏；test_monitoring_center：日志按请求/任务/时间筛选与 monitoring:view 细分权限） | 部分通过（隔离 MySQL 8.4 追踪与日志文件；多 Worker 真实链路待现场） | 待现场 | 883c8c9,1d20933 | 需现场核对多副本日志汇聚 |
| 02.4 | 分类恢复任务与权限 | 已完成 | 通过（test_alerts_and_recovery：分类、预览、幂等、冲突、人工定分保护、细分权限；test_scenario_scripts：评分中断恢复评估） | 部分通过（SQLite 任务表；MySQL 并发恢复与 Kafka? 无，MySQL 行锁待专用库） | 待现场 | 883c8c9,8f3cc9e | MySQL 并发恢复需独立可丢弃库补充实测 |
| 02.5 | 验证降级与恢复 | 已完成 | 通过（test_scenario_scripts：五类故障观测评估与缺失/失败识别） | 待现场（需隔离环境注入 redis/db/worker/容器/通知故障） | 待现场 | 8f3cc9e | 需按 `verify_degradation_recovery.py --config` 现场执行并归档观测 |
| 02.6 | 验收评分中断与恢复 | 已完成 | 通过（test_scenario_scripts：人工分保持、告警送达、资源回收、迟到拒绝、三方一致评估） | 待现场（需真实实验评分任务与同批人工调分样本） | 待现场 | 8f3cc9e | 现场执行 `verify_grading_interruption_recovery.py` 并保留回执 |
| 03.1 | 可复现部署清单 | 已完成 | 通过（test_production_environment_scripts：模板校验、严格校验、占位/架构/预算/路径冲突/实例冲突、staging 隔离校验；prod/staging Compose 补齐实例身份/AI允许模块/日志卷与 staging 对象前缀） | 通过（模板、prod/staging `docker compose config` 与 staging 隔离离线校验全部通过；实际部署路径/端口重叠需现场） | 待现场 | 8f3cc9e,1d20933 | 现场填入真实摘要/备份目的地/资源复核值 |
| 03.2 | 网关与访问边界 | 已完成 | 通过（test_production_environment_scripts：Nginx 模板/安全头/匿名内部端点/版本实例头/伪造来源探测模拟，脚本禁用隐式代理 `trust_env=False`） | 待现场（需要真实学校网关、证书与校园网实测） | 待现场 | 8f3cc9e,ba9b4e6 | 证书续期告警与 HSTS 在真实终止层确认 |
| 03.3 | 代码执行隔离 | 已完成 | 通过（test_docker_socket_isolation + test_sandbox_instance_ownership：统一实例归属/容器卷前缀与生命周期核验；verify_host_isolation 修复运行时容器断言与 CRLF 解析并通过静态检查） | 部分通过（本机隔离容器校验脚本通过；三类真实沙箱运行时与 GPU 逐卡样本待现场） | 待现场 | 883c8c9,8f3cc9e,ba9b4e6,94b9b3c | 需在独立 Docker 主机执行 `verify_host_isolation.sh --require-live-containers` 与 GPU 逐卡验证 |
| 03.4 | 镜像供应与重建 | 已完成 | 通过（test_production_environment_scripts：镜像解析/evaluate_supply 缺镜像/错架构/摘要不符/回退不可用；环境版本 Legacy 本机 ID 与 V2 仓库摘要校验） | 待现场/CI（CI publish-images 已扩展来源标签、Registry 登录、回拉与运行；本地无生产 Registry 实测） | 待现场 | 8f3cc9e | 需在 CI/学校 Registry 实际 build/push/pull-back 并记录 digest 与架构 |
| 03.5 | 初始化与升级 | 已完成 | 通过（`scripts/verify_db_init_and_upgrade.py` SQLite 全流程：空库 bootstrap、单头 20261229_0003、ORM 零漂移、basic 可用、中断重入、历史副本前后计数一致；隔离 MySQL 8.4 全流程通过） | 通过（SQLite 与隔离 Docker MySQL 8.4 均完成空库 bootstrap、中断重入 `b4c5d6e7f890`、历史副本 `20261222_0001 -> 20261229_0003` 升级、行计数对账与零漂移） | 待现场 | 883c8c9,8f3cc9e,04da6b7 | 需在目标机生产 MySQL 执行真实历史备份副本演练 |
| 03.6 | 验收全新部署 | 已完成 | 通过（test_scenario_scripts：全新部署 HTTP 流程模拟、版本/实例漂移检测，脚本禁用隐式代理） | 待现场（需独立新环境与专用身份执行真实接口全流程） | 待现场 | 8f3cc9e,ba9b4e6 | 现场运行 `verify_clean_deployment.py` 并保存清单/回执 |
| 04.1 | 数据保护目标 | 已完成 | 不适用（设计目标定义于 docs/backup-restore.md 与部署清单） | 不适用（设计指标；由 04.6 演练实测） | 待现场 | 8f3cc9e | 需在现场按故障类型填报实测 RPO/RTO |
| 04.2 | 建立一致备份 | 已完成 | 通过（test_backup_and_restore_tools：AES-256-GCM 加密恢复点、清单校验和/完整性校验、文件/DB 归档、Redis 策略标记） | 部分通过（本地 SQLite 加密快照与完整性校验实测；MySQL binlog 一致快照待现场） | 待现场 | 8f3cc9e,8dd3c0e,81775b4 | 需在目标机验证 mysqldump/binlog 坐标、真实卷枚举与密钥历史 |
| 04.3 | 验证备份可用性 | 已完成 | 通过（test_backup_and_restore_tools：本地同步/校验/损坏与缺文件与错误密钥检测/增量链/上一恢复点清理；备份心跳 API 测试） | 部分通过（本地目标实测；S3/SFTP 异机与真实加密存储待现场） | 待现场 | 883c8c9,8f3cc9e,8dd3c0e,81775b4 | 需配置学校 S3/SFTP 与独立密钥并实测保留策略 |
| 04.4 | 演练整机恢复 | 已完成 | 通过（test_backup_and_restore_tools：错误目标拒绝、隔离恢复、旧会话失效审计、失败重跑拒绝、恢复后完整性门禁） | 部分通过（SQLite 恢复 + 文件校验实测；MySQL/Redis/容器恢复待现场） | 待现场 | 8f3cc9e,8dd3c0e,81775b4 | 现场验证 Redis 恢复或整体会话失效、容器/租约清理 |
| 04.5 | 对账教学数据 | 已完成 | 通过（test_backup_and_restore_tools：缺失/版本回退/状态冲突/重复/文件摘要/允许损失窗口与修复复测；reconcile_storage 摘要与隔离核验） | 部分通过（合成快照与本地 SQLite 实测；生产数据规模待现场） | 待现场 | 8f3cc9e,8dd3c0e | 现场按真实基准执行并归档差异明细 |
| 04.6 | 验收异机恢复 | 已完成 | 通过（test_backup_and_restore_tools：离线恢复演练、RPO/RTO 计算与严格阈值门禁） | 部分通过（本地异机目录演练；真实原机不可用场景待现场） | 待现场 | 8f3cc9e,8dd3c0e | 需在独立恢复机执行 `verify_offsite_restore.py` 并记录实测 RPO/RTO |
| 05.1 | 分级负载场景 | 已完成 | 通过（test_capacity_scripts：场景准备、账号/授课/环境/记录预检、脱敏报告与凭据隔离） | 部分通过（SQLite 小规模生成实测；200 人规模需现场） | 待现场 | 8f3cc9e | 需在专用测试班与独立账号上准备 40/100/200 场景 |
| 05.2 | 完整混合负载 | 已完成 | 通过（test_capacity_scripts：报告分位/交卷确认/评分完成/未知结果/预期拒绝字段；test_capacity_verifier 保留） | 待现场（需目标服务器 200 人 30 分钟真实压测） | 待现场 | 8f3cc9e | 需现场执行 `verify_school_capacity.py` 并保存报告/telemetry |
| 05.3 | 测定实验执行上限 | 已完成 | 通过（test_capacity_scripts：并发阶梯评估与 MockTransport 压测、拒绝/错误分类/释放探测） | 待现场（需真实 Docker/GPU 资源与实验任务） | 待现场 | 8f3cc9e | 现场运行 `verify_lab_execution_limits.py` 并逐卡给出 GPU 结论 |
| 05.4 | 教师与管理端并发 | 已完成 | 通过（test_capacity_scripts：并发教工/MockTransport 分页总数、跨班拒绝、快照可见与学生最终可见） | 待现场（需真实 HTTP/MySQL 与独立会话） | 待现场 | 8f3cc9e | 现场执行 `verify_staff_concurrent_load.py` |
| 05.5 | 定位瓶颈并复测 | 已完成 | 通过（test_capacity_scripts：报告可比性判断/差异列出、多轮稳定性泄漏与未回收识别） | 待现场（需实测前后报告与 telemetry.json 对比及多轮稳定性运行） | 待现场 | 8f3cc9e | 现场完成优化前后对比并归档 |
| 05.6 | 多班并行实验课 | 已完成 | 通过（test_capacity_scripts：回执-任务对账覆盖零样本/缺学生/全失败/中断/未知/混合不足） | 待现场（需目标服务器多班并行实验课与全量终态核对） | 待现场 | 8f3cc9e | 现场产出容量报告与可安排班级规模建议 |
| 06.1 | 统一截止时间与并发裁决 | 已完成 | 通过（test_exam_assurance：锁前/锁后跨截止的延时、换机、保存/批量、扫描竞争；test_exam_deadline_mysql_concurrency：隔离 MySQL 8.4 上 5 项全部通过、零跳过） | 通过（隔离 Docker MySQL 8.4 真实行锁并发与秒级 DATETIME 精度回归验证通过） | 待现场（生产 MySQL 版本/隔离级别与 CI MySQL job 待目标环境确认） | 883c8c9,44344d9,04da6b7,21f2015,2a3a8bf | 本地隔离 MySQL 已通过；CI MySQL 套件需流水线复核 |
| 06.2 | 考试保障视图与保存异常 | 已完成 | 通过（test_exam_assurance：修复 counts.grading 双重计数、异常记录/计数器/恢复/截止拒绝/保障统计与权限；ExamAssuranceView.spec；Playwright 教师保障页通过） | 通过（隔离 MySQL 8.4 + 真实后端回归通过） | 待现场 | 883c8c9,a56d25f,1d20933,21f2015 | 大名单分页与长时间运行明细归档需现场核对 |
| 06.3 | 集中开考与自动保存 | 已完成 | 通过（test_exam_capacity_scenario + test_capacity_verifier：修复闭包变量捕获、独立账号 Cookie/Token 刷新、换机双拒绝与覆盖门禁） | 待现场（30/100/200 名独立学生真实负载待现场） | 待现场 | 8f3cc9e,1a2e0b3 | 现场按 30/100/200 阶梯采集 P95/P99 与逐人版本 |
| 06.4 | 交卷高峰 | 已完成 | 通过（test_exam_capacity_scenario：verify_exam_capacity full-exam 交卷幂等/重试回执/换机/脱敏输出与覆盖门禁） | 部分通过（隔离 MySQL 8.4 并发重复交卷连续 5 轮通过，真实评分服务重启与故障注入待现场） | 待现场 | 8f3cc9e,1a2e0b3,2a3a8bf | 现场执行全流程并区分预期拒绝与正常错误 |
| 06.5 | 成绩变更核对 | 已完成 | 通过（test_exam_gradebook_reconciliation + test_capacity_scripts：成绩对账检测答案丢失/版本回退/重复计分/快照篡改/CSV 与 XLSX 导出一致性） | 部分通过（合成记录 + 本地 SQLite 对账；补考/重评/重新发布现场样本待验证） | 待现场 | 8f3cc9e,1a2e0b3 | 现场抽取真实补考/调分/异议发布版本对账 |
| 06.6 | 整场模拟考试验收 | 已完成 | 通过（test_exam_capacity_scenario + test_exam_gradebook_reconciliation + test_scenario_scripts；test_exam_assurance 保障与 ID 幂等） | 待现场（需目标规模整场模拟考试与逐人官方成绩核对） | 待现场 | 8f3cc9e,1a2e0b3 | 现场运行 `verify_exam_gradebook_reconciliation.py` 并归档 |
| 07.1 | 核对启用范围 | 已完成 | 通过（test_ai_production_hardening + test_ai_cost_and_degradation + test_ai_governance_gate：关闭/缺凭据/未登记模块一律 fail-closed、practice_worker 零外呼收口、真实 Worker 心跳与允许清单判定） | 部分通过（隔离 MySQL 8.4 + 模拟传输层零外呼；真实服务无请求验证待现场） | 待现场 | 44344d9,96b7824 | 需现场审批与供应方范围确认 |
| 07.2 | 用量与成本台账 | 已完成 | 通过（test_ai_production_hardening + test_ai_cost_and_degradation：全调用链 metrics_sink/bind_accounting_engine 绑定、usage 缺失不计 0 元、预算时区窗口/截断/非有限计价校验、账单核对与调整） | 部分通过（隔离 MySQL 8.4 + MockTransport；真实供应方账单抽样待现场） | 待现场 | 44344d9,96b7824 | 需在开放范围后用真实账单抽样核对 |
| 07.3 | 评分质量与积压监控 | 已完成 | 通过（test_ai_production_hardening + test_ai_cost_and_degradation：业务校验失败/未采用回写 evidence_failed/not_adopted、ai-overview 汇总；AiGovernanceCostView 筛选修复与全量 Vitest 通过） | 部分通过（隔离 MySQL 8.4 + 真实后端浏览器验证通过；真实队列与事件待现场） | 待现场 | 44344d9,a56d25f,ca1b800,96b7824 | 需现场观察真实模型/规则版本异常增长 |
| 07.4 | 服务降级 | 已完成 | 通过（test_ai_production_hardening + test_ai_cost_and_degradation：超时/限流降级、失败分类、人工分保护与补录、practice 禁用退还预扣额度） | 部分通过（MockTransport 模拟；真实超时/额度耗尽待现场） | 待现场 | 44344d9,96b7824 | 需在审批后使用隔离模拟供应方完成现场演练 |
| 07.5 | AI 评分与人工接管验收 | 已完成 | 通过（test_ai_production_hardening 8 项 + test_ai_cost_and_degradation + test_ai_rubrics/test_ai_governance_gate + verify_ai_grading_degradation 回归全部通过） | 待现场（需学校选定 AI 范围与模拟/真实调用验收；观测字段包含实际尝试、台账、回执、复核状态与最终成绩） | 待现场 | 44344d9,04da6b7,96b7824 | 真实外部 AI 调用需审批授权，本环境未进行付费调用 |
| 08.1 | 固定发布版本与证据 | 已完成 | 通过（test_release_maintenance_and_manifest：发布清单关联提交/CI/迁移/镜像/备份/健康副本与队列/版本差异识别） | 部分通过（本地仓库/测试库；真实 Registry 与生产副本核对待现场） | 待现场 | 8f3cc9e | 需在发布候选版生成 release-manifest 并归档 CI 结果 |
| 08.2 | 演练停写、升级与回退 | 已完成 | 通过（test_maintenance_fence 10 项 + test_alerts_and_recovery + test_release_maintenance_and_manifest：冷启动 fail-closed、代次并发锁、白名单收口、只读副作用拦截、Worker 统一复用 SessionLocal、迁移/回退前先进入 migrating 且失败保持停写） | 通过（SQLite 与隔离 MySQL 8.4 全项维护停写与演练脚本回归通过；真实服务切换/迁移中断待现场） | 待现场 | 883c8c9,8f3cc9e,ca1b800,b59a41d,856e182 | 现场执行 `verify_release_and_rollback.py` 并核对在途任务 |
| 08.3 | 验证三端业务 | 已完成 | 通过（test_release_maintenance_and_manifest；Playwright three-roles-acceptance + dashboard-overflow + layout-regression 共 46/46 通过；全量前端 Vitest 2584 项通过） | 部分通过（223 项含接口替身和真实服务，Notebook 提交评分使用独立 Linux API 与 Kernel Worker） | 待现场 | a56d25f,8f3cc9e,5cc5164,ca1b800,657e9c2 | 需在目标环境运行 `verify_three_roles_acceptance.py --with-browser` |
| 08.4 | 完成试点班验收 | 已完成 | 不适用（真实课堂试点依赖现场执行；已交付 `docs/pilot-acceptance-log.template.md`） | 待现场 | 待现场 | 8f3cc9e | 需真实课程试点并填写验收记录 |
| 08.5 | 确定开放范围 | 已完成 | 通过（test_release_maintenance_and_manifest：48 项追溯规则、缺失/额外/未完成/缺提交识别；test_production_environment_scripts：清单/镜像/网关校验） | 待现场（需结合现场容量、恢复与试点结果填写证据清单） | 待现场 | 8f3cc9e | 现场更新 `production-evidence-checklist.md` 签字门禁 |
| 08.6 | 完成生产化总体验收 | 已完成 | 通过（本地：48 项追溯通过、原基线后端 364 个文件 3751 passed/135 skipped/0 failed、全量前端 230 个文件 2584 passed/0 生产依赖漏洞、Playwright 223 项通过，含模拟与真实接口、隔离 MySQL 8.4 并发/功能/迁移升级全部通过） | 部分通过（本地隔离 MySQL 8.4 + Redis 7.4 + 真实后端浏览器全绿；同一发布版本目标机重建与真实试点待现场） | 待现场 | 8f3cc9e,2a0c14e,856e182 | 需学校目标环境完成最终现场总体验收 |

## 本地验证记录（2026-12-30）

| 验证项 | 命令/范围 | 结果 |
| --- | --- | --- |
| 后端 lint | `.venv/Scripts/python.exe -m ruff check app/ <变更脚本与测试>` | 通过（All checks passed） |
| 全量后端 SQLite 套件 | `c587b6c` 所记基线覆盖 `tests/automated` 全部 364 个测试文件（12 组分批独立 `--basetemp` + 专项复跑） | 3751 passed, 135 skipped, 0 failed（含 DB/Docker 环境门控跳过） |
| MySQL 8.4 并发组 | `tests/automated/test_exam_deadline_mysql_concurrency.py`（隔离 Docker MySQL 8.4） | 5 passed, 0 skipped（真实行锁跨截止/换机/批量/扫描竞争/重复交卷释放行锁） |
| MySQL 8.4 运维/AI/维护/考试/沙箱回归 | `test_monitoring_center`、`test_alerts_and_recovery`、`test_ai_cost_and_degradation`、`test_ai_production_hardening`、`test_maintenance_fence`、`test_exam_assurance`、`test_sandbox_instance_ownership`（隔离 MySQL 8.4） | 68 passed, 0 failed（修复 `test_exam_assurance` DATETIME 微秒与 `maintenance_service` Worker `SessionLocal` 后全绿） |
| MySQL 8.4 初始化与迁移升级 | `scripts/verify_db_init_and_upgrade.py --confirm-disposable`（隔离 MySQL 8.4 与 SQLite） | 全部通过（空库 bootstrap、单头 `20261229_0003`、零漂移、basic 可用、`b4c5d6e7f890` 中断重入、历史副本 `20261222_0001 -> 20261229_0003` 行计数一致） |
| 前端 lint | `npx eslint src e2e` | 通过 |
| 前端全量单测 | `npx vitest run --maxWorkers=2 --testTimeout=15000` | 230 files / 2584 tests passed |
| 前端构建 | `npm run build` | 通过（ECharts 6.1.0 按需分包） |
| 前端依赖审计 | `npm audit --omit=dev` | 0 vulnerabilities（已升级 `echarts` 至 `6.1.0`，清零中危通告） |
| Playwright 浏览器回归 | `657e9c2` 的全部 `frontend/e2e` 用例，含模拟接口与隔离 Linux 后端、MySQL 8.4、Redis 7.4 | 223 passed, 0 failed。`experiment-flow.spec.js` 在不同主机名的 API 和 Kernel Worker 容器中完成单元格运行、提交与评分 |
| Compose 与部署清单校验 | `docker compose -f docker-compose.prod.yml config --quiet`、合并 `docker-compose.staging.yml`、`scripts/verify_deployment_manifest.py --manifest deploy/deployment-manifest.template.yaml --allow-template --staging-compose docker-compose.staging.yml` | 全部通过（ok=true，staging_errors=[]） |
| 宿主隔离与密钥扫描 | `bash scripts/verify_host_isolation.sh`、`python scripts/check_secrets.py` | 全部通过（静态/代理隔离检查通过，密钥扫描零命中） |

## 已知风险与待现场事项

1. **目标生产服务器、校园网、Registry、GPU 与异机备份设施需现场执行**：03.2-03.4、03.6、04.2-04.4、04.6、05.2-05.6、06.3-06.4、06.6、08.3-08.6 的真实目标环境验收保持“待现场”。所有对应脚本、配置、模板与离线/隔离测试均已修复并通过。
2. **正式 CI MySQL 流水线与真实多副本拓扑**：本地隔离 Docker MySQL 8.4 已完整验证并发组、功能回归与空库/中断/历史迁移升级；上线前仍需在 CI 与目标环境复核真实多副本 Worker 心跳与生产数据规模。
3. **容器化与隔离宿主机演练**：`verify_clean_deployment.py`、`verify_host_isolation.sh --require-live-containers`、`verify_image_supply.py --pull --smoke`、`verify_grading_interruption_recovery.py` 等需在隔离 Docker 目标机与真实三类沙箱容器运行时执行。
4. **外部 AI**：生产默认关闭且 fail-closed；`/api/v1/ai-grading/status` 与 `AiGovernanceCostView.vue` 已展示受影响模块与真实 Worker 心跳。任何真实付费调用与真实账单抽样需现场审批授权，本环境未进行付费调用。
