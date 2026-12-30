// F05：教师作业提交详情的人工评分（分数 + 理由 + 乐观并发修订号）与可信来源/环境展示。
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { formatDateTime } from '../../../utils/format.js'

const routerPush = vi.fn()
const routerBack = vi.fn()
const routeState = vi.hoisted(() => ({ query: {}, path: '/teacher/judge-submissions/11' }))
vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { id: '11' }, path: routeState.path, query: routeState.query }),
  useRouter: () => ({ push: routerPush, back: routerBack }),
}))

vi.mock('../../../api/submissions.js', () => ({
  submissionsAPI: { getTeacherJudgeDetail: vi.fn(), unified: vi.fn() },
}))
vi.mock('../../../api/judge.js', () => ({
  judgeAPI: { manualScore: vi.fn() },
}))
vi.mock('../../../components/submission/useSubmissionContext.js', () => ({
  offeringDisplay: (offering) => ({ course: offering?.course_title || '', className: offering?.class_name || '', code: offering?.code || '' }),
  useSubmissionContext: () => ({
    state: {}, currentOffering: { value: null }, currentTerm: { value: null }, visibleOfferings: { value: [] },
    isReadonly: { value: false }, load: vi.fn(), setOffering: vi.fn(),
  }),
}))

const showToast = vi.fn()
vi.mock('../../../stores/app.js', () => ({ useAppStore: () => ({ showToast }) }))

import { submissionsAPI } from '../../../api/submissions.js'
import { judgeAPI } from '../../../api/judge.js'
import JudgeSubmissionDetailView from '../JudgeSubmissionDetailView.vue'

const DETAIL = {
  id: 11, question_id: 3, student_id: 9, student_name: '张三', student_no: '0001',
  code: 'def add(a, b):\n    return a + b', status: 'succeeded', grading_status: 'completed',
  score: 60, tests_passed: 2, tests_total: 2, result_revision: 3,
  stdout: 'ok', stderr: '', created_at: '2026-08-12T04:00:00Z',
  question_title: '两数之和', assignment_title: '第一次作业', course_title: '程序设计',
  ai_grade_id: null, ai_score: null, ai_needs_review: false, ai_review_reason: null,
  grading_source: 'auto', grading_source_label: '自动判题', language: 'python',
  python_version: '3.12.13', runtime_label: 'Python 3.12.13',
  environment_name: 'Python 基础', environment_version_number: 1,
}

async function mountDetail(detail = DETAIL) {
  submissionsAPI.getTeacherJudgeDetail.mockResolvedValue({ data: detail })
  const wrapper = mount(JudgeSubmissionDetailView, {
    global: { stubs: { AppLayout: { template: '<main><slot /></main>' }, AppIcon: { template: '<i class="icon-stub" />' } } },
  })
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  vi.clearAllMocks()
  routeState.query = {}
  routeState.path = '/teacher/judge-submissions/11'
})

