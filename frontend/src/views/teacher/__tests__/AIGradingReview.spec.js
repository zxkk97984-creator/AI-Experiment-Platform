/** F06 AI 复核列表 + F07/F08 复核详情（证据、分项、单层生效确认、草稿与失败恢复）测试 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { reactive, nextTick } from 'vue'
import { createPinia, setActivePinia } from 'pinia'

const { mockedAuth } = vi.hoisted(() => ({
  mockedAuth: { isAdmin: false, isTeacher: true, isStudent: false, user: { id: 1, username: 'teacher', role: 'teacher' } },
}))
vi.mock('../../../stores/auth.js', () => ({ useAuthStore: () => mockedAuth }))

vi.mock('../../../api/aiGrading.js', () => ({
  aiGradingAPI: { listGrades: vi.fn(), getGrade: vi.fn(), retryGrade: vi.fn(), overrideGrade: vi.fn(), confirmGrade: vi.fn() },
}))
vi.mock('../../../api/courses.js', () => ({ coursesAPI: { list: vi.fn() } }))
vi.mock('../../../api/appeals.js', () => ({ appealsAPI: { list: vi.fn(), handle: vi.fn() } }))

const routeRef = vi.hoisted(() => ({ current: { params: { id: '7' }, query: {}, path: '/teacher/ai-grading/7', meta: { role: 'teacher' } } }))
const { routerPush, routerReplace } = vi.hoisted(() => ({ routerPush: vi.fn(), routerReplace: vi.fn(() => Promise.resolve()) }))
vi.mock('vue-router', () => ({
  useRoute: () => routeRef.current,
  useRouter: () => ({ push: routerPush, replace: routerReplace }),
}))

let routeState = reactive({ params: { id: '7' }, query: {}, path: '/teacher/ai-grading/7', meta: { role: 'teacher' } })
routeRef.current = routeState

import { aiGradingAPI } from '../../../api/aiGrading.js'
import { coursesAPI } from '../../../api/courses.js'
import AIGradingReviewView from '../AIGradingReviewView.vue'
import AIGradingReviewDetailView from '../AIGradingReviewDetailView.vue'

function listItem(overrides = {}) {
  return {
    id: 7, kind: 'assignment', submission_id: 5, student_id: 42, student_name: '林书瑶', student_no: '2462160101',
    task_title: '缺失成绩填充', question_id: 17, question_title: '缺失成绩填充', course_id: 3, course_title: 'Python 与 AI 实验全流程',
    mode: 'active', status: 'review_required', functional_score: 20.0033, algorithm_score: 14.68,
    robustness_score: 3.33, quality_score: 6.54, raw_total: 44.55, score_cap: null, final_score_100: 44.5533,
    needs_teacher_review: true, attempt_count: 1, created_at: '2026-12-17T10:00:00Z', ...overrides,
  }
}
function installListGrades(overrides = {}) {
  const config = {
    total: 20, review: 13, completed: 5, reviewItems: [listItem()],
    completedItems: [listItem({ id: 8, status: 'completed', needs_teacher_review: false, student_name: '已完成同学' })],
    allItems: [listItem(), listItem({ id: 8, status: 'completed', needs_teacher_review: false })],
    queueItems: [{ id: 6, status: 'review_required' }, { id: 7, status: 'review_required' }, { id: 8, status: 'review_required' }],
    ...overrides,
  }
  aiGradingAPI.listGrades.mockImplementation(async (params = {}) => {
    if (params.page_size === 1) {
      if (params.status === 'review_required') return { data: { items: [], total: config.review } }
      if (params.status === 'completed') return { data: { items: [], total: config.completed } }
      return { data: { items: [], total: config.total } }
    }
    if (params.page_size === 100) return { data: { items: config.queueItems, total: config.queueItems.length } }
    if (params.status === 'completed') return { data: { items: config.completedItems, total: config.completedItems.length } }
    if (params.status === 'review_required' || !params.status) return { data: { items: config.reviewItems, total: config.reviewItems.length } }
    return { data: { items: config.allItems, total: config.allItems.length } }
  })
}
const RouterLinkStub = { props: ['to'], template: '<a :href="JSON.stringify(to)"><slot /></a>' }
function mountList(options = {}) {
  return mount(AIGradingReviewView, {
    ...options,
    global: { stubs: { AppLayout: { template: '<main><slot /></main>' }, AppIcon: true, RouterLink: RouterLinkStub } },
  })
}
function mountDetail() {
  const pinia = createPinia()
  setActivePinia(pinia)
  return mount(AIGradingReviewDetailView, {
    global: {
      plugins: [pinia],
      stubs: { AppLayout: { template: '<main><slot /></main>' }, AppIcon: true, Teleport: true },
    },
  })
}

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear(); sessionStorage.clear()
  setActivePinia(createPinia())
  Object.assign(mockedAuth, { isAdmin: false, isTeacher: true, user: { id: 1, username: 'teacher', role: 'teacher' } })
  routeState = reactive({ params: { id: '7' }, query: {}, path: '/teacher/ai-grading/7', meta: { role: 'teacher' } })
  routeRef.current = routeState
  coursesAPI.list.mockResolvedValue({ data: { items: [{ id: 3, title: 'Python 与 AI 实验全流程', code: 'PY101' }] } })
  installListGrades()
})
afterEach(() => localStorage.clear())

// ── F06 列表 ────────────────────────────────────────────────────
describe('F06 AI 评分复核列表', () => {
  it('默认仍需复核 + 类型全部；三张页签来自服务器汇总，行展示学生/任务/来源/分数并可进入详情', async () => {
    const wrapper = mountList()
    await flushPromises()
    expect(aiGradingAPI.listGrades.mock.calls.find(([params]) => params.page_size === 10)[0]).toEqual({ page: 1, page_size: 10, status: 'review_required' })
    const summaryCalls = aiGradingAPI.listGrades.mock.calls.filter(([params]) => params.page_size === 1)
    expect(summaryCalls).toHaveLength(3)
    const tabs = wrapper.findAll('[role="tab"]').map((tab) => tab.text().replace(/\s+/g, ' '))
    expect(tabs).toEqual(['需复核 13', '已完成 5', '全部记录 20'])
    const text = wrapper.text()
    expect(text).toContain('林书瑶')
    expect(text).toContain('2462160101')
    expect(text).toContain('缺失成绩填充')
    expect(text).toContain('Python 与 AI 实验全流程')
    expect(text).toContain('作业')
    expect(text).toContain('需教师复核')
    const link = JSON.parse(wrapper.get('.grade-table a').attributes('href'))
    expect(link.path).toBe('/teacher/ai-grading/7')
    expect(link.query.return_to).toBe('/teacher/ai-grading?status=review_required')
  })

  it('状态页签写 URL 并重置页码；已完成/全部记录可查历史', async () => {
    routeState.query = { page: '2' }
    const wrapper = mountList()
    await flushPromises()
    expect(aiGradingAPI.listGrades.mock.calls.find(([p]) => p.page_size === 10)[0]).toMatchObject({ page: 2, status: 'review_required' })
    await wrapper.findAll('[role="tab"]').find((tab) => tab.text().includes('已完成')).trigger('click')
    await flushPromises()
    let params = aiGradingAPI.listGrades.mock.calls.filter(([p]) => p.page_size === 10).at(-1)[0]
    expect(params).toMatchObject({ page: 1, status: 'completed' })
    expect(routerReplace).toHaveBeenLastCalledWith({ path: '/teacher/ai-grading', query: { status: 'completed' } })
    expect(wrapper.text()).toContain('已完成同学')

    await wrapper.findAll('[role="tab"]').find((tab) => tab.text().includes('全部记录')).trigger('click')
    await flushPromises()
    params = aiGradingAPI.listGrades.mock.calls.filter(([p]) => p.page_size === 10).at(-1)[0]
    expect(params).not.toHaveProperty('status')
    expect(routerReplace.mock.lastCall[0].query).toEqual({ status: 'all' })
    const countListCalls = aiGradingAPI.listGrades.mock.calls.filter(([p]) => p.page_size === 10).length
    expect(countListCalls).toBe(3)
    expect(aiGradingAPI.listGrades.mock.calls.filter(([p]) => p.page_size === 1)).toHaveLength(3)
  })

  it('kind/course/question/student 从 URL 恢复并传给服务端；详情链接带完整筛选与页码', async () => {
    routeState.query = { status: 'review_required', kind: 'exam', course_id: '3', question_id: '17', student: '林', page: '2' }
    const wrapper = mountList()
    await flushPromises()
    const params = aiGradingAPI.listGrades.mock.calls.find(([p]) => p.page_size === 10)[0]
    expect(params).toEqual({ page: 2, page_size: 10, status: 'review_required', kind: 'exam', course_id: 3, question_id: 17, student_name: '林' })
    expect(wrapper.get('select[aria-label="评分类型"]').element.value).toBe('exam')
    expect(wrapper.get('select[aria-label="按课程筛选"]').element.value).toBe('3')
    expect(wrapper.get('input[aria-label="按题目筛选"]').element.value).toBe('17')
    expect(wrapper.get('input[aria-label="搜索学生姓名或学号"]').element.value).toBe('林')
    const link = JSON.parse(wrapper.get('.grade-table a').attributes('href'))
    expect(link.query.return_to).toBe('/teacher/ai-grading?status=review_required&kind=exam&course_id=3&question_id=17&student=%E6%9E%97&page=2')
  })

  it('更改课程/题目/数字学号重置 page=1 并写回 URL；数字学号作为 student_name 发送以匹配学号/用户名', async () => {
    routeState.query = { page: '3' }
    const wrapper = mountList()
    await flushPromises()
    await wrapper.get('select[aria-label="按课程筛选"]').setValue('3')
    await flushPromises()
    let listCalls = aiGradingAPI.listGrades.mock.calls.filter(([p]) => p.page_size === 10)
    expect(listCalls.at(-1)[0]).toMatchObject({ page: 1, course_id: 3, status: 'review_required' })
    expect(routerReplace.mock.lastCall[0].query).toMatchObject({ course_id: '3' })
    expect(routerReplace.mock.lastCall[0].query).not.toHaveProperty('page')

    const student = wrapper.get('input[aria-label="搜索学生姓名或学号"]')
    await student.setValue('2462160101')
    await wrapper.get('form.filter-bar').trigger('submit')
    await flushPromises()
    listCalls = aiGradingAPI.listGrades.mock.calls.filter(([p]) => p.page_size === 10)
    expect(listCalls.at(-1)[0]).toMatchObject({ page: 1, student_name: '2462160101' })
    expect(listCalls.at(-1)[0]).not.toHaveProperty('student_id')
    expect(routerReplace.mock.lastCall[0].query.student).toBe('2462160101')

    await wrapper.get('input[aria-label="按题目筛选"]').setValue('19')
    await wrapper.get('input[aria-label="按题目筛选"]').trigger('change')
    await flushPromises()
    listCalls = aiGradingAPI.listGrades.mock.calls.filter(([p]) => p.page_size === 10)
    expect(listCalls.at(-1)[0]).toMatchObject({ question_id: 19, page: 1 })
  })

  it('旧请求晚返回不会覆盖新结果；切换课程同步收窄三个汇总计数', async () => {
    let resolveFirst
    let resolveSecond
    let listCallCount = 0
    aiGradingAPI.listGrades.mockImplementation((params = {}) => {
      if (params.page_size === 1) return Promise.resolve({ data: { items: [], total: 0 } })
      listCallCount += 1
      if (listCallCount === 1) return new Promise((resolve) => { resolveFirst = resolve })
      if (listCallCount === 2) return new Promise((resolve) => { resolveSecond = resolve })
      return Promise.resolve({ data: { items: [], total: 0 } })
    })
    const wrapper = mountList()
    await flushPromises()
    await wrapper.get('select[aria-label="按课程筛选"]').setValue('3')
    await flushPromises()
    resolveSecond({ data: { items: [listItem({ id: 2, student_name: '新结果' })], total: 1 } })
    await flushPromises()
    expect(wrapper.text()).toContain('新结果')
    resolveFirst({ data: { items: [listItem({ id: 1, student_name: '旧结果' })], total: 1 } })
    await flushPromises()
    expect(wrapper.text()).toContain('新结果')
    expect(wrapper.text()).not.toContain('旧结果')
    const summaries = aiGradingAPI.listGrades.mock.calls.filter(([p]) => p.page_size === 1)
    expect(summaries).toHaveLength(6)
    expect(summaries.slice(3).map(([p]) => p.course_id)).toEqual([3, 3, 3])
  })

  it('空列表、筛选无结果、加载失败重试分别设计；筛选无结果可清除', async () => {
    installListGrades({ total: 0, review: 0, completed: 0, reviewItems: [] })
    const empty = mountList()
    await flushPromises()
    expect(empty.text()).toContain('暂无 AI 评分记录')
    empty.unmount()

    installListGrades({ total: 5, review: 0, completed: 5, reviewItems: [] })
    const noReview = mountList()
    await flushPromises()
    expect(noReview.text()).toContain('当前没有需复核的记录')
    expect(noReview.text()).toContain('查看已完成')
    await noReview.findAll('button').find((button) => button.text() === '查看已完成').trigger('click')
    await flushPromises()
    expect(aiGradingAPI.listGrades.mock.calls.filter(([p]) => p.page_size === 10).at(-1)[0]).toMatchObject({ status: 'completed' })
    noReview.unmount()

    routeState.query = {}
    aiGradingAPI.listGrades.mockImplementation(async (params = {}) => {
      if (params.page_size === 1) return { data: { items: [], total: 20 } }
      throw Object.assign(new Error('network down'), { response: { status: 503, data: { detail: { message: '复核服务暂不可用' } } } })
    })
    const failed = mountList()
    await flushPromises()
    expect(failed.text()).toContain('评分记录加载失败')
    expect(failed.text()).toContain('复核服务暂不可用')
    installListGrades()
    await failed.findAll('button').find((button) => button.text() === '重新加载').trigger('click')
    await flushPromises()
    expect(failed.text()).toContain('林书瑶')
    failed.unmount()

    installListGrades({ total: 20, review: 13, reviewItems: [] })
    routeState.query = { student: '无人' }
    const noResult = mountList()
    await flushPromises()
    expect(noResult.text()).toContain('没有符合筛选条件的记录')
    expect(noResult.text()).toContain('清除筛选')
  })

  it('汇总失败不再用列表局部总数伪装全量；提示单独重试且管理员详情路由不变', async () => {
    mockedAuth.isAdmin = true
    aiGradingAPI.listGrades.mockImplementation(async (params = {}) => {
      if (params.page_size === 1) throw new Error('summary failed')
      return { data: { items: [listItem({ id: 9, student_name: '爱丽丝' })], total: 7 } }
    })
    const wrapper = mountList()
    await flushPromises()
    expect(wrapper.findAll('[role="tab"]').map((tab) => tab.text().replace(/\s+/g, ' '))).toEqual([
      '需复核 —', '已完成 —', '全部记录 —',
    ])
    expect(wrapper.text()).toContain('部分评分汇总暂不可用')
    expect(wrapper.find('.ai-summary-warning [data-retry-summary]').exists()).toBe(true)
    expect(wrapper.text()).toContain('爱丽丝')
    const link = JSON.parse(wrapper.get('.row-action').attributes('href'))
    expect(link.path).toBe('/admin/ai-grading/9')
    expect(link.query.return_to).toBe('/admin/ai-grading?status=review_required')
  })

  it('列表与汇总同时失败后，点“重新加载”会同时刷新列表与页签计数，不再停在 0', async () => {
    let failing = true
    aiGradingAPI.listGrades.mockImplementation(async (params = {}) => {
      if (failing) {
        throw Object.assign(new Error('network down'), { response: { status: 503, data: { detail: { message: '复核服务暂不可用' } } } })
      }
      if (params.page_size === 1) {
        if (params.status === 'review_required') return { data: { items: [], total: 13 } }
        if (params.status === 'completed') return { data: { items: [], total: 5 } }
        return { data: { items: [], total: 20 } }
      }
      return { data: { items: [listItem()], total: 1 } }
    })
    const wrapper = mountList()
    await flushPromises()
    expect(wrapper.text()).toContain('评分记录加载失败')
    expect(aiGradingAPI.listGrades.mock.calls.filter(([params]) => params.page_size === 1)).toHaveLength(3)
    expect(wrapper.findAll('[role="tab"]').map((tab) => tab.text().replace(/\s+/g, ' '))).toEqual(['需复核 —', '已完成 —', '全部记录 —'])

    failing = false
    await wrapper.findAll('button').find((button) => button.text() === '重新加载').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('林书瑶')
    expect(wrapper.text()).not.toContain('评分记录加载失败')
    expect(aiGradingAPI.listGrades.mock.calls.filter(([params]) => params.page_size === 1)).toHaveLength(6)
    expect(wrapper.findAll('[role="tab"]').map((tab) => tab.text().replace(/\s+/g, ' '))).toEqual(['需复核 13', '已完成 5', '全部记录 20'])
  })

  it('列表先返回而汇总仍在加载时不显示假零，汇总到齐后只更新页签数字', async () => {
    let resolveAll
    let resolveReview
    let resolveCompleted
    const pending = new Promise((resolve) => { resolveAll = resolve })
    aiGradingAPI.listGrades.mockImplementation((params = {}) => {
      if (params.page_size === 1) {
        if (params.status === 'review_required') return new Promise((resolve) => { resolveReview = resolve })
        if (params.status === 'completed') return new Promise((resolve) => { resolveCompleted = resolve })
        return pending
      }
      return Promise.resolve({ data: { items: [listItem()], total: 13 } })
    })
    const wrapper = mountList()
    await flushPromises()
    expect(wrapper.findAll('[role="tab"]').map((tab) => tab.text().replace(/\s+/g, ' '))).toEqual(['需复核 —', '已完成 —', '全部记录 —'])
    expect(wrapper.text()).toContain('林书瑶')
    expect(wrapper.find('[aria-busy="true"]').exists()).toBe(true)
    // 列表已经可读，不被汇总的等待阻塞。
    expect(wrapper.findAll('.grade-table tbody tr')).toHaveLength(1)

    resolveAll({ data: { items: [], total: 20 } })
    resolveReview({ data: { items: [], total: 13 } })
    resolveCompleted({ data: { items: [], total: 5 } })
    await flushPromises()
    expect(wrapper.findAll('[role="tab"]').map((tab) => tab.text().replace(/\s+/g, ' '))).toEqual(['需复核 13', '已完成 5', '全部记录 20'])
    expect(wrapper.text()).toContain('林书瑶')
  })

  it('空列表在汇总未确定前显示核对中，不抢先宣告暂无记录', async () => {
    let resolveAll
    let resolveReview
    let resolveCompleted
    aiGradingAPI.listGrades.mockImplementation((params = {}) => {
      if (params.page_size === 1) {
        if (params.status === 'review_required') return new Promise((resolve) => { resolveReview = () => resolve({ data: { items: [], total: 0 } }) })
        if (params.status === 'completed') return new Promise((resolve) => { resolveCompleted = () => resolve({ data: { items: [], total: 0 } }) })
        return new Promise((resolve) => { resolveAll = () => resolve({ data: { items: [], total: 0 } }) })
      }
      return Promise.resolve({ data: { items: [], total: 0 } })
    })
    const wrapper = mountList()
    await flushPromises()
    expect(wrapper.text()).toContain('正在核对记录总数')
    expect(wrapper.text()).not.toContain('暂无 AI 评分记录')
    expect(wrapper.findAll('[role="tab"]').map((tab) => tab.text().replace(/\s+/g, ' '))).toEqual(['需复核 —', '已完成 —', '全部记录 —'])
    resolveAll()
    resolveReview()
    resolveCompleted()
    await flushPromises()
    expect(wrapper.text()).not.toContain('正在核对记录总数')
    expect(wrapper.text()).toContain('暂无 AI 评分记录')
  })

  it('部分汇总失败仅缺项显示—，可用数字保留且只重试汇总不重刷列表', async () => {
    let failReview = true
    aiGradingAPI.listGrades.mockImplementation(async (params = {}) => {
      if (params.page_size === 1) {
        if (params.status === 'review_required' && failReview) {
          throw Object.assign(new Error('summary one failed'), { response: { status: 503 } })
        }
        if (params.status === 'review_required') return { data: { items: [], total: 13 } }
        if (params.status === 'completed') return { data: { items: [], total: 5 } }
        return { data: { items: [], total: 20 } }
      }
      return { data: { items: [listItem()], total: 13 } }
    })
    const wrapper = mountList()
    await flushPromises()
    expect(wrapper.findAll('[role="tab"]').map((tab) => tab.text().replace(/\s+/g, ' '))).toEqual(['需复核 —', '已完成 5', '全部记录 20'])
    expect(wrapper.text()).toContain('部分评分汇总暂不可用')
    expect(wrapper.text()).toContain('统计加载失败，重试')
    expect(wrapper.findAll('.grade-table tbody tr')).toHaveLength(1)
    const listCalls = aiGradingAPI.listGrades.mock.calls.filter(([params]) => params.page_size === 10).length
    const summaryCalls = (key) => aiGradingAPI.listGrades.mock.calls.filter(([params]) => (
      params.page_size === 1 && (
        key === 'review' ? params.status === 'review_required'
          : key === 'completed' ? params.status === 'completed'
            : !params.status
      )
    )).length
    const beforeRetry = { review: summaryCalls('review'), completed: summaryCalls('completed'), total: summaryCalls('total') }
    failReview = false
    await wrapper.get('[data-retry-summary]').trigger('click')
    await flushPromises()
    expect(aiGradingAPI.listGrades.mock.calls.filter(([params]) => params.page_size === 10)).toHaveLength(listCalls)
    expect(summaryCalls('review')).toBe(beforeRetry.review + 1)
    expect(summaryCalls('completed')).toBe(beforeRetry.completed)
    expect(summaryCalls('total')).toBe(beforeRetry.total)
    expect(wrapper.findAll('[role="tab"]').map((tab) => tab.text().replace(/\s+/g, ' '))).toEqual(['需复核 13', '已完成 5', '全部记录 20'])
    expect(wrapper.find('.ai-summary-warning').exists()).toBe(false)
  })

  it('切换范围的新查询立即撤下旧行并显示骨架，迟到或旧结果不得冒充新范围', async () => {
    let resolveSecond
    let call = 0
    aiGradingAPI.listGrades.mockImplementation((params = {}) => {
      if (params.page_size === 1) {
        if (params.status === 'review_required') return Promise.resolve({ data: { items: [], total: 13 } })
        if (params.status === 'completed') return Promise.resolve({ data: { items: [], total: 5 } })
        return Promise.resolve({ data: { items: [], total: 20 } })
      }
      call += 1
      if (call === 1) return Promise.resolve({ data: { items: [listItem()], total: 13 } })
      return new Promise((resolve) => { resolveSecond = resolve })
    })
    const wrapper = mountList()
    await flushPromises()
    expect(wrapper.text()).toContain('林书瑶')
    await wrapper.findAll('[role="tab"]')[1].trigger('click')
    // flush only microtasks up to the pending request, not the request itself.
    await Promise.resolve()
    expect(wrapper.text()).not.toContain('林书瑶')
    expect(wrapper.find('.ai-skeleton').exists()).toBe(true)
    expect(wrapper.get('.ai-skeleton').attributes('aria-busy')).toBe('true')
    resolveSecond({ data: { items: [listItem({ id: 8, student_name: '新范围同学' })], total: 1 } })
    await flushPromises()
    expect(wrapper.text()).toContain('新范围同学')
    expect(wrapper.text()).not.toContain('林书瑶')
  })

  it('人工零分在最终得分列生效并保留 AI 记录；0 与未评分不混淆', async () => {
    installListGrades({ reviewItems: [
      listItem({ id: 1, status: 'completed', final_score_100: 55, assignment_manual_score_100: 0 }),
      listItem({ id: 2, status: 'completed', final_score_100: 76 }),
      listItem({ id: 3, kind: 'exam', exam_answer_id: 8, status: 'completed', final_score_100: 94 }),
    ] })
    const wrapper = mountList()
    await flushPromises()
    const cells = wrapper.findAll('.final-score')
    expect(cells[0].get('strong').text()).toBe('0')
    expect(cells[0].get('.ai-cell-sub').text()).toBe('人工评分 · AI 记录 55')
    expect(cells.slice(1).map((cell) => cell.text())).toEqual(['76', '94'])
    expect(wrapper.text()).toContain('考试')
  })
})

// ── F07/F08 详情 ────────────────────────────────────────────────
const DETAIL_FIXTURE = {
  id: 7, submission_id: 5, task_title: '缺失成绩填充', rubric_id: 3, mode: 'active', status: 'review_required', result_revision: 3,
  functional_score: 20.0033, algorithm_score: 14.68, robustness_score: 3.33, quality_score: 6.54,
  raw_total: 44.5533, score_cap: null, final_score_100: 44.5533, scaled_score: 44.5533,
  student_name: '林书瑶', student_username: '2462160101', question_title: '缺失成绩填充', course_title: 'Python 与 AI 实验全流程',
  submitted_at: '2026-12-17T10:00:00Z', finished_at: '2026-12-17T10:01:00Z', execution_time_ms: 42,
  student_code: 'def fill_scores(values):\n    valid = [x for x in values if x is not None]\n    mean = sum(valid) / len(valid)\n    return [mean if x is None else x for x in values]\n',
  needs_teacher_review: true, review_reason: '部分用例未通过，需人工核对计算步骤', attempt_count: 1, last_error: null,
  deterministic_details: {
    groups: [
      { id: 'F1', name: '基础用例', dimension: 'F', max_score: 60, score: 20.0033, counts: { passed: 20, failed: 5, errors: 0 } },
      { id: 'R1', name: '边界检查', dimension: 'R', max_score: 10, score: 3.33, counts: { passed: 2, failed: 1, errors: 0 } },
    ],
    system_errors: [],
  },
  static_analysis: { parse_error: null, metrics: { lines: 4, functions: 1, complexity: 2 }, diagnostics: [] },
  ai_result: {
    rubric_version: 3,
    algorithm: { dimension_score: 14.68, dimension_max: 20, items: [{ criterion_id: 'A1', criterion: '核对均值计算步骤', level: 'partial', score: 14.68, max_score: 20, code_lines: [3], evidence: '使用了 sum(valid) / len(valid)' }] },
    code_quality: { dimension_score: 6.54, dimension_max: 10, items: [{ criterion_id: 'Q1', criterion: '函数逻辑清晰', level: 'complete', score: 6.54, max_score: 10, code_lines: [4], evidence: '函数逻辑清晰' }] },
    student_feedback: { strengths: ['结构清晰'], issues: [], suggestions: ['补充类型注解'] },
  },
  raw_response: '{"algorithm":{"dimension_score":14.68}}',
  overrides: [], confirmations: [],
}
function installDetailQueue(queueItems = [{ id: 6, status: 'review_required' }, { id: 7, status: 'review_required' }, { id: 8, status: 'review_required' }], remaining = 12) {
  aiGradingAPI.listGrades.mockImplementation(async (params = {}) => {
    if (params.page_size === 100) return { data: { items: queueItems, total: queueItems.length } }
    if (params.page_size === 1) return { data: { items: [], total: remaining } }
    return { data: { items: [], total: 0 } }
  })
}

describe('T09 复核返回列表的相邻记录焦点恢复', () => {
  it('从详情回到同一筛选第 2 页时，聚焦最后查看的相邻未处理记录并消费提示', async () => {
    const listPath = '/teacher/ai-grading?status=review_required&kind=assignment&course_id=1&page=2'
    sessionStorage.setItem(`dai.teacher.focusHint.v1:${listPath}`, '6')
    routeState.query = { status: 'review_required', kind: 'assignment', course_id: '1', page: '2' }
    installListGrades({
      reviewItems: [
        listItem({ id: 6, student_name: '顾清禾', student_no: '20260106' }),
        listItem({ id: 5, student_name: '钱思远', student_no: '20260105' }),
      ],
    })
    const wrapper = mountList({ attachTo: document.body })
    await flushPromises()
    const target = wrapper.get('tr[data-grade-id="6"] .ai-row-action')
    expect(document.activeElement).toBe(target.element)
    expect(sessionStorage.getItem(`dai.teacher.focusHint.v1:${listPath}`)).toBeNull()
    wrapper.unmount()
    document.body.innerHTML = ''
  })

  it('详情记住当前自动进入的记录 id，供使用同一 return_to 的列表恢复焦点', async () => {
    const listPath = '/teacher/ai-grading?status=review_required&kind=assignment&course_id=1&page=2'
    routeState.params = { id: '6' }
    routeState.path = '/teacher/ai-grading/6'
    routeState.query = { return_to: listPath }
    aiGradingAPI.getGrade.mockResolvedValue({ data: DETAIL_FIXTURE })
    installDetailQueue()
    const wrapper = mountDetail()
    await flushPromises()
    expect(sessionStorage.getItem(`dai.teacher.focusHint.v1:${listPath}`)).toBe('6')
    wrapper.unmount()
  })
})

describe('F07/F08 AI 复核详情与生效确认', () => {
  it('默认先看依据、无弹窗遮挡；证据行可定位代码，分项中英文名/两位小数/精确值均保留', async () => {
    routeState.params = { id: '7' }; routeState.path = '/teacher/ai-grading/7'; routeState.query = {}
    aiGradingAPI.getGrade.mockResolvedValue({ data: DETAIL_FIXTURE })
    installDetailQueue()
    const wrapper = mountDetail()
    await flushPromises()
    expect(wrapper.findAll('[role="dialog"]')).toHaveLength(0)
    expect(wrapper.get('.ph-title h1').text()).toBe('缺失成绩填充 · 评分复核')
    expect(wrapper.get('.eyebrow').text()).toContain('评分记录 #7')
    const text = wrapper.text()
    expect(text).toContain('林书瑶')
    expect(text).toContain('2462160101')
    expect(text).toContain('需复核原因')
    expect(text).toContain('部分用例未通过，需人工核对计算步骤')
    expect(text).toContain('影响范围')
    expect(text).toContain('功能')
    expect(text).toContain('算法')
    expect(text).toContain('稳健性')
    expect(text).toContain('质量')
    expect(text).toContain('44.5533')
    expect(wrapper.get('.ai-position').text()).toBe('2 / 3')

    const rows = wrapper.findAll('.ai-evidence-table tbody tr')
    expect(rows).toHaveLength(4)
    expect(rows[0].text()).toContain('F')
    expect(rows[0].text()).toContain('功能')
    expect(rows[0].text()).toContain('20.00 / 60')
    expect(rows[0].text()).toContain('20.0033')
    expect(rows[1].text()).toContain('14.68 / 20')
    expect(rows[1].text()).toContain('核对均值计算步骤')
    expect(wrapper.findAll('.ai-evidence-table .line-chip').map((b) => b.text())).toEqual(['第 3 行', '第 4 行'])
    expect(wrapper.find('.ec-line.is-active').exists()).toBe(false)
    await wrapper.findAll('.ai-evidence-table .line-chip').find((button) => button.text() === '第 3 行').trigger('click')
    await flushPromises()
    expect(wrapper.get('.ec-line.is-active').text()).toContain('mean = sum(valid)')
    expect(wrapper.get('.ec-line.is-active').attributes('data-code-line')).toBe('3')

    await wrapper.get('.ai-evidence-toggle').trigger('click')
    expect(wrapper.get('.ai-evidence-all').text()).toContain('使用了 sum(valid) / len(valid)')

    await wrapper.findAll('[role="tab"]').find((tab) => tab.text() === '题目与评分标准').trigger('click')
    const taskText = wrapper.text()
    expect(taskText).toContain('给学生的反馈')
    expect(taskText).toContain('结构清晰')
    expect(taskText).toContain('评分规则版本')
    await wrapper.findAll('[role="tab"]').find((tab) => tab.text() === '修改历史').trigger('click')
    expect(wrapper.text()).toContain('暂无修改记录')
  })

  it('高级信息与 raw JSON 默认折叠；已有进行中的异议走专属流程并锁定普通复核', async () => {
    const wrapper = mountDetailWith({ ...DETAIL_FIXTURE })
    await flushPromises()
    const advanced = wrapper.get('.advanced-info')
    expect(advanced.attributes('open')).toBeUndefined()
    expect(advanced.text()).toContain('AI 原始响应')
    expect(advanced.text()).toContain('评分尝试')
    expect(advanced.text()).toContain('1 次')
    expect(advanced.text()).toContain('评分规则版本 3')
    wrapper.unmount()

    const appealed = mountDetailWith({ ...DETAIL_FIXTURE, appeal_status: 'regrading' })
    await flushPromises()
    expect(appealed.text()).toContain('已有进行中的成绩异议')
    expect(appealed.text()).toContain('前往成绩异议')
    expect(appealed.find('.review-submit').exists()).toBe(false)
    expect(appealed.find('.review-edit-btn').exists()).toBe(false)
    expect(appealed.find('.ai-nochange-open').exists()).toBe(false)
  })

  it('调整评分只开一层“让本次复核生效？”：显示变化/影响版本/学生反馈/内部理由；成功后清草稿并进入下一份', async () => {
    routeState.query = {}
    aiGradingAPI.getGrade.mockResolvedValue({ data: DETAIL_FIXTURE })
    aiGradingAPI.overrideGrade.mockResolvedValue({ data: { ok: true, grade_id: 7, result_revision: 4 } })
    installDetailQueue()
    const wrapper = mountDetail()
    await flushPromises()
    await wrapper.get('#ov-a').setValue('15')
    await wrapper.get('#ov-reason').setValue('人工复核计算步骤，补计分支说明。')
    expect(localStorage.getItem('ai_grade_draft_v1_1_7')).toContain('人工复核计算步骤')
    await wrapper.get('.review-submit').trigger('click')
    await flushPromises()
    expect(wrapper.findAll('[role="dialog"]')).toHaveLength(1)
    expect(wrapper.get('.ta-dialog-head h2').text()).toBe('让本次复核生效？')
    const dialogText = wrapper.get('[role="dialog"]').text()
    expect(dialogText).toContain('林书瑶')
    expect(dialogText).toContain('缺失成绩填充')
    expect(dialogText).toContain('算法')
    expect(dialogText).toContain('14.68 → 15')
    expect(dialogText).toContain('44.5533 → 44.8733')
    expect(dialogText).toContain('结果修订 r3 → r4')
    expect(dialogText).toContain('已发布的课程总评快照仍保留原版本')
    expect(dialogText).toContain('做得较好的部分：结构清晰')
    expect(dialogText).toContain('内部理由')
    expect(dialogText).toContain('人工复核计算步骤，补计分支说明。')
    expect(aiGradingAPI.overrideGrade).not.toHaveBeenCalled()

    const confirm = wrapper.get('.ac-confirm-submit')
    await confirm.trigger('click')
    await confirm.trigger('click')
    expect(aiGradingAPI.overrideGrade).toHaveBeenCalledTimes(1)
    expect(aiGradingAPI.overrideGrade).toHaveBeenCalledWith('7', {
      reason: '人工复核计算步骤，补计分支说明。', expected_result_revision: 3, algorithm_score: '15',
    })
    await flushPromises()
    expect(localStorage.getItem('ai_grade_draft_v1_1_7')).toBeNull()
    expect(routerPush).toHaveBeenCalledWith({ path: '/teacher/ai-grading/8', query: {} })
    expect(aiGradingAPI.listGrades).toHaveBeenCalledWith({ page: 1, page_size: 1, status: 'review_required' })
  })

  it('成功后无下一份：更新历史与剩余数，停留本份并显示成功；草稿不残留', async () => {
    aiGradingAPI.getGrade
      .mockResolvedValueOnce({ data: DETAIL_FIXTURE })
      .mockResolvedValueOnce({ data: {
        ...DETAIL_FIXTURE, status: 'completed', needs_teacher_review: false, result_revision: 4,
        overrides: [{ id: 11, original_snapshot: { algorithm_score: 14.68, final_score_100: 44.5533 }, replacement_snapshot: { algorithm_score: 15, final_score_100: 44.8733 }, reason: '人工复核计算步骤，补计分支说明。', created_at: '2026-12-17T12:00:00Z' }],
      } })
    aiGradingAPI.overrideGrade.mockResolvedValue({ data: { ok: true } })
    routeState.query = { return_to: '/teacher/ai-grading?status=review_required&page=2' }
    installDetailQueue([{ id: 6, status: 'review_required' }, { id: 7, status: 'review_required' }], 12)
    const wrapper = mountDetail()
    await flushPromises()
    await wrapper.get('#ov-a').setValue('15')
    await wrapper.get('#ov-reason').setValue('人工复核计算步骤，补计分支说明。')
    await wrapper.get('.review-submit').trigger('click')
    await wrapper.get('.ac-confirm-submit').trigger('click')
    await flushPromises()
    expect(routerPush).not.toHaveBeenCalled()
    expect(aiGradingAPI.getGrade).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    expect(sessionStorage.getItem('dai.teacher.focusHint.v1:/teacher/ai-grading?status=review_required&page=2')).toBe('6')
    expect(wrapper.get('.ai-success-banner').text()).toContain('复核已生效，已记录历史。剩余待复核 12 份')
    expect(wrapper.text()).toContain('教师已调整并生效')
    const history = wrapper.get('.ai-prose-card[aria-label="修改历史"]').text()
    expect(history).toContain('调整评分')
    expect(history).toContain('算法 14.68 → 15')
    expect(history).toContain('人工复核计算步骤，补计分支说明。')
    expect(localStorage.getItem('ai_grade_draft_v1_1_7')).toBeNull()
  })

  it('核对无误走独立确认接口，不改分也不生成 override；旧后端缺少 /confirm 时优雅告知并保留草稿', async () => {
    aiGradingAPI.getGrade
      .mockResolvedValueOnce({ data: DETAIL_FIXTURE })
      .mockResolvedValueOnce({ data: { ...DETAIL_FIXTURE, status: 'completed', result_revision: 4, confirmations: [{ id: 3, reason: '已逐项核对，无需改分', created_at: '2026-12-17T12:00:00Z' }] } })
    aiGradingAPI.confirmGrade.mockResolvedValueOnce({ data: { ok: true, action: 'confirmed_no_change', changed: false, result_revision: 4 } })
    installDetailQueue([{ id: 7, status: 'review_required' }], 12)
    const wrapper = mountDetail()
    await flushPromises()
    await wrapper.get('.ai-switch-mode').trigger('click')
    await wrapper.get('#ov-confirm-reason').setValue('已逐项核对，无需改分')
    await wrapper.get('.review-confirm-submit').trigger('click')
    await flushPromises()
    expect(wrapper.get('.ta-dialog-head h2').text()).toBe('让本次复核生效？')
    expect(wrapper.get('[role="dialog"]').text()).toContain('核对无误 · 不改分')
    expect(wrapper.get('[role="dialog"]').text()).toContain('最终成绩保持 44.5533 分')
    await wrapper.get('.ac-confirm-submit').trigger('click')
    await flushPromises()
    expect(aiGradingAPI.confirmGrade).toHaveBeenCalledWith('7', { reason: '已逐项核对，无需改分', expected_result_revision: 3 })
    expect(aiGradingAPI.overrideGrade).not.toHaveBeenCalled()
    expect(localStorage.getItem('ai_grade_draft_v1_1_7')).toBeNull()
    expect(wrapper.get('.ai-success-banner').text()).toContain('剩余待复核 12 份')
    expect(wrapper.text()).toContain('核对无误（未改分）')
    wrapper.unmount()

    localStorage.clear()
    vi.clearAllMocks()
    routeState.query = {}
    aiGradingAPI.getGrade.mockResolvedValue({ data: DETAIL_FIXTURE })
    aiGradingAPI.confirmGrade.mockRejectedValueOnce({ response: { status: 404, data: { detail: 'Not Found' } } })
    installDetailQueue([{ id: 7, status: 'review_required' }], 12)
    const legacy = mountDetail()
    await flushPromises()
    await legacy.get('.ai-switch-mode').trigger('click')
    await legacy.get('#ov-confirm-reason').setValue('逐项核对，无需改分')
    await legacy.get('.review-confirm-submit').trigger('click')
    await legacy.get('.ac-confirm-submit').trigger('click')
    await flushPromises()
    expect(legacy.find('[role="dialog"]').exists()).toBe(true)
    const alert = legacy.get('[role="dialog"] [role="alert"]').text()
    expect(alert).toContain('尚未提供')
    expect(alert).toContain('不会用同分覆盖')
    expect(legacy.text()).not.toContain('复核已生效，已记录历史')
    expect(aiGradingAPI.overrideGrade).not.toHaveBeenCalled()
    expect(aiGradingAPI.getGrade).toHaveBeenCalledTimes(1)
    expect(localStorage.getItem('ai_grade_draft_v1_1_7')).toContain('逐项核对，无需改分')
  })

  it('生效失败/409 冲突：不跳转、不刷新覆盖草稿，停在当前学生并可重试', async () => {
    aiGradingAPI.getGrade.mockResolvedValue({ data: DETAIL_FIXTURE })
    aiGradingAPI.overrideGrade.mockRejectedValueOnce({ response: { status: 409, data: { detail: { code: 'RESULT_REVISION_CONFLICT', message: '评分结果已被更新' } } } })
    installDetailQueue()
    const wrapper = mountDetail()
    await flushPromises()
    await wrapper.get('#ov-a').setValue('15')
    await wrapper.get('#ov-reason').setValue('人工复核计算步骤，补计分支说明。')
    await wrapper.get('.review-submit').trigger('click')
    await wrapper.get('.ac-confirm-submit').trigger('click')
    await flushPromises()
    expect(aiGradingAPI.overrideGrade).toHaveBeenCalledTimes(1)
    expect(aiGradingAPI.getGrade).toHaveBeenCalledTimes(1)
    expect(routerPush).not.toHaveBeenCalled()
    expect(wrapper.find('[role="dialog"]').exists()).toBe(true)
    const errorText = wrapper.get('[role="dialog"] [role="alert"]').text()
    expect(errorText).toContain('其他人更新')
    expect(errorText).toContain('草稿已保留')
    expect(JSON.parse(localStorage.getItem('ai_grade_draft_v1_1_7'))).toMatchObject({ a: 15, reason: '人工复核计算步骤，补计分支说明。' })
    expect(wrapper.get('.ac-confirm-submit').attributes('disabled')).toBeUndefined()
  })

  it('调整评分只提交最终分（直接总分）；失败恢复原草稿内容', async () => {
    aiGradingAPI.getGrade.mockResolvedValue({ data: DETAIL_FIXTURE })
    aiGradingAPI.overrideGrade.mockRejectedValueOnce(new Error('offline'))
    installDetailQueue([{ id: 7, status: 'review_required' }], 12)
    const wrapper = mountDetail()
    await flushPromises()
    await wrapper.get('input[type="checkbox"]').setValue(true)
    await wrapper.get('#ov-final').setValue('45.12')
    await wrapper.get('#ov-reason').setValue('按总分标准复核')
    await wrapper.get('.review-submit').trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="dialog"]').text()).toContain('44.5533 → 45.12')
    expect(wrapper.get('[role="dialog"]').text()).not.toContain('44.5533 → 44.8733')
    await wrapper.get('.ac-confirm-submit').trigger('click')
    await flushPromises()
    expect(aiGradingAPI.overrideGrade).toHaveBeenCalledWith('7', { reason: '按总分标准复核', expected_result_revision: 3, final_score_100: '45.12' })
    expect(wrapper.get('[role="dialog"] [role="alert"]').text()).toContain('offline')
    expect(wrapper.get('.ac-confirm-submit').attributes('disabled')).toBeUndefined()
    expect(JSON.parse(localStorage.getItem('ai_grade_draft_v1_1_7'))).toMatchObject({ useFinal: true, reason: '按总分标准复核' })
  })

  it('返回列表回传筛选上下文；return_to 存在时沿来源返回，next 也保留来源', async () => {
    routeState.params = { id: '7' }; routeState.path = '/teacher/ai-grading/7'
    routeState.query = { kind: 'assignment', status: 'review_required', page: '2' }
    aiGradingAPI.getGrade.mockResolvedValue({ data: DETAIL_FIXTURE })
    installDetailQueue()
    const wrapper = mountDetail()
    await flushPromises()
    await wrapper.get('.ai-back-link').trigger('click')
    expect(routerPush).toHaveBeenLastCalledWith({ path: '/teacher/ai-grading', query: { kind: 'assignment', status: 'review_required', page: '2' } })
    await wrapper.findAll('button').find((button) => button.text() === '下一份').trigger('click')
    expect(routerPush).toHaveBeenLastCalledWith({ path: '/teacher/ai-grading/8', query: { kind: 'assignment', status: 'review_required', page: '2' } })
    wrapper.unmount()

    routerPush.mockClear()
    routeState.query = { return_to: '/teacher/ai-grading?status=review_required&kind=exam&page=2' }
    const fromReturn = mountDetail()
    await flushPromises()
    await fromReturn.get('.ai-back-link').trigger('click')
    expect(routerPush).toHaveBeenLastCalledWith('/teacher/ai-grading?status=review_required&kind=exam&page=2')
    await fromReturn.findAll('button').find((button) => button.text() === '下一份').trigger('click')
    expect(routerPush).toHaveBeenLastCalledWith({ path: '/teacher/ai-grading/8', query: { return_to: '/teacher/ai-grading?status=review_required&kind=exam&page=2' } })
    fromReturn.unmount()

    routerPush.mockClear()
    mockedAuth.isAdmin = true
    routeState.path = '/admin/ai-grading/7'
    routeState.query = { return_to: '/teacher/ai-grading?page=2' }
    const adminDetail = mountDetail()
    await flushPromises()
    await adminDetail.get('.ai-back-link').trigger('click')
    expect(routerPush).toHaveBeenLastCalledWith({ path: '/admin/ai-grading', query: {} })
  })

  it('加载失败显示错误并可重试', async () => {
    routeState.query = {}
    aiGradingAPI.getGrade.mockRejectedValueOnce({ response: { status: 500, data: { detail: { message: '加载失败' } } } })
    aiGradingAPI.getGrade.mockResolvedValueOnce({ data: DETAIL_FIXTURE })
    const wrapper = mountDetail()
    await flushPromises()
    expect(wrapper.text()).toContain('评分详情加载失败')
    expect(wrapper.text()).toContain('加载失败')
    await wrapper.findAll('button').find((button) => button.text() === '重试').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('缺失成绩填充 · 评分复核')
  })

  it('A02：#16824 与 #16816 列表与详情原始分完全一致（final_score_100 为空时不误显“—”）', async () => {
    const rec16824 = {
      ...DETAIL_FIXTURE,
      id: 16824,
      status: 'review_required',
      functional_score: 60, algorithm_score: 18.88, robustness_score: 10, quality_score: 8.03,
      raw_total: 96.91, final_score_100: null, scaled_score: null,
    }
    const rec16816 = {
      ...DETAIL_FIXTURE,
      id: 16816,
      status: 'review_required',
      functional_score: 12, algorithm_score: 6.56, robustness_score: 0, quality_score: 7.59,
      raw_total: 26.15, final_score_100: null, scaled_score: null,
    }
    installListGrades({ reviewItems: [listItem(rec16824), listItem(rec16816)] })
    const listWrapper = mountList()
    await flushPromises()
    expect(listWrapper.findAll('.raw-score').map((node) => node.text())).toEqual(['96.91', '26.15'])
    listWrapper.unmount()

    routeState.params = { id: '16824' }
    routeState.path = '/admin/ai-grading/16824'
    mockedAuth.isAdmin = true
    const detail16824 = mountDetailWith(rec16824)
    await flushPromises()
    expect(detail16824.get('[data-testid="ai-raw-score"]').text()).toBe('96.91')
    detail16824.unmount()

    routeState.params = { id: '16816' }
    routeState.path = '/admin/ai-grading/16816'
    const detail16816 = mountDetailWith(rec16816)
    await flushPromises()
    expect(detail16816.get('[data-testid="ai-raw-score"]').text()).toBe('26.15')
  })
})

function mountDetailWith(fixture) {
  aiGradingAPI.getGrade.mockResolvedValue({ data: fixture })
  installDetailQueue()
  return mountDetail()
}

describe('F07/F08 竞态、旧弹窗与异步提交安全', () => {
  it('慢详情响应晚于新记录返回时不会覆盖当前详情，防止跨学生错改正式成绩', async () => {
    let resolve102
    let resolve103
    const detail102 = {
      ...DETAIL_FIXTURE,
      id: 102,
      result_revision: 1,
      student_name: '学生102',
      student_username: '20260102',
      algorithm_score: 18,
      final_score_100: 50,
    }
    const detail103 = {
      ...DETAIL_FIXTURE,
      id: 103,
      result_revision: 1,
      student_name: '学生103',
      student_username: '20260103',
      algorithm_score: 12,
      final_score_100: 40,
    }
    aiGradingAPI.getGrade.mockImplementation((id) => {
      if (String(id) === '102') return new Promise((resolve) => { resolve102 = resolve })
      if (String(id) === '103') return new Promise((resolve) => { resolve103 = resolve })
      return Promise.resolve({ data: { ...DETAIL_FIXTURE, id: Number(id) } })
    })
    aiGradingAPI.overrideGrade.mockResolvedValue({ data: { ok: true, grade_id: 103, result_revision: 2 } })
    installDetailQueue([{ id: 102, status: 'review_required' }, { id: 103, status: 'review_required' }], 2)

    routeState.params = { id: '102' }
    routeState.path = '/teacher/ai-grading/102'
    const wrapper = mountDetail()
    await nextTick()

    // 教师快速切到 103，103 先返回、102 慢响应后返回
    routeState.params = { id: '103' }
    routeState.path = '/teacher/ai-grading/103'
    await nextTick()
    resolve103({ data: detail103 })
    await flushPromises()
    resolve102({ data: detail102 })
    await flushPromises()

    expect(wrapper.get('.eyebrow').text()).toContain('评分记录 #103')
    expect(wrapper.text()).toContain('学生103')
    expect(wrapper.text()).not.toContain('学生102')

    await wrapper.get('#ov-a').setValue('14')
    await wrapper.get('#ov-reason').setValue('核对103号学生算法步骤后补分')
    await wrapper.get('.review-submit').trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="dialog"]').text()).toContain('学生103')
    await wrapper.get('.ac-confirm-submit').trigger('click')
    await flushPromises()
    expect(aiGradingAPI.overrideGrade).toHaveBeenCalledTimes(1)
    expect(aiGradingAPI.overrideGrade).toHaveBeenCalledWith('103', {
      reason: '核对103号学生算法步骤后补分',
      expected_result_revision: 1,
      algorithm_score: '14',
    })
    wrapper.unmount()
  })

  it('返回详情 ID 与当前路由不一致时拒绝渲染与提交；切路由立即关闭旧确认弹窗', async () => {
    routeState.params = { id: '7' }
    routeState.path = '/teacher/ai-grading/7'
    aiGradingAPI.getGrade.mockResolvedValueOnce({ data: { ...DETAIL_FIXTURE, id: 99, student_name: '错位学生' } })
    installDetailQueue()
    const mismatched = mountDetail()
    await flushPromises()
    expect(mismatched.text()).not.toContain('错位学生')
    expect(mismatched.find('.review-submit').exists()).toBe(false)
    expect(mismatched.text()).toContain('评分详情加载失败')
    mismatched.unmount()

    vi.clearAllMocks()
    routeState = reactive({ params: { id: '7' }, query: {}, path: '/teacher/ai-grading/7', meta: { role: 'teacher' } })
    routeRef.current = routeState
    aiGradingAPI.getGrade.mockImplementation((id) => Promise.resolve({
      data: { ...DETAIL_FIXTURE, id: Number(id), student_name: `学生${id}` },
    }))
    installDetailQueue([{ id: 7, status: 'review_required' }, { id: 8, status: 'review_required' }], 2)
    const wrapper = mountDetail()
    await flushPromises()
    await wrapper.get('#ov-a').setValue('15')
    await wrapper.get('#ov-reason').setValue('准备提交7号记录')
    await wrapper.get('.review-submit').trigger('click')
    await flushPromises()
    expect(wrapper.find('[role="dialog"]').exists()).toBe(true)

    // 确认框未提交前路由切到 8：旧弹窗必须立即关闭且不能提交
    routeState.params = { id: '8' }
    routeState.path = '/teacher/ai-grading/8'
    await flushPromises()
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('学生8')
    expect(aiGradingAPI.overrideGrade).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('异步提交在途期间切换记录：成功返回后不误清新记录草稿、不自动跳走，失败也不污染新记录错误态', async () => {
    let resolveSubmit7
    aiGradingAPI.getGrade.mockImplementation((id) => Promise.resolve({
      data: { ...DETAIL_FIXTURE, id: Number(id), student_name: `学生${id}` },
    }))
    aiGradingAPI.overrideGrade.mockImplementationOnce(() => new Promise((resolve) => { resolveSubmit7 = resolve }))
    installDetailQueue([{ id: 6, status: 'review_required' }, { id: 7, status: 'review_required' }, { id: 8, status: 'review_required' }], 3)

    // 预置 8 号学生的本地草稿，验证 7 号在途提交完成后不会误清 8 号草稿
    const draft8 = JSON.stringify({
      version: 1, savedAt: new Date().toISOString(), mode: 'adjust',
      a: '16', q: '6.54', f: '20.0033', r: '3.33', useFinal: false, final: '44.5533', reason: '8号草稿保留',
    })
    localStorage.setItem('ai_grade_draft_v1_1_8', draft8)

    const wrapper = mountDetail()
    await flushPromises()
    await wrapper.get('#ov-a').setValue('15')
    await wrapper.get('#ov-reason').setValue('7号调整理由')
    await wrapper.get('.review-submit').trigger('click')
    await wrapper.get('.ac-confirm-submit').trigger('click')
    await nextTick()
    expect(aiGradingAPI.overrideGrade).toHaveBeenCalledTimes(1)

    // 提交未返回时路由切至 8 号记录
    routeState.params = { id: '8' }
    routeState.path = '/teacher/ai-grading/8'
    await flushPromises()
    expect(wrapper.text()).toContain('学生8')

    // 7 号提交滞后返回成功
    resolveSubmit7({ data: { ok: true, grade_id: 7, result_revision: 4 } })
    await flushPromises()
    expect(routerPush).not.toHaveBeenCalled()
    expect(localStorage.getItem('ai_grade_draft_v1_1_7')).toBeNull()
    expect(localStorage.getItem('ai_grade_draft_v1_1_8')).toContain('8号草稿保留')
    expect(wrapper.text()).toContain('学生8')
    expect(wrapper.find('.ai-success-banner').exists()).toBe(false)

    // 再次验证：提交在途期间切换记录后，旧请求失败也不污染新记录权限/错误状态
    let rejectSubmit8
    aiGradingAPI.overrideGrade.mockImplementationOnce(() => new Promise((_, reject) => { rejectSubmit8 = reject }))
    await wrapper.get('.review-submit').trigger('click')
    await wrapper.get('.ac-confirm-submit').trigger('click')
    await nextTick()
    routeState.params = { id: '6' }
    routeState.path = '/teacher/ai-grading/6'
    await flushPromises()
    rejectSubmit8({ response: { status: 403, data: { detail: { code: 'FORBIDDEN', message: '无权复核' } } } })
    await flushPromises()
    expect(wrapper.text()).toContain('学生6')
    expect(wrapper.text()).not.toContain('你已无权继续复核该评分')
    wrapper.unmount()
  })

  it('提交成功后在刷新剩余数期间离开页面（卸载），响应返回时不得触发自动跳转', async () => {
    let resolveRemaining
    aiGradingAPI.getGrade.mockResolvedValue({ data: DETAIL_FIXTURE })
    aiGradingAPI.overrideGrade.mockResolvedValue({ data: { ok: true, grade_id: 7, result_revision: 4 } })
    aiGradingAPI.listGrades.mockImplementation((params = {}) => {
      if (params.page_size === 100) {
        return Promise.resolve({
          data: {
            items: [{ id: 6, status: 'review_required' }, { id: 7, status: 'review_required' }, { id: 8, status: 'review_required' }],
            total: 3,
          },
        })
      }
      if (params.page_size === 1) {
        return new Promise((resolve) => { resolveRemaining = resolve })
      }
      return Promise.resolve({ data: { items: [], total: 0 } })
    })

    const wrapper = mountDetail()
    await flushPromises()
    await wrapper.get('#ov-a').setValue('15')
    await wrapper.get('#ov-reason').setValue('提交后立刻离开页面')
    await wrapper.get('.review-submit').trigger('click')
    await wrapper.get('.ac-confirm-submit').trigger('click')
    await nextTick()
    await flushPromises()

    // 在 refreshRemaining 挂起时用户返回列表，组件卸载
    wrapper.unmount()
    resolveRemaining({ data: { items: [], total: 2 } })
    await flushPromises()
    expect(routerPush).not.toHaveBeenCalled()
  })
})
