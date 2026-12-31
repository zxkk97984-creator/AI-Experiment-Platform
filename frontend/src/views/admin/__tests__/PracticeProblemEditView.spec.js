import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import PracticeProblemEditView from '../PracticeProblemEditView.vue'
import { clearDraftSources, useLeaveGuard } from '../../../composables/useLeaveGuard.js'

const api = vi.hoisted(() => ({
  getProblem: vi.fn(), getAiPreflight: vi.fn(), createProblem: vi.fn(),
  updateProblem: vi.fn(), publishProblem: vi.fn(), archiveProblem: vi.fn(),
}))
const router = vi.hoisted(() => ({ params: {}, replace: vi.fn(), push: vi.fn() }))
const showToast = vi.hoisted(() => vi.fn())
vi.mock('vue-router', () => ({
  useRoute: () => router,
  useRouter: () => router,
  onBeforeRouteLeave: vi.fn(),
  RouterLink: { props: ['to'], template: '<a :href="to"><slot /></a>' },
}))
vi.mock('../../../api/practice.js', () => ({ adminPracticeAPI: api }))
vi.mock('../../../stores/app.js', () => ({ useAppStore: () => ({ showToast }) }))

const encoded = {
  id: 'sum',
  input: { t: 'tuple', v: [{ t: 'list', v: [{ t: 'int', v: 2 }] }] },
  expected: { t: 'int', v: 2 }, compare: { kind: 'literal' },
}
const draft = { id: 12, title: '原题', status: 'draft', hidden_tests: [encoded] }

async function render(problem = draft) {
  router.params = problem ? { id: String(problem.id) } : {}
  api.getProblem.mockResolvedValue({ data: problem })
  const wrapper = mount(PracticeProblemEditView, {
    global: {
      stubs: {
        teleport: true,
        AppLayout: { template: '<main><slot /></main>' },
        AISetupPanel: true,
      },
    },
  })
  await flushPromises()
  return wrapper
}
const title = (wrapper) => wrapper.get('input[placeholder*="统计列表"]')
const cases = (wrapper) => wrapper.findAll('label').find((el) => el.text().includes('隐藏测试')).get('textarea')
const button = (wrapper, text) => wrapper.findAll('button').find((b) => b.text().trim() === text)
const confirm = async (wrapper) => {
  await button(wrapper.get('[role="dialog"]'), '发布').trigger('click')
  await flushPromises()
}

