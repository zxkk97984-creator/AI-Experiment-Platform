import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'
import { createPinia, setActivePinia } from 'pinia'
import { examsAPI } from '../../../api/exams.js'
import { resetStudentContext } from '../../../stores/studentContext.js'
import ExamListView from '../ExamListView.vue'

const push = vi.hoisted(() => vi.fn())
const replace = vi.hoisted(() => vi.fn())
const mockRoute = vi.hoisted(() => ({ path: '/student/exams', query: {} }))
vi.mock('vue-router', () => ({
  useRouter: () => ({ push, replace }),
  useRoute: () => mockRoute,
}))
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

function mountList() {
  return mount(ExamListView, {
    global: { stubs: { teleport: true } },
  })
}

describe('学生考试中心', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    resetStudentContext()
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2040-01-01T12:00:00Z'))
    examsAPI.list.mockReset()
    push.mockClear()
    replace.mockClear()
    mockRoute.query = reactive({})
  })
  afterEach(() => {
    wrapper?.unmount()
    vi.useRealTimers()
  })

  it('按服务器时间刷新，确认开放后关闭旧弹窗，不自动开考', async () => {
    examsAPI.list.mockResolvedValueOnce(page(exam))
      .mockResolvedValueOnce(page({ ...exam, student_status: 'ready', server_now: exam.start_at }))
    wrapper = mountList()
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
    wrapper = mountList()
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
    wrapper = mountList()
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
    wrapper = mountList()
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

  it('S25: 状态页签、IME 安全搜索、跨课进行中提醒与服务端剩余时长', async () => {
    const ongoing = {
      id: 10, course_id: 2, title: '数据结构期中', duration_minutes: 90, student_status: 'in_progress',
      server_now: '2026-12-01T08:00:00Z', start_at: '2026-12-01T07:30:00Z', end_at: '2026-12-01T10:00:00Z',
      attempt_expires_at: '2026-12-01T08:42:00Z',
    }
    const ready = {
      id: 11, course_id: 1, title: '函数与列表测验', duration_minutes: 60, student_status: 'ready',
      server_now: '2026-12-01T08:00:00Z', start_at: '2026-12-01T07:00:00Z', end_at: '2026-12-01T09:00:00Z',
    }
    examsAPI.list.mockResolvedValueOnce(page(exam, ongoing, ready))
    wrapper = mountList()
    await flushPromises()

    // 剩余时长严格按服务端 attempt_expires_at - server_now 计算（忽略 2040 年本地时钟）
    expect(wrapper.text()).toContain('剩余约 42 分钟')

    // 切到“可入场”页签时，仍提示筛选外存在进行中考试
    const tabs = wrapper.findAll('[role="tab"]')
    await tabs.find(t => t.text().includes('可入场')).trigger('click')
    expect(wrapper.findAll('article.exam-card')).toHaveLength(1)
    expect(wrapper.text()).toContain('数据结构期中')
    expect(wrapper.text()).toContain('进行中的考试')

    // 回到全部并测试 IME 组合输入期间不提前过滤，compositionend 后才过滤
    await tabs.find(t => t.text().includes('全部考试')).trigger('click')
    const search = wrapper.get('input[aria-label="搜索考试"]')
    await search.trigger('compositionstart')
    await search.setValue('函数')
    await vi.advanceTimersByTimeAsync(400)
    expect(wrapper.findAll('article.exam-card')).toHaveLength(3)
    await search.trigger('compositionend')
    expect(wrapper.findAll('article.exam-card')).toHaveLength(1)
    expect(wrapper.get('article.exam-card').text()).toContain('函数与列表测验')

    // 无匹配时提供清空筛选
    await search.setValue('不存在的考试')
    await vi.advanceTimersByTimeAsync(300)
    expect(wrapper.text()).toContain('没有符合条件的考试')
    await wrapper.findAll('button').find(b => b.text() === '清空筛选').trigger('click')
    expect(wrapper.findAll('article.exam-card')).toHaveLength(3)
  })
})
