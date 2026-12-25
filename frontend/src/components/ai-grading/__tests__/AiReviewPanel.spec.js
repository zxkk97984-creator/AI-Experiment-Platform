import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { nextTick } from 'vue'
import { mount } from '@vue/test-utils'
import AiReviewPanel from '../AiReviewPanel.vue'
import AiReviewConfirmDialog from '../AiReviewConfirmDialog.vue'

function makeDetail(overrides = {}) {
  return {
    id: 7, submission_id: 5, rubric_id: 3, mode: 'active', status: 'review_required', result_revision: 3,
    functional_score: 20.0033, algorithm_score: 14.68, robustness_score: 3.33, quality_score: 6.54,
    raw_total: 44.5533, final_score_100: 44.5533, score_cap: null,
    student_name: '林书瑶', student_username: '2462160101', question_title: '缺失成绩填充', course_title: 'Python 与 AI 实验全流程',
    review_reason: '部分用例未通过，需人工核对计算步骤',
    student_code: 'def fill_scores(values):\n    valid = [x for x in values if x is not None]\n    mean = sum(valid) / len(valid)\n    return [mean if x is None else x for x in values]',
    ai_result: {
      rubric_version: 3,
      algorithm: { items: [{ criterion: '核对均值计算步骤', score: 14.68, max_score: 20, level: 'partial', code_lines: [3], evidence: '使用了 sum(valid)/len(valid)' }] },
      code_quality: { items: [{ criterion: '代码质量', score: 6.54, max_score: 10, level: 'complete', code_lines: [4], evidence: '函数逻辑清晰' }] },
      student_feedback: { strengths: ['结构清晰'], issues: [], suggestions: ['补充类型注解'] },
    },
    deterministic_details: { groups: [
      { id: 'F1', name: '基础用例', dimension: 'F', score: 20, max_score: 60, counts: { passed: 20, failed: 5, errors: 0 } },
      { id: 'R1', name: '边界检查', dimension: 'R', score: 3.33, max_score: 10, counts: { passed: 2, failed: 1, errors: 0 } },
    ] },
    overrides: [], confirmations: [],
    ...overrides,
  }
}
function mountPanel(props = {}) {
  return mount(AiReviewPanel, { props: { detail: makeDetail(), teacherId: 1, ...props } })
}

