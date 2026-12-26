<script setup>
import { nextTick, onBeforeUnmount, ref, watch } from 'vue'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  title: { type: String, required: true },
  busy: { type: Boolean, default: false },
  width: { type: [String, Number], default: 520 },
})
const emit = defineEmits(['update:modelValue', 'close'])
const panel = ref(null)
let active = false
let previousFocus = null
let previousOverflow = ''

function requestClose(reason = 'dismiss') {
  if (props.busy) return
  emit('update:modelValue', false)
  emit('close', reason)
}
function focusFirst() {
  nextTick(() => {
    const preferred = panel.value?.querySelector('[data-autofocus], [autofocus]')
    const target = preferred || panel.value?.querySelector('.ta-drawer-body input:not(:disabled), .ta-drawer-body textarea:not(:disabled), .ta-drawer-body button:not(:disabled)') || panel.value
    target?.focus?.()
  })
}
function open() {
  if (active) return
  active = true
  previousFocus = document.activeElement
  previousOverflow = document.body.style.overflow
  document.body.style.overflow = 'hidden'
  window.addEventListener('keydown', onKeydown, true)
  focusFirst()
}
function close({ restore = true } = {}) {
  if (!active) return
  active = false
  document.body.style.overflow = previousOverflow
  window.removeEventListener('keydown', onKeydown, true)
  if (restore && previousFocus?.isConnected) nextTick(() => previousFocus.focus())
}
function onKeydown(event) {
  if (!active) return
  if ((event.key === 'Escape' || event.key === 'Tab') && event.target?.closest?.('.ds-select-menu, .ta-select-menu, .ta-date-popover')) return
  if (event.key === 'Escape') {
    if (event.defaultPrevented) return
    event.preventDefault()
    event.stopPropagation()
    requestClose('escape')
    return
  }
  if (event.key !== 'Tab') return
  const nodes = [...(panel.value?.querySelectorAll('button:not(:disabled), [href], input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex="-1"])') || [])].filter(n => n.getClientRects().length)
  if (!nodes.length) { event.preventDefault(); panel.value?.focus(); return }
  const first = nodes[0]
  const last = nodes.at(-1)
  if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus() }
  else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus() }
}
watch(() => props.modelValue, value => value ? open() : close(), { immediate: true })
onBeforeUnmount(() => close({ restore: false }))
const widthStyle = () => ({ '--ta-drawer-w': typeof props.width === 'number' ? `${props.width}px` : props.width })
</script>

<template>
  <Teleport to="#teacher-overlay-root" :disabled="!modelValue">
    <div v-if="modelValue" class="ta-overlay-root ta-drawer-backdrop" @mousedown.self="requestClose('backdrop')">
      <aside ref="panel" class="ta-drawer" :style="widthStyle()" role="dialog" aria-modal="true" :aria-label="title" :aria-busy="busy" tabindex="-1">
        <header class="ta-drawer-head">
          <div class="ta-drawer-head-row">
            <h2>{{ title }}</h2>
            <button type="button" class="ta-dialog-close" :disabled="busy" aria-label="关闭抽屉" @click="requestClose('button')">×</button>
          </div>
          <slot name="meta" />
          <slot name="tabs" />
        </header>
        <div class="ta-drawer-body"><slot /></div>
        <footer v-if="$slots.footer" class="ta-drawer-foot"><slot name="footer" :close="requestClose" :busy="busy" /></footer>
      </aside>
    </div>
  </Teleport>
</template>
