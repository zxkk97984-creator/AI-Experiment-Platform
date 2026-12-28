<script setup>
// 教师工作台 A01：围绕当前教学班展示考试卡、真实待办任务表、最近提交与公告。
// 数据来自现有 dashboard / courses / offerings / exams / announcements 接口，
// 对新增字段做可选兼容；旧请求结果通过 generation token 丢弃。
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { announcementsAPI } from '../../api/announcements.js'
import { assignmentsAPI } from '../../api/assignments.js'
import { coursesAPI } from '../../api/courses.js'
import { dashboardAPI } from '../../api/dashboard.js'
import { examsAPI } from '../../api/exams.js'
import { offeringsAPI } from '../../api/offerings.js'
import AnnouncementComposer from '../../components/dashboard/AnnouncementComposer.vue'
import AnnouncementPanel from '../../components/dashboard/AnnouncementPanel.vue'
import DashboardAsyncState from '../../components/dashboard/DashboardAsyncState.vue'
import DashboardExamCard from '../../components/dashboard/DashboardExamCard.vue'
import {
  asItems,
  buildTaskRows,
  errorMessage,
  isWritableOffering,
  needsProctorCounts,
  normalizeExamCounts,
  pickCurrentExam,
  positiveId,
  sameId,
  scopedAnnouncements,
  scopedRecentSubmissions,
  scopedWorkItems,
  sumWorkItems,
  withDashboardContext,
} from '../../components/dashboard/dashboardUi.js'
import AppLayout from '../../components/layout/AppLayout.vue'
import TeacherActionMenu from '../../components/teacher/ui/TeacherActionMenu.vue'
import TeacherDialog from '../../components/teacher/ui/TeacherDialog.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import { useAuthStore } from '../../stores/auth.js'
import { useTeacherContext } from '../../stores/teacherContext.js'
import { offeringClassLabel } from '../../utils/offeringLabel.js'
import { parseApiDateTime } from '../../utils/format.js'

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()
const context = useTeacherContext()

// ── Current teaching context ────────────────────────────────────────────

const routeOfferingId = computed(() => positiveId(route.query?.offering_id))

const currentOffering = computed(() => {
  const offerings = Array.isArray(context.state?.offerings) ? context.state.offerings : []
  const routeId = routeOfferingId.value
  if (routeId) {
    // A supplied but stale/unauthorized route offering must not silently fall
    // back to another class from context.
    return offerings.find((item) => sameId(item.id, routeId)) || null
  }
  const active = context.currentOffering?.value
  if (active) return active
  const fallbackId = positiveId(context.state?.offeringId)
  if (fallbackId) return offerings.find((item) => sameId(item.id, fallbackId)) || null
  return null
})

const isReadonly = computed(() => Boolean(context.isReadonly?.value))
const contextFailed = computed(() => Boolean(context.state?.failed) && !currentOffering.value)
const invalidOfferingRoute = computed(() => Boolean(
  routeOfferingId.value && context.state?.ready && !currentOffering.value,
))
const contextLoading = computed(() => Boolean(
  context.state?.loading || (!context.state?.ready && !contextFailed.value),
))

// Route query is the deep-link authority: selecting it updates the shared context.
function syncRouteOffering() {
  const id = routeOfferingId.value
  if (!id) return
  const options = Array.isArray(context.state?.offerings) ? context.state.offerings : []
  if (options.some(item => sameId(item.id, id)) && !sameId(context.state?.offeringId, id)) {
    context.setOffering?.(Number(id))
  }
}
watch(routeOfferingId, syncRouteOffering, { immediate: true })

const offeringTitle = computed(() => {
  const offering = currentOffering.value
  if (!offering) return ''
  return offering.course_title || offering.title || offering.name || '当前教学班'
})
const headingText = computed(() => offeringTitle.value || '教师工作台')
const classNameText = computed(() => (
  offeringClassLabel(currentOffering.value) || '教学班'
))
const offeringCode = computed(() => (
  currentOffering.value?.code || currentOffering.value?.offering_code || ''
))
const studentCountText = computed(() => {
  if (!currentOffering.value) return ''
  const count = currentOffering.value.student_count
  if (count == null || count === '' || !Number.isFinite(Number(count))) return '人数未提供'
  return `${Number(count)} 名学生`
})
const rosterLink = computed(() => (
  currentOffering.value ? `/teacher/offerings/${currentOffering.value.id}` : ''
))
const materialsLink = computed(() => {
  const offering = currentOffering.value
  if (!offering?.course_id) return ''
  return `/teacher/courses/${offering.course_id}/manage?tab=materials&offering_id=${offering.id}`
})

// ── Workbench data state ────────────────────────────────────────────────

const dashboard = ref(null)
const dashboardLoading = ref(true)
const dashboardError = ref(false)
const examList = ref([])
const proctorData = ref(null)
const examsLoading = ref(true)
const examsError = ref(false)
const examsFetchedAt = ref(Date.now())

const publishableCourses = ref([])
const publishableOfferings = ref([])
const targetsLoading = ref(true)
const targetsFailed = ref(false)

const activeTab = ref('pending')
const searchQuery = ref('')
const showComposer = ref(false)
const publishMessage = ref('')
const publishButton = ref(null)
const panelRef = ref(null)
const taskMenuOpen = ref(false)
const unpublishTarget = ref(null)
const unpublishing = ref(false)
const unpublishError = ref('')

let scopeGeneration = 0
let targetsToken = 0
let publishTimer = null
let disposed = false
let stopOfferingWatch = null
let stopStateWatch = null

const canAssignTask = computed(() => Boolean(currentOffering.value) && !isReadonly.value)
const assignDisabledReason = computed(() => {
  if (!currentOffering.value) return '请先选择当前教学班'
  if (isReadonly.value) return '只读状态不可布置任务'
  return ''
})

function go(target) {
  if (typeof target === 'string') {
    if (target === '/teacher' || target.startsWith('/teacher/')) router.push(target)
    return
  }
  if (target && typeof target === 'object' && typeof target.path === 'string'
    && (target.path === '/teacher' || target.path.startsWith('/teacher/'))) {
    router.push(target)
  }
}

