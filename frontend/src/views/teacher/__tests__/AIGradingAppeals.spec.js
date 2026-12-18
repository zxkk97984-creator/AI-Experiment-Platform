import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'

const routeState = vi.hoisted(() => ({ query: { appeal: '1' }, path: '/teacher/ai-grading', params: {} }))
const { pushMock, replaceMock } = vi.hoisted(() => ({ pushMock: vi.fn(), replaceMock: vi.fn(() => Promise.resolve()) }))
vi.mock('vue-router', () => ({ useRoute: () => routeState, useRouter: () => ({ push: pushMock, replace: replaceMock }) }))
vi.mock('../../../stores/auth.js', () => ({ useAuthStore: () => ({ isAdmin: false }) }))
vi.mock('../../../api/aiGrading.js', () => ({
  aiGradingAPI: { listGrades: vi.fn(async () => ({ data: { items: [], total: 0 } })) },
}))
vi.mock('../../../api/appeals.js', () => ({ appealsAPI: { list: vi.fn(), handle: vi.fn() } }))

import { appealsAPI } from '../../../api/appeals.js'
import { aiGradingAPI } from '../../../api/aiGrading.js'
import AIGradingReviewView from '../AIGradingReviewView.vue'

enableAutoUnmount(afterEach)

function response(status = 'pending', id = 1, total = 1, { revision = 4, counts = null, items = null } = {}) {
  const item = {
    id, target_kind: 'submission', target_id: id, status, reason: '申请 ' + id,
    score_before: 73, score_max: 100, result_revision_snapshot: revision,
    student_name: '学生 ' + id, student_no: '2026' + id,
  }
  const computedCounts = counts || {
    pending: status === 'pending' ? total : 0,
    regrading: status === 'regrading' ? total : 0,
    processed: ['adjusted', 'upheld', 'rejected'].includes(status) ? total : 0,
    withdrawn: status === 'withdrawn' ? total : 0,
    all: total,
  }
  return { data: { items: items || [item], total, status_counts: computedCounts } }
}

async function mountView() {
  const wrapper = mount(AIGradingReviewView, {
    global: {
      stubs: {
        AppLayout: { template: '<div><slot /></div>' }, RouterLink: true, AppIcon: true, Teleport: true,
      },
    },
  })
  await flushPromises()
  return wrapper
}
function clickAction(wrapper, name) {
  return wrapper.findAll('tbody button').find((button) => button.text() === name).trigger('click')
}

