import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'
import AccountSecurityView from '../AccountSecurityView.vue'

const mocks = vi.hoisted(() => ({
  policy: vi.fn(),
  updatePolicy: vi.fn(),
  audit: vi.fn(),
  routeQuery: {},
}))

vi.mock('vue-router', () => ({
  useRoute: () => reactive({ query: mocks.routeQuery }),
}))

vi.mock('../../../api/accountManagement.js', () => ({
  accountAPI: {
    policy: mocks.policy,
    updatePolicy: mocks.updatePolicy,
    audit: mocks.audit,
  },
  errorMessage: (e) => e?.response?.data?.detail?.message || '操作失败，请稍后重试',
}))

function mountPage() {
  return mount(AccountSecurityView, {
    global: {
      stubs: {
        AppLayout: { template: '<div><slot /></div>' },
        AppIcon: { template: '<svg />' },
        RouterLink: {
          props: ['to'],
          template: '<a :href="typeof to === \'string\' ? to : to.path"><slot /></a>',
        },
        Teleport: true,
      },
    },
  })
}

describe('管理员账号安全与审计（AD13）', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.routeQuery = {}
    mocks.policy.mockResolvedValue({
      data: { version: 3, temporary_days: 7, credential_export_hours: 24, encryption_ready: true },
    })
    mocks.audit.mockResolvedValue({
      data: {
        total: 2,
        items: [
          {
            id: 10,
            actor_id: 1,
            actor_role: 'admin',
            action: 'roster_import.confirm',
            target_type: 'admin_batch',
            target_id: 'b-1',
            batch_id: 'b-1',
            reason: '本学期补录两名学生',
            created_at: '2026-12-17T12:51:00Z',
          },
          {
            id: 9,
            actor_id: 2,
            actor_role: 'admin',
            action: 'user.department_fill',
            target_type: 'user',
            target_id: '5',
            batch_id: null,
            reason: '学籍核对',
            created_at: '2026-12-16T09:12:00Z',
          },
        ],
      },
    })
  })

  it('展示策略版本、有效天数、凭据窗口与审计记录，并区分个人密码入口', async () => {
    const wrapper = mountPage()
    await flushPromises()
    expect(wrapper.get('h1').text()).toBe('账号安全与审计')
    expect(wrapper.text()).toContain('第 3 版')
    expect(wrapper.text()).toContain('24 小时')
    expect(wrapper.text()).toContain('学生名单导入')
    expect(wrapper.text()).toContain('补全院系')
    expect(wrapper.findAll('a').map(a => a.attributes('href'))).toContain('/account/profile?tab=security')
    expect(wrapper.findAll('a').map(a => a.attributes('href'))).toContain('/admin/batches/b-1')
    expect(wrapper.findAll('a').map(a => a.attributes('href'))).toContain('/admin/users/5/edit')
    wrapper.unmount()
  })

  it('加密密钥未配置时禁用写策略，但保留说明与审计记录读取', async () => {
    mocks.policy.mockResolvedValue({
      data: { version: 1, temporary_days: 7, credential_export_hours: 24, encryption_ready: false },
    })
    const wrapper = mountPage()
    await flushPromises()
    expect(wrapper.text()).toContain('独立加密密钥尚未配置')
    expect(wrapper.get('#policy-days').element.disabled).toBe(true)
    expect(wrapper.get('#policy-current-pwd').element.disabled).toBe(true)
    expect(wrapper.get('.as-policy-form button[type="submit"]').element.disabled).toBe(true)
    expect(wrapper.text()).toContain('学生名单导入')
    wrapper.unmount()
  })

  it('保存策略仅发送 current_password 与 temporary_days（不传 version），提交后清空密码并刷新审计', async () => {
    mocks.updatePolicy.mockResolvedValue({
      data: { version: 4, temporary_days: 14, credential_export_hours: 24, encryption_ready: true },
    })
    const wrapper = mountPage()
    await flushPromises()
    await wrapper.get('#policy-days').setValue('14')
    await wrapper.get('#policy-current-pwd').setValue('admin-secret')
    await wrapper.get('.as-policy-form').trigger('submit')
    await flushPromises()
    expect(mocks.updatePolicy).toHaveBeenCalledWith({ current_password: 'admin-secret', temporary_days: 14 })
    expect(wrapper.get('#policy-current-pwd').element.value).toBe('')
    expect(wrapper.text()).toContain('第 4 版')
    expect(mocks.audit).toHaveBeenCalledTimes(2)
    wrapper.unmount()
  })

  it('支持从路由读取 target_id 并按操作类型与目标 ID 查询，策略失败不阻断审计读取', async () => {
    mocks.routeQuery = { target_id: '5' }
    mocks.policy.mockRejectedValueOnce({ response: { data: { detail: { message: '策略服务暂不可用' } } } })
    const wrapper = mountPage()
    await flushPromises()
    expect(mocks.audit).toHaveBeenCalledWith({ page: 1, action: undefined, target_id: '5', sort: 'time_desc' })
    expect(wrapper.text()).toContain('策略服务暂不可用')
    expect(wrapper.text()).toContain('学生名单导入')

    await wrapper.get('button[aria-label="按操作类型筛选"]').trigger('click')
    await wrapper.findAll('[role="option"]').find(o => o.text().includes('重置账号密码')).trigger('click')
    await flushPromises()
    expect(mocks.audit).toHaveBeenLastCalledWith({ page: 1, action: 'password.reset', target_id: '5', sort: 'time_desc' })
    wrapper.unmount()
  })

  it('审计动作展示运维、练习、教务与 AI 治理中文标签，未知动作使用友好兜底', async () => {
    const actions = [
      'password.reset',
      'ops.notification_channel.create',
      'ops.alert.silence_create',
      'ops.task_recovery.execute',
      'practice.problem_published',
      'gradebook.configure',
      'term.close',
      'ai.budget.upsert',
      'ai.bill.reconcile',
      'custom.unknown_action',
    ]
    mocks.audit.mockResolvedValue({
      data: {
        total: actions.length,
        items: actions.map((action, index) => ({
          id: index + 1,
          actor_id: 1,
          actor_role: 'admin',
          action,
          target_type: 'system',
          target_id: String(index + 1),
          batch_id: null,
          reason: null,
          created_at: '2026-12-17T12:51:00Z',
        })),
      },
    })
    const wrapper = mountPage()
    await flushPromises()
    const text = wrapper.text()
    expect(text).toContain('重置账号密码')
    expect(text.indexOf('重置学生密码')).toBe(-1)
    expect(text).toContain('创建通知渠道')
    expect(text).toContain('创建告警静默')
    expect(text).toContain('执行任务恢复')
    expect(text).toContain('发布练习题')
    expect(text).toContain('保存计分设置')
    expect(text).toContain('关闭学期')
    expect(text).toContain('更新 AI 预算')
    expect(text).toContain('核销 AI 账单')
    expect(text).toContain('其他管理操作（custom.unknown_action）')
    wrapper.unmount()
  })

  it('A05：审计时间展示完整年份与时区，明确显示排序规则并支持按时间排序与日期筛选', async () => {
    mocks.audit.mockResolvedValue({
      data: {
        total: 2,
        items: [
          {
            id: 6116,
            actor_id: 1908,
            actor_role: 'student',
            action: 'password.change',
            target_type: 'user',
            target_id: '1908',
            batch_id: null,
            reason: null,
            created_at: '2025-09-12T15:59:45Z',
          },
          {
            id: 6120,
            actor_id: 1928,
            actor_role: 'student',
            action: 'password.change',
            target_type: 'user',
            target_id: '1928',
            batch_id: null,
            reason: null,
            created_at: '2023-08-23T17:32:08Z',
          },
        ],
      },
    })
    const wrapper = mountPage()
    await flushPromises()
    expect(wrapper.get('[data-testid="audit-sort-meta"]').text()).toContain('当前排序：按操作时间倒序（最新在前）')
    expect(wrapper.get('[data-testid="audit-sort-meta"]').text()).toContain('UTC+8')
    expect(wrapper.get('.ws-table thead').text()).toContain('时间（UTC+8）')
    const rows = wrapper.findAll('.ws-table tbody tr')
    expect(rows[0].text()).toContain('2025-09-12')
    expect(rows[0].text()).toContain('23:59:45 UTC+8')
    expect(rows[0].text()).toContain('修改本人密码')
    expect(rows[1].text()).toContain('2023-08-24')
    expect(rows[1].text()).toContain('01:32:08 UTC+8')

    // 切换排序为时间正序
    await wrapper.get('button[aria-label="按时间排序"]').trigger('click')
    await wrapper.findAll('[role="option"]').find(o => o.text().includes('按操作时间正序')).trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="audit-sort-meta"]').text()).toContain('按操作时间正序（最早在前）')
    expect(mocks.audit).toHaveBeenLastCalledWith({ page: 1, action: undefined, target_id: undefined, sort: 'time_asc' })

    // 有效日期范围筛选传递 UTC 边界
    await wrapper.get('input[aria-label="开始日期"]').setValue('2025-09-01')
    await wrapper.get('input[aria-label="结束日期"]').setValue('2025-09-30')
    await flushPromises()
    expect(mocks.audit).toHaveBeenLastCalledWith(expect.objectContaining({
      page: 1,
      sort: 'time_asc',
      start_at: '2025-08-31T16:00:00.000Z',
      end_at: '2025-09-30T15:59:59.999Z',
    }))

    // 结束日期早于开始日期时阻断请求并提示
    const countBefore = mocks.audit.mock.calls.length
    await wrapper.get('input[aria-label="开始日期"]').setValue('2025-10-05')
    await flushPromises()
    expect(mocks.audit.mock.calls.length).toBe(countBefore)
    expect(wrapper.get('.as-time-error').text()).toContain('结束日期不能早于开始日期')
    wrapper.unmount()
  })
})