function openTaskMenu(event) {
  if (!canAssignTask.value) return
  // A02 menu is owned by the root TeacherTopbar.
  window.dispatchEvent(new CustomEvent('teacher:open-task-menu', {
    detail: { trigger: event.currentTarget },
  }))
}
function onTaskMenuState(event) {
  taskMenuOpen.value = Boolean(event?.detail?.open)
}

// ── Task table ──────────────────────────────────────────────────────────

const scopedItems = computed(() => scopedWorkItems(dashboard.value?.work_items || [], currentOffering.value))
const taskRows = computed(() => buildTaskRows(scopedItems.value, {
  offering: currentOffering.value, readonly: isReadonly.value,
}))
function serverCount(value) {
  if (value == null || value === '') return null
  const number = Number(value)
  return Number.isFinite(number) && number >= 0 ? number : null
}
const gradingTotal = computed(() => (
  serverCount(dashboard.value?.summary?.pending_grading_count)
  ?? sumWorkItems(scopedItems.value, 'pending_grading')
))
const reviewTotal = computed(() => (
  serverCount(dashboard.value?.summary?.pending_review_count)
  ?? sumWorkItems(scopedItems.value, 'review_required')
))
const pendingTotal = computed(() => {
  const total = serverCount(dashboard.value?.summary?.pending_total_count)
  if (total != null) return total
  const overlap = serverCount(dashboard.value?.summary?.pending_overlap_count) ?? 0
  return Math.max(0, gradingTotal.value + reviewTotal.value - overlap)
})
const manualReviewCount = computed(() => {
  const row = (dashboard.value?.pending_breakdown || []).find(item => item.key === 'assignment_manual_review')
  const count = serverCount(row?.count)
  if (count != null) return count
  return taskRows.value.reduce((total, item) => total + item.manualReviewCount, 0)
})
const aiReviewCount = computed(() => {
  const rows = (dashboard.value?.pending_breakdown || []).filter(item => (
    item.key === 'assignment_ai_review' || item.key === 'exam_ai_review'
  ))
  if (rows.length && rows.every(item => serverCount(item.count) != null)) {
    return rows.reduce((total, item) => total + serverCount(item.count), 0)
  }
  return taskRows.value.reduce((total, item) => total + item.aiReviewCount, 0)
})
const tabs = computed(() => [
  { key: 'pending', label: '待处理', count: pendingTotal.value, unit: '份' },
  { key: 'grading', label: '待批改', count: gradingTotal.value, unit: '份' },
  { key: 'review', label: '待复核', count: reviewTotal.value, unit: '份' },
  // The API currently returns a priority preview. Call it what it is and
  // keep the complete paginated queues one click away in unified submissions.
  { key: 'all', label: '近期事项', count: taskRows.value.length, unit: '项' },
])
const tabRows = computed(() => {
  if (activeTab.value === 'pending') return taskRows.value.filter((row) => (
    row.gradingCount > 0 || row.reviewCount > 0
    || row.raw?.kind === 'deadline' || row.raw?.kind === 'exam_release'
  ))
  if (activeTab.value === 'grading') return taskRows.value.filter((row) => row.gradingCount > 0)
  if (activeTab.value === 'review') return taskRows.value.filter((row) => row.reviewCount > 0)
  return taskRows.value
})
const visibleRows = computed(() => {
  const keyword = searchQuery.value.trim().toLocaleLowerCase()
  if (!keyword) return tabRows.value
  return tabRows.value.filter((row) => (
    [row.name, row.typeLabel, row.submissionText, row.pendingText, row.actionLabel]
      .join(' ').toLocaleLowerCase().includes(keyword)
  ))
})
const emptyTaskTitle = computed(() => {
  if (searchQuery.value.trim()) return '没有匹配的任务'
  if (activeTab.value === 'grading') return '暂无待批改任务'
  if (activeTab.value === 'review') return '暂无待复核任务'
  if (activeTab.value === 'pending') return '暂无待处理任务'
  return '暂无任务'
})
const emptyTaskBody = computed(() => (
  searchQuery.value.trim()
    ? '换个关键词，或清空搜索后查看全部任务。'
    : '当前教学班暂时没有需要教师处理的任务。'
))

function onTabKeydown(event, index) {
  const keys = { ArrowRight: 1, ArrowLeft: -1 }
  let nextIndex = null
  if (event.key in keys) nextIndex = (index + keys[event.key] + tabs.value.length) % tabs.value.length
  else if (event.key === 'Home') nextIndex = 0
  else if (event.key === 'End') nextIndex = tabs.value.length - 1
  if (nextIndex == null) return
  event.preventDefault()
  const nextTab = tabs.value[nextIndex]
  activeTab.value = nextTab.key
  nextTick(() => document.getElementById(`task-tab-${nextTab.key}`)?.focus())
}

function showFeedback(message) {
  publishMessage.value = message
  if (publishTimer) window.clearTimeout(publishTimer)
  publishTimer = window.setTimeout(() => { publishMessage.value = '' }, 3500)
}

function handleRowMenuSelect(row, choice) {
  if (!row || !choice || choice.disabled) return
  if (choice.kind === 'unpublish') {
    if (isReadonly.value) return
    unpublishTarget.value = { id: row.raw?.id, name: row.name }
    unpublishError.value = ''
    return
  }
  if (choice.target) go(choice.target)
}

const scopedUnifiedAllLink = computed(() => withDashboardContext(
  '/teacher/submissions/unified?status=all', currentOffering.value,
))
const scopedManualReviewLink = computed(() => withDashboardContext(
  '/teacher/submissions/unified?kind=assignment&status=review_required&review_kind=manual',
  currentOffering.value,
))
const scopedAiReviewLink = computed(() => withDashboardContext(
  '/teacher/ai-grading?status=review_required', currentOffering.value,
))

function closeUnpublish() {
  if (unpublishing.value) return
  unpublishTarget.value = null
  unpublishError.value = ''
}

async function confirmUnpublish() {
  const target = unpublishTarget.value
  if (!target?.id || unpublishing.value || isReadonly.value) return
  unpublishing.value = true
  unpublishError.value = ''
  try {
    await assignmentsAPI.unpublishAssignment(target.id)
    unpublishTarget.value = null
    showFeedback('已取消发布')
    startScopedLoad()
  } catch (error) {
    unpublishError.value = errorMessage(error, '取消发布失败，请稍后重试')
  } finally {
    unpublishing.value = false
  }
}

