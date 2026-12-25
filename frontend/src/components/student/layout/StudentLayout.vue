<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import StudentTopbar from './StudentTopbar.vue'
import StudentSidebar from './StudentSidebar.vue'
import WsDialog from '../../workspace/WsDialog.vue'
import { hasOpenOverlayLayer } from '../../workspace/overlayStack.js'
import { useAuthStore } from '../../../stores/auth.js'
import { useAppStore } from '../../../stores/app.js'
import { resetStudentContext } from '../../../stores/studentContext.js'
import {
  clearDraftSources,
  hasDirtyDrafts,
  requestNavigation,
  useLeaveGuard,
} from '../../../composables/useLeaveGuard.js'
import { STUDENT_FULL_WIDTH_ROUTES } from './studentNavigation.js'

const props = defineProps({
  contentMode: { type: String, default: 'list' },
  hideSidebar: { type: Boolean, default: false },
  fullWidth: { type: Boolean, default: false },
  sidebarMode: { type: String, default: '' },
  mobileTitle: { type: String, default: '' },
})

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const app = useAppStore()
const topbarRef = ref(null)
const navOpen = ref(false)
const mobile = typeof window !== 'undefined' ? window.matchMedia?.('(max-width: 1120px)') : null

const {
  state: leaveState,
  cancelPendingLeave,
  discardAndLeave,
  saveDirtyAndLeave,
  canSavePending,
} = useLeaveGuard()

const hideDesktopSidebar = computed(() => props.hideSidebar || STUDENT_FULL_WIDTH_ROUTES.has(route.name))
const isFull = computed(() => props.fullWidth || hideDesktopSidebar.value || props.contentMode === 'workspace')
const canSave = computed(() => canSavePending())

function handleResize() {
  if (!mobile?.matches) closeNav(false)
}

function openNav() {
  navOpen.value = true
  nextTick(() => document.querySelector('.ws-sidebar a[href], .ws-sidebar button:not(:disabled)')?.focus?.())
}

function closeNav(restore = true) {
  if (!navOpen.value) return
  navOpen.value = false
  if (restore) nextTick(() => document.querySelector('.ws-mobile-nav-btn')?.focus?.())
}

function toggleNav() {
  if (navOpen.value) closeNav()
  else openNav()
}

function requestCloseLeave() {
  if (!leaveState.busy) cancelPendingLeave()
}

function beforeUnload(event) {
  if (!hasDirtyDrafts()) return
  event.preventDefault()
  event.returnValue = ''
}

function onShellLinkClick(event) {
  if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
  if (!hasDirtyDrafts()) return
  const link = event.target?.closest?.('.ws-topbar a[href], .ws-sidebar a[href]')
  if (!link || link.target === '_blank' || link.hasAttribute('download')) return
  const url = new URL(link.href, window.location.href)
  if (url.origin !== window.location.origin) return
  event.preventDefault()
  event.stopPropagation()
  requestNavigation(() => router.push(`${url.pathname}${url.search}${url.hash}`), { actionLabel: '切换页面' })
}

function onDocumentClick(event) {
  if (navOpen.value && !event.target?.closest?.('.ws-sidebar') && !event.target?.closest?.('.ws-topbar')) {
    closeNav()
  }
}

function onNavKeydown(event) {
  if (event.key !== 'Escape' || event.defaultPrevented || !navOpen.value || hasOpenOverlayLayer()) return
  event.preventDefault()
  closeNav()
}

watch(() => route.fullPath, () => {
  navOpen.value = false
})

watch(() => [auth.user?.id ?? null, auth.role], ([nextId, nextRole], [prevId, prevRole]) => {
  if (nextId !== prevId || nextRole !== prevRole) {
    resetStudentContext()
    clearDraftSources()
    navOpen.value = false
  }
})

onMounted(() => {
  mobile?.addEventListener?.('change', handleResize)
  window.addEventListener('beforeunload', beforeUnload)
  document.addEventListener('click', onDocumentClick, true)
  document.addEventListener('click', onShellLinkClick, true)
  window.addEventListener('keydown', onNavKeydown)
})

onBeforeUnmount(() => {
  mobile?.removeEventListener?.('change', handleResize)
  window.removeEventListener('beforeunload', beforeUnload)
  document.removeEventListener('click', onDocumentClick, true)
  document.removeEventListener('click', onShellLinkClick, true)
  window.removeEventListener('keydown', onNavKeydown)
})
</script>

<template>
  <div
    class="ws-shell ws-shell-student"
    :class="{ 'is-nav-open': navOpen }"
    data-role="student"
    :data-content-mode="contentMode"
  >
    <StudentTopbar
      ref="topbarRef"
      :nav-open="navOpen"
      :mobile-title="mobileTitle"
      @toggle-nav="toggleNav"
      @close-nav="closeNav(false)"
    />
    <button
      v-if="navOpen"
      type="button"
      class="ws-mobile-scrim"
      aria-label="关闭导航目录"
      @click="closeNav()"
    ></button>
    <div class="ws-body" :class="{ 'is-no-sidebar': hideDesktopSidebar }">
      <StudentSidebar
        v-if="!hideDesktopSidebar || navOpen"
        :nav-open="navOpen"
        :mode="sidebarMode"
        @dismiss="closeNav(false)"
        @open-search="topbarRef?.openSearch?.()"
      >
        <template v-if="$slots.sidebar" #default="slotProps">
          <slot name="sidebar" v-bind="slotProps" />
        </template>
      </StudentSidebar>
      <main
        class="ws-main"
        :inert="navOpen || app.routeNavigating"
        :aria-busy="app.routeNavigating || undefined"
        :class="{ 'is-full': isFull, 'is-route-leaving': app.routeProgressVisible }"
      >
        <div class="ws-content">
          <slot />
        </div>
      </main>
    </div>

    <WsDialog
      :model-value="leaveState.open"
      title="仍有未保存的内容"
      size="confirm"
      :busy="leaveState.busy"
      :close-on-backdrop="false"
      @update:model-value="requestCloseLeave"
    >
      <p style="margin-top:0">你正在{{ leaveState.actionLabel }}。以下草稿尚未保存：</p>
      <ul style="padding-left:20px;line-height:1.85">
        <li v-for="label in leaveState.dirtyLabels" :key="label">{{ label }}</li>
      </ul>
      <p class="ws-help">继续编辑会留在当前内容；放弃并离开会丢弃本次未保存的修改。</p>
      <p v-if="leaveState.error" class="ws-alert is-danger" role="alert" style="margin-top:12px">{{ leaveState.error }}</p>
      <template #footer>
        <button type="button" class="ws-btn ws-btn-ghost" data-cancel :disabled="leaveState.busy" @click="cancelPendingLeave">继续编辑</button>
        <button type="button" class="ws-btn" :disabled="leaveState.busy" @click="discardAndLeave">放弃并离开</button>
        <button v-if="canSave" type="button" class="ws-btn ws-btn-primary" :disabled="leaveState.busy" @click="saveDirtyAndLeave">
          {{ leaveState.busy ? '正在保存…' : '保存后离开' }}
        </button>
      </template>
    </WsDialog>
  </div>
</template>