describe('F09 教师成绩异议', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    routeState.query = { appeal: '1' }
    localStorage.clear()
    appealsAPI.list.mockResolvedValue(response())
    appealsAPI.handle.mockResolvedValue({ data: { ok: true } })
    aiGradingAPI.listGrades.mockResolvedValue({ data: { items: [], total: 0 } })
  })

  it('appeal=1 激活异议视图，按 status_group=pending 分页加载；页签写 URL 并切到重评中/已处理', async () => {
    appealsAPI.list
      .mockResolvedValueOnce(response('pending', 1, 1))
      .mockResolvedValueOnce(response('regrading', 33, 1))
      .mockResolvedValueOnce(response('adjusted', 44, 1, { counts: { pending: 0, regrading: 0, processed: 1, withdrawn: 0, all: 1 } }))
    const wrapper = await mountView()
    expect(aiGradingAPI.listGrades).not.toHaveBeenCalled()
    expect(appealsAPI.list.mock.calls[0][0]).toEqual({ page: 1, page_size: 20, status_group: 'pending' })
    expect(wrapper.text()).toContain('成绩异议')
    const tabs = wrapper.findAll('[role="tab"]').map((tab) => tab.text())
    expect(tabs).toEqual(['待处理', '重评中', '已处理', '已撤回'])
    expect(wrapper.get('tbody').text()).toContain('申请 1')
    expect(wrapper.findAll('tbody button').map((b) => b.text())).toEqual(['维持', '改分', '重评'])

    await wrapper.findAll('[role="tab"]').find((tab) => tab.text() === '重评中').trigger('click')
    await flushPromises()
    expect(appealsAPI.list).toHaveBeenLastCalledWith({ page: 1, page_size: 20, status_group: 'regrading' })
    expect(replaceMock).toHaveBeenLastCalledWith({ path: '/teacher/ai-grading', query: { appeal: '1', appeal_group: 'regrading' } })
    expect(wrapper.get('tbody').text()).toContain('申请 33')
    expect(wrapper.text()).toContain('重评进行中，完成前不可提前关闭或处理')

    await wrapper.findAll('[role="tab"]').find((tab) => tab.text() === '已处理').trigger('click')
    await flushPromises()
    expect(appealsAPI.list).toHaveBeenLastCalledWith({ page: 1, page_size: 20, status_group: 'processed' })
    expect(wrapper.get('tbody').text()).toContain('申请 44')
    expect(wrapper.find('tbody button').exists()).toBe(false)
  })

  it('无记录与筛选无结果分开：无记录给“当前没有待处理异议”并直达已处理；类型筛选无结果显示清除筛选', async () => {
    appealsAPI.list.mockResolvedValueOnce({
      data: { items: [], total: 0, status_counts: { pending: 0, regrading: 0, processed: 0, withdrawn: 0, all: 0 } },
    })
    const empty = await mountView()
    expect(empty.text()).toContain('当前没有待处理异议')
    expect(empty.text()).toContain('暂无任何成绩异议记录')
    await empty.findAll('button').find((button) => button.text() === '查看已处理记录').trigger('click')
    await flushPromises()
    expect(appealsAPI.list).toHaveBeenLastCalledWith({ page: 1, page_size: 20, status_group: 'processed' })
    expect(replaceMock).toHaveBeenLastCalledWith({ path: '/teacher/ai-grading', query: { appeal: '1', appeal_group: 'processed' } })
    empty.unmount()

    routeState.query = { appeal: '1' }
    appealsAPI.list
      .mockResolvedValueOnce(response('pending', 1, 1))
      .mockResolvedValueOnce({ data: { items: [], total: 0, status_counts: { pending: 0, regrading: 0, processed: 0, withdrawn: 0, all: 0 } } })
    const filtered = await mountView()
    await filtered.get('select[aria-label="异议类型"]').setValue('exam_answer')
    await flushPromises()
    expect(appealsAPI.list).toHaveBeenLastCalledWith({ page: 1, page_size: 20, status_group: 'pending', kind: 'exam_answer' })
    expect(filtered.text()).toContain('当前筛选下没有符合条件的异议')
    expect(filtered.findAll('button').some((button) => button.text() === '清除筛选')).toBe(true)
  })

  it('有记录但当前页签为空时说明该状态为空，不误称无任何异议', async () => {
    appealsAPI.list
      .mockResolvedValueOnce(response('pending', 1, 3, { counts: { pending: 3, regrading: 0, processed: 0, withdrawn: 0, all: 3 } }))
      .mockResolvedValueOnce({ data: { items: [], total: 0, status_counts: { pending: 3, regrading: 0, processed: 0, withdrawn: 0, all: 3 } } })
    const wrapper = await mountView()
    await wrapper.findAll('[role="tab"]').find((tab) => tab.text() === '重评中').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('当前没有重评中的异议')
    expect(wrapper.text()).toContain('重评完成前会保留在这里')
    expect(wrapper.text()).not.toContain('暂无任何成绩异议记录')
  })

  it('加载失败可重试，区别于无异议/无结果', async () => {
    appealsAPI.list.mockRejectedValueOnce(new Error('网络中断')).mockResolvedValueOnce(response('pending', 1, 1))
    const wrapper = await mountView()
    expect(wrapper.text()).toContain('成绩异议加载失败')
    expect(wrapper.text()).toContain('网络中断')
    await wrapper.findAll('button').find((button) => button.text() === '重新加载').trigger('click')
    await flushPromises()
    expect(wrapper.get('tbody').text()).toContain('申请 1')
  })

  it('改分先输入数字再清空不等于零分；显式输入 0 可提交并携带申请时修订号', async () => {
    const wrapper = await mountView()
    await clickAction(wrapper, '改分')
    const dialog = wrapper.get('[role="dialog"]')
    expect(dialog.text()).toContain('改分成绩异议 #1')
    const score = dialog.get('input[type="number"]')
    await dialog.get('textarea').setValue('已按标准复核')
    await score.setValue('73')
    await score.setValue('')
    await dialog.get('.btn-primary').trigger('click')
    await flushPromises()
    expect(appealsAPI.handle).not.toHaveBeenCalled()
    expect(wrapper.get('[role="dialog"] [role="alert"]').text()).toContain('请填写')
    await wrapper.get('[role="dialog"] input[type="number"]').setValue('0')
    await wrapper.get('[role="dialog"] .btn-primary').trigger('click')
    await flushPromises()
    expect(appealsAPI.handle).toHaveBeenCalledExactlyOnceWith(1, { action: 'adjust', score: 0, comment: '已按标准复核', expected_result_revision: 4 })
  })

  it('重评中的记录不能提前关闭：按钮禁用并说明原因，不能打开处理弹窗；终态无处理入口', async () => {
    appealsAPI.list.mockResolvedValue(response('regrading', 7))
    const wrapper = await mountView()
    const buttons = wrapper.findAll('tbody button')
    expect(buttons.map((button) => button.text())).toEqual(['维持', '改分', '重评中'])
    expect(buttons.every((button) => button.attributes('disabled') !== undefined)).toBe(true)
    expect(wrapper.text()).toContain('重评进行中，完成前不可提前关闭或处理')
    await buttons[0].trigger('click')
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    wrapper.unmount()

    routeState.query = { appeal: '1' }
    for (const status of ['adjusted', 'upheld', 'rejected', 'withdrawn']) {
      appealsAPI.list.mockResolvedValueOnce(response(status, 9))
      const terminal = await mountView()
      expect(terminal.get('tbody').text()).toContain('申请 9')
      expect(terminal.find('tbody button').exists()).toBe(false)
      terminal.unmount()
      routeState.query = { appeal: '1' }
    }
  })

  it('分页与服务端 status_group 隔离；处理末页唯一异议后自动回到有效页', async () => {
    appealsAPI.list
      .mockResolvedValueOnce(response('pending', 1, 21))
      .mockResolvedValueOnce(response('pending', 21, 21))
      .mockResolvedValueOnce({ data: { items: [], total: 20, status_counts: { pending: 20, regrading: 0, processed: 0, withdrawn: 0, all: 20 } } })
      .mockResolvedValueOnce(response('pending', 1, 20))
    const wrapper = await mountView()
    await wrapper.get('[aria-label="成绩异议分页"] [aria-label="下一页"]').trigger('click')
    await flushPromises()
    expect(appealsAPI.list).toHaveBeenLastCalledWith({ page: 2, page_size: 20, status_group: 'pending' })
    expect(wrapper.get('tbody').text()).toContain('申请 21')
    await clickAction(wrapper, '维持')
    await wrapper.get('[role="dialog"] textarea').setValue('已复核，维持原分')
    await wrapper.get('[role="dialog"] .btn-primary').trigger('click')
    await flushPromises()
    expect(appealsAPI.handle).toHaveBeenCalledExactlyOnceWith(21, { action: 'uphold', comment: '已复核，维持原分', expected_result_revision: 4 })
    expect(appealsAPI.list.mock.calls.map(([params]) => params.page)).toEqual([1, 2, 2, 1])
    expect(appealsAPI.list.mock.calls.every(([params]) => params.status_group === 'pending')).toBe(true)
    expect(wrapper.get('tbody').text()).toContain('申请 1')
    expect(replaceMock.mock.lastCall[0].query).not.toHaveProperty('appeal_page')
  })

  it('重评中/并发更新 409 错误在处理弹窗解释，不提前关闭异议', async () => {
    appealsAPI.handle.mockRejectedValueOnce({ response: { status: 409, data: { detail: { code: 'APPEAL_REGRADING' } } } })
    const wrapper = await mountView()
    await clickAction(wrapper, '维持')
    await wrapper.get('[role="dialog"] textarea').setValue('尝试提前关闭')
    await wrapper.get('[role="dialog"] .btn-primary').trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="dialog"] [role="alert"]').text()).toContain('重评仍在进行')
    expect(wrapper.find('[role="dialog"]').exists()).toBe(true)
    appealsAPI.handle.mockRejectedValueOnce({ response: { status: 409, data: { detail: { code: 'APPEAL_RESULT_CHANGED' } } } })
    await wrapper.get('[role="dialog"] .btn-primary').trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="dialog"] [role="alert"]').text()).toContain('评分结果已更新')
  })

  it('切回 AI 复核移除 appeal=1 并加载默认需复核列表', async () => {
    const wrapper = await mountView()
    await wrapper.findAll('button').find((button) => button.text() === '返回 AI 复核').trigger('click')
    await flushPromises()
    expect(replaceMock).toHaveBeenLastCalledWith({ path: '/teacher/ai-grading', query: { status: 'review_required' } })
    expect(aiGradingAPI.listGrades).toHaveBeenCalled()
  })
})
