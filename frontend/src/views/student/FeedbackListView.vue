<script setup>
// 提交与反馈（S42）：以 dashboardAPI.student().recent_feedback 为最近反馈来源，
// 以 accountAPI.history 为往期只读提交来源，当前与往期明确分离；
// 成绩未知/待评分与 0 分严格区分，绝不外泄未发布成绩或答案。
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import AppLayout from '../../components/layout/AppLayout.vue'
import DashboardAsyncState from '../../components/dashboard/DashboardAsyncState.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import DsSelect from '../../components/ui/DsSelect.vue'
import { isSafeStudentRoute } from '../../components/practice/practiceNavigation.js'
import { accountAPI } from '../../api/accountManagement.js'
import { dashboardAPI } from '../../api/dashboard.js'
import { useAuthStore } from '../../stores/auth.js'
import { parseApiDateTime } from '../../utils/format.js'
import { feedbackStatus, filterFeedback } from '../../utils/studentUi.js'

const router = useRouter()
const route = useRoute()
const auth = useAuthStore()

const DAY = 86400000
const items = ref([])
const loading = ref(true)
const error = ref(false)

const filters = reactive({ status: 'all', courseId: '', query: '', time: 'all' })
const searchDraft = ref('')
const page = ref(1)
const pageSize = ref(10)
let composing = false
let feedbackSeq = 0
let historySeq = 0

const timeFmt = new Intl.DateTimeFormat('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' })
const statusLabel = { unclassified: '暂无法判定', pending: '等待评分', needs_revision: '需修改', passed: '已通过' }
const statusTone = { unclassified: 'neutral', pending: 'warning', needs_revision: 'danger', passed: 'primary' }
const kindLabel = { assignment: '作业', exam: '考试', experiment: '实验' }

const history = ref(null)
const loadingHistory = ref(false)
const historyError = ref(false)
const historySection = ref(null)

const isHistoryScope = computed(() => route?.query?.scope === 'history')

function isScorePublished(item) {
  if (!item || item.score_visible === false) return false
  return item.score !== null && item.score !== undefined && item.score !== ''
}

function normalizedStatus(item) {
  if (item?.score_visible === false) return 'pending'
  return feedbackStatus(item)
}

function displayScore(item) {
  if (!isScorePublished(item)) return '—'
  return item.max_score ? `${item.score} / ${item.max_score}` : String(item.score)
}

function displayStatusText(item) {
  const st = normalizedStatus(item)
  if (item?.score_visible === false) return '尚未公开'
  if (item.kind === 'exam' && st === 'needs_revision') return '未及格'
  if (item.feedback && !isScorePublished(item)) return '已反馈，待评分'
  return statusLabel[st] || '等待评分'
}

function actionText(item) {
  if (item.kind === 'exam') return '查看讲评'
  if (item.kind === 'experiment') return '查看提交'
  return '查看批改'
}

async function loadHistory(number) {
  const req = ++historySeq
  loadingHistory.value = true
  historyError.value = false
  try {
    const { data } = await accountAPI.history({ page: number, page_size: 10 })
    if (req !== historySeq) return
    history.value = { ...data, page: number }
  } catch {
    if (req === historySeq) historyError.value = true
  } finally {
    if (req === historySeq) loadingHistory.value = false
  }
}

async function loadFeedback() {
  const req = ++feedbackSeq
  loading.value = true
  error.value = false
  try {
    const { data } = await dashboardAPI.student()
    if (req !== feedbackSeq) return
    items.value = data.recent_feedback || []
  } catch {
    if (req === feedbackSeq) error.value = true
  } finally {
    if (req === feedbackSeq) loading.value = false
  }
}

const courseOptions = computed(() => {
  const seen = new Map()
  for (const item of items.value) {
    if (item.course_id != null) seen.set(item.course_id, item.course_title)
    else if (item.course_title) seen.set(item.course_title, item.course_title)
  }
  return [...seen.entries()].map(([id, title]) => ({ id: String(id), title }))
})

const statusCounts = computed(() => {
  const counts = { all: items.value.length, unclassified: 0, pending: 0, needs_revision: 0, passed: 0 }
  for (const item of items.value) {
    const st = normalizedStatus(item)
    if (counts[st] !== undefined) counts[st] += 1
  }
  return counts
})

const filteredItems = computed(() => {
  const safeList = items.value.map(item => (
    item?.score_visible === false ? { ...item, score: null } : item
  ))
  let list = filterFeedback(safeList, {
    status: filters.status,
    courseId: filters.courseId,
    query: filters.query,
  })
  if (filters.time === 'week') {
    const now = Date.now()
    const cutoff = now - 7 * DAY
    list = list.filter((item) => {
      const t = item.graded_at ? parseApiDateTime(item.graded_at).getTime() : null
      return t != null && !Number.isNaN(t) && t >= cutoff && t <= now
    })
  }
  return list
})

