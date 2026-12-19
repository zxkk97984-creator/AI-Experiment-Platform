<script setup>
import { computed, nextTick, onBeforeUnmount, reactive, ref, watch } from 'vue'
import AppIcon from '../ui/AppIcon.vue'
import WsDialog from './WsDialog.vue'
import {
  bindViewportReposition,
  computeFloatingPlacement,
  getOverlayTarget,
  registerFloatingMenu,
  unregisterFloatingMenu,
} from './overlayStack.js'

const props = defineProps({
  modelValue: { type: [String, Number, Array, Object, null], default: null },
  multiple: { type: Boolean, default: false },
  options: { type: Array, default: () => [] },
  selectedOptions: { type: Array, default: () => [] },
  fetcher: { type: Function, default: null },
  debounceMs: { type: Number, default: 250 },
  minChars: { type: Number, default: 0 },
  placeholder: { type: String, default: '请选择' },
  searchPlaceholder: { type: String, default: '搜索名称、编号或来源' },
  title: { type: String, default: '选择' },
  hint: { type: String, default: '' },
  confirmLabel: { type: String, default: '确认选择' },
  cancelLabel: { type: String, default: '取消' },
  disabled: { type: Boolean, default: false },
  clearable: { type: Boolean, default: false },
  invalid: { type: Boolean, default: false },
  ariaLabel: { type: String, default: '' },
  mode: { type: String, default: 'dropdown', validator: v => ['dropdown', 'dialog'].includes(v) },
  loadOnOpen: { type: Boolean, default: true },
  idKey: { type: String, default: 'value' },
  labelKey: { type: String, default: 'label' },
  codeKey: { type: String, default: 'code' },
  metaKey: { type: String, default: 'meta' },
  sourceKey: { type: String, default: 'source' },
  emptyText: { type: String, default: '暂无候选' },
  noMatchText: { type: String, default: '没有匹配项' },
  errorText: { type: String, default: '加载失败，请重试' },
  forbiddenText: { type: String, default: '无权限查看候选项' },
  align: { type: String, default: 'left', validator: v => ['left', 'right'].includes(v) },
  id: { type: String, default: undefined },
})

const emit = defineEmits(['update:modelValue', 'change', 'search'])

const open = ref(false)
const trigger = ref(null)
const menu = ref(null)
const searchInput = ref(null)
const query = ref('')
const status = ref('idle') // idle | loading | ready | empty | no-match | error | forbidden
const remoteItems = ref([])
const activeIndex = ref(-1)
const placement = ref({})
const teleportTo = ref('body')
const draftValues = ref([])
const selectedCache = reactive(new Map())

const uid = Math.random().toString(36).slice(2, 8)
const listId = `ws-search-select-${uid}`

let composing = false
let debounceTimer = null
let controller = null
let requestSeq = 0
let unbindViewport = null

function stableKey(value) {
  if (value == null) return ''
  return `${typeof value}:${String(value)}`
}

function normalizeItem(raw) {
  if (raw == null) return null
  if (typeof raw !== 'object') {
    return { key: stableKey(raw), value: raw, label: String(raw), code: '', meta: '', source: '', disabled: false, raw }
  }
  const value = props.idKey in raw ? raw[props.idKey] : (raw.value ?? raw.id)
  return {
    key: stableKey(value),
    value,
    label: String(raw[props.labelKey] ?? raw.label ?? raw.name ?? raw.title ?? value ?? ''),
    code: String(raw[props.codeKey] ?? raw.code ?? raw.username ?? raw.student_no ?? ''),
    meta: String(raw[props.metaKey] ?? raw.meta ?? raw.department ?? raw.description ?? ''),
    source: String(raw[props.sourceKey] ?? raw.source ?? raw.role_label ?? ''),
    disabled: Boolean(raw.disabled),
    raw,
  }
}

function cacheItems(list) {
  for (const raw of list || []) {
    const item = normalizeItem(raw)
    if (item && item.key) selectedCache.set(item.key, item)
  }
}

