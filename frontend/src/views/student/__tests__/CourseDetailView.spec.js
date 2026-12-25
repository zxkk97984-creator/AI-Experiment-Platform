// 课程概览（参考图 03）：hero + 八个标签页；概览双栏（章节路径 | 任务/反馈/考试/公告）
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { useAuthStore } from '../../../stores/auth.js'

const routerState = vi.hoisted(() => ({ push: vi.fn(), query: {} }))

vi.mock('vue-router', async (importOriginal) => {
  const actual = await importOriginal()
  const { reactive } = await import('vue')
  const route = reactive({ params: { id: '7' }, path: '/student/courses/7', query: routerState.query })
  routerState.route = route
  return {
    ...actual,
    useRouter: () => ({ push: routerState.push }),
    useRoute: () => route,
  }
})

const coursesMock = vi.hoisted(() => ({ get: vi.fn(), getChapters: vi.fn(), enroll: vi.fn() }))
const assignmentsMock = vi.hoisted(() => ({ list: vi.fn() }))
const examsMock = vi.hoisted(() => ({ list: vi.fn() }))
const dashboardMock = vi.hoisted(() => ({ student: vi.fn() }))
const offeringsMock = vi.hoisted(() => ({ experiments: vi.fn() }))
const progressMock = vi.hoisted(() => ({ getCourse: vi.fn() }))
const announcementsMock = vi.hoisted(() => ({ markRead: vi.fn() }))
const gradebookMock = vi.hoisted(() => ({ offerings: vi.fn(), read: vi.fn(), snapshots: vi.fn() }))
vi.mock('../../../api/gradebook.js', () => ({ gradebookAPI: gradebookMock }))
vi.mock('../../../api/announcements.js', () => ({ announcementsAPI: announcementsMock }))
const toastMock = vi.hoisted(() => ({ showToast: vi.fn() }))

vi.mock('../../../api/courses.js', () => ({ coursesAPI: coursesMock }))
vi.mock('../../../api/assignments.js', () => ({ assignmentsAPI: assignmentsMock }))
vi.mock('../../../api/exams.js', () => ({ examsAPI: examsMock }))
vi.mock('../../../api/dashboard.js', () => ({ dashboardAPI: dashboardMock }))
vi.mock('../../../api/offerings.js', () => ({ offeringsAPI: offeringsMock }))
vi.mock('../../../api/progress.js', () => ({ progressAPI: progressMock }))
vi.mock('../../../stores/app.js', () => ({ useAppStore: () => toastMock }))

import CourseDetailView from '../CourseDetailView.vue'

const course = {
  id: 7,
  title: '机器学习导论',
  description: '监督学习与模型评估',
  status: 'published',
  teacher_id: 5,
  is_enrolled: true,
  can_enroll: false,
  course_offerings: [{ id: 42, course_id: 7, name: '机器学习导论 · 1班', status: 'active' }],
}

const chapters = [
  { id: 70, course_id: 7, title: '第一章 线性回归', order_index: 0, lessons: [{ id: 701, title: '回归基础', content_type: 'markdown' }] },
  { id: 71, course_id: 7, title: '第二章 决策树', order_index: 1, lessons: [{ id: 711, title: '树模型', content_type: 'markdown' }, { id: 712, title: '决策树实验', content_type: 'notebook' }] },
]

const assignments = [
  { id: 91, course_id: 7, title: '线性回归作业', description: '', status: 'published', due_at: '2026-08-10T15:00:00Z' },
]

const exams = [
  { id: 81, course_id: 7, title: '期中考试', status: 'published', start_at: '2099-08-15T02:00:00Z', end_at: '2099-08-15T04:00:00Z', duration_minutes: 120 },
]

