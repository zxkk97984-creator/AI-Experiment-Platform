<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppIcon from '../../ui/AppIcon.vue'
import { useAuthStore } from '../../../stores/auth.js'
import { useTeacherContext } from '../../../stores/teacherContext.js'
import { resetTeacherContext } from '../../../stores/teacherContext.js'
import { clearDraftSources, requestTeacherNavigation } from '../../../composables/useTeacherLeaveGuard.js'
import { searchAPI } from '../../../api/search.js'
import { notificationsAPI } from '../../../api/notifications.js'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const context = useTeacherContext()
defineEmits(['toggle-nav'])
const root = ref(null)
const openMenu = ref('')
const searchOpen = ref(false)
const searchText = ref('')
const searchInput = ref(null)
const searchButton = ref(null)
const searchLoading = ref(false)
const searchError = ref(false)
const searchResults = ref(null)
const activeResult = ref(-1)
const searchPanel = ref(null)
const unread = ref(0)
const taskMenuPos = reactive({ top: '62px', right: '40px' })
const taskTrigger = ref(null)
let timer
let controller
let composing = false
let unreadTimer

const displayName = computed(() => auth.user?.nickname || auth.user?.real_name || auth.user?.username || '教师')
const roleLabel = computed(() => {
  const map = { teacher: '教师', admin: '管理员', student: '学生' }
  return map[auth.role] || ''
})
const gradebookTarget = computed(() => {
  const offering = context.currentOffering.value
  if (offering?.course_id) return { path: `/teacher/courses/${offering.course_id}/manage`, query: { tab: 'grades', offering_id: offering.id } }
  return { path: '/teacher/grades' }
})
const primaryLinks = computed(() => [
  { to: '/teacher', label: '工作台', exact: true },
  { to: '/teacher/courses', label: '课程' },
  { to: '/teacher/assignments', label: '作业' },
  { to: '/teacher/experiments', label: '实验' },
  { to: '/teacher/exams', label: '考试' },
  { to: gradebookTarget.value, label: '成绩簿', keys: ['/teacher/courses/', '/teacher/grades'] },
])
const academicLinks = [
  { to: '/teacher/offerings', label: '教学班' },
  { to: '/teacher/classes', label: '班级与学员' },
  { to: '/teacher/accounts', label: '账号与名单' },
  { to: '/teacher/grades', label: '成绩统计' },
  { to: '/teacher/practice/leaderboard', label: '练习排行榜' },
  { to: '/teacher/environments', label: '运行环境' },
]
const taskLinks = [
  { to: { path: '/teacher/assignments', query: { create: '1' } }, label: '布置作业', hint: '为当前教学班布置作业' },
  { to: { path: '/teacher/experiments', query: { create: '1' } }, label: '新建实验模板', hint: '新建 Notebook 实验模板' },
  { to: { path: '/teacher/experiments', query: { arrange: '1', offering_id: context.state.offeringId || undefined } }, label: '安排实验', hint: '将已有版本安排到教学班' },
  { to: { path: '/teacher/exams', query: { create: '1' } }, label: '创建考试', hint: '创建新的考试' },
  { to: { path: '/teacher/offerings', query: { from: 'shared' } }, label: '从共享任务复制', hint: '复用已有任务内容' },
]
const academicMenuRef = ref(null)
const taskMenuRef = ref(null)
const userMenuRef = ref(null)

const flatResults = computed(() => {
  if (!searchResults.value) return []
  const entries = Object.entries(searchResults.value).flatMap(([group, items]) =>
    (Array.isArray(items) ? items : []).map(item => ({ ...item, group })),
  )
  return entries
})
const groupLabels = { courses: '课程', assignments: '作业', exams: '考试', students: '学生', experiments: '实验', tasks: '任务', submissions: '提交' }

function isActive(link) {
  if (link.label === '工作台') {
    return route.path === '/teacher' || route.path.startsWith('/account/') || ['TeacherNotifications', 'TeacherSettings'].includes(route.name)
  }
  if (link.label === '课程') return route.path.startsWith('/teacher/courses') && route.query.tab !== 'grades'
  if (link.label === '成绩簿') {
    return route.path === '/teacher/grades' || (route.path.startsWith('/teacher/courses/') && route.query.tab === 'grades')
  }
  if (link.exact) return route.path === link.to
  const target = typeof link.to === 'string' ? link.to : link.to.path
  if (link.keys) return link.keys.some(key => route.path.startsWith(key))
  if (target === '/teacher') return route.path === target
  return route.path === target || route.path.startsWith(`${target}/`)
}

