<script>
// Shared across every teacher dialog so Escape/Tab only affect the top layer.
const dialogStack = []
let dialogLockCount = 0
let dialogPreviousOverflow = ''
</script>

<script setup>
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  title: { type: String, required: true },
  size: { type: String, default: 'confirm' }, // confirm | form | wide
  busy: { type: Boolean, default: false },
  closeOnBackdrop: { type: Boolean, default: true },
  busyMessage: { type: String, default: '正在处理，请稍候…' },
})
const emit = defineEmits(['update:modelValue', 'close'])
const panel = ref(null)
const closeButton = ref(null)

let previousFocus = null

function lockBody() {
  if (dialogLockCount === 0) {
    dialogPreviousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
  }
  dialogLockCount += 1
}
function unlockBody() {
  dialogLockCount = Math.max(0, dialogLockCount - 1)
  if (dialogLockCount === 0) document.body.style.overflow = dialogPreviousOverflow
}
function focusables() {
  if (!panel.value) return []
  const nodes = [...panel.value.querySelectorAll('button:not(:disabled), [href], input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex="-1"])')]
    .filter(node => !node.closest('[inert]'))
  const rendered = nodes.filter(node => node.getClientRects().length)
  return rendered.length ? rendered : nodes
}
function focusInitial() {
  nextTick(() => {
    if (!panel.value) return
    const preferred = panel.value.querySelector('[data-autofocus], [autofocus]')
    const firstBody = panel.value.querySelector('.ta-dialog-body input:not(:disabled), .ta-dialog-body textarea:not(:disabled), .ta-dialog-body select:not(:disabled)')
    const cancel = panel.value.querySelector('[data-cancel]')
    const target = preferred || firstBody || (props.size === 'confirm' ? cancel : null) || focusables()[0] || panel.value
    target?.focus?.()
  })
}
function pushStack() {
  const token = Symbol('teacher-dialog')
  dialogStack.push(token)
  return token
}
let token = null
function activate() {
  if (!props.modelValue || token) return
  previousFocus = document.activeElement
  token = pushStack()
  lockBody()
  focusInitial()
}
function deactivate({ restore = true } = {}) {
  if (!token) return
  const index = dialogStack.indexOf(token)
  if (index >= 0) dialogStack.splice(index, 1)
  token = null
  unlockBody()
  if (restore && previousFocus?.isConnected) nextTick(() => previousFocus?.focus?.())
}
function requestClose(reason = 'dismiss') {
  if (props.busy) return
  emit('update:modelValue', false)
  emit('close', reason)
  if (reason === 'backdrop') {
    const restoreInside = () => {
      if (props.modelValue && token && panel.value && !panel.value.contains(document.activeElement)) focusInitial()
    }
    nextTick(restoreInside)
    window.setTimeout(restoreInside, 0)
  }
}
function onBackdrop() {
  if (props.closeOnBackdrop) requestClose('backdrop')
}
function onWindowKeydown(event) {
  if (!token || dialogStack.at(-1) !== token) return
  // A nested select/date popover owns Escape/Tab until it closes itself.
  if ((event.key === 'Escape' || event.key === 'Tab') && event.target?.closest?.('.ds-select-menu, .ta-select-menu, .ta-date-popover')) return
  if (event.defaultPrevented) return
  if (event.key === 'Escape') {
    event.preventDefault()
    event.stopPropagation()
    requestClose('escape')
  } else if (event.key === 'Tab') {
    const nodes = focusables()
    if (!nodes.length) {
      event.preventDefault()
      panel.value?.focus()
      return
    }
    const first = nodes[0]
    const last = nodes.at(-1)
    if (event.shiftKey && (document.activeElement === first || document.activeElement === panel.value)) {
      event.preventDefault()
      last.focus()
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault()
      first.focus()
    }
  }
}

watch(() => props.modelValue, value => { if (value) activate(); else deactivate() }, { immediate: true })
watch(() => props.busy, busy => {
  if (!busy && props.modelValue && panel.value && document.activeElement === panel.value) focusInitial()
})
onBeforeUnmount(() => deactivate({ restore: false }))

const titleId = `ta-dialog-title-${Math.random().toString(36).slice(2, 9)}`
const dialogClass = computed(() => ({ 'is-form': props.size === 'form', 'is-wide': props.size === 'wide' }))
</script>

<template>
  <Teleport to="#teacher-overlay-root" :disabled="!modelValue">
    <div v-if="modelValue" class="ta-overlay-root ta-dialog-backdrop" @mousedown.self.prevent="onBackdrop" @keydown="onWindowKeydown">
      <section ref="panel" class="ta-dialog" :class="dialogClass" role="dialog" aria-modal="true" :aria-labelledby="titleId" :aria-busy="busy" tabindex="-1">
        <header class="ta-dialog-head">
          <h2 :id="titleId">{{ title }}</h2>
          <button ref="closeButton" type="button" class="ta-dialog-close" :disabled="busy" aria-label="关闭弹窗" @click="requestClose('button')"><slot name="close-icon">×</slot></button>
        </header>
        <div class="ta-dialog-body"><slot /></div>
        <footer v-if="$slots.footer" class="ta-dialog-foot"><slot name="footer" :close="requestClose" :busy="busy" /></footer>
      </section>
    </div>
  </Teleport>
</template>
