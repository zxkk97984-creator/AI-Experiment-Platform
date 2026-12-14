import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { examsAPI } from '../../../api/exams.js'
import ExamListView from '../ExamListView.vue'

const push = vi.hoisted(() => vi.fn())
vi.mock('vue-router', () => ({ useRouter: () => ({ push }) }))
vi.mock('../../../api/exams.js', () => ({ examsAPI: { list: vi.fn() } }))
vi.mock('../../../components/layout/AppLayout.vue', () => ({
  default: { template: '<main><slot /></main>' },
}))

const exam = {
  id: 8, title: '程序设计', duration_minutes: 30, student_status: 'scheduled',
  server_now: '2026-12-01T08:59:59Z', start_at: '2026-12-01T09:00:00', end_at: '2026-12-01T10:00:00Z',
}
const page = (...items) => ({ data: { items, total: items.length } })
let wrapper

describe('学生考试中心', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2040-01-01T12:00:00Z'))
    examsAPI.list.mockReset()
    push.mockClear()
  })
  afterEach(() => {
    wrapper?.unmount()
    vi.useRealTimers()
  })

  it('按服务器时间刷新，确认开放后关闭旧弹窗，不自动开考', async () => {
    examsAPI.list.mockResolvedValueOnce(page(exam))
      .mockResolvedValueOnce(page({ ...exam, student_status: 'ready', server_now: exam.start_at }))
    wrapper = mount(ExamListView)
    await flushPromises()
    await wrapper.get('.card-action').trigger('click')
    expect(wrapper.get('[role="dialog"]').text()).toContain('考试尚未开始')
    await vi.advanceTimersByTimeAsync(999)
    expect(examsAPI.list).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(501)
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    expect(wrapper.get('.card-action').text()).toContain('进入考试')
    expect(push).not.toHaveBeenCalled()
    await wrapper.get('.card-action').trigger('click')
    expect(push).toHaveBeenCalledWith('/student/exams/8')
  })

  it('只监听最近的边界，以服务器返回的状态为准，卸载后不再刷新', async () => {
    const ready = { ...exam, id: 9, student_status: 'ready', end_at: '2026-12-01T08:59:59.500Z' }
    examsAPI.list.mockResolvedValueOnce(page(exam, ready))
      .mockResolvedValueOnce(page(exam, { ...ready, student_status: 'missed' }))
    wrapper = mount(ExamListView)
    await flushPromises()
    await vi.advanceTimersByTimeAsync(900)
    expect(examsAPI.list).toHaveBeenCalledTimes(2)
    const actions = wrapper.findAll('.card-action')
    expect(actions[0].text()).toContain('查看时间安排')
    expect(actions[1].element.disabled).toBe(true)
    wrapper.unmount()
    wrapper = null
    window.dispatchEvent(new Event('online'))
    document.dispatchEvent(new Event('visibilitychange'))
    await vi.advanceTimersByTimeAsync(5000)
    expect(examsAPI.list).toHaveBeenCalledTimes(2)
  })

  it('加载失败不冒充没有考试，重试成功才显示空列表', async () => {
    examsAPI.list.mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce(page())
    wrapper = mount(ExamListView)
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('加载失败')
    expect(wrapper.text()).not.toContain('当前没有考试安排')
    expect(wrapper.text()).not.toContain('共 0 场考试')
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('当前没有考试安排')
  })

  it('刷新失败保留已有卡片，网络恢复和切回页面不会并发重复加载', async () => {
    examsAPI.list.mockResolvedValueOnce(page(exam)).mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValueOnce(page({ ...exam, student_status: 'in_progress' }))
    wrapper = mount(ExamListView)
    await flushPromises()
    await vi.advanceTimersByTimeAsync(1500)
    expect(wrapper.get('[role="alert"]').text()).toContain('刷新失败')
    expect(wrapper.get('.exam-card').text()).toContain('程序设计')
    window.dispatchEvent(new Event('online'))
    document.dispatchEvent(new Event('visibilitychange'))
    await flushPromises()
    expect(examsAPI.list).toHaveBeenCalledTimes(3)
    expect(wrapper.get('.card-action').text()).toContain('继续答题')
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  })
})