// ── Exam snapshot ───────────────────────────────────────────────────────

const currentExam = computed(() => pickCurrentExam(
  examList.value, currentOffering.value?.id, examsFetchedAt.value,
))
const examCounts = computed(() => normalizeExamCounts(currentExam.value, proctorData.value))
const proctorTarget = computed(() => {
  const exam = currentExam.value
  if (!exam?.id) return ''
  return withDashboardContext(`/teacher/exams/${exam.id}/proctor`, currentOffering.value)
})
function openProctor() {
  if (proctorTarget.value) go(proctorTarget.value)
}

// ── Recent submissions / announcements ──────────────────────────────────

const scoreFmt = new Intl.NumberFormat('zh-CN', {
  useGrouping: false, minimumFractionDigits: 1, maximumFractionDigits: 2,
})
const timeFmt = new Intl.DateTimeFormat('zh-CN', {
  month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit',
})
const workStatusMap = {
  pending_grading: { label: '待评分', tone: 'is-warn' },
  review_required: { label: '待复核', tone: 'is-info' },
  pending_release: { label: '待发布', tone: '' },
  graded: { label: '已评分', tone: 'is-green' },
  failed: { label: '失败', tone: 'is-danger' },
}
const recentSubmissions = computed(() => (
  scopedRecentSubmissions(dashboard.value?.recent_submissions || [], currentOffering.value).slice(0, 10)
))
const visibleAnnouncements = computed(() => (
  scopedAnnouncements(dashboard.value?.announcements || [], currentOffering.value)
))

function submissionStatus(row) {
  return workStatusMap[row?.status] || { label: row?.status || '—', tone: '' }
}
function submissionScore(row) {
  if (row?.score != null) return scoreFmt.format(row.score)
  if (row?.ai_score != null) return `AI ${scoreFmt.format(row.ai_score)}`
  return '—'
}
function testsText(row) {
  if (!(row?.tests_total > 0)) return '—'
  return `${row.tests_passed ?? '—'} / ${row.tests_total}`
}
function formatSubmissionTime(value) {
  if (!value) return ''
  const date = parseApiDateTime(value)
  return Number.isNaN(date.getTime()) ? '' : timeFmt.format(date)
}
function recentTarget(row) {
  return withDashboardContext(row?.route, currentOffering.value)
}
function openRecent(row) {
  const target = recentTarget(row)
  if (target) go(target)
}

async function markRead(notice) {
  if (!notice || notice.is_read) return
  const generation = scopeGeneration
  try {
    await announcementsAPI.markRead(notice.id)
    if (generation !== scopeGeneration || !dashboard.value) return
    const current = dashboard.value.announcements || []
    if (!current.some((item) => item.id === notice.id && !item.is_read)) return
    const summary = dashboard.value.summary || {}
    const nextSummary = { ...summary }
    if (Number.isFinite(Number(summary.unread_announcement_count))) {
      nextSummary.unread_announcement_count = Math.max(0, Number(summary.unread_announcement_count) - 1)
    }
    dashboard.value = {
      ...dashboard.value,
      summary: nextSummary,
      announcements: current.map((item) => (item.id === notice.id ? { ...item, is_read: true } : item)),
    }
  } catch {
    // Keep the unread state on failure so the teacher can retry later.
  }
}

// ── Announcement publish targets (authorization comes from the server) ──

function ownsCourse(course) {
  if (!course) return false
  if (course.can_manage === false || course.can_write === false || course.read_only === true) return false
  // New /courses context: can_manage means owner (or admin); can_write also
  // excludes closed terms. Fall back to the owner id for older payloads.
  if (course.can_manage === true || course.can_write === true) return true
  return auth.user?.id != null && course.teacher_id != null && sameId(course.teacher_id, auth.user.id)
}
function toCourseTarget(course) {
  return {
    id: course.id,
    title: course.title || '未命名课程',
    code: course.code || '',
    teacher_id: course.teacher_id ?? null,
    teacher_name: course.teacher_name || '',
    term_name: course.term_name || '',
    term_status: course.term_status || '',
  }
}
function toOfferingTarget(offering) {
  return {
    id: offering.id,
    course_id: offering.course_id,
    course_title: offering.course_title || offering.title || '',
    course_code: offering.course_code || '',
    course_owner_name: offering.course_owner_name || '',
    teacher_name: offering.teacher_name || '',
    class_name: offering.class_name || offering.name || '',
    class_code: offering.class_code || offering.teaching_class_code || '',
    code: offering.code || offering.offering_code || '',
    term_name: offering.term_name || '',
    term_status: offering.term_status || '',
    student_count: offering.student_count ?? null,
  }
}

async function loadTargets() {
  const token = ++targetsToken
  targetsLoading.value = true
  targetsFailed.value = false
  const [coursesResult, optionsResult] = await Promise.allSettled([
    coursesAPI.list({ page: 1, page_size: 100, sort_by: 'title' }),
    offeringsAPI.options(),
  ])
  if (disposed || token !== targetsToken) return

  let courses = []
  if (coursesResult.status === 'fulfilled') {
    courses = asItems(coursesResult.value?.data)
      .filter(ownsCourse)
      .map(toCourseTarget)
  }

  let offerings = []
  if (optionsResult.status === 'fulfilled') {
    offerings = asItems(optionsResult.value?.data)
      .filter((offering) => isWritableOffering(offering, auth.user?.id))
      .map(toOfferingTarget)
  } else if (coursesResult.status === 'fulfilled') {
    // Legacy fallback: the context store already loaded the caller's offerings.
    const fallback = Array.isArray(context.state?.offerings) ? context.state.offerings : []
    offerings = fallback
      .filter((offering) => isWritableOffering(offering, auth.user?.id))
      .map(toOfferingTarget)
  }

  publishableCourses.value = courses
  publishableOfferings.value = offerings
  targetsFailed.value = (
    (coursesResult.status === 'rejected' || optionsResult.status === 'rejected')
    && !courses.length && !offerings.length
  )
  targetsLoading.value = false
}

