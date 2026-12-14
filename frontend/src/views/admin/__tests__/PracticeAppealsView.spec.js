import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import PracticeAppealsView from '../PracticeAppealsView.vue'

const api = vi.hoisted(() => ({ listAppeals: vi.fn(), handleAppeal: vi.fn() }))
const showToast = vi.hoisted(() => vi.fn())
vi.mock('../../../api/practice.js', () => ({ adminPracticeAPI: api }))
vi.mock('../../../stores/app.js', () => ({ useAppStore: () => ({ showToast }) }))

const first = { id: 2, reason: '当前异议', score_before: 72, status: 'pending' }
const page = (item = first, total = 1) => ({ data: { items: item ? [item] : [], total } })
const click = (wrapper, text) => wrapper.findAll('button').find(b => b.text() === text).trigger('click')
const confirm = wrapper => wrapper.get('[role="dialog"] .btn-primary')
const filter = wrapper => wrapper.get('select[aria-label="按状态筛选"]')
async function render() {
  const wrapper = mount(PracticeAppealsView, { global: {
    stubs: { AppLayout: { template: '<main><slot /></main>' } },
  } })
  await flushPromises()
  return wrapper
}

describe('管理员练习复核', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    api.listAppeals.mockResolvedValue(page())
    api.handleAppeal.mockResolvedValue({ data: { ok: true } })
  })

  it('清空成绩不能提交，明确填写 0 才能改成零分，说明符合服务端长度', async () => {
    const wrapper = await render()
    await click(wrapper, '处理')
    await wrapper.get('select[aria-label="处理方式"]').setValue('adjust')
    const score = wrapper.get('input[type="number"]')
    await wrapper.get('textarea').setValue('评分依据需修正')
    await score.setValue('')
    expect(confirm(wrapper).element.disabled).toBe(true)
    await score.setValue('0')
    await wrapper.get('textarea').setValue('  好  ')
    expect(confirm(wrapper).element.disabled).toBe(false)
    await wrapper.get('textarea').setValue('甲'.repeat(2000))
    expect(confirm(wrapper).element.disabled).toBe(false)
    await wrapper.get('textarea').setValue('  重新核对评分  ')
    await confirm(wrapper).trigger('click')
    await flushPromises()
    expect(api.handleAppeal).toHaveBeenCalledExactlyOnceWith(2, { action: 'adjust', score: 0, comment: '重新核对评分' })
  })

  it('所有处理方式都要求非空说明，请求中不能点遮罩关闭并误操作下一条', async () => {
    const wrapper = await render()
    await click(wrapper, '处理')
    for (const action of ['reject', 'regrade', 'uphold']) {
      await wrapper.get('select[aria-label="处理方式"]').setValue(action)
      await wrapper.get('textarea').setValue('   ')
      expect(confirm(wrapper).element.disabled).toBe(true)
    }
    let complete
    api.handleAppeal.mockImplementationOnce(() => new Promise(resolve => { complete = resolve }))
    await wrapper.get('textarea').setValue('处理完成')
    await confirm(wrapper).trigger('click')
    await wrapper.get('.modal-backdrop').trigger('click')
    expect(wrapper.find('[role="dialog"]').exists()).toBe(true)
    complete({ data: { ok: true } })
    await flushPromises()
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
  })

  it('能到达第 51 条异议，末页处理完成后重新读取有效页', async () => {
    api.listAppeals.mockResolvedValueOnce(page(first, 51))
      .mockResolvedValueOnce(page({ ...first, id: 1, reason: '末页异议' }, 51))
      .mockResolvedValueOnce(page(null, 50))
      .mockResolvedValueOnce(page(first, 50))
    const wrapper = await render()
    await wrapper.get('button[aria-label="下一页"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('tbody').text()).toContain('末页异议')
    await click(wrapper, '处理')
    await wrapper.get('textarea').setValue('已核对成绩')
    await confirm(wrapper).trigger('click')
    await flushPromises()
    expect(api.handleAppeal).toHaveBeenCalledWith(1, expect.objectContaining({ action: 'uphold' }))
    expect(api.listAppeals.mock.calls.map(([params]) => params.page)).toEqual([1, 2, 2, 1])
    expect(wrapper.get('tbody').text()).toContain('当前异议')
  })

  it('改变筛选回到第一页，过期的上一页响应不得覆盖新状态', async () => {
    let finish
    api.listAppeals.mockResolvedValueOnce(page(first, 51))
      .mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
      .mockResolvedValueOnce(page({ ...first, status: 'adjusted', reason: '已改分记录' }))
    const wrapper = await render()
    await wrapper.get('button[aria-label="下一页"]').trigger('click')
    await filter(wrapper).setValue('adjusted')
    await flushPromises()
    expect(api.listAppeals.mock.lastCall[0]).toMatchObject({ page: 1, status: 'adjusted' })
    finish(page({ ...first, reason: '迟到的第二页' }, 51))
    await flushPromises()
    expect(wrapper.get('tbody').text()).toContain('已改分记录')
    expect(wrapper.get('tbody').text()).not.toContain('迟到的第二页')
    expect(wrapper.get('tbody').find('button').exists()).toBe(false)
  })

  it('学生撤回的记录可以单独筛选，不显示可处理操作', async () => {
    const wrapper = await render()
    api.listAppeals.mockResolvedValueOnce(page({ ...first, status: 'withdrawn' }))
    await filter(wrapper).setValue('withdrawn')
    await flushPromises()
    expect(api.listAppeals.mock.lastCall[0].status).toBe('withdrawn')
    expect(wrapper.get('tbody').find('button').exists()).toBe(false)
  })
})
