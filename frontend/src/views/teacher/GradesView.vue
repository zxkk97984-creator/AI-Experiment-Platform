<script setup>
// E06 / E07 / E09 单场成绩：统一口径统计（可空/可计算原因）、服务端筛选分页、讲评抽屉与受控强交确认。
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import TeacherDialog from '../../components/teacher/ui/TeacherDialog.vue'
import TeacherDrawer from '../../components/teacher/ui/TeacherDrawer.vue'
import ExamPagination from '../../components/teacher/exam/ExamPagination.vue'
import { examsAPI } from '../../api/exams.js'
import { useAppStore } from '../../stores/app.js'
import { areaPathForRole } from '../../router/roleHome.js'
import { parseApiDateTime } from '../../utils/format.js'
import { createLatestRequestGuard } from '../../utils/latestRequest.js'
import { useServerClock } from '../../composables/useServerClock.js'
import { useExamSearch } from '../../components/teacher/exam/useExamSearch.js'
import {
  GRADE_FILTER_OPTIONS, distributionHasSamples, formatExamFull, formatExamTime, formatMetric,
  formatScore, gradeStatusDisplay, gradeStatusLabel, normalizeGradeStatusFilter, normalizeGradeSummary,
  reviewBlockedReason, reviewPolicySummary,
} from '../../components/teacher/exam/examMeta.js'
import '../../components/teacher/exam/examA01.css'

const route = useRoute()
const router = useRouter()
const app = useAppStore()
const examId = route.params.id
const isAdmin = computed(() => String(route.path || '').startsWith('/admin'))
const area = suffix => areaPathForRole(isAdmin.value ? 'admin' : 'teacher', suffix)
const initialQuery = route.query || {}

const DEFAULT_SUMMARY = {
  expected_count: 0, submitted_count: 0, graded_count: 0, average_score: null, average_percentage: null,
  classified_count: 0, unclassified_count: 0, pass_count: 0, highest_score: null, pass_rate: null, excellent_rate: null,
}
const SCORE_KEYS = new Set(['all', 'excellent', 'good', 'pass', 'fail'])
const SORT_OPTIONS = [
  { value: 'score-desc', label: '成绩由高到低' },
  { value: 'score-asc', label: '成绩由低到高' },
  { value: 'time', label: '最近交卷优先' },
  { value: 'name', label: '按学生姓名' },
]
const SORT_KEYS = new Set(SORT_OPTIONS.map(option => option.value))
const STATUS_KEYS = new Set(GRADE_FILTER_OPTIONS.map(option => option.value).concat(['unentered', 'entered']))
const PAGE_SIZES = [10, 20, 50]
const initialStatusRaw = normalizeGradeStatusFilter(initialQuery.status)
const initialScore = SCORE_KEYS.has(initialQuery.score) ? initialQuery.score : 'all'
const initialSort = SORT_KEYS.has(initialQuery.sort) ? initialQuery.sort : 'score-desc'
const initialPageSize = Number.parseInt(initialQuery.size ?? initialQuery.page_size, 10)

const grades = ref([])
const exam = ref({})
const payloadReadonly = ref(false)
const summary = ref({ ...DEFAULT_SUMMARY })
const distribution = ref([])
const loading = ref(true)
const loadError = ref(false)
const gradeRequests = createLatestRequestGuard()
let disposed = false
const statusFilter = ref(STATUS_KEYS.has(initialStatusRaw) ? initialStatusRaw : 'all')
const scoreFilter = ref(initialScore)
const sortOrder = ref(initialSort)
const page = ref(Math.max(1, Number.parseInt(initialQuery.page, 10) || 1))
const pageSize = ref(PAGE_SIZES.includes(initialPageSize) ? initialPageSize : 10)
const total = ref(0)
const actionDialog = ref(null)
const actionBusy = ref(false)
const actionError = ref('')
const exportBusy = ref(false)
const extensionMinutes = ref(10)
const policyOpen = ref(false)
const policyBusy = ref(false)
const policyError = ref('')

const search = useExamSearch({
  initial: typeof initialQuery.q === 'string' ? initialQuery.q : '',
  delay: 250,
  onSearch() {
    page.value = 1
    syncUrl()
    load()
  },
})

const { nowMs, calibrate } = useServerClock(() => load({ background: true }))

