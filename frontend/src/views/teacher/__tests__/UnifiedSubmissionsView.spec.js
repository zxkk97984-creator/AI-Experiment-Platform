import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const routerState = vi.hoisted(() => ({
  push: vi.fn(), replace: vi.fn(() => Promise.resolve()), query: {}, path: '/teacher/submissions/unified',
}))
vi.mock('vue-router', () => ({
  useRoute: () => ({ query: routerState.query, path: routerState.path }),
  useRouter: () => ({ push: routerState.push, replace: routerState.replace }),
}))

const contextState = vi.hoisted(() => ({ offering: null, readonly: false, offerings: [], load: vi.fn() }))
vi.mock('../../../components/submission/useSubmissionContext.js', () => ({
  offeringDisplay: (offering = {}) => ({
    course: offering.course_title || offering.course_name || '', className: offering.class_name || offering.name || '',
    code: offering.code || offering.offering_code || '', term: offering.term_name || '',
  }),
  useSubmissionContext: () => ({
    state: {},
    currentOffering: { get value() { return contextState.offering } },
    currentTerm: { value: null },
    visibleOfferings: { get value() { return contextState.offerings } },
    isReadonly: { get value() { return contextState.readonly } },
    load: (...args) => contextState.load(...args), setOffering: vi.fn(),
  }),
}))

const unifiedMock = vi.hoisted(() => ({ unified: vi.fn(), options: vi.fn() }))
vi.mock('../../../api/submissions.js', () => ({ submissionsAPI: unifiedMock }))

import UnifiedSubmissionsView from '../UnifiedSubmissionsView.vue'

function row(overrides = {}) {
  return {
    kind: 'assignment', id: 11, student_name: '陈雨桐', student_no: '2026011203',
    entry_title: '特征工程 · 题一', course_title: '机器学习基础', class_name: '大数据合班',
    attempt_number: null, grading_source_label: '自动判题',
    status: 'pending_grading', status_tone: 'warning', tests_passed: null, tests_total: null,
    ai_score: null, score: null, submitted_at: '2026-08-14T18:32:00Z', route: '/teacher/judge-submissions/11',
    ...overrides,
  }
}
function response(overrides = {}) {
  return {
    items: [row()], page: 1, page_size: 10, total: 1,
    summary: { total: 1, pending: 1, graded: 0, review: 0, failed: 0 },
    ...overrides,
  }
}
const optionsResponse = {
  courses: [{ id: 7, name: '机器学习基础', code: 'ML101' }],
  entries: [{ id: 11, name: '特征工程 · 题一', kind: 'assignment' }],
  offerings: [],
}
function mountView() {
  const pinia = createPinia()
  setActivePinia(pinia)
  return mount(UnifiedSubmissionsView, {
    global: {
      plugins: [pinia],
      stubs: { AppLayout: { template: '<main><slot /></main>' }, RouterLink: { props: ['to'], template: '<a :href="typeof to === \'string\' ? to : to.path"><slot /></a>' } },
    },
  })
}

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear(); sessionStorage.clear()
  routerState.query = {}
  routerState.path = '/teacher/submissions/unified'
  contextState.offering = null
  contextState.readonly = false
  contextState.offerings = []
  unifiedMock.unified.mockResolvedValue({ data: response() })
  unifiedMock.options.mockResolvedValue({ data: optionsResponse })
})
afterEach(() => { sessionStorage.clear() })

