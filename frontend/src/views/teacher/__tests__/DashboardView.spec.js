import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { nextTick } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { useAuthStore } from '../../../stores/auth.js'

const routerState = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }))
const routeState = vi.hoisted(() => ({ value: null }))
const ctxState = vi.hoisted(() => ({ value: null }))

vi.mock('vue-router', async (importOriginal) => {
  const actual = await importOriginal()
  const { reactive } = await import('vue')
  routeState.value = reactive({ path: '/teacher', query: {} })
  return {
    ...actual,
    useRouter: () => routerState,
    useRoute: () => routeState.value,
  }
})

vi.mock('../../../stores/teacherContext.js', async () => {
  const { computed, reactive, ref } = await import('vue')
  const state = reactive({
    ready: true, loading: false, failed: false, terms: [], offerings: [], termId: null, offeringId: null,
  })
  const currentOffering = computed(() => state.offerings.find((item) => Number(item.id) === Number(state.offeringId)) || null)
  const currentTerm = computed(() => state.terms.find((item) => item.id === state.termId) || null)
  const isReadonly = ref(false)
  const visibleOfferings = computed(() => state.offerings)
  const load = vi.fn(() => Promise.resolve())
  const setOffering = vi.fn((id) => { state.offeringId = id == null ? null : Number(id) })
  const setTerm = vi.fn((id) => { state.termId = id == null ? null : Number(id) })
  const context = {
    state, currentOffering, currentTerm, isReadonly, visibleOfferings, load, setOffering, setTerm,
    offeringRoute: () => '',
  }
  ctxState.value = context
  return { useTeacherContext: () => context }
})

const dashboardMock = vi.hoisted(() => ({ teacher: vi.fn(), teacherCounts: vi.fn() }))
const assignmentsMock = vi.hoisted(() => ({ unpublishAssignment: vi.fn() }))
const announcementsMock = vi.hoisted(() => ({ create: vi.fn(), markRead: vi.fn() }))
const coursesMock = vi.hoisted(() => ({ list: vi.fn() }))
const examsMock = vi.hoisted(() => ({ list: vi.fn(), getProctor: vi.fn() }))
const offeringsMock = vi.hoisted(() => ({ options: vi.fn(), list: vi.fn() }))

vi.mock('../../../api/dashboard.js', () => ({ dashboardAPI: dashboardMock }))
vi.mock('../../../api/assignments.js', () => ({ assignmentsAPI: assignmentsMock }))
vi.mock('../../../api/announcements.js', () => ({ announcementsAPI: announcementsMock }))
vi.mock('../../../api/courses.js', () => ({ coursesAPI: coursesMock }))
vi.mock('../../../api/exams.js', () => ({ examsAPI: examsMock }))
vi.mock('../../../api/offerings.js', () => ({ offeringsAPI: offeringsMock }))

import DashboardView from '../DashboardView.vue'
import AnnouncementComposer from '../../../components/dashboard/AnnouncementComposer.vue'

const ctx = () => ctxState.value
const route = () => routeState.value
const wrappers = []

const offeringA = {
  id: 11,
  course_id: 2,
  course_title: '机器学习导论',
  title: '机器学习导论',
  class_name: '大数据1班',
  code: 'ML-01',
  offering_code: 'ML-01',
  class_code: 'DS2401',
  student_count: 46,
  academic_term_id: 9,
  term_name: '2026 秋季',
  term_status: 'active',
  teacher_id: 1,
  teacher_name: '王老师',
  course_code: 'CS101',
  course_owner_name: '王老师',
  status: 'active',
  read_only: false,
  can_write: true,
}
const offeringB = {
  id: 12,
  course_id: 3,
  course_title: '深度学习实践',
  title: '深度学习实践',
  class_name: '智能2班',
  code: 'DL-02',
  offering_code: 'DL-02',
  class_code: 'AI2402',
  student_count: 30,
  academic_term_id: 9,
  term_name: '2026 秋季',
  term_status: 'active',
  teacher_id: 1,
  teacher_name: '王老师',
  course_code: 'CS202',
  course_owner_name: '王老师',
  status: 'active',
  read_only: false,
  can_write: true,
}
const closedOffering = {
  id: 13,
  course_id: 2,
  course_title: '机器学习导论',
  class_name: '往届班',
  code: 'ML-OLD',
  student_count: 40,
  term_name: '2025 秋季',
  teacher_id: 1,
  status: 'archived',
  read_only: true,
  can_write: false,
}

const pastIso = '2026-08-01T05:40:00Z'
const workItems = () => [
  {
    kind: 'deadline', id: 7, title: '向量标准化', detail: '34/60 已提交',
    course_id: 2, course_title: '机器学习导论', time_at: '2026-12-22T07:59:00',
    route: '/teacher/assignments/7/edit', task_type: 'assignment', offering_id: 11,
  },
  {
    kind: 'experiment_review', id: 21, title: '列表与字典 · 18 份提交待评分', detail: '共 18 份等待教师反馈',
    status: 'pending_grading', task_type: 'experiment', count: 18, total: 18,
    course_id: 2, time_at: '2026-11-10T18:00:00', offering_id: 11,
    route: '/teacher/submissions/unified?kind=experiment&entry_id=21&status=pending_grading',
  },
  {
    kind: 'experiment_review', id: 22, title: '函数与单元测试 · 23 份提交待评分', detail: '共 23 份等待教师反馈',
    status: 'pending_grading', task_type: 'experiment', count: 23, total: 23,
    course_id: 2, time_at: '2026-11-17T18:00:00', offering_id: 11,
    route: '/teacher/submissions/unified?kind=experiment&entry_id=22&status=pending_grading',
  },
  {
    kind: 'experiment_review', id: 23, title: '排序与查找 · 24 份提交待评分', detail: '共 24 份等待教师反馈',
    status: 'pending_grading', task_type: 'experiment', count: 24, total: 24,
    course_id: 2, time_at: '2026-11-24T18:00:00', offering_id: 11,
    route: '/teacher/submissions/unified?kind=experiment&entry_id=23&status=pending_grading',
  },
  {
    kind: 'experiment_review', id: 24, title: 'pytest 边界测试 · 16 份提交待评分', detail: '共 16 份等待教师反馈',
    status: 'pending_grading', task_type: 'experiment', count: 16, total: 16,
    course_id: 2, time_at: '2026-12-01T18:00:00', offering_id: 11,
    route: '/teacher/submissions/unified?kind=experiment&entry_id=24&status=pending_grading',
  },
  {
    kind: 'ai_review', id: 51, title: 'AI 评分待复核 · 7 份', detail: '缺失成绩填充 · 模型已给出建议分',
    status: 'review_required', task_type: 'assignment', count: 7, total: 7,
    course_id: 2, time_at: '2026-12-05T23:59:00', offering_id: 11,
    filter: { target: 'ai_grading', kind: 'assignment', status: 'review_required', course_id: 2, entry_id: 51, offering_id: 11 },
    route: '/teacher/ai-grading?kind=assignment',
  },
  {
    kind: 'ai_review', id: 52, title: 'AI 评分待复核 · 6 份', detail: '期中测验 · 函数与数据结构 · 模型已给出建议分',
    status: 'review_required', task_type: 'exam', count: 6, total: 6,
    course_id: 2, time_at: '2026-11-12T18:00:00', offering_id: 11,
    filter: { target: 'ai_grading', kind: 'exam', status: 'review_required', course_id: 2, entry_id: 31, offering_id: 11 },
    route: '/teacher/ai-grading?kind=exam',
  },
  {
    kind: 'experiment_review', id: 91, title: '另一个教学班的任务 · 99 份提交待评分', detail: '共 99 份等待教师反馈',
    status: 'pending_grading', task_type: 'experiment', count: 99, total: 99,
    course_id: 3, time_at: '2026-12-01T18:00:00', offering_id: 12,
    route: '/teacher/submissions/unified?kind=experiment&entry_id=91&status=pending_grading',
  },
]

