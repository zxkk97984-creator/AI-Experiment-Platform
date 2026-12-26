<script setup>
// 学生「我的练习记录」：个人统计 + 在途排队进度 + 提交历史（含版本与判题方式）。
// 六态：加载 / 空数据 / 失败 / 排队 / 额度耗尽 / 权限不足。
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import PracticePageHeader from '../../components/practice/PracticePageHeader.vue'
import DashboardAsyncState from '../../components/dashboard/DashboardAsyncState.vue'
import PracticeNotice from '../../components/practice/PracticeNotice.vue'
import WsPagination from '../../components/workspace/WsPagination.vue'
import WsActionMenu from '../../components/workspace/WsActionMenu.vue'
import { listErrorVisible, usePracticeLoad } from '../../components/practice/usePracticeLoad.js'
import {
  computeClockOffsetMs, difficultyMeta, formatDurationSeconds, formatScore,
  gradingModeMeta, gradingStatusMeta, isActiveStatus, listOf,
  queuePositionText, submissionElapsedSeconds,
} from '../../components/practice/practiceHelpers.js'
import { extractApiQuotaResetAt } from '../../components/practice/practiceNavigation.js'
import { practiceAPI } from '../../api/practice.js'
import { useAuthStore } from '../../stores/auth.js'
import { formatDateTime } from '../../utils/format.js'

const router = useRouter()
const route = useRoute()
const auth = useAuthStore()

const PAGE_SIZE = 10
const POLL_MS = 3000
const MAX_POLLS = 200

const summary = ref({})
const summaryLoaded = ref(false)
const history = ref([])
const meta = ref({})
const total = ref(0)
const page = ref(1)
const quotaResetAt = ref(null)
const nowTick = ref(Date.now())
const clockOffsetMs = ref(0)

let pollTimer = null
let elapsedTimer = null
let pollCount = 0

function stopElapsedTimer() {
  if (elapsedTimer !== null) {
    window.clearInterval(elapsedTimer)
    elapsedTimer = null
  }
}

function stopPolling() {
  if (pollTimer) {
    window.clearTimeout(pollTimer)
    pollTimer = null
  }
}

function schedulePolling() {
  stopPolling()
  if (pollCount >= MAX_POLLS) return
  pollCount += 1
  pollTimer = window.setTimeout(() => {
    load({ silent: true }).catch(() => stopPolling())
  }, POLL_MS)
}

const { loading, error, forbidden, quotaExhausted, load, invalidate } = usePracticeLoad(async ({ isCurrent }) => {
  const res = await practiceAPI.getMine({ page: page.value, page_size: PAGE_SIZE })
  if (!isCurrent()) return res
  stopPolling()
  summary.value = res.data?.summary || {}
  summaryLoaded.value = true
  history.value = listOf(res.data)
  meta.value = res.data?.meta || {}
  const localNow = Date.now()
  clockOffsetMs.value = computeClockOffsetMs(meta.value.server_time, localNow)
  nowTick.value = localNow
  total.value = Number(res.data?.total ?? history.value.length)
  quotaResetAt.value = extractApiQuotaResetAt(meta.value, res.data, summary.value)
  // An old bookmark may point beyond the remaining submissions. Do not report
  // the whole history as empty just because this slice no longer exists.
  const lastPage = Math.ceil(total.value / PAGE_SIZE)
  if (!history.value.length && lastPage > 0 && page.value > lastPage) {
    await router.replace({ path: route.path, query: { ...route.query, page: lastPage > 1 ? String(lastPage) : undefined } })
    return res
  }
  if (history.value.some(row => isActiveStatus(row.grading_status))) {
    schedulePolling()
  } else {
    pollCount = 0
  }
  return res
}, { fallbackMessage: '练习统计加载失败，请稍后重试' })

// /practice/me 返回四位小数比例；尚无有效判题时为 null，不等同答错全部题。
const accuracyPercent = computed(() => {
  const ratio = summary.value.accuracy
  return Number.isFinite(ratio) ? Math.round(ratio * 10000) / 100 : null
})