describe('AiReviewPanel（F07 分项与人工复核）', () => {
  beforeEach(() => localStorage.clear())
  afterEach(() => localStorage.clear())

  it('默认以内嵌表单展示依据，不弹窗覆盖证据；右栏含原因、影响与四个中英文分项', () => {
    const wrapper = mountPanel()
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    const text = wrapper.text()
    expect(text).toContain('需复核原因')
    expect(text).toContain('部分用例未通过，需人工核对计算步骤')
    expect(text).toContain('影响范围')
    expect(text).toContain('功能')
    expect(text).toContain('算法')
    expect(text).toContain('稳健性')
    expect(text).toContain('质量')
    expect(text).toContain('44.5533')
    expect(text).toContain('原始分')
    expect(wrapper.get('#ov-a').element.value).toBe('14.68')
    expect(wrapper.get('#ov-q').element.value).toBe('6.54')
    expect(wrapper.get('.review-submit').attributes('disabled')).toBeDefined()
  })

  it('调整分项：精度不丢、只提交改动项，预计总分实时重算', async () => {
    const wrapper = mountPanel()
    await wrapper.get('#ov-a').setValue('15')
    await wrapper.get('#ov-reason').setValue('人工复核计算步骤，补计分支说明。')
    expect(wrapper.get('.ai-preview-value').text()).toBe('44.8733')
    await wrapper.get('.review-submit').trigger('click')
    const event = wrapper.emitted('submit')[0][0]
    expect(event.kind).toBe('override')
    expect(event.payload).toEqual({
      reason: '人工复核计算步骤，补计分支说明。', expected_result_revision: 3, algorithm_score: '15',
    })
    expect(event.payload).not.toHaveProperty('quality_score')
    expect(event.summary).toMatchObject({
      scoreBefore: 44.5533, scoreAfter: 44.8733,
      changes: [{ label: '算法关键步骤', before: '14.68', after: '15' }],
    })
    expect(event.summary.impactVersion).toContain('r3 → r4')
  })

  it('直接调整总分只提交最终分；未改分时“核对无误”必须填写理由并发送独立确认载荷', async () => {
    const direct = mountPanel()
    await direct.get('input[type="checkbox"]').setValue(true)
    await direct.get('#ov-final').setValue('45.12')
    await direct.get('#ov-reason').setValue('按总分标准复核')
    await direct.get('.review-submit').trigger('click')
    const overrideEvent = direct.emitted('submit')[0][0]
    expect(overrideEvent.payload).toEqual({ reason: '按总分标准复核', expected_result_revision: 3, final_score_100: '45.12' })
    expect(overrideEvent.payload).not.toHaveProperty('algorithm_score')
    expect(overrideEvent.payload).not.toHaveProperty('quality_score')

    const confirm = mountPanel()
    await confirm.get('.ai-switch-mode').trigger('click')
    await confirm.get('#ov-confirm-reason').setValue('已逐项核对代码与依据，无需改分')
    await confirm.get('.review-confirm-submit').trigger('click')
    const confirmEvent = confirm.emitted('submit')[0][0]
    expect(confirmEvent.kind).toBe('confirm')
    expect(confirmEvent.payload).toEqual({ reason: '已逐项核对代码与依据，无需改分', expected_result_revision: 3 })
    expect(confirmEvent.payload).not.toHaveProperty('score')
    expect(confirmEvent.payload).not.toHaveProperty('algorithm_score')
    expect(confirmEvent.summary.changes).toEqual([])
    expect(confirmEvent.summary.scoreAfter).toBe(44.5533)
  })

  it('草稿按教师 + 评分记录存储在本地，失败/刷新可恢复，清除后不再套用下一份', async () => {
    const wrapper = mountPanel()
    await wrapper.get('#ov-q').setValue('8')
    await wrapper.get('#ov-reason').setValue('修改代码质量')
    await nextTick()
    const key = 'ai_grade_draft_v1_1_7'
    expect(JSON.parse(localStorage.getItem(key))).toMatchObject({ q: 8, reason: '修改代码质量' })
    wrapper.unmount()

    const restored = mountPanel()
    expect(restored.get('#ov-q').element.value).toBe('8')
    expect(restored.get('#ov-reason').element.value).toBe('修改代码质量')
    expect(restored.text()).toContain('已恢复本机未提交的调整内容')
    restored.vm.clearDraft()
    restored.unmount()
    expect(localStorage.getItem(key)).toBeNull()

    const nextRecord = mountPanel({ detail: makeDetail({ id: 8 }) })
    expect(nextRecord.get('#ov-reason').element.value).toBe('')
    expect(nextRecord.text()).not.toContain('已恢复本机未提交')
  })

  it('人工评分已生效或存在进行中异议时不给普通复核入口，不伪造成功', async () => {
    const manual = mountPanel({ detail: makeDetail({ assignment_manual_score_100: 0, status: 'completed' }) })
    expect(manual.text()).toContain('人工评分已生效')
    expect(manual.find('.review-edit-btn').exists()).toBe(false)
    await manual.get('.manual-score-link').trigger('click')
    expect(manual.emitted('open-manual')).toHaveLength(1)

    const blocked = mountPanel({ blockedReason: '该评分已有成绩异议正在处理或重评中，请前往“成绩异议”专属流程处理。' })
    expect(blocked.text()).toContain('成绩异议')
    expect(blocked.find('.review-edit-btn').exists()).toBe(false)
    expect(blocked.find('.review-submit').exists()).toBe(false)
  })

  it('旧响应缺少 result_revision 时显式提示并发保护降级，并仍以 0 作为兼容基线', async () => {
    const legacy = mountPanel({ detail: makeDetail({ result_revision: undefined }) })
    expect(legacy.text()).toContain('未返回结果修订号')
    await legacy.get('#ov-a').setValue('15')
    await legacy.get('#ov-reason').setValue('复核调整理由')
    await legacy.get('.review-submit').trigger('click')
    expect(legacy.emitted('submit')[0][0].payload.expected_result_revision).toBe(0)
  })

  it('A02：待复核记录 final_score_100 为空时，右侧“原始分”仍准确显示 raw_total（如 96.91 / 26.15 / 0）而非“—”', () => {
    const rec16824 = mountPanel({
      detail: makeDetail({
        id: 16824, status: 'review_required',
        functional_score: 60, algorithm_score: 18.88, robustness_score: 10, quality_score: 8.03,
        raw_total: 96.91, final_score_100: null, score_cap: null,
      }),
    })
    expect(rec16824.get('[data-testid="ai-raw-score"]').text()).toBe('96.91')
    rec16824.unmount()

    const rec16816 = mountPanel({
      detail: makeDetail({
        id: 16816, status: 'review_required',
        functional_score: 12, algorithm_score: 6.56, robustness_score: 0, quality_score: 7.59,
        raw_total: 26.15, final_score_100: null, score_cap: null,
      }),
    })
    expect(rec16816.get('[data-testid="ai-raw-score"]').text()).toBe('26.15')
    rec16816.unmount()

    const zeroRaw = mountPanel({
      detail: makeDetail({
        id: 16900, status: 'review_required',
        functional_score: 0, algorithm_score: 0, robustness_score: 0, quality_score: 0,
        raw_total: 0, final_score_100: null, score_cap: null,
      }),
    })
    expect(zeroRaw.get('[data-testid="ai-raw-score"]').text()).toBe('0')
    zeroRaw.unmount()

    const capped = mountPanel({
      detail: makeDetail({
        id: 16901, status: 'completed',
        functional_score: 50, algorithm_score: 15, robustness_score: 10, quality_score: 10,
        raw_total: 85, score_cap: 60, final_score_100: 60,
      }),
    })
    expect(capped.get('[data-testid="ai-raw-score"]').text()).toContain('85')
    expect(capped.get('[data-testid="ai-raw-score"]').text()).toContain('上限 60')
    expect(capped.text()).toContain('当前最终分')
    expect(capped.text()).toContain('60')
    capped.unmount()

    const ungraded = mountPanel({
      detail: makeDetail({
        id: 16902, status: 'pending',
        functional_score: null, algorithm_score: null, robustness_score: null, quality_score: null,
        raw_total: null, final_score_100: null,
      }),
    })
    expect(ungraded.get('[data-testid="ai-raw-score"]').text()).toBe('—')
  })
})

