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
      { id: 3, title: '公告', type: 'announcement', is_read: false },
      { id: 4, title: '待办', type: 'work', route: '/teacher', is_read: false },
    ],
    unread_count: 2,
  },
})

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
  wrapper = mount(NotificationsView, { global: { plugins: [pinia, router], stubs: { AppSidebar: true } } })
  await flushPromises()
  return router
}

describe('教师通知中心', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    api.list.mockImplementation(inbox)
    api.markRead.mockResolvedValue({ status: 204 })
    api.markAllRead.mockResolvedValue({ status: 204 })
  })

  afterEach(() => {
    wrapper?.unmount()
    vi.useRealTimers()
  })

  it('列表与顶部角标复用一次请求，回执成功后同步；查看和标记为独立操作', async () => {
    const router = await showPage()
    expect(api.list).toHaveBeenCalledTimes(1)
    expect(wrapper.find('button button').exists()).toBe(false)
    expect(wrapper.get('.notify-badge').text()).toBe('2')
    await wrapper.get('.note-row .btn').trigger('click')
    await flushPromises()
    expect(api.markRead).toHaveBeenCalledWith(3)
    expect(wrapper.get('.notify-badge').text()).toBe('1')
    expect(router.currentRoute.value.path).toBe('/teacher/notifications')
    await wrapper.get('.ph-actions button').trigger('click')
    await flushPromises()
    expect(wrapper.find('.notify-badge').exists()).toBe(false)
    expect(wrapper.findAll('.note-row .badge')).toHaveLength(2)
    await wrapper.get('button.note-main').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/teacher')
  })

  it('教师定时刷新若早于回执发出，其迟到响应不能复活未读角标', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    await showPage()
    let finish
    api.list.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    vi.advanceTimersByTime(60000)
    await wrapper.get('.ph-actions button').trigger('click')
    await flushPromises()
    finish(inbox())
    await flushPromises()
    expect(wrapper.find('.notify-badge').exists()).toBe(false)
    expect(wrapper.findAll('.note-row .badge')).toHaveLength(2)
  })

  it('加载失败显示重试，而非把网络错误显示成暂无通知', async () => {
    api.list.mockRejectedValueOnce(new Error('offline'))
    await showPage()
    expect(wrapper.text()).not.toContain('暂无通知')
    await wrapper.get('[role="alert"] button').trigger('click')
    await flushPromises()
    expect(wrapper.findAll('.note-row')).toHaveLength(2)
  })
})
