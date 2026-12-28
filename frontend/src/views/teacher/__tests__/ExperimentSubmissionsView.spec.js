import { beforeEach, afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

vi.mock('../../../api/experiments.js', () => ({
  experimentsAPI: { listSubmissions: vi.fn() },
}))
vi.mock('../../../stores/auth.js', () => ({
  useAuthStore: () => ({ isAdmin: false, isTeacher: true }),
}))

const { routerPush, replaceMock, route } = vi.hoisted(() => ({
  routerPush: vi.fn(), replaceMock: vi.fn(() => Promise.resolve()),
  route: { query: {}, path: '/teacher/submissions' },
}))
vi.mock('vue-router', () => ({
  useRoute: () => route,
  useRouter: () => ({ push: routerPush, replace: replaceMock }),
}))

const contextState = vi.hoisted(() => ({ offering: null, readonly: false }))
vi.mock('../../../components/submission/useSubmissionContext.js', () => ({
  offeringDisplay: (offering) => ({
    course: offering?.course_title || '', className: offering?.class_name || offering?.name || '',
    code: offering?.code || '', term: offering?.term_name || '',
  }),
  useSubmissionContext: () => ({
    state: {}, currentOffering: { get value() { return contextState.offering } }, currentTerm: { value: null },
    visibleOfferings: { value: [] }, isReadonly: { get value() { return contextState.readonly } },
    load: vi.fn(), setOffering: vi.fn(),
  }),
}))

import { experimentsAPI } from '../../../api/experiments.js'
import ExperimentSubmissionsView from '../ExperimentSubmissionsView.vue'

const LIST_RESPONSE = {
  items: [
    {
      id: 11, student_name: '张三', student_username: '20260001', course_id: 3, course_name: '机器学习实践',
      entry_id: 8, entry_name: '数据分析入门', entry_type: 'lesson', attempt_number: 1, attempt_count: 2,
      run_status: 'succeeded', submitted_at: '2026-08-07T01:54:33Z', score: null,
    },
    {
      id: 12, student_name: '李四', student_username: '20260002', course_id: 3, course_name: '机器学习实践',
      entry_id: 9, entry_name: 'Notebook 实验', entry_type: 'lesson', attempt_number: 2, attempt_count: 2,
      run_status: 'failed', submitted_at: '2026-08-06T01:54:33Z', score: 96, reviewed_by_name: '王老师', review_revision: 2,
    },
    {
      id: 13, student_name: '张三', student_username: '20260001', course_id: 3, course_name: '机器学习实践',
      entry_id: 8, entry_name: '数据分析入门', entry_type: 'lesson', attempt_number: 2, run_status: null,
      submitted_at: '2026-08-05T01:54:33Z', score: null,
    },
  ],
  total: 3, page: 1, page_size: 10,
  summary: { total: 35, pending: 18, graded: 17 },
  filter_options: {
    courses: [{ id: 3, name: '机器学习实践', code: 'ML101' }],
    entries: [{ id: 8, name: '数据分析入门', entry_type: 'lesson' }, { id: 9, name: 'Notebook 实验', entry_type: 'lesson' }],
  },
}
function mountPage() {
  return mount(ExperimentSubmissionsView, {
    global: {
      stubs: {
        AppLayout: { template: '<main><slot /></main>' },
        AppIcon: { template: '<i class="icon-stub" />' },
      },
    },
  })
}

describe('F02 实验提交队列', () => {
  beforeEach(() => {
    const pinia = createPinia()
    setActivePinia(pinia)
    vi.clearAllMocks()
    localStorage.clear(); sessionStorage.clear()
    route.query = {}
    route.path = '/teacher/submissions'
    contextState.offering = null
    contextState.readonly = false
    experimentsAPI.listSubmissions.mockResolvedValue({ data: LIST_RESPONSE })
  })
  afterEach(() => { vi.useRealTimers(); sessionStorage.clear() })

  it('默认待评分，统计显示在页签；每次尝试独立成行并显示次数、运行与首评/改分区分', async () => {
    const wrapper = mountPage()
    await flushPromises()
    expect(experimentsAPI.listSubmissions.mock.calls[0][0]).toMatchObject({ review_status: 'pending', page: 1, page_size: 10, sort: 'submitted_desc' })
    const text = wrapper.text()
    expect(text).toContain('实验提交')
    const tabs = wrapper.findAll('[role="tab"]').map((tab) => tab.text().replace(/\s+/g, ' '))
    expect(tabs).toEqual(['待评分 18', '已评分 17', '全部 35'])
    const rows = wrapper.findAll('tbody tr')
    expect(rows).toHaveLength(3)
    expect(rows[0].text()).toContain('张三')
    expect(rows[0].text()).toContain('第 1 次')
    expect(rows[0].text()).toContain('该实验共 2 次尝试')
    expect(rows[0].text()).toContain('已运行')
    expect(rows[0].text()).toContain('尚未评分')
    expect(rows[0].get('.row-action').text()).toBe('去评分')
    expect(rows[1].text()).toContain('第 2 次')
    expect(rows[1].text()).toContain('运行失败')
    expect(rows[1].text()).toContain('96.0')
    expect(rows[1].text()).toContain('修订 2')
    expect(rows[1].get('.row-action').text()).toBe('查看详情 / 改分')
    expect(rows[2].text()).toContain('第 2 次')
    expect(rows[2].text()).toContain('未记录')
    expect(wrapper.text()).toContain('待评分 3 份')
    expect(wrapper.text()).toContain('返回全部提交')
  })

  it('课程/实验/状态/搜索/排序写 URL，切换重置 page=1', async () => {
    vi.useFakeTimers()
    route.query = { page: '2' }
    const wrapper = mountPage()
    await flushPromises()
    expect(experimentsAPI.listSubmissions.mock.calls[0][0]).toMatchObject({ page: 2 })
    await wrapper.find('input[type="search"]').setValue('张三')
    await wrapper.get('select[aria-label="按课程筛选"]').setValue('3')
    await wrapper.get('select[aria-label="按实验筛选"]').setValue('lesson:8')
    await wrapper.get('select[aria-label="提交记录排序"]').setValue('submitted_asc')
    await wrapper.findAll('[role="tab"]').find((tab) => tab.text().includes('已评分')).trigger('click')
    await vi.advanceTimersByTimeAsync(300)
    await flushPromises()
    expect(experimentsAPI.listSubmissions).toHaveBeenLastCalledWith(expect.objectContaining({
      q: '张三', course_id: 3, entry_id: 8, entry_type: 'lesson', review_status: 'graded',
      sort: 'submitted_asc', page: 1, page_size: 10,
    }))
    const query = replaceMock.mock.lastCall[0].query
    expect(query).toMatchObject({ q: '张三', course_id: '3', entry_id: '8', entry_type: 'lesson', review_status: 'graded', sort: 'submitted_asc' })
    expect(query).not.toHaveProperty('page')
  })

  it('旧响应晚返回不会覆盖新搜索；输入防抖约 300ms', async () => {
    vi.useFakeTimers()
    let resolveFirst
    let resolveSecond
    experimentsAPI.listSubmissions
      .mockImplementationOnce(() => new Promise((resolve) => { resolveFirst = resolve }))
      .mockImplementationOnce(() => new Promise((resolve) => { resolveSecond = resolve }))
    const wrapper = mountPage()
    await flushPromises()
    await wrapper.find('input[type="search"]').setValue('张三')
    expect(experimentsAPI.listSubmissions).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(300)
    await flushPromises()
    expect(experimentsAPI.listSubmissions).toHaveBeenNthCalledWith(2, expect.objectContaining({ q: '张三' }))
    resolveSecond({ data: { ...LIST_RESPONSE, items: [], total: 0, summary: { total: 0, pending: 0, graded: 0 } } })
    await flushPromises()
    expect(wrapper.text()).not.toContain('李四')
    expect(wrapper.text()).toContain('没有符合条件的提交')
    resolveFirst({ data: LIST_RESPONSE })
    await flushPromises()
    expect(wrapper.text()).not.toContain('李四')
    expect(wrapper.text()).toContain('没有符合条件的提交')
  })

  it('同号实验在课时/独立实验之间切换时带 entry_type 重新查询；清除后移除来源参数', async () => {
    experimentsAPI.listSubmissions.mockResolvedValue({ data: {
      ...LIST_RESPONSE,
      filter_options: { entries: [
        { id: 8, name: '实验甲', entry_type: 'lesson' },
        { id: 8, name: '实验乙', entry_type: 'module' },
      ] },
    } })
    const wrapper = mountPage()
    await flushPromises()
    const task = wrapper.get('select[aria-label="按实验筛选"]')
    for (const [index, type] of [[1, 'lesson'], [2, 'module']]) {
      await task.setValue(task.element.options[index].value)
      await flushPromises()
      expect(experimentsAPI.listSubmissions.mock.lastCall[0]).toMatchObject({ entry_id: 8, entry_type: type, page: 1 })
    }
    await task.setValue('')
    await flushPromises()
    const params = experimentsAPI.listSubmissions.mock.lastCall[0]
    expect(params).not.toHaveProperty('entry_id')
    expect(params).not.toHaveProperty('entry_type')
  })

  it('点击待评分/已评分行分别进入详情并携带来源；URL 恢复筛选、页码与 return_to', async () => {
    route.query = { review_status: 'graded', page: '2', entry_id: '8', entry_type: 'module', course_id: '3', q: '张', return_to: '/teacher/submissions/unified?status=graded&page=2' }
    experimentsAPI.listSubmissions.mockResolvedValue({ data: { ...LIST_RESPONSE, filter_options: { entries: [{ id: 8, name: '实验乙', entry_type: 'module' }], courses: [{ id: 3, name: '机器学习实践' }] } } })
    const wrapper = mountPage()
    await flushPromises()
    expect(experimentsAPI.listSubmissions.mock.calls[0][0]).toMatchObject({
      page: 2, review_status: 'graded', entry_id: 8, entry_type: 'module', course_id: 3, q: '张',
    })
    expect(wrapper.get('select[aria-label="按实验筛选"]').element.selectedOptions[0].textContent).toContain('实验乙')

    await wrapper.findAll('.row-action')[1].trigger('click')
    expect(routerPush).toHaveBeenLastCalledWith({
      path: '/teacher/submissions/12',
      query: { return_to: expect.stringContaining('/teacher/submissions?') },
    })
    const returnTo = routerPush.mock.lastCall[0].query.return_to
    expect(returnTo).toContain('review_status=graded')
    expect(returnTo).toContain('page=2')
    expect(returnTo).toContain('entry_type=module')
    expect(returnTo).toContain(encodeURIComponent('/teacher/submissions/unified?status=graded&page=2'))

    await wrapper.findAll('button').find((b) => b.text() === '返回全部提交').trigger('click')
    expect(routerPush).toHaveBeenLastCalledWith('/teacher/submissions/unified?status=graded&page=2')
  })

  it('从实验管理深链进入时保留来源；清除筛选恢复默认待评分且清除按钮消失；切换全部写入 review_status=all', async () => {
    route.query = { entry_id: '8', entry_type: 'module' }
    experimentsAPI.listSubmissions.mockResolvedValue({ data: {
      ...LIST_RESPONSE,
      filter_options: { entries: [{ id: 8, name: '实验甲', entry_type: 'lesson' }, { id: 8, name: '实验乙', entry_type: 'module' }] },
    } })
    const wrapper = mountPage()
    await flushPromises()
    expect(experimentsAPI.listSubmissions.mock.calls[0][0]).toMatchObject({ entry_id: 8, entry_type: 'module' })
    expect(wrapper.get('select[aria-label="按实验筛选"]').element.selectedOptions[0].textContent).toContain('实验乙')
    await wrapper.findAll('button').find((button) => button.text() === '清除筛选').trigger('click')
    await flushPromises()
    const latest = experimentsAPI.listSubmissions.mock.lastCall[0]
    expect(latest).not.toHaveProperty('entry_id')
    expect(latest).not.toHaveProperty('entry_type')
    expect(latest.review_status).toBe('pending')
    expect(replaceMock.mock.lastCall[0].query).not.toHaveProperty('review_status')
    expect(wrapper.findAll('button').some((button) => button.text() === '清除筛选')).toBe(false)

    await wrapper.findAll('[role="tab"]').find((tab) => tab.text().includes('全部')).trigger('click')
    await flushPromises()
    expect(experimentsAPI.listSubmissions.mock.lastCall[0]).not.toHaveProperty('review_status')
    expect(replaceMock.mock.lastCall[0].query.review_status).toBe('all')
    wrapper.unmount()
  })

  it('旧接口未提供来源时，避免把同号选项当作指定独立实验', async () => {
    route.query = { entry_id: '8', entry_type: 'module' }
    experimentsAPI.listSubmissions.mockResolvedValue({ data: {
      ...LIST_RESPONSE,
      filter_options: { courses: [{ id: 3, name: '机器学习实践' }], entries: [{ id: 8, name: '数据分析入门' }, { id: 9, name: 'Notebook 实验' }] },
    } })
    const wrapper = mountPage()
    await flushPromises()
    const selected = wrapper.get('select[aria-label="按实验筛选"]').element.selectedOptions[0].textContent
    expect(selected).toContain('编号 8')
    expect(selected).toContain('未区分来源')
    expect(selected).not.toContain('数据分析入门')
  })

  it('空态区分待评分/筛选无结果；失败可重试；只读禁用批改并说明', async () => {
    experimentsAPI.listSubmissions.mockResolvedValueOnce({ data: { ...LIST_RESPONSE, items: [], total: 0, summary: { total: 35, pending: 0, graded: 35 } } })
    const empty = mountPage()
    await flushPromises()
    expect(empty.text()).toContain('当前没有待评分的实验提交')
    expect(empty.text()).toContain('查看全部实验提交')
    empty.unmount()

    route.query = { q: '无此人' }
    experimentsAPI.listSubmissions.mockResolvedValueOnce({ data: { ...LIST_RESPONSE, items: [], total: 0, summary: { total: 0, pending: 0, graded: 0 } } })
    const noResult = mountPage()
    await flushPromises()
    expect(noResult.text()).toContain('没有符合条件的提交')
    noResult.unmount()

    route.query = {}
    experimentsAPI.listSubmissions.mockRejectedValueOnce(new Error('network'))
    const failed = mountPage()
    await flushPromises()
    expect(failed.text()).toContain('提交记录暂时无法加载')
    experimentsAPI.listSubmissions.mockResolvedValueOnce({ data: { ...LIST_RESPONSE, read_only: true } })
    await failed.findAll('button').find((b) => b.text() === '重新加载').trigger('click')
    await flushPromises()
    expect(failed.text()).toContain('当前学期已关闭或教学班为只读')
    expect(failed.findAll('.row-action').map((button) => button.text())).toEqual(['查看', '查看', '查看'])
  })

  it('A01 当前教学班上下文显示课程与班级编码', async () => {
    contextState.offering = { id: 3, course_title: '机器学习实践', class_name: '大数据合班', code: 'DEMO-1' }
    const wrapper = mountPage()
    await flushPromises()
    expect(wrapper.text()).toContain('机器学习实践')
    expect(wrapper.text()).toContain('大数据合班')
    expect(wrapper.text()).toContain('DEMO-1')
  })
})
