import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import {
  ADMIN_MODULE_LABELS,
  ADMIN_MODULE_SWITCHER,
  ADMIN_PRACTICE_DROPDOWN,
  ADMIN_PRIMARY_LINKS,
  ADMIN_SIDEBAR_GROUPS,
  ADMIN_SYSTEM_DROPDOWN,
  resolveAdminModule,
} from '../adminNavigation.js'

const authState = vi.hoisted(() => ({
  isAuthenticated: false,
  role: null,
  user: null,
  tryRestoreSession: vi.fn(),
  fetchMe: vi.fn(),
}))

vi.mock('../../../../stores/auth.js', () => ({
  useAuthStore: () => authState,
}))

import router from '../../../../router/index.js'

const ADMIN_ROUTE_CASES = [
  ['/admin', 'overview'],
  ['/admin/', 'overview'],
  ['/admin/users', 'users'],
  ['/admin/users/17/edit', 'users'],
  ['/admin/users/new/edit', 'users'],
  ['/admin/accounts', 'users'],
  ['/admin/batches/b-1', 'users'],
  ['/admin/academics', 'academics'],
  ['/admin/offerings', 'academics'],
  ['/admin/offerings/12', 'academics'],
  ['/admin/courses', 'courses'],
  ['/admin/courses/3/manage', 'courses'],
  ['/admin/courses/3/lessons/4/edit', 'courses'],
  ['/admin/courses/3/studio/5', 'courses'],
  ['/admin/experiments', 'courses'],
  ['/admin/experiments/9/studio/2', 'courses'],
  ['/admin/exams', 'courses'],
  ['/admin/exams/42/edit', 'courses'],
  ['/admin/exams/42/grades', 'courses'],
  ['/admin/exams/42/grades/7', 'courses'],
  ['/admin/assignments/5/edit', 'courses'],
  ['/admin/materials', 'courses'],
  ['/admin/gradebook', 'courses'],
  ['/admin/submissions', 'submissions'],
  ['/admin/submissions/unified', 'submissions'],
  ['/admin/submissions/12', 'submissions'],
  ['/admin/judge-submissions/12', 'submissions'],
  ['/admin/ai-grading', 'submissions'],
  ['/admin/ai-grading/12', 'submissions'],
  ['/admin/practice/problems', 'practice'],
  ['/admin/practice/problems/new', 'practice'],
  ['/admin/practice/problems/7/edit', 'practice'],
  ['/admin/practice/settings', 'practice'],
  ['/admin/practice/usage', 'practice'],
  ['/admin/practice/appeals', 'practice'],
  ['/admin/environments', 'system'],
  ['/admin/logs', 'system'],
  ['/admin/monitoring', 'system'],
  ['/admin/alerts', 'system'],
  ['/admin/task-recovery', 'system'],
  ['/admin/ai-governance', 'system'],
  ['/admin/account-security', 'system'],
  ['/admin/exams/42/assurance', 'system'],
  ['/account/profile', 'account'],
  ['/account/password', 'account'],
]

function targetRoute(to) {
  return typeof to === 'string' ? { path: to, query: {} } : { path: to.path, query: to.query || {} }
}

