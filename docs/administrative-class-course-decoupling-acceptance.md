# 行政班与课程解耦：实施与验收记录

状态：**本地代码实现与自动化验收完成（2026-10-21）**。对应[详细规格](administrative-class-course-decoupling-spec.md)。生产部署、真实业务库切换、目标服务器容量和真实课堂试点不在本记录已完成范围内。

2026-10-26 维护说明：下文测试数、head、截图、未提交状态和日期均保留原时点。后续迁移已继续向前，不能把 `20261019_0003` 当成当前终点，也不能把“工作区保护”理解为以后永不提交。现行运行见[开发指南](development.md)和[部署指南](deployment.md)，本轮文档覆盖见[维护清单](documentation-audit.md)。

## 已实现范围

### 数据与服务

- 新增跨学期的 `Major`、`AdministrativeClass` 和 `AdministrativeClassMembership`；数据库唯一键保证一名学生最多一条有效行政归属，退出和转班保留历史。
- 管理员具备专业/行政班建档、编辑、恢复、归档、成员加入、移出和行政转班操作；行政操作不调用课程同步、成绩修订或活动重算。
- 课程教学班增加独立 `code/name`，旧 `teaching_class_id` 可空且只作追溯。课程名单拥有独立事实，支持行政班选人、单个补选、固定预览、摘要重检和幂等确认。
- 行政转班、课程转班、课程移出分离。课程移出/转班检查进行中考试，保留原提交、评分版本和正式成绩；关闭学期或非教学中实例只读。
- 课程成绩选项补充 `course_id`，前端按课程关联真实授课实例，不用同名课程或标题推测。学生查看已发布分项、比例、总评和版本；最近任务反馈不冒充正式总评。
- 新增行政班练习榜及可见范围接口，使用累计练习快照和当前行政成员过滤。旧 `scope=offering` 保留兼容，新旧 `scope_id` 不混用。
- 教师行政榜范围按有效任课学生所属行政班求并集；该授权不扩大到课程成绩、提交源码、账号档案或课程实验。
- 行政班/学生导入使用新版 schema，班级档案模板明确专业编码、入学年份、行政班编码和班名；旧预览不能在 Worker 中按新语义执行。
- 学生实验目录不再强制内连接旧 `TeachingClass`；独立课程教学班使用自己的 `code/name`，共享实验仍通过 `OfferingExperiment` 发布。
- 作业/考试的 runtime 权限仍保留两层边界：先满足当前 `OfferingEnrollment`，再由任务自身的 all-enrolled、selected-classes 或 whitelist-only 受众规则收窄。最终回归补回了白名单缺失受众时的越权防护。

### 管理员、教师与学生页面

- 教务管理分为“专业与行政班 / 学期 / 旧数据归属核对”。旧数据映射逐项选择，预览后确认；修改逐人归属必须重新预览，显示的服务端冲突统计不被前端改写。
- 授课安排创建独立课程教学班，填写编码与名称；支持行政班与单个学生选人、预览、确认和带原因移出。归档/闭学期只读状态由接口字段驱动。
- 教师练习榜只显示“全平台 / 行政班”，行政班选项由后端授权范围提供；没有虚假的个人名次或写操作。
- 学生侧栏固定为首页、课程、作业、考试、实验、通知中心、自主练习、个人中心；个人中心位于底部分组。右上角菜单与侧栏共用 `/account/profile`。
- 学生个人中心栏目为账号资料 `tab=profile`、成长记录 `tab=growth`、界面偏好 `tab=preferences`、账号安全 `tab=security`。成长记录只在学生进入栏目时加载；练习记录页已删除成长请求和折叠区块。
- 排行榜改为“全平台 / 我的班级（教师为行政班）× 普通测试 / AI 综合”，展示真实 `podium`、本人摘要和名次窗口。范围、班级、评分类型和本人窗口写入 URL；切换时使旧请求失效。
- 学生课程详情保留课程资料和课程成绩栏目，旧资料/成绩地址根据课程参数跳转；独立学习记录列表与“我的教学班”学生入口移除，本人历史详情保留只读兼容。

### 演示数据与 E2E 数据

- `seed-demo` 显式创建 1 个大数据专业、6 个 2024 级行政班和 60 条行政成员关系；固定学生使用稳定学号。重复执行不静默重置已有其他行政归属。
- `seed_e2e.py` 幂等准备真实 `CourseOffering`、`OfferingEnrollment`、已发布课时、实验发布关系和可信评分版本。真实判题不会因缺少评分版本而误转人工复核。
- E2E 脚本从真实任务目录发现种子作业/考试/实验，避免假设数据库恰好存在全局 ID `1`；已完成的本地种子结果允许在重复执行时只读核对，不删除历史提交。
- 已同步更新 README、架构、教学升级、账号管理、成绩簿、实验、资料、Demo、手动测试、设计系统、上线门禁、生产证据、备份恢复和容量说明；本规格与 ADR 记录本地完成状态和生产边界。

