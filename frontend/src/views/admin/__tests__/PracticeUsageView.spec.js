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

  it('A03: 排队>0 且无活跃 Worker 心跳时明确展示离线原因、最久等待时长与在途任务清单', async () => {
    getUsage.mockResolvedValueOnce({
      data: {
        date: '2026-12-13',
        submissions_today: 1,
        ai_tokens_used: 0,
        ai_budget_tokens: 0,
        ai_amount_used: 0,
        ai_budget_amount: 0,
        queue: {
          queued: 1,
          running: 0,
          max_concurrent: 2,
          redis_depth: 1,
          pending_ai_jobs: 0,
          oldest_waiting_at: '2026-12-13T16:00:00Z',
          oldest_waiting_seconds: 185,
          active_tasks: [
            {
              submission_id: 62128,
              problem_id: 832,
              problem_title: '统计大于 0 的元素个数',
              grading_status: 'queued',
              grading_mode: 'deterministic',
              queue_position: 1,
              wait_seconds: 185,
              running_seconds: null,
              attempt_count: 0,
              last_error: null,
            },
          ],
          worker: {
            status: 'offline',
            active_workers: 0,
            last_heartbeat_at: null,
            heartbeat_age_seconds: null,
            redis_available: true,
            workers: [],
          },
          diagnosis: {
            code: 'NO_ACTIVE_WORKER',
            severity: 'danger',
            title: '无活跃判题 Worker 心跳',
            message: '队列有 1 项等待、运行 0 / 上限 2，尚未检测到任何在线练习判题 Worker 心跳。',
          },
        },
        daily: [{ date: '2026-12-13', submissions: 1 }],
      },
    })
    const view = mountView()
    await flushPromises()
    expect(view.text()).toContain('无活跃判题 Worker 心跳')
    expect(view.text()).toContain('离线（0 个在线）')
    expect(view.text()).toContain('暂无心跳记录')
    expect(view.text()).toContain('3 分 05 秒')
    expect(view.text()).toContain('#62128')
    expect(view.text()).toContain('#832')
    expect(view.text()).toContain('统计大于 0 的元素个数')
    expect(view.text()).toContain('排队中 #1')
  })

  it('A03: 并发已满排队时区分显示「超过并发上限排队」与在线 Worker 心跳', async () => {
    getUsage.mockResolvedValueOnce({
      data: {
        date: '2026-12-13',
        submissions_today: 4,
        ai_tokens_used: 0,
        ai_budget_tokens: 0,
        queue: {
          queued: 2,
          running: 2,
          max_concurrent: 2,
          redis_depth: 2,
          pending_ai_jobs: 0,
          oldest_waiting_seconds: 22,
          active_tasks: [],
          worker: {
            status: 'healthy',
            active_workers: 1,
            last_heartbeat_at: '2026-12-13T16:29:50Z',
            heartbeat_age_seconds: 5,
            redis_available: true,
            workers: [{ worker_id: 'practice:host:1', status: 'online', active_jobs: 2, max_concurrent: 2 }],
          },
          diagnosis: {
            code: 'AT_CAPACITY',
            severity: 'warning',
            title: '超过并发上限排队',
            message: '当前运行 2 / 上限 2，已达并发上限，其余 2 项按提交顺序排队等待释放槽位。',
          },
        },
        daily: [{ date: '2026-12-13', submissions: 4 }],
      },
    })
    const view = mountView()
    await flushPromises()
    expect(view.text()).toContain('超过并发上限排队')
    expect(view.text()).toContain('在线（1 个）')
    expect(view.text()).toContain('5 秒前')
    expect(view.text()).toContain('22 秒')
  })
})
