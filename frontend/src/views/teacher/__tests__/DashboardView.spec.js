import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { useAuthStore } from '../../../stores/auth.js'

const routerState = vi.hoisted(() => ({ push: vi.fn() }))

vi.mock('vue-router', async (importOriginal) => {
  const actual = await importOriginal()
  return {
    ...actual,
    useRouter: () => ({ push: routerState.push }),
    useRoute: () => ({ path: '/teacher' }),
  }
})

const teacherMock = vi.hoisted(() => ({ teacher: vi.fn() }))
const announcementsMock = vi.hoisted(() => ({ create: vi.fn(), markRead: vi.fn() }))
const academicsMock = vi.hoisted(() => ({ listTerms: vi.fn() }))

vi.mock('../../../api/dashboard.js', () => ({ dashboardAPI: teacherMock }))
vi.mock('../../../api/announcements.js', () => ({ announcementsAPI: announcementsMock }))
vi.mock('../../../api/academics.js', () => ({ academicsAPI: academicsMock }))

import DashboardView from '../DashboardView.vue'

const dashboardData = (overrides = {}) => ({
  summary: {
    course_count: 2,
    active_course_count: 2,
    student_count: 46,
    pending_grading_count: 7,
    pending_review_count: 3,
    upcoming_deadline_count: 3,
    pending_release_count: 0,
  },
  work_items: [
    {
      kind: 'experiment_review',
      id: 21,
      title: '决策树实验 · 1 份提交待评分',
      course_id: 2,
      course_title: '机器学习导论',
      detail: '等待教师反馈',
      count: 1,
      status: 'pending_grading',
      time_at: '2026-08-01T05:40:00Z',
      urgency: 'soon',
      route: '/teacher/submissions/21',
    },
  ],
  course_health: [
    {
      course_id: 2,
      title: '机器学习导论',
      student_count: 24,
      pending_review_count: 3,
      upcoming_deadline_count: 1,
      at_risk_submitted_count: 18,
      at_risk_expected_count: 24,
      route: '/teacher/courses/2/manage',
    },
  ],
  recent_activity: [
    {
      kind: 'experiment_submission',
      id: 21,
      title: '张同学提交了决策树实验',
      course_title: '机器学习导论',
      actor_name: '张同学',
      happened_at: '2026-08-01T05:40:00Z',
      route: '/teacher/submissions/21',
    },
  ],
  recent_submissions: [
    {
      kind: 'experiment',
      id: 21,
      student_name: '张同学',
      student_no: '2026011201',
      entry_title: '决策树实验',
      course_id: 2,
      course_title: '机器学习导论',
      status: 'pending_grading',
      status_tone: 'warning',
      tests_passed: null,
      tests_total: null,
      ai_score: null,
      score: null,
      submitted_at: '2026-08-01T05:40:00Z',
      route: '/teacher/submissions/21',
    },
  ],
  managed_courses: [{ id: 2, title: '机器学习导论' }],
  announcements: [],
  ...overrides,
})

function mountView() {
  const pinia = createPinia()
  setActivePinia(pinia)
  useAuthStore().setUser({ id: 1, username: 'teacher', real_name: '王老师', role: 'teacher' })
  return mount(DashboardView, {
    global: {
      plugins: [pinia],
      stubs: {
        AppLayout: {
          props: ['variant'],
          template: '<main class="layout-stub" :data-variant="variant"><slot /></main>',
        },
      },
    },
    // attachTo document.body：焦点恢复断言需要组件在 jsdom DOM 中
    attachTo: document.body,
  })
}

beforeEach(() => {
  localStorage.clear()
  vi.clearAllMocks()
  teacherMock.teacher.mockReset()
  academicsMock.listTerms.mockReset()
  academicsMock.listTerms.mockResolvedValue({
    data: {
      items: [
        {
          id: 9,
          name: '2026-2027 学年第一学期（秋季）',
          status: 'active',
          start_date: '2026-08-01',
          end_date: '2027-01-31',
        },
      ],
    },
  })
  announcementsMock.create.mockReset()
  announcementsMock.markRead.mockReset()
})

