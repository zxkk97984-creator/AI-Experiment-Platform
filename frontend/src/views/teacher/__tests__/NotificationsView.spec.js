import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createRouter, createMemoryHistory } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'
import { useAuthStore } from '../../../stores/auth.js'
import NotificationsView from '../NotificationsView.vue'

const api = vi.hoisted(() => ({ list: vi.fn(), markRead: vi.fn(), markAllRead: vi.fn() }))
vi.mock('../../../api/notifications.js', () => ({ notificationsAPI: api }))

let wrapper
const inbox = () => ({
  data: {
    items: [
      { id: 3, title: '公告', type: 'announcement', is_read: false, content: '请查看课程安排' },
      { id: 4, title: '待办', type: 'work', route: '/teacher', is_read: false, content: '18 份待批改' },
    ],
    unread_count: 2,
    total: 2,
  },
})
const AppLayoutStub = { template: '<div class="layout-stub"><slot /></div>' }
const ActionMenuStub = { template: '<span />' }

async function showPage() {
  const pinia = createPinia()
  setActivePinia(pinia)
  useAuthStore().setUser({ id: 7, username: 'teacher-demo', role: 'teacher' })
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/teacher/notifications', component: NotificationsView },
      { path: '/teacher', component: { template: '<div />' } },
    ],
  })
  await router.push('/teacher/notifications')
  wrapper = mount(NotificationsView, { global: { plugins: [pinia, router], stubs: { AppLayout: AppLayoutStub, TeacherActionMenu: ActionMenuStub, Teleport: true } } })
  await flushPromises()
  return router
}

describe('教师通知中心', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    api.list.mockImplementation(inbox)
    api.markRead.mockResolvedValue({ status: 204 })
    api.markAllRead.mockResolvedValue({ status: 204 })
    document.body.innerHTML = '<div id="teacher-overlay-root"></div>'
  })
  afterEach(() => { wrapper?.unmount(); vi.useRealTimers() })

  it('展示未读数与两类通知，标已读更新状态，全部已读清空未读', async () => {
    const router = await showPage()
    expect(api.list).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('未读 2 条')
    expect(wrapper.findAll('.note-row')).toHaveLength(2)
    const readButton = wrapper.findAll('.note-actions .ta-link').find(node => node.text() === '标为已读')
    await readButton.trigger('click')
    await flushPromises()
    expect(api.markRead).toHaveBeenCalledWith(3)
    expect(wrapper.get('.ta-page-sub').text()).toContain('未读 1 条')
    await wrapper.get('.ta-page-actions button').trigger('click')
    await flushPromises()
    expect(api.markAllRead).toHaveBeenCalledTimes(1)
    expect(wrapper.get('.ta-page-sub').text()).toContain('未读 0 条')
    expect(wrapper.findAll('.note-actions .ta-muted')).toHaveLength(2)
    expect(router.currentRoute.value.path).toBe('/teacher/notifications')
  })

  it('打开任务通知时先标已读，成功后才进入准确路由', async () => {
    const router = await showPage()
    const taskRow = wrapper.findAll('.note-row')[1]
    await taskRow.get('.note-title').trigger('click')
    await flushPromises()
    expect(api.markRead).toHaveBeenCalledWith(4)
    expect(router.currentRoute.value.path).toBe('/teacher')
  })

  it('标记已读失败恢复原未读与计数，不出现假成功', async () => {
    api.markRead.mockRejectedValueOnce(new Error('offline'))
    await showPage()
    const readButton = wrapper.findAll('.note-actions .ta-link').find(node => node.text() === '标为已读')
    await readButton.trigger('click')
    await flushPromises()
    expect(wrapper.get('.ta-page-sub').text()).toContain('未读 2 条')
    expect(wrapper.findAll('.note-row.is-unread')).toHaveLength(2)
  })

  it('加载失败显示重试，点击后恢复列表，不把失败当空列表', async () => {
    api.list.mockRejectedValueOnce(new Error('offline'))
    await showPage()
    expect(wrapper.get('[role="alert"]').text()).toContain('加载失败')
    await wrapper.get('[role="alert"] button').trigger('click')
    await flushPromises()
    expect(wrapper.findAll('.note-row')).toHaveLength(2)
  })

  it('全部已读失败时恢复未读和原计数，不出现假成功', async () => {
    await showPage()
    api.markAllRead.mockRejectedValueOnce(new Error('offline'))
    await wrapper.find('.ta-page-actions button').trigger('click')
    await flushPromises()
    expect(wrapper.get('.ta-page-sub').text()).toContain('未读 2 条')
    expect(wrapper.findAll('.note-row.is-unread')).toHaveLength(2)
  })
})
