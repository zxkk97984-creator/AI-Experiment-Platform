import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import PracticeUsageView from '../PracticeUsageView.vue'

const { getUsage, showToast } = vi.hoisted(() => ({ getUsage: vi.fn(), showToast: vi.fn() }))
vi.mock('../../../api/practice.js', () => ({ adminPracticeAPI: { getUsage } }))
vi.mock('../../../stores/app.js', () => ({ useAppStore: () => ({ showToast }) }))
vi.mock('../../../components/layout/AppLayout.vue', () => ({ default: { template: '<main><slot /></main>' } }))

function mountView() {
  return mount(PracticeUsageView, {
    global: {
      stubs: {
        RouterLink: { props: ['to'], template: '<a :href="to"><slot /></a>' },
      },
    },
  })
}

function report(date, submissions, tokens = 0) {
  return {
    data: {
      date, submissions_today: submissions, ai_tokens_used: tokens, ai_budget_tokens: 100,
      queue: { queued: 1, running: 3, max_concurrent: 4 },
      daily: [{ date, submissions }],
    },
  }
}

function delayed() {
  let resolve, reject
  const request = new Promise((ok, fail) => { resolve = ok; reject = fail })
  getUsage.mockReturnValueOnce(request)
  return { resolve, reject }
}

describe('练习用量日期切换', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2026-12-14T00:30:00+08:00'))
  })
  afterEach(() => vi.useRealTimers())

  it('沿用后端 UTC 额度日，历史记录不推断今天停用，统计区间来自实际回执且额度耗尽时保留只读表', async () => {
    getUsage.mockResolvedValueOnce(report('2026-12-13', 8, 100))
    const view = mountView()
    await flushPromises()
    expect(getUsage).toHaveBeenCalledWith({ date: '2026-12-13' })
    expect(view.text()).toContain('UTC')
    expect(view.text()).toContain('今日额度已用完')
    expect(view.find('table').text()).toContain('2026-12-13')

    const past = report('2026-12-10', 7, 100)
    past.data.daily.unshift({ date: '2026-12-09', submissions: 1 })
    getUsage.mockResolvedValueOnce(past)
    await view.get('input').setValue('2026-12-10')
    await flushPromises()
    expect(view.text()).not.toContain('今日额度已用完')
    expect(view.text()).not.toContain('今日提交')
    expect(view.get('.panel-title').text()).toContain('2026-12-09')
    expect(view.get('.panel-title').text()).toContain('2026-12-10')
    expect(view.get('.m-value').text()).toBe('7')
    expect(view.text()).toContain('练习队列排队 1 项')
  })

  it.each(['成功', '拒绝'])('先发请求迟到%s，不能覆盖已选日期或显示错误', async (result) => {
    const pending = delayed()
    const view = mountView()
    getUsage.mockResolvedValueOnce(report('2026-12-10', 7))
    await view.get('input').setValue('2026-12-10')
    await flushPromises()
    if (result === '成功') pending.resolve(report('2026-12-13', 8, 100))
    else pending.reject({ response: { status: 403 } })
    await flushPromises()
    expect(showToast).not.toHaveBeenCalled()
    expect(view.get('.m-value').text()).toBe('7')
    expect(view.text()).not.toContain('今日额度已用完')
  })

  it('切换中或查询失败不保留上一日告警，清空日期后按 UTC 当天重查', async () => {
    getUsage.mockResolvedValueOnce(report('2026-12-13', 8, 100))
    const view = mountView()
    await flushPromises()
    const pending = delayed()
    await view.get('input').setValue('2026-12-11')
    expect(view.text()).not.toContain('今日额度已用完')
    pending.reject(new Error('offline'))
    await flushPromises()
    expect(view.text()).toContain('重试')
    expect(view.text()).not.toContain('练习队列排队')
    getUsage.mockResolvedValueOnce(report('2026-12-13', 8))
    await view.get('input').setValue('')
    await flushPromises()
    expect(getUsage).toHaveBeenLastCalledWith({ date: '2026-12-13' })
    expect(view.get('input').element.value).toBe('2026-12-13')
  })
})