const totalPages = computed(() => Math.max(1, Math.ceil(filteredItems.value.length / pageSize.value)))

const pageItems = computed(() => {
  const clamped = Math.min(Math.max(1, page.value), totalPages.value)
  const start = (clamped - 1) * pageSize.value
  return filteredItems.value.slice(start, start + pageSize.value)
})

function selectStatus(status) {
  filters.status = status
  page.value = 1
}

function onSearchInput(event) {
  searchDraft.value = event.target.value
  if (composing) return
  filters.query = searchDraft.value
  page.value = 1
}

function onCompositionStart() {
  composing = true
}

function onCompositionEnd(event) {
  composing = false
  searchDraft.value = event.target.value
  filters.query = searchDraft.value
  page.value = 1
}

function onPageSizeChange(event) {
  const next = Number(event?.target?.value ?? event ?? pageSize.value)
  if (Number.isFinite(next) && next > 0) pageSize.value = next
  page.value = 1
}

function openFeedback(item) {
  // 实验 route 指向可继续编辑的 Notebook；详情应当展示本次提交的快照和评语。
  if (item.kind === 'experiment' && Number.isSafeInteger(item.id) && item.id > 0) {
    go(`/student/history/experiment/${item.id}`)
    return
  }
  go(item.route)
}

function go(target) {
  if (isSafeStudentRoute(target)) {
    router.push(target)
  }
}

function openHistoryHeader() {
  if (!history.value) loadHistory(1)
  historySection.value?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
}

function formatTime(value) {
  if (!value) return '—'
  const date = parseApiDateTime(value)
  return Number.isNaN(date.getTime()) ? '—' : timeFmt.format(date)
}

watch(isHistoryScope, (active) => {
  if (active && !history.value && !loadingHistory.value) {
    loadHistory(1)
  }
})

watch(() => [auth.user?.id ?? null, auth.role], ([nextId, nextRole], [prevId, prevRole]) => {
  if (nextId !== prevId || nextRole !== prevRole) {
    feedbackSeq += 1
    historySeq += 1
    items.value = []
    history.value = null
    filters.status = 'all'
    filters.courseId = ''
    filters.query = ''
    filters.time = 'all'
    searchDraft.value = ''
    page.value = 1
    if (nextId != null) {
      loadFeedback()
      if (isHistoryScope.value) loadHistory(1)
    }
  }
})

onMounted(() => {
  loadFeedback()
  if (isHistoryScope.value) loadHistory(1)
})

onBeforeUnmount(() => {
  feedbackSeq += 1
  historySeq += 1
})
</script>

