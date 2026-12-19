<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import AppIcon from '../ui/AppIcon.vue'
import {
  bindViewportReposition,
  computeFloatingPlacement,
  getOverlayTarget,
  registerFloatingMenu,
  unregisterFloatingMenu,
} from './overlayStack.js'

const props = defineProps({
  items: { type: Array, required: true },
  label: { type: String, default: '更多操作' },
  triggerText: { type: String, default: '' },
  icon: { type: String, default: 'more' },
  triggerClass: { type: String, default: 'ws-icon-btn' },
  align: { type: String, default: 'right', validator: v => ['left', 'right'].includes(v) },
  width: { type: Number, default: 216 },
  disabled: { type: Boolean, default: false },
})

const emit = defineEmits(['select', 'open-change'])

const open = ref(false)
const trigger = ref(null)
const menu = ref(null)
const placement = ref({})
const teleportTo = ref('body')

let unbindViewport = null

const hasItems = computed(() => Array.isArray(props.items) && props.items.length > 0)

function updatePosition() {
  if (!open.value || !trigger.value) return
  placement.value = computeFloatingPlacement(trigger.value, {
    width: props.width,
    minWidth: 180,
    maxWidth: 280,
    estimatedHeight: Math.min(360, (props.items?.length || 1) * 42 + 16),
    align: props.align,
    gap: 6,
    edge: 12,
    maxHeight: 420,
  })
}

function enabledMenuNodes() {
  return [...(menu.value?.querySelectorAll('[role="menuitem"]:not(:disabled)') || [])]
}

function focusItem(index) {
  nextTick(() => {
    const nodes = enabledMenuNodes()
    if (!nodes.length) return
    const clamped = index < 0 ? nodes.length - 1 : Math.min(index, nodes.length - 1)
    nodes[clamped]?.focus?.()
  })
}

function close({ restore = false } = {}) {
  if (!open.value) return
  open.value = false
  emit('open-change', false)
  unregisterFloatingMenu(close)
  document.removeEventListener('pointerdown', onOutside, true)
  unbindViewport?.()
  unbindViewport = null
  if (restore) nextTick(() => trigger.value?.focus?.())
}

function show(fromEnd = false) {
  if (props.disabled || !hasItems.value) return
  teleportTo.value = getOverlayTarget()
  registerFloatingMenu(close)
  open.value = true
  emit('open-change', true)
  document.addEventListener('pointerdown', onOutside, true)
  unbindViewport = bindViewportReposition(updatePosition)
  nextTick(() => {
    updatePosition()
    focusItem(fromEnd ? -1 : 0)
  })
}

function toggle() {
  if (open.value) close({ restore: true })
  else show(false)
}

function onOutside(event) {
  if (!trigger.value?.contains(event.target) && !menu.value?.contains(event.target)) {
    close({ restore: false })
  }
}

function onTriggerKey(event) {
  if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault()
    event.stopPropagation()
    show(event.key === 'ArrowUp')
  } else if (event.key === 'Enter' || event.key === ' ') {
    event.preventDefault()
    event.stopPropagation()
    toggle()
  } else if (event.key === 'Escape' && open.value) {
    event.preventDefault()
    event.stopPropagation()
    close({ restore: true })
  }
}

function onMenuKey(event) {
  const nodes = enabledMenuNodes()
  const current = nodes.indexOf(document.activeElement)
  if (event.key === 'Escape') {
    event.preventDefault()
    event.stopPropagation()
    close({ restore: true })
  } else if (event.key === 'Tab') {
    close({ restore: false })
  } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault()
    if (!nodes.length) return
    const delta = event.key === 'ArrowDown' ? 1 : -1
    nodes[(current + delta + nodes.length) % nodes.length]?.focus?.()
  } else if (event.key === 'Home' || event.key === 'End') {
    event.preventDefault()
    if (!nodes.length) return
    nodes[event.key === 'Home' ? 0 : nodes.length - 1]?.focus?.()
  } else if (event.key === 'Enter' || event.key === ' ') {
    const idxAttr = document.activeElement?.getAttribute?.('data-item-index')
    if (idxAttr != null) {
      const item = props.items[Number(idxAttr)]
      if (item && !item.disabled) {
        event.preventDefault()
        choose(item)
      }
    }
  }
}

function choose(item) {
  if (!item || item.disabled) return
  const triggerEl = trigger.value
  close({ restore: false })
  // Restore focus to the row trigger synchronously before emitting so any
  // dialog or drawer opened by the handler captures the trigger (not a
  // detached menuitem) as its return-focus target.
  if (triggerEl?.isConnected) triggerEl.focus?.()
  emit('select', item)
}

function onHashChange() {
  close({ restore: false })
}

onMounted(() => window.addEventListener('hashchange', onHashChange))
onBeforeUnmount(() => {
  close({ restore: false })
  window.removeEventListener('hashchange', onHashChange)
})
</script>

<template>
  <span class="ws-action-menu-anchor" style="display:inline-flex;position:relative">
    <button
      ref="trigger"
      type="button"
      :class="triggerClass"
      :disabled="disabled || !hasItems"
      :aria-label="label"
      :title="label"
      aria-haspopup="menu"
      :aria-expanded="open"
      @click.stop="toggle"
      @keydown="onTriggerKey"
    >
      <slot name="trigger" :open="open">
        <AppIcon v-if="icon" :name="icon" :size="18" aria-hidden="true" />
        <span v-if="triggerText">{{ triggerText }}</span>
      </slot>
    </button>
    <Teleport :to="teleportTo" :disabled="!open">
      <div
        v-if="open"
        ref="menu"
        class="ws-overlay-root ws-menu is-fixed"
        role="menu"
        :aria-label="label"
        :style="placement"
        @keydown="onMenuKey"
      >
        <template v-for="(item, index) in items" :key="item.key || `${item.label}-${index}`">
          <div v-if="item.dividerBefore" class="ws-menu-sep" role="separator"></div>
          <button
            type="button"
            role="menuitem"
            class="ws-menu-item"
            :class="{ 'is-danger': item.danger, 'is-selected': item.selected }"
            :data-item-index="index"
            :disabled="item.disabled"
            :aria-disabled="item.disabled || undefined"
            @click.stop="choose(item)"
          >
            <span class="ws-menu-item-copy">
              <span>{{ item.label }}</span>
              <small v-if="item.hint">{{ item.hint }}</small>
            </span>
            <AppIcon v-if="item.selected" name="check" :size="16" style="flex:none" aria-hidden="true" />
          </button>
        </template>
      </div>
    </Teleport>
  </span>
</template>
