// 练习作答反馈：排队态、AI 未完成态（不得显示 0 分或完整 AI 成绩）、完成态与异议入口
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'

const appeals = vi.hoisted(() => ({ create: vi.fn(), withdraw: vi.fn(), reply: vi.fn() }))
vi.mock('../../../api/appeals.js', () => ({ appealsAPI: appeals }))

import PracticeSubmissionFeedback from '../PracticeSubmissionFeedback.vue'

function mountFeedback(submission) {
  return mount(PracticeSubmissionFeedback, {
    props: { submission },
    global: { plugins: [createPinia()] },
  })
}

const baseSubmission = {
  id: 11,
  problem: { id: 3, title: '统计列表中所有正数的和' },
  code: 'print(1)',
  grading_mode: 'deterministic',
  grading_status: 'completed',
  score: 100,
  max_score: 100,
  created_at: '2026-10-13T02:00:00Z',
  deterministic: { groups: [{ name: '公开用例', status: 'passed', passed: 3, total: 3 }], passed_count: 3, total_count: 3 },
  ai_result: null,
  ai_status: 'skipped',
  appeal: null,
  can_appeal: false,
}

describe('PracticeSubmissionFeedback', () => {
  beforeEach(() => vi.resetAllMocks())

  it('切换到提交代码核对时保留异议草稿和在途请求；换提交时隔离', async () => {
    const submission = { ...baseSubmission, grading_mode: 'ai', ai_status: 'completed', can_appeal: true }
    const wrapper = mountFeedback(submission)
    const tab = label => wrapper.findAll('.feedback-tabs button').find(el => el.text() === label).trigger('click')
    const reason = '请再核对本次练习的函数返回值与代码规范评分依据。'
    await tab('AI 反馈')
    await wrapper.get('.appeal-form textarea').setValue(reason)
    await tab('提交代码')
    await tab('AI 反馈')
    expect(wrapper.get('.appeal-form textarea').element.value).toBe(reason)
    let finish
    appeals.create.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    await wrapper.get('.appeal-form').trigger('submit')
    await tab('测试结果')
    await tab('AI 反馈')
    expect(wrapper.get('.appeal-form textarea').element.value).toBe(reason)
    expect(wrapper.get('.appeal-form button').element.disabled).toBe(true)
    expect(appeals.create).toHaveBeenCalledTimes(1)
    await wrapper.setProps({ submission: { ...submission, id: 42 } })
    await tab('AI 反馈')
    expect(wrapper.get('.appeal-form textarea').element.value).toBe('')
    await wrapper.get('.appeal-form textarea').setValue('下一份异议说明')
    finish({})
    await flushPromises()
    expect(wrapper.get('.appeal-form textarea').element.value).toBe('下一份异议说明')
    expect(wrapper.emitted('changed')).toBeUndefined()
  })

  it('达到成绩异议日上限时保留说明、显示服务端次数限制而非练习额度', async () => {
    const wrapper = mountFeedback({ ...baseSubmission, grading_mode: 'ai', ai_status: 'completed', can_appeal: true })
    const message = '每天最多提交 5 次成绩异议，请明天再试'
    appeals.create.mockRejectedValueOnce({ response: { status: 429, data: { detail: { code: 'APPEAL_DAILY_LIMITED', message } } } })
    await wrapper.findAll('.feedback-tabs button').find(el => el.text() === 'AI 反馈').trigger('click')
    const text = '请再核对本次练习的函数返回值与代码规范评分依据。'
    await wrapper.get('.appeal-form textarea').setValue(text)
    await wrapper.get('.appeal-form').trigger('submit')
    await flushPromises()
    expect(wrapper.get('.appeal-form textarea').element.value).toBe(text)
    expect(wrapper.get('.appeal-error').text()).toBe(message)
  })

  it('排队中展示名次，且不展示任何分数', () => {
    const wrapper = mountFeedback({
      ...baseSubmission,
      grading_status: 'queued',
      queue_position: 3,
      score: null,
      deterministic: null,
    })
    expect(wrapper.text()).toContain('排队中（第 3 位）')
    expect(wrapper.text()).toContain('判题完成后才会给出分数')
    expect(wrapper.text()).not.toContain('本次得分')
  })

  it('AI 未完成时展示「AI 评分未完成」与已完成的确定性分，不展示 0 分或 AI 四维', () => {
    const wrapper = mountFeedback({
      ...baseSubmission,
      grading_mode: 'ai',
      ai_status: 'pending',
      score: 60,
      ai_result: null,
    })
    expect(wrapper.text()).toContain('AI 评分未完成')
    expect(wrapper.text()).toContain('60 / 100')
    expect(wrapper.text()).toContain('3 / 3 个测试用例通过')
    expect(wrapper.text()).not.toContain('功能正确性 F')
    // 未完成评分绝不以 0 分顶替：得分区块只出现确定性分
    expect(wrapper.find('.score-value').text()).toBe('60 / 100')
  })

  it('AI 评分完成后渲染四维分与异议入口', async () => {
    const wrapper = mountFeedback({
      ...baseSubmission,
      grading_mode: 'ai',
      ai_status: 'completed',
      can_appeal: true,
      appeal: null,
      ai_result: {
        functional_score: 55, algorithm_score: 18, robustness_score: 8, quality_score: 9,
        final_score_100: 90, strengths: ['边界处理完整'], issues: [], suggestions: [], code_suggestions: [],
        test_groups: [], algorithm_items: [], quality_items: [],
      },
    })
    await wrapper.findAll('.feedback-tabs button').find(button => button.text() === 'AI 反馈').trigger('click')
    expect(wrapper.text()).toContain('功能正确性 F')
    expect(wrapper.text()).toContain('算法关键步骤 A')
    expect(wrapper.find('button').exists()).toBe(true)
    expect(wrapper.text()).toContain('我有异议')
  })

  it('判题失败时明确不计分，不折算为 0 分', () => {
    const wrapper = mountFeedback({
      ...baseSubmission,
      grading_status: 'failed',
      score: 0,
      ai_status: 'failed',
      grading_mode: 'ai',
    })
    expect(wrapper.text()).toContain('判题失败，本次不计分')
    expect(wrapper.text()).not.toContain('本次得分')
  })

  it('评分标准更新时提示历史成绩不参与当前榜单', () => {
    const wrapper = mountFeedback({ ...baseSubmission, grading_version_stale: true })
    expect(wrapper.text()).toContain('本题评分标准已更新')
  })

  it('保留撤回记录，同时允许在有效期内重新申请；关闭后只读', async () => {
    const submission = {
      ...baseSubmission, grading_mode: 'ai', ai_status: 'completed', can_appeal: true,
      appeal: { id: 7, status: 'withdrawn', reason: '原说明', score_before: 0 },
    }
    const wrapper = mountFeedback(submission)
    await wrapper.findAll('.feedback-tabs button').find(button => button.text() === 'AI 反馈').trigger('click')
    expect(wrapper.text()).toContain('已撤回')
    expect(wrapper.text()).toContain('原说明')
    const reason = '请再次核对本次练习的函数返回值与代码规范评分依据。'
    await wrapper.get('.appeal-form textarea').setValue(reason)
    await wrapper.get('.appeal-form').trigger('submit')
    expect(appeals.create).toHaveBeenCalledWith({ target_kind: 'practice_submission', target_id: 11, reason })
    await wrapper.setProps({ submission: { ...submission, can_appeal: false } })
    expect(wrapper.find('.appeal-form').exists()).toBe(false)
    expect(wrapper.text()).toContain('已撤回')
  })

  it('排队中实时更新已等待时长，Worker 离线与超时暂停时给出明确说明并支持手动刷新', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'Date'] })
    try {
      vi.setSystemTime(new Date('2026-12-23T16:30:10Z'))
      const wrapper = mount(PracticeSubmissionFeedback, {
        props: {
          submission: {
            ...baseSubmission,
            grading_status: 'queued',
            queue_position: 1,
            score: null,
            deterministic: null,
            created_at: '2026-12-23T16:30:00Z',
            server_time: '2026-12-23T16:30:10Z',
            queue_health: {
              worker_online: false,
              active_workers: 0,
              diagnostic_code: 'NO_ACTIVE_WORKER',
              diagnostic_message: '当前练习判题服务暂未响应或未启动，你的提交已保存，服务恢复后将自动完成判题；如持续排队请联系管理员。',
            },
          },
          showRefresh: true,
        },
        global: { plugins: [createPinia()] },
      })
      expect(wrapper.text()).toContain('已等待 10 秒')
      expect(wrapper.text()).toContain('当前练习判题服务暂未响应或未启动')
      await vi.advanceTimersByTimeAsync(25000)
      expect(wrapper.text()).toContain('已等待 35 秒')
      await wrapper.get('.notice-refresh-btn').trigger('click')
      expect(wrapper.emitted('refresh')).toHaveLength(1)
      wrapper.unmount()
    } finally {
      vi.useRealTimers()
    }
  })

  it('判题失败展示脱敏失败原因并支持点击重新提交', async () => {
    const wrapper = mount(PracticeSubmissionFeedback, {
      props: {
        submission: {
          ...baseSubmission,
          grading_status: 'failed',
          score: null,
          failure_reason: '判题运行环境暂时异常，本次不计分，请稍后重试。',
        },
        canRetry: true,
      },
      global: { plugins: [createPinia()] },
    })
    expect(wrapper.text()).toContain('失败原因：判题运行环境暂时异常，本次不计分，请稍后重试。')
    await wrapper.get('.notice-retry-btn').trigger('click')
    expect(wrapper.emitted('retry')).toHaveLength(1)
  })
})