describe('管理员练习题编辑', () => {
  beforeEach(() => {
    clearDraftSources()
    vi.resetAllMocks()
    api.getAiPreflight.mockResolvedValue({ data: { ready: true } })
    api.createProblem.mockResolvedValue({ data: draft })
    api.updateProblem.mockImplementation((_id, partial) => Promise.resolve({ data: { ...draft, ...partial } }))
    api.publishProblem.mockResolvedValue({ data: { ...draft, status: 'published' } })
  })

  it('新题评分侧重留空使用空对象；确认前不保存，确认后按创建返回的 ID 发布', async () => {
    const wrapper = await render(null)
    await title(wrapper).setValue('新题')
    await cases(wrapper).setValue('[{"args":[[2]],"expected":2}]')
    await button(wrapper, '发布').trigger('click')
    await flushPromises()
    expect(api.createProblem).not.toHaveBeenCalled()
    await confirm(wrapper)
    expect(api.createProblem).toHaveBeenCalledWith(expect.objectContaining({ teacher_constraints: {} }))
    expect(api.publishProblem).toHaveBeenCalledWith(12)
    expect(router.replace).toHaveBeenCalledWith('/admin/practice/problems/12/edit')
  })

  it('只修改标题不回写服务端编码的判题用例，改题后按顺序保存和发布', async () => {
    const wrapper = await render()
    await title(wrapper).setValue('新题名')
    await button(wrapper, '发布').trigger('click')
    await confirm(wrapper)
    expect(api.updateProblem).toHaveBeenCalledWith(12, { title: '新题名' })
    expect(api.updateProblem.mock.invocationCallOrder[0]).toBeLessThan(api.publishProblem.mock.invocationCallOrder[0])
  })

  it('能编辑存储编码的嵌套参数和期望值，修改后只提交可编辑的写入形状', async () => {
    const wrapper = await render()
    const original = JSON.parse(cases(wrapper).element.value)
    expect(original).toEqual([{ id: 'sum', args: [[2]], expected: 2, compare: { kind: 'literal' } }])
    original[0].args[0].push(1)
    original[0].expected = 3
    await cases(wrapper).setValue(JSON.stringify(original))
    await button(wrapper, '保存').trigger('click')
    await flushPromises()
    expect(api.updateProblem).toHaveBeenCalledWith(12, { hidden_tests: original })
  })

  it('不能无损表示的历史数据保持只读，其他字段仍可保存', async () => {
    const wrapper = await render({ ...draft, hidden_tests: [{ ...encoded, expected: { t: 'bytes', v: 'AQ==' } }] })
    expect(cases(wrapper).element.readOnly).toBe(true)
    await title(wrapper).setValue('保留历史用例')
    await button(wrapper, '保存').trigger('click')
    await flushPromises()
    expect(api.updateProblem).toHaveBeenCalledWith(12, { title: '保留历史用例' })
  })

  it('非法用例不能被当作空列表清空，更不能发布旧题', async () => {
    const wrapper = await render()
    await cases(wrapper).setValue('null')
    await button(wrapper, '发布').trigger('click')
    await flushPromises()
    if (wrapper.find('[role="dialog"]').exists()) await confirm(wrapper)
    expect(api.updateProblem).not.toHaveBeenCalled()
    expect(api.publishProblem).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('JSON 数组')
    expect(cases(wrapper).element.value).toBe('null')
  })

  it('保存失败保留输入，不继续发布', async () => {
    api.updateProblem.mockRejectedValueOnce(new Error('offline'))
    const wrapper = await render()
    await title(wrapper).setValue('网络恢复后重试')
    await button(wrapper, '发布').trigger('click')
    await confirm(wrapper)
    expect(api.publishProblem).not.toHaveBeenCalled()
    expect(title(wrapper).element.value).toBe('网络恢复后重试')
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
  })

  it('已发布题目可以重新发布，未修改则不重复写题目', async () => {
    const wrapper = await render({ ...draft, status: 'published' })
    await button(wrapper, '重新发布').trigger('click')
    await confirm(wrapper)
    expect(api.updateProblem).not.toHaveBeenCalled()
    expect(api.publishProblem).toHaveBeenCalledWith(12)
  })

  it('新题已保存但发布失败时，转到已有草稿而非重复新建', async () => {
    api.publishProblem.mockRejectedValueOnce(new Error('not ready'))
    const wrapper = await render(null)
    await title(wrapper).setValue('仅保存草稿')
    await button(wrapper, '发布').trigger('click')
    await flushPromises()
    await confirm(wrapper)
    expect(api.createProblem).toHaveBeenCalledTimes(1)
    expect(api.publishProblem).toHaveBeenCalledWith(12)
    expect(router.replace).toHaveBeenCalledWith('/admin/practice/problems/12/edit')
  })

  it('只对已发布且预检成功的题显示 AI 就绪，发布后重新查询', async () => {
    const wrapper = await render()
    expect(wrapper.text()).not.toContain('AI 评分标准已就绪')
    api.getAiPreflight.mockResolvedValueOnce({ data: { ready: false, problems: [{ id: 12, missing: ['reference_solution'] }] } })
    await button(wrapper, '发布').trigger('click')
    await confirm(wrapper)
    expect(wrapper.text()).toContain('AI 评分标准未就绪')
    expect(api.getAiPreflight).toHaveBeenCalledTimes(2)
  })

  it('预检失败时不声称 AI 评分标准已就绪', async () => {
    api.getAiPreflight.mockRejectedValueOnce(new Error('offline'))
    const wrapper = await render({ ...draft, status: 'published' })
    expect(wrapper.text()).not.toContain('AI 评分标准已就绪')
    expect(title(wrapper).element.value).toBe('原题')
  })

  it('重复确认期间只建立一条草稿和一次发布', async () => {
    let resolve
    api.createProblem.mockImplementationOnce(() => new Promise((done) => { resolve = done }))
    const wrapper = await render(null)
    await title(wrapper).setValue('不要重复')
    await button(wrapper, '发布').trigger('click')
    const okBtn = button(wrapper.get('[role="dialog"]'), '发布')
    await Promise.all([okBtn.trigger('click'), okBtn.trigger('click')])
    expect(api.createProblem).toHaveBeenCalledTimes(1)
    resolve({ data: draft })
    await flushPromises()
    expect(api.publishProblem).toHaveBeenCalledTimes(1)
  })

  it('历史用例中 JSON 可表示的字典、布尔、空值和浮点数按原值呈现', async () => {
    const value = {
      t: 'dict',
      v: [[{ t: 'str', v: 'result' }, { t: 'list', v: [{ t: 'bool', v: false }, { t: 'none' }, { t: 'float', v: 1.5 }] }]],
    }
    const wrapper = await render({ ...draft, hidden_tests: [{ ...encoded, expected: value }] })
    expect(JSON.parse(cases(wrapper).element.value)[0].expected).toEqual({ result: [false, null, 1.5] })
  })

  it('已归档题目禁用发布按钮并在入口拦截发布，不提交修改', async () => {
    const wrapper = await render({ ...draft, status: 'archived' })
    const publishBtn = button(wrapper, '发布')
    expect(publishBtn.element.disabled).toBe(true)
    await publishBtn.trigger('click')
    await flushPromises()
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    expect(api.publishProblem).not.toHaveBeenCalled()
    expect(api.updateProblem).not.toHaveBeenCalled()
  })

  it('AI 评分标准未就绪只展示一次“缺少”前缀，不重复拼接', async () => {
    api.getAiPreflight.mockResolvedValue({
      data: { ready: false, problems: [{ id: 12, missing: ['active_version'] }] },
    })
    const wrapper = await render({ ...draft, status: 'published' })
    expect(wrapper.text()).toContain('AI 评分标准未就绪')
    expect(wrapper.text()).toContain('缺少已启用的评分版本')
    expect(wrapper.text()).not.toContain('缺少：')
  })

  it('未保存切换页签触发离开保护，并明确隔离公开与隐藏用例标签', async () => {
    const guard = useLeaveGuard()
    const wrapper = await render(null)
    expect(guard.hasDirtyDrafts()).toBe(false)
    expect(wrapper.text()).toContain('学生可见')
    expect(wrapper.text()).toContain('学生不可见')

    await title(wrapper).setValue('未保存草稿')
    expect(guard.hasDirtyDrafts()).toBe(true)
    const casesTab = wrapper.findAll('[role="tab"]').find((t) => t.text().includes('测试用例'))
    await casesTab.trigger('click')
    expect(guard.state.open).toBe(true)
    guard.discardAndLeave()
    await flushPromises()
    expect(casesTab.attributes('aria-selected')).toBe('true')
    wrapper.unmount()
  })
})
