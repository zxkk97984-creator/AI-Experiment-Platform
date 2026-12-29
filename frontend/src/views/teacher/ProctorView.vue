<script setup>
// E05 实时监考：全宽只读视图。全名单来自服务端（不截前 200 人），客户端只做分页展示；
// 事件只在教师明确点击某位已入场学生后查询并显示，明确“仅过程记录，不自动判定违规”。
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import TeacherDialog from '../../components/teacher/ui/TeacherDialog.vue'
import ExamPagination from '../../components/teacher/exam/ExamPagination.vue'
import { examsAPI } from '../../api/exams.js'
import { useAppStore } from '../../stores/app.js'
import { createLatestRequestGuard } from '../../utils/latestRequest.js'
import { parseApiDateTime } from '../../utils/format.js'
import { useExamSearch } from '../../components/teacher/exam/useExamSearch.js'
import {
  formatExamCompact, formatExamTime, formatExamFull, gradeStatusHint, gradeStatusLabel,
  normalizeExamCounts, normalizeGradeStatusFilter, endFieldLabel,
} from '../../components/teacher/exam/examMeta.js'
import '../../components/teacher/exam/examA01.css'

const route = useRoute()
const router = useRouter()
const app = useAppStore()
const examId = Number(route.params.id)
const initialQuery = route.query || {}
const POLL_INTERVAL = 15_000
const STATUS_TABS = [
  { key: 'all', label: '全部' },
  { key: 'not_entered', label: '未入场' },
  { key: 'in_progress', label: '作答中' },
  { key: 'submitted_total', label: '已交卷' },
]
const ALLOWED_STATUS = new Set(['all', 'not_entered', 'unentered', 'in_progress', 'submitted_total', 'entered', 'out_of_roster'])
const initialStatus = normalizeGradeStatusFilter(initialQuery.status)
const statusFilter = ref(ALLOWED_STATUS.has(initialStatus) ? initialStatus : 'all')
const page = ref(Math.max(1, Number.parseInt(initialQuery.page, 10) || 1))
const pageSize = ref(10)
const selectedStudentId = ref(null)
const eligibilityStudent = ref(null)
const loading = ref(true)
const manualLoading = ref(false)
const error = ref('')
const stale = ref(false)
const eventsLoading = ref(false)
const lastSuccessAt = ref(null)
const data = ref(null)
const requests = createLatestRequestGuard()
let pollTimer = null
let disposed = false
let retryAllowed = true

const search = useExamSearch({
  initial: typeof initialQuery.q === 'string' ? initialQuery.q : '',
  delay: 250,
  onSearch() {
    selectedStudentId.value = null
    page.value = 1
    syncUrl()
    retryAllowed = true
    load({ silent: Boolean(data.value) })
  },
})

const exam = computed(() => data.value?.exam || {})
const allStudents = computed(() => data.value?.students || [])
const events = computed(() => data.value?.events || [])
const counts = computed(() => {
  const payload = data.value || {}
  const raw = { ...(payload.totals || {}), ...(payload.summary || {}) }
  const normalized = normalizeExamCounts({
    ...raw,
    total_people_count: payload.total_people_count ?? raw.total_people_count ?? payload.totals?.students,
  })
  const hasSnapshot = Boolean(payload.summary) || payload.totals?.eligible_count != null
  if (hasSnapshot) return normalized
  // Legacy response only listed participants; never pretend that page/array is the full roster.
  const students = payload.students || []
  const inProgress = students.filter(row => ['started', 'in_progress'].includes(row.status)).length
  const submittedTotal = students.filter(row => ['submitted', 'grading', 'graded', 'review_required'].includes(row.status)).length
  const graded = students.filter(row => row.status === 'graded').length
  return {
    ...normalized,
    expected: null,
    totalPeople: students.length,
    inProgress,
    submittedTotal,
    graded,
    notEntered: null,
    missed: null,
    scheduled: null,
    ready: null,
  }
})
const examExpected = computed(() => counts.value.expected)
const enteredCount = computed(() => (counts.value.inProgress ?? 0) + (counts.value.submittedTotal ?? 0))
const serverFiltered = computed(() => {
  const payload = data.value || {}
  return Boolean(payload.summary) || payload.filtered_count != null
})
function statusGroup(row) {
  const status = row.status === 'started' ? 'in_progress' : row.status
  if (status === 'scheduled' || status === 'ready') return 'not_entered'
  if (status === 'in_progress') return 'in_progress'
  if (['submitted', 'grading', 'graded', 'review_required'].includes(status)) return 'submitted_total'
  return status
}
const filteredStudents = computed(() => {
  if (serverFiltered.value) return allStudents.value
  const keyword = search.applied.value.trim().toLowerCase()
  const wanted = normalizeGradeStatusFilter(statusFilter.value)
  return allStudents.value.filter(row => {
    if (wanted !== 'all') {
      if (wanted === 'out_of_roster') { if (!row.out_of_roster) return false }
      else if (wanted === 'entered') { if (!['in_progress', 'submitted_total'].includes(statusGroup(row))) return false }
      else if (statusGroup(row) !== wanted) return false
    }
    if (!keyword) return true
    const haystack = [row.display_name, row.real_name, row.username, row.student_number].filter(Boolean).join(' ').toLowerCase()
    return haystack.includes(keyword)
  })
})
const filteredCount = computed(() => data.value?.filtered_count ?? filteredStudents.value.length)
const pageCount = computed(() => Math.max(1, Math.ceil(filteredCount.value / pageSize.value)))
const pagedStudents = computed(() => {
  const start = (page.value - 1) * pageSize.value
  return filteredStudents.value.slice(start, start + pageSize.value)
})
const selectedStudent = computed(() => allStudents.value.find(row => row.student_id === selectedStudentId.value) || null)
const visibleEvents = computed(() => {
  if (selectedStudentId.value == null) return []
  return events.value.filter(event => event.student_id === selectedStudentId.value)
})
const lastSuccessLabel = computed(() => lastSuccessAt.value ? formatExamTime(lastSuccessAt.value, { seconds: true }) : '—')
const examUpdatedLabel = computed(() => formatExamTime(lastSuccessAt.value || data.value?.refreshed_at || data.value?.server_now, { seconds: true }))

