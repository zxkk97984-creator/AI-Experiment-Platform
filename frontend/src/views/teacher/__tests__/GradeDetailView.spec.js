import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const detailMock = vi.hoisted(() => vi.fn())
const updateScoreMock = vi.hoisted(() => vi.fn())
const updateQuestionScoreMock = vi.hoisted(() => vi.fn())

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { id: '5', submissionId: '7' } }),
  useRouter: () => ({ push: vi.fn() }),
  createRouter: () => ({ beforeEach: vi.fn(), afterEach: vi.fn(), currentRoute: { value: {} }, push: vi.fn() }),
  createWebHistory: () => ({}),
}))
vi.mock('../../../api/exams.js', () => ({
  examsAPI: { getGradeDetail: detailMock, updateGradeAnswerScore: updateScoreMock, updateGradeQuestionScore: updateQuestionScoreMock },
}))
vi.mock('../../../stores/app.js', () => ({ useAppStore: () => ({ showToast: vi.fn() }) }))

import GradeDetailView from '../GradeDetailView.vue'

function detailPayload() {
  return {
    exam: { title: 'Python期中测验', course_title: 'Python程序设计' },
    student: { name: '爱丽丝', number: '2023001' },
    submission: { score: 92, status: 'graded', submitted_at: '2026-08-09T10:00:00Z', elapsed_minutes: 45 },
    analysis: { objective_score: 32, objective_total: 40, code_score: 60, code_total: 60, question_count: 1, correct_count: 0 },
    questions: [{
      id: 1, exam_id: 5, question_type: 'single_choice', prompt: 'Python关键字是什么？',
      points: 10, order_index: 0, options: { A: 'def', B: 'class' }, correct_answer: { correct: ['B'] },
    }],
    answers: [{ id: 1, question_id: 1, order_index: 0, question_type: 'single_choice', prompt: 'Python关键字是什么？', points: 10, score: 8, result_revision: 3, selected_options: ['A'] }],
  }
}

async function openDialogFor(wrapper, value = '7.5') {
  const input = wrapper.find('input[type="text"]')
  await input.setValue(value)
  await input.trigger('change')
  await flushPromises()
}

