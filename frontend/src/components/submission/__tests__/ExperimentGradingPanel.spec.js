import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { nextTick } from 'vue'
import { mount } from '@vue/test-utils'
import ExperimentGradingPanel from '../ExperimentGradingPanel.vue'
import { buildExperimentDraftKey } from '../experimentReview.js'

function makeSubmission(overrides = {}) {
  return {
    id: 21, attempt_number: 2, student_name: '张三', student_username: '20260001',
    entry_name: '数据分析入门', score: null, feedback: null, review_revision: 1,
    reviewed_at: null, reviewed_by_name: null, submitted_at: '2026-08-07T01:54:33Z',
    ...overrides,
  }
}
function mountPanel(props = {}) {
  return mount(ExperimentGradingPanel, {
    props: { submission: makeSubmission(), teacherId: 1, sourceKey: 'unified', saving: false, ...props },
  })
}
function buttonByText(wrapper, text) {
  return wrapper.findAll('button').find((button) => button.text().includes(text))
}

describe('ExperimentGradingPanel 普通实验评分面板', () => {
  beforeEach(() => localStorage.clear())
  afterEach(() => localStorage.clear())

  it('首评 0 分作为真实分数提交，并携带 expected_revision 与幂等 operation_id', async () => {
    const wrapper = mountPanel()
    expect(wrapper.text()).toContain('尚未评分')
    expect(wrapper.find('#review-reason').exists()).toBe(false)
    await wrapper.get('#review-score').setValue('0')
    await wrapper.get('#review-feedback').setValue('首次给分')
    await wrapper.get('.save-button').trigger('click')
    const event = wrapper.emitted('publish')[0][0]
    expect(event.intent).toBe('next')
    expect(event.payload).toMatchObject({ expected_revision: 1, score: 0, feedback: '首次给分' })
    expect(event.payload.operation_id).toEqual(expect.any(String))
    expect(event.payload).not.toHaveProperty('reason')
  })

  it('历史 88.3 只改评语时不提交 score，不取整、不要求原因', async () => {
    const wrapper = mountPanel({ submission: makeSubmission({ score: 88.3, feedback: '旧评语', review_revision: 5 }) })
    expect(wrapper.get('#review-score').element.value).toBe('88.3')
    expect(wrapper.text()).toContain('原样保留')
    await wrapper.get('#review-feedback').setValue('仅更新评语')
    await wrapper.get('.save-button').trigger('click')
    const payload = wrapper.emitted('publish')[0][0].payload
    expect(payload).toMatchObject({ expected_revision: 5, feedback: '仅更新评语', operation_id: expect.any(String) })
    expect(payload).not.toHaveProperty('score')
    expect(payload).not.toHaveProperty('reason')
    expect(JSON.stringify(payload)).not.toContain('88.5')
  })

  it('新改分必须按 0.5 步长并即时提示相邻值；改已有分数必须填写原因', async () => {
    const wrapper = mountPanel({ submission: makeSubmission({ score: 70, feedback: '原评语', review_revision: 2 }) })
    await wrapper.get('#review-score').setValue('88.3')
    expect(wrapper.get('#review-score').element.value).toBe('88.3')
    expect(wrapper.text()).toContain('88 / 88.5')
    expect(wrapper.text()).toContain('不会自动取整')
    expect(wrapper.get('.save-button').attributes('disabled')).toBeDefined()
    expect(wrapper.emitted('publish')).toBeUndefined()

    await wrapper.get('#review-score').setValue('88.5')
    expect(wrapper.text()).toContain('已有分数再次改分时')
    expect(wrapper.get('.save-button').attributes('disabled')).toBeDefined()
    await wrapper.get('#review-reason').setValue('修正步骤分')
    await buttonByText(wrapper, '仅发布本份').trigger('click')
    const event = wrapper.emitted('publish')[0][0]
    expect(event.intent).toBe('stay')
    expect(event.payload).toMatchObject({ expected_revision: 2, score: 88.5, reason: '修正步骤分' })
    expect(event.payload).not.toHaveProperty('feedback')
  })

  it('同载荷重试复用 operation_id，修改内容后换新 operation_id', async () => {
    const wrapper = mountPanel({ submission: makeSubmission({ score: 70, feedback: '', review_revision: 2 }) })
    await wrapper.get('#review-feedback').setValue('第一次草稿')
    await wrapper.get('.save-button').trigger('click')
    await wrapper.get('.save-button').trigger('click')
    const first = wrapper.emitted('publish')[0][0].payload.operation_id
    const second = wrapper.emitted('publish')[1][0].payload.operation_id
    expect(first).toBe(second)
    await wrapper.get('#review-feedback').setValue('修改后的内容')
    await wrapper.get('.save-button').trigger('click')
    expect(wrapper.emitted('publish')[2][0].payload.operation_id).not.toBe(first)
  })

  it('本地草稿按教师 + 提交 + 来源隔离，不会套给下一名学生', async () => {
    const first = mountPanel({ submission: makeSubmission({ id: 21, feedback: '' }) })
    await first.get('#review-feedback').setValue('只给 21 号学生的草稿')
    await nextTick()
    first.unmount()

    const nextStudent = mountPanel({ submission: makeSubmission({ id: 22, feedback: null }) })
    expect(nextStudent.get('#review-feedback').element.value).toBe('')
    expect(nextStudent.text()).not.toContain('只给 21 号学生')
    nextStudent.unmount()

    const otherSource = mountPanel({ submission: makeSubmission({ id: 21, feedback: '' }), sourceKey: 'experiment-queue' })
    expect(otherSource.get('#review-feedback').element.value).toBe('')
    otherSource.unmount()

    const restored = mountPanel({ submission: makeSubmission({ id: 21, feedback: '' }) })
    expect(restored.get('#review-feedback').element.value).toBe('只给 21 号学生的草稿')
    expect(restored.text()).toContain('已恢复本机保存的未发布草稿')
  })

  it('保存草稿只写本机并提示未发布；采用当前版本/发布成功会清理草稿', async () => {
    const wrapper = mountPanel({ submission: makeSubmission({ id: 31, feedback: '旧', score: 80, review_revision: 2 }) })
    await wrapper.get('#review-feedback').setValue('本地未发布草稿')
    await buttonByText(wrapper, '保存草稿').trigger('click')
    const key = buildExperimentDraftKey({ teacherId: 1, submissionId: 31, source: 'unified' })
    expect(localStorage.getItem(key)).toContain('本地未发布草稿')
    expect(wrapper.text()).toContain('草稿已保存在本机（仅本页可见，尚未发布）')
    expect(wrapper.emitted('publish')).toBeUndefined()

    wrapper.vm.adoptCurrent({ score: 88.3, feedback: '当前生效评语' })
    await nextTick()
    expect(wrapper.get('#review-score').element.value).toBe('88.3')
    expect(wrapper.get('#review-feedback').element.value).toBe('当前生效评语')
    expect(localStorage.getItem(key)).toBeNull()
    expect(wrapper.text()).toContain('已采用当前生效版本')

    await wrapper.get('#review-feedback').setValue('再次修改')
    wrapper.vm.markPublished({ score: 90, feedback: '服务端已保存' })
    await nextTick()
    expect(localStorage.getItem(key)).toBeNull()
    expect(wrapper.get('#review-score').element.value).toBe('90')
    expect(wrapper.get('#review-feedback').element.value).toBe('服务端已保存')
  })

  it('只读/失权时禁用输入与发布并显示原因', async () => {
    const wrapper = mountPanel({ readOnly: true, blockedReason: '当前学期已关闭或教学班只读，不能修改评分。' })
    expect(wrapper.text()).toContain('当前学期已关闭或教学班只读')
    expect(wrapper.get('#review-score').attributes('disabled')).toBeDefined()
    expect(wrapper.get('#review-feedback').attributes('disabled')).toBeDefined()
    expect(wrapper.get('.save-button').attributes('disabled')).toBeDefined()
    await wrapper.get('#review-feedback').setValue('尝试写入')
    expect(wrapper.emitted('publish')).toBeUndefined()
  })

  it('未返回 review_revision 时显式降级提示，而不是假装修订保护存在', () => {
    const legacy = makeSubmission({ review_revision: undefined })
    const wrapper = mountPanel({ submission: legacy })
    expect(wrapper.text()).toContain('当前服务未返回评分修订号')
  })
})