function toggleMenu(name) {
  if (name === 'task') {
    openMenu.value = openMenu.value === 'task' ? '' : 'task'
    return
  }
  openMenu.value = openMenu.value === name ? '' : name
  if (openMenu.value) nextTick(() => {
    const target = name === 'task' ? taskMenuRef.value : name === 'academic' ? academicMenuRef.value : userMenuRef.value
    target?.querySelector('a, button')?.focus()
  })
}

function openTaskMenuFromPage(event) {
  const rect = event?.detail?.trigger?.getBoundingClientRect?.()
  taskTrigger.value = event?.detail?.trigger || null
  if (rect) {
    taskMenuPos.top = `${Math.max(8, Math.min(window.innerHeight - 260, rect.bottom + 6))}px`
    taskMenuPos.right = `${Math.max(12, window.innerWidth - rect.right)}px`
  } else {
    taskMenuPos.top = '112px'
    taskMenuPos.right = '52px'
  }
  openMenu.value = 'task'
  window.dispatchEvent(new CustomEvent('teacher:task-menu-state', { detail: { open: true } }))
  nextTick(() => taskMenuRef.value?.querySelector('button')?.focus())
}

function onExternalSearch() {
  openSearch()
}

function closeMenu({ restore = false } = {}) {
  const previous = openMenu.value
  openMenu.value = ''
  if (previous === 'task') window.dispatchEvent(new CustomEvent('teacher:task-menu-state', { detail: { open: false } }))
  if (restore && previous) {
    nextTick(() => {
      if (previous === 'task') taskTrigger.value?.focus?.()
      else root.value?.querySelector(`[data-menu-trigger="${previous}"]`)?.focus()
    })
  }
}

function onMenuKeydown(event) {
  const menu = event.currentTarget
  const entries = [...(menu?.querySelectorAll('a:not([aria-disabled="true"]), button:not(:disabled)') || [])]
  const index = entries.indexOf(document.activeElement)
  if (event.key === 'Escape') {
    event.preventDefault()
    event.stopPropagation()
    closeMenu({ restore: true })
  } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault()
    if (!entries.length) return
    const delta = event.key === 'ArrowDown' ? 1 : -1
    entries[(index + delta + entries.length) % entries.length]?.focus()
  } else if (event.key === 'Home' || event.key === 'End') {
    event.preventDefault()
    entries[event.key === 'Home' ? 0 : entries.length - 1]?.focus()
  } else if (event.key === 'Tab') {
    closeMenu()
  }
}

function navigateFromMenu(to) {
  closeMenu()
  requestTeacherNavigation(() => router.push(to), { actionLabel: '切换页面' })
}

function onDocumentPointer(event) {
  if (root.value && !root.value.contains(event.target) && !event.target.closest?.('.ta-search-panel')) {
    closeMenu()
    if (searchOpen.value) closeSearch()
  }
}

function onGlobalKey(event) {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
    event.preventDefault()
    openSearch()
  } else if (event.key === 'Escape') {
    if (openMenu.value) closeMenu({ restore: true })
    else if (searchOpen.value) closeSearch({ restore: true })
  }
}

async function openSearch() {
  closeMenu()
  searchOpen.value = true
  await nextTick()
  searchInput.value?.focus()
}

function clearSearchTimer() {
  window.clearTimeout(timer)
  timer = null
  controller?.abort()
  controller = null
}

function resetResults() {
  searchResults.value = null
  activeResult.value = -1
  searchError.value = false
  searchLoading.value = false
}

function closeSearch({ restore = false } = {}) {
  clearSearchTimer()
  resetResults()
  searchOpen.value = false
  if (restore) nextTick(() => searchButton.value?.focus())
}

function scheduleSearch() {
  clearSearchTimer()
  resetResults()
  if (composing || searchText.value.trim().length < 2) return
  searchOpen.value = true
  searchLoading.value = true
  timer = window.setTimeout(runSearch, 250)
}

async function runSearch() {
  const q = searchText.value.trim()
  if (composing || q.length < 2) return
  clearSearchTimer()
  const current = new AbortController()
  controller = current
  searchLoading.value = true
  searchError.value = false
  try {
    const { data } = await searchAPI.global(q, { signal: current.signal })
    if (controller !== current) return
    searchResults.value = data || {}
    searchOpen.value = true
    activeResult.value = flatResults.value.length ? 0 : -1
  } catch (error) {
    if (controller === current && error?.code !== 'ERR_CANCELED') searchError.value = true
  } finally {
    if (controller === current) {
      searchLoading.value = false
      controller = null
    }
  }
}

