<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import AppIcon from '../ui/AppIcon.vue'
import {
  bindViewportReposition,
  computeFloatingPlacement,
  getOverlayTarget,
  registerFloatingMenu,
  unregisterFloatingMenu,
} from './overlayStack.js'

const props = defineProps({
  modelValue: { type: [String, Number, Boolean, Object, null], default: null },
  options: { type: Array, default: () => [] },
  placeholder: { type: String, default: '请选择' },
  disabled: { type: Boolean, default: false },
  filterable: { type: Boolean, default: false },
  filterPlaceholder: { type: String, default: '' },
  ariaLabel: { type: String, default: '' },
  invalid: { type: Boolean, default: false },
  clearable: { type: Boolean, default: false },
  align: { type: String, default: 'left', validator: v => ['left', 'right'].includes(v) },
  minWidth: { type: Number, default: 160 },
  emptyText: { type: String, default: '没有匹配的选项。' },
  id: { type: String, default: undefined },
})

const emit = defineEmits(['update:modelValue', 'change'])

const open = ref(false)
const trigger = ref(null)
const menu = ref(null)
const search = ref(null)
const query = ref('')
const appliedQuery = ref('')
const activeIndex = ref(-1)
const placement = ref({})
const teleportTo = ref('body')
// 直接以 v-if 控制 Teleport 挂载，避免菜单开关同 tick 翻转 :disabled 移动锚点
// 触发 Vue insertBefore 崩溃。
const uid = Math.random().toString(36).slice(2, 8)
const triggerId = computed(() => props.id || `ws-select-trigger-${uid}`)
const listId = `ws-select-list-${uid}`

let composing = false
let unbindViewport = null

function valuesEqual(a, b) {
  if (Object.is(a, b)) return true
  if (a != null && b != null && typeof a !== 'object' && typeof b !== 'object') {
    return String(a) === String(b)
  }
  return false
}

const normalized = computed(() => props.options.map((option, index) => {
  if (option && typeof option === 'object' && 'value' in option) {
    return {
      key: option.key ?? `o-${index}`,
      value: option.value,
      label: option.label ?? String(option.value ?? ''),
      description: option.description || option.hint || option.meta || '',
      disabled: Boolean(option.disabled),
    }
  }
  return {
    key: `o-${index}`,
    value: option,
    label: String(option ?? ''),
    description: '',
    disabled: false,
  }
}))

const filtered = computed(() => {
  const q = appliedQuery.value.trim().toLocaleLowerCase()
  if (!q) return normalized.value
  return normalized.value.filter(o => `${o.label} ${o.description}`.toLocaleLowerCase().includes(q))
})

const selected = computed(() => normalized.value.find(o => valuesEqual(o.value, props.modelValue)) || null)

function firstEnabledIndex(start = 0, fromEnd = false) {
  const list = filtered.value
  if (!list.length) return -1
  if (fromEnd) {
    for (let i = list.length - 1; i >= 0; i -= 1) {
      if (!list[i].disabled) return i
    }
    return -1
  }
  for (let i = Math.max(0, start); i < list.length; i += 1) {
    if (!list[i].disabled) return i
  }
  for (let i = 0; i < Math.min(start, list.length); i += 1) {
    if (!list[i].disabled) return i
  }
  return -1
}

function stepEnabled(delta) {
  const list = filtered.value
  if (!list.length) return -1
  let idx = activeIndex.value
  for (let step = 0; step < list.length; step += 1) {
    idx = (idx + delta + list.length) % list.length
    if (!list[idx].disabled) return idx
  }
  return -1
}

function updatePosition() {
  if (!open.value || !trigger.value) return
  placement.value = computeFloatingPlacement(trigger.value, {
    minWidth: props.minWidth,
    estimatedHeight: Math.min(340, Math.max(1, filtered.value.length) * 42 + (props.filterable ? 56 : 16)),
    align: props.align,
    gap: 6,
    edge: 12,
    maxHeight: 340,
  })
}

function focusOption(index) {
  if (index < 0) return
  activeIndex.value = index
  nextTick(() => {
    const el = menu.value?.querySelector(`[data-option-index="${index}"]`)
    if (!el) return
    if (!props.filterable) el.focus?.()
    el.scrollIntoView?.({ block: 'nearest' })
  })
}

function close({ restore = false } = {}) {
  if (!open.value) return
  open.value = false
  composing = false
  query.value = ''
  appliedQuery.value = ''
  activeIndex.value = -1
  document.removeEventListener('pointerdown', onOutside, true)
  unbindViewport?.()
  unbindViewport = null
  unregisterFloatingMenu(close)
  if (restore) nextTick(() => trigger.value?.focus?.())
}

function show(fromEnd = false) {
  if (props.disabled || !normalized.value.length) return
  teleportTo.value = getOverlayTarget()
  registerFloatingMenu(close)
  query.value = ''
  appliedQuery.value = ''
  open.value = true
  const selectedIdx = normalized.value.findIndex(o => valuesEqual(o.value, props.modelValue) && !o.disabled)
  activeIndex.value = fromEnd ? firstEnabledIndex(0, true) : firstEnabledIndex(selectedIdx >= 0 ? selectedIdx : 0)
  document.addEventListener('pointerdown', onOutside, true)
  unbindViewport = bindViewportReposition(updatePosition)
  nextTick(() => {
    updatePosition()
    if (props.filterable) {
      search.value?.focus?.()
      if (activeIndex.value >= 0) {
        menu.value?.querySelector(`[data-option-index="${activeIndex.value}"]`)?.scrollIntoView?.({ block: 'nearest' })
      }
    } else {
      focusOption(activeIndex.value)
    }
  })
}