const filteredGrades = computed(() => grades.value)
const pageCount = computed(() => Math.max(1, Math.ceil(total.value / pageSize.value)))
const pagedGrades = computed(() => grades.value)
const normalizedSummary = computed(() => normalizeGradeSummary(summary.value, exam.value))
const counts = computed(() => normalizedSummary.value.counts)
const hasFilter = computed(() => statusFilter.value !== 'all' || scoreFilter.value !== 'all' || Boolean(search.applied.value))
const canControl = computed(() => !payloadReadonly.value && !exam.value?.read_only && !exam.value?.readonly && !exam.value?.is_readonly)
const validSamples = computed(() => normalizedSummary.value.calculable)
const distributionRows = computed(() => (distribution.value || []).filter(item => !String(item?.label || '').includes('满分未知') && !String(item?.label || '').includes('缺满分')))
const hasScoreDistribution = computed(() => distributionHasSamples(distributionRows.value))
const maxDistribution = computed(() => Math.max(1, ...distributionRows.value.map(item => Number(item.count) || 0)))
const missingDistribution = computed(() => {
  const row = (distribution.value || []).find(item => String(item?.label || '').includes('满分未知') || String(item?.label || '').includes('缺满分'))
  return Number(row?.count || 0) || normalizedSummary.value.missingBaseline
})
const donutStyle = computed(() => {
  const rate = normalizedSummary.value.passRate ?? 0
  return { background: `conic-gradient(var(--ta-green) 0 ${rate}%, var(--ta-danger) ${rate}% 100%)` }
})
const statusTabs = computed(() => {
  const ready = !loading.value && !loadError.value
  const c = counts.value
  const tabs = [
    { key: 'all', label: '全部', count: ready ? (c.totalPeople ?? total.value) : null },
    { key: 'not_entered', label: '未入场', count: ready ? c.notEntered : null },
    { key: 'in_progress', label: '作答中', count: ready ? c.inProgress : null },
    { key: 'submitted_total', label: '已交卷', count: ready ? c.submittedTotal : null },
    { key: 'review_required', label: '待复核', count: ready ? c.reviewRequired : null },
  ]
  if (ready && (c.outOfRoster || 0) > 0) tabs.push({ key: 'out_of_roster', label: '名单外', count: c.outOfRoster })
  return tabs
})
function isTabActive(key) {
  const current = statusFilter.value
  if (key === 'all') return current === 'all'
  if (key === 'not_entered') return ['not_entered', 'scheduled', 'ready'].includes(current)
  if (key === 'in_progress') return current === 'in_progress'
  if (key === 'submitted_total') return ['submitted_total', 'submitted', 'grading', 'graded'].includes(current)
  if (key === 'review_required') return current === 'review_required'
  return current === key
}
const statItems = computed(() => {
  const n = normalizedSummary.value
  return [
    { key: 'expected', label: '应考', value: n.counts.expected ?? '—', filter: null },
    { key: 'submitted', label: '已交卷', value: n.counts.submittedTotal ?? '—', filter: 'submitted_total' },
    { key: 'graded', label: '已评分', value: n.counts.graded ?? '—', filter: 'graded' },
    { key: 'average', label: '百分制均分', value: formatMetric(n.averagePercentage), filter: null },
    { key: 'pass', label: '及格率', value: formatMetric(n.passRate, { suffix: '%' }), filter: null },
  ]
})
const sampleText = computed(() => {
  const n = normalizedSummary.value
  const parts = [`有效样本 ${n.validCount} 人`]
  const totalScore = Number(exam.value?.total_score)
  if (Number.isFinite(totalScore) && totalScore > 0) parts.push(`满分 ${formatScore(totalScore)} 分`)
  return parts.join('，')
})
const reviewPolicy = computed(() => reviewPolicySummary(exam.value))
const reviewReleased = computed(() => Boolean(exam.value?.review_released_at))
const currentServerMs = computed(() => {
  if (nowMs.value) return nowMs.value
  const raw = exam.value?.server_now || exam.value?.as_of
  if (raw) return parseApiDateTime(raw).getTime()
  return Date.now()
})
const reviewBlock = computed(() => reviewBlockedReason({
  exam: exam.value,
  counts: { inProgress: counts.value.inProgress },
  now: currentServerMs.value,
}))
const canReleaseReview = computed(() => Boolean(canControl.value && !loading.value && !loadError.value && !reviewReleased.value && !reviewBlock.value))
const policyPreview = computed(() => {
  const lines = []
  if (exam.value?.show_score_after_grading) {
    lines.push(reviewReleased.value || counts.value.graded > 0 ? '成绩：按「评分后公开」策略可见。' : '成绩：评分完成后按策略可见。')
  } else {
    lines.push('成绩：暂未开放，请等待教师通知。')
  }
  if (reviewReleased.value) {
    if (exam.value?.show_answers_after_review) lines.push('题目与答案：已公开题目与标准答案。')
    else if (exam.value?.show_questions_after_review) lines.push('题目：已公开题目；标准答案仍隐藏。')
    else lines.push('题目与答案：讲评已发布，但公开策略为暂不公开。')
  } else {
    lines.push('题目与答案：讲评尚未发布，暂不可见。')
  }
  return lines
})
const policyPreviewHeadline = computed(() => {
  if (reviewReleased.value) return '讲评已发布'
  if ((counts.value.inProgress ?? 0) > 0) return '考试进行中'
  return '考试已完成'
})

function linkQuery(extra = {}) {
  const query = { ...(extra || {}) }
  if (route.query?.offering_id) query.offering_id = String(route.query.offering_id)
  if (route.query?.from) query.from = route.query.from
  return query
}
function navigate(path, extra = {}) {
  const query = linkQuery(extra)
  return router.push(Object.keys(query).length ? { path, query } : path)
}
function goExams() {
  navigate(area('/exams'))
}
function goEdit() {
  navigate(area(`/exams/${examId}/edit`))
}
function goDashboard() {
  if (isAdmin.value) {
    router.push('/admin')
    return
  }
  const query = route.query?.offering_id ? { offering_id: String(route.query.offering_id) } : {}
  router.push(Object.keys(query).length ? { path: '/teacher', query } : '/teacher')
}
function viewDetail(item) {
  if (!item?.submission_id) return
  navigate(area(`/exams/${examId}/grades/${item.submission_id}`))
}

function buildUrlQuery() {
  const base = { ...(route.query || {}) }
  for (const key of ['status', 'score', 'sort', 'q', 'page', 'size', 'page_size']) delete base[key]
  const query = { ...base }
  if (statusFilter.value !== 'all') query.status = statusFilter.value
  if (scoreFilter.value !== 'all') query.score = scoreFilter.value
  if (sortOrder.value !== 'score-desc') query.sort = sortOrder.value
  if (search.applied.value) query.q = search.applied.value
  if (page.value > 1) query.page = String(page.value)
  if (pageSize.value !== 10) query.size = String(pageSize.value)
  return query
}
function syncUrl() {
  if (typeof router.replace !== 'function') return
  try {
    const result = router.replace({ path: route.path || area(`/exams/${examId}/grades`), query: buildUrlQuery() })
    if (result?.catch) result.catch(() => {})
  } catch { /* optional */ }
}