const canPublish = computed(() => (
  !isReadonly.value
  && !targetsLoading.value
  && (publishableCourses.value.length > 0 || publishableOfferings.value.length > 0)
))
const publishDisabledReason = computed(() => {
  if (isReadonly.value) return '只读状态不可发布公告'
  if (targetsLoading.value) return '正在加载可发布范围…'
  if (targetsFailed.value) return '可发布范围加载失败，请刷新重试'
  if (!publishableCourses.value.length && !publishableOfferings.value.length) {
    return '当前账号没有可发布公告的课程或教学班'
  }
  return ''
})

function openComposer() {
  if (!canPublish.value) return
  publishMessage.value = ''
  showComposer.value = true
}
function restorePublishFocus() {
  nextTick(() => publishButton.value?.focus())
}
function onCloseComposer() {
  showComposer.value = false
  restorePublishFocus()
}
function onPublished() {
  showComposer.value = false
  publishMessage.value = '公告已发布'
  if (publishTimer) window.clearTimeout(publishTimer)
  publishTimer = window.setTimeout(() => { publishMessage.value = '' }, 3500)
  startScopedLoad()
  restorePublishFocus()
}

// ── Loading orchestration with stale-response protection ────────────────

async function fetchDashboard(generation, offering) {
  if (!offering) return
  const params = { offering_id: offering.id }
  const termId = positiveId(offering.academic_term_id ?? offering.term_id ?? context.state?.termId)
  if (termId) params.academic_term_id = Number(termId)
  if (offering.course_id != null) params.course_id = Number(offering.course_id)
  try {
    const { data } = await dashboardAPI.teacher(params)
    if (disposed || generation !== scopeGeneration) return
    dashboard.value = data || {}
  } catch {
    if (!disposed && generation === scopeGeneration) dashboardError.value = true
  } finally {
    if (!disposed && generation === scopeGeneration) dashboardLoading.value = false
  }
}

async function fetchExams(generation, offering) {
  if (!offering) {
    examList.value = []
    examsLoading.value = false
    return
  }
  const params = {
    offering_id: offering.id,
    page: 1,
    page_size: 100,
    sort: 'updated_desc',
  }
  if (offering.course_id != null) params.course_id = offering.course_id
  const termId = positiveId(offering.academic_term_id ?? offering.term_id ?? context.state?.termId)
  if (termId) params.academic_term_id = Number(termId)
  try {
    const { data } = await examsAPI.list(params)
    if (disposed || generation !== scopeGeneration) return
    examsFetchedAt.value = Date.now()
    examList.value = asItems(data)
    const picked = pickCurrentExam(examList.value, offering.id, examsFetchedAt.value)
    if (picked && needsProctorCounts(picked)) {
      try {
        const proctor = await examsAPI.getProctor(picked.id)
        if (!disposed && generation === scopeGeneration) proctorData.value = proctor?.data || null
      } catch {
        if (!disposed && generation === scopeGeneration) proctorData.value = null
      }
    }
  } catch {
    if (!disposed && generation === scopeGeneration) examsError.value = true
  } finally {
    if (!disposed && generation === scopeGeneration) examsLoading.value = false
  }
}

async function startScopedLoad() {
  const generation = ++scopeGeneration
  dashboard.value = null
  dashboardError.value = false
  dashboardLoading.value = true
  examList.value = []
  proctorData.value = null
  examsError.value = false
  examsLoading.value = true
  const offering = currentOffering.value ? { ...currentOffering.value } : null
  if (!offering) {
    // No class selected: only guidance is shown. Do not request or retain
    // global recent submissions, announcements, counts or exam details.
    dashboardLoading.value = false
    examsLoading.value = false
    return
  }
  await Promise.allSettled([fetchDashboard(generation, offering), fetchExams(generation, offering)])
}

function retryAll() {
  if (targetsFailed.value) loadTargets()
  startScopedLoad()
}

async function retryContext() {
  try {
    await context.load?.(true)
  } catch { /* failure is reflected in contextFailed */ }
  if (!disposed) startScopedLoad()
}

onMounted(async () => {
  window.addEventListener('teacher:task-menu-state', onTaskMenuState)
  loadTargets()
  try {
    await context.load?.()
  } catch { /* store exposes failed state */ }
  if (disposed) return
  syncRouteOffering()
  startScopedLoad()
  stopOfferingWatch = watch(
    () => currentOffering.value?.id ?? null,
    (id, previous) => { if (id !== previous) startScopedLoad() },
  )
  stopStateWatch = watch(
    () => context.state?.offeringId,
    (id) => {
      const normalized = positiveId(id)
      if (!normalized || disposed) return
      if (route.path !== '/teacher' || routeOfferingId.value === normalized) return
      if (typeof router.replace !== 'function') return
      router.replace({ path: '/teacher', query: { ...route.query, offering_id: normalized } })
    },
  )
})

onBeforeUnmount(() => {
  disposed = true
  window.removeEventListener('teacher:task-menu-state', onTaskMenuState)
  scopeGeneration += 1
  targetsToken += 1
  stopOfferingWatch?.()
  stopStateWatch?.()
  if (publishTimer) window.clearTimeout(publishTimer)
})
</script>