<template>
  <AppLayout content-mode="list">
    <section class="ws-page feedback-page">
      <header class="ws-page-head">
        <div class="ph-title">
          <h1 class="ws-page-title page-title">提交与反馈</h1>
          <p class="ws-page-sub">最近一次提交和教师反馈</p>
        </div>
        <div class="ws-page-actions">
          <button type="button" class="ws-btn" :disabled="loadingHistory" @click="openHistoryHeader">
            往期提交
          </button>
        </div>
      </header>

      <div class="ws-tabs status-tabs" role="tablist" aria-label="反馈状态">
        <button
          v-for="tab in [
            { key: 'all', label: '全部' },
            { key: 'needs_revision', label: '需修改' },
            { key: 'passed', label: '已通过' },
            { key: 'pending', label: '等待评分' },
          ]"
          :key="tab.key"
          type="button"
          class="ws-tab status-tab"
          :class="{ 'is-active': filters.status === tab.key, active: filters.status === tab.key }"
          role="tab"
          :aria-selected="filters.status === tab.key"
          @click="selectStatus(tab.key)"
        >
          {{ tab.label }}
          <span class="tab-count ws-mono">{{ statusCounts[tab.key] }}</span>
        </button>
      </div>

      <div class="ws-toolbar filter-row">
        <DsSelect v-model="filters.courseId" class="filter-course" host-class="fb-select" aria-label="按课程筛选" @change="page = 1">
          <option value="">全部课程</option>
          <option v-for="c in courseOptions" :key="c.id" :value="c.id">{{ c.title }}</option>
        </DsSelect>

        <DsSelect v-model="filters.time" class="filter-time" host-class="fb-select" aria-label="按时间筛选" @change="page = 1">
          <option value="all">全部时间</option>
          <option value="week">近 7 天</option>
        </DsSelect>

        <label class="ws-toolbar-end fb-search">
          <AppIcon name="search" :size="15" class="fb-search-icon" aria-hidden="true" />
          <input
            :value="searchDraft"
            type="search"
            class="ws-input search-input"
            placeholder="任务名称或课程"
            aria-label="搜索反馈"
            @input="onSearchInput"
            @compositionstart="onCompositionStart"
            @compositionend="onCompositionEnd"
          />
        </label>
      </div>

      <DashboardAsyncState
        :loading="loading"
        :error="error"
        :empty="filteredItems.length === 0"
        empty-title="暂无反馈"
        empty-body="获得批改后，反馈会出现在这里。"
        @retry="loadFeedback"
      >
        <div class="ws-table-wrap">
          <table class="ws-table is-stackable fb-table">
            <caption class="ws-sr-only">最近提交与反馈列表</caption>
            <thead>
              <tr>
                <th scope="col" class="col-kind">类型</th>
                <th scope="col" class="col-task">任务</th>
                <th scope="col" class="col-score">得分</th>
                <th scope="col" class="col-status">状态</th>
                <th scope="col" class="col-time">提交时间</th>
                <th scope="col" class="col-action">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="item in pageItems"
                :key="`${item.kind}-${item.id}`"
                class="feedback-row"
              >
                <td data-label="类型">{{ kindLabel[item.kind] || item.kind }}</td>
                <td class="task-cell" data-label="任务">
                  <strong class="feedback-title">{{ item.title }}</strong>
                  <span class="feedback-course">{{ item.course_title || '—' }}</span>
                  <span v-if="item.grading_source_label" class="feedback-source">
                    {{ item.grading_source_label }}
                  </span>
                  <p v-if="item.feedback && item.score_visible !== false" class="feedback-summary">
                    {{ item.feedback }}
                  </p>
                </td>
                <td class="is-numeric feedback-score" :class="`is-${statusTone[normalizedStatus(item)]}`" data-label="得分">
                  {{ displayScore(item) }}
                </td>
                <td data-label="状态">
                  <span class="feedback-status" :class="`is-${statusTone[normalizedStatus(item)]}`">
                    {{ displayStatusText(item) }}
                  </span>
                </td>
                <td class="feedback-time ws-mono" data-label="提交时间">
                  {{ formatTime(item.graded_at) }}
                </td>
                <td class="is-actions" data-label="操作">
                  <button type="button" class="ws-link detail-link" @click="openFeedback(item)">
                    {{ actionText(item) }}
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <footer v-if="!loading && !error" class="page-footer">
          <span class="result-count">共 <span class="ws-mono">{{ filteredItems.length }}</span> 条反馈</span>
          <div class="page-footer-right">
            <span class="page-meta ws-mono">第 {{ page }} / {{ totalPages }} 页</span>
            <label class="page-size-field">
              <span>每页</span>
              <DsSelect :model-value="pageSize" class="page-size" host-class="fb-size-select" aria-label="每页条数" @update:model-value="onPageSizeChange" @change="onPageSizeChange">
                <option :value="10">10</option>
                <option :value="20">20</option>
                <option :value="50">50</option>
              </DsSelect>
              <span>条</span>
            </label>
            <div class="page-nav">
              <button type="button" class="ws-btn ws-btn-sm prev-page" :disabled="page <= 1" @click="page--">上一页</button>
              <button type="button" class="ws-btn ws-btn-sm next-page" :disabled="page >= totalPages" @click="page++">下一页</button>
            </div>
          </div>
        </footer>
      </DashboardAsyncState>

      <section ref="historySection" class="history-section" aria-label="往期提交">
        <div class="history-head">
          <div>
            <h2 class="ws-section-title">往期提交</h2>
            <p class="ws-help">本人历史只读提交记录（与上方最近反馈分开展示），未公开成绩不予显示。</p>
          </div>
          <button
            type="button"
            class="ws-btn"
            :disabled="loadingHistory"
            @click="history ? (history = null) : loadHistory(1)"
          >
            {{ history ? '收起往期提交' : '查看往期提交与反馈' }}
          </button>
        </div>

        <p v-if="historyError" class="ws-alert is-danger" role="alert">历史记录加载失败，请重试。</p>
        <p v-if="loadingHistory && !history" class="ws-help" role="status">正在加载往期提交…</p>

        <template v-if="history">
          <p v-if="!history.total" class="ws-empty">暂无提交记录。</p>
          <div v-else class="ws-table-wrap">
            <table class="ws-table is-stackable history-table">
              <thead>
                <tr>
                  <th scope="col">类型</th>
                  <th scope="col">任务与提交</th>
                  <th scope="col">课程</th>
                  <th scope="col">成绩</th>
                  <th scope="col">提交时间</th>
                  <th scope="col" class="col-action">操作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="row in history.items" :key="`${row.kind}-${row.submission_id}`">
                  <td data-label="类型">{{ kindLabel[row.kind] || row.kind }}</td>
                  <td data-label="任务与提交">
                    <button
                      type="button"
                      class="ws-link history-row-btn"
                      @click="go(`/student/history/${row.kind}/${row.submission_id}`)"
                    >
                      {{ row.entry_title }} · 提交 #{{ row.submission_id }}
                    </button>
                  </td>
                  <td class="ws-muted" data-label="课程">{{ row.course_title || '独立实验' }}</td>
                  <td class="is-numeric" data-label="成绩">
                    {{ row.score_visible && row.score !== null && row.score !== undefined ? row.score : '尚未公开' }}
                  </td>
                  <td class="ws-muted ws-mono" data-label="提交时间">{{ formatTime(row.submitted_at) }}</td>
                  <td class="is-actions" data-label="操作">
                    <button
                      type="button"
                      class="ws-link"
                      @click="go(`/student/history/${row.kind}/${row.submission_id}`)"
                    >
                      查看记录
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <div v-if="history.total" class="history-pager">
            <span class="ws-muted">第 {{ history.page }} 页，共 {{ history.total }} 条</span>
            <div class="page-nav">
              <button type="button" class="ws-btn ws-btn-sm" :disabled="loadingHistory || history.page <= 1" @click="loadHistory(history.page - 1)">上一页</button>
              <button type="button" class="ws-btn ws-btn-sm" :disabled="loadingHistory || history.page * 10 >= history.total" @click="loadHistory(history.page + 1)">下一页</button>
            </div>
          </div>
        </template>
      </section>
    </section>
  </AppLayout>
