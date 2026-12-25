import { defineStore } from 'pinia'
import { onScopeDispose, ref } from 'vue'

export const useAppStore = defineStore('app', () => {
  const sidebarCollapsed = ref(false)
  try { sidebarCollapsed.value = localStorage.getItem('dai.sidebarCollapsed') === '1' } catch { /* optional preference */ }
  const mobileNavOpen = ref(false)
  const toastMessage = ref('')
  const toastType = ref('info')
  const routeNavigating = ref(false)
  const routeProgressVisible = ref(false)
  let toastTimer
  let routeProgressTimer
  onScopeDispose(() => {
    clearTimeout(toastTimer)
    clearTimeout(routeProgressTimer)
  })

  function startRouteNavigation() {
    routeNavigating.value = true
    clearTimeout(routeProgressTimer)
    routeProgressTimer = setTimeout(() => {
      if (routeNavigating.value) routeProgressVisible.value = true
    }, 120)
  }

  function finishRouteNavigation() {
    clearTimeout(routeProgressTimer)
    routeNavigating.value = false
    routeProgressVisible.value = false
  }

  function toggleSidebar() {
    sidebarCollapsed.value = !sidebarCollapsed.value
    try { localStorage.setItem('dai.sidebarCollapsed', sidebarCollapsed.value ? '1' : '0') } catch { /* ignore */ }
  }

  function openMobileNav() { mobileNavOpen.value = true }
  function closeMobileNav() { mobileNavOpen.value = false }
  function toggleMobileNav() { mobileNavOpen.value = !mobileNavOpen.value }

  function showToast(msg, type = 'info') {
    clearTimeout(toastTimer)
    toastMessage.value = msg
    toastType.value = type
    toastTimer = setTimeout(() => { toastMessage.value = '' }, 3000)
  }

  return {
    sidebarCollapsed, mobileNavOpen,
    toastMessage, toastType,
    routeNavigating, routeProgressVisible,
    startRouteNavigation, finishRouteNavigation,
    toggleSidebar, openMobileNav, closeMobileNav, toggleMobileNav,
    showToast,
  }
})