function applyGradeData(data) {
  grades.value = data.items || []
  total.value = Number(data.total ?? grades.value.length)
  exam.value = data.exam || {}
  payloadReadonly.value = Boolean(
    data.read_only ?? data.readonly ?? data.is_readonly
    ?? data.exam?.read_only ?? data.exam?.readonly ?? data.exam?.is_readonly ?? false,
  )
  summary.value = { ...DEFAULT_SUMMARY, ...(data.summary || {}) }
  distribution.value = data.distribution || []
}
function gradeQuery(overrides = {}) {
  const params = {
    page: overrides.page ?? page.value,
    page_size: overrides.page_size ?? pageSize.value,
    sort: sortOrder.value.replace('-', '_'),
  }
  if (overrides.ignoreFilters) return params
  if (search.applied.value) params.q = search.applied.value
  if (statusFilter.value !== 'all') params.status = statusFilter.value
  if (scoreFilter.value !== 'all') params.score = scoreFilter.value
  return params
}
async function load({ background = false } = {}) {
  if (disposed || (background && loading.value)) return
  const token = gradeRequests.begin()
  if (!background) loading.value = true
  try {
    const res = await examsAPI.getGrades(examId, gradeQuery())
    if (!gradeRequests.isLatest(token) || disposed) return
    loadError.value = false
    applyGradeData(res.data || {})
    calibrate(res.data?.exam?.server_now)
    if (!grades.value.length && page.value > 1 && total.value > 0) {
      const lastPage = Math.max(1, Math.ceil(total.value / pageSize.value))
      if (page.value > lastPage) {
        page.value = lastPage
        syncUrl()
        await load()
      }
    }
  } catch {
    if (background || !gradeRequests.isLatest(token) || disposed) return
    grades.value = []
    total.value = 0
    loadError.value = true
  } finally {
    if (gradeRequests.isLatest(token)) loading.value = false
  }
}
function applyFilters() {
  page.value = 1
  syncUrl()
  load()
}
function setStatus(key) {
  if (statusFilter.value === key) return
  statusFilter.value = key
  page.value = 1
  syncUrl()
  load()
}
function clearFilters() {
  statusFilter.value = 'all'
  scoreFilter.value = 'all'
  sortOrder.value = 'score-desc'
  search.reset('')
  page.value = 1
  syncUrl()
  load()
}
function clearSearch() {
  const hadApplied = Boolean(search.applied.value)
  search.clear()
  if (!hadApplied) applyFilters()
}
function changePage(nextPage) {
  if (nextPage < 1 || nextPage > pageCount.value || nextPage === page.value) return
  page.value = nextPage
  syncUrl()
  load()
}
function changePageSize(nextSize) {
  if (!PAGE_SIZES.includes(nextSize) || nextSize === pageSize.value) return
  pageSize.value = nextSize
  page.value = 1
  syncUrl()
  load()
}
function remainingTime(item) {
  if (!['in_progress', 'started'].includes(item.status) || !item.expires_at || !nowMs.value) return '—'
  const totalMs = Math.max(0, Math.ceil((parseApiDateTime(item.expires_at).getTime() - nowMs.value) / 1000))
  return `${Math.floor(totalMs / 60)}:${String(totalMs % 60).padStart(2, '0')}`
}
function originalScoreText(item) {
  if (item.score == null) return '—'
  const rawFrozen = item.frozen_total_score ?? item.max_score
  const frozenMax = Number(rawFrozen)
  if (rawFrozen != null && Number.isFinite(frozenMax) && frozenMax > 0) {
    return `${formatScore(item.score)} / ${formatScore(frozenMax)}`
  }
  const hasSnapshotMetadata = item.points_snapshot_complete === false
    || Object.prototype.hasOwnProperty.call(item, 'frozen_total_score')
    || Object.prototype.hasOwnProperty.call(item, 'max_score')
  if (hasSnapshotMetadata) return formatScore(item.score)
  const totalScore = Number(exam.value?.total_score)
  return Number.isFinite(totalScore) && totalScore > 0 ? `${formatScore(item.score)} / ${formatScore(totalScore)}` : formatScore(item.score)
}
function percentageText(item) {
  const status = item.submission_status ?? item.status
  if (status && status !== 'graded') return '—'
  if (item.score == null) return '—'
  const direct = item.percentage ?? item.percent
  if (direct != null && Number.isFinite(Number(direct))) return formatScore(Number(direct))
  const rawMax = item.frozen_total_score ?? item.max_score
  const maxScore = Number(rawMax)
  if (rawMax != null && Number.isFinite(maxScore) && maxScore > 0) {
    return formatScore(Number((Number(item.score) * 100 / maxScore).toFixed(2)))
  }
  return '—'
}
function canViewDetail(item) {
  return Boolean(item?.submission_id) && !['in_progress', 'started', 'missed', 'absent'].includes(item.status)
}
function openAction(kind, item) {
  if (!canControl.value || actionBusy.value) return
  actionError.value = ''
  if (kind === 'extend') extensionMinutes.value = 10
  actionDialog.value = { kind, item, openedAt: new Date().toISOString() }
}
function closeActionDialog() {
  if (actionBusy.value) return
  actionDialog.value = null
  actionError.value = ''
}
function errorMessage(error, fallback) {
  return error?.response?.data?.detail?.message || error?.message || fallback
}
async function freshForceTarget(item) {
  const queryText = String(item.student_number || item.student_name || '').trim()
  const matchRow = (rows) => (rows || []).find(
    row => row.student_id === item.student_id || (item.submission_id != null && row.submission_id === item.submission_id),
  )
  const res = await examsAPI.getGrades(examId, {
    page: 1,
    page_size: 100,
    status: 'in_progress',
    ...(queryText ? { q: queryText } : {}),
  })
  let fresh = matchRow(res?.data?.items)
  if (!fresh) {
    const fallbackRes = await examsAPI.getGrades(examId, {
      page: 1,
      page_size: 100,
      ...(queryText ? { q: queryText } : {}),
    })
    fresh = matchRow(fallbackRes?.data?.items)
  }
  if (!fresh) throw new Error('未找到该考生的最新状态，可能名单已变化。未执行强制交卷，请刷新列表后重试。')
  if (!['in_progress', 'started'].includes(fresh.status) || fresh.submission_id !== item.submission_id) {
    throw new Error(`该考生当前状态为「${gradeStatusLabel(fresh.status)}」，已不在作答中。未执行强制交卷。`)
  }
  return fresh
}
async function confirmForce() {
  const current = actionDialog.value
  if (!current || current.kind !== 'force' || actionBusy.value) return
  actionBusy.value = true
  actionError.value = ''
  try {
    // E07：提交前重读该生最新状态，只有仍为同一场作答中的 submission 才允许强制交卷。
    const fresh = await freshForceTarget(current.item)
    if (disposed) return
    await examsAPI.forceSubmit(examId, fresh.submission_id ?? current.item.submission_id)
    app.showToast(`已强制提交 ${current.item.student_name} 的试卷`, 'success')
    actionDialog.value = null
    await load()
  } catch (error) {
    actionError.value = errorMessage(error, '强制交卷失败，请核对最新状态后重试。')
  } finally {
    actionBusy.value = false
  }
}
async function confirmExtend() {
  const current = actionDialog.value
  if (!current || current.kind !== 'extend' || actionBusy.value) return
  const minutes = Number(extensionMinutes.value)
  if (!Number.isInteger(minutes) || minutes < 1 || minutes > 180) {
    actionError.value = '延长分钟数需为 1–180 的整数。'
    return
  }
  actionBusy.value = true
  actionError.value = ''
  try {
    await examsAPI.extendSubmission(examId, current.item.submission_id, minutes)
    app.showToast(`已为 ${current.item.student_name} 延长 ${minutes} 分钟`, 'success')
    actionDialog.value = null
    await load()
  } catch (error) {
    actionError.value = errorMessage(error, '延长考试时间失败，请重试。')
  } finally {
    actionBusy.value = false
  }
}

