import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import ChangePasswordView from '../ChangePasswordView.vue'

const mocks = vi.hoisted(() => ({
  role: 'student',
  user: { id: 9, real_name: '林书瑶', role: 'student' },
  logout: vi.fn(),
  replace: vi.fn(),
}))

vi.mock('vue-router', () => ({
  useRouter: () => ({ replace: mocks.replace }),
}))
vi.mock('../../stores/auth.js', () => ({
  useAuthStore: () => ({
    get role() { return mocks.role },
    get isAdmin() { return mocks.role === 'admin' },
    get user() { return mocks.user },
    logout: mocks.logout,
  }),
}))

function mountGate() {
  return mount(ChangePasswordView, {
    global: {
      stubs: {
        PasswordForm: { template: '<form class="account-form"><button class="btn-primary" type="submit">修改密码并重新登录</button></form>' },
      },
    },
  })
}

describe('ChangePasswordView 独立强制改密门禁', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.role = 'student'
    mocks.user = { id: 9, real_name: '林书瑶', role: 'student' }
    mocks.logout.mockResolvedValue(undefined)
    mocks.replace.mockResolvedValue(undefined)
  })

  it('不渲染 AppLayout 或任何可绕过改密的导航链接，展示品牌与学生提示', () => {
    const wrapper = mountGate()
    expect(wrapper.findComponent({ name: 'AppLayout' }).exists()).toBe(false)
    expect(wrapper.findAll('a')).toHaveLength(0)
    expect(wrapper.findAll('nav')).toHaveLength(0)
    expect(wrapper.text()).toContain('人工智能基础实验平台')
    expect(wrapper.text()).toContain('设置个人密码')
    expect(wrapper.text()).toContain('林书瑶')
    expect(wrapper.find('form.account-form').exists()).toBe(true)
  })

  it('管理员强制改密页仅说明修改当前账号个人密码，不暴露其他管理入口', () => {
    mocks.role = 'admin'
    mocks.user = { id: 1, real_name: '系统管理员', role: 'admin' }
    const wrapper = mountGate()
    expect(wrapper.findAll('a')).toHaveLength(0)
    expect(wrapper.text()).toContain('仅用于修改当前账号的个人密码')
    expect(wrapper.text()).not.toContain('用户管理')
    expect(wrapper.text()).not.toContain('密码策略')
    expect(wrapper.text()).not.toContain('批量重置')
  })

  it('点击退出登录调用 logout 并跳回登录页，且防重复点击', async () => {
    let finishLogout
    mocks.logout.mockReturnValueOnce(new Promise((resolve) => { finishLogout = resolve }))
    const wrapper = mountGate()
    const logoutBtn = wrapper.get('button.gate-logout')
    await logoutBtn.trigger('click')
    await logoutBtn.trigger('click')
    expect(mocks.logout).toHaveBeenCalledTimes(1)
    finishLogout()
    await flushPromises()
    expect(mocks.replace).toHaveBeenCalledWith('/login')
  })
})
