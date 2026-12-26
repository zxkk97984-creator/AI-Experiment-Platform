// 提交与反馈（参考图 01）：recent_feedback 列表 + 状态标签 + 组合筛选 + 分页页脚
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { useAuthStore } from '../../../stores/auth.js'

const routerState = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn(), query: {} }))

vi.mock('vue-router', async (importOriginal) => {
  const actual = await importOriginal()
  const { reactive } = await import('vue')
  const route = reactive({ path: '/student/feedback', query: routerState.query })
  routerState.route = route
  return {
    ...actual,
    useRouter: () => ({ push: routerState.push, replace: routerState.replace }),
    useRoute: () => route,
  }
})

const dashboardMock = vi.hoisted(() => ({ student: vi.fn() }))
vi.mock('../../../api/dashboard.js', () => ({ dashboardAPI: dashboardMock }))

const accountMock = vi.hoisted(() => ({ history: vi.fn() }))
vi.mock('../../../api/accountManagement.js', () => ({ accountAPI: accountMock }))

import FeedbackListView from '../FeedbackListView.vue'

const DAY = 86400000
const recent = (offsetDays) => new Date(Date.now() - offsetDays * DAY).toISOString()

function feedbackData() {
  return {
    data: {
      summary: { course_count: 2, pending_assignment_count: 0, upcoming_exam_count: 0, unread_announcement_count: 0 },
      priority_items: [],
      continue_learning: null,
      courses: [],
      recent_feedback: [
        { kind: 'assignment', id: 1, title: '线性回归作业', course_title: '机器学习导论', score: 88, feedback: '推导清晰', graded_at: recent(1), route: '/student/submissions/11' },
        { kind: 'assignment', id: 2, title: '决策树作业', course_title: '机器学习导论', score: 45, feedback: '需补充实验分析', graded_at: recent(2), route: '/student/submissions/12' },
        { kind: 'experiment', id: 3, title: '实验反馈', course_title: '数据结构', score: null, feedback: '等待评分', graded_at: recent(3), route: '/student/experiments/7' },
        { kind: 'exam', id: 4, title: '期中考试', course_title: '数据结构', score: 92, max_score: 100, feedback: '表现优秀', graded_at: recent(4), route: '/student/submissions/13' },
      ],
      announcements: [],
    },
  }
}

function mountView() {
  const pinia = createPinia()
  setActivePinia(pinia)
  useAuthStore().setUser({ id: 1, username: 'stu', real_name: '测试生', role: 'student' })
  return mount(FeedbackListView, {
    global: {
      plugins: [pinia],
      stubs: { AppLayout: { template: '<main><slot /></main>' } },
    },
  })
}

beforeEach(() => {
  localStorage.clear()
  vi.clearAllMocks()
  accountMock.history.mockReset()
  routerState.query = {}
  if (routerState.route) routerState.route.query = routerState.query
  routerState.replace.mockResolvedValue(undefined)
})

