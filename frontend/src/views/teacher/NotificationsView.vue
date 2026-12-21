<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import TeacherActionMenu from '../../components/teacher/ui/TeacherActionMenu.vue'
import { notificationsAPI } from '../../api/notifications.js'
import { useAppStore } from '../../stores/app.js'
import { formatDateTime } from '../../utils/format.js'

const router = useRouter()
const route = useRoute()
const app = useAppStore()
const items = ref([])
const unreadCount = ref(0)
const total = ref(0)
const loading = ref(true)
const failed = ref(false)
const marking = ref(false)
const page = ref(1)
const pageSize = 20
const tab = ref(['all', 'unread', 'teaching', 'announcement'].includes(route.query.tab) ? route.query.tab : 'all')
let requestTicket = 0
const tabs = [
  { key: 'all', label: '全部' },
  { key: 'unread', label: '未读' },
  { key: 'teaching', label: '教学任务' },
  { key: 'announcement', label: '课程公告' },
]
const visibleItems = computed(() => items.value.filter(item => {
  if (tab.value === 'unread') return !item.is_read
  if (tab.value === 'announcement') return item.type === 'announcement'
  if (tab.value === 'teaching') return item.type !== 'announcement'
  return true
}))
const pageCount = computed(() => Math.max(1, Math.ceil(total.value / pageSize)))
function syncUnread(count = unreadCount.value) {
  window.dispatchEvent(new CustomEvent('teacher:notifications-unread', { detail: { count: Number(count || 0) } }))
}

async function load(nextPage = page.value, { silent = false } = {}) {
  const ticket = ++requestTicket
  if (!silent) { loading.value = true; failed.value = false }
  try {
    const typeFilter = (tab.value === 'teaching' || tab.value === 'announcement') ? tab.value : undefined
    const { data } = await notificationsAPI.list({
      page: nextPage,
      page_size: pageSize,
      unread_only: tab.value === 'unread' || undefined,
      type: typeFilter,
    })
    if (ticket !== requestTicket) return
    items.value = Array.isArray(data?.items) ? data.items : []
    unreadCount.value = Number(data?.unread_count || 0)
    total.value = Number(data?.total ?? items.value.length)
    page.value = nextPage
    failed.value = false
    syncUnread()
  } catch {
    if (ticket === requestTicket) failed.value = true
  } finally {
    if (ticket === requestTicket) loading.value = false
  }
}
function selectTab(key) {
  if (tab.value === key) return
  tab.value = key
  page.value = 1
  router.replace({ path: route.path, query: { ...route.query, tab: key } })
  load(1)
}
function tone(item) {
  if (item.priority === 'urgent') return 'danger'
  if (item.priority === 'important') return 'warning'
  return 'info'
}
function itemContext(item) {
  return [item.offering_name, item.class_name, item.offering_code, item.course_name].filter(Boolean).join(' · ')
}
function formatAt(value) {
  if (!value) return ''
  const text = formatDateTime(value, { seconds: false })
  return text === '—' ? '' : text
}
function actionLabel(item) {
  if (item.action_label) return item.action_label
  const text = `${item.title || ''} ${item.content || ''}`
  if (/未交|名单|缺交/.test(text)) return '看名单'
  if (/试跑|日志|运行/.test(text)) return '查看日志'
  if (/待批改|待评分|批改/.test(text)) return '开始批改'
  if (/待复核|成绩|测验|考试/.test(text)) return '核对成绩'
  if (item.type === 'appeal') return '查看异议'
  if (item.type === 'announcement') return ''
  return '查看任务'
}
function canOpen(item) { return typeof item.route === 'string' && item.route.startsWith('/teacher') }
async function markRead(item) {
  if (marking.value || item.is_read) return
  const previousRead = item.is_read
  const previousCount = unreadCount.value
  requestTicket++
  loading.value = false
  item.is_read = true
  unreadCount.value = Math.max(0, previousCount - 1)
  syncUnread()
  marking.value = true
  try {
    await notificationsAPI.markRead(item.id)
    if (tab.value === 'unread') await load(page.value, { silent: true })
    else if (page.value && items.value.length === 0 && page.value > 1) await load(Math.max(1, page.value - 1))
  } catch {
    item.is_read = previousRead
    unreadCount.value = previousCount
    syncUnread()
    app.showToast('标记已读失败，已恢复未读状态，请重试', 'error')
  } finally {
    marking.value = false
  }
}
async function markAllRead() {
  if (marking.value || loading.value || failed.value || unreadCount.value === 0) return
  const snapshot = items.value.map(item => ({ id: item.id, is_read: item.is_read }))
  const previousCount = unreadCount.value
  marking.value = true
  requestTicket++
  loading.value = false
  items.value.forEach(item => { item.is_read = true })
  unreadCount.value = 0
  syncUnread()
  try {
    await notificationsAPI.markAllRead()
    app.showToast('已将全部通知标为已读', 'success')
    if (tab.value === 'unread') await load(1, { silent: true })
  } catch {
    const old = new Map(snapshot.map(item => [item.id, item.is_read]))
    items.value.forEach(item => { item.is_read = old.get(item.id) ?? item.is_read })
    unreadCount.value = previousCount
    syncUnread()
    app.showToast('标记全部已读失败，已恢复原状态，请重试', 'error')
  } finally {
    marking.value = false
  }
}
async function openItem(item) {
  if (!item.is_read) await markRead(item)
  if (!item.is_read) return
  if (canOpen(item)) router.push(item.route)
}
function pageAction(item) {
  return [
    ...(canOpen(item) ? [{ label: actionLabel(item) || '查看详情' }] : []),
    ...(!item.is_read ? [{ label: '标记已读', disabled: marking.value }] : []),
  ]
}
function onAction(item, action) {
  if (action.label === '标记已读') markRead(item)
  else openItem(item)
}
function openLabel(item) { return item.type === 'announcement' ? '' : actionLabel(item) }
let timer
watch(() => route.query.tab, value => {
  const next = tabs.some(t => t.key === value) ? value : 'all'
  if (next !== tab.value) { tab.value = next; load(1) }
})
onMounted(async () => {
  await load(1)
  timer = window.setInterval(() => {
    if (document.visibilityState === 'visible' && !marking.value && !loading.value) load(page.value, { silent: true })
  }, 60000)
})
onBeforeUnmount(() => {
  requestTicket++
  window.clearInterval(timer)
})
</script>