<template>
  <AppLayout content-mode="list">
    <div class="teacher-dashboard ta-page">
      <header class="dash-head">
        <div class="dash-heading">
          <div class="dash-title-row">
            <h1 class="ta-page-title dash-title">{{ headingText }}</h1>
            <span v-if="isReadonly && currentOffering" class="ta-badge is-warn readonly-badge">只读</span>
          </div>
          <div v-if="currentOffering" class="dash-meta">
            <span class="meta-item class-name">{{ classNameText }}</span>
            <span v-if="offeringCode" class="meta-item offering-code">{{ offeringCode }}</span>
            <span class="meta-item student-count">{{ studentCountText }}</span>
            <span class="meta-links">
              <button type="button" class="meta-link" @click="go(rosterLink)">班级名单</button>
              <button type="button" class="meta-link" @click="go(materialsLink)">课程资料</button>
              <button
                ref="publishButton"
                type="button"
                class="meta-link publish-btn"
                :disabled="!canPublish"
                :title="publishDisabledReason || '发布公告'"
                @click="openComposer"
              >发公告</button>
            </span>
          </div>
          <p v-else-if="!contextLoading" class="dash-meta dash-meta-empty">
            <span>{{ invalidOfferingRoute ? '所选教学班不存在或无权访问，请重新选择。' : contextFailed ? '未能读取你的教学班。' : '请先从左侧选择教学班，工作台会围绕该教学班展示任务、考试与公告。' }}</span>
          </p>
        </div>
        <div class="dash-actions">
          <button
            ref="taskButton"
            type="button"
            class="ta-btn ta-btn-primary task-btn"
            :disabled="!canAssignTask"
            :title="assignDisabledReason || '布置任务'"
            aria-haspopup="menu"
            aria-controls="teacher-task-menu"
            :aria-expanded="taskMenuOpen"
            @click="openTaskMenu"
          >
            <span aria-hidden="true" class="task-plus">＋</span><span>布置任务</span>
            <AppIcon name="chevron-down" :size="16" />
          </button>
        </div>
      </header>

      <p v-if="publishMessage" class="publish-toast" role="status" aria-live="polite">{{ publishMessage }}</p>

      <section v-if="currentOffering" class="exam-section" aria-label="当前考试">
        <DashboardExamCard
          :exam="currentExam"
          :counts="examCounts"
          :loading="examsLoading"
          :error="examsError"
          :updated-at="examsFetchedAt"
          @retry="retryAll"
          @proctor="openProctor"
        />
      </section>

      <div v-if="dashboardError" class="dash-error-block">
        <DashboardAsyncState error="工作台数据加载失败" @retry="retryAll" />
      </div>

      <template v-if="!dashboardError">
        <div v-if="!currentOffering" class="offering-empty ta-empty">
          <template v-if="contextLoading">
            <strong role="status">正在加载教学班…</strong>
          </template>
          <template v-else-if="contextFailed">
            <strong>教学班加载失败</strong>
            <p>暂时无法读取你的学期与教学班，请重试。</p>
            <button type="button" class="ta-btn retry-context-btn" @click="retryContext">重试</button>
          </template>
          <template v-else-if="invalidOfferingRoute">
            <strong>所选教学班不存在或无权访问</strong>
            <p>链接中的教学班已失效，或不属于当前教师账号。请从左侧重新选择。</p>
            <button type="button" class="ta-btn" @click="go('/teacher/offerings')">重新选择教学班</button>
          </template>
          <template v-else>
            <strong>请选择当前教学班</strong>
            <p>工作台的任务、考试与公告将围绕所选教学班展示。</p>
            <button type="button" class="ta-btn" @click="go('/teacher/offerings')">前往教学班目录</button>
          </template>
        </div>

        <section v-if="currentOffering" class="tasks-section" aria-labelledby="tasks-heading">
            <h2 id="tasks-heading" class="sr-only">当前教学班任务</h2>
            <div class="tasks-bar">
              <div class="ta-tabs task-tabs" role="tablist" aria-label="任务筛选">
                <button
                  v-for="(tab, index) in tabs"
                  :id="`task-tab-${tab.key}`"
                  :key="tab.key"
                  type="button"
                  role="tab"
                  class="ta-tab task-tab"
                  :class="{ 'is-active': activeTab === tab.key }"
                  :aria-selected="activeTab === tab.key"
                  aria-controls="task-panel"
                  :tabindex="activeTab === tab.key ? 0 : -1"
                  @click="activeTab = tab.key"
                  @keydown="onTabKeydown($event, index)"
                >
                  <span>{{ tab.label }}</span><span class="tab-count">{{ dashboardLoading || dashboardError ? '—' : `${tab.count} ${tab.unit}` }}</span>
                </button>
              </div>
              <label class="task-search">
                <AppIcon name="search" :size="18" />
                <input
                  v-model="searchQuery"
                  type="search"
                  placeholder="搜索任务"
                  aria-label="搜索当前教学班任务"
                  autocomplete="off"
                />
              </label>
            </div>

            <div v-if="dashboard?.work_items_truncated" class="truncation-note" role="status">
              <span>后端仅返回优先展示的近期事项预览；上方待批改、待复核份数来自当前教学班的完整范围。更多事项请前往统一提交与评分中心。</span>
              <button type="button" class="ta-link truncation-link" @click="go(scopedUnifiedAllLink)">查看完整待办列表</button>
            </div>

            <div v-if="currentOffering && !dashboardLoading && !dashboardError && !isReadonly && (aiReviewCount > 0 || manualReviewCount > 0)" class="review-queue-entry">
              <button v-if="manualReviewCount > 0" type="button" class="ta-link" data-testid="offering-manual-review-queue"
                @click="go(scopedManualReviewLink)">
                查看本班待人工评定（{{ manualReviewCount }} 份）
              </button>
              <button type="button" class="ta-link" data-testid="offering-review-queue"
                v-if="aiReviewCount > 0" @click="go(scopedAiReviewLink)">
                查看本班全部 AI 待复核（{{ aiReviewCount }} 份）
              </button>
            </div>
            <div id="task-panel" role="tabpanel" :aria-labelledby="`task-tab-${activeTab}`">
              <DashboardAsyncState
                :loading="dashboardLoading"
                :error="false"
                :empty="!visibleRows.length"
                :empty-title="emptyTaskTitle"
                :empty-body="emptyTaskBody"
              >
                <div class="table-scroll">
                  <table class="ta-table task-table">
                    <caption class="sr-only">当前教学班任务列表</caption>
                    <thead>
                      <tr>
                        <th scope="col" class="col-type">类型</th>
                        <th scope="col">任务名</th>
                        <th scope="col" class="col-time">截止时间</th>
                        <th scope="col" class="col-submit">提交情况</th>
                        <th scope="col" class="col-pending">尚待处理</th>
                        <th scope="col" class="col-action">操作</th>
                        <th scope="col" class="col-more" aria-label="更多操作"></th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr v-for="row in visibleRows" :key="row.key">
                        <td class="col-type" data-label="类型">{{ row.typeLabel }}</td>
                        <td data-label="任务名" class="col-name"><span class="task-name" :title="row.name">{{ row.name }}</span></td>
                        <td data-label="截止时间" class="task-time">{{ row.deadlineText }}</td>
                        <td data-label="提交情况" class="task-submit">{{ row.submissionText }}</td>
                        <td data-label="尚待处理" class="task-pending">{{ row.pendingText }}</td>
                        <td data-label="操作" class="col-action">
                          <div class="row-actions">
                            <button
                              v-for="action in row.actions"
                              :key="action.key"
                              type="button"
                              class="row-action"
                              :class="{ 'is-manual': action.label === '人工评定' }"
                              :disabled="action.disabled"
                              :title="action.title"
                              :aria-label="`${action.label}：${row.name}`"
                              @click.stop="go(action.target)"
                            >{{ action.label }}</button>
                          </div>
                        </td>
                        <td class="col-more" data-label="更多操作" @click.stop>
                          <TeacherActionMenu
                            :items="row.menuItems"
                            :label="`更多操作：${row.name}`"
                            trigger-class="ta-icon-button row-more-btn"
                            @select="(choice) => handleRowMenuSelect(row, choice)"
                          />
                        </td>
                      </tr>
                    </tbody>
                  </table>
                </div>
                <div class="task-foot">
                  <span>
                    {{ activeTab === 'all' ? '近期事项预览' : '当前筛选' }} {{ visibleRows.length }} 项
                    <template v-if="activeTab === 'all' && dashboard?.work_items_total != null">· 范围内共 {{ dashboard.work_items_total }} 项</template>
                  </span>
                  <button type="button" class="ta-link task-foot-link" @click="go(scopedUnifiedAllLink)">完整任务列表</button>
                </div>
              </DashboardAsyncState>
            </div>
        </section>

        <div v-if="currentOffering" class="dash-lower">
          <section class="recent-section" aria-labelledby="recent-heading">
            <div class="section-head">
              <h2 id="recent-heading" class="section-title">最近提交</h2>
              <div class="section-links">
                <button type="button" class="ta-link section-link" @click="go('/teacher/practice/leaderboard')">练习排行榜</button>
                <button type="button" class="ta-link section-link" @click="go('/teacher/submissions/unified')">查看全部</button>
              </div>
            </div>
            <DashboardAsyncState
              :loading="dashboardLoading"
              :error="false"
              :empty="!recentSubmissions.length"
              empty-title="暂无提交"
              empty-body="学生提交实验、作业或考试后，记录会出现在这里。"
            >
              <div class="table-scroll">
                <table class="ta-table recent-table">
                  <caption class="sr-only">最近提交</caption>
                  <thead>
                    <tr>
                      <th scope="col">学生</th>
                      <th scope="col">实验 / 作业</th>
                      <th scope="col">状态</th>
                      <th scope="col">测试</th>
                      <th scope="col">得分</th>
                      <th scope="col">提交时间</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr
                      v-for="row in recentSubmissions"
                      :key="`${row.kind}-${row.id}`"
                      class="recent-row"
                      tabindex="0"
                      @click="openRecent(row)"
                      @keydown.enter.prevent="openRecent(row)"
                      @keydown.space.prevent="openRecent(row)"
                    >
                      <td data-label="学生"><strong>{{ row.student_name || '未命名学生' }}</strong><small>{{ row.student_no || '—' }}</small></td>
                      <td data-label="实验 / 作业"><strong>{{ row.entry_title || '未命名任务' }}</strong><small>{{ row.course_title || '—' }}</small></td>
                      <td data-label="状态"><span class="ta-badge" :class="submissionStatus(row).tone">{{ submissionStatus(row).label }}</span></td>
                      <td data-label="测试" class="is-numeric">{{ testsText(row) }}</td>
                      <td data-label="得分" class="is-numeric score-cell">{{ submissionScore(row) }}</td>
                      <td data-label="提交时间" class="submission-time">{{ formatSubmissionTime(row.submitted_at) }}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </DashboardAsyncState>
          </section>

          <section class="announcement-section" aria-labelledby="announcement-heading">
            <div class="section-head">
              <h2 id="announcement-heading" class="section-title">公告</h2>
              <div class="section-links">
                <button type="button" class="ta-link section-link" @click="go('/teacher/notifications')">通知中心</button>
                <button
                  v-if="targetsFailed && !isReadonly"
                  type="button"
                  class="ta-link section-link retry-targets-btn"
                  @click="loadTargets"
                >重试加载发布范围</button>
                <button
                  v-if="!isReadonly"
                  type="button"
                  class="ta-link section-link"
                  :disabled="!canPublish"
                  :title="publishDisabledReason || '发布公告'"
                  @click="openComposer"
                >发布公告</button>
                <span v-else class="readonly-note">只读 · 不可发布公告</span>
              </div>
            </div>
            <AnnouncementPanel
              ref="panelRef"
              :announcements="visibleAnnouncements"
              :loading="dashboardLoading"
              :error="false"
              :can-publish="false"
              :show-header="false"
              @mark-read="markRead"
              @retry="retryAll"
            />
          </section>
        </div>
      </template>

      <AnnouncementComposer
        v-if="showComposer"
        :courses="publishableCourses"
        :offerings="publishableOfferings"
        :default-course-id="currentOffering?.course_id ?? null"
        :default-offering-id="currentOffering?.id ?? null"
        @close="onCloseComposer"
        @published="onPublished"
      />

      <TeacherDialog
        :model-value="Boolean(unpublishTarget)"
        title="取消发布"
        size="confirm"
        :busy="unpublishing"
        :close-on-backdrop="false"
        @update:model-value="(value) => { if (!value) closeUnpublish() }"
      >
        <p v-if="unpublishTarget" class="unpublish-copy">
          取消发布后学生将立即无法查看作业「{{ unpublishTarget.name }}」，作业将回到草稿状态。确定取消发布？
        </p>
        <p v-if="unpublishError" class="ta-alert is-danger unpublish-error" role="alert">{{ unpublishError }}</p>
        <template #footer>
          <button type="button" class="ta-btn" data-cancel :disabled="unpublishing" @click="closeUnpublish">取消</button>
          <button type="button" class="ta-btn ta-btn-danger" :disabled="unpublishing" @click="confirmUnpublish">
            {{ unpublishing ? '处理中…' : '确认取消发布' }}
          </button>
        </template>
      </TeacherDialog>
    </div>
  </AppLayout>