function openPolicy() {
  policyError.value = ''
  policyOpen.value = true
}
function closePolicy() {
  if (policyBusy.value) return
  policyOpen.value = false
  policyError.value = ''
}
async function publishReview() {
  if (policyBusy.value || !canReleaseReview.value) return
  policyBusy.value = true
  policyError.value = ''
  try {
    await examsAPI.releaseReview(examId)
    if (disposed) return
    app.showToast('讲评已发布，学生将按当前公开策略看到相应内容', 'success')
    policyOpen.value = false
    await load()
  } catch (error) {
    policyError.value = errorMessage(error, '发布讲评失败，请核对当前考试状态后重试。')
  } finally {
    policyBusy.value = false
  }
}

async function exportGrades() {
  if (loading.value || exportBusy.value || !grades.value.length) return
  exportBusy.value = true
  // 固定点击时的考试和筛选条件，避免后续页混入新搜索结果。
  const targetExamId = examId
  const params = gradeQuery({ page: 1, page_size: 100 })
  try {
    const first = await examsAPI.getGrades(targetExamId, params)
    if (disposed) return
    const data = first.data || {}
    const allItems = [...(data.items || [])]
    const exportTotal = Number(data.total ?? allItems.length)
    const pages = Math.ceil(exportTotal / params.page_size)
    const changed = () => app.showToast('导出期间成绩列表发生变化，请重新导出', 'error')
    for (let index = 2; index <= pages; index += 1) {
      const response = await examsAPI.getGrades(targetExamId, { ...params, page: index })
      if (disposed) return
      if (Number(response.data.total) !== exportTotal) return changed()
      allItems.push(...(response.data.items || []))
    }
    // 评分进度变化时，分页排序可能漂移；不交付漏行或重复学生的成绩单。
    const students = new Set(allItems.map(item => item.student_id ?? item.id))
    if (allItems.length !== exportTotal || students.size !== exportTotal) return changed()
    const rows = [['学生姓名', '学号', '状态', '得分', '百分制', '提交时间'], ...allItems.map(item => [
      item.student_name,
      item.student_number,
      gradeStatusLabel(item.status),
      item.score ?? '',
      percentageText(item) === '—' ? '' : percentageText(item),
      formatExamFull(item.submitted_at),
    ])]
    const csv = `\ufeff${rows.map(row => row.map(cell => `"${String(cell ?? '').replaceAll('"', '""')}"`).join(',')).join('\n')}`
    const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }))
    const link = document.createElement('a')
    link.href = url
    link.download = `${exam.value.title || '考试'}-成绩.csv`
    link.click()
    URL.revokeObjectURL(url)
  } catch {
    if (!disposed) app.showToast('导出成绩失败', 'error')
  } finally {
    exportBusy.value = false
  }
}

onMounted(() => {
  load()
  if (initialQuery.policy === '1' || initialQuery.policy === 1) policyOpen.value = true
})
onBeforeUnmount(() => {
  disposed = true
  gradeRequests.invalidate()
  search.cancel()
})
</script>