</template>

<style scoped>
.feedback-page {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.feedback-page .ws-page-head {
  margin-bottom: 0;
  align-items: center;
}

.tab-count {
  color: var(--ws-muted);
  font-size: 12px;
  font-weight: 400;
}

.ws-tab.is-active .tab-count {
  color: var(--ws-primary);
}

.filter-row {
  gap: 12px;
}

.fb-select {
  width: 156px;
  flex: 0 0 auto;
}

.fb-search {
  position: relative;
  display: flex;
  align-items: center;
  width: 248px;
  max-width: 100%;
}

.fb-search-icon {
  position: absolute;
  left: 12px;
  color: var(--ws-muted);
  pointer-events: none;
}

.search-input {
  padding-left: 34px;
}

.col-kind { width: 10%; }
.col-task { width: 38%; }
.col-score { width: 13%; }
.col-status { width: 14%; }
.col-time { width: 14%; }
.col-action { width: 11%; text-align: right; }

.fb-table thead th.col-action,
.history-table thead th.col-action {
  text-align: right;
}

.fb-table tbody td {
  height: 64px;
}

.task-cell {
  white-space: normal;
}

.feedback-title {
  display: block;
  color: var(--ws-ink);
  font-size: 14px;
  font-weight: 600;
  overflow-wrap: anywhere;
}

.feedback-course {
  display: block;
  margin-top: 2px;
  color: var(--ws-muted);
  font-size: 12px;
}

.feedback-summary {
  margin: 4px 0 0;
  color: var(--ws-muted);
  font-size: 12px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.feedback-score {
  color: var(--ws-ink);
  font-weight: 500;
}

.feedback-status {
  font-size: 13px;
  color: var(--ws-muted);
}

.feedback-status.is-primary { color: var(--ws-primary); font-weight: 500; }
.feedback-status.is-warning { color: var(--ws-muted); }
.feedback-status.is-danger { color: var(--ws-warning); font-weight: 500; }

.feedback-time {
  color: var(--ws-muted);
  font-size: 13px;
  white-space: nowrap;
}

.page-footer {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px 16px;
  padding: 12px 0 0;
  color: var(--ws-muted);
  font-size: 13px;
}

.page-footer-right {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
}

.page-size-field {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.fb-size-select {
  width: 72px;
}

.fb-size-select :deep(.ds-select-trigger) {
  height: 32px;
  min-height: 32px;
  padding: 0 8px;
}

.page-nav {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.history-section {
  display: flex;
  flex-direction: column;
  gap: 14px;
  margin-top: 16px;
  padding-top: 22px;
  border-top: 1px solid var(--ws-border);
}

.history-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.history-row-btn {
  text-align: left;
  font-weight: 500;
}

.history-pager {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  font-size: 13px;
}

@media (max-width: 720px) {
  .fb-select {
    flex: 1 1 140px;
    width: auto;
  }
  .fb-search {
    width: 100%;
    margin-left: 0;
  }
  .page-footer {
    align-items: flex-start;
    flex-direction: column;
  }
}
</style>
