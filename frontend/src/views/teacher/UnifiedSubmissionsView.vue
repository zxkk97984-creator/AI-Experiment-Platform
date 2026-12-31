<script setup>
// F01 统一提交与评分（教师 A01 语境）：实验 / 作业 / 考试提交合并列表。
// 数据来自 GET /submissions/unified；筛选、排序、分页与汇总全部服务端完成，
// 筛选/页码写入 URL 可恢复；本页不改变任何后端数据。
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import SubmissionFilterSelect from '../../components/submission/SubmissionFilterSelect.vue'
import SubmissionPager from '../../components/submission/SubmissionPager.vue'
import { submissionsAPI } from '../../api/submissions.js'
import { formatSubmissionScore } from '../../utils/submissionScore.js'
import { useAppStore } from '../../stores/app.js'
import { formatDateTime } from '../../utils/format.js'
import { submissionEntry, submissionOptions } from '../../utils/submissionEntryFilter.js'
import { createLatestRequestGuard } from '../../utils/latestRequest.js'
import {
  buildPath, cleanQuery, positiveInt, querySignature, readString, rememberScroll, restoreScroll,
  rolePrefix, safeInternalPath,
} from '../../components/submission/queryState.js'
import { offeringDisplay, useSubmissionContext } from '../../components/submission/useSubmissionContext.js'

const route = useRoute()
const router = useRouter()
const app = useAppStore()
const context = useSubmissionContext()

const PAGE_SIZE = 10
const VALID_KINDS = ['all', 'experiment', 'assignment', 'exam']
const VALID_STATUSES = ['all', 'pending', 'pending_grading', 'graded', 'review_required', 'failed']
const VALID_REVIEW_KINDS = ['manual', 'ai']
const VALID_SORTS = ['submitted_desc', 'submitted_asc']

function parseQuery(query) {
  const raw = query && typeof query === 'object' ? query : {}
  const requestedKind = readString(raw.kind, 'all') || 'all'
  let kind = VALID_KINDS.includes(requestedKind) ? requestedKind : 'all'
  const entryType = readString(raw.entry_type, '')
  if (kind === 'all' && raw.entry_id && ['lesson', 'module'].includes(entryType)) kind = 'experiment'
  const entryId = positiveInt(raw.entry_id)
  let status = readString(raw.status, '')
  if (!status && readString(raw.review_status, '')) status = 'pending_grading'
  if (!status) status = 'pending'
  if (!VALID_STATUSES.includes(status)) status = 'pending'
  const reviewKind = VALID_REVIEW_KINDS.includes(readString(raw.review_kind, ''))
    ? readString(raw.review_kind, '') : ''
  return {
    q: readString(raw.q, ''),
    courseId: readString(raw.course_id, ''),
    offeringId: readString(raw.offering_id, ''),
    kind,
    status,
    reviewKind,
    entry: entryId ? submissionEntry({ id: entryId, kind, entry_type: entryType || undefined }) : null,
    sort: VALID_SORTS.includes(readString(raw.sort, '')) ? readString(raw.sort, '') : 'submitted_desc',
    page: positiveInt(raw.page) || 1,
    from: readString(raw.from, '') === 'dashboard' ? 'dashboard' : '',
  }
}

const initial = parseQuery(route.query)
const filters = reactive({
  q: initial.q, courseId: initial.courseId, offeringId: initial.offeringId,
  kind: initial.kind, status: initial.status, reviewKind: initial.reviewKind,
  entry: initial.entry, sort: initial.sort,
})
const page = ref(initial.page)
const originFrom = ref(initial.from)

const items = ref([])
const loading = ref(true)
const loadError = ref(false)
const summaryLoaded = ref(false)
const total = ref(0)
const payloadReadonly = ref(false)
const summary = reactive({ total: 0, pending: 0, graded: 0, review: 0, failed: 0 })
const filterOptions = reactive({ courses: [], entries: [], offerings: [] })

const area = computed(() => (String(route.path || '').startsWith('/admin') ? 'admin' : 'teacher'))
const isAdmin = computed(() => area.value === 'admin')
const listPath = computed(() => `${rolePrefix(area.value)}/submissions/unified`)
const isReadonly = computed(() => payloadReadonly.value ||
  ['1', 'true'].includes(readString(route.query?.readonly, '')))