describe('教师首页 DashboardView', () => {
  it('挂载时请求一次聚合数据', async () => {
    teacherMock.teacher.mockResolvedValue({ data: dashboardData() })
    mountView()
    await flushPromises()
    expect(teacherMock.teacher).toHaveBeenCalledTimes(1)
    expect(academicsMock.listTerms).toHaveBeenCalledWith({ page: 1, page_size: 100 })
  })

  it('使用统一默认外壳，并只读展示教务系统当前学期', async () => {
    teacherMock.teacher.mockResolvedValue({ data: dashboardData() })
    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.get('.layout-stub').attributes('data-variant')).toBeUndefined()
    expect(wrapper.get('.current-term').text()).toContain('2026-2027 学年第一学期（秋季）')
    expect(wrapper.find('.current-term select').exists()).toBe(false)
  })

  it.each(['2026-08-01T21:40:00', '2026-08-01T21:40:00Z'])('工作台使用同一 UTC 时间显示截止和提交：%s', async (time) => {
    const data = dashboardData()
    Object.assign(data.work_items[0], { kind: 'deadline', time_at: time })
    data.recent_submissions[0].submitted_at = time
    teacherMock.teacher.mockResolvedValue({ data })
    const wrapper = mountView()
    await flushPromises()
    const expected = new Intl.DateTimeFormat('zh-CN', {
      month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit',
    }).format(new Date('2026-08-01T21:40:00Z'))
    for (const selector of ['.review-stat', '.queue-main', '.submission-time']) {
      expect(wrapper.get(selector).text()).toContain(expected)
    }
    wrapper.unmount()
  })

  it('展示真实摘要与工作队列，旧硬编码时间线消失', async () => {
    teacherMock.teacher.mockResolvedValue({ data: dashboardData() })
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('待评分')
    expect(wrapper.text()).toContain('近 7 天截止')
    expect(wrapper.text()).toContain('决策树实验 · 1 份提交待评分')
    expect(wrapper.text()).toContain('待评分')
    expect(wrapper.text()).not.toContain('12 份待批改')
    expect(wrapper.text()).not.toContain('平均用时')
  })

  it('工作队列主按钮跳转第一个工作项', async () => {
    teacherMock.teacher.mockResolvedValue({ data: dashboardData() })
    const wrapper = mountView()
    await flushPromises()
    await wrapper.get('.work-queue-btn').trigger('click')
    expect(routerState.push).toHaveBeenCalledWith('/teacher/submissions/21')
  })

  it('实验复核与人工待评分按状态分开，同号项切换后保持正确的队列按钮与目标', async () => {
    const base = dashboardData().work_items[0]
    const path = '/teacher/submissions/unified?kind=experiment&entry_id=21&entry_type=module&status='
    const pending = { ...base, title: '人工评分', route: path + 'pending_grading' }
    const review = { ...base, title: '教师复核', status: 'review_required', route: path + 'review_required' }
    teacherMock.teacher.mockResolvedValue({ data: dashboardData({ work_items: [pending, review] }) })
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.get('.focus-kicker').text()).toContain('实验复核')
    expect(wrapper.get('.focus-card').text()).not.toContain('AI 评分复核')
    const reviewNode = wrapper.findAll('.queue-item')[1].element
    const filter = label => wrapper.findAll('.segment').find(b => b.text() === label).trigger('click')
    await filter('待复核')
    expect(wrapper.findAll('.queue-item')).toHaveLength(1)
    expect(wrapper.get('.queue-item').element).toBe(reviewNode)
    await wrapper.get('.queue-item').trigger('click')
    expect(routerState.push).toHaveBeenLastCalledWith(review.route)
    await filter('全部')
    expect(wrapper.findAll('.queue-item')[0].element).not.toBe(reviewNode)
    await filter('待评分')
    await wrapper.get('.queue-item').trigger('click')
    expect(routerState.push).toHaveBeenLastCalledWith(pending.route)
  })

  it('按当前重点所列的评分批次汇总，不只取第一份且不把临近截止当成评分', async () => {
    const base = dashboardData().work_items[0]
    const grading = { ...base, kind: 'assignment_grading', route: '/teacher/submissions/unified?kind=assignment', count: 3 }
    const deadline = { kind: 'deadline', id: 7, title: '作业即将截止', route: '/teacher/assignments/7/edit' }
    teacherMock.teacher.mockResolvedValue({ data: dashboardData({ work_items: [base, deadline, grading] }) })
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.get('.focus-card h2').text()).toContain('4 份')
    expect(wrapper.findAll('.review-stat')).toHaveLength(2)
    await wrapper.get('.work-queue-btn').trigger('click')
    expect(routerState.push).toHaveBeenLastCalledWith(base.route)
  })

  it('更紧急的截止提醒排在待评分之前时，不替换后台排序与首选操作', async () => {
    const deadline = { kind: 'deadline', id: 7, title: '即将截止', route: '/teacher/assignments/7/edit' }
    const work_items = [deadline, ...dashboardData().work_items]
    teacherMock.teacher.mockResolvedValue({ data: dashboardData({ work_items }) })
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.get('.focus-card h2').text()).toBe('1 项教学提醒待处理')
    expect(wrapper.findAll('.queue-item')).toHaveLength(2)
    await wrapper.get('.work-queue-btn').trigger('click')
    expect(routerState.push).toHaveBeenLastCalledWith(deadline.route)
  })

  it('只有截止和发布提醒时不声称有零份评分待确认', async () => {
    const work_items = [
      { kind: 'deadline', id: 3, title: '作业截止', route: '/teacher/assignments/3/edit' },
      { kind: 'exam_release', id: 4, title: '考试待发布', route: '/teacher/exams/4/grades', status: 'pending_release' },
    ]
    teacherMock.teacher.mockResolvedValue({ data: dashboardData({ work_items, summary: { pending_grading_count: 0 } }) })
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.get('.focus-card h2').text()).toBe('2 项教学提醒待处理')
    expect(wrapper.get('.focus-card').text()).not.toContain('待评分')
    await wrapper.get('.work-queue-btn').trigger('click')
    expect(routerState.push).toHaveBeenLastCalledWith(work_items[0].route)
  })

  it('仅 AI 复核仍显示原本类型，混合人工复核则用通用文案', async () => {
    const base = { ...dashboardData().work_items[0], status: 'review_required' }
    const ai = { ...base, kind: 'ai_review', route: '/teacher/ai-grading?kind=assignment', count: 4 }
    for (const [work_items, label, count] of [[[ai], 'AI 评分复核', 4], [[base, ai], '评分复核', 5]]) {
      teacherMock.teacher.mockResolvedValue({ data: dashboardData({ work_items }) })
      const wrapper = mountView()
      await flushPromises()
      expect(wrapper.get('.focus-kicker').text()).toBe('今日重点 · ' + label)
      expect(wrapper.get('.focus-card h2').text()).toContain(count + ' 份')
      wrapper.unmount()
    }
  })

  it.each([
    [0, 60, '0.0'],
    [84, 75, '84.0'],
    [59.99, 70, '59.99'],
    [null, 59.99, 'AI 59.99'],
    [66, null, '66.0'],
    [null, 78, 'AI 78.0'],
    [null, 0, 'AI 0.0'],
    [null, null, '—'],
  ])('最近提交优先展示有效成绩，只有 AI 建议时明示来源：score=%s, ai=%s', async (score, ai_score, expected) => {
    const recent = { ...dashboardData().recent_submissions[0], kind: 'assignment', score, ai_score }
    teacherMock.teacher.mockResolvedValue({ data: dashboardData({ recent_submissions: [recent] }) })
    const wrapper = mountView()
    await flushPromises()
    const cell = wrapper.get('.recent-table .score-cell')
    expect(cell.text()).toBe(expected)
    expect(cell.attributes('data-label')).toBe('得分')
    expect(wrapper.get('.recent-table thead').text()).not.toContain('AI 得分')
  })

  it('课程概览展示分母式提交数与跳转', async () => {
    teacherMock.teacher.mockResolvedValue({ data: dashboardData() })
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('18/24 已提交')
    await wrapper.get('.health-link').trigger('click')
    expect(routerState.push).toHaveBeenCalledWith('/teacher/courses/2/manage')
  })

  it('最近提交表格来自真实提交', async () => {
    teacherMock.teacher.mockResolvedValue({ data: dashboardData() })
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('最近提交')
    expect(wrapper.text()).toContain('张同学')
    expect(wrapper.text()).toContain('2026011201')
  })

  it('最近提交严格只显示接口返回的前 10 条', async () => {
    const recentSubmissions = Array.from({ length: 12 }, (_, index) => ({
      ...dashboardData().recent_submissions[0],
      id: index + 1,
      student_name: `学生${index + 1}`,
    }))
    teacherMock.teacher.mockResolvedValue({ data: dashboardData({ recent_submissions: recentSubmissions }) })
    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.findAll('.recent-table tbody tr')).toHaveLength(10)
    expect(wrapper.text()).toContain('学生10')
    expect(wrapper.text()).not.toContain('学生11')
  })

  it('发布公告：提交精确 payload 后视图刷新并展示新公告', async () => {
    const newNotice = {
      id: 99,
      title: '机房调整',
      content: '本周实验课调整到 A302。',
      priority: 'normal',
      scope: 'course',
      course_id: 2,
      course_title: '机器学习导论',
      author_name: '王老师',
      published_at: '2026-08-01T06:00:00Z',
      expires_at: null,
      is_read: false,
    }
    teacherMock.teacher
      .mockResolvedValueOnce({ data: dashboardData() })
      .mockResolvedValueOnce({ data: dashboardData({ announcements: [newNotice] }) })
    announcementsMock.create.mockResolvedValue({ data: newNotice })

    const wrapper = mountView()
    await flushPromises()
    await wrapper.get('.publish-btn').trigger('click')
    await wrapper.get('.composer-form input[type="text"]').setValue('机房调整')
    await wrapper.get('.composer-form textarea').setValue('本周实验课调整到 A302。')
    // jsdom 中点击 submit 按钮不会派发表单提交事件，直接触发表单 submit
    await wrapper.get('.composer-form').trigger('submit')
    await flushPromises()

    expect(announcementsMock.create).toHaveBeenCalledTimes(1)
    expect(announcementsMock.create).toHaveBeenCalledWith({
      title: '机房调整',
      content: '本周实验课调整到 A302。',
      priority: 'normal',
      scope: 'course',
      course_id: 2,
    })
    // 发布成功后重新拉取聚合数据
    expect(teacherMock.teacher).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).toContain('机房调整')
    // 发布成功后焦点恢复到发布按钮
    expect(document.activeElement?.classList.contains('publish-btn')).toBe(true)
  })

  it('教师可标记公告已读并本地更新', async () => {
    const notice = {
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
    }
    teacherMock.teacher.mockResolvedValue({ data: dashboardData({ announcements: [notice] }) })
    announcementsMock.markRead.mockResolvedValue({})
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.find('.mark-read-btn').exists()).toBe(true)
    await wrapper.get('.mark-read-btn').trigger('click')
    expect(announcementsMock.markRead).toHaveBeenCalledWith(7)
    await flushPromises()
    expect(wrapper.find('.mark-read-btn').exists()).toBe(false)
  })

  it('关闭发布模态后焦点恢复到发布按钮', async () => {
    teacherMock.teacher.mockResolvedValue({ data: dashboardData() })
    const wrapper = mountView()
    await flushPromises()
    await wrapper.get('.publish-btn').trigger('click')
    expect(wrapper.get('.composer-modal').exists()).toBe(true)
    await wrapper.get('.composer-modal').trigger('keydown', { key: 'Escape' })
    await flushPromises()
    expect(wrapper.find('.composer-modal').exists()).toBe(false)
    expect(document.activeElement?.classList.contains('publish-btn')).toBe(true)
  })

  it('请求失败展示错误并可重试', async () => {
    teacherMock.teacher
      .mockRejectedValueOnce(new Error('network'))
      .mockResolvedValueOnce({ data: dashboardData() })
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('加载失败')
    await wrapper.get('.retry-btn').trigger('click')
    await flushPromises()
    expect(teacherMock.teacher).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).toContain('决策树实验 · 1 份提交待评分')
  })

  it('空数据展示如实空态', async () => {
    teacherMock.teacher.mockResolvedValue({
      data: {
        summary: {
          course_count: 0,
          student_count: 0,
          pending_review_count: 0,
          upcoming_deadline_count: 0,
        },
        work_items: [],
        course_health: [],
        recent_activity: [],
        managed_courses: [],
        announcements: [],
      },
    })
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('暂无待处理工作')
    expect(wrapper.text()).toContain('暂无课程')
    expect(wrapper.text()).toContain('暂无提交')
    expect(wrapper.text()).toContain('暂无公告')
  })
})
