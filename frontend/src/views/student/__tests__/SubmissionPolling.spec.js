import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

vi.mock('vue-router', () => ({ useRoute: () => ({ params: { id: '1' } }), useRouter: () => ({}) }))
vi.mock('../../../api/judge.js', () => ({ judgeAPI: { getResult: vi.fn() } }))
import { judgeAPI } from '../../../api/judge.js'
import SubmissionView from '../SubmissionView.vue'

let wrapper
const open = async () => {
  wrapper = mount(SubmissionView, { global: { stubs: { AppLayout: { template: '<main><slot /></main>' }, StudentAIGradingResult: true } } })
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