<template>
  <AppLayout content-mode="list">
    <section class="ta-page notifications-page">
      <header class="ta-page-head">
        <div>
          <h1 class="ta-page-title">通知中心</h1>
          <p class="ta-page-sub">仅显示当前身份可见的消息 <span class="ta-sep">·</span> 未读 {{ unreadCount }} 条</p>
        </div>
        <div class="ta-page-actions">
          <button type="button" class="ta-btn" :disabled="loading || failed || marking || unreadCount === 0" @click="markAllRead">{{ marking ? '正在处理…' : '全部标为已读' }}</button>
        </div>
      </header>

      <div class="ta-tabs" role="tablist" aria-label="通知类型">
        <button v-for="entry in tabs" :key="entry.key" type="button" role="tab" class="ta-tab" :class="{ 'is-active': tab === entry.key }" :aria-selected="tab === entry.key" @click="selectTab(entry.key)">{{ entry.label }}<span v-if="entry.key === 'unread' && unreadCount" class="ta-badge is-warn">{{ unreadCount }}</span></button>
      </div>

      <section aria-live="polite" aria-busy="loading" style="margin-top:14px">
        <div v-if="loading" class="ta-empty" role="status"><strong>正在加载通知…</strong></div>
        <div v-else-if="failed" class="ta-empty" role="alert"><strong>通知暂时加载失败</strong><p>已保留筛选条件，请重试。</p><button type="button" class="ta-btn" @click="load(page)">重试</button></div>
        <div v-else-if="!visibleItems.length" class="ta-empty">
          <strong>{{ tab === 'unread' ? '没有未读通知' : '暂无通知' }}</strong>
          <p>课程公告和需要处理的教学任务会出现在这里。</p>
        </div>
        <div v-else class="ta-panel note-list">
          <article v-for="item in visibleItems" :key="item.id" class="note-row" :class="{ 'is-unread': !item.is_read }">
            <span class="note-dot" :class="`dot-${tone(item)}`" aria-hidden="true"></span>
            <div class="note-main">
              <button type="button" class="note-title" :disabled="marking || !canOpen(item)" @click="openItem(item)">{{ item.title }}</button>
              <p class="note-copy">{{ item.content }}</p>
              <p class="note-meta">
                <span v-if="itemContext(item)">{{ itemContext(item) }} <span aria-hidden="true">/</span></span>
                {{ item.type === 'announcement' ? '课程公告' : '教学通知' }}
                <span v-if="formatAt(item.created_at)"> <span aria-hidden="true">/</span> {{ formatAt(item.created_at) }}</span>
              </p>
            </div>
            <div class="note-actions">
              <button v-if="canOpen(item) && openLabel(item)" type="button" class="ta-link" :disabled="marking" @click="openItem(item)">{{ openLabel(item) }}</button>
              <button v-if="!item.is_read" type="button" class="ta-link" :disabled="marking" @click="markRead(item)">{{ item.type === 'announcement' ? '标为已读' : '标为已读' }}</button>
              <span v-else class="ta-muted" style="font-size:13px">已读</span>
              <TeacherActionMenu :items="pageAction(item)" label="更多通知操作" :disabled="marking" @select="onAction(item, $event)" />
            </div>
          </article>
        </div>
      </section>

      <footer v-if="!loading && !failed && total > 0" class="ta-toolbar" style="justify-content:space-between;margin-top:16px">
        <span class="ta-help">共 {{ total }} 条，每页 {{ pageSize }} 条</span>
        <div v-if="pageCount > 1" style="display:flex;align-items:center;gap:8px">
          <button type="button" class="ta-btn ta-btn-sm" :disabled="page <= 1" @click="load(page - 1)">上一页</button>
          <span class="ta-mono">第 {{ page }} / {{ pageCount }} 页</span>
          <button type="button" class="ta-btn ta-btn-sm" :disabled="page >= pageCount" @click="load(page + 1)">下一页</button>
        </div>
      </footer>
    </section>
  </AppLayout>
