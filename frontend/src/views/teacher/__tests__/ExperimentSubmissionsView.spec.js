import { beforeEach, afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

vi.mock('../../../api/experiments.js', () => ({
  experimentsAPI: { listSubmissions: vi.fn() },
}))

vi.mock('../../../stores/auth.js', () => ({
  useAuthStore: () => ({ isAdmin: false, isTeacher: true }),
}))

const { routerPush, route } = vi.hoisted(() => ({ routerPush: vi.fn(), route: { query: {}, path: '/teacher/submissions' } }))
vi.mock('vue-router', () => ({
  useRoute: () => route,
  useRouter: () => ({ push: routerPush }),
}))

import { experimentsAPI } from '../../../api/experiments.js'
import ExperimentSubmissionsView from '../ExperimentSubmissionsView.vue'

const LIST_RESPONSE = {
  items: [
    {
      id: 11,
      student_name: '张三',
      student_username: '20260001',
      course_id: 3,
      course_name: '机器学习实践',
      entry_id: 8,
      entry_name: '数据分析入门',
      entry_type: 'lesson',
      attempt_number: 1,
      submitted_at: '2026-08-07T01:54:33Z',
      score: null,
    },
    {
      id: 12,
      student_name: '李四',
      student_username: '20260002',
      course_id: 3,
      course_name: '机器学习实践',
      entry_id: 9,
      entry_name: 'Notebook 实验',
      entry_type: 'lesson',
      attempt_number: 2,
      submitted_at: '2026-08-06T01:54:33Z',
      score: 96,
    },
  ],
  total: 2,
  page: 1,
  page_size: 10,
  summary: { total: 8, pending: 3, graded: 5 },
  filter_options: {
    courses: [{ id: 3, name: '机器学习实践' }],
    entries: [{ id: 8, name: '数据分析入门' }, { id: 9, name: 'Notebook 实验' }],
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

describe('实验提交与评分列表', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
    route.query = {}
    experimentsAPI.listSubmissions.mockResolvedValue({ data: LIST_RESPONSE })
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('展示三项统计、表格状态和对应操作', async () => {
    const wrapper = mountPage()
    await flushPromises()

    const text = wrapper.text()
    expect(text).toContain('提交与评分')
    const metrics = wrapper.findAll('.submissions-strip .metric').map((m) => m.text())
    expect(metrics[0]).toContain('8')
    expect(metrics[0]).toContain('全部提交')
    expect(metrics[1]).toContain('3')
    expect(metrics[1]).toContain('待评分')
    expect(metrics[2]).toContain('5')
    expect(metrics[2]).toContain('已评分')
    expect(text).toContain('张三')
    expect(text).toContain('20260001')
    expect(text).toContain('机器学习实践')
    expect(text).toContain('去评分')
    expect(text).toContain('查看详情')
  })

  it('快速筛选时旧响应晚返回不会覆盖新结果', async () => {
    vi.useFakeTimers()
    let resolveFirst
    let resolveSecond
    experimentsAPI.listSubmissions
      .mockImplementationOnce(() => new Promise((resolve) => { resolveFirst = resolve }))
      .mockImplementationOnce(() => new Promise((resolve) => { resolveSecond = resolve }))
    const wrapper = mountPage()
    await flushPromises()

    // 输入搜索词 → 防抖后发出第二个请求（新）
    await wrapper.find('input[type="search"]').setValue('张三')
    await vi.advanceTimersByTimeAsync(300)
    await flushPromises()
    expect(experimentsAPI.listSubmissions).toHaveBeenNthCalledWith(2, expect.objectContaining({ q: '张三' }))

    // 新请求先返回：搜索后无结果
    resolveSecond({ data: { ...LIST_RESPONSE, items: [], total: 0, summary: { total: 0, pending: 0, graded: 0 } } })
    await flushPromises()
    expect(wrapper.text()).not.toContain('李四')
    expect(wrapper.text()).toContain('没有符合条件的提交')

    // 旧请求后返回全量列表——不得覆盖新结果
    resolveFirst({ data: LIST_RESPONSE })
    await flushPromises()
    expect(wrapper.text()).not.toContain('李四')
    expect(wrapper.text()).toContain('没有符合条件的提交')
  })

  it('搜索防抖并传递课程、实验、状态与排序参数', async () => {
    vi.useFakeTimers()
    const wrapper = mountPage()
    await flushPromises()

    await wrapper.find('input[type="search"]').setValue('张三')
    await wrapper.find('select[aria-label="按课程筛选"]').setValue('3')
    await wrapper.find('select[aria-label="按实验筛选"]').setValue('8')
    await wrapper.find('select[aria-label="按评分状态筛选"]').setValue('pending')
    await wrapper.find('select[aria-label="提交记录排序"]').setValue('submitted_asc')
    await vi.advanceTimersByTimeAsync(300)
    await flushPromises()

    expect(experimentsAPI.listSubmissions).toHaveBeenLastCalledWith(expect.objectContaining({
      q: '张三',
      course_id: 3,
      entry_id: 8,
      review_status: 'pending',
      sort: 'submitted_asc',
      page: 1,
      page_size: 10,
    }))
  })

  it('同号实验在不同来源间切换，即使编号相同也重新查询', async () => {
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
      expect(experimentsAPI.listSubmissions.mock.lastCall[0]).toMatchObject({
        entry_id: 8, entry_type: type, page: 1,
      })
    }
    await task.setValue('')
    await flushPromises()
    const params = experimentsAPI.listSubmissions.mock.lastCall[0]
    expect(params).not.toHaveProperty('entry_id')
    expect(params).not.toHaveProperty('entry_type')
  })

  it('点击待评分操作进入教师详情页', async () => {
    const wrapper = mountPage()
    await flushPromises()

    const action = wrapper.findAll('.row-action').find((button) => button.text() === '去评分')
    await action.trigger('click')
    expect(routerPush).toHaveBeenCalledWith('/teacher/submissions/11')
  })

  it('接口失败时显示重试状态', async () => {
    experimentsAPI.listSubmissions.mockRejectedValueOnce(new Error('network'))
    const wrapper = mountPage()
    await flushPromises()

    expect(wrapper.text()).toContain('提交记录暂时无法加载')
    expect(wrapper.text()).toContain('重新加载')
  })

  it('从实验管理深链进入，首个请求和下拉选中项均区分同号课时，清除筛选可恢复全部', async () => {
    route.query = { entry_id: '8', entry_type: 'module' }
    experimentsAPI.listSubmissions.mockResolvedValue({ data: {
      ...LIST_RESPONSE,
      filter_options: { entries: [
        { id: 8, name: '实验甲', entry_type: 'lesson' },
        { id: 8, name: '实验乙', entry_type: 'module' },
      ] },
    } })
    const wrapper = mountPage()
    await flushPromises()
    expect(experimentsAPI.listSubmissions.mock.calls[0][0]).toMatchObject({ entry_id: 8, entry_type: 'module' })
    expect(wrapper.get('select[aria-label="按实验筛选"]').element.selectedOptions[0].textContent).toContain('实验乙')
    await wrapper.findAll('button').find(button => button.text() === '清除筛选').trigger('click')
    await flushPromises()
    const latest = experimentsAPI.listSubmissions.mock.calls.at(-1)[0]
    expect(latest).not.toHaveProperty('entry_id')
    expect(latest).not.toHaveProperty('entry_type')
    wrapper.unmount()
  })

  it('旧接口未提供来源时，避免把同号选项当作指定独立实验', async () => {
    route.query = { entry_id: '8', entry_type: 'module' }
    const wrapper = mountPage()
    await flushPromises()
    const selected = wrapper.get('select[aria-label="按实验筛选"]').element.selectedOptions[0].textContent
    expect(selected).toContain('编号 8')
    expect(selected).toContain('未区分来源')
    expect(selected).not.toContain('数据分析入门')
    wrapper.unmount()
  })
})
