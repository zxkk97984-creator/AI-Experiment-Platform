<script>
// One action menu may be open across all teacher rows.
let activeMenuClose = null
</script>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import AppIcon from '../../ui/AppIcon.vue'

const props = defineProps({
  items: { type: Array, required: true },
  label: { type: String, default: '更多操作' },
  triggerText: { type: String, default: '' },
  icon: { type: String, default: 'more' },
  triggerClass: { type: String, default: 'ta-icon-button' },
  align: { type: String, default: 'right' },
  disabled: { type: Boolean, default: false },
})
const emit = defineEmits(['select'])
const open = ref(false)
const trigger = ref(null)
const menu = ref(null)
const style = ref({})

const enabled = computed(() => props.items?.length)
function updatePosition() {
  if (!open.value || !trigger.value) return
  const rect = trigger.value.getBoundingClientRect()
  const gap = 6
  const edge = 12
  const width = Math.min(248, window.innerWidth - edge * 2)
  const estimated = Math.min(360, props.items.length * 44 + 18)
  const below = window.innerHeight - rect.bottom - edge
  const above = rect.top - edge
  const placeAbove = below < Math.min(estimated, 180) && above > below
  const left = props.align === 'left' ? rect.left : rect.right - width
  style.value = {
    position: 'fixed',
    left: `${Math.max(edge, Math.min(left, window.innerWidth - width - edge))}px`,
    top: placeAbove ? 'auto' : `${rect.bottom + gap}px`,
    bottom: placeAbove ? `${window.innerHeight - rect.top + gap}px` : 'auto',
    width: `${width}px`,
    maxHeight: `${Math.max(112, Math.min(420, (placeAbove ? above : below) - gap))}px`,
  }
}
function close({ restore = false } = {}) {
  if (!open.value) return
  open.value = false
  if (activeMenuClose === close) activeMenuClose = null
  document.removeEventListener('pointerdown', onOutside, true)
  window.removeEventListener('resize', updatePosition)
  window.removeEventListener('scroll', updatePosition, true)
  if (restore) nextTick(() => trigger.value?.focus())
}
function show() {
  if (props.disabled || !enabled.value) return
  if (activeMenuClose && activeMenuClose !== close) activeMenuClose()
  activeMenuClose = close
  open.value = true
  document.addEventListener('pointerdown', onOutside, true)
  window.addEventListener('resize', updatePosition)
  window.addEventListener('scroll', updatePosition, true)
  nextTick(() => {
    updatePosition()
    focusItem(0)
  })
}
function onOutside(event) {
  if (!trigger.value?.contains(event.target) && !menu.value?.contains(event.target)) close()
}
function toggle() { open.value ? close({ restore: true }) : show() }
function initialIndex(fromEnd = false) {
  const list = props.items || []
  if (fromEnd) return list.findLastIndex(item => !item.disabled)
  return list.findIndex(item => !item.disabled)
}
function focusItem(index) {
  nextTick(() => {
    const nodes = [...(menu.value?.querySelectorAll('[role="menuitem"]:not(:disabled)') || [])]
    nodes[Math.max(0, Math.min(index, nodes.length - 1))]?.focus()
  })
}
function keyItems(event) {
  const all = [...(menu.value?.querySelectorAll('[role="menuitem"]') || [])]
  const nodes = all.filter(node => !node.disabled)
  const current = nodes.indexOf(document.activeElement)
  if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); close({ restore: true }) }
  else if (event.key === 'Tab') { event.preventDefault(); close({ restore: true }) }
  else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault()
    if (!nodes.length) return
    nodes[(current + (event.key === 'ArrowDown' ? 1 : -1) + nodes.length) % nodes.length]?.focus()
  } else if (event.key === 'Home' || event.key === 'End') {
    event.preventDefault(); nodes[event.key === 'Home' ? 0 : nodes.length - 1]?.focus()
  } else if (event.key === 'Enter' || event.key === ' ') {
    const index = all.indexOf(document.activeElement)
    if (index >= 0 && !all[index].disabled) {
      event.preventDefault()
      choose(props.items[index])
    }
  }
}
function onTriggerKey(event) {
  if (event.key === 'ArrowDown' || event.key === 'ArrowUp') { event.preventDefault(); show(); if (event.key === 'ArrowUp') focusItem(initialIndex(true)) }
  else if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); toggle() }
}
function choose(item) {
  if (item.disabled) return
  close({ restore: true })
  emit('select', item)
}
function onRoute() { close() }
onMounted(() => {
  window.addEventListener('hashchange', onRoute)
})
onBeforeUnmount(() => {
  close()
  window.removeEventListener('hashchange', onRoute)
})
</script>

<template>
  <span class="ta-action-menu-anchor" style="display:inline-flex;position:relative">
    <button ref="trigger" type="button" :class="triggerClass" :disabled="disabled || !enabled" :aria-label="label" :title="label" aria-haspopup="menu" :aria-expanded="open" @click.stop="toggle" @keydown="onTriggerKey">
      <AppIcon :name="icon" :size="18" /><span v-if="triggerText" style="margin-left:5px">{{ triggerText }}</span>
    </button>
    <Teleport to="#teacher-overlay-root">
      <div v-if="open" ref="menu" class="ta-menu" role="menu" :aria-label="label" :style="style" @keydown="keyItems">
        <template v-for="(item, index) in items" :key="item.key || `${item.label}-${index}`">
          <div v-if="item.dividerBefore" class="ta-menu-sep" role="separator"></div>
          <button type="button" role="menuitem" class="ta-menu-item" :class="{ 'is-danger': item.danger }" :style="item.danger ? 'color:#a23e33' : ''" :disabled="item.disabled" :aria-disabled="item.disabled || undefined" @click="choose(item)">
            <span>{{ item.label }}<small v-if="item.hint">{{ item.hint }}</small></span>
            <AppIcon v-if="item.selected" name="check" :size="16" />
          </button>
        </template>
      </div>
    </Teleport>
  </span>
</template>