describe('管理员导航模块归属', () => {
  it.each(ADMIN_ROUTE_CASES)('路由 %s 归属模块 %s', (path, expected) => {
    expect(resolveAdminModule({ path })).toBe(expected)
  })

  it('按精确路径边界匹配，不误吞相似前缀，也不留不可达分支', () => {
    expect(resolveAdminModule({ path: '/admin/exams-foo' })).toBe('overview')
    expect(resolveAdminModule({ path: '/admin/users-foo' })).toBe('overview')
    expect(resolveAdminModule({ path: '/admin/accounts-foo' })).toBe('overview')
    expect(resolveAdminModule({ path: '/admin/monitoring-foo' })).toBe('overview')
    // 考试运行保障页从运行监控进入并返回监控，必须归属系统而非课程与考试。
    expect(resolveAdminModule({ path: '/admin/exams/42/assurance' })).toBe('system')
    expect(resolveAdminModule({ path: '/admin/exams/42/grades' })).toBe('courses')
  })

  it('显式模式参数优先于路径推断', () => {
    expect(resolveAdminModule({ path: '/admin/users' }, 'system')).toBe('system')
    expect(resolveAdminModule({ path: '/admin/monitoring' }, 'courses')).toBe('courses')
  })

  it('顶栏主导航、下拉菜单与侧栏切换器的每一项都归属其所属模块', () => {
    for (const link of ADMIN_PRIMARY_LINKS) {
      expect(resolveAdminModule(targetRoute(link.to)), link.to).toBe(link.key)
    }
    for (const item of ADMIN_PRACTICE_DROPDOWN) {
      const route = targetRoute(item.to)
      expect(resolveAdminModule(route), item.to).toBe('practice')
      expect(item.match(route), `${item.key} match`).toBe(true)
    }
    for (const item of ADMIN_SYSTEM_DROPDOWN) {
      const route = targetRoute(item.to)
      expect(resolveAdminModule(route), item.to).toBe('system')
      expect(item.match(route), `${item.key} match`).toBe(true)
    }
    for (const mod of ADMIN_MODULE_SWITCHER) {
      expect(resolveAdminModule(targetRoute(mod.to)), mod.to).toBe(mod.key)
    }
  })

  it('每个模块都有中文标签，账号安全入口在系统侧栏与顶栏系统下拉中保持一致', () => {
    const moduleKeys = new Set([
      ...ADMIN_PRIMARY_LINKS.map(link => link.key),
      ...ADMIN_MODULE_SWITCHER.map(mod => mod.key),
      'practice',
      'system',
    ])
    for (const key of moduleKeys) {
      expect(ADMIN_MODULE_LABELS[key], key).toBeTruthy()
      expect(ADMIN_SIDEBAR_GROUPS[key], key).toBeTruthy()
    }
    const systemSecurity = ADMIN_SYSTEM_DROPDOWN.find(item => item.to === '/admin/account-security')
    expect(systemSecurity).toBeTruthy()
    expect(resolveAdminModule({ path: systemSecurity.to })).toBe('system')
    const systemSidebarItems = ADMIN_SIDEBAR_GROUPS.system.flatMap(group => group.items)
    expect(systemSidebarItems.some(item => item.to === '/admin/account-security')).toBe(true)
    const userSidebarItems = ADMIN_SIDEBAR_GROUPS.users.flatMap(group => group.items)
    expect(userSidebarItems.some(item => item.to === '/admin/account-security')).toBe(false)
  })
})

describe('已登录会话访问 guest 路由时的恢复与会话保持', () => {
  function resetAuth() {
    authState.isAuthenticated = false
    authState.role = null
    authState.user = null
    authState.tryRestoreSession.mockReset()
    authState.fetchMe.mockReset()
    authState.tryRestoreSession.mockResolvedValue(false)
  }

  beforeEach(() => {
    resetAuth()
    setActivePinia(createPinia())
  })

  async function visit(path) {
    await router.push(path).catch(() => {})
    await router.isReady().catch(() => {})
    return router.currentRoute.value.path
  }

  it('刷新后已有有效 cookie 的用户访问 /welcome 会恢复到角色首页', async () => {
    authState.tryRestoreSession.mockImplementation(async () => {
      authState.isAuthenticated = true
      authState.role = 'admin'
      authState.user = { id: 1, role: 'admin' }
      return true
    })
    await expect(visit('/welcome')).resolves.toBe('/admin/users')
    expect(authState.tryRestoreSession).toHaveBeenCalledTimes(1)
  })

  it('会话恢复成功但缺少用户详情时复用 fetchMe，并按需改密状态重定向', async () => {
    authState.tryRestoreSession.mockImplementation(async () => {
      authState.isAuthenticated = true
      return true
    })
    authState.fetchMe.mockImplementation(async () => {
      authState.user = { id: 2, role: 'admin', must_change_password: true }
      authState.role = 'admin'
      return authState.user
    })
    await expect(visit('/login')).resolves.toBe('/account/password')
    expect(authState.fetchMe).toHaveBeenCalledTimes(1)
  })

  it('cookie 无有效会话时正常放行 guest 页面', async () => {
    await expect(visit('/welcome')).resolves.toBe('/welcome')
    expect(authState.tryRestoreSession).toHaveBeenCalledTimes(1)
  })

  it('fetchMe 拉取用户成功时按恢复后的角色首页重定向', async () => {
    authState.tryRestoreSession.mockImplementation(async () => {
      authState.isAuthenticated = true
      return true
    })
    authState.fetchMe.mockImplementation(async () => {
      authState.user = { id: 3, role: 'teacher' }
      authState.role = 'teacher'
      return authState.user
    })
    await expect(visit('/login')).resolves.toBe('/teacher')
  })

  it('内存已认证用户访问 guest 页面直接回角色首页，不重复尝试恢复会话', async () => {
    authState.isAuthenticated = true
    authState.role = 'student'
    authState.user = { id: 4, role: 'student' }
    await expect(visit('/welcome')).resolves.toBe('/student')
    expect(authState.tryRestoreSession).not.toHaveBeenCalled()
  })

  it('未知路由重定向到 /welcome 后仍按已恢复会话离开公开页', async () => {
    authState.tryRestoreSession.mockImplementation(async () => {
      authState.isAuthenticated = true
      authState.role = 'admin'
      authState.user = { id: 1, role: 'admin' }
      return true
    })
    await expect(visit('/definitely-unknown-admin-route')).resolves.toBe('/admin/users')
  })
})
