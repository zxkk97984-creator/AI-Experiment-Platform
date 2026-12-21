// 练习提交详情与成绩异议抽屉（S40 / S46）：严格传递 submission.id（非 problem.id）与 20-2000 字校验
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { createPinia } from 'pinia'

const practiceApi = vi.hoisted(() => ({ getSubmission: vi.fn() }))
const appealsApi = vi.hoisted(() => ({ create: vi.fn(), withdraw: vi.fn(), reply: vi.fn() }))

vi.mock('../../../api/practice.js', () => ({ practiceAPI: practiceApi }))
vi.mock('../../../api/appeals.js', () => ({ appealsAPI: appealsApi }))

import PracticeSubmissionView from '../PracticeSubmissionView.vue'

enableAutoUnmount(afterEach)

function makeSubmission(overrides = {}) {
  return {
    id: 208,
    problem: { id: 99, title: '寻找第一个重复元素', grading_mode: 'ai' },
    code: 'def first_repeat(v): return None',
    grading_mode: 'ai',
    grading_status: 'completed',
    grading_version_id: 4,
    score: 76,
    max_score: 100,
    created_at: '2026-12-17T10:30:00Z',
    deterministic: { groups: [], passed_count: 2, total_count: 2 },
    ai_status: 'completed',
    ai_result: { functional_score: 46, algorithm_score: 14, robustness_score: 8, quality_score: 8, final_score_100: 76 },
    appeal: null,
    can_appeal: true,
    ...overrides,
  }
}

async function mountView(id = 208) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/student/practice/submissions/:id', component: PracticeSubmissionView },
      { path: '/student/practice/mine', component: { template: '<div />' } },
      { path: '/student/practice', component: { template: '<div />' } },
      { path: '/student/practice/problems/:id', component: { template: '<div />' } },
      { path: '/student/notifications', component: { template: '<div />' } },
    ],
  })
  await router.push(`/student/practice/submissions/${id}`)
  await router.isReady()
  const wrapper = mount(PracticeSubmissionView, {
    global: {
      plugins: [router, createPinia()],
      stubs: {
        Teleport: true,
        AppLayout: { template: '<div><slot /></div>' },
      },
    },
  })
  await flushPromises()
  return { wrapper, router }
}

describe('PracticeSubmissionView (S40 / S46)', () => {
  beforeEach(() => vi.resetAllMocks())

  it('打开异议抽屉时自动带入 submission.id（而非 problem.id），校验 19/20/2001 字并展示 7 天提示', async () => {
    practiceApi.getSubmission.mockResolvedValue({ data: makeSubmission() })
    appealsApi.create.mockResolvedValue({ data: { id: 501 } })
    const { wrapper } = await mountView(208)

    expect(wrapper.get('.score-value').text()).toBe('76 / 100')
    expect(wrapper.text()).toContain('仅本人可见')
    await wrapper.get('.appeal-drawer-trigger').trigger('click')
    await flushPromises()

    expect(wrapper.get('#appeal-target-id').element.value).toBe('208')
    expect(wrapper.text()).toContain('只有实际参与计分的 AI 评分结果可在公布后 7 天内申请。')

    await wrapper.get('#appeal-reason-input').setValue('x'.repeat(19))
    await wrapper.get('#practice-appeal-drawer-form').trigger('submit')
    expect(appealsApi.create).not.toHaveBeenCalled()

    await wrapper.get('#appeal-reason-input').setValue('x'.repeat(2001))
    await wrapper.get('#practice-appeal-drawer-form').trigger('submit')
    expect(appealsApi.create).not.toHaveBeenCalled()

    const validReason = '我的程序已经处理了空列表，请核对边界条件一项是否计入得分。'
    await wrapper.get('#appeal-reason-input').setValue(validReason)
    await wrapper.get('#practice-appeal-drawer-form').trigger('submit')
    await flushPromises()

    expect(appealsApi.create).toHaveBeenCalledWith({
      target_kind: 'practice_submission',
      target_id: 208,
      reason: validReason,
    })
  })

  it('非 AI 或不可申诉提交不展示抽屉入口，提交失败保留草稿', async () => {
    practiceApi.getSubmission.mockResolvedValueOnce({ data: makeSubmission({ grading_mode: 'deterministic', can_appeal: false }) })
    const { wrapper } = await mountView(208)
    expect(wrapper.find('.appeal-drawer-trigger').exists()).toBe(false)
    wrapper.unmount()

    practiceApi.getSubmission.mockResolvedValueOnce({ data: makeSubmission() })
    appealsApi.create.mockRejectedValueOnce({ response: { status: 409, data: { detail: { message: '已存在有效异议' } } } })
    const { wrapper: wrapper2 } = await mountView(208)
    await wrapper2.get('.appeal-drawer-trigger').trigger('click')
    const draft = '请复核本次边界条件与时间复杂度评分依据。'
    await wrapper2.get('#appeal-reason-input').setValue(draft)
    await wrapper2.get('#practice-appeal-drawer-form').trigger('submit')
    await flushPromises()
    expect(wrapper2.get('#appeal-reason-input').element.value).toBe(draft)
    expect(wrapper2.text()).toContain('已存在有效异议')
  })
})
