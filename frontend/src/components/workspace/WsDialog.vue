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
  size: {
    type: String,
    default: 'confirm',
    validator: value => ['confirm', 'form', 'wide'].includes(value),
  },
  danger: { type: Boolean, default: false },
  busy: { type: Boolean, default: false },
  closeOnBackdrop: { type: Boolean, default: true },
  closeLabel: { type: String, default: '关闭弹窗' },
  hideHeader: { type: Boolean, default: false },
})

const emit = defineEmits(['update:modelValue', 'close'])

const panel = ref(null)
const closeButton = ref(null)
const teleportTo = ref('body')
// 直接以 v-if 控制 Teleport 挂载，不在开关时翻转 :disabled，避免同 tick
// 将锚点移回可能已卸载的原父 DOM 触发 Vue insertBefore 崩溃。
const zIndex = ref(1000)
const activeRole = ref(undefined)
const titleId = `ws-dialog-title-${Math.random().toString(36).slice(2, 9)}`

let token = null
let previousFocus = null

const dialogClass = computed(() => ({
  'is-confirm': props.size === 'confirm',
  'is-form': props.size === 'form',
  'is-wide': props.size === 'wide',
  'is-danger': props.danger,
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
    const cancel = panel.value.querySelector('[data-cancel]:not(:disabled)')
    const preferred = panel.value.querySelector('[data-autofocus]:not(:disabled), [autofocus]:not(:disabled)')
    const firstBody = panel.value.querySelector(
      '.ws-dialog-body input:not(:disabled):not([type="hidden"]), .ws-dialog-body textarea:not(:disabled), .ws-dialog-body select:not(:disabled)',
    )
    const target = props.danger
      ? (cancel || closeButton.value || panel.value)
      : (preferred || firstBody || (props.size === 'confirm' ? cancel : null) || getFocusableElements(panel.value)[0] || panel.value)
    target?.focus?.()
  })
}

function activate() {
  if (!props.modelValue || token) return
  teleportTo.value = getOverlayTarget()
  activeRole.value = resolveRole()
  previousFocus = typeof document !== 'undefined' ? document.activeElement : null
  token = Symbol('ws-dialog')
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
    nextTick(() => target.focus?.())
  }
}

function requestClose(reason = 'dismiss') {
  if (props.busy) return
  emit('update:modelValue', false)
  emit('close', reason)
  if (reason === 'backdrop') {
    nextTick(() => {
      if (props.modelValue && token && panel.value && !panel.value.contains(document.activeElement)) {
        focusInitial()
      }
    })
  }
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
    return
  }
  if (event.key === 'Enter' && props.danger && panel.value?.contains(event.target)) {
    const el = event.target
    const isAllowed = el?.tagName === 'TEXTAREA'
      || el?.matches?.('[data-cancel], .ws-dialog-close, [data-allow-enter]')
    if (!isAllowed) {
      event.preventDefault()
      event.stopPropagation()
    }
  }
}

watch(() => props.modelValue, value => {
  if (value) activate()
  else deactivate({ restore: true })
}, { immediate: true })

watch(() => props.busy, busy => {
  if (!busy && props.modelValue && panel.value && document.activeElement === panel.value) {
    focusInitial()
  }
})

onBeforeUnmount(() => deactivate({ restore: false }))
</script>

<template>
  <Teleport v-if="modelValue" :to="teleportTo">
    <div
      class="ws-overlay-root ws-dialog-backdrop"
      :data-role="activeRole"
      :style="{ zIndex }"
      @mousedown.self.prevent="onBackdrop"
    >
      <section
        ref="panel"
        class="ws-dialog"
        :class="dialogClass"
        role="dialog"
        aria-modal="true"
        :aria-labelledby="titleId"
        :aria-busy="busy || undefined"
        tabindex="-1"
      >
        <header v-if="!hideHeader" class="ws-dialog-head">
          <h2 :id="titleId">{{ title }}</h2>
          <button
            ref="closeButton"
            type="button"
            class="ws-dialog-close"
            :disabled="busy"
            :aria-label="closeLabel"
            @click="requestClose('button')"
          >
            <slot name="close-icon"><AppIcon name="close" :size="18" /></slot>
          </button>
        </header>
        <h2 v-else :id="titleId" class="ws-sr-only">{{ title }}</h2>
        <div class="ws-dialog-body">
          <slot :close="requestClose" :busy="busy" />
        </div>
        <footer v-if="$slots.footer" class="ws-dialog-foot">
          <slot name="footer" :close="requestClose" :busy="busy" />
        </footer>
      </section>
    </div>
  </Teleport>
</template>
