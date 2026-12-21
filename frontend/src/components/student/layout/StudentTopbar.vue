<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppIcon from '../../ui/AppIcon.vue'
import WsBrand from '../../workspace/WsBrand.vue'
import WsGlobalSearch from '../../workspace/WsGlobalSearch.vue'
import { registerFloatingMenu, unregisterFloatingMenu } from '../../workspace/overlayStack.js'
import { useAuthStore } from '../../../stores/auth.js'
import { resetStudentContext } from '../../../stores/studentContext.js'
import { clearDraftSources, requestNavigation } from '../../../composables/useLeaveGuard.js'
import { notificationsAPI } from '../../../api/notifications.js'
import {
  STUDENT_FEEDBACK_LINK,
  STUDENT_PRACTICE_LINKS,
  STUDENT_PRIMARY_LINKS,
  STUDENT_UNREAD_EVENT,
  WS_UNREAD_EVENT,
  isStudentNavActive,
  isStudentPracticeLinkActive,
  resolveStudentMobileTitle,
} from './studentNavigation.js'

const props = defineProps({
  navOpen: { type: Boolean, default: false },
  mobileTitle: { type: String, default: '' },
})
const emit = defineEmits(['toggle-nav', 'close-nav'])

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()

const root = ref(null)
const openMenu = ref('')
const practiceMenuRef = ref(null)
const userMenuRef = ref(null)
const searchOpen = ref(false)
const unread = ref(0)

let unreadTimer = null
let unreadSeq = 0

const displayName = computed(() => auth.user?.nickname || auth.user?.real_name || auth.user?.username || '同学')
const accountMeta = computed(() => {
  const idText = auth.user?.student_no || auth.user?.username || ''
  return idText ? `学生 · ${idText}` : '学生'
})
const resolvedMobileTitle = computed(() => resolveStudentMobileTitle(route, props.mobileTitle))
const practiceActive = computed(() => isStudentNavActive('practice', route))
const feedbackActive = computed(() => isStudentNavActive('feedback', route))

function closeMenu({ restore = false } = {}) {
  const previous = openMenu.value
  if (!previous) return
  openMenu.value = ''
  unregisterFloatingMenu(closeMenu)
  if (restore) {
    nextTick(() => root.value?.querySelector(`[data-menu-trigger="${previous}"]`)?.focus?.())
  }
}

function toggleMenu(name, fromEnd = false) {
  emit('close-nav')
  searchOpen.value = false
  if (openMenu.value === name) {
    closeMenu({ restore: true })
    return
  }
  registerFloatingMenu(closeMenu)
  openMenu.value = name
  nextTick(() => {
    const container = name === 'practice' ? practiceMenuRef.value : userMenuRef.value
    const items = [...(container?.querySelectorAll('a, button:not(:disabled)') || [])]
    if (items.length) items[fromEnd ? items.length - 1 : 0]?.focus?.()
  })
}

function onTriggerKey(name, event) {
  if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault()
    if (openMenu.value !== name) toggleMenu(name, event.key === 'ArrowUp')
  } else if (event.key === 'Escape' && openMenu.value === name) {
    event.preventDefault()
    closeMenu({ restore: true })
  }
}

function onMenuKeydown(event) {
  const entries = [...(event.currentTarget?.querySelectorAll('a, button:not(:disabled)') || [])]
  const index = entries.indexOf(document.activeElement)
  if (event.key === 'Escape') {
    event.preventDefault()
    event.stopPropagation()
    closeMenu({ restore: true })
  } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault()
    if (!entries.length) return
    entries[(index + (event.key === 'ArrowDown' ? 1 : -1) + entries.length) % entries.length]?.focus?.()
  } else if (event.key === 'Home' || event.key === 'End') {
    event.preventDefault()
    entries[event.key === 'Home' ? 0 : entries.length - 1]?.focus?.()
  } else if (event.key === 'Tab') {
    closeMenu({ restore: false })
  }
}

function onDocumentPointer(event) {
  if (openMenu.value && root.value && !root.value.contains(event.target)) {
    closeMenu({ restore: false })
  }
}

