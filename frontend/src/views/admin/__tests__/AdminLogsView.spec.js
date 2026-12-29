import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const listLogsMock = vi.hoisted(() => vi.fn())
const routeLeaveGuards = vi.hoisted(() => [])

vi.mock('vue-router', () => ({
  useRoute: () => ({ query: {}, params: {}, path: '/admin/logs' }),
  useRouter: () => ({ push: vi.fn() }),
  onBeforeRouteLeave: (fn) => { routeLeaveGuards.push(fn) },
}))
vi.mock('../../../api/adminLogs.js', () => ({
  adminLogsAPI: { listLogs: listLogsMock },
}))
vi.mock('../../../stores/app.js', () => ({ useAppStore: () => ({ showToast: vi.fn() }) }))

import AdminLogsView from '../AdminLogsView.vue'

function payload(overrides = {}) {
  return {
    items: [
      { ts: '2026-08-22T10:03:00+00:00', level: 'WARNING', logger: 'dai.exam_grading', rid: 'r4', message: 'ExamSubmission 985 转 review_required' },
      { ts: '2026-08-22T10:01:00+00:00', level: 'ERROR', logger: 'dai.ai_client', rid: 'r2', message: 'ai_retries_exhausted', operation: 'rubric_generation', attempts: 3 },
      { ts: '2026-08-22T10:00:00+00:00', level: 'INFO', logger: 'dai.ai_client', rid: 'r1', message: 'ai_chat_completed', completion_tokens: 800, max_tokens: 8000 },
    ],
    total: 3,
    source: 'api',
    rotated: null,
    file: 'dai-api.log',
    file_size: 4096,
    ...overrides,
  }
}

function mountView() {
  return mount(AdminLogsView, {
    global: {
      stubs: {
        teleport: true,
        AppLayout: { template: '<div><slot /></div>' },
      },
    },
  })
}

describe('AdminLogsView', () => {
  beforeEach(() => {
    routeLeaveGuards.length = 0
    listLogsMock.mockReset()
    listLogsMock.mockResolvedValue({ data: payload() })
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('渲染日志表格：时间/级别/来源/内容与结构化附加字段', async () => {
    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.text()).toContain('系统日志')
    expect(wrapper.text()).toContain('ExamSubmission 985 转 review_required')
    expect(wrapper.text()).toContain('ai_retries_exhausted')
    expect(wrapper.text()).toContain('operation=rubric_generation')
    expect(wrapper.text()).toContain('max_tokens=8000')
    expect(wrapper.text()).toContain('rid=r2')
    expect(listLogsMock).toHaveBeenCalledWith(expect.objectContaining({ source: 'api', limit: 300 }))
  })

  it('切换到 Worker 来源时按新 source 请求，忽略迟到旧响应', async () => {
    let resolveSlow
    listLogsMock.mockResolvedValueOnce({ data: payload() })
      .mockImplementationOnce(() => new Promise((r) => { resolveSlow = r }))
      .mockResolvedValueOnce({ data: payload({ source: 'api', items: [{ ts: '2026-08-22T10:05:00+00:00', level: 'INFO', logger: 'api', rid: 'ra', message: 'api_fresh' }], total: 1 }) })
    const wrapper = mountView()
    await flushPromises()

    const tabs = wrapper.findAll('[role="tab"]')
    await tabs[1].trigger('click')
    expect(listLogsMock).toHaveBeenLastCalledWith(expect.objectContaining({ source: 'worker' }))
    await tabs[0].trigger('click')
    await flushPromises()
    resolveSlow({ data: payload({ source: 'worker', items: [{ ts: '2026-08-22T10:04:00+00:00', level: 'INFO', logger: 'worker', rid: 'old', message: 'stale_worker' }], total: 1 }) })
    await flushPromises()

    expect(wrapper.text()).toContain('api_fresh')
    expect(wrapper.text()).not.toContain('stale_worker')
  })

  it('加载失败时展示空状态与重试按钮不崩溃', async () => {
    listLogsMock.mockRejectedValue({ response: { data: { detail: { message: '无权限' } } } })
    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.text()).toContain('暂无匹配日志')
    expect(wrapper.text()).toContain('重试')
  })

  it('切换日志级别重置回第 1 页并按新级别请求', async () => {
    const many = Array.from({ length: 15 }, (_, i) => ({
      ts: `2026-08-22T10:${String(i).padStart(2, '0')}:00+00:00`,
      level: 'INFO',
      logger: 'dai.api',
      rid: `r-${i}`,
      message: `msg-${i}`,
    }))
    listLogsMock.mockResolvedValue({ data: payload({ items: many, total: 15 }) })
    const wrapper = mountView()
    await flushPromises()

    await wrapper.get('button[aria-label="下一页"]').trigger('click')
    expect(wrapper.text()).toContain('msg-10')

    await wrapper.get('button[aria-label="日志级别"]').trigger('click')
    const errOpt = wrapper.findAll('[role="option"]').find((o) => o.text().includes('ERROR 及以上'))
    await errOpt.trigger('click')
    await flushPromises()

    expect(listLogsMock).toHaveBeenLastCalledWith(expect.objectContaining({ level: 'ERROR' }))
    expect(wrapper.text()).toContain('msg-0')
  })

  it('开启每 10 秒自动刷新并可在离开路由或卸载时停止轮询', async () => {
    vi.useFakeTimers()
    const wrapper = mountView()
    await flushPromises()

    const checkbox = wrapper.findAll('input[type="checkbox"]')[0]
    await checkbox.setValue(true)
    const before = listLogsMock.mock.calls.length
    await vi.advanceTimersByTimeAsync(10100)
    await flushPromises()
    expect(listLogsMock.mock.calls.length).toBeGreaterThan(before)

    const afterPoll = listLogsMock.mock.calls.length
    routeLeaveGuards.forEach((fn) => fn())
    await vi.advanceTimersByTimeAsync(20500)
    expect(listLogsMock.mock.calls.length).toBe(afterPoll)
    wrapper.unmount()
  })

  it('详情抽屉脱敏渲染纯文本并支持按请求编号筛选', async () => {
    listLogsMock.mockResolvedValueOnce({
      data: payload({
        items: [{
          ts: '2026-08-22T10:01:00+00:00',
          level: 'ERROR',
          logger: 'dai.ai_client',
          rid: 'req-42',
          message: '<script>alert(1)</script>',
          api_key: 'sk-should-hide',
        }],
        total: 1,
      }),
    })
    const wrapper = mountView()
    await flushPromises()

    await wrapper.findAll('button').find((b) => b.text() === '详情').trigger('click')
    const drawer = wrapper.get('[role="dialog"]')
    expect(drawer.text()).toContain('req-42')
    expect(drawer.text()).not.toContain('sk-should-hide')
    expect(drawer.html()).toContain('&lt;script&gt;')
    expect(drawer.find('script').exists()).toBe(false)

    await drawer.findAll('button').find((b) => b.text() === '按请求编号筛选').trigger('click')
    await flushPromises()
    expect(listLogsMock).toHaveBeenLastCalledWith(expect.objectContaining({ q: 'req-42' }))
  })
})
