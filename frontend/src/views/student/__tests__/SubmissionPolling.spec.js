import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

vi.mock('vue-router', () => ({ useRoute: () => ({ params: { id: '1' } }), useRouter: () => ({}) }))
vi.mock('../../../api/judge.js', () => ({ judgeAPI: { getResult: vi.fn() } }))
vi.mock('../../../api/appeals.js', () => ({ appealsAPI: { create: vi.fn() } }))
import { judgeAPI } from '../../../api/judge.js'
import { appealsAPI } from '../../../api/appeals.js'
import SubmissionView from '../SubmissionView.vue'

let wrapper
const open = async () => {
  const pinia = createPinia()
  setActivePinia(pinia)
  wrapper = mount(SubmissionView, { global: { plugins: [pinia], stubs: { AppLayout: { template: '<main><slot /></main>' }, StudentAIGradingResult: true } } })
  await flushPromises()
}
beforeEach(() => {
  vi.useFakeTimers()
  vi.clearAllMocks()
  vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible')
})
afterEach(() => { wrapper?.unmount(); vi.restoreAllMocks(); vi.useRealTimers() })

it.each([403, 404])('stops permanent %s responses with an actionable error', async status => {
  judgeAPI.getResult.mockRejectedValue({ response: { status } })
  await open()
  await vi.advanceTimersByTimeAsync(60000)
  expect(judgeAPI.getResult).toHaveBeenCalledTimes(1)
  expect(wrapper.find('[role="alert"]').exists()).toBe(true)
  expect(wrapper.text()).not.toContain('正在读取提交结果')
})

it('backs off five failures then allows an explicit retry to completion', async () => {
  judgeAPI.getResult.mockRejectedValue({ response: { status: 503 } })
  await open()
  await vi.advanceTimersByTimeAsync(60000)
  expect(judgeAPI.getResult).toHaveBeenCalledTimes(5)
  judgeAPI.getResult.mockResolvedValue({ data: { id: 1, status: 'accepted' } })
  await wrapper.get('[role="alert"] button').trigger('click')
  await flushPromises()
  await vi.advanceTimersByTimeAsync(10000)
  expect(judgeAPI.getResult).toHaveBeenCalledTimes(6)
  expect(wrapper.find('[role="alert"]').exists()).toBe(false)
})

it('never overlaps a slow request and stops after unmount', async () => {
  let resolve
  judgeAPI.getResult.mockImplementation(() => new Promise(done => { resolve = done }))
  await open()
  await vi.advanceTimersByTimeAsync(10000)
  expect(judgeAPI.getResult).toHaveBeenCalledTimes(1)
  wrapper.unmount()
  resolve({ data: { id: 1, status: 'queued' } })
  await flushPromises()
  await vi.advanceTimersByTimeAsync(10000)
  expect(judgeAPI.getResult).toHaveBeenCalledTimes(1)
})

it('pauses hidden pages and resumes on visibility', async () => {
  judgeAPI.getResult.mockResolvedValue({ data: { id: 1, status: 'queued' } })
  await open()
  vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden')
  document.dispatchEvent(new Event('visibilitychange'))
  await vi.advanceTimersByTimeAsync(10000)
  expect(judgeAPI.getResult).toHaveBeenCalledTimes(1)
  vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible')
  document.dispatchEvent(new Event('visibilitychange'))
  await flushPromises()
  expect(judgeAPI.getResult).toHaveBeenCalledTimes(2)
})

it('waits for AI details on graded results', async () => {
  judgeAPI.getResult.mockResolvedValueOnce({ data: { id: 1, status: 'graded' } })
    .mockResolvedValue({ data: { id: 1, status: 'graded', grading_breakdown: {} } })
  await open()
  await vi.advanceTimersByTimeAsync(1500)
  await vi.advanceTimersByTimeAsync(6000)
  expect(judgeAPI.getResult).toHaveBeenCalledTimes(2)
})


// A06：人工定分 / 进入复核的后端终态必须停止轮询，并给出可读说明
it('人工定分（grading_source=manual）停止轮询并提示教师已定分', async () => {
  judgeAPI.getResult.mockResolvedValue({ data: {
    id: 1, question_id: 3, student_id: 9, code: 'def f(): pass',
    status: 'succeeded', grading_status: 'completed', score: 88,
    processing_terminal: true, score_finalized: true, grading_source: 'manual',
    manual_review: { score: 88, reason: '人工复核' },
  } })
  await open()
  await vi.advanceTimersByTimeAsync(60000)
  expect(judgeAPI.getResult).toHaveBeenCalledTimes(1), '终态后不得继续轮询'
  expect(wrapper.get('[data-testid="grading-state"]').text()).toContain('人工评定最终分')
  expect(wrapper.text()).toContain('88')
})