const timingText = computed(() => {
  const mode = exam.value.timing_mode || 'unified'
  const end = exam.value.end_at ? formatExamTime(exam.value.end_at) : '未设置'
  if (mode === 'per_student') {
    return [exam.value.start_at ? `${formatExamTime(exam.value.start_at)} 开考` : null, `最晚入场 ${end}`].filter(Boolean)
  }
  return [exam.value.start_at ? `${formatExamTime(exam.value.start_at)} 开考` : null, `${end} 统一收卷`].filter(Boolean)
})
const windowNote = computed(() => {
  if ((exam.value.timing_mode || 'unified') !== 'unified') return ''
  const duration = Number(exam.value.duration_minutes) || 0
  if (!duration || !exam.value.start_at || !exam.value.end_at) return ''
  const startMs = parseApiDateTime(exam.value.start_at).getTime()
  const endMs = parseApiDateTime(exam.value.end_at).getTime()
  if (!Number.isFinite(startMs) || !Number.isFinite(endMs) || endMs <= startMs) return ''
  const windowMinutes = Math.max(1, Math.round((endMs - startMs) / 60000))
  const thresholdMs = endMs - duration * 60_000
  // 统一收卷：晚于（收卷时间 − 设定时长）入场就必然拿不满时长。
  // 窗口本身短于时长时阈值早于开考，改为说明整个窗口都受影响；两者都不可提前 return。
  if (thresholdMs >= startMs) {
    return `${formatExamTime(new Date(thresholdMs).toISOString())} 后入场，实际答题时间不足 ${duration} 分钟。`
  }
  return `考试窗口只有 ${windowMinutes} 分钟，统一收卷时实际可用不足设定的 ${duration} 分钟。`
})
const statusStrip = computed(() => {
  const total = counts.value.totalPeople ?? allStudents.value.length
  const blocks = Math.min(60, Math.max(0, Number(total) || 0))
  if (!blocks) return []
  const sample = Array.isArray(data.value?.status_strip) ? data.value.status_strip : null
  if (sample?.length) return sample.slice(0, blocks).map((item, index) => ({ key: `strip-${index}`, tone: item.status || item.tone || 'unentered' }))
  const entered = enteredCount.value
  const active = counts.value.inProgress ?? 0
  const submitted = Math.max(0, entered - active)
  const out = []
  for (let index = 0; index < blocks; index += 1) {
    if (index < submitted) out.push({ key: `s-${index}`, tone: 'submitted' })
    else if (index < submitted + active) out.push({ key: `s-${index}`, tone: 'in_progress' })
    else out.push({ key: `s-${index}`, tone: 'unentered' })
  }
  return out
})

