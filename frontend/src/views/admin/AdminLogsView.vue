<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { onBeforeRouteLeave, useRoute } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import WsDrawer from '../../components/workspace/WsDrawer.vue'
import WsPagination from '../../components/workspace/WsPagination.vue'
import WsSelect from '../../components/workspace/WsSelect.vue'
import { adminLogsAPI } from '../../api/adminLogs.js'
import { useAppStore } from '../../stores/app.js'
import { createLatestRequestGuard } from '../../utils/latestRequest.js'

const app = useAppStore()
const route = useRoute()
const guard = createLatestRequestGuard()

const LOG_SOURCES = [
  { value: 'api', label: 'API 服务' },
  { value: 'worker', label: '判题 Worker' },
  { value: 'ai-worker', label: 'AI 评分 Worker' },
  { value: 'kernel-worker', label: '内核 Worker' },
  { value: 'lab-worker', label: '实验 Worker' },
  { value: 'practice-worker', label: '练习 Worker' },
  { value: 'account-worker', label: '账号 Worker' },
  { value: 'environment-builder', label: '环境构建 Worker' },
]
const validSource = (value) => LOG_SOURCES.some((s) => s.value === value)
const queryString = (value) => (typeof value === 'string' ? value : '')
const initialSource = validSource(route?.query?.source) ? route.query.source : 'api'

const loading = ref(true)
const refreshing = ref(false)
const loadError = ref('')
const items = ref([])
const total = ref(0)
const fileMeta = ref(null)
const source = ref(initialSource)
const level = ref('')
const query = ref(queryString(route?.query?.q))
const requestId = ref(queryString(route?.query?.request_id))
const taskId = ref(queryString(route?.query?.task_id))
const fromTs = ref(queryString(route?.query?.from))
const toTs = ref(queryString(route?.query?.to))
const autoRefresh = ref(false)
const page = ref(1)
const pageSize = ref(10)
const selectedLog = ref(null)
const scrollContainer = ref(null)

let searchTimer = null
let refreshTimer = null
let composing = false

const LEVEL_OPTIONS = [
  { value: '', label: '全部级别' },
  { value: 'ERROR', label: 'ERROR 及以上' },
  { value: 'WARNING', label: 'WARNING 及以上' },
  { value: 'INFO', label: 'INFO' },
]

const SENSITIVE_KEY_RE = /(^|[-_])(pass(word|wd)?|secret|api[-_]?key|authorization|cookie|credential|private[-_]?key|access[-_]?token|refresh[-_]?token|auth[-_]?token|id[-_]?token|csrf[-_]?token|session[-_]?token|bearer|token)$/i

function sanitizeValue(value) {
  if (Array.isArray(value)) return value.map(sanitizeValue)
  if (value && typeof value === 'object') {
    const out = {}
    for (const [k, v] of Object.entries(value)) {
      out[k] = SENSITIVE_KEY_RE.test(k) ? '[REDACTED]' : sanitizeValue(v)
    }
    return out
  }
  return value
}

function sanitizeRecord(item) {
  if (!item || typeof item !== 'object') return {}
  return sanitizeValue(item)
}

const hasAiFilter = computed(() => query.value.trim().toLowerCase().includes('ai'))
const pageCount = computed(() => Math.max(1, Math.ceil(items.value.length / pageSize.value)))
const pagedItems = computed(() => {
  const start = (page.value - 1) * pageSize.value
  return items.value.slice(start, start + pageSize.value)
})
const hasFilters = computed(() => Boolean(
  level.value || query.value.trim() || requestId.value.trim() || taskId.value.trim() || fromTs.value || toTs.value,
))

function sourceLabel(src) {
  return LOG_SOURCES.find((item) => item.value === src)?.label || src
}

function requestParams() {
  return {
    source: source.value,
    level: level.value || undefined,
    q: query.value.trim() || undefined,
    request_id: requestId.value.trim() || undefined,
    task_id: taskId.value.trim() || undefined,
    from: fromTs.value || undefined,
    to: toTs.value || undefined,
    limit: 300,
  }
}

