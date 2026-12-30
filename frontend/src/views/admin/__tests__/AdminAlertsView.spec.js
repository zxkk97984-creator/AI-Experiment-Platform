import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const routeState = vi.hoisted(() => ({ query: {} }))

vi.mock('vue-router', () => ({
  useRoute: () => routeState,
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
}))

const api = vi.hoisted(() => ({
  list: vi.fn(),
  rules: vi.fn(),
  updateRule: vi.fn(),
  acknowledge: vi.fn(),
  resolve: vi.fn(),
  silences: vi.fn(),
  createSilence: vi.fn(),
  cancelSilence: vi.fn(),
  channels: vi.fn(),
  createChannel: vi.fn(),
  updateChannel: vi.fn(),
  disableChannel: vi.fn(),
  deliveries: vi.fn(),
  processDeliveries: vi.fn(),
  evaluate: vi.fn(),
}))
vi.mock('../../../api/adminMonitoring.js', () => ({
  adminAlertsAPI: api,
  opsErrorMessage: (e, fallback) => e?.response?.data?.detail?.message || e?.message || fallback || '操作失败',
  requestIdOf: (e) => e?.response?.headers?.['x-request-id'] || '',
}))

import AdminAlertsView from '../AdminAlertsView.vue'

const eventsPayload = [
  {
    id: 1, severity: 'P1', title: '登录接口不可用', status: 'firing', escalation_level: 1,
    silent_until: null, summary: '登录失败率超过阈值', rule_name: 'login_outage',
    scope_type: 'global', scope_id: '', first_seen_at: '2026-12-29T09:00:00+00:00',
    last_seen_at: '2026-12-29T09:10:00+00:00', occurrence_count: 3, acknowledged_at: null,
    resolved_at: null, impact: { description: '学生无法登录' }, suppression_note: '',
    deliveries: [{ id: 11, phase: 'trigger', status: 'sent', attempts: 1 }],
  },
  {
    id: 2, severity: 'P2', title: '判题队列积压', status: 'acknowledged', escalation_level: 0,
    silent_until: null, summary: '判题队列待处理超过 50', rule_name: 'queue_backlog',
    scope_type: 'queue', scope_id: 'judge', first_seen_at: '2026-12-29T08:00:00+00:00',
    last_seen_at: '2026-12-29T08:30:00+00:00', occurrence_count: 1,
    acknowledged_at: '2026-12-29T08:35:00+00:00', resolved_at: null,
    impact: { description: '作业成绩延迟' }, suppression_note: '已确认处理中', deliveries: [],
  },
]

const rulesPayload = [
  {
    name: 'login_outage', title: '登录异常', severity: 'P2', enabled: true,
    recipients: ['ops@example.com'], impact: '登录', condition: { error_rate: 0.5 },
  },
  {
    name: 'queue_backlog', title: '队列积压', severity: 'P3', enabled: false,
    recipients: [], impact: '判题队列', condition: { pending: 50 },
  },
]

const silencesPayload = [
  {
    id: 1, rule_name: '', scope_type: '', scope_id: '', reason: '计划升级窗口',
    starts_at: '2026-12-29T09:00:00+00:00', ends_at: '2026-12-29T12:00:00+00:00',
    active: true, cancelled_at: null,
  },
  {
    id: 2, rule_name: 'login_outage', scope_type: 'exam', scope_id: '42', reason: '旧静默',
    starts_at: '2026-12-28T09:00:00+00:00', ends_at: '2026-12-28T12:00:00+00:00',
    active: false, cancelled_at: '2026-12-28T10:00:00+00:00',
  },
]

const channelsPayload = [
  {
    id: 1, name: '运维 Webhook', kind: 'webhook', min_severity: 'P2', enabled: true,
    config: { url_env: 'DAI_ALERT_WEBHOOK_URL' }, problems: [],
  },
  {
    id: 2, name: '钉钉群', kind: 'dingtalk', min_severity: 'P3', enabled: false,
    config: { url: 'https://oapi.dingtalk.com/robot/send' }, problems: [],
  },
]

const deliveriesPayload = [
  {
    id: 201, event_id: 1, phase: 'trigger', channel_id: 1, status: 'sent', attempts: 1,
    next_attempt_at: null, sent_at: '2026-12-29T09:01:00+00:00', last_error: null,
  },
  {
    id: 202, event_id: 2, phase: 'recovery', channel_id: 2, status: 'pending', attempts: 2,
    next_attempt_at: '2026-12-29T09:20:00+00:00', sent_at: null, last_error: '连接超时',
  },
]

function mountView() {
  return mount(AdminAlertsView, {
    global: {
      stubs: {
        AppLayout: { template: '<div><slot /></div>' },
      },
    },
  })
}

