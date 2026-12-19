<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import AppIcon from '../ui/AppIcon.vue'
import TeacherPagination from '../teacher/TeacherPagination.vue'
import { vDialogFocus } from '../../directives/dialogFocus.js'
import { createLatestRequestGuard } from '../../utils/latestRequest.js'
import {
  getOverlayLayerZIndex,
  popOverlayLayer,
  pushOverlayLayer,
} from '../workspace/overlayStack.js'

const props = defineProps({
  title: { type: String, required: true },
  fetchPage: { type: Function, required: true },
  selected: { type: Array, default: () => [] },
  multiple: { type: Boolean, default: false },
  label: { type: Function, required: true },
  disabledReason: { type: Function, default: () => '' },
  searchPlaceholder: { type: String, default: '输入名称搜索' },
  // 追加的辨识信息（第二行）：课程编号、负责人、身份或班级编码等。旧调用不传时保持单行。
  meta: { type: Function, default: null },
  emptyText: { type: String, default: '没有匹配的候选，请调整搜索条件。' },
  emptyNoDataText: { type: String, default: '' },
  // 可选：覆盖搜索框下方提示、表头列标题、底部范围说明与副标题；旧调用不传时保持原样。
  hint: { type: String, default: '' },
  columnLabel: { type: String, default: '候选（名称 / 编号与身份）' },
  footerNote: { type: String, default: '' },
  hideKicker: { type: Boolean, default: false },
})
const emit = defineEmits(['confirm', 'close'])
const pageSize = 20
const query = ref(''), rows = ref([]), page = ref(1), total = ref(0)
const loading = ref(false), error = ref('')
const searchInput = ref(null)
const chosen = ref(new Map(props.selected.map(row => [Number(row.id), row])))
const selectedRows = computed(() => [...chosen.value.values()])
const pageCount = computed(() => Math.max(1, Math.ceil(total.value / pageSize)))
const guard = createLatestRequestGuard()
let timer, pendingPage = 1
let composing = false
const titleId = `candidate-title-${Math.random().toString(36).slice(2, 8)}`
const activeRole = typeof document !== 'undefined'
  ? (document.getElementById('app-overlay-root')?.getAttribute('data-role')
    || document.getElementById('teacher-overlay-root')?.getAttribute('data-role')
    || document.querySelector('.ws-shell')?.getAttribute('data-role')
    || undefined)
  : undefined
const teleportTarget = (() => {
  if (typeof document === 'undefined') return 'body'
  if (activeRole && activeRole !== 'teacher' && document.getElementById('app-overlay-root')) {
    return '#app-overlay-root'
  }
  return document.getElementById('teacher-overlay-root') ? '#teacher-overlay-root' : 'body'
})()
const overlayToken = Symbol('paged-candidate-dialog')
const zIndex = ref(1010)
const effectiveEmptyText = computed(() => (
  !query.value.trim() && props.emptyNoDataText ? props.emptyNoDataText : props.emptyText
))

function metaText(row) {
  if (typeof props.meta !== 'function') return ''
  const value = props.meta(row)
  if (Array.isArray(value)) return value.filter(Boolean).join(' · ')
  return value ? String(value) : ''
}
function rowDisabled(row) {
  return loading.value || !!error.value || !!props.disabledReason(row)
}

