import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const pushMock = vi.hoisted(() => vi.fn())

vi.mock('vue-router', () => ({
  useRoute: () => ({ query: {} }),
  useRouter: () => ({ push: pushMock, replace: vi.fn() }),
}))

const api = vi.hoisted(() => ({
  aiOverview: vi.fn(),
}))
vi.mock('../../../api/adminMonitoring.js', () => ({
  adminMonitoringAPI: api,
  opsErrorMessage: (e, fallback) => e?.response?.data?.detail?.message || e?.message || fallback || '操作失败',
  requestIdOf: (e) => e?.response?.headers?.['x-request-id'] || '',
}))

const clientMock = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
}))
vi.mock('../../../api/client.js', () => ({ default: clientMock }))

import AiGovernanceCostView from '../AiGovernanceCostView.vue'

const overviewPayload = {
  status: {
    enabled: false, ready: false, allowed_modules: [],
    disabled_modules: ['assignment', 'exam', 'lab', 'practice'], model: 'deepseek-v4',
  },
  summary: {
    attempts: 12, logical_calls: 10, estimated_cost: 0.1234, currency: 'CNY',
    failure_rate: 0.1, billed_unknown: 1, usage_missing: 0,
    review_required: 3, teacher_overrides: 1, teacher_override_rate: 0.25,
  },
  items: [
    {
      module: 'assignment', purpose: 'grading', model: 'deepseek-v4', pricing_version: 'v1',
      attempts: 12, prompt_tokens: 1000, completion_tokens: 500,
      estimated_cost: 0.1234, currency: 'CNY', failure_rate: 0.1,
      eligible_results: 4, review_required_rate: 0.25, billed_unknown: 1,
      usage_missing: 0, priced_missing: 1,
    },
  ],
  backlog: [
    {
      workload: 'ai_grading', label: 'AI 评分队列', pending: 2, running: 1,
      pending_review: 3, oldest_wait_seconds: 60, online_replicas: 1,
    },
  ],
  budgets: [],
}

const pricingPayload = [
  {
    id: 1, provider: 'school-gateway', model: 'deepseek-v4', version: 'v1',
    currency: 'CNY', unit: 'per_1k_tokens', prompt_price: 0.001,
    completion_price: 0.002, effective_from: '2026-01-01T00:00:00+00:00',
    effective_to: null,
  },
]

const budgetsPayload = [
  {
    id: 1, scope: 'global', period: 'monthly', currency: 'CNY', amount: 100,
    used: 20, ratio: 0.2, alert_ratios: [0.8, 1.0], active: true, version: 1,
  },
]

const reconciliationsPayload = [
  {
    id: 1, period_start: '2026-12-01T00:00:00+00:00', period_end: '2026-12-31T00:00:00+00:00',
    provider: 'deepseek', model: 'deepseek-v4',
    provider_usage: { amount: 0.9, tokens: 1000 }, platform_estimated: 0.8,
    adjustment: 0.1, adjustment_reason: '供应商优惠', difference: 0.0,
    missing_usage_count: 0, status: 'matched', currency: 'CNY',
  },
  {
    id: 2, period_start: '2026-11-01T00:00:00+00:00', period_end: '2026-11-30T00:00:00+00:00',
    provider: 'deepseek', model: 'deepseek-v4',
    provider_usage: { amount: 1.5, tokens: 2000 }, platform_estimated: 1.0,
    adjustment: 0, adjustment_reason: '', difference: 0.5,
    missing_usage_count: 1, status: 'pending', currency: 'CNY',
  },
]

function fieldControl(form, labelText) {
  const label = form.findAll('label').find(l => l.text().includes(labelText))
  return label.find('input, select, textarea')
}

function mountView() {
  return mount(AiGovernanceCostView, {
    global: {
      stubs: { AppLayout: { template: '<div><slot /></div>' } },
    },
  })
}