function navigateTo(to) {
  closeMenu({ restore: false })
  emit('close-nav')
  requestNavigation(() => router.push(to), { actionLabel: '切换页面' })
}

function openSearch() {
  closeMenu({ restore: false })
  emit('close-nav')
  searchOpen.value = true
}

function logout() {
  closeMenu({ restore: false })
  requestNavigation(async () => {
    await auth.logout()
    resetStudentContext()
    clearDraftSources()
    unread.value = 0
    await router.replace('/login')
  }, { actionLabel: '退出登录' })
}

async function loadUnread() {
  if (!auth.isStudent) {
    unread.value = 0
    return
  }
  const ticket = ++unreadSeq
  const expectedUserId = auth.user?.id ?? null
  try {
    const { data } = await notificationsAPI.list({ page_size: 1 })
    if (ticket !== unreadSeq || (auth.user?.id ?? null) !== expectedUserId) return
    unread.value = Math.max(0, Number(data?.unread_count || 0))
  } catch { /* notification badge is best-effort */ }
}

function onUnreadSync(event) {
  const value = Number(event?.detail?.count)
  if (Number.isFinite(value)) unread.value = Math.max(0, value)
}

function onVisibility() {
  if (document.visibilityState === 'visible') loadUnread()
}

function onExternalSearch() {
  openSearch()
}

watch(() => route.fullPath, (next, prev) => {
  closeMenu({ restore: false })
  if (prev?.startsWith('/student/notifications') && !next?.startsWith('/student/notifications')) {
    loadUnread()
  }
})

watch(() => [auth.user?.id ?? null, auth.role], () => {
  unreadSeq += 1
  unread.value = 0
  closeMenu({ restore: false })
  searchOpen.value = false
  if (auth.isStudent) loadUnread()
})

onMounted(() => {
  document.addEventListener('pointerdown', onDocumentPointer, true)
  document.addEventListener('visibilitychange', onVisibility)
  window.addEventListener(STUDENT_UNREAD_EVENT, onUnreadSync)
  window.addEventListener(WS_UNREAD_EVENT, onUnreadSync)
  window.addEventListener('student:open-search', onExternalSearch)
  loadUnread()
  unreadTimer = window.setInterval(() => {
    if (document.visibilityState === 'visible') loadUnread()
  }, 60000)
})

onBeforeUnmount(() => {
  closeMenu({ restore: false })
  if (unreadTimer) window.clearInterval(unreadTimer)
  document.removeEventListener('pointerdown', onDocumentPointer, true)
  document.removeEventListener('visibilitychange', onVisibility)
  window.removeEventListener(STUDENT_UNREAD_EVENT, onUnreadSync)
  window.removeEventListener(WS_UNREAD_EVENT, onUnreadSync)
  window.removeEventListener('student:open-search', onExternalSearch)
})

defineExpose({ openSearch })
</script>

