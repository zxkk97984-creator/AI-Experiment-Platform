import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import AssignmentDetailView from '../AssignmentDetailView.vue'

const mocks = vi.hoisted(() => ({
  get: vi.fn(), getQuestions: vi.fn(), myProgress: vi.fn(), submit: vi.fn(),
  getResult: vi.fn(), sampleRun: vi.fn(), showToast: vi.fn(),
}))
vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { id: '4' } }),
  useRouter: () => ({ push: vi.fn() }),
  onBeforeRouteLeave: vi.fn(),
  onBeforeRouteUpdate: vi.fn(),
}))
vi.mock('../../../api/assignments.js', () => ({ assignmentsAPI: mocks }))
vi.mock('../../../api/judge.js', () => ({ judgeAPI: mocks }))
vi.mock('../../../stores/app.js', () => ({ useAppStore: () => ({ showToast: mocks.showToast }) }))

const assignment = { id: 4, course_id: 1, title: '请求隔离作业' }
const questions = [10, 20].map(id => ({ id, title: `题目 ${id}`, description: `说明 ${id}`,
  starter_code: `starter_${id}`, public_cases: [], grading_mode: 'legacy' }))
let wrapper

function deferred() {
  let resolve, reject
  const promise = new Promise((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}
async function open() {
  wrapper = mount(AssignmentDetailView, { global: { stubs: { AppLayout: { template: '<main><slot /></main>' } } } })
  await flushPromises()
}
async function choose(index) { await wrapper.findAll('.q-dot')[index].trigger('click'); await flushPromises() }
async function submit() {
  await wrapper.get('.btn-submit-code').trigger('click')
  await flushPromises()
  const confirmBtn = document.body.querySelector('[data-testid="confirm-submit-btn"]')
  expect(confirmBtn).toBeTruthy()
  confirmBtn.click()
  await flushPromises()
}
async function sample() { await wrapper.get('.btn-self-test').trigger('click'); await flushPromises() }
function result(id, status = 'wrong_answer', marker = `result_${id}`) {
  return { data: { id, status, code: `saved_${id}`, diagnostic: { message: marker } } }
}
function dirty() {
  const event = new Event('beforeunload', { cancelable: true })
  window.dispatchEvent(event)
  return event.defaultPrevented
}

describe('作业请求上下文与串行轮询', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    vi.resetAllMocks()
    mocks.get.mockResolvedValue({ data: assignment })
    mocks.getQuestions.mockResolvedValue({ data: questions })
    mocks.myProgress.mockResolvedValue({ data: { items: [] } })
    mocks.submit.mockResolvedValue({ data: { id: 301 } })
    mocks.getResult.mockResolvedValue(result(301, 'running'))
  })
  afterEach(() => { wrapper?.unmount(); wrapper = null; vi.useRealTimers() })

  it('切题后迟到历史不覆盖当前结果，也不启动旧题轮询', async () => {
    const older = deferred()
    mocks.myProgress.mockResolvedValue({ data: { items: [{ latest_submission_id: 101, question_id: 10 }, { latest_submission_id: 102, question_id: 20 }] } })
    mocks.getResult.mockImplementation(id => id === 101 ? older.promise : Promise.resolve(result(102)))
    await open()
    await choose(1)
    expect(wrapper.text()).toContain('result_102')
    older.resolve(result(101, 'running', 'old_history'))
    await flushPromises()
    expect(wrapper.text()).toContain('result_102')
    expect(wrapper.text()).not.toContain('old_history')
    await vi.advanceTimersByTimeAsync(3000)
    expect(mocks.getResult).toHaveBeenCalledTimes(2)
  })

  it('同题新提交使较早的历史响应失效', async () => {
    const older = deferred()
    mocks.myProgress.mockResolvedValue({ data: { items: [{ latest_submission_id: 101, question_id: 10 }] } })
    mocks.getResult.mockImplementation(id => id === 101 ? older.promise : Promise.resolve(result(301)))
    await open()
    await wrapper.get('#code-editor').setValue('new_answer')
    await submit()
    await vi.advanceTimersByTimeAsync(1000)
    expect(wrapper.text()).toContain('result_301')
    older.resolve(result(101, 'running', 'old_history'))
    await flushPromises()
    expect(wrapper.text()).toContain('result_301')
    expect(wrapper.text()).not.toContain('old_history')
    await vi.advanceTimersByTimeAsync(2000)
    expect(mocks.getResult.mock.calls.map(([id]) => id)).toEqual([101, 301])
  })

  it.each(['success', 'failure'])('旧自测%s不能影响另一题正在进行的自测', async outcome => {
    const older = deferred(), newer = deferred()
    mocks.sampleRun.mockReturnValueOnce(older.promise).mockReturnValueOnce(newer.promise)
    await open()
    await sample()
    await choose(1)
    expect(wrapper.get('.btn-self-test').element.disabled).toBe(false)
    await sample()
    if (outcome === 'success') older.resolve(result(10, 'accepted', 'old_sample'))
    else older.reject(new Error('old failure'))
    await flushPromises()
    expect(wrapper.get('.btn-self-test').element.disabled).toBe(true)
    expect(wrapper.text()).not.toContain('old_sample')
    expect(mocks.showToast).not.toHaveBeenCalled()
    newer.resolve(result(20, 'accepted', 'new_sample'))
    await flushPromises()
    expect(wrapper.text()).toContain('new_sample')
    expect(wrapper.get('.btn-self-test').element.disabled).toBe(false)
  })

  it('截止失败等待刷新期间切题，迟到刷新和toast都被丢弃', async () => {
    const refresh = deferred()
    mocks.sampleRun.mockRejectedValue({ response: { data: { detail: { code: 'ASSIGNMENT_DEADLINE_PASSED', message: 'old_deadline' } } } })
    await open()
    mocks.get.mockReturnValueOnce(refresh.promise)
    await sample()
    await choose(1)
    refresh.resolve({ data: { ...assignment, due_at: '2020-01-01T00:00:00Z' } })
    await flushPromises()
    expect(wrapper.get('.btn-self-test').element.disabled).toBe(false)
    expect(wrapper.text()).not.toContain('作业已截止')
    expect(mocks.showToast).not.toHaveBeenCalled()
  })

  it('切题后的提交确认仅更新原题记录，不开启旧题轮询或替换当前状态', async () => {
    const request = deferred()
    mocks.submit.mockReturnValue(request.promise)
    await open()
    await wrapper.get('#code-editor').setValue('answer_10')
    await submit()
    await choose(1)
    request.resolve({ data: { id: 301 } })
    await flushPromises()
    await vi.advanceTimersByTimeAsync(3000)
    expect(mocks.getResult).not.toHaveBeenCalled()
    expect(wrapper.get('.btn-submit-code').element.disabled).toBe(false)
    await choose(0)
    expect(mocks.getResult).toHaveBeenCalledWith(301)
    expect(dirty()).toBe(false)
  })

  it('同题两次提交倒序确认，旧确认不能回退较新基线和记录', async () => {
    const first = deferred(), second = deferred()
    mocks.submit.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise)
    await open()
    await wrapper.get('#code-editor').setValue('first_code')
    await submit()
    await choose(1)
    await choose(0)
    await wrapper.get('#code-editor').setValue('second_code')
    await submit()
    second.resolve({ data: { id: 302 } })
    await flushPromises()
    first.resolve({ data: { id: 301 } })
    await flushPromises()
    expect(dirty()).toBe(false)
    await vi.advanceTimersByTimeAsync(1000)
    expect(mocks.getResult.mock.calls.map(([id]) => id)).toEqual([302])
    await choose(1)
    await choose(0)
    expect(mocks.getResult).toHaveBeenLastCalledWith(302)
  })

  it('慢轮询只有一个在途请求，返回后等待1秒才请求下一轮', async () => {
    const pending = deferred()
    mocks.getResult.mockReturnValueOnce(pending.promise)
    await open()
    await submit()
    await vi.advanceTimersByTimeAsync(5000)
    expect(mocks.getResult).toHaveBeenCalledTimes(1)
    pending.resolve(result(301, 'running'))
    await flushPromises()
    await vi.advanceTimersByTimeAsync(999)
    expect(mocks.getResult).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(1)
    expect(mocks.getResult).toHaveBeenCalledTimes(2)
  })

  it('切题后在途轮询返回终态，不能污染新题或取消新题轮询', async () => {
    const older = deferred()
    mocks.submit.mockResolvedValueOnce({ data: { id: 301 } }).mockResolvedValueOnce({ data: { id: 302 } })
    mocks.getResult.mockImplementation(id => id === 301 ? older.promise : Promise.resolve(result(302, 'wrong_answer', 'new_poll')))
    await open()
    await submit()
    await vi.advanceTimersByTimeAsync(1000)
    await choose(1)
    await submit()
    older.resolve(result(301, 'accepted', 'old_poll'))
    await flushPromises()
    expect(wrapper.text()).not.toContain('old_poll')
    expect(wrapper.get('.btn-submit-code').element.disabled).toBe(true)
    await vi.advanceTimersByTimeAsync(1000)
    expect(mocks.getResult).toHaveBeenLastCalledWith(302)
    expect(wrapper.text()).toContain('new_poll')
  })

  it.each(['initial', 'history', 'sample', 'submit', 'poll'])('%s挂起时卸载，迟到完成不会再发请求或注册定时器', async phase => {
    const pending = deferred()
    if (phase === 'initial') mocks.getQuestions.mockReturnValueOnce(pending.promise)
    if (phase === 'history' || phase === 'initial') {
      mocks.myProgress.mockResolvedValue({ data: { items: [{ latest_submission_id: 101, question_id: 10 }] } })
      if (phase === 'history') mocks.getResult.mockReturnValueOnce(pending.promise)
    }
    if (phase === 'submit') mocks.submit.mockReturnValueOnce(pending.promise)
    if (phase === 'sample') mocks.sampleRun.mockReturnValueOnce(pending.promise)
    if (phase === 'poll') mocks.getResult.mockReturnValueOnce(pending.promise)
    await open()
    if (phase === 'submit' || phase === 'poll') await submit()
    if (phase === 'sample') await sample()
    if (phase === 'poll') await vi.advanceTimersByTimeAsync(1000)
    wrapper.unmount(); wrapper = null
    const callsBefore = mocks.getResult.mock.calls.length
    pending.resolve(phase === 'initial' ? { data: questions } : phase === 'submit' ? { data: { id: 301 } } : result(101, 'running'))
    await flushPromises()
    await vi.advanceTimersByTimeAsync(3000)
    expect(mocks.getResult).toHaveBeenCalledTimes(callsBefore)
    expect(vi.getTimerCount()).toBe(0)
    expect(mocks.showToast).not.toHaveBeenCalled()
  })

  it.each(['failure', 'no_id'])('旧提交%s不清除新题提交状态或弹出过期错误', async outcome => {
    const older = deferred(), newer = deferred()
    mocks.submit.mockReturnValueOnce(older.promise).mockReturnValueOnce(newer.promise)
    await open()
    await submit()
    await choose(1)
    await submit()
    if (outcome === 'failure') older.reject(new Error('old submission error'))
    else older.resolve({ data: {} })
    await flushPromises()
    expect(wrapper.get('.btn-submit-code').element.disabled).toBe(true)
    expect(mocks.showToast).not.toHaveBeenCalled()
    newer.resolve({ data: { id: 302 } })
    await flushPromises()
    await vi.advanceTimersByTimeAsync(1000)
    expect(mocks.getResult).toHaveBeenLastCalledWith(302)
  })

  it.each(['running', 'wrong_answer'])('第120次返回%s后停止，最后一次终态不误报超时', async finalStatus => {
    let count = 0
    mocks.getResult.mockImplementation(() => Promise.resolve(result(301, ++count === 120 ? finalStatus : 'running')))
    await open()
    await submit()
    await vi.advanceTimersByTimeAsync(119000)
    expect(count).toBe(119)
    expect(mocks.showToast).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(1000)
    expect(wrapper.get('.btn-submit-code').element.disabled).toBe(false)
    if (finalStatus === 'running') {
      expect(wrapper.get('.submit-tab [role="alert"]').text()).toContain('重新查询结果')
      expect(wrapper.text()).not.toContain('判题超时，请重试')
      expect(mocks.submit).toHaveBeenCalledTimes(1)
    }
    else expect(mocks.showToast).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(5000)
    expect(count).toBe(120)
  })

  it('首次加载失败显示错误态，点击重试后恢复页面', async () => {
    mocks.get.mockRejectedValueOnce(new Error('unavailable'))
    await open()
    expect(wrapper.get('.empty-state').text()).toContain('作业加载失败')
    expect(wrapper.get('.empty-state button').text()).toContain('重新加载')

    mocks.get.mockResolvedValue({ data: assignment })
    await wrapper.get('.empty-state button').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('请求隔离作业')
    expect(wrapper.find('.empty-state').exists()).toBe(false)
  })

  it('题目接口失败显示重试而不是暂无题目，重试成功后渲染题目', async () => {
    mocks.getQuestions.mockRejectedValueOnce(new Error('questions unavailable'))
    await open()
    expect(wrapper.get('.empty-state').text()).toContain('题目加载失败')
    expect(wrapper.get('.empty-state button').text()).toContain('重新加载题目')
    expect(wrapper.text()).not.toContain('暂无题目')

    mocks.getQuestions.mockResolvedValue({ data: questions })
    await wrapper.get('.empty-state button').trigger('click')
    await flushPromises()
    expect(wrapper.find('.empty-state').exists()).toBe(false)
    expect(wrapper.get('#code-editor').element.value).toBe('starter_10')
  })

  it('聚焦刷新和初次加载倒序返回时保留最新作业状态', async () => {
    const initial = deferred(), first = deferred(), second = deferred()
    mocks.get.mockReturnValueOnce(initial.promise).mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise)
    await open()
    window.dispatchEvent(new Event('focus'))
    window.dispatchEvent(new Event('focus'))
    second.resolve({ data: { ...assignment, title: '最新作业', due_at: null } })
    await flushPromises()
    first.resolve({ data: { ...assignment, title: '旧聚焦作业', due_at: '2020-01-01T00:00:00Z' } })
    initial.resolve({ data: { ...assignment, title: '初始旧作业' } })
    await flushPromises()
    expect(wrapper.get('h1').text()).toBe('最新作业')
    expect(wrapper.get('.btn-self-test').element.disabled).toBe(false)
  })

  it.each(['failed', 'pending'])('初始化期间的聚焦刷新%s，仍采用成功的初始作业响应', async refreshState => {
    const initial = deferred(), refresh = deferred()
    mocks.get.mockReturnValueOnce(initial.promise).mockReturnValueOnce(refresh.promise)
    await open()
    window.dispatchEvent(new Event('focus'))
    if (refreshState === 'failed') refresh.reject(new Error('focus unavailable'))
    await flushPromises()
    initial.resolve({ data: assignment })
    await flushPromises()
    expect(wrapper.get('h1').text()).toBe('请求隔离作业')
    expect(wrapper.get('#code-editor').element.value).toBe('starter_10')
    expect(mocks.showToast).not.toHaveBeenCalled()
    if (refreshState === 'pending') {
      refresh.resolve({ data: { ...assignment, title: '聚焦更新的作业' } })
      await flushPromises()
      expect(wrapper.get('h1').text()).toBe('聚焦更新的作业')
    }
  })

  it.each([['auto', '✓ 自动判题完成'], ['ai', '✓ AI 评分完成'], [null, '✓ 评分完成']])('已评分记录按本次评分来源 %s 展示', async (source, label) => {
    mocks.myProgress.mockResolvedValue({ data: { items: [{ question_id: 10, latest_submission_id: 96, completed: true }] } })
    mocks.getResult.mockResolvedValue({ data: {
      id: 96, status: 'graded', processing_terminal: true, grading_source: source,
      score_finalized: true, score: 100, code: 'restored',
    } })
    await open()
    expect(wrapper.get('.submit-result-card').text()).toContain(label)
  })

  it('教师复核确认/调整不再显示成 AI 完成，原始建议分、最终分与修订可追溯', async () => {
    mocks.myProgress.mockResolvedValue({ data: { items: [{ question_id: 10, latest_submission_id: 96, completed: true }] } })
    const history = [
      { action: 'adjusted', label: '教师调整', score_before: 44.5533, score_after: 60, changed: true, reason: '补上关键实现步骤', result_revision: 1 },
      { action: 'adjusted', label: '教师调整', score_before: 60, score_after: 35, changed: true, reason: '核心边界仍缺失', result_revision: 2 },
    ]
    mocks.getResult.mockResolvedValue({ data: {
      id: 96, status: 'graded', processing_terminal: true, score_finalized: true,
      grading_source: 'manual', grading_source_label: '教师已调整评分',
      teacher_review_action: 'adjusted', original_ai_score: 44.5533,
      score: 35, code: 'restored', review_history: history,
      grading_breakdown: { final_score_100: 44.5533, raw_total: 44.5533, functional_score: 30 },
    } })
    await open()
    const card = wrapper.get('.submit-result-card').text()
    expect(card).toContain('✓ 教师已调整评分')
    expect(card).toContain('原始 AI 参考：44.5533 分')
    expect(card).toContain('当前最终得分：35 分')
    expect(card).toContain('教师复核记录（2 次）')
    expect(card).toContain('教师调整：44.5533 → 60 分')
    expect(card).toContain('教师调整：60 → 35 分')
    expect(card).not.toContain('补上关键实现步骤')
    expect(wrapper.text()).not.toContain('AI 评分完成')
    expect(wrapper.get('.ai-history-details').text()).toContain('原始 AI 评分详情')
    expect(wrapper.get('.ai-history-details').text()).toContain('原始 AI 参考')
    expect(wrapper.get('.ai-history-details .ai-score-value').text()).toBe('44.5533')
  })

  it('教师核对无误（不改分）主标为教师已复核，并保留未改分说明', async () => {
    mocks.myProgress.mockResolvedValue({ data: { items: [{ question_id: 10, latest_submission_id: 96, completed: true }] } })
    mocks.getResult.mockResolvedValue({ data: {
      id: 96, status: 'graded', processing_terminal: true, score_finalized: true,
      grading_source: 'manual', teacher_review_action: 'confirmed',
      original_ai_score: 78, score: 78, code: 'restored',
      review_history: [{ action: 'confirmed', score_before: 78, score_after: 78, changed: false, reason: '逐项复核证据无误' }],
    } })
    await open()
    const card = wrapper.get('.submit-result-card').text()
    expect(card).toContain('✓ 教师已复核，分数未变')
    expect(card).toContain('教师核对无误：78 分（未改分）')
    expect(card).not.toContain('AI 评分完成')
  })

  it('历史结果暂不可用，已完成题可只重查原 ID 并恢复人工零分，不显示原 AI 分', async () => {
    mocks.myProgress.mockResolvedValue({ data: { items: [{ question_id: 10, latest_submission_id: 96, completed: true }] } })
    mocks.getResult.mockRejectedValueOnce({ response: { status: 503 } }).mockResolvedValue({ data: {
      id: 96, status: 'graded', processing_terminal: true, grading_source: 'manual', score_finalized: true,
      score: 0, code: 'restored', grading_breakdown: { final_score_100: 90 },
    } })
    await open()
    expect(wrapper.get('.completed-badge').text()).toContain('已完成')
    expect(wrapper.get('.submit-tab [role="alert"]').text()).toContain('重新查询结果')
    await wrapper.get('.submit-tab [role="alert"] button').trigger('click')
    await flushPromises()
    expect(mocks.getResult.mock.calls).toEqual([[96], [96]])
    expect(mocks.submit).not.toHaveBeenCalled()
    expect(wrapper.get('#code-editor').element.value).toBe('restored')
    expect(wrapper.get('.submit-result-card').text()).toContain('教师已人工评定')
    expect(wrapper.get('.submit-result-card').text()).toContain('得分：0')
    expect(wrapper.text()).not.toContain('AI 评分完成')
    expect(wrapper.find('.ai-score').exists()).toBe(false)
  })

  it.each([[403, 1], [404, 1], [503, 5]])('轮询失败 %i 后停止，重查不会重发或覆盖之后的草稿', async (status, calls) => {
    mocks.getResult.mockRejectedValue({ response: { status } })
    await open()
    await submit()
    await vi.advanceTimersByTimeAsync(60000)
    expect(mocks.getResult).toHaveBeenCalledTimes(calls)
    expect(wrapper.find('.submit-hint:not([role="alert"])').exists()).toBe(false)
    await wrapper.get('#code-editor').setValue('after_ack')
    mocks.getResult.mockResolvedValue(result(301))
    await wrapper.get('.submit-tab [role="alert"] button').trigger('click')
    await flushPromises()
    expect(mocks.getResult).toHaveBeenLastCalledWith(301)
    expect(mocks.submit).toHaveBeenCalledTimes(1)
    expect(wrapper.get('#code-editor').element.value).toBe('after_ack')
    expect(wrapper.text()).toContain('result_301')
  })

  it('重查过程中切题，旧题错误和重查入口不会污染新题', async () => {
    const older = deferred()
    mocks.getResult.mockRejectedValueOnce({ response: { status: 403 } }).mockReturnValueOnce(older.promise)
    await open()
    await submit()
    await vi.advanceTimersByTimeAsync(1000)
    await wrapper.get('.submit-tab [role="alert"] button').trigger('click')
    await choose(1)
    older.reject(new Error('stale'))
    await flushPromises()
    await submit()
    expect(wrapper.find('.submit-tab [role="alert"]').exists()).toBe(false)
  })

  it('processing_terminal=false 覆盖旧状态；复核不把暂定分或 AI 结果认作最终分', async () => {
    const raw = { id: 301, status: 'graded', score_finalized: false, score: 90, grading_breakdown: { final_score_100: 90 } }
    mocks.getResult.mockResolvedValueOnce({ data: { ...raw, processing_terminal: false } })
      .mockResolvedValue({ data: { ...raw, processing_terminal: true } })
    await open()
    await submit()
    await vi.advanceTimersByTimeAsync(1000)
    expect(wrapper.text()).toContain('判题中...')
    expect(wrapper.find('.ai-score').exists()).toBe(false)
    await vi.advanceTimersByTimeAsync(5000)
    expect(mocks.getResult).toHaveBeenCalledTimes(2)
    expect(wrapper.get('.submit-result-card').text()).toContain('待教师复核')
    expect(wrapper.text()).not.toContain('AI 评分完成')
    expect(wrapper.text()).not.toContain('得分：90')
    expect(wrapper.find('.ai-score').exists()).toBe(false)
  })

  it('S15：提交确认弹窗明确仅提交当前题，取消不发请求，双击确认不重复提交', async () => {
    const pending = deferred()
    mocks.submit.mockReturnValue(pending.promise)
    await open()
    await wrapper.get('.btn-submit-code').trigger('click')
    await flushPromises()

    const dialog = document.body.querySelector('[role="dialog"]')
    expect(dialog).toBeTruthy()
    expect(dialog.textContent).toContain('仅提交当前第 1 题')
    dialog.querySelector('[data-cancel]')?.click()
    await flushPromises()
    expect(mocks.submit).not.toHaveBeenCalled()
    expect(document.body.querySelector('[role="dialog"]')).toBeNull()

    await wrapper.get('.btn-submit-code').trigger('click')
    await flushPromises()
    const confirmBtn = document.body.querySelector('[data-testid="confirm-submit-btn"]')
    confirmBtn.click()
    confirmBtn.click()
    await flushPromises()
    expect(mocks.submit).toHaveBeenCalledTimes(1)

    pending.resolve({ data: { id: 305 } })
    await flushPromises()
  })

  it('S15：提交超时后先查询服务器进度，若已入库则直接接管轮询而不要求重发', async () => {
    mocks.submit.mockRejectedValueOnce({ code: 'ECONNABORTED' })
    mocks.myProgress
      .mockResolvedValueOnce({ data: { items: [] } })
      .mockResolvedValueOnce({ data: { items: [{ question_id: 10, latest_submission_id: 408, status: 'queued' }] } })
    mocks.getResult.mockResolvedValue({ data: { id: 408, status: 'accepted', score: 100 } })

    await open()
    await wrapper.get('#code-editor').setValue('timeout_recovered')
    await submit()

    expect(mocks.myProgress).toHaveBeenCalledTimes(2)
    expect(mocks.submit).toHaveBeenCalledTimes(1)
    expect(dirty()).toBe(false)
    await vi.advanceTimersByTimeAsync(1000)
    await flushPromises()
    expect(mocks.getResult).toHaveBeenCalledWith(408)
  })

  it('S57：移动端切换 题目/代码/结果 标签不销毁编辑器节点、代码与光标位置', async () => {
    await open()
    const editor = wrapper.get('#code-editor')
    const domNode = editor.element
    await editor.setValue('def solve(x):\n    return x + 1')
    domNode.selectionStart = 18
    domNode.selectionEnd = 24

    const tabs = wrapper.findAll('.mobile-tabs button')
    expect(tabs.map((b) => b.text())).toEqual(['题目', '代码', '结果'])
    await tabs[0].trigger('click')
    expect(wrapper.get('.editor-wrapper').classes()).toContain('is-mobile-hidden')
    await tabs[2].trigger('click')
    expect(wrapper.get('.editor-wrapper').classes()).toContain('is-mobile-hidden')
    await tabs[1].trigger('click')

    const after = wrapper.get('#code-editor').element
    expect(after).toBe(domNode)
    expect(after.value).toBe('def solve(x):\n    return x + 1')
    expect(after.selectionStart).toBe(18)
    expect(after.selectionEnd).toBe(24)
    expect(wrapper.get('.editor-wrapper').classes()).not.toContain('is-mobile-hidden')
  })

  it('P2-36：后端返回 400 MAX_ATTEMPTS_REACHED 时自动刷新 myProgress 提交进度', async () => {
    mocks.myProgress
      .mockResolvedValueOnce({ data: { items: [{ question_id: 10, attempts_used: 2, max_attempts: 3 }] } })
      .mockResolvedValueOnce({ data: { items: [{ question_id: 10, attempts_used: 3, max_attempts: 3 }] } })
    mocks.submit.mockRejectedValueOnce({
      response: {
        status: 400,
        data: { detail: { code: 'MAX_ATTEMPTS_REACHED', message: '已达到最大提交次数' } },
      },
    })
    await open()
    await wrapper.get('#code-editor').setValue('print(1)')
    await submit()
    await flushPromises()
    expect(mocks.myProgress).toHaveBeenCalledTimes(2)
  })
})
