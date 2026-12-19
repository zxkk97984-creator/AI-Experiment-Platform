// 管理员练习设置：判题方式切换、预检未就绪清单、AI 预检 409 拦截与额度耗尽
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createRouter, createWebHistory } from 'vue-router'
import { createPinia } from 'pinia'

const api = vi.hoisted(() => ({
  getSettings: vi.fn(),
  updateSettings: vi.fn(),
  getAiPreflight: vi.fn(),
}))

vi.mock('../../../api/practice.js', () => ({ practiceAPI: {}, adminPracticeAPI: api }))

import PracticeSettingsView from '../PracticeSettingsView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', component: { template: '<div />' } },
    { path: '/admin/practice/settings', component: PracticeSettingsView },
    { path: '/admin/practice/problems/:id/edit', component: { template: '<div class="edit" />' } },
    { path: '/admin/practice/usage', component: { template: '<div class="usage" />' } },
  ],
})

const settings = {
  grading_mode: 'deterministic',
  daily_submission_cap_per_student: 20,
  daily_ai_budget_tokens: 100000,
  daily_ai_budget_amount: 10,
  max_concurrent_practice_jobs: 4,
}

const preflightReady = { ready: true, problems: [], checked_at: '2026-10-13T02:00:00Z' }
const preflightBlocked = {
  ready: false,
  problems: [{ id: 4, title: '统计列表中所有正数的和', status: 'published', missing: ['locked_rubric', 'active_version'] }],
  checked_at: '2026-10-13T02:00:00Z',
}

async function mountView() {
  router.push('/admin/practice/settings')
  await router.isReady()
  return mount(PracticeSettingsView, {
    global: {
      plugins: [router, createPinia()],
      stubs: { AppLayout: { template: '<div class="layout"><slot /></div>' } },
    },
  })
}

describe('PracticeSettingsView', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    api.getSettings.mockResolvedValue({ data: settings })
    api.getAiPreflight.mockResolvedValue({ data: preflightReady })
  })

  it('渲染当前判题方式与额度配置', async () => {
    const wrapper = await mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('当前：普通判题')
    expect(wrapper.text()).toContain('AI 预检通过')
    const capInput = wrapper.findAll('input[type="number"]')[0]
    expect(capInput.element.value).toBe('20')
  })

  it('预检未就绪时列出缺少的评分标准', async () => {
    api.getAiPreflight.mockResolvedValue({ data: preflightBlocked })
    const wrapper = await mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('AI 预检有 1 道题未就绪')
    expect(wrapper.text()).toContain('评分标准未锁定')
  })

  it('切到 AI 判题走 PATCH，并提示只影响新提交', async () => {
    api.updateSettings.mockResolvedValue({ data: { ...settings, grading_mode: 'ai' } })
    const wrapper = await mountView()
    await flushPromises()
    const aiBtn = wrapper.findAll('button').find((btn) => btn.text() === 'AI 综合判题')
    await aiBtn.trigger('click')
    await flushPromises()
    expect(api.updateSettings).toHaveBeenCalledWith({ grading_mode: 'ai' })
  })

  it('预检未通过时展示后端返回的阻塞清单', async () => {
    api.updateSettings.mockRejectedValue({
      response: {
        status: 409,
        // 后端全局错误信封：{code, message, fields}
        data: { detail: { code: 'AI_PREFLIGHT_FAILED', message: 'AI 预检未通过', fields: { problems: preflightBlocked.problems } } },
      },
    })
    const wrapper = await mountView()
    await flushPromises()
    const aiBtn = wrapper.findAll('button').find((btn) => btn.text() === 'AI 综合判题')
    await aiBtn.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('切换被拒绝，以下题目尚未准备完成')
    expect(wrapper.text()).toContain('统计列表中所有正数的和')
    expect(wrapper.text()).toContain('评分标准未锁定')
    expect(wrapper.text()).toContain('缺少已启用的评分版本')
  })

  it('权限不足时不展示设置表单', async () => {
    api.getSettings.mockRejectedValue({ response: { status: 403, data: {} } })
    const wrapper = await mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('权限不足')
    expect(wrapper.find('.settings-grid').exists()).toBe(false)
  })

  it('AI 预算耗尽时提示额度已用完', async () => {
    api.getAiPreflight.mockResolvedValue({ data: { ...preflightReady, ai_budget: { exhausted: true, tokens_used: 100000, tokens_budget: 100000 } } })
    const wrapper = await mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('今日额度已用完')
  })

  it('切到 AI 前先执行全量预检，未就绪时阻止切换且不调用 PATCH', async () => {
    api.getAiPreflight.mockResolvedValue({ data: preflightBlocked })
    const wrapper = await mountView()
    await flushPromises()
    const aiBtn = wrapper.findAll('button').find((btn) => btn.text().trim() === 'AI 综合判题')
    await aiBtn.trigger('click')
    await flushPromises()
    expect(api.getAiPreflight).toHaveBeenCalledTimes(2)
    expect(api.updateSettings).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('切换被拒绝，以下题目尚未准备完成')
    expect(wrapper.text()).toContain('共 1 道')
  })

  it('判题队列积压时提示并发占用', async () => {
    api.getAiPreflight.mockResolvedValue({ data: { ...preflightReady, queue: { queued: 3, running: 4, max_concurrent: 4 } } })
    const wrapper = await mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('练习判题队列积压 3 项')
  })
})