<template>
  <AppLayout content-mode="list" hide-sidebar>
    <section class="exam-a01 grades-page">
      <header class="grades-head">
        <div class="grades-head-copy">
          <div class="grades-back-row">
            <button type="button" class="exam-back" @click="goExams"><AppIcon name="back" :size="16" />考试管理</button>
            <button v-if="route.query?.from === 'dashboard'" type="button" class="ta-link" @click="goDashboard">{{ isAdmin ? '返回管理概览' : '返回工作台' }}</button>
          </div>
          <h1>{{ exam.title || '考试成绩' }} · 成绩</h1>
          <div class="exam-crumbs">
            <template v-if="exam.course_title"><span>{{ exam.course_title }}</span><span class="exam-crumb-sep">/</span></template>
            <span>{{ isAdmin ? '管理员视图' : '本场成绩与讲评' }}</span>
            <template v-if="exam.timing_mode"><span class="exam-crumb-sep">/</span><span>{{ exam.timing_mode === 'per_student' ? '入场计时' : '统一收卷' }}</span></template>
          </div>
        </div>
        <div class="ta-page-actions">
          <button type="button" class="ta-btn ta-btn-ghost policy-button" @click="openPolicy">讲评与公开</button>
          <button type="button" class="ta-btn ta-btn-primary export-button" :disabled="loading || !grades.length || exportBusy" @click="exportGrades">
            <AppIcon name="download" :size="16" />{{ exportBusy ? '导出中…' : '导出成绩' }}
          </button>
        </div>
      </header>

      <section v-if="!loading && !loadError" class="grade-stats" aria-label="考试进度与成绩统计">
        <template v-for="item in statItems" :key="item.key">
          <button
            v-if="item.filter"
            type="button"
            class="stat-item stat-button"
            :class="{ 'is-active': isTabActive(item.filter) }"
            :aria-label="`${item.label} ${item.value}，筛选该状态`"
            @click="setStatus(item.filter)"
          >
            <span>{{ item.label }}</span><strong>{{ item.value }}</strong>
          </button>
          <span v-else class="stat-item"><span>{{ item.label }}</span><strong>{{ item.value }}</strong></span>
        </template>
        <span class="stat-sample">{{ sampleText }}</span>
      </section>
      <p v-if="!loading && !loadError && !validSamples" class="ta-alert is-warning stat-reason" role="status" data-testid="stat-not-calculable">
        <strong>暂不可统计：</strong>{{ normalizedSummary.reasonText }}
        <template v-if="normalizedSummary.averageScore != null"> 已评分原始均分 {{ formatMetric(normalizedSummary.averageScore) }} 分，仅供参考。</template>
      </p>
      <p v-else-if="!loading && !loadError && normalizedSummary.warningText" class="ta-help stat-warning" role="status">{{ normalizedSummary.warningText }}</p>
      <p v-if="!loading && !loadError && normalizedSummary.missingBaseline > 0 && validSamples" class="ta-help stat-warning">
        及格 {{ normalizedSummary.passCount }}/{{ normalizedSummary.validCount }}，另 {{ normalizedSummary.missingBaseline }} 份缺满分，未计入统计。
      </p>

      <div class="exam-tabs grade-tabs" role="tablist" aria-label="按成绩状态筛选">
        <button
          v-for="item in statusTabs"
          :key="item.key"
          type="button"
          role="tab"
          class="exam-tab"
          :class="{ 'is-active': isTabActive(item.key) }"
          :aria-selected="isTabActive(item.key)"
          :data-status-tab="item.key"
          @click="setStatus(item.key)"
        >{{ item.label }} <span class="exam-tab-count">{{ item.count ?? '—' }}</span></button>
      </div>

      <div class="grade-toolbar">
        <select v-model="statusFilter" class="exam-filter-select status-detail" aria-label="状态筛选" @change="applyFilters">
          <option v-for="option in GRADE_FILTER_OPTIONS" :key="option.value" :value="option.value">{{ option.label }}</option>
        </select>
        <select v-model="scoreFilter" class="exam-filter-select score-filter" aria-label="百分制分段" @change="applyFilters">
          <option value="all">全部分段</option>
          <option value="excellent">优秀段 90–100</option>
          <option value="good">良好段 80–89</option>
          <option value="pass">及格段 60–79</option>
          <option value="fail">不及格段 0–59</option>
        </select>
        <select v-model="sortOrder" class="exam-filter-select sort-filter" aria-label="排序" @change="applyFilters">
          <option v-for="option in SORT_OPTIONS" :key="option.value" :value="option.value">{{ option.label }}</option>
        </select>
        <label class="exam-search grade-search">
          <AppIcon name="search" :size="17" />
          <input
            :value="search.text.value"
            type="search"
            placeholder="姓名或学号"
            aria-label="搜索学生姓名或学号"
            autocomplete="off"
            @input="search.onInput"
            @compositionstart="search.onCompositionStart"
            @compositionend="search.onCompositionEnd"
            @keydown="search.onKeydown"
          />
          <button v-if="search.text.value" type="button" class="exam-search-clear" aria-label="清空搜索" @click="clearSearch"><AppIcon name="close" :size="14" /></button>
        </label>
      </div>

      <section class="exam-panel grade-panel">
        <div v-if="loading" class="exam-skeleton grad-do-skeleton" aria-label="正在加载成绩"><span v-for="i in 6" :key="i"></span></div>
        <div v-else-if="loadError" class="exam-empty" role="alert">
          <AppIcon name="warning" :size="28" />
          <strong>成绩加载失败</strong>
          <p>当前筛选未生效，请重试。</p>
          <button type="button" class="ta-btn" @click="load()">重试</button>
        </div>
        <template v-else>
          <div v-if="!filteredGrades.length" class="exam-empty">
            <AppIcon name="chart" :size="30" />
            <strong>暂无符合条件的考生</strong>
            <p>{{ hasFilter ? '调整筛选或搜索条件后再试。' : '发布并设置考生范围后，这里会显示完整名单。' }}</p>
            <button v-if="hasFilter" type="button" class="ta-btn" @click="clearFilters">清空筛选</button>
          </div>
          <div v-else class="exam-table-scroll">
            <table class="exam-table grade-table">
              <thead>
                <tr><th>学生 / 学号</th><th>状态</th><th>最后保存</th><th>交卷时间</th><th>原始成绩</th><th>百分制</th><th class="is-actions">操作</th></tr>
              </thead>
              <tbody>
                <tr v-for="item in pagedGrades" :key="item.id" :data-student-id="item.student_id">
                  <td>
                    <span class="student-cell">
                      <strong class="exam-cell-title">{{ item.student_name }}</strong>
                      <span class="exam-cell-sub">{{ item.student_number }}</span>
                    </span>
                    <span v-if="item.out_of_roster" class="ta-badge is-warn outside-badge">名单外</span>
                  </td>
                  <td>
                    <span class="ta-badge" :class="gradeStatusDisplay(item.status).tone">{{ gradeStatusDisplay(item.status).label }}</span>
                    <span v-if="gradeStatusDisplay(item.status).hint" class="exam-cell-sub">{{ gradeStatusDisplay(item.status).hint }}</span>
                  </td>
                  <td class="is-numeric">
                    <template v-if="item.last_saved_at">{{ formatExamTime(item.last_saved_at, { seconds: true }) }}</template>
                    <span v-else class="ta-muted">—</span>
                    <span v-if="['in_progress', 'started'].includes(item.status)" class="exam-cell-sub countdown">剩余 {{ remainingTime(item) }}</span>
                  </td>
                  <td class="is-numeric"><template v-if="item.submitted_at">{{ formatExamTime(item.submitted_at, { seconds: true }) }}</template><span v-else class="ta-muted">—</span></td>
                  <td class="is-numeric">{{ originalScoreText(item) }}</td>
                  <td class="is-numeric">{{ percentageText(item) }}</td>
                  <td class="is-actions">
                    <span class="row-actions">
                      <template v-if="['in_progress', 'started'].includes(item.status) && canControl">
                        <button type="button" class="exam-row-action extend-action" @click="openAction('extend', item)">延时</button>
                        <button type="button" class="exam-row-action force-action" @click="openAction('force', item)">强制交卷</button>
                      </template>
                      <button v-else-if="canViewDetail(item)" type="button" class="exam-row-action detail-action" @click="viewDetail(item)">查看答卷</button>
                      <span v-else class="muted-action">{{ item.status === 'missed' || item.status === 'absent' ? '缺考' : ['in_progress', 'started'].includes(item.status) ? '只读' : '未交卷' }}</span>
                    </span>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <div v-if="filteredGrades.length" class="grade-foot">
            <ExamPagination
              class="pagination-bar"
              :page="page"
              :page-count="pageCount"
              :total="total"
              :page-size="pageSize"
              unit-suffix="条"
              aria-label="成绩列表分页"
              @change="changePage"
              @update:page-size="changePageSize"
            />
          </div>
        </template>
      </section>

      <details class="grade-analysis">
        <summary>查看分数分布与考试表现</summary>
        <section class="charts-grid">
          <article class="chart-card">
            <h2>分数分布（百分制）</h2>
            <div v-if="hasScoreDistribution" class="bar-chart">
              <div v-for="item in distributionRows" :key="item.label" class="bar-column">
                <span class="bar-count">{{ item.count }}</span>
                <span class="bar" :style="{ height: `${Math.max(6, (Number(item.count) || 0) / maxDistribution * 100)}%` }"></span>
                <small>{{ item.label }}</small>
              </div>
            </div>
            <div v-else class="chart-empty">{{ validSamples ? '暂无分数分布数据' : normalizedSummary.reasonText }}</div>
            <p v-if="missingDistribution > 0" class="ta-help chart-note">另有 {{ missingDistribution }} 份答卷缺少评分满分基线，未计入分布。</p>
          </article>
          <article class="chart-card performance-card">
            <h2>考试表现</h2>
            <template v-if="validSamples && normalizedSummary.passRate != null">
              <div class="performance-body">
                <div class="donut" :style="donutStyle" role="img" :aria-label="`及格率 ${formatMetric(normalizedSummary.passRate, { suffix: '%' })}`">
                  <span><strong>{{ formatMetric(normalizedSummary.passRate, { suffix: '%' }) }}</strong><small>及格率</small></span>
                </div>
                <div class="performance-stats">
                  <span><small>及格率（≥60%）</small><strong>{{ formatMetric(normalizedSummary.passRate, { suffix: '%' }) }}</strong></span>
                  <span><small>优秀率（≥90%）</small><strong>{{ formatMetric(normalizedSummary.excellentRate, { suffix: '%' }) }}</strong></span>
                  <p>及格 {{ normalizedSummary.passCount }}/{{ normalizedSummary.validCount }} 人 · 未及格 {{ normalizedSummary.failCount }} 人<span v-if="normalizedSummary.missingBaseline > 0"> · 另 {{ normalizedSummary.missingBaseline }} 份缺满分</span></p>
                </div>
              </div>
            </template>
            <div v-else class="chart-empty performance-empty" data-testid="performance-not-calculable">
              <strong>暂不可统计</strong>
              <p>{{ normalizedSummary.reasonText }}</p>
            </div>
          </article>
        </section>
      </details>
    </section>

    <!-- E07：强制交卷确认（单层 TeacherDialog，默认焦点取消，提交前重读最新状态） -->
    <TeacherDialog
      :model-value="actionDialog?.kind === 'force'"
      :title="actionDialog?.kind === 'force' ? `强制收取${actionDialog.item.student_name || '该考生'}的试卷？` : '强制交卷'"
      size="confirm"
      :busy="actionBusy"
      :close-on-backdrop="false"
      @update:model-value="value => { if (!value) closeActionDialog() }"
    >
      <div v-if="actionDialog?.kind === 'force'" class="exam-a01 force-dialog">
        <p class="force-session">{{ exam.title || '本场考试' }}<span class="ta-muted"> / {{ isAdmin ? '本场考试' : '当前教学班' }}</span></p>
        <dl class="force-list">
          <div><dt>学生</dt><dd>{{ actionDialog.item.student_name }}</dd></div>
          <div><dt>学号</dt><dd>{{ actionDialog.item.student_number || '—' }}</dd></div>
          <div><dt>当前状态</dt><dd>作答中</dd></div>
          <div><dt>最后同步</dt><dd>{{ actionDialog.item.last_saved_at ? `${formatExamTime(actionDialog.item.last_saved_at, { seconds: true })}（服务器最后保存）` : '尚无保存记录' }}</dd></div>
        </dl>
        <div class="ta-alert is-danger force-warning">
          系统将按服务器最后保存的答案交卷。学生将无法继续作答，设备上尚未同步的内容可能丢失。此操作不可撤销。
        </div>
        <p v-if="actionError" class="ta-error force-error" role="alert">{{ actionError }}</p>
      </div>
      <template #footer>
        <div class="exam-a01 overlay-actions">
          <button type="button" class="ta-btn ta-btn-ghost" data-cancel :disabled="actionBusy" @click="closeActionDialog">取消</button>
          <button type="button" class="ta-btn ta-btn-danger" data-testid="confirm-force" :disabled="actionBusy" :aria-busy="actionBusy" @click="confirmForce">
            {{ actionBusy ? '正在核实并交卷…' : '确认强制交卷' }}
          </button>
        </div>
      </template>
    </TeacherDialog>

    <!-- 延时确认：与强交共用 TeacherDialog 容器 -->
    <TeacherDialog
      :model-value="actionDialog?.kind === 'extend'"
      title="延长个人考试时间"
      size="confirm"
      :busy="actionBusy"
      @update:model-value="value => { if (!value) closeActionDialog() }"
    >
      <div v-if="actionDialog?.kind === 'extend'" class="exam-a01 extend-dialog">
        <p class="extend-copy">仅影响 <strong>{{ actionDialog.item.student_name }}</strong> 的个人截止时间，操作将记录留痕。</p>
        <div class="exam-field">
          <label for="extend-minutes">延长分钟数</label>
          <input id="extend-minutes" v-model.number="extensionMinutes" class="ta-input" type="number" min="1" max="180" step="1" :disabled="actionBusy" />
        </div>
        <p v-if="actionError" class="ta-error extend-error" role="alert">{{ actionError }}</p>
      </div>
      <template #footer>
        <div class="exam-a01 overlay-actions">
          <button type="button" class="ta-btn ta-btn-ghost" data-cancel :disabled="actionBusy" @click="closeActionDialog">取消</button>
          <button type="button" class="ta-btn ta-btn-primary" data-testid="confirm-extend" :disabled="actionBusy" :aria-busy="actionBusy" @click="confirmExtend">{{ actionBusy ? '正在延长…' : '确认延长' }}</button>
        </div>
      </template>
    </TeacherDialog>

    <!-- E09：讲评与公开抽屉。调整公开策略与真正发布讲评分开。 -->
    <TeacherDrawer
      :model-value="policyOpen"
      title="讲评与公开"
      :busy="policyBusy"
      :width="500"
      @update:model-value="value => { if (!value) closePolicy() }"
    >
      <template #meta><p class="ta-drawer-meta">{{ exam.title || '本场考试' }}</p></template>
      <div class="exam-a01 policy-body">
        <div v-if="!canControl && !reviewReleased" class="ta-alert is-warning policy-block" role="status" data-testid="review-readonly-reason">当前学期已关闭或教学班为只读，暂不能发布讲评。</div>
        <div v-else-if="reviewBlock" class="ta-alert is-warning policy-block" role="status" data-testid="review-block-reason">{{ reviewBlock }}</div>
        <div v-else-if="reviewReleased" class="ta-alert policy-released" role="status">讲评已发布：{{ formatExamFull(exam.review_released_at) }}。学生现在按下方公开策略查看内容。</div>
        <div v-if="policyError" class="ta-alert is-danger policy-error" role="alert">{{ policyError }}</div>
        <dl class="policy-list">
          <div><dt>成绩</dt><dd>{{ reviewPolicy.score }}</dd></div>
          <div><dt>题目与答案</dt><dd>{{ reviewPolicy.review }}</dd></div>
        </dl>
        <button type="button" class="ta-link policy-edit-link" @click="goEdit">前往试卷设置调整策略 →</button>
        <p class="ta-help policy-help">调整公开策略与发布讲评分开：修改策略请到试卷设置保存；只有在这里点击「发布讲评」后，学生才会按当前策略看到内容。发布动作本身不会自动开放隐藏内容。</p>
        <hr class="ta-divider" />
        <section class="policy-preview" aria-label="学生当前看到的结果">
          <h3>学生当前看到的结果</h3>
          <strong>{{ policyPreviewHeadline }}</strong>
          <ul>
            <li v-for="line in policyPreview" :key="line">{{ line }}</li>
          </ul>
          <p class="ta-help">未获准公开的成绩、题目或标准答案不会出现在学生端。</p>
        </section>
      </div>
      <template #footer>
        <div class="exam-a01 overlay-actions">
          <button type="button" class="ta-btn ta-btn-ghost" :disabled="policyBusy" @click="closePolicy">关闭</button>
          <button
            v-if="!reviewReleased"
            type="button"
            class="ta-btn ta-btn-primary"
            data-testid="publish-review"
            :disabled="!canReleaseReview || policyBusy"
            :aria-busy="policyBusy"
            @click="publishReview"
          >{{ policyBusy ? '正在发布…' : '发布讲评' }}</button>
          <span v-else class="ta-badge is-green">讲评已发布</span>
        </div>
      </template>
    </TeacherDrawer>
  </AppLayout>
