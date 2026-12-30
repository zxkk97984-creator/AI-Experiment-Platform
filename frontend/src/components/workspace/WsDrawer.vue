<script setup>
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import AppIcon from '../ui/AppIcon.vue'
import {
  getFocusableElements,
  getOverlayLayerZIndex,
  getOverlayTarget,
  isTopOverlayLayer,
  lockBodyScroll,
  popOverlayLayer,
  pushOverlayLayer,
  trapFocusInContainer,
  unlockBodyScroll,
} from './overlayStack.js'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  title: { type: String, required: true },
  subtitle: { type: String, default: '' },
  width: { type: [String, Number], default: 520 },
  busy: { type: Boolean, default: false },
  closeOnBackdrop: { type: Boolean, default: true },
  closeLabel: { type: String, default: '关闭抽屉' },
})

const emit = defineEmits(['update:modelValue', 'close'])

const panel = ref(null)
const closeButton = ref(null)
const teleportTo = ref('body')
// 直接以 v-if 控制 Teleport 挂载，避免开关同 tick 翻转 :disabled 移动锚点。
const zIndex = ref(1000)
const activeRole = ref(undefined)
const titleId = `ws-drawer-title-${Math.random().toString(36).slice(2, 9)}`

let token = null
let previousFocus = null

const drawerStyle = computed(() => ({
  '--ws-drawer-w': typeof props.width === 'number' ? `${props.width}px` : props.width,
}))

function resolveRole() {
  if (typeof document === 'undefined') return undefined
  return document.getElementById('app-overlay-root')?.getAttribute('data-role')
    || document.querySelector('.ws-shell')?.getAttribute('data-role')
    || undefined
}

function focusInitial() {
  nextTick(() => {
    if (!panel.value) return
    const preferred = panel.value.querySelector('[data-autofocus]:not(:disabled), [autofocus]:not(:disabled)')
    const firstBody = panel.value.querySelector(
      '.ws-drawer-body input:not(:disabled):not([type="hidden"]), .ws-drawer-body textarea:not(:disabled), .ws-drawer-body select:not(:disabled), .ws-drawer-body button:not(:disabled)',
    )
    const target = preferred || firstBody || getFocusableElements(panel.value)[0] || closeButton.value || panel.value
    target?.focus?.()
  })
}

function activate() {
  if (!props.modelValue || token) return
  teleportTo.value = getOverlayTarget()
  activeRole.value = resolveRole()
  previousFocus = typeof document !== 'undefined' ? document.activeElement : null
  token = Symbol('ws-drawer')
  pushOverlayLayer(token)
  zIndex.value = getOverlayLayerZIndex(token, 1000)
  lockBodyScroll()
  window.addEventListener('keydown', onWindowKeydown, true)
  focusInitial()
}

function deactivate({ restore = true } = {}) {
  if (!token) return
  popOverlayLayer(token)
  token = null
  unlockBodyScroll()
  window.removeEventListener('keydown', onWindowKeydown, true)
  const target = previousFocus
  previousFocus = null
  if (restore && target?.isConnected) {
    nextTick(() => target.focus?.({ preventScroll: true }))
  }
}

function requestClose(reason = 'dismiss') {
  if (props.busy) return
  emit('update:modelValue', false)
  emit('close', reason)
}

function onBackdrop() {
  if (props.closeOnBackdrop) requestClose('backdrop')
}

function isInsideNestedPopover(target) {
  return Boolean(target?.closest?.('.ds-select-menu, .ws-select-menu, .ta-select-menu, .ta-date-popover, .ws-menu[role="menu"]'))
}

function onWindowKeydown(event) {
  if (!isTopOverlayLayer(token)) return
  if (event.key === 'Escape') {
    if (event.defaultPrevented || isInsideNestedPopover(event.target)) return
    event.preventDefault()
    event.stopPropagation()
    requestClose('escape')
    return
  }
  if (event.key === 'Tab') {
    if (isInsideNestedPopover(event.target)) return
    trapFocusInContainer(event, panel.value)
  }
}

watch(() => props.modelValue, value => {
  if (value) activate()
  else deactivate({ restore: true })
}, { immediate: true })

onBeforeUnmount(() => deactivate({ restore: false }))
</script>

<template>
  <Teleport v-if="modelValue" :to="teleportTo">
    <div
      class="ws-overlay-root ws-drawer-backdrop"
      :data-role="activeRole"
      :style="{ zIndex }"
      @mousedown.self="onBackdrop"
    >
      <aside
        ref="panel"
        class="ws-drawer"
        :style="drawerStyle"
        role="dialog"
        aria-modal="true"
        :aria-labelledby="titleId"
        :aria-busy="busy || undefined"
        tabindex="-1"
      >
        <header class="ws-drawer-head">
          <div class="ws-drawer-head-row">
            <div>
              <h2 :id="titleId">{{ title }}</h2>
              <p v-if="subtitle" class="ws-drawer-meta">{{ subtitle }}</p>
            </div>
            <button
              ref="closeButton"
              type="button"
              class="ws-dialog-close"
              :disabled="busy"
              :aria-label="closeLabel"
              @click="requestClose('button')"
            >
              <AppIcon name="close" :size="18" />
            </button>
          </div>
          <slot name="meta" />
          <slot name="tabs" />
        </header>
        <div class="ws-drawer-body">
          <slot :close="requestClose" :busy="busy" />
        </div>
        <footer v-if="$slots.footer" class="ws-drawer-foot">
          <slot name="footer" :close="requestClose" :busy="busy" />
        </footer>
      </aside>
    </div>
  </Teleport>
</template>
