<script setup>
// F02 实验提交队列：原有专属入口 /teacher/submissions，仍可独立到达。
// 每次尝试是一行，分别显示第几次；保留课程 / 实验 / 待评分筛选与服务器分页。
// 返回来源、筛选、页码与滚动位置由 URL + 本标签页的滚动记忆恢复。
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { experimentsAPI } from '../../api/experiments.js'
import { submissionStatus } from '../../components/labs/labHelpers.js'
import { useAppStore } from '../../stores/app.js'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import SubmissionFilterSelect from '../../components/submission/SubmissionFilterSelect.vue'
import SubmissionPager from '../../components/submission/SubmissionPager.vue'
import { formatDateTime } from '../../utils/format.js'
import { formatSubmissionScore } from '../../utils/submissionScore.js'
import { submissionEntry, submissionOptions } from '../../utils/submissionEntryFilter.js'
import { createLatestRequestGuard } from '../../utils/latestRequest.js'
import {
  buildPath, cleanQuery, positiveInt, querySignature, readString, rememberScroll, restoreScroll,
  rolePrefix, safeReturnTo,
} from '../../components/submission/queryState.js'
import { offeringDisplay, useSubmissionContext } from '../../components/submission/useSubmissionContext.js'

const route = useRoute()
const router = useRouter()
const app = useAppStore()
const context = useSubmissionContext()

const PAGE_SIZE = 10
const VALID_SORTS = ['submitted_desc', 'submitted_asc']

function parseReviewStatus(raw) {
  const direct = readString(raw.review_status, '')
  if (['pending', 'graded', ''].includes(direct) && raw.review_status != null) return direct
  const unified = readString(raw.status, '')
  if (unified === 'graded') return 'graded'
  if (['pending', 'pending_grading', 'review_required'].includes(unified)) return 'pending'
  if (unified === 'all') return ''
  return 'pending'
}

function parseQuery(query) {
  const raw = query && typeof query === 'object' ? query : {}
  const entryId = positiveInt(raw.entry_id)
  const entryType = readString(raw.entry_type, '')
  return {
    q: readString(raw.q, ''),
    courseId: readString(raw.course_id, ''),
    entry: entryId && ['lesson', 'module'].includes(entryType)
      ? submissionEntry({ id: entryId, entry_type: entryType })
      : null,
    reviewStatus: parseReviewStatus(raw),
    sort: VALID_SORTS.includes(readString(raw.sort, '')) ? readString(raw.sort, '') : 'submitted_desc',
    page: positiveInt(raw.page) || 1,
    returnTo: safeReturnTo(readString(raw.return_to, '')),
  }
}

const initial = parseQuery(route.query)
const filters = reactive({
  q: initial.q, courseId: initial.courseId, entry: initial.entry,
  reviewStatus: initial.reviewStatus, sort: initial.sort,
})
const page = ref(initial.page)
const returnTo = ref(initial.returnTo)

const submissions = ref([])
const loading = ref(true)
const refreshing = ref(false)
const loadError = ref(false)
const total = ref(0)
const payloadReadonly = ref(false)
const summary = reactive({ total: 0, pending: 0, graded: 0 })
const filterOptions = reactive({ courses: [], entries: [] })

const area = computed(() => (String(route.path || '').startsWith('/admin') ? 'admin' : 'teacher'))
const isAdmin = computed(() => area.value === 'admin')
const prefix = computed(() => rolePrefix(area.value))
const listPath = computed(() => `${prefix.value}/submissions`)
const defaultUnified = computed(() => `${prefix.value}/submissions/unified`)
const backTo = computed(() => {
  const candidate = returnTo.value
  return candidate && (candidate === prefix.value || candidate.startsWith(`${prefix.value}/`) || candidate.startsWith(`${prefix.value}?`))
    ? candidate
    : defaultUnified.value
})
const contextReadonly = computed(() => !isAdmin.value && Boolean(context.isReadonly.value))
const isReadonly = computed(() => contextReadonly.value || payloadReadonly.value ||
  ['1', 'true'].includes(readString(route.query?.readonly, '')))

