<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppIcon from '../../ui/AppIcon.vue'
import { useAuthStore } from '../../../stores/auth.js'
import { useAdminContext } from '../../../stores/adminContext.js'
import { requestNavigation } from '../../../composables/useLeaveGuard.js'
import {
  ADMIN_MODULE_LABELS,
  ADMIN_MODULE_SWITCHER,
  ADMIN_SIDEBAR_GROUPS,
  isAdminItemActive,
  resolveAdminModule,
} from './adminNavigation.js'

const props = defineProps({
  navOpen: { type: Boolean, default: false },
  mode: { type: String, default: '' },
})
const emit = defineEmits(['dismiss', 'open-search'])

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const context = useAdminContext()

const switcherOpen = ref(false)
const switcherBtn = ref(null)
const switcherMenu = ref(null)

const activeModule = computed(() => resolveAdminModule(route, props.mode))
const activeLabel = computed(() => ADMIN_MODULE_LABELS[activeModule.value] || '管理概览')
const groups = computed(() => ADMIN_SIDEBAR_GROUPS[activeModule.value] || ADMIN_SIDEBAR_GROUPS.overview)
const mobilePrimaryModules = computed(() => ADMIN_MODULE_SWITCHER.filter(m => m.key !== 'account'))
const currentTermName = computed(() => context.currentTermName.value)

function toggleSwitcher() {
  switcherOpen.value = !switcherOpen.value
  if (switcherOpen.value) {
    nextTick(() => {
      const target = switcherMenu.value?.querySelector('.is-selected')
        || switcherMenu.value?.querySelector('button')
      target?.focus?.()
    })
  }
}

function closeSwitcher({ restore = false } = {}) {
  if (!switcherOpen.value) return
  switcherOpen.value = false
  if (restore) nextTick(() => switcherBtn.value?.focus?.())
}

function onSwitcherKey(event) {
  const items = [...(switcherMenu.value?.querySelectorAll('button:not(:disabled)') || [])]
  const index = items.indexOf(document.activeElement)
  if (event.key === 'Escape') {
    event.preventDefault()
    event.stopPropagation()
    closeSwitcher({ restore: true })
  } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault()
    if (!items.length) return
    items[(index + (event.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length]?.focus?.()
  } else if (event.key === 'Home' || event.key === 'End') {
    event.preventDefault()
    items[event.key === 'Home' ? 0 : items.length - 1]?.focus?.()
  } else if (event.key === 'Tab') {
    closeSwitcher({ restore: false })
  }
}

function navigateTo(to) {
  closeSwitcher({ restore: false })
  emit('dismiss')
  requestNavigation(() => router.push(to), { actionLabel: '切换页面' })
}

function onOutside(event) {
  if (switcherOpen.value && !switcherBtn.value?.contains(event.target) && !switcherMenu.value?.contains(event.target)) {
    closeSwitcher({ restore: false })
  }
}

function ensureLoaded() {
  if (activeModule.value === 'overview' && auth.isAdmin) {
    context.load({ userId: auth.user?.id })
  }
}

watch(() => route.fullPath, () => closeSwitcher({ restore: false }))
watch(() => [activeModule.value, auth.user?.id ?? null], ensureLoaded)

onMounted(() => {
  ensureLoaded()
  document.addEventListener('pointerdown', onOutside, true)
})

onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', onOutside, true)
})
</script>

<template>
  <aside class="ws-sidebar" aria-label="管理员目录导航">
    <nav v-if="navOpen" class="ws-mobile-nav-group" aria-label="管理员主导航">
      <div class="ws-mobile-nav-grid">
        <RouterLink
          v-for="mod in mobilePrimaryModules"
          :key="mod.key"
          :to="mod.to"
          class="ws-side-link"
          active-class=""
          exact-active-class=""
          :class="{ 'is-active': activeModule === mod.key }"
          :aria-current="activeModule === mod.key ? 'page' : undefined"
          @click="emit('dismiss')"
        >
          {{ mod.label }}
        </RouterLink>
        <RouterLink
          to="/account/profile"
          class="ws-side-link"
          active-class=""
          exact-active-class=""
          :class="{ 'is-active': activeModule === 'account' }"
          @click="emit('dismiss')"
        >
          个人中心
        </RouterLink>
      </div>
    </nav>

    <slot v-if="$slots.default" :dismiss="() => emit('dismiss')" />

    <template v-else>
      <div class="ws-side-switcher-wrap">
        <button
          ref="switcherBtn"
          type="button"
          class="ws-side-switcher"
          aria-haspopup="menu"
          :aria-expanded="switcherOpen"
          @click="toggleSwitcher"
        >
          <span class="ws-side-switcher-label">{{ activeLabel }}</span>
          <AppIcon name="chevron-down" :size="16" aria-hidden="true" />
        </button>
        <div
          v-if="switcherOpen"
          ref="switcherMenu"
          class="ws-menu ws-side-menu-inline"
          role="menu"
          aria-label="切换管理模块"
          @keydown="onSwitcherKey"
        >
          <template v-for="mod in ADMIN_MODULE_SWITCHER" :key="mod.key">
            <div v-if="mod.dividerBefore" class="ws-menu-sep" role="separator"></div>
            <button
              type="button"
              role="menuitem"
              class="ws-menu-item"
              :class="{ 'is-selected': activeModule === mod.key }"
              @click="navigateTo(mod.to)"
            >
              <span>{{ mod.label }}</span>
              <AppIcon v-if="activeModule === mod.key" name="check" :size="15" aria-hidden="true" />
            </button>
          </template>
        </div>
      </div>

      <template v-for="group in groups" :key="group.label">
        <div class="ws-side-heading-row">
          <p class="ws-side-heading">{{ group.label }}</p>
        </div>
        <nav class="ws-side-links" :aria-label="group.label">
          <button
            v-for="item in group.items"
            :key="item.key"
            type="button"
            class="ws-side-link"
            :class="{ 'is-active': isAdminItemActive(item, route) }"
            :aria-current="isAdminItemActive(item, route) ? 'page' : undefined"
            @click="navigateTo(item.to)"
          >
            {{ item.label }}
          </button>
        </nav>
      </template>

      <template v-if="activeModule === 'overview'">
        <div class="ws-side-rule"></div>
        <div class="ws-side-heading-row" style="margin-top:0">
          <p class="ws-side-heading is-strong">当前学期</p>
        </div>
        <p v-if="currentTermName" class="ws-side-note" style="color:var(--ws-ink);font-size:13px">{{ currentTermName }}</p>
        <p v-else-if="context.state.loading" class="ws-side-note">正在读取学期…</p>
        <p v-else-if="context.state.failed" class="ws-side-note">
          读取失败。<button type="button" class="ws-link" @click="context.load({ force: true })">重试</button>
        </p>
        <p v-else class="ws-side-note">暂未配置活跃学期</p>
      </template>

      <template v-else-if="activeModule === 'submissions'">
        <div class="ws-side-rule"></div>
        <div class="ws-side-heading-row" style="margin-top:0">
          <p class="ws-side-heading is-strong">自主练习</p>
        </div>
        <RouterLink to="/admin/practice/appeals" class="ws-side-action is-primary" @click="emit('dismiss')">
          前往练习复核 <AppIcon name="arrow-right" :size="14" aria-hidden="true" />
        </RouterLink>
      </template>

      <template v-else-if="activeModule === 'account'">
        <div class="ws-side-rule"></div>
        <RouterLink to="/admin" class="ws-side-link" @click="emit('dismiss')">返回管理概览</RouterLink>
      </template>
    </template>
  </aside>
</template>
