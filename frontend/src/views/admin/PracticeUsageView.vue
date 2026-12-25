<script setup>
// 管理员练习用量页：按 UTC 日期查看提交量、AI token / 金额消耗与练习队列/Worker 诊断。
// 六态：加载 / 空数据（所选日期没有用量）/ 失败 / 排队（队列积压与原因诊断）/ 额度耗尽 / 权限不足。
import { computed, onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import DashboardAsyncState from '../../components/dashboard/DashboardAsyncState.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import PracticeNotice from '../../components/practice/PracticeNotice.vue'
import {
  formatAmount, formatDurationSeconds, formatTokenCount,
  practiceErrorMessage, resolveQueueDiagnosis,
} from '../../components/practice/practiceHelpers.js'
import { adminPracticeAPI } from '../../api/practice.js'
import { useAppStore } from '../../stores/app.js'
import { formatDateTime } from '../../utils/format.js'

const app = useAppStore()

// 练习额度按服务端 UTC 日结算，并非本地自然日。
const utcDay = () => new Date().toISOString().slice(0, 10)
const date = ref(utcDay())
const usage = ref(null)
const isToday = computed(() => usage.value?.date === utcDay())
let requestId = 0
const loading = ref(true)
const error = ref('')
const forbidden = ref(false)

const queue = computed(() => usage.value?.queue || {})
const worker = computed(() => queue.value?.worker || null)
const diagnosis = computed(() => resolveQueueDiagnosis(queue.value))
const activeTasks = computed(() => (Array.isArray(queue.value?.active_tasks) ? queue.value.active_tasks : []))
const hasDiagnostics = computed(() => Boolean(worker.value || diagnosis.value || activeTasks.value.length))

const tokensUsed = computed(() => Number(usage.value?.ai_tokens_used || 0))
const tokensBudget = computed(() => Number(usage.value?.ai_budget_tokens || 0))
const amountUsed = computed(() => Number(usage.value?.ai_amount_used || 0))
const amountBudget = computed(() => Number(usage.value?.ai_budget_amount || 0))
const quotaExhausted = computed(() => (
  (tokensBudget.value > 0 && tokensUsed.value >= tokensBudget.value)
  || (amountBudget.value > 0 && amountUsed.value >= amountBudget.value)
))
const tokenRatio = computed(() => (
  tokensBudget.value > 0 ? Math.min(100, Math.round((tokensUsed.value / tokensBudget.value) * 100)) : 0
))
const daily = computed(() => usage.value?.daily || [])
const chartRows = computed(() => [...daily.value].sort((a, b) => String(a.date).localeCompare(String(b.date))))
const tableRows = computed(() => [...daily.value].sort((a, b) => String(b.date).localeCompare(String(a.date))))
const maxSubmissions = computed(() => Math.max(1, ...chartRows.value.map((row) => Number(row.submissions || 0))))
const rangeTitle = computed(() => {
  const dates = chartRows.value.map((row) => row.date)
  if (!dates.length) return '每日用量（UTC）'
  return dates.length === 1 ? `${dates[0]} 用量（UTC）` : `${dates[0]} 至 ${dates.at(-1)} 用量（UTC）`
})
const pendingJobs = computed(() => Number(queue.value.pending_ai_jobs ?? 0))

const queuedNoticeTone = computed(() => (diagnosis.value?.severity === 'danger' ? 'danger' : 'warning'))
const queuedNoticeTitle = computed(() => {
  const base = `练习队列排队 ${queue.value.queued} 项`
  if (diagnosis.value?.title && diagnosis.value.code !== 'IDLE') {
    return `${base} · ${diagnosis.value.title}`
  }
  return base
})
const showIdleWorkerAlert = computed(() => (
  !forbidden.value
  && Boolean(usage.value)
  && Number(queue.value.queued || 0) === 0
  && Boolean(diagnosis.value)
  && ['NO_ACTIVE_WORKER', 'WORKER_HEARTBEAT_STALE', 'REDIS_UNAVAILABLE'].includes(diagnosis.value.code)
))

const oldestWaitingText = computed(() => (
  queue.value?.oldest_waiting_seconds != null
    ? formatDurationSeconds(queue.value.oldest_waiting_seconds)
    : '—'
))

const workerStatusMeta = computed(() => {
  const w = worker.value
  if (!w) return { label: '未上报', tone: 'neutral' }
  if (w.status === 'healthy' || Number(w.active_workers || 0) > 0) {
    return { label: `在线（${w.active_workers ?? 0} 个）`, tone: 'primary' }
  }
  if (w.status === 'unknown' || w.redis_available === false) {
    return { label: '状态未知（Redis 不可用）', tone: 'danger' }
  }
  if (w.status === 'stale') {
    return { label: '心跳超时 / 已停止（0 个在线）', tone: 'danger' }
  }
  return { label: '离线（0 个在线）', tone: 'danger' }
})

const lastHeartbeatText = computed(() => {
  const w = worker.value
  if (!w) return '—'
  if (!w.last_heartbeat_at) return '暂无心跳记录'
  const ts = formatDateTime(w.last_heartbeat_at, { seconds: true })
  if (w.heartbeat_age_seconds != null) {
    return `${ts}（${formatDurationSeconds(w.heartbeat_age_seconds)}前）`
  }
  return ts
})

const redisDepthText = computed(() => {
  if (queue.value?.redis_depth === undefined || queue.value?.redis_depth === null) return '—'
  return Number(queue.value.redis_depth) < 0 ? '不可用' : String(queue.value.redis_depth)
})

function taskStatusLabel(task) {
  if (task.grading_status === 'running') return '判题中'
  if (task.grading_status === 'queued') {
    return task.queue_position ? `排队中 #${task.queue_position}` : '排队中'
  }
  return task.grading_status || '未知'
}

function taskDurationText(task) {
  if (task.grading_status === 'running') {
    const run = formatDurationSeconds(task.running_seconds)
    const total = formatDurationSeconds(task.wait_seconds)
    return task.wait_seconds != null ? `运行 ${run}（总计 ${total}）` : `运行 ${run}`
  }
  return `等待 ${formatDurationSeconds(task.wait_seconds)}`
}

function shortUtcDate(iso) {
  const parts = String(iso || '').split('-')
  return parts.length === 3 ? `${parts[1]}/${parts[2]}` : String(iso || '')
}

function barHeight(value) {
  const count = Number(value || 0)
  if (count <= 0) return '4px'
  return `${Math.max(10, Math.round((count / maxSubmissions.value) * 100))}%`
}

async function load() {
  const id = ++requestId
  if (!date.value) date.value = utcDay()
  usage.value = null
  loading.value = true
  error.value = ''
  forbidden.value = false
  try {
    const res = await adminPracticeAPI.getUsage({ date: date.value })
    if (id === requestId) usage.value = res.data
  } catch (e) {
    if (id !== requestId) return
    if (e.response?.status === 403) forbidden.value = true
    error.value = practiceErrorMessage(e, '用量数据加载失败，请稍后重试')
    app.showToast(error.value, 'error')
  } finally {
    if (id === requestId) loading.value = false
  }
}

onMounted(load)
</script>

<template>
  <AppLayout content-mode="detail" mobile-title="练习用量">
    <section class="ws-page practice-usage">
      <header class="ws-page-head">
        <div>
          <h1 class="ws-page-title">练习用量</h1>
          <p class="ws-page-sub">用量按 UTC 日期汇总，预算上限、练习队列与 Worker 心跳显示当前实时状态。</p>
        </div>
        <div class="ws-page-actions">
          <label class="date-field">
            <span class="ws-sr-only">统计日期（UTC）</span>
            <input v-model="date" class="ws-input date-input" type="date" aria-label="统计日期" @change="load" />
          </label>
          <button type="button" class="ws-btn" :disabled="loading" @click="load">
            <AppIcon name="refresh" :size="15" aria-hidden="true" />
            刷新
          </button>
        </div>
      </header>

      <PracticeNotice v-if="forbidden" tone="danger" title="权限不足" assertive>
        练习用量仅管理员可查看。
      </PracticeNotice>

      <PracticeNotice v-else-if="isToday && quotaExhausted" tone="danger" title="今日额度已用完" assertive>
        今日 AI 预算已用尽，新的 AI 判题提交会被拒绝并显示「今日额度已用完」，普通判题与历史只读记录不受影响。
      </PracticeNotice>

      <PracticeNotice
        v-if="!forbidden && Number(queue.queued) > 0"
        :tone="queuedNoticeTone"
        :title="queuedNoticeTitle"
        :assertive="queuedNoticeTone === 'danger'"
      >
        <template v-if="diagnosis?.message">
          {{ diagnosis.message }}
          <template v-if="queue.oldest_waiting_seconds != null">
            （最久等待 {{ oldestWaitingText }}）
          </template>
        </template>
        <template v-else>
          运行中 {{ queue.running ?? 0 }} / 上限 {{ queue.max_concurrent ?? '—' }}，超额部分会明确排队并展示名次。
        </template>
      </PracticeNotice>

      <PracticeNotice
        v-else-if="showIdleWorkerAlert"
        :tone="diagnosis.severity === 'danger' ? 'danger' : 'warning'"
        :title="diagnosis.title"
      >
        {{ diagnosis.message }}
      </PracticeNotice>

      <PracticeNotice
        v-if="!forbidden && pendingJobs > 0"
        tone="info"
        :title="`AI 配置任务排队 ${pendingJobs} 项`"
      >
        一键配置任务在独立队列中执行，不影响正式判题。
      </PracticeNotice>

      <DashboardAsyncState
        v-if="!forbidden"
        :loading="loading"
        :error="Boolean(error)"
        :empty="false"
        @retry="load"
      >
        <div v-if="usage" class="usage-split">
          <section class="usage-main" aria-label="历史用量与队列诊断">
            <section v-if="hasDiagnostics" class="diag-panel" aria-label="练习队列与 Worker 诊断">
              <div class="diag-head">
                <h2 class="ws-section-title">队列与 Worker 诊断</h2>
                <span class="ws-badge" :class="`is-${workerStatusMeta.tone}`">
                  {{ workerStatusMeta.label }}
                </span>
              </div>

              <p
                v-if="diagnosis"
                class="ws-alert diag-reason"
                :class="diagnosis.severity === 'danger' ? 'is-danger' : (diagnosis.severity === 'warning' ? 'is-warning' : '')"
                role="status"
              >
                <strong>{{ diagnosis.title }}：</strong>{{ diagnosis.message }}
              </p>

              <dl class="diag-summary-grid">
                <div class="diag-stat">
                  <dt>活跃 Worker</dt>
                  <dd class="ws-mono">{{ worker ? `${worker.active_workers ?? 0} 个` : '—' }}</dd>
                </div>
                <div class="diag-stat">
                  <dt>最近心跳</dt>
                  <dd class="ws-mono">{{ lastHeartbeatText }}</dd>
                </div>
                <div class="diag-stat">
                  <dt>最久等待时长</dt>
                  <dd class="ws-mono">
                    {{ oldestWaitingText }}
                    <span v-if="queue.oldest_waiting_submission_id"> · #{{ queue.oldest_waiting_submission_id }}</span>
                  </dd>
                </div>
                <div class="diag-stat">
                  <dt>排队 / 运行 / 上限</dt>
                  <dd class="ws-mono">{{ queue.queued ?? 0 }} / {{ queue.running ?? 0 }} / {{ queue.max_concurrent ?? '—' }}</dd>
                </div>
              </dl>

              <div v-if="activeTasks.length" class="ws-table-wrap" tabindex="0" role="region" aria-label="在途练习判题任务">
                <table class="ws-table is-stackable diag-task-table">
                  <caption class="ws-sr-only">当前排队中或运行中的练习判题任务</caption>
                  <thead>
                    <tr>
                      <th scope="col">提交 ID</th>
                      <th scope="col">题目</th>
                      <th scope="col">状态</th>
                      <th scope="col">等待 / 运行时长</th>
                      <th scope="col">重试</th>
                      <th scope="col">最近错误</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="task in activeTasks" :key="task.submission_id">
                      <td data-label="提交 ID" class="ws-mono">#{{ task.submission_id }}</td>
                      <td data-label="题目" class="task-problem-cell">
                        <span class="ws-mono">#{{ task.problem_id }}</span>
                        <span v-if="task.problem_title"> {{ task.problem_title }}</span>
                      </td>
                      <td data-label="状态">
                        <span
                          class="task-status"
                          :class="task.grading_status === 'running' ? 'is-info' : 'is-warning'"
                        >
                          {{ taskStatusLabel(task) }}
                        </span>
                      </td>
                      <td data-label="等待 / 运行时长" class="ws-mono">{{ taskDurationText(task) }}</td>
                      <td data-label="重试" class="is-numeric ws-mono">{{ task.retry_count ?? Math.max(0, (task.attempt_count || 0) - (task.grading_status === 'running' ? 1 : 0)) }}</td>
                      <td data-label="最近错误" class="task-error-cell">{{ task.last_error || '—' }}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
              <p v-else class="ws-help diag-empty-note">当前没有排队中或判题中的练习任务。</p>
            </section>

            <h2 class="ws-section-title panel-title">{{ rangeTitle }}</h2>

            <div v-if="chartRows.length" class="usage-chart" role="img" :aria-label="`${rangeTitle}柱状图`">
              <div v-for="row in chartRows" :key="`bar-${row.date}`" class="chart-col">
                <span class="chart-val ws-mono">{{ row.submissions ?? 0 }}</span>
                <div class="chart-track">
                  <span
                    class="chart-bar"
                    :class="{ 'is-selected': row.date === usage.date }"
                    :style="{ height: barHeight(row.submissions) }"
                  ></span>
                </div>
                <span class="chart-day ws-mono">{{ shortUtcDate(row.date) }}</span>
              </div>
            </div>

            <div v-if="tableRows.length" class="ws-table-wrap" tabindex="0" role="region" aria-label="练习每日用量">
              <table class="ws-table is-stackable">
                <caption class="ws-sr-only">练习每日用量（UTC）</caption>
                <thead>
                  <tr>
                    <th scope="col">日期 (UTC)</th>
                    <th scope="col">提交数</th>
                    <th scope="col">AI 用量 (tokens)</th>
                    <th scope="col">金额</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="row in tableRows" :key="row.date">
                    <td data-label="日期 (UTC)" class="is-numeric">{{ row.date }}</td>
                    <td data-label="提交数" class="is-numeric">{{ row.submissions ?? 0 }}</td>
                    <td data-label="AI 用量 (tokens)" class="is-numeric">{{ formatTokenCount(row.ai_tokens ?? 0) }}</td>
                    <td data-label="金额" class="is-numeric">{{ formatAmount(row.ai_amount ?? 0) }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <div v-else class="ws-empty usage-empty">
              <strong>所选 UTC 日期还没有练习用量记录</strong>
              <p>切换上方日期可查看其他历史统计。</p>
            </div>
          </section>

          <aside class="usage-rail" aria-label="当前预算与队列">
            <section class="rail-block">
              <h2 class="ws-section-title">当前预算</h2>
              <p class="ws-help">按 UTC 日期统计所选日消耗，预算上限为当前配置值。</p>
              <dl class="rail-kv">
                <div>
                  <dt>{{ isToday ? '今日提交' : '所选日提交' }}</dt>
                  <dd class="m-value ws-mono">{{ usage.submissions_today ?? 0 }}</dd>
                </div>
                <div>
                  <dt>{{ isToday ? '今日已用 (tokens)' : '所选日已用 (tokens)' }}</dt>
                  <dd class="ws-mono">
                    {{ formatTokenCount(tokensUsed) }} / {{ tokensBudget ? formatTokenCount(tokensBudget) : '不限' }}
                  </dd>
                </div>
                <div v-if="tokensBudget > 0" class="rail-progress-row">
                  <div class="rail-progress-track" aria-hidden="true">
                    <span
                      class="rail-progress-fill"
                      :class="{ 'is-danger': quotaExhausted }"
                      :style="{ width: `${tokenRatio}%` }"
                    ></span>
                  </div>
                </div>
                <div>
                  <dt>AI 金额</dt>
                  <dd class="ws-mono">
                    {{ formatAmount(amountUsed) }} / {{ amountBudget ? formatAmount(amountBudget) : '不限' }}
                  </dd>
                </div>
              </dl>
            </section>

            <section class="rail-block rail-queue">
              <h3>练习判题队列</h3>
              <p class="queue-line">
                <span class="ws-mono">{{ queue.queued ?? 0 }}</span> 项排队，
                <span class="ws-mono">{{ queue.running ?? 0 }}</span> 项运行，
                并发上限 <span class="ws-mono">{{ queue.max_concurrent ?? '—' }}</span>。
              </p>
              <dl class="rail-kv">
                <div v-if="worker">
                  <dt>判题 Worker</dt>
                  <dd :class="workerStatusMeta.tone === 'danger' ? 'is-danger' : 'is-primary'">
                    {{ workerStatusMeta.label }}
                  </dd>
                </div>
                <div v-if="worker">
                  <dt>最近心跳</dt>
                  <dd class="ws-mono">{{ lastHeartbeatText }}</dd>
                </div>
                <div v-if="queue.oldest_waiting_seconds != null || Number(queue.queued) > 0">
                  <dt>最久等待</dt>
                  <dd class="ws-mono">{{ oldestWaitingText }}</dd>
                </div>
                <div v-if="queue.redis_depth !== undefined">
                  <dt>Redis 队列深度</dt>
                  <dd class="ws-mono">{{ redisDepthText }}</dd>
                </div>
                <div>
                  <dt>配置任务</dt>
                  <dd class="ws-mono">{{ pendingJobs }} 项排队</dd>
                </div>
              </dl>
              <RouterLink to="/admin/practice/settings" class="ws-link rail-link">
                调整练习设置 <AppIcon name="arrow-right" :size="14" aria-hidden="true" />
              </RouterLink>
            </section>
          </aside>
        </div>
      </DashboardAsyncState>
    </section>
  </AppLayout>
</template>

<style scoped>
.practice-usage { display: flex; flex-direction: column; gap: 20px; }
.date-field { display: inline-flex; align-items: center; }
.date-input { width: 164px; height: var(--ws-btn-h); min-height: var(--ws-btn-h); }

.usage-split {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 310px;
  gap: 36px;
  align-items: start;
  padding-top: 22px;
  border-top: 1px solid var(--ws-border);
}
.usage-main { display: flex; flex-direction: column; gap: 20px; min-width: 0; }

.diag-panel {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding-bottom: 20px;
  border-bottom: 1px solid var(--ws-border);
}
.diag-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.diag-reason { margin: 0; }
.diag-summary-grid {
  margin: 0;
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px 20px;
  padding: 12px 14px;
  border: 1px solid var(--ws-border);
  border-radius: var(--ws-radius);
  background: var(--ws-surface-subtle);
}
.diag-stat {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}
.diag-stat dt {
  color: var(--ws-muted);
  font-size: 12px;
}
.diag-stat dd {
  margin: 0;
  color: var(--ws-ink);
  font-size: 13px;
  font-weight: 600;
  overflow-wrap: anywhere;
}
.task-problem-cell,
.task-error-cell {
  max-width: 240px;
  white-space: normal;
  overflow-wrap: anywhere;
}
.task-error-cell {
  color: var(--ws-muted);
  font-size: 12px;
}
.task-status {
  font-size: 13px;
  font-weight: 500;
  white-space: nowrap;
}
.task-status.is-warning { color: var(--ws-warning); }
.task-status.is-info { color: var(--ws-info); }
.diag-empty-note { margin: 0; }

.usage-chart {
  display: flex;
  align-items: flex-end;
  gap: 16px;
  height: 170px;
  padding: 12px 12px 0;
  overflow-x: auto;
}
.chart-col {
  flex: 1;
  min-width: 44px;
  max-width: 84px;
  height: 100%;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
}
.chart-val { font-size: 12px; font-weight: 600; color: var(--ws-ink); }
.chart-track {
  width: 100%;
  flex: 1;
  display: flex;
  align-items: flex-end;
  border-bottom: 1px solid var(--ws-border);
}
.chart-bar {
  display: block;
  width: 100%;
  background: #c3d8cb;
  border-radius: 2px 2px 0 0;
  transition: height var(--ws-duration) ease;
}
.chart-bar.is-selected { background: var(--ws-primary); }
.chart-day { font-size: 12px; color: var(--ws-muted); }

.usage-empty { border-top: 1px solid var(--ws-border); border-bottom: 1px solid var(--ws-border); }

.usage-rail {
  padding-left: 28px;
  border-left: 1px solid var(--ws-border);
  display: flex;
  flex-direction: column;
  gap: 24px;
  min-width: 0;
}
.rail-block { display: flex; flex-direction: column; gap: 10px; }
.rail-block h3 { margin: 0; font-size: 15px; font-weight: 600; color: var(--ws-ink); }
.rail-kv { margin: 4px 0 0; display: flex; flex-direction: column; }
.rail-kv > div {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 0;
  border-bottom: 1px solid var(--ws-border-soft);
}
.rail-kv > div.rail-progress-row { padding: 2px 0 12px; border-bottom: 1px solid var(--ws-border); }
.rail-kv dt { color: var(--ws-muted); font-size: var(--ws-secondary-size); flex-shrink: 0; }
.rail-kv dd { margin: 0; color: var(--ws-ink); font-size: var(--ws-body-size); font-weight: 500; text-align: right; overflow-wrap: anywhere; }
.rail-kv dd.is-primary { color: var(--ws-primary); }
.rail-kv dd.is-danger { color: var(--ws-danger); }
.rail-progress-track { width: 100%; height: 5px; border-radius: 999px; background: var(--ws-border); overflow: hidden; }
.rail-progress-fill { display: block; height: 100%; background: var(--ws-primary); border-radius: 999px; }
.rail-progress-fill.is-danger { background: var(--ws-danger); }

.rail-queue { padding-top: 20px; border-top: 1px solid var(--ws-border); }
.queue-line { margin: 0; color: var(--ws-muted); font-size: var(--ws-secondary-size); line-height: 1.6; }
.rail-link { margin-top: 8px; }

@media (max-width: 960px) {
  .usage-split { grid-template-columns: 1fr; gap: 24px; }
  .usage-rail { padding-left: 0; padding-top: 20px; border-left: 0; border-top: 1px solid var(--ws-border); }
}

@media (max-width: 640px) {
  .diag-summary-grid { grid-template-columns: 1fr; }
}
</style>
