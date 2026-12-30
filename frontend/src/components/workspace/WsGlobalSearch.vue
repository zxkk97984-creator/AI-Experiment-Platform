<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import AppIcon from '../ui/AppIcon.vue'
import WsDialog from './WsDialog.vue'
import { searchAPI } from '../../api/search.js'
import { useAuthStore } from '../../stores/auth.js'
import { requestNavigation } from '../../composables/useLeaveGuard.js'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  title: { type: String, default: '全局搜索' },
  placeholder: { type: String, default: '搜索课程、任务或记录（至少 2 个字）' },
  allowedPrefixes: { type: Array, required: true },
  minChars: { type: Number, default: 2 },
  debounceMs: { type: Number, default: 250 },
  groupLabels: {
    type: Object,
    default: () => ({
      courses: '课程',
      assignments: '作业',
      exams: '考试',
      experiments: '实验',
      students: '学生',
      submissions: '提交',
    }),
  },
  actionLabels: {
    type: Object,
    default: () => ({
      courses: '打开课程',
      assignments: '查看作业',
      exams: '查看考试',
      experiments: '查看实验',
      students: '查看用户',
      submissions: '查看提交',
    }),
  },
  enableShortcut: { type: Boolean, default: true },
})

const emit = defineEmits(['update:modelValue', 'select'])

const router = useRouter()
const auth = useAuthStore()

const inputRef = ref(null)
const listRef = ref(null)
const query = ref('')
const loading = ref(false)
const error = ref(false)
const results = ref(null)
const activeIndex = ref(-1)
const listId = `ws-global-search-${Math.random().toString(36).slice(2, 8)}`

let composing = false
let timer = null
let controller = null
let seq = 0

function isAllowedRoute(route) {
  if (typeof route !== 'string' || !route.startsWith('/') || route.startsWith('//')) return false
  return props.allowedPrefixes.some(prefix => route === prefix || route.startsWith(`${prefix}/`) || route.startsWith(`${prefix}?`))
}

const flatResults = computed(() => {
  if (!results.value || typeof results.value !== 'object') return []
  const items = []
  for (const [group, list] of Object.entries(results.value)) {
    if (!Array.isArray(list)) continue
    for (const item of list) {
      if (!isAllowedRoute(item?.route)) continue
      items.push({ ...item, group })
    }
  }
  return items
})

function cancelPending() {
  if (timer) {
    window.clearTimeout(timer)
    timer = null
  }
  if (controller) {
    controller.abort()
    controller = null
  }
}

function resetState({ clearQuery = false } = {}) {
  cancelPending()
  seq += 1
  loading.value = false
  error.value = false
  results.value = null
  activeIndex.value = -1
  if (clearQuery) query.value = ''
}

function close() {
  composing = false
  resetState({ clearQuery: true })
  emit('update:modelValue', false)
}

function scheduleSearch() {
  if (composing) return
  resetState()
  if (query.value.trim().length < props.minChars) return
  loading.value = true
  timer = window.setTimeout(runSearch, props.debounceMs)
}

async function runSearch() {
  const q = query.value.trim()
  if (composing || q.length < props.minChars) return
  cancelPending()
  const ticket = ++seq
  const current = new AbortController()
  controller = current
  const expectedUserId = auth.user?.id ?? null
  const expectedRole = auth.role
  loading.value = true
  error.value = false
  try {
    const { data } = await searchAPI.global(q, { signal: current.signal })
    if (ticket !== seq || current.signal.aborted) return
    if ((auth.user?.id ?? null) !== expectedUserId || auth.role !== expectedRole) return
    results.value = data || {}
    activeIndex.value = flatResults.value.length ? 0 : -1
  } catch (err) {
    if (ticket !== seq || current.signal.aborted || err?.code === 'ERR_CANCELED' || err?.name === 'AbortError') return
    error.value = true
  } finally {
    if (ticket === seq) {
      loading.value = false
      controller = null
    }
  }
}

function openItem(item) {
  if (!item || !isAllowedRoute(item.route)) return
  const target = item.route
  close()
  emit('select', item)
  requestNavigation(() => router.push(target), { actionLabel: '打开搜索结果' })
}

function resultSubtitle(item) {
  return [item.subtitle, item.meta].filter(Boolean).join(' · ')
}

function onCompositionStart() {
  composing = true
  cancelPending()
}

function onCompositionEnd() {
  composing = false
  scheduleSearch()
}

