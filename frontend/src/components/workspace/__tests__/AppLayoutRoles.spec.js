import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import AppLayout from '../../layout/AppLayout.vue'
import WsGlobalSearch from '../WsGlobalSearch.vue'
import WsPagination from '../WsPagination.vue'
import { useAuthStore } from '../../../stores/auth.js'
import { resetStudentContext } from '../../../stores/studentContext.js'
import { resetAdminContext } from '../../../stores/adminContext.js'
import { clearDraftSources, registerDraftSource } from '../../../composables/useTeacherLeaveGuard.js'
import { hasDirtyDrafts, requestNavigation, useLeaveGuard } from '../../../composables/useLeaveGuard.js'

const mocks = vi.hoisted(() => ({
  listTerms: vi.fn(),
  studentDashboard: vi.fn(),
  listNotifications: vi.fn(),
  globalSearch: vi.fn(),
}))

vi.mock('../../../api/academics.js', () => ({ academicsAPI: { listTerms: mocks.listTerms } }))
vi.mock('../../../api/dashboard.js', () => ({ dashboardAPI: { student: mocks.studentDashboard } }))
vi.mock('../../../api/notifications.js', () => ({ notificationsAPI: { list: mocks.listNotifications } }))
vi.mock('../../../api/search.js', () => ({ searchAPI: { global: mocks.globalSearch } }))

function makeRouter(initial = '/student') {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/student', name: 'StudentHome', component: { template: '<div />' } },
      { path: '/student/courses', name: 'StudentCourses', component: { template: '<div />' } },
      { path: '/student/assignments/:id', name: 'StudentAssignmentDetail', component: { template: '<div />' } },
      { path: '/admin', name: 'AdminHome', component: { template: '<div />' } },
      { path: '/admin/users', name: 'AdminUsers', component: { template: '<div />' } },
      { path: '/admin/ai-grading/:id', name: 'AdminAIGradingDetail', component: { template: '<div />' } },
      { path: '/teacher', name: 'TeacherHome', component: { template: '<div />' } },
      { path: '/login', name: 'Login', component: { template: '<div />' } },
      { path: '/:pathMatch(.*)*', component: { template: '<div />' } },
    ],
  })
  router.push(initial)
  return router
}