const statusMap = {
  queued: { label: '等待评测', tone: 'is-info' },
  running: { label: '评测中', tone: 'is-info' },
  evaluating: { label: '评测中', tone: 'is-info' },
  recovering: { label: '正在恢复评测', tone: 'is-info' },
  needs_review: { label: '待复核', tone: 'is-warn' },
  published: { label: '成绩已发布', tone: 'is-green' },
  cancelled: { label: '已取消', tone: '' },
  pending_grading: { label: '待评分', tone: 'is-warn' },
  graded: { label: '已评分', tone: 'is-green' },
  review_required: { label: '待复核', tone: 'is-warn' },
  failed: { label: '失败', tone: 'is-danger' },
  submitted: { label: '已提交', tone: 'is-info' },
  accepted: { label: '已通过', tone: 'is-green' },
  wrong_answer: { label: '答案错误', tone: 'is-danger' },
}
const kindMap = { experiment: '实验', assignment: '作业', exam: '考试' }
const gradingSourceMap = { manual: '教师覆盖', ai: 'AI 评分', auto: '自动判题', pending: '待处理' }

function toneClass(tone) {
  const map = {
    warning: 'is-warn', warn: 'is-warn', 'badge-warning': 'is-warn',
    success: 'is-green', 'badge-success': 'is-green',
    danger: 'is-danger', error: 'is-danger', 'badge-danger': 'is-danger',
    info: 'is-info', 'badge-info': 'is-info',
    accent: 'is-green', 'badge-accent': 'is-green',
  }
  return map[tone] || ''
}
function statusInfo(row) {
  if (row.status === 'review_required' && row.review_kind === 'manual') {
    return { label: '待人工评定', tone: 'is-warn' }
  }
  const base = statusMap[row.status] || { label: row.status || '—', tone: '' }
  return { label: base.label, tone: row.status_tone ? toneClass(row.status_tone) : base.tone }
}
function gradingSourceText(row) {
  return row.grading_source_label || gradingSourceMap[row.grading_source] || ''
}
function attemptText(row) {
  const value = row.attempt_number ?? row.attempt_no ?? row.attempt_count ?? row.attempts
  if (value == null || value === '') return '—'
  return `第 ${value} 次`
}

const selectedKind = computed({
  get: () => filters.kind,
  set(kind) {
    filters.kind = VALID_KINDS.includes(kind) ? kind : 'all'
    filters.entry = null
  },
})
const entryOptions = computed(() => {
  const options = submissionOptions(filterOptions.entries)
    .filter((entry) => filters.kind === 'all' || entry.kind === filters.kind)
  const selected = filters.entry
  // Legacy deep links can only carry a numeric id; keep it visible without
  // guessing which same-numbered task it belongs to.
  if (selected && !options.some((entry) => entry.key === selected.key)) {
    options.unshift({ ...selected, label: (kindMap[filters.kind] || '全部类型') + ' · 编号 ' + selected.id })
  }
  return options
})
const selectedEntry = computed({
  get: () => filters.entry?.key || '',
  set(key) {
    filters.entry = entryOptions.value.find((entry) => entry.key === key) || null
    if (filters.entry) filters.kind = filters.entry.kind
  },
})

function offeringWithinCourse(offeringId, courseId) {
  if (!offeringId || !courseId) return true
  const offering = (filterOptions.offerings || []).find((item) => String(item?.id) === String(offeringId))
  // 未知教学班（历史深链）或未标注课程的项不主动清空，避免丢失已有筛选。
  if (!offering || offering.course_id == null) return true
  return String(offering.course_id) === String(courseId)
}