function onInputKeydown(event) {
  if (event.isComposing || composing) return
  const items = flatResults.value
  if (event.key === 'ArrowDown' && items.length) {
    event.preventDefault()
    activeIndex.value = (activeIndex.value + 1 + items.length) % items.length
    nextTick(() => listRef.value?.querySelector('.is-active')?.scrollIntoView?.({ block: 'nearest' }))
  } else if (event.key === 'ArrowUp' && items.length) {
    event.preventDefault()
    activeIndex.value = (activeIndex.value - 1 + items.length) % items.length
    nextTick(() => listRef.value?.querySelector('.is-active')?.scrollIntoView?.({ block: 'nearest' }))
  } else if (event.key === 'Enter') {
    if (items.length && activeIndex.value >= 0) {
      event.preventDefault()
      openItem(items[activeIndex.value])
    } else if (query.value.trim().length >= props.minChars && !loading.value) {
      event.preventDefault()
      runSearch()
    }
  }
}

function onGlobalKeydown(event) {
  if (!props.enableShortcut) return
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
    event.preventDefault()
    emit('update:modelValue', !props.modelValue)
  }
}

watch(() => props.modelValue, open => {
  if (open) {
    if (query.value.trim().length >= props.minChars && !results.value && !loading.value) {
      scheduleSearch()
    }
    nextTick(() => inputRef.value?.focus?.())
  } else {
    composing = false
    resetState({ clearQuery: true })
  }
})

// Clear search query and cached results on logout or role/user switch.
watch(() => [auth.user?.id ?? null, auth.role], () => {
  resetState({ clearQuery: true })
  if (props.modelValue) emit('update:modelValue', false)
})

onMounted(() => document.addEventListener('keydown', onGlobalKeydown))
onBeforeUnmount(() => {
  cancelPending()
  document.removeEventListener('keydown', onGlobalKeydown)
})
</script>

<template>
  <WsDialog
    :model-value="modelValue"
    :title="title"
    size="form"
    @update:model-value="val => !val && close()"
  >
    <div class="ws-search-modal-input">
      <input
        ref="inputRef"
        v-model="query"
        type="text"
        role="combobox"
        data-autofocus
        autocomplete="off"
        :aria-label="title"
        :aria-controls="listId"
        :aria-expanded="flatResults.length > 0"
        aria-autocomplete="list"
        :placeholder="placeholder"
        @input="scheduleSearch"
        @compositionstart="onCompositionStart"
        @compositionend="onCompositionEnd"
        @keydown="onInputKeydown"
      />
      <AppIcon name="search" :size="18" style="color:var(--ws-muted);flex:none" aria-hidden="true" />
    </div>
    <div :id="listId" ref="listRef" class="ws-search-modal-list" role="listbox" aria-label="搜索结果">
      <p v-if="loading" class="ws-help" role="status" style="padding:18px 4px">正在搜索…</p>
      <div v-else-if="error" class="ws-empty" style="min-height:130px">
        <strong>搜索暂时失败</strong>
        <p>请检查网络后重试。</p>
        <button type="button" class="ws-btn ws-btn-sm" @click="runSearch">重试</button>
      </div>
      <p v-else-if="query.trim().length >= minChars && results && !flatResults.length" class="ws-help" style="padding:18px 4px">
        没有找到匹配的内容。
      </p>
      <p v-else-if="query.trim().length < minChars" class="ws-help" style="padding:18px 4px">
        输入至少 {{ minChars }} 个字开始搜索当前身份可见的内容。
      </p>
      <template v-for="(item, index) in flatResults" :key="`${item.group}-${item.id ?? index}-${item.route}`">
        <div v-if="index === 0 || flatResults[index - 1].group !== item.group" class="ws-search-group-label">
          {{ groupLabels[item.group] || item.group }}
        </div>
        <button
          type="button"
          role="option"
          class="ws-search-row"
          :class="{ 'is-active': activeIndex === index }"
          :aria-selected="activeIndex === index"
          @mouseenter="activeIndex = index"
          @click="openItem(item)"
        >
          <span class="ws-search-row-main">
            <strong>{{ item.title || item.name || item.label }}</strong>
            <small v-if="resultSubtitle(item)">{{ resultSubtitle(item) }}</small>
          </span>
          <span class="ws-search-row-action">{{ actionLabels[item.group] || '查看' }}</span>
        </button>
      </template>
    </div>
    <template #footer>
      <div class="ws-search-hints is-leading">
        <span>上下键选择</span>
        <span>回车打开</span>
        <span>Esc 关闭</span>
      </div>
    </template>
  </WsDialog>
</template>