async function load(nextPage = 1) {
  clearTimeout(timer)
  const ticket = guard.begin()
  pendingPage = nextPage
  loading.value = true; error.value = ''
  try {
    const { data } = await props.fetchPage({ page: nextPage, page_size: pageSize, q: query.value.trim() || undefined })
    if (!guard.isLatest(ticket)) return
    rows.value = data.items || []
    total.value = Number(data.total ?? rows.value.length)
    page.value = nextPage
    for (const row of rows.value) {
      if (chosen.value.has(Number(row.id))) chosen.value.set(Number(row.id), row)
    }
  } catch (e) {
    if (guard.isLatest(ticket)) {
      error.value = e.response?.status === 403
        ? (e.response?.data?.detail?.message || '无权限查看该候选列表')
        : (e.response?.data?.detail?.message || '候选列表加载失败，请重试')
    }
  } finally {
    if (guard.isLatest(ticket)) loading.value = false
  }
}
function toggle(row) {
  if (rowDisabled(row)) return
  const id = Number(row.id)
  if (!props.multiple) chosen.value = new Map([[id, row]])
  else if (chosen.value.has(id)) chosen.value.delete(id)
  else chosen.value.set(id, row)
}
function confirm() {
  if (loading.value || error.value || selectedRows.value.some(row => props.disabledReason(row))) return
  emit('confirm', selectedRows.value)
}
async function remove(row) {
  chosen.value.delete(Number(row.id))
  await nextTick()
  searchInput.value?.focus()
}
function invalidateForInput() {
  guard.invalidate(); clearTimeout(timer)
  loading.value = true; error.value = ''; pendingPage = 1
}
function scheduleSearch() {
  invalidateForInput()
  timer = setTimeout(() => load(1), 250)
}
function onCompositionStart() {
  composing = true
  invalidateForInput()
}
function onCompositionEnd() {
  composing = false
  scheduleSearch()
}
watch(query, () => {
  if (composing) { invalidateForInput(); return }
  scheduleSearch()
})
onMounted(() => {
  pushOverlayLayer(overlayToken)
  zIndex.value = getOverlayLayerZIndex(overlayToken, 1010)
  load()
})
onBeforeUnmount(() => {
  clearTimeout(timer)
  guard.invalidate()
  popOverlayLayer(overlayToken)
})
</script>

<template>
  <Teleport :to="teleportTarget">
    <div
      class="candidate-backdrop ta-overlay-root"
      :class="{ 'ws-overlay-root': activeRole && activeRole !== 'teacher' }"
      :data-role="activeRole"
      :style="{ zIndex }"
      @mousedown.self="emit('close')"
    >
      <section v-dialog-focus class="candidate-dialog" role="dialog" aria-modal="true" :aria-labelledby="titleId" tabindex="-1" @keydown.esc.stop="emit('close')">
        <header class="candidate-head">
          <div>
            <p v-if="!hideKicker" class="candidate-kicker">选择</p>
            <h2 :id="titleId">{{ title }}</h2>
          </div>
          <button type="button" class="candidate-close" aria-label="关闭选择窗口" @click="emit('close')">×</button>
        </header>
        <div class="candidate-body">
          <label class="candidate-search">
            <AppIcon name="search" :size="17" />
            <input ref="searchInput" v-model="query" type="search" :aria-label="`搜索${title}`" :placeholder="searchPlaceholder" autocomplete="off" @compositionstart="onCompositionStart" @compositionend="onCompositionEnd" @keydown.enter.prevent />
          </label>
          <p class="candidate-hint">{{ hint || searchPlaceholder }}</p>
          <section class="candidate-selected" aria-label="已选项目">
            <p>已选 {{ selectedRows.length }} 项<small v-if="!multiple && selectedRows.length">，确认后才会带回上一步。</small></p>
            <ul v-if="selectedRows.length">
              <li v-for="row in selectedRows" :key="row.id">
                <span class="candidate-selected-copy">
                  <strong>{{ label(row) }}</strong>
                  <small v-if="metaText(row)">{{ metaText(row) }}</small>
                </span>
                <button type="button" :aria-label="`移除${label(row)}`" @click="remove(row)">移除</button>
              </li>
            </ul>
          </section>
          <p v-if="error" class="candidate-error" role="alert">{{ error }} <button type="button" class="candidate-retry" @click="load(pendingPage)">重试</button></p>
          <p v-if="loading" class="candidate-status" role="status">正在加载候选…</p>
          <div class="candidate-columns" aria-hidden="true"><span>选择</span><span>{{ columnLabel }}</span></div>
          <div class="candidate-results" :aria-busy="loading">
            <label v-for="row in rows" :key="row.id" class="candidate-row" :class="{ 'is-chosen': chosen.has(Number(row.id)), 'is-disabled': rowDisabled(row) }">
              <input :type="multiple ? 'checkbox' : 'radio'" name="candidate" :checked="chosen.has(Number(row.id))" :disabled="rowDisabled(row)" @change="toggle(row)" />
              <span class="candidate-row-copy">
                <strong class="candidate-row-main">{{ label(row) }}</strong>
                <span v-if="metaText(row)" class="candidate-row-meta">{{ metaText(row) }}</span>
                <small v-if="disabledReason(row)" class="candidate-row-reason">{{ disabledReason(row) }}</small>
              </span>
              <AppIcon v-if="chosen.has(Number(row.id))" name="check" :size="17" class="candidate-check" />
            </label>
            <p v-if="!loading && !error && !rows.length" class="candidate-empty">{{ effectiveEmptyText }}</p>
          </div>
          <fieldset :disabled="loading || !!error" class="candidate-pagination">
            <TeacherPagination :current-page="page" :page-count="pageCount" :total="total" :page-size="pageSize" :aria-label="`${title}分页`" @change="load" />
          </fieldset>
        </div>
        <footer class="candidate-foot">
          <span class="candidate-foot-note" role="status" aria-live="polite">
            <template v-if="loading">正在查询候选…</template>
            <template v-else-if="error">候选加载失败，可重试后再确认。</template>
            <template v-else>{{ footerNote || `已选 ${selectedRows.length} 项。取消不会改变上一步内容。` }}</template>
          </span>
          <button type="button" class="candidate-btn" @click="emit('close')">取消</button>
          <button type="button" class="candidate-btn candidate-btn-primary" :disabled="loading || !!error || (!multiple && !selectedRows.length) || selectedRows.some(row => disabledReason(row))" @click="confirm">确认选择</button>
        </footer>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.candidate-backdrop { position: fixed; inset: 0; z-index: 1000; display: flex; align-items: center; justify-content: center; padding: 16px; background: rgb(23 34 30 / 42%); font-family: "Noto Sans SC", "Microsoft YaHei", "PingFang SC", system-ui, sans-serif; }