describe('AppLayout role routing, search filtering, pagination clamp & leave guard bridge', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    sessionStorage.clear()
    resetStudentContext()
    resetAdminContext()
    clearDraftSources()
    document.body.innerHTML = '<div id="app-overlay-root" class="ws-overlay-root"></div>'
    mocks.listTerms.mockResolvedValue({ data: { items: [{ id: 1, name: '2026 年秋季学期', status: 'active' }], total: 1 } })
    mocks.studentDashboard.mockResolvedValue({ data: { courses: [], announcements: [], priority_items: [] } })
    mocks.listNotifications.mockResolvedValue({ data: { items: [], unread_count: 3 } })
  })

  afterEach(() => {
    document.body.innerHTML = ''
    clearDraftSources()
  })

  it('routes student to StudentLayout without isTeacher spoofing and forwards #sidebar slot', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.setUser({ id: 10, username: 'stu1', real_name: '林书瑶', role: 'student' })
    const router = makeRouter('/student')
    await router.isReady()

    const wrapper = mount(AppLayout, {
      props: { mobileTitle: '自定义标题' },
      slots: {
        sidebar: '<div class="custom-sidebar">课程目录</div>',
        default: '<div class="page-body">内容</div>',
      },
      global: { plugins: [pinia, router] },
    })
    await flushPromises()

    expect(auth.isTeacher).toBe(false)
    expect(wrapper.find('.ws-shell-student').exists()).toBe(true)
    expect(wrapper.get('.ws-shell-student').attributes('data-role')).toBe('student')
    expect(wrapper.find('.ta-shell').exists()).toBe(false)
    expect(wrapper.find('.custom-sidebar').exists()).toBe(true)
    expect(wrapper.get('.ws-badge-dot').text()).toBe('3')
    expect(wrapper.get('.ws-mobile-title').text()).toBe('自定义标题')
    wrapper.unmount()
  })

  it('routes admin to AdminLayout linking brand to /admin and never exposing teacher settings or proctor links', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.setUser({ id: 1, username: 'admin', real_name: '系统管理员', role: 'admin' })
    const router = makeRouter('/admin')
    await router.isReady()

    const wrapper = mount(AppLayout, {
      slots: { default: '<div>概览</div>' },
      global: { plugins: [pinia, router] },
    })
    await flushPromises()

    expect(auth.isTeacher).toBe(false)
    expect(wrapper.get('.ws-shell-admin').attributes('data-role')).toBe('admin')
    expect(wrapper.find('.ta-shell').exists()).toBe(false)
    expect(wrapper.get('.ws-brand').attributes('href')).toBe('/admin')
    expect(wrapper.html()).not.toContain('/proctor')
    expect(wrapper.html()).not.toContain('/teacher/settings')
    wrapper.unmount()
  })

  it('routes teacher strictly to TeacherLayout stub', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.setUser({ id: 2, username: 'teacher', real_name: '张明远', role: 'teacher' })

    const wrapper = mount(AppLayout, {
      global: {
        plugins: [pinia],
        stubs: { TeacherLayout: { template: '<div class="teacher-stub" data-role="teacher"><slot /></div>' } },
      },
    })
    expect(wrapper.find('.teacher-stub').exists()).toBe(true)
    expect(wrapper.find('.ws-shell').exists()).toBe(false)
    wrapper.unmount()
  })

  it('hides desktop sidebar on full-width routes (S14 / AD47)', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.setUser({ id: 1, username: 'admin', real_name: '系统管理员', role: 'admin' })
    const router = makeRouter('/admin/ai-grading/100')
    await router.isReady()

    const wrapper = mount(AppLayout, { global: { plugins: [pinia, router] } })
    await flushPromises()
    expect(wrapper.find('.ws-sidebar').exists()).toBe(false)
    expect(wrapper.get('.ws-body').classes()).toContain('is-no-sidebar')
    wrapper.unmount()
  })

  it('WsGlobalSearch strictly filters routes by allowedPrefixes', async () => {
    vi.useFakeTimers()
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.setUser({ id: 10, username: 'stu1', real_name: '林书瑶', role: 'student' })
    const router = makeRouter('/student')
    await router.isReady()

    mocks.globalSearch.mockResolvedValueOnce({
      data: {
        courses: [
          { id: 1, title: '合法课程', route: '/student/courses/1' },
          { id: 2, title: '越权教师路由', route: '/teacher/courses/2/manage' },
          { id: 3, title: '越权管理路由', route: '/admin/users' },
        ],
      },
    })

    const wrapper = mount(WsGlobalSearch, {
      attachTo: document.body,
      props: { modelValue: true, allowedPrefixes: ['/student', '/account'] },
      global: { plugins: [pinia, router] },
    })
    await flushPromises()
    const input = document.querySelector('#app-overlay-root input[role="combobox"]')
    input.value = '课程'
    input.dispatchEvent(new Event('input', { bubbles: true }))
    await vi.advanceTimersByTimeAsync(250)
    await flushPromises()

    const options = [...document.querySelectorAll('#app-overlay-root [role="option"]')]
    expect(options).toHaveLength(1)
    expect(options[0].textContent).toContain('合法课程')
    wrapper.unmount()
    vi.useRealTimers()
  })

  it('WsPagination clamps page when total shrinks below current page', async () => {
    const wrapper = mount(WsPagination, {
      props: { page: 3, pageSize: 10, total: 25 },
    })
    await wrapper.setProps({ total: 15 })
    expect(wrapper.emitted('update:page')?.at(-1)).toEqual([2])
    expect(wrapper.emitted('change')?.at(-1)).toEqual([2])
    wrapper.unmount()
  })

  it('useTeacherLeaveGuard delegates to shared useLeaveGuard', () => {
    const guard = useLeaveGuard()
    const unregister = registerDraftSource('editor-1', { label: '题目草稿', isDirty: () => true })
    expect(hasDirtyDrafts()).toBe(true)
    const allowed = requestNavigation(vi.fn(), { actionLabel: '切换页面' })
    expect(allowed).toBe(false)
    expect(guard.state.open).toBe(true)
    expect(guard.state.dirtyLabels).toEqual(['题目草稿'])
    unregister()
    clearDraftSources()
    expect(hasDirtyDrafts()).toBe(false)
    expect(guard.state.open).toBe(false)
  })
})