describe('F01 统一提交与评分', () => {
  it('默认进入待处理队列（待评分 + 待复核），携带 A01 当前班上下文并展示服务器汇总', async () => {
    contextState.offering = { id: 3, course_title: '机器学习实践', class_name: '大数据合班', code: 'DEMO-1' }
    unifiedMock.unified.mockResolvedValue({
      data: response({
        items: [
          row({ kind: 'experiment', id: 21, entry_title: '列表与字典', attempt_number: 2, grading_source_label: '自动判题', status: 'pending_grading' }),
          row({ id: 12, entry_title: '缺失成绩填充', grading_source_label: 'AI 正式评分', status: 'review_required', attempt_number: 1 }),
        ],
        total: 2,
        summary: { total: 94, pending: 81, graded: 5, review: 13, failed: 0 },
      }),
    })
    const wrapper = mountView()
    await flushPromises()
    expect(unifiedMock.unified.mock.calls[0][0]).toMatchObject({ kind: 'all', status: 'pending', page: 1, page_size: 10 })
    expect(unifiedMock.unified.mock.calls[0][0]).not.toHaveProperty('offering_id')
    const text = wrapper.text()
    expect(text).toContain('提交与评分')
    expect(text).toContain('机器学习实践')
    expect(text).toContain('大数据合班')
    expect(text).toContain('DEMO-1')
    const tabs = wrapper.findAll('[role="tab"]').map((tab) => tab.text().replace(/\s+/g, ' '))
    expect(tabs).toEqual(['待处理 94', '待评分 81', '需复核 13', '已评分 5', '全部记录 94'])
    const body = wrapper.get('tbody').text()
    expect(body).toContain('陈雨桐')
    expect(body).toContain('实验')
    expect(body).toContain('列表与字典')
    expect(body).toContain('第 2 次')
    expect(body).toContain('自动判题')
    expect(body).toContain('大数据合班')
    expect(body).toContain('待评分')
    expect(wrapper.text()).toContain('待处理 2 份')
  })

  it('切换状态页签重置页码并写入 URL，保留服务器分页总数', async () => {
    unifiedMock.unified.mockResolvedValue({ data: response({ total: 94, summary: { total: 94, pending: 81, graded: 5, review: 13, failed: 0 } }) })
    routerState.query = { page: '3' }
    const wrapper = mountView()
    await flushPromises()
    expect(unifiedMock.unified.mock.lastCall[0]).toMatchObject({ page: 3 })
    await wrapper.findAll('[role="tab"]').find((tab) => tab.text().includes('需复核')).trigger('click')
    await flushPromises()
    expect(unifiedMock.unified.mock.lastCall[0]).toMatchObject({ status: 'review_required', page: 1 })
    expect(routerState.replace).toHaveBeenLastCalledWith({
      path: '/teacher/submissions/unified',
      query: expect.objectContaining({ status: 'review_required' }),
    })
    expect(routerState.replace.mock.lastCall[0].query).not.toHaveProperty('page')
    await wrapper.findAll('[role="tab"]').find((tab) => tab.text().includes('全部记录')).trigger('click')
    await flushPromises()
    expect(unifiedMock.unified.mock.lastCall[0]).toMatchObject({ status: 'all', page: 1 })
    expect(routerState.replace.mock.lastCall[0].query.status).toBe('all')
  })

  it('班级/课程/任务/类型/搜索/排序从 URL 恢复；更改后重置 page 并写回 URL', async () => {
    routerState.query = {
      kind: 'experiment', course_id: '7', offering_id: '3', entry_id: '11', entry_type: 'module',
      status: 'graded', q: '张', page: '2', sort: 'submitted_asc',
    }
    const wrapper = mountView()
    await flushPromises()
    expect(unifiedMock.unified.mock.calls[0][0]).toMatchObject({
      kind: 'experiment', course_id: 7, offering_id: 3, entry_id: 11, entry_type: 'module',
      status: 'graded', q: '张', page: 2, page_size: 10, sort: 'submitted_asc',
    })
    const offeringSelect = wrapper.get('select[aria-label="按教学班筛选"]')
    expect(offeringSelect.element.value).toBe('3')
    expect(offeringSelect.element.selectedOptions[0].textContent).toContain('教学班 #3')

    await wrapper.get('select[aria-label="按提交类型筛选"]').setValue('assignment')
    await flushPromises()
    const params = unifiedMock.unified.mock.lastCall[0]
    expect(params).toMatchObject({ kind: 'assignment', course_id: 7, offering_id: 3, status: 'graded', q: '张', page: 1 })
    expect(params).not.toHaveProperty('entry_id')
    expect(params).not.toHaveProperty('entry_type')
    const query = routerState.replace.mock.lastCall[0].query
    expect(query).toMatchObject({ kind: 'assignment', course_id: '7', offering_id: '3', status: 'graded', q: '张' })
    expect(query).not.toHaveProperty('page')
    expect(query).not.toHaveProperty('entry_id')
  })

  it('人工待评定筛选贯通 API、列表、分页回退地址与明确的详情标签', async () => {
    routerState.query = {
      kind: 'assignment', status: 'review_required', review_kind: 'manual',
      offering_id: '3', entry_id: '11', page: '2',
    }
    unifiedMock.unified.mockResolvedValue({
      data: response({
        items: [row({
          id: 11, status: 'review_required', status_tone: 'info', review_kind: 'manual',
          grading_source: 'pending', grading_source_label: '待处理',
        })],
        total: 1,
        page: 2,
        summary: { total: 1, pending: 0, graded: 0, review: 1, failed: 0 },
      }),
    })
    const wrapper = mountView()
    await flushPromises()
    expect(unifiedMock.unified.mock.calls[0][0]).toMatchObject({
      kind: 'assignment', status: 'review_required', review_kind: 'manual',
      offering_id: 3, entry_id: 11, page: 2, page_size: 10,
    })
    const body = wrapper.get('tbody').text()
    expect(body).toContain('待人工评定')
    expect(body).not.toContain('AI 复核')
    expect(body).toContain('陈雨桐')
    await wrapper.get('tbody tr').trigger('click')
    await flushPromises()
    const pushed = routerState.push.mock.lastCall[0]
    expect(pushed.path).toBe('/teacher/judge-submissions/11')
    expect(pushed.query.return_to).toContain('review_kind=manual')
    expect(pushed.query.return_to).toContain('page=2')
    expect(pushed.query.return_to).toContain('offering_id=3')
  })

  it('深链只有任务编号时不猜来源；带课时/独立实验来源时按实验精确查询', async () => {
    routerState.query = { entry_id: '11' }
    const first = mountView()
    await flushPromises()
    expect(unifiedMock.unified.mock.lastCall[0]).toMatchObject({ kind: 'all', entry_id: 11 })
    const task = first.get('select[aria-label="按任务筛选"]')
    expect(task.element.selectedOptions[0].textContent).toContain('编号 11')
    expect(task.element.selectedOptions[0].textContent).not.toContain('特征工程')
    first.unmount()

    routerState.query = { entry_type: 'module', entry_id: '11' }
    mountView()
    await flushPromises()
    expect(unifiedMock.unified.mock.lastCall[0]).toMatchObject({ kind: 'experiment', entry_id: 11, entry_type: 'module' })
  })

  it('切换类型清空旧任务；同号不同来源任务精确区分；旧接口同名项合并但不猜来源', async () => {
    unifiedMock.options.mockResolvedValue({ data: { entries: [
      { id: 1, kind: 'assignment', name: '作业甲' },
      { id: 1, kind: 'exam', name: '考试乙' },
      { id: 1, kind: 'experiment', entry_type: 'lesson', name: '课时丙' },
      { id: 1, kind: 'experiment', entry_type: 'module', name: '模块丁' },
    ] } })
    const wrapper = mountView()
    await flushPromises()
    const task = wrapper.get('select[aria-label="按任务筛选"]')
    const kind = wrapper.get('select[aria-label="按提交类型筛选"]')
    const selectTask = async (name) => {
      const option = Array.from(task.element.options).find((o) => o.text.includes(name))
      await task.setValue(option.value)
      await flushPromises()
    }
    const params = () => unifiedMock.unified.mock.lastCall[0]
    await selectTask('考试乙')
    expect(params()).toMatchObject({ kind: 'exam', entry_id: 1 })
    expect(params()).not.toHaveProperty('entry_type')
    expect(kind.element.value).toBe('exam')
    expect(task.text()).not.toContain('作业甲')

    await kind.setValue('assignment')
    await flushPromises()
    expect(params()).not.toHaveProperty('entry_id')
    await selectTask('作业甲')
    expect(params()).toMatchObject({ kind: 'assignment', entry_id: 1 })
    await kind.setValue('experiment')
    await flushPromises()
    await selectTask('课时丙')
    expect(params()).toMatchObject({ kind: 'experiment', entry_id: 1, entry_type: 'lesson' })
    await selectTask('模块丁')
    expect(params()).toMatchObject({ kind: 'experiment', entry_id: 1, entry_type: 'module' })
    await task.setValue('')
    await flushPromises()
    expect(params()).not.toHaveProperty('entry_type')
    expect(params()).not.toHaveProperty('entry_id')
    wrapper.unmount()

    routerState.query = {}
    unifiedMock.options.mockResolvedValue({ data: { entries: [
      { id: 4, kind: 'experiment', name: '甲' }, { id: 4, kind: 'experiment', name: '乙' },
    ] } })
    const merged = mountView()
    await flushPromises()
    const mergedTask = merged.get('select[aria-label="按任务筛选"]')
    expect(mergedTask.element.options).toHaveLength(2)
    expect(mergedTask.element.options[1].text).toContain('甲 / 乙')
    await mergedTask.setValue(mergedTask.element.options[1].value)
    await flushPromises()
    expect(unifiedMock.unified.mock.lastCall[0]).toMatchObject({ kind: 'experiment', entry_id: 4 })
    expect(unifiedMock.unified.mock.lastCall[0]).not.toHaveProperty('entry_type')
  })

  it('行内操作按来源进入正确详情：实验/作业/考试，并携带受限 return_to', async () => {
    unifiedMock.unified.mockResolvedValue({ data: response({
      total: 3, items: [
        row({ kind: 'experiment', id: 21, entry_title: '列表与字典', route: '/teacher/submissions/21' }),
        row({ id: 11, route: undefined }),
        row({ kind: 'exam', id: 31, entry_title: '期中测验', route: undefined, exam_id: 9, status: 'graded', score: 80 }),
      ],
    }) })
    const wrapper = mountView()
    await flushPromises()
    const rows = wrapper.findAll('tbody tr')
    await rows[0].trigger('click')
    expect(routerState.push).toHaveBeenLastCalledWith({ path: '/teacher/submissions/21', query: { return_to: '/teacher/submissions/unified' } })
    await rows[1].trigger('click')
    expect(routerState.push).toHaveBeenLastCalledWith({ path: '/teacher/judge-submissions/11', query: { return_to: '/teacher/submissions/unified' } })
    const examAction = rows[2].find('.row-action')
    expect(examAction.text()).toBe('查看')
    await examAction.trigger('click')
    expect(routerState.push).toHaveBeenLastCalledWith({ path: '/teacher/exams/9/grades/31', query: { return_to: '/teacher/submissions/unified' } })
  })

  it('筛选选项独立加载一次；翻页请求服务器 page=2 并写 URL', async () => {
    unifiedMock.unified.mockResolvedValue({ data: response({ total: 21 }) })
    const wrapper = mountView()
    await flushPromises()
    expect(unifiedMock.options).toHaveBeenCalledTimes(1)
    await wrapper.get('button[aria-label="下一页"]').trigger('click')
    await flushPromises()
    expect(unifiedMock.unified.mock.lastCall[0]).toMatchObject({ page: 2, page_size: 10 })
    expect(routerState.replace.mock.lastCall[0].query.page).toBe('2')
    expect(unifiedMock.options).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('待处理 21 份')
  })

  it('空、筛选无结果、失败重试、只读分别有明确状态', async () => {
    unifiedMock.unified.mockResolvedValue({ data: { ...response(), items: [], total: 0, summary: { total: 0, pending: 0, graded: 0, review: 0, failed: 0 } } })
    const empty = mountView()
    await flushPromises()
    expect(empty.text()).toContain('当前没有待处理提交')
    expect(empty.text()).not.toContain('没有符合条件的提交')
    empty.unmount()

    routerState.query = { q: '不存在' }
    const filtered = mountView()
    await flushPromises()
    expect(filtered.text()).toContain('没有符合条件的提交')
    expect(filtered.text()).toContain('清除筛选')
    filtered.unmount()

    routerState.query = {}
    unifiedMock.unified.mockRejectedValueOnce(new Error('network'))
    const failed = mountView()
    await flushPromises()
    expect(failed.text()).toContain('提交记录暂时无法加载')
    unifiedMock.unified.mockResolvedValueOnce({ data: response({ read_only: true }) })
    await failed.findAll('button').find((b) => b.text() === '重新加载').trigger('click')
    await flushPromises()
    expect(failed.text()).toContain('当前学期已关闭或教学班为只读')
    expect(failed.get('.row-action').text()).toBe('查看')
  })

  it('保留 59.99 原分、AI 参考分与既有整数格式；0 分优先展示', async () => {
    unifiedMock.unified.mockResolvedValue({ data: response({ total: 4, items: [
      row({ score: 59.99, ai_score: 89, status: 'graded' }),
      row({ id: 12, ai_score: 59.99, score: null }),
      row({ id: 13, score: 60 }),
      row({ id: 14, score: 0, ai_score: 80, status: 'graded' }),
    ] }) })
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.findAll('.score-cell').map((cell) => cell.text())).toEqual(['59.99', 'AI 59.99', '60.0', '0.0'])
  })

  it('管理员不加载教师上下文且不受其只读状态影响，并隔离跨角色行路由', async () => {
    routerState.path = '/admin/submissions/unified'
    routerState.query = { from: 'dashboard' }
    contextState.readonly = true
    contextState.offering = { id: 9, course_title: '残留教师课', class_name: '一班' }
    contextState.load.mockClear()
    unifiedMock.unified.mockResolvedValue({ data: response({
      total: 2,
      items: [
        row({ kind: 'exam', id: 31, exam_id: 9, entry_title: '期中测验', route: '/teacher/exams/9/grades/31', status: 'pending_grading' }),
        row({ kind: 'exam', id: 32, exam_id: 9, entry_title: '进行中测验', route: '/teacher/exams/9/proctor', status: 'pending_grading' }),
      ],
    }) })
    const wrapper = mountView()
    await flushPromises()
    expect(contextState.load).not.toHaveBeenCalled()
    expect(wrapper.text()).not.toContain('当前学期已关闭或教学班为只读')
    expect(wrapper.text()).toContain('全平台 / 课程教学任务')
    const rows = wrapper.findAll('tbody tr')
    await rows[0].get('.row-action').trigger('click')
    expect(routerState.push).toHaveBeenLastCalledWith({ path: '/admin/exams/9/grades/31', query: { return_to: '/admin/submissions/unified?from=dashboard' } })
    await rows[1].get('.row-action').trigger('click')
    expect(routerState.push).toHaveBeenLastCalledWith({ path: '/admin/exams/9/grades/32', query: { return_to: '/admin/submissions/unified?from=dashboard' } })
  })
})
