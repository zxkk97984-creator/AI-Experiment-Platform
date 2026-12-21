import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { reactive } from 'vue'

import { useAuthStore } from '../../../stores/auth.js'
import { resetStudentContext } from '../../../stores/studentContext.js'

const routerState = vi.hoisted(() => ({
  push: vi.fn(),
  replace: vi.fn(),
  query: {},
  route: null,
}))

vi.mock('vue-router', async (importOriginal) => {
  const actual = await importOriginal()
  const { reactive: vueReactive } = await import('vue')
  const route = vueReactive({ path: '/student', name: 'StudentHome', query: {} })
  routerState.route = route
  return {
    ...actual,
    useRouter: () => ({ push: routerState.push, replace: routerState.replace }),
    useRoute: () => route,
  }
})

const dashboardMock = vi.hoisted(() => ({ student: vi.fn() }))
const announcementsMock = vi.hoisted(() => ({ markRead: vi.fn() }))
const coursesMock = vi.hoisted(() => ({ getChapters: vi.fn() }))
const progressMock = vi.hoisted(() => ({ getCourse: vi.fn() }))
const academicsMock = vi.hoisted(() => ({ listTerms: vi.fn() }))
const accountMock = vi.hoisted(() => ({ profile: vi.fn() }))
const assignmentsMock = vi.hoisted(() => ({ list: vi.fn() }))
const examsMock = vi.hoisted(() => ({ list: vi.fn() }))
const experimentsMock = vi.hoisted(() => ({ listStudentCatalog: vi.fn(), listRecords: vi.fn() }))
const offeringsMock = vi.hoisted(() => ({ experiments: vi.fn() }))

vi.mock('../../../api/dashboard.js', () => ({ dashboardAPI: dashboardMock }))
vi.mock('../../../api/announcements.js', () => ({ announcementsAPI: announcementsMock }))
vi.mock('../../../api/courses.js', () => ({ coursesAPI: coursesMock }))
vi.mock('../../../api/progress.js', () => ({ progressAPI: progressMock }))
vi.mock('../../../api/academics.js', () => ({ academicsAPI: academicsMock }))
vi.mock('../../../api/accountManagement.js', () => ({ accountAPI: accountMock }))
vi.mock('../../../api/assignments.js', () => ({ assignmentsAPI: assignmentsMock }))
vi.mock('../../../api/exams.js', () => ({ examsAPI: examsMock }))
vi.mock('../../../api/experiments.js', () => ({ experimentsAPI: experimentsMock }))
vi.mock('../../../api/offerings.js', () => ({ offeringsAPI: offeringsMock }))

import DashboardView from '../DashboardView.vue'

function deferred() {
  let resolveFn
  let rejectFn
  const promise = new Promise((res, rej) => {
    resolveFn = res
    rejectFn = rej
  })
  return { promise, resolve: resolveFn, reject: rejectFn }
}

const makeAnnouncement = (id, overrides = {}) => ({
  id,
  title: `公告${id}`,
  content: `公告${id}的正文`,
  priority: id === 9 ? 'important' : 'normal',
  scope: 'course',
  course_id: 2,
  course_title: '机器学习导论',
  author_name: '王老师',
  published_at: '2026-08-01T04:00:00Z',
  expires_at: null,
  is_read: id !== 9,
  ...overrides,
})

const academicTermsData = () => ({
  items: [
    {
      id: 2,
      name: '2026—2027 学年第一学期（秋季）',
      start_date: '2026-08-01',
      end_date: '2027-01-31',
      status: 'active',
    },
    {
      id: 1,
      name: '2025—2026 学年第二学期（春季）',
      start_date: '2026-02-01',
      end_date: '2026-07-31',
      status: 'closed',
    },
  ],
})

