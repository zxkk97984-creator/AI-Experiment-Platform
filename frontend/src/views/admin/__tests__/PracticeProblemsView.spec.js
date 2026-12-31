// 管理员题库列表：列表渲染、发布确认、权限不足与判题队列积压提示
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createRouter, createWebHistory } from 'vue-router'
import { createPinia } from 'pinia'

const api = vi.hoisted(() => ({
  listProblems: vi.fn(),
  getProblem: vi.fn(),
  createProblem: vi.fn(),
  updateProblem: vi.fn(),
  publishProblem: vi.fn(),
  archiveProblem: vi.fn(),
  deleteProblem: vi.fn(),
  copyFromAssignment: vi.fn(),
  getSettings: vi.fn(),
  updateSettings: vi.fn(),
  getAiPreflight: vi.fn(),
  getUsage: vi.fn(),
  listAppeals: vi.fn(),
  handleAppeal: vi.fn(),
}))
const assignments = vi.hoisted(() => ({ list: vi.fn(), getQuestions: vi.fn() }))

vi.mock('../../../api/practice.js', () => ({ practiceAPI: {}, adminPracticeAPI: api }))
vi.mock('../../../api/assignments.js', () => ({ assignmentsAPI: assignments }))

import PracticeProblemsView from '../PracticeProblemsView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', component: { template: '<div />' } },
    { path: '/admin/practice/problems', component: PracticeProblemsView },
    { path: '/admin/practice/problems/new', component: { template: '<div class="new" />' } },
    { path: '/admin/practice/problems/:id/edit', component: { template: '<div class="edit" />' } },
    { path: '/admin/practice/settings', component: { template: '<div class="settings" />' } },
  ],
})

const problemRow = {
  id: 4,
  title: '统计列表中所有正数的和',
  difficulty: 'easy',
  tags: ['列表'],
  status: 'draft',
  grading_mode: 'deterministic',
  total_attempts: 0,
  distinct_solvers: 0,
}

async function mountView() {
  router.push('/admin/practice/problems')
  await router.isReady()
  return mount(PracticeProblemsView, {
    global: {
      plugins: [router, createPinia()],
      stubs: {
        teleport: true,
        AppLayout: { template: '<div class="layout"><slot /></div>' },
      },
    },
  })
}

async function triggerRowMenu(wrapper, label) {
  await wrapper.get('button[aria-label^="更多操作"]').trigger('click')
  const item = wrapper.findAll('[role="menuitem"]').find((el) => el.text().includes(label))
  await item.trigger('click')
}

async function pickSelect(wrapper, ariaLabel, optionText) {
  await wrapper.get(`button[aria-label="${ariaLabel}"]`).trigger('click')
  const opt = wrapper.findAll('[role="option"]').find((el) => el.text().includes(optionText))
  await opt.trigger('click')
  await flushPromises()
}