// Keep exact 4 `.metric` / `.m-value` order (best-score aggregates separated from submission count below).
const metrics = computed(() => [
  { label: '已通过题目', value: summary.value.solved_count ?? '—', unit: summary.value.solved_count == null ? '' : '道' },
  { label: '累计总分', value: summary.value.total_score == null ? '—' : formatScore(summary.value.total_score), unit: '' },
  { label: '平均分', value: summary.value.avg_score == null ? '—' : formatScore(summary.value.avg_score), unit: '' },
  { label: '正确率', value: accuracyPercent.value ?? '—', unit: accuracyPercent.value == null ? '' : '%' },
])

const submissionCount = computed(() => {
  const raw = summary.value.submission_count
  return Number.isFinite(Number(raw)) ? Number(raw) : total.value
})

const cap = computed(() => Number(summary.value.daily_submission_cap ?? meta.value.quota?.limit))
const used = computed(() => Number(summary.value.daily_submissions_used ?? meta.value.quota?.used))
const quotaText = computed(() => {
  if (!Number.isFinite(cap.value) || cap.value <= 0) return ''
  return `今日已提交 ${Number.isFinite(used.value) ? used.value : 0} / ${cap.value} 次`
})
const hasCap = computed(() => quotaText.value !== '')

const queueSummary = computed(() => {
  const queued = Number(meta.value.queue?.queued)
  const running = Number(meta.value.queue?.running)
  if (!Number.isFinite(queued) && !Number.isFinite(running)) return ''
  if ((queued || 0) <= 0 && (running || 0) <= 0) return ''
  const offlineSuffix = meta.value.queue?.worker_online === false && queued > 0 ? '（判题服务暂未响应）' : ''
  return `练习独立队列：排队 ${Number.isFinite(queued) ? queued : 0} / 判题中 ${Number.isFinite(running) ? running : 0}${offlineSuffix}`
})

const activeRows = computed(() => history.value.filter(row => isActiveStatus(row.grading_status)))

function inflightElapsedLabel(row) {
  const secs = submissionElapsedSeconds(row, nowTick.value, clockOffsetMs.value)
  if (secs === null) return ''
  const prefix = row.grading_status === 'running' ? '已判题' : '已等待'
  return `${prefix} ${formatDurationSeconds(secs)}`
}

watch(() => activeRows.value.length > 0, (hasActive) => {
  stopElapsedTimer()
  if (hasActive) {
    nowTick.value = Date.now()
    elapsedTimer = window.setInterval(() => {
      nowTick.value = Date.now()
    }, 1000)
  }
}, { immediate: true })

const hasMixedModesOrVersions = computed(() => {
  const modes = new Set(history.value.map(row => row.grading_mode).filter(Boolean))
  return modes.size > 1 || history.value.some(row => row.grading_version_stale || (row.problem_grading_mode && row.problem_grading_mode !== row.grading_mode))
})

function statusClass(status) {
  const tone = gradingStatusMeta(status).tone
  if (tone === 'success') return 'is-primary'
  if (tone === 'warning') return 'is-warning'
  if (tone === 'danger') return 'is-danger'
  if (tone === 'info') return 'is-info'
  return ''
}

function rowScore(row) {
  if (['queued', 'pending', 'running', 'failed', 'quota_exhausted'].includes(row.grading_status)) return '—'
  if (row.score === null || row.score === undefined) return '—'
  return row.max_score ? `${formatScore(row.score)} / ${formatScore(row.max_score)}` : formatScore(row.score)
}

function versionTag(row) {
  if (row.grading_version != null) return `v${row.grading_version}`
  if (row.grading_version_id != null) return `#${row.grading_version_id}`
  return ''
}

function modeShortLabel(mode) {
  if (mode === 'ai') return 'AI 综合'
  if (mode === 'deterministic') return '普通判题'
  return gradingModeMeta(mode).label
}

function rowMenuItems(row) {
  const items = [
    { key: 'retry', label: '再次练习', to: { path: `/student/practice/problems/${row.problem_id}`, query: { from: 'records', page: String(page.value) } } },
  ]
  return items
}

function onRowMenuSelect(row, item) {
  if (item.key === 'retry' && item.to) {
    router.push(item.to)
  }
}

