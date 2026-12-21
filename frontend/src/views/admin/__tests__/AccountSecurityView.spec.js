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
    expect(mocks.audit).toHaveBeenCalledWith({ page: 1, action: undefined, target_id: '5' })
    expect(wrapper.text()).toContain('策略服务暂不可用')
    expect(wrapper.text()).toContain('学生名单导入')

    await wrapper.get('button[aria-label="按操作类型筛选"]').trigger('click')
    await wrapper.findAll('[role="option"]').find(o => o.text().includes('重置学生密码')).trigger('click')
    await flushPromises()
    expect(mocks.audit).toHaveBeenLastCalledWith({ page: 1, action: 'password.reset', target_id: '5' })
    wrapper.unmount()
  })
})