describe('JudgeSubmissionDetailView 人工评分', () => {
  it('GET 与 PATCH 展示接口投影的每次复核，不把投影与旧快照重复拼接', async () => {
    const first = { action: 'adjusted', label: '教师调整', score_before: 80, score_after: 70, changed: true, at: '2026-08-13T04:00:00Z', result_revision: 3 }
    const second = { action: 'manual', label: '教师人工评分', score_before: null, score_after: 0, reason: '按规则复核', at: '2026-08-14T04:00:00Z', result_revision: null }
    const base = { ...DETAIL, score: 70, review_history: [first], finished_at: '2026-08-12T05:00:00Z' }
    const wrapper = await mountDetail(base)
    const history = () => wrapper.findAll('.judge-history-item').map(n => n.text())
    expect(history()).toHaveLength(1)
    expect(history()[0]).toContain('教师调整')
    expect(history()[0]).toContain('70.0')
    expect(history()[0]).toContain(formatDateTime(first.at))
    judgeAPI.manualScore.mockResolvedValue({ data: { ...base, score: 0, result_revision: 4, review_history: [first, second],
      result_details: { manual_review: { score: 0, reason: second.reason, at: second.at } } } })
    await wrapper.get('[data-testid="manual-score-open"]').trigger('click')
    await wrapper.get('[data-testid="manual-score-input"]').setValue(0)
    await wrapper.get('[data-testid="manual-score-reason"]').setValue(second.reason)
    await wrapper.get('[data-testid="manual-score-submit"]').trigger('click')
    await flushPromises()
    expect(history()).toHaveLength(2)
    expect(history()[1]).toContain('0.0')
    expect(history()[1]).toContain(second.reason)
    expect(history()[1]).toContain(formatDateTime(second.at))
    wrapper.unmount()
  })

  it('确认 AI 分数不变也是复核记录，不冒充一次改分', async () => {
    const wrapper = await mountDetail({ ...DETAIL, review_history: [
      { action: 'confirmed', label: '教师核对无误', score_before: 60, score_after: 60, changed: false, at: null },
    ] })
    expect(wrapper.get('.judge-history-item').text()).toContain('教师核对无误')
    expect(wrapper.get('.judge-history-item').text()).not.toContain('教师调整')
    wrapper.unmount()
  })

  it.each([DETAIL.created_at, null])('提交时间取创建时间（%s），不拿判题完成时间代替', async createdAt => {
    const wrapper = await mountDetail({ ...DETAIL, created_at: createdAt, finished_at: '2026-08-13T05:00:00Z' })
    expect(wrapper.get('.judge-student-strip').text()).toContain('提交时间 ' + formatDateTime(createdAt))
    wrapper.unmount()
  })

  it('当前投影明确为空时不把旧快照拼回当前记录', async () => {
    const wrapper = await mountDetail({ ...DETAIL, review_history: [],
      result_details: { manual_review: { score: 11, reason: '旧版记录' } } })
    expect(wrapper.find('.judge-history-item').exists()).toBe(false)
    wrapper.unmount()
  })

  it('旧版详情可显示多次人工评分，未知复核时间不会用判题时间填充', async () => {
    const at = '2026-08-14T02:57:00Z'
    const finished = '2026-08-13T05:00:00Z'
    const wrapper = await mountDetail({ ...DETAIL, finished_at: finished,
      result_details: { manual_review_history: [{ score: 65, reason: '首次' }, { score: 0, at, reason: '复评' }] } })
    const rows = wrapper.findAll('.judge-history-item')
    expect(rows).toHaveLength(2)
    expect(rows[0].text()).not.toContain(formatDateTime(finished))
    expect(rows[1].text()).toContain(formatDateTime(at))
    wrapper.unmount()
  })

  it('打开表单并校验必填项（理由缺失不发请求）', async () => {
    const wrapper = await mountDetail()
    await wrapper.get('[data-testid="manual-score-open"]').trigger('click')
    expect(wrapper.get('[data-testid="manual-score-form"]').exists()).toBe(true)

    await wrapper.get('[data-testid="manual-score-input"]').setValue(85)
    await wrapper.get('[data-testid="manual-score-submit"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="manual-score-error"]').text()).toContain('理由')
    expect(judgeAPI.manualScore).not.toHaveBeenCalled()
  })

  it('提交人工分：带修订号、刷新详情并提示成功', async () => {
    judgeAPI.manualScore.mockResolvedValue({ data: { ...DETAIL, score: 85, result_revision: 4,
      manual_review: { score: 85, reason: '人工复核' } } })
    const wrapper = await mountDetail()
    await wrapper.get('[data-testid="manual-score-open"]').trigger('click')
    await wrapper.get('[data-testid="manual-score-input"]').setValue(85)
    await wrapper.get('[data-testid="manual-score-reason"]').setValue('算法正确，未处理空输入')
    await wrapper.get('[data-testid="manual-score-submit"]').trigger('click')
    await flushPromises()

    expect(judgeAPI.manualScore).toHaveBeenCalledWith('11', {
      score: 85, reason: '算法正确，未处理空输入', expectedResultRevision: 3,
    })
    expect(wrapper.find('[data-testid="manual-score-form"]').exists()).toBe(false)
    expect(showToast).toHaveBeenCalledWith('人工评分已保存', 'success')
    expect(wrapper.text()).toMatch(/修订号\s*4/)
  })

  it('判题或 AI 在途（409）提示稍后重试且不关闭表单', async () => {
    judgeAPI.manualScore.mockRejectedValue({
      response: { status: 409, data: { detail: { code: 'AI_GRADING_IN_PROGRESS' } } },
    })
    const wrapper = await mountDetail()
    await wrapper.get('[data-testid="manual-score-open"]').trigger('click')
    await wrapper.get('[data-testid="manual-score-input"]').setValue(70)
    await wrapper.get('[data-testid="manual-score-reason"]').setValue('理由')
    await wrapper.get('[data-testid="manual-score-submit"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="manual-score-error"]').text()).toContain('仍在进行')
    expect(wrapper.get('[data-testid="manual-score-form"]').exists()).toBe(true)
  })

  it('结果修订号冲突（409）提示刷新后重试', async () => {
    judgeAPI.manualScore.mockRejectedValue({
      response: { status: 409, data: { detail: { code: 'RESULT_REVISION_CONFLICT' } } },
    })
    const wrapper = await mountDetail()
    await wrapper.get('[data-testid="manual-score-open"]').trigger('click')
    await wrapper.get('[data-testid="manual-score-input"]').setValue(70)
    await wrapper.get('[data-testid="manual-score-reason"]').setValue('理由')
    await wrapper.get('[data-testid="manual-score-submit"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="manual-score-error"]').text()).toContain('其他人更新')
  })

  it('已定分时按钮文案为"修改最终分"', async () => {
    const wrapper = await mountDetail({ ...DETAIL, score: 60 })
    expect(wrapper.get('[data-testid="manual-score-open"]').text()).toContain('修改最终分')
    const wrapper2 = await mountDetail({ ...DETAIL, score: null })
    expect(wrapper2.get('[data-testid="manual-score-open"]').text()).toContain('人工给分')
  })
})