describe('提交与反馈 FeedbackListView（参考图 01）', () => {
  it('渲染聚合数据为反馈列表', async () => {
    dashboardMock.student.mockResolvedValue(feedbackData())
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.get('.page-title').text()).toContain('反馈')
    expect(wrapper.text()).toContain('线性回归作业')
    expect(wrapper.text()).toContain('88')
    expect(wrapper.text()).toContain('推导清晰')
  })

  it('教师复核过的反馈保留最终来源标签，不把调整分显示成普通自动判题', async () => {
    const payload = feedbackData()
    payload.data.recent_feedback[0] = {
      ...payload.data.recent_feedback[0],
      grading_source: 'manual', grading_source_label: '教师已调整评分',
      teacher_review_action: 'adjusted', original_ai_score: 44.5533,
    }
    dashboardMock.student.mockResolvedValue(payload)
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.get('.task-cell').text()).toContain('教师已调整评分')
  })

  it('无后缀 UTC 评分时间与显式 UTC 显示一致，近七天按真实时间过滤', async ({ onTestFinished }) => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date(2031, 9, 11, 12))
    onTestFinished(() => vi.useRealTimers())
    const [row] = feedbackData().data.recent_feedback
    const recentDate = recent(6.9)
    dashboardMock.student.mockResolvedValue({ data: { recent_feedback: [
      { ...row, id: 1, graded_at: recentDate },
      { ...row, id: 2, graded_at: recentDate.slice(0, -1) },
      { ...row, id: 3, graded_at: recent(7.1) },
      { ...row, id: 4, graded_at: recent(-1) },
    ] } })
    const wrapper = mountView()
    await flushPromises()
    const times = wrapper.findAll('.feedback-time')
    expect(times[1].text()).toBe(times[0].text())
    await wrapper.get('.filter-time').setValue('week')
    expect(wrapper.findAll('.feedback-row')).toHaveLength(2)
  })

  it('状态标签：全部/需修改/已通过/等待评分 按计算状态过滤', async () => {
    dashboardMock.student.mockResolvedValue(feedbackData())
    const wrapper = mountView()
    await flushPromises()
    const tabs = wrapper.findAll('.status-tab').map((t) => t.text())
    expect(tabs[0]).toContain('全部')
    expect(tabs[1]).toContain('需修改')
    expect(tabs[2]).toContain('已通过')
    expect(tabs[3]).toContain('等待评分')

    await wrapper.findAll('.status-tab')[1].trigger('click')
    expect(wrapper.findAll('.feedback-row').length).toBe(1)
    expect(wrapper.text()).toContain('决策树作业')

    await wrapper.findAll('.status-tab')[2].trigger('click')
    expect(wrapper.findAll('.feedback-row').length).toBe(2)

    await wrapper.findAll('.status-tab')[3].trigger('click')
    expect(wrapper.findAll('.feedback-row').length).toBe(1)
    expect(wrapper.text()).toContain('实验反馈')
  })

  it('课程与搜索组合过滤', async () => {
    dashboardMock.student.mockResolvedValue(feedbackData())
    const wrapper = mountView()
    await flushPromises()
    await wrapper.get('.filter-course').setValue('机器学习导论')
    expect(wrapper.findAll('.feedback-row').length).toBe(2)
    await wrapper.get('.search-input').setValue('决策')
    expect(wrapper.findAll('.feedback-row').length).toBe(1)
  })

  it('查看详情仅接受安全 /student 路由', async () => {
    dashboardMock.student.mockResolvedValue(feedbackData())
    const wrapper = mountView()
    await flushPromises()
    await wrapper.findAll('.detail-link')[0].trigger('click')
    expect(routerState.push).toHaveBeenCalledWith('/student/submissions/11')

    // 服务端返回非 /student 路由时拒绝跳转
    dashboardMock.student.mockResolvedValue({
      data: {
        ...feedbackData().data,
        recent_feedback: [{ ...feedbackData().data.recent_feedback[0], route: 'https://evil.example/x' }],
      },
    })
    const wrapper2 = mountView()
    await flushPromises()
    await wrapper2.get('.detail-link').trigger('click')
    expect(routerState.push).not.toHaveBeenCalledWith('https://evil.example/x')
  })

  it('同一实验多次反馈按提交打开详情，而不是进入同一个最新 Notebook', async () => {
    const data = feedbackData().data
    const experiment = data.recent_feedback[2]
    data.recent_feedback = [
      { ...experiment, id: 21, score: 0, feedback: '第一次需补充' },
      { ...experiment, id: 22, score: 88, feedback: '第二次已完善' },
    ]
    dashboardMock.student.mockResolvedValue({ data })
    const wrapper = mountView()
    await flushPromises()
    const links = wrapper.findAll('.detail-link')
    await links[0].trigger('click')
    await links[1].trigger('click')
    expect(routerState.push).toHaveBeenNthCalledWith(1, '/student/history/experiment/21')
    expect(routerState.push).toHaveBeenNthCalledWith(2, '/student/history/experiment/22')
  })

  it('首次加载往期记录时切换类型，迟到的全部记录不能显示在仅实验下', async ({ onTestFinished }) => {
    dashboardMock.student.mockResolvedValue(feedbackData())
    let finishOld
    const row = (kind, title) => ({ kind, submission_id: 1, entry_title: title })
    accountMock.history
      .mockImplementationOnce(() => new Promise(resolve => { finishOld = resolve }))
      .mockResolvedValueOnce({ data: { total: 1, items: [row('experiment', '实验快照')] } })
    const wrapper = mountView()
    onTestFinished(() => wrapper.unmount())
    await flushPromises()
    await wrapper.get('.history-head button').trigger('click')
    await wrapper.get('.filter-type').setValue('experiment')
    await flushPromises()
    expect(accountMock.history).toHaveBeenLastCalledWith({ page: 1, page_size: 10, kind: 'experiment' })
    finishOld({ data: { total: 1, items: [row('assignment', '旧作业快照')] } })
    await flushPromises()
    const history = wrapper.get('.history-section')
    expect(history.text()).toContain('实验快照')
    expect(history.text()).not.toContain('旧作业快照')
  })

  it('切换类型后不留旧的可点击记录；失败可以直接重试当前筛选', async ({ onTestFinished }) => {
    dashboardMock.student.mockResolvedValue(feedbackData())
    let rejectLoad
    accountMock.history
      .mockResolvedValueOnce({ data: { total: 1, items: [{ kind: 'assignment', submission_id: 4, entry_title: '旧作业' }] } })
      .mockImplementationOnce(() => new Promise((_resolve, reject) => { rejectLoad = reject }))
      .mockResolvedValueOnce({ data: { total: 1, items: [{ kind: 'exam', submission_id: 7, entry_title: '新考试' }] } })
    const wrapper = mountView()
    onTestFinished(() => wrapper.unmount())
    await flushPromises()
    await wrapper.get('.history-head button').trigger('click')
    await flushPromises()
    expect(wrapper.get('.history-row-btn').text()).toContain('旧作业')
    await wrapper.get('.filter-type').setValue('exam')
    expect(wrapper.find('.history-row-btn').exists()).toBe(false)
    rejectLoad(new Error('offline'))
    await flushPromises()
    const history = wrapper.get('.history-section')
    expect(history.get('[role="alert"]').text()).toContain('加载失败')
    await history.get('[role="alert"] button').trigger('click')
    await flushPromises()
    expect(accountMock.history).toHaveBeenLastCalledWith({ page: 1, page_size: 10, kind: 'exam' })
    expect(history.get('.history-row-btn').text()).toContain('新考试')
  })

  it('收起正在读取的往期记录后，晚到的响应不能把记录重新展开', async ({ onTestFinished }) => {
    dashboardMock.student.mockResolvedValue(feedbackData())
    let finish
    accountMock.history.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    const wrapper = mountView()
    onTestFinished(() => wrapper.unmount())
    await flushPromises()
    const toggle = wrapper.get('.history-head button')
    await toggle.trigger('click')
    await toggle.trigger('click')
    finish({ data: { total: 1, items: [{ kind: 'exam', submission_id: 9, entry_title: '旧记录' }] } })
    await flushPromises()
    expect(wrapper.find('.history-row-btn').exists()).toBe(false)
    expect(toggle.text()).toBe('查看往期提交与反馈')
  })

  it('同一分钟的同名实验历史可分辨，入口与所标提交一致', async () => {
    dashboardMock.student.mockResolvedValue(feedbackData())
    const row = { kind: 'experiment', course_title: '课程', entry_title: '实验一', submitted_at: recent(1) }
    accountMock.history.mockResolvedValue({
      data: { total: 2, items: [22, 21].map((submission_id) => ({ ...row, submission_id })) },
    })
    const wrapper = mountView()
    await flushPromises()
    await wrapper.findAll('button').find((button) => button.text() === '查看往期提交与反馈').trigger('click')
    await flushPromises()
    const buttons = wrapper.findAll('button').filter((button) => button.text().includes('实验一'))
    expect(buttons).toHaveLength(2)
    expect(buttons[0].text()).toContain('提交 #22')
    expect(buttons[1].text()).toContain('提交 #21')
    await buttons[1].trigger('click')
    expect(routerState.push).toHaveBeenCalledWith('/student/history/experiment/21')
  })

  it('分页页脚可见且一页时也连贯', async () => {
    const many = Array.from({ length: 12 }, (_, i) => ({
      kind: 'assignment',
      id: i + 1,
      title: `作业${i + 1}`,
      course_title: '机器学习导论',
      score: 60 + i,
      feedback: '评语',
      graded_at: recent(i + 1),
      route: `/student/submissions/${i + 1}`,
    }))
    dashboardMock.student.mockResolvedValue({ data: { ...feedbackData().data, recent_feedback: many } })
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.get('.page-footer').exists()).toBe(true)
    expect(wrapper.text()).toContain('1 / 2')
    expect(wrapper.findAll('.feedback-row').length).toBe(10)
    await wrapper.get('.next-page').trigger('click')
    expect(wrapper.findAll('.feedback-row').length).toBe(2)
    expect(wrapper.text()).toContain('2 / 2')
  })

  it('每页条数选择器生效', async () => {
    const many = Array.from({ length: 12 }, (_, i) => ({
      kind: 'assignment',
      id: i + 1,
      title: `作业${i + 1}`,
      course_title: '机器学习导论',
      score: 60 + i,
      feedback: '评语',
      graded_at: recent(i + 1),
      route: `/student/submissions/${i + 1}`,
    }))
    dashboardMock.student.mockResolvedValue({ data: { ...feedbackData().data, recent_feedback: many } })
    const wrapper = mountView()
    await flushPromises()
    await wrapper.get('.page-size').setValue('20')
    expect(wrapper.findAll('.feedback-row').length).toBe(12)
  })

  it('空数据展示如实空态', async () => {
    dashboardMock.student.mockResolvedValue({ data: { ...feedbackData().data, recent_feedback: [] } })
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('暂无反馈')
  })

  it('请求失败展示错误并可重试', async () => {
    dashboardMock.student
      .mockRejectedValueOnce(new Error('network'))
      .mockResolvedValueOnce(feedbackData())
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('加载失败')
    await wrapper.get('.retry-btn').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('线性回归作业')
  })

  it('区分 0 分与待评分/未公开成绩，不泄漏未公开分数', async () => {
    dashboardMock.student.mockResolvedValue({
      data: {
        recent_feedback: [
          { kind: 'assignment', id: 1, title: '零分作业', course_title: '课程', score: 0, max_score: 100, graded_at: recent(1), route: '/student/submissions/1' },
          { kind: 'exam', id: 2, title: '未公开考试', course_title: '课程', score: 95, max_score: 100, score_visible: false, feedback: '隐藏评语', graded_at: recent(1), route: '/student/exams/2' },
        ],
      },
    })
    const wrapper = mountView()
    await flushPromises()
    const rows = wrapper.findAll('.feedback-row')
    expect(rows[0].text()).toContain('0 / 100')
    expect(rows[1].text()).toContain('—')
    expect(rows[1].text()).toContain('尚未公开')
    expect(rows[1].text()).not.toContain('95')
    expect(rows[1].text()).not.toContain('隐藏评语')
  })

  it('S09：从实验中心携带 ?type=experiment&from=experiments 进入时默认仅显示实验、展示筛选提示与返回实验链接，并可清除筛选', async () => {
    routerState.query = { type: 'experiment', from: 'experiments', course_id: '12', offering_id: '99' }
    routerState.route.query = routerState.query
    const data = feedbackData().data
    data.recent_feedback = [
      { kind: 'assignment', id: 1, course_id: 12, title: '线性回归作业', course_title: '机器学习导论', score: 88, feedback: '推导清晰', graded_at: recent(1), route: '/student/submissions/11' },
      { kind: 'experiment', id: 3, course_id: 12, title: 'Pandas 缺失值实验', course_title: '机器学习导论', score: 90, feedback: '完成规范', graded_at: recent(2), route: '/student/experiments/7' },
    ]
    dashboardMock.student.mockResolvedValue({ data })
    accountMock.history.mockResolvedValue({
      data: {
        total: 1,
        items: [{ kind: 'experiment', submission_id: 3, course_id: 12, course_title: '机器学习导论', entry_title: 'Pandas 缺失值实验', submitted_at: recent(2), score: 90, score_visible: true }],
      },
    })

    const wrapper = mountView()
    await flushPromises()

    // 仅展示实验记录
    expect(wrapper.findAll('.feedback-row')).toHaveLength(1)
    expect(wrapper.text()).toContain('Pandas 缺失值实验')
    expect(wrapper.text()).not.toContain('线性回归作业')

    // 展示激活筛选栏与返回实验列表入口
    const filterBar = wrapper.get('[data-testid="active-filter-bar"]')
    expect(filterBar.text()).toContain('类型：实验')
    const backBtn = wrapper.get('[data-testid="back-to-experiments"]')
    await backBtn.trigger('click')
    expect(routerState.push).toHaveBeenCalledWith({
      path: '/student/experiments',
      query: { course_id: '12', offering_id: '99' },
    })

    // 往期提交同样透传实验类型与课程筛选
    await wrapper.findAll('button').find((button) => button.text() === '查看往期提交与反馈').trigger('click')
    await flushPromises()
    expect(accountMock.history).toHaveBeenCalledWith({ page: 1, page_size: 10, kind: 'experiment', course_id: 12 })

    // 清除筛选后恢复全部记录
    await wrapper.get('[data-testid="clear-filters-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.findAll('.feedback-row')).toHaveLength(2)
    expect(wrapper.text()).toContain('线性回归作业')
    expect(wrapper.find('[data-testid="active-filter-bar"]').exists()).toBe(false)
  })

  it('S09：实验筛选无结果时显示明确的“暂无实验提交记录”空态', async () => {
    routerState.query = { type: 'experiment', from: 'experiments' }
    routerState.route.query = routerState.query
    dashboardMock.student.mockResolvedValue({
      data: {
        recent_feedback: [
          { kind: 'assignment', id: 1, title: '线性回归作业', course_title: '机器学习导论', score: 88, graded_at: recent(1), route: '/student/submissions/11' },
        ],
      },
    })
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('暂无实验提交记录')
    expect(wrapper.text()).toContain('清除筛选')
    expect(wrapper.text()).toContain('返回实验列表')
  })

  it('S08：类型列和表格具有防竖排拆字与横向滚动约束', () => {
    const source = readFileSync(
      resolve(process.cwd(), 'src/views/student/FeedbackListView.vue'),
      'utf8',
    )
    expect(source).toMatch(/\.fb-table,\s*\.history-table\s*\{[^}]*min-width:\s*720px/s)
    expect(source).toMatch(/\.col-kind\s*\{[^}]*min-width:\s*72px[^}]*white-space:\s*nowrap/s)
    expect(source).toMatch(/\.kind-badge\s*\{[^}]*white-space:\s*nowrap[^}]*word-break:\s*keep-all/s)
  })
})