function refreshNow() {
  pollCount = 0
  load()
}

function changePage(next) {
  router.push({ path: '/student/practice/mine', query: next > 1 ? { page: String(next) } : {} })
}

function openFeedback(row) {
  router.push({ path: `/student/practice/submissions/${row.id}`, query: { from: 'records', page: String(page.value) } })
}

watch(() => route.query.page, (value) => {
  stopPolling()
  pollCount = 0
  // These rows and their progress links belong only to the page that loaded
  // them. Keep account-wide statistics, not the previous page's actions.
  history.value = []
  const parsed = Number(value)
  page.value = Number.isSafeInteger(parsed) && parsed > 0 ? parsed : 1
  load()
}, { immediate: true })

watch(() => [auth.user?.id ?? null, auth.role], ([nextId, nextRole], [prevId, prevRole]) => {
  if (nextId !== prevId || nextRole !== prevRole) {
    stopPolling()
    invalidate()
    pollCount = 0
    summary.value = {}
    summaryLoaded.value = false
    history.value = []
    meta.value = {}
    total.value = 0
    quotaResetAt.value = null
    if (nextId != null) load()
  }
})

onBeforeUnmount(() => {
  stopPolling()
  stopElapsedTimer()
})
</script>

<template>
  <AppLayout content-mode="list">
    <section class="ws-page practice-mine">
      <PracticePageHeader title="我的练习记录" description="普通判题和 AI 综合判题按当前有效版本合并，同题达 60 分只计一次。个人记录包含不计榜练习，成长徽章只统计计榜练习。">
        <button
          v-if="!forbidden && (quotaExhausted || activeRows.length)"
          type="button"
          class="ws-btn"
          :disabled="loading"
          @click="refreshNow"
        >
          刷新结果
        </button>
        <RouterLink to="/student/practice" class="ws-btn">去练习题库</RouterLink>
      </PracticePageHeader>

      <PracticeNotice v-if="forbidden" tone="danger" title="权限不足" assertive>
        仅学生账号可以查看个人练习统计。
      </PracticeNotice>

      <PracticeNotice v-else-if="quotaExhausted" tone="warning" title="今日额度已用完" assertive>
        今日提交额度已用完。已排队的提交将继续处理，仍可查看历史反馈<template v-if="quotaResetAt">；下次重置时间 {{ formatDateTime(quotaResetAt) }}</template>。
      </PracticeNotice>

      <template v-if="!forbidden">
        <div v-if="activeRows.length" class="inflight-list" aria-label="进行中的练习提交">
          <article v-for="row in activeRows" :key="row.id" class="inflight-row">
            <div class="inflight-main">
              <strong class="inflight-title">{{ row.problem_title || `题目 #${row.problem_id}` }}</strong>
              <p class="inflight-meta">
                <span class="ws-mono">提交 #{{ row.id }}</span>
                <template v-if="row.created_at">
                  <span class="sub-sep" aria-hidden="true">/</span>
                  <span>{{ formatDateTime(row.created_at) }} 已受理</span>
                </template>
              </p>
            </div>
            <div class="inflight-status">
              <span class="inflight-state" :class="row.grading_status === 'running' ? 'is-info' : 'is-warning'">
                {{ row.grading_status === 'running' ? '判题中' : (queuePositionText(row) || '排队中') }}
              </span>
              <span v-if="inflightElapsedLabel(row)" class="inflight-elapsed ws-mono">
                {{ inflightElapsedLabel(row) }}
              </span>
              <RouterLink class="ws-link" :to="`/student/practice/submissions/${row.id}`">查看进度</RouterLink>
            </div>
          </article>
        </div>

        <div v-if="loading && !summaryLoaded" class="summary-bar" role="status">正在加载练习统计…</div>
        <div v-else-if="summaryLoaded" class="summary-bar" aria-label="练习统计">
          <div class="summary-metrics">
            <div v-for="metric in metrics" :key="metric.label" class="metric">
              <span class="m-label">{{ metric.label }}</span>
              <strong class="m-value ws-mono">{{ metric.value }}<small v-if="metric.unit">{{ metric.unit }}</small></strong>
            </div>
          </div>
          <div class="summary-side">
            <span v-if="summary.ranked_solved_count != null" class="quota-line">其中 {{ summary.ranked_solved_count }} 道计入徽章进度</span>
            <span class="summary-count">共 <strong class="ws-mono">{{ submissionCount }}</strong> 次提交</span>
            <span v-if="hasCap && !quotaExhausted" class="quota-line">{{ quotaText }}</span>
            <span v-if="queueSummary" class="quota-line">{{ queueSummary }}</span>
          </div>
        </div>

        <div v-if="quotaExhausted || activeRows.length" class="history-section-head">
          <h2 class="ws-section-title">历史记录</h2>
          <RouterLink to="/student/practice" class="ws-link">练习题库 →</RouterLink>
        </div>

        <DashboardAsyncState
          :loading="loading"
          :error="listErrorVisible(error, forbidden) && !history.length"
          :empty="!history.length"
          empty-title="还没有练习记录"
          empty-body="在练习题库选择一道题并提交后，记录会出现在这里。"
          @retry="refreshNow"
        >
          <p v-if="error && history.length && !quotaExhausted" class="ws-alert is-warning" role="alert">
            {{ error }}
            <button type="button" class="ws-link" style="margin-left:8px" @click="refreshNow">重试</button>
          </p>

          <div v-if="history.length" class="ws-table-wrap">
            <table class="ws-table is-stackable mine-table">
              <caption class="ws-sr-only">练习记录提交历史</caption>
              <thead>
                <tr>
                  <th scope="col">题目</th>
                  <th scope="col">难度</th>
                  <th scope="col">得分</th>
                  <th scope="col">状态</th>
                  <th scope="col">判题方式</th>
                  <th scope="col">提交时间</th>
                  <th scope="col" class="col-action">操作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="row in history" :key="row.id">
                  <td class="title-cell" data-label="题目">
                    <span class="row-title">{{ row.problem_title || `题目 #${row.problem_id}` }}</span>
                    <span v-if="row.is_best_score" class="ws-badge is-primary row-tag">最高分</span>
                  </td>
                  <td data-label="难度">{{ difficultyMeta(row.difficulty).label }}</td>
                  <td class="is-numeric" data-label="得分">{{ rowScore(row) }}</td>
                  <td data-label="状态">
                    <span class="row-status" :class="statusClass(row.grading_status)">
                      {{ gradingStatusMeta(row.grading_status).label }}
                    </span>
                  </td>
                  <td data-label="判题方式">
                    <span class="mode-cell">
                      <span>{{ modeShortLabel(row.grading_mode) }}</span>
                      <span v-if="versionTag(row)" class="ws-mono mode-ver">{{ versionTag(row) }}</span>
                      <span v-if="row.grading_version_stale" class="ws-badge">旧版本</span>
                      <span v-else-if="row.problem_grading_mode && row.problem_grading_mode !== row.grading_mode" class="ws-badge">历史模式</span>
                    </span>
                  </td>
                  <td class="time-cell ws-mono" data-label="提交时间">
                    {{ row.created_at ? formatDateTime(row.created_at) : '—' }}
                  </td>
                  <td class="is-actions" data-label="操作">
                    <span class="row-actions">
                      <button type="button" class="ws-link" @click="openFeedback(row)">查看反馈</button>
                      <WsActionMenu
                        :items="rowMenuItems(row)"
                        label="更多操作"
                        trigger-class="ws-icon-btn row-more-btn"
                        @select="item => onRowMenuSelect(row, item)"
                      />
                    </span>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </DashboardAsyncState>

        <WsPagination
          v-if="!loading && history.length"
          :page="page"
          :page-size="PAGE_SIZE"
          :total="total"
          :show-page-size="false"
          total-suffix="条"
          aria-label="练习记录分页"
          @change="changePage"
        />

        <p class="mine-note">
          <template v-if="hasMixedModesOrVersions">
            得分按提交当时的判题方式与评分版本记录，不与新模式混算。
          </template>
          汇总得分按各题当前有效评分版本下的最高分计算，与累计提交次数分开统计；练习成绩独立于课程总评。
        </p>
      </template>
    </section>
  </AppLayout>
