<script setup>
// 运行监控中心（01.6）：服务状态、接口趋势与业务结果、队列与 Worker、实验资源、
// 考试保障与请求追踪。时间范围、版本、子页签同步到 URL，返回时可恢复筛选。
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import WsEChart from '../../components/workspace/WsEChart.vue'
import {
  adminMonitoringAPI,
  opsErrorMessage,
  requestIdOf,
} from '../../api/adminMonitoring.js'
import { createLatestRequestGuard } from '../../utils/latestRequest.js'
import { formatAiCosts, formatDateTime } from '../../utils/format.js'

const route = useRoute()
const router = useRouter()

const TABS = [
  { key: 'overview', label: '总览' },
  { key: 'services', label: '服务状态' },
  { key: 'trends', label: '接口趋势' },
  { key: 'queues', label: '队列与 Worker' },
  { key: 'lab', label: '实验资源' },
  { key: 'exams', label: '考试保障' },
  { key: 'ai', label: 'AI 用量与成本' },
  { key: 'trace', label: '请求追踪' },
]
const RANGES = [
  { value: '1h', label: '最近 1 小时', hours: 1 },
  { value: '6h', label: '最近 6 小时', hours: 6 },
  { value: '24h', label: '最近 24 小时', hours: 24 },
  { value: '7d', label: '最近 7 天', hours: 168 },
]
const ENDPOINT_GROUPS = [
  { value: '', label: '全部接口组' },
  { value: 'login', label: '登录' },
  { value: 'exam_save_answer', label: '单题保存' },
  { value: 'exam_save_batch', label: '批量保存' },
  { value: 'exam_submit', label: '交卷' },
  { value: 'cell_execute', label: '单元执行' },
  { value: 'formal_submit', label: '正式提交' },
  { value: 'grade_query', label: '成绩查询' },
  { value: 'other', label: '其他' },
]
const SERVICE_STATE_LABELS = {
  ok: '正常', degraded: '降级', unavailable: '不可用', disabled: '未启用', unknown: '未知',
}
const LIVENESS_LABELS = { alive: '存活', unavailable: '不可达', disabled: '未启用', degraded: '异常', unknown: '未知' }
const READINESS_LABELS = { ready: '就绪', degraded: '降级', unavailable: '不可用', disabled: '未启用', unknown: '未知' }
const EXEC_LABELS = {
  executable: '可执行', degraded: '受限', stalled: '停滞', unavailable: '不可用', disabled: '未启用', unknown: '未知',
}
const SAMPLE_STATE_LABELS = {
  valid: '有效', collection_failed: '采集失败', stale: '已过期', missing: '缺失', disabled: '未启用',
}
const WORKLOAD_STATUS_LABELS = {
  idle: '空闲', working: '处理中', blocked: '积压', stalled: '停滞', recovering: '恢复中',
  offline: '离线', disabled: '未启用',
}
const GROUP_LABELS = { core: '核心服务', dependency: '依赖', worker: 'Worker', external: '外部服务' }
const EVENT_OUTCOME_LABELS = {
  pending: '待处理', recovered: '已恢复', rejected_by_rule: '按规则拒绝',
}

const activeTab = ref(normalizeTab(route.query.tab))
const range = ref(RANGES.some(r => r.value === route.query.range) ? String(route.query.range) : '6h')
const version = ref(typeof route.query.version === 'string' ? route.query.version : '')
const endpointGroup = ref(
  ENDPOINT_GROUPS.some(g => g.value === route.query.group) ? String(route.query.group || '') : '',
)
const traceInput = ref(typeof route.query.request_id === 'string' ? route.query.request_id : '')
const selectedWorkload = ref(typeof route.query.workload === 'string' ? route.query.workload : '')
function examIdFromQuery(value) {
  const id = Number(value)
  return Number.isSafeInteger(id) && id > 0 ? id : null
}
const selectedExamId = ref(examIdFromQuery(route.query.exam))
const selectedWorkloadDetail = ref(null)

const blocks = reactive({
  overview: { loading: false, error: '', data: null, updatedAt: null },
  services: { loading: false, error: '', data: null, updatedAt: null },
  trends: { loading: false, error: '', data: null, updatedAt: null },
  queues: { loading: false, error: '', data: null, updatedAt: null },
  lab: { loading: false, error: '', data: null, updatedAt: null },
  exams: { loading: false, error: '', data: null, updatedAt: null },
  examDetail: { loading: false, error: '', data: null, updatedAt: null },
  ai: { loading: false, error: '', data: null, updatedAt: null },
  trace: { loading: false, error: '', data: null, updatedAt: null },
})
const guards = {
  overview: createLatestRequestGuard(),
  services: createLatestRequestGuard(),
  trends: createLatestRequestGuard(),
  queues: createLatestRequestGuard(),
  lab: createLatestRequestGuard(),
  exams: createLatestRequestGuard(),
  examDetail: createLatestRequestGuard(),
  ai: createLatestRequestGuard(),
  trace: createLatestRequestGuard(),
}
let disposed = false

function normalizeTab(value) {
  return TABS.some(t => t.key === value) ? String(value) : 'overview'
}

function rangeHours() {
  return RANGES.find(r => r.value === range.value)?.hours || 6
}

function rangeWindow() {
  const to = new Date()
  const from = new Date(to.getTime() - rangeHours() * 3600 * 1000)
  return { from: from.toISOString(), to: to.toISOString() }
}

function syncQuery(patch = {}) {
  const next = {
    ...route.query,
    tab: activeTab.value === 'overview' ? undefined : activeTab.value,
    range: range.value === '6h' ? undefined : range.value,
    version: version.value || undefined,
    group: endpointGroup.value || undefined,
    workload: selectedWorkload.value || undefined,
    exam: selectedExamId.value ? String(selectedExamId.value) : undefined,
    request_id: traceInput.value.trim() || undefined,
    ...patch,
  }
  Object.keys(next).forEach((key) => { if (next[key] === undefined || next[key] === '') delete next[key] })
  Promise.resolve(router.replace({ query: next })).catch(() => {})
}

async function loadBlock(name, fetcher) {
  const state = blocks[name]
  const guard = guards[name]
  const token = guard.begin()
  state.loading = true
  state.error = ''
  try {
    const response = await fetcher()
    if (!guard.isLatest(token) || disposed) return
    state.data = response?.data ?? response
    state.updatedAt = new Date()
  } catch (error) {
    if (!guard.isLatest(token) || disposed) return
    const rid = requestIdOf(error)
    const message = opsErrorMessage(error, '加载失败')
    state.error = rid ? `${message}（请求编号 ${rid}）` : message
  } finally {
    if (guard.isLatest(token)) state.loading = false
  }
}

const loaders = {
  overview: () => loadBlock('overview', () => adminMonitoringAPI.overview()),
  services: () => loadBlock('services', () => adminMonitoringAPI.services()),
  trends: () => loadBlock('trends', () => adminMonitoringAPI.apiTrends({
    ...rangeWindow(), version: version.value || undefined,
    endpoint_group: endpointGroup.value || undefined, granularity: 'auto',
  })),
  queues: () => loadBlock('queues', () => adminMonitoringAPI.queues()),
  lab: () => loadBlock('lab', () => adminMonitoringAPI.labResources()),
  exams: () => loadBlock('exams', () => adminMonitoringAPI.exams()),
  ai: () => loadBlock('ai', () => adminMonitoringAPI.aiOverview({ hours: rangeHours() })),
  trace: () => {
    const rid = traceInput.value.trim()
    if (!rid) {
      blocks.trace.data = null
      blocks.trace.error = '请输入请求编号或学生回执中的编号'
      return Promise.resolve()
    }
    return loadBlock('trace', () => adminMonitoringAPI.trace(rid))
  },
  examDetail: () => {
    if (!selectedExamId.value) return Promise.resolve()
    return loadBlock('examDetail', () => adminMonitoringAPI.examDetail(selectedExamId.value))
  },
}

function loadTab(tab = activeTab.value) {
  if (tab === 'exams') {
    // 深链/返回进入场次详情时，列表与详情可能都尚未加载；两者都要请求，
    // 否则列表为空导致模板只渲染详情时缺少必要的加载与错误兜底。
    if (selectedExamId.value) {
      if (!blocks.exams.data && !blocks.exams.loading) loaders.exams()
      loaders.examDetail()
    } else {
      loaders.exams()
    }
    return
  }
  if (tab === 'trace') {
    if (traceInput.value.trim()) loaders.trace()
  } else if (tab === 'overview' || loaders[tab]) loaders[tab]()
}

function refreshAll() {
  loadTab(activeTab.value)
  if (activeTab.value === 'overview') {
    // overview 卡片同时来自多个只读端点，这里只刷新总览自身，避免放大请求量。
  }
}

function setTab(tab) {
  if (!TABS.some(t => t.key === tab)) return
  activeTab.value = tab
  syncQuery({ tab: tab === 'overview' ? undefined : tab })
  loadTab(tab)
}

function onRangeChange() {
  syncQuery()
  if (activeTab.value === 'trends' || activeTab.value === 'ai') loadTab(activeTab.value)
}

function onTrendFilterChange() {
  syncQuery()
  if (activeTab.value === 'trends') loadTab('trends')
}