function choose(option) {
  if (!option || option.disabled) return
  const changed = !valuesEqual(option.value, props.modelValue)
  if (changed) {
    emit('update:modelValue', option.value)
    emit('change', option.value, option)
  }
  close({ restore: true })
}

function clear(event) {
  event.stopPropagation()
  if (props.disabled) return
  emit('update:modelValue', null)
  emit('change', null, null)
  nextTick(() => trigger.value?.focus?.())
}

function onOutside(event) {
  if (!trigger.value?.contains(event.target) && !menu.value?.contains(event.target)) {
    close({ restore: false })
  }
}

function onTriggerKey(event) {
  if (['ArrowDown', 'ArrowUp', 'Enter', ' '].includes(event.key)) {
    event.preventDefault()
    if (open.value) close({ restore: true })
    else show(event.key === 'ArrowUp')
  } else if (event.key === 'Escape' && open.value) {
    event.preventDefault()
    event.stopPropagation()
    close({ restore: true })
  }
}

function onMenuKey(event) {
  if (event.isComposing || composing) return
  if (event.key === 'Escape') {
    event.preventDefault()
    event.stopPropagation()
    close({ restore: true })
  } else if (event.key === 'Tab') {
    close({ restore: false })
  } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault()
    const next = stepEnabled(event.key === 'ArrowDown' ? 1 : -1)
    if (next >= 0) focusOption(next)
  } else if (event.key === 'Home' || event.key === 'End') {
    if (props.filterable && document.activeElement === search.value) return
    event.preventDefault()
    const next = firstEnabledIndex(0, event.key === 'End')
    if (next >= 0) focusOption(next)
  } else if (event.key === 'Enter' || (event.key === ' ' && document.activeElement !== search.value)) {
    event.preventDefault()
    const option = filtered.value[activeIndex.value]
    if (option && !option.disabled) choose(option)
  }
}

function onSearchInput() {
  if (composing) return
  appliedQuery.value = query.value
  activeIndex.value = firstEnabledIndex(0)
  nextTick(updatePosition)
}

function onCompositionStart() {
  composing = true
}

function onCompositionEnd() {
  composing = false
  onSearchInput()
}

watch(() => props.options, () => {
  if (open.value) nextTick(updatePosition)
}, { deep: true })

watch(() => props.disabled, value => {
  if (value) close({ restore: false })
})

onMounted(() => window.addEventListener('hashchange', close))
onBeforeUnmount(() => {
  close({ restore: false })
  window.removeEventListener('hashchange', close)
})
</script>

<template>
  <div class="ws-select-wrap">
    <button
      :id="triggerId"
      ref="trigger"
      type="button"
      class="ws-select-trigger"
      :class="{ 'has-clear': clearable && selected && !disabled }"
      :disabled="disabled"
      :aria-label="ariaLabel || undefined"
      aria-haspopup="listbox"
      :aria-expanded="open"
      :aria-controls="open ? listId : undefined"
      :aria-invalid="invalid || undefined"
      @click="open ? close({ restore: true }) : show()"
      @keydown="onTriggerKey"
    >
      <span class="ws-select-value">
        <template v-if="selected">{{ selected.label }}</template>
        <span v-else class="ws-muted">{{ placeholder }}</span>
      </span>
      <AppIcon name="chevron-down" :size="16" style="flex:none" aria-hidden="true" />
    </button>
    <button
      v-if="clearable && selected && !disabled"
      type="button"
      class="ws-icon-btn ws-select-clear"
      aria-label="清空选择"
      @click="clear"
    >
      <AppIcon name="close" :size="14" aria-hidden="true" />
    </button>
    <Teleport v-if="open" :to="teleportTo">
      <div
        :id="listId"
        ref="menu"
        class="ws-overlay-root ws-select-menu"
        :style="placement"
        role="listbox"
        :aria-label="ariaLabel || placeholder"
        @keydown="onMenuKey"
      >
        <div v-if="filterable" class="ws-select-search">
          <input
            ref="search"
            v-model="query"
            class="ws-input"
            type="search"
            autocomplete="off"
            :placeholder="filterPlaceholder || `搜索${ariaLabel || '选项'}`"
            :aria-label="filterPlaceholder || `搜索${ariaLabel || '选项'}`"
            @input="onSearchInput"
            @compositionstart="onCompositionStart"
            @compositionend="onCompositionEnd"
          />
        </div>
        <p v-if="!filtered.length" class="ws-help" style="padding:12px 10px">{{ emptyText }}</p>
        <button
          v-for="(option, index) in filtered"
          :id="`${triggerId}-opt-${index}`"
          :key="option.key"
          type="button"
          role="option"
          class="ws-select-option"
          :class="{ 'is-active': activeIndex === index }"
          :data-option-index="index"
          :disabled="option.disabled"
          :aria-disabled="option.disabled || undefined"
          :aria-selected="selected && valuesEqual(option.value, selected.value) ? 'true' : 'false'"
          :tabindex="filterable ? -1 : (activeIndex === index ? 0 : -1)"
          @pointermove="!option.disabled && (activeIndex = index)"
          @click="choose(option)"
        >
          <span class="ws-select-option-copy">
            <span>{{ option.label }}</span>
            <small v-if="option.description">{{ option.description }}</small>
          </span>
          <AppIcon v-if="selected && valuesEqual(option.value, selected.value)" name="check" :size="16" style="flex:none" aria-hidden="true" />
        </button>
      </div>
    </Teleport>
  </div>
</template>