describe('AiGovernanceCostView', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    api.aiOverview.mockResolvedValue({ data: overviewPayload })
    clientMock.get.mockImplementation((url) => {
      if (url === '/ai-grading/governance/pricing') return Promise.resolve({ data: { items: pricingPayload } })
      if (url === '/ai-grading/governance/budgets') return Promise.resolve({ data: { items: budgetsPayload } })
      if (url === '/ai-grading/governance/reconciliations') {
        return Promise.resolve({ data: { items: reconciliationsPayload } })
      }
      return Promise.reject(new Error(`unexpected GET ${url}`))
    })
    clientMock.post.mockResolvedValue({ data: { id: 9 } })
    clientMock.put.mockResolvedValue({ data: { id: 1 } })
  })

  it('展示 DAI_AI_ENABLED=false 警告横幅与台账，账单核对状态和金额中文化', async () => {
    const wrapper = mountView()
    await flushPromises()
    expect(api.aiOverview).toHaveBeenCalledWith({ hours: 24, module: undefined })
    expect(wrapper.text()).toContain('外部 AI 默认关闭（DAI_AI_ENABLED=false）')
    expect(wrapper.text()).toContain('作业 AI 评分')
    expect(wrapper.text()).toContain('assignment')
    expect(wrapper.text()).toContain('v1')
    expect(wrapper.text()).toContain('0.1234 CNY')
    expect(wrapper.text()).toContain('school-gateway')
    expect(wrapper.text()).toContain('0.8 / 1')
    expect(wrapper.text()).toContain('60 秒')

    const rows = wrapper.findAll('tbody tr')
    const matchedRow = rows.find(r => r.text().includes('2026-12-01') || r.text().includes('2026-12'))
    expect(matchedRow).toBeTruthy()
    expect(matchedRow.text()).toContain('已匹配')
    expect(matchedRow.text()).toContain('0.9000 CNY')
    expect(matchedRow.text()).toContain('0.8000 CNY')
    expect(matchedRow.text()).toContain('0.1000 CNY')
    expect(matchedRow.text()).toContain('0.0000 CNY')
    expect(matchedRow.find('[data-label="状态"]').text()).not.toContain('matched')

    const pendingRow = rows.find(r => r.text().includes('0.5000 CNY'))
    expect(pendingRow).toBeTruthy()
    expect(pendingRow.text()).toContain('待核对')
    expect(pendingRow.find('[data-label="状态"]').text()).not.toContain('pending')
  })

  it('不同币种的费用分列显示，不按首行币种合计', async () => {
    api.aiOverview.mockResolvedValueOnce({ data: {
      ...overviewPayload, summary: { cost_by_currency: { CNY: 5, USD: 2 }, estimated_cost: null, currency: null },
    } })
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('5.0000 CNY / 2.0000 USD')
  })

  it('时间范围与模块筛选触发 aiOverview 重新加载', async () => {
    const wrapper = mountView()
    await flushPromises()
    expect(api.aiOverview).toHaveBeenCalledTimes(1)

    await wrapper.find('select[aria-label="统计小时数"]').setValue('168')
    await flushPromises()
    expect(api.aiOverview).toHaveBeenLastCalledWith({ hours: 168, module: undefined })

    await wrapper.find('select[aria-label="AI 模块筛选"]').setValue('exam')
    await flushPromises()
    expect(api.aiOverview).toHaveBeenLastCalledWith({ hours: 168, module: 'exam' })
  })

  it('预算提醒比例非法输入被拦截，合法保存后回写规范化比例', async () => {
    const wrapper = mountView()
    await flushPromises()
    const forms = wrapper.findAll('form')
    expect(forms).toHaveLength(3)
    for (const form of forms) expect(form.attributes('novalidate')).toBeDefined()
    const budgetForm = forms[0]
    const ratiosInput = fieldControl(budgetForm, '提醒比例')
    expect(ratiosInput.element.value).toBe('0.8,1.0')

    for (const invalid of ['0.8,abc', '-2,0.8', '0.8,0', '', ' , ']) {
      clientMock.put.mockClear()
      await ratiosInput.setValue(invalid)
      await budgetForm.trigger('submit')
      await flushPromises()
      expect(clientMock.put).not.toHaveBeenCalled()
      expect(wrapper.text()).toContain('提醒比例必须为逗号分隔的正数（如 0.8,1.0）')
    }

    await ratiosInput.setValue(' 1.0 , 0.8, 0.8 ')
    await budgetForm.trigger('submit')
    await flushPromises()
    expect(clientMock.put).toHaveBeenCalledWith('/ai-grading/governance/budgets', {
      scope: 'global',
      currency: 'CNY',
      timezone: 'UTC',
      period: 'monthly',
      amount: 100,
      alert_ratios: [0.8, 1],
    })
    expect(ratiosInput.element.value).toBe('0.8,1')
    expect(wrapper.text()).toContain('预算配置已保存')
  })

  it('计价版本空必填显示中文提示，填写后提交成功', async () => {
    const wrapper = mountView()
    await flushPromises()
    const pricingForm = wrapper.findAll('form')[1]
    const modelInput = fieldControl(pricingForm, '模型')
    const versionInput = fieldControl(pricingForm, '版本')
    await versionInput.setValue('')
    await pricingForm.trigger('submit')
    await flushPromises()
    expect(clientMock.post).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('模型与计价版本必填')

    await modelInput.setValue('  deepseek-v4  ')
    await versionInput.setValue('  v2  ')
    await pricingForm.trigger('submit')
    await flushPromises()
    expect(clientMock.post).toHaveBeenCalledWith('/ai-grading/governance/pricing', expect.objectContaining({
      provider: 'school-gateway',
      model: 'deepseek-v4',
      version: 'v2',
      currency: 'CNY',
      unit: 'per_1k_tokens',
    }))
    expect(wrapper.text()).toContain('已新增计价版本（已使用版本保留原值）')
  })

  it('账单核对空时间与起止倒置被拦截，合法区间提交成功', async () => {
    const wrapper = mountView()
    await flushPromises()
    const reconcileForm = wrapper.findAll('form')[2]
    await reconcileForm.trigger('submit')
    await flushPromises()
    expect(clientMock.post).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('请填写结算区间起止时间')

    await fieldControl(reconcileForm, '区间开始').setValue('2026-12-31T10:00')
    await fieldControl(reconcileForm, '区间结束').setValue('2026-12-31T09:00')
    await reconcileForm.trigger('submit')
    await flushPromises()
    expect(clientMock.post).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('结算结束时间必须晚于开始时间')

    await fieldControl(reconcileForm, '区间开始').setValue('2026-12-01T00:00')
    await fieldControl(reconcileForm, '区间结束').setValue('2026-12-31T23:59')
    await fieldControl(reconcileForm, '供应方').setValue('deepseek')
    await fieldControl(reconcileForm, '账单币种').setValue('usd')
    await fieldControl(reconcileForm, '模型').setValue('deepseek-v4')
    await fieldControl(reconcileForm, '账单金额').setValue('0.9')
    await fieldControl(reconcileForm, '调整金额').setValue('0.1')
    await fieldControl(reconcileForm, '调整依据').setValue('供应商优惠')
    await reconcileForm.trigger('submit')
    await flushPromises()
    expect(clientMock.post).toHaveBeenCalledWith(
      '/ai-grading/governance/reconciliations',
      expect.objectContaining({
        provider: 'deepseek',
        model: 'deepseek-v4',
        provider_usage: { amount: 0.9, tokens: 0 },
        currency: 'USD',
        adjustment: 0.1,
        adjustment_reason: '供应商优惠',
        period_start: expect.stringMatching(/^2026-11-30T16:00|^2026-12-01T/),
        period_end: expect.any(String),
      }),
    )
    expect(wrapper.text()).toContain('已保存账单核对记录')
  })

  it('快捷入口跳转到 AI 评分复核与运行监控 AI 页签', async () => {
    const wrapper = mountView()
    await flushPromises()
    await wrapper.findAll('button').find(b => b.text() === '进入 AI 评分复核').trigger('click')
    expect(pushMock).toHaveBeenCalledWith('/admin/ai-grading')
    await wrapper.findAll('button').find(b => b.text() === '运行监控 · AI').trigger('click')
    expect(pushMock).toHaveBeenCalledWith('/admin/monitoring?tab=ai')
  })
})