</template>

<style scoped>
.notifications-page .ta-page-head { margin-bottom: 10px; }
.note-list { border-top: 0; border-radius: 0; }
.note-row { display: flex; align-items: flex-start; gap: 12px; min-height: 94px; padding: 21px 0 18px 8px; border-bottom: 1px solid var(--ta-line); }
.note-row:last-child { border-bottom: 0; }
.note-row.is-unread .note-title { font-weight: 600; color: #192724; }
.note-dot { width: 7px; height: 7px; margin-top: 9px; border-radius: 50%; background: var(--ta-green); flex: none; }
.note-dot.dot-warning { background: #b87824; }
.note-dot.dot-danger { background: var(--ta-danger); }
.note-main { flex: 1; min-width: 0; }
.note-title { display: inline; max-width: 100%; padding: 0; border: 0; background: transparent; color: var(--ta-ink); font-size: 15px; line-height: 1.5; text-align: left; overflow-wrap: anywhere; }
.note-title:hover:not(:disabled) { color: var(--ta-green); }
.note-copy { display: inline; margin: 0 0 0 6px; color: var(--ta-ink); font-size: 15px; line-height: 1.5; overflow-wrap: anywhere; }
.note-copy::before { content: "·"; margin-right: 10px; color: #48544f; }
.note-copy:empty { display: none; }
.note-meta { margin: 6px 0 0; color: #56615d; font-size: 13px; line-height: 1.55; }
.note-actions { display: flex; align-items: center; flex: none; gap: 16px; min-height: 36px; color: var(--ta-green); }
.note-actions .ta-link { font-size: 14px; white-space: nowrap; }
.note-actions :deep(.ta-icon-button) { width: 32px; height: 32px; }
@media (max-width: 720px) {
  .note-row { flex-wrap: wrap; gap: 8px 10px; padding-block: 16px; }
  .note-main { flex-basis: calc(100% - 24px); }
  .note-copy { display: block; margin: 4px 0 0; }
  .note-copy::before { display: none; }
  .note-actions { width: 100%; padding-left: 20px; justify-content: flex-start; }
  .note-actions :deep(.ta-icon-button) { margin-left: auto; }
}
</style>