</template>

<style scoped>
.grades-page { display: flex; flex-direction: column; }
.grades-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 24px; }
.grades-head-copy { min-width: 0; }
.grades-head h1 { margin: 0; font: 600 32px/1.22 var(--ta-title-font); letter-spacing: -.015em; color: #202827; }
.grades-back-row { display: flex; flex-wrap: wrap; align-items: center; gap: 16px; margin-bottom: 12px; }
.grades-back-row .exam-back { margin: 0; }
.grade-stats { display: flex; flex-wrap: wrap; align-items: baseline; gap: 10px 24px; margin-top: 20px; padding: 14px 0; border-top: 1px solid var(--ta-line-strong); border-bottom: 1px solid var(--ta-line); }
.stat-item { display: inline-flex; align-items: baseline; gap: 8px; padding: 0; border: 0; background: transparent; color: var(--ta-muted); font-size: 14px; white-space: nowrap; }
.stat-item strong { color: var(--ta-ink); font-size: 20px; font-weight: 600; font-variant-numeric: tabular-nums; }
.stat-button:hover strong, .stat-button.is-active strong, .stat-button.is-active { color: var(--ta-green); }
.stat-button { cursor: pointer; border-bottom: 1px dashed transparent; }
.stat-button:hover { color: var(--ta-green); border-bottom-color: currentColor; }
.stat-sample { color: var(--ta-muted); font-size: 13px; margin-left: 4px; }
.stat-reason { margin-top: 14px; }
.stat-warning { margin-top: 10px; }
.grade-tabs { margin-top: 14px; align-items: center; }
.grade-tab-spacer { flex: 1; }
.grade-toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; margin: 16px 0 14px; }
.grade-search { margin-left: auto; width: min(300px, 100%); }
.grade-panel { min-width: 0; }
.grade-table th:nth-child(1) { width: 21%; }
.grade-table th:nth-child(2) { width: 15%; }
.grade-table th:nth-child(3) { width: 15%; }
.grade-table th:nth-child(4) { width: 13%; }
.grade-table th:nth-child(5) { width: 12%; }
.grade-table th:nth-child(6) { width: 9%; }
.grade-table th:nth-child(7) { width: 15%; }
.student-cell { display: block; min-width: 0; }
.outside-badge { margin-top: 4px; }
.countdown { color: var(--ta-warn); font-variant-numeric: tabular-nums; }
.row-actions { display: inline-flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 4px 12px; }
.muted-action { color: var(--ta-faint); font-size: 13px; }
.grade-foot { padding: 4px 16px 12px; border-top: 1px solid var(--ta-line); }
.grad-do-skeleton span { height: 58px; }
.grade-analysis { margin-top: 8px; }
.grade-analysis summary { padding: 14px 0; color: var(--ta-green); font-size: 14px; font-weight: 500; cursor: pointer; }
.charts-grid { display: grid; grid-template-columns: 1.3fr 1fr; gap: 14px; padding-top: 4px; }
.chart-card { min-height: 220px; padding: 18px 20px; border: 1px solid var(--ta-line); background: #fff; }
.chart-card h2 { margin: 0 0 8px; color: var(--ta-ink); font: 600 17px/1.3 var(--ta-title-font); }
.bar-chart { display: flex; align-items: flex-end; justify-content: space-around; height: 160px; padding: 20px 16px 0; border-bottom: 1px solid var(--ta-line); }
.bar-column { display: grid; grid-template-rows: 20px 1fr 24px; align-items: end; justify-items: center; width: 16%; height: 100%; }
.bar-count { color: var(--ta-muted); font-size: 12px; }
.bar { width: 32px; max-height: 104px; background: var(--ta-green); }
.bar-column small { align-self: end; padding-top: 6px; color: var(--ta-muted); font-size: 12px; white-space: nowrap; }
.chart-empty { display: grid; place-items: center; align-content: center; gap: 6px; min-height: 150px; padding: 16px; color: var(--ta-muted); font-size: 13px; text-align: center; }
.chart-empty strong { color: var(--ta-ink); font-size: 14px; }
.chart-empty p { margin: 0; line-height: 1.6; }
.chart-note { margin-top: 8px; }
.performance-body { display: flex; align-items: center; justify-content: space-around; gap: 20px; padding-top: 12px; }
.donut { position: relative; display: grid; place-items: center; flex: none; width: 128px; height: 128px; border-radius: 50%; }
.donut::after { content: ''; position: absolute; width: 88px; height: 88px; border-radius: 50%; background: #fff; }
.donut span { position: relative; z-index: 1; display: grid; text-align: center; }
.donut strong { color: var(--ta-ink); font-size: 23px; }
.donut small { color: var(--ta-muted); font-size: 12px; }
.performance-stats { display: grid; gap: 10px; min-width: 160px; }
.performance-stats > span { display: flex; align-items: baseline; justify-content: space-between; gap: 16px; padding-bottom: 8px; border-bottom: 1px dashed var(--ta-line); }
.performance-stats small { color: var(--ta-muted); font-size: 12px; }
.performance-stats strong { color: var(--ta-ink); font-size: 19px; font-variant-numeric: tabular-nums; }
.performance-stats p { margin: 0; color: var(--ta-muted); font-size: 12px; line-height: 1.7; }
.force-dialog { display: grid; gap: 14px; }
.force-session { margin: 0; color: #37433f; font-size: 14px; }
.force-list { display: grid; gap: 0; margin: 0; }
.force-list > div { display: flex; justify-content: space-between; gap: 16px; padding: 10px 0; border-bottom: 1px solid #e1e4df; font-size: 13px; }
.force-list > div:first-child { border-top: 1px solid #e1e4df; }
.force-list dt { color: #66706c; }
.force-list dd { margin: 0; color: #222a29; text-align: right; }
.force-warning { margin: 0; }
.force-error { margin: 0; }
.extend-copy { margin: 0 0 14px; color: var(--ta-ink); font-size: 14px; line-height: 1.7; }
.extend-copy strong { color: var(--ta-ink); }
.extend-error { margin-top: 10px; }
.policy-body { display: grid; gap: 12px; }
.policy-block { margin: 0; }
.policy-released { margin: 0; }
.policy-error { margin: 0; }
.policy-list { display: grid; gap: 0; margin: 0; }
.policy-list > div { display: flex; justify-content: space-between; gap: 16px; padding: 10px 0; border-bottom: 1px solid var(--ta-line); font-size: 13px; }
.policy-list dt { color: var(--ta-ink); font-weight: 500; }
.policy-list dd { margin: 0; color: var(--ta-muted); }
.policy-edit-link { justify-self: start; font-size: 14px; }
.policy-help { margin-top: 2px; }
.policy-preview h3 { margin: 0 0 8px; color: var(--ta-ink); font: 600 17px/1.3 var(--ta-title-font); }
.policy-preview strong { display: block; margin-bottom: 4px; color: var(--ta-ink); font-size: 14px; }
.policy-preview ul { margin: 0 0 8px; padding-left: 18px; color: var(--ta-muted); font-size: 13px; line-height: 1.8; }
@media (max-width: 1050px) {
  .charts-grid { grid-template-columns: 1fr; }
}
@media (max-width: 760px) {
  .grades-head { flex-direction: column; gap: 14px; }
  .grades-head h1 { font-size: 27px; }
  .grade-toolbar { align-items: stretch; }
  .status-detail, .score-filter, .sort-filter { flex: 1 1 140px; }
  .grade-search { margin-left: 0; width: 100%; }
  .grade-table th:nth-child(4), .grade-table td:nth-child(4), .grade-table th:nth-child(6), .grade-table td:nth-child(6) { display: none; }
  .grade-foot { padding-inline: 10px; }
  .performance-body { flex-direction: column; }
}
</style>
