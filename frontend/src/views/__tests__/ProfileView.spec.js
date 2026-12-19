import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createRouter, createMemoryHistory } from 'vue-router'
import { createPinia } from 'pinia'
import ProfileView from '../ProfileView.vue'

const mocks = vi.hoisted(() => ({ profile: vi.fn(), updateProfile: vi.fn(), setUser: vi.fn(), role: 'student', overview: vi.fn() }))
vi.mock('../../api/accountManagement.js', async (original) => ({ ...await original(), accountAPI: mocks }))
vi.mock('../../stores/auth.js', () => ({ useAuthStore: () => ({ setUser: mocks.setUser, get role() { return mocks.role } }) }))
vi.mock('../../api/practice.js', () => ({ practiceSocialAPI: { getOverview: mocks.overview } }))

const profile = { id: 9, real_name: '陈同学', username: '20260001', student_no: '20260001', department: '计算机学院', role: 'student', status: 'active', nickname: '小陈', administrative_class: { id: 2, name: '计算机一班', entry_year: 2024, major: { name: '计算机专业' } } }

async function open(query = '') {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/account/profile', component: ProfileView },
      { path: '/admin/account-security', component: { template: '<div />' } },
      { path: '/admin/users', component: { template: '<div />' } },
      { path: '/admin/accounts', component: { template: '<div />' } },
    ],
  })
  await router.push('/account/profile' + query); await router.isReady()
  const wrapper = mount(ProfileView, { global: { plugins: [router, createPinia()], stubs: { AppLayout: { template: '<div><slot /></div>' }, PasswordForm: true, PracticeCheckinCalendar: true, PracticeGrowthChart: true, PracticeBadgeWall: true } } })
  await flushPromises()
  return { wrapper, router }
}

describe('个人中心资料权限', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.role = 'student'
    mocks.overview.mockResolvedValue({ data: {} })
    mocks.profile.mockResolvedValue({ data: profile })
    mocks.updateProfile.mockResolvedValue({ data: { ...profile, nickname: '新昵称' } })
  })
  it('教务信息只读，提交仅包含昵称并同步当前用户', async () => {
    const { wrapper } = await open()
    await flushPromises()
    for (const identity of ['陈同学', '20260001', '计算机学院', '计算机一班']) expect(wrapper.text()).toContain(identity)
    const identitySection = wrapper.findAll('section').find(section => section.get('h2').text() === '账号资料')
    expect(identitySection.findAll('input, select, textarea')).toHaveLength(1)
    expect(wrapper.get('input').element.value).toBe('小陈')
    await wrapper.get('input').setValue('新昵称')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(mocks.updateProfile).toHaveBeenCalledWith({ nickname: '新昵称' })
    expect(mocks.setUser).toHaveBeenCalledWith({ ...profile, nickname: '新昵称' })
    expect(wrapper.get('[role="status"]').text()).toBe('昵称已保存')
  })
  it('成长栏目按需加载并由URL恢复，练习外的栏目不请求成长数据', async () => {
    const { wrapper, router } = await open()
    expect(mocks.overview).not.toHaveBeenCalled()
    expect(wrapper.findAll('.profile-tabs button')).toHaveLength(3)
    expect(wrapper.findAll('.profile-tabs button').map(button => button.text())).toEqual(['账号资料', '成长记录', '账号安全'])
    await router.push('/account/profile?tab=growth'); await flushPromises()
    expect(mocks.overview).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('成长记录')
    await router.push('/account/profile?tab=security'); await flushPromises()
    expect(wrapper.text()).toContain('修改密码')
    expect(wrapper.find('.growth-panel').exists()).toBe(false)
    wrapper.unmount()
  })
  it('管理员不显示或请求学生成长数据，非法栏目回到资料', async () => {
    mocks.role = 'admin'
    const { wrapper, router } = await open('?tab=growth')
    expect(router.currentRoute.value.query.tab).toBe('profile')
    expect(wrapper.findAll('.profile-tabs button')).toHaveLength(2)
    expect(wrapper.findAll('.profile-tabs button').map(button => button.text())).toEqual(['账号资料', '账号安全'])
    expect(mocks.overview).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('教师使用统一的教师账号资料组件，不请求学生成长数据', async () => {
    mocks.role = 'teacher'
    const { wrapper, router } = await open('?tab=growth')
    await flushPromises()
    expect(router.currentRoute.value.query.tab).toBe('profile')
    expect(wrapper.text()).toContain('个人资料')
    expect(wrapper.text()).toContain('教务身份')
    expect(mocks.overview).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('管理员安全页明确区分个人改密与全局策略/重置他人密码入口', async () => {
    mocks.role = 'admin'
    mocks.profile.mockResolvedValue({ data: { id: 1, real_name: '系统管理员', username: 'demo_admin', role: 'admin', nickname: '教务中心' } })
    const { wrapper } = await open('?tab=security')
    expect(wrapper.text()).toContain('仅修改你当前登录账号的个人密码')
    expect(wrapper.text()).toContain('不会重置其他用户的密码')
    const hrefs = wrapper.findAll('a').map(link => link.attributes('href'))
    expect(hrefs).toContain('/admin/account-security')
    expect(hrefs).toContain('/admin/users')
    expect(hrefs.some(href => href.startsWith('/admin/accounts') && href.includes('tab=reset'))).toBe(true)
    wrapper.unmount()
  })

})
