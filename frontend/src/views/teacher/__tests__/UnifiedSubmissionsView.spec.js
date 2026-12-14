import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const routerState = vi.hoisted(() => ({ push: vi.fn(), query: {} }))
vi.mock('vue-router', () => ({
  useRoute: () => ({ query: routerState.query }),
  useRouter: () => ({ push: routerState.push }),
}))

const unifiedMock = vi.hoisted(() => ({ unified: vi.fn(), options: vi.fn() }))
vi.mock('../../../api/submissions.js', () => ({ submissionsAPI: unifiedMock }))

import UnifiedSubmissionsView from '../UnifiedSubmissionsView.vue'

const response = {
  items: [
    {
      kind: 'assignment', id: 11, student_name: '陈雨桐', student_no: '2026011203',
      entry_title: '特征工程 · 题一', course_title: '机器学习基础',
      status: 'pending_grading', status_tone: 'warning',
      tests_passed: null, tests_total: null, ai_score: null, score: null,
      submitted_at: '2026-08-14T18:32:00Z', route: '/teacher/judge-submissions/11',
    },
  ],
  page: 1,
  page_size: 10,
  total: 1,
  summary: { total: 1, pending: 1, graded: 0, review: 0, failed: 0 },
}

const optionsResponse = {
  courses: [{ id: 7, name: '机器学习基础', kind: 'course' }],
  entries: [{ id: 11, name: '特征工程 · 题一', kind: 'assignment' }],
}

function mountView() {
  const pinia = createPinia()
  setActivePinia(pinia)
  return mount(UnifiedSubmissionsView, {
    global: {
      plugins: [pinia],
      stubs: { AppLayout: { template: '<main><slot /></main>' } },
    },
  })
}

beforeEach(() => {
  vi.clearAllMocks()
  routerState.query = {}
  unifiedMock.unified.mockResolvedValue({ data: response })
  unifiedMock.options.mockResolvedValue({ data: optionsResponse })
})

describe('统一提交中心 UnifiedSubmissionsView', () => {
  it('挂载时加载统一提交列表', async () => {
    mountView()
    await flushPromises()
    expect(unifiedMock.unified).toHaveBeenCalledTimes(1)
    expect(unifiedMock.unified.mock.calls[0][0].kind).toBe('all')
  })

  it('展示学生、任务与状态徽标', async () => {
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('陈雨桐')
    expect(wrapper.text()).toContain('2026011203')
    expect(wrapper.text()).toContain('特征工程 · 题一')
    expect(wrapper.text()).toContain('待评分')
  })

  it('点击行跳转到详情路由', async () => {
    const wrapper = mountView()
    await flushPromises()
    await wrapper.get('tbody tr').trigger('click')
    expect(routerState.push).toHaveBeenCalledWith('/teacher/judge-submissions/11')
  })

  it('同号作业、考试、课时和独立实验按来源精确筛选，切换类型清掉旧任务', async () => {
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
    const select = async name => {
      const option = Array.from(task.element.options).find(o => o.text.includes(name))
      await task.setValue(option.value)
      await flushPromises()
    }
    const params = () => unifiedMock.unified.mock.lastCall[0]
    await select('考试乙')
    expect(params()).toMatchObject({ kind: 'exam', entry_id: 1 })
    expect(params()).not.toHaveProperty('entry_type')
    expect(kind.element.value).toBe('exam')
    expect(task.text()).not.toContain('作业甲')

    await kind.setValue('assignment')
    await flushPromises()
    expect(params()).not.toHaveProperty('entry_id')
    await select('作业甲')
    expect(params()).toMatchObject({ kind: 'assignment', entry_id: 1 })
    await kind.setValue('experiment')
    await flushPromises()
    await select('课时丙')
    expect(params()).toMatchObject({ kind: 'experiment', entry_id: 1, entry_type: 'lesson' })
    await select('模块丁')
    expect(params()).toMatchObject({ kind: 'experiment', entry_id: 1, entry_type: 'module' })
    await task.setValue('')
    await flushPromises()
    expect(params()).not.toHaveProperty('entry_type')
    expect(params()).not.toHaveProperty('entry_id')
  })

  it('深链保留数字筛选语义，不把未指定来源的编号冒充同号作业', async () => {
    routerState.query = { entry_id: '11' }
    const wrapper = mountView()
    await flushPromises()
    expect(unifiedMock.unified.mock.lastCall[0]).toMatchObject({ kind: 'all', entry_id: 11 })
    const task = wrapper.get('select[aria-label="按任务筛选"]')
    expect(task.element.selectedOptions[0].text).toContain('编号 11')
    expect(task.element.selectedOptions[0].text).not.toContain('特征工程')
  })

  it('只指定实验来源与编号的深链也按实验查询', async () => {
    routerState.query = { entry_type: 'module', entry_id: '11' }
    mountView()
    await flushPromises()
    expect(unifiedMock.unified.mock.lastCall[0]).toMatchObject({ kind: 'experiment', entry_id: 11, entry_type: 'module' })
  })

  it('旧接口缺少实验来源时合并同号选项，不猜测来源', async () => {
    unifiedMock.options.mockResolvedValue({ data: { entries: [
      { id: 4, kind: 'experiment', name: '甲' },
      { id: 4, kind: 'experiment', name: '乙' },
    ] } })
    const wrapper = mountView()
    await flushPromises()
    const task = wrapper.get('select[aria-label="按任务筛选"]')
    expect(task.element.options).toHaveLength(2)
    expect(task.element.options[1].text).toContain('甲 / 乙')
    await task.setValue(task.element.options[1].value)
    await flushPromises()
    const params = unifiedMock.unified.mock.lastCall[0]
    expect(params).toMatchObject({ kind: 'experiment', entry_id: 4 })
    expect(params).not.toHaveProperty('entry_type')
  })

  it('筛选选项独立加载一次，翻页不重复请求', async () => {
    unifiedMock.unified.mockResolvedValue({ data: { ...response, total: 11 } })
    const wrapper = mountView()
    await flushPromises()
    expect(unifiedMock.options).toHaveBeenCalledTimes(1)

    await wrapper.get('button[aria-label="下一页"]').trigger('click')
    await flushPromises()
    expect(unifiedMock.unified).toHaveBeenCalledTimes(2)
    expect(unifiedMock.options).toHaveBeenCalledTimes(1)
  })
})

it('统一列表显示 59.99 原分，保留两位的 AI 参考分和既有整数格式', async () => {
  unifiedMock.unified.mockResolvedValue({
    data: { ...response, total: 3, items: [
      { ...response.items[0], score: 59.99, ai_score: 89, status: 'graded' },
      { ...response.items[0], id: 12, ai_score: 59.99, score: null },
      { ...response.items[0], id: 13, score: 60 },
    ] },
  })
  const wrapper = mountView()
  await flushPromises()
  expect(wrapper.findAll('.score-cell').map(cell => cell.text())).toEqual(['59.99', 'AI 59.99', '60.0'])
  wrapper.unmount()
})

it('有最终分时优先展示，未定分时标注 AI 参考分', async () => {
  unifiedMock.unified.mockResolvedValue({
    data: { ...response, total: 2, items: [
      { ...response.items[0], ai_score: 80, score: 0, status: 'graded' },
      { ...response.items[0], id: 12, ai_score: 71, score: null },
    ] },
  })
  const wrapper = mountView()
  await flushPromises()
  expect(wrapper.findAll('.score-cell').map(cell => cell.text())).toEqual(['0.0', 'AI 71.0'])
})
