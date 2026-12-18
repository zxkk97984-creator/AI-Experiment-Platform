<script>
let activeSelectClose = null
</script>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import AppIcon from '../../ui/AppIcon.vue'

const props = defineProps({
  modelValue: { type: [String, Number, Boolean, Object, null], default: null },
  options: { type: Array, default: () => [] },
  placeholder: { type: String, default: '请选择' },
  disabled: { type: Boolean, default: false },
  filterable: { type: Boolean, default: false },
  ariaLabel: { type: String, default: '' },
  invalid: { type: Boolean, default: false },
  clearable: { type: Boolean, default: false },
})
const emit = defineEmits(['update:modelValue', 'change'])
const open = ref(false)
const trigger = ref(null)
const menu = ref(null)
const search = ref(null)
const query = ref('')
const active = ref(0)
const placement = ref({})
const listId = `ta-select-${Math.random().toString(36).slice(2, 8)}`

const normalized = computed(() => props.options.map((option, index) => {
  if (option && typeof option === 'object' && 'value' in option) return { key: `o-${index}`, value: option.value, label: option.label ?? String(option.value ?? ''), description: option.description || option.hint || '', disabled: Boolean(option.disabled) }
  return { key: `o-${index}`, value: option, label: String(option ?? ''), description: '', disabled: false }
}))
const filtered = computed(() => {
  const q = query.value.trim().toLocaleLowerCase()
  if (!q) return normalized.value
  return normalized.value.filter(o => `${o.label} ${o.description}`.toLocaleLowerCase().includes(q))
})
const selected = computed(() => normalized.value.find(o => Object.is(o.value, props.modelValue) || (o.value != null && props.modelValue != null && String(o.value) === String(props.modelValue))))

function updatePosition() {
  if (!open.value || !trigger.value) return
  const rect = trigger.value.getBoundingClientRect()
  const gap = 6
  const edge = 12
  const width = Math.max(180, rect.width)
  const estimated = Math.min(320, Math.max(1, filtered.value.length) * 46 + 54)
  const below = window.innerHeight - rect.bottom - edge
  const above = rect.top - edge
  const placeAbove = below < Math.min(estimated, 190) && above > below
  placement.value = {
    position: 'fixed', left: `${Math.max(edge, Math.min(rect.left, window.innerWidth - width - edge))}px`, width: `${width}px`,
    top: placeAbove ? 'auto' : `${rect.bottom + gap}px`, bottom: placeAbove ? `${window.innerHeight - rect.top + gap}px` : 'auto',
    maxHeight: `${Math.max(120, Math.min(344, (placeAbove ? above : below) - gap))}px`,
  }
}
function close({ restore = false } = {}) {
  if (!open.value) return
  open.value = false
  query.value = ''
  document.removeEventListener('pointerdown', onOutside, true)
  window.removeEventListener('resize', updatePosition)
  window.removeEventListener('scroll', updatePosition, true)
  if (activeSelectClose === close) activeSelectClose = null
  if (restore) nextTick(() => trigger.value?.focus())
}
function enabledIndex(start = 0, fromEnd = false) {
  const list = filtered.value
  if (!list.length) return -1
  if (fromEnd) return list.findLastIndex(o => !o.disabled)
  for (let i = Math.max(0, start); i < list.length; i += 1) if (!list[i].disabled) return i
  return -1
}
function focusOption(index) {
  nextTick(() => menu.value?.querySelector(`[data-index="${index}"]`)?.focus())
}
function show(fromEnd = false) {
  if (props.disabled || !normalized.value.length) return
  if (activeSelectClose && activeSelectClose !== close) activeSelectClose()
  activeSelectClose = close
  query.value = ''
  open.value = true
  const selectedIndex = normalized.value.findIndex(o => o.value === props.modelValue)
  active.value = enabledIndex(selectedIndex >= 0 ? selectedIndex : 0, fromEnd)
  document.addEventListener('pointerdown', onOutside, true)
  window.addEventListener('resize', updatePosition)
  window.addEventListener('scroll', updatePosition, true)
  nextTick(() => {
    updatePosition()
    if (props.filterable) search.value?.focus()
    else focusOption(active.value)
  })
}
function choose(option) {
  if (!option || option.disabled) return
  emit('update:modelValue', option.value)
  emit('change', option.value, option)
  close({ restore: true })
}
function clear(event) {
  event.stopPropagation()
  emit('update:modelValue', null)
  emit('change', null, null)
}
function onOutside(event) {
  if (!trigger.value?.contains(event.target) && !menu.value?.contains(event.target)) close()
}
function onTriggerKey(event) {
  if (['ArrowDown', 'ArrowUp', 'Enter', ' '].includes(event.key)) {
    event.preventDefault()
    if (open.value) close({ restore: true })
    else show(event.key === 'ArrowUp')
  } else if (event.key === 'Escape' && open.value) { event.preventDefault(); close({ restore: true }) }
}
function onMenuKey(event) {
  const items = [...(menu.value?.querySelectorAll('[role="option"]:not(:disabled)') || [])]
  const index = items.indexOf(document.activeElement)
  if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); close({ restore: true }) }
  else if (event.key === 'Tab') { event.preventDefault(); close({ restore: true }) }
  else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault()
    if (items.length) items[(index + (event.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length]?.focus()
  } else if (event.key === 'Home' || event.key === 'End') {
    event.preventDefault(); items[event.key === 'Home' ? 0 : items.length - 1]?.focus()
  } else if (event.key === 'Enter' && document.activeElement?.dataset?.index != null) {
    event.preventDefault(); choose(filtered.value[Number(document.activeElement.dataset.index)])
  }
}
function onSearchKey(event) {
  if (event.key === 'ArrowDown' && filtered.value.length) {
    event.preventDefault(); active.value = enabledIndex(0); focusOption(active.value)
  } else if (event.key === 'Enter' && filtered.value.length) {
    event.preventDefault(); choose(filtered.value[enabledIndex(0)])
  }
}
function onSearchInput() {
  active.value = enabledIndex(0)
  nextTick(() => {
    updatePosition()
    if (!props.filterable) focusOption(active.value)
  })
}
watch(() => props.options, () => updatePosition(), { deep: true })
watch(() => props.disabled, value => { if (value) close() })
onMounted(() => window.addEventListener('hashchange', close))
onBeforeUnmount(() => {
  close()
  window.removeEventListener('hashchange', close)
})
const triggerId = `ta-select-trigger-${Math.random().toString(36).slice(2, 8)}`
</script>