describe('PracticeProblemsView', () => {
  beforeEach(() => vi.resetAllMocks())

  it('渲染题库概览与题目行', async () => {
    api.listProblems.mockResolvedValue({
      data: { items: [problemRow], total: 1, summary: { total: 1, draft: 1, published: 0, archived: 0 } },
    })
    const wrapper = await mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('统计列表中所有正数的和')
    expect(wrapper.text()).toContain('草稿')
    expect(api.listProblems).toHaveBeenCalledWith(expect.objectContaining({ page: 1, page_size: 10 }))
  })

  it('空题库展示录入引导', async () => {
    api.listProblems.mockResolvedValue({ data: { items: [], total: 0, summary: {} } })
    const wrapper = await mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('题库还没有题目')
  })

  it('归档题目只能查看，不显示发布菜单', async () => {
    api.listProblems.mockResolvedValue({ data: { items: [{ ...problemRow, status: 'archived' }], total: 1 } })
    const wrapper = await mountView()
    await flushPromises()
    expect(wrapper.get('tbody').text()).toContain('查看')
    expect(wrapper.find('tbody [aria-label^="更多操作"]').exists()).toBe(false)
    expect(wrapper.find('tbody .row-more-btn').exists()).toBe(false)
  })

  it('队列不可用时不沿用旧预检值', async () => {
    api.listProblems.mockResolvedValue({ data: { items: [problemRow], total: 1, meta: { queue: { available: false } } } })
    api.getAiPreflight.mockResolvedValue({ data: { queue: { queued: 8 } } })
    const wrapper = await mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('判题队列状态暂不可用')
    expect(wrapper.text()).not.toContain('积压 8 项')
  })

  it('判题队列积压展示排队提示', async () => {
    api.listProblems.mockResolvedValue({ data: { items: [problemRow], total: 1, summary: {}, meta: { queue: { queued: 5, running: 2 } } } })
    const wrapper = await mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('判题队列积压 5 项')
  })

  it('列表 meta 缺少队列信息时回退读取 AI 预检队列', async () => {
    api.listProblems.mockResolvedValue({ data: { items: [problemRow], total: 1, summary: {} } })
    api.getAiPreflight.mockResolvedValue({ data: { ready: true, problems: [], queue: { queued: 2, running: 0, max_concurrent: 4 } } })
    const wrapper = await mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('判题队列积压 2 项')
  })

  it('权限不足时隐藏列表操作', async () => {
    api.listProblems.mockRejectedValue({ response: { status: 403, data: {} } })
    const wrapper = await mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('权限不足')
    expect(wrapper.find('table').exists()).toBe(false)
  })

  it('发布需要在确认弹窗中二次确认后才调用接口', async () => {
    api.listProblems.mockResolvedValue({ data: { items: [problemRow], total: 1, summary: {} } })
    api.publishProblem.mockResolvedValue({ data: { ...problemRow, status: 'published' } })
    const wrapper = await mountView()
    await flushPromises()
    await triggerRowMenu(wrapper, '发布')
    expect(api.publishProblem).not.toHaveBeenCalled()
    const confirmBtn = wrapper.findAll('[role="dialog"] button').find((btn) => btn.text().trim() === '确认')
    await confirmBtn.trigger('click')
    await flushPromises()
    expect(api.publishProblem).toHaveBeenCalledWith(4)
    expect(api.listProblems).toHaveBeenCalledTimes(2)
  })

  it('额度耗尽时提示 AI 生成任务需要等待额度', async () => {
    api.listProblems.mockResolvedValue({ data: { items: [problemRow], total: 1, summary: {}, meta: { quota_exhausted: true } } })
    const wrapper = await mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('今日额度已用完')
  })

  it('存在未就绪已发布题时展示待补规则与可达路径', async () => {
    api.listProblems.mockResolvedValue({ data: { items: [{ ...problemRow, status: 'published' }], total: 1, summary: {} } })
    api.getAiPreflight.mockResolvedValue({ data: { ready: false, problems: [{ id: 4, missing: ['locked_rubric'] }] } })
    const wrapper = await mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('待补规则')
    expect(wrapper.find('a[href="/admin/practice/problems/4/edit"]').exists()).toBe(true)
    expect(wrapper.find('a[href="/admin/practice/settings"]').exists()).toBe(true)
  })
})