</template>

<style scoped>
.practice-mine {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.practice-mine :deep(.practice-notice) {
  border: 0;
  border-left: 3px solid var(--ws-border-strong);
  border-radius: var(--ws-radius);
  padding: 12px 16px;
  background: var(--ws-surface-subtle);
}

.practice-mine :deep(.practice-notice.is-warning) {
  border-left-color: #b67b25;
  background: var(--ws-warning-bg);
}

.practice-mine :deep(.practice-notice.is-danger) {
  border-left-color: var(--ws-danger);
  background: var(--ws-danger-bg);
}

.sub-sep {
  color: var(--ws-border-strong);
  margin-inline: 6px;
}

.inflight-list {
  display: flex;
  flex-direction: column;
  border-top: 1px solid var(--ws-border);
}

.inflight-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 14px 0;
  border-bottom: 1px solid var(--ws-border);
}

.inflight-main {
  min-width: 0;
}

.inflight-title {
  display: block;
  color: var(--ws-ink);
  font-size: 14px;
  font-weight: 600;
  overflow-wrap: anywhere;
}

.inflight-meta {
  margin: 4px 0 0;
  color: var(--ws-muted);
  font-size: 13px;
}

.inflight-status {
  display: flex;
  align-items: center;
  gap: 14px;
  flex-shrink: 0;
  white-space: nowrap;
}