async function fetchLogs({ silent = false } = {}) {
  const request = guard.begin()
  const prevWinY = typeof window !== 'undefined' ? window.scrollY : 0
  const prevScrollTop = scrollContainer.value?.scrollTop ?? 0
  const prevScrollLeft = scrollContainer.value?.scrollLeft ?? 0

  if (silent) refreshing.value = true
  else loading.value = true
  if (!silent) loadError.value = ''

  try {
    const res = await adminLogsAPI.listLogs(requestParams())
    if (!guard.isLatest(request)) return
    const nextItems = Array.isArray(res?.data?.items) ? res.data.items.map(sanitizeRecord) : []
    items.value = nextItems
    total.value = Number(res?.data?.total ?? nextItems.length)
    fileMeta.value = res?.data || null
    loadError.value = ''
    const maxPage = Math.max(1, Math.ceil(nextItems.length / pageSize.value))
    if (page.value > maxPage) page.value = maxPage

    if (silent) {
      await nextTick()
      if (scrollContainer.value) {
        scrollContainer.value.scrollTop = prevScrollTop
        scrollContainer.value.scrollLeft = prevScrollLeft
      }
      if (typeof window !== 'undefined' && typeof window.scrollTo === 'function' && window.scrollY !== prevWinY) {
        window.scrollTo(window.scrollX, prevWinY)
      }
    }
  } catch (error) {
    if (!guard.isLatest(request)) return
    const message = error?.response?.data?.detail?.message || '加载日志失败'
    loadError.value = message
    app.showToast(message, 'error')
    if (!silent) {
      items.value = []
      total.value = 0
    }
  } finally {
    if (guard.isLatest(request)) {
      loading.value = false
      refreshing.value = false
    }
  }
}

function resetAndFetch() {
  page.value = 1
  fetchLogs()
}

function selectSource(nextSource) {
  if (source.value === nextSource) return
  source.value = nextSource
  selectedLog.value = null
  resetAndFetch()
}

function onLevelChange(nextLevel) {
  level.value = nextLevel ?? ''
  resetAndFetch()
}

function onSearchInput() {
  if (composing) return
  clearTimeout(searchTimer)
  searchTimer = setTimeout(resetAndFetch, 250)
}

function onCompositionStart() {
  composing = true
}

function onCompositionEnd() {
  composing = false
  onSearchInput()
}

function clearSearch() {
  query.value = ''
  clearTimeout(searchTimer)
  resetAndFetch()
}

function clearFilters() {
  level.value = ''
  query.value = ''
  requestId.value = ''
  taskId.value = ''
  fromTs.value = ''
  toTs.value = ''
  clearTimeout(searchTimer)
  resetAndFetch()
}

function stopPolling() {
  if (refreshTimer) {
    clearInterval(refreshTimer)
    refreshTimer = null
  }
}

function startPolling() {
  stopPolling()
  refreshTimer = setInterval(() => {
    if (!loading.value && !refreshing.value) fetchLogs({ silent: true })
  }, 10000)
}

watch(autoRefresh, (enabled) => {
  if (enabled) startPolling()
  else stopPolling()
})

onBeforeRouteLeave(() => {
  stopPolling()
  clearTimeout(searchTimer)
  guard.invalidate()
})

onBeforeUnmount(() => {
  stopPolling()
  clearTimeout(searchTimer)
  guard.invalidate()
})

function levelTone(lv) {
  return { ERROR: 'error', CRITICAL: 'error', WARNING: 'warn', INFO: 'info', DEBUG: 'muted' }[String(lv || '').toUpperCase()] || 'muted'
}

function fmtTime(ts) {
  if (!ts) return '—'
  return String(ts).replace('T', ' ').replace(/\.\d+.*$/, '').replace(/\+00:00$/, 'Z')
}

function fmtShortTime(ts) {
  const full = fmtTime(ts)
  const parts = full.split(' ')
  return parts[1] ? parts[1].replace('Z', '') : full
}

function recordDetail(item) {
  const extras = Object.entries(item || {})
    .filter(([key]) => !['ts', 'level', 'logger', 'rid', 'message', 'exc'].includes(key))
    .map(([key, value]) => `${key}=${typeof value === 'object' ? JSON.stringify(value) : value}`)
    .join('  ')
  return [extras, item?.exc].filter(Boolean).join('\n')
}

function quickFilterAi() {
  query.value = hasAiFilter.value ? '' : 'ai_'
  clearTimeout(searchTimer)
  resetAndFetch()
}

function openDetail(item) {
  selectedLog.value = {
    source: source.value,
    record: sanitizeRecord(item),
  }
}

function closeDetail() {
  selectedLog.value = null
}