const dashboardData = () => ({
  student_no: '20260001',
  teaching_classes: ['智科一班'],
  summary: {
    course_count: 3,
    pending_assignment_count: 1,
    upcoming_exam_count: 1,
    unread_announcement_count: 2,
  },
  priority_items: [
    {
      kind: 'assignment',
      id: 4,
      course_id: 2,
      offering_id: 21,
      title: '特征工程',
      course_title: '机器学习导论',
      time_at: '2099-08-02T15:59:00Z',
      urgency: 'normal',
      route: '/student/assignments/4',
    },
    {
      kind: 'exam',
      id: 5,
      course_id: 3,
      offering_id: 22,
      in_progress: true,
      title: '阶段测试',
      course_title: '程序设计基础',
      time_at: '2099-08-03T01:00:00Z',
      urgency: 'urgent',
      route: '/student/exams/5',
    },
    {
      kind: 'experiment',
      id: 6,
      course_id: 2,
      offering_id: 21,
      title: '数据清洗实验',
      course_title: '机器学习导论',
      time_at: '2099-08-04T01:00:00Z',
      urgency: 'normal',
      route: '/student/courses/2/notebook/8?offering_id=21',
    },
  ],
  continue_learning: {
    kind: 'lesson_experiment',
    title: '决策树实验',
    subtitle: '机器学习导论',
    updated_at: '2026-08-01T05:10:00Z',
    route: '/student/courses/2/notebook/8?offering_id=21',
  },
  courses: [
    {
      id: 2,
      title: '机器学习导论',
      academic_term: '2026—2027 学年第一学期（秋季）',
      teaching_classes: ['智科一班'],
      course_offerings: [
        { id: 21, academic_term_id: 2, class_name: 'Python A班', code: 'ML-A', term_name: '2026—2027 学年第一学期（秋季）', teacher_name: '张老师', status: 'active' },
      ],
      pending_assignment_count: 1,
      upcoming_exam_count: 0,
      last_activity_at: '2026-08-01T05:10:00Z',
      route: '/student/courses/2',
    },
    {
      id: 3,
      title: '程序设计基础',
      academic_term: '2026—2027 学年第一学期（秋季）',
      teaching_classes: ['智科一班'],
      course_offerings: [
        { id: 22, academic_term_id: 2, class_name: '程序设计 B班', code: 'CS-B', term_name: '2026—2027 学年第一学期（秋季）', teacher_name: '李老师', status: 'active' },
      ],
      pending_assignment_count: 0,
      upcoming_exam_count: 1,
      last_activity_at: null,
      route: '/student/courses/3',
    },
    {
      id: 5,
      title: '往期课程',
      academic_term: '2025—2026 学年第二学期（春季）',
      teaching_classes: [],
      course_offerings: [
        { id: 25, academic_term_id: 1, class_name: '旧学期班', term_name: '2025—2026 学年第二学期（春季）', status: 'active', read_only: true },
      ],
      pending_assignment_count: 0,
      upcoming_exam_count: 0,
      last_activity_at: null,
      route: '/student/courses/5',
    },
  ],
  recent_feedback: [],
  announcements: [
    makeAnnouncement(9, { title: '实验课机房调整', content: '本周实验课调整到 A302。', is_read: false }),
    makeAnnouncement(10),
  ],
})

const chaptersData = () => ({
  items: [
    {
      id: 1,
      order_index: 0,
      title: '第 1 章 基础准备',
      lessons: [
        { id: 7, title: '数据准备', content_type: 'markdown' },
        { id: 8, title: '模型训练', content_type: 'notebook' },
      ],
    },
    {
      id: 2,
      order_index: 1,
      title: '第 2 章 综合实践',
      lessons: [
        { id: 9, title: '特征工程实践', content_type: 'markdown' },
        { id: 10, title: '结果评估', content_type: 'markdown' },
      ],
    },
  ],
})

const progressData = () => ({
  course_id: 2,
  total: 4,
  completed: 1,
  percent: 25,
  next_lesson_id: 8,
  items: [
    { lesson_id: 7, status: 'completed' },
    { lesson_id: 8, status: 'in_progress' },
    { lesson_id: 9, status: 'in_progress', last_accessed_at: null },
    { lesson_id: 10, status: 'in_progress', last_accessed_at: null },
  ],
})

const mountedWrappers = []