function onSearchKeydown(event) {
  if (event.isComposing || composing) return
  const items = flatResults.value
  if (event.key === 'ArrowDown' && items.length) {
    event.preventDefault()
    activeResult.value = (activeResult.value + 1 + items.length) % items.length
    nextTick(() => searchPanel.value?.querySelector('.is-active')?.scrollIntoView({ block: 'nearest' }))
  } else if (event.key === 'ArrowUp' && items.length) {
    event.preventDefault()
    activeResult.value = (activeResult.value - 1 + items.length) % items.length
    nextTick(() => searchPanel.value?.querySelector('.is-active')?.scrollIntoView({ block: 'nearest' }))
  } else if (event.key === 'Enter' && items.length) {
    event.preventDefault()
    const item = items[activeResult.value] || items[0]
    openResult(item)
  } else if (event.key === 'Escape') {
    event.preventDefault()
    closeSearch({ restore: true })
  } else if (event.key === 'Tab') {
    closeSearch()
  }
}

function openResult(item) {
  if (!item?.route || typeof item.route !== 'string' || !item.route.startsWith('/teacher')) return
  closeSearch({ restore: true })
  requestTeacherNavigation(() => router.push(item.route), { actionLabel: '打开搜索结果' })
}

async function loadUnread() {
  try {
    const { data } = await notificationsAPI.list({ page_size: 1 })
    unread.value = Number(data?.unread_count || 0)
  } catch { /* badge is optional; notification page surfaces its own error */ }
}

function logout() {
  closeMenu()
  requestTeacherNavigation(async () => {
    await auth.logout()
    resetTeacherContext()
    clearDraftSources()
    await router.replace('/login')
  }, { actionLabel: '退出登录' })
}

function onVisibility() {
  if (document.visibilityState === 'visible') loadUnread()
}
function onUnreadSync(event) {
  if (Number.isFinite(Number(event?.detail?.count))) unread.value = Math.max(0, Number(event.detail.count))
}

watch(() => route.fullPath, () => {
  closeMenu()
})

onMounted(() => {
  document.addEventListener('pointerdown', onDocumentPointer)
  document.addEventListener('keydown', onGlobalKey)
  document.addEventListener('visibilitychange', onVisibility)
  window.addEventListener('teacher:open-task-menu', openTaskMenuFromPage)
  window.addEventListener('teacher:open-search', onExternalSearch)
  window.addEventListener('teacher:notifications-unread', onUnreadSync)
  loadUnread()
  unreadTimer = window.setInterval(() => { if (document.visibilityState === 'visible') loadUnread() }, 60000)
})
onBeforeUnmount(() => {
  clearSearchTimer()
  window.clearInterval(unreadTimer)
  document.removeEventListener('pointerdown', onDocumentPointer)
  document.removeEventListener('keydown', onGlobalKey)
  document.removeEventListener('visibilitychange', onVisibility)
  window.removeEventListener('teacher:open-task-menu', openTaskMenuFromPage)
  window.removeEventListener('teacher:open-search', onExternalSearch)
  window.removeEventListener('teacher:notifications-unread', onUnreadSync)
})
</script>

