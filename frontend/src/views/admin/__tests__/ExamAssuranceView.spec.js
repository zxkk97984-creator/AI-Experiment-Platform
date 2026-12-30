import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const assuranceMock = vi.hoisted(() => vi.fn())
const pushMock = vi.hoisted(() => vi.fn())
const routeState = vi.hoisted(() => ({
  path: '/teacher/exams/7/assurance',
  query: {},
  params: { id: '7' },
}))

vi.mock('vue-router', () => ({
  useRoute: () => routeState,
  useRouter: () => ({ push: pushMock, replace: vi.fn() }),
}))
vi.mock('../../../api/exams.js', () => ({
  examsAPI: { assurance: assuranceMock },
}))

import ExamAssuranceView from '../ExamAssuranceView.vue'

const payload = {
  exam_id: 7,
  title: '期末模拟考',
  course_id: 1,
  offering_id: 2,
  status: 'published',
  timing_mode: 'unified',
  counts: {
    expected: 40, started: 38, in_progress: 5, save_abnormal: 2, save_recovered: 1,
    no_change: 1, timeout_pending: 1, submitted: 10, grading: 12, graded: 20,
    pending_grading: 22, pending_review: 3, review_required: 3,
  },
  rates: {
    save_request_failure_rate: 0.04, item_failure_rate: 0.02, affected_ratio: 0.0526,
    denominator_status: { save_requests: 'value', items: 'value', started: 'value' },
  },
  save_stats: { requests: 200, failed_requests: 8, expected_rejections: 1, items: 500, failed_items: 10,
                events_pending: 3, events_recovered: 4, events_rejected: 1 },
  alerts: { has_pending_anomaly: true, has_timeout_pending: true },
  students: [
    { submission_id: 101, student_id: 5, student_no: '20250001', name: '张三', status: 'grading',
      submission_reason: 'manual', started_at: '2026-12-29T09:00:00+00:00',
      expires_at: '2026-12-29T11:00:00+00:00', last_saved_at: '2026-12-29T09:40:00+00:00',
      submitted_at: '2026-12-29T09:45:00+00:00', graded_at: null, write_generation: 1,
      max_answer_version: 4, last_answer_change_at: null, save_anomaly_questions: 2, score: null, pending: false },
  ],
  events: [
    { id: 1, exam_id: 7, submission_id: 101, question_id: 3, request_id: 'req_fail_1', item_seq: 0,
      entry: 'save_answer', write_generation: 1, expected_version: 2, server_version: 3,
      error_code: 'ANSWER_VERSION_CONFLICT', outcome: 'pending', occurred_at: '2026-12-29T09:30:00+00:00',
      recovered_at: null, recovery_basis: null, detail: {} },
    { id: 2, exam_id: 7, submission_id: 102, question_id: 4, request_id: 'req_fail_2', item_seq: 0,
      entry: 'save_answer_batch', write_generation: 1, expected_version: 1, server_version: 2,
      error_code: 'ANSWER_VERSION_CONFLICT', outcome: 'recovered', occurred_at: '2026-12-29T09:31:00+00:00',
      recovered_at: '2026-12-29T09:32:00+00:00', recovery_basis: 'batch_save_v3', detail: {} },
  ],
}

function mountView(examId = 7) {
  return mount(ExamAssuranceView, {
    props: { examId },
    global: { stubs: { AppLayout: { template: '<div><slot /></div>' } } },
  })
}

