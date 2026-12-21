import { describe, expect, it } from 'vitest'
import {
  buildMoreMenu,
  buildProgressCells,
  buildTaskRows,
  buildTaskRow,
  examScheduleText,
  isEffectiveNotice,
  isWritableOffering,
  needsProctorCounts,
  normalizeExamCounts,
  pickCurrentExam,
  scopedAnnouncements,
  scopedRecentSubmissions,
  scopedWorkItems,
  sumWorkItems,
  taskEntityId,
  withDashboardContext,
} from '../dashboardUi.js'

const offering = { id: 11, course_id: 2 }

describe('dashboardUi 工作台视图模型', () => {
  it('跳转上下文保留原始 action 查询参数并追加 from=dashboard 与 offering_id', () => {
    expect(withDashboardContext('/teacher/assignments/7/edit', offering)).toBe('/teacher/assignments/7/edit?from=dashboard&offering_id=11')
    expect(withDashboardContext('/teacher/submissions/unified?kind=experiment&entry_id=21&status=pending_grading', offering))
      .toBe('/teacher/submissions/unified?kind=experiment&entry_id=21&status=pending_grading&from=dashboard&offering_id=11')
    expect(withDashboardContext('/teacher/ai-grading?kind=exam', offering)).toBe('/teacher/ai-grading?kind=exam&from=dashboard&offering_id=11')
    // Arbitrary external or admin targets are never accepted as workbench return targets.
    expect(withDashboardContext('https://example.com', offering)).toBe('')
    expect(withDashboardContext('//example.com/teacher', offering)).toBe('')
    expect(withDashboardContext('/admin/users', offering)).toBe('')
    expect(withDashboardContext('/teacher', offering)).toBe('/teacher?from=dashboard&offering_id=11')
  })

  it('任务按显式 offering_id 归属过滤；显式 null 的模板任务不混入，旧数据按课程兜底', () => {
    const items = [
      { id: 1, offering_id: 11, course_id: 2 },
      { id: 2, offering_id: 12, course_id: 2 },
      { id: 3, offering_id: null, course_id: 2 },
      { id: 4, course_id: 2 },
      { id: 5, course_id: 3 },
    ]
    expect(scopedWorkItems(items, offering).map((item) => item.id)).toEqual([1, 4])
    expect(scopedWorkItems(items, null)).toEqual([])
    expect(scopedRecentSubmissions(items, offering).map((item) => item.id)).toEqual([1, 4])
    expect(scopedRecentSubmissions(items, null)).toEqual([])
  })

  it('公告按当前课程的课程公告、当前教学班公告与全局公告收窄', () => {
    const notices = [
      { id: 1, scope: 'course', course_id: 2 },
      { id: 2, scope: 'course', course_id: 3 },
      { id: 3, scope: 'offering', offering_id: 11, course_id: 2 },
      { id: 4, scope: 'offering', offering_id: 12, course_id: 2 },
      { id: 5, scope: 'global' },
      { id: 6, scope: 'offering', course_id: 2 },
      { id: 7, scope: 'offering', course_id: 3 },
    ]
    // Unattributed legacy class announcements (id 6) are withheld instead of
    // risking showing a sibling class's notice on this workbench.
    expect(scopedAnnouncements(notices, offering).map((item) => item.id)).toEqual([1, 3, 5])
    // 没有当前教学班时不回退成全量，也不把全局公告冒充班级内容填充空页。
    expect(scopedAnnouncements(notices, null)).toEqual([])
  })

  it('公告生效判断：未来不可见、到期点不可见、发布时刻可见', () => {
    const now = Date.parse('2026-12-17T12:00:00Z')
    expect(isEffectiveNotice({ published_at: '2026-12-17T12:00:01Z' }, now)).toBe(false)
    expect(isEffectiveNotice({ published_at: '2026-12-17T12:00:00Z' }, now)).toBe(true)
    expect(isEffectiveNotice({ published_at: '2026-12-17T11:00:00Z', expires_at: '2026-12-17T12:00:00Z' }, now)).toBe(false)
    expect(isEffectiveNotice({ published_at: '2026-12-17T11:00:00Z', expires_at: '2026-12-17T12:00:01Z' }, now)).toBe(true)
    expect(isEffectiveNotice({ published_at: null }, now)).toBe(false)
  })

  it('任务行从真实聚合字段派生类型/名称/截止/提交/待处理与动作', () => {
    const deadline = buildTaskRow({
      kind: 'deadline', id: 7, title: '向量标准化', detail: '34/60 已提交', time_at: '2026-12-22T07:59:00Z',
      route: '/teacher/assignments/7/edit',
    }, { offering, index: 0 })
    expect(deadline).toMatchObject({
    typeLabel: '作业', name: '向量标准化', submissionText: '34/60 人已交', pendingText: '26 人未交',
      actionLabel: '看名单', actionDisabled: false,
    })

    const grading = buildTaskRow({
      kind: 'experiment_review', id: 21, title: '列表与字典 · 18 份提交待评分', detail: '共 18 份等待教师反馈',
      status: 'pending_grading', task_type: 'experiment', count: 18, total: 18, time_at: '2026-11-10T18:00:00Z',
      route: '/teacher/submissions/unified?kind=experiment&entry_id=21&status=pending_grading',
    }, { offering, readonly: true })
    expect(grading).toMatchObject({
      typeLabel: '实验', name: '列表与字典', submissionText: '共 18 份等待教师反馈', pendingText: '18 份待批改',
      actionLabel: '批改', actionDisabled: true, deadlineText: '—',
    })
    expect(grading.target).toContain('from=dashboard&offering_id=11')

    const ai = buildTaskRow({
      kind: 'ai_review', id: 51, title: 'AI 评分待复核 · 7 份', detail: '缺失成绩填充 · 模型已给出建议分',
      status: 'review_required', count: 7, route: '/teacher/ai-grading?kind=assignment',
    }, { offering, index: 2 })
    expect(ai).toMatchObject({
      typeLabel: '作业', name: '缺失成绩填充', submissionText: '模型已给出建议分',
      pendingText: '7 份待复核', actionLabel: '复核', deadlineText: '—',
    })

    const exam = buildTaskRow({
      kind: 'ai_review', id: 52, title: 'AI 评分待复核 · 6 份', detail: '期中测验 · 函数与数据结构 · 模型已给出建议分',
      status: 'review_required', task_type: 'exam', count: 6, route: '/teacher/ai-grading?kind=exam',
    }, { offering })
    expect(exam.typeLabel).toBe('考试')
    // Exam titles may themselves contain " · "; only the AI hint suffix is stripped.
    expect(exam.name).toBe('期中测验 · 函数与数据结构')
    expect(exam.submissionText).toBe('模型已给出建议分')

    const release = buildTaskRow({
      kind: 'exam_release', id: 4, title: '考试待发布 · 待发布成绩变化', status: 'pending_release',
      route: '/teacher/exams/4/grades',
    }, { offering })
    expect(release.actionLabel).toBe('查看成绩')
    expect(release.actionDisabled).toBe(false)
  })

  it('待处理/待批改/待复核汇总优先使用 total，并只统计对应状态', () => {
    const items = [
      { id: 1, status: 'pending_grading', count: 5, total: 12 },
      { id: 2, status: 'pending_grading', count: 3 },
      { id: 3, status: 'review_required', count: 4, total: 6 },
      { id: 4, kind: 'deadline' },
      { id: 5, status: 'pending_release' },
    ]
    expect(sumWorkItems(items, 'pending_grading')).toBe(15)
    expect(sumWorkItems(items, 'review_required')).toBe(6)
    expect(sumWorkItems(items)).toBe(15 + 6 + 1 + 1)
  })

  it('可发布教学班仅包含真实可写且属于当前教师的选项', () => {
    expect(isWritableOffering({ id: 1, status: 'active', read_only: false, teacher_id: 1 }, 1)).toBe(true)
    expect(isWritableOffering({ id: 2, status: 'active', read_only: true, teacher_id: 1 }, 1)).toBe(false)
    expect(isWritableOffering({ id: 3, status: 'archived', read_only: false, teacher_id: 1 }, 1)).toBe(false)
    expect(isWritableOffering({ id: 4, status: 'active', read_only: false, teacher_id: 2 }, 1)).toBe(false)
    expect(isWritableOffering({ id: 5, status: 'active', read_only: false, teacher_id: 2, can_write: true }, 1)).toBe(true)
    expect(isWritableOffering({ id: 6, status: 'active', read_only: false, can_write: false }, 1)).toBe(false)
  })

  it('当前考试优先进行中（收卷更早者），其次计划考试、最近结束的考试；过滤草稿与别班', () => {
    const now = Date.parse('2026-12-17T12:00:00Z')
    const exams = [
      { id: 1, offering_id: 11, status: 'draft', title: '草稿' },
      { id: 2, offering_id: 12, status: 'published', title: '别班', start_at: new Date(now - 1000).toISOString(), end_at: new Date(now + 10000).toISOString() },
      { id: 3, offering_id: 11, status: 'published', title: '快结束', start_at: new Date(now - 60000).toISOString(), end_at: new Date(now + 60000).toISOString() },
      { id: 4, offering_id: 11, status: 'published', title: '晚结束', start_at: new Date(now - 60000).toISOString(), end_at: new Date(now + 120000).toISOString() },
      { id: 5, offering_id: 11, status: 'published', title: '计划', start_at: new Date(now + 60000).toISOString(), end_at: new Date(now + 120000).toISOString() },
      { id: 6, offering_id: 11, status: 'published', title: '已结束', start_at: new Date(now - 120000).toISOString(), end_at: new Date(now - 60000).toISOString() },
    ]
    expect(pickCurrentExam(exams, 11, now).title).toBe('快结束')
    expect(pickCurrentExam(exams.filter((exam) => exam.title !== '快结束' && exam.title !== '晚结束'), 11, now).title).toBe('计划')
    expect(pickCurrentExam(exams.filter((exam) => ['已结束', '计划'].includes(exam.title)), 11, now).title).toBe('计划')
    expect(pickCurrentExam(exams.filter((exam) => exam.title !== '计划'), 11, now).title).toBe('快结束')
    expect(pickCurrentExam(exams.filter((exam) => ['已结束', '草稿', '别班'].includes(exam.title)), 11, now).title).toBe('已结束')
    expect(pickCurrentExam([], 11, now)).toBeNull()
  })

  it('考试时间文案区分统一收卷与个人计时最晚入场', () => {
    const exam = { start_at: '2026-12-17T09:00:00Z', end_at: '2026-12-17T10:30:00Z', timing_mode: 'unified' }
    const unified = examScheduleText(exam)
    expect(unified).toContain('开考 –')
    expect(unified).toContain('统一收卷')
    expect(examScheduleText({ ...exam, timing_mode: 'per_student' })).toContain('最晚入场')
    expect(examScheduleText({ start_at: null, end_at: null })).toBe('未设置考试时间')
  })

  it('考试计数优先统一快照字段；旧字段可由只读监考汇总补齐，不伪造未知值', () => {
    const modern = {
      in_progress_count: 1, submitted_total: 1, not_entered_count: 58, eligible_count: 60,
    }
    expect(normalizeExamCounts(modern)).toEqual({ inProgress: 1, submitted: 1, notEntered: 58 })
    expect(needsProctorCounts(modern)).toBe(false)

    const legacy = { expected_count: 60, participant_count: 1 }
    expect(normalizeExamCounts(legacy)).toEqual({ inProgress: null, submitted: 1, notEntered: null })
    expect(needsProctorCounts(legacy)).toBe(true)
    expect(normalizeExamCounts(legacy, { totals: { in_progress: 1, submitted_total: 1 } })).toEqual({
      inProgress: 1, submitted: 1, notEntered: 58,
    })
    expect(normalizeExamCounts({ in_progress_count: null, submitted_total: 0, not_entered_count: null })).toEqual({
      inProgress: null, submitted: 0, notEntered: null,
    })
  })

  it('进度块仅在三类计数完整时按真实人数生成；超出上限按最大余数法等比压缩', () => {
    expect(buildProgressCells({ inProgress: 1, submitted: 1, notEntered: 58 })).toHaveLength(60)
    expect(buildProgressCells({ inProgress: 1, submitted: 1, notEntered: 58 }).filter((cell) => cell === 'not-entered')).toHaveLength(58)
    expect(buildProgressCells({ inProgress: 1, submitted: null, notEntered: 58 })).toEqual([])
    expect(buildProgressCells({ inProgress: null, submitted: null, notEntered: null })).toEqual([])
    expect(buildProgressCells({ inProgress: 0, submitted: 0, notEntered: 0 })).toEqual([])
    const compressed = buildProgressCells({ inProgress: 10, submitted: 20, notEntered: 70 }, 12)
    expect(compressed).toHaveLength(12)
    expect(compressed.filter((cell) => cell === 'in-progress')).toHaveLength(1)
    expect(compressed.filter((cell) => cell === 'submitted')).toHaveLength(3)
    expect(compressed.filter((cell) => cell === 'not-entered')).toHaveLength(8)
  })

  it('A08 次要动作实体 id 只从可信归属字段读取，AI 复核旧数据不误用评分记录 id', () => {
    expect(taskEntityId({ kind: 'deadline', id: 7 })).toBe('7')
    expect(taskEntityId({ kind: 'assignment_grading', id: 8 })).toBe('8')
    expect(taskEntityId({ kind: 'exam_release', id: 9 })).toBe('9')
    expect(taskEntityId({
      kind: 'experiment_review', id: 22,
      route: '/teacher/submissions/unified?kind=experiment&entry_type=module&entry_id=22&status=pending_grading',
    })).toBe('22')
    expect(taskEntityId({
      kind: 'ai_review', id: 501, route: '/teacher/ai-grading?kind=assignment',
      filter: { target: 'ai_grading', kind: 'assignment', entry_id: 51 },
    })).toBe('51')
    expect(taskEntityId({ kind: 'ai_review', id: 501, route: '/teacher/ai-grading?kind=assignment' })).toBeNull()
  })

  it('A08 作业菜单保留常用动作，危险动作带分隔且在只读时禁用', () => {
    const item = {
      kind: 'deadline', id: 7, title: '向量标准化', status_group: 'deadline',
      route: '/teacher/assignments/7/edit',
    }
    const normal = buildMoreMenu(item, { offering })
    expect(normal.map((entry) => entry.label)).toEqual(['编辑作业', '调整截止时间', '查看提交', '取消发布'])
    expect(normal[0]).toMatchObject({
      kind: 'navigate', disabled: false,
      target: '/teacher/assignments/7/edit?from=dashboard&offering_id=11',
    })
    expect(normal[1]).toMatchObject({
      kind: 'navigate',
      target: '/teacher/assignments/7/edit?panel=schedule&from=dashboard&offering_id=11',
    })
    expect(normal[2]).toMatchObject({
      kind: 'navigate',
      target: '/teacher/submissions/unified?kind=assignment&entry_id=7&status=all&from=dashboard&offering_id=11',
    })
    expect(normal[3]).toMatchObject({
      kind: 'unpublish', danger: true, dividerBefore: true, disabled: false,
    })
    expect(normal.slice(0, 3).some((entry) => entry.label === '看名单')).toBe(false)

    const readonly = buildMoreMenu(item, { offering, readonly: true })
    expect(readonly.map((entry) => [entry.label, entry.disabled])).toEqual([
      ['编辑作业', true], ['调整截止时间', true], ['查看提交', false], ['取消发布', true],
    ])
  })

  it('A08 实验/考试/AI 复核菜单仅指向现有路由并保留原始 entry 过滤上下文', () => {
    const experiment = {
      kind: 'experiment_review', id: 22, status: 'pending_grading', task_type: 'experiment',
      route: '/teacher/submissions/unified?kind=experiment&course_id=2&status=pending_grading&entry_type=module&entry_id=22',
    }
    expect(buildMoreMenu(experiment, { offering }).map((entry) => [entry.label, entry.target])).toEqual([
      ['查看全部提交', '/teacher/submissions/unified?kind=experiment&course_id=2&status=all&entry_type=module&entry_id=22&from=dashboard&offering_id=11'],
      ['查看实验列表', '/teacher/experiments?from=dashboard&offering_id=11'],
    ])

    const legacyAi = { kind: 'ai_review', id: 501, status: 'review_required', route: '/teacher/ai-grading?kind=assignment' }
    expect(buildMoreMenu(legacyAi, { offering }).map((entry) => entry.label)).toEqual(['查看全部复核记录'])
    expect(buildMoreMenu(legacyAi, { offering })[0].target).not.toContain('/assignments/501/')

    const examAi = {
      kind: 'ai_review', id: 502, status: 'review_required', task_type: 'exam',
      route: '/teacher/ai-grading?kind=exam',
      filter: { kind: 'exam', entry_id: 31 },
    }
    expect(buildMoreMenu(examAi, { offering }).map((entry) => [entry.label, entry.target])).toEqual([
      ['查看全部复核记录', '/teacher/ai-grading?kind=exam&status=all&from=dashboard&offering_id=11'],
      ['查看考试成绩', '/teacher/exams/31/grades?from=dashboard&offering_id=11'],
      ['查看监考记录', '/teacher/exams/31/proctor?from=dashboard&offering_id=11'],
      ['查看考试列表', '/teacher/exams?from=dashboard&offering_id=11'],
    ])

    const examRelease = { kind: 'exam_release', id: 31, status: 'pending_release', task_type: 'exam' }
    expect(buildMoreMenu(examRelease, { offering }).map((entry) => entry.label)).toEqual(['查看监考记录', '查看考试列表'])
  })

  it('同一作业的截止、待批改、待人工与 AI 待复核合并为同一行，动作去向各自独立', () => {
    const items = [
      {
        kind: 'deadline', id: 10, title: '向量标准化', detail: '34/60 已提交',
        course_id: 2, offering_id: 11, route: '/teacher/assignments/10/edit', task_type: 'assignment',
      },
      {
        kind: 'assignment_grading', id: 10, title: '向量标准化 · 3 份提交待评分',
        status: 'pending_grading', task_type: 'assignment', count: 3, total: 3,
        course_id: 2, offering_id: 11, route: '/teacher/submissions/unified?kind=assignment&entry_id=10&status=pending_grading',
      },
      {
        kind: 'assignment_manual_review', id: 10, title: '向量标准化 · 2 份待人工评定',
        status: 'review_required', task_type: 'assignment', count: 2, total: 2,
        pending_text: '2 份待人工评定', course_id: 2, offering_id: 11,
        filter: { kind: 'assignment', status: 'review_required', review_kind: 'manual', entry_id: 10 },
        route: '/teacher/submissions/unified?kind=assignment&status=review_required&review_kind=manual&entry_id=10',
      },
      {
        kind: 'ai_review', id: 90, title: 'AI 评分待复核 · 6 份', detail: '向量标准化 · 模型已给出建议分',
        status: 'review_required', task_type: 'assignment', count: 6, total: 6,
        course_id: 2, offering_id: 11,
        filter: { target: 'ai_grading', kind: 'assignment', status: 'review_required', entry_id: 10 },
        route: '/teacher/ai-grading?kind=assignment',
      },
    ]
    const rows = buildTaskRows(items, { offering })
    expect(rows).toHaveLength(1)
    const row = rows[0]
    expect(row.name).toBe('向量标准化')
    expect(row.gradingCount).toBe(3)
    expect(row.manualReviewCount).toBe(2)
    expect(row.aiReviewCount).toBe(6)
    expect(row.submissionText).toContain('34/60 人已交')
    expect(row.pendingText).toContain('3 份待批改')
    expect(row.pendingText).toContain('2 份待人工评定')
    expect(row.pendingText).toContain('6 份待复核')
    expect(row.pendingText).toContain('26 人未交')
    const actions = Object.fromEntries(row.actions.map((action) => [action.label, action.target]))
    expect(actions['人工评定']).toContain('review_kind=manual')
    expect(actions['人工评定']).toContain('entry_id=10')
    expect(actions['批改']).toContain('status=pending_grading')
    expect(actions['复核']).toContain('/teacher/ai-grading')
    expect(actions['看名单']).toBe('/teacher/assignments/10/edit?from=dashboard&offering_id=11')
    expect(row.menuItems.filter((item) => item.key === 'edit-assignment')).toHaveLength(1)
  })

  it('同名任务按稳定 ID 区分，同为实验的课时与独立模块同号也不合并', () => {
    const sameTitle = [
      { kind: 'assignment_grading', id: 101, title: '同名作业 · 2 份提交待评分', status: 'pending_grading', task_type: 'assignment', count: 2, offering_id: 11, course_id: 2, route: '/teacher/submissions/unified?kind=assignment&entry_id=101&status=pending_grading' },
      { kind: 'assignment_grading', id: 102, title: '同名作业 · 3 份提交待评分', status: 'pending_grading', task_type: 'assignment', count: 3, offering_id: 11, course_id: 2, route: '/teacher/submissions/unified?kind=assignment&entry_id=102&status=pending_grading' },
    ]
    expect(buildTaskRows(sameTitle, { offering })).toHaveLength(2)
    const experiments = [
      { kind: 'experiment_review', id: 7, title: '同名实验 · 2 份提交待评分', status: 'pending_grading', task_type: 'experiment', count: 2, offering_id: 11, course_id: 2, filter: { entry_id: 7, entry_type: 'lesson' }, route: '/teacher/submissions/unified?kind=experiment&entry_id=7&entry_type=lesson&status=pending_grading' },
      { kind: 'experiment_review', id: 7, title: '同名实验 · 4 份提交待复核', status: 'review_required', task_type: 'experiment', count: 4, offering_id: 11, course_id: 2, filter: { entry_id: 7, entry_type: 'module' }, route: '/teacher/submissions/unified?kind=experiment&entry_id=7&entry_type=module&status=review_required' },
    ]
    const rows = buildTaskRows(experiments, { offering })
    expect(rows).toHaveLength(2)
    expect(rows.map((row) => row.pendingText)).toEqual(['2 份待批改', '4 份待复核'])
  })
})