const offeringOptions = computed(() => {
  const map = new Map()
  const sourceOfferings = isAdmin.value
    ? (filterOptions.offerings || [])
    : [...(filterOptions.offerings || []), ...(context.visibleOfferings.value || [])]
  for (const offering of sourceOfferings) {
    if (offering?.id == null) continue
    // 管理员选定课程后，教学班下拉只保留该课程下的教学班。
    if (isAdmin.value && filters.courseId && offering.course_id != null
        && String(offering.course_id) !== String(filters.courseId)) continue
    const display = offeringDisplay(offering)
    map.set(String(offering.id), {
      id: offering.id,
      course_id: offering.course_id,
      course_title: display.course,
      class_name: display.className,
      code: display.code,
      term_name: display.term,
      label: [display.course, display.className || `教学班 #${offering.id}`, display.code].filter(Boolean).join(' / '),
    })
  }
  if (filters.offeringId && !map.has(String(filters.offeringId))) {
    const known = (filterOptions.offerings || []).find((item) => String(item?.id) === String(filters.offeringId))
    const excludedByCourse = isAdmin.value && Boolean(filters.courseId)
      && known && known.course_id != null
      && String(known.course_id) !== String(filters.courseId)
    if (!excludedByCourse) {
      map.set(String(filters.offeringId), {
        id: Number(filters.offeringId), course_id: null, course_title: '', class_name: `教学班 #${filters.offeringId}`,
        code: '', term_name: '', label: `教学班 #${filters.offeringId}`,
      })
    }
  }
  return [...map.values()]
})
const offeringSelectOptions = computed(() => [
  { value: '', label: '全部教学班' },
  ...offeringOptions.value.map((offering) => ({ value: String(offering.id), label: offering.label })),
])
const courseSelectOptions = computed(() => {
  const sourceOfferings = isAdmin.value
    ? (filterOptions.offerings || [])
    : [...(filterOptions.offerings || []), ...(context.visibleOfferings.value || [])]
  const courses = filterOptions.courses.length
    ? filterOptions.courses
    : [...new Map(sourceOfferings.filter((o) => o?.course_id != null).map((o) => {
      const display = offeringDisplay(o)
      return [o.course_id, { id: o.course_id, name: display.course, code: display.code }]
    })).values()]
  return [
    { value: '', label: '全部课程' },
    ...courses.map((course) => ({
      value: String(course.id),
      label: [course.name || course.title, course.code].filter(Boolean).join(' · '),
    })),
  ]
})
const kindSelectOptions = [
  { value: 'all', label: '全部类型' },
  { value: 'experiment', label: '实验' },
  { value: 'assignment', label: '作业' },
  { value: 'exam', label: '考试' },
]
const entrySelectOptions = computed(() => [
  { value: '', label: '全部任务' },
  ...entryOptions.value.map((entry) => ({ value: entry.key, label: entry.label })),
])
const sortOptions = [
  { value: 'submitted_desc', label: '提交时间 ↓' },
  { value: 'submitted_asc', label: '提交时间 ↑' },
]

const headingContext = computed(() => {
  let offering = null
  if (filters.offeringId) offering = offeringOptions.value.find((o) => String(o.id) === String(filters.offeringId)) || null
  if (!offering && !isAdmin.value) {
    const current = context.currentOffering.value
    if (current) {
      const display = offeringDisplay(current)
      offering = { ...display, className: display.className || `教学班 #${current.id}` }
    }
  }
  if (!offering) return { course: '', className: '', code: '' }
  return {
    course: offering.course_title || offering.course || '',
    className: offering.class_name || offering.className || '',
    code: offering.code || '',
  }
})

const totalPages = computed(() => Math.max(1, Math.ceil(total.value / PAGE_SIZE)))
const hasNarrowFilters = computed(() => Boolean(
  filters.q.trim() || filters.courseId || filters.offeringId || filters.entry
  || filters.kind !== 'all' || filters.reviewKind,
))
const hasAnyFilter = computed(() => Boolean(hasNarrowFilters.value || filters.status !== 'pending'))
const tabs = computed(() => [
  { key: 'pending', label: '待处理', count: summaryLoaded.value ? Number(summary.pending || 0) + Number(summary.review || 0) : '—' },
  { key: 'pending_grading', label: '待评分', count: summaryLoaded.value ? Number(summary.pending || 0) : '—' },
  { key: 'review_required', label: '需复核', count: summaryLoaded.value ? Number(summary.review || 0) : '—' },
  { key: 'graded', label: '已评分', count: summaryLoaded.value ? Number(summary.graded || 0) : '—' },
  ...((summaryLoaded.value && Number(summary.failed || 0) > 0) || filters.status === 'failed'
    ? [{ key: 'failed', label: '失败', count: summaryLoaded.value ? Number(summary.failed || 0) : '—' }] : []),
  { key: 'all', label: '全部记录', count: summaryLoaded.value ? Number(summary.total || 0) : '—' },
])
const currentTabLabel = computed(() => tabs.value.find((tab) => tab.key === filters.status)?.label || '提交')
const footerSummary = computed(() => `${currentTabLabel.value} ${total.value} 份`)