.inflight-state {
  font-size: 13px;
  font-weight: 500;
}

.inflight-state.is-warning { color: var(--ws-warning); }
.inflight-state.is-info { color: var(--ws-info); }

.inflight-elapsed {
  font-size: 12px;
  color: var(--ws-muted);
}

.summary-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px 24px;
  padding: 14px 0;
  border-top: 1px solid var(--ws-ink);
  border-bottom: 1px solid var(--ws-border);
}

.summary-metrics {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 10px 28px;
}

.metric {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
}

.m-label {
  color: var(--ws-muted);
  font-size: 13px;
}

.m-value {
  color: var(--ws-ink);
  font-size: 16px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.m-value small {
  margin-left: 1px;
  font-size: 12px;
  font-weight: 400;
  color: var(--ws-muted);
}

.summary-side {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 16px;
  color: var(--ws-muted);
  font-size: 13px;
}

.summary-count strong {
  color: var(--ws-ink);
  font-weight: 600;
}

.quota-line {
  margin: 0;
  color: var(--ws-muted);
  font-size: 13px;
  font-variant-numeric: tabular-nums;
}

.history-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-top: 6px;
}

.mine-table thead th.col-action {
  text-align: right;
}

.title-cell {
  max-width: 300px;
  white-space: normal;
  overflow-wrap: anywhere;
}

.row-title {
  font-weight: 600;
  color: var(--ws-ink);
}

.row-tag {
  margin-left: 6px;
}

.row-status {
  font-size: 13px;
  color: var(--ws-muted);
}

.row-status.is-primary { color: var(--ws-primary); font-weight: 500; }
.row-status.is-warning { color: var(--ws-warning); font-weight: 500; }
.row-status.is-danger { color: var(--ws-danger); font-weight: 500; }
.row-status.is-info { color: var(--ws-info); font-weight: 500; }

.mode-cell {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  font-size: 13px;
  color: var(--ws-ink);
}

.mode-ver {
  color: var(--ws-muted);
  font-size: 12px;
}

.time-cell {
  color: var(--ws-muted);
  font-size: 13px;
  white-space: nowrap;
}

.row-actions {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.row-actions :deep(.row-more-btn) {
  width: 30px;
  height: 30px;
  min-width: 30px;
  min-height: 30px;
  color: var(--ws-muted);
}

.mine-note {
  margin: 0;
  color: var(--ws-muted);
  font-size: 12px;
  line-height: 1.6;
}

@media (max-width: 720px) {
  .inflight-row {
    flex-direction: column;
    align-items: flex-start;
    gap: 8px;
  }
  .summary-metrics {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    width: 100%;
    gap: 10px 16px;
  }
}
</style>