<template>
  <header ref="root" class="ta-topbar">
    <button type="button" class="ta-icon-btn ta-mobile-nav-btn" style="display:none" aria-label="打开导航目录" @click="$emit('toggle-nav')">
      <AppIcon name="drag" :size="22" />
    </button>
    <RouterLink to="/teacher" class="ta-brand" aria-label="人工智能基础实验平台 · 教师工作台">
      <span class="ta-brand-mark" aria-hidden="true">D</span>
      <span class="ta-brand-name">人工智能基础实验平台</span>
    </RouterLink>
    <nav class="ta-primary-nav" aria-label="教师主导航">
      <template v-for="link in primaryLinks" :key="link.label">
        <RouterLink :to="link.to" class="ta-nav-link" active-class="" exact-active-class="" :class="{ 'is-active': isActive(link) }" :aria-current="isActive(link) ? 'page' : undefined">{{ link.label }}</RouterLink>
      </template>
      <div class="ta-anchor">
        <button type="button" class="ta-nav-trigger" :class="{ 'is-active': openMenu === 'academic' }" data-menu-trigger="academic" aria-haspopup="menu" :aria-expanded="openMenu === 'academic'" @click="toggleMenu('academic')">
          教务管理 <AppIcon name="chevron-down" :size="15" />
        </button>
        <div v-if="openMenu === 'academic'" ref="academicMenuRef" class="ta-menu" role="menu" aria-label="教务管理" @keydown="onMenuKeydown">
          <button v-for="item in academicLinks" :key="item.to" type="button" role="menuitem" class="ta-menu-item" @click="navigateFromMenu(item.to)">{{ item.label }}</button>
        </div>
      </div>
    </nav>
    <span class="ta-top-spacer"></span>
    <div class="ta-top-tools">
      <button ref="searchButton" type="button" class="ta-icon-btn" aria-label="全局搜索" title="搜索（Ctrl K）" @click="openSearch"><AppIcon name="search" :size="21" /></button>
      <button type="button" class="ta-icon-btn ta-notify-btn" aria-label="通知中心" title="通知中心" @click="navigateFromMenu('/teacher/notifications')">
        <AppIcon name="notification" :size="21" />
        <span v-if="unread > 0" class="ta-badge-dot" aria-hidden="true">{{ unread > 99 ? '99+' : unread }}</span>
        <span v-if="unread > 0" class="sr-only">未读 {{ unread }} 条</span>
      </button>
      <span class="ta-top-divider" aria-hidden="true"></span>
      <div class="ta-anchor">
        <button class="ta-user-btn" type="button" data-menu-trigger="user" aria-haspopup="menu" :aria-expanded="openMenu === 'user'" @click="toggleMenu('user')">
          {{ displayName }} <AppIcon name="chevron-down" :size="16" class="ta-user-caret" />
        </button>
        <div v-if="openMenu === 'user'" ref="userMenuRef" class="ta-menu" role="menu" aria-label="账号菜单" @keydown="onMenuKeydown">
          <div class="ta-user-menu-head"><strong>{{ displayName }}</strong><span>{{ roleLabel }} · {{ auth.user?.username || '' }}</span></div>
          <button type="button" role="menuitem" class="ta-menu-item" @click="navigateFromMenu('/account/profile')">个人资料</button>
          <button type="button" role="menuitem" class="ta-menu-item" @click="navigateFromMenu({ path: '/account/profile', query: { tab: 'security' } })">账号安全</button>
          <button type="button" role="menuitem" class="ta-menu-item" @click="navigateFromMenu('/teacher/settings')">教师设置</button>
          <div class="ta-menu-sep" role="separator"></div>
          <button type="button" role="menuitem" class="ta-menu-item" @click="logout">退出登录</button>
        </div>
      </div>
      <div v-if="openMenu === 'task'" class="ta-anchor" :style="{ position: 'fixed', right: taskMenuPos.right, top: taskMenuPos.top, zIndex: 80 }">
        <div id="teacher-task-menu" ref="taskMenuRef" class="ta-menu is-wide" style="position:absolute;top:0;right:0" role="menu" aria-label="布置任务" @keydown="onMenuKeydown">
          <button v-for="item in taskLinks" :key="item.label" type="button" role="menuitem" class="ta-menu-item" @click="navigateFromMenu(item.to)">
            <span>{{ item.label }}<small>{{ item.hint }}</small></span>
          </button>
        </div>
      </div>
    </div>
    <section v-if="searchOpen" ref="searchPanel" class="ta-search-panel" role="dialog" aria-label="全局搜索">
      <label class="ta-search-input">
        <AppIcon name="search" :size="19" />
        <input ref="searchInput" v-model="searchText" type="text" role="combobox" aria-label="搜索课程、任务和学生" aria-controls="ta-search-results" :aria-expanded="flatResults.length > 0" aria-autocomplete="list" placeholder="搜索课程、任务或学生（至少 2 个字）" autocomplete="off"
          @input="scheduleSearch" @compositionstart="composing = true; clearSearchTimer()" @compositionend="composing = false; scheduleSearch()" @keydown="onSearchKeydown" />
        <button type="button" class="ta-icon-button" aria-label="关闭搜索" @click="closeSearch({ restore: true })"><AppIcon name="close" :size="17" /></button>
      </label>
      <div id="ta-search-results" class="ta-search-results" role="listbox" aria-label="搜索结果">
        <p v-if="searchLoading" class="ta-help" role="status" style="padding:12px 8px">正在搜索…</p>
        <div v-else-if="searchError" class="ta-empty" style="min-height:130px"><strong>搜索暂时失败</strong><button type="button" class="ta-btn ta-btn-sm" @click="runSearch">重试</button></div>
        <p v-else-if="searchText.trim().length >= 2 && searchResults && !flatResults.length" class="ta-help" style="padding:16px 8px">没有匹配的课程、任务或学生。</p>
        <p v-else-if="searchText.trim().length < 2" class="ta-help" style="padding:12px 8px">输入至少 2 个字开始搜索，↑↓ 选择，Enter 打开，Esc 关闭。</p>
        <template v-for="(item, index) in flatResults" :key="`${item.group}-${item.id || index}`">
          <div v-if="index === 0 || flatResults[index - 1].group !== item.group" class="ta-search-group">{{ groupLabels[item.group] || item.group }}</div>
          <button type="button" role="option" class="ta-search-result" :class="{ 'is-active': activeResult === index }" :aria-selected="activeResult === index" @mouseenter="activeResult = index" @click="openResult(item)">
            <strong>{{ item.title || item.name || item.label }}</strong><small>{{ item.subtitle || item.meta || '' }}</small>
          </button>
        </template>
      </div>
    </section>
  </header>
</template>