const emptyTitle = computed(() => {
  if (hasNarrowFilters.value) return '没有符合条件的提交'
  if (filters.status === 'pending') return '当前没有待处理提交'
  if (filters.status === 'pending_grading') return '当前没有待评分提交'
  if (filters.status === 'review_required') return '当前没有需复核的提交'
  if (filters.status === 'graded') return '当前没有已评分提交'
  if (filters.status === 'failed') return '当前没有失败的提交'
  return '暂无提交记录'
})

function currentQueryObject() {
  return cleanQuery({
    q: filters.q.trim(),
    course_id: filters.courseId,
    offering_id: filters.offeringId,
    kind: filters.kind !== 'all' ? filters.kind : '',
    status: filters.status !== 'pending' ? filters.status : '',
    review_kind: filters.reviewKind || '',
    entry_id: filters.entry ? filters.entry.id : '',
    entry_type: filters.entry?.entryType || '',
    sort: filters.sort !== 'submitted_desc' ? filters.sort : '',
    page: page.value > 1 ? page.value : '',
    from: originFrom.value === 'dashboard' ? 'dashboard' : '',
  })
}
const currentQuery = computed(() => currentQueryObject())
const currentPath = computed(() => buildPath(listPath.value, currentQuery.value))
const dashboardLink = computed(() => (
  isAdmin.value
    ? '/admin'
    : (filters.offeringId ? `/${area.value}?offering_id=${encodeURIComponent(filters.offeringId)}` : `/${area.value}`)
))
const experimentQueueLink = computed(() => ({
  path: `${rolePrefix(area.value)}/submissions`,
  query: { return_to: currentPath.value },
}))

let searchTimer = null
let suppressNextSearch = false
let mounted = false
let restoreScrollOnLoad = true
const requestGuard = createLatestRequestGuard()

function syncUrl() {
  try {
    Promise.resolve(router.replace({ path: listPath.value, query: currentQueryObject() })).catch(() => {})
  } catch { /* router may be unavailable in isolation */ }
}

async function load() {
  const token = requestGuard.begin()
  summaryLoaded.value = false
  loading.value = true
  loadError.value = false
  try {
    const params = {
      page: page.value,
      page_size: PAGE_SIZE,
      kind: filters.kind,
      status: filters.status,
      review_kind: filters.reviewKind || undefined,
      sort: filters.sort,
    }
    if (filters.q.trim()) params.q = filters.q.trim()
    if (filters.courseId) params.course_id = Number(filters.courseId)
    if (filters.offeringId) params.offering_id = Number(filters.offeringId)
    if (filters.entry) {
      params.entry_id = filters.entry.id
      if (filters.entry.entryType) params.entry_type = filters.entry.entryType
    }
    const res = await submissionsAPI.unified(params)
    if (!requestGuard.isLatest(token)) return
    items.value = Array.isArray(res.data?.items) ? res.data.items : []
    total.value = Number(res.data?.total || 0)
    Object.assign(summary, { total: 0, pending: 0, graded: 0, review: 0, failed: 0 }, res.data?.summary || {})
    summaryLoaded.value = res.data?.summary != null
    payloadReadonly.value = Boolean(res.data?.read_only ?? res.data?.readonly ?? false)
    if (restoreScrollOnLoad) {
      restoreScrollOnLoad = false
      await nextTick()
      restoreScroll(`unified:${currentPath.value}`)
    }
  } catch {
    if (!requestGuard.isLatest(token)) return
    loadError.value = true
    items.value = []
    app.showToast('加载统一提交列表失败', 'error')
  } finally {
    if (requestGuard.isLatest(token)) loading.value = false
  }
}