function selectWorkload(workload) {
  selectedWorkload.value = selectedWorkload.value === workload ? '' : workload
  syncQuery()
}

function setSelectedExam(id) {
  if (id === selectedExamId.value) return
  // 列表和场次详情单独加载。切换场次时，旧响应与旧数据同时失效。
  guards.examDetail.invalidate()
  Object.assign(blocks.examDetail, { data: null, error: '', loading: false, updatedAt: null })
  selectedExamId.value = id
}

function selectExam(examId) {
  setSelectedExam(examIdFromQuery(examId))
  syncQuery()
  loaders.examDetail()
}

function backToExamList() {
  setSelectedExam(null)
  syncQuery()
  if (!blocks.exams.data && !blocks.exams.loading) loaders.exams()
}

function submitTrace() {
  syncQuery()
  loaders.trace()
}

function go(path, query = {}) {
  router.push({ path, query })
}

// ── 展示辅助 ────────────────────────────────────────────────
const overview = computed(() => blocks.overview.data)
const servicesData = computed(() => blocks.services.data)
const trendData = computed(() => blocks.trends.data)
const queuesData = computed(() => blocks.queues.data)
const labData = computed(() => blocks.lab.data)
const examsData = computed(() => blocks.exams.data)
const examDetail = computed(() => blocks.examDetail.data)
const aiData = computed(() => blocks.ai.data)
const traceData = computed(() => blocks.trace.data)

const groupedServices = computed(() => {
  const map = {}
  for (const service of servicesData.value?.services || []) {
    const group = service.group || 'core'
    if (!map[group]) map[group] = []
    map[group].push(service)
  }
  return Object.entries(map).map(([group, items]) => ({ group, label: GROUP_LABELS[group] || group, items }))
})

const versionOptions = computed(() => {
  const versions = new Set()
  for (const row of trendData.value?.summary || []) {
    if (row.version) versions.add(row.version)
  }
  return [{ value: '', label: '全部版本' }, ...[...versions].sort().map(v => ({ value: v, label: v }))]
})

const trendPoints = computed(() => {
  const data = trendData.value
  // The server merges histograms across groups and releases before computing quantiles.
  const grouped = new Map()
  for (const row of data?.windows ?? data?.series ?? []) {
    const stamp = row.window_start
    const previous = grouped.get(stamp)
    if (!previous) {
      grouped.set(stamp, { ...row })
      continue
    }
    // Older servers return grouped rows only. Counts are additive, percentiles are not.
    previous.latency_ms = null
    for (const key of ['requests', 'client_errors', 'server_errors', 'business_failed_requests', 'item_count', 'failed_item_count']) {
      previous[key] = Number(previous[key] ?? 0) + Number(row[key] ?? 0)
    }
  }
  const step = data?.granularity === 'hour' ? 3_600_000 : 60_000
  const points = []
  for (const [stamp, row] of grouped) {
    const last = points.at(-1)
    if (last && Date.parse(stamp) - Date.parse(last.window_start) > step) {
      points.push({ window_start: new Date(Date.parse(last.window_start) + step).toISOString(), gap: true })
    }
    points.push(row)
  }
  return points
})

function buildTrendSeries(metricKeys) {
  const points = trendPoints.value
  return {
    categories: points.map(row => formatClock(row.window_start)),
    series: metricKeys.map(({ label, pick }) => ({
      name: label,
      data: points.map(row => row.gap ? null : (pick(row) ?? null)),
    })),
  }
}

const trafficChart = computed(() => buildTrendSeries([
  { key: 'requests', label: '请求数', pick: r => r.requests },
  { key: 'errors', label: 'HTTP 错误', pick: r => (Number(r.client_errors || 0) + Number(r.server_errors || 0)) },
  { key: 'business', label: '业务失败请求', pick: r => r.business_failed_requests },
]))

const latencyChart = computed(() => buildTrendSeries([
  { key: 'p95', label: 'P95 耗时 (ms)', pick: r => r.latency_ms?.p95 },
  { key: 'p99', label: 'P99 耗时 (ms)', pick: r => r.latency_ms?.p99 },
  { key: 'p50', label: 'P50 耗时 (ms)', pick: r => r.latency_ms?.p50 },
]))

const itemFailureChart = computed(() => buildTrendSeries([
  { key: 'items', label: '成功条目', pick: r => Math.max(0, Number(r.item_count || 0) - Number(r.failed_item_count || 0)) },
  { key: 'failed_items', label: '失败条目', pick: r => r.failed_item_count },
]))

const selectedWorkloadItem = computed(() => (
  (queuesData.value?.items || []).find(item => item.workload === selectedWorkload.value) || null
))
watch(selectedWorkloadItem, (item) => { selectedWorkloadDetail.value = item }, { immediate: true })

const infraHistory = computed(() => servicesData.value?.infra || [])

const labCapacity = computed(() => labData.value?.capacity || {})
const labLeases = computed(() => labData.value?.leases || [])
const labAttributes = computed(() => labData.value?.attribution || [])

function serviceStateClass(state) {
  if (state === 'ok' || state === 'alive' || state === 'ready' || state === 'executable') return 'is-ok'
  if (state === 'degraded' || state === 'stalled') return 'is-warn'
  if (state === 'unavailable') return 'is-danger'
  if (state === 'disabled') return 'is-muted'
  return 'is-muted'
}

function stateLabel(map, value) {
  return map[value] || value || '未知'
}

function formatClock(value) {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return String(value)
  const day = rangeHours() >= 24 ? { month: '2-digit', day: '2-digit' } : {}
  return date.toLocaleString('zh-CN', { ...day, hour: '2-digit', minute: '2-digit', hour12: false })
}

function formatStamp(value) {
  return value ? formatDateTime(value, { seconds: true }) : '—'
}

function formatNumber(value) {
  if (value == null || value === '') return '—'
  const n = Number(value)
  return Number.isFinite(n) ? new Intl.NumberFormat('zh-CN').format(n) : String(value)
}

function formatPercent(value) {
  if (value == null) return '无样本'
  return `${(Number(value) * 100).toFixed(1)}%`
}

function formatDuration(value) {
  if (value == null) return '—'
  const sec = Math.max(0, Math.round(Number(value)))
  if (sec < 60) return `${sec} 秒`
  if (sec < 3600) return `${Math.floor(sec / 60)} 分 ${sec % 60} 秒`
  return `${Math.floor(sec / 3600)} 小时 ${Math.floor((sec % 3600) / 60)} 分`
}

function queueDepthText(item) {
  if (item.redis_depth_status === 'not_applicable') return '不适用'
  if (item.redis_depth_status === 'unknown' || item.redis_depth == null) return '未知'
  return formatNumber(item.redis_depth)
}

function workloadTone(status) {
  if (status === 'idle') return 'is-ok'
  if (status === 'working' || status === 'recovering') return 'is-info'
  if (status === 'blocked' || status === 'stalled') return 'is-warn'
  if (status === 'offline') return 'is-danger'
  return 'is-muted'
}

function examCount(exam, key) {
  return exam?.counts?.[key] ?? 0
}

function traceOutcomeLabel(outcome) {
  return { enqueued: '已入库', running: '运行中', completed: '已完成', failed: '失败' }[outcome] || outcome || '—'
}

const autoRefresh = ref(false)
let refreshTimer = null

function toggleAutoRefresh() {
  autoRefresh.value = !autoRefresh.value
  startRefreshTimer()
}

function startRefreshTimer() {
  if (refreshTimer) clearInterval(refreshTimer)
  if (!autoRefresh.value) return
  refreshTimer = setInterval(() => {
    if (typeof document !== 'undefined' && document.hidden) return
    loadTab()
  }, 30000)
}

// 浏览器返回/外部跳转恢复筛选与子页签
watch(() => route.query, (query) => {
  const nextTab = normalizeTab(query.tab)
  const tabChanged = nextTab !== activeTab.value
  activeTab.value = nextTab
  if (typeof query.version === 'string' && query.version !== version.value) version.value = query.version
  if (typeof query.group === 'string' && query.group !== endpointGroup.value) endpointGroup.value = query.group
  if (typeof query.range === 'string' && RANGES.some(r => r.value === query.range) && query.range !== range.value) {
    range.value = query.range
  }
  if (typeof query.workload === 'string' && query.workload !== selectedWorkload.value) {
    selectedWorkload.value = query.workload
  }
  const examId = examIdFromQuery(query.exam)
  const examChanged = examId !== selectedExamId.value
  setSelectedExam(examId)
  if (typeof query.request_id === 'string' && query.request_id !== traceInput.value) {
    traceInput.value = query.request_id
  }
  if (tabChanged || (nextTab === 'exams' && examChanged)) loadTab(nextTab)
})

onMounted(() => {
  loadTab(activeTab.value)
  startRefreshTimer()
})

onBeforeUnmount(() => {
  disposed = true
  Object.values(guards).forEach(g => g.invalidate())
  if (refreshTimer) clearInterval(refreshTimer)
})
</script>

