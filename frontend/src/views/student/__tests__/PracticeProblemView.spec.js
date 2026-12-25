// 学生练习作答页：幂等提交、排队反馈、额度耗尽与权限不足
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createRouter, createWebHistory } from 'vue-router'
import { createPinia } from 'pinia'

const api = vi.hoisted(() => ({
  listProblems: vi.fn(),
  getProblem: vi.fn(),
  submit: vi.fn(),
  getSubmission: vi.fn(),
  getMine: vi.fn(),
  leaderboard: vi.fn(),
}))

vi.mock('../../../api/practice.js', () => ({ practiceAPI: api, adminPracticeAPI: {} }))

import PracticeProblemView from '../PracticeProblemView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', component: { template: '<div />' } },
    { path: '/student/practice', component: { template: '<div class="center" />' } },
    { path: '/student/practice/mine', component: { template: '<div class="mine" />' } },
    { path: '/student/practice/problems/:id', component: PracticeProblemView },
    { path: '/student/practice/submissions/:id', component: { template: '<div class="submission" />' } },
  ],
})

const problemDetail = {
  id: 3,
  title: '统计列表中所有正数的和',
  difficulty: 'medium',
  tags: ['列表'],
  prompt: '返回列表中所有正数的和，空列表返回 0。',
  starter_code: 'def sum_positive(values):\n    return 0',
  status: 'published',
  grading_mode: 'deterministic',
  time_limit_ms: 2000,
  distinct_solvers: 4,
  my_best_score: 60,
  latest_submission_id: null,
  grading_standard_updated: false,
}

async function mountView() {
  router.push('/student/practice/problems/3')
  await router.isReady()
  return mount(PracticeProblemView, {
    global: {
      plugins: [router, createPinia()],
      stubs: { Teleport: true, PracticeCodeEditor: { props: ['modelValue'], emits: ['update:modelValue', 'reset', 'submit'], template: `<div><textarea :value="modelValue" @input="$emit('update:modelValue', $event.target.value)" /><button type="button" @click="$emit('reset')">重置</button></div>` }, AppLayout: { template: '<div class="layout"><slot /></div>' } },
    },
  })
}

enableAutoUnmount(afterEach)

