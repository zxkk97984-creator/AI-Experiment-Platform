import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import PracticeAppealsView from '../PracticeAppealsView.vue'

const api = vi.hoisted(() => ({ listAppeals: vi.fn(), handleAppeal: vi.fn() }))
const showToast = vi.hoisted(() => vi.fn())
vi.mock('../../../api/practice.js', () => ({ adminPracticeAPI: api }))
vi.mock('../../../stores/app.js', () => ({ useAppStore: () => ({ showToast }) }))

const first = { id: 2, target_id: 208, problem_title: '寻找重复元素', student_name: '林书瑶', reason: '当前异议', score_before: 72, status: 'pending' }
const second = { id: 3, target_id: 209, problem_title: '矩阵转置', student_name: '赵晨曦', reason: '另一条异议', score_before: 80, status: 'pending' }
const page = (items = [first], total = items.length, meta) => ({ data: { items, total, ...(meta ? { meta } : {}) } })

const clickBtn = (wrapper, text) => wrapper.findAll('button').find((b) => b.text().trim() === text).trigger('click')
const clickTab = async (wrapper, label) => {
  const tab = wrapper.findAll('[role="tab"]').find((t) => t.text().includes(label))
  await tab.trigger('click')
  await flushPromises()
}
const selectAction = async (wrapper, label) => {
  await wrapper.get('button[aria-label="处理方式"]').trigger('click')
  const opt = wrapper.findAll('[role="option"]').find((o) => o.text().includes(label))
  await opt.trigger('click')
}
const confirmBtn = (wrapper) => wrapper.get('[role="dialog"] .ws-btn-primary')