function switchTab(wrapper, label) {
  return wrapper.findAll('button[role="tab"]').find(b => b.text() === label).trigger('click')
}

describe('AdminAlertsView', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    routeState.query = {}
    api.list.mockResolvedValue({ data: { items: eventsPayload } })
    api.rules.mockResolvedValue({ data: { items: rulesPayload } })
    api.silences.mockResolvedValue({ data: { items: silencesPayload } })
    api.channels.mockResolvedValue({ data: { items: channelsPayload } })
    api.deliveries.mockResolvedValue({ data: { items: deliveriesPayload } })
    api.updateRule.mockResolvedValue({ data: {} })
    api.acknowledge.mockResolvedValue({ data: {} })
    api.resolve.mockResolvedValue({ data: {} })
    api.createSilence.mockResolvedValue({ data: { id: 3 } })
    api.cancelSilence.mockResolvedValue({ data: {} })
    api.createChannel.mockResolvedValue({ data: { id: 3 } })
    api.updateChannel.mockResolvedValue({ data: {} })
    api.disableChannel.mockResolvedValue({ data: {} })
    api.processDeliveries.mockResolvedValue({ data: { sent: 2, retried: 1, failed: 0 } })
    api.evaluate.mockResolvedValue({ data: { evaluation: { triggered: 0, resolved: 0 } } })
  })

  it('展示五个子视图并可切换：告警事件/规则/维护静默/通知渠道/投递记录', async () => {
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('登录接口不可用')
    expect(wrapper.text()).toContain('触发中')
    expect(wrapper.text()).toContain('待处理')

    await switchTab(wrapper, '告警规则')
    expect(wrapper.find('[data-rule="login_outage"]').text()).toContain('登录异常')

    await switchTab(wrapper, '维护静默')
    expect(wrapper.text()).toContain('新建维护静默')
    expect(wrapper.text()).toContain('计划升级窗口')

    await switchTab(wrapper, '通知渠道')
    expect(wrapper.text()).toContain('新增通知渠道')
    expect(wrapper.text()).toContain('运维 Webhook')

    await switchTab(wrapper, '投递记录')
    expect(wrapper.text()).toContain('处理待投递队列')
    expect(wrapper.text()).toContain('首次通知')
    expect(wrapper.text()).toContain('恢复通知')
    expect(wrapper.text()).toContain('连接超时')
  })

  it('事件筛选透传状态/级别/规则，确认与空原因手动恢复校验及恢复成功', async () => {
    const wrapper = mountView()
    await flushPromises()
    api.list.mockClear()
    await wrapper.find('select[aria-label="告警状态"]').setValue('firing')
    await flushPromises()
    expect(api.list).toHaveBeenLastCalledWith({ status: 'firing' })
    await wrapper.find('select[aria-label="告警级别"]').setValue('P1')
    await flushPromises()
    expect(api.list).toHaveBeenLastCalledWith({ status: 'firing', severity: 'P1' })
    await wrapper.find('select[aria-label="告警规则"]').setValue('login_outage')
    await flushPromises()
    expect(api.list).toHaveBeenLastCalledWith({ status: 'firing', severity: 'P1', rule_name: 'login_outage' })

    // 确认告警
    const firingCard = wrapper.find('[data-event="1"]')
    await firingCard.findAll('button').find(b => b.text() === '确认告警').trigger('click')
    await flushPromises()
    expect(api.acknowledge).toHaveBeenCalledWith(1, '管理员在告警中心确认')
    expect(wrapper.text()).toContain('已确认告警 #1')

    // 空原因恢复被拦截
    await wrapper.find('[data-event="2"]').find('button.ws-btn-danger').trigger('click')
    expect(wrapper.text()).toContain('手动恢复告警必须填写原因')
    expect(api.resolve).not.toHaveBeenCalled()

    // 填写原因后可恢复
    await wrapper.find('[data-event="2"] input[aria-label="恢复原因"]').setValue('  已核对恢复  ')
    await wrapper.find('[data-event="2"]').find('button.ws-btn-danger').trigger('click')
    await flushPromises()
    expect(api.resolve).toHaveBeenCalledWith(2, '已核对恢复')
    expect(wrapper.text()).toContain('已恢复告警 #2')
  })

  it('修改告警规则级别/启用/接收人并保存', async () => {
    const wrapper = mountView()
    await flushPromises()
    await switchTab(wrapper, '告警规则')
    const row = wrapper.find('[data-rule="login_outage"]')
    await row.find('select').setValue('P1')
    await row.find('input[type="checkbox"]').setValue(false)
    await row.find('input[type="text"]').setValue('a@x.com, b@y.com')
    await row.findAll('button').find(b => b.text() === '保存').trigger('click')
    await flushPromises()
    expect(api.updateRule).toHaveBeenCalledWith('login_outage', {
      severity: 'P1',
      enabled: false,
      recipients: ['a@x.com', 'b@y.com'],
    })
    expect(wrapper.text()).toContain('规则 login_outage 已保存')
  })

  it('维护静默空原因拦截、合法创建，并支持取消闭环', async () => {
    const wrapper = mountView()
    await flushPromises()
    await switchTab(wrapper, '维护静默')
    const form = wrapper.find('form.al-form')
    expect(form.attributes('novalidate')).toBeDefined()

    await form.trigger('submit')
    await flushPromises()
    expect(api.createSilence).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('维护静默必须填写原因')

    const inputs = form.findAll('input')
    await inputs[0].setValue('login_outage') // 规则
    await inputs[4].setValue('  计划升级窗口  ') // 静默原因
    await form.trigger('submit')
    await flushPromises()
    expect(api.createSilence).toHaveBeenCalledWith({
      reason: '计划升级窗口',
      duration_minutes: 30,
      rule_name: 'login_outage',
    })
    expect(wrapper.text()).toContain('已创建维护静默')
    expect(inputs[4].element.value).toBe('')

    const cancelButton = wrapper.findAll('tbody tr')[0].find('button')
    await cancelButton.trigger('click')
    await flushPromises()
    expect(api.cancelSilence).toHaveBeenCalledWith(1)
    expect(wrapper.text()).toContain('已取消静默 #1')
  })

  it('通知渠道先校验非法 JSON 再校验空名称，清掉旧 JSON 错误后合法创建并支持启停', async () => {
    const wrapper = mountView()
    await flushPromises()
    await switchTab(wrapper, '通知渠道')
    const form = wrapper.find('form.al-form')
    expect(form.attributes('novalidate')).toBeDefined()
    expect(form.text()).toContain('url')
    expect(form.text()).toContain('url_env')

    const nameInput = form.find('input[maxlength="80"]')
    const textarea = form.find('textarea[aria-label="渠道配置 JSON"]')

    // 非法 JSON
    await nameInput.setValue('告警机器人')
    await textarea.setValue('{bad json')
    await form.trigger('submit')
    await flushPromises()
    expect(api.createChannel).not.toHaveBeenCalled()
    expect(wrapper.find('.ws-error').text()).toContain('配置 JSON 无效')

    // 清空名称后再次提交：应清掉旧 JSON 报错并提示中文名称必填
    await textarea.setValue('{"url": "https://hooks.example.com/alert"}')
    await nameInput.setValue('')
    await form.trigger('submit')
    await flushPromises()
    expect(api.createChannel).not.toHaveBeenCalled()
    const errorText = wrapper.find('.ws-error').text()
    expect(errorText).toContain('请填写渠道名称')
    expect(errorText).not.toContain('配置 JSON 无效')

    // 合法创建
    await nameInput.setValue('  告警机器人  ')
    await form.trigger('submit')
    await flushPromises()
    expect(api.createChannel).toHaveBeenCalledWith({
      name: '告警机器人',
      kind: 'webhook',
      min_severity: 'P2',
      enabled: true,
      config: { url: 'https://hooks.example.com/alert' },
    })
    expect(wrapper.text()).toContain('已创建通知渠道')

    // 启停切换
    const rows = wrapper.findAll('tbody tr')
    await rows[0].findAll('button').find(b => b.text() === '停用').trigger('click')
    await flushPromises()
    expect(api.disableChannel).toHaveBeenCalledWith(1)
    expect(wrapper.text()).toContain('运维 Webhook 已停用')

    const rowsAfter = wrapper.findAll('tbody tr')
    await rowsAfter[1].findAll('button').find(b => b.text() === '启用').trigger('click')
    await flushPromises()
    expect(api.updateChannel).toHaveBeenCalledWith(2, {
      name: '钉钉群',
      kind: 'dingtalk',
      min_severity: 'P3',
      enabled: true,
      config: { url: 'https://oapi.dingtalk.com/robot/send' },
    })
    expect(wrapper.text()).toContain('钉钉群 已启用')
  })

  it('处理待投递队列并展示处理结果', async () => {
    const wrapper = mountView()
    await flushPromises()
    await switchTab(wrapper, '投递记录')
    await wrapper.findAll('button').find(b => b.text() === '处理待投递队列').trigger('click')
    await flushPromises()
    expect(api.processDeliveries).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('投递处理完成：成功 2，重试 1，失败 0')
  })
})