<template>
  <div class="ta-select-wrap">
    <button :id="triggerId" ref="trigger" type="button" class="ta-input" style="display:flex;align-items:center;justify-content:space-between;gap:8px;text-align:left" :disabled="disabled" :aria-label="ariaLabel || undefined" aria-haspopup="listbox" :aria-expanded="open" :aria-controls="listId" :aria-invalid="invalid || undefined" @click="open ? close({ restore: true }) : show()" @keydown="onTriggerKey">
      <span style="min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">
        <template v-if="selected">{{ selected.label }}</template><template v-else><span class="ta-muted">{{ placeholder }}</span></template>
      </span>
      <AppIcon name="chevron-down" :size="16" style="flex:none" />
    </button>
    <button v-if="clearable && selected && !disabled" type="button" class="ta-icon-button" style="position:absolute;right:30px;top:50%;transform:translateY(-50%);width:26px;height:26px" aria-label="清空选择" @click="clear"><AppIcon name="close" :size="14" /></button>
    <Teleport to="#teacher-overlay-root">
      <div v-if="open" :id="listId" ref="menu" class="ta-overlay-root ta-select-menu" :style="placement" role="listbox" :aria-label="ariaLabel || placeholder" @keydown="onMenuKey">
        <div v-if="filterable" style="padding:5px 5px 7px">
          <input ref="search" v-model="query" class="ta-input" type="search" :placeholder="`搜索${ariaLabel || '选项'}`" :aria-label="`搜索${ariaLabel || '选项'}`" @input="onSearchInput" @keydown="onSearchKey" />
        </div>
        <p v-if="!filtered.length" class="ta-help" style="padding:12px 10px">没有匹配的选项。</p>
        <button v-for="(option, index) in filtered" :id="`${triggerId}-opt-${index}`" :key="option.key" type="button" role="option" class="ta-select-option" :data-index="index" :disabled="option.disabled" :aria-selected="selected && option.value === selected.value" :tabindex="filterable ? -1 : 0" @click="choose(option)">
          <span style="min-width:0"><span style="display:block">{{ option.label }}</span><small v-if="option.description">{{ option.description }}</small></span>
          <AppIcon v-if="selected && option.value === selected.value" name="check" :size="16" />
        </button>
      </div>
    </Teleport>
  </div>
</template>