const EVENT_LABELS = {
  blur: '离开页面（切屏）',
  focus: '回到页面',
  reconnect: '断网重连补报',
  device_switch: '换机接管',
  autosave_rejected: '旧设备写入被拒',
  warning: '教师延时留痕',
}
function eventLabel(kind) { return EVENT_LABELS[kind] || kind }
function formatDuration(ms) {
  const total = Math.max(0, Number(ms) || 0)
  if (!total) return '0 秒'
  const minutes = Math.floor(total / 60000)
  const seconds = Math.round((total % 60000) / 1000)
  if (!minutes) return `${seconds} 秒`
  return `${minutes} 分 ${String(seconds).padStart(2, '0')} 秒`
}
function eventDetail(event) {
  if (event.kind === 'focus' && event.duration_ms != null) return `离开 ${formatDuration(event.duration_ms)}`
  if (event.kind === 'device_switch') return `第 ${event.payload?.generation ?? '—'} 代写入权限`
  if (event.kind === 'warning' && event.payload?.action === 'extend') return `延长 ${event.payload?.minutes ?? '—'} 分钟`
  if (event.kind === 'autosave_rejected') return `来源：${event.payload?.source || '—'}`
  return ''
}
function hasEntered(row) {
  return Boolean(row.submission_id) && !['scheduled', 'ready', 'missed'].includes(row.status)
}
function rowStatus(row) {
  if (row.status === 'started') return { label: '作答中', hint: '' }
  if (['submitted', 'grading', 'graded', 'review_required'].includes(row.status)) return { label: '已交卷', hint: gradeStatusHint(row.status) || '' }
  if (row.status === 'missed') return { label: '缺考', hint: '' }
  if (row.status === 'scheduled' || row.status === 'ready') return { label: '未入场', hint: gradeStatusHint(row.status) }
  return { label: gradeStatusLabel(row.status), hint: '' }
}
function rowTone(row) {
  if (['submitted', 'grading', 'graded', 'review_required'].includes(row.status)) return 'is-green'
  if (row.status === 'in_progress' || row.status === 'started' || row.status === 'ready') return 'is-info'
  if (row.status === 'missed') return 'is-danger'
  return ''
}
function lastSavedLabel(row) {
  if (!row.last_saved_at) return '—'
  return formatExamTime(row.last_saved_at, { seconds: true })
}
function tabCount(key) {
  if (key === 'all') return counts.value.totalPeople ?? allStudents.value.length
  if (key === 'not_entered') return counts.value.notEntered
  if (key === 'in_progress') return counts.value.inProgress
  return counts.value.submittedTotal
}

function linkQuery(extra = {}) {
  const query = { ...extra }
  if (route.query?.offering_id) query.offering_id = String(route.query.offering_id)
  if (route.query?.from) query.from = route.query.from
  return query
}
function goExams() {
  const query = linkQuery()
  router.push(Object.keys(query).length ? { path: '/teacher/exams', query } : '/teacher/exams')
}
function goGrades() {
  const query = linkQuery()
  router.push(Object.keys(query).length ? { path: `/teacher/exams/${examId}/grades`, query } : `/teacher/exams/${examId}/grades`)
}
function goDashboard() {
  const query = route.query?.offering_id ? { offering_id: String(route.query.offering_id) } : {}
  router.push(Object.keys(query).length ? { path: '/teacher', query } : '/teacher')
}
function syncUrl() {
  if (typeof router.replace !== 'function') return
  const query = linkQuery()
  if (search.applied.value) query.q = search.applied.value
  if (statusFilter.value !== 'all') query.status = statusFilter.value
  if (page.value > 1) query.page = String(page.value)
  try {
    const result = router.replace({ path: route.path || `/teacher/exams/${examId}/proctor`, query })
    if (result?.catch) result.catch(() => {})
  } catch { /* optional in tests */ }
}

function clearPoll() {
  if (pollTimer !== null) {
    window.clearTimeout(pollTimer)
    pollTimer = null
  }
}
function isHidden() { return typeof document !== 'undefined' && document.visibilityState === 'hidden' }
function schedulePoll() {
  clearPoll()
  if (disposed || !retryAllowed || isHidden()) return
  pollTimer = window.setTimeout(() => {
    pollTimer = null
    if (disposed || !retryAllowed || isHidden()) return
    load({ silent: true })
  }, POLL_INTERVAL)
}
function onVisibilityChange() {
  if (disposed) return
  if (isHidden()) {
    clearPoll()
    return
  }
  if (!retryAllowed) return
  clearPoll()
  load({ silent: true })
}