const detailPayloadText = computed(() => {
  if (!selectedLog.value) return ''
  const rec = selectedLog.value.record
  const allowed = {}
  for (const [key, value] of Object.entries(rec)) {
    if (SENSITIVE_KEY_RE.test(key)) continue
    allowed[key] = value
  }
  return JSON.stringify(allowed, null, 2)
})

const detailLines = computed(() => (detailPayloadText.value ? detailPayloadText.value.split('\n') : []))

async function copyDetail() {
  if (!detailPayloadText.value) return
  try {
    if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(detailPayloadText.value)
      app.showToast('已复制脱敏事件内容', 'success')
    } else {
      app.showToast('当前环境不支持剪贴板复制', 'warning')
    }
  } catch {
    app.showToast('复制失败，请手动选中复制', 'error')
  }
}

function filterByRequestId() {
  const rid = selectedLog.value?.record?.rid
  if (!rid || rid === '-') return
  query.value = String(rid)
  selectedLog.value = null
  clearTimeout(searchTimer)
  resetAndFetch()
}

function rowKey(item, index) {
  return `${source.value}-${item.ts || 'na'}-${item.rid || 'na'}-${(page.value - 1) * pageSize.value + index}`
}

function onPageChange(next) {
  page.value = next
}

function onPageSizeChange(next) {
  pageSize.value = next
  page.value = 1
}

onMounted(() => fetchLogs())
</script>