watch(() => [props.options, props.selectedOptions], () => {
  cacheItems(props.options)
  cacheItems(props.selectedOptions)
}, { immediate: true, deep: true })

const currentValues = computed(() => {
  if (props.multiple) {
    const arr = Array.isArray(props.modelValue) ? props.modelValue : []
    const seen = new Set()
    const unique = []
    for (const val of arr) {
      const k = stableKey(val)
      if (!k || seen.has(k)) continue
      seen.add(k)
      unique.push(val)
    }
    return unique
  }
  return props.modelValue != null && props.modelValue !== '' ? [props.modelValue] : []
})

const selectedList = computed(() => currentValues.value.map(val => (
  selectedCache.get(stableKey(val)) || { key: stableKey(val), value: val, label: String(val), code: '', meta: '', source: '' }
)))

const useDeferredCommit = computed(() => props.multiple || props.mode === 'dialog')
const activeSelectionKeys = computed(() => new Set((useDeferredCommit.value ? draftValues.value : currentValues.value).map(stableKey)))

const displayedItems = computed(() => {
  if (props.fetcher) return remoteItems.value
  const all = props.options.map(normalizeItem).filter(Boolean)
  const q = query.value.trim().toLocaleLowerCase()
  if (!q) return all
  return all.filter(item => `${item.label} ${item.code} ${item.meta} ${item.source}`.toLocaleLowerCase().includes(q))
})

const effectiveStatus = computed(() => {
  if (props.fetcher) return status.value
  if (!props.options.length) return 'empty'
  if (!displayedItems.value.length) return 'no-match'
  return 'ready'
})

function itemSummary(item) {
  return [item.label, item.code || item.meta].filter(Boolean).join(' · ')
}

function itemDetail(item) {
  return [item.code, item.meta, item.source].filter(Boolean).join(' · ')
}

function cancelPendingFetch() {
  if (debounceTimer) {
    window.clearTimeout(debounceTimer)
    debounceTimer = null
  }
  if (controller) {
    controller.abort()
    controller = null
  }
}

async function runFetch(text = query.value) {
  if (!props.fetcher) return
  const q = text.trim()
  if (q.length < props.minChars) {
    cancelPendingFetch()
    remoteItems.value = []
    status.value = 'idle'
    return
  }
  cancelPendingFetch()
  const seq = ++requestSeq
  const currentController = new AbortController()
  controller = currentController
  status.value = 'loading'
  emit('search', q)
  try {
    const result = await props.fetcher(q, { signal: currentController.signal })
    if (seq !== requestSeq || currentController.signal.aborted) return
    if (result && typeof result === 'object' && !Array.isArray(result) && result.forbidden) {
      remoteItems.value = []
      status.value = 'forbidden'
      return
    }
    const rawList = Array.isArray(result) ? result : (Array.isArray(result?.items) ? result.items : [])
    const items = rawList.map(normalizeItem).filter(Boolean)
    cacheItems(rawList)
    remoteItems.value = items
    if (!items.length) status.value = q ? 'no-match' : 'empty'
    else status.value = 'ready'
    activeIndex.value = items.findIndex(item => !item.disabled)
  } catch (error) {
    if (seq !== requestSeq || currentController.signal.aborted || error?.code === 'ERR_CANCELED' || error?.name === 'AbortError') return
    remoteItems.value = []
    const code = error?.response?.status
    status.value = code === 403 ? 'forbidden' : 'error'
  } finally {
    if (seq === requestSeq) {
      controller = null
      nextTick(updatePosition)
    }
  }
}

function scheduleFetch() {
  if (composing || !props.fetcher) return
  cancelPendingFetch()
  const q = query.value.trim()
  if (q.length < props.minChars) {
    remoteItems.value = []
    status.value = 'idle'
    return
  }
  status.value = 'loading'
  debounceTimer = window.setTimeout(() => runFetch(query.value), props.debounceMs)
}