async function load({ silent = false, manual = false } = {}) {
  if (disposed) return
  const token = requests.begin()
  clearPoll()
  if (!silent && !data.value) {
    loading.value = true
    error.value = ''
  }
  if (manual) manualLoading.value = true
  if (selectedStudentId.value != null && data.value) eventsLoading.value = true
  try {
    const params = { limit: 200 }
    if (selectedStudentId.value != null) params.student_id = selectedStudentId.value
    if (search.applied.value) params.q = search.applied.value
    if (statusFilter.value !== 'all') params.status = statusFilter.value
    const response = await examsAPI.getProctor(examId, params)
    if (!requests.isLatest(token) || disposed) return
    data.value = response.data
    stale.value = false
    error.value = ''
    retryAllowed = true
    lastSuccessAt.value = response.data?.refreshed_at || response.data?.server_now || new Date().toISOString()
    const maxPage = Math.max(1, Math.ceil((response.data?.filtered_count ?? response.data?.students?.length ?? 0) / pageSize.value))
    if (page.value > maxPage) page.value = maxPage
  } catch (err) {
    if (!requests.isLatest(token) || disposed) return
    if (err?.response?.status === 403) {
      retryAllowed = false
      data.value = null
      selectedStudentId.value = null
      error.value = '只有本场考试的任课教师可以查看监考数据'
      stale.value = false
      app.showToast(error.value, 'error')
    } else if (data.value) {
      // Keep the last successful snapshot and mark it stale.
      stale.value = true
      retryAllowed = true
    } else {
      retryAllowed = false
      error.value = '监考数据加载失败，请重试'
    }
  } finally {
    if (requests.isLatest(token) && !disposed) {
      loading.value = false
      manualLoading.value = false
      eventsLoading.value = false
      if (retryAllowed) schedulePoll()
    }
  }
}
function manualRefresh() {
  retryAllowed = true
  load({ silent: Boolean(data.value), manual: true })
}
function retryLoad() {
  retryAllowed = true
  load()
}
function applyStatus(key) {
  if (key === statusFilter.value) return
  statusFilter.value = key
  selectedStudentId.value = null
  page.value = 1
  syncUrl()
  retryAllowed = true
  load({ silent: Boolean(data.value) })
}
function clearSearch() {
  const hadApplied = Boolean(search.applied.value)
  search.clear()
  if (!hadApplied) {
    selectedStudentId.value = null
    page.value = 1
    syncUrl()
    load({ silent: Boolean(data.value) })
  }
}
function changePage(next) {
  if (next < 1 || next > pageCount.value || next === page.value) return
  page.value = next
  syncUrl()
}
function changePageSize(next) {
  if (![10, 20, 50].includes(next)) return
  pageSize.value = next
  page.value = 1
  syncUrl()
}
function selectStudent(row) {
  if (!row) return
  if (selectedStudentId.value === row.student_id) {
    selectedStudentId.value = null
    retryAllowed = true
    load({ silent: true })
    return
  }
  selectedStudentId.value = row.student_id
  retryAllowed = true
  load({ silent: true })
}
function closeEvents() {
  selectedStudentId.value = null
  retryAllowed = true
  load({ silent: true })
}
function openEligibility(row) { eligibilityStudent.value = row }
const eligibilityReason = computed(() => {
  const row = eligibilityStudent.value
  if (!row) return ''
  if (row.out_of_roster) return '该学生不在本场应考名单内，但存在历史答卷记录，请到成绩页核对。'
  if (row.status === 'scheduled') return '尚未到开考时间，当前不可入场。'
  if (row.status === 'ready') return '已到开考时间，学生可以入场，但尚未开始作答。'
  if (row.status === 'missed') return '已超过入场截止时间，该学生未参加本次考试。'
  return '当前尚未进入考试。'
})

watch([filteredCount, pageSize], () => {
  const maxPage = Math.max(1, Math.ceil(filteredCount.value / pageSize.value))
  if (page.value > maxPage) page.value = maxPage
})

onMounted(() => {
  document.addEventListener('visibilitychange', onVisibilityChange)
  load()
})
onBeforeUnmount(() => {
  disposed = true
  requests.invalidate()
  clearPoll()
  document.removeEventListener('visibilitychange', onVisibilityChange)
})
</script>