const entryOptions = computed(() => {
  const options = submissionOptions(filterOptions.entries)
  const selected = filters.entry
  // A deep link to an experiment with no submissions (or a legacy response
  // without entry_type) must not silently look like “全部实验”.
  if (selected && !options.some((option) => option.key === selected.key)) {
    const unknownSource = options.some((option) => option.id === selected.id && !option.entryType)
    const label = unknownSource || !selected.entryType ? '未区分来源' : selected.entryType === 'module' ? '独立实验' : '课时实验'
    options.unshift({ ...selected, label: label + ' · 编号 ' + selected.id })
  }
  return options
})
const selectedEntry = computed({
  get: () => filters.entry?.key || '',
  set(key) { filters.entry = entryOptions.value.find((entry) => entry.key === key) || null },
})
const courseSelectOptions = computed(() => [
  { value: '', label: '全部课程' },
  ...filterOptions.courses.map((course) => ({ value: String(course.id), label: [course.name || course.title, course.code].filter(Boolean).join(' · ') })),
])
const entrySelectOptions = computed(() => [
  { value: '', label: '全部实验' },
  ...entryOptions.value.map((entry) => ({ value: entry.key, label: entry.label })),
])
const sortOptions = [
  { value: 'submitted_desc', label: '最新提交' },
  { value: 'submitted_asc', label: '最早提交' },
]

const totalPages = computed(() => Math.max(1, Math.ceil(total.value / PAGE_SIZE)))
const hasFilters = computed(() => Boolean(filters.q.trim() || filters.courseId || filters.entry || filters.reviewStatus !== 'pending'))
const tabs = computed(() => [
  { key: 'pending', label: '待评分', count: Number(summary.pending || 0) },
  { key: 'graded', label: '已评分', count: Number(summary.graded || 0) },
  { key: '', label: '全部', count: Number(summary.total || 0) },
])
const footerSummary = computed(() => {
  if (filters.reviewStatus === 'pending') return `待评分 ${total.value} 份`
  if (filters.reviewStatus === 'graded') return `已评分 ${total.value} 份`
  return `全部 ${total.value} 份`
})
const headingContext = computed(() => {
  if (!isAdmin.value) {
    const display = offeringDisplay(context.currentOffering.value)
    if (display.course || display.className) {
      return { course: display.course || '当前教学班', className: display.className, code: display.code }
    }
  }
  if (filters.courseId) {
    const course = filterOptions.courses.find((c) => String(c.id) === String(filters.courseId))
    if (course) return { course: course.name || course.title || '', className: '', code: course.code || '' }
  }
  return { course: '', className: '', code: '' }
})
const emptyTitle = computed(() => {
  if (filters.q.trim() || filters.courseId || filters.entry) return '没有符合条件的提交'
  if (filters.reviewStatus === 'pending') return '当前没有待评分的实验提交'
  if (filters.reviewStatus === 'graded') return '当前没有已评分的实验提交'
  return '暂无实验提交记录'
})

function currentQueryObject() {
  return cleanQuery({
    q: filters.q.trim(),
    course_id: filters.courseId,
    entry_id: filters.entry ? filters.entry.id : '',
    entry_type: filters.entry?.entryType || '',
    review_status: filters.reviewStatus !== 'pending' ? filters.reviewStatus : '',
    sort: filters.sort !== 'submitted_desc' ? filters.sort : '',
    page: page.value > 1 ? page.value : '',
    return_to: returnTo.value,
  })
}
const currentQuery = computed(() => currentQueryObject())
const currentPath = computed(() => buildPath(listPath.value, currentQuery.value))

let searchTimer = null
let suppressNextSearch = false
let mounted = false
let restoreScrollOnLoad = true
let initialLoad = true
const requestGuard = createLatestRequestGuard()

function syncUrl() {
  try {
    Promise.resolve(router.replace({ path: listPath.value, query: currentQueryObject() })).catch(() => {})
  } catch { /* router may be unavailable in isolation */ }
}

