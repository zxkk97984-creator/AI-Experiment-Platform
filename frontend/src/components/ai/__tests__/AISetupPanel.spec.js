// 一键 AI 配置：练习题库口径 deterministic|ai 与服务端评分版本口径 legacy|shadow|active 的映射
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'

const api = vi.hoisted(() => ({
  createSetupJob: vi.fn(),
  getSetupJob: vi.fn(),
  saveSetupDraft: vi.fn(),
  retrySetupJob: vi.fn(),
  createTrialRun: vi.fn(),
  getTrialRun: vi.fn(),
  enableSetupJob: vi.fn(),
}))

vi.mock('../../../api/aiGrading.js', () => ({ aiGradingAPI: api }))

import AISetupPanel from '../AISetupPanel.vue'

const READY_JOB = {
  id: 31, question_kind: 'practice_problem', question_id: 1, stage: 'draft_ready', progress: 100,
  draft_revision: 1, draft_entry_function: 'solve',
  draft_teacher_constraints: {}, draft_compare_rules: {}, draft_score_cap_rules: [],
  draft_rubric_id: 5, draft_rubric_status: 'draft',
  draft_rubric: {
    rubric_version: 1,
    algorithm_criteria: [{ id: 'A1', name: '正确性', points: 20 }],
    quality_criteria: [{ id: 'Q1', name: '可读性', points: 10 }],
  },
  draft_test_groups: [],
  generate_test_groups: true,
  error_code: null, error_message: null,
}

function mountPanel(props = {}) {
  return mount(AISetupPanel, {
    props: {
      kind: 'practice_problem',
      questionId: 1,
      referenceSolution: 'def solve(nums):\n    return sum(nums)',
      gradingMode: 'deterministic',
      ...props,
    },
    global: {
      plugins: [createPinia()],
      stubs: { AppIcon: true, UiProgress: true },
    },
  })
}

describe('AISetupPanel 评分模式映射', () => {
  beforeEach(() => {
    vi.resetAllMocks()
  })

  it('练习题目 deterministic 口径提交 setup-jobs 时使用评分版本口径 active', async () => {
    api.createSetupJob.mockResolvedValue({ data: READY_JOB })
    const wrapper = mountPanel()

    await wrapper.get('.setup-head .btn-primary').trigger('click')
    await flushPromises()

    expect(api.createSetupJob).toHaveBeenCalledWith(expect.objectContaining({
      question_kind: 'practice_problem',
      question_id: 1,
      grading_mode: 'active',
    }))
    wrapper.unmount()
  })

  it('合法评分版本口径保持原值', async () => {
    api.createSetupJob.mockResolvedValue({ data: READY_JOB })
    const wrapper = mountPanel({ gradingMode: 'shadow' })

    await wrapper.get('.setup-head .btn-primary').trigger('click')
    await flushPromises()

    expect(api.createSetupJob).toHaveBeenCalledWith(expect.objectContaining({
      grading_mode: 'shadow',
    }))
    wrapper.unmount()
  })
})