describe('学生成绩详情', () => {
  beforeEach(() => {
    detailMock.mockReset().mockResolvedValue({ data: detailPayload() })
    updateScoreMock.mockReset()
    updateQuestionScoreMock.mockReset()
  })

  async function showReport(payload) {
    if (payload) detailMock.mockResolvedValueOnce({ data: payload })
    const wrapper = mount(GradeDetailView, { global: { stubs: { AppLayout: { template: '<div><slot /></div>' } } } })
    await flushPromises()
    return wrapper
  }

  it('首次读取失败不展示虚假的完成结论，重试后恢复', async () => {
    detailMock.mockRejectedValueOnce(new Error('offline'))
    const wrapper = await showReport()
    expect(wrapper.find('.detail-page').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('已完成')
    await wrapper.get('.detail-error .retry-btn').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('爱丽丝')
  })

  it.each([[0, '0%'], [10, '100%'], [5.99, '59.9%']])('已完成且得分 %s：按实际满分显示得分率，不生成排名', async (score, rate) => {
    const data = detailPayload()
    data.submission.score = score
    const wrapper = await showReport(data)
    const analysis = wrapper.get('.analysis-grid').text()
    expect(analysis).not.toContain('超过参考')
    expect(analysis).toContain('得分率' + rate)
    if (score < 6) expect(analysis).toContain('待提升')
  })

  it.each([['started', '进行中'], ['submitted', '已交卷'], ['grading', '评分中'], ['review_required', '待复核']])(
    '%s 保留真实状态，未出分不评价成绩水平', async (status, label) => {
      const data = detailPayload()
      data.submission = { status, score: null }
      const wrapper = await showReport(data)
      expect(wrapper.get('.complete-pill').text()).toBe(label)
      expect(wrapper.text()).not.toContain('待提升')
      expect(wrapper.text()).not.toContain('系统已完成')
      expect(wrapper.get('.score-edit input').element.disabled).toBe(status !== 'review_required')
    },
  )

  it('快照缺失时不把满分当零或把零分判正确', async () => {
    const data = detailPayload()
    data.submission.points_snapshot_complete = false
    data.questions[0].points = null
    data.answers[0].score = 0
    const wrapper = await showReport(data)
    expect(wrapper.get('.question-points').text()).not.toContain('满分 0 分')
    expect(wrapper.get('.answer-state').text()).toBe('待核对')
    expect(wrapper.get('.score-edit input').element.disabled).toBe(true)
    expect(wrapper.find('.analysis-grid').exists()).toBe(false)
  })

  it('改分弹窗引用试卷中的显示题号，而非不连续的排序键', async () => {
    const data = detailPayload()
    data.questions[0].order_index = 12
    const wrapper = await showReport(data)
    await openDialogFor(wrapper)
    expect(wrapper.get('.question-index').text()).toBe('01')
    expect(wrapper.get('.score-dialog__summary').text()).toContain('第 1 题')
  })

  it.each([
    { response: { status: 409, data: { detail: { code: 'RESULT_REVISION_CONFLICT', message: '答案结果已更新' } } } },
    new Error('network'),
  ])('版本冲突或回执中断后只重读，用户再次确认才提交最新版本', async (error) => {
    const wrapper = await showReport()
    const latest = detailPayload()
    latest.answers[0].score = 6
    latest.answers[0].result_revision = 4
    detailMock.mockResolvedValueOnce({ data: latest })
    updateScoreMock.mockRejectedValueOnce(error).mockResolvedValueOnce({ data: latest })
    await openDialogFor(wrapper)
    await wrapper.get('textarea').setValue('人工确认改分理由')
    await wrapper.get('.score-dialog__actions .btn-primary').trigger('click')
    await flushPromises()
    expect(updateScoreMock).toHaveBeenCalledTimes(1)
    expect(wrapper.get('.score-edit input').element.value).toBe('6')
    expect(wrapper.get('.score-notice').text()).toContain('核对')
    await openDialogFor(wrapper, '9')
    await wrapper.get('textarea').setValue('按最新记录复核')
    await wrapper.get('.score-dialog__actions .btn-primary').trigger('click')
    await flushPromises()
    expect(updateScoreMock).toHaveBeenLastCalledWith('5', '7', 1, 9, '按最新记录复核', 4)
  })

  it('不确定改分结果且刷新失败时隐藏旧试卷，不能重发旧版本', async () => {
    const wrapper = await showReport()
    detailMock.mockRejectedValueOnce(new Error('offline'))
    updateScoreMock.mockRejectedValueOnce(new Error('offline'))
    await openDialogFor(wrapper)
    await wrapper.get('textarea').setValue('核对失联响应')
    await wrapper.get('.score-dialog__actions .btn-primary').trigger('click')
    await flushPromises()
    expect(wrapper.find('.score-edit input').exists()).toBe(false)
    await wrapper.get('.retry-btn').trigger('click')
    await flushPromises()
    expect(wrapper.get('.score-notice').text()).toContain('核对')
    expect(updateScoreMock).toHaveBeenCalledTimes(1)
  })

  it('按试卷讲评版式展示题目、标准答案与学生作答', async () => {
    const wrapper = mount(GradeDetailView, { global: { stubs: { AppLayout: { template: '<div><slot /></div>' } } } })
    await flushPromises()
    expect(wrapper.text()).toContain('学生成绩详情')
    expect(wrapper.text()).toContain('爱丽丝')
    expect(wrapper.text()).toContain('客观题得分')
    expect(wrapper.text()).toContain('题目得分明细')
    expect(wrapper.text()).toContain('试卷讲评')
    expect(wrapper.text()).toContain('Python关键字是什么？')
    expect(wrapper.text()).toContain('标准答案')
    expect(wrapper.text()).toContain('学生作答')
    expect(wrapper.text()).toContain('A')
  })

  it('修改分数时必须填写理由，确认后携带理由调用接口', async () => {
    updateScoreMock.mockResolvedValue({
      data: { ...detailPayload(), submission: { ...detailPayload().submission, score: 89.5 }, answers: [{ ...detailPayload().answers[0], score: 7.5, manual_score_reason: '学生部分正确' }] },
    })
    const wrapper = mount(GradeDetailView, { global: { stubs: { AppLayout: { template: '<div><slot /></div>' } } } })
    await flushPromises()

    await openDialogFor(wrapper)
    expect(wrapper.text()).toContain('确认修改分数')
    expect(wrapper.text()).toContain('改分理由')

    await wrapper.find('.score-dialog__actions .btn-primary').trigger('click')
    expect(updateScoreMock).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('请填写改分理由')

    await wrapper.find('textarea').setValue('学生部分正确')
    await wrapper.find('.score-dialog__actions .btn-primary').trigger('click')
    await flushPromises()

    expect(updateScoreMock).toHaveBeenCalledWith('5', '7', 1, 7.5, '学生部分正确', 3)
    expect(wrapper.find('input[type="text"]').element.value).toBe('7.5')
    expect(wrapper.text()).toContain('得分：7.5 / 10')
  })

  it('取消修改会恢复输入框原分数，不调用接口', async () => {
    const wrapper = mount(GradeDetailView, { global: { stubs: { AppLayout: { template: '<div><slot /></div>' } } } })
    await flushPromises()

    await openDialogFor(wrapper, '9')
    await wrapper.find('.score-dialog__actions .btn-ghost').trigger('click')
    await flushPromises()

    expect(updateScoreMock).not.toHaveBeenCalled()
    expect(wrapper.find('input[type="text"]').element.value).toBe('8')
  })

  it('没有答题记录时可通过 questionId 直接给分并携带理由', async () => {
    const base = detailPayload()
    detailMock.mockResolvedValue({ data: { ...base, answers: [] } })
    updateQuestionScoreMock.mockResolvedValue({
      data: {
        ...base,
        submission: { ...base.submission, score: 5 },
        answers: [{ id: 22, question_id: 1, order_index: 0, question_type: 'single_choice', prompt: 'Python关键字是什么？', points: 10, score: 5, selected_options: null, manual_score_reason: '整题未作答' }],
      },
    })
    const wrapper = mount(GradeDetailView, { global: { stubs: { AppLayout: { template: '<div><slot /></div>' } } } })
    await flushPromises()

    await openDialogFor(wrapper, '5')
    await wrapper.find('textarea').setValue('整题未作答')
    await wrapper.find('.score-dialog__actions .btn-primary').trigger('click')
    await flushPromises()
    expect(updateQuestionScoreMock).toHaveBeenCalledWith('5', '7', 1, 5, '整题未作答', 0)
  })

  it('无失效的「导出报告」按钮，打印按钮调用 window.print', async () => {
    const printSpy = vi.spyOn(window, 'print').mockImplementation(() => {})
    const wrapper = mount(GradeDetailView, { global: { stubs: { AppLayout: { template: '<div><slot /></div>' } } } })
    await flushPromises()

    expect(wrapper.findAll('button').some((button) => button.text().includes('导出报告'))).toBe(false)

    const printButton = wrapper.findAll('button').find((button) => button.text().includes('打印 / 保存 PDF'))
    expect(printButton).toBeDefined()
    await printButton.trigger('click')
    expect(printSpy).toHaveBeenCalledTimes(1)
    printSpy.mockRestore()
  })
})