<template>
  <AppLayout mobile-title="运行监控中心" content-mode="workspace">
    <div class="mon-page">
      <header class="ws-page-head mon-head">
        <div>
          <p class="ws-page-sub">生产化运行监控 · 指标与检查项来自真实业务链路</p>
          <h1 class="ws-page-title">运行监控中心</h1>
          <p v-if="overview" class="ws-muted mon-identity">
            实例 <span class="ws-mono">{{ overview.identity?.instance_id }}</span>
            · 版本 <span class="ws-mono">{{ overview.identity?.app_version }}</span>
            · 配置摘要 <span class="ws-mono">{{ (overview.config_digest || '').slice(0, 12) }}</span>
            <template v-if="overview.maintenance">
              · 维护状态 <span class="ws-badge is-warning">{{ overview.maintenance.state }}</span>
            </template>
          </p>
        </div>
        <div class="ws-page-actions mon-actions">
          <label class="mon-inline-field">
            <span class="ws-sr-only">时间范围</span>
            <select v-model="range" class="ws-input mon-select" aria-label="时间范围" @change="onRangeChange">
              <option v-for="item in RANGES" :key="item.value" :value="item.value">{{ item.label }}</option>
            </select>
          </label>
          <button type="button" class="ws-btn ws-btn-sm" :aria-pressed="autoRefresh" @click="toggleAutoRefresh">
            {{ autoRefresh ? '自动刷新：开' : '自动刷新：关' }}
          </button>
          <button type="button" class="ws-btn ws-btn-sm ws-btn-primary" :disabled="blocks[activeTab]?.loading" @click="refreshAll">
            刷新
          </button>
        </div>
      </header>

      <nav class="ws-tabs mon-tabs" role="tablist" aria-label="监控视图">
        <button
          v-for="tab in TABS"
          :key="tab.key"
          type="button"
          role="tab"
          class="ws-tab mon-tab"
          :class="{ 'is-active': activeTab === tab.key }"
          :aria-selected="activeTab === tab.key"
          :data-tab="tab.key"
          @click="setTab(tab.key)"
        >
          {{ tab.label }}
          <span v-if="tab.key === 'overview' && overview?.alerts?.open" class="ws-badge is-danger mon-tab-badge">
            {{ overview.alerts.open }}
          </span>
        </button>
      </nav>

      <!-- 总览 -->
      <section v-if="activeTab === 'overview'" class="mon-panel" role="tabpanel" aria-label="监控总览">
        <div v-if="blocks.overview.loading && !overview" class="mon-state" role="status">正在加载监控总览…</div>
        <div v-else-if="blocks.overview.error && !overview" class="ws-alert is-danger" role="alert">
          <span>{{ blocks.overview.error }}</span>
          <button type="button" class="ws-btn ws-btn-sm" @click="loaders.overview">重试</button>
        </div>
        <template v-else-if="overview">
          <div v-if="blocks.overview.error" class="ws-alert is-danger" role="alert">
            <span>刷新失败：{{ blocks.overview.error }}（以下为上次成功读取的数据）</span>
            <button type="button" class="ws-btn ws-btn-sm" @click="loaders.overview">重试</button>
          </div>
          <div class="mon-stat-grid">
            <button type="button" class="mon-stat" @click="setTab('services')">
              <span class="ws-muted">服务状态</span>
              <strong class="ws-mono">{{ overview.service_summary?.ok ?? 0 }}/{{ Object.values(overview.service_summary || {}).reduce((a, b) => a + b, 0) }}</strong>
              <small>正常 / 全部</small>
              <span v-if="overview.service_summary?.degraded || overview.service_summary?.unavailable" class="ws-badge is-warning">
                异常 {{ (overview.service_summary?.degraded || 0) + (overview.service_summary?.unavailable || 0) }}
              </span>
            </button>
            <button type="button" class="mon-stat" @click="setTab('queues')">
              <span class="ws-muted">任务队列</span>
              <strong class="ws-mono">{{ overview.queues?.total_pending ?? 0 }}</strong>
              <small>待处理 · 运行 {{ overview.queues?.total_running ?? 0 }}</small>
              <span v-if="overview.queues?.blocked_workloads?.length" class="ws-badge is-danger">
                积压 {{ overview.queues.blocked_workloads.length }} 项
              </span>
            </button>
            <button type="button" class="mon-stat" @click="setTab('services')">
              <span class="ws-muted">基础设施采样</span>
              <strong class="ws-mono">{{ overview.infra?.filter(i => i.sample_state === 'valid').length ?? 0 }}/{{ overview.infra?.length ?? 0 }}</strong>
              <small>有效 / 全部来源</small>
              <span v-if="overview.infra?.some(i => i.sample_state !== 'valid')" class="ws-badge is-warning">存在过期或失败</span>
            </button>
            <button type="button" class="mon-stat" @click="go('/admin/alerts')">
              <span class="ws-muted">告警</span>
              <strong class="ws-mono">{{ overview.alerts?.open ?? 0 }}</strong>
              <small>未恢复 · P1 {{ overview.alerts?.p1_open ?? 0 }}</small>
              <span class="ws-link">进入告警中心</span>
            </button>
          </div>

          <div v-if="overview.backup" class="mon-card">
            <h2 class="ws-section-title">最近备份心跳</h2>
            <p class="ws-muted">
              {{ overview.backup.latest_kind }} · {{ overview.backup.latest_status }} ·
              {{ formatStamp(overview.backup.latest_reported_at) }}
            </p>
          </div>

          <section class="mon-card">
            <h2 class="ws-section-title">需要关注的服务</h2>
            <p v-if="!overview.degraded_services?.length" class="ws-muted">全部服务状态正常。</p>
            <ul v-else class="mon-list">
              <li v-for="item in overview.degraded_services" :key="item.key">
                <span class="ws-badge" :class="item.state === 'unavailable' ? 'is-danger' : 'is-warning'">
                  {{ SERVICE_STATE_LABELS[item.state] || item.state }}
                </span>
                <strong>{{ item.label }}</strong>
                <span class="ws-muted">{{ item.reason || '状态异常' }}</span>
                <button type="button" class="ws-btn ws-btn-sm" @click="setTab('services')">查看详情</button>
              </li>
            </ul>
          </section>

          <section class="mon-card">
            <h2 class="ws-section-title">队列总览</h2>
            <div class="ws-table-wrap" tabindex="0" role="region" aria-label="队列总览">
              <table class="ws-table is-stackable">
                <thead>
                  <tr>
                    <th scope="col">工作负载</th><th scope="col">状态</th>
                    <th scope="col">待处理</th><th scope="col">运行</th>
                    <th scope="col">最久等待</th><th scope="col">在线副本</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="item in overview.queue_items" :key="item.workload">
                    <td data-label="工作负载">{{ item.label }}</td>
                    <td data-label="状态">
                      <span class="ws-badge" :class="workloadTone(item.status)">
                        {{ WORKLOAD_STATUS_LABELS[item.status] || item.status }}
                      </span>
                    </td>
                    <td data-label="待处理" class="is-numeric">{{ item.pending }}</td>
                    <td data-label="运行" class="is-numeric">{{ item.running }}</td>
                    <td data-label="最久等待" class="is-numeric">{{ formatDuration(item.oldest_wait_seconds) }}</td>
                    <td data-label="在线副本" class="is-numeric">{{ item.online_replicas }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <div class="mon-links">
              <button type="button" class="ws-link" @click="setTab('queues')">查看全部队列与 Worker</button>
              <button type="button" class="ws-link" @click="go('/admin/alerts')">告警中心</button>
              <button type="button" class="ws-link" @click="go('/admin/task-recovery')">任务恢复</button>
              <button type="button" class="ws-link" @click="setTab('ai')">AI 成本</button>
              <button type="button" class="ws-link" @click="go('/admin/logs')">系统日志</button>
            </div>
          </section>
        </template>
      </section>

      <!-- 服务状态 -->
      <section v-if="activeTab === 'services'" class="mon-panel" role="tabpanel" aria-label="服务状态">
        <div v-if="blocks.services.loading && !servicesData" class="mon-state" role="status">正在加载服务状态…</div>
        <div v-else-if="blocks.services.error && !servicesData" class="ws-alert is-danger" role="alert">
          <span>{{ blocks.services.error }}</span>
          <button type="button" class="ws-btn ws-btn-sm" @click="loaders.services">重试</button>
        </div>
        <template v-else-if="servicesData">
          <div v-if="blocks.services.error" class="ws-alert is-danger" role="alert">
            <span>刷新失败：{{ blocks.services.error }}（以下为上次成功读取的数据）</span>
            <button type="button" class="ws-btn ws-btn-sm" @click="loaders.services">重试</button>
          </div>
          <p v-if="servicesData.maintenance" class="ws-alert is-warning">
            当前维护状态：{{ servicesData.maintenance.state }}（{{ servicesData.maintenance.reason }}）
          </p>
          <div v-for="group in groupedServices" :key="group.group" class="mon-card">
            <h2 class="ws-section-title">{{ group.label }}</h2>
            <div class="mon-service-grid">
              <article v-for="service in group.items" :key="service.key" class="mon-service" :data-service="service.key">
                <header class="mon-service-head">
                  <h3>{{ service.label }}</h3>
                  <span class="ws-badge" :class="serviceStateClass(service.state)">
                    {{ SERVICE_STATE_LABELS[service.state] || service.state }}
                  </span>
                </header>
                <dl class="mon-service-states">
                  <div>
                    <dt>存活</dt>
                    <dd :class="serviceStateClass(service.liveness?.state)" :title="service.liveness?.reason || ''">
                      {{ stateLabel(LIVENESS_LABELS, service.liveness?.state) }}
                    </dd>
                  </div>
                  <div>
                    <dt>依赖就绪</dt>
                    <dd :class="serviceStateClass(service.readiness?.state)" :title="service.readiness?.reason || ''">
                      {{ stateLabel(READINESS_LABELS, service.readiness?.state) }}
                    </dd>
                  </div>
                  <div>
                    <dt>任务可执行</dt>
                    <dd :class="serviceStateClass(service.executability?.state)" :title="service.executability?.reason || ''">
                      {{ stateLabel(EXEC_LABELS, service.executability?.state) }}
                    </dd>
                  </div>
                </dl>
                <p v-if="service.reason" class="mon-reason">{{ service.reason }}</p>
                <p class="mon-meta">
                  采样 {{ formatStamp(service.sampled_at) }} · 最后有效 {{ formatStamp(service.last_valid_at) }}
                  · 过期阈值 {{ service.stale_after_seconds }} 秒 · 采样状态
                  <span class="ws-badge" :class="service.sample_state === 'valid' ? 'is-primary' : (service.sample_state === 'disabled' ? '' : 'is-warning')">
                    {{ SAMPLE_STATE_LABELS[service.sample_state] || service.sample_state }}
                  </span>
                </p>
                <p v-if="service.affected_features?.length" class="mon-meta">
                  影响功能：{{ service.affected_features.join('、') }}
                </p>
                <details v-if="service.details && Object.keys(service.details).length" class="mon-details">
                  <summary>诊断详情</summary>
                  <pre>{{ JSON.stringify(service.details, null, 2) }}</pre>
                </details>
              </article>
            </div>
          </div>

          <div class="mon-card">
            <h2 class="ws-section-title">基础设施与数据层指标</h2>
            <div v-if="blocks.services.loading" class="mon-state" role="status">正在刷新基础指标…</div>
            <div class="ws-table-wrap" tabindex="0" role="region" aria-label="基础设施样本">
              <table class="ws-table is-stackable">
                <thead>
                  <tr>
                    <th scope="col">来源</th><th scope="col">采样状态</th><th scope="col">采样时间</th>
                    <th scope="col">最后有效</th><th scope="col">说明</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="item in infraHistory" :key="item.source" :data-source="item.source">
                    <td data-label="来源">{{ item.source }}</td>
                    <td data-label="采样状态">
                      <span class="ws-badge" :class="item.sample_state === 'valid' ? 'is-primary' : 'is-warning'">
                        {{ SAMPLE_STATE_LABELS[item.sample_state] || item.sample_state }}
                      </span>
                    </td>
                    <td data-label="采样时间">{{ formatStamp(item.sampled_at) }}</td>
                    <td data-label="最后有效">{{ formatStamp(item.last_valid_at) }}</td>
                    <td data-label="说明">{{ item.reason || '—' }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p v-if="overview?.collector" class="mon-meta">
              采集器：最近落库成功 {{ formatStamp(overview.collector.last_flush_ok_at) }}，
              失败批次 {{ overview.collector.flush_failures }}，丢弃行数 {{ overview.collector.dropped_rows }}
            </p>
          </div>
        </template>
      </section>

      <!-- 接口趋势 -->
      <section v-if="activeTab === 'trends'" class="mon-panel" role="tabpanel" aria-label="接口趋势">
        <div class="mon-toolbar">
          <label class="mon-inline-field">
            <span>版本</span>
            <select v-model="version" class="ws-input mon-select" aria-label="发布版本" @change="onTrendFilterChange">
              <option v-for="item in versionOptions" :key="item.value" :value="item.value">{{ item.label }}</option>
            </select>
          </label>
          <label class="mon-inline-field">
            <span>接口组</span>
            <select v-model="endpointGroup" class="ws-input mon-select" aria-label="接口组" @change="onTrendFilterChange">
              <option v-for="item in ENDPOINT_GROUPS" :key="item.value" :value="item.value">{{ item.label }}</option>
            </select>
          </label>
          <span v-if="trendData" class="ws-muted mon-meta">
            粒度 {{ trendData.granularity === 'hour' ? '小时汇总' : '分钟明细' }} ·
            {{ formatStamp(trendData.window_from) }} ~ {{ formatStamp(trendData.window_to) }}
          </span>
        </div>
        <div v-if="blocks.trends.loading && !trendData" class="mon-state" role="status">正在加载接口趋势…</div>
        <div v-else-if="blocks.trends.error && !trendData" class="ws-alert is-danger" role="alert">
          <span>{{ blocks.trends.error }}</span>
          <button type="button" class="ws-btn ws-btn-sm" @click="loaders.trends">重试</button>
        </div>
        <template v-else-if="trendData">
          <div v-if="blocks.trends.error" class="ws-alert is-danger" role="alert">
            <span>刷新失败：{{ blocks.trends.error }}（以下为上次成功读取的数据）</span>
            <button type="button" class="ws-btn ws-btn-sm" @click="loaders.trends">重试</button>
          </div>
          <div class="mon-chart-grid">
            <div class="mon-card">
              <WsEChart
                title="请求量与失败"
                :categories="trafficChart.categories"
                :series="trafficChart.series"
                :loading="blocks.trends.loading"
                :error="''"
                :empty-text="trendData.sample_count === 0 ? '所选时间范围暂无请求样本' : '暂无数据'"
                @retry="loaders.trends"
              />
            </div>
            <div class="mon-card">
              <WsEChart
                title="耗时分位（P50 / P95 / P99）"
                subtitle="由直方图桶合并后估算；零样本显示为空缺"
                :categories="latencyChart.categories"
                :series="latencyChart.series"
                unit="ms"
                :loading="blocks.trends.loading"
                :empty-text="trendData.sample_count === 0 ? '所选时间范围暂无请求样本' : '暂无数据'"
                @retry="loaders.trends"
              />
            </div>
            <div class="mon-card">
              <WsEChart
                title="逐题保存结果"
                type="bar"
                :categories="itemFailureChart.categories"
                :series="itemFailureChart.series"
                :loading="blocks.trends.loading"
                empty-text="所选时间范围暂无逐题保存样本"
                @retry="loaders.trends"
              />
            </div>
          </div>

          <p v-if="trendData.missing_intervals?.count" class="ws-alert is-warning">
            缺失区间：{{ trendData.missing_intervals.count }} / {{ trendData.missing_intervals.expected_windows }} 个窗口无样本（时间范围内无请求或采集缺口）。
          </p>

          <div class="mon-card">
            <h2 class="ws-section-title">汇总（样本数 {{ trendData.sample_count }}）</h2>
            <div class="ws-table-wrap" tabindex="0" role="region" aria-label="接口趋势汇总">
              <table class="ws-table is-stackable">
                <thead>
                  <tr>
                    <th scope="col">版本</th><th scope="col">接口组</th><th scope="col">请求</th>
                    <th scope="col">HTTP 错误率</th><th scope="col">业务失败率</th>
                    <th scope="col">逐题失败率</th><th scope="col">P50</th><th scope="col">P95</th><th scope="col">P99</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="row in trendData.summary" :key="`${row.version}-${row.endpoint_group}`">
                    <td data-label="版本" class="ws-mono">{{ row.version }}</td>
                    <td data-label="接口组">{{ row.endpoint_group }}</td>
                    <td data-label="请求" class="is-numeric">{{ formatNumber(row.requests) }}</td>
                    <td data-label="HTTP 错误率" class="is-numeric">{{ formatPercent(row.error_rate) }}</td>
                    <td data-label="业务失败率" class="is-numeric">{{ formatPercent(row.business_failure_rate) }}</td>
                    <td data-label="逐题失败率" class="is-numeric">{{ formatPercent(row.item_failure_rate) }}</td>
                    <td data-label="P50" class="is-numeric">{{ row.latency_ms?.p50 ?? '未知' }} ms</td>
                    <td data-label="P95" class="is-numeric">{{ row.latency_ms?.p95 ?? '未知' }} ms</td>
                    <td data-label="P99" class="is-numeric">{{ row.latency_ms?.p99 ?? '未知' }} ms</td>
                  </tr>
                  <tr v-if="!trendData.summary?.length">
                    <td colspan="9" class="ws-muted mon-empty-cell">所选范围与筛选条件下没有样本（未知，而非 0）。</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p class="mon-meta">桶边界（ms）：{{ (trendData.bucket_bounds_ms || []).join(' / ') }} / 溢出桶</p>
          </div>
        </template>
      </section>

      <!-- 队列与 Worker -->
      <section v-if="activeTab === 'queues'" class="mon-panel" role="tabpanel" aria-label="队列与 Worker">
        <div v-if="blocks.queues.loading && !queuesData" class="mon-state" role="status">正在加载队列与 Worker 状态…</div>
        <div v-else-if="blocks.queues.error && !queuesData" class="ws-alert is-danger" role="alert">
          <span>{{ blocks.queues.error }}</span>
          <button type="button" class="ws-btn ws-btn-sm" @click="loaders.queues">重试</button>
        </div>
        <template v-else-if="queuesData">
          <div v-if="blocks.queues.error" class="ws-alert is-danger" role="alert">
            <span>刷新失败：{{ blocks.queues.error }}（以下为上次成功读取的数据）</span>
            <button type="button" class="ws-btn ws-btn-sm" @click="loaders.queues">重试</button>
          </div>
          <div class="mon-card">
            <h2 class="ws-section-title">工作负载队列</h2>
            <div class="ws-table-wrap" tabindex="0" role="region" aria-label="工作负载队列">
              <table class="ws-table is-stackable">
                <thead>
                  <tr>
                    <th scope="col">工作负载</th><th scope="col">状态</th>
                    <th scope="col">待处理</th><th scope="col">运行</th><th scope="col">失败</th>
                    <th scope="col">待复核</th><th scope="col">最久等待</th>
                    <th scope="col">Redis 深度</th><th scope="col">在线副本</th>
                    <th scope="col">最近完成</th><th scope="col">受影响教学班</th><th scope="col">操作</th>
                  </tr>
                </thead>
                <tbody>
                  <tr
                    v-for="item in queuesData.items"
                    :key="item.workload"
                    :class="{ 'is-selected': selectedWorkload === item.workload }"
                    :data-workload="item.workload"
                  >
                    <td data-label="工作负载">
                      <button type="button" class="ws-link" @click="selectWorkload(item.workload)">{{ item.label }}</button>
                    </td>
                    <td data-label="状态">
                      <span class="ws-badge" :class="workloadTone(item.status)">
                        {{ WORKLOAD_STATUS_LABELS[item.status] || item.status }}
                      </span>
                    </td>
                    <td data-label="待处理" class="is-numeric">{{ item.pending }}</td>
                    <td data-label="运行" class="is-numeric">{{ item.running }}</td>
                    <td data-label="失败" class="is-numeric">{{ item.failed }}</td>
                    <td data-label="待复核" class="is-numeric">{{ item.pending_review }}</td>
                    <td data-label="最久等待" class="is-numeric">{{ formatDuration(item.oldest_wait_seconds) }}</td>
                    <td data-label="Redis 深度" class="is-numeric">
                      {{ queueDepthText(item) }}
                      <small v-if="item.transport === 'pubsub'" class="ws-muted">（Pub/Sub）</small>
                    </td>
                    <td data-label="在线副本" class="is-numeric">{{ item.worker?.online_replicas ?? 0 }}</td>
                    <td data-label="最近完成">{{ formatStamp(item.recent_completed_at) }}</td>
                    <td data-label="受影响教学班" class="is-numeric">{{ item.extra?.affected_offering_count ?? '—' }}</td>
                    <td data-label="操作" class="is-actions">
                      <button type="button" class="ws-btn ws-btn-sm" @click="selectWorkload(item.workload)">详情</button>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p class="mon-meta">
              List 队列显示 Redis 实际深度；Pub/Sub 与数据库轮询的队列深度不适用，待处理数来自数据库事实表。
            </p>
          </div>

          <div v-if="selectedWorkloadItem" class="mon-card" :aria-label="`${selectedWorkloadItem.label} 详情`">
            <header class="mon-detail-head">
              <h2 class="ws-section-title">{{ selectedWorkloadItem.label }} · 详情</h2>
              <button type="button" class="ws-btn ws-btn-sm" @click="selectWorkload(selectedWorkloadItem.workload)">收起</button>
            </header>
            <dl class="mon-kv">
              <div><dt>队列名称</dt><dd class="ws-mono">{{ selectedWorkloadItem.queue_name || '—' }}</dd></div>
              <div><dt>传输方式</dt><dd>{{ selectedWorkloadItem.transport }}</dd></div>
              <div><dt>任务类型</dt><dd class="ws-mono">{{ selectedWorkloadItem.task_type }}</dd></div>
              <div><dt>状态</dt><dd>{{ WORKLOAD_STATUS_LABELS[selectedWorkloadItem.status] || selectedWorkloadItem.status }}</dd></div>
              <div v-if="selectedWorkloadItem.extra?.ai_scope"><dt>AI 范围</dt><dd>{{ selectedWorkloadItem.extra.ai_scope }}</dd></div>
              <div v-if="selectedWorkloadItem.extra?.offering_ids?.length">
                <dt>受影响教学班编号</dt><dd>{{ selectedWorkloadItem.extra.offering_ids.join('、') }}</dd>
              </div>
            </dl>
            <div class="ws-table-wrap" tabindex="0" role="region" aria-label="Worker 副本">
              <table class="ws-table is-stackable">
                <thead>
                  <tr>
                    <th scope="col">角色</th><th scope="col">状态</th><th scope="col">活跃任务</th>
                    <th scope="col">最近心跳</th><th scope="col">最近认领</th><th scope="col">最近进展</th>
                    <th scope="col">最近完成</th><th scope="col">版本</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="(rep, index) in selectedWorkloadItem.worker?.replicas || []" :key="index">
                    <td data-label="角色">{{ rep.role }}</td>
                    <td data-label="状态">
                      <span class="ws-badge" :class="rep.state === 'idle' || rep.state === 'busy' ? 'is-primary' : 'is-warning'">
                        {{ rep.state }} · {{ rep.reason }}
                      </span>
                    </td>
                    <td data-label="活跃任务" class="is-numeric">{{ rep.active_tasks }}</td>
                    <td data-label="最近心跳">{{ formatStamp(rep.heartbeat_at) }}</td>
                    <td data-label="最近认领">{{ formatStamp(rep.last_claim_at) }}</td>
                    <td data-label="最近进展">{{ formatStamp(rep.last_progress_at) }}</td>
                    <td data-label="最近完成">{{ formatStamp(rep.last_completed_at) }}</td>
                    <td data-label="版本" class="ws-mono">{{ rep.app_version }}</td>
                  </tr>
                  <tr v-if="!selectedWorkloadItem.worker?.replicas?.length">
                    <td colspan="8" class="ws-muted mon-empty-cell">没有该角色的 Worker 心跳记录。</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <div class="mon-links">
              <button type="button" class="ws-link" @click="go('/admin/task-recovery', { task_type: selectedWorkloadItem.task_type })">
                进入任务恢复
              </button>
              <button type="button" class="ws-link" @click="go('/admin/logs', { q: selectedWorkloadItem.task_type })">查看相关日志</button>
            </div>
            <details v-if="selectedWorkloadItem.details && Object.keys(selectedWorkloadItem.details).length" class="mon-details">
              <summary>诊断详情</summary>
              <pre>{{ JSON.stringify(selectedWorkloadItem.details, null, 2) }}</pre>
            </details>
          </div>

          <div class="mon-card">
            <h2 class="ws-section-title">Worker 角色（七类）</h2>
            <div class="ws-table-wrap" tabindex="0" role="region" aria-label="Worker 角色">
              <table class="ws-table is-stackable">
                <thead>
                  <tr>
                    <th scope="col">角色</th><th scope="col">启用</th><th scope="col">在线副本</th>
                    <th scope="col">总副本</th><th scope="col">状态</th><th scope="col">最近心跳</th><th scope="col">队列</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="(info, role) in queuesData.workers" :key="role" :data-role="role">
                    <td data-label="角色">{{ info.label }} <span class="ws-mono ws-muted">{{ role }}</span></td>
                    <td data-label="启用">{{ info.enabled ? '是' : '否' }}</td>
                    <td data-label="在线副本" class="is-numeric">{{ info.online_replicas }}</td>
                    <td data-label="总副本" class="is-numeric">{{ info.total_replicas }}</td>
                    <td data-label="状态">
                      <span v-if="info.representative" class="ws-badge" :class="['idle', 'busy'].includes(info.representative.state) ? 'is-primary' : (info.enabled ? 'is-warning' : '')">
                        {{ info.representative.state }} · {{ info.representative.reason }}
                      </span>
                      <span v-else class="ws-badge">{{ info.enabled ? '离线' : '未启用' }}</span>
                    </td>
                    <td data-label="最近心跳">{{ formatStamp(info.representative?.heartbeat_at) }}</td>
                    <td data-label="队列" class="ws-mono">{{ (info.representative?.queues || []).join(', ') || '—' }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </template>
      </section>

      <!-- 实验资源 -->
      <section v-if="activeTab === 'lab'" class="mon-panel" role="tabpanel" aria-label="实验资源">
        <div v-if="blocks.lab.loading && !labData" class="mon-state" role="status">正在加载实验资源余量…</div>
        <div v-else-if="blocks.lab.error && !labData" class="ws-alert is-danger" role="alert">
          <span>{{ blocks.lab.error }}</span>
          <button type="button" class="ws-btn ws-btn-sm" @click="loaders.lab">重试</button>
        </div>
        <template v-else-if="labData">
          <div v-if="blocks.lab.error" class="ws-alert is-danger" role="alert">
            <span>刷新失败：{{ blocks.lab.error }}（以下为上次成功读取的数据）</span>
            <button type="button" class="ws-btn ws-btn-sm" @click="loaders.lab">重试</button>
          </div>
          <div class="mon-stat-grid">
            <div class="mon-stat">
              <span class="ws-muted">CPU 配额</span>
              <strong class="ws-mono">{{ labCapacity.free_cpus }} / {{ labCapacity.total_cpus }}</strong>
              <small>可用 / 总额（已用 {{ labCapacity.used_cpus }}）</small>
            </div>
            <div class="mon-stat">
              <span class="ws-muted">内存</span>
              <strong class="ws-mono">{{ formatNumber(labCapacity.free_memory_mb) }} MiB</strong>
              <small>可用 / {{ formatNumber(labCapacity.total_memory_mb) }} MiB（交互预留 {{ formatNumber(labCapacity.interactive_reserved_memory_mb) }}）</small>
            </div>
            <div class="mon-stat">
              <span class="ws-muted">磁盘余量</span>
              <strong class="ws-mono">{{ formatNumber(labCapacity.disk_free_mb) }} MiB</strong>
              <small>水位 {{ formatNumber(labCapacity.min_free_disk_mb) }} MiB</small>
            </div>
            <div class="mon-stat">
              <span class="ws-muted">Kernel 上限 / 训练并发</span>
              <strong class="ws-mono">{{ labCapacity.max_kernels }} / {{ labCapacity.training_concurrency }}</strong>
              <small>GPU {{ labCapacity.gpu_enabled ? '已启用' : '未启用' }}</small>
            </div>
          </div>
          <div class="mon-card">
            <h2 class="ws-section-title">租约与容器归属</h2>
            <p class="mon-meta">
              活跃 {{ labData.counts?.active || 0 }} · 空闲 {{ labData.counts?.idle || 0 }} ·
              启动中 {{ labData.counts?.starting || 0 }} · 恢复中 {{ labData.counts?.recovering || 0 }} ·
              待回收 {{ labData.counts?.pending_reclaim || 0 }} · 归属未知 {{ labData.counts?.unknown_owner || 0 }}
              <template v-if="labData.docker && !labData.docker.available"> · Docker：{{ labData.docker.reason }}</template>
            </p>
            <div class="ws-table-wrap" tabindex="0" role="region" aria-label="资源租约">
              <table class="ws-table is-stackable">
                <thead>
                  <tr>
                    <th scope="col">租约键</th><th scope="col">类型</th><th scope="col">状态</th>
                    <th scope="col">容器</th><th scope="col">CPU</th><th scope="col">内存 (MiB)</th>
                    <th scope="col">GPU</th><th scope="col">过期时间</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="lease in labLeases" :key="lease.key" :data-lease="lease.key">
                    <td data-label="租约键" class="ws-mono">{{ lease.key }}</td>
                    <td data-label="类型">{{ lease.kind }}</td>
                    <td data-label="状态">
                      <span class="ws-badge" :class="lease.state === 'pending_reclaim' ? 'is-danger' : (lease.expired ? 'is-warning' : 'is-primary')">
                        {{ lease.state }}{{ lease.expired ? '（租约过期）' : '' }}
                      </span>
                    </td>
                    <td data-label="容器">{{ lease.container_state }}</td>
                    <td data-label="CPU" class="is-numeric">{{ lease.cpus }}</td>
                    <td data-label="内存 (MiB)" class="is-numeric">{{ lease.memory_mb }}</td>
                    <td data-label="GPU">{{ lease.gpu || '—' }}</td>
                    <td data-label="过期时间">{{ formatStamp(lease.expires_at) }}</td>
                  </tr>
                  <tr v-if="!labLeases.length">
                    <td colspan="8" class="ws-muted mon-empty-cell">当前没有资源租约。</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <ul v-if="labAttributes.length" class="mon-list mon-attribution">
              <li v-for="item in labAttributes" :key="item.cause">
                <span class="ws-badge is-warning">{{ item.cause }}</span>
                <span>{{ item.message }}</span>
              </li>
            </ul>
            <p v-if="labData.containers?.unknown_owner?.length" class="mon-meta">
              归属未知容器：{{ labData.containers.unknown_owner.map(c => c.name || c).join('、') }}
            </p>
            <p class="mon-meta">监控查询只读；资源处置由任务恢复页执行。</p>
            <div class="mon-links">
              <button type="button" class="ws-link" @click="go('/admin/task-recovery', { task_type: 'lab_run' })">实验任务恢复</button>
              <button type="button" class="ws-link" @click="go('/admin/task-recovery', { task_type: 'kernel_exec' })">内核任务恢复</button>
            </div>
          </div>
          <div v-if="labCapacity.gpu_devices?.length" class="mon-card">
            <h2 class="ws-section-title">GPU 设备独占租约</h2>
            <ul class="mon-list">
              <li v-for="device in labCapacity.gpu_devices" :key="device.device">
                <strong class="ws-mono">{{ device.device }}</strong>
                <span class="ws-badge" :class="device.exclusive_used ? 'is-warning' : 'is-primary'">
                  {{ device.exclusive_used ? '占用中' : '空闲' }}
                </span>
                <span v-if="device.leases?.length" class="ws-muted">{{ device.leases.map(l => l.key).join('、') }}</span>
              </li>
            </ul>
          </div>
        </template>
      </section>

      <!-- 考试保障 -->
      <section v-if="activeTab === 'exams'" class="mon-panel" role="tabpanel" aria-label="考试保障">
        <div v-if="selectedExamId" class="mon-card">
          <div class="mon-detail-head">
            <button type="button" class="ws-btn ws-btn-sm" @click="backToExamList">返回考试列表</button>
            <button type="button" class="ws-btn ws-btn-sm" @click="loaders.examDetail">刷新</button>
          </div>
          <div v-if="blocks.examDetail.loading && !examDetail" class="mon-state" role="status">正在加载场次详情…</div>
          <div v-else-if="blocks.examDetail.error && !examDetail" class="ws-alert is-danger" role="alert">
            <span>{{ blocks.examDetail.error }}</span>
            <button type="button" class="ws-btn ws-btn-sm" @click="loaders.examDetail">重试</button>
          </div>
          <template v-else-if="examDetail">
            <h2 class="ws-section-title">{{ examDetail.title }} · 场次保障</h2>
              <div class="mon-stat-grid">
                <div class="mon-stat"><span class="ws-muted">应考</span><strong class="ws-mono">{{ examCount(examDetail, 'expected') }}</strong><small>已开考 {{ examCount(examDetail, 'started') }}</small></div>
                <div class="mon-stat"><span class="ws-muted">作答中</span><strong class="ws-mono">{{ examCount(examDetail, 'in_progress') }}</strong><small>无作答变化 {{ examCount(examDetail, 'no_change') }}</small></div>
                <div class="mon-stat"><span class="ws-muted">保存异常</span><strong class="ws-mono">{{ examCount(examDetail, 'save_abnormal') }}</strong><small>已恢复答卷 {{ examCount(examDetail, 'save_recovered') }}</small></div>
                <div class="mon-stat"><span class="ws-muted">超时待收</span><strong class="ws-mono">{{ examCount(examDetail, 'timeout_pending') }}</strong><small>交卷中 {{ (examCount(examDetail, 'submitted') + examCount(examDetail, 'grading')) }}</small></div>
                <div class="mon-stat"><span class="ws-muted">待评分</span><strong class="ws-mono">{{ examCount(examDetail, 'pending_grading') }}</strong><small>待复核 {{ examCount(examDetail, 'pending_review') }}</small></div>
              </div>
              <p class="mon-meta">
                保存请求失败率 {{ formatPercent(examDetail.rates?.save_request_failure_rate) }}
                （分母状态 {{ examDetail.rates?.denominator_status?.save_requests }}）
                · 逐题失败率 {{ formatPercent(examDetail.rates?.item_failure_rate) }}
                · 受影响比例 {{ formatPercent(examDetail.rates?.affected_ratio) }}
                · 按规则拒绝 {{ examDetail.save_stats?.expected_rejections ?? 0 }}
              </p>
              <div class="mon-links">
                <button type="button" class="ws-link" @click="go('/admin/exams/' + selectedExamId + '/assurance')">独立保障页</button>
                <button type="button" class="ws-link" @click="go('/admin/alerts', { rule_name: 'exam_save_failures' })">查看考试保存告警</button>
                <button type="button" class="ws-link" @click="go('/admin/task-recovery', { task_type: 'judge_exam' })">考试判题任务恢复</button>
              </div>
              <h3 class="ws-section-title">逐人核对</h3>
              <div class="ws-table-wrap" tabindex="0" role="region" aria-label="考生答卷核对">
                <table class="ws-table is-stackable">
                  <thead>
                    <tr>
                      <th scope="col">学生</th><th scope="col">状态</th><th scope="col">交卷原因</th>
                      <th scope="col">最后保存</th><th scope="col">最高答案版本</th>
                      <th scope="col">异常题数</th><th scope="col">成绩</th><th scope="col">超时待收</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="student in examDetail.students" :key="student.submission_id">
                      <td data-label="学生">{{ student.name }} <span class="ws-muted ws-mono">{{ student.student_no }}</span></td>
                      <td data-label="状态">{{ student.status }}</td>
                      <td data-label="交卷原因">{{ student.submission_reason || '—' }}</td>
                      <td data-label="最后保存">{{ formatStamp(student.last_saved_at) }}</td>
                      <td data-label="最高答案版本" class="is-numeric">{{ student.max_answer_version ?? '—' }}</td>
                      <td data-label="异常题数" class="is-numeric">{{ student.save_anomaly_questions }}</td>
                      <td data-label="成绩" class="is-numeric">{{ student.score ?? '—' }}</td>
                      <td data-label="超时待收">{{ student.pending ? '是' : '否' }}</td>
                    </tr>
                    <tr v-if="!examDetail.students?.length">
                      <td colspan="8" class="ws-muted mon-empty-cell">尚无开考记录。</td>
                    </tr>
                  </tbody>
                </table>
              </div>
              <h3 class="ws-section-title">保存异常回执（脱敏）</h3>
              <div class="ws-table-wrap" tabindex="0" role="region" aria-label="保存异常回执">
                <table class="ws-table is-stackable">
                  <thead>
                    <tr>
                      <th scope="col">时间</th><th scope="col">请求编号</th><th scope="col">答卷</th>
                      <th scope="col">题目</th><th scope="col">入口</th><th scope="col">错误码</th>
                      <th scope="col">结果</th><th scope="col">恢复依据</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="event in examDetail.events" :key="event.id">
                      <td data-label="时间">{{ formatStamp(event.occurred_at) }}</td>
                      <td data-label="请求编号" class="ws-mono">{{ event.request_id }}</td>
                      <td data-label="答卷" class="is-numeric">{{ event.submission_id }}</td>
                      <td data-label="题目" class="is-numeric">{{ event.question_id ?? '整批' }}</td>
                      <td data-label="入口">{{ event.entry }}</td>
                      <td data-label="错误码">{{ event.error_code }}</td>
                      <td data-label="结果">
                        <span class="ws-badge" :class="event.outcome === 'recovered' ? 'is-primary' : (event.outcome === 'pending' ? 'is-warning' : '')">
                          {{ EVENT_OUTCOME_LABELS[event.outcome] || event.outcome }}
                        </span>
                      </td>
                      <td data-label="恢复依据">{{ event.recovery_basis || '—' }}</td>
                    </tr>
                    <tr v-if="!examDetail.events?.length">
                      <td colspan="8" class="ws-muted mon-empty-cell">该场次暂无保存异常记录。</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </template>
            <div v-else class="mon-state" role="status">正在加载场次详情…</div>
          </div>
        <template v-else>
          <div v-if="blocks.exams.loading && !examsData" class="mon-state" role="status">正在加载考试保障视图…</div>
          <div v-else-if="blocks.exams.error && !examsData" class="ws-alert is-danger" role="alert">
            <span>{{ blocks.exams.error }}</span>
            <button type="button" class="ws-btn ws-btn-sm" @click="loaders.exams">重试</button>
          </div>
          <div v-else-if="examsData" class="mon-card">
            <div class="ws-table-wrap" tabindex="0" role="region" aria-label="考试列表">
              <table class="ws-table is-stackable">
                <thead>
                  <tr>
                    <th scope="col">考试</th><th scope="col">状态</th><th scope="col">应考</th>
                    <th scope="col">已开考</th><th scope="col">保存异常</th><th scope="col">超时待收</th>
                    <th scope="col">待评分</th><th scope="col">待复核</th><th scope="col">操作</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="exam in examsData.items" :key="exam.exam_id" :data-exam="exam.exam_id">
                    <td data-label="考试">
                      <strong>{{ exam.title }}</strong>
                      <span class="ws-muted ws-mono">#{{ exam.exam_id }}</span>
                    </td>
                    <td data-label="状态">{{ exam.status }}</td>
                    <td data-label="应考" class="is-numeric">{{ examCount(exam, 'expected') }}</td>
                    <td data-label="已开考" class="is-numeric">{{ examCount(exam, 'started') }}</td>
                    <td data-label="保存异常" class="is-numeric">
                      <span :class="examCount(exam, 'save_abnormal') ? 'ws-badge is-warning' : ''">{{ examCount(exam, 'save_abnormal') }}</span>
                    </td>
                    <td data-label="超时待收" class="is-numeric">{{ examCount(exam, 'timeout_pending') }}</td>
                    <td data-label="待评分" class="is-numeric">{{ examCount(exam, 'pending_grading') }}</td>
                    <td data-label="待复核" class="is-numeric">{{ examCount(exam, 'pending_review') }}</td>
                    <td data-label="操作" class="is-actions">
                      <button type="button" class="ws-btn ws-btn-sm" @click="selectExam(exam.exam_id)">查看保障视图</button>
                    </td>
                  </tr>
                  <tr v-if="!examsData.items?.length">
                    <td colspan="9" class="ws-muted mon-empty-cell">暂无考试记录。</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
          <div v-else class="mon-state" role="status">正在加载考试保障视图…</div>
        </template>
      </section>

      <!-- AI 用量与成本 -->
      <section v-if="activeTab === 'ai'" class="mon-panel" role="tabpanel" aria-label="AI 用量与成本">
        <div v-if="blocks.ai.loading && !aiData" class="mon-state" role="status">正在加载 AI 用量与成本…</div>
        <div v-else-if="blocks.ai.error && !aiData" class="ws-alert is-danger" role="alert">
          <span>{{ blocks.ai.error }}</span>
          <button type="button" class="ws-btn ws-btn-sm" @click="loaders.ai">重试</button>
        </div>
        <template v-else-if="aiData">
          <div class="mon-stat-grid">
            <div class="mon-stat">
              <span class="ws-muted">AI 状态</span>
              <strong>{{ aiData.status?.enabled ? '已启用' : '未启用' }}</strong>
              <small>配置就绪 {{ aiData.status?.ready ? '是' : '否' }} · 允许模块 {{ (aiData.status?.allowed_modules || []).join('、') || '无' }}</small>
            </div>
            <div class="mon-stat">
              <span class="ws-muted">实际调用尝试</span>
              <strong class="ws-mono">{{ formatNumber(aiData.summary?.attempts) }}</strong>
              <small>逻辑调用 {{ formatNumber(aiData.summary?.logical_calls) }}</small>
            </div>
            <div class="mon-stat">
              <span class="ws-muted">估算费用</span>
              <strong class="ws-mono">{{ formatAiCosts(aiData.summary) }}</strong>
              <small>未知费用 {{ aiData.summary?.billed_unknown ?? 0 }} 笔</small>
            </div>
            <div class="mon-stat">
              <span class="ws-muted">失败 / 转复核</span>
              <strong class="ws-mono">{{ formatNumber(aiData.summary?.failed) }} / {{ formatNumber(aiData.summary?.review_required) }}</strong>
              <small>失败率 {{ formatPercent(aiData.summary?.failure_rate) }}</small>
            </div>
          </div>
          <div class="mon-card">
            <h2 class="ws-section-title">按模块与模型汇总</h2>
            <div class="ws-table-wrap" tabindex="0" role="region" aria-label="AI 用量汇总">
              <table class="ws-table is-stackable">
                <thead>
                  <tr>
                    <th scope="col">模块</th><th scope="col">用途</th><th scope="col">模型</th>
                    <th scope="col">尝试数</th><th scope="col">Token（输入/输出）</th>
                    <th scope="col">估算费用</th><th scope="col">失败</th><th scope="col">待核对</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="row in aiData.items || []" :key="`${row.module}-${row.purpose}-${row.model}-${row.pricing_version_id ?? row.pricing_version}-${row.currency}`">
                    <td data-label="模块">{{ row.module }}</td>
                    <td data-label="用途">{{ row.purpose }}</td>
                    <td data-label="模型" class="ws-mono">{{ row.model }}</td>
                    <td data-label="尝试数" class="is-numeric">{{ formatNumber(row.attempts) }}</td>
                    <td data-label="Token（输入/输出）" class="is-numeric">{{ formatNumber(row.prompt_tokens) }} / {{ formatNumber(row.completion_tokens) }}</td>
                    <td data-label="估算费用" class="is-numeric">{{ row.estimated_cost ?? '—' }} {{ row.currency || '' }}</td>
                    <td data-label="失败" class="is-numeric">{{ formatNumber(row.failed) }}</td>
                    <td data-label="待核对" class="is-numeric">{{ formatNumber(row.billed_unknown + (row.usage_missing || 0)) }}</td>
                  </tr>
                  <tr v-if="!aiData.items?.length">
                    <td colspan="8" class="ws-muted mon-empty-cell">所选时间范围内没有 AI 调用记录（关闭时实际外呼为零）。</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <div class="mon-links">
              <button type="button" class="ws-link" @click="go('/admin/ai-governance')">AI 治理与成本</button>
              <button type="button" class="ws-link" @click="setTab('trends')">接口趋势</button>
            </div>
          </div>
        </template>
      </section>

      <!-- 请求追踪 -->
      <section v-if="activeTab === 'trace'" class="mon-panel" role="tabpanel" aria-label="请求追踪">
        <form class="mon-trace-form" @submit.prevent="submitTrace">
          <label class="mon-inline-field mon-trace-field">
            <span>请求编号（学生回执或错误提示中的编号）</span>
            <input
              v-model="traceInput"
              class="ws-input ws-mono"
              type="search"
              name="request_id"
              placeholder="例如 req_1a2b3c4d5e6f7a8b"
              maxlength="80"
              aria-label="请求编号"
            >
          </label>
          <button type="submit" class="ws-btn ws-btn-primary" :disabled="blocks.trace.loading">追踪</button>
        </form>
        <div v-if="blocks.trace.loading" class="mon-state" role="status">正在查询请求链路…</div>
        <div v-else-if="blocks.trace.error" class="ws-alert is-danger" role="alert">
          <span>{{ blocks.trace.error }}</span>
          <button type="button" class="ws-btn ws-btn-sm" @click="loaders.trace">重试</button>
        </div>
        <template v-else-if="traceData">
          <p v-if="!traceData.found" class="ws-alert is-warning">未找到请求 {{ traceData.request_id }} 对应的任务、保存异常或日志记录。</p>
          <template v-else>
            <div v-if="traceData.tasks?.length" class="mon-card">
              <h2 class="ws-section-title">关联任务与执行尝试</h2>
              <article v-for="task in traceData.tasks" :key="`${task.task_type}-${task.task_id}`" class="mon-trace-task">
                <h3>
                  <span class="ws-mono">{{ task.task_type }}#{{ task.task_id }}</span>
                  <span class="ws-badge" :class="task.final_outcome === 'failed' ? 'is-danger' : 'is-primary'">
                    {{ traceOutcomeLabel(task.final_outcome) }}
                  </span>
                </h3>
                <p class="mon-meta">客户端幂等号：{{ task.client_idempotency_key || '—' }}</p>
                <div class="ws-table-wrap" tabindex="0">
                  <table class="ws-table is-stackable">
                    <thead>
                      <tr>
                        <th scope="col">尝试</th><th scope="col">结果</th><th scope="col">角色</th>
                        <th scope="col">执行实例</th><th scope="col">开始</th><th scope="col">结束</th>
                        <th scope="col">结果修订</th><th scope="col">错误分类</th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr v-for="(attempt, index) in task.all_attempts" :key="index">
                        <td data-label="尝试" class="is-numeric">{{ attempt.attempt_no }}</td>
                        <td data-label="结果">{{ traceOutcomeLabel(attempt.outcome) }}</td>
                        <td data-label="角色">{{ attempt.worker_role || '—' }}</td>
                        <td data-label="执行实例" class="ws-mono">{{ attempt.execution_instance || '—' }}</td>
                        <td data-label="开始">{{ formatStamp(attempt.started_at) }}</td>
                        <td data-label="结束">{{ formatStamp(attempt.ended_at) }}</td>
                        <td data-label="结果修订" class="is-numeric">{{ attempt.result_revision ?? '—' }}</td>
                        <td data-label="错误分类">{{ attempt.error_class || '—' }}</td>
                      </tr>
                    </tbody>
                  </table>
                </div>
              </article>
            </div>
            <div v-if="traceData.exam_save_events?.length" class="mon-card">
              <h2 class="ws-section-title">考试保存异常</h2>
              <ul class="mon-list">
                <li v-for="event in traceData.exam_save_events" :key="event.id">
                  <span class="ws-badge" :class="event.outcome === 'recovered' ? 'is-primary' : 'is-warning'">
                    {{ EVENT_OUTCOME_LABELS[event.outcome] || event.outcome }}
                  </span>
                  <span class="ws-mono">{{ event.error_code }}</span>
                  <span class="ws-muted">答卷 {{ event.submission_id }} · 题目 {{ event.question_id ?? '整批' }} · {{ formatStamp(event.occurred_at) }}</span>
                </li>
              </ul>
            </div>
            <div v-if="traceData.logs?.length" class="mon-card">
              <h2 class="ws-section-title">相关日志（{{ traceData.logs.length }}）</h2>
              <ul class="mon-log-list">
                <li v-for="(log, index) in traceData.logs" :key="index">
                  <span class="ws-mono ws-muted">{{ log._source || log.role || 'log' }}</span>
                  <span class="ws-badge" :class="log.level === 'ERROR' ? 'is-danger' : (log.level === 'WARNING' ? 'is-warning' : '')">{{ log.level }}</span>
                  <span class="ws-mono">{{ formatStamp(log.ts) }}</span>
                  <span>{{ log.message }}</span>
                </li>
              </ul>
            </div>
          </template>
        </template>
        <p v-else class="ws-muted">输入请求编号后查看 请求 → 逻辑任务 → 执行尝试 → 最终结果 的完整链路。</p>
      </section>
    </div>
  </AppLayout>
</template>

<style scoped>
.mon-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-width: 0;
}
.mon-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
  flex-wrap: wrap;
}
.mon-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.mon-identity {
  margin: 6px 0 0;
  font-size: 13px;
  word-break: break-word;
}
.mon-inline-field {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: var(--ws-muted);
  white-space: nowrap;
}
.mon-inline-field > span {
  white-space: nowrap;
  flex-shrink: 0;
}
.mon-select {
  width: auto;
  min-height: var(--ws-input-h, 40px);
  min-width: 130px;
}
.mon-tabs {
  display: flex;
  gap: 4px;
  overflow-x: auto;
  border-bottom: 1px solid var(--ws-border);
  padding-bottom: 2px;
}
.mon-tab {
  white-space: nowrap;
  min-height: 40px;
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.mon-tab-badge {
  font-size: 11px;
  padding: 1px 6px;
}
.mon-panel {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-width: 0;
}
.mon-card {
  background: var(--ws-surface);
  border: 1px solid var(--ws-border);
  border-radius: var(--ws-radius-md, 6px);
  padding: 16px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
}
.mon-stat-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 12px;
}
.mon-stat {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
  padding: 14px 16px;
  background: var(--ws-surface);
  border: 1px solid var(--ws-border);
  border-radius: var(--ws-radius-md, 6px);
  text-align: left;
  font: inherit;
  color: inherit;
  min-width: 0;
}
button.mon-stat { cursor: pointer; }
button.mon-stat:hover { border-color: var(--ws-primary); }
.mon-stat strong { font-size: 24px; color: var(--ws-ink); }
.mon-stat small { color: var(--ws-muted); font-size: 12px; }
.mon-service-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 12px;
}
.mon-service {
  border: 1px solid var(--ws-border-soft);
  border-radius: var(--ws-radius-md, 6px);
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
}
.mon-service-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}
.mon-service-head h3 { margin: 0; font-size: 15px; }
.mon-service-states {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 6px;
  margin: 0;
}
.mon-service-states dt { font-size: 11px; color: var(--ws-muted); }
.mon-service-states dd { margin: 2px 0 0; font-weight: 600; font-size: 13px; }
.is-ok { color: var(--ws-primary); }
.is-warn { color: var(--ws-warning); }
.is-danger { color: var(--ws-danger); }
.is-info { color: var(--ws-info); }
.is-muted { color: var(--ws-muted); }
.mon-reason { margin: 0; color: var(--ws-warning); font-size: 13px; }
.mon-meta { margin: 0; color: var(--ws-muted); font-size: 12px; word-break: break-word; }
.mon-details summary { cursor: pointer; color: var(--ws-link, var(--ws-primary)); font-size: 13px; }
.mon-details pre {
  margin: 8px 0 0;
  padding: 10px;
  background: var(--ws-surface-subtle);
  border-radius: var(--ws-radius, 4px);
  font-size: 12px;
  max-height: 240px;
  overflow: auto;
  white-space: pre-wrap;
  word-break: break-word;
}
.mon-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.mon-list li {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 8px 0;
  border-bottom: 1px solid var(--ws-border-soft);
}
.mon-list li:last-child { border-bottom: none; }
.mon-links {
  display: flex;
  gap: 12px;
  flex-wrap: wrap;
  font-size: 13px;
}
.mon-links .ws-link {
  background: none;
  border: none;
  padding: 0;
  cursor: pointer;
  text-decoration: underline;
  color: var(--ws-primary);
  min-height: 32px;
}
.mon-toolbar {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.mon-chart-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
  gap: 12px;
}
.mon-state {
  padding: 24px;
  text-align: center;
  color: var(--ws-muted);
  background: var(--ws-surface-subtle);
  border-radius: var(--ws-radius-md, 6px);
}
.mon-empty-cell { text-align: center; padding: 16px; }
.mon-detail-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.mon-kv {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
  gap: 8px;
  margin: 0;
}
.mon-kv dt { font-size: 12px; color: var(--ws-muted); }
.mon-kv dd { margin: 2px 0 0; font-size: 13px; word-break: break-word; }
.mon-trace-form {
  display: flex;
  align-items: flex-end;
  gap: 12px;
  flex-wrap: wrap;
}
.mon-trace-field {
  flex: 1 1 320px;
  flex-direction: column;
  align-items: stretch;
}
.mon-trace-task {
  border-top: 1px solid var(--ws-border-soft);
  padding-top: 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.mon-trace-task h3 {
  margin: 0;
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 15px;
}
.mon-log-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 13px;
}
.mon-log-list li {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  align-items: baseline;
  padding: 4px 0;
  border-bottom: 1px solid var(--ws-border-soft);
  word-break: break-word;
}
.mon-attribution { margin-top: 4px; }
@media (max-width: 720px) {
  .mon-head, .mon-toolbar { flex-direction: column; align-items: stretch; }
  .mon-actions { width: 100%; }
  .mon-select { width: 100%; }
  .mon-chart-grid { grid-template-columns: 1fr; }
  .mon-service-states { grid-template-columns: 1fr; }
  .mon-trace-form { flex-direction: column; align-items: stretch; }
  .mon-trace-field { flex: 0 0 auto; width: 100%; }
  .mon-tab { min-height: var(--ws-touch-h, 44px); }
}
</style>