const recentRows = () => [
  {
    kind: 'experiment', id: 21, student_name: '张同学', student_no: '2026011201',
    entry_title: '决策树实验', course_id: 2, course_title: '机器学习导论',
    status: 'pending_grading', status_tone: 'warning', tests_passed: null, tests_total: null,
    ai_score: null, score: null, submitted_at: pastIso, route: '/teacher/submissions/21',
  },
]

const pastNotice = (overrides = {}) => ({
  id: 7,
  title: '实验课机房调整',
  content: '本周实验课调整到 A302。',
  priority: 'important',
  scope: 'course',
  course_id: 2,
  course_title: '机器学习导论',
  author_name: '王老师',
  published_at: '2026-08-01T04:00:00Z',
  expires_at: null,
  is_read: false,
  ...overrides,
})

const dashboardData = (overrides = {}) => ({
  summary: {
    course_count: 2,
    active_course_count: 2,
    student_count: 46,
    pending_grading_count: 81,
    pending_review_count: 13,
    pending_total_count: 94,
    upcoming_deadline_count: 1,
    pending_release_count: 0,
    unread_announcement_count: 1,
  },
  work_items: workItems(),
  course_health: [],
  recent_activity: [],
  recent_submissions: recentRows(),
  managed_courses: [{ id: 2, title: '机器学习导论' }],
  announcements: [pastNotice()],
  ...overrides,
})

const ongoingExam = (overrides = {}) => {
  const now = Date.now()
  return {
    id: 31,
    offering_id: 11,
    course_id: 2,
    title: '函数与列表',
    status: 'published',
    exam_kind: 'quiz',
    timing_mode: 'unified',
    start_at: new Date(now - 30 * 60 * 1000).toISOString(),
    end_at: new Date(now + 60 * 60 * 1000).toISOString(),
    in_progress_count: 1,
    submitted_total: 1,
    not_entered_count: 58,
    expected_count: 60,
    eligible_count: 60,
    as_of: new Date(now - 60 * 1000).toISOString(),
    ...overrides,
  }
}

function deferred() {
  let resolve
  let reject
  const promise = new Promise((res, rej) => { resolve = res; reject = rej })
  return { promise, resolve, reject }
}

async function settle() {
  await flushPromises()
  await nextTick()
  await flushPromises()
}

function taskRow(wrapper, name) {
  return wrapper.findAll('.task-table tbody tr').find((row) => row.text().includes(name))
}

function overlayMenu() {
  return document.querySelector('#teacher-overlay-root .ta-menu[role="menu"]')
}

function menuLabels() {
  return [...(overlayMenu()?.querySelectorAll('[role="menuitem"]') || [])].map((node) => node.textContent.trim())
}

async function openMore(wrapper, name) {
  await taskRow(wrapper, name).get('.row-more-btn').trigger('click')
  await settle()
}

async function clickMenuItem(label) {
  const item = [...(overlayMenu()?.querySelectorAll('[role="menuitem"]') || [])]
    .find((node) => node.textContent.trim() === label)
  expect(item).toBeTruthy()
  item.click()
  await settle()
}

async function escapeOpenMenu() {
  const focused = document.activeElement || document.body
  focused.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
  await settle()
}

function mountView() {
  const pinia = createPinia()
  setActivePinia(pinia)
  useAuthStore().setUser({ id: 1, username: 'teacher', real_name: '王老师', role: 'teacher' })
  const wrapper = mount(DashboardView, {
    global: {
      plugins: [pinia],
      stubs: {
        AppLayout: {
          props: ['variant', 'contentMode'],
          template: '<main class="layout-stub" :data-variant="variant" :data-content-mode="contentMode"><slot /></main>',
        },
      },
    },
    attachTo: document.body,
  })
  wrappers.push(wrapper)
  return wrapper
}

beforeEach(() => {
  vi.clearAllMocks()
  document.body.innerHTML = '<div id="teacher-overlay-root"></div>'
  localStorage.clear()

  Object.assign(ctx().state, {
    ready: true, loading: false, failed: false,
    terms: [{ id: 9, name: '2026 秋季学期', status: 'active' }],
    offerings: [offeringA, offeringB],
    termId: 9,
    offeringId: 11,
  })
  ctx().isReadonly.value = false
  ctx().load.mockReset()
  ctx().load.mockResolvedValue()
  ctx().setOffering.mockClear()

  route().path = '/teacher'
  route().query = {}

  dashboardMock.teacher.mockReset()
  dashboardMock.teacher.mockResolvedValue({ data: dashboardData() })
  assignmentsMock.unpublishAssignment.mockReset()
  assignmentsMock.unpublishAssignment.mockResolvedValue({})
  announcementsMock.create.mockReset()
  announcementsMock.markRead.mockReset()

  coursesMock.list.mockReset()
  coursesMock.list.mockResolvedValue({
    data: {
      items: [
        {
          id: 2, title: '机器学习导论', code: 'CS101', teacher_id: 1, teacher_name: '王老师',
          term_name: '2026 秋季学期', term_status: 'active', can_manage: true, can_write: true, read_only: false,
        },
        {
          id: 3, title: '深度学习实践', code: 'CS202', teacher_id: 1, teacher_name: '王老师',
          term_name: '2026 秋季学期', term_status: 'active', can_manage: true, can_write: true, read_only: false,
        },
        { id: 5, title: '受聘授课但不负责的课程', code: 'CS303', teacher_id: 99, teacher_name: '李老师' },
        {
          id: 6, title: '已关闭学期课程', code: 'CS404', teacher_id: 1, teacher_name: '王老师',
          term_name: '2025 秋季学期', term_status: 'closed', can_manage: true, can_write: false, read_only: true,
        },
      ],
      total: 4,
    },
  })
  offeringsMock.options.mockReset()
  offeringsMock.options.mockResolvedValue({ data: { items: [offeringA, offeringB, closedOffering] } })
  examsMock.list.mockReset()
  examsMock.list.mockResolvedValue({ data: { items: [], total: 0 } })
  examsMock.getProctor.mockReset()
  examsMock.getProctor.mockResolvedValue({ data: {} })
})

afterEach(() => {
  wrappers.splice(0).forEach((wrapper) => {
    try { wrapper.unmount() } catch { /* already removed */ }
  })
  document.body.innerHTML = ''
})