<template>
  <header ref="root" class="ws-topbar">
    <button
      type="button"
      class="ws-icon-btn ws-mobile-nav-btn"
      aria-label="打开导航目录"
      :aria-expanded="navOpen"
      @click="closeMenu(); emit('toggle-nav')"
    >
      <AppIcon name="drag" :size="21" aria-hidden="true" />
    </button>
    <span class="ws-mobile-title">{{ resolvedMobileTitle }}</span>
    <WsBrand to="/student" aria-label="人工智能基础实验平台 · 学习首页" />

    <nav class="ws-primary-nav" aria-label="学生主导航">
      <RouterLink
        v-for="link in STUDENT_PRIMARY_LINKS"
        :key="link.key"
        :to="link.to"
        class="ws-nav-link"
        active-class=""
        exact-active-class=""
        :class="{ 'is-active': isStudentNavActive(link.key, route) }"
        :aria-current="isStudentNavActive(link.key, route) ? 'page' : undefined"
      >
        {{ link.label }}
      </RouterLink>

      <div class="ws-anchor">
        <button
          type="button"
          class="ws-nav-trigger"
          :class="{ 'is-active': practiceActive || openMenu === 'practice' }"
          :aria-current="practiceActive ? 'page' : undefined"
          data-menu-trigger="practice"
          aria-haspopup="menu"
          :aria-expanded="openMenu === 'practice'"
          @click="toggleMenu('practice')"
          @keydown="onTriggerKey('practice', $event)"
        >
          自主练习 <AppIcon name="chevron-down" :size="15" aria-hidden="true" />
        </button>
        <div
          v-if="openMenu === 'practice'"
          ref="practiceMenuRef"
          class="ws-menu is-left"
          role="menu"
          aria-label="自主练习"
          @keydown="onMenuKeydown"
        >
          <button
            v-for="item in STUDENT_PRACTICE_LINKS"
            :key="item.to"
            type="button"
            role="menuitem"
            class="ws-menu-item"
            :class="{ 'is-selected': isStudentPracticeLinkActive(item, route) }"
            @click="navigateTo(item.to)"
          >
            <span>{{ item.label }}</span>
            <AppIcon v-if="isStudentPracticeLinkActive(item, route)" name="check" :size="16" aria-hidden="true" />
          </button>
        </div>
      </div>

      <RouterLink
        :to="STUDENT_FEEDBACK_LINK.to"
        class="ws-nav-link"
        active-class=""
        exact-active-class=""
        :class="{ 'is-active': feedbackActive }"
        :aria-current="feedbackActive ? 'page' : undefined"
      >
        {{ STUDENT_FEEDBACK_LINK.label }}
      </RouterLink>
    </nav>

    <span class="ws-top-spacer"></span>

    <div class="ws-top-tools">
      <button
        type="button"
        class="ws-icon-btn ws-top-search-btn is-student-search"
        aria-label="搜索学习内容"
        title="搜索（Ctrl K）"
        @click="openSearch"
      >
        <AppIcon name="search" :size="20" aria-hidden="true" />
      </button>

      <button
        type="button"
        class="ws-icon-btn ws-notify-btn"
        aria-label="通知中心"
        title="通知中心"
        @click="navigateTo('/student/notifications')"
      >
        <AppIcon name="notification" :size="20" aria-hidden="true" />
        <span v-if="unread > 0" class="ws-badge-dot" aria-hidden="true">{{ unread > 99 ? '99+' : unread }}</span>
        <span v-if="unread > 0" class="ws-sr-only">未读通知 {{ unread }} 条</span>
      </button>

      <span class="ws-top-divider" aria-hidden="true"></span>

      <div class="ws-anchor">
        <button
          type="button"
          class="ws-user-btn"
          data-menu-trigger="user"
          aria-haspopup="menu"
          :aria-expanded="openMenu === 'user'"
          @click="toggleMenu('user')"
          @keydown="onTriggerKey('user', $event)"
        >
          <span class="ws-user-name">{{ displayName }}</span>
          <AppIcon name="chevron-down" :size="15" class="ws-user-caret" aria-hidden="true" />
        </button>
        <div
          v-if="openMenu === 'user'"
          ref="userMenuRef"
          class="ws-menu"
          role="menu"
          aria-label="账号菜单"
          @keydown="onMenuKeydown"
        >
          <div class="ws-user-menu-head">
            <strong>{{ displayName }}</strong>
            <span>{{ accountMeta }}</span>
          </div>
          <button type="button" role="menuitem" class="ws-menu-item" @click="navigateTo('/account/profile')">个人资料</button>
          <button type="button" role="menuitem" class="ws-menu-item" @click="navigateTo({ path: '/account/profile', query: { tab: 'security' } })">账号安全</button>
          <div class="ws-menu-sep" role="separator"></div>
          <button type="button" role="menuitem" class="ws-menu-item" @click="logout">退出登录</button>
        </div>
      </div>
    </div>

    <WsGlobalSearch
      v-model="searchOpen"
      title="搜索学习内容"
      placeholder="搜索课程、作业、考试或提交记录（至少 2 个字）"
      :allowed-prefixes="['/student', '/account']"
      :action-labels="{
        courses: '进入课程',
        assignments: '查看作业',
        exams: '查看安排',
        experiments: '查看实验',
        submissions: '查看提交',
      }"
    />
  </header>
</template>
