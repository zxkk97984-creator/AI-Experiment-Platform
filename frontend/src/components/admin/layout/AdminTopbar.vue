<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppIcon from '../../ui/AppIcon.vue'
import WsBrand from '../../workspace/WsBrand.vue'
import WsGlobalSearch from '../../workspace/WsGlobalSearch.vue'
import { registerFloatingMenu, unregisterFloatingMenu } from '../../workspace/overlayStack.js'
import { useAuthStore } from '../../../stores/auth.js'
import { resetAdminContext } from '../../../stores/adminContext.js'
import { clearDraftSources, requestNavigation } from '../../../composables/useLeaveGuard.js'
import {
  ADMIN_PRACTICE_DROPDOWN,
  ADMIN_PRIMARY_LINKS,
  ADMIN_SYSTEM_DROPDOWN,
  isAdminItemActive,
  resolveAdminMobileTitle,
  resolveAdminModule,
} from './adminNavigation.js'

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
const systemMenuRef = ref(null)
const userMenuRef = ref(null)
const searchOpen = ref(false)

const displayName = computed(() => auth.user?.nickname || auth.user?.real_name || auth.user?.username || '管理员')
const accountMeta = computed(() => {
  const username = auth.user?.username || ''
  return username ? `管理员 · ${username}` : '管理员'
})
const activeModule = computed(() => resolveAdminModule(route))
const resolvedMobileTitle = computed(() => resolveAdminMobileTitle(route, props.mobileTitle))

function closeMenu({ restore = false } = {}) {
  const previous = openMenu.value
  if (!previous) return
  openMenu.value = ''
  unregisterFloatingMenu(closeMenu)
  if (restore) {
    nextTick(() => root.value?.querySelector(`[data-menu-trigger="${previous}"]`)?.focus?.())
  }
}

function menuElement(name) {
  if (name === 'practice') return practiceMenuRef.value
  if (name === 'system') return systemMenuRef.value
  if (name === 'user') return userMenuRef.value
  return null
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
    const items = [...(menuElement(name)?.querySelectorAll('a, button:not(:disabled)') || [])]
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
    resetAdminContext()
    clearDraftSources()
    await router.replace('/login')
  }, { actionLabel: '退出登录' })
}

function onExternalSearch() {
  openSearch()
}

watch(() => route.fullPath, () => {
  closeMenu({ restore: false })
})

watch(() => [auth.user?.id ?? null, auth.role], () => {
  closeMenu({ restore: false })
  searchOpen.value = false
})

onMounted(() => {
  document.addEventListener('pointerdown', onDocumentPointer, true)
  window.addEventListener('admin:open-search', onExternalSearch)
})

onBeforeUnmount(() => {
  closeMenu({ restore: false })
  document.removeEventListener('pointerdown', onDocumentPointer, true)
  window.removeEventListener('admin:open-search', onExternalSearch)
})

defineExpose({ openSearch })
</script>

<template>
  <header ref="root" class="ws-topbar">
    <button
      type="button"
      class="ws-icon-btn ws-mobile-nav-btn"
      aria-label="打开管理导航"
      :aria-expanded="navOpen"
      @click="closeMenu(); emit('toggle-nav')"
    >
      <AppIcon name="drag" :size="21" aria-hidden="true" />
    </button>
    <span class="ws-mobile-title">{{ resolvedMobileTitle }}</span>
    <WsBrand to="/admin" aria-label="人工智能基础实验平台 · 管理概览" />

    <nav class="ws-primary-nav" aria-label="管理员主导航">
      <RouterLink
        v-for="link in ADMIN_PRIMARY_LINKS"
        :key="link.key"
        :to="link.to"
        class="ws-nav-link"
        active-class=""
        exact-active-class=""
        :class="{ 'is-active': activeModule === link.key }"
        :aria-current="activeModule === link.key ? 'page' : undefined"
      >
        {{ link.label }}
      </RouterLink>

      <div class="ws-anchor">
        <button
          type="button"
          class="ws-nav-trigger"
          :class="{ 'is-active': activeModule === 'practice' || openMenu === 'practice' }"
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
          aria-label="自主练习管理"
          @keydown="onMenuKeydown"
        >
          <button
            v-for="item in ADMIN_PRACTICE_DROPDOWN"
            :key="item.key"
            type="button"
            role="menuitem"
            class="ws-menu-item"
            :class="{ 'is-selected': isAdminItemActive(item, route) }"
            @click="navigateTo(item.to)"
          >
            <span>{{ item.label }}</span>
            <AppIcon v-if="isAdminItemActive(item, route)" name="check" :size="16" aria-hidden="true" />
          </button>
        </div>
      </div>

      <div class="ws-anchor">
        <button
          type="button"
          class="ws-nav-trigger"
          :class="{ 'is-active': activeModule === 'system' || openMenu === 'system' }"
          data-menu-trigger="system"
          aria-haspopup="menu"
          :aria-expanded="openMenu === 'system'"
          @click="toggleMenu('system')"
          @keydown="onTriggerKey('system', $event)"
        >
          系统 <AppIcon name="chevron-down" :size="15" aria-hidden="true" />
        </button>
        <div
          v-if="openMenu === 'system'"
          ref="systemMenuRef"
          class="ws-menu is-right"
          role="menu"
          aria-label="系统管理"
          @keydown="onMenuKeydown"
        >
          <template v-for="item in ADMIN_SYSTEM_DROPDOWN" :key="item.key">
            <div v-if="item.dividerBefore" class="ws-menu-sep" role="separator"></div>
            <button
              type="button"
              role="menuitem"
              class="ws-menu-item"
              :class="{ 'is-selected': isAdminItemActive(item, route) }"
              @click="navigateTo(item.to)"
            >
              <span>{{ item.label }}</span>
              <AppIcon v-if="isAdminItemActive(item, route)" name="check" :size="16" aria-hidden="true" />
            </button>
          </template>
        </div>
      </div>
    </nav>

    <span class="ws-top-spacer"></span>

    <div class="ws-top-tools">
      <button
        type="button"
        class="ws-icon-btn ws-top-search-btn"
        aria-label="全局搜索"
        title="搜索（Ctrl K）"
        @click="openSearch"
      >
        <AppIcon name="search" :size="20" aria-hidden="true" />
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
          aria-label="管理员账号菜单"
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
      title="搜索平台内容"
      placeholder="搜索课程、作业、考试、学生或提交（至少 2 个字）"
      :allowed-prefixes="['/admin', '/account']"
    />
  </header>
</template>