describe('ExamAssuranceView', () => {
  beforeEach(() => {
    assuranceMock.mockReset()
    pushMock.mockReset()
    routeState.path = '/teacher/exams/7/assurance'
    assuranceMock.mockResolvedValue({ data: payload })
  })

  it('展示应考/开考/保存异常/交卷中/超时待收/待评分/待复核人数与口径', async () => {
    const wrapper = mountView()
    await flushPromises()
    expect(assuranceMock).toHaveBeenCalledWith(7)
    expect(wrapper.text()).toContain('期末模拟考 · 考试保障')
    expect(wrapper.find('[data-count="expected"]').text()).toContain('40')
    expect(wrapper.find('[data-count="save_abnormal"]').text()).toContain('2')
    expect(wrapper.find('[data-count="timeout_pending"]').text()).toContain('1')
    expect(wrapper.find('[data-count="pending_grading"]').text()).toContain('22')
    expect(wrapper.find('[data-count="pending_review"]').text()).toContain('3')
    expect(wrapper.text()).toContain('4.0%')
    expect(wrapper.text()).toContain('2.0%')
    expect(wrapper.text()).toContain('未恢复的保存异常')
    expect(wrapper.text()).toContain('张三')
    expect(wrapper.text()).toContain('ANSWER_VERSION_CONFLICT')
    expect(wrapper.text()).toContain('已恢复')
    expect(wrapper.text()).toContain('batch_save_v3')
    expect(wrapper.text()).toContain('req_fail_1')
  })

  it('无分母时显示「无分母」而不是 0', async () => {
    assuranceMock.mockResolvedValue({
      data: { ...payload, rates: { save_request_failure_rate: null, item_failure_rate: null,
        affected_ratio: null, denominator_status: { save_requests: 'no_denominator' } }, events: [], students: [], alerts: {} },
    })
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('无分母')
    expect(wrapper.text()).toContain('尚无开考记录')
    expect(wrapper.text()).toContain('暂无保存异常记录')
  })

  it('越权/跨班 403 明确提示，重试后恢复并可切换考试重新加载', async () => {
    assuranceMock.mockRejectedValueOnce({ response: { status: 403, data: { detail: { message: '无权查看该考试保障视图' } } } })
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('无权查看该考试保障视图')
    expect(wrapper.find('[data-count="expected"]').exists()).toBe(false)
    assuranceMock.mockResolvedValue({ data: payload })
    await wrapper.findAll('button').find(b => b.text() === '重试').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('张三')
    assuranceMock.mockResolvedValue({ data: { ...payload, title: '补考场', exam_id: 9 } })
    await wrapper.setProps({ examId: 9 })
    await flushPromises()
    expect(assuranceMock).toHaveBeenLastCalledWith(9)
    expect(wrapper.text()).toContain('补考场')
  })

  it('刷新失败保留上次结果并显示请求编号；迟到响应丢弃', async () => {
    const wrapper = mountView()
    await flushPromises()
    assuranceMock.mockRejectedValueOnce({ response: { status: 500, headers: { 'x-request-id': 'req_err_9' },
      data: { detail: { message: '服务暂不可用' } } } })
    await wrapper.findAll('button').find(b => b.text() === '刷新').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('服务暂不可用')
    expect(wrapper.text()).toContain('req_err_9')
    expect(wrapper.text()).toContain('张三')

    let resolveSlow
    assuranceMock.mockImplementationOnce(() => new Promise((r) => { resolveSlow = r }))
      .mockResolvedValueOnce({ data: { ...payload, title: '最新场次' } })
    await wrapper.setProps({ examId: 10 })
    await wrapper.setProps({ examId: 11 })
    await flushPromises()
    expect(wrapper.text()).toContain('最新场次')
    resolveSlow({ data: { ...payload, title: '过期场次' } })
    await flushPromises()
    expect(wrapper.text()).not.toContain('过期场次')
  })

  it('管理员路由下点击「返回运行监控」跳转到运行监控考试保障深链', async () => {
    routeState.path = '/admin/exams/33/assurance'
    assuranceMock.mockResolvedValue({ data: { ...payload, exam_id: 33, title: '期末统考' } })
    const wrapper = mountView(33)
    await flushPromises()
    expect(assuranceMock).toHaveBeenCalledWith(33)
    const back = wrapper.findAll('button').find(b => b.text() === '返回运行监控')
    expect(back).toBeTruthy()
    await back.trigger('click')
    expect(pushMock).toHaveBeenCalledWith({
      path: '/admin/monitoring',
      query: { tab: 'exams', exam: '33' },
    })
  })
})