## 验证证据

### 2026-10-21 简要验收后修复

- 修复 `PracticeScopeBoard` 在等待行政班范围请求时卸载、请求随后结束仍恢复初始化的问题。卸载标记同时阻断范围状态回写及后续路由监听注册；已注册的监听和榜单请求仍按原有逻辑失效。
- 新增 `PracticeScopeBoard.spec.js` 的 6 项生命周期回归，覆盖学生/教师、范围请求迟到成功/失败、正常切榜和卸载后停止监听。修复前 4 项迟到响应测试失败，修复后全部通过。
- 本次相关组件与页面回归共 `4 files / 38 passed`，前端 Lint、production build 和差异检查通过。此前完整测试结果仍为下方所列历史门禁结果，不将其解释为本次重新执行。
- 本次真实浏览器使用现有教师会话检查全平台榜、选择行政班、离开至工作台并返回，榜单正常显示，浏览器采集到的 error 日志为空。迟到响应的成功/失败时序由上述可控延迟组件测试验证。

### 2026-10-21 排行榜范围重试恢复修复

- 修复行政班范围首次加载失败后，点击“重试”只取得班级列表、没有重新选择班级和请求榜单的问题。初始化、路由变化与重试成功共用路由恢复和榜单加载逻辑，教师唯一班级自动选中，多个班级恢复URL指定项，学生恢复本人班级与名次窗口。
- 新增6项针对性回归：学生恢复、教师单班、教师多班、重试中卸载、再次失败、重试中路由变化。修复前3项恢复场景失败（榜单请求为0次），修复后通过；原有卸载后阻断请求/监听的保护继续通过。
- 本次实际运行 `PracticeScopeBoard.spec.js`、`practiceSocial.spec.js`、`ProfileView.spec.js`、`PracticeMineView.spec.js`，共 `4 files / 34 passed`；前端Lint、production build和差异检查通过。
- 本次使用组件可控失败/延迟响应验证恢复时序，未重新运行后端、全量前端、E2E或真实浏览器流程；下方完整门禁与截图仍是此前的验证证据。

### 最终门禁

| 验证 | 结果 | 证据 |
| --- | --- | --- |
| 前端全量检查（Lint + Vitest + production build） | `153 test files / 1344 passed`，Lint 与 build 通过 | `.runtime/administrative-class-20261020/full-frontend-check.log` |
| Playwright 完整 E2E | `149 passed, 1 skipped, 0 failed`；跳过项为实验管理仅一页时的分页自跳过 | `.runtime/administrative-class-20261020/full-e2e-final.log` |
| 后端完整自动化 | `2560 passed, 80 skipped, 0 failed`，耗时 45:04 | `.runtime/administrative-class-20261020/full-backend-tests-final.log` |
| 独立教学班实验目录 | `14 passed` | `.runtime/administrative-class-20261020/experiment-api-independent-offering.log` |
| 作业白名单/受众 runtime 权限 | `8 passed` | 当前终端回归；覆盖题面、自测与提交入口 |
| MySQL 行政唯一归属并发 | `1 passed` | `.runtime/administrative-class-20261020/administrative-mysql.log` |
| MySQL 空库受控升级 | base → `b4c5d6e7f890` → basic seed → `20261019_0003` | `.runtime/administrative-class-20261020/mysql-migration-upgrade.log` |
| OpenAPI 关键路径 | 10/10 存在 | `.runtime/administrative-class-20261020/openapi-contract-check.log` |
| 后端 Ruff | `All checks passed` | `.runtime/administrative-class-20261020/backend-ruff.log` |
| Alembic heads | 单一 head `20261019_0003` | `.runtime/administrative-class-20261020/alembic-heads.log` |
| Git diff 与文档链接 | 无空白错误；24 个 Markdown 文件、0 个失效相对链接 | `.runtime/administrative-class-20261020/git-diff-check.log`、`docs-link-check.log` |
| E2E seed 幂等 | 第二次执行无重复创建，关系保持就绪 | `.runtime/administrative-class-20261020/seed-e2e-idempotence.log` |

MySQL 验证使用名称以 `dai_test_admin_` 开头的临时空库和临时最小权限用户；测试后数据库与用户均已删除。它证明当前迁移链与数据库唯一约束可用，不等于现有业务库已完成备份或切换。

### 专项与历史验证

- 行政、排行、映射、导入、授课、教学迁移和任务范围专项：`45 passed, 1 skipped`；跳过项为缺少专有 MySQL 条件环境。
- 课程/受众/考试聚合/Dashboard 专题：`24 passed`。
- 权限与课程可见性相关专项：`56 passed`。
- 课程成绩 E2E：`7 passed`。
- 课程资料 E2E：`7 passed`。
- `test_seed_demo.py`：`4 passed`。
- 本机 Disposable MySQL 实际完成 `20261019_0001`—`20261019_0003` 升级；未执行生产降级。

