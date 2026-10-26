# 学生自主练习 UI 重构验收（2026-10-18）

> 历史记录：本文件描述当时版本。2026-10-20 起学生侧栏、排行榜范围和个人中心布局已按[行政班解耦实施规格](administrative-class-course-decoupling-spec.md)调整；旧课程教学班榜和旧练习栏目的截图只作历史对照，不代表当前实现。

2026-10-26 阅读说明：测试数、截图与命令均属于原实施记录，不是当前版本重新通过的结论。当前成长入口为 `/account/profile?tab=growth`，榜单按行政班授权；现状见[设计规范](dai-design-system-v2.md)，隔离测试见[开发指南](development.md#测试与质量检查)。

本次覆盖题库、练习记录、排行榜、作答页、提交反馈页，沿用平台墨绿配色。保留工作区已有修改，未执行数据库迁移、数据清理或 Git 提交。

## 实现

- 题库改为紧凑表格与手机纵向条目，默认 20 题一页；搜索、难度、完成状态、知识点和分页写入 URL，进入题目与返回时携带条件。
- 新增统一页头，保留「练习题库／练习记录／排行榜」栏目和唯一自主练习侧栏入口。
- CodeMirror 6 提供 Python 高亮、行号、自动缩进、撤销重做、全屏和 Ctrl/Cmd+Enter 提交；Tab 保留焦点导航。代码重置与离开使用平台确认框，刷新/关闭仍有浏览器未保存提示。
- 作答页桌面双栏，手机「题目／代码／结果」切换保留代码。反馈共享测试结果、AI 反馈、只读代码分区，保留异议及评分版本提示。排队/失败/额度状态不以零分替代。
- 练习记录以统计和提交列表为主，提供反馈与再次练习入口；成长内容默认折叠、首次打开加载；手机成长列表限制最近七天；修复徽章全局样式冲突。
- 学生排行榜分层筛选，突出个人名次与本人行；保留化名、加入/退出和快照时间。教师共用组件保持只读。
- 题库 API 增补 `meta.available_tags`，来自完整已发布题库，与当前筛选/分页无关，排除草稿和归档题目。
- 列表与作答采用请求序号隔离迟到响应，页面离开清理轮询；提交失败重试保留幂等请求 ID；反馈加载失败与提交失败分开显示。

## 自动化验证

| 范围 | 结果 |
| --- | --- |
| 前端全量 `npm test` | 149 文件、1324 项通过（随后新增生命周期测试并运行下列最终专项回归） |
| 最终练习专项回归 | 7 文件、50 项通过，含 URL 恢复、迟到响应、取消/确认重置、取消/确认离开、快速切题、重复提交、AI 未完成和教师只读 |
| `npm run lint` | 通过 |
| `npm run build` | 通过 |
| 后端标签、判题流程、榜单及管理接口 | 45 项通过，隔离测试数据库 |
| `git diff --check` | 通过 |

后端命令：

```sh
cd backend
env -u DAI_DATABASE_URL .venv/bin/python -m pytest \
  tests/automated/test_practice_catalog_tags.py \
  tests/automated/test_practice_grading_flow.py \
  tests/automated/test_practice_social_board.py \
  tests/automated/test_practice_admin_api.py -q --tb=short \
  --basetemp=/tmp/dai-practice-ui/pytest-regression2
```

日志保存于 `.runtime/practice-ui-20261018/`。既有依赖弃用/测试 JWT 提示未造成失败。E2E 脚本已同步新的名称、结构和折叠交互，但本次未运行 Playwright E2E 套件；真实浏览器交互由 Codex 浏览器完成。

## 真实浏览器检查

在本地真实服务和现有演示学生数据上验证桌面及 390×844 手机视口：

- 题库搜索与难度组合筛选，进入作答、返回及刷新恢复条件。
- CodeMirror 可编辑与 Python 高亮，手机切换保留代码；取消离开后保留编辑；确认重置恢复模板。
- 练习记录 → 独立反馈页，反馈中代码为只读；成长内容默认折叠并能展开。
- 全平台／班内与普通／AI 榜切换；个人名次和本人淡绿高亮；退出与重新加入验证后恢复原偏好。
- 手机作答、记录、排行榜页面宽度无横向溢出，提交按钮可见；相关控制台错误/警告为空。
- 本次没有向真实判题或 AI 服务新增提交；排队、额度、AI 不完整、重复提交与迟到响应通过自动化测试验证。当前真实题库只有一题；多页、完整标签和竞态依赖测试数据验证，不声称生产容量或真实 AI 重评验收。

截图目录：`.runtime/practice-ui-20261018/evidence/`。

| 页面 | 桌面截图 | 手机截图 |
| --- | --- | --- |
| 题库 | catalog-desktop.jpg | catalog-mobile.jpg |
| 作答 | solve-desktop.jpg | solve-mobile.jpg |
| 记录 | records-desktop.jpg | records-mobile.jpg |
| 排行榜 | leaderboard-desktop.jpg | leaderboard-mobile.jpg |
| 独立反馈 | submission-desktop.jpg | submission-mobile.jpg |

设计参考：[LeetCode 官方练习说明](https://support.leetcode.com/hc/en-us/articles/360012016874-Start-your-Coding-Practice)、[OnlineJudgeFE 题库源码](https://github.com/QingdaoU/OnlineJudgeFE/blob/master/src/pages/oj/views/problem/ProblemList.vue)、[Exercism Python 练习](https://exercism.org/tracks/python/exercises)。本轮采用结构参考和项目既有视觉规范。
