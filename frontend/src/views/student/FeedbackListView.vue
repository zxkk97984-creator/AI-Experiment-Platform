<script setup>
// 提交与反馈（S42 / S08 / S09）：以 dashboardAPI.student().recent_feedback 为最近反馈来源，
// 以 accountAPI.history 为往期只读提交来源，当前与往期明确分离；
// 成绩未知/待评分与 0 分严格区分，绝不外泄未发布成绩或答案；
// 支持从 /student/experiments 携带 ?type=experiment&from=experiments（及可选 course_id/offering_id）进入并清晰展示筛选上下文与返回路径。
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
const VALID_TYPES = new Set(['all', 'assignment', 'exam', 'experiment'])

function firstQueryValue(value) {
  if (Array.isArray(value)) return value[0] ?? ''
  return value == null ? '' : String(value)
}

function normalizeTypeQuery(query) {
  const raw = firstQueryValue(query?.type ?? query?.kind).trim().toLowerCase()
  return VALID_TYPES.has(raw) ? raw : 'all'
}

function normalizeCourseQuery(query) {
  const raw = firstQueryValue(query?.course_id).trim()
  return /^\d+$/.test(raw) && Number(raw) > 0 ? raw : ''
}

function normalizeOfferingQuery(query) {
  const raw = firstQueryValue(query?.offering_id).trim()
  return /^\d+$/.test(raw) && Number(raw) > 0 ? raw : ''
}

const items = ref([])
const loading = ref(true)
const error = ref(false)

const filters = reactive({
  type: normalizeTypeQuery(route?.query),
  status: 'all',
  courseId: normalizeCourseQuery(route?.query),
  query: '',
  time: 'all',
})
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

const historyOpen = ref(false)
const historyPage = ref(1)
const history = ref(null)
const loadingHistory = ref(false)
const historyError = ref(false)
const historySection = ref(null)

const isHistoryScope = computed(() => firstQueryValue(route?.query?.scope) === 'history')
const fromExperiments = computed(() => firstQueryValue(route?.query?.from) === 'experiments')
const sourceOfferingId = computed(() => normalizeOfferingQuery(route?.query))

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

function buildHistoryParams(number) {
  const params = { page: number, page_size: 10 }
  if (filters.type !== 'all') params.kind = filters.type
  if (/^\d+$/.test(String(filters.courseId)) && Number(filters.courseId) > 0) {
    params.course_id = Number(filters.courseId)
  }
  return params
}