async function load({ initial: first = false } = {}) {
  const token = requestGuard.begin()
  if (first || initialLoad) loading.value = true
  else refreshing.value = true
  loadError.value = false
  try {
    const params = { page: page.value, page_size: PAGE_SIZE, sort: filters.sort }
    if (route.query?.record_id) params.record_id = route.query.record_id
    if (filters.q.trim()) params.q = filters.q.trim()
    if (filters.courseId) params.course_id = Number(filters.courseId)
    if (filters.entry) {
      params.entry_id = filters.entry.id
      if (filters.entry.entryType) params.entry_type = filters.entry.entryType
    }
    if (filters.reviewStatus) params.review_status = filters.reviewStatus

    const res = await experimentsAPI.listSubmissions(params)
    if (!requestGuard.isLatest(token)) return
    submissions.value = Array.isArray(res.data?.items) ? res.data.items : []
    total.value = Number(res.data?.total || 0)
    const incomingSummary = res.data?.summary || {}
    Object.assign(summary, {
      total: Number(incomingSummary.total || 0),
      pending: Number(incomingSummary.pending || 0),
      graded: Number(incomingSummary.graded || 0),
    })
    if (res.data?.filter_options) {
      filterOptions.courses = Array.isArray(res.data.filter_options.courses) ? res.data.filter_options.courses : []
      filterOptions.entries = Array.isArray(res.data.filter_options.entries) ? res.data.filter_options.entries : []
    }
    payloadReadonly.value = Boolean(res.data?.read_only ?? res.data?.readonly ?? false)
    if (restoreScrollOnLoad) {
      restoreScrollOnLoad = false
      await nextTick()
      restoreScroll(`experiments:${currentPath.value}`)
    }
  } catch {
    if (!requestGuard.isLatest(token)) return
    loadError.value = true
    submissions.value = []
    app.showToast('加载提交列表失败', 'error')
  } finally {
    if (requestGuard.isLatest(token)) {
      loading.value = false
      refreshing.value = false
      initialLoad = false
    }
  }
}

function reloadFromFirstPage() {
  page.value = 1
  syncUrl()
  load()
}
function onFilterChange() {
  window.clearTimeout(searchTimer)
  reloadFromFirstPage()
}
function scheduleSearch() {
  window.clearTimeout(searchTimer)
  searchTimer = window.setTimeout(() => {
    if (!mounted) return
    reloadFromFirstPage()
  }, 300)
}
watch(() => filters.q, () => {
  if (suppressNextSearch) {
    suppressNextSearch = false
    return
  }
  scheduleSearch()
})

function setStatus(status) {
  if (filters.reviewStatus === status) return
  filters.reviewStatus = status
  onFilterChange()
}
function goPage(nextPage) {
  if (nextPage < 1 || nextPage > totalPages.value || nextPage === page.value) return
  page.value = nextPage
  syncUrl()
  load()
}
function clearFilters() {
  window.clearTimeout(searchTimer)
  if (filters.q) {
    suppressNextSearch = true
    filters.q = ''
  }
  filters.courseId = ''
  filters.entry = null
  filters.reviewStatus = ''
  filters.sort = 'submitted_desc'
  reloadFromFirstPage()
}
function clearSearch() {
  window.clearTimeout(searchTimer)
  suppressNextSearch = true
  filters.q = ''
  reloadFromFirstPage()
}

function applyRouteQuery(query) {
  const parsed = parseQuery(query)
  if (filters.q !== parsed.q) {
    suppressNextSearch = true
    filters.q = parsed.q
  }
  filters.courseId = parsed.courseId
  filters.entry = parsed.entry
  filters.reviewStatus = parsed.reviewStatus
  filters.sort = parsed.sort
  page.value = parsed.page
  returnTo.value = parsed.returnTo
}

watch(() => route.query, (next) => {
  if (!mounted) return
  if (querySignature(next) === querySignature(currentQueryObject())) return
  applyRouteQuery(next)
  load()
})

function attemptCount(submission) {
  return submission?.attempt_number ?? submission?.attempt_no ?? null
}
function attemptTotal(submission) {
  const value = submission?.attempt_count ?? submission?.total_attempts ?? submission?.attempts_total ?? null
  return Number.isInteger(Number(value)) && Number(value) > 0 ? Number(value) : null
}
function runInfo(submission) {
  const raw = submission.run_status ?? submission.code_run_status ?? submission.last_run_status ?? null
  const map = {
    queued: { label: '等待评测', tone: 'is-info' },
    pending: { label: '等待评测', tone: 'is-info' },
    running: { label: '评测中', tone: 'is-info' },
    succeeded: { label: '已运行', tone: 'is-green' },
    completed: { label: '已运行', tone: 'is-green' },
    failed: { label: '运行失败', tone: 'is-danger' },
    error: { label: '运行失败', tone: 'is-danger' },
  }
  if (raw && map[raw]) return map[raw]
  if (submission.lab_enabled && submission.lab_status) {
    if (submission.review_requested || ['needs_review', 'review_required'].includes(submission.lab_status)) return { label: '待复核', tone: 'is-warn' }
    if (map[submission.lab_status]) return map[submission.lab_status]
  }
  if (typeof submission.has_run === 'boolean') return submission.has_run ? { label: '已运行', tone: 'is-green' } : { label: '未运行', tone: 'is-warn' }
  if (typeof submission.executed === 'boolean') return submission.executed ? { label: '已运行', tone: 'is-green' } : { label: '未运行', tone: 'is-warn' }
  return { label: '未记录', tone: '' }
}
function statusTone(submission) {
  if (submission.score != null) return 'is-green'
  if (submission.lab_enabled && (submission.review_requested || submission.lab_status === 'failed')) return 'is-danger'
  return 'is-warn'
}
function revisionOf(submission) {
  const value = submission.review_revision ?? submission.grade_revision
  return Number.isInteger(value) ? value : null
}
function actionLabel(submission) {
  if (isReadonly.value) return '查看'
  return submission.score == null ? '去评分' : '查看详情 / 改分'
}

