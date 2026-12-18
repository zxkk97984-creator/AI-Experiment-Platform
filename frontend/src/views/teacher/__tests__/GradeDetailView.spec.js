/**
 * E08 答卷详情：A01 答卷目录 + 原始答卷快照 + 评分依据；
 * 保留逐题改分（理由/结果修订号/冲突后重读不重发）、编程/填空/AI 评分展示、打印与返回；
 * 权限失败不展示任何旧数据；改分使用单层 TeacherDialog。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const detailMock = vi.hoisted(() => vi.fn())
const updateScoreMock = vi.hoisted(() => vi.fn())
const updateQuestionScoreMock = vi.hoisted(() => vi.fn())
const pushMock = vi.hoisted(() => vi.fn())
const toastMock = vi.hoisted(() => vi.fn())

vi.mock('vue-router', () => ({
  useRoute: () => ({ path: '/teacher/exams/5/grades/7', params: { id: '5', submissionId: '7' }, query: {} }),
  useRouter: () => ({ push: pushMock }),
  createRouter: () => ({ beforeEach: vi.fn(), afterEach: vi.fn(), currentRoute: { value: {} }, push: vi.fn() }),
  createWebHistory: () => ({}),
}))
vi.mock('../../../api/exams.js', () => ({
  examsAPI: { getGradeDetail: detailMock, updateGradeAnswerScore: updateScoreMock, updateGradeQuestionScore: updateQuestionScoreMock },
}))
vi.mock('../../../stores/app.js', () => ({ useAppStore: () => ({ showToast: toastMock }) }))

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

describe('E08 答卷详情 GradeDetailView', () => {
  beforeEach(() => {
    detailMock.mockReset().mockResolvedValue({ data: detailPayload() })
    updateScoreMock.mockReset()
    updateQuestionScoreMock.mockReset()
    pushMock.mockClear()
    toastMock.mockClear()
  })

  async function showReport(payload) {
    if (payload) detailMock.mockResolvedValueOnce({ data: payload })
    const wrapper = mount(GradeDetailView, { attachTo: document.body, global: { stubs: { AppLayout: { template: '<div><slot /></div>' }, Teleport: true } } })
    await flushPromises()
    return wrapper
  }

  it('首次读取失败不展示虚假完成结论或旧考生数据，重试后恢复', async () => {
    detailMock.mockRejectedValueOnce({ response: { status: 403 } })
    const wrapper = await showReport()
    expect(wrapper.find('.detail-shell').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('已完成')
    expect(wrapper.text()).not.toContain('爱丽丝')
    expect(wrapper.get('.detail-error').text()).toContain('如无权限查看，本页不会展示其他考生数据')
    await wrapper.get('.detail-error .retry-btn').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('爱丽丝')
    wrapper.unmount()
  })

  it.each([[0, '0%'], [10, '100%'], [5.99, '59.9%']])('已完成且得分 %s：按实际满分显示得分率，不生成排名', async (score, rate) => {
    const data = detailPayload()
    data.submission.score = score
    const wrapper = await showReport(data)
    const analysis = wrapper.get('.analysis-grid').text()
    expect(analysis).not.toContain('超过参考')
    expect(analysis).toContain('得分率' + rate)
    if (score < 6) expect(analysis).toContain('待提升')
    wrapper.unmount()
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
      wrapper.unmount()
    },
  )

  it('快照缺失时不把满分当零或把零分判正确，也不显示成绩分析', async () => {
    const data = detailPayload()
    data.submission.points_snapshot_complete = false
    data.questions[0].points = null
    data.answers[0].score = 0
    const wrapper = await showReport(data)
    expect(wrapper.get('.question-points').text()).not.toContain('满分 0 分')
    expect(wrapper.get('.answer-state').text()).toBe('待核对')
    expect(wrapper.get('.score-edit input').element.disabled).toBe(true)
    expect(wrapper.find('.analysis-grid').exists()).toBe(false)
    expect(wrapper.get('.snapshot-warning').text()).toContain('不会使用当前题目分值代替')
    expect(wrapper.get('.basis-list').text()).toContain('原始分')
    wrapper.unmount()
  })

  it('改分弹窗引用试卷中的显示题号，而非不连续的排序键', async () => {
    const data = detailPayload()
    data.questions[0].order_index = 12
    const wrapper = await showReport(data)
    await openDialogFor(wrapper)
    expect(wrapper.get('.question-index').text()).toBe('01')
    expect(wrapper.get('.score-dialog__summary').text()).toContain('第 1 题')
    expect(wrapper.findAll('.ta-dialog')).toHaveLength(1)
    wrapper.unmount()
  })

  it.each([
    { response: { status: 409, data: { detail: { code: 'RESULT_REVISION_CONFLICT', message: '答案结果已更新' } } } },
    new Error('network'),
  ])('版本冲突或回执中断后只重读，不自动重发；用户再次确认才携带最新版本提交', async (error) => {
    const wrapper = await showReport()
    const latest = detailPayload()
    latest.answers[0].score = 6
    latest.answers[0].result_revision = 4
    detailMock.mockResolvedValueOnce({ data: latest })
    updateScoreMock.mockRejectedValueOnce(error).mockResolvedValueOnce({ data: latest })
    await openDialogFor(wrapper)
    await wrapper.get('textarea').setValue('人工确认改分理由')
    await wrapper.get('.score-dialog__actions .ta-btn-primary').trigger('click')
    await flushPromises()
    expect(updateScoreMock).toHaveBeenCalledTimes(1)
    expect(wrapper.get('.score-edit input').element.value).toBe('6')
    expect(wrapper.get('.score-notice').text()).toContain('核对')
    await openDialogFor(wrapper, '9')
    await wrapper.get('textarea').setValue('按最新记录复核')
    await wrapper.get('.score-dialog__actions .ta-btn-primary').trigger('click')
    await flushPromises()
    expect(updateScoreMock).toHaveBeenLastCalledWith('5', '7', 1, 9, '按最新记录复核', 4)
    wrapper.unmount()
  })

  it('不确定改分结果且刷新失败时隐藏旧试卷，不能重发旧版本', async () => {
    const wrapper = await showReport()
    detailMock.mockRejectedValueOnce(new Error('offline'))
    updateScoreMock.mockRejectedValueOnce(new Error('offline'))
    await openDialogFor(wrapper)
    await wrapper.get('textarea').setValue('核对失联响应')
    await wrapper.get('.score-dialog__actions .ta-btn-primary').trigger('click')
    await flushPromises()
    expect(wrapper.find('.score-edit input').exists()).toBe(false)
    expect(wrapper.find('.detail-error').exists()).toBe(true)
    await wrapper.get('.retry-btn').trigger('click')
    await flushPromises()
    expect(wrapper.get('.score-notice').text()).toContain('核对')
    expect(updateScoreMock).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('A01 答卷详情：左侧答卷目录/题号导航，主区按原始快照展示题目、标准答案与学生作答，右侧评分依据与公开策略', async () => {
    const wrapper = await showReport()
    const text = wrapper.text()
    expect(text).toContain('爱丽丝 · 答卷详情')
    expect(text).toContain('Python期中测验')
    expect(text).toContain('答卷目录')
    expect(text).toContain('评分依据')
    expect(text).toContain('Python关键字是什么？')
    expect(text).toContain('标准答案')
    expect(text).toContain('学生作答')
    expect(wrapper.find('.option-row.correct').text()).toContain('B')
    expect(wrapper.find('.option-row.wrong').text()).toContain('A')
    expect(wrapper.get('.candidate-line').text()).toContain('学号 2023001')
    expect(wrapper.get('.candidate-line').text()).toContain('原始分 92')
    expect(wrapper.get('.complete-pill').text()).toBe('已完成')
    const basis = wrapper.get('.basis-list').text()
    expect(basis).toContain('计分方式')
    expect(basis).toContain('客观题自动评分')
    expect(basis).toContain('答对')
    expect(basis).toContain('0 / 1 题')
    expect(basis).toContain('百分制')
    // 导航目录：按题型分组，点击题目切换当前项
    const navButtons = wrapper.findAll('.answer-nav .nav-question')
    expect(navButtons).toHaveLength(1)
    expect(navButtons[0].classes()).toContain('is-active')
    expect(wrapper.get('.answer-nav').text()).toContain('单选题')
    // 公开策略入口跳转到讲评设置，不在详情页修改
    await wrapper.findAll('button').find(node => node.text().includes('查看讲评设置')).trigger('click')
    expect(pushMock).toHaveBeenLastCalledWith({ path: '/teacher/exams/5/grades', query: { policy: '1' } })
    wrapper.unmount()
  })

  it('评分依据使用冻结满分：8/10 显示百分制 80 分与 8 / 10，不按当前题分回填', async () => {
    const data = detailPayload()
    data.submission.score = 8
    data.analysis.correct_count = 0
    const wrapper = await showReport(data)
    expect(wrapper.get('.basis-list').text()).toContain('80 分')
    expect(wrapper.get('.candidate-line').text()).toContain('原始分 8 / 10')
    expect(wrapper.get('.analysis-grid').text()).toContain('得分率80%')
    wrapper.unmount()
  })

  it('保留编程/填空题渲染与 AI 评分复核入口、失败原因和折算分', async () => {
    const data = detailPayload()
    data.questions = [
      {
        id: 2, exam_id: 5, question_type: 'code', prompt: '实现括号匹配', points: 20, order_index: 0, grading_mode: 'active',
        reference_solution: 'def f(): pass',
      },
      {
        id: 3, exam_id: 5, question_type: 'fill_blank', prompt: '定义函数使用 [[blank:b1]] 关键字。', points: 20, order_index: 1, options: null,
        correct_answer: { blanks: [{ id: 'b1', accepted_answers: ['def'] }] },
      },
    ]
    data.answers = [
      {
        id: 12, question_id: 2, question_type: 'code', prompt: '实现括号匹配', points: 20, code_answer: 'def f(): return True', score: null,
        grading_status: 'completed', result_revision: 1,
        ai_grading: {
          id: 2449, mode: 'active', status: 'review_required', functional_score: 60, robustness_score: 10,
          scaled_score: null, tests_passed: 19, tests_total: 19, needs_teacher_review: true,
          review_reason: 'AI 评分失败（尝试 3 次）: AI 返回 JSON 解析失败', last_error: 'AI 返回 JSON 解析失败', attempt_count: 3,
        },
      },
      { id: 13, question_id: 3, question_type: 'fill_blank', prompt: '定义函数使用 [[blank:b1]] 关键字。', points: 20, text_answers: { b1: 'def' }, score: 20, grading_status: 'completed', result_revision: 1 },
    ]
    data.analysis = { objective_score: 20, objective_total: 20, code_score: 0, code_total: 20, question_count: 2, correct_count: 1 }
    data.submission.score = 20
    const wrapper = await showReport(data)
    const text = wrapper.text()
    expect(text).toContain('学生代码')
    expect(text).toContain('参考答案')
    expect(text).toContain('return True')
    expect(text).toContain('定义函数使用')
    expect(text).toContain('第1空：def')
    expect(text).toContain('判题样例 19 / 19')
    expect(text).toContain('需人工复核')
    expect(text).toContain('AI 评分失败（尝试 3 次）')
    expect(wrapper.get('.basis-list').text()).toContain('编程题判题/AI 评分')
    await wrapper.find('.ai-review-link').trigger('click')
    expect(pushMock).toHaveBeenLastCalledWith('/teacher/ai-grading/2449')
    const navLabels = wrapper.findAll('.answer-nav .nav-group-title').map(node => node.text())
    expect(navLabels).toEqual(expect.arrayContaining(['编程题', '填空题']))
    wrapper.unmount()
  })

  it('修改分数必须填写理由并写明结果修订号；确认后携带理由调用接口并更新快照', async () => {
    let finishSave
    updateScoreMock.mockImplementationOnce(() => new Promise(resolve => { finishSave = resolve }))
    const wrapper = await showReport()
    await openDialogFor(wrapper)
    expect(wrapper.text()).toContain('确认修改分数')
    expect(wrapper.text()).toContain('改分理由')
    expect(wrapper.get('.score-dialog').text()).toContain('提交时会携带当前结果修订号')
    await wrapper.get('.score-dialog__actions .ta-btn-primary').trigger('click')
    expect(updateScoreMock).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('请填写改分理由')
    await wrapper.get('textarea').setValue('学生部分正确')
    await wrapper.get('.score-dialog__actions .ta-btn-primary').trigger('click')
    await flushPromises()
    // 提交中：单次请求、防重复提交
    expect(updateScoreMock).toHaveBeenCalledTimes(1)
    expect(updateScoreMock).toHaveBeenCalledWith('5', '7', 1, 7.5, '学生部分正确', 3)
    finishSave({
      data: { ...detailPayload(), submission: { ...detailPayload().submission, score: 89.5 }, answers: [{ ...detailPayload().answers[0], score: 7.5, manual_score_reason: '学生部分正确' }] },
    })
    await flushPromises()
    expect(wrapper.find('input[type="text"]').element.value).toBe('7.5')
    expect(wrapper.get('.score-edit').text()).toContain('/ 10 分')
    expect(wrapper.text()).toContain('改分理由：学生部分正确')
    expect(toastMock).toHaveBeenCalledWith('本题得分已更新', 'success')
    wrapper.unmount()
  })

  it('取消修改会恢复输入框原分数，不调用接口', async () => {
    const wrapper = await showReport()
    await openDialogFor(wrapper, '9')
    await wrapper.get('.score-dialog__actions [data-cancel]').trigger('click')
    await flushPromises()
    expect(updateScoreMock).not.toHaveBeenCalled()
    expect(wrapper.find('.ta-dialog').exists()).toBe(false)
    expect(wrapper.find('input[type="text"]').element.value).toBe('8')
    wrapper.unmount()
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
    const wrapper = await showReport()
    await openDialogFor(wrapper, '5')
    await wrapper.get('textarea').setValue('整题未作答')
    await wrapper.get('.score-dialog__actions .ta-btn-primary').trigger('click')
    await flushPromises()
    expect(updateQuestionScoreMock).toHaveBeenCalledWith('5', '7', 1, 5, '整题未作答', 0)
    wrapper.unmount()
  })

  it('打印按钮调用 window.print，保留打印/保存 PDF 与返回入口，无失效导出按钮', async () => {
    const printSpy = vi.spyOn(window, 'print').mockImplementation(() => {})
    const wrapper = await showReport()
    expect(wrapper.findAll('button').some(button => button.text().includes('导出报告'))).toBe(false)
    const printButton = wrapper.findAll('button').find(button => button.text().includes('打印 / 保存 PDF'))
    expect(printButton).toBeDefined()
    await printButton.trigger('click')
    expect(printSpy).toHaveBeenCalledTimes(1)
    const headerPrint = wrapper.findAll('button').find(button => button.text() === '打印试卷')
    expect(headerPrint).toBeDefined()
    await headerPrint.trigger('click')
    expect(printSpy).toHaveBeenCalledTimes(2)
    await wrapper.findAll('button').find(button => button.text() === '返回成绩').trigger('click')
    expect(pushMock).toHaveBeenLastCalledWith('/teacher/exams/5/grades')
    printSpy.mockRestore()
    wrapper.unmount()
  })
})
