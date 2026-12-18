/**
 * E05 实时监考：全宽只读、全名单（不截前 200）、统一计数与更新时间、未入场/作答中筛选、
 * 事件只在点击学生后显示并声明不自动判定违规；轮询仅可见运行/离页停/回前台立即重读、
 * 失败保留上次成功并标过期、403 清数据停轮询；授权控制不在本页（只提供成绩页入口）。
 */
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const { getProctor, showToast, pushMock, replaceMock } = vi.hoisted(() => ({
  getProctor: vi.fn(), showToast: vi.fn(), pushMock: vi.fn(), replaceMock: vi.fn(),
}))
vi.mock('../../../api/exams.js', () => ({ examsAPI: { getProctor } }))
vi.mock('../../../stores/app.js', () => ({ useAppStore: () => ({ showToast }) }))
const navigation = vi.hoisted(() => ({ route: { path: '/teacher/exams/9/proctor', params: { id: '9' }, query: {} } }))
vi.mock('vue-router', () => ({
  useRoute: () => navigation.route,
  useRouter: () => ({ push: pushMock, replace: replaceMock }),
}))
vi.mock('../../../components/layout/AppLayout.vue', () => ({ default: { template: '<main><slot /></main>' } }))

import ProctorView from '../ProctorView.vue'

const NOW = '2026-12-17T12:56:42Z'
const student = (id, overrides = {}) => ({
  student_id: id, usable_id: id, submission_id: null, display_name: '考生' + id, username: 'u' + id,
  student_number: '2026' + String(id).padStart(4, '0'), status: 'ready', ...overrides,
})
function summary(overrides = {}) {
  return {
    eligible_count: 5, expected_count: 5, total_people_count: 5, not_entered_count: 2, scheduled_count: 1, ready_count: 1,
    in_progress_count: 1, submitted_total: 1, submitted_breakdown: { submitted: 0, grading: 0, review_required: 0, graded: 1 },
    graded_count: 1, missed_count: 1, out_of_roster_count: 0,
    status_counts: { scheduled: 1, ready: 1, in_progress: 1, submitted: 0, grading: 0, review_required: 0, graded: 1, missed: 1 },
    ...overrides,
  }
}
const baseStudents = () => [
  student(1, { submission_id: 11, display_name: '林书瑶', status: 'graded', blur_count: 0, away_total_ms: 0, last_saved_at: '2026-12-17T12:56:19Z', submitted_at: '2026-12-17T12:56:27Z' }),
  student(2, { submission_id: 12, display_name: '周子涵', status: 'in_progress', blur_count: 2, away_total_ms: 90000, last_saved_at: '2026-12-17T12:56:35Z' }),
  student(3, { display_name: '王雨桐', student_number: '20260003', status: 'ready' }),
  student(4, { display_name: '赵晨曦', student_number: '20260004', status: 'scheduled' }),
  student(5, { display_name: '仇诺', student_number: '20260005', status: 'missed' }),
]
const eventsFor = (studentId, kind = 'blur') => [
  { id: studentId * 10 + 1, student_id: studentId, kind, server_ts: '2026-12-17T12:50:00Z' },
  { id: studentId * 10 + 2, student_id: studentId, kind: 'focus', server_ts: '2026-12-17T12:50:08Z', duration_ms: 8000 },
]
function report({ students = baseStudents(), events = [], summaryOverrides = {}, filteredCount = students.length, totalPeopleCount = 5, ...extra } = {}) {
  return { data: {
    exam: {
      id: 9, title: '随堂测验 · 函数与列表', exam_kind: 'quiz', timing_mode: 'unified', duration_minutes: 60,
      start_at: '2026-12-17T12:29:00Z', end_at: '2026-12-17T14:09:00Z', server_now: NOW,
    },
    students, events, summary: summary(summaryOverrides), totals: { students: 5, eligible_count: 5, in_progress: 1, not_entered_count: 2, submitted_total: 1, missed_count: 1, out_of_roster_count: 0 },
    filtered_count: filteredCount, total_people_count: totalPeopleCount, refreshed_at: NOW, server_now: NOW, as_of: NOW, ...extra,
  } }
}

