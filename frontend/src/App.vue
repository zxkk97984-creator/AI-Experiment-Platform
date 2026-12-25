<script setup>
import AppIcon from './components/ui/AppIcon.vue'
import { useAppStore } from './stores/app.js'
import { useAuthStore } from './stores/auth.js'

const app = useAppStore()
const auth = useAuthStore()

const toastIcon = {
  success: 'check',
  error: 'close',
  info: 'notification',
  warning: 'warning',
}
</script>

<template>
  <div
    v-if="app.routeProgressVisible"
    class="route-progress-bar"
    role="progressbar"
    aria-label="正在加载页面"
    aria-busy="true"
  >
    <span class="route-progress-indicator"></span>
  </div>
  <Transition name="toast">
    <div
      v-if="app.toastMessage"
      class="toast"
      :class="'toast-' + app.toastType"
      role="status"
      aria-live="polite"
    >
      <span class="toast-icon" aria-hidden="true">
        <AppIcon :name="toastIcon[app.toastType] || 'notification'" :size="16" />
      </span>
      <span class="toast-text">{{ app.toastMessage }}</span>
    </div>
  </Transition>
  <RouterView v-slot="{ Component, route }">
    <component :is="Component" :key="route.meta.preserveRouteView ? route.name : route.path" />
  </RouterView>
  <div id="teacher-overlay-root" class="ta-overlay-root" :data-role="auth.role || undefined"></div>
  <div id="app-overlay-root" class="ws-overlay-root" :data-role="auth.role || undefined"></div>
</template>

<style scoped>
/* Toast 为 V2 扩展组件：token-only，左 3px 语义栏；无类型时使用 accent。 */
.toast {
  position: fixed;
  top: 20px;
  right: 24px;
  z-index: 9999;
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 12px 16px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-left: 3px solid var(--accent);
  border-radius: var(--radius-lg);
  font-size: var(--text-md);
  font-family: var(--font-body);
  color: var(--fg);
  font-weight: 500;
  box-shadow: var(--shadow-lg);
  max-width: 380px;
  letter-spacing: -0.005em;
}

.toast-icon {
  display: inline-flex;
  align-items: center;
  flex-shrink: 0;
  color: var(--accent);
}

.toast-success .toast-icon { color: var(--success); }
.toast-error   .toast-icon { color: var(--danger); }
.toast-info    .toast-icon { color: var(--info); }
.toast-warning .toast-icon { color: var(--warning); }

.toast-success { border-left-color: var(--success); }
.toast-error   { border-left-color: var(--danger); }
.toast-info    { border-left-color: var(--info); }
.toast-warning { border-left-color: var(--warning); }

.toast-text { line-height: 1.45; flex: 1; min-width: 0; }

.toast-enter-active { transition: all var(--duration-normal, 220ms) var(--ease-out, ease); }
.toast-leave-active { transition: all var(--duration-fast, 120ms) var(--ease-out, ease); }
.toast-enter-from { opacity: 0; transform: translateX(24px); }
.toast-leave-to { opacity: 0; transform: translateX(24px); }

.route-progress-bar {
  position: fixed;
  top: 0;
  left: 0;
  right: 0;
  height: 3px;
  z-index: 10000;
  overflow: hidden;
  background: color-mix(in srgb, var(--accent, #2e6b4e) 18%, transparent);
  pointer-events: none;
}

.route-progress-indicator {
  display: block;
  height: 100%;
  width: 42%;
  background: var(--accent, #2e6b4e);
  animation: route-progress-slide 1.1s ease-in-out infinite;
}

@keyframes route-progress-slide {
  0% { transform: translateX(-100%); }
  100% { transform: translateX(260%); }
}

@media (prefers-reduced-motion: reduce) {
  .route-progress-indicator {
    width: 100%;
    animation: none;
  }
}
</style>

<style>
.ws-main.is-route-leaving,
.ta-main.is-route-leaving,
.content.is-route-leaving {
  opacity: 0.56;
  pointer-events: none;
  transition: opacity 140ms ease;
}
@media (prefers-reduced-motion: reduce) {
  .ws-main.is-route-leaving,
  .ta-main.is-route-leaving,
  .content.is-route-leaving {
    transition-duration: 0.01ms;
  }
}
</style>