async function loadHistory(number) {
  const req = ++historySeq
  historyOpen.value = true
  historyPage.value = number
  history.value = null
  loadingHistory.value = true
  historyError.value = false
  try {
    const { data } = await accountAPI.history(buildHistoryParams(number))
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

const typeScopedItems = computed(() => {
  if (filters.type === 'all') return items.value
  return items.value.filter((item) => item?.kind === filters.type)
})

const courseOptions = computed(() => {
  const seen = new Map()
  for (const item of items.value) {
    if (item.course_id != null) seen.set(String(item.course_id), item.course_title)
    else if (item.course_title) seen.set(String(item.course_title), item.course_title)
  }
  if (filters.courseId && !seen.has(String(filters.courseId))) {
    seen.set(String(filters.courseId), `课程 #${filters.courseId}`)
  }
  return [...seen.entries()].map(([id, title]) => ({ id, title }))
})

const selectedCourseTitle = computed(() => {
  if (!filters.courseId) return ''
  return courseOptions.value.find((c) => c.id === String(filters.courseId))?.title || `课程 #${filters.courseId}`
})

const statusCounts = computed(() => {
  const counts = { all: typeScopedItems.value.length, unclassified: 0, pending: 0, needs_revision: 0, passed: 0 }
  for (const item of typeScopedItems.value) {
    const st = normalizedStatus(item)
    if (counts[st] !== undefined) counts[st] += 1
  }
  return counts
})

const filteredItems = computed(() => {
  const safeList = typeScopedItems.value.map(item => (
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

const activeFilterChips = computed(() => {
  const chips = []
  if (filters.type !== 'all') {
    chips.push({ key: 'type', label: `类型：${kindLabel[filters.type] || filters.type}` })
  }
  if (filters.courseId) {
    chips.push({ key: 'course', label: `课程：${selectedCourseTitle.value}` })
  }
  if (filters.time === 'week') {
    chips.push({ key: 'time', label: '时间：近 7 天' })
  }
  if (filters.status !== 'all') {
    chips.push({ key: 'status', label: `状态：${statusLabel[filters.status] || filters.status}` })
  }
  if (filters.query.trim()) {
    chips.push({ key: 'query', label: `关键词：${filters.query.trim()}` })
  }
  return chips
})

const hasActiveFilters = computed(() => activeFilterChips.value.length > 0)

const emptyStateCopy = computed(() => {
  if (filters.type === 'experiment') {
    return {
      title: '暂无实验提交记录',
      body: hasActiveFilters.value
        ? '当前筛选条件下暂无实验反馈记录。你可以清除筛选查看全部记录，或查看下方往期提交。'
        : '提交实验并获得批改后，实验记录与反馈会出现在这里。',
    }
  }
  if (filters.type === 'assignment') {
    return {
      title: '暂无作业提交记录',
      body: '当前筛选条件下暂无作业批改反馈，可点击“清除筛选”查看全部类型。',
    }
  }
  if (filters.type === 'exam') {
    return {
      title: '暂无考试反馈记录',
      body: '当前筛选条件下暂无考试反馈，可点击“清除筛选”查看全部类型。',
    }
  }
  if (hasActiveFilters.value && items.value.length > 0) {
    return {
      title: '没有符合筛选条件的反馈',
      body: '可调整筛选条件或点击“清除筛选”查看全部记录。',
    }
  }
  return {
    title: '暂无反馈',
    body: '获得批改后，反馈会出现在这里。',
  }
})

const totalPages = computed(() => Math.max(1, Math.ceil(filteredItems.value.length / pageSize.value)))

const pageItems = computed(() => {
  const clamped = Math.min(Math.max(1, page.value), totalPages.value)
  const start = (clamped - 1) * pageSize.value
  return filteredItems.value.slice(start, start + pageSize.value)
})

function syncQueryParams() {
  if (typeof router.replace !== 'function') return
  const nextQuery = { ...(route?.query || {}) }
  if (filters.type !== 'all') nextQuery.type = filters.type
  else {
    delete nextQuery.type
    delete nextQuery.kind
  }
  if (/^\d+$/.test(String(filters.courseId)) && Number(filters.courseId) > 0) {
    nextQuery.course_id = String(filters.courseId)
  } else {
    delete nextQuery.course_id
  }
  router.replace({ path: route?.path || '/student/feedback', query: nextQuery }).catch?.(() => {})
}

function onTypeChange() {
  page.value = 1
  syncQueryParams()
}

function onCourseChange() {
  page.value = 1
  syncQueryParams()
}

function clearFilters() {
  filters.type = 'all'
  filters.status = 'all'
  filters.courseId = ''
  filters.query = ''
  filters.time = 'all'
  searchDraft.value = ''
  page.value = 1
  syncQueryParams()
}

function backToExperiments() {
  const query = {}
  const cid = normalizeCourseQuery(route?.query)
  if (cid) query.course_id = cid
  if (sourceOfferingId.value) query.offering_id = sourceOfferingId.value
  router.push(Object.keys(query).length ? { path: '/student/experiments', query } : '/student/experiments')
}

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

function closeHistory() {
  ++historySeq
  historyOpen.value = false
  history.value = null
  historyError.value = false
  loadingHistory.value = false
}

function openHistoryHeader() {
  if (!historyOpen.value) loadHistory(1)
  historySection.value?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
}

function formatTime(value) {
  if (!value) return '—'
  const date = parseApiDateTime(value)
  return Number.isNaN(date.getTime()) ? '—' : timeFmt.format(date)
}

watch(
  () => [route?.query?.type, route?.query?.kind, route?.query?.course_id],
  () => {
    const nextType = normalizeTypeQuery(route?.query)
    const nextCourse = normalizeCourseQuery(route?.query)
    let changed = false
    if (filters.type !== nextType) {
      filters.type = nextType
      changed = true
    }
    if (nextCourse && filters.courseId !== nextCourse) {
      filters.courseId = nextCourse
      changed = true
    } else if (!nextCourse && /^\d+$/.test(String(filters.courseId)) && route?.query && !('course_id' in route.query)) {
      filters.courseId = ''
      changed = true
    }
    if (changed) {
      page.value = 1
    }
  },
)

// The panel can already be open without any successful response. Invalidate its
// previous query on every scope change, including during the very first load.
watch([() => filters.type, () => filters.courseId], () => {
  if (historyOpen.value) loadHistory(1)
})

watch(isHistoryScope, (active) => {
  if (active && !historyOpen.value) {
    loadHistory(1)
  }
})

watch(() => [auth.user?.id ?? null, auth.role], ([nextId, nextRole], [prevId, prevRole]) => {
  if (nextId !== prevId || nextRole !== prevRole) {
    feedbackSeq += 1
    closeHistory()
    items.value = []
    filters.type = normalizeTypeQuery(route?.query)
    filters.status = 'all'
    filters.courseId = normalizeCourseQuery(route?.query)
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
          <p class="ws-page-sub">
            <button
              v-if="fromExperiments"
              type="button"
              class="ws-link back-experiments-link"
              data-testid="back-to-experiments"
              @click="backToExperiments"
            >
              <AppIcon name="back" :size="14" aria-hidden="true" />
              返回实验列表
            </button>
            <span v-if="fromExperiments" class="sub-sep" aria-hidden="true">/</span>
            <span>{{ filters.type === 'experiment' ? '当前正在查看实验提交与教师反馈' : '每题展示最近一次评分或教师复核。全部尝试可在「往期提交」查看。' }}</span>
          </p>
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
        <DsSelect v-model="filters.type" class="filter-type" host-class="fb-select fb-type-select" aria-label="按类型筛选" @change="onTypeChange">
          <option value="all">全部类型</option>
          <option value="assignment">作业</option>
          <option value="experiment">实验</option>
          <option value="exam">考试</option>
        </DsSelect>

        <DsSelect v-model="filters.courseId" class="filter-course" host-class="fb-select" aria-label="按课程筛选" @change="onCourseChange">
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
            placeholder="题目、课程或提交 ID"
            aria-label="搜索反馈"
            @input="onSearchInput"
            @compositionstart="onCompositionStart"
            @compositionend="onCompositionEnd"
          />
        </label>
      </div>

      <div v-if="hasActiveFilters" class="active-filter-bar" data-testid="active-filter-bar" role="status">
        <span class="active-filter-label">当前筛选：</span>
        <div class="active-filter-chips">
          <span v-for="chip in activeFilterChips" :key="chip.key" class="ws-badge is-primary filter-chip">
            {{ chip.label }}
          </span>
        </div>
        <button
          type="button"
          class="ws-link clear-filters-btn"
          data-testid="clear-filters-btn"
          @click="clearFilters"
        >
          清除筛选
        </button>
      </div>

      <DashboardAsyncState
        :loading="loading"
        :error="error"
        :empty="filteredItems.length === 0"
        :empty-title="emptyStateCopy.title"
        :empty-body="emptyStateCopy.body"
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
                <th scope="col" class="col-time">反馈时间</th>
                <th scope="col" class="col-action">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="item in pageItems"
                :key="`${item.kind}-${item.id}`"
                class="feedback-row"
              >
                <td class="kind-cell" data-label="类型">
                  <span class="kind-badge">{{ kindLabel[item.kind] || item.kind }}</span>
                </td>
                <td class="task-cell" data-label="任务">
                  <strong class="feedback-title">
                    {{ item.question_title?.startsWith(item.title) ? item.question_title : item.title }}
                    <template v-if="item.question_title && !item.question_title.startsWith(item.title)"> · {{ item.question_title }}</template>
                  </strong>
                  <span class="feedback-course">
                    {{ item.course_title || '—' }}
                    <template v-if="item.id"> · <span class="ws-mono">#{{ item.id }}</span></template>
                    <template v-if="item.attempt_count > 1"> · 已评分 {{ item.attempt_count }} 次</template>
                  </span>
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
                <td class="status-cell" data-label="状态">
                  <span class="feedback-status" :class="`is-${statusTone[normalizedStatus(item)]}`">
                    {{ displayStatusText(item) }}
                  </span>
                </td>
                <td class="feedback-time ws-mono" data-label="反馈时间">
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

      <div v-if="!loading && !error && filteredItems.length === 0 && (hasActiveFilters || fromExperiments)" class="empty-context-actions">
        <button v-if="hasActiveFilters" type="button" class="ws-btn ws-btn-sm" @click="clearFilters">
          清除筛选，查看全部记录
        </button>
        <button v-if="fromExperiments" type="button" class="ws-btn ws-btn-sm ws-btn-primary" @click="backToExperiments">
          返回实验列表
        </button>
      </div>

      <section ref="historySection" class="history-section" aria-label="往期提交">
        <div class="history-head">
          <div>
            <h2 class="ws-section-title">
              往期提交
              <span v-if="filters.type !== 'all'" class="history-scope-tag ws-badge is-primary">
                仅{{ kindLabel[filters.type] || filters.type }}
              </span>
            </h2>
            <p class="ws-help">本人历史只读提交记录（与上方最近反馈分开展示），未公开成绩不予显示。</p>
          </div>
          <button
            type="button"
            class="ws-btn"
            :aria-expanded="historyOpen"
            @click="historyOpen ? closeHistory() : loadHistory(1)"
          >
            {{ historyOpen ? '收起往期提交' : '查看往期提交与反馈' }}
          </button>
        </div>

        <p v-if="historyError" class="ws-alert is-danger" role="alert">
          历史记录加载失败。
          <button type="button" class="ws-link" @click="loadHistory(historyPage)">重试</button>
        </p>
        <p v-if="loadingHistory" class="ws-help" role="status">正在加载往期提交…</p>

        <template v-if="history">
          <p v-if="!history.total" class="ws-empty">
            {{ filters.type === 'experiment' ? '暂无实验往期提交记录。' : '暂无提交记录。' }}
          </p>
          <div v-else class="ws-table-wrap">
            <table class="ws-table is-stackable history-table">
              <thead>
                <tr>
                  <th scope="col" class="col-kind">类型</th>
                  <th scope="col" class="col-history-task">任务与提交</th>
                  <th scope="col" class="col-course">课程</th>
                  <th scope="col" class="col-score">成绩</th>
                  <th scope="col" class="col-time">提交时间</th>
                  <th scope="col" class="col-action">操作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="row in history.items" :key="`${row.kind}-${row.submission_id}`">
                  <td class="kind-cell" data-label="类型">
                    <span class="kind-badge">{{ kindLabel[row.kind] || row.kind }}</span>
                  </td>
                  <td class="history-task-cell" data-label="任务与提交">
                    <button
                      type="button"
                      class="ws-link history-row-btn"
                      @click="go(`/student/history/${row.kind}/${row.submission_id}`)"
                    >
                      {{ row.entry_title }} · 提交 #{{ row.submission_id }}
                    </button>
                  </td>
                  <td class="ws-muted history-course" data-label="课程">{{ row.course_title || '独立实验' }}</td>
                  <td class="is-numeric history-score" data-label="成绩">
                    {{ row.score_visible && row.score !== null && row.score !== undefined ? row.score : '尚未公开' }}
                  </td>
                  <td class="ws-muted ws-mono history-time" data-label="提交时间">{{ formatTime(row.submitted_at) }}</td>
                  <td class="is-actions" data-label="操作">
                    <button
                      type="button"
                      class="ws-link detail-link"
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

.sub-sep {
  color: var(--ws-border-strong);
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

.fb-type-select {
  width: 132px;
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

.active-filter-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 12px;
  padding: 10px 14px;
  border: 1px solid var(--ws-border);
  border-radius: var(--ws-radius);
  background: var(--ws-surface-subtle);
  font-size: 13px;
}

.active-filter-label {
  color: var(--ws-muted);
  white-space: nowrap;
}

.active-filter-chips {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.clear-filters-btn {
  margin-left: auto;
  font-size: 13px;
  white-space: nowrap;
}

.empty-context-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 10px;
  margin-top: -8px;
}

.fb-table,
.history-table {
  min-width: 720px;
}

.col-kind {
  min-width: 72px;
  width: 78px;
  white-space: nowrap;
}

.col-task {
  min-width: 220px;
  width: 36%;
}

.col-history-task {
  min-width: 210px;
  width: 32%;
}

.col-course {
  min-width: 132px;
  width: 18%;
}

.col-score {
  min-width: 88px;
  width: 12%;
  white-space: nowrap;
}

.col-status {
  min-width: 96px;
  width: 13%;
  white-space: nowrap;
}

.col-time {
  min-width: 118px;
  width: 14%;
  white-space: nowrap;
}

.col-action {
  min-width: 86px;
  width: 11%;
  text-align: right;
  white-space: nowrap;
}

.fb-table thead th.col-action,
.history-table thead th.col-action {
  text-align: right;
}

.fb-table tbody td {
  min-height: 60px;
  height: auto;
}

.kind-cell,
.status-cell,
.feedback-score,
.history-score,
.feedback-time,
.history-time {
  white-space: nowrap;
}

.kind-badge {
  display: inline-flex;
  align-items: center;
  white-space: nowrap;
  word-break: keep-all;
}

.task-cell,
.history-task-cell {
  white-space: normal;
  min-width: 200px;
}

.history-course {
  min-width: 120px;
  white-space: normal;
  word-break: normal;
  overflow-wrap: break-word;
}

.feedback-title {
  display: block;
  color: var(--ws-ink);
  font-size: 14px;
  font-weight: 600;
  overflow-wrap: break-word;
}

.feedback-course {
  display: block;
  margin-top: 2px;
  color: var(--ws-muted);
  font-size: 12px;
}

.feedback-source {
  display: inline-block;
  margin-top: 3px;
  color: var(--ws-primary);
  font-size: 12px;
}

.feedback-summary {
  margin: 4px 0 0;
  color: var(--ws-muted);
  font-size: 12px;
  line-height: 1.5;
  overflow-wrap: break-word;
}

.feedback-score {
  color: var(--ws-ink);
  font-weight: 500;
}

.feedback-status {
  display: inline-block;
  font-size: 13px;
  color: var(--ws-muted);
  white-space: nowrap;
}

.feedback-status.is-primary { color: var(--ws-primary); font-weight: 500; }
.feedback-status.is-warning { color: var(--ws-muted); }
.feedback-status.is-danger { color: var(--ws-warning); font-weight: 500; }

.feedback-time,
.history-time {
  color: var(--ws-muted);
  font-size: 13px;
  white-space: nowrap;
}

.detail-link {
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

.history-scope-tag {
  margin-left: 8px;
  vertical-align: middle;
}

.history-row-btn {
  text-align: left;
  font-weight: 500;
  white-space: normal;
  word-break: normal;
  overflow-wrap: break-word;
  line-height: 1.45;
}

.history-pager {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  font-size: 13px;
}

@container (width < 600px) {
  .fb-table,
  .history-table {
    min-width: 0;
  }
  .task-cell,
  .history-task-cell,
  .history-course {
    min-width: 0;
  }
}

@media (max-width: 1120px) {
  .fb-table th,
  .fb-table td,
  .history-table th,
  .history-table td {
    padding-left: 10px;
    padding-right: 10px;
  }
}

@media (max-width: 720px) {
  .fb-select,
  .fb-type-select {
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