function rememberPosition() {
  rememberScroll(`experiments:${currentPath.value}`)
}
function openDetail(submission) {
  rememberPosition()
  router.push({
    path: `${rolePrefix(area.value)}/submissions/${submission.id}`,
    query: { return_to: currentPath.value },
  })
}

onMounted(() => {
  mounted = true
  if (!isAdmin.value) context.load()
  load({ initial: true })
})
onBeforeUnmount(() => {
  mounted = false
  window.clearTimeout(searchTimer)
  requestGuard.invalidate()
  rememberPosition()
})
</script>

<template>
  <AppLayout content-mode="list">
    <div class="ta-page submissions-page">
      <header class="ta-page-head">
        <div>
          <h1 class="ta-page-title">实验提交</h1>
          <p class="ta-page-sub sm-context-line">
            <template v-if="headingContext.course || headingContext.className">
              <span>{{ headingContext.course || '当前教学班' }}</span>
              <span class="ta-sep">/</span>
              <span>{{ headingContext.className || '实验教学' }}</span>
              <template v-if="headingContext.code"><span class="ta-sep">·</span><span>{{ headingContext.code }}</span></template>
            </template>
            <template v-else><span>{{ isAdmin ? '全平台 · 查看课程课时与独立实验的提交记录' : '查看学生实验提交，分别进入每一次尝试的评分' }}</span></template>
          </p>
        </div>
        <div class="ta-page-actions">
          <button type="button" class="ta-btn ta-btn-ghost" @click="router.push(backTo)">返回全部提交</button>
        </div>
      </header>

      <section v-if="isReadonly" class="ta-alert is-warning" role="status">
        当前学期已关闭或教学班为只读：可以查看实验提交与既有评分，不能进入批改或改分。
      </section>

      <nav class="ta-tabs sm-tabs" role="tablist" aria-label="实验提交状态">
        <button
          v-for="tab in tabs"
          :key="tab.key || 'all'"
          type="button"
          role="tab"
          class="ta-tab"
          :class="{ 'is-active': filters.reviewStatus === tab.key }"
          :aria-selected="filters.reviewStatus === tab.key"
          @click="setStatus(tab.key)"
        >{{ tab.label }} <span class="sm-tab-count">{{ tab.count }}</span></button>
      </nav>

      <section class="sm-filters" aria-label="实验提交筛选">
        <SubmissionFilterSelect v-model="selectedEntry" aria-label="按实验筛选" :options="entrySelectOptions" width="190px" @change="onFilterChange" />
        <SubmissionFilterSelect v-model="filters.courseId" aria-label="按课程筛选" :options="courseSelectOptions" width="168px" @change="onFilterChange" />
        <SubmissionFilterSelect v-model="filters.sort" aria-label="提交记录排序" :options="sortOptions" width="138px" @change="onFilterChange" />
        <div class="sm-search sm-search-right">
          <AppIcon name="search" :size="16" />
          <input v-model="filters.q" type="search" class="sm-search-input" placeholder="搜索学生、学号或实验" aria-label="搜索学生、学号或实验" />
          <button v-if="filters.q" type="button" class="sm-search-clear" aria-label="清空搜索" @click="clearSearch"><AppIcon name="close" :size="14" /></button>
        </div>
        <button v-if="hasFilters" type="button" class="ta-btn ta-btn-text sm-clear-btn" @click="clearFilters">清除筛选</button>
      </section>

      <section class="sm-table-panel" :class="{ 'is-refreshing': refreshing }" aria-label="实验提交记录">
        <div v-if="loading" class="sm-skeleton" aria-label="正在加载提交记录" aria-busy="true">
          <div v-for="row in 6" :key="row" class="sm-skeleton-row"><span></span><span></span><span></span><span></span><span></span><span></span></div>
        </div>

        <div v-else-if="loadError" class="sm-state" role="alert">
          <AppIcon name="warning" :size="24" />
          <h2>提交记录暂时无法加载</h2>
          <p>请检查网络连接后重试；当前筛选与返回来源仍保留在地址栏中。</p>
          <button type="button" class="ta-btn ta-btn-ghost" @click="load({ initial: true })">重新加载</button>
        </div>

        <div v-else-if="submissions.length === 0" class="sm-state">
          <AppIcon name="assignment" :size="24" />
          <h2>{{ emptyTitle }}</h2>
          <p>{{ hasFilters ? '调整筛选条件后再试试。' : (summary.total === 0 ? '学生完成实验提交后，每一次尝试都会分别显示在这里。' : '可以切换其他状态查看，或查看全部实验提交。') }}</p>
          <div class="sm-state-actions">
            <button v-if="hasFilters" type="button" class="ta-btn ta-btn-ghost" @click="clearFilters">清除筛选</button>
            <button v-if="!hasFilters && filters.reviewStatus !== '' && summary.total > 0" type="button" class="ta-btn ta-btn-ghost" @click="setStatus('')">查看全部实验提交</button>
          </div>
        </div>

        <template v-else>
          <div class="ta-table-wrap">
            <table class="ta-table sm-table">
              <thead>
                <tr>
                  <th scope="col">学生</th>
                  <th scope="col">实验</th>
                  <th scope="col">尝试</th>
                  <th scope="col">代码运行</th>
                  <th scope="col">提交时间</th>
                  <th scope="col">状态与成绩</th>
                  <th scope="col" class="is-actions">操作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="submission in submissions" :key="submission.id" class="sm-click-row" @click="openDetail(submission)">
                  <td>
                    <span class="sm-cell-main">{{ submission.student_name || '未命名学生' }}</span>
                    <div class="sm-cell-sub">{{ submission.student_username || '—' }}</div>
                  </td>
                  <td class="sm-task-cell">
                    <span class="sm-cell-main sm-wrap-text">{{ submission.entry_name || '未命名实验' }}</span>
                    <div class="sm-cell-sub">{{ submission.course_name || (submission.entry_type === 'module' ? '独立实验' : '课程未记录') }}</div>
                  </td>
                  <td class="sm-nowrap">
                    <span class="sm-attempt">第 {{ attemptCount(submission) ?? '—' }} 次</span>
                    <div v-if="attemptTotal(submission)" class="sm-cell-sub">该实验共 {{ attemptTotal(submission) }} 次尝试</div>
                  </td>
                  <td>
                    <span class="ta-badge" :class="runInfo(submission).tone">{{ runInfo(submission).label }}</span>
                  </td>
                  <td class="sm-nowrap sm-muted">{{ formatDateTime(submission.submitted_at) }}</td>
                  <td>
                    <span class="ta-badge status-pill" :class="statusTone(submission)">
                      {{ submission.lab_enabled ? submissionStatus(submission) : (submission.score == null ? '待评分' : '已评分') }}
                    </span>
                    <div class="sm-score-line">
                      <template v-if="submission.score != null">
                        <strong class="score-value">{{ formatSubmissionScore(submission.score) }}</strong>
                        <span v-if="revisionOf(submission) != null" class="sm-cell-sub sm-inline-meta">修订 {{ revisionOf(submission) }}</span>
                      </template>
                      <span v-else class="sm-cell-sub">尚未评分</span>
                    </div>
                  </td>
                  <td class="is-actions">
                    <button type="button" class="ta-link sm-row-action row-action" @click.stop="openDetail(submission)">{{ actionLabel(submission) }}</button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <SubmissionPager
            :current-page="page"
            :total="total"
            :page-size="PAGE_SIZE"
            aria-label="实验提交分页"
            :summary-text="footerSummary"
            @change="goPage"
          />
        </template>
      </section>
    </div>
  </AppLayout>