async function render() {
  const wrapper = mount(PracticeAppealsView, {
    global: {
      stubs: {
        teleport: true,
        RouterLink: { props: ['to'], template: '<a :href="to"><slot /></a>' },
        AppLayout: { template: '<main><slot /></main>' },
      },
    },
  })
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
    await clickBtn(wrapper, '处理')
    await selectAction(wrapper, '人工改分')
    const score = wrapper.get('input[type="number"]')
    await wrapper.get('textarea').setValue('评分依据需修正')
    await score.setValue('')
    expect(confirmBtn(wrapper).element.disabled).toBe(true)
    await score.setValue('0')
    await wrapper.get('textarea').setValue('  好  ')
    expect(confirmBtn(wrapper).element.disabled).toBe(false)
    await wrapper.get('textarea').setValue('甲'.repeat(2000))
    expect(confirmBtn(wrapper).element.disabled).toBe(false)
    await wrapper.get('textarea').setValue('  重新核对评分  ')
    await confirmBtn(wrapper).trigger('click')
    await flushPromises()
    expect(api.handleAppeal).toHaveBeenCalledExactlyOnceWith(2, { action: 'adjust', score: 0, comment: '重新核对评分' })
  })

  it('所有处理方式都展示对应后果并要求非空说明，请求中不能点遮罩关闭并误操作下一条', async () => {
    const wrapper = await render()
    await clickBtn(wrapper, '处理')
    for (const [label, keyword] of [
      ['驳回申请', '已驳回'],
      ['发起重评', '重评中'],
      ['维持当前成绩', '维持原分数'],
    ]) {
      await selectAction(wrapper, label)
      expect(wrapper.get('[role="dialog"]').text()).toContain(keyword)
      await wrapper.get('textarea').setValue('   ')
      expect(confirmBtn(wrapper).element.disabled).toBe(true)
    }
    let complete
    api.handleAppeal.mockImplementationOnce(() => new Promise((resolve) => { complete = resolve }))
    await wrapper.get('textarea').setValue('处理完成')
    await Promise.all([confirmBtn(wrapper).trigger('click'), confirmBtn(wrapper).trigger('click')])
    expect(api.handleAppeal).toHaveBeenCalledTimes(1)
    await wrapper.get('.ws-drawer-backdrop').trigger('mousedown')
    expect(wrapper.find('[role="dialog"]').exists()).toBe(true)
    complete({ data: { ok: true } })
    await flushPromises()
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
  })

  it('提交失败时保留表单并停留在当前记录，切换记录时清空上一学生的意见', async () => {
    api.listAppeals.mockResolvedValue(page([first, second], 2))
    api.handleAppeal.mockRejectedValueOnce({ response: { status: 500, data: { detail: { message: '服务暂不可用' } } } })
    const wrapper = await render()

    const handleBtns = wrapper.findAll('tbody button')
    await handleBtns[0].trigger('click')
    await wrapper.get('textarea').setValue('林书瑶专属反馈')
    await confirmBtn(wrapper).trigger('click')
    await flushPromises()
    expect(wrapper.find('[role="dialog"]').exists()).toBe(true)
    expect(wrapper.get('textarea').element.value).toBe('林书瑶专属反馈')
    expect(wrapper.get('[role="dialog"]').text()).toContain('服务暂不可用')

    await clickBtn(wrapper, '取消')
    await wrapper.findAll('tbody button')[1].trigger('click')
    expect(wrapper.get('textarea').element.value).toBe('')
    expect(wrapper.get('[role="dialog"]').text()).toContain('赵晨曦')
  })

  it('队列统计异常时仍然能处理复核，并显示不可用提示', async () => {
    api.listAppeals.mockResolvedValue(page([first], 1, { queue: { available: false } }))
    const wrapper = await render()
    expect(wrapper.text()).toContain('判题队列状态暂不可用')
    await clickBtn(wrapper, '处理')
    expect(wrapper.get('textarea').exists()).toBe(true)
  })

  it('列表返回队列排队时展示练习判题队列提示', async () => {
    api.listAppeals.mockResolvedValue(page([first], 1, { queue: { queued: 3, running: 1, max_concurrent: 4 } }))
    const wrapper = await render()
    expect(wrapper.text()).toContain('练习判题队列排队 3 项')
  })

  it('额度耗尽时不阻止维持或人工改分，并提供课程成绩异议入口', async () => {
    api.listAppeals.mockResolvedValue(page([first], 1, { quota_exhausted: true }))
    const wrapper = await render()
    expect(wrapper.find('a[href="/admin/ai-grading?appeal=1"]').exists()).toBe(true)
    await clickBtn(wrapper, '处理')
    await wrapper.get('textarea').setValue('维持原分理由')
    expect(confirmBtn(wrapper).element.disabled).toBe(false)
    await selectAction(wrapper, '人工改分')
    await wrapper.get('input[type="number"]').setValue('85')
    expect(confirmBtn(wrapper).element.disabled).toBe(false)
  })

  it('能到达第 51 条异议，末页处理完成后重新读取有效页', async () => {
    api.listAppeals.mockResolvedValueOnce(page([first], 51))
      .mockResolvedValueOnce(page([{ ...first, id: 1, reason: '末页异议' }], 51))
      .mockResolvedValueOnce(page([], 50))
      .mockResolvedValueOnce(page([first], 50))
    const wrapper = await render()
    await wrapper.get('button[aria-label="下一页"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('tbody').text()).toContain('末页异议')
    await clickBtn(wrapper, '处理')
    await wrapper.get('textarea').setValue('已核对成绩')
    await confirmBtn(wrapper).trigger('click')
    await flushPromises()
    expect(api.handleAppeal).toHaveBeenCalledWith(1, expect.objectContaining({ action: 'uphold' }))
    expect(api.listAppeals.mock.calls.map(([params]) => params.page)).toEqual([1, 2, 2, 1])
    expect(wrapper.get('tbody').text()).toContain('当前异议')
  })

  it('改变筛选回到第一页，过期的上一页响应不得覆盖新状态', async () => {
    let finish
    api.listAppeals.mockResolvedValueOnce(page([first], 51))
      .mockImplementationOnce(() => new Promise((resolve) => { finish = resolve }))
      .mockResolvedValueOnce(page([{ ...first, status: 'adjusted', reason: '已改分记录' }], 1))
    const wrapper = await render()
    await wrapper.get('button[aria-label="下一页"]').trigger('click')
    await clickTab(wrapper, '已改分')
    expect(api.listAppeals.mock.lastCall[0]).toMatchObject({ page: 1, status: 'adjusted' })
    finish(page([{ ...first, reason: '迟到的第二页' }], 51))
    await flushPromises()
    expect(wrapper.get('tbody').text()).toContain('已改分记录')
    expect(wrapper.get('tbody').text()).not.toContain('迟到的第二页')
    expect(wrapper.get('tbody').find('button').exists()).toBe(false)
  })

  it('学生撤回的记录可以单独筛选，不显示可处理操作', async () => {
    const wrapper = await render()
    api.listAppeals.mockResolvedValueOnce(page([{ ...first, status: 'withdrawn' }], 1))
    await clickTab(wrapper, '已撤回')
    expect(api.listAppeals.mock.lastCall[0].status).toBe('withdrawn')
    expect(wrapper.get('tbody').find('button').exists()).toBe(false)
  })
})