<template>
  <AppLayout content-mode="workspace">
    <section class="exam-a01 proctor-page">
      <header class="proctor-head">
        <div class="proctor-title">
          <div class="proctor-links">
            <button type="button" class="exam-back" @click="goExams"><AppIcon name="back" :size="16" />考试管理</button>
            <button type="button" class="ta-link" @click="router.push('/teacher/exams/' + examId + '/assurance')">考试保障</button>
            <button v-if="route.query?.from === 'dashboard'" type="button" class="ta-link" @click="goDashboard">返回工作台</button>
          </div>
          <h1>{{ exam.title || '监考' }}</h1>
          <div class="exam-crumbs">
            <template v-if="exam.course_title"><span>{{ exam.course_title }}</span><span class="exam-crumb-sep">/</span></template>
            <span>{{ exam.timing_mode === 'per_student' ? '入场计时' : '统一收卷' }}</span>
            <span class="exam-crumb-sep">/</span>
            <span>时长 {{ exam.duration_minutes ?? '—' }} 分钟</span>
            <span class="exam-crumb-sep">/</span>
            <span class="ta-badge">只读监考</span>
          </div>
        </div>
        <div class="ta-page-actions">
          <button type="button" class="ta-btn ta-btn-ghost" data-testid="proctor-refresh" :disabled="manualLoading || loading" @click="manualRefresh">
            <AppIcon name="refresh" :size="16" />{{ manualLoading ? '刷新中…' : '刷新' }}
          </button>
          <button type="button" class="ta-btn ta-btn-primary" @click="goGrades">查看成绩</button>
        </div>
      </header>

      <div v-if="lastSuccessAt" class="proctor-meta">
        <div class="proctor-counts">
          <span>应考 <strong>{{ examExpected ?? '—' }}</strong> 人</span>
          <span>已入场 <strong>{{ enteredCount }}</strong> 人</span>
        </div>
        <div class="proctor-timeline-line">
          <span>{{ timingText.join(' / ') }}</span>
          <span class="proctor-updated" data-testid="proctor-updated">{{ examUpdatedLabel }} 更新</span>
        </div>
      </div>

      <p v-if="stale" class="ta-alert is-warning stale-banner" role="status">
        自动刷新失败，当前展示上次成功获取的数据（上次成功更新：{{ lastSuccessLabel }}）。数据可能已过期，可点击刷新重试。
      </p>

      <section v-if="loading" class="exam-skeleton" aria-label="正在加载监考数据"><span v-for="i in 4" :key="i"></span></section>
      <section v-else-if="error" class="exam-empty error-state" role="alert">
        <AppIcon name="warning" :size="28" />
        <strong>{{ error }}</strong>
        <p>本页为只读监考，不会修改任何成绩或自动交卷。</p>
        <button type="button" class="ta-btn retry-btn" @click="retryLoad">重试</button>
      </section>
      <template v-else>
        <div
          v-if="statusStrip.length"
          class="status-strip"
          :style="{ gridTemplateColumns: `repeat(${statusStrip.length}, minmax(0, 1fr))` }"
          aria-hidden="true"
        >
          <span v-for="block in statusStrip" :key="block.key" class="strip-block" :class="`is-${block.tone}`"></span>
        </div>
        <div class="proctor-summary-line">
          <span>作答中 {{ counts.inProgress ?? 0 }} 人 · 已交卷 {{ counts.submittedTotal ?? 0 }} 人 · 未入场 {{ counts.notEntered ?? '—' }}{{ counts.missed != null ? ` · 缺考 ${counts.missed} 人` : '' }}{{ counts.outOfRoster ? ` · 名单外 ${counts.outOfRoster} 人` : '' }}</span>
          <span class="ta-muted">按本场应考名单排序 · 全名单共 {{ counts.totalPeople ?? allStudents.length }} 人</span>
        </div>

        <div class="proctor-grid">
          <div class="proctor-main">
            <div class="exam-tabs proctor-tabs" role="tablist" aria-label="按考试状态筛选学生">
              <button
                v-for="item in STATUS_TABS"
                :key="item.key"
                type="button"
                role="tab"
                class="exam-tab"
                :class="{ 'is-active': statusFilter === item.key }"
                :aria-selected="statusFilter === item.key"
                @click="applyStatus(item.key)"
              >{{ item.label }} <span class="exam-tab-count">{{ tabCount(item.key) ?? '—' }}</span></button>
            </div>
            <div class="proctor-tools">
              <label class="exam-search proctor-search">
                <AppIcon name="search" :size="16" />
                <input
                  :value="search.text.value"
                  type="search"
                  placeholder="搜索学生姓名、学号或用户名"
                  aria-label="搜索学生"
                  autocomplete="off"
                  @input="search.onInput"
                  @compositionstart="search.onCompositionStart"
                  @compositionend="search.onCompositionEnd"
                  @keydown="search.onKeydown"
                />
                <button v-if="search.text.value" type="button" class="exam-search-clear" aria-label="清空搜索" @click="clearSearch"><AppIcon name="close" :size="14" /></button>
              </label>
            </div>
            <div v-if="!pagedStudents.length" class="exam-empty">
              <AppIcon name="user" :size="28" />
              <strong>{{ allStudents.length ? '当前筛选下没有学生' : '本场暂无应考名单' }}</strong>
              <p>{{ allStudents.length ? '调整状态筛选或搜索关键字后再试。' : '发布并设置考生范围后，这里会显示完整名单。' }}</p>
            </div>
            <div v-else class="exam-table-scroll">
              <table class="exam-table proctor-table">
                <thead>
                  <tr><th>学生 / 学号</th><th>状态</th><th>切屏</th><th>离开</th><th>最后保存</th><th class="is-actions">操作</th></tr>
                </thead>
                <tbody>
                  <tr v-for="row in pagedStudents" :key="row.student_id" :class="{ 'is-selected': selectedStudentId === row.student_id }">
                    <td>
                      <button
                        v-if="hasEntered(row)"
                        type="button"
                        class="student-name-button"
                        :aria-label="`查看 ${row.display_name || row.username} 的事件记录`"
                        @click="selectStudent(row)"
                      >
                        <strong class="exam-cell-title">{{ row.display_name || row.username }}</strong>
                        <span class="exam-cell-sub">{{ row.student_number || row.username }}</span>
                      </button>
                      <template v-else>
                        <strong class="exam-cell-title">{{ row.display_name || row.username }}</strong>
                        <span class="exam-cell-sub">{{ row.student_number || row.username }}</span>
                      </template>
                      <span v-if="row.out_of_roster" class="ta-badge is-warn outside-badge">名单外历史答卷</span>
                    </td>
                    <td>
                      <span class="ta-badge" :class="rowTone(row)">{{ rowStatus(row).label }}</span>
                      <span v-if="rowStatus(row).hint" class="exam-cell-sub">{{ rowStatus(row).hint }}</span>
                    </td>
                    <td class="is-numeric">{{ hasEntered(row) ? `${row.blur_count ?? 0} 次` : '—' }}</td>
                    <td class="is-numeric">{{ hasEntered(row) ? formatDuration(row.away_total_ms) : '—' }}</td>
                    <td class="is-numeric">{{ hasEntered(row) ? lastSavedLabel(row) : '—' }}</td>
                    <td class="is-actions">
                      <button v-if="hasEntered(row)" type="button" class="exam-row-action" data-testid="student-events" @click="selectStudent(row)">事件记录</button>
                      <button v-else type="button" class="exam-row-action muted-action" data-testid="student-eligibility" @click="openEligibility(row)">查看资格</button>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
            <ExamPagination
              v-if="!loading && filteredCount > 0"
              :page="page"
              :page-count="pageCount"
              :total="filteredCount"
              :page-size="pageSize"
              unit-suffix="名考生"
              aria-label="监考名单分页"
              @change="changePage"
              @update:page-size="changePageSize"
            />
          </div>

          <aside class="proctor-side" aria-label="本场时间与监考事件">
            <section class="side-card">
              <h2>本场时间</h2>
              <dl class="time-list">
                <div v-if="exam.start_at"><dt>开始时间</dt><dd>{{ formatExamFull(exam.start_at) }}</dd></div>
                <div><dt>{{ endFieldLabel(exam.timing_mode) }}</dt><dd>{{ exam.end_at ? formatExamCompact(exam.end_at, { now: exam.server_now }) : '未设置' }}</dd></div>
                <div><dt>最长答题</dt><dd>{{ exam.duration_minutes ?? '—' }} 分钟</dd></div>
              </dl>
              <p v-if="windowNote" class="ta-alert is-warning window-note">{{ windowNote }}</p>
              <p v-else-if="exam.timing_mode === 'per_student'" class="ta-help">入场计时：学生在最晚入场时间前入场，均可获得完整 {{ exam.duration_minutes ?? '—' }} 分钟，交卷时间不被它提前。</p>
            </section>

            <section class="side-card events-card" aria-live="polite">
              <div class="events-head">
                <h2>监考事件</h2>
                <button v-if="selectedStudentId != null" type="button" class="ta-link" @click="closeEvents">收起</button>
              </div>
              <template v-if="selectedStudentId == null">
                <p class="ta-help">点击左侧学生的姓名或「事件记录」，查看该生的切屏、离开与换机事件。未点击前不加载个人事件。</p>
              </template>
              <template v-else>
                <p class="events-student">{{ selectedStudent?.display_name || selectedStudent?.username || '考生' }} · 最近 {{ visibleEvents.length }} 条</p>
                <p v-if="eventsLoading" class="ta-help" role="status">正在加载事件…</p>
                <ol v-else-if="visibleEvents.length" class="timeline" data-testid="proctor-timeline">
                  <li v-for="event in visibleEvents" :key="event.id" :class="event.kind">
                    <span class="time">{{ formatExamTime(event.server_ts, { seconds: true }) }}</span>
                    <strong>{{ eventLabel(event.kind) }}</strong>
                    <span v-if="eventDetail(event)" class="detail">{{ eventDetail(event) }}</span>
                  </li>
                </ol>
                <p v-else class="ta-help">暂无切屏、换机或离开记录。</p>
                <p class="ta-help events-disclaimer">事件记录仅用于了解考试过程，不自动判定违规或扣分。</p>
              </template>
            </section>

            <section class="side-card">
              <h2>只读观察</h2>
              <p class="side-copy">事件记录仅供教师了解考试过程，<strong>不自动判定违规或扣分</strong>，也不会触发交卷或修改成绩。</p>
              <p class="side-copy">延时与强制交卷保留在成绩页的授权控制入口，需单独确认对象与后果。</p>
              <button type="button" class="ta-link" @click="goGrades">前往成绩页控制入口</button>
            </section>
          </aside>
        </div>
      </template>

      <TeacherDialog
        :model-value="Boolean(eligibilityStudent)"
        :title="eligibilityStudent ? `${eligibilityStudent.display_name || eligibilityStudent.username || '考生'} · 入场资格` : '入场资格'"
        size="confirm"
        @update:model-value="value => { if (!value) eligibilityStudent = null }"
      >
        <div v-if="eligibilityStudent" class="exam-a01 eligibility-body">
          <dl class="eligibility-list">
            <div><dt>学号 / 用户名</dt><dd>{{ eligibilityStudent.student_number || eligibilityStudent.username }}</dd></div>
            <div><dt>当前状态</dt><dd>{{ rowStatus(eligibilityStudent).label }}{{ rowStatus(eligibilityStudent).hint ? ` · ${rowStatus(eligibilityStudent).hint}` : '' }}</dd></div>
            <div><dt>开始时间</dt><dd>{{ exam.start_at ? formatExamFull(exam.start_at) : '未设置' }}</dd></div>
            <div><dt>{{ endFieldLabel(exam.timing_mode) }}</dt><dd>{{ exam.end_at ? formatExamFull(exam.end_at) : '未设置' }}</dd></div>
          </dl>
          <p class="ta-alert is-info eligibility-reason">{{ eligibilityReason }}</p>
          <p class="ta-help">监考页只读：查看资格不会替学生开考，也不会修改任何成绩或状态。</p>
        </div>
        <template #footer>
          <div class="exam-a01 overlay-actions"><button type="button" class="ta-btn ta-btn-ghost" data-cancel @click="eligibilityStudent = null">关闭</button></div>
        </template>
      </TeacherDialog>
    </section>
  </AppLayout>