</template>

<style scoped>
.submissions-page { display: flex; flex-direction: column; min-width: 0; }
.sm-context-line { margin-top: 10px; }
.sm-tabs { margin-top: 22px; }
.sm-tab-count { margin-left: 4px; font-variant-numeric: tabular-nums; }
.sm-filters { display: flex; flex-wrap: wrap; align-items: center; gap: 10px 12px; margin: 22px 0 18px; }
.sm-search {
  display: flex; align-items: center; gap: 8px; width: 250px; height: var(--ta-h-input, 40px); padding: 0 11px;
  border: 1px solid var(--ta-line-strong, #cfd5cf); border-radius: var(--ta-radius, 4px); background: #fff; color: #53615c;
}
.sm-search-right { margin-left: auto; }
.sm-search:focus-within { border-color: var(--ta-green, #136548); box-shadow: 0 0 0 3px rgb(19 101 72 / 10%); }
.sm-search-input { flex: 1; min-width: 0; height: 36px; padding: 0; border: 0; outline: 0; background: transparent; font-size: 13px; color: var(--ta-ink, #222a29); }
.sm-search-clear { display: inline-grid; place-items: center; width: 26px; height: 26px; padding: 0; border: 0; border-radius: 4px; background: transparent; color: #66706c; }
.sm-search-clear:hover { background: #f0f2ed; color: var(--ta-green, #136548); }
.sm-clear-btn { min-height: 36px; font-size: 13px; }
.sm-table-panel { min-width: 0; transition: opacity .12s ease; }
.sm-table-panel.is-refreshing { opacity: .6; }
.sm-table { min-width: 880px; }
.sm-table th { padding-inline: 13px; }
.sm-table td { padding: 10px 13px; height: 60px; }
.sm-click-row { cursor: pointer; }
.sm-cell-main { display: block; color: #222a29; font-weight: 500; }
.sm-cell-sub { margin-top: 2px; color: var(--ta-muted, #66706c); font-size: 12px; }
.sm-wrap-text { overflow-wrap: anywhere; }
.sm-nowrap { white-space: nowrap; }
.sm-muted { color: var(--ta-muted, #66706c); font-size: 13px; }
.sm-task-cell { min-width: 155px; }
.sm-attempt { font-variant-numeric: tabular-nums; color: #2e3835; }
.sm-score-line { display: flex; align-items: baseline; gap: 8px; margin-top: 3px; }
.sm-inline-meta { margin-top: 0; }
.score-value { font-family: var(--ta-mono, Consolas, monospace); font-weight: 600; font-size: 13px; color: #222a29; font-variant-numeric: tabular-nums; }
.sm-row-action { font-size: 14px; min-height: 32px; padding: 0; }
.sm-skeleton { display: grid; gap: 1px; border-top: 1px solid var(--ta-line, #e1e4df); }
.sm-skeleton-row { display: grid; grid-template-columns: 1.1fr 1.3fr .8fr .8fr 1.1fr; gap: 24px; padding: 18px 14px; border-bottom: 1px solid var(--ta-line, #e1e4df); }
.sm-skeleton-row span { height: 14px; border-radius: 3px; background: linear-gradient(90deg, #eef0eb, #f6f7f4, #eef0eb); background-size: 200% 100%; animation: sm-shimmer 1.4s linear infinite; }
.sm-skeleton-row span:nth-child(6) { display: none; }
@keyframes sm-shimmer { to { background-position: -200% 0; } }
.sm-state { display: grid; place-items: center; gap: 9px; min-height: 300px; padding: 38px 18px; border-top: 1px solid var(--ta-line, #e1e4df); color: var(--ta-muted, #66706c); text-align: center; }
.sm-state h2 { margin: 4px 0 0; color: #202827; font: 600 21px/1.4 var(--ta-title-font, Georgia, "Noto Serif SC", SimSun, serif); }
.sm-state p { margin: 0; max-width: 540px; font-size: 13px; line-height: 1.7; }
.sm-state-actions { display: flex; flex-wrap: wrap; justify-content: center; gap: 10px; margin-top: 4px; }
@media (max-width: 1024px) {
  .sm-search { width: 100%; margin-left: 0; }
  .sm-search-right { margin-left: 0; }
  .sm-filters :deep(.sm-select) { flex: 1 1 170px; }
  .sm-filters :deep(.sm-select-native) { min-width: 0; }
}
@media (max-width: 640px) {
  .sm-table { min-width: 820px; }
  .sm-state { min-height: 220px; }
  .sm-search { height: 44px; }
}
@media (prefers-reduced-motion: reduce) {
  .sm-skeleton-row span { animation: none; }
  .sm-table-panel { transition: none; }
}
</style>
