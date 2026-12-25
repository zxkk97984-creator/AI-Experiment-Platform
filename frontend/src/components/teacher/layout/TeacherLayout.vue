<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import TeacherTopbar from './TeacherTopbar.vue'
import TeacherSidebar from './TeacherSidebar.vue'
import TeacherDialog from '../ui/TeacherDialog.vue'
import { useAppStore } from '../../../stores/app.js'
import { hasDirtyDrafts, requestTeacherNavigation, useTeacherLeaveGuard } from '../../../composables/useTeacherLeaveGuard.js'

const props = defineProps({
  contentMode: { type: String, default: 'list' },
  hideSidebar: { type: Boolean, default: false },
})
const route = useRoute()
const router = useRouter()
const app = useAppStore()
const navOpen = ref(false)
const mobile = window.matchMedia?.('(max-width: 1120px)')
function handleResize() {
  if (!mobile?.matches) closeNav(false)
}
const { state: leaveState, cancelPendingLeave, discardAndLeave, saveDirtyAndLeave, canSavePending } = useTeacherLeaveGuard()
const fullWidthRoutes = new Set([
  'TeacherExperimentSubmissionDetail',
  'TeacherJudgeSubmissionDetail',
  'TeacherAIGradingDetail',
  'TeacherGradeDetail',
  'TeacherExamProctor',
])
const hideSidebar = computed(() => props.hideSidebar || fullWidthRoutes.has(route.name))
const isFull = computed(() => hideSidebar.value || props.contentMode === 'workspace')
const canSave = computed(() => canSavePending())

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
  const link = event.target?.closest?.('.ta-topbar a[href], .ta-sidebar a[href]')
  if (!link || link.target === '_blank' || link.hasAttribute('download')) return
  const url = new URL(link.href, window.location.href)
  if (url.origin !== window.location.origin) return
  event.preventDefault()
  event.stopPropagation()
  const target = `${url.pathname}${url.search}${url.hash}`
  requestTeacherNavigation(() => router.push(target), { actionLabel: '切换页面' })
}
function onDocumentClick(event) {
  if (navOpen.value && !event.target.closest('.ta-sidebar') && !event.target.closest('.ta-topbar')) closeNav()
}
function openNav() {
  navOpen.value = true
  nextTick(() => document.querySelector('.ta-sidebar a[href], .ta-sidebar button')?.focus?.())
}
function closeNav(restore = true) {
  if (!navOpen.value) return
  navOpen.value = false
  if (restore) nextTick(() => document.querySelector('.ta-mobile-nav-btn')?.focus?.())
}
function toggleNav() {
  if (navOpen.value) closeNav()
  else openNav()
}
function onNavKeydown(event) {
  if (event.key !== 'Escape' || event.defaultPrevented || !navOpen.value) return
  event.preventDefault()
  closeNav()
}
watch(() => route.fullPath, () => { navOpen.value = false })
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
  <div class="ta-shell" :class="{ 'is-nav-open': navOpen }" data-role="teacher" :data-content-mode="contentMode">
    <TeacherTopbar :nav-open="navOpen" @toggle-nav="toggleNav" @close-nav="closeNav(false)" />
    <button v-if="navOpen" type="button" class="ta-mobile-scrim" aria-label="关闭导航目录" @click="closeNav()"></button>
    <div class="ta-body" :style="hideSidebar ? 'grid-template-columns:minmax(0,1fr)' : ''">
      <TeacherSidebar v-if="!hideSidebar || navOpen" :nav-open="navOpen" @dismiss="closeNav()" />
      <main
        class="ta-main"
        :inert="navOpen || app.routeNavigating"
        :aria-busy="app.routeNavigating || undefined"
        :class="{ 'is-full': isFull, 'is-route-leaving': app.routeProgressVisible }"
      >
        <div class="ta-content"><slot /></div>
      </main>
    </div>
    <TeacherDialog :model-value="leaveState.open" title="仍有未保存的内容" size="confirm" :busy="leaveState.busy" :close-on-backdrop="false" @update:model-value="requestCloseLeave">
      <p style="margin-top:0">你正在{{ leaveState.actionLabel }}。以下草稿尚未保存：</p>
      <ul style="padding-left:20px;line-height:1.9"><li v-for="label in leaveState.dirtyLabels" :key="label">{{ label }}</li></ul>
      <p class="ta-help">继续编辑会留在当前内容；放弃后离开会丢弃这次未保存的修改。</p>
      <p v-if="leaveState.error" class="ta-alert is-danger" role="alert">{{ leaveState.error }}</p>
      <template #footer>
        <button type="button" class="ta-btn ta-btn-ghost" :disabled="leaveState.busy" @click="cancelPendingLeave">继续编辑</button>
        <button type="button" class="ta-btn" :disabled="leaveState.busy" @click="discardAndLeave">放弃并离开</button>
        <button v-if="canSave" type="button" class="ta-btn ta-btn-primary" :disabled="leaveState.busy" @click="saveDirtyAndLeave">{{ leaveState.busy ? '正在保存…' : '保存后离开' }}</button>
      </template>
    </TeacherDialog>
  </div>
</template>