</template>

<style scoped>
.proctor-page { display: flex; flex-direction: column; }
.proctor-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 24px; }
.proctor-title { min-width: 0; }
.proctor-title h1 { margin: 0; font: 600 32px/1.22 var(--ta-title-font); letter-spacing: -.015em; color: #202827; }
.proctor-links { display: flex; flex-wrap: wrap; align-items: center; gap: 16px; margin-bottom: 8px; }
.proctor-links .exam-back { margin: 0; }
.proctor-meta { margin-top: 22px; padding: 14px 0 0; border-top: 1px solid var(--ta-line-strong); }
.proctor-counts { display: flex; flex-wrap: wrap; gap: 6px 20px; color: var(--ta-muted); font-size: 14px; }
.proctor-counts strong { color: var(--ta-ink); font-weight: 600; font-variant-numeric: tabular-nums; }
.proctor-timeline-line { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 6px 20px; margin-top: 8px; color: var(--ta-ink); font-size: 14px; }
.proctor-updated { color: var(--ta-muted); font-variant-numeric: tabular-nums; }
.stale-banner { margin-top: 14px; }
.status-strip { display: grid; grid-auto-flow: column; grid-auto-columns: minmax(0, 1fr); gap: 4px; margin-top: 18px; min-width: 0; }
.strip-block { width: 100%; min-width: 0; height: 14px; background: #e7ebe4; }
.strip-block.is-in_progress { background: #5f86b3; }
.strip-block.is-submitted { background: var(--ta-green); }
.strip-block.is-graded { background: var(--ta-green); }
.strip-block.is-missed { background: #d5b0a8; }
.proctor-summary-line { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 6px 20px; margin: 12px 0 20px; color: var(--ta-green); font-size: 15px; }
.proctor-grid { display: grid; grid-template-columns: minmax(0, 1fr) 300px; gap: 30px; align-items: start; }
.proctor-main { min-width: 0; }
.proctor-tabs { margin-bottom: 12px; gap: 24px; }
.proctor-tools { display: flex; justify-content: flex-end; margin-bottom: 12px; }
.proctor-search { width: min(280px, 100%); height: 38px; }
.proctor-table th:nth-child(1) { width: 27%; }
.proctor-table th:nth-child(2) { width: 15%; }
.proctor-table th:nth-child(3), .proctor-table th:nth-child(4) { width: 12%; }
.proctor-table th:nth-child(5) { width: 16%; }
.proctor-table td { padding-top: 12px; padding-bottom: 12px; }
.proctor-table tr.is-selected { background: #f2f7f2; }
.student-name-button { display: block; padding: 0; border: 0; background: transparent; text-align: left; }
.student-name-button:hover .exam-cell-title { color: var(--ta-green); }
.outside-badge { margin-top: 4px; }
.muted-action { color: var(--ta-muted); font-weight: 400; }
.proctor-side { display: grid; gap: 22px; padding-left: 26px; border-left: 1px solid var(--ta-line); }
.side-card { min-width: 0; padding-bottom: 20px; border-bottom: 1px solid var(--ta-line); }
.side-card:last-child { border-bottom: 0; }
.side-card h2 { margin: 0 0 12px; font: 600 20px/1.3 var(--ta-title-font); color: #202827; }
.time-list { display: grid; gap: 0; margin: 0; }
.time-list > div { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; padding: 11px 0; border-bottom: 1px solid var(--ta-line); }
.time-list dt { color: var(--ta-muted); font-size: 13px; }
.time-list dd { margin: 0; color: var(--ta-ink); font-size: 13px; text-align: right; font-variant-numeric: tabular-nums; }
.window-note { margin: 14px 0 0; }
.events-head { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; }
.events-student { margin: 0 0 8px; color: var(--ta-ink); font-size: 13px; font-weight: 500; }
.events-disclaimer { margin-top: 10px; }
.timeline { display: grid; gap: 8px; margin: 0; padding: 0; list-style: none; }
.timeline li { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 8px; padding: 7px 10px; border-left: 3px solid var(--ta-line-strong); background: #fafaf7; border-radius: 2px; font-size: 12px; }
.timeline li.blur, .timeline li.autosave_rejected { border-left-color: #b67b25; }
.timeline li.device_switch { border-left-color: var(--ta-info); }
.timeline .time { color: var(--ta-faint); font-family: var(--ta-mono); font-size: 11px; }
.timeline strong { color: var(--ta-ink); font-weight: 500; }
.timeline .detail { color: var(--ta-muted); }
.side-copy { margin: 0 0 10px; color: var(--ta-muted); font-size: 13px; line-height: 1.7; }
.side-copy strong { color: var(--ta-ink); font-weight: 600; }
.error-state { border: 1px solid var(--ta-line); }
.eligibility-list { display: grid; gap: 0; margin: 0 0 14px; }
.eligibility-list > div { display: flex; justify-content: space-between; gap: 16px; padding: 10px 0; border-bottom: 1px solid #e1e4df; font-size: 13px; }
.eligibility-list dt { color: #66706c; }
.eligibility-list dd { margin: 0; color: #222a29; text-align: right; }
.eligibility-reason { margin: 0 0 10px; }
@media (max-width: 1000px) {
  .proctor-grid { grid-template-columns: 1fr; gap: 24px; }
  .proctor-side { padding-left: 0; border-left: 0; padding-top: 20px; border-top: 1px solid var(--ta-line); }
}
@media (max-width: 720px) {
  .proctor-head { flex-direction: column; gap: 14px; }
  .proctor-title h1 { font-size: 27px; }
  .proctor-table th:nth-child(3), .proctor-table td:nth-child(3), .proctor-table th:nth-child(4), .proctor-table td:nth-child(4) { display: none; }
  .proctor-tools { justify-content: flex-start; }
}
</style>