const dashboardData = () => ({
  summary: { course_count: 1, pending_assignment_count: 1, upcoming_exam_count: 1, unread_announcement_count: 1 },
  priority_items: [
    { kind: 'assignment', id: 91, title: '线性回归作业', course_title: '机器学习导论', urgency: 'normal', route: '/student/assignments/91' },
  ],
  continue_learning: null,
  courses: [],
  recent_feedback: [
    { kind: 'experiment', id: 21, title: '实验反馈', course_title: '机器学习导论', score: 88, feedback: '思路清晰', graded_at: '2026-07-30T06:00:00Z', route: '/student/experiments/712' },
  ],
  announcements: [
    { id: 9, title: '机房调整', content: 'A302', priority: 'important', scope: 'course', course_id: 7, course_title: '机器学习导论', author_name: '王老师', published_at: '2026-08-01T04:00:00Z', expires_at: null, is_read: false },
  ],
})

function mountView() {
  const pinia = createPinia()
  setActivePinia(pinia)
  useAuthStore().setUser({ id: 1, username: 'stu', real_name: '测试生', role: 'student' })
  return mount(CourseDetailView, {
    global: {
      plugins: [pinia],
      stubs: { AppLayout: { template: '<main><slot /></main>' } },
    },
  })
}

const serverProgress = (percent, completedIds, nextId) => ({
  data: {
    course_id: 7,
    total: 3,
    completed: completedIds.length,
    percent,
    next_lesson_id: nextId,
    items: [701, 711, 712].map((id) => ({
      lesson_id: id,
      status: completedIds.includes(id) ? 'completed' : 'in_progress',
      last_accessed_at: null,
    })),
  },
})

function mockOk({ withDashboard = true } = {}) {
  coursesMock.get.mockResolvedValue({ data: course })
  coursesMock.getChapters.mockResolvedValue({ data: { items: chapters } })
  offeringsMock.experiments.mockResolvedValue({ data: { items: [{ entry_kind: 'lesson', entry_id: 712, status: 'published' }] } })
  assignmentsMock.list.mockResolvedValue({ data: { items: assignments } })
  examsMock.list.mockResolvedValue({ data: { items: exams } })
  // TASK-018：进度以服务端为事实（默认 3 课时完成 1 → 33%，下一步 711）
  progressMock.getCourse.mockResolvedValue(serverProgress(33, [701], 711))
  if (withDashboard) dashboardMock.student.mockResolvedValue({ data: dashboardData() })
}

beforeEach(() => {
  localStorage.clear()
  vi.clearAllMocks()
  routerState.query = {}
  if (routerState.route) routerState.route.query = routerState.query
  gradebookMock.offerings.mockResolvedValue({ data: { items: [] } })
  coursesMock.get.mockReset()
  coursesMock.getChapters.mockReset()
  coursesMock.enroll.mockReset()
  assignmentsMock.list.mockReset()
  examsMock.list.mockReset()
  dashboardMock.student.mockReset()
  progressMock.getCourse.mockReset()
  offeringsMock.experiments.mockReset()
})