<template>
  <AppLayout content-mode="list" mobile-title="系统日志">
    <div class="ws-page log-page">
      <header class="ws-page-head">
        <div>
          <h1 class="ws-page-title">系统日志</h1>
          <p class="ws-page-sub">仅显示脱敏后的系统事件（UTC 时间）。</p>
        </div>
        <div class="ws-page-actions log-head-actions">
          <label class="auto-refresh">
            <input v-model="autoRefresh" type="checkbox" />
            <span>每 10 秒自动刷新</span>
          </label>
          <button
            type="button"
            class="ws-btn ws-btn-sm ai-chip"
            :class="{ 'is-active': hasAiFilter }"
            :aria-pressed="hasAiFilter"
            @click="quickFilterAi"
          >
            <AppIcon name="brain" :size="14" aria-hidden="true" />
            AI 事件
          </button>
          <button type="button" class="ws-btn" :disabled="loading || refreshing" @click="fetchLogs()">
            <AppIcon name="refresh" :size="15" aria-hidden="true" />
            刷新
          </button>
        </div>
      </header>

      <nav class="ws-tabs" role="tablist" aria-label="日志来源">
        <button
          v-for="item in LOG_SOURCES"
          :key="item.value"
          type="button"
          role="tab"
          class="ws-tab"
          :class="{ 'is-active': source === item.value }"
          :aria-selected="source === item.value ? 'true' : 'false'"
          @click="selectSource(item.value)"
        >
          {{ item.label }}
        </button>
      </nav>

      <div class="ws-toolbar log-toolbar">
        <input
          v-model="requestId"
          type="search"
          class="ws-input log-filter-input"
          placeholder="请求编号"
          aria-label="按请求编号筛选"
          maxlength="80"
          @input="onSearchInput"
        />
        <input
          v-model="taskId"
          type="search"
          class="ws-input log-filter-input"
          placeholder="任务编号"
          aria-label="按任务编号筛选"
          maxlength="120"
          @input="onSearchInput"
        />
        <div class="log-level">
          <WsSelect
            :model-value="level"
            :options="LEVEL_OPTIONS"
            :min-width="160"
            aria-label="日志级别"
            @change="onLevelChange"
          />
        </div>
        <label class="auto-refresh auto-refresh-mobile">
          <input v-model="autoRefresh" type="checkbox" />
          <span>10 秒自动刷新</span>
        </label>
        <div class="ws-toolbar-end log-search">
          <AppIcon name="search" :size="15" class="log-search-icon" aria-hidden="true" />
          <input
            v-model="query"
            type="search"
            class="ws-input log-search-input"
            placeholder="关键词、logger 或 request_id"
            aria-label="搜索日志"
            maxlength="200"
            @input="onSearchInput"
            @compositionstart="onCompositionStart"
            @compositionend="onCompositionEnd"
          />
          <button
            v-if="query"
            type="button"
            class="ws-icon-btn log-search-clear"
            aria-label="清空搜索"
            @click="clearSearch"
          >
            <AppIcon name="close" :size="14" aria-hidden="true" />
          </button>
        </div>
      </div>

      <div v-if="loadError" class="ws-alert is-danger log-error" role="alert">
        <span>{{ loadError }}</span>
        <button type="button" class="ws-btn ws-btn-sm" @click="fetchLogs()">重试</button>
      </div>

      <div v-if="loading && !items.length" class="log-skeleton" aria-busy="true" aria-label="正在加载系统日志">
        <div v-for="i in 6" :key="i" class="log-skeleton-row">
          <span class="log-skel w-16"></span>
          <span class="log-skel w-10"></span>
          <span class="log-skel w-18"></span>
          <span class="log-skel w-50"></span>
        </div>
      </div>

      <div v-else-if="!items.length" class="ws-empty">
        <strong>暂无匹配日志</strong>
        <p>{{ source === 'api' ? '当前筛选条件下没有记录。' : '该角色 Worker 未启动或尚未产生符合条件的日志。' }}</p>
        <button v-if="hasFilters" type="button" class="ws-btn ws-btn-sm" @click="clearFilters">清空筛选</button>
      </div>

      <template v-else>
        <!-- Desktop table -->
        <div ref="scrollContainer" class="ws-table-wrap log-table-wrap" tabindex="0" role="region" aria-label="系统日志列表">
          <table class="ws-table log-table">
            <thead>
              <tr>
                <th scope="col" class="col-time">时间 (UTC)</th>
                <th scope="col" class="col-level">级别</th>
                <th scope="col" class="col-source">来源</th>
                <th scope="col">内容</th>
                <th scope="col" class="col-actions is-actions">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(item, index) in pagedItems" :key="rowKey(item, index)">
                <td class="is-numeric col-time" :title="fmtTime(item.ts)">{{ fmtTime(item.ts) }}</td>
                <td class="col-level">
                  <span class="log-lv" :class="`is-${levelTone(item.level)}`">{{ item.level }}</span>
                </td>
                <td class="col-source">
                  <span class="log-logger">{{ item.logger || sourceLabel(source) }}</span>
                  <span v-if="item.rid && item.rid !== '-'" class="log-rid ws-mono">rid={{ item.rid }}</span>
                </td>
                <td class="log-msg-cell">
                  <p class="log-msg">{{ item.message }}</p>
                  <p v-if="recordDetail(item)" class="log-extra ws-mono">{{ recordDetail(item) }}</p>
                </td>
                <td class="is-actions col-actions">
                  <button type="button" class="ws-link" @click="openDetail(item)">详情</button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <!-- Mobile event list (AD79) -->
        <ul class="log-mobile-list" aria-label="系统日志列表">
          <li v-for="(item, index) in pagedItems" :key="`m-${rowKey(item, index)}`">
            <button type="button" class="log-mobile-row" @click="openDetail(item)">
              <span class="log-mobile-body">
                <span class="log-mobile-meta">
                  <span class="log-lv" :class="`is-${levelTone(item.level)}`">{{ item.level }}</span>
                  <span class="ws-mono ws-muted">{{ fmtShortTime(item.ts) }}</span>
                </span>
                <span class="log-mobile-msg">{{ item.message }}</span>
              </span>
              <AppIcon name="chevron-right" :size="16" class="ws-muted" aria-hidden="true" />
            </button>
          </li>
        </ul>

        <div class="log-foot">
          <WsPagination
            :page="page"
            :page-size="pageSize"
            :total="items.length"
            :page-size-options="[10, 20, 50, 100]"
            aria-label="系统日志分页"
            @change="onPageChange"
            @size-change="onPageSizeChange"
          />
          <p v-if="fileMeta || total > items.length" class="log-meta ws-muted">
            <template v-if="fileMeta?.file">{{ fileMeta.file }} · {{ Math.round((fileMeta.file_size || 0) / 1024) }} KB · </template>
            共匹配 <span class="ws-mono">{{ total }}</span> 条<template v-if="total > items.length">（当前已载入最近 <span class="ws-mono">{{ items.length }}</span> 条）</template>
          </p>
        </div>

        <nav class="log-mobile-pager" aria-label="移动端日志分页">
          <span class="ws-muted">第 {{ page }} / {{ pageCount }} 页</span>
          <div class="log-mobile-pager-btns">
            <button type="button" class="ws-link" :disabled="page <= 1" @click="page -= 1">上一页</button>
            <button type="button" class="ws-link" :disabled="page >= pageCount" @click="page += 1">
              下一页 <AppIcon name="chevron-right" :size="15" aria-hidden="true" />
            </button>
          </div>
        </nav>
      </template>

      <WsDrawer
        :model-value="Boolean(selectedLog)"
        title="系统事件详情"
        :width="520"
        @update:model-value="(val) => !val && closeDetail()"
      >
        <template v-if="selectedLog">
          <dl class="detail-kv">
            <div>
              <dt>时间 (UTC)</dt>
              <dd class="ws-mono">{{ fmtTime(selectedLog.record.ts) }}</dd>
            </div>
            <div>
              <dt>级别</dt>
              <dd>
                <span class="log-lv" :class="`is-${levelTone(selectedLog.record.level)}`">
                  {{ selectedLog.record.level }}
                </span>
              </dd>
            </div>
            <div>
              <dt>来源</dt>
              <dd>{{ sourceLabel(selectedLog.source) }}<template v-if="selectedLog.record.logger"> · {{ selectedLog.record.logger }}</template></dd>
            </div>
            <div>
              <dt>请求编号</dt>
              <dd class="ws-mono">{{ selectedLog.record.rid && selectedLog.record.rid !== '-' ? selectedLog.record.rid : '—' }}</dd>
            </div>
          </dl>

          <section class="detail-section">
            <h3>事件内容</h3>
            <p class="detail-message">{{ selectedLog.record.message }}</p>
          </section>

          <section class="detail-code-box" aria-label="脱敏事件结构化字段">
            <header class="detail-code-head">
              <span>结构化事件 · 已脱敏</span>
              <button type="button" class="ws-link" @click="copyDetail">
                <AppIcon name="copy" :size="14" aria-hidden="true" />
                复制
              </button>
            </header>
            <pre class="detail-pre ws-mono"><span v-for="(line, idx) in detailLines" :key="idx" class="detail-line"><span class="detail-ln" aria-hidden="true">{{ idx + 1 }}</span><span class="detail-lt">{{ line }}</span></span></pre>
          </section>
        </template>

        <template #footer>
          <button type="button" class="ws-btn" @click="closeDetail">关闭</button>
          <button
            v-if="selectedLog?.record?.rid && selectedLog.record.rid !== '-'"
            type="button"
            class="ws-btn ws-btn-primary"
            @click="filterByRequestId"
          >
            按请求编号筛选
          </button>
        </template>
      </WsDrawer>
    </div>
  </AppLayout>