.candidate-dialog { display: flex; flex-direction: column; width: min(720px, calc(100vw - 32px)); max-height: 90dvh; overflow: hidden; border: 1px solid #e1e4df; border-radius: 6px; background: #fff; color: #222a29; box-shadow: 0 18px 48px rgb(23 34 30 / 20%); box-sizing: border-box; }
.candidate-dialog *, .candidate-dialog *::before, .candidate-dialog *::after { box-sizing: border-box; }
.candidate-head { display: flex; flex: none; align-items: center; justify-content: space-between; gap: 16px; padding: 20px 28px 16px; border-bottom: 1px solid #eef0ec; }
.candidate-kicker { margin: 0 0 2px; color: #66706c; font-size: 12px; letter-spacing: .08em; }
.candidate-head h2 { margin: 0; font: 600 23px/1.3 Georgia, "Noto Serif SC", "SimSun", serif; letter-spacing: .01em; }
.candidate-close { display: grid; place-items: center; width: 38px; height: 38px; padding: 0; border: 0; border-radius: 4px; background: transparent; color: #2a3633; font-size: 26px; line-height: 1; cursor: pointer; }
.candidate-close:hover { background: #f4f5f1; }
.candidate-body { flex: 1; min-height: 0; overflow-y: auto; overscroll-behavior: contain; padding: 20px 28px 8px; }
.candidate-search { display: flex; align-items: center; gap: 10px; height: 44px; padding: 0 12px; border: 1px solid #136548; border-radius: 4px; box-shadow: 0 0 0 3px rgb(19 101 72 / 10%); color: #66706c; }
.candidate-search input { flex: 1; min-width: 0; height: 40px; border: 0; outline: 0; background: transparent; color: #222a29; font: inherit; font-size: 15px; }
.candidate-hint { margin: 8px 0 0; color: #66706c; font-size: 12px; }
.candidate-selected { margin-top: 14px; }
.candidate-selected p { margin: 0 0 8px; color: #37433f; font-size: 13px; }
.candidate-selected p small { color: #66706c; }
.candidate-selected ul { display: flex; max-height: 112px; flex-wrap: wrap; gap: 8px; margin: 0; padding: 0; overflow: auto; list-style: none; }
.candidate-selected li { display: flex; align-items: center; gap: 10px; max-width: 100%; padding: 5px 8px 5px 10px; border: 1px solid #cfd5cf; border-radius: 4px; background: #f7f7f3; }
.candidate-selected-copy { display: grid; min-width: 0; gap: 1px; }
.candidate-selected-copy strong { font-size: 13px; font-weight: 500; overflow-wrap: anywhere; }
.candidate-selected-copy small { color: #66706c; font-size: 12px; overflow-wrap: anywhere; }
.candidate-selected button { flex: none; padding: 3px 8px; border: 1px solid #cfd5cf; border-radius: 4px; background: #fff; color: #136548; font-size: 12px; cursor: pointer; }
.candidate-error { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin: 12px 0 0; padding: 10px 12px; border-left: 3px solid #a23e33; background: #faeae6; color: #7a3028; font-size: 13px; }
.candidate-retry { padding: 3px 10px; border: 1px solid #a23e33; border-radius: 4px; background: #fff; color: #a23e33; cursor: pointer; }
.candidate-status { margin: 10px 0 0; color: #66706c; font-size: 12px; }
.candidate-columns { display: grid; grid-template-columns: 54px minmax(0, 1fr); align-items: center; height: 38px; margin-top: 12px; padding: 0 12px; border-block: 1px solid #e1e4df; background: #f6f6f2; color: #37433f; font-size: 12px; font-weight: 500; }
.candidate-results { display: grid; min-height: 120px; max-height: 320px; overflow: auto; align-content: start; }
.candidate-row { display: grid; grid-template-columns: 24px minmax(0, 1fr) 22px; align-items: center; gap: 12px; min-height: 62px; padding: 9px 12px; border-bottom: 1px solid #e1e4df; cursor: pointer; }
.candidate-row:hover { background: #fafaf7; }
.candidate-row.is-chosen { background: #f2f7f3; }
.candidate-row.is-disabled { cursor: not-allowed; opacity: .62; }
.candidate-row input { width: 16px; height: 16px; min-width: 16px; min-height: 16px; flex: none; margin: 0; accent-color: #136548; }
.candidate-row-copy { display: grid; min-width: 0; gap: 2px; }
.candidate-row-main { color: #222a29; font-size: 15px; font-weight: 500; overflow-wrap: anywhere; }
.candidate-row-meta { color: #66706c; font-size: 12.5px; overflow-wrap: anywhere; }
.candidate-row-reason { color: #9a5a16; font-size: 12px; }
.candidate-check { color: #136548; }
.candidate-empty { margin: 0; padding: 40px 16px; color: #66706c; font-size: 14px; text-align: center; }
.candidate-pagination { min-width: 0; margin: 0; padding: 0; border: 0; }
.candidate-pagination :deep(.teacher-pagination) { padding: 8px 0; border-top: 0; }
.candidate-foot { display: flex; flex: none; align-items: center; justify-content: flex-end; gap: 10px; min-height: 71px; padding: 14px 28px; border-top: 1px solid #eef0ec; background: #fff; }
.candidate-foot-note { margin-right: auto; color: #66706c; font-size: 12.5px; line-height: 1.5; }
.candidate-btn { display: inline-flex; align-items: center; justify-content: center; min-height: 37px; padding: 0 18px; border: 1px solid #cfd5cf; border-radius: 4px; background: #fff; color: #222a29; font: inherit; font-size: 14px; font-weight: 500; cursor: pointer; }
.candidate-btn:hover:not(:disabled) { border-color: #8f9e96; background: #f8f9f6; }
.candidate-btn:disabled { opacity: .48; cursor: not-allowed; }
.candidate-btn-primary { border-color: #136548; background: #136548; color: #fff; }
.candidate-btn-primary:hover:not(:disabled) { border-color: #0e5239; background: #0e5239; }
.candidate-dialog :focus-visible { outline: 2px solid #136548; outline-offset: 2px; }
@media (max-width: 720px) {
  .candidate-backdrop { padding: 0; align-items: flex-end; }
  .candidate-dialog { width: 100vw; max-width: none; max-height: 100dvh; height: 100dvh; border: 0; border-radius: 0; }
  .candidate-head { padding: 16px 18px; }
  .candidate-body { padding: 16px 18px 8px; }
  .candidate-foot { flex-wrap: wrap; padding: 12px 18px calc(12px + env(safe-area-inset-bottom, 0px)); }
  .candidate-foot-note { flex: 1 0 100%; }
  .candidate-btn { flex: 1; min-height: 44px; }
}
</style>