describe('AiReviewConfirmDialog（F08 唯一一层生效确认）', () => {
  const SUMMARY = {
    kind: 'override', studentName: '林书瑶', taskTitle: '缺失成绩填充',
    scoreBefore: 44.5533, scoreAfter: 44.8733,
    changes: [{ label: '算法关键步骤', before: '14.68', after: '15' }],
    reason: '人工复核计算步骤，补计分支说明。', impactVersion: '结果修订 r3 → r4', mode: 'active',
    feedbackText: '做得较好的部分：结构清晰\n后续建议：补充类型注解',
  }
  function mountDialog(props = {}) {
    return mount(AiReviewConfirmDialog, {
      props: { modelValue: true, summary: SUMMARY, submitting: false, ...props },
      global: { stubs: { Teleport: true } },
    })
  }

  it('只有一层弹窗，标题是“让本次复核生效？”，同时展示前后分/影响版本/学生反馈/内部理由', () => {
    const wrapper = mountDialog()
    expect(wrapper.findAll('[role="dialog"]')).toHaveLength(1)
    expect(wrapper.get('.ta-dialog-head h2').text()).toBe('让本次复核生效？')
    expect(wrapper.text()).not.toContain('确认确认')
    const text = wrapper.text()
    expect(text).toContain('算法关键步骤')
    expect(text).toContain('14.68 → 15')
    expect(text).toContain('44.5533 → 44.8733')
    expect(text).toContain('结果修订 r3 → r4')
    expect(text).toContain('已发布的课程总评快照仍保留原版本')
    expect(text).toContain('做得较好的部分：结构清晰')
    expect(text).toContain('人工复核计算步骤，补计分支说明。')
    expect(text).toContain('不展示给学生')
  })

  it('点击确认只触发一次 confirm；提交中禁用并阻止重复/关闭', async () => {
    const wrapper = mountDialog()
    const confirm = wrapper.get('.ac-confirm-submit')
    await confirm.trigger('click')
    await confirm.trigger('click')
    expect(wrapper.emitted('confirm')).toHaveLength(1)
    await wrapper.setProps({ submitting: true })
    expect(wrapper.get('.ac-confirm-submit').attributes('disabled')).toBeDefined()
    expect(wrapper.get('.ac-confirm-submit').text()).toBe('正在生效…')
    await wrapper.get('.ac-confirm-submit').trigger('click')
    expect(wrapper.emitted('confirm')).toHaveLength(1)
    await wrapper.findAll('button').find((b) => b.text().includes('返回修改')).trigger('click')
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
  })

  it('核对无误确认不改分：显示保持原分，不出现分数变动箭头', () => {
    const wrapper = mountDialog({ summary: { ...SUMMARY, kind: 'confirm', changes: [], scoreAfter: 44.5533 } })
    expect(wrapper.text()).toContain('核对无误 · 不改分')
    expect(wrapper.text()).toContain('最终成绩保持 44.5533 分')
    expect(wrapper.text()).not.toContain('44.5533 → 44.5533')
    expect(wrapper.text()).toContain('不生成改分记录')
  })

  it('失败错误就地显示在弹窗中，草稿由上层保留', () => {
    const wrapper = mountDialog({ error: '评分结果已被其他人更新，请返回核对最新依据后再提交；你的草稿已保留。' })
    expect(wrapper.get('[role="alert"]').text()).toContain('草稿已保留')
  })
})