</template>

<style scoped>
.log-page { display: flex; flex-direction: column; gap: 18px; }
.auto-refresh {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  color: var(--ws-ink);
  font-size: var(--ws-body-size);
  white-space: nowrap;
  cursor: pointer;
}
.auto-refresh-mobile { display: none; }
.ai-chip.is-active {
  border-color: var(--ws-primary);
  background: var(--ws-selected);
  color: var(--ws-primary);
}

.log-toolbar { margin-top: 2px; }
.log-level { width: 164px; flex: none; }
.log-search { position: relative; width: 300px; max-width: 100%; }
.log-search-icon {
  position: absolute;
  left: 12px;
  top: 50%;
  transform: translateY(-50%);
  color: var(--ws-muted);
  pointer-events: none;
}
.log-search .ws-input.log-search-input {
  padding-left: 34px !important;
  padding-right: 34px !important;
}
.log-search-clear {
  position: absolute;
  right: 4px;
  top: 50%;
  transform: translateY(-50%);
  width: 30px;
  height: 30px;
  min-width: 30px;
  min-height: 30px;
}

.log-error { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.log-table-wrap { max-height: calc(100dvh - 300px); overflow: auto; }
.log-table { table-layout: fixed; }
.log-table td { vertical-align: top; }
.col-time { width: 176px; font-size: var(--ws-secondary-size); color: var(--ws-ink); white-space: nowrap; }
.col-level { width: 112px; }
.col-source { width: 200px; }
.col-actions { width: 84px; }

.log-lv { font-family: var(--ws-font-mono); font-size: 13px; font-weight: 600; letter-spacing: 0.02em; }
.log-lv.is-error { color: var(--ws-danger); }
.log-lv.is-warn { color: var(--ws-warning); }
.log-lv.is-info { color: var(--ws-primary); }
.log-lv.is-muted { color: var(--ws-muted); }

.log-logger { display: block; color: var(--ws-ink); font-size: var(--ws-secondary-size); overflow-wrap: anywhere; }
.log-rid { display: block; margin-top: 2px; color: var(--ws-muted); font-size: 11px; overflow-wrap: anywhere; }

.log-msg-cell { min-width: 0; }
.log-msg { margin: 0; color: var(--ws-ink); font-size: var(--ws-body-size); line-height: 1.55; overflow-wrap: anywhere; }
.log-extra {
  margin: 4px 0 0;
  color: var(--ws-muted);
  font-size: 12px;
  line-height: 1.5;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}

.log-foot { display: flex; flex-direction: column; gap: 6px; }
.log-meta { margin: 0; font-size: 12px; }

.log-mobile-list,
.log-mobile-pager { display: none; }

.log-skeleton { border-top: 1px solid var(--ws-border); }
.log-skeleton-row {
  display: flex;
  align-items: center;
  gap: 14px;
  height: var(--ws-row-h);
  padding: 0 14px;
  border-bottom: 1px solid var(--ws-border);
}
.log-skel { height: 14px; border-radius: var(--ws-radius); background: #eceee9; }
.w-10 { width: 10%; }
.w-16 { width: 16%; }
.w-18 { width: 18%; }
.w-50 { width: 50%; flex: 1; }

.detail-kv { margin: 0; display: flex; flex-direction: column; }
.detail-kv > div {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 0;
  border-bottom: 1px solid var(--ws-border);
}
.detail-kv dt { color: var(--ws-muted); font-size: var(--ws-body-size); flex: none; }
.detail-kv dd { margin: 0; color: var(--ws-ink); font-size: var(--ws-body-size); text-align: right; overflow-wrap: anywhere; }

.detail-section { margin-top: 18px; }
.detail-section h3 { margin: 0 0 8px; font-size: var(--ws-body-size); font-weight: 600; color: var(--ws-ink); }
.detail-message { margin: 0; color: var(--ws-ink); line-height: 1.65; overflow-wrap: anywhere; white-space: pre-wrap; }

.detail-code-box {
  margin-top: 18px;
  border: 1px solid var(--ws-border);
  border-radius: var(--ws-radius);
  overflow: hidden;
  background: var(--ws-canvas);
}
.detail-code-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 10px 14px;
  border-bottom: 1px solid var(--ws-border);
  background: var(--ws-surface-subtle);
  color: var(--ws-muted);
  font-size: var(--ws-secondary-size);
}
.detail-pre {
  margin: 0;
  padding: 12px 14px;
  max-height: 360px;
  overflow: auto;
  font-size: 12.5px;
  line-height: 1.65;
  color: var(--ws-ink);
  white-space: pre;
}
.detail-line { display: flex; gap: 14px; }
.detail-ln { color: var(--ws-faint); user-select: none; min-width: 20px; text-align: right; flex: none; }
.detail-lt { white-space: pre-wrap; overflow-wrap: anywhere; min-width: 0; }

@media (max-width: 720px) {
  .log-head-actions .auto-refresh,
  .ai-chip { display: none; }
  .auto-refresh-mobile { display: inline-flex; margin-left: auto; font-size: var(--ws-secondary-size); }
  .log-toolbar { gap: 12px; }
  .log-search { order: -1; width: 100%; margin-left: 0; }
  .log-level { width: 150px; }

  .log-table-wrap,
  .log-foot { display: none; }

  .log-mobile-list {
    display: flex;
    flex-direction: column;
    list-style: none;
    margin: 0;
    padding: 0;
    border-top: 1px solid var(--ws-border);
  }
  .log-mobile-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    width: 100%;
    padding: 14px 2px;
    border: 0;
    border-bottom: 1px solid var(--ws-border);
    background: transparent;
    text-align: left;
  }
  .log-mobile-body { display: flex; flex-direction: column; gap: 6px; min-width: 0; }
  .log-mobile-meta { display: inline-flex; align-items: baseline; gap: 10px; font-size: var(--ws-secondary-size); }
  .log-mobile-msg { color: var(--ws-ink); font-size: var(--ws-body-size); line-height: 1.5; overflow-wrap: anywhere; }

  .log-mobile-pager {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding-top: 6px;
    font-size: var(--ws-secondary-size);
  }
  .log-mobile-pager-btns { display: inline-flex; align-items: center; gap: 16px; }
}
.log-filter-input { width: 150px; max-width: 100%; }
@media (max-width: 720px) {
  .log-filter-input { width: 100%; }
}
</style>