describe('PracticeProblemView', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    api.getProblem.mockResolvedValue({ data: problemDetail })
  })

  it('按服务端 UTC 换日解除提交限制，保留已填代码且不自动提交', async () => {
    const wrapper = await mountView()
    await flushPromises()
    const editor = wrapper.get('textarea')
    const submit = wrapper.get('.answer-form button[type=submit]')
    await editor.setValue('print(123)')
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    try {
      vi.setSystemTime(new Date(Date.now() + 60000))
      const date = 'Tue, 15 Sep 2026 23:59:58 GMT'
      api.submit.mockRejectedValueOnce({ response: { status: 429, headers: { date },
        data: { detail: { code: 'QUOTA_EXHAUSTED' } } } })
      await wrapper.get('.answer-form').trigger('submit')
      await flushPromises()
      const local = new Date('2026-09-16T00:00:00Z').toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false })
      expect(wrapper.text()).toContain(local)
      expect(wrapper.text()).not.toContain('明天 0 点')
      await vi.advanceTimersByTimeAsync(1999)
      expect(submit.element.disabled).toBe(true)
      await vi.advanceTimersByTimeAsync(1)
      expect(submit.element.disabled).toBe(false)
      expect(wrapper.text()).not.toContain('今日额度已用完')
      expect(editor.element.value).toBe('print(123)')
      expect(api.submit).toHaveBeenCalledTimes(1)
    } finally { vi.useRealTimers() }
  })

  it('短时限流不应锁定整天，可自行重试同一份作答', async () => {
    api.submit.mockRejectedValueOnce({ response: { status: 429, data: { detail: { code: 'RATE_LIMITED' } } } })
    const wrapper = await mountView()
    await flushPromises()
    const form = wrapper.get('.answer-form')
    await form.trigger('submit')
    await flushPromises()
    expect(wrapper.text()).toContain('操作过于频繁')
    expect(form.get('button[type=submit]').element.disabled).toBe(false)
    api.submit.mockResolvedValueOnce({ data: { id: 27, grading_status: 'completed' } })
    api.getSubmission.mockResolvedValueOnce({ data: { id: 27, grading_status: 'completed', score: 100 } })
    await form.trigger('submit')
    await flushPromises()
    expect(api.submit.mock.calls[1]).toEqual(api.submit.mock.calls[0])
  })

  it('渲染题目、初始代码与我的最高分', async () => {
    const wrapper = await mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('统计列表中所有正数的和')
    expect(wrapper.text()).toContain('中等')
    expect(wrapper.find('textarea').element.value).toContain('def sum_positive')
    expect(wrapper.text()).toContain('60')
  })

  it('提交携带 client_request_id 并展示排队名次', async () => {
    api.submit.mockResolvedValue({ data: { id: 21, grading_status: 'queued', queue_position: 2 } })
    api.getSubmission.mockResolvedValue({
      data: {
        id: 21,
        problem: { id: 3, title: problemDetail.title },
        code: 'def sum_positive(values):\n    return 0',
        grading_status: 'queued',
        grading_mode: 'deterministic',
        queue_position: 2,
        score: null,
        max_score: 100,
        deterministic: null,
        ai_result: null,
        ai_status: 'skipped',
        appeal: null,
        can_appeal: false,
      },
    })
    const wrapper = await mountView()
    await flushPromises()
    await wrapper.find('form.answer-form').trigger('submit')
    await flushPromises()

    expect(api.submit).toHaveBeenCalledTimes(1)
    const [problemId, code, requestId] = api.submit.mock.calls[0]
    expect(problemId).toBe('3')
    expect(code).toContain('def sum_positive')
    expect(typeof requestId).toBe('string')
    expect(requestId.length).toBeGreaterThan(8)
    expect(wrapper.text()).toContain('排队中（第 2 位）')
  })

  it('新作答已受理时立即替换旧分数和异议入口，刷新失败只重读新作答', async () => {
    const previous = { id: 20, grading_mode: 'ai', grading_status: 'completed', ai_status: 'completed', can_appeal: true, score: 80, max_score: 100 }
    const accepted = { id: 21, grading_mode: 'ai', grading_status: 'queued', queue_position: 2 }
    let failRead
    api.getProblem.mockResolvedValue({ data: { ...problemDetail, grading_mode: 'ai', latest_submission_id: 20 } })
    api.getSubmission
      .mockResolvedValueOnce({ data: previous })
      .mockImplementationOnce(() => new Promise((_, reject) => { failRead = reject }))
      .mockResolvedValueOnce({ data: { ...previous, id: 21, score: 95 } })
    api.submit.mockResolvedValue({ data: accepted })
    const wrapper = await mountView()
    await flushPromises()
    const feedback = wrapper.get('.feedback-wrap')
    expect(feedback.get('.score-value').text()).toBe('80 / 100')
    await feedback.findAll('button').find(button => button.text() === 'AI 反馈').trigger('click')
    expect(feedback.find('.appeal-panel textarea').exists()).toBe(true)

    await wrapper.get('form.answer-form').trigger('submit')
    await flushPromises()
    expect(feedback.find('.score-value').exists()).toBe(false)
    expect(feedback.find('.appeal-panel').exists()).toBe(false)
    expect(feedback.text()).toContain('排队中（第 2 位）')

    failRead({ response: { status: 503 } })
    await flushPromises()
    expect(feedback.text()).toContain('排队中（第 2 位）')
    expect(feedback.find('.score-value').exists()).toBe(false)
    await feedback.findAll('button').find(button => button.text() === '刷新结果').trigger('click')
    await flushPromises()
    expect(feedback.get('.score-value').text()).toBe('95 / 100')
    expect(api.getSubmission.mock.calls.map(([id]) => id)).toEqual([20, 21, 21])
    expect(api.submit).toHaveBeenCalledTimes(1)
  })

  it('新作答未被受理时，上次仍在排队的作答继续自动刷新', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    try {
      api.getProblem.mockResolvedValue({ data: { ...problemDetail, latest_submission_id: 20 } })
      api.getSubmission
        .mockResolvedValueOnce({ data: { id: 20, grading_status: 'queued', queue_position: 2 } })
        .mockResolvedValueOnce({ data: { id: 20, grading_status: 'completed', score: 70, max_score: 100 } })
      api.submit.mockRejectedValue({ response: { status: 503 } })
      const wrapper = await mountView()
      await flushPromises()
      expect(wrapper.get('.feedback-wrap').text()).toContain('排队中')
      await wrapper.get('form.answer-form').trigger('submit')
      await flushPromises()
      expect(wrapper.get('.submit-error').text()).toBeTruthy()
      await vi.advanceTimersByTimeAsync(3000)
      expect(wrapper.get('.feedback-wrap .score-value').text()).toBe('70 / 100')
      expect(api.getSubmission.mock.calls.map(([id]) => id)).toEqual([20, 20])
    } finally {
      vi.useRealTimers()
    }
  })

  it('新作答受理后，旧轮询的迟到结果不覆盖本次作答', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    try {
      let finishOldRead
      api.getProblem.mockResolvedValue({ data: { ...problemDetail, latest_submission_id: 20 } })
      api.getSubmission
        .mockResolvedValueOnce({ data: { id: 20, grading_status: 'queued' } })
        .mockImplementationOnce(() => new Promise(resolve => { finishOldRead = resolve }))
        .mockResolvedValueOnce({ data: { id: 21, grading_status: 'completed', score: 95, max_score: 100 } })
      api.submit.mockResolvedValue({ data: { id: 21, grading_status: 'queued' } })
      const wrapper = await mountView()
      await flushPromises()
      await vi.advanceTimersByTimeAsync(3000)
      await wrapper.get('form.answer-form').trigger('submit')
      await flushPromises()
      finishOldRead({ data: { id: 20, grading_status: 'completed', score: 70, max_score: 100 } })
      await flushPromises()
      expect(api.getSubmission.mock.calls.map(([id]) => id)).toEqual([20, 20, 21])
      expect(wrapper.get('.feedback-wrap .score-value').text()).toBe('95 / 100')
    } finally {
      vi.useRealTimers()
    }
  })

  it('额度耗尽时展示「今日额度已用完」', async () => {
    api.submit.mockRejectedValue({ response: { status: 429, data: { detail: { code: 'QUOTA_EXHAUSTED', message: '今日额度已用完' } } } })
    const wrapper = await mountView()
    await flushPromises()
    await wrapper.find('form.answer-form').trigger('submit')
    await flushPromises()
    expect(wrapper.text()).toContain('今日额度已用完')
  })

  it('权限不足时不展示作答表单', async () => {
    api.getProblem.mockRejectedValue({ response: { status: 403, data: {} } })
    const wrapper = await mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('权限不足')
    expect(wrapper.find('form.answer-form').exists()).toBe(false)
  })

  it('题目不存在时展示空态并保留返回入口', async () => {
    api.getProblem.mockRejectedValue({ response: { status: 404, data: {} } })
    const wrapper = await mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('题目不存在或已下架')
  })
  it('重置取消保留代码，确认后恢复模板', async () => {
    const wrapper = await mountView()
    await flushPromises()
    await wrapper.find('textarea').setValue('print(42)')
    await wrapper.findAll('button').find(button => button.text() === '重置').trigger('click')
    await wrapper.findAll('button').find(button => button.text() === '继续编辑').trigger('click')
    expect(wrapper.find('textarea').element.value).toBe('print(42)')
    await wrapper.findAll('button').find(button => button.text() === '重置').trigger('click')
    await wrapper.findAll('button').find(button => button.text() === '确认重置').trigger('click')
    await flushPromises()
    expect(wrapper.find('textarea').element.value).toBe(problemDetail.starter_code)
  })

  it('网络失败不会误报题目不存在', async () => {
    api.getProblem.mockRejectedValue({ response: { status: 500 } })
    const wrapper = await mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('加载失败')
    expect(wrapper.text()).not.toContain('题目不存在或已下架')
  })

  it('窄屏切换题目/代码/结果页签时不销毁编辑器状态，且展示评分版本更新提示与公开样例', async () => {
    api.getProblem.mockResolvedValue({
      data: {
        ...problemDetail,
        grading_standard_updated: true,
        public_cases: [{ input: '[1, -2, 3]', expected_output: '4' }],
      },
    })
    const wrapper = await mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('本题评分标准已更新')
    expect(wrapper.text()).toContain('[1, -2, 3]')
    await wrapper.get('textarea').setValue('def sum_positive(v): return 99')
    const panes = wrapper.findAll('.mobile-panes button')
    await panes[0].trigger('click')
    await panes[2].trigger('click')
    await panes[1].trigger('click')
    expect(wrapper.get('textarea').element.value).toBe('def sum_positive(v): return 99')
  })

  it('额度耗尽响应缺少服务端时间时不伪造重置时间', async () => {
    api.submit.mockRejectedValueOnce({ response: { status: 429, data: { detail: { code: 'QUOTA_EXHAUSTED' } } } })
    const wrapper = await mountView()
    await flushPromises()
    await wrapper.get('form.answer-form').trigger('submit')
    await flushPromises()
    expect(wrapper.text()).toContain('今日额度已用完')
    expect(wrapper.text()).not.toContain('重置后可重试')
    expect(wrapper.get('.answer-form button[type=submit]').element.disabled).toBe(true)
  })

  it('S02: 安全渲染题面 Markdown（标题/列表/代码块）并剥离 XSS 脚本与危险属性', async () => {
    api.getProblem.mockResolvedValue({
      data: {
        ...problemDetail,
        prompt: [
          '## 题目描述',
          '给定整数列表 `values`，统计严格大于 0 的元素个数。',
          '',
          '- 忽略负数与 0',
          '- 空列表返回 0',
          '',
          '```python',
          'count_above([1, 2, 3])  # -> 3',
          '```',
          '',
          '<script>window.__xss = 1</script><img src="x" onerror="alert(1)"><a href="javascript:alert(2)">危险链接</a>',
        ].join('\n'),
      },
    })
    const wrapper = await mountView()
    await flushPromises()
    const md = wrapper.get('.prompt-markdown')
    expect(md.find('h2').text()).toBe('题目描述')
    expect(md.findAll('li')).toHaveLength(2)
    expect(md.find('pre code').text()).toContain('count_above([1, 2, 3])')
    expect(md.text()).not.toContain('## 题目描述')
    expect(md.text()).not.toContain('```python')
    expect(md.html()).not.toContain('<script')
    expect(md.html()).not.toContain('onerror')
    expect(md.html()).not.toContain('javascript:')
  })

  it('S03: 公开样例将类型化 AST/JSON 编码解码为可读展示且不改动原始数据', async () => {
    const rawCases = [
      {
        id: 'p1',
        input: { t: 'tuple', v: [{ t: 'list', v: [{ t: 'int', v: 1 }, { t: 'int', v: 2 }, { t: 'int', v: 3 }] }] },
        expected: { t: 'int', v: 3 },
      },
      {
        id: 'p2',
        input: { t: 'tuple', v: [{ t: 'list', v: [] }] },
        expected: { t: 'int', v: 0 },
      },
    ]
    const snapshot = JSON.stringify(rawCases)
    api.getProblem.mockResolvedValue({ data: { ...problemDetail, public_cases: rawCases } })
    const wrapper = await mountView()
    await flushPromises()
    const cells = wrapper.findAll('.sample-table tbody td').map((td) => td.text())
    expect(cells).toEqual(['[1, 2, 3]', '3', '[]', '0'])
    expect(wrapper.text()).not.toContain('"t":"tuple"')
    expect(wrapper.text()).not.toContain('"t":"int"')
    expect(JSON.stringify(rawCases)).toBe(snapshot)
  })

  it('S04: 同一代码正在排队时阻止重复提交刷屏，修改代码后允许新提交；失败后支持安全重试', async () => {
    api.submit
      .mockResolvedValueOnce({ data: { id: 62128, grading_status: 'queued', queue_position: 1 } })
      .mockResolvedValueOnce({ data: { id: 62129, grading_status: 'queued', queue_position: 2 } })
    api.getSubmission
      .mockResolvedValueOnce({
        data: {
          id: 62128,
          code: problemDetail.starter_code,
          grading_status: 'queued',
          grading_mode: 'deterministic',
          queue_position: 1,
          created_at: '2026-12-23T16:30:07Z',
          server_time: '2026-12-23T16:30:40Z',
          queue_health: { worker_online: false, active_workers: 0, diagnostic_code: 'NO_ACTIVE_WORKER' },
        },
      })
      .mockResolvedValueOnce({
        data: {
          id: 62128,
          code: problemDetail.starter_code,
          grading_status: 'failed',
          grading_mode: 'deterministic',
          failure_reason: '判题运行环境暂时异常，本次不计分，请稍后重试。',
        },
      })
      .mockResolvedValueOnce({
        data: {
          id: 62129,
          code: problemDetail.starter_code,
          grading_status: 'completed',
          grading_mode: 'deterministic',
          score: 100,
          max_score: 100,
        },
      })

    const wrapper = await mountView()
    await flushPromises()
    const submitBtn = wrapper.get('.answer-form button[type=submit]')
    await wrapper.get('form.answer-form').trigger('submit')
    await flushPromises()

    expect(api.submit).toHaveBeenCalledTimes(1)
    expect(submitBtn.element.disabled).toBe(true)
    expect(submitBtn.text()).toContain('排队中')
    // 再次触发表单提交不会发出重复请求
    await wrapper.get('form.answer-form').trigger('submit')
    await flushPromises()
    expect(api.submit).toHaveBeenCalledTimes(1)

    // 手动点击刷新状态，拉回 failed 并展示失败原因与重新提交按钮
    await wrapper.get('.feedback-wrap .notice-refresh-btn').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('判题运行环境暂时异常')
    expect(submitBtn.element.disabled).toBe(false)

    // 点击失败提示中的「重新提交」使用全新的 client_request_id
    await wrapper.get('.feedback-wrap .notice-retry-btn').trigger('click')
    await flushPromises()
    expect(api.submit).toHaveBeenCalledTimes(2)
    expect(api.submit.mock.calls[1][2]).not.toBe(api.submit.mock.calls[0][2])
  })

})