describe('人工分与 AI 分的区分', () => {
  it.each([null, 60])('未填写或清空分数时不提交 0（原分 %s）', async (score) => {
    const wrapper = await mountDetail({ ...DETAIL, score })
    await wrapper.get('[data-testid="manual-score-open"]').trigger('click')
    if (score != null) await wrapper.get('[data-testid="manual-score-input"]').setValue('')
    await wrapper.get('[data-testid="manual-score-reason"]').setValue('尚未打分')
    await wrapper.get('[data-testid="manual-score-submit"]').trigger('click')
    expect(judgeAPI.manualScore).not.toHaveBeenCalled()
    expect(wrapper.get('[data-testid="manual-score-error"]').text()).toContain('分数')
  })

  it('59.99 分在详情和复核输入框中均保留百分位，不能显示成 60.0', async () => {
    const wrapper = await mountDetail({ ...DETAIL, score: 59.99 })
    expect(wrapper.get('.metric.em .m-value').text()).toBe('59.99')
    await wrapper.get('[data-testid="manual-score-open"]').trigger('click')
    const input = wrapper.get('[data-testid="manual-score-input"]')
    expect(input.element.value).toBe('59.99')
    expect(input.element.validity.stepMismatch).toBe(false)
    wrapper.unmount()
  })

  it('误填超过满分的分数时不提交', async () => {
    const wrapper = await mountDetail()
    await wrapper.get('[data-testid="manual-score-open"]').trigger('click')
    await wrapper.get('[data-testid="manual-score-input"]').setValue('100.5')
    await wrapper.get('[data-testid="manual-score-reason"]').setValue('复核')
    await wrapper.get('[data-testid="manual-score-submit"]').trigger('click')
    expect(judgeAPI.manualScore).not.toHaveBeenCalled()
    expect(wrapper.get('[data-testid="manual-score-error"]').text()).toContain('100')
  })

  it('明确输入的 0 分可提交且展示为最终分，AI 证据保留', async () => {
    const detail = { ...DETAIL, ai_grade_id: 8, ai_score: 72 }
    judgeAPI.manualScore.mockResolvedValue({ data: { ...detail, score: 0, result_revision: 4 } })
    const wrapper = await mountDetail(detail)
    await wrapper.get('[data-testid="manual-score-open"]').trigger('click')
    await wrapper.get('[data-testid="manual-score-input"]').setValue('0')
    await wrapper.get('[data-testid="manual-score-reason"]').setValue('未按题意作答')
    await wrapper.get('[data-testid="manual-score-submit"]').trigger('click')
    await flushPromises()
    expect(judgeAPI.manualScore).toHaveBeenCalledWith('11', {
      score: 0, reason: '未按题意作答', expectedResultRevision: 3,
    })
    expect(wrapper.get('.metric.em .m-value').text()).toBe('0.0')
    expect(wrapper.get('.metric.em .m-label').text()).toBe('最终分')
    expect(wrapper.text()).toContain('72.0')
  })
})