### 真实浏览器截图索引

截图位于 `.runtime/administrative-class-20261020/screenshots/`。页面使用本地真实 API、Disposable MySQL 和 Demo 数据，不是静态 HTML 或 Mock：

| 截图 | 检查内容 |
| --- | --- |
| `admin-academics-desktop.png` / `admin-academics-mobile.png` | 专业、6 个行政班、成员数、三项教务栏目；手机端无页面级横向溢出 |
| `admin-migration-desktop.png` | 旧班级映射、待核对统计和逐项确认入口 |
| `admin-account-import-desktop.png` | 行政班/学生新版导入类型与模板入口 |
| `teacher-class-leaderboard-desktop.png` / `teacher-class-leaderboard-mobile.png` | 教师授权行政班、只读提示、真实排名和手机布局 |
| `student-class-leaderboard-desktop.png` / `student-class-leaderboard-mobile.png` | 学生“我的班级”、完整行政班名、真实前三名、本人摘要和榜单 |
| `student-profile-growth-desktop.png` / `student-profile-growth-mobile.png` | 个人中心成长栏目、打卡日历、徽章、成长曲线及移动端紧凑布局 |
| `student-course-catalog-desktop.png` / `student-course-catalog-mobile.png` | 课程目录、课程教学班、学期、教师、往期成绩入口；学期仅显示一次 |
| `student-course-grades-desktop.png` / `student-course-grades-mobile.png` | 课程内“课程成绩”、固定当前教学班和未发布成绩状态 |

课程目录和成绩使用 1440px 桌面与 390px 手机宽度复采；两个宽度的 `document.documentElement.scrollWidth` 均等于 viewport 宽度。截图脚本主动中止远程字体请求，故仅记录预期资源失败，无应用异常。

## 验收矩阵状态

| 范围 | 当前状态 | 说明 |
| --- | --- | --- |
| A01-A05 行政身份、归档、跨学期 | 通过 | SQLite 功能、迁移和专用 MySQL 并发均有证据 |
| C01-C09 合班、独立名单、移出转班、任务 | 通过 | 后端专项、前端交互和 E2E 通过 |
| G01-G03 历史成绩、课程转班、内容权限 | 通过 | 未重算、未删除既有成绩快照 |
| I01-I03 导入、旧预览、批次 | 通过 | SQLite schema/批次专项通过；真实学校 Excel 试点另列 |
| R01-R10 行政榜、教师授权、前三名、竞态 | 通过 | API 专项、前端全量和真实浏览器通过 |
| U01-U04 个人中心、成长迁移、响应式 | 通过 | 320/390/768/1280 等浏览器回归覆盖核心布局与键盘交互 |
| M01-M04 旧数据映射与迁移 | 通过 | 旧 ID、成绩快照、只读状态、冲突重检均有测试 |
| D01 文档一致性 | 通过 | 旧流程仅以历史/兼容说明出现；内部链接、head 和 API 路径已核对 |

## 兼容与数据保留

- 旧 `/student/offerings` 和独立学习记录列表跳转课程列表；旧资料/成绩链接有明确课程或授课实例参数时进入对应课程栏目。
- 旧本人历史提交详情保留只读兼容，返回入口指向对应任务，不回退到已取消的历史列表。
- `/courses/{id}/students` 继续兼容读取，但按 `OfferingEnrollment` 聚合；课程级新增、CSV 导入和删除返回 `409 COURSE_ROSTER_MOVED`。
- `/offerings/{offering_id}/students/preview` 加固定预览确认是课程名单写入口；确认前重检成员快照，后续行政班变化不会隐式追加入课。
- 旧 `scope=offering` 排行榜仍可兼容读取；学生/教师页面统一使用 `scope=administrative_class`，不会把旧范围 ID 直接解释成行政班 ID。
- 未删除已有资料、任务、提交、练习记录、评分版本或正式成绩；没有新增第二套课程成绩或练习排行系统。

## 本机已验收、生产仍待外部执行

- 对现有学校业务库执行备份、迁移前后逐表对账、待确认旧归属处理和受控切换。
- 在隔离试点环境上传真实 Excel，覆盖旧在途批次、凭据交付和课程名单确认。
- 在目标服务器完成容量阶梯测试、TLS、备份恢复演练、镜像回拉和真实课堂试点。
- 本轮没有调用付费 AI 服务、自动重判历史成绩、执行生产部署或清理历史数据。

## 工作区保护

开始实施前的状态、已有 diff 及未跟踪文件摘要保存在 `.runtime/administrative-class-20261019/baseline-*`。原有修改继续保留；未执行 Git reset/clean、未提交或发布、未删除历史业务数据。