function mountView(query = {}) {
  routerState.route.query = reactive({ ...query })
  const pinia = createPinia()
  setActivePinia(pinia)
  useAuthStore().setUser({ id: 1, username: 'stu', real_name: '张同学', role: 'student' })
  const wrapper = mount(DashboardView, {
    global: {
      plugins: [pinia],
      stubs: {
        AppLayout: {
          props: ['variant', 'studentContext', 'contentMode', 'mobileTitle'],
          template: '<main :data-variant="variant" :data-student-class="studentContext?.className" :data-student-term="studentContext?.currentTerm"><slot /></main>',
        },
        RouterLink: {
          props: ['to'],
          template: '<a :data-to="typeof to === \'string\' ? to : JSON.stringify(to)"><slot /></a>',
        },
        WsDrawer: {
          props: ['modelValue', 'title', 'subtitle', 'width'],
          emits: ['update:modelValue'],
          template: '<div v-if="modelValue" class="ws-drawer-stub" :data-title="title"><slot /></div>',
        },
      },
    },
  })
  mountedWrappers.push(wrapper)
  return wrapper
}

beforeEach(() => {
  localStorage.clear()
  sessionStorage.clear()
  resetStudentContext()
  vi.clearAllMocks()
  routerState.route.query = {}
  dashboardMock.student.mockResolvedValue({ data: dashboardData() })
  announcementsMock.markRead.mockResolvedValue({ status: 204 })
  coursesMock.getChapters.mockResolvedValue({ data: chaptersData() })
  progressMock.getCourse.mockResolvedValue({ data: progressData() })
  academicsMock.listTerms.mockResolvedValue({ data: academicTermsData() })
  accountMock.profile.mockResolvedValue({ data: { administrative_class: { id: 1, name: '大数据1班', entry_year: 2024 } } })
  assignmentsMock.list.mockResolvedValue({ data: { items: [] } })
  examsMock.list.mockResolvedValue({ data: { items: [] } })
  experimentsMock.listStudentCatalog.mockResolvedValue({ data: { items: [] } })
  experimentsMock.listRecords.mockResolvedValue({ data: { items: [] } })
  offeringsMock.experiments.mockResolvedValue({ data: { items: [] } })
})

afterEach(() => {
  while (mountedWrappers.length) {
    mountedWrappers.pop().unmount()
  }
  resetStudentContext()
  document.body.innerHTML = ''
})