describe('F05 绑定环境、评分来源、结构化摘要与输出分区', () => {
  it('展示本次实际绑定的 Python 3.12.13 与运行环境，不固定旧版本；不把完成一律称为 AI', async () => {
    const wrapper = await mountDetail()
    expect(wrapper.get('.cb-lang').text()).toBe('Python 3.12.13')
    expect(wrapper.get('.cb-role').text()).toBe('本次运行环境')
    const text = wrapper.text()
    expect(text).toContain('Python 基础 v1')
    expect(text).toContain('自动判题完成')
    expect(text).toContain('自动判题')
    expect(text).not.toContain('AI 评分完成')
    expect(text).not.toContain('3.11')
  })

  it('旧记录缺少绑定版本时只显示语言，不回退到 3.11/3.12，环境标注未记录', async () => {
    const legacy = { ...DETAIL, python_version: null, runtime_label: null, environment_name: null, environment_version_number: null, grading_source: 'auto' }
    const wrapper = await mountDetail(legacy)
    expect(wrapper.get('.cb-lang').text()).toBe('Python')
    const text = wrapper.text()
    expect(text).not.toContain('3.11')
    expect(text).not.toContain('3.12')
    expect(text).toContain('环境未记录')
  })

  it.each([
    [{ grading_source: 'manual', grading_source_label: '教师覆盖', score: 85, manual_review: { score: 85, reason: '人工复核' } }, '教师已评定', '教师覆盖'],
    [{ grading_source: 'ai', grading_source_label: 'AI 正式评分', score: 72, ai_score: 72, ai_grade_id: 8, ai_needs_review: false }, 'AI 评分完成', 'AI 正式评分'],
    [{ grading_source: 'auto', grading_source_label: '自动判题' }, '自动判题完成', '自动判题'],
  ])('按可信评分来源展示：%o', async (override, header, sourceLabel) => {
    const wrapper = await mountDetail({ ...DETAIL, ...override })
    const strip = wrapper.get('.judge-student-strip').text()
    expect(strip).toContain(header)
    const text = wrapper.text()
    expect(text).toContain(sourceLabel)
    expect(text).toContain('评分来源')
  })

  it('graded 但缺少可信来源时写“评分完成/来源未记录”，不冒充 AI', async () => {
    const unknown = { ...DETAIL, status: 'graded', grading_status: 'graded', grading_source: null, grading_source_label: null, ai_grade_id: 8, ai_score: 80, ai_needs_review: false }
    const wrapper = await mountDetail(unknown)
    const strip = wrapper.get('.judge-student-strip').text()
    expect(strip).toContain('评分完成')
    expect(strip).not.toContain('AI 评分完成')
    expect(wrapper.text()).toContain('来源未记录')
  })

  it('结构化摘要：通过数/耗时/失败阶段/建议/系统诊断，不解析 stdout 作分；协议日志、stdout、stderr 分区', async () => {
    const detail = {
      ...DETAIL,
      status: 'runtime_error', grading_status: 'completed', score: 60, tests_passed: 0, tests_total: 2,
      execution_time_ms: 333,
      stdout: 'DAI_RESULT {"score":100,"passed":2,"total":2}\nok',
      stderr: 'Traceback (most recent call last): ZeroDivisionError',
      last_error: '判题执行异常：测试进程退出',
      grading_source: 'auto',
      result_details: {
        groups: [{ id: 'F1', name: '基础用例', dimension: 'F', score: 0, max_score: 60, counts: { passed: 0, failed: 1, errors: 1 } }],
        system_errors: ['Docker exit=1'],
        diagnostic: { code: 'IMPORT_NOT_ALLOWED', module: 'numpy', message: '学生代码使用了不允许的导入' },
      },
      manual_history: [
        { id: 1, score: 70, reason: '旧人工分', reviewer_name: '王老师', created_at: '2026-08-12T05:00:00Z' },
        { id: 2, score: 60, reason: '复核后调整', reviewer_name: '李老师', created_at: '2026-08-12T06:00:00Z' },
      ],
    }
    const wrapper = await mountDetail(detail)
    const text = wrapper.text()
    expect(text).toContain('0 / 2')
    expect(text).toContain('333 ms')
    expect(text).toContain('失败阶段')
    expect(text).toContain('代码导入检查')
    expect(text).toContain('不允许的导入')
    expect(text).toContain('基础用例')
    expect(text).toContain('Docker exit=1')
    expect(text).toContain('判题异常：判题执行异常：测试进程退出')
    // stdout 里的伪造 DAI_RESULT 不影响最终分与通过数
    expect(wrapper.get('.metric.em .m-value').text()).toBe('60.0')
    expect(wrapper.get('[data-testid="stdout-block"]').text()).toContain('DAI_RESULT')
    expect(wrapper.get('[data-testid="stdout-block"]').text()).not.toContain('Traceback')
    expect(wrapper.get('[data-testid="stderr-block"]').text()).toContain('ZeroDivisionError')
    expect(wrapper.get('[data-testid="stderr-block"]').text()).not.toContain('DAI_RESULT')
    const protocol = wrapper.get('[data-testid="protocol-log"]')
    expect(protocol.attributes('open')).toBeUndefined()
    expect(protocol.text()).toContain('IMPORT_NOT_ALLOWED')
    expect(protocol.text()).toContain('Docker exit=1')
    // 人工改分历史
    expect(text).toContain('改分历史')
    expect(text).toContain('旧人工分')
    expect(text).toContain('复核后调整')
    expect(text).toContain('王老师')
  })

  it('只读记录禁用正式改分入口并解释原因；返回来源带 return_to 或默认统一提交', async () => {
    const readonly = await mountDetail({ ...DETAIL, readonly: true })
    expect(readonly.get('[data-testid="manual-score-open"]').attributes('disabled')).toBeDefined()
    expect(readonly.text()).toContain('当前成绩为只读')
    readonly.unmount()

    routeState.query = { return_to: '/teacher/submissions/unified?status=graded&page=2' }
    const fromList = await mountDetail()
    await fromList.findAll('button').find((button) => button.text().includes('提交与评分')).trigger('click')
    expect(routerPush).toHaveBeenLastCalledWith('/teacher/submissions/unified?status=graded&page=2')
    fromList.unmount()

    routeState.query = {}
    const direct = await mountDetail()
    await direct.findAll('button').find((button) => button.text().includes('提交与评分')).trigger('click')
    expect(routerPush).toHaveBeenLastCalledWith('/teacher/submissions/unified')
  })

  it('加载失败可重试、无权查看与不存在分开说明', async () => {
    submissionsAPI.getTeacherJudgeDetail.mockRejectedValueOnce(new Error('network'))
    submissionsAPI.getTeacherJudgeDetail.mockResolvedValue({ data: DETAIL })
    const wrapper = mount(JudgeSubmissionDetailView, { global: { stubs: { AppLayout: { template: '<main><slot /></main>' } } } })
    await flushPromises()
    expect(wrapper.text()).toContain('提交详情暂时无法加载')
    await wrapper.findAll('button').find((button) => button.text() === '重新加载').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('两数之和')
    wrapper.unmount()

    submissionsAPI.getTeacherJudgeDetail.mockRejectedValueOnce({ response: { status: 403, data: { detail: { code: 'FORBIDDEN' } } } })
    const forbidden = mount(JudgeSubmissionDetailView, { global: { stubs: { AppLayout: { template: '<main><slot /></main>' } } } })
    await flushPromises()
    expect(forbidden.text()).toContain('无权查看这份作业提交')
  })
})