</template>

<style scoped>
.teacher-dashboard {
  width: 100%;
  min-width: 0;
  color: var(--ta-ink, #222a29);
  font-family: var(--ta-body-font, "Noto Sans SC", "Microsoft YaHei", sans-serif);
}
.dash-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 24px; padding-bottom: 24px; border-bottom: 1px solid var(--ta-line-strong, #cfd5cf); }
.dash-heading { min-width: 0; }
.dash-title-row { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.dash-title { margin: 0; font: 600 32px/1.25 var(--ta-title-font, Georgia, "Noto Serif SC", SimSun, serif); letter-spacing: -.015em; color: #202827; overflow-wrap: anywhere; }
.readonly-badge { flex: none; }
.dash-meta { display: flex; flex-wrap: wrap; align-items: center; margin: 8px 0 0; color: var(--ta-muted, #66706c); font-size: 14px; line-height: 1.8; }
.dash-meta > * + *::before { content: ""; display: inline-block; width: 1px; height: 13px; margin: 0 14px 0 0; background: var(--ta-line-strong, #cfd5cf); vertical-align: -2px; }
.dash-meta > .meta-item { white-space: nowrap; }
.meta-links { display: inline-flex; flex-wrap: wrap; align-items: center; gap: 4px 18px; }
.meta-link { min-height: 32px; padding: 0; border: 0; background: transparent; color: #33423e; font: inherit; font-size: 14px; line-height: 1.6; cursor: pointer; white-space: nowrap; }
.meta-link:hover:not(:disabled) { color: var(--ta-green, #136548); text-decoration: underline; text-underline-offset: 4px; }
.meta-link:disabled { color: var(--ta-faint, #8a938f); cursor: not-allowed; }
.dash-meta-empty { margin-top: 8px; }
.dash-meta-empty::before { display: none; }
.dash-actions { flex: none; padding-top: 4px; }
.task-btn { min-width: 142px; height: 37px; padding-inline: 16px; font-size: 14px; }
.task-plus { font-size: 17px; line-height: 1; font-weight: 500; }
.publish-toast { margin: 12px 0 0; padding: 9px 14px; border-left: 3px solid var(--ta-green, #136548); background: #eef4ef; color: #28483c; font-size: 13px; }
.dash-error-block { padding: 20px 0; }

.exam-section { padding: 18px 0 20px; border-bottom: 1px solid var(--ta-line-strong, #cfd5cf); }

.tasks-section { padding-top: 8px; }
.tasks-bar { display: flex; align-items: flex-end; justify-content: space-between; gap: 18px; border-bottom: 1px solid var(--ta-line-strong, #cfd5cf); }
.task-tabs { flex: 1; min-width: 0; gap: 30px; border-bottom: 0; }
.task-tab { min-height: 44px; padding: 5px 1px 0; font-size: 15px; }
.task-tab .tab-count { color: var(--ta-muted, #66706c); font-size: 13px; font-weight: 400; font-variant-numeric: tabular-nums; }
.task-tab.is-active .tab-count { color: var(--ta-green, #136548); }
.task-search { flex: none; display: inline-flex; align-items: center; align-self: center; gap: 7px; width: 176px; padding: 4px 0; color: var(--ta-muted, #66706c); }
.task-search input { width: 100%; min-width: 0; height: 32px; padding: 0; border: 0; outline: 0; background: transparent; color: var(--ta-ink, #222a29); font: inherit; font-size: 14px; }
.task-search input::placeholder { color: var(--ta-muted, #66706c); }
.task-search:focus-within { box-shadow: 0 1px 0 var(--ta-green, #136548); }
.task-search input:focus-visible { outline: none; }
.task-search input::-webkit-search-cancel-button { cursor: pointer; }

.table-scroll { width: 100%; overflow-x: auto; }
.task-table { width: 100%; min-width: 860px; border-collapse: collapse; }
.task-table th { height: 42px; padding: 0 16px; border-bottom: 1px solid var(--ta-line, #e1e4df); background: #f6f6f2; color: #37433f; font-size: 13px; font-weight: 500; text-align: left; white-space: nowrap; }
.task-table td { height: 54px; padding: 0 16px; border-bottom: 1px solid var(--ta-line, #e1e4df); color: var(--ta-ink, #222a29); font-size: 14px; line-height: 1.5; vertical-align: middle; }
.task-table tbody tr:hover { background: #fafaf7; }
.task-table th:first-child, .task-table td:first-child { padding-left: 16px; }
.col-type { width: 76px; color: var(--ta-muted, #66706c) !important; white-space: nowrap; }
.col-name { min-width: 190px; }
.task-name { display: block; color: #202827; font-weight: 500; overflow-wrap: anywhere; }
.task-time { color: #3d4a46; white-space: nowrap; font-variant-numeric: tabular-nums; }
.task-submit, .task-pending { color: #3d4a46; }
.task-pending { white-space: nowrap; }
.col-action { min-width: 96px; text-align: left; white-space: nowrap; }
.row-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 2px 12px; }
.row-actions .row-action.is-manual { color: #8a4b08; font-weight: 600; }
.task-table th.col-more, .task-table td.col-more { width: 52px; padding-left: 0; padding-right: 10px; text-align: right; white-space: nowrap; }
.row-action { display: inline-flex; align-items: center; height: 36px; min-height: 36px; padding: 0 2px; border: 0; background: transparent; color: var(--ta-green, #136548); font: inherit; font-size: 14px; font-weight: 500; line-height: 1; vertical-align: middle; cursor: pointer; }
.row-action:hover:not(:disabled) { color: var(--ta-green-hover, #0e5239); text-decoration: underline; text-underline-offset: 4px; }
.row-action:disabled { color: var(--ta-faint, #8a938f); cursor: not-allowed; text-decoration: none; }
.col-more :deep(.ta-action-menu-anchor) { vertical-align: middle; }
.col-more :deep(.row-more-btn) { width: 36px; height: 36px; display: inline-grid; place-items: center; padding: 0; color: #36433f; border-radius: 4px; }
.col-more :deep(.row-more-btn:hover), .col-more :deep(.row-more-btn[aria-expanded="true"]) { background: #eef1ec; color: var(--ta-green, #136548); }
.truncation-note { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 4px 16px; margin-top: 10px; padding: 9px 14px; border-left: 3px solid #b67b25; background: var(--ta-warm, #fff6df); color: #694817; font-size: 12px; line-height: 1.6; }
.review-queue-entry { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 4px 20px; margin: 8px 0; }
.review-queue-entry .ta-link { min-height: 36px; }
.truncation-link { min-height: 28px; padding: 0; font-size: 12px; white-space: nowrap; }
.task-foot { display: flex; align-items: center; justify-content: space-between; gap: 16px; padding: 16px; color: var(--ta-muted, #66706c); font-size: 13px; }
.task-foot-link { min-height: 32px; padding: 0; font-size: 13px; white-space: nowrap; }
.task-table tbody tr:last-child td { border-bottom: 1px solid var(--ta-line, #e1e4df); }

.dash-lower { display: grid; grid-template-columns: minmax(0, 1.45fr) minmax(320px, .85fr); gap: 34px; margin-top: 38px; padding-top: 28px; border-top: 1px solid var(--ta-line, #e1e4df); align-items: start; }
.section-head { display: flex; align-items: baseline; justify-content: space-between; gap: 14px; margin-bottom: 10px; }
.section-title { margin: 0; font: 600 21px/1.35 var(--ta-title-font, Georgia, "Noto Serif SC", SimSun, serif); color: #202827; }
.section-links { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 4px 14px; }
.section-links .section-link { min-height: 32px; padding: 0; color: var(--ta-green); font-size: 14px; font-weight: 500; white-space: nowrap; }
.section-links .section-link:disabled { color: var(--ta-faint, #8a938f); cursor: not-allowed; text-decoration: none; }
.readonly-note { color: var(--ta-warn, #9a5a16); font-size: 12px; white-space: nowrap; }
.recent-table { width: 100%; min-width: 560px; border-collapse: collapse; }
.recent-table th { height: 38px; padding: 0 10px; border-bottom: 1px solid var(--ta-line-strong, #cfd5cf); background: transparent; color: var(--ta-muted, #66706c); font-size: 12px; font-weight: 500; text-align: left; white-space: nowrap; }
.recent-table td { height: 54px; padding: 8px 10px; border-bottom: 1px solid var(--ta-line, #e1e4df); font-size: 13px; vertical-align: middle; }
.recent-table td strong { display: block; font-size: 14px; font-weight: 500; color: #202827; }
.recent-table td small { display: block; margin-top: 2px; color: var(--ta-muted, #66706c); font-size: 12px; }
.recent-row { cursor: pointer; }
.recent-row:hover, .recent-row:focus-visible { background: #fafaf7; outline: none; }
.recent-row:focus-visible { box-shadow: inset 0 0 0 2px var(--ta-green, #136548); }
.recent-table .is-numeric { font-family: var(--ta-mono, Consolas, monospace); font-variant-numeric: tabular-nums; white-space: nowrap; }
.recent-table .score-cell { font-weight: 600; }
.submission-time { color: var(--ta-muted, #66706c); white-space: nowrap; font-size: 12px; }
.unpublish-copy { margin: 0; color: var(--ta-ink, #222a29); line-height: 1.8; }
.unpublish-error { margin: 12px 0 0; }
.offering-empty { min-height: 260px; border: 1px solid var(--ta-line, #e1e4df); background: #fafaf8; }
.offering-empty .ta-btn { margin-top: 8px; }

@media (max-width: 1180px) {
  .dash-lower { grid-template-columns: 1fr; gap: 30px; }
}
@media (max-width: 900px) {
  .dash-head { gap: 16px; }
  .dash-title { font-size: 28px; }
  .dash-meta { gap: 2px 0; }
  .dash-meta > * + *::before { margin-right: 10px; }
  .meta-links { margin-left: 10px; gap: 4px 14px; }
}
@media (max-width: 720px) {
  .dash-head { flex-direction: column; gap: 14px; padding-bottom: 18px; }
  .dash-title { font-size: 26px; }
  .dash-actions { width: 100%; padding-top: 0; }
  .task-btn { width: 100%; min-height: 44px; }
  .section-head { flex-wrap: wrap; align-items: flex-start; gap: 4px 14px; }
  .section-links { justify-content: flex-start; }
  .section-links .section-link { min-height: 44px; }
  .dash-meta > * + *::before { display: none; }
  .dash-meta { gap: 2px 12px; font-size: 13px; }
  .meta-links { margin-left: 0; gap: 2px 16px; flex-basis: 100%; }
  .meta-link { min-height: 44px; }
  .tasks-bar { flex-direction: column; align-items: stretch; gap: 4px; padding-bottom: 6px; }
  .task-tabs { width: 100%; gap: 22px; }
  .task-tab { min-height: 44px; font-size: 14px; }
  .task-search { width: 100%; padding: 4px 2px; }
  .task-search input { min-height: 40px; }
  .table-scroll { overflow-x: visible; }
  .task-table, .recent-table { min-width: 0; }
  .task-table thead, .recent-table thead { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0, 0, 0, 0); white-space: nowrap; border: 0; }
  .task-table, .task-table tbody, .task-table tr, .task-table td,
  .recent-table, .recent-table tbody, .recent-table tr, .recent-table td { display: block; width: 100%; }
  .task-table tr, .recent-table tr { padding: 10px 0; border-bottom: 1px solid var(--ta-line, #e1e4df); }
  .task-table td, .recent-table td { display: flex; align-items: baseline; justify-content: space-between; gap: 16px; height: auto; padding: 5px 2px; border: 0; text-align: right; white-space: normal; }
  .task-table td::before, .recent-table td::before { content: attr(data-label); flex: none; color: var(--ta-muted, #66706c); font-size: 12px; font-weight: 400; text-align: left; }
  .task-table .col-type { width: auto; }
  .task-table td.col-more { width: auto; padding: 0 2px 6px; justify-content: flex-end; }
  .task-name { text-align: right; }
  .task-time { white-space: normal; }
  .row-action { min-height: 44px; min-width: 64px; text-align: right; }
  .row-actions { justify-content: flex-end; }
  .col-more :deep(.row-more-btn) { width: 44px; height: 44px; }
  .task-foot { padding: 14px 2px; }
  .recent-table td strong, .recent-table td small { text-align: right; }
  .recent-table td[data-label="状态"], .recent-table td[data-label="测试"], .recent-table td[data-label="得分"] { align-items: center; }
  .task-table tbody tr:last-child td, .recent-table tbody tr:last-child td { border-bottom: 0; }
  .task-table tbody tr:hover, .recent-row:hover { background: transparent; }
  .task-foot { flex-wrap: wrap; gap: 4px 12px; }
}
@media (prefers-reduced-motion: reduce) {
  .recent-row { scroll-behavior: auto; }
}
</style>