it.each([
  ['adjusted', '教师已调整评分', '原始 AI 参考：', '教师调整：44.5533 → 60 分'],
  ['confirmed', '教师已复核，分数未变', '原始 AI 参考：', '教师核对无误：44.5533 分（未改分）'],
])('教师复核轨迹优先于旧 AI 完成文案：%s', async (action, label, reference, historyText) => {
  judgeAPI.getResult.mockResolvedValue({ data: {
    id: 1, question_id: 3, student_id: 9, code: 'def f(): pass',
    status: 'graded', grading_status: 'completed',
    score: action === 'adjusted' ? 60 : 44.5533,
    processing_terminal: true, score_finalized: true,
    grading_source: 'manual', grading_source_label: label,
    teacher_review_action: action, original_ai_score: 44.5533,
    review_history: [{
      action, score_before: 44.5533, score_after: action === 'adjusted' ? 60 : 44.5533,
      changed: action === 'adjusted', reason: '教师逐项复核',
    }],
    diagnostic: { code: 'MISSING_GRADING_BASELINE', message: '缺少可信评分版本，已转人工复核' },
    grading_breakdown: { final_score_100: 44.5533, raw_total: 44.5533 },
    manual_review: { score: action === 'adjusted' ? 60 : 44.5533, reason: '教师逐项复核' },
  } })
  await open()
  expect(wrapper.get('.badge').text()).toContain(label)
  const evidence = wrapper.get('[data-testid="teacher-review-evidence"]').text()
  expect(evidence).toContain(reference)
  expect(evidence).toContain(historyText)
  expect(wrapper.text()).not.toContain('AI 评分完成')
  expect(wrapper.get('[data-testid="grading-state"]').text()).not.toContain('缺少可信评分版本')
  expect(wrapper.get('.diagnostic-history').text()).toContain('缺少可信评分版本')
  const historical = wrapper.get('.ai-history-details').findComponent({ name: 'StudentAIGradingResult' })
  expect(historical.exists()).toBe(true)
  expect(historical.props()).toMatchObject({
    heading: '原始 AI 评分详情', scoreLabel: '原始 AI 参考',
    breakdown: { final_score_100: 44.5533 },
  })
  expect(wrapper.find('.appeal-trigger').exists()).toBe(false)
})

it('进入人工复核（终态但未定分）停止轮询并提示无需等待', async () => {
  judgeAPI.getResult.mockResolvedValue({ data: {
    id: 1, question_id: 3, student_id: 9, code: 'def f(): pass',
    status: 'succeeded', grading_status: 'completed', score: null,
    processing_terminal: true, score_finalized: false, grading_source: 'auto',
  } })
  await open()
  await vi.advanceTimersByTimeAsync(60000)
  expect(judgeAPI.getResult).toHaveBeenCalledTimes(1)
  expect(wrapper.get('[data-testid="grading-state"]').text()).toContain('人工复核')
})

it('仍在判题（非终态）继续轮询', async () => {
  judgeAPI.getResult.mockResolvedValue({ data: {
    id: 1, question_id: 3, student_id: 9, code: 'def f(): pass',
    status: 'running', grading_status: 'running', score: null,
    processing_terminal: false, score_finalized: false,
  } })
  await open()
  await vi.advanceTimersByTimeAsync(60000)
  expect(judgeAPI.getResult.mock.calls.length).toBeGreaterThan(1)
})

it('人工定分覆盖已有 AI 明细时，只显示人工最终分，0 分仍可见', async () => {
  judgeAPI.getResult.mockResolvedValue({ data: {
    id: 1, status: 'graded', processing_terminal: true, grading_source: 'manual',
    score_finalized: true, score: 0, grading_breakdown: { final_score_100: 90 },
  } })
  await open()
  expect(wrapper.text()).toContain('得分：0')
  expect(wrapper.text()).not.toContain('AI 评分完成')
  expect(wrapper.findComponent({ name: 'StudentAIGradingResult' }).exists()).toBe(false)
})