describe('课程概览 CourseDetailView（参考图 03）', () => {
  it('快速切换 A→B→A 后，旧 A 班的迟到公告不能覆盖新 A 班的结果', async () => {
    mockOk()
    coursesMock.get.mockResolvedValue({ data: { ...course, course_offerings: [{ id: 42 }, { id: 43 }] } })
    const withNotice = title => ({ data: { ...dashboardData(), announcements: [{ id: 1, course_id: 7, title }] } })
    let finishOld
    dashboardMock.student.mockImplementationOnce(() => new Promise(resolve => { finishOld = resolve }))
      .mockResolvedValueOnce(withNotice('B 班通知'))
      .mockResolvedValueOnce(withNotice('A 班最新通知'))
    const wrapper = mountView()
    await flushPromises()
    routerState.route.query = { offering_id: '43' }
    await flushPromises()
    routerState.route.query = { offering_id: '42' }
    await flushPromises()
    finishOld(withNotice('A 班过期通知'))
    await flushPromises()
    expect(wrapper.text()).toContain('A 班最新通知')
    expect(wrapper.text()).not.toContain('A 班过期通知')
    wrapper.unmount()
  })

  it.each([['', 43, '本学期班'], ['42', 42, '往期班']])('重修课程默认进入当前教学班并尊重显式班级 %s', async (requested, expected, label) => {
    mockOk()
    coursesMock.get.mockResolvedValue({ data: {
      ...course,
      course_offerings: [
        { id: 42, term_status: 'closed', read_only: true, name: '往期班' },
        { id: 43, term_status: 'active', read_only: false, name: '本学期班' },
      ],
    } })
    if (requested) routerState.route.query = { offering_id: requested }
    const wrapper = mountView()
    await flushPromises()
    expect(progressMock.getCourse).toHaveBeenCalledWith('7', expected)
    expect(offeringsMock.experiments).toHaveBeenCalledWith(expected)
    expect(wrapper.text()).toContain(label)
    expect(wrapper.text()).not.toContain(expected === 43 ? '往期班' : '本学期班')
    await wrapper.get('.hero-continue-btn').trigger('click')
    expect(routerState.push).toHaveBeenCalledWith({ path: '/student/courses/7/lessons/711', query: { offering_id: String(expected) } })
    wrapper.unmount()
  })

  it('面包屑、英雄元数据、进度与 CTA 渲染真实值', async () => {
    mockOk()
    // 课程共 3 课时，服务端完成 1 个 → 33%
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('机器学习导论')
    expect(wrapper.text()).toContain('监督学习与模型评估')
    expect(wrapper.text()).toContain('33%')
    expect(wrapper.get('.hero-continue-btn').text()).toContain('继续学习')
  })

  it('提供全部八个标签且可切换内容', async () => {
    mockOk()
    const wrapper = mountView()
    await flushPromises()
    const labels = wrapper.findAll('.course-tab').map((t) => t.text())
    expect(labels).toEqual(['概览', '章节内容', '作业', '实验', '考试', '公告', '课程资料', '课程成绩'])
    // 切到作业标签：渲染作业列表，英雄身份不变
    await wrapper.findAll('.course-tab').find((t) => t.text() === '作业').trigger('click')
    expect(wrapper.text()).toContain('线性回归作业')
    expect(wrapper.text()).toContain('机器学习导论')
  })

  it('栏目切换写入 URL，并保留班级上下文', async () => {
    routerState.query = { offering_id: '42' }
    if (routerState.route) routerState.route.query = routerState.query
    mockOk()
    const wrapper = mountView()
    await flushPromises()
    await wrapper.findAll('.course-tab').find(item => item.text() === '作业').trigger('click')
    expect(routerState.push).toHaveBeenCalledWith({ path: '/student/courses/7', query: { tab: 'assignments', offering_id: '42' } })
  })

  it('内容权限已失效时仍能进入独立授权的往期课程成绩', async () => {
    routerState.query = { tab: 'grades' }
    if (routerState.route) routerState.route.query = routerState.query
    coursesMock.get.mockRejectedValue({ response: { status: 403 } })
    gradebookMock.offerings.mockResolvedValue({ data: { items: [{ id: 42, course_id: 7, course_title: '往期课程', read_only: true }] } })
    gradebookMock.read.mockResolvedValue({ data: { snapshot: null } })
    gradebookMock.snapshots.mockResolvedValue({ data: { items: [] } })
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('往期课程')
    expect(wrapper.text()).toContain('教师尚未发布本班成绩')
    expect(wrapper.text()).not.toContain('无权访问或课程不可见')
    expect(wrapper.findAll('.course-tab').map(item => item.text())).toEqual(['课程成绩'])
  })

  it('概览左侧展示章节路径', async () => {
    mockOk()
    const wrapper = mountView()
    await flushPromises()
    const rows = wrapper.findAll('.chapter-row')
    expect(rows.length).toBeGreaterThan(0)
    expect(wrapper.text()).toContain('第一章 线性回归')
  })

  it('章节状态区分已完成/当前/锁定且可访问', async () => {
    mockOk()
    const wrapper = mountView()
    await flushPromises()
    const rows = wrapper.findAll('.chapter-row')
    // 701 已完成；712（第一个未完成）为当前；其后为锁定
    expect(rows[0].classes()).toContain('is-completed')
    expect(rows[1].classes()).toContain('is-current')
    expect(rows[2].classes()).toContain('is-locked')
  })

  it('点击章节行进入既有课时路由', async () => {
    mockOk()
    const wrapper = mountView()
    await flushPromises()
    await wrapper.findAll('.chapter-row')[0].trigger('click')
    expect(routerState.push).toHaveBeenCalledWith('/student/courses/7/lessons/701')
  })

  it.each([{}, { offering_id: '42' }])('实验课时进入 Notebook 并始终传递已解析授课实例 %o', async (query) => {
    routerState.query = query
    if (routerState.route) routerState.route.query = routerState.query
    mockOk()
    const wrapper = mountView()
    await flushPromises()
    await wrapper.findAll('.course-tab').find((t) => t.text() === '实验').trigger('click')
    await wrapper.get('.recent-row').trigger('click')
    expect(routerState.push).toHaveBeenCalledWith({
      name: 'StudentNotebook', params: { id: '7', lid: 712 }, query: { offering_id: '42' },
    })
  })

  it('切换 URL 中的 offering_id 时重新加载目标班级实验清单且不串班', async () => {
    const multiCourse = {
      ...course,
      course_offerings: [
        { id: 42, course_id: 7, name: '机器学习导论 · 1班', status: 'active' },
        { id: 43, course_id: 7, name: '机器学习导论 · 2班', status: 'active' },
      ],
    }
    mockOk()
    coursesMock.get.mockResolvedValue({ data: multiCourse })
    offeringsMock.experiments.mockImplementation((id) => {
      if (Number(id) === 42) {
        return Promise.resolve({ data: { items: [{ entry_kind: 'lesson', entry_id: 712, status: 'published' }] } })
      }
      return Promise.resolve({ data: { items: [] } })
    })
    routerState.query = { offering_id: '42' }
    if (routerState.route) routerState.route.query = routerState.query
    const wrapper = mountView()
    await flushPromises()
    await wrapper.findAll('.course-tab').find((t) => t.text() === '实验').trigger('click')
    expect(wrapper.find('.recent-row').exists()).toBe(true)

    routerState.route.query = { offering_id: '43' }
    await flushPromises()
    expect(offeringsMock.experiments).toHaveBeenCalledWith(43)
    expect(wrapper.text()).toContain('本班暂未发布实验')
    expect(wrapper.find('.recent-row').exists()).toBe(false)
  })

  it('首次加载期间切换授课实例后，旧实验请求不会阻塞或覆盖新实例', async () => {
    mockOk()
    coursesMock.get.mockResolvedValue({
      data: { ...course, course_offerings: [{ id: 42 }, { id: 43 }] },
    })
    let finishOld
    offeringsMock.experiments.mockImplementation(id => id === 42
      ? new Promise(resolve => { finishOld = resolve })
      : Promise.resolve({ data: { items: [] } }))
    routerState.query = { tab: 'experiments', offering_id: '42' }
    if (routerState.route) routerState.route.query = routerState.query
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('正在加载本班实验')

    routerState.route.query = { tab: 'experiments', offering_id: '43' }
    await flushPromises()
    expect(offeringsMock.experiments).toHaveBeenCalledWith(43)
    finishOld({ data: { items: [{ entry_kind: 'lesson', entry_id: 712, status: 'published' }] } })
    await flushPromises()
    expect(wrapper.text()).toContain('本班暂未发布实验')
    expect(wrapper.find('.recent-row').exists()).toBe(false)
  })

  it('概览右侧“考试与公告”使用 start_at 展示下一场考试预报', async () => {
    mockOk()
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('下一场考试：期中考试')
    expect(wrapper.text()).toContain('120 分钟')
  })

  it('章节/作业/考试超过单页时自动翻页合并展示全部记录', async () => {
    mockOk()
    coursesMock.getChapters.mockImplementation((_id, params) => {
      const page = params?.page || 1
      if (page === 1) {
        return Promise.resolve({ data: { items: [chapters[0]], total: 2, page: 1, page_size: 1 } })
      }
      return Promise.resolve({ data: { items: [chapters[1]], total: 2, page: 2, page_size: 1 } })
    })
    const wrapper = mountView()
    await flushPromises()
    expect(coursesMock.getChapters).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).toContain('第一章 线性回归')
    expect(wrapper.text()).toContain('第二章 决策树')
  })

  it('未向本班发布的 notebook 课时不会出现在实验入口', async () => {
    mockOk()
    offeringsMock.experiments.mockResolvedValue({ data: { items: [] } })
    const wrapper = mountView()
    await flushPromises()
    await wrapper.findAll('.course-tab').find((t) => t.text() === '实验').trigger('click')

    expect(wrapper.text()).toContain('本班暂未发布实验')
    expect(wrapper.find('.recent-row').exists()).toBe(false)
  })

  it('概览右侧展示待办、反馈、考试与公告摘要', async () => {
    mockOk()
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('线性回归作业')
    expect(wrapper.text()).toContain('88')
    expect(wrapper.text()).toContain('思路清晰')
    expect(wrapper.text()).toContain('期中考试')
    expect(wrapper.text()).toContain('机房调整')
  })

  it('作业与考试入口路由保持可用', async () => {
    mockOk()
    const wrapper = mountView()
    await flushPromises()
    await wrapper.findAll('.course-tab').find((t) => t.text() === '考试').trigger('click')
    await wrapper.get('.exam-row-link').trigger('click')
    expect(routerState.push).toHaveBeenCalledWith('/student/exams/81')
  })

  it('课程反馈为空时显示明确空态', async () => {
    mockOk()
    dashboardMock.student.mockResolvedValue({
      data: { ...dashboardData(), recent_feedback: [], priority_items: [], announcements: [] },
    })
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('暂无反馈')
  })

  it('403 视为无权访问或课程不可见，不误报为“尚未选课”', async () => {
    coursesMock.get.mockRejectedValueOnce(Object.assign(new Error('forbidden'), { response: { status: 403 } }))
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('无权访问或课程不可见')
    expect(wrapper.text()).not.toContain('还未选这门课')
    // 未拿到元数据时不发内容请求
    expect(coursesMock.getChapters).not.toHaveBeenCalled()
    expect(assignmentsMock.list).not.toHaveBeenCalled()
    expect(examsMock.list).not.toHaveBeenCalled()
    expect(progressMock.getCourse).not.toHaveBeenCalled()
    await wrapper.get('.back-list-btn').trigger('click')
    expect(routerState.push).toHaveBeenCalledWith('/student/courses')
  })

  it('is_enrolled=false 展示课程元数据与选课 CTA，不请求内容', async () => {
    coursesMock.get.mockResolvedValue({
      data: { ...course, is_enrolled: false, can_enroll: true },
    })
    coursesMock.enroll.mockResolvedValue({})
    const wrapper = mountView()
    await flushPromises()
    // 展示 hero 元数据与选课按钮
    expect(wrapper.text()).toContain('机器学习导论')
    expect(wrapper.text()).toContain('监督学习与模型评估')
    expect(wrapper.text()).toContain('还未选这门课')
    expect(wrapper.get('.hero-enroll-btn').exists()).toBe(true)
    // 未选课不请求章节/作业/考试/dashboard/进度
    expect(coursesMock.getChapters).not.toHaveBeenCalled()
    expect(assignmentsMock.list).not.toHaveBeenCalled()
    expect(examsMock.list).not.toHaveBeenCalled()
    expect(dashboardMock.student).not.toHaveBeenCalled()
    expect(progressMock.getCourse).not.toHaveBeenCalled()
  })

  it('选课成功后重新加载并进入已选状态', async () => {
    coursesMock.get
      .mockResolvedValueOnce({ data: { ...course, is_enrolled: false, can_enroll: true } })
      .mockResolvedValue({ data: course })
    coursesMock.getChapters.mockResolvedValue({ data: { items: chapters } })
  offeringsMock.experiments.mockResolvedValue({ data: { items: [{ entry_kind: 'lesson', entry_id: 712, status: 'published' }] } })
    assignmentsMock.list.mockResolvedValue({ data: { items: assignments } })
    examsMock.list.mockResolvedValue({ data: { items: exams } })
    dashboardMock.student.mockResolvedValue({ data: dashboardData() })
    progressMock.getCourse.mockResolvedValue(serverProgress(33, [701], 711))
    coursesMock.enroll.mockResolvedValue({})
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.get('.hero-enroll-btn').exists()).toBe(true)
    await wrapper.get('.hero-enroll-btn').trigger('click')
    await flushPromises()
    expect(coursesMock.enroll).toHaveBeenCalledWith('7')
    // 重新 fetchAll 后进入已选状态，渲染内容
    expect(wrapper.text()).toContain('继续学习')
    expect(coursesMock.getChapters).toHaveBeenCalled()
    expect(wrapper.text()).toContain('线性回归作业')
  })

  it('404 展示课程不存在并保留返回动作', async () => {
    coursesMock.get.mockRejectedValueOnce(Object.assign(new Error('not found'), { response: { status: 404 } }))
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('课程不存在')
    await wrapper.get('.back-list-btn').trigger('click')
    expect(routerState.push).toHaveBeenCalledWith('/student/courses')
  })

  it('通用失败展示重试并保留恢复动作', async () => {
    coursesMock.get
      .mockRejectedValueOnce(new Error('network'))
      .mockResolvedValueOnce({ data: course })
    coursesMock.getChapters.mockResolvedValue({ data: { items: chapters } })
  offeringsMock.experiments.mockResolvedValue({ data: { items: [{ entry_kind: 'lesson', entry_id: 712, status: 'published' }] } })
    assignmentsMock.list.mockResolvedValue({ data: { items: assignments } })
    examsMock.list.mockResolvedValue({ data: { items: exams } })
    dashboardMock.student.mockResolvedValue({ data: dashboardData() })
    progressMock.getCourse.mockResolvedValue(serverProgress(33, [701], 711))
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('加载课程失败')
    await wrapper.get('.retry-btn').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('机器学习导论')
  })

  it('S12 未选课且 can_enroll=false 时不展示加入按钮且不请求受限内容', async () => {
    coursesMock.get.mockResolvedValue({
      data: { ...course, is_enrolled: false, can_enroll: false },
    })
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.find('.hero-enroll-btn').exists()).toBe(false)
    expect(wrapper.text()).toContain('暂不支持自主加入')
    expect(coursesMock.getChapters).not.toHaveBeenCalled()
    expect(assignmentsMock.list).not.toHaveBeenCalled()
    expect(examsMock.list).not.toHaveBeenCalled()
    expect(offeringsMock.experiments).not.toHaveBeenCalled()
    expect(dashboardMock.student).not.toHaveBeenCalled()
    expect(progressMock.getCourse).not.toHaveBeenCalled()
    expect(gradebookMock.offerings).not.toHaveBeenCalled()
  })

  it('S52 实验列表局部失败保留页头与其他页签，且重试仅重新加载实验', async () => {
    mockOk()
    offeringsMock.experiments
      .mockRejectedValueOnce(new Error('timeout'))
      .mockResolvedValueOnce({ data: { items: [{ entry_kind: 'lesson', entry_id: 712, status: 'published' }] } })
    const wrapper = mountView()
    await flushPromises()
    expect(coursesMock.get).toHaveBeenCalledTimes(1)
    await wrapper.findAll('.course-tab').find(t => t.text() === '实验').trigger('click')
    expect(wrapper.text()).toContain('机器学习导论')
    expect(wrapper.text()).toContain('未能读取本班实验')
    expect(wrapper.text()).not.toContain('本班暂未发布实验')
    await wrapper.get('.retry-btn').trigger('click')
    await flushPromises()
    expect(coursesMock.get).toHaveBeenCalledTimes(1)
    expect(offeringsMock.experiments).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).toContain('决策树实验')
  })

  it('S04 章节页签整行可展开收起，并按 next_lesson_id 区分已完成/学习中/未学习', async () => {
    mockOk()
    const wrapper = mountView()
    await flushPromises()
    await wrapper.findAll('.course-tab').find(t => t.text() === '章节内容').trigger('click')
    const heads = wrapper.findAll('.chapter-accordion-head')
    expect(heads).toHaveLength(2)
    // 默认展开包含 next_lesson_id (711) 的第二章
    expect(heads[1].attributes('aria-expanded')).toBe('true')
    expect(wrapper.text()).toContain('学习中')
    expect(wrapper.text()).toContain('未学习')
    // 展开第一章
    await heads[0].trigger('click')
    expect(heads[0].attributes('aria-expanded')).toBe('true')
    expect(wrapper.text()).toContain('已完成')
    // 再次点击收起第一章
    await heads[0].trigger('click')
    expect(heads[0].attributes('aria-expanded')).toBe('false')
  })

  it('S08 公告区分未读/已读，标记已读失败时回滚为未读', async () => {
    mockOk()
    const wrapper = mountView()
    await flushPromises()
    await wrapper.findAll('.course-tab').find(t => t.text() === '公告').trigger('click')
    expect(wrapper.text()).toContain('未读')
    announcementsMock.markRead.mockRejectedValueOnce(new Error('fail'))
    await wrapper.get('.mark-read-btn').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('标记已读失败')
    expect(wrapper.get('.notice-read-state').text()).toBe('未读')
    expect(wrapper.find('.mark-read-btn').exists()).toBe(true)

    announcementsMock.markRead.mockResolvedValueOnce({ status: 204 })
    await wrapper.get('.mark-read-btn').trigger('click')
    await flushPromises()
    expect(wrapper.get('.notice-read-state').text()).toBe('已读')
    expect(wrapper.find('.mark-read-btn').exists()).toBe(false)
  })

  it('S02：已选课与未选课视图均安全渲染 Markdown 课程简介，不暴露原始 ## 或执行脚本', async () => {
    const mdDesc = [
      '## 课程简介',
      '',
      '系统学习概率论与数理统计仿真方法：',
      '',
      '- 大数定律与中心极限定理',
      '- 参数估计与假设检验',
      '',
      '```python',
      'import numpy as np',
      'samples = np.random.normal(0, 1, size=1000)',
      '```',
      '',
      '<script>window.__courseXss = 1</script><img src="x" onerror="alert(1)">',
    ].join('\n')

    // 1) 已选课（StudentCourseHero）
    mockOk()
    coursesMock.get.mockResolvedValue({ data: { ...course, title: '概率论与数理统计实验', description: mdDesc } })
    const enrolledWrapper = mountView()
    await flushPromises()
    const heroDesc = enrolledWrapper.get('.hero-desc')
    expect(heroDesc.find('h2').text()).toBe('课程简介')
    expect(heroDesc.findAll('ul li')).toHaveLength(2)
    expect(heroDesc.find('pre code').text()).toContain('np.random.normal')
    expect(heroDesc.text()).not.toContain('## 课程简介')
    expect(heroDesc.find('script').exists()).toBe(false)
    expect(heroDesc.find('[onerror]').exists()).toBe(false)
    enrolledWrapper.unmount()

    // 2) 未选课（unenrolled-desc）
    coursesMock.get.mockResolvedValue({
      data: { ...course, title: '概率论与数理统计实验', description: mdDesc, is_enrolled: false, can_enroll: false },
    })
    const unenrolledWrapper = mountView()
    await flushPromises()
    const unenrolledDesc = unenrolledWrapper.get('.unenrolled-desc')
    expect(unenrolledDesc.find('h2').text()).toBe('课程简介')
    expect(unenrolledDesc.findAll('ul li')).toHaveLength(2)
    expect(unenrolledDesc.text()).not.toContain('## 课程简介')
    expect(unenrolledDesc.find('script').exists()).toBe(false)
    expect(unenrolledDesc.find('[onerror]').exists()).toBe(false)
    unenrolledWrapper.unmount()
  })
})