describe('练习额度修改安全性', () => {
  const control = (wrapper, index) => wrapper.findAll('input[type="number"]')[index]
  const button = (wrapper, text) => wrapper.findAll('button').find(b => b.text() === text)
  const save = wrapper => button(wrapper, '保存配置')
  beforeEach(() => {
    vi.resetAllMocks()
    api.getSettings.mockResolvedValue({ data: settings })
    api.getAiPreflight.mockResolvedValue({ data: preflightReady })
    api.updateSettings.mockImplementation(values => Promise.resolve({ data: { ...settings, ...values } }))
  })

  it('清空预算不能被静默转换为不限制，明确输入 0 可以保存', async () => {
    const wrapper = await mountView(); await flushPromises()
    const token = control(wrapper, 1)
    await token.setValue('')
    expect(save(wrapper).element.disabled).toBe(true)
    await save(wrapper).trigger('click')
    expect(api.updateSettings).not.toHaveBeenCalled()
    await token.setValue('0')
    expect(save(wrapper).element.disabled).toBe(false)
    await save(wrapper).trigger('click')
    expect(api.updateSettings).toHaveBeenCalledExactlyOnceWith({ daily_ai_budget_tokens: 0 })
  })

  it('只修改并发量时不回写旧预算，以服务端回执更新其他字段', async () => {
    api.updateSettings.mockResolvedValueOnce({ data: { ...settings, daily_ai_budget_tokens: 72000, max_concurrent_practice_jobs: 8 } })
    const wrapper = await mountView(); await flushPromises()
    await control(wrapper, 3).setValue('8')
    await save(wrapper).trigger('click')
    await flushPromises()
    expect(api.updateSettings).toHaveBeenCalledExactlyOnceWith({ max_concurrent_practice_jobs: 8 })
    expect(control(wrapper, 1).element.value).toBe('72000')
    expect(save(wrapper).element.disabled).toBe(true)
  })

  it('表单遵守接口上下限、整数与金额类型', async () => {
    const wrapper = await mountView(); await flushPromises()
    const invalid = [[0, '10001'], [0, '0.5'], [1, '-1'], [1, '100000001'], [2, '1000001'], [3, '0'], [3, '17'], [3, '2.1']]
    for (const [index, value] of invalid) {
      const input = control(wrapper, index)
      const original = input.element.value
      await input.setValue(value)
      expect(save(wrapper).element.disabled, String(value)).toBe(true)
      await input.setValue(original)
    }
    await control(wrapper, 2).setValue('0.25')
    await control(wrapper, 3).setValue('16')
    await save(wrapper).trigger('click')
    expect(api.updateSettings).toHaveBeenCalledWith({ daily_ai_budget_amount: 0.25, max_concurrent_practice_jobs: 16 })
  })

  it('重新预检和切换判题模式都保留尚未保存的额度，不把新接口值当成本地修改', async () => {
    const wrapper = await mountView(); await flushPromises()
    await control(wrapper, 1).setValue('65000')
    api.getSettings.mockResolvedValue({ data: { ...settings, daily_submission_cap_per_student: 40 } })
    await button(wrapper, '重新预检').trigger('click')
    await flushPromises()
    expect(control(wrapper, 1).element.value).toBe('65000')
    expect(control(wrapper, 0).element.value).toBe('40')
    api.getSettings.mockResolvedValue({ data: { ...settings, grading_mode: 'ai', daily_submission_cap_per_student: 40 } })
    await button(wrapper, 'AI 综合判题').trigger('click')
    await flushPromises()
    expect(control(wrapper, 1).element.value).toBe('65000')
    await save(wrapper).trigger('click')
    expect(api.updateSettings.mock.calls.map(([values]) => values)).toEqual([{ grading_mode: 'ai' }, { daily_ai_budget_tokens: 65000 }])
  })

  it('保存期间不能重复提交或切换模式，失败后保留输入以便重试', async () => {
    let reject
    api.updateSettings.mockImplementationOnce(() => new Promise((_resolve, fail) => { reject = fail }))
    const wrapper = await mountView(); await flushPromises()
    await control(wrapper, 2).setValue('25')
    const submit = save(wrapper)
    await Promise.all([submit.trigger('click'), submit.trigger('click')])
    expect(api.updateSettings).toHaveBeenCalledTimes(1)
    expect(button(wrapper, 'AI 综合判题').element.disabled).toBe(true)
    expect(button(wrapper, '重新预检').element.disabled).toBe(true)
    reject(new Error('offline'))
    await flushPromises()
    expect(control(wrapper, 2).element.value).toBe('25')
    expect(save(wrapper).element.disabled).toBe(false)
  })
})