describe('学生学习首页 DashboardView（S01 / S56）', () => {
  it('新用户有有效继续学习目标时默认定位对应教学班，不显示营销问候', async () => {
    const wrapper = mountView()
    await flushPromises()
    // 一次本学期总览 + 自动定位后的范围校验，随后工作台使用同一范围。
    expect(dashboardMock.student.mock.calls.length).toBeGreaterThanOrEqual(2)
    expect(dashboardMock.student.mock.calls.every(([params]) => params.academic_term_id === 2)).toBe(true)
    expect(academicsMock.listTerms).toHaveBeenCalledWith({ page: 1, page_size: 100 })
    expect(wrapper.get('.dash-title').text()).toBe('机器学习导论')
    expect(wrapper.text()).toContain('2026—2027 学年第一学期（秋季）')
    expect(wrapper.text()).toContain('Python A班')
    expect(wrapper.text()).toContain('ML-A')
    expect(wrapper.text()).not.toContain('你好，')
    expect(wrapper.text()).not.toContain('先完成今天最重要的一件事')
    expect(wrapper.get('main').attributes('data-student-class')).toBe('大数据1班')
    expect(wrapper.get('main').attributes('data-student-term')).toBe('2026—2027 学年第一学期（秋季）')
    expect(wrapper.find('.overview-courses').exists()).toBe(false)
  })

  it('用户主动选择全部课程总览后，迟到响应与刷新都尊重总览，不再静默切回单课', async () => {
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.get('.dash-title').text()).toBe('机器学习导论')
    const overviewButton = wrapper.findAll('button').find(button => button.text().includes('全部课程概览'))
    await overviewButton.trigger('click')
    await flushPromises()
    expect(wrapper.get('.dash-title').text()).toBe('学习总览')
    expect(wrapper.find('.overview-courses').text()).toContain('机器学习导论')
    expect(wrapper.find('.overview-scope-badge').text()).toContain('全部课程')
    expect(wrapper.text()).toContain('2026—2027 学年第一学期（秋季）')
    const saved = JSON.parse(sessionStorage.getItem('dai.student.context.v1:1'))
    expect(saved).toMatchObject({ courseId: null, offeringId: null, overviewExplicit: true })
    // 再等待若干异步响应，不会被默认定位逻辑切回。
    await flushPromises()
    expect(wrapper.get('.dash-title').text()).toBe('学习总览')
    expect(wrapper.find('.overview-courses').exists()).toBe(true)
  })

  it('学期接口失败时不阻断工作台并如实显示暂无学期信息', async () => {
    academicsMock.listTerms.mockRejectedValue(new Error('terms unavailable'))
    assignmentsMock.list.mockResolvedValue({
      data: { items: [{ id: 4, course_id: 2, offering_id: 21, title: '特征工程', due_at: '2099-08-02T15:59:00Z', is_submitted: false }] },
    })
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('暂无学期信息')
    expect(wrapper.text()).toContain('特征工程')
  })

  it('同名课程与平行教学班不被合并，且展示区分编号', async () => {
    const data = dashboardData()
    data.courses = [
      {
        id: 2,
        title: '机器学习导论',
        academic_term: academicTermsData().items[0].name,
        course_offerings: [
          { id: 21, academic_term_id: 2, class_name: '一班', code: 'ML-01', teacher_name: '张老师', status: 'active' },
          { id: 22, academic_term_id: 2, class_name: '二班', code: 'ML-02', teacher_name: '李老师', status: 'active' },
        ],
        route: '/student/courses/2',
      },
    ]
    // 本用例专测总览下的同名平行班展示：没有继续学习目标时不产生默认定位。
    data.continue_learning = null
    dashboardMock.student.mockResolvedValue({ data })
    const wrapper = mountView()
    await flushPromises()
    const rows = wrapper.findAll('.flat-course-row')
    expect(rows).toHaveLength(2)
    expect(rows[0].text()).toContain('ML-01')
    expect(rows[1].text()).toContain('ML-02')
  })

  it('选中单课后渲染 S01 课程页头，且继续学习按钮指向当前课程/班级的同一可达记录', async () => {
    const wrapper = mountView({ course_id: '2', offering_id: '21' })
    await flushPromises()
    expect(wrapper.get('.dash-title').text()).toBe('机器学习导论')
    expect(wrapper.text()).toContain('张老师')
    expect(wrapper.text()).toContain('Python A班')
    expect(wrapper.text()).toContain('ML-A')
    expect(wrapper.text()).toContain('课程资料')
    expect(wrapper.text()).toContain('我的成绩')
    expect(wrapper.get('.continue-section').text()).toContain('决策树实验')
    expect(wrapper.get('.continue-section').text()).toContain('已完成 1 / 4 课时')
    expect(wrapper.get('.continue-section').text()).toContain('学习进度 25%')
    await wrapper.get('.continue-btn').trigger('click')
    expect(routerState.push).toHaveBeenCalledWith('/student/courses/2/notebook/8?offering_id=21')
  })

  it('后端 continue_learning 指向其他课程时，单课页不串课而改用本班 next_lesson_id', async () => {
    const data = dashboardData()
    data.continue_learning = {
      kind: 'lesson_experiment',
      title: '其他课程实验',
      route: '/student/courses/3/notebook/99?offering_id=22',
    }
    dashboardMock.student.mockResolvedValue({ data })
    const wrapper = mountView({ course_id: '2', offering_id: '21' })
    await flushPromises()
    expect(wrapper.get('.continue-section').text()).not.toContain('其他课程实验')
    expect(wrapper.get('.continue-section').text()).toContain('模型训练')
    await wrapper.get('.continue-btn').trigger('click')
    expect(routerState.push).toHaveBeenCalledWith('/student/courses/2/lessons/8?offering_id=21')
  })

  it('按续学链接指定的授课实例加载进度', async () => {
    const data = dashboardData()
    data.continue_learning.route = '/student/courses/2/notebook/8?from=home&offering_id=14'
    dashboardMock.student.mockResolvedValue({ data })
    const wrapper = mountView()
    await flushPromises()
    expect(progressMock.getCourse).toHaveBeenCalledWith(2, 14)
    await wrapper.get('.continue-btn').trigger('click')
    expect(routerState.push).toHaveBeenCalledWith('/student/courses/2/notebook/8?from=home&offering_id=14')
  })

  it('分段进度条按实际章节课时数渲染，且所有未访问课时均为 in_progress 时仅 next_lesson_id 为当前步', async () => {
    const wrapper = mountView({ course_id: '2', offering_id: '21' })
    await flushPromises()
    const chapters = wrapper.findAll('.seg-chapter')
    expect(chapters).toHaveLength(2)
    expect(chapters[0].findAll('.seg-cell')).toHaveLength(2)
    expect(chapters[1].findAll('.seg-cell')).toHaveLength(2)
    const cells = wrapper.findAll('.seg-cell')
    expect(cells[0].classes()).toContain('is-completed')
    expect(cells[1].classes()).toContain('is-current')
    expect(cells[2].classes()).toContain('is-pending')
    expect(cells[3].classes()).toContain('is-pending')
    expect(wrapper.findAll('.seg-cell[aria-current="step"]')).toHaveLength(1)
  })

  it('下一课位于后续章节页时翻页拉取并准确命中', async () => {
    const many = Array.from({ length: 104 }, (_, i) => ({
      id: i + 1,
      order_index: i,
      title: `章${i + 1}`,
      lessons: [{ id: i + 1, title: `课时${i + 1}`, content_type: 'markdown' }],
    }))
    coursesMock.getChapters.mockImplementation(async (_, { page = 1 } = {}) => ({
      data: { items: many.slice((page - 1) * 100, page * 100), page_size: 100, total: 104 },
    }))
    progressMock.getCourse.mockResolvedValue({ data: { total: 104, completed: 102, percent: 98, next_lesson_id: 103, items: [] } })
    const data = dashboardData()
    data.continue_learning = null
    dashboardMock.student.mockResolvedValue({ data })
    const wrapper = mountView({ course_id: '2', offering_id: '21' })
    await flushPromises()
    expect(coursesMock.getChapters).toHaveBeenCalledTimes(2)
    expect(coursesMock.getChapters).toHaveBeenLastCalledWith(2, { page: 2, page_size: 100 })
    expect(wrapper.get('.continue-section').text()).toContain('课时103')
  })

  it('区分进度未知与真实 0%，以及空课程无课时', async () => {
    progressMock.getCourse.mockRejectedValueOnce(new Error('unavailable'))
    const wUnknown = mountView({ course_id: '2', offering_id: '21' })
    await flushPromises()
    expect(wUnknown.get('.continue-section').text()).toContain('进度未知')
    expect(wUnknown.get('.continue-section').text()).not.toMatch(/\d+%/)
    expect(wUnknown.findAll('.seg-cell')).toHaveLength(0)
    wUnknown.unmount()

    resetStudentContext()
    sessionStorage.clear()
    progressMock.getCourse.mockResolvedValueOnce({ data: { total: 4, completed: 0, percent: 0, next_lesson_id: 7, items: [] } })
    const wZero = mountView({ course_id: '2', offering_id: '21' })
    await flushPromises()
    expect(wZero.get('.continue-section').text()).toContain('已完成 0 / 4 课时')
    expect(wZero.get('.continue-section').text()).toContain('学习进度 0%')
    wZero.unmount()

    resetStudentContext()
    sessionStorage.clear()
    progressMock.getCourse.mockResolvedValueOnce({ data: { total: 0, completed: 0, percent: 0, next_lesson_id: null, items: [] } })
    const wEmpty = mountView({ course_id: '2', offering_id: '21' })
    await flushPromises()
    expect(wEmpty.get('.continue-section').text()).toContain('暂无已发布课时')
    expect(wEmpty.get('.continue-section').text()).not.toMatch(/\d+%/)
  })

  it('已提交与全部任务来自完整接口而非 priority_items，支持类型筛选与截止排序', async () => {
    const data = dashboardData()
    data.priority_items = []
    dashboardMock.student.mockResolvedValue({ data })
    assignmentsMock.list.mockResolvedValue({
      data: {
        items: [
          { id: 11, course_id: 2, offering_id: 21, title: '待交作业A', due_at: '2099-09-05T10:00:00Z', is_submitted: false },
          { id: 12, course_id: 2, offering_id: 21, title: '已交作业B', due_at: '2099-09-01T10:00:00Z', is_submitted: true },
        ],
      },
    })
    examsMock.list.mockResolvedValue({
      data: {
        items: [
          { id: 21, course_id: 2, offering_id: 21, title: '进行中测验', student_status: 'in_progress', end_at: '2099-09-10T10:00:00Z', duration_minutes: 60 },
          { id: 22, course_id: 2, offering_id: 21, title: '已评考试', student_status: 'graded', end_at: '2026-01-10T10:00:00Z' },
        ],
      },
    })
    offeringsMock.experiments.mockResolvedValue({
      data: {
        items: [
          { entry_kind: 'lesson', entry_id: 8, status: 'published', deadline: '2099-09-03T10:00:00Z' },
        ],
      },
    })
    experimentsMock.listRecords.mockResolvedValue({
      data: { items: [{ offering_id: 21, lesson_id: 8, status: 'submitted' }] },
    })

    const wrapper = mountView({ course_id: '2', offering_id: '21' })
    await flushPromises()

    // 待完成：进行中考试排在最前，共 2 项
    const pendingRows = wrapper.findAll('.task-row')
    expect(pendingRows).toHaveLength(2)
    expect(pendingRows[0].text()).toContain('进行中测验')
    expect(pendingRows[1].text()).toContain('待交作业A')

    // 切到“已提交”：包含作业、考试、实验全部 3 项已提交记录
    await wrapper.get('[data-task-tab="submitted"]').trigger('click')
    const submittedText = wrapper.findAll('.task-row').map(r => r.text()).join('\n')
    expect(wrapper.findAll('.task-row')).toHaveLength(3)
    expect(submittedText).toContain('已交作业B')
    expect(submittedText).toContain('已评考试')
    expect(submittedText).toContain('模型训练')

    // 切到“全部任务”：共 5 项
    await wrapper.get('[data-task-tab="all"]').trigger('click')
    expect(wrapper.findAll('.task-row')).toHaveLength(5)
  })

  it('任务子接口部分失败时保留成功数据、提示不完整并支持局部重试', async () => {
    const data = dashboardData()
    data.priority_items = []
    dashboardMock.student.mockResolvedValue({ data })
    assignmentsMock.list.mockResolvedValue({
      data: { items: [{ id: 11, course_id: 2, offering_id: 21, title: '正常作业', due_at: '2099-09-05T10:00:00Z', is_submitted: false }] },
    })
    examsMock.list
      .mockRejectedValueOnce(new Error('exam api down'))
      .mockResolvedValueOnce({
        data: { items: [{ id: 21, course_id: 2, offering_id: 21, title: '恢复的考试', student_status: 'ready', end_at: '2099-09-06T10:00:00Z' }] },
      })

    const wrapper = mountView({ course_id: '2', offering_id: '21' })
    await flushPromises()
    expect(wrapper.text()).toContain('正常作业')
    expect(wrapper.get('.task-partial-alert').text()).toContain('考试')
    expect(wrapper.get('[data-task-tab="pending"]').text()).toContain('1+')

    await wrapper.get('.task-partial-alert .retry-inline').trigger('click')
    await flushPromises()
    expect(wrapper.find('.task-partial-alert').exists()).toBe(false)
    expect(wrapper.text()).toContain('恢复的考试')
  })

  it('继续学习按钮拒绝非 /student 范围路由', async () => {
    const data = dashboardData()
    data.continue_learning = { ...data.continue_learning, route: 'https://evil.example' }
    dashboardMock.student.mockResolvedValue({ data })
    const wrapper = mountView()
    await flushPromises()
    const btn = wrapper.get('.continue-btn')
    expect(btn.attributes('disabled')).toBeDefined()
    await btn.trigger('click')
    expect(routerState.push).not.toHaveBeenCalled()
  })

  it('切到课程 A 时仍显示课程 B 的进行中考试提醒', async () => {
    const wrapper = mountView({ course_id: '2', offering_id: '21' })
    await flushPromises()
    const banner = wrapper.get('.urgent-banner')
    expect(banner.text()).toContain('程序设计基础')
    expect(banner.text()).toContain('阶段测试')
    await banner.get('.urgent-banner-action').trigger('click')
    expect(routerState.push).toHaveBeenCalledWith('/student/exams/5')
  })

  it('最近反馈使用真实分数单位，未评分不伪造 0 分', async () => {
    const data = dashboardData()
    data.recent_feedback = [
      { kind: 'assignment', id: 1, title: '正数求和', score: 92, max_score: 100, feedback: '逻辑清晰', graded_at: '2026-08-01T08:00:00Z', route: '/student/submissions/1' },
      { kind: 'experiment', id: 2, title: '未公开实验', score: null, max_score: null, feedback: null, graded_at: '2026-08-01T07:00:00Z', route: '/student/experiments/2' },
    ]
    dashboardMock.student.mockResolvedValue({ data })
    const wrapper = mountView({ course_id: '2', offering_id: '21' })
    await flushPromises()
    const items = wrapper.findAll('.feedback-item')
    expect(items).toHaveLength(2)
    expect(items[0].text()).toContain('92 / 100 分')
    expect(items[0].text()).toContain('逻辑清晰')
    expect(items[1].text()).toContain('待评分')
    expect(items[1].text()).not.toContain('0 分')
    await items[0].get('.feedback-action').trigger('click')
    expect(routerState.push).toHaveBeenCalledWith('/student/submissions/1')
  })

  it('快速切换 A→B→A 时，旧 A 班迟到响应不会覆盖新 A 班数据（S-T01）', async () => {
    const oldScopedDash = deferred()
    const oldProgress = deferred()
    const makeFb = (title) => ({ ...dashboardData(), recent_feedback: [{ kind: 'assignment', id: 9, title, score: 90, max_score: 100, route: '/student/submissions/9' }] })
    let seenB = false
    let initialACalls = 0

    dashboardMock.student.mockImplementation((params) => {
      if (!params?.course_id) return Promise.resolve({ data: dashboardData() })
      if (params.course_id === 3) {
        seenB = true
        return Promise.resolve({ data: makeFb('B班反馈') })
      }
      if (params.course_id === 2 && !seenB) {
        initialACalls += 1
        // 第 1 次由 context.loadScope 发起；第 2 次是视图首批加载，挂起以模拟迟到响应
        return initialACalls === 1 ? Promise.resolve({ data: dashboardData() }) : oldScopedDash.promise
      }
      return Promise.resolve({ data: makeFb('A班最新反馈') })
    })

    progressMock.getCourse
      .mockReturnValueOnce(oldProgress.promise)
      .mockResolvedValueOnce({ data: { total: 4, completed: 2, percent: 50, next_lesson_id: 9, items: [] } })
      .mockResolvedValueOnce({ data: { total: 4, completed: 3, percent: 75, next_lesson_id: 10, items: [] } })

    const wrapper = mountView({ course_id: '2', offering_id: '21' })
    await flushPromises()

    routerState.route.query = reactive({ course_id: '3', offering_id: '22' })
    await flushPromises()

    routerState.route.query = reactive({ course_id: '2', offering_id: '21' })
    await flushPromises()

    // 旧响应后到
    oldScopedDash.resolve({ data: makeFb('A班过期反馈') })
    oldProgress.resolve({ data: { total: 4, completed: 0, percent: 0, next_lesson_id: 7, items: [] } })
    await flushPromises()

    expect(wrapper.text()).toContain('A班最新反馈')
    expect(wrapper.text()).not.toContain('A班过期反馈')
    expect(wrapper.text()).toContain('学习进度 75%')
  })

  it('全课程日程抽屉按真实时区排序且统计今日全部安排，公告标记已读支持失败回滚', async ({ onTestFinished }) => {
    const first = new Date(2031, 9, 11, 1, 15)
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(first.getTime() - 60000)
    onTestFinished(() => vi.useRealTimers())

    const data = dashboardData()
    data.schedule_items = [
      { kind: 'exam', id: 2, title: '第二项', course_title: '课程B', time_at: new Date(+first + 3600000).toISOString().slice(0, -1), route: '/student/exams/2' },
      { kind: 'assignment', id: 1, title: '第一项', course_title: '课程A', time_at: first.toISOString(), route: '/student/assignments/1' },
      { kind: 'assignment', id: 3, title: '无日期作业', time_at: null, route: '/student/assignments/3' },
    ]
    dashboardMock.student.mockResolvedValue({ data })

    const wrapper = mountView()
    await flushPromises()

    await wrapper.get('.dash-date-btn').trigger('click')
    const drawer = wrapper.get('.ws-drawer-stub[data-title="日程与公告"]')
    expect(drawer.get('.schedule-note').text()).toContain('今天有 2 项安排')
    const items = drawer.findAll('.schedule-item')
    expect(items).toHaveLength(2)
    expect(items[0].text()).toContain('第一项')
    expect(items[1].text()).toContain('第二项')
    expect(drawer.text()).not.toContain('无日期作业')

    // 切到公告标签：失败回滚
    await drawer.findAll('button[role="tab"]')[1].trigger('click')
    announcementsMock.markRead.mockRejectedValueOnce(new Error('network'))
    await drawer.get('.mark-read-btn').trigger('click')
    await flushPromises()
    expect(drawer.text()).toContain('标记已读失败')
    expect(drawer.find('.mark-read-btn').exists()).toBe(true)

    // 再次点击成功
    announcementsMock.markRead.mockResolvedValueOnce({ status: 204 })
    await drawer.get('.mark-read-btn').trigger('click')
    await flushPromises()
    expect(drawer.find('.mark-read-btn').exists()).toBe(false)
  })

  it('聚合请求失败显示错误并可重试', async () => {
    dashboardMock.student
      .mockRejectedValueOnce(new Error('network'))
      .mockResolvedValueOnce({ data: dashboardData() })
    assignmentsMock.list.mockResolvedValue({
      data: { items: [{ id: 4, course_id: 2, offering_id: 21, title: '特征工程', due_at: '2099-08-02T15:59:00Z', is_submitted: false }] },
    })
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('加载失败')
    await wrapper.get('.retry-btn').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('特征工程')
  })

  it('全空数据展示真实空态且不出现虚构百分比', async () => {
    dashboardMock.student.mockResolvedValue({
      data: {
        student_no: null,
        teaching_classes: [],
        summary: { course_count: 0, pending_assignment_count: 0, upcoming_exam_count: 0, unread_announcement_count: 0 },
        priority_items: [],
        continue_learning: null,
        courses: [],
        recent_feedback: [],
        announcements: [],
      },
    })
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('暂未开始课程学习')
    expect(wrapper.text()).toContain('暂无待办')
    expect(wrapper.text()).toContain('暂无最近反馈')
    expect(wrapper.text()).toContain('暂无课程')
    expect(wrapper.text()).not.toMatch(/\d+%/)
  })

  it('源码不含设计稿样例数据、v-html 或旧大圆角/独立字体覆盖', () => {
    const here = dirname(fileURLToPath(import.meta.url))
    const source = readFileSync(resolve(here, '../DashboardView.vue'), 'utf-8')
    for (const sample of ['林书瑶', '12111', 'Python 与 AI 实验全流程', '统计练习：均值与方差', 'v-html']) {
      expect(source).not.toContain(sample)
    }
    expect(source).not.toMatch(/--(?:display|body|mono)-font:/)
    expect(source).not.toMatch(/border-radius:\s*(?:8|9|10|16)px/)
  })
})
