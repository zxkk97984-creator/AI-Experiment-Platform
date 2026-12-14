import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { appealsAPI } from '../../../api/appeals.js'
import AIGradingReviewView from '../AIGradingReviewView.vue'

vi.mock('vue-router', () => ({ useRoute: () => ({ query: { appeal: '1' } }) }))
vi.mock('../../../stores/auth.js', () => ({ useAuthStore: () => ({ isAdmin: false }) }))
vi.mock('../../../api/aiGrading.js', () => ({
  aiGradingAPI: { listGrades: vi.fn(async () => ({ data: { items: [], total: 0 } })) },
}))
vi.mock('../../../api/appeals.js', () => ({
  appealsAPI: { list: vi.fn(), handle: vi.fn() },
}))

enableAutoUnmount(afterEach)

function response(status = 'pending', id = 1, total = 1) {
  const item = { id, target_kind: 'submission', target_id: id, status, reason: '申请 ' + id, score_before: 73, score_max: 100 }
  return { data: { items: [item], total } }
}

async function mountView() {
  const wrapper = mount(AIGradingReviewView, {
    global: { stubs: { AppLayout: { template: '<div><slot /></div>' }, RouterLink: true } },
  })
  await flushPromises()
  return wrapper
}

function clickAction(wrapper, name) {
  return wrapper.findAll('tbody button').find(button => button.text() === name).trigger('click')
}

describe('教师成绩异议', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    appealsAPI.list.mockResolvedValue(response())
    appealsAPI.handle.mockResolvedValue({ data: { ok: true } })
  })

  it('改分先输入数字再清空不等于零分；显式输入 0 可以提交', async () => {
    const wrapper = await mountView()
    await clickAction(wrapper, '改分')
    const dialog = wrapper.get('[role="dialog"]')
    const score = dialog.get('input[type="number"]')
    await dialog.get('textarea').setValue('已按标准复核')
    await score.setValue('73')
    await score.setValue('')
    await dialog.get('.btn-primary').trigger('click')
    await flushPromises()
    expect(appealsAPI.handle).not.toHaveBeenCalled()
    expect(dialog.get('[role="alert"]').text()).toContain('请填写')
    await score.setValue('0')
    await dialog.get('.btn-primary').trigger('click')
    await flushPromises()
    expect(appealsAPI.handle).toHaveBeenCalledExactlyOnceWith(1, { action: 'adjust', score: 0, comment: '已按标准复核' })
  })

  it.each(['adjusted', 'upheld', 'rejected', 'withdrawn'])('终态 %s 不再给出处理入口', async status => {
    appealsAPI.list.mockResolvedValue(response(status))
    const wrapper = await mountView()
    expect(wrapper.get('tbody').text()).toContain('申请 1')
    expect(wrapper.find('tbody button').exists()).toBe(false)
  })

  it('分页和筛选相互隔离，切换状态后回到第一页，重评中的记录仍可处理', async () => {
    appealsAPI.list
      .mockResolvedValueOnce(response('pending', 1, 21))
      .mockResolvedValueOnce(response('pending', 21, 21))
      .mockResolvedValueOnce(response('regrading', 33))
    const wrapper = await mountView()
    await wrapper.get('[aria-label="成绩异议分页"] [aria-label="下一页"]').trigger('click')
    await flushPromises()
    expect(appealsAPI.list).toHaveBeenLastCalledWith({ page: 2, page_size: 20, status: 'pending' })
    expect(wrapper.get('tbody').text()).toContain('申请 21')
    await wrapper.get('select[aria-label="异议状态"]').setValue('regrading')
    await flushPromises()
    expect(appealsAPI.list).toHaveBeenLastCalledWith({ page: 1, page_size: 20, status: 'regrading' })
    expect(wrapper.get('tbody').text()).toContain('申请 33')
    expect(wrapper.get('tbody').text()).toContain('维持')
  })

  it('处理末页唯一异议后自动回到有效页', async () => {
    appealsAPI.list
      .mockResolvedValueOnce(response('pending', 1, 21))
      .mockResolvedValueOnce(response('pending', 21, 21))
      .mockResolvedValueOnce({ data: { items: [], total: 20 } })
      .mockResolvedValueOnce(response('pending', 1, 20))
    const wrapper = await mountView()
    await wrapper.get('[aria-label="下一页"]').trigger('click')
    await flushPromises()
    await clickAction(wrapper, '维持')
    await wrapper.get('[role="dialog"] textarea').setValue('已复核，维持原分')
    await wrapper.get('[role="dialog"] .btn-primary').trigger('click')
    await flushPromises()
    expect(appealsAPI.handle).toHaveBeenCalledExactlyOnceWith(21, { action: 'uphold', comment: '已复核，维持原分' })
    expect(appealsAPI.list.mock.calls.map(([params]) => params.page)).toEqual([1, 2, 2, 1])
    expect(wrapper.get('tbody').text()).toContain('申请 1')
  })
})