let view = null
let visibility = 'visible'
async function open() {
  view = mount(ProctorView, {
    attachTo: document.body,
    global: { stubs: { AppLayout: { template: '<main><slot /></main>' }, Teleport: true } },
  })
  await flushPromises()
}
async function tick(ms = 15000) {
  await vi.advanceTimersByTimeAsync(ms)
  await flushPromises()
}
function setVisibility(next) {
  visibility = next
  document.dispatchEvent(new Event('visibilitychange'))
}
async function clickEvents(index) {
  view.findAll('[data-testid="student-events"]')[index].element.click()
  await flushPromises()
}

describe('实时监考（E05）', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    visibility = 'visible'
    Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => visibility })
    navigation.route = { path: '/teacher/exams/9/proctor', params: { id: '9' }, query: {} }
    getProctor.mockResolvedValue(report())
  })
  afterEach(() => {
    view?.unmount()
    view = null
    vi.useRealTimers()
    delete document.visibilityState
    document.body.innerHTML = ''
  })

  it('显示全宽只读监考：统一计数/更新时间/状态分列；默认不加载个人事件，点击学生后才查询并展示', async () => {
    await open()
    expect(getProctor).toHaveBeenCalledWith(9, { limit: 200 })
    const text = view.text()
    expect(text).toContain('只读监考')
    expect(text).toContain('应考 5 人')
    expect(text).toContain('已入场 2 人')
    expect(text).toContain('不自动判定违规或扣分')
    expect(getProctor).toHaveBeenCalledTimes(1)
    // 事件只在点击后显示：初始不出现事件文案
    expect(view.find('[data-testid="proctor-timeline"]').exists()).toBe(false)
    expect(text).not.toContain('离开页面（切屏）')
    expect(view.get('[data-testid="proctor-updated"]').text()).toBe('20:56:42 更新')
    // E05：窗口 100 分钟足够 60 分钟，但 21:09 后入场仍不满 60 分钟，必须显示提示
    expect(view.text()).toContain('21:09 后入场，实际答题时间不足 60 分钟。')
    const tabs = view.findAll('.proctor-tabs .exam-tab').map(node => node.text().replace(/\s+/g, ' '))
    expect(tabs).toEqual(['全部 5', '未入场 2', '作答中 1', '已交卷 1'])
    const rows = view.findAll('.proctor-table tbody tr')
    expect(rows).toHaveLength(5)
    expect(rows[0].text()).toContain('林书瑶')
    expect(rows[0].text()).toContain('已交卷')
    expect(rows[1].text()).toContain('作答中')
    expect(rows[1].text()).toContain('2 次')
    expect(rows[1].text()).toContain('1 分 30 秒')
    expect(rows[1].text()).toContain('20:56:35')
    expect(rows[2].text()).toContain('未入场')
    expect(rows[2].text()).toContain('可入场')
    expect(rows[3].text()).toContain('尚未开放')
    expect(rows[4].text()).toContain('缺考')
    // 只读页不提供授权写入口
    expect(view.findAll('button').some(node => ['延时', '强制交卷', '确认强制交卷'].includes(node.text()))).toBe(false)
    expect(text).toContain('前往成绩页控制入口')

    // 点击周子涵的姓名/事件记录：查询该生最近事件并显示
    getProctor.mockResolvedValueOnce(report({ events: eventsFor(2) }))
    await clickEvents(1)
    expect(getProctor).toHaveBeenLastCalledWith(9, { limit: 200, student_id: 2 })
    const timeline = view.get('[data-testid="proctor-timeline"]')
    expect(timeline.text()).toContain('离开页面（切屏）')
    expect(timeline.text()).toContain('回到页面')
    expect(timeline.text()).toContain('离开 8 秒')
    expect(view.text()).toContain('事件记录仅用于了解考试过程，不自动判定违规或扣分。')
  })

  it('统一收卷窗口短于设定时长时提示整个窗口不足；入场计时不显示统一收卷提醒', async () => {
    const shortWindow = report()
    shortWindow.data.exam = {
      ...shortWindow.data.exam, timing_mode: 'unified', duration_minutes: 60,
      start_at: '2026-12-17T12:00:00Z', end_at: '2026-12-17T12:15:00Z',
    }
    getProctor.mockResolvedValueOnce(shortWindow)
    await open()
    expect(view.get('.window-note').text()).toBe('考试窗口只有 15 分钟，统一收卷时实际可用不足设定的 60 分钟。')
    expect(view.text()).not.toContain('后入场，实际答题时间不足')
    view.unmount()
    view = null

    const perStudent = report()
    perStudent.data.exam = {
      ...perStudent.data.exam, timing_mode: 'per_student', duration_minutes: 60,
      start_at: '2026-12-17T12:00:00Z', end_at: '2026-12-17T12:15:00Z',
    }
    getProctor.mockResolvedValueOnce(perStudent)
    await open()
    expect(view.find('.window-note').exists()).toBe(false)
    expect(view.text()).toContain('入场计时：学生在最晚入场时间前入场，均可获得完整 60 分钟')
    view.unmount()
    view = null
  })

  it('E05 60 人状态条固定 60 列网格单行展示（不换行成 56+4）', async () => {
    getProctor.mockResolvedValueOnce(report({
      students: [baseStudents()[1]],
      filteredCount: 1,
      totalPeopleCount: 60,
      summaryOverrides: {
        eligible_count: 60, expected_count: 60, total_people_count: 60, not_entered_count: 59, ready_count: 59,
        scheduled_count: 0, missed_count: 0, out_of_roster_count: 0, in_progress_count: 1, submitted_total: 0,
        submitted_breakdown: { submitted: 0, grading: 0, review_required: 0, graded: 0 }, graded_count: 0,
      },
    }))
    await open()
    const strip = view.get('.status-strip')
    expect(view.findAll('.strip-block')).toHaveLength(60)
    expect(strip.attributes('style')).toContain('grid-template-columns: repeat(60, minmax(0, 1fr))')
    expect(strip.classes()).toContain('status-strip')
  })

  it('未入场学生点「查看资格」只读说明可入场/未开放，不发起事件查询', async () => {
    await open()
    const eligibilityButtons = view.findAll('[data-testid="student-eligibility"]')
    expect(eligibilityButtons).toHaveLength(3)
    eligibilityButtons[0].element.click() // 王雨桐 ready
    await flushPromises()
    expect(view.findAll('.ta-dialog').some(node => node.text().includes('入场资格'))).toBe(true)
    expect(view.text()).toContain('已到开考时间，学生可以入场，但尚未开始作答。')
    expect(view.text()).toContain('查看资格不会替学生开考')
    expect(getProctor).toHaveBeenCalledTimes(1)
    await view.get('.ta-dialog [data-cancel]').trigger('click')
    await flushPromises()
    expect(view.find('.ta-dialog').exists()).toBe(false)
  })

  it('未入场/作答中页签向服务端传 status 并重置页码；计数仍来自整场 summary', async () => {
    await open()
    const unentered = view.findAll('.proctor-tabs .exam-tab').find(node => node.text().includes('未入场'))
    const filtered = report({ students: [baseStudents()[2], baseStudents()[3]], filteredCount: 2 })
    getProctor.mockResolvedValueOnce(filtered)
    unentered.element.click()
    await flushPromises()
    expect(getProctor).toHaveBeenLastCalledWith(9, { limit: 200, status: 'not_entered' })
    expect(view.findAll('.proctor-table tbody tr').map(row => row.text())).toHaveLength(2)
    expect(view.text()).not.toContain('周子涵')
    expect(view.findAll('.proctor-tabs .exam-tab').map(node => node.text().replace(/\s+/g, ' '))).toEqual(['全部 5', '未入场 2', '作答中 1', '已交卷 1'])
    expect(replaceMock).toHaveBeenLastCalledWith(expect.objectContaining({ query: expect.objectContaining({ status: 'not_entered' }) }))
  })

  it('搜索约 250ms 防抖并交给服务端；中文组词期间不查询', async () => {
    await open()
    getProctor.mockClear()
    const input = view.get('input[aria-label="搜索学生"]')
    await input.setValue('周')
    await input.trigger('input')
    expect(getProctor).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(200)
    expect(getProctor).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(60)
    await flushPromises()
    expect(getProctor).toHaveBeenCalledTimes(1)
    expect(getProctor).toHaveBeenLastCalledWith(9, { limit: 200, q: '周' })
    getProctor.mockClear()
    await input.trigger('compositionstart')
    await input.setValue('周子')
    await input.trigger('input')
    await vi.advanceTimersByTimeAsync(400)
    expect(getProctor).not.toHaveBeenCalled()
    await input.trigger('compositionend')
    await vi.advanceTimersByTimeAsync(250)
    await flushPromises()
    expect(getProctor).toHaveBeenLastCalledWith(9, { limit: 200, q: '周子' })
  })

  it('全名单不被前 200 条截断：205 人全量返回时客户端分页显示 205 总数并可到第 21 页', async () => {
    const many = Array.from({ length: 205 }, (_, index) => student(index + 1, {
      submission_id: index < 2 ? index + 1 : null,
      display_name: `考生${String(index + 1).padStart(3, '0')}`,
      status: index === 0 ? 'graded' : index === 1 ? 'in_progress' : 'ready',
    }))
    getProctor.mockResolvedValueOnce(report({
      students: many, filteredCount: 205,
      summaryOverrides: { eligible_count: 205, expected_count: 205, total_people_count: 205, not_entered_count: 203, ready_count: 203, in_progress_count: 1, submitted_total: 1 },
    }))
    await open()
    expect(getProctor).toHaveBeenCalledWith(9, { limit: 200 })
    expect(view.findAll('.proctor-table tbody tr')).toHaveLength(10)
    expect(view.get('.exam-pagination-total').text()).toBe('共 205 名考生')
    expect(view.find('[aria-label="监考名单分页"] button[aria-label="第 21 页"]').exists()).toBe(true)
    view.get('[aria-label="监考名单分页"] button[aria-label="第 21 页"]').element.click()
    await flushPromises()
    const lastRows = view.findAll('.proctor-table tbody tr')
    expect(lastRows).toHaveLength(5)
    expect(lastRows.at(-1).text()).toContain('考生205')
    expect(getProctor).toHaveBeenCalledTimes(1)
  })

  it('兼容旧监考响应（仅参与者、无 summary）：不伪造应考人数，客户端按状态/搜索筛选参与者', async () => {
    const legacy = { data: {
      exam: { title: '旧版监考' },
      students: [baseStudents()[0], baseStudents()[1]],
      events: [],
      totals: { students: 2, in_progress: 1 },
    } }
    getProctor.mockResolvedValue(legacy)
    await open()
    expect(view.text()).toContain('应考 — 人')
    expect(view.findAll('.proctor-tabs .exam-tab').map(node => node.text().replace(/\s+/g, ' '))).toEqual(['全部 2', '未入场 —', '作答中 1', '已交卷 1'])
    expect(view.findAll('.proctor-table tbody tr')).toHaveLength(2)
    // 服务端忽略 status 时前端仍按统一分组筛选当前返回的参与者
    const activeTab = view.findAll('.proctor-tabs .exam-tab').find(node => node.text().includes('作答中'))
    activeTab.element.click()
    await flushPromises()
    expect(view.findAll('.proctor-table tbody tr')).toHaveLength(1)
    expect(view.get('.proctor-table').text()).toContain('周子涵')
    expect(view.get('.proctor-table').text()).not.toContain('林书瑶')
  })

  it('轮询仅在页面可见时运行：离页/隐藏停止，回到前台立即重读，卸载后不再请求', async () => {
    await open()
    expect(getProctor).toHaveBeenCalledTimes(1)
    await tick()
    expect(getProctor).toHaveBeenCalledTimes(2)
    // 页面隐藏：清除定时器，时间推进不请求
    setVisibility('hidden')
    await tick(30000)
    expect(getProctor).toHaveBeenCalledTimes(2)
    // 回到前台：立即重读并恢复轮询
    setVisibility('visible')
    await flushPromises()
    expect(getProctor).toHaveBeenCalledTimes(3)
    await tick()
    expect(getProctor).toHaveBeenCalledTimes(4)
    // 即使未收到 visibilitychange 事件，隐藏状态下到点的轮询也不会请求
    visibility = 'hidden'
    await tick(15000)
    expect(getProctor).toHaveBeenCalledTimes(4)
    visibility = 'visible'
    view.unmount()
    view = null
    await tick(60000)
    expect(getProctor).toHaveBeenCalledTimes(4)
  })

  it('自动刷新失败保留上次成功数据并标过期与上次成功时间；恢复后移除提示', async () => {
    await open()
    getProctor.mockRejectedValueOnce(new Error('offline'))
    await tick()
    expect(view.text()).toContain('上次成功更新')
    expect(view.text()).toContain('数据可能已过期')
    expect(view.get('.stale-banner').text()).toContain('20:56:42')
    expect(view.text()).toContain('林书瑶')
    expect(view.findAll('.proctor-table tbody tr')).toHaveLength(5)
    getProctor.mockResolvedValue(report({ events: [] }))
    await tick()
    expect(view.find('.stale-banner').exists()).toBe(false)
    expect(view.text()).toContain('林书瑶')
  })

  it('后台刷新收到 403 时移除陈旧数据并停止自动轮询，手动重试恢复', async () => {
    await open()
    getProctor.mockRejectedValueOnce({ response: { status: 403 } })
    await tick()
    expect(view.text()).not.toContain('林书瑶')
    expect(view.text()).toContain('只有本场考试的任课教师可以查看监考数据')
    expect(view.text()).toContain('重试')
    expect(showToast).toHaveBeenCalledWith('只有本场考试的任课教师可以查看监考数据', 'error')
    const callsAfter403 = getProctor.mock.calls.length
    await tick(45000)
    expect(getProctor).toHaveBeenCalledTimes(callsAfter403)
    getProctor.mockResolvedValue(report())
    view.get('.retry-btn').element.click()
    await flushPromises()
    expect(view.text()).toContain('林书瑶')
    await tick()
    expect(getProctor.mock.calls.length).toBeGreaterThan(callsAfter403 + 1)
  })

  it('手动刷新失败同样保留上次数据并标过期，不显示空状态', async () => {
    await open()
    getProctor.mockRejectedValueOnce(new Error('offline'))
    view.get('[data-testid="proctor-refresh"]').element.click()
    await flushPromises()
    expect(view.get('.stale-banner').text()).toContain('上次成功更新')
    expect(view.findAll('.proctor-table tbody tr')).toHaveLength(5)
  })

  it('连续切换学生时旧请求不覆盖当前事件，也不多开轮询', async () => {
    await open()
    let finishFirst
    getProctor.mockImplementationOnce(() => new Promise(resolve => { finishFirst = resolve }))
    const eventsButtons = () => view.findAll('[data-testid="student-events"]')
    eventsButtons()[0].element.click()
    await flushPromises()
    expect(view.find('[data-testid="proctor-timeline"]').exists()).toBe(false)
    expect(view.text()).toContain('正在加载事件')
    getProctor.mockResolvedValueOnce(report({ events: eventsFor(2, 'device_switch') }))
    eventsButtons()[1].element.click()
    await flushPromises()
    expect(view.get('[data-testid="proctor-timeline"]').text()).toContain('换机接管')
    finishFirst(report({ events: eventsFor(1, 'blur') }))
    await flushPromises()
    expect(view.get('[data-testid="proctor-timeline"]').text()).toContain('换机接管')
    expect(view.get('[data-testid="proctor-timeline"]').text()).not.toContain('离开页面')
    const before = getProctor.mock.calls.length
    await tick()
    expect(getProctor).toHaveBeenCalledTimes(before + 1)
    expect(getProctor.mock.calls.map(([, params]) => params.student_id)).toEqual([undefined, 1, 2, 2])
  })

  it('离开页面后迟到的 403 不弹提示也不续开定时器', async () => {
    let rejectInitial
    getProctor.mockReturnValueOnce(new Promise((_, reject) => { rejectInitial = reject }))
    await open()
    view.unmount()
    view = null
    rejectInitial({ response: { status: 403 } })
    await flushPromises()
    await tick(30000)
    expect(getProctor).toHaveBeenCalledTimes(1)
    expect(showToast).not.toHaveBeenCalled()
  })
})
