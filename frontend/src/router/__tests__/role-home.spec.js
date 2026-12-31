import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

import { homeForRole, ROLE_HOME } from '../roleHome.js'

// ── 路由守卫测试：/student/feedback 为学生专属，匿名与跨角色均被重定向 ──

const authState = vi.hoisted(() => ({
  isAuthenticated: false,
  role: null,
  user: null,
  tryRestoreSession: vi.fn(),
  fetchMe: vi.fn(),
}))

vi.mock('../../stores/auth.js', () => ({
  useAuthStore: () => authState,
}))

import router from '../index.js'

beforeEach(() => setActivePinia(createPinia()))

async function navigate(path) {
  await router.push(path)
  await router.isReady().catch(() => {})
  return router.currentRoute.value.path
}

describe('roleHome 角色首页映射', () => {
  it('每个角色映射到其根首页', () => {
    expect(ROLE_HOME.student).toBe('/student')
    expect(ROLE_HOME.teacher).toBe('/teacher')
    expect(ROLE_HOME.admin).toBe('/admin/users')
  })

  it('homeForRole 为已知角色返回首页', () => {
    expect(homeForRole('student')).toBe('/student')
    expect(homeForRole('teacher')).toBe('/teacher')
    expect(homeForRole('admin')).toBe('/admin/users')
  })

  it('未知角色回退到登录页', () => {
    expect(homeForRole('unknown')).toBe('/login')
    expect(homeForRole(null)).toBe('/login')
  })

})

describe('/student/feedback 路由守卫', () => {
  beforeEach(() => {
    authState.isAuthenticated = false
    authState.role = null
    authState.user = null
    authState.tryRestoreSession.mockReset()
    authState.fetchMe.mockReset()
  })

  it('路由已注册且为学生专属', () => {
    const route = router.getRoutes().find((r) => r.path === '/student/feedback')
    expect(route).toBeTruthy()
    expect(route.meta.role).toBe('student')
  })

  it('匿名访问重定向到 /login', async () => {
    authState.tryRestoreSession.mockResolvedValue(false)
    const path = await navigate('/student/feedback')
    expect(path).toBe('/login')
  })

  it('访客页从 Cookie 恢复登录，受保护页面仍要求有效身份', async () => {
    authState.tryRestoreSession.mockImplementationOnce(async () => {
      authState.isAuthenticated = true
      authState.role = 'student'
      authState.user = { id: 12, role: 'student' }
      return true
    })
    expect(await navigate('/welcome')).toBe('/student')
    expect(authState.tryRestoreSession).toHaveBeenCalledWith({ allowAnonymous: true })
  })

  it('非学生角色被重定向到其角色首页', async () => {
    authState.isAuthenticated = true
    authState.role = 'teacher'
    authState.user = { role: 'teacher' }
    authState.fetchMe.mockResolvedValue({ role: 'teacher' })
    const path = await navigate('/student/feedback')
    expect(path).toBe('/teacher')
  })
})

describe('教师账号与名单路由', () => {
  beforeEach(() => {
    authState.isAuthenticated = false
    authState.role = null
    authState.user = null
    authState.tryRestoreSession.mockReset()
    authState.fetchMe.mockReset()
  })

  it('教师账号与批次详情路由已注册且为教师专属', () => {
    const accounts = router.getRoutes().find((r) => r.path === '/teacher/accounts')
    expect(accounts).toBeTruthy()
    expect(accounts.meta.role).toBe('teacher')
    const batch = router.getRoutes().find((r) => r.path === '/teacher/batches/:id')
    expect(batch).toBeTruthy()
    expect(batch.meta.role).toBe('teacher')
  })

  it('非教师角色访问教师账号页被重定向到其角色首页', async () => {
    authState.isAuthenticated = true
    authState.role = 'admin'
    authState.user = { role: 'admin' }
    authState.fetchMe.mockResolvedValue({ role: 'admin' })
    const path = await navigate('/teacher/accounts')
    expect(path).toBe('/admin/users')
  })
})

describe('meta.roles 数组角色守卫', () => {
  const probeName = 'RoleArrayProbe'
  beforeEach(() => {
    authState.isAuthenticated = true
    authState.user = null
    authState.tryRestoreSession.mockReset()
    authState.fetchMe.mockReset()
    if (router.hasRoute(probeName)) router.removeRoute(probeName)
    router.addRoute({ path: '/multi-role-probe', name: probeName, meta: { roles: ['teacher', 'admin'] }, component: { template: '<div />' } })
  })

  it.each(['teacher', 'admin'])('数组内角色 %s 可访问', async (role) => {
    authState.role = role
    authState.user = { role }
    const path = await navigate('/multi-role-probe')
    expect(path).toBe('/multi-role-probe')
  })

  it('数组外角色被重定向到其角色首页', async () => {
    authState.role = 'student'
    authState.user = { role: 'student' }
    const path = await navigate('/multi-role-probe')
    expect(path).toBe('/student')
  })
})
