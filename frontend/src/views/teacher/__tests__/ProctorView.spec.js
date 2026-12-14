import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ProctorView from '../ProctorView.vue'

const { getProctor, showToast } = vi.hoisted(() => ({ getProctor: vi.fn(), showToast: vi.fn() }))
vi.mock('../../../api/exams.js', () => ({ examsAPI: { getProctor } }))
vi.mock('../../../stores/app.js', () => ({ useAppStore: () => ({ showToast }) }))
vi.mock('vue-router', () => ({ useRoute: () => ({ params: { id: '9' } }), useRouter: () => ({}) }))
vi.mock('../../../components/layout/AppLayout.vue', () => ({ default: { template: '<main><slot /></main>' } }))

const eventRow = (student, kind) => ({ id: student, student_id: student, kind, server_ts: '2026-03-08T00:00:00Z' })
const report = (student = 2, kind = 'blur') => ({ data: {
  exam: { title: '课程测验' },
  students: [1, 2].map(id => ({ student_id: id, submission_id: id, display_name: '学员' + id, status: 'started' })),
  totals: { students: 2, in_progress: 2 },
  events: [eventRow(student, kind)],
} })
let view
async function open() {
  view = mount(ProctorView)
  await flushPromises()
}
const choose = index => view.findAll('tbody button')[index].trigger('click')
async function poll() {
  await vi.advanceTimersByTimeAsync(15000)
  await flushPromises()
}

describe('只读监考时间线', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
    getProctor.mockResolvedValue(report())
  })
  afterEach(() => { view?.unmount(); vi.useRealTimers() })

  it('全班最新 200 条没有该生时也按学生重新查询；轮询、手动刷新和还原全班保持范围', async () => {
    const full = report()
    full.data.events = Array.from({ length: 200 }, (_, id) => ({ ...eventRow(2, 'blur'), id }))
    getProctor.mockResolvedValueOnce(full)
    await open()
    expect(view.findAll('.timeline li')).toHaveLength(200)
    getProctor.mockResolvedValue(report(1, 'reconnect'))
    await choose(0)
    await flushPromises()
    expect(view.get('.timeline').text()).toContain('断网重连补报')
    expect(view.findAll('tbody tr')).toHaveLength(2)
    await poll()
    await view.get('.page-heading .btn').trigger('click')
    await flushPromises()
    getProctor.mockResolvedValue(full)
    await view.get('.panel-head button').trigger('click')
    await flushPromises()
    expect(view.findAll('.timeline li')).toHaveLength(200)
    expect(getProctor.mock.calls.map(([id, params]) => [id, params.student_id])).toEqual([
      [9, undefined], [9, 1], [9, 1], [9, 1], [9, undefined],
    ])
  })

  it('连续切换时旧请求不能覆盖当前时间线，也不能多开轮询', async () => {
    await open()
    let finish
    getProctor.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
    await choose(0)
    expect(view.find('.timeline').exists()).toBe(false)
    expect(view.text()).not.toContain('暂无异常事件')
    getProctor.mockResolvedValueOnce(report(2, 'device_switch'))
    await choose(1)
    await flushPromises()
    finish(report(1, 'focus'))
    await flushPromises()
    expect(view.get('.timeline').text()).toContain('换机接管')
    await poll()
    expect(getProctor).toHaveBeenCalledTimes(4)
  })

  it('后台刷新中断时标明旧数据，恢复后移除提示', async () => {
    await open()
    getProctor.mockRejectedValueOnce(new Error('offline'))
    await poll()
    expect(view.text()).toContain('上次')
    expect(view.get('.timeline').text()).toContain('离开页面')
    await poll()
    expect(view.text()).not.toContain('上次')
  })

  it('后台刷新收到 403 时移除陈旧数据并停止自动轮询，手动重试恢复', async () => {
    await open()
    getProctor.mockRejectedValueOnce({ response: { status: 403 } })
    await poll()
    expect(view.text()).not.toContain('学员1')
    expect(view.text()).toContain('重试')
    await poll()
    expect(getProctor).toHaveBeenCalledTimes(2)
    await view.get('.retry-btn').trigger('click')
    await flushPromises()
    expect(view.text()).toContain('学员1')
  })

  it('离开页面后迟到的响应不弹提示或续开定时器', async () => {
    let fail
    getProctor.mockReturnValueOnce(new Promise((resolve, reject) => { fail = reject }))
    await open()
    view.unmount()
    view = null
    fail({ response: { status: 403 } })
    await flushPromises()
    await poll()
    expect(getProctor).toHaveBeenCalledOnce()
    expect(showToast).not.toHaveBeenCalled()
  })
})