describe('题库分页与从作业复制', () => {
  const button = (wrapper, label) => wrapper.findAll('button').find((item) => item.text().trim() === label)
  const page = (row, total) => ({ data: { items: row ? [row] : [], total } })
  async function openCopy() {
    const wrapper = await mountView()
    await flushPromises()
    await button(wrapper, '从作业复制').trigger('click')
    await flushPromises()
    return wrapper
  }

  beforeEach(() => {
    vi.resetAllMocks()
    api.listProblems.mockResolvedValue(page(problemRow, 11))
    assignments.list.mockResolvedValue({ data: { items: [{ id: 1, title: '作业甲' }, { id: 2, title: '作业乙' }], total: 2 } })
    assignments.getQuestions.mockResolvedValue({ data: { items: [{ id: 3, title: '甲题' }, { id: 4, title: '乙题' }] } })
  })

  it('从第二页搜索回第一页，过期搜索不能覆盖新结果', async () => {
    const wrapper = await mountView()
    await flushPromises()
    await wrapper.get('button[aria-label="下一页"]').trigger('click')
    await flushPromises()
    const search = wrapper.get('input[type="search"]')
    let finish
    api.listProblems.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve }))
      .mockResolvedValueOnce(page({ ...problemRow, title: '当前搜索结果' }, 1))
    await search.setValue('旧')
    await wrapper.get('form').trigger('submit')
    await search.setValue('当前')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(api.listProblems.mock.lastCall[0]).toMatchObject({ search: '当前', page: 1 })
    finish(page({ ...problemRow, title: '旧搜索结果' }, 1))
    await flushPromises()
    expect(wrapper.get('tbody').text()).toContain('当前搜索结果')
  })

  it('末页唯一草稿发布后退回有效页，避免误报没有题目', async () => {
    const wrapper = await mountView()
    await flushPromises()
    await pickSelect(wrapper, '按状态筛选', '草稿')
    await wrapper.get('button[aria-label="下一页"]').trigger('click')
    await flushPromises()
    api.listProblems.mockResolvedValueOnce(page(null, 10)).mockResolvedValueOnce(page(problemRow, 10))
    await triggerRowMenu(wrapper, '发布')
    await button(wrapper.get('[role="dialog"]'), '确认').trigger('click')
    await flushPromises()
    expect(api.listProblems.mock.calls.slice(-2).map(([params]) => params.page)).toEqual([2, 1])
    expect(wrapper.get('tbody').text()).toContain(problemRow.title)
  })

  it('第 51 份作业可以继续加载，切换题目不再沿用第一题的自动标题', async () => {
    const rows = Array.from({ length: 50 }, (_, i) => ({ id: i + 1, title: `作业${i}` }))
    assignments.list.mockResolvedValueOnce({ data: { items: rows, total: 51 } })
      .mockResolvedValueOnce(page({ id: 51, title: '最后一份作业' }, 51))
    api.copyFromAssignment.mockResolvedValue({ data: {} })
    const wrapper = await openCopy()
    await button(wrapper, '加载更多作业').trigger('click')
    await flushPromises()
    expect(assignments.list).toHaveBeenLastCalledWith({ page: 2, page_size: 50 })
    await pickSelect(wrapper, '选择作业', '最后一份作业')
    await pickSelect(wrapper, '选择题目', '甲题')
    await pickSelect(wrapper, '选择题目', '乙题')
    await button(wrapper, '复制为草稿').trigger('click')
    expect(api.copyFromAssignment.mock.lastCall[0]).toMatchObject({ assignment_id: 51, question_id: 4 })
    expect(api.copyFromAssignment.mock.lastCall[0].title || '乙题').toBe('乙题')
  })

  it('切换作业清空旧选中题且旧请求不能覆盖当前题目，复制中不能关闭弹窗或重复提交', async () => {
    let firstReq, complete
    assignments.getQuestions.mockResolvedValueOnce(page({ id: 9, title: '旧作业的题' }, 1))
      .mockImplementationOnce(() => new Promise((resolve) => { firstReq = resolve }))
      .mockResolvedValueOnce(page({ id: 4, title: '乙作业的题目' }, 1))
    api.copyFromAssignment.mockImplementationOnce(() => new Promise((resolve) => { complete = resolve }))
    const wrapper = await openCopy()

    await pickSelect(wrapper, '选择作业', '作业甲')
    await pickSelect(wrapper, '选择题目', '旧作业的题')
    expect(button(wrapper, '复制为草稿').element.disabled).toBe(false)

    // 切换作业立即清空旧题目，提交按钮重新禁用
    await pickSelect(wrapper, '选择作业', '作业乙')
    expect(button(wrapper, '复制为草稿').element.disabled).toBe(true)

    await pickSelect(wrapper, '选择作业', '作业甲')
    firstReq(page({ id: 3, title: '滞后的题目' }, 1))
    await flushPromises()
    await wrapper.get('button[aria-label="选择题目"]').trigger('click')
    expect(wrapper.get('[role="listbox"]').text()).toContain('乙作业的题目')
    expect(wrapper.get('[role="listbox"]').text()).not.toContain('滞后的题目')
    await wrapper.findAll('[role="option"]').find((o) => o.text().includes('乙作业的题目')).trigger('click')

    await wrapper.get('input[placeholder="留空则使用原题目标题"]').setValue('  定制标题  ')
    const submit = button(wrapper, '复制为草稿')
    await Promise.all([submit.trigger('click'), submit.trigger('click')])
    await wrapper.get('.ws-dialog-backdrop').trigger('mousedown')
    expect(wrapper.find('[role="dialog"]').exists()).toBe(true)
    expect(api.copyFromAssignment).toHaveBeenCalledExactlyOnceWith({ assignment_id: 1, question_id: 4, title: '定制标题' })
    complete({ data: {} })
    await flushPromises()
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
  })

  it('复制成功后先关闭弹窗，再按新题 ID 跳转到编辑页', async () => {
    api.copyFromAssignment.mockResolvedValue({ data: { id: 77 } })
    const wrapper = await openCopy()
    await pickSelect(wrapper, '选择作业', '作业甲')
    await pickSelect(wrapper, '选择题目', '甲题')
    await button(wrapper, '复制为草稿').trigger('click')
    await flushPromises()
    expect(api.copyFromAssignment.mock.lastCall[0]).toMatchObject({ assignment_id: 1, question_id: 3 })
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    expect(router.currentRoute.value.path).toBe('/admin/practice/problems/77/edit')
    wrapper.unmount()
  })
})