function updatePosition() {
  if (!open.value || props.mode === 'dialog' || !trigger.value) return
  placement.value = computeFloatingPlacement(trigger.value, {
    minWidth: Math.max(260, trigger.value.getBoundingClientRect().width),
    estimatedHeight: 320,
    maxHeight: 380,
    align: props.align,
    gap: 6,
    edge: 12,
  })
}

function close({ restore = false } = {}) {
  if (!open.value) return
  open.value = false
  composing = false
  cancelPendingFetch()
  requestSeq += 1
  query.value = ''
  activeIndex.value = -1
  document.removeEventListener('pointerdown', onOutside, true)
  unbindViewport?.()
  unbindViewport = null
  unregisterFloatingMenu(close)
  if (restore && props.mode === 'dropdown') nextTick(() => trigger.value?.focus?.())
}

function show() {
  if (props.disabled) return
  draftValues.value = [...currentValues.value]
  query.value = ''
  open.value = true
  if (props.mode === 'dropdown') {
    teleportTo.value = getOverlayTarget()
    registerFloatingMenu(close)
    document.addEventListener('pointerdown', onOutside, true)
    unbindViewport = bindViewportReposition(updatePosition)
  }
  if (props.fetcher) {
    remoteItems.value = []
    if (props.loadOnOpen && props.minChars === 0) runFetch('')
    else status.value = 'idle'
  }
  nextTick(() => {
    updatePosition()
    searchInput.value?.focus?.()
  })
}

function toggleItem(item) {
  if (!item || item.disabled) return
  selectedCache.set(item.key, item)
  if (!useDeferredCommit.value) {
    emit('update:modelValue', item.value)
    emit('change', item.value, item.raw)
    close({ restore: true })
    return
  }
  if (props.multiple) {
    const exists = draftValues.value.some(v => stableKey(v) === item.key)
    draftValues.value = exists
      ? draftValues.value.filter(v => stableKey(v) !== item.key)
      : [...draftValues.value, item.value]
  } else {
    draftValues.value = [item.value]
  }
}

function confirmSelection() {
  if (props.multiple) {
    const seen = new Set()
    const unique = []
    for (const val of draftValues.value) {
      const k = stableKey(val)
      if (!k || seen.has(k)) continue
      seen.add(k)
      unique.push(val)
    }
    const items = unique.map(val => selectedCache.get(stableKey(val))?.raw ?? val)
    emit('update:modelValue', unique)
    emit('change', unique, items)
  } else {
    const val = draftValues.value[0] ?? null
    const raw = val != null ? (selectedCache.get(stableKey(val))?.raw ?? val) : null
    emit('update:modelValue', val)
    emit('change', val, raw)
  }
  close({ restore: true })
}

function cancelSelection() {
  draftValues.value = [...currentValues.value]
  close({ restore: true })
}

function clear(event) {
  event.stopPropagation()
  if (props.disabled) return
  if (props.multiple) {
    emit('update:modelValue', [])
    emit('change', [], [])
  } else {
    emit('update:modelValue', null)
    emit('change', null, null)
  }
  nextTick(() => trigger.value?.focus?.())
}

function onOutside(event) {
  if (!trigger.value?.contains(event.target) && !menu.value?.contains(event.target)) {
    cancelSelection()
  }
}

function onCompositionStart() {
  composing = true
  cancelPendingFetch()
}

function onCompositionEnd() {
  composing = false
  if (props.fetcher) scheduleFetch()
}

function onInput() {
  if (composing) return
  activeIndex.value = displayedItems.value.findIndex(item => !item.disabled)
  if (props.fetcher) scheduleFetch()
}

