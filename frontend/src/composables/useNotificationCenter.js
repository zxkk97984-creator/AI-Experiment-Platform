import { onMounted, provide, ref } from 'vue'
import { notificationsAPI } from '../api/notifications.js'
import { useAppStore } from '../stores/app.js'

// 仅在通知中心范围内共享，避免顶栏与列表各请求一次、显示不同的未读数。
export const notificationCenterKey = Symbol('notificationCenter')

export function useNotificationCenter() {
  const app = useAppStore()
  const items = ref([])
  const unreadCount = ref(0)
  const unreadOnly = ref(false)
  const loading = ref(true)
  const failed = ref(false)
  const marking = ref(false)
  let requestId = 0

  async function load(background = false) {
    if (background && (loading.value || marking.value)) return
    const request = ++requestId
    if (!background) {
      loading.value = true
      failed.value = false
    }
    try {
      const { data } = await notificationsAPI.list(unreadOnly.value ? { unread_only: true } : {})
      if (request !== requestId) return
      items.value = data.items || []
      unreadCount.value = data.unread_count || 0
      failed.value = false
    } catch {
      if (request === requestId && !background) failed.value = true
    } finally {
      if (request === requestId) loading.value = false
    }
  }

  async function markRead(item) {
    if (loading.value || marking.value || item.is_read) return
    marking.value = true
    requestId++ // 使回执之前发出的后台刷新失效
    try {
      await notificationsAPI.markRead(item.id)
      item.is_read = true
      unreadCount.value = Math.max(0, unreadCount.value - 1)
      if (unreadOnly.value) {
        items.value = items.value.filter(row => !row.is_read)
        // 接口只返回最近一批；未读总数仍更多时补上下一条。
        if (unreadCount.value > items.value.length) await load()
      }
    } catch {
      app.showToast('标记已读失败，请稍后重试', 'error')
    } finally {
      marking.value = false
    }
  }

  async function markAllRead() {
    if (loading.value || failed.value || marking.value || unreadCount.value === 0) return
    marking.value = true
    requestId++
    try {
      await notificationsAPI.markAllRead()
      items.value = unreadOnly.value ? [] : items.value.map(item => ({ ...item, is_read: true }))
      unreadCount.value = 0
      app.showToast('已全部标记为已读', 'success')
    } catch {
      app.showToast('操作失败，请稍后重试', 'error')
    } finally {
      marking.value = false
    }
  }

  provide(notificationCenterKey, { unreadCount, refresh: () => load(true) })
  onMounted(() => load())
  return { items, unreadCount, unreadOnly, loading, failed, marking, load, markRead, markAllRead }
}