async function loadOptions() {
  try {
    const res = await submissionsAPI.options()
    filterOptions.courses = Array.isArray(res.data?.courses) ? res.data.courses : []
    filterOptions.entries = Array.isArray(res.data?.entries) ? res.data.entries : []
    filterOptions.offerings = Array.isArray(res.data?.offerings) ? res.data.offerings : []
    // 深链带入的课程与教学班不属于同一课程时，清掉不匹配的教学班并重新查询。
    if (mounted && isAdmin.value && filters.offeringId
        && !offeringWithinCourse(filters.offeringId, filters.courseId)) {
      filters.offeringId = ''
      reloadFromFirstPage()
    }
  } catch {
    app.showToast('加载筛选选项失败', 'error')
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

function onCourseChange() {
  if (isAdmin.value && !offeringWithinCourse(filters.offeringId, filters.courseId)) {
    filters.offeringId = ''
  }
  onFilterChange()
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
  if (!VALID_STATUSES.includes(status)) return
  const sameStatus = filters.status === status
  if (sameStatus && !(status === 'review_required' && filters.reviewKind)) return
  filters.status = status
  if (status !== 'review_required' || sameStatus) filters.reviewKind = ''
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
  filters.offeringId = ''
  filters.entry = null
  filters.kind = 'all'
  filters.status = 'pending'
  filters.reviewKind = ''
  filters.sort = 'submitted_desc'
  if (!suppressNextSearch) suppressNextSearch = false
  reloadFromFirstPage()
}
function showAllRecords() {
  setStatus('all')
}

function applyRouteQuery(query) {
  const parsed = parseQuery(query)
  if (filters.q !== parsed.q) {
    suppressNextSearch = true
    filters.q = parsed.q
  }
  filters.courseId = parsed.courseId
  filters.offeringId = parsed.offeringId
  filters.kind = parsed.kind
  filters.status = parsed.status
  filters.reviewKind = parsed.reviewKind
  filters.entry = parsed.entry
  filters.sort = parsed.sort
  if (isAdmin.value && !offeringWithinCourse(filters.offeringId, filters.courseId)) {
    filters.offeringId = ''
  }
  page.value = parsed.page
  originFrom.value = parsed.from
}

watch(() => route.query, (next) => {
  if (!mounted) return
  if (querySignature(next) === querySignature(currentQueryObject())) return
  applyRouteQuery(next)
  load()
})

const ADMIN_SHARED_DETAIL_RE = /^\/teacher\/((?:submissions|judge-submissions|ai-grading)\/\d+|exams\/\d+\/grades\/\d+)([?#].*)?$/

function resolveRowRoute(row) {
  const prefix = rolePrefix(area.value)
  const serverRoute = safeInternalPath(row?.route)
  if (serverRoute) {
    if (serverRoute.startsWith(`${prefix}/`)) return serverRoute
    if (isAdmin.value) {
      const matched = serverRoute.match(ADMIN_SHARED_DETAIL_RE)
      if (matched) return `/admin/${matched[1]}${matched[2] || ''}`
    }
  }
  if (row.kind === 'experiment') return `${prefix}/submissions/${row.id}`
  if (row.kind === 'assignment') return `${prefix}/judge-submissions/${row.id}`
  if (row.kind === 'exam') {
    const examId = row.exam_id ?? row.context_id ?? row.exam?.id
    return examId != null ? `${prefix}/exams/${examId}/grades/${row.id}` : ''
  }
  return ''
}

function openRow(row) {
  const target = resolveRowRoute(row)
  if (!target) {
    app.showToast('该记录缺少可访问的详情地址，请刷新列表后重试', 'error')
    return
  }
  rememberScroll(`unified:${currentPath.value}`)
  try {
    const parsed = new URL(target, 'http://dai.internal')
    const targetQuery = Object.fromEntries(new URLSearchParams(parsed.search))
    targetQuery.return_to = currentPath.value
    router.push({ path: parsed.pathname, query: targetQuery })
  } catch {
    router.push(target)
  }
}

function actionLabel(row) {
  if (isReadonly.value) return '查看'
  if (row.status === 'review_required' && row.review_kind === 'manual') return '人工评定'
  if (row.status === 'pending_grading') return '批改'
  if (row.status === 'review_required') return '复核'
  return '查看'
}

onMounted(() => {
  mounted = true
  if (!isAdmin.value) context.load()
  loadOptions()
  load()
})
onBeforeUnmount(() => {
  mounted = false
  window.clearTimeout(searchTimer)
  requestGuard.invalidate()
  rememberScroll(`unified:${currentPath.value}`)
})
</script>

<template>
  <AppLayout content-mode="list">
    <div class="ta-page submissions-page">
      <header class="ta-page-head">
        <div>
          <h1 class="ta-page-title">提交与评分</h1>
          <p class="ta-page-sub sm-context-line">
            <template v-if="headingContext.course || headingContext.className">
              <span>{{ headingContext.course || '当前教学班' }}</span>
              <span class="ta-sep">/</span>
              <span>{{ headingContext.className }}</span>
              <template v-if="headingContext.code"><span class="ta-sep">·</span><span>{{ headingContext.code }}</span></template>
            </template>
            <span v-else>{{ isAdmin ? '全平台 / 课程教学任务' : '统一查看实验、作业与考试提交' }}</span>
          </p>
        </div>
        <div class="ta-page-actions">
          <router-link v-if="originFrom === 'dashboard'" class="ta-btn ta-btn-ghost" :to="dashboardLink">{{ isAdmin ? '返回管理概览' : '返回工作台' }}</router-link>
          <router-link class="ta-btn ta-btn-ghost" :to="experimentQueueLink">实验提交</router-link>
        </div>
      </header>

      <section v-if="isReadonly" class="ta-alert is-warning" role="status">
        当前学期已关闭或教学班为只读：可以查看提交与评分，不能进入批改或修改成绩。
      </section>

      <nav class="ta-tabs sm-tabs" role="tablist" aria-label="提交状态">
        <button
          v-for="tab in tabs"
          :key="tab.key"
          type="button"
          role="tab"
          class="ta-tab"
          :class="{ 'is-active': filters.status === tab.key }"
          :aria-selected="filters.status === tab.key"
          @click="setStatus(tab.key)"
        >{{ tab.label }} <span class="sm-tab-count">{{ tab.count }}</span></button>
      </nav>
      <p v-if="filters.reviewKind === 'manual'" class="ta-help" role="status">
        当前仅看“作业待人工评定”：业务状态待复核，且没有被有效 AI 待复核记录覆盖的作业提交。
      </p>

      <section class="sm-filters" aria-label="提交筛选">
        <div class="sm-search">
          <AppIcon name="search" :size="16" />
          <input v-model="filters.q" type="search" class="sm-search-input" placeholder="学生、学号或任务" aria-label="搜索学生、学号或任务" />
          <button v-if="filters.q" type="button" class="sm-search-clear" aria-label="清空搜索" @click="filters.q = ''"><AppIcon name="close" :size="14" /></button>
        </div>
        <SubmissionFilterSelect v-model="filters.offeringId" aria-label="按教学班筛选" :options="offeringSelectOptions" width="190px" @change="onFilterChange" />
        <SubmissionFilterSelect v-model="filters.courseId" aria-label="按课程筛选" :options="courseSelectOptions" width="170px" @change="onCourseChange" />
        <SubmissionFilterSelect v-model="selectedKind" aria-label="按提交类型筛选" :options="kindSelectOptions" width="138px" @change="onFilterChange" />
        <SubmissionFilterSelect v-model="selectedEntry" aria-label="按任务筛选" :options="entrySelectOptions" width="190px" @change="onFilterChange" />
        <SubmissionFilterSelect v-model="filters.sort" aria-label="排序" :options="sortOptions" width="142px" @change="onFilterChange" />
        <button v-if="hasAnyFilter" type="button" class="ta-btn ta-btn-text sm-clear-btn" @click="clearFilters">清除筛选</button>
      </section>

      <section class="sm-table-panel" aria-label="统一提交记录">
        <div v-if="loading" class="sm-skeleton" aria-label="正在加载提交记录" aria-busy="true">
          <div v-for="row in 6" :key="row" class="sm-skeleton-row"><span></span><span></span><span></span><span></span><span></span><span></span></div>
        </div>

        <div v-else-if="loadError" class="sm-state" role="alert">
          <AppIcon name="warning" :size="24" />
          <h2>提交记录暂时无法加载</h2>
          <p>请检查网络连接后重试；当前筛选仍保留在地址栏中。</p>
          <button type="button" class="ta-btn ta-btn-ghost" @click="load">重新加载</button>
        </div>

        <div v-else-if="items.length === 0" class="sm-state">
          <AppIcon name="assignment" :size="24" />
          <h2>{{ emptyTitle }}</h2>
          <p>{{ hasNarrowFilters ? '调整筛选条件后再试试。' : (summary.total === 0 ? '学生提交后，记录会显示在这里。' : '可以切换其他状态查看，或查看全部记录。') }}</p>
          <div class="sm-state-actions">
            <button v-if="hasNarrowFilters" type="button" class="ta-btn ta-btn-ghost" @click="clearFilters">清除筛选</button>
            <button v-if="!hasNarrowFilters && filters.status !== 'all' && summary.total > 0" type="button" class="ta-btn ta-btn-ghost" @click="showAllRecords">查看全部记录</button>
          </div>
        </div>

        <template v-else>
          <div class="ta-table-wrap">
            <table class="ta-table sm-table unified-table">
              <thead>
                <tr>
                  <th scope="col">学生</th>
                  <th scope="col">来源</th>
                  <th scope="col">任务名称</th>
                  <th scope="col" class="sm-col-course">课程 / 班级</th>
                  <th scope="col" class="sm-col-attempt">次数</th>
                  <th scope="col">状态</th>
                  <th scope="col" class="is-numeric">分数</th>
                  <th scope="col" class="sm-col-time">最后提交</th>
                  <th scope="col" class="is-actions sm-col-actions">操作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="row in items" :key="row.kind + '-' + row.id" class="sm-click-row" @click="openRow(row)">
                  <td>
                    <span class="sm-cell-main">{{ row.student_name || '未命名学生' }}</span>
                    <div class="sm-cell-sub">{{ row.student_no || '—' }}</div>
                  </td>
                  <td class="sm-source-cell">
                    <span class="sm-kind">{{ kindMap[row.kind] || row.kind || '—' }}</span>
                    <div v-if="gradingSourceText(row)" class="sm-cell-sub sm-source-sub">{{ gradingSourceText(row) }}</div>
                  </td>
                  <td class="sm-task-cell">
                    <span class="sm-cell-main sm-wrap-text">{{ row.entry_title || '未命名任务' }}</span>
                    <div v-if="row.class_name || row.offering_name || row.course_title" class="sm-cell-sub sm-task-offering-inline">
                      {{ [row.class_name || row.offering_name, row.course_title].filter(Boolean).join(' · ') }}
                    </div>
                  </td>
                  <td class="sm-col-course">
                    <span class="sm-cell-main">{{ row.course_title || '—' }}</span>
                    <div v-if="row.class_name || row.offering_name || row.term_name" class="sm-cell-sub">
                      {{ [row.class_name || row.offering_name, row.term_name].filter(Boolean).join(' · ') }}
                    </div>
                  </td>
                  <td class="sm-nowrap sm-col-attempt">{{ attemptText(row) }}</td>
                  <td><span class="ta-badge" :class="statusInfo(row).tone">{{ statusInfo(row).label }}</span></td>
                  <td class="is-numeric score-cell">
                    <template v-if="row.score != null">{{ formatSubmissionScore(row.score) }}</template>
                    <template v-else-if="row.ai_score != null">AI {{ formatSubmissionScore(row.ai_score) }}</template>
                    <template v-else>—</template>
                  </td>
                  <td class="sm-nowrap sm-muted sm-col-time">{{ formatDateTime(row.submitted_at) }}</td>
                  <td class="is-actions sm-col-actions">
                    <button type="button" class="ta-link sm-row-action row-action" @click.stop="openRow(row)">{{ actionLabel(row) }}</button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <SubmissionPager
            :current-page="page"
            :total="total"
            :page-size="PAGE_SIZE"
            aria-label="提交记录分页"
            :summary-text="footerSummary"
            @change="goPage"
          />
        </template>
      </section>
    </div>
  </AppLayout>
</template>

<style scoped>
.submissions-page { display: flex; flex-direction: column; gap: 0; min-width: 0; }
.sm-context-line { margin-top: 10px; }
.sm-tabs { margin-top: 22px; }
.sm-tab-count { margin-left: 4px; font-variant-numeric: tabular-nums; }
.sm-filters { display: flex; flex-wrap: wrap; align-items: center; gap: 10px 12px; margin: 22px 0 18px; }
.sm-search {
  display: flex; align-items: center; gap: 8px; width: 250px; height: var(--ta-h-input, 40px); padding: 0 11px;
  border: 1px solid var(--ta-line-strong, #cfd5cf); border-radius: var(--ta-radius, 4px); background: #fff; color: #53615c;
}
.sm-search:focus-within { border-color: var(--ta-green, #136548); box-shadow: 0 0 0 3px rgb(19 101 72 / 10%); }
.sm-search-input,
.sm-search input[type="search"].sm-search-input {
  flex: 1;
  width: auto !important;
  min-width: 0;
  height: 100% !important;
  min-height: 0 !important;
  margin: 0 !important;
  padding: 0 !important;
  border: 0 !important;
  border-radius: 0 !important;
  outline: 0 !important;
  background: transparent !important;
  box-shadow: none !important;
  font-size: 13px;
  color: var(--ta-ink, #222a29);
}
.sm-search-clear { display: inline-grid; place-items: center; width: 26px; height: 26px; padding: 0; border: 0; border-radius: 4px; background: transparent; color: #66706c; }
.sm-search-clear:hover { background: #f0f2ed; color: var(--ta-green, #136548); }
.sm-clear-btn { min-height: 36px; font-size: 13px; }
.sm-table-panel { min-width: 0; }
.sm-table { min-width: 940px; }
.sm-table th { padding-inline: 13px; }
.sm-table td { padding: 10px 13px; height: 58px; }
.sm-click-row { cursor: pointer; }
.sm-cell-main { display: block; color: #222a29; font-weight: 500; }
.sm-cell-sub { margin-top: 2px; color: var(--ta-muted, #66706c); font-size: 12px; }
.sm-wrap-text { overflow-wrap: anywhere; }
.sm-kind { display: inline-flex; align-items: center; min-height: 24px; color: #3f4d48; white-space: nowrap; }
.sm-source-cell, .sm-source-sub { white-space: nowrap; }
.sm-nowrap { white-space: nowrap; }
.sm-muted { color: var(--ta-muted, #66706c); font-size: 13px; }
.sm-task-cell { min-width: 140px; }
.sm-task-offering-inline { display: none; }
.sm-row-action { font-size: 14px; min-height: 32px; padding: 0; }
.sm-skeleton { display: grid; gap: 1px; border-top: 1px solid var(--ta-line, #e1e4df); }
.sm-skeleton-row { display: grid; grid-template-columns: 1.1fr .7fr 1.4fr 1.2fr .6fr; gap: 24px; padding: 18px 14px; border-bottom: 1px solid var(--ta-line, #e1e4df); }
.sm-skeleton-row span { height: 14px; border-radius: 3px; background: linear-gradient(90deg, #eef0eb, #f6f7f4, #eef0eb); background-size: 200% 100%; animation: sm-shimmer 1.4s linear infinite; }
.sm-skeleton-row span:nth-child(5) { display: none; }
@keyframes sm-shimmer { to { background-position: -200% 0; } }
.sm-state { display: grid; place-items: center; gap: 9px; min-height: 300px; padding: 38px 18px; border-top: 1px solid var(--ta-line, #e1e4df); color: var(--ta-muted, #66706c); text-align: center; }
.sm-state h2 { margin: 4px 0 0; color: #202827; font: 600 21px/1.4 var(--ta-title-font, Georgia, "Noto Serif SC", SimSun, serif); }
.sm-state p { margin: 0; max-width: 520px; font-size: 13px; line-height: 1.7; }
.sm-state-actions { display: flex; flex-wrap: wrap; justify-content: center; gap: 10px; margin-top: 4px; }
@media (max-width: 1024px) {
  .sm-search { width: 100%; }
  .sm-filters :deep(.sm-select) { flex: 1 1 170px; }
  .sm-filters :deep(.sm-select-native) { min-width: 0; }
  .sm-table { min-width: 0; width: 100%; }
  .sm-col-course, .sm-col-attempt, .sm-col-time { display: none; }
  .sm-task-offering-inline { display: block; }
  .sm-col-actions { white-space: nowrap; }
}
@media (max-width: 640px) {
  .sm-filters { gap: 9px; }
  .sm-table { min-width: 560px; }
  .sm-col-actions { position: sticky; right: 0; background: var(--ta-white, #ffffff); box-shadow: -8px 0 12px -10px rgb(34 42 41 / 25%); }
  .sm-table thead .sm-col-actions { background: var(--ws-surface-subtle, #f6f6f2); z-index: 3; }
  .sm-state { min-height: 220px; }
  .sm-search { height: 44px; }
}
@media (prefers-reduced-motion: reduce) {
  .sm-skeleton-row span { animation: none; }
}
</style>