it('明确非终态的旧结果继续查，进入复核后不将历史分作为最终分', async () => {
  const pending = { id: 1, status: 'graded', score: 90, score_finalized: false, grading_breakdown: { final_score_100: 90 } }
  judgeAPI.getResult.mockResolvedValueOnce({ data: { ...pending, processing_terminal: false } })
    .mockResolvedValue({ data: { ...pending, processing_terminal: true } })
  await open()
  expect(wrapper.get('.polling-hint').text()).toContain('自动刷新')
  expect(wrapper.text()).not.toContain('得分：90')
  expect(wrapper.findComponent({ name: 'StudentAIGradingResult' }).exists()).toBe(false)
  await vi.advanceTimersByTimeAsync(3000)
  expect(judgeAPI.getResult).toHaveBeenCalledTimes(2)
  expect(wrapper.get('.badge').text()).toContain('待教师复核')
  expect(wrapper.text()).not.toContain('得分：90')
  expect(wrapper.findComponent({ name: 'StudentAIGradingResult' }).exists()).toBe(false)
})

it('判题系统错误不冒充等待人工复核', async () => {
  judgeAPI.getResult.mockResolvedValue({ data: {
    id: 1, status: 'system_error', grading_status: 'system_error', processing_terminal: true, score_finalized: false,
  } })
  await open()
  expect(wrapper.get('.badge').text()).toContain('系统错误')
  expect(wrapper.text()).not.toContain('人工复核')
})

it.each([
  ['auto', '自动判题完成'],
  [null, '评分完成'],
])('S17：grading_source=%s 的 graded 结果按真实来源展示，不误标为 AI 且不提供 AI 异议入口', async (source, expected) => {
  judgeAPI.getResult.mockResolvedValue({ data: {
    id: 1, status: 'graded', processing_terminal: true, score_finalized: true,
    grading_source: source, score: 92,
  } })
  await open()
  expect(wrapper.get('.badge').text()).toContain(expected)
  expect(wrapper.text()).not.toContain('AI 评分完成')
  expect(wrapper.find('.appeal-trigger').exists()).toBe(false)
})

it('重新打开 AI 已定分的提交仍可查异议历史，不必再提交一次', async () => {
  judgeAPI.getResult.mockResolvedValue({ data: {
    id: 1, status: 'graded', processing_terminal: true, score_finalized: true,
    grading_source: 'ai', score: 72,
  } })
  await open()
  expect(wrapper.findAll('button').some(btn => btn.text() === '查看本次异议记录')).toBe(true)
  expect(appealsAPI.create).not.toHaveBeenCalled()
})

it('S17：诊断文本过滤宿主机路径与内部协议标记，AI 已定分提交可发起异议', async () => {
  appealsAPI.create.mockResolvedValue({ data: { id: 77 } })
  judgeAPI.getResult.mockResolvedValue({ data: {
    id: 1, status: 'graded', processing_terminal: true, score_finalized: true,
    grading_source: 'ai', score: 78,
    grading_breakdown: { final_score_100: 78 },
    diagnostic: {
      message: [
        'Traceback (most recent call last):',
        '__DAI_RESULT__ secret_payload=123',
        'File "/app/backend/runner.py", line 12: C:\\Users\\secret\\a.py ZeroDivisionError: 除以零',
      ].join('\n'),
    },
  } })
  await open()
  expect(wrapper.text()).not.toContain('Traceback')
  expect(wrapper.text()).not.toContain('secret_payload')
  expect(wrapper.text()).not.toContain('/app/backend')
  expect(wrapper.text()).not.toContain('C:\\Users\\secret')
  expect(wrapper.text()).not.toContain('__DAI_RESULT__')
  expect(wrapper.text()).toContain('除以零')

  await wrapper.get('.appeal-trigger').trigger('click')
  await flushPromises()
  const textarea = document.body.querySelector('#submission-appeal-reason')
  expect(textarea).toBeTruthy()
  textarea.value = '我的代码已处理边界情况，请求教师结合评分细则重新复核本次 AI 扣分依据。'
  textarea.dispatchEvent(new Event('input'))
  await flushPromises()
  const submitBtn = Array.from(document.body.querySelectorAll('[role="dialog"] button'))
    .find((btn) => btn.textContent.includes('提交异议'))
  expect(submitBtn?.disabled).toBe(false)
  submitBtn.click()
  await flushPromises()
  expect(appealsAPI.create).toHaveBeenCalledWith({
    target_kind: 'submission',
    target_id: 1,
    reason: '我的代码已处理边界情况，请求教师结合评分细则重新复核本次 AI 扣分依据。',
  })
  expect(wrapper.text()).toContain('已提交成绩异议')
})