describe('教师工作台 A01 DashboardView', () => {
  it('挂载时加载当前教学班上下文、聚合数据、可发布范围与考试', async () => {
    mountView()
    await settle()
    expect(ctx().load).toHaveBeenCalledTimes(1)
    expect(dashboardMock.teacher).toHaveBeenCalledTimes(1)
    expect(coursesMock.list).toHaveBeenCalledWith({ page: 1, page_size: 100, sort_by: 'title' })
    expect(offeringsMock.options).toHaveBeenCalledTimes(1)
    expect(examsMock.list).toHaveBeenCalledWith(expect.objectContaining({
      offering_id: 11, course_id: 2, page: 1, page_size: 100,
    }))
  })

  it('使用统一教师外壳，不渲染旧问候语与指标卡墙', async () => {
    const wrapper = mountView()
    await settle()
    const layout = wrapper.get('.layout-stub')
    expect(layout.attributes('data-variant')).toBeUndefined()
    expect(layout.attributes('data-content-mode')).toBe('list')
    expect(wrapper.find('.overview-strip').exists()).toBe(false)
    expect(wrapper.find('.metric').exists()).toBe(false)
    expect(wrapper.find('.focus-card').exists()).toBe(false)
    expect(wrapper.find('.queue-card').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('你好')
    expect(wrapper.text()).not.toContain('平均用时')
    expect(wrapper.text()).not.toContain('12 份待批改')
  })

  it('围绕当前教学班展示课程标题、班级编号人数、快捷入口与只读状态位', async () => {
    const wrapper = mountView()
    await settle()
    expect(wrapper.get('.dash-title').text()).toBe('机器学习导论')
    expect(wrapper.get('.dash-meta').text()).toContain('大数据1班')
    expect(wrapper.get('.dash-meta').text()).toContain('ML-01')
    expect(wrapper.get('.dash-meta').text()).toContain('46 名学生')
    expect(wrapper.find('.readonly-badge').exists()).toBe(false)

    const findMetaLink = (label) => wrapper.findAll('.meta-link').find((node) => node.text() === label)
    await findMetaLink('班级名单').trigger('click')
    expect(routerState.push).toHaveBeenLastCalledWith('/teacher/offerings/11')
    await findMetaLink('课程资料').trigger('click')
    expect(routerState.push).toHaveBeenLastCalledWith('/teacher/courses/2/manage?tab=materials&offering_id=11')
  })

  it('布置任务按钮派发统一 teacher:open-task-menu 事件，由顶栏 A02 菜单接管', async () => {
    const wrapper = mountView()
    await settle()
    const listener = vi.fn()
    window.addEventListener('teacher:open-task-menu', listener)
    const button = wrapper.get('.task-btn')
    expect(button.text()).toContain('＋')
    expect(button.text()).toContain('布置任务')
    await button.trigger('click')
    expect(listener).toHaveBeenCalledTimes(1)
    const event = listener.mock.calls[0][0]
    expect(event.type).toBe('teacher:open-task-menu')
    expect(event.detail.trigger).toBe(button.element)
    window.removeEventListener('teacher:open-task-menu', listener)
  })

  it('路由 query 的 offering_id 优先于旧上下文并同步选择', async () => {
    route().query = { offering_id: '12' }
    const wrapper = mountView()
    await settle()
    expect(ctx().setOffering).toHaveBeenCalledWith(12)
    expect(ctx().state.offeringId).toBe(12)
    expect(wrapper.get('.dash-title').text()).toBe('深度学习实践')
    expect(examsMock.list).toHaveBeenCalledWith(expect.objectContaining({ offering_id: 12, course_id: 3 }))
  })

  it('切换教学班时刷新考试待办并丢弃旧教学班的迟到响应', async () => {
    const firstDashboard = deferred()
    const firstExams = deferred()
    const secondDashboard = deferred()
    const secondExams = deferred()
    dashboardMock.teacher
      .mockReturnValueOnce(firstDashboard.promise)
      .mockReturnValueOnce(secondDashboard.promise)
    examsMock.list
      .mockReturnValueOnce(firstExams.promise)
      .mockReturnValueOnce(secondExams.promise)

    const wrapper = mountView()
    await settle()
    expect(dashboardMock.teacher).toHaveBeenCalledTimes(1)
    expect(examsMock.list).toHaveBeenCalledTimes(1)

    route().query = { offering_id: '12' }
    await settle()
    expect(ctx().setOffering).toHaveBeenLastCalledWith(12)
    expect(dashboardMock.teacher).toHaveBeenCalledTimes(2)
    expect(examsMock.list).toHaveBeenCalledTimes(2)
    expect(examsMock.list).toHaveBeenLastCalledWith(expect.objectContaining({ offering_id: 12, course_id: 3 }))

    secondExams.resolve({ data: { items: [ongoingExam({
      id: 32, offering_id: 12, course_id: 3, title: '深度学习小测',
    })], total: 1 } })
    secondDashboard.resolve({ data: dashboardData({
      work_items: [{
        kind: 'ai_review', id: 71, title: 'AI 评分待复核 · 2 份', detail: '新班任务 · 模型已给出建议分',
        status: 'review_required', task_type: 'assignment', count: 2, total: 2,
        course_id: 3, offering_id: 12, route: '/teacher/ai-grading?kind=assignment',
      }],
    }) })
    await settle()
    expect(wrapper.get('.dash-title').text()).toBe('深度学习实践')
    expect(wrapper.text()).toContain('深度学习小测')
    expect(wrapper.text()).toContain('新班任务')

    // Late responses from the old offering must never overwrite the new context.
    firstExams.resolve({ data: { items: [ongoingExam({ id: 31, offering_id: 11, title: '旧班考试' })], total: 1 } })
    firstDashboard.resolve({ data: dashboardData({
      work_items: [{
        kind: 'ai_review', id: 72, title: 'AI 评分待复核 · 9 份', detail: '旧班任务 · 模型已给出建议分',
        status: 'review_required', task_type: 'assignment', count: 9, total: 9,
        course_id: 2, offering_id: 11, route: '/teacher/ai-grading?kind=assignment',
      }],
    }) })
    await settle()
    expect(wrapper.get('.dash-title').text()).toBe('深度学习实践')
    expect(wrapper.text()).toContain('新班任务')
    expect(wrapper.text()).not.toContain('旧班任务')
    expect(wrapper.text()).not.toContain('旧班考试')
  })

  it('待处理/待批改/待复核用份、近期事项用项，数量来自完整范围并正确筛选', async () => {
    const wrapper = mountView()
    await settle()
    const tabs = () => wrapper.findAll('.task-tab')
    expect(tabs().map((tab) => tab.text().replace(/\s+/g, ''))).toEqual([
      '待处理94份', '待批改81份', '待复核13份', '近期事项7项',
    ])
    expect(wrapper.findAll('.task-table tbody tr')).toHaveLength(7)
    // Items attributed to another offering are hidden from both rows and counts.
    expect(wrapper.text()).not.toContain('另一个教学班的任务')

    await tabs().find((tab) => tab.text().includes('待批改')).trigger('click')
    expect(wrapper.findAll('.task-table tbody tr')).toHaveLength(4)
    expect(wrapper.findAll('.row-action').map((node) => node.text())).toEqual(['批改', '批改', '批改', '批改'])

    await tabs().find((tab) => tab.text().includes('待复核')).trigger('click')
    expect(wrapper.findAll('.task-table tbody tr')).toHaveLength(2)
    expect(wrapper.findAll('.row-action').map((node) => node.text())).toEqual(['复核', '复核'])

    await tabs().find((tab) => tab.text().includes('近期事项')).trigger('click')
    expect(wrapper.findAll('.task-table tbody tr')).toHaveLength(7)

    await tabs().find((tab) => tab.text().includes('待处理')).trigger('click')
    const search = wrapper.get('.task-search input')
    await search.setValue('缺失')
    expect(wrapper.findAll('.task-table tbody tr')).toHaveLength(1)
    expect(wrapper.get('.task-table tbody tr').text()).toContain('缺失成绩填充')
    expect(wrapper.find('.task-foot').exists()).toBe(true)
    await search.setValue('不存在的任务')
    expect(wrapper.find('.task-table').exists()).toBe(false)
    expect(wrapper.text()).toContain('没有匹配的任务')
    await search.setValue('')
  })

  it('任务表保留列、真实行数据与原始 action，并附加工作台返回上下文', async () => {
    const wrapper = mountView()
    await settle()
    const headers = wrapper.findAll('.task-table thead th')
    expect(headers.slice(0, 6).map((node) => node.text())).toEqual([
      '类型', '任务名', '截止时间', '提交情况', '尚待处理', '操作',
    ])
    expect(headers[6].attributes('aria-label')).toBe('更多操作')
    expect(headers[6].text()).toBe('')
    const rows = wrapper.findAll('.task-table tbody tr')
    const deadlineRow = rows.find((row) => row.text().includes('向量标准化'))
    expect(deadlineRow.text()).toContain('作业')
    expect(deadlineRow.text()).toContain('34/60 人已交')
    expect(deadlineRow.text()).toContain('26 人未交')
    expect(deadlineRow.get('.row-action').text()).toBe('看名单')
    await deadlineRow.get('.row-action').trigger('click')
    expect(routerState.push).toHaveBeenLastCalledWith('/teacher/assignments/7/edit?from=dashboard&offering_id=11')

    const experimentRow = rows.find((row) => row.text().includes('列表与字典'))
    expect(experimentRow.text()).toContain('实验')
    expect(experimentRow.text()).toContain('共 18 份等待教师反馈')
    expect(experimentRow.text()).toContain('18 份待批改')
    await experimentRow.get('.row-action').trigger('click')
    expect(routerState.push).toHaveBeenLastCalledWith(
      '/teacher/submissions/unified?kind=experiment&entry_id=21&status=pending_grading&from=dashboard&offering_id=11',
    )

    const reviewRow = rows.find((row) => row.text().includes('缺失成绩填充'))
    expect(reviewRow.text()).toContain('作业')
    expect(reviewRow.text()).toContain('模型已给出建议分')
    expect(reviewRow.text()).toContain('7 份待复核')
    await reviewRow.get('.row-action').trigger('click')
    expect(routerState.push).toHaveBeenLastCalledWith('/teacher/ai-grading?kind=assignment&from=dashboard&offering_id=11')

    const examReviewRow = rows.find((row) => row.text().includes('期中测验'))
    expect(examReviewRow.text()).toContain('考试')
    expect(wrapper.get('.task-foot').text()).toContain('当前筛选 7 项')
    expect(wrapper.get('.task-foot').text()).toContain('完整任务列表')
  })

  it('A08 每行都有 More 触发器并接入 TeacherActionMenu，一次只打开一个菜单', async () => {
    const wrapper = mountView()
    await settle()
    const rows = wrapper.findAll('.task-table tbody tr')
    expect(rows).toHaveLength(7)
    for (const row of rows) {
      const trigger = row.get('.row-more-btn')
      expect(trigger.attributes('aria-haspopup')).toBe('menu')
      expect(trigger.attributes('aria-expanded')).toBe('false')
      expect(trigger.attributes('aria-label')).toMatch(/^更多操作：/)
    }
    expect(routerState.push).not.toHaveBeenCalled()

    await openMore(wrapper, '向量标准化')
    expect(taskRow(wrapper, '向量标准化').get('.row-more-btn').attributes('aria-expanded')).toBe('true')
    expect(menuLabels()).toEqual(['编辑作业', '调整截止时间', '查看提交', '取消发布'])
    expect(overlayMenu().querySelectorAll('[role="separator"]')).toHaveLength(1)
    expect(overlayMenu().querySelectorAll('[role="menuitem"]')[3].classList.contains('is-danger')).toBe(true)
    expect(routerState.push).not.toHaveBeenCalled()
    expect(document.activeElement?.textContent).toContain('编辑作业')

    // Opening another row's menu routes through TeacherActionMenu's single-open coordinator.
    await openMore(wrapper, '列表与字典')
    expect(document.querySelectorAll('#teacher-overlay-root .ta-menu[role="menu"]')).toHaveLength(1)
    expect(taskRow(wrapper, '向量标准化').get('.row-more-btn').attributes('aria-expanded')).toBe('false')
    expect(taskRow(wrapper, '列表与字典').get('.row-more-btn').attributes('aria-expanded')).toBe('true')
    expect(menuLabels()).toEqual(['查看全部提交', '查看实验列表'])
    expect(routerState.push).not.toHaveBeenCalled()

    await escapeOpenMenu()
    expect(overlayMenu()).toBeNull()
  })

  it('A08 更多菜单按任务类型给出次要动作并保留上下文，常用主操作仍独立', async () => {
    const wrapper = mountView()
    await settle()
    const primaryLabels = wrapper.findAll('.row-action').map((node) => node.text())
    expect(primaryLabels).toEqual(['看名单', '批改', '批改', '批改', '批改', '复核', '复核'])

    await openMore(wrapper, '向量标准化')
    expect(menuLabels()).not.toContain('看名单')
    await escapeOpenMenu()
    await taskRow(wrapper, '向量标准化').get('.row-action').trigger('click')
    expect(routerState.push).toHaveBeenLastCalledWith('/teacher/assignments/7/edit?from=dashboard&offering_id=11')

    await openMore(wrapper, '列表与字典')
    await clickMenuItem('查看全部提交')
    expect(routerState.push).toHaveBeenLastCalledWith(
      '/teacher/submissions/unified?kind=experiment&entry_id=21&status=all&from=dashboard&offering_id=11',
    )
    expect(overlayMenu()).toBeNull()

    await openMore(wrapper, '缺失成绩填充')
    expect(menuLabels()).toEqual(['查看全部复核记录', '编辑作业', '调整截止时间', '查看提交'])
    expect(menuLabels()).not.toContain('复核')
    await clickMenuItem('查看全部复核记录')
    expect(routerState.push).toHaveBeenLastCalledWith(
      '/teacher/ai-grading?kind=assignment&status=all&from=dashboard&offering_id=11',
    )

    await openMore(wrapper, '期中测验')
    expect(menuLabels()).toEqual(['查看全部复核记录', '查看考试成绩', '查看监考记录', '查看考试列表'])
    await clickMenuItem('查看考试成绩')
    expect(routerState.push).toHaveBeenLastCalledWith('/teacher/exams/31/grades?from=dashboard&offering_id=11')
  })

  it('A08 更多菜单的取消发布为危险次要动作：先确认，成功后刷新工作台', async () => {
    const wrapper = mountView()
    await settle()
    await openMore(wrapper, '向量标准化')
    await clickMenuItem('取消发布')
    expect(assignmentsMock.unpublishAssignment).not.toHaveBeenCalled()
    const dialog = document.querySelector('#teacher-overlay-root .ta-dialog')
    expect(dialog).not.toBeNull()
    expect(dialog.querySelector('.ta-dialog-head h2').textContent).toContain('取消发布')
    expect(dialog.textContent).toContain('向量标准化')
    expect(dialog.textContent).toContain('回到草稿状态')
    const cancel = dialog.querySelector('[data-cancel]')
    expect(document.activeElement).toBe(cancel)

    const confirm = [...dialog.querySelectorAll('.ta-dialog-foot button')]
      .find((button) => button.textContent.includes('确认取消发布'))
    expect(confirm).toBeTruthy()
    confirm.click()
    await settle()
    expect(assignmentsMock.unpublishAssignment).toHaveBeenCalledTimes(1)
    expect(assignmentsMock.unpublishAssignment).toHaveBeenCalledWith(7)
    expect(dashboardMock.teacher).toHaveBeenCalledTimes(2)
    expect(document.querySelector('#teacher-overlay-root .ta-dialog')).toBeNull()
    expect(wrapper.text()).toContain('已取消发布')
  })

  it('A08 取消发布可取消；接口失败时保留确认弹窗并展示错误，不刷新工作台', async () => {
    const wrapper = mountView()
    await settle()
    await openMore(wrapper, '向量标准化')
    await clickMenuItem('取消发布')
    document.querySelector('#teacher-overlay-root .ta-dialog [data-cancel]').click()
    await settle()
    expect(document.querySelector('#teacher-overlay-root .ta-dialog')).toBeNull()
    expect(assignmentsMock.unpublishAssignment).not.toHaveBeenCalled()

    assignmentsMock.unpublishAssignment.mockRejectedValueOnce({
      response: { data: { detail: { message: '作业存在进行中的评分，暂不能取消发布' } } },
    })
    await openMore(wrapper, '向量标准化')
    await clickMenuItem('取消发布')
    const dialog = document.querySelector('#teacher-overlay-root .ta-dialog')
    const confirm = [...dialog.querySelectorAll('.ta-dialog-foot button')]
      .find((button) => button.textContent.includes('确认取消发布'))
    confirm.click()
    await settle()
    expect(assignmentsMock.unpublishAssignment).toHaveBeenCalledTimes(1)
    expect(document.querySelector('#teacher-overlay-root .ta-dialog')).not.toBeNull()
    expect(dialog.querySelector('[role="alert"]').textContent).toContain('作业存在进行中的评分，暂不能取消发布')
    expect(dialog.querySelector('.ta-btn-danger').textContent).toContain('确认取消发布')
    expect(dashboardMock.teacher).toHaveBeenCalledTimes(1)
  })

  it('旧聚合数据没有 offering_id 时按课程兜底；显式 offering_id:null 的模板任务不混入当前教学班', async () => {
    const legacyKept = {
      kind: 'experiment_review', id: 201, title: '旧接口实验 · 2 份提交待评分', status: 'pending_grading',
      course_id: 2, count: 2, time_at: '2026-11-01T10:00:00', route: '/teacher/submissions/unified?kind=experiment&entry_id=201&status=pending_grading',
    }
    const legacyOtherCourse = { ...legacyKept, id: 202, title: '其他课程实验', course_id: 3 }
    const templateTask = { ...legacyKept, id: 203, title: '模板任务', offering_id: null, course_id: 2 }
    dashboardMock.teacher.mockResolvedValue({ data: dashboardData({ work_items: [legacyKept, legacyOtherCourse, templateTask] }) })
    const wrapper = mountView()
    await settle()
    const rows = wrapper.findAll('.task-table tbody tr')
    expect(rows).toHaveLength(1)
    expect(rows[0].text()).toContain('旧接口实验')
    expect(wrapper.text()).not.toContain('其他课程实验')
    expect(wrapper.text()).not.toContain('模板任务')
  })

  it('页签份数优先使用完整 summary，不被截断的预览行合计替代', async () => {
    dashboardMock.teacher.mockResolvedValue({ data: dashboardData({
      work_items: [
        {
          kind: 'experiment_review', id: 21, title: '列表与字典 · 5 份提交待评分', status: 'pending_grading',
          task_type: 'experiment', count: 5, total: 12, course_id: 2, offering_id: 11,
          route: '/teacher/submissions/unified?kind=experiment&entry_id=21&status=pending_grading',
        },
        {
          kind: 'ai_review', id: 51, title: 'AI 评分待复核 · 3 份', detail: '任务甲 · 模型已给出建议分',
          status: 'review_required', task_type: 'assignment', count: 3, course_id: 2, offering_id: 11,
          route: '/teacher/ai-grading?kind=assignment',
        },
      ],
    }) })
    const wrapper = mountView()
    await settle()
    expect(wrapper.findAll('.task-tab').map((tab) => tab.text().replace(/\s+/g, ''))).toEqual([
      '待处理94份', '待批改81份', '待复核13份', '近期事项2项',
    ])
  })

  it('只有截止与成绩发布提醒时不虚增待评分/待复核数量，仍保留原 action', async () => {
    const work_items = [
      { kind: 'deadline', id: 3, title: '作业截止', detail: '1/10 已提交', course_id: 2, offering_id: 11, route: '/teacher/assignments/3/edit' },
      { kind: 'exam_release', id: 4, title: '考试待发布', detail: '已结束作答，核对评分后发布讲评', status: 'pending_release', course_id: 2, offering_id: 11, route: '/teacher/exams/4/grades' },
    ]
    dashboardMock.teacher.mockResolvedValue({ data: dashboardData({ work_items, summary: { pending_grading_count: 0, pending_review_count: 0 } }) })
    const wrapper = mountView()
    await settle()
    expect(wrapper.findAll('.task-tab').map((tab) => tab.text().replace(/\s+/g, ''))).toEqual([
      '待处理0份', '待批改0份', '待复核0份', '近期事项2项',
    ])
    expect(wrapper.text()).toContain('作业截止')
    expect(wrapper.text()).toContain('考试待发布')
    expect(wrapper.findAll('.row-action').map((node) => node.text())).toEqual(['看名单', '查看成绩'])
    await wrapper.findAll('.row-action')[1].trigger('click')
    expect(routerState.push).toHaveBeenLastCalledWith('/teacher/exams/4/grades?from=dashboard&offering_id=11')
  })

  it('后端截断工作台待办时提示数量口径并提供统一提交入口', async () => {
    dashboardMock.teacher.mockResolvedValue({
      data: dashboardData({ work_items_total: 20, work_items_truncated: true }),
    })
    const wrapper = mountView()
    await settle()
    const note = wrapper.get('.truncation-note')
    expect(note.text()).toContain('优先展示的近期事项预览')
    expect(note.text()).toContain('来自当前教学班的完整范围')
    await note.get('.truncation-link').trigger('click')
    expect(routerState.push).toHaveBeenLastCalledWith('/teacher/submissions/unified?status=all&from=dashboard&offering_id=11')
  })

  it.each(['2026-08-01T21:40:00', '2026-08-01T21:40:00Z'])('任务截止与最近提交使用同一 UTC 时间解析：%s', async (time) => {
    const work_items = [{
      kind: 'deadline', id: 7, title: '向量标准化', detail: '34/60 已提交', course_id: 2, offering_id: 11,
      time_at: time, route: '/teacher/assignments/7/edit',
    }]
    const recent = { ...recentRows()[0], submitted_at: time }
    dashboardMock.teacher.mockResolvedValue({ data: dashboardData({ work_items, recent_submissions: [recent] }) })
    const wrapper = mountView()
    await settle()
    const expected = new Intl.DateTimeFormat('zh-CN', {
      month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit',
    }).format(new Date('2026-08-01T21:40:00Z'))
    expect(wrapper.get('.task-time').text()).toContain(expected)
    expect(wrapper.get('.submission-time').text()).toContain(expected)
  })

  it('当前考试卡展示真实考试类型、时间、进入监考与作答中/已交卷/未入场进度块', async () => {
    const exam = ongoingExam()
    const later = ongoingExam({
      id: 99,
      title: '另一场进行中考试',
      start_at: new Date(Date.now() - 10 * 60 * 1000).toISOString(),
      end_at: new Date(Date.now() + 120 * 60 * 1000).toISOString(),
    })
    examsMock.list.mockResolvedValue({ data: { items: [exam, later], total: 2 } })
    const wrapper = mountView()
    await settle()
    const card = wrapper.get('.exam-card')
    expect(card.text()).toContain('随堂测验')
    expect(card.text()).toContain('函数与列表')
    expect(card.text()).toContain('开考')
    expect(card.text()).toContain('统一收卷')
    expect(card.text()).toContain('进入监考')
    expect(card.text()).toContain('作答中 1')
    expect(card.text()).toContain('已交卷 1')
    expect(card.text()).toContain('未入场 58')
    expect(card.text()).toContain('更新')
    expect(card.findAll('.exam-cell.is-in-progress')).toHaveLength(1)
    expect(card.findAll('.exam-cell.is-submitted')).toHaveLength(1)
    expect(card.findAll('.exam-cell.is-not-entered')).toHaveLength(58)
    expect(wrapper.text()).not.toContain('另一场进行中考试')

    await card.get('.exam-link').trigger('click')
    expect(routerState.push).toHaveBeenLastCalledWith('/teacher/exams/31/proctor?from=dashboard&offering_id=11')
    expect(examsMock.getProctor).not.toHaveBeenCalled()
  })

  it('没有进行中考试时优先展示最近的计划考试；草稿、已结束与别班考试不展示', async () => {
    const now = Date.now()
    const items = [
      { id: 1, offering_id: 11, title: '草稿考试', status: 'draft', exam_kind: 'quiz' },
      { id: 2, offering_id: 11, title: '已结束考试', status: 'published', start_at: new Date(now - 7200000).toISOString(), end_at: new Date(now - 3600000).toISOString() },
      { id: 3, offering_id: 11, title: '计划考试甲', status: 'published', exam_kind: 'final', start_at: new Date(now + 7200000).toISOString(), end_at: new Date(now + 10800000).toISOString(), in_progress_count: 0, submitted_total: 0, not_entered_count: 30 },
      { id: 4, offering_id: 11, title: '计划考试乙', status: 'published', exam_kind: 'midterm', start_at: new Date(now + 14400000).toISOString(), end_at: new Date(now + 18000000).toISOString(), in_progress_count: 0, submitted_total: 0, not_entered_count: 30 },
      { id: 5, offering_id: 12, title: '别班考试', status: 'published', exam_kind: 'quiz', start_at: new Date(now + 60000).toISOString() },
    ]
    examsMock.list.mockResolvedValue({ data: { items, total: items.length } })
    const wrapper = mountView()
    await settle()
    const card = wrapper.get('.exam-card')
    expect(card.text()).toContain('计划考试')
    expect(card.text()).toContain('计划考试甲')
    expect(card.text()).toContain('期末考试')
    expect(wrapper.text()).not.toContain('草稿考试')
    expect(wrapper.text()).not.toContain('已结束考试')
    expect(wrapper.text()).not.toContain('别班考试')
  })

  it('没有已发布考试时如实展示暂无考试安排', async () => {
    examsMock.list.mockResolvedValue({ data: { items: [{ id: 1, offering_id: 11, title: '草稿', status: 'draft' }], total: 1 } })
    const wrapper = mountView()
    await settle()
    expect(wrapper.get('.exam-section').text()).toContain('暂无考试安排')
    expect(wrapper.find('.exam-card').exists()).toBe(false)
  })

  it('旧考试快照缺作答中/未入场时以只读监考汇总补齐，仍缺字段显示 — 而不伪造 0', async () => {
    const now = Date.now()
    const legacyExam = {
      id: 31, offering_id: 11, course_id: 2, title: '函数与列表', status: 'published', exam_kind: 'quiz',
      start_at: new Date(now - 1800000).toISOString(), end_at: new Date(now + 3600000).toISOString(),
      expected_count: 60, participant_count: 1,
    }
    examsMock.list.mockResolvedValue({ data: { items: [legacyExam], total: 1 } })
    examsMock.getProctor.mockResolvedValueOnce({ data: { totals: { in_progress: 1, submitted_total: 1 } } })
    const wrapper = mountView()
    await settle()
    expect(examsMock.getProctor).toHaveBeenCalledWith(31)
    expect(wrapper.get('.exam-card').text()).toContain('作答中 1')
    expect(wrapper.get('.exam-card').text()).toContain('已交卷 1')
    expect(wrapper.get('.exam-card').text()).toContain('未入场 58')
    wrapper.unmount()
    wrappers.length = 0

    // Proctor repair also fails: no in_progress / not_entered data is invented.
    document.body.innerHTML = '<div id="teacher-overlay-root"></div>'
    examsMock.getProctor.mockRejectedValueOnce(new Error('network'))
    const fallback = mountView()
    await settle()
    const card = fallback.get('.exam-card')
    expect(card.text()).toContain('作答中 —')
    expect(card.text()).toContain('未入场 —')
    expect(card.text()).toContain('已交卷 1')
    expect(card.find('.exam-progress-empty').exists()).toBe(true)
    expect(card.findAll('.exam-cell')).toHaveLength(0)
  })

  it('考试请求失败只影响考试卡，可重试且不遮挡当前教学班任务', async () => {
    examsMock.list
      .mockRejectedValueOnce(new Error('network'))
      .mockResolvedValueOnce({ data: { items: [ongoingExam()], total: 1 } })
    const wrapper = mountView()
    await settle()
    expect(wrapper.find('.task-table tbody tr').exists()).toBe(true)
    expect(wrapper.get('.exam-section').text()).toContain('考试信息加载失败')
    await wrapper.get('.exam-section .retry-btn').trigger('click')
    await settle()
    expect(examsMock.list).toHaveBeenCalledTimes(2)
    expect(wrapper.get('.exam-section').text()).toContain('函数与列表')
  })

  it('最近提交优先展示有效成绩，只有 AI 建议时明示来源', async () => {
    const cases = [
      [0, 60, '0.0'],
      [84, 75, '84.0'],
      [59.99, 70, '59.99'],
      [null, 59.99, 'AI 59.99'],
      [66, null, '66.0'],
      [null, 78, 'AI 78.0'],
      [null, 0, 'AI 0.0'],
      [null, null, '—'],
    ]
    for (const [score, aiScore, expected] of cases) {
      dashboardMock.teacher.mockResolvedValue({ data: dashboardData({
        recent_submissions: [{ ...recentRows()[0], kind: 'assignment', score, ai_score: aiScore }],
      }) })
      const wrapper = mountView()
      await settle()
      const cell = wrapper.get('.recent-table .score-cell')
      expect(cell.text()).toBe(expected)
      expect(cell.attributes('data-label')).toBe('得分')
      expect(wrapper.get('.recent-table thead').text()).not.toContain('AI 得分')
      wrapper.unmount()
      wrappers.length = 0
      document.body.innerHTML = '<div id="teacher-overlay-root"></div>'
    }
  })

  it('最近提交来自真实提交，严格只展示当前课程的前 10 条', async () => {
    const rows = [
      { ...recentRows()[0], id: 100, student_name: '张同学' },
      ...Array.from({ length: 12 }, (_, index) => ({
        ...recentRows()[0], id: index + 1, student_name: `学生${index + 1}`,
      })),
    ]
    rows.push({ ...recentRows()[0], id: 99, student_name: '别班学生', course_id: 3 })
    dashboardMock.teacher.mockResolvedValue({ data: dashboardData({ recent_submissions: rows }) })
    const wrapper = mountView()
    await settle()
    expect(wrapper.get('.recent-section').text()).toContain('最近提交')
    expect(wrapper.get('.recent-section').text()).toContain('张同学')
    expect(wrapper.findAll('.recent-table tbody tr')).toHaveLength(10)
    expect(wrapper.text()).toContain('学生9')
    expect(wrapper.text()).not.toContain('学生10')
    expect(wrapper.text()).not.toContain('别班学生')
  })

  it('最近提交行保留原 action 并可带 context 返回工作台', async () => {
    const wrapper = mountView()
    await settle()
    await wrapper.get('.recent-table tbody tr').trigger('click')
    expect(routerState.push).toHaveBeenLastCalledWith('/teacher/submissions/21?from=dashboard&offering_id=11')
  })

  it('发布公告：显示授权范围，提交精确 payload 后刷新列表并恢复焦点', async () => {
    const newNotice = pastNotice({
      id: 99, title: '机房调整', content: '本周实验课调整到 A302。', priority: 'normal',
      published_at: '2026-08-01T06:00:00Z',
    })
    dashboardMock.teacher
      .mockResolvedValueOnce({ data: dashboardData() })
      .mockResolvedValueOnce({ data: dashboardData({ announcements: [newNotice] }) })
    announcementsMock.create.mockResolvedValue({ data: newNotice })

    const wrapper = mountView()
    await settle()
    await wrapper.get('.publish-btn').trigger('click')
    await settle()
    const composer = wrapper.findComponent(AnnouncementComposer)
    expect(composer.exists()).toBe(true)
    // Only owned courses (teacher_id === current user) and writable offerings reach the composer.
    expect(composer.props('courses').map((course) => course.id)).toEqual([2, 3])
    expect(composer.props('courses')[0]).toMatchObject({ term_name: '2026 秋季学期', teacher_name: '王老师' })
    expect(composer.props('offerings').map((offering) => offering.id)).toEqual([11, 12])
    expect(composer.props('defaultCourseId')).toBe(2)

    const form = document.querySelector('#teacher-overlay-root .composer-form')
    const titleInput = form.querySelector('input[type="text"]')
    const textarea = form.querySelector('textarea')
    titleInput.value = '机房调整'
    titleInput.dispatchEvent(new Event('input', { bubbles: true }))
    textarea.value = '本周实验课调整到 A302。'
    textarea.dispatchEvent(new Event('input', { bubbles: true }))
    await nextTick()
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    await settle()

    expect(announcementsMock.create).toHaveBeenCalledTimes(1)
    expect(announcementsMock.create).toHaveBeenCalledWith({
      title: '机房调整',
      content: '本周实验课调整到 A302。',
      priority: 'normal',
      scope: 'course',
      course_id: 2,
    })
    expect(dashboardMock.teacher).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).toContain('机房调整')
    expect(document.activeElement?.classList.contains('publish-btn')).toBe(true)
    expect(wrapper.text()).toContain('公告已发布')
  })

  it('教师可标记公告已读并本地更新未读数', async () => {
    dashboardMock.teacher.mockResolvedValue({ data: dashboardData({ announcements: [pastNotice()] }) })
    announcementsMock.markRead.mockResolvedValue({})
    const wrapper = mountView()
    await settle()
    expect(wrapper.find('.mark-read-btn').exists()).toBe(true)
    expect(wrapper.text()).toContain('未读 1 条')
    await wrapper.get('.mark-read-btn').trigger('click')
    expect(announcementsMock.markRead).toHaveBeenCalledWith(7)
    await settle()
    expect(wrapper.find('.mark-read-btn').exists()).toBe(false)
    expect(wrapper.text()).toContain('未读 0 条')
  })

  it('关闭发布模态后焦点恢复到发布按钮', async () => {
    const wrapper = mountView()
    await settle()
    await wrapper.get('.publish-btn').trigger('click')
    await settle()
    expect(document.querySelector('#teacher-overlay-root .ta-dialog')).not.toBeNull()
    const focused = document.activeElement || document.body
    focused.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    await settle()
    expect(document.querySelector('#teacher-overlay-root .ta-dialog')).toBeNull()
    expect(wrapper.findComponent(AnnouncementComposer).exists()).toBe(false)
    expect(document.activeElement?.classList.contains('publish-btn')).toBe(true)
  })

  it('公告列表只保留当前课程/教学班与全局来源，不发散到其他课程', async () => {
    const notices = [
      pastNotice({ id: 1 }),
      pastNotice({ id: 2, title: '优秀作业展示', content: '欢迎查看。' }),
      pastNotice({ id: 3, title: '其他课程公告', course_id: 3, course_title: '深度学习实践' }),
      pastNotice({ id: 4, title: '其他班公告', scope: 'offering', course_id: 2, offering_id: 12, offering_name: '智能2班' }),
      pastNotice({ id: 5, title: '本班公告', scope: 'offering', course_id: 2, offering_id: 11, offering_name: '大数据1班' }),
      pastNotice({ id: 6, title: '全局维护通知', scope: 'global', course_id: null, course_title: null }),
    ]
    dashboardMock.teacher.mockResolvedValue({ data: dashboardData({ announcements: notices }) })
    const wrapper = mountView()
    await settle()
    const section = wrapper.get('.announcement-section')
    expect(section.text()).toContain('实验课机房调整')
    expect(section.text()).toContain('本班公告')
    expect(section.text()).toContain('全局维护通知')
    expect(section.text()).not.toContain('其他课程公告')
    expect(section.text()).not.toContain('其他班公告')
  })

  it('只读状态保留文案，但不提供布置任务、发布公告、批改与复核等写操作', async () => {
    ctx().isReadonly.value = true
    const wrapper = mountView()
    await settle()
    expect(wrapper.text()).toContain('只读')
    const taskButton = wrapper.get('.task-btn')
    expect(taskButton.attributes('disabled')).toBeDefined()
    expect(taskButton.text()).toContain('布置任务')
    const publishButton = wrapper.get('.publish-btn')
    expect(publishButton.attributes('disabled')).toBeDefined()
    expect(publishButton.text()).toContain('发公告')

    const listener = vi.fn()
    window.addEventListener('teacher:open-task-menu', listener)
    await taskButton.trigger('click')
    expect(listener).not.toHaveBeenCalled()
    window.removeEventListener('teacher:open-task-menu', listener)
    await publishButton.trigger('click')
    await settle()
    expect(wrapper.findComponent(AnnouncementComposer).exists()).toBe(false)

    const rows = wrapper.findAll('.task-table tbody tr')
    for (const row of rows) {
      const action = row.get('.row-action')
      if (['批改', '复核'].includes(action.text())) {
        expect(action.attributes('disabled')).toBeDefined()
        await action.trigger('click')
      }
    }
    // A08 menus still open in read-only mode, but write/destructive items are disabled.
    await openMore(wrapper, '向量标准化')
    const readonlyItems = [...overlayMenu().querySelectorAll('[role="menuitem"]')]
    const readonlyItem = (label) => readonlyItems.find((node) => node.textContent.trim() === label)
    expect(readonlyItem('编辑作业').disabled).toBe(true)
    expect(readonlyItem('调整截止时间').disabled).toBe(true)
    expect(readonlyItem('查看提交').disabled).toBe(false)
    expect(readonlyItem('取消发布').disabled).toBe(true)
    await escapeOpenMenu()
    expect(routerState.push).not.toHaveBeenCalled()
    // Read-only navigation remains available: roster, materials, proctor and 看名单.
    const rosterRow = rows.find((row) => row.text().includes('向量标准化'))
    expect(rosterRow.get('.row-action').attributes('disabled')).toBeUndefined()
    await rosterRow.get('.row-action').trigger('click')
    expect(routerState.push).toHaveBeenLastCalledWith('/teacher/assignments/7/edit?from=dashboard&offering_id=11')
    expect(wrapper.get('.announcement-section').text()).toContain('只读 · 不可发布公告')
  })

  it('工作台聚合数据加载失败展示可重试错误，重试成功后恢复任务', async () => {
    dashboardMock.teacher
      .mockRejectedValueOnce(new Error('network'))
      .mockResolvedValueOnce({ data: dashboardData() })
    const wrapper = mountView()
    await settle()
    expect(wrapper.get('.dash-error-block').text()).toContain('加载失败')
    // Exam section stays independently usable while dashboard data failed.
    expect(wrapper.find('.exam-section').exists()).toBe(true)
    await wrapper.get('.dash-error-block .retry-btn').trigger('click')
    await settle()
    expect(dashboardMock.teacher).toHaveBeenCalledTimes(2)
    expect(wrapper.find('.dash-error-block').exists()).toBe(false)
    expect(wrapper.findAll('.task-table tbody tr')).toHaveLength(7)
  })

  it('空数据展示如实空态', async () => {
    dashboardMock.teacher.mockResolvedValue({
      data: {
        summary: {
          course_count: 0, student_count: 0, pending_grading_count: 0, pending_review_count: 0, upcoming_deadline_count: 0,
        },
        work_items: [], course_health: [], recent_activity: [], recent_submissions: [],
        managed_courses: [], announcements: [],
      },
    })
    const wrapper = mountView()
    await settle()
    expect(wrapper.text()).toContain('暂无待处理任务')
    expect(wrapper.text()).toContain('暂无提交')
    expect(wrapper.text()).toContain('暂无公告')
    expect(wrapper.text()).toContain('暂无考试安排')
    expect(wrapper.findAll('.task-tab').map((tab) => tab.text().replace(/\s+/g, ''))).toEqual([
      '待处理0份', '待批改0份', '待复核0份', '近期事项0项',
    ])
  })

  it('没有教学班时引导选择教学班，不请求考试且禁用布置任务', async () => {
    Object.assign(ctx().state, { ready: true, loading: false, failed: false, offerings: [], offeringId: null })
    const wrapper = mountView()
    await settle()
    expect(wrapper.text()).toContain('请选择当前教学班')
    expect(wrapper.get('.task-btn').attributes('disabled')).toBeDefined()
    expect(examsMock.list).not.toHaveBeenCalled()
    // 无班时不加载全局聚合，也不渲染可能夹带其他班姓名的最近提交/公告。
    expect(dashboardMock.teacher).not.toHaveBeenCalled()
    expect(wrapper.find('.task-table').exists()).toBe(false)
    expect(wrapper.find('.recent-section').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('最近提交')
  })

  it('教学班上下文加载失败可重试', async () => {
    Object.assign(ctx().state, { ready: false, loading: false, failed: true, offerings: [], offeringId: null })
    ctx().load.mockImplementation(async (force) => {
      if (force) {
        Object.assign(ctx().state, { ready: true, loading: false, failed: false, offerings: [offeringA], offeringId: 11 })
      }
    })
    const wrapper = mountView()
    await settle()
    expect(wrapper.text()).toContain('教学班加载失败')
    await wrapper.get('.retry-context-btn').trigger('click')
    await settle()
    expect(ctx().load).toHaveBeenLastCalledWith(true)
    expect(wrapper.get('.dash-title').text()).toBe('机器学习导论')
  })

  it('可发布范围加载失败时禁用发布控件并说明原因，不影响任务浏览', async () => {
    coursesMock.list.mockRejectedValueOnce(new Error('network'))
    offeringsMock.options.mockResolvedValue({ data: { items: [] } })
    const wrapper = mountView()
    await settle()
    const publish = wrapper.get('.publish-btn')
    expect(publish.attributes('disabled')).toBeDefined()
    expect(publish.attributes('title')).toContain('可发布范围加载失败')
    expect(wrapper.findAll('.task-table tbody tr')).toHaveLength(7)
    // A visible retry remains available for the failed authorization feed.
    await wrapper.get('.retry-targets-btn').trigger('click')
    await settle()
    expect(coursesMock.list).toHaveBeenCalledTimes(2)
    expect(wrapper.find('.retry-targets-btn').exists()).toBe(false)
    expect(wrapper.get('.publish-btn').attributes('disabled')).toBeUndefined()
  })
})

it('opens the complete class review queue, not the first task group', async () => {
  const wrapper = mountView()
  await settle()
  const entry = wrapper.get('[data-testid="offering-review-queue"]')
  expect(entry.text()).toContain('13 份')
  await entry.trigger('click')
  const target = new URL(routerState.push.mock.calls.at(-1)[0], 'http://localhost')
  expect(target.pathname).toBe('/teacher/ai-grading')
  expect(Object.fromEntries(target.searchParams)).toEqual({status:'review_required', from:'dashboard', offering_id:'11'})
  ctx().isReadonly.value = true
  await nextTick()
  expect(wrapper.find('[data-testid="offering-review-queue"]').exists()).toBe(false)
})

it('工作台聚合与考试请求携带当前教学班、课程和学期范围', async () => {
  const wrapper = mountView()
  await settle()
  expect(dashboardMock.teacher).toHaveBeenCalledWith({
    academic_term_id: 9, course_id: 2, offering_id: 11,
  })
  expect(examsMock.list).toHaveBeenCalledWith(expect.objectContaining({
    offering_id: 11, course_id: 2, page: 1,
  }))
  expect(wrapper.get('.recent-section').text()).toContain('张同学')
})

it('切到无班学期时立刻撤下旧班内容且不发起全局回退请求', async () => {
  const wrapper = mountView()
  await settle()
  expect(wrapper.get('.recent-section').text()).toContain('张同学')
  const calls = dashboardMock.teacher.mock.calls.length

  Object.assign(ctx().state, { terms: [{ id: 10, name: '空学期', status: 'active' }], termId: 10, offerings: [], offeringId: null })
  await nextTick()
  await settle()

  expect(dashboardMock.teacher).toHaveBeenCalledTimes(calls)
  expect(wrapper.find('.recent-section').exists()).toBe(false)
  expect(wrapper.text()).not.toContain('张同学')
  expect(wrapper.text()).toContain('请选择当前教学班')
})

it('切到空学期后，上一班晚到的聚合响应不回填页面', async () => {
  const wrapper = mountView()
  await settle()
  let resolveLate
  dashboardMock.teacher.mockImplementationOnce(() => new Promise((resolve) => { resolveLate = resolve }))
  Object.assign(ctx().state, { offeringId: 12 })
  await nextTick()
  await vi.waitFor(() => expect(dashboardMock.teacher).toHaveBeenCalledTimes(2))
  Object.assign(ctx().state, { offerings: [], offeringId: null, termId: 10 })
  await nextTick()
  await settle()
  resolveLate({ data: dashboardData() })
  await flushPromises()
  expect(wrapper.find('.recent-section').exists()).toBe(false)
  expect(wrapper.text()).not.toContain('张同学')
})

it('失效的路由 offering_id 不悄悄回退到另一个教学班', async () => {
  route().query = { offering_id: '9999' }
  const wrapper = mountView()
  await settle()
  expect(wrapper.text()).toContain('所选教学班不存在或无权访问')
  expect(dashboardMock.teacher).not.toHaveBeenCalled()
  expect(wrapper.find('.recent-section').exists()).toBe(false)
  expect(wrapper.text()).not.toContain('张同学')
})