function onSearchKey(event) {
  if (event.isComposing || composing) return
  const list = displayedItems.value
  if (event.key === 'Escape') {
    event.preventDefault()
    event.stopPropagation()
    cancelSelection()
  } else if (event.key === 'ArrowDown' && list.length) {
    event.preventDefault()
    let idx = activeIndex.value
    for (let i = 0; i < list.length; i += 1) {
      idx = (idx + 1 + list.length) % list.length
      if (!list[idx].disabled) { activeIndex.value = idx; break }
    }
  } else if (event.key === 'ArrowUp' && list.length) {
    event.preventDefault()
    let idx = activeIndex.value
    for (let i = 0; i < list.length; i += 1) {
      idx = (idx - 1 + list.length) % list.length
      if (!list[idx].disabled) { activeIndex.value = idx; break }
    }
  } else if (event.key === 'Enter' && list.length && activeIndex.value >= 0) {
    event.preventDefault()
    toggleItem(list[activeIndex.value])
  }
}

function onDialogToggle(next) {
  if (!next) cancelSelection()
}

watch(() => props.disabled, value => { if (value) close({ restore: false }) })
onBeforeUnmount(() => close({ restore: false }))

defineExpose({ open: show, close: cancelSelection })
</script>

<template>
  <div class="ws-select-wrap">
    <button
      :id="id"
      ref="trigger"
      type="button"
      class="ws-select-trigger"
      :class="{ 'has-clear': clearable && selectedList.length && !disabled }"
      :disabled="disabled"
      :aria-label="ariaLabel || title || placeholder"
      :aria-haspopup="mode === 'dialog' ? 'dialog' : 'listbox'"
      :aria-expanded="open"
      :aria-invalid="invalid || undefined"
      @click="open ? cancelSelection() : show()"
    >
      <span v-if="multiple && selectedList.length" class="ws-select-tags">
        <span v-for="item in selectedList" :key="item.key" class="ws-select-tag">{{ item.label }}</span>
      </span>
      <span v-else-if="selectedList.length" class="ws-select-value">{{ itemSummary(selectedList[0]) }}</span>
      <span v-else class="ws-select-value ws-muted">{{ placeholder }}</span>
      <AppIcon name="chevron-down" :size="16" style="flex:none" aria-hidden="true" />
    </button>
    <button
      v-if="clearable && selectedList.length && !disabled"
      type="button"
      class="ws-icon-btn ws-select-clear"
      aria-label="清空选择"
      @click="clear"
    >
      <AppIcon name="close" :size="14" aria-hidden="true" />
    </button>

    <WsDialog
      v-if="mode === 'dialog'"
      :model-value="open"
      :title="title"
      size="form"
      @update:model-value="onDialogToggle"
    >
      <div class="ws-search-modal-input">
        <input
          ref="searchInput"
          v-model="query"
          type="text"
          autocomplete="off"
          :placeholder="searchPlaceholder"
          :aria-label="searchPlaceholder"
          @input="onInput"
          @compositionstart="onCompositionStart"
          @compositionend="onCompositionEnd"
          @keydown="onSearchKey"
        />
        <AppIcon name="search" :size="17" aria-hidden="true" />
      </div>
      <div :id="listId" class="ws-search-modal-list" role="listbox" :aria-multiselectable="multiple || undefined" :aria-label="title">
        <p v-if="effectiveStatus === 'loading'" class="ws-help" role="status" style="padding:16px 4px">正在加载候选项…</p>
        <p v-else-if="effectiveStatus === 'idle'" class="ws-help" style="padding:16px 4px">请输入关键词开始搜索。</p>
        <p v-else-if="effectiveStatus === 'forbidden'" class="ws-error" role="alert" style="padding:16px 4px">{{ forbiddenText }}</p>
        <div v-else-if="effectiveStatus === 'error'" class="ws-empty" style="min-height:140px">
          <strong>{{ errorText }}</strong>
          <button type="button" class="ws-btn ws-btn-sm" @click="runFetch(query)">重试</button>
        </div>
        <p v-else-if="effectiveStatus === 'empty'" class="ws-help" style="padding:16px 4px">{{ emptyText }}</p>
        <p v-else-if="effectiveStatus === 'no-match'" class="ws-help" style="padding:16px 4px">{{ noMatchText }}</p>
        <button
          v-for="(item, index) in displayedItems"
          :key="item.key"
          type="button"
          role="option"
          class="ws-select-option"
          :class="{ 'is-active': activeIndex === index }"
          :disabled="item.disabled"
          :aria-selected="activeSelectionKeys.has(item.key) ? 'true' : 'false'"
          @mouseenter="!item.disabled && (activeIndex = index)"
          @click="toggleItem(item)"
        >
          <span class="ws-select-option-copy">
            <span>{{ item.label }}</span>
            <small v-if="itemDetail(item)">{{ itemDetail(item) }}</small>
          </span>
          <AppIcon v-if="activeSelectionKeys.has(item.key)" name="check" :size="16" style="flex:none" aria-hidden="true" />
        </button>
      </div>
      <p v-if="hint" class="ws-help" style="margin-top:12px">{{ hint }}</p>
      <template #footer>
        <button type="button" class="ws-btn ws-btn-ghost" data-cancel @click="cancelSelection">{{ cancelLabel }}</button>
        <button type="button" class="ws-btn ws-btn-primary" @click="confirmSelection">{{ confirmLabel }}</button>
      </template>
    </WsDialog>

    <Teleport v-else :to="teleportTo" :disabled="!open">
      <div
        v-if="open"
        :id="listId"
        ref="menu"
        class="ws-overlay-root ws-select-menu"
        :style="placement"
        role="listbox"
        :aria-multiselectable="multiple || undefined"
        :aria-label="ariaLabel || placeholder"
      >
        <div class="ws-select-search">
          <input
            ref="searchInput"
            v-model="query"
            class="ws-input"
            type="text"
            autocomplete="off"
            :placeholder="searchPlaceholder"
            :aria-label="searchPlaceholder"
            @input="onInput"
            @compositionstart="onCompositionStart"
            @compositionend="onCompositionEnd"
            @keydown="onSearchKey"
          />
        </div>
        <p v-if="effectiveStatus === 'loading'" class="ws-help" role="status" style="padding:12px 10px">正在搜索…</p>
        <p v-else-if="effectiveStatus === 'idle'" class="ws-help" style="padding:12px 10px">请输入关键词搜索。</p>
        <p v-else-if="effectiveStatus === 'forbidden'" class="ws-error" role="alert" style="padding:12px 10px">{{ forbiddenText }}</p>
        <div v-else-if="effectiveStatus === 'error'" class="ws-empty" style="min-height:110px;padding:16px 10px">
          <span>{{ errorText }}</span>
          <button type="button" class="ws-btn ws-btn-sm" @click="runFetch(query)">重试</button>
        </div>
        <p v-else-if="effectiveStatus === 'empty'" class="ws-help" style="padding:12px 10px">{{ emptyText }}</p>
        <p v-else-if="effectiveStatus === 'no-match'" class="ws-help" style="padding:12px 10px">{{ noMatchText }}</p>
        <button
          v-for="(item, index) in displayedItems"
          :key="item.key"
          type="button"
          role="option"
          class="ws-select-option"
          :class="{ 'is-active': activeIndex === index }"
          :disabled="item.disabled"
          :aria-selected="activeSelectionKeys.has(item.key) ? 'true' : 'false'"
          @mouseenter="!item.disabled && (activeIndex = index)"
          @click="toggleItem(item)"
        >
          <span class="ws-select-option-copy">
            <span>{{ item.label }}</span>
            <small v-if="itemDetail(item)">{{ itemDetail(item) }}</small>
          </span>
          <AppIcon v-if="activeSelectionKeys.has(item.key)" name="check" :size="16" style="flex:none" aria-hidden="true" />
        </button>
        <div v-if="multiple" class="ws-dialog-foot" style="min-height:auto;padding:8px 4px 2px;margin-top:6px">
          <button type="button" class="ws-btn ws-btn-sm ws-btn-ghost" @click="cancelSelection">{{ cancelLabel }}</button>
          <button type="button" class="ws-btn ws-btn-sm ws-btn-primary" @click="confirmSelection">{{ confirmLabel }}</button>
        </div>
      </div>
    </Teleport>
  </div>
</template>
