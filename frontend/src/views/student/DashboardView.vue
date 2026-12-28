<script setup>
// 学生学习首页（S01 / S56）：
// 以当前选中学期、课程与教学班（useStudentContext）为核心；未显式选课时展示全部课程总览，
// 不静默代用户选定第一教学班。切换课程/教学班时整体刷新并隔离迟到响应（S-T01）。
// “待完成 / 已提交 / 全部任务”基于 assignments/exams/offerings/experiments 完整接口组合，
// 不把截断的 priority_items 当作完整历史；任意子请求失败均明示并提供局部重试。

import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import WsDrawer from '../../components/workspace/WsDrawer.vue'
import WsSelect from '../../components/workspace/WsSelect.vue'
import { accountAPI } from '../../api/accountManagement.js'
import { announcementsAPI } from '../../api/announcements.js'
import { assignmentsAPI } from '../../api/assignments.js'
import { coursesAPI } from '../../api/courses.js'
import { dashboardAPI } from '../../api/dashboard.js'
import { examsAPI } from '../../api/exams.js'
import { experimentsAPI } from '../../api/experiments.js'
import { offeringsAPI } from '../../api/offerings.js'
import { progressAPI } from '../../api/progress.js'
import { emitStudentUnreadCount } from '../../components/student/layout/studentNavigation.js'
import { useAppStore } from '../../stores/app.js'
import { useAuthStore } from '../../stores/auth.js'
import { useStudentContext } from '../../stores/studentContext.js'
import { courseOfferingLabel } from '../../utils/courseOffering.js'
import { parseApiDateTime } from '../../utils/format.js'
import { createLatestRequestGuard } from '../../utils/latestRequest.js'
import { fetchAllPages } from '../../utils/pagination.js'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const app = useAppStore()
const context = useStudentContext()

const administrativeClass = ref(null)
const scopeDashboard = ref(null)
const scopeDashboardState = ref('idle') // idle | loading | ok | error

const focusChapters = ref([])
const focusChaptersState = ref('idle')
const focusProgress = ref(null)
const focusProgressState = ref('idle')

const rawAssignments = ref([])
const rawExams = ref([])
const rawOfferingExperiments = ref([])
const rawExpRecords = ref([])
const rawExpCatalog = ref([])
const tasksLoading = ref(false)
const taskErrors = reactive({ assignments: false, exams: false, experiments: false })

const activeTaskTab = ref('pending') // pending | submitted | all
const taskTypeFilter = ref('all') // all | assignment | exam | experiment
const taskSortOrder = ref('asc') // asc | desc

const scheduleDrawerOpen = ref(false)
const scheduleDrawerTab = ref('schedule') // schedule | announcements
const courseDrawerOpen = ref(false)
const markingNoticeIds = reactive({})
const noticeError = ref('')

const scopeGuard = createLatestRequestGuard()
const chaptersRetryGuard = createLatestRequestGuard()
const progressRetryGuard = createLatestRequestGuard()
const tasksRetryGuard = createLatestRequestGuard()

const kindLabel = { assignment: '作业', exam: '考试', experiment: '实验' }
const kindIcon = { assignment: 'assignment', exam: 'exam', experiment: 'experiment' }

const typeFilterOptions = [
  { value: 'all', label: '全部类型' },
  { value: 'assignment', label: '作业' },
  { value: 'exam', label: '考试' },
  { value: 'experiment', label: '实验' },
]

const todayDate = computed(() => new Date())
const headerDateText = computed(() => {
  const d = todayDate.value
  const weekday = new Intl.DateTimeFormat('zh-CN', { weekday: 'long' }).format(d)
  return `${d.getMonth() + 1} 月 ${d.getDate()} 日  ${weekday}`
})

const selectedCourseId = computed(() => context.state.courseId)
const selectedOfferingId = computed(() => context.state.offeringId)
const isScoped = computed(() => selectedCourseId.value != null)
const allDashboard = computed(() => context.state.allDashboard)
const activeDashboard = computed(() => (isScoped.value ? scopeDashboard.value : allDashboard.value))
const currentTerm = computed(() => context.currentTerm.value)
const currentEntry = computed(() => context.currentEntry.value)
const currentCourse = computed(() => context.currentCourse.value)
const currentOffering = computed(() => context.currentOffering.value)
const visibleCourses = computed(() => context.visibleCourses.value)
const urgentOtherExams = computed(() => context.activeOtherCourseExams.value || [])
const urgentOtherDeadlines = computed(() => (
  (context.urgentOtherCourseItems.value || []).filter(item => item.kind !== 'exam')
))

const studentContextProp = computed(() => ({
  className: compactClassName(administrativeClass.value?.name || ''),
  currentTerm: currentTerm.value?.name || '',
}))

const duplicateTitles = computed(() => {
  const counts = new Map()
  for (const entry of context.offerings.value) {
    counts.set(entry.title, (counts.get(entry.title) || 0) + 1)
  }
  return counts
})

const courseTitleById = computed(() => {
  const map = new Map()
  for (const c of context.courses.value) map.set(Number(c.id), c.title)
  return map
})

const initialLoading = computed(() => context.state.loading && !context.state.ready)
const initialFailed = computed(() => context.state.failed && !context.state.ready)

const scopedHeading = computed(() => {
  if (isScoped.value) {
    return currentEntry.value?.title || currentCourse.value?.title || '课程学习'
  }
  return '学习总览'
})

const scopedMetaParts = computed(() => {
  if (!isScoped.value) return []
  const parts = []
  const offering = currentOffering.value
  if (offering?.teacher_name) {
    parts.push(offering.teacher_name.endsWith('老师') ? offering.teacher_name : `${offering.teacher_name} 老师`)
  }
  const className = offering?.class_name || offering?.name || ''
  const code = String(offering?.code || currentCourse.value?.code || '').trim()
  if (className || code) {
    parts.push([className, code].filter(Boolean).join('  '))
  } else {
    parts.push('待安排教学班')
  }
  if (currentTerm.value?.name) parts.push(currentTerm.value.name)
  return parts
})

const scopedMaterialsTo = computed(() => ({
  path: `/student/courses/${selectedCourseId.value}`,
  query: { tab: 'materials', ...(selectedOfferingId.value ? { offering_id: String(selectedOfferingId.value) } : {}) },
}))
const scopedGradesTo = computed(() => ({
  path: `/student/courses/${selectedCourseId.value}`,
  query: { tab: 'grades', ...(selectedOfferingId.value ? { offering_id: String(selectedOfferingId.value) } : {}) },
}))
const scopedChaptersTo = computed(() => {
  if (isScoped.value) {
    return {
      path: `/student/courses/${selectedCourseId.value}`,
      query: { tab: 'chapters', ...(selectedOfferingId.value ? { offering_id: String(selectedOfferingId.value) } : {}) },
    }
  }
  const targetCourse = parseCourseFromRoute(allDashboard.value?.continue_learning?.route)
  if (targetCourse.courseId != null) {
    return {
      path: `/student/courses/${targetCourse.courseId}`,
      query: { tab: 'chapters', ...(targetCourse.offeringId ? { offering_id: String(targetCourse.offeringId) } : {}) },
    }
  }
  return '/student/courses'
})

function isStudentRoute(value) {
  return typeof value === 'string' && (value === '/student' || value.startsWith('/student/'))
}

function validDate(value) {
  if (!value) return false
  return !Number.isNaN(parseApiDateTime(value).getTime())
}

function compactClassName(value) {
  if (!value) return ''
  return value.match(/([^\s·（）()]+班)\s*$/u)?.[1] || value
}

function parseCourseFromRoute(raw) {
  if (typeof raw !== 'string') return { courseId: null, offeringId: null }
  const match = raw.match(/^\/student\/courses\/(\d+)(?:[/?#]|$)/)
  if (!match) return { courseId: null, offeringId: null }
  const courseId = Number(match[1])
  let offeringId = null
  try {
    const parsed = new URL(raw, window.location.origin)
    const rawOid = Number(parsed.searchParams.get('offering_id'))
    if (Number.isSafeInteger(rawOid) && rawOid > 0) offeringId = rawOid
  } catch { /* ignore */ }
  return { courseId, offeringId }
}

function entrySubtitle(entry) {
  const parts = []
  if (entry.teacherName) parts.push(entry.teacherName)
  if (entry.className) parts.push(entry.className)
  else if (!entry.offeringId) parts.push('待安排教学班')
  if (entry.code && (duplicateTitles.value.get(entry.title) || 0) > 1) parts.push(entry.code)
  return parts.join(' · ')
}

function stripChapterPrefix(title) {
  return String(title || '').replace(/^第\s*\d+\s*章\s*/, '').trim() || String(title || '')
}

function findLessonMeta(lessonId) {
  for (let ci = 0; ci < focusChapters.value.length; ci += 1) {
    const ch = focusChapters.value[ci]
    const num = (ch.order_index ?? ci) + 1
    const list = ch?.lessons || []
    for (let li = 0; li < list.length; li += 1) {
      if (Number(list[li].id) === Number(lessonId)) {
        const clean = String(list[li].title || '').trim()
        const code = `${num}.${li + 1}`
        const displayTitle = /^\d+\.\d+/.test(clean) ? clean : `${code}  ${clean}`
        return { lesson: list[li], chapterTitle: ch.title, code, displayTitle }
      }
    }
  }
  return null
}

// “上次学到”与“继续学习 →”共用同一可达记录，且严格校验当前课程/教学班范围。
const continueTarget = computed(() => {
  const cid = selectedCourseId.value
  const oid = selectedOfferingId.value
  const dashContinue = activeDashboard.value?.continue_learning || null

  if (!isScoped.value) {
    if (!dashContinue) return null
    return {
      title: dashContinue.title || dashContinue.subtitle || '继续学习',
      subtitle: dashContinue.subtitle && dashContinue.subtitle !== dashContinue.title ? dashContinue.subtitle : '',
      route: isStudentRoute(dashContinue.route) ? dashContinue.route : '',
      updatedAt: dashContinue.updated_at || null,
      buttonLabel: '继续学习',
      hasRecord: true,
    }
  }

  // 1. 服务端 continue_learning 仅在确实属于当前 (courseId, offeringId) 时采用
  if (dashContinue && isStudentRoute(dashContinue.route)) {
    const parsed = parseCourseFromRoute(dashContinue.route)
    const courseMatches = parsed.courseId === Number(cid)
    const offeringMatches = oid == null || parsed.offeringId == null || parsed.offeringId === Number(oid)
    if (courseMatches && offeringMatches && dashContinue.kind !== 'course') {
      return {
        title: dashContinue.title,
        subtitle: '',
        route: dashContinue.route,
        updatedAt: dashContinue.updated_at || null,
        buttonLabel: '继续学习',
        hasRecord: true,
      }
    }
  }

  // 2. 服务端进度给出的 next_lesson_id（精确指向下一步）
  const nextId = focusProgress.value?.next_lesson_id ?? null
  if (nextId != null) {
    const meta = findLessonMeta(nextId)
    const query = oid ? `?offering_id=${oid}` : ''
    return {
      title: meta ? meta.displayTitle : '下一课时',
      subtitle: '',
      route: `/student/courses/${cid}/lessons/${nextId}${query}`,
      updatedAt: null,
      buttonLabel: (focusProgress.value?.completed || 0) > 0 ? '继续学习' : '开始学习',
      hasRecord: true,
    }
  }

  // 3. 全部课时已完成
  if (focusProgress.value && focusProgress.value.total > 0 && focusProgress.value.completed === focusProgress.value.total) {
    const query = oid ? `?offering_id=${oid}` : ''
    return {
      title: '本课程已全部完成',
      subtitle: '',
      route: `/student/courses/${cid}${query}`,
      updatedAt: null,
      buttonLabel: '复习课程',
      hasRecord: true,
    }
  }

  // 4. 最近访问的课时
  const accessed = (focusProgress.value?.items || [])
    .filter(item => item?.last_accessed_at && validDate(item.last_accessed_at))
    .sort((a, b) => parseApiDateTime(b.last_accessed_at).getTime() - parseApiDateTime(a.last_accessed_at).getTime())[0]
  if (accessed) {
    const meta = findLessonMeta(accessed.lesson_id)
    const query = oid ? `?offering_id=${oid}` : ''
    return {
      title: meta ? meta.displayTitle : '最近学习课时',
      subtitle: '',
      route: `/student/courses/${cid}/lessons/${accessed.lesson_id}${query}`,
      updatedAt: accessed.last_accessed_at,
      buttonLabel: '继续学习',
      hasRecord: true,
    }
  }

  return null
})

const progressKnown = computed(() => focusProgressState.value === 'ok' && focusProgress.value != null)
const completedSet = computed(() => {
  const set = new Set()
  for (const item of focusProgress.value?.items || []) {
    if (item?.status === 'completed') set.add(Number(item.lesson_id))
  }
  return set
})

const progressSummaryText = computed(() => {
  if (focusProgressState.value === 'loading') return '正在加载进度…'
  if (!progressKnown.value) return '进度未知'
  const total = Number(focusProgress.value.total ?? 0)
  const completed = Number(focusProgress.value.completed ?? 0)
  if (total === 0) return '暂无已发布课时'
  const percent = focusProgress.value.percent
  const isTruncatedHundred = percent === 100 && completed < total
  if (percent == null || isTruncatedHundred) {
    return `已完成 ${completed} / ${total} 课时`
  }
  return `已完成 ${completed} / ${total} 课时  |  学习进度 ${percent}%`
})

const mobileProgressText = computed(() => {
  if (!progressKnown.value) return '进度未知'
  const completed = Number(focusProgress.value.completed ?? 0)
  const total = Number(focusProgress.value.total ?? 0)
  return total === 0 ? '暂无已发布课时' : `${completed} / ${total} 个课时已完成`
})

const mobileProgressRatio = computed(() => {
  if (!progressKnown.value) return 0
  const total = Number(focusProgress.value.total ?? 0)
  if (total <= 0) return 0
  const completed = Number(focusProgress.value.completed ?? 0)
  return Math.max(0, Math.min(100, Math.round((completed / total) * 100)))
})

// 分段进度条：严格按实际章节课时数与 next_lesson_id 计算，绝不把所有 in_progress 当成当前一步。
const chapterSegments = computed(() => {
  if (!progressKnown.value || !focusChapters.value.length) return []
  const nextId = focusProgress.value?.next_lesson_id ?? null
  return focusChapters.value.map((ch, index) => {
    const num = (ch.order_index ?? index) + 1
    const list = ch?.lessons || []
    let isCurrent = false
    const lessons = list.map((l, li) => {
      let state = 'pending'
      if (completedSet.value.has(Number(l.id))) state = 'completed'
      else if (nextId != null && Number(l.id) === Number(nextId)) {
        state = 'current'
        isCurrent = true
      }
      return { id: l.id, title: l.title, code: `${num}.${li + 1}`, state }
    })
    return {
      id: ch.id,
      padded: String(num).padStart(2, '0'),
      title: stripChapterPrefix(ch.title),
      isCurrent,
      lessons,
      weight: Math.max(list.length, 1),
    }
  })
})

const hasFocusCourseTarget = computed(() => (
  isScoped.value || parseCourseFromRoute(allDashboard.value?.continue_learning?.route).courseId != null
))

// ── 完整任务聚合（待完成 / 已提交 / 全部任务） ───────────────────────
const allTasks = computed(() => {
  const now = Date.now()
  const cid = selectedCourseId.value
  const oid = selectedOfferingId.value
  const items = []
  const seenKeys = new Set()

  const feedbackList = activeDashboard.value?.recent_feedback || []
  const feedbackAssignmentTitles = new Set(
    feedbackList.filter(f => f.kind === 'assignment').map(f => `${f.course_id}:${f.title}`),
  )

  const matchesScope = (courseId, offeringId) => {
    if (cid != null && courseId != null && Number(courseId) !== Number(cid)) return false
    if (oid != null && offeringId != null && Number(offeringId) !== Number(oid)) return false
    return true
  }

  // 1. 作业
  for (const a of rawAssignments.value) {
    if (!matchesScope(a.course_id, a.offering_id)) continue
    const dueTs = validDate(a.due_at) ? parseApiDateTime(a.due_at).getTime() : null
    const isSubmitted = a.is_submitted === true
    const isOverdue = !isSubmitted && dueTs != null && dueTs <= now
    const hasPartialFeedback = !isSubmitted && feedbackAssignmentTitles.has(`${a.course_id}:${a.title}`)
    const bucket = isSubmitted ? 'submitted' : (isOverdue ? 'overdue' : 'pending')
    const key = `assignment:${a.id}`
    seenKeys.add(key)
    items.push({
      key,
      id: a.id,
      kind: 'assignment',
      title: a.title,
      courseTitle: courseTitleById.value.get(Number(a.course_id)) || '',
      dueAt: a.due_at || null,
      dueTs,
      dueSuffix: '',
      urgent: bucket === 'pending' && dueTs != null && (dueTs - now) <= 24 * 3600 * 1000,
      inProgress: false,
      readyExam: false,
      bucket,
      statusText: isSubmitted ? '已提交' : isOverdue ? '已截止' : hasPartialFeedback ? '部分已提交' : '未开始',
      statusHint: '',
      statusTone: isSubmitted ? 'muted' : isOverdue ? 'danger' : 'muted',
      showDot: false,
      actionLabel: isSubmitted ? '查看提交' : isOverdue ? '查看详情' : hasPartialFeedback ? '继续作答' : '开始作答',
      route: `/student/assignments/${a.id}`,
    })
  }

  // 2. 考试
  const examStatusInfo = {
    scheduled: { text: '未开始', tone: 'muted', dot: false, action: '查看安排' },
    ready: { text: '可入场', tone: 'danger', dot: true, action: '进入考场' },
    in_progress: { text: '作答中', tone: 'danger', dot: true, action: '继续考试' },
    submitted: { text: '已交卷 · 等待评分', tone: 'muted', dot: false, action: '查看提交' },
    grading: { text: '评分中', tone: 'muted', dot: false, action: '查看提交' },
    review_required: { text: '待教师复核', tone: 'warning', dot: false, action: '查看提交' },
    graded: { text: '已评分', tone: 'primary', dot: false, action: '查看结果' },
    missed: { text: '已错过', tone: 'muted', dot: false, action: '查看详情' },
  }
  const doneExamStatuses = new Set(['submitted', 'grading', 'review_required', 'graded'])

  for (const e of rawExams.value) {
    if (!matchesScope(e.course_id, e.offering_id)) continue
    let st = e.student_status
    if (!st) {
      if (e.is_submitted || e.is_completed) st = 'submitted'
      else if (validDate(e.end_at) && parseApiDateTime(e.end_at).getTime() <= now) st = 'missed'
      else if (validDate(e.start_at) && parseApiDateTime(e.start_at).getTime() > now) st = 'scheduled'
      else st = 'ready'
    }
    const info = examStatusInfo[st] || examStatusInfo.scheduled
    const isSubmitted = doneExamStatuses.has(st)
    const isMissed = st === 'missed'
    const bucket = isSubmitted ? 'submitted' : (isMissed ? 'overdue' : 'pending')
    const rawTime = st === 'in_progress'
      ? (e.attempt_expires_at || e.end_at)
      : st === 'scheduled'
        ? e.start_at
        : (e.end_at || e.start_at)
    const dueTs = validDate(rawTime) ? parseApiDateTime(rawTime).getTime() : null
    const dueSuffix = st === 'scheduled'
      ? '开始'
      : st === 'in_progress'
        ? '交卷截止'
        : (e.timing_mode === 'unified' && e.end_at ? '统一收卷' : '')
    const key = `exam:${e.id}`
    seenKeys.add(key)
    items.push({
      key,
      id: e.id,
      kind: 'exam',
      title: e.title,
      courseTitle: courseTitleById.value.get(Number(e.course_id)) || '',
      dueAt: rawTime || null,
      dueTs,
      dueSuffix,
      urgent: bucket === 'pending' && (st === 'in_progress' || st === 'ready' || (dueTs != null && (dueTs - now) <= 24 * 3600 * 1000)),
      inProgress: st === 'in_progress',
      readyExam: st === 'ready',
      bucket,
      statusText: info.text,
      statusHint: e.duration_minutes && bucket === 'pending' ? `限时 ${e.duration_minutes} 分钟` : '',
      statusTone: info.tone,
      showDot: info.dot,
      actionLabel: e.review_released_at && (st === 'graded' || st === 'missed') ? '查看讲评' : info.action,
      route: `/student/exams/${e.id}`,
    })
  }

  // 3. 实验（课程课时实验 + 独立模块实验）
  const recordByLesson = new Map()
  const recordByModule = new Map()
  for (const r of rawExpRecords.value) {
    if (r.lesson_id != null) recordByLesson.set(`${r.offering_id ?? ''}:${r.lesson_id}`, r)
    if (r.module_id != null) recordByModule.set(`${r.offering_id ?? ''}:${r.module_id}`, r)
  }
  const catalogByKey = new Map()
  for (const mod of rawExpCatalog.value) {
    catalogByKey.set(`${mod.offering_id ?? ''}:${mod.id}`, mod)
  }

  const pushExperiment = ({
    key,
    id,
    title,
    courseTitle,
    deadline,
    status,
    route,
    canEnter = true,
    windowStatus = null,
    accessStatus = null,
    unavailableReason = '',
  }) => {
    if (seenKeys.has(key) || !title) return
    seenKeys.add(key)
    const dueTs = validDate(deadline) ? parseApiDateTime(deadline).getTime() : null
    const isSubmitted = status === 'submitted' || status === 'graded' || status === 'completed'
    const isOverdue = !isSubmitted && ((dueTs != null && dueTs <= now) || windowStatus === 'ended' || accessStatus === 'ended')
    const blocked = canEnter === false
    const bucket = isSubmitted ? 'submitted' : ((isOverdue || blocked) ? 'overdue' : 'pending')
    const statusText = status === 'graded' || status === 'completed'
      ? '已评分'
      : status === 'submitted'
        ? '已提交'
        : isOverdue
          ? '已截止'
          : blocked
            ? '暂不可进入'
            : status === 'started'
              ? '草稿已保存'
              : '未开始'
    const actionLabel = status === 'graded' || status === 'completed'
      ? '查看反馈'
      : status === 'submitted'
        ? (blocked ? '暂不可进入' : '查看结果')
        : blocked
          ? (isOverdue ? '已截止' : '暂不可进入')
          : status === 'started'
            ? '继续实验'
            : '开始实验'
    items.push({
      key,
      id,
      kind: 'experiment',
      title,
      courseTitle: courseTitle || '',
      dueAt: deadline || null,
      dueTs,
      dueSuffix: '',
      urgent: bucket === 'pending' && dueTs != null && (dueTs - now) <= 24 * 3600 * 1000,
      inProgress: false,
      readyExam: false,
      bucket,
      statusText,
      statusHint: blocked ? (unavailableReason || '') : '',
      statusTone: isSubmitted ? 'muted' : (isOverdue || blocked) ? 'danger' : 'muted',
      showDot: false,
      actionLabel,
      route: blocked ? '' : route,
    })
  }

  if (isScoped.value && oid != null) {
    for (const rel of rawOfferingExperiments.value) {
      if (rel.status !== 'published') continue
      if (validDate(rel.opens_at) && parseApiDateTime(rel.opens_at).getTime() > now) continue
      if (rel.entry_kind === 'lesson') {
        const meta = findLessonMeta(rel.entry_id)
        const rec = recordByLesson.get(`${oid}:${rel.entry_id}`)
        pushExperiment({
          key: `exp-lesson:${oid}:${rel.entry_id}`,
          id: rel.entry_id,
          title: meta?.lesson?.title || `实验课时 #${rel.entry_id}`,
          courseTitle: scopedHeading.value,
          deadline: rel.deadline || meta?.lesson?.due_at || null,
          status: rec?.status || 'not_started',
          route: `/student/courses/${cid}/notebook/${rel.entry_id}?offering_id=${oid}`,
        })
      } else if (rel.entry_kind === 'module') {
        const mod = catalogByKey.get(`${oid}:${rel.entry_id}`)
        const rec = recordByModule.get(`${oid}:${rel.entry_id}`)
        if (mod?.window_status === 'not_open') continue
        if (mod?.can_enter === false && mod?.access_status === 'read_only') continue
        pushExperiment({
          key: `exp-module:${oid}:${rel.entry_id}`,
          id: rel.entry_id,
          title: mod?.name || `实验模块 #${rel.entry_id}`,
          courseTitle: mod?.course_title || scopedHeading.value,
          deadline: rel.deadline || mod?.deadline || mod?.close_at || null,
          status: mod?.learning_status || rec?.status || 'not_started',
          route: `/student/experiments/${rel.entry_id}?offering_id=${oid}`,
          canEnter: mod?.can_enter !== false,
          windowStatus: mod?.window_status || null,
          accessStatus: mod?.access_status || null,
          unavailableReason: mod?.unavailable_reason || '',
        })
      }
    }
  } else {
    for (const mod of rawExpCatalog.value) {
      if (oid != null && mod.offering_id != null && Number(mod.offering_id) !== Number(oid)) continue
      if (mod.window_status === 'not_open') continue
      if (validDate(mod.opens_at) && parseApiDateTime(mod.opens_at).getTime() > now) continue
      if (mod.can_enter === false && mod.access_status === 'read_only') continue
      pushExperiment({
        key: `exp-module:${mod.offering_id ?? ''}:${mod.id}`,
        id: mod.id,
        title: mod.name,
        courseTitle: mod.course_title || '',
        deadline: mod.deadline || mod.close_at || null,
        status: mod.learning_status || 'not_started',
        route: `/student/experiments/${mod.id}${mod.offering_id ? `?offering_id=${mod.offering_id}` : ''}`,
        canEnter: mod.can_enter !== false,
        windowStatus: mod.window_status || null,
        accessStatus: mod.access_status || null,
        unavailableReason: mod.unavailable_reason || '',
      })
    }
  }

  // 兜底补充当前范围 priority_items 中的课时实验（避免未拉全班章节时遗漏进行中实验）
  for (const p of activeDashboard.value?.priority_items || []) {
    if (p.kind !== 'experiment' || !matchesScope(p.course_id, p.offering_id)) continue
    if (!isStudentRoute(p.route)) continue
    const lessonMatch = p.route.match(/\/notebook\/(\d+)/)
    const modMatch = p.route.match(/\/experiments\/(\d+)/)
    const key = lessonMatch
      ? `exp-lesson:${p.offering_id ?? ''}:${lessonMatch[1]}`
      : modMatch
        ? `exp-module:${p.offering_id ?? ''}:${modMatch[1]}`
        : `exp-priority:${p.id}`
    pushExperiment({
      key,
      id: p.id,
      title: p.title,
      courseTitle: p.course_title || '',
      deadline: p.time_at || null,
      status: 'started',
      route: p.route,
    })
  }

  // 若子接口全部失败但 dashboard priority_items 存在，至少不丢失已有待办（仅补齐未命中项）
  if (taskErrors.assignments || taskErrors.exams) {
    for (const p of activeDashboard.value?.priority_items || []) {
      if (p.kind === 'experiment' || !matchesScope(p.course_id, p.offering_id)) continue
      const key = `${p.kind}:${p.id}`
      if (seenKeys.has(key) || !isStudentRoute(p.route)) continue
      seenKeys.add(key)
      const dueTs = validDate(p.time_at) ? parseApiDateTime(p.time_at).getTime() : null
      items.push({
        key,
        id: p.id,
        kind: p.kind,
        title: p.title,
        courseTitle: p.course_title || '',
        dueAt: p.time_at || null,
        dueTs,
        dueSuffix: p.in_progress ? '交卷截止' : '',
        urgent: p.in_progress || p.urgency === 'urgent',
        inProgress: Boolean(p.in_progress),
        readyExam: p.kind === 'exam' && p.urgency === 'urgent',
        bucket: 'pending',
        statusText: p.in_progress ? '作答中' : '待完成',
        statusHint: '',
        statusTone: p.in_progress ? 'danger' : 'muted',
        showDot: Boolean(p.in_progress),
        actionLabel: p.kind === 'exam' ? (p.in_progress ? '继续考试' : '进入考场') : '去完成',
        route: p.route,
      })
    }
  }

  return items
})

const failedTaskLabels = computed(() => {
  const list = []
  if (taskErrors.assignments) list.push('作业')
  if (taskErrors.exams) list.push('考试')
  if (taskErrors.experiments) list.push('实验')
  return list
})

const pendingCount = computed(() => allTasks.value.filter(item => item.bucket === 'pending').length)
const submittedCount = computed(() => allTasks.value.filter(item => item.bucket === 'submitted').length)

const kindRank = { exam: 0, assignment: 1, experiment: 2 }

const displayedTasks = computed(() => {
  let list = allTasks.value
  if (activeTaskTab.value === 'pending') list = list.filter(item => item.bucket === 'pending')
  else if (activeTaskTab.value === 'submitted') list = list.filter(item => item.bucket === 'submitted')
  if (taskTypeFilter.value !== 'all') list = list.filter(item => item.kind === taskTypeFilter.value)

  const dir = taskSortOrder.value === 'asc' ? 1 : -1
  return [...list].sort((a, b) => {
    if (activeTaskTab.value !== 'submitted') {
      if (a.inProgress !== b.inProgress) return a.inProgress ? -1 : 1
      if (a.readyExam !== b.readyExam) return a.readyExam ? -1 : 1
    }
    const ta = a.dueTs
    const tb = b.dueTs
    if (ta == null && tb != null) return 1
    if (ta != null && tb == null) return -1
    if (ta != null && tb != null && ta !== tb) return (ta - tb) * dir
    return (kindRank[a.kind] ?? 9) - (kindRank[b.kind] ?? 9) || a.id - b.id
  })
})

const recentFeedback = computed(() => (activeDashboard.value?.recent_feedback || []).slice(0, 3))
const activeAnnouncements = computed(() => activeDashboard.value?.announcements || [])
const unreadAnnouncementCount = computed(() => (
  activeDashboard.value?.summary?.unread_announcement_count
  ?? activeAnnouncements.value.filter(n => !n.is_read).length
))

// 全课程日程：始终来自 unscoped allDashboard，确保切课后仍可看全课程截止安排
const fullSchedule = computed(() => (
  (allDashboard.value?.schedule_items || allDashboard.value?.priority_items || [])
    .filter(item => ['assignment', 'exam'].includes(item.kind) && validDate(item.time_at))
    .sort((a, b) => Number(Boolean(b.in_progress)) - Number(Boolean(a.in_progress))
      || parseApiDateTime(a.time_at).getTime() - parseApiDateTime(b.time_at).getTime())
))

const todayScheduleCount = computed(() => {
  const now = new Date()
  return fullSchedule.value.filter((item) => {
    const d = parseApiDateTime(item.time_at)
    return d.getFullYear() === now.getFullYear()
      && d.getMonth() === now.getMonth()
      && d.getDate() === now.getDate()
  }).length
})

const scheduleNote = computed(() => (
  todayScheduleCount.value > 0
    ? `今天有 ${todayScheduleCount.value} 项安排，建议优先完成。`
    : '今天没有截止任务，可以专注推进当前课程。'
))

function formatRelativeDateTime(value) {
  if (!validDate(value)) return '无截止时间'
  const date = parseApiDateTime(value)
  const now = new Date()
  const dayStart = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime()
  const diffDays = Math.round((dayStart(date) - dayStart(now)) / 86400000)
  const hm = `${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}`
  if (diffDays === 0) return `今天  ${hm}`
  if (diffDays === 1) return `明天  ${hm}`
  if (diffDays === -1) return `昨天  ${hm}`
  return `${date.getMonth() + 1} 月 ${date.getDate()} 日  ${hm}`
}

function formatShortDate(value) {
  if (!validDate(value)) return ''
  const d = parseApiDateTime(value)
  return `${String(d.getMonth() + 1).padStart(2, '0')} / ${String(d.getDate()).padStart(2, '0')}`
}

function formatFeedbackScore(item) {
  if (item?.score == null || item?.score === '') return '待评分'
  return item.max_score ? `${item.score} / ${item.max_score} 分` : `${item.score} 分`
}

function formatFeedbackTime(value) {
  if (!validDate(value)) return ''
  const d = parseApiDateTime(value)
  const hm = `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
  return `${d.getMonth() + 1} 月 ${d.getDate()} 日  ${hm}`
}

// ── 受守卫的数据加载 ────────────────────────────────────────────────
async function loadChaptersFor(cid, scopeToken) {
  const token = chaptersRetryGuard.begin()
  focusChaptersState.value = 'loading'
  try {
    const list = await fetchAllPages(params => coursesAPI.getChapters(cid, params))
    if (!scopeGuard.isLatest(scopeToken) || !chaptersRetryGuard.isLatest(token)) return
    focusChapters.value = list
    focusChaptersState.value = 'ok'
  } catch {
    if (!scopeGuard.isLatest(scopeToken) || !chaptersRetryGuard.isLatest(token)) return
    focusChapters.value = []
    focusChaptersState.value = 'error'
  }
}

async function loadProgressFor(cid, oid, scopeToken) {
  const token = progressRetryGuard.begin()
  focusProgressState.value = 'loading'
  try {
    const res = oid != null ? await progressAPI.getCourse(cid, oid) : await progressAPI.getCourse(cid)
    if (!scopeGuard.isLatest(scopeToken) || !progressRetryGuard.isLatest(token)) return
    focusProgress.value = res.data || null
    focusProgressState.value = 'ok'
  } catch {
    if (!scopeGuard.isLatest(scopeToken) || !progressRetryGuard.isLatest(token)) return
    focusProgress.value = null
    focusProgressState.value = 'error'
  }
}

async function loadTasksFor(cid, oid, scopeToken) {
  const token = tasksRetryGuard.begin()
  tasksLoading.value = true
  taskErrors.assignments = false
  taskErrors.exams = false
  taskErrors.experiments = false

  const baseParams = {
    ...(context.state.termId != null ? { academic_term_id: context.state.termId } : {}),
    ...(cid != null ? { course_id: cid } : {}),
    ...(oid != null ? { offering_id: oid } : {}),
  }

  const jobs = [
    fetchAllPages(params => assignmentsAPI.list({ ...baseParams, ...params })),
    fetchAllPages(params => examsAPI.list({ ...baseParams, ...params })),
    fetchAllPages(params => experimentsAPI.listStudentCatalog({ ...baseParams, ...params })),
    fetchAllPages(params => experimentsAPI.listRecords({ ...baseParams, ...params })),
    oid != null ? offeringsAPI.experiments(oid) : Promise.resolve({ data: { items: [] } }),
  ]

  const [aRes, eRes, catRes, recRes, offExpRes] = await Promise.allSettled(jobs)
  if (!scopeGuard.isLatest(scopeToken) || !tasksRetryGuard.isLatest(token)) return

  if (aRes.status === 'fulfilled') rawAssignments.value = aRes.value
  else { rawAssignments.value = []; taskErrors.assignments = true }

  if (eRes.status === 'fulfilled') rawExams.value = eRes.value
  else { rawExams.value = []; taskErrors.exams = true }

  const expFailed = (oid != null && offExpRes.status === 'rejected')
    || (catRes.status === 'rejected' && recRes.status === 'rejected')
  taskErrors.experiments = expFailed
  rawExpCatalog.value = catRes.status === 'fulfilled' ? catRes.value : []
  rawExpRecords.value = recRes.status === 'fulfilled' ? recRes.value : []
  rawOfferingExperiments.value = offExpRes.status === 'fulfilled' ? (offExpRes.value?.data?.items || []) : []

  tasksLoading.value = false
}

let currentScopeToken = 0
let lastScopedLoadKey = ''

function scopedLoadKey() {
  return [
    context.state.ownerUserId ?? auth.user?.id ?? '',
    context.state.termId ?? '',
    selectedCourseId.value ?? '',
    selectedOfferingId.value ?? '',
  ].join('|')
}

function clearScopedWorkData() {
  scopeGuard.invalidate()
  chaptersRetryGuard.invalidate()
  progressRetryGuard.invalidate()
  tasksRetryGuard.invalidate()
  currentScopeToken = 0
  focusChapters.value = []
  focusProgress.value = null
  focusChaptersState.value = 'idle'
  focusProgressState.value = 'idle'
  rawAssignments.value = []
  rawExams.value = []
  rawOfferingExperiments.value = []
  rawExpRecords.value = []
  rawExpCatalog.value = []
  tasksLoading.value = false
  taskErrors.assignments = false
  taskErrors.exams = false
  taskErrors.experiments = false
  scopeDashboard.value = null
  scopeDashboardState.value = 'idle'
  noticeError.value = ''
}

function ensureScopedLoad() {
  if (!context.state.ready) return Promise.resolve(null)
  const key = scopedLoadKey()
  if (key === lastScopedLoadKey) return Promise.resolve(null)
  lastScopedLoadKey = key
  return loadScopedData()
}

async function loadScopedData() {
  if (!context.state.ready) return
  const token = scopeGuard.begin()
  currentScopeToken = token
  chaptersRetryGuard.invalidate()
  progressRetryGuard.invalidate()
  tasksRetryGuard.invalidate()

  const cid = selectedCourseId.value
  const oid = selectedOfferingId.value
  const owner = auth.user?.id ?? null

  focusChapters.value = []
  focusProgress.value = null
  focusChaptersState.value = 'idle'
  focusProgressState.value = 'idle'
  rawAssignments.value = []
  rawExams.value = []
  rawOfferingExperiments.value = []
  rawExpRecords.value = []
  rawExpCatalog.value = []
  noticeError.value = ''

  if (cid == null) {
    scopeDashboard.value = null
    scopeDashboardState.value = 'idle'
    const parsed = parseCourseFromRoute(allDashboard.value?.continue_learning?.route)
    const tasks = [loadTasksFor(null, null, token)]
    if (parsed.courseId != null) {
      tasks.push(
        loadChaptersFor(parsed.courseId, token),
        loadProgressFor(parsed.courseId, parsed.offeringId, token),
      )
    }
    await Promise.allSettled(tasks)
    return
  }

  // 严格清空旧课程 dashboard，防止切换失败时沿用上一门课数据
  scopeDashboard.value = null
  scopeDashboardState.value = 'loading'

  const dashPromise = dashboardAPI.student({
    ...(context.state.termId != null ? { academic_term_id: context.state.termId } : {}),
    course_id: cid,
    ...(oid != null ? { offering_id: oid } : {}),
  }).then(({ data }) => {
    if (!scopeGuard.isLatest(token) || (auth.user?.id ?? null) !== owner) return
    scopeDashboard.value = data
    scopeDashboardState.value = 'ok'
  }).catch(() => {
    if (!scopeGuard.isLatest(token) || (auth.user?.id ?? null) !== owner) return
    scopeDashboard.value = null
    scopeDashboardState.value = 'error'
  })

  await Promise.allSettled([
    dashPromise,
    loadChaptersFor(cid, token),
    loadProgressFor(cid, oid, token),
    loadTasksFor(cid, oid, token),
  ])
}

async function initDashboard(force = false) {
  // 必须先绑定当前用户（从 sessionStorage 恢复），再用 URL 参数覆盖，避免 setOwner 冲掉深链接的 course_id/offering_id。
  context.setOwner(auth.user?.id)
  context.syncFromRoute(route)
  const [ctxRes, profileRes] = await Promise.allSettled([
    context.load({ force, userId: auth.user?.id }),
    accountAPI.profile(),
  ])
  if (profileRes.status === 'fulfilled') {
    administrativeClass.value = profileRes.value?.data?.administrative_class || null
  }
  if (ctxRes.status === 'fulfilled' && context.state.ready) {
    await ensureScopedLoad()
  }
}

function retryProgress() {
  const cid = isScoped.value ? selectedCourseId.value : parseCourseFromRoute(allDashboard.value?.continue_learning?.route).courseId
  const oid = isScoped.value ? selectedOfferingId.value : parseCourseFromRoute(allDashboard.value?.continue_learning?.route).offeringId
  if (cid != null) loadProgressFor(cid, oid, currentScopeToken)
}

function retryTasks() {
  loadTasksFor(selectedCourseId.value, selectedOfferingId.value, currentScopeToken)
}

function selectCourseEntry(entry) {
  courseDrawerOpen.value = false
  context.selectCourse(entry.courseId, entry.offeringId, { fetchScope: false })
  const query = {
    ...route.query,
    course_id: String(entry.courseId),
    ...(entry.offeringId ? { offering_id: String(entry.offeringId) } : {}),
  }
  if (!entry.offeringId) delete query.offering_id
  router.replace({ path: '/student', query })
}

function selectAllCoursesOverview() {
  courseDrawerOpen.value = false
  context.clearCourseSelection()
  const query = { ...route.query }
  delete query.course_id
  delete query.offering_id
  router.replace({ path: '/student', query })
}

function chooseTermInDrawer(termId) {
  context.setTerm(termId)
  const query = { ...route.query }
  delete query.course_id
  delete query.offering_id
  router.replace({ path: '/student', query })
}

function openScheduleDrawer(tab = 'schedule') {
  scheduleDrawerTab.value = tab
  scheduleDrawerOpen.value = true
}

function toggleSortOrder() {
  taskSortOrder.value = taskSortOrder.value === 'asc' ? 'desc' : 'asc'
}

function go(target) {
  if (isStudentRoute(target)) router.push(target)
}

function patchScopeNoticeRead(id, isRead) {
  if (!scopeDashboard.value || !Array.isArray(scopeDashboard.value.announcements)) return
  let delta = 0
  const next = scopeDashboard.value.announcements.map((item) => {
    if (item.id !== id) return item
    if (!item.is_read && isRead) delta = -1
    else if (item.is_read && !isRead) delta = 1
    return { ...item, is_read: isRead }
  })
  scopeDashboard.value = {
    ...scopeDashboard.value,
    announcements: next,
    summary: scopeDashboard.value.summary
      ? {
          ...scopeDashboard.value.summary,
          unread_announcement_count: Math.max(0, (scopeDashboard.value.summary.unread_announcement_count || 0) + delta),
        }
      : scopeDashboard.value.summary,
  }
}

async function markNoticeRead(notice) {
  if (!notice || notice.is_read || markingNoticeIds[notice.id]) return
  noticeError.value = ''
  markingNoticeIds[notice.id] = true
  if (isScoped.value) patchScopeNoticeRead(notice.id, true)
  try {
    if (!isScoped.value) {
      const ok = await context.markAnnouncementRead(notice)
      if (!ok) throw new Error('failed')
    } else {
      const res = await announcementsAPI.markRead(notice.id)
      const returnedUnread = res?.data?.unread_count ?? res?.data?.unread_total
      if (typeof returnedUnread === 'number' && Number.isFinite(returnedUnread)) {
        emitStudentUnreadCount(returnedUnread)
      }
      if (context.announcements.value.some(n => n.id === notice.id && !n.is_read)) {
        context.loadScope(selectedCourseId.value, selectedOfferingId.value)
      }
    }
  } catch {
    if (isScoped.value) patchScopeNoticeRead(notice.id, false)
    noticeError.value = '标记已读失败，已恢复为未读状态，请稍后重试。'
    app.showToast('标记已读失败，请稍后重试', 'error')
  } finally {
    delete markingNoticeIds[notice.id]
  }
}

watch(() => [route.query?.course_id, route.query?.offering_id], ([nextCourse], [prevCourse]) => {
  if (nextCourse != null) {
    context.syncFromRoute(route)
  } else if (prevCourse != null) {
    context.clearCourseSelection()
  }
})

watch(() => [selectedCourseId.value, selectedOfferingId.value], () => {
  if (context.state.ready) ensureScopedLoad()
})

watch(() => context.state.termId, (next, previous) => {
  if (next !== previous && previous != null) {
    lastScopedLoadKey = ''
    // 同步撤下上一学期的聚合、反馈与任务，等新范围就绪后再展示。
    clearScopedWorkData()
  }
}, { flush: 'sync' })

watch(
  () => [
    context.state.ready,
    context.state.ownerUserId,
    context.state.termId,
    selectedCourseId.value,
    selectedOfferingId.value,
  ],
  ([ready]) => {
    if (ready) ensureScopedLoad()
    else lastScopedLoadKey = ''
  },
)

watch(() => auth.user?.id ?? null, (nextId, prevId) => {
  if (nextId !== prevId && nextId != null) {
    initDashboard(true)
  }
})

onMounted(() => { initDashboard(false) })

onBeforeUnmount(() => {
  scopeGuard.invalidate()
  chaptersRetryGuard.invalidate()
  progressRetryGuard.invalidate()
  tasksRetryGuard.invalidate()
})
</script>

<template>
  <AppLayout content-mode="list" :student-context="studentContextProp" mobile-title="学习首页">
    <section class="ws-page student-dashboard">
      <!-- ── 初始加载 / 失败 ──────────────────────────────────── -->
      <div v-if="initialLoading" class="dash-loading" aria-busy="true">
        <div class="skel is-title"></div>
        <div class="skel is-sub"></div>
        <div class="skel is-bar"></div>
        <div class="skel is-table"></div>
      </div>

      <div v-else-if="initialFailed" class="ws-empty dash-error" role="alert">
        <strong>加载失败</strong>
        <p>{{ context.state.error || '无法读取学习首页数据，请稍后重试。' }}</p>
        <button type="button" class="ws-btn ws-btn-primary retry-btn" @click="initDashboard(true)">重试</button>
      </div>

      <template v-else>
        <!-- ── 页头（S01 / S56） ──────────────────────────────── -->
        <header class="dash-head">
          <div class="dash-head-main">
            <h1 class="ws-page-title dash-title">{{ scopedHeading }}</h1>
            <div class="dash-meta">
              <template v-if="isScoped">
                <template v-for="(part, idx) in scopedMetaParts" :key="idx">
                  <span v-if="idx > 0" class="meta-sep" aria-hidden="true">|</span>
                  <span class="meta-text">{{ part }}</span>
                </template>
                <span class="meta-sep hide-mobile" aria-hidden="true">|</span>
                <RouterLink :to="scopedMaterialsTo" class="ws-link meta-link hide-mobile">课程资料</RouterLink>
                <RouterLink :to="scopedGradesTo" class="ws-link meta-link hide-mobile">我的成绩</RouterLink>
                <button type="button" class="ws-link meta-link is-muted-link hide-mobile" @click="selectAllCoursesOverview">
                  全部课程概览
                </button>
              </template>
              <template v-else>
                <span class="overview-scope-badge">全部课程</span>
                <span class="meta-sep" aria-hidden="true">|</span>
                <span class="meta-text">{{ currentTerm?.name || '暂无学期信息' }}</span>
                <span class="meta-sep" aria-hidden="true">|</span>
                <span class="meta-text ws-mono">{{ visibleCourses.length }} 个教学班</span>
                <span class="meta-sep hide-mobile" aria-hidden="true">|</span>
                <RouterLink to="/student/courses" class="ws-link meta-link hide-mobile">全部课程</RouterLink>
              </template>

              <button
                type="button"
                class="ws-link mobile-course-trigger"
                aria-label="切换课程"
                @click="courseDrawerOpen = true"
              >
                切换课程
                <AppIcon name="chevron-down" :size="15" aria-hidden="true" />
              </button>
            </div>
          </div>

          <button
            type="button"
            class="dash-date-btn"
            aria-label="打开全课程学习日程"
            @click="openScheduleDrawer('schedule')"
          >
            <AppIcon name="calendar" :size="16" aria-hidden="true" />
            <span class="ws-mono">{{ headerDateText }}</span>
          </button>
        </header>

        <!-- ── 跨课进行中考试提醒（切课绝不隐藏） ─────────────── -->
        <div
          v-if="urgentOtherExams.length || urgentOtherDeadlines.length"
          class="ws-alert is-warning urgent-banner"
          role="region"
          aria-label="其他课程紧急提醒"
        >
          <div class="urgent-banner-copy">
            <AppIcon name="warning" :size="16" aria-hidden="true" />
            <span v-if="urgentOtherExams.length">
              <strong>{{ urgentOtherExams[0].in_progress ? '其他课程有进行中的考试：' : '其他课程有临近考试：' }}</strong>
              {{ urgentOtherExams[0].course_title ? `${urgentOtherExams[0].course_title} · ` : '' }}{{ urgentOtherExams[0].title }}
              <template v-if="urgentOtherExams.length > 1"> 等 {{ urgentOtherExams.length }} 场</template>
            </span>
            <span v-else>
              <strong>其他课程有临近截止事项：</strong>
              {{ urgentOtherDeadlines[0].course_title ? `${urgentOtherDeadlines[0].course_title} · ` : '' }}{{ urgentOtherDeadlines[0].title }}
            </span>
          </div>
          <button
            type="button"
            class="ws-link urgent-banner-action"
            @click="go((urgentOtherExams[0] || urgentOtherDeadlines[0]).route)"
          >
            {{ urgentOtherExams.length ? '进入考场' : '查看任务' }}
            <AppIcon name="chevron-right" :size="14" aria-hidden="true" />
          </button>
        </div>

        <p v-if="isScoped && scopeDashboardState === 'error'" class="ws-alert is-danger" role="alert">
          当前课程动态（公告与反馈）加载失败，请稍后重试。
          <button type="button" class="ws-link retry-inline" @click="loadScopedData">重试</button>
        </p>

        <!-- ── 上次学到 + 逐课时分段进度条 ────────────────────── -->
        <section class="continue-section" aria-label="上次学习与课程进度">
          <div class="continue-row">
            <div class="continue-copy">
              <div class="continue-kicker-line">
                <span class="continue-kicker">上次学到</span>
                <span v-if="hasFocusCourseTarget" class="mobile-progress-inline ws-mono">
                  <span aria-hidden="true">/</span> {{ mobileProgressText }}
                  <button
                    v-if="focusProgressState === 'error'"
                    type="button"
                    class="ws-link retry-inline"
                    @click="retryProgress"
                  >
                    重试
                  </button>
                </span>
                <h2 class="continue-title is-desktop-inline">
                  <template v-if="continueTarget">{{ continueTarget.title }}</template>
                  <template v-else-if="isScoped">暂无学习记录</template>
                  <template v-else>暂未开始课程学习</template>
                </h2>
              </div>

              <h2 class="continue-title is-mobile-block">
                <template v-if="continueTarget">{{ continueTarget.title }}</template>
                <template v-else-if="isScoped">暂无学习记录</template>
                <template v-else>暂未开始课程学习</template>
              </h2>

              <p class="continue-progress">
                <template v-if="continueTarget?.subtitle">
                  <span>{{ continueTarget.subtitle }}</span>
                  <span v-if="hasFocusCourseTarget" class="meta-sep" aria-hidden="true">|</span>
                </template>
                <template v-if="hasFocusCourseTarget">
                  <span class="ws-mono progress-summary-text">{{ progressSummaryText }}</span>
                  <button
                    v-if="focusProgressState === 'error'"
                    type="button"
                    class="ws-link retry-inline"
                    @click="retryProgress"
                  >
                    重试
                  </button>
                </template>
                <span v-else-if="!continueTarget">
                  {{ isScoped ? '打开课程目录开始第一节课。' : '从左侧课程列表选择一门课程，或前往课程目录开始学习。' }}
                </span>
              </p>

              <div v-if="hasFocusCourseTarget && progressKnown && focusProgress.total > 0" class="mobile-progress-track" aria-hidden="true">
                <span class="mobile-progress-fill" :style="{ width: `${mobileProgressRatio}%` }"></span>
              </div>
            </div>

            <div class="continue-actions">
              <RouterLink :to="scopedChaptersTo" class="ws-btn catalog-btn">
                <AppIcon name="assignment" :size="15" aria-hidden="true" />
                课程目录
              </RouterLink>
              <button
                type="button"
                class="ws-btn ws-btn-primary continue-btn"
                :disabled="continueTarget ? !isStudentRoute(continueTarget.route) : false"
                @click="continueTarget ? go(continueTarget.route) : router.push(scopedChaptersTo)"
              >
                {{ continueTarget ? continueTarget.buttonLabel : (isScoped ? '进入课程' : '选择课程') }}
                <AppIcon name="arrow-right" :size="15" aria-hidden="true" />
              </button>
            </div>
          </div>

          <div
            v-if="chapterSegments.length"
            class="seg-bar-scroll"
            role="group"
            aria-label="逐课时学习进度条"
          >
            <div class="seg-bar">
              <div
                v-for="seg in chapterSegments"
                :key="seg.id"
                class="seg-chapter"
                :style="{ flex: `${seg.weight} 1 0` }"
              >
                <div class="seg-cells">
                  <span
                    v-for="cell in seg.lessons"
                    :key="cell.id"
                    class="seg-cell"
                    :class="`is-${cell.state}`"
                    :aria-current="cell.state === 'current' ? 'step' : undefined"
                    :title="`${cell.code} ${cell.title}`"
                  ></span>
                  <span v-if="!seg.lessons.length" class="seg-cell is-empty"></span>
                </div>
                <RouterLink
                  :to="scopedChaptersTo"
                  class="seg-label"
                  :class="{ 'is-active': seg.isCurrent }"
                >
                  <span class="ws-mono">{{ seg.padded }}</span>
                  <span class="seg-label-text">{{ seg.title }}</span>
                </RouterLink>
              </div>
            </div>
          </div>
          <p v-else-if="hasFocusCourseTarget && focusChaptersState === 'error'" class="ws-help">
            章节目录暂不可用，无法展示逐课时进度格。
            <button type="button" class="ws-link retry-inline" @click="loadScopedData">重试</button>
          </p>
        </section>

        <!-- ── 任务区（待完成 / 已提交 / 全部任务） ───────────── -->
        <section class="tasks-section" aria-label="课程任务">
          <div class="tasks-bar">
            <nav class="ws-tabs task-tabs" role="tablist" aria-label="任务状态">
              <button
                type="button"
                class="ws-tab"
                :class="{ 'is-active': activeTaskTab === 'pending' }"
                role="tab"
                data-task-tab="pending"
                :aria-selected="activeTaskTab === 'pending'"
                @click="activeTaskTab = 'pending'"
              >
                待完成
                <span v-if="!tasksLoading" class="tab-count ws-mono">
                  {{ pendingCount }}{{ failedTaskLabels.length ? '+' : '' }}
                </span>
              </button>
              <button
                type="button"
                class="ws-tab"
                :class="{ 'is-active': activeTaskTab === 'submitted' }"
                role="tab"
                data-task-tab="submitted"
                :aria-selected="activeTaskTab === 'submitted'"
                @click="activeTaskTab = 'submitted'"
              >
                已提交
                <span v-if="!tasksLoading && submittedCount" class="tab-count ws-mono">{{ submittedCount }}</span>
              </button>
              <button
                type="button"
                class="ws-tab"
                :class="{ 'is-active': activeTaskTab === 'all' }"
                role="tab"
                data-task-tab="all"
                :aria-selected="activeTaskTab === 'all'"
                @click="activeTaskTab = 'all'"
              >
                全部任务
              </button>
            </nav>

            <div class="tasks-controls">
              <WsSelect
                v-model="taskTypeFilter"
                :options="typeFilterOptions"
                aria-label="按任务类型筛选"
                :min-width="116"
                align="right"
                class="task-type-select"
              />
              <span class="controls-sep" aria-hidden="true">|</span>
              <button
                type="button"
                class="sort-btn"
                :aria-label="taskSortOrder === 'asc' ? '当前按截止时间升序，点击切换降序' : '当前按截止时间降序，点击切换升序'"
                @click="toggleSortOrder"
              >
                按截止时间 {{ taskSortOrder === 'asc' ? '↑' : '↓' }}
              </button>
            </div>
          </div>

          <p v-if="failedTaskLabels.length" class="ws-alert is-warning task-partial-alert" role="alert">
            部分任务加载失败（{{ failedTaskLabels.join('、') }}），当前列表与计数可能不完整。
            <button type="button" class="ws-link retry-inline" @click="retryTasks">重新加载任务</button>
          </p>

          <div v-if="tasksLoading && !displayedTasks.length" class="ws-empty compact-empty" role="status" aria-busy="true">
            <p>正在加载任务…</p>
          </div>
          <div v-else-if="displayedTasks.length" class="task-table-wrap">
            <div class="task-table-head" aria-hidden="true">
              <span>类型</span>
              <span>任务名称</span>
              <span>截止时间</span>
              <span>当前进度</span>
              <span class="is-right">操作</span>
            </div>
            <div class="task-list">
              <div
                v-for="item in displayedTasks"
                :key="item.key"
                class="task-row"
              >
                <div class="task-col-kind">
                  <AppIcon :name="kindIcon[item.kind] || 'assignment'" :size="15" class="task-kind-icon" aria-hidden="true" />
                  <span>{{ kindLabel[item.kind] || item.kind }}</span>
                </div>

                <div class="task-col-title">
                  <button
                    type="button"
                    class="task-title-btn"
                    :disabled="!isStudentRoute(item.route)"
                    @click="go(item.route)"
                  >
                    {{ item.title }}
                  </button>
                  <span v-if="!isScoped && item.courseTitle" class="task-course-sub">{{ item.courseTitle }}</span>
                </div>

                <div class="task-col-due" :class="{ 'is-urgent': item.urgent }">
                  <span class="ws-mono">{{ formatRelativeDateTime(item.dueAt) }}</span>
                  <span v-if="item.dueSuffix" class="task-due-suffix">{{ item.dueSuffix }}</span>
                </div>

                <div class="task-col-status">
                  <span class="task-status-text" :class="`is-${item.statusTone}`">
                    <span v-if="item.showDot" class="status-dot" aria-hidden="true"></span>
                    {{ item.statusText }}
                  </span>
                  <span v-if="item.statusHint" class="task-status-hint">
                    <span aria-hidden="true">|</span> {{ item.statusHint }}
                  </span>
                </div>

                <div class="task-col-action">
                  <button
                    type="button"
                    class="ws-link task-action-btn"
                    :disabled="!isStudentRoute(item.route)"
                    @click="go(item.route)"
                  >
                    {{ item.actionLabel }}
                    <AppIcon name="chevron-right" :size="14" aria-hidden="true" />
                  </button>
                </div>
              </div>
            </div>
          </div>
          <div v-else class="ws-empty compact-empty">
            <strong>
              {{ activeTaskTab === 'pending' ? '暂无待办' : activeTaskTab === 'submitted' ? '暂无已提交任务' : '暂无任务' }}
            </strong>
            <p>
              {{ taskTypeFilter !== 'all'
                ? '当前筛选类型下没有任务。'
                : activeTaskTab === 'pending'
                  ? '当前没有待完成的作业、考试或实验。'
                  : '完成并提交任务后会显示在这里。' }}
            </p>
          </div>
        </section>

        <!-- ── 最近反馈（S01 / S56） ──────────────────────────── -->
        <section class="feedback-section" aria-label="最近反馈">
          <div class="section-head">
            <h2 class="ws-section-title">最近反馈</h2>
            <RouterLink to="/student/feedback" class="ws-link section-more">
              全部反馈
              <AppIcon name="arrow-right" :size="14" aria-hidden="true" />
            </RouterLink>
          </div>

          <div v-if="recentFeedback.length" class="feedback-list">
            <article
              v-for="item in recentFeedback"
              :key="`${item.kind}-${item.id}`"
              class="feedback-item"
            >
              <div class="feedback-top">
                <span class="feedback-kind">
                  <AppIcon :name="kindIcon[item.kind] || 'assignment'" :size="15" aria-hidden="true" />
                  {{ kindLabel[item.kind] || item.kind }}
                </span>
                <strong class="feedback-title">{{ item.title }}</strong>
                <span v-if="!isScoped && item.course_title" class="ws-muted feedback-course">· {{ item.course_title }}</span>
                <span v-if="item.grading_source_label" class="ws-muted feedback-source">
                  · {{ item.grading_source_label }}
                </span>
                <span class="feedback-score ws-mono" :class="{ 'is-scored': item.score != null }">
                  {{ formatFeedbackScore(item) }}
                </span>
                <span v-if="item.graded_at" class="feedback-time ws-mono">{{ formatFeedbackTime(item.graded_at) }}</span>
              </div>

              <div class="feedback-bottom">
                <blockquote v-if="item.feedback" class="feedback-quote">{{ item.feedback }}</blockquote>
                <span v-else class="ws-muted feedback-no-quote">暂无评语</span>
                <button
                  type="button"
                  class="ws-link feedback-action"
                  :disabled="!isStudentRoute(item.route)"
                  @click="go(item.route)"
                >
                  查看批改
                  <AppIcon name="chevron-right" :size="14" aria-hidden="true" />
                </button>
              </div>
            </article>
          </div>
          <p v-else class="empty-inline">暂无最近反馈。</p>
        </section>

        <!-- ── 未选单课时：简洁的本学期课程切换行（不折叠平行班） ── -->
        <section v-if="!isScoped" class="overview-courses" aria-label="本学期课程">
          <div class="section-head">
            <h2 class="ws-section-title">全部课程 · 本学期</h2>
            <RouterLink to="/student/courses" class="ws-link section-more">
              查看全部课程
              <AppIcon name="arrow-right" :size="14" aria-hidden="true" />
            </RouterLink>
          </div>

          <div v-if="visibleCourses.length" class="flat-course-list">
            <button
              v-for="entry in visibleCourses"
              :key="entry.key"
              type="button"
              class="flat-course-row"
              @click="selectCourseEntry(entry)"
            >
              <span class="flat-course-main">
                <strong class="flat-course-title">{{ entry.title }}</strong>
                <span class="flat-course-meta">{{ entrySubtitle(entry) || courseOfferingLabel(entry.offering) || '待安排教学班' }}</span>
              </span>
              <span class="flat-course-right">
                <span v-if="entry.pendingAssignmentCount > 0" class="ws-muted ws-mono">{{ entry.pendingAssignmentCount }} 份待交</span>
                <span v-else-if="entry.upcomingExamCount > 0" class="ws-muted ws-mono">{{ entry.upcomingExamCount }} 场考试</span>
                <span class="ws-link">
                  查看进度
                  <AppIcon name="chevron-right" :size="14" aria-hidden="true" />
                </span>
              </span>
            </button>
          </div>
          <p v-else class="empty-inline">暂无课程，加入课程后将在这里展示学习动态。</p>
        </section>

        <!-- ── 底部克制快捷入口（保留日程/公告已读/自主练习入口） ── -->
        <footer class="dash-utility-bar" aria-label="快捷入口">
          <div class="utility-group">
            <span class="utility-label">自主练习</span>
            <RouterLink to="/student/practice" class="ws-link">练习题库</RouterLink>
            <RouterLink to="/student/practice/mine" class="ws-link">练习记录</RouterLink>
            <RouterLink to="/student/practice/leaderboard" class="ws-link">排行榜</RouterLink>
          </div>
          <div class="utility-group">
            <button type="button" class="ws-link" @click="openScheduleDrawer('schedule')">
              全课程日程
              <span v-if="todayScheduleCount > 0" class="ws-mono">({{ todayScheduleCount }})</span>
            </button>
            <button type="button" class="ws-link" @click="openScheduleDrawer('announcements')">
              课程公告
              <span v-if="unreadAnnouncementCount > 0" class="ws-mono">({{ unreadAnnouncementCount }} 未读)</span>
            </button>
          </div>
        </footer>
      </template>

      <!-- ── 全课程日程与公告抽屉 ─────────────────────────────── -->
      <WsDrawer
        v-model="scheduleDrawerOpen"
        title="日程与公告"
        :subtitle="currentTerm?.name || '全部学期'"
        :width="480"
      >
        <nav class="ws-tabs drawer-tabs" role="tablist" aria-label="日程与公告切换">
          <button
            type="button"
            class="ws-tab"
            :class="{ 'is-active': scheduleDrawerTab === 'schedule' }"
            role="tab"
            :aria-selected="scheduleDrawerTab === 'schedule'"
            @click="scheduleDrawerTab = 'schedule'"
          >
            全课程日程
          </button>
          <button
            type="button"
            class="ws-tab"
            :class="{ 'is-active': scheduleDrawerTab === 'announcements' }"
            role="tab"
            :aria-selected="scheduleDrawerTab === 'announcements'"
            @click="scheduleDrawerTab = 'announcements'"
          >
            课程公告
            <span v-if="unreadAnnouncementCount > 0" class="ws-mono tab-count">{{ unreadAnnouncementCount }}</span>
          </button>
        </nav>

        <div v-if="scheduleDrawerTab === 'schedule'" class="drawer-section">
          <p class="ws-muted drawer-note schedule-note">{{ scheduleNote }}</p>
          <div v-if="fullSchedule.length" class="drawer-list">
            <button
              v-for="item in fullSchedule"
              :key="`sch-${item.kind}-${item.id}`"
              type="button"
              class="drawer-item schedule-item"
              :disabled="!isStudentRoute(item.route)"
              @click="scheduleDrawerOpen = false; go(item.route)"
            >
              <span class="ws-mono schedule-time">{{ formatShortDate(item.time_at) }}</span>
              <span class="drawer-item-copy">
                <strong>{{ item.title }}</strong>
                <small>{{ [item.course_title || kindLabel[item.kind], formatRelativeDateTime(item.time_at)].filter(Boolean).join(' · ') }}</small>
              </span>
              <span v-if="item.in_progress" class="ws-badge is-danger">进行中</span>
            </button>
          </div>
          <p v-else class="empty-inline">暂无日程安排。</p>
        </div>

        <div v-else class="drawer-section">
          <p v-if="noticeError" class="ws-alert is-danger" role="alert">{{ noticeError }}</p>
          <div v-if="activeAnnouncements.length" class="drawer-list">
            <article
              v-for="notice in activeAnnouncements"
              :key="notice.id"
              class="drawer-notice announcement-item"
              :class="{ 'is-unread': !notice.is_read }"
            >
              <div class="drawer-notice-head">
                <strong>{{ notice.title }}</strong>
                <span class="notice-state" :class="{ 'is-unread': !notice.is_read }">
                  {{ notice.is_read ? '已读' : '未读' }}
                </span>
              </div>
              <p class="drawer-notice-body">{{ notice.content }}</p>
              <div class="drawer-notice-foot">
                <span class="ws-muted">{{ [notice.author_name, formatFeedbackTime(notice.published_at)].filter(Boolean).join(' · ') }}</span>
                <button
                  v-if="!notice.is_read"
                  type="button"
                  class="ws-link mark-read-btn"
                  :disabled="Boolean(markingNoticeIds[notice.id])"
                  @click="markNoticeRead(notice)"
                >
                  {{ markingNoticeIds[notice.id] ? '正在标记…' : '标记已读' }}
                </button>
              </div>
            </article>
          </div>
          <p v-else class="empty-inline">暂无有效课程公告。</p>
        </div>
      </WsDrawer>

      <!-- ── 移动端切换课程抽屉（S56） ─────────────────────────── -->
      <WsDrawer
        v-model="courseDrawerOpen"
        title="切换课程"
        :subtitle="currentTerm?.name || '全部学期'"
        :width="380"
      >
        <div class="drawer-section">
          <div v-if="context.state.terms.length > 1" class="drawer-terms">
            <p class="ws-label">学期</p>
            <div class="term-chip-list">
              <button
                v-for="term in context.state.terms"
                :key="term.id"
                type="button"
                class="ws-btn ws-btn-sm"
                :class="{ 'ws-btn-primary': term.id === context.state.termId }"
                @click="chooseTermInDrawer(term.id)"
              >
                {{ term.name }}
              </button>
            </div>
          </div>

          <button
            type="button"
            class="ws-side-link"
            :class="{ 'is-active': !isScoped }"
            @click="selectAllCoursesOverview"
          >
            全部课程概览
          </button>

          <ul v-if="visibleCourses.length" class="ws-side-list drawer-course-list">
            <li v-for="entry in visibleCourses" :key="entry.key">
              <button
                type="button"
                class="ws-side-item"
                :class="{ 'is-active': selectedCourseId === entry.courseId && (entry.offeringId == null ? selectedOfferingId == null : selectedOfferingId === entry.offeringId) }"
                @click="selectCourseEntry(entry)"
              >
                <span class="ws-side-item-title">{{ entry.title }}</span>
                <span v-if="entrySubtitle(entry)" class="ws-side-item-meta">{{ entrySubtitle(entry) }}</span>
              </button>
            </li>
          </ul>
          <p v-else class="empty-inline">当前学期暂无已加入课程。</p>

          <div class="ws-side-rule"></div>
          <RouterLink to="/student/courses" class="ws-link" @click="courseDrawerOpen = false">
            查看全部课程
            <AppIcon name="arrow-right" :size="14" aria-hidden="true" />
          </RouterLink>
        </div>
      </WsDrawer>
    </section>
  </AppLayout>
</template>

<style scoped>
.student-dashboard {
  display: flex;
  flex-direction: column;
  gap: 0;
  max-width: 1120px;
  color: var(--ws-ink, #222a29);
  font-family: var(--ws-font-body, system-ui, sans-serif);
}

.dash-loading {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 8px 0;
}

.skel {
  border-radius: var(--ws-radius, 4px);
  background: var(--ws-surface-subtle, #f0f2ed);
}
.skel.is-title { height: 34px; width: 42%; }
.skel.is-sub { height: 18px; width: 52%; }
.skel.is-bar { height: 68px; width: 100%; margin-top: 12px; }
.skel.is-table { height: 220px; width: 100%; margin-top: 12px; }

.dash-error {
  min-height: 260px;
}

.overview-scope-badge {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--ws-success-soft, #e7f4ed);
  color: var(--ws-success-ink, #1d6549);
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 0.02em;
}

/* ── 页头 ─────────────────────────────────────────────────────── */
.dash-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 20px;
  padding-bottom: 22px;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
}

.dash-head-main {
  min-width: 0;
  flex: 1;
}

.dash-title {
  overflow-wrap: anywhere;
}

.dash-meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 12px;
  margin-top: 10px;
  font-size: 14px;
  color: var(--ws-muted, #596862);
}

.meta-sep {
  color: var(--ws-border-strong, #cfd5cf);
}

.meta-link {
  font-size: 14px;
}

.is-muted-link {
  color: var(--ws-muted, #596862);
  font-weight: 400;
}

.is-muted-link:hover {
  color: var(--ws-primary, #136548);
}

.dash-date-btn {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-height: 36px;
  padding: 4px 10px;
  border: 1px solid transparent;
  border-radius: var(--ws-radius, 4px);
  background: transparent;
  color: var(--ws-muted, #596862);
  font-size: 14px;
  white-space: nowrap;
  flex-shrink: 0;
  cursor: pointer;
}

.dash-date-btn:hover {
  border-color: var(--ws-border, #e1e4df);
  background: var(--ws-surface-hover, #f4f5f1);
  color: var(--ws-ink, #222a29);
}

.mobile-course-trigger {
  display: none;
  margin-left: auto;
  min-height: 36px;
  padding-inline: 6px;
  font-size: 14px;
}

/* ── 跨课紧急提醒 ──────────────────────────────────────────────── */
.urgent-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px 16px;
  margin-top: 16px;
}

.urgent-banner-copy {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.urgent-banner-action {
  color: var(--ws-warning, #9a5a16);
  font-weight: 600;
  white-space: nowrap;
}

.retry-inline {
  margin-left: 8px;
  font-size: 13px;
}

/* ── 上次学到 + 分段进度条 ─────────────────────────────────────── */
.continue-section {
  display: flex;
  flex-direction: column;
  gap: 18px;
  padding: 24px 0 26px;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
}

.continue-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 20px;
}

.continue-copy {
  min-width: 0;
  flex: 1;
}

.continue-kicker-line {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 6px 14px;
}

.continue-kicker {
  font-size: 14px;
  color: var(--ws-muted, #596862);
  white-space: nowrap;
}

.continue-title {
  margin: 0;
  font-size: 18px;
  font-weight: 600;
  color: var(--ws-ink, #222a29);
  line-height: 1.4;
  overflow-wrap: anywhere;
}

.is-mobile-block,
.mobile-progress-inline,
.mobile-progress-track {
  display: none;
}

.continue-progress {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 10px;
  margin: 8px 0 0;
  font-size: 13px;
  color: var(--ws-muted, #596862);
}

.continue-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-shrink: 0;
}

.catalog-btn {
  min-height: 40px;
  height: 40px;
}

.continue-btn {
  min-height: 40px;
  height: 40px;
  padding-inline: 20px;
}

.seg-bar-scroll {
  width: 100%;
  overflow-x: auto;
  padding-bottom: 2px;
}

.seg-bar {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  min-width: min(100%, 540px);
}

.seg-chapter {
  min-width: 70px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.seg-cells {
  display: flex;
  gap: 3px;
  width: 100%;
}

.seg-cell {
  flex: 1 1 0;
  min-width: 4px;
  height: 7px;
  border-radius: 2px;
  background: #e4e7e2;
  border: 1px solid transparent;
}

.seg-cell.is-completed {
  background: var(--ws-primary, #136548);
  border-color: var(--ws-primary, #136548);
}

.seg-cell.is-current {
  background: var(--ws-selected, #e1ebe3);
  border-color: var(--ws-primary, #136548);
}

.seg-cell.is-empty {
  background: transparent;
  border: 1px dashed var(--ws-border-strong, #cfd5cf);
}

.seg-label {
  display: flex;
  align-items: baseline;
  gap: 5px;
  color: var(--ws-muted, #596862);
  font-size: 12px;
  text-decoration: none;
}

.seg-label:hover,
.seg-label.is-active {
  color: var(--ws-primary, #136548);
  font-weight: 600;
}

.seg-label-text {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* ── 任务区 ───────────────────────────────────────────────────── */
.tasks-section {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 20px 0 28px;
}

.tasks-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px 16px;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
}

.task-tabs {
  border-bottom: 0;
}

.tab-count {
  font-size: 13px;
}

.tasks-controls {
  display: flex;
  align-items: center;
  gap: 10px;
  padding-bottom: 4px;
}

.task-type-select :deep(.ws-select-trigger) {
  min-height: 32px;
  padding: 4px 10px;
  border-color: transparent;
  font-size: 13px;
  color: var(--ws-muted, #596862);
}

.task-type-select :deep(.ws-select-trigger:hover) {
  border-color: var(--ws-border, #e1e4df);
  color: var(--ws-ink, #222a29);
}

.controls-sep {
  color: var(--ws-border-strong, #cfd5cf);
}

.sort-btn {
  padding: 6px 8px;
  border: 0;
  border-radius: var(--ws-radius, 4px);
  background: transparent;
  color: var(--ws-muted, #596862);
  font-size: 13px;
  white-space: nowrap;
  cursor: pointer;
}

.sort-btn:hover {
  background: var(--ws-surface-hover, #f4f5f1);
  color: var(--ws-ink, #222a29);
}

.task-partial-alert {
  margin: 0;
}

.task-table-head {
  display: grid;
  grid-template-columns: 92px minmax(180px, 1.8fr) minmax(160px, 1.1fr) minmax(150px, 1.05fr) 110px;
  gap: 14px;
  align-items: center;
  height: var(--ws-table-head-h, 42px);
  padding: 0 12px;
  border-top: 1px solid var(--ws-border, #e1e4df);
  border-bottom: 1px solid var(--ws-border, #e1e4df);
  background: var(--ws-surface-subtle, #f6f6f2);
  color: var(--ws-muted, #596862);
  font-size: 13px;
  font-weight: 500;
}

.task-table-head .is-right {
  text-align: right;
}

.task-row {
  display: grid;
  grid-template-columns: 92px minmax(180px, 1.8fr) minmax(160px, 1.1fr) minmax(150px, 1.05fr) 110px;
  gap: 14px;
  align-items: center;
  min-height: 58px;
  padding: 12px;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
  transition: background var(--ws-duration, 150ms) ease;
}

.task-row:hover {
  background: #fafaf7;
}

.task-col-kind {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--ws-muted, #596862);
  font-size: 13px;
  white-space: nowrap;
}

.task-col-title {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.task-title-btn {
  display: inline-flex;
  align-items: center;
  justify-content: flex-start;
  align-self: flex-start;
  max-width: 100%;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--ws-ink, #222a29);
  font-size: 14px;
  font-weight: 600;
  text-align: left;
  cursor: pointer;
  overflow-wrap: anywhere;
}

.task-title-btn:hover:not(:disabled) {
  color: var(--ws-primary, #136548);
}

.task-course-sub {
  font-size: 12px;
  color: var(--ws-muted, #596862);
}

.task-col-due {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 4px 8px;
  font-size: 13px;
  color: var(--ws-ink, #222a29);
}

.task-col-due.is-urgent {
  color: var(--ws-danger, #a23e33);
  font-weight: 500;
}

.task-due-suffix {
  font-size: 12px;
  color: var(--ws-muted, #596862);
  font-weight: 400;
}

.task-col-status {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px 8px;
  font-size: 13px;
}

.task-status-text {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--ws-muted, #596862);
}

.task-status-text.is-danger { color: var(--ws-danger, #a23e33); font-weight: 500; }
.task-status-text.is-primary { color: var(--ws-primary, #136548); font-weight: 500; }
.task-status-text.is-warning { color: var(--ws-warning, #9a5a16); font-weight: 500; }

.status-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
  flex-shrink: 0;
}

.task-status-hint {
  font-size: 12px;
  color: var(--ws-muted, #596862);
}

.task-col-action {
  display: flex;
  justify-content: flex-end;
}

.task-action-btn {
  font-size: 13px;
  white-space: nowrap;
}

.compact-empty {
  min-height: 120px;
  padding: 24px 12px;
}

/* ── 最近反馈 ─────────────────────────────────────────────────── */
.feedback-section,
.overview-courses {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 18px 0 24px;
}

.section-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
}

.section-more {
  font-size: 13px;
}

.feedback-list {
  display: flex;
  flex-direction: column;
}

.feedback-item {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 16px 0;
  border-top: 1px solid var(--ws-border, #e1e4df);
}

.feedback-top {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 6px 14px;
}

.feedback-kind {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: var(--ws-muted, #596862);
}

.feedback-title {
  font-size: 15px;
  font-weight: 600;
  color: var(--ws-ink, #222a29);
}

.feedback-course {
  font-size: 13px;
}

.feedback-score {
  font-size: 16px;
  font-weight: 600;
  color: var(--ws-muted, #596862);
}

.feedback-score.is-scored {
  color: var(--ws-primary, #136548);
}

.feedback-time {
  margin-left: auto;
  font-size: 13px;
  color: var(--ws-muted, #596862);
}

.feedback-bottom {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}

.feedback-quote {
  margin: 0;
  padding: 4px 0 4px 14px;
  border-left: 2px solid #9ab3a7;
  color: var(--ws-ink, #222a29);
  font-size: 14px;
  line-height: 1.6;
  overflow-wrap: anywhere;
}

.feedback-no-quote {
  font-size: 13px;
}

.feedback-action {
  font-size: 13px;
  white-space: nowrap;
  flex-shrink: 0;
}

/* ── 未选单课时的简洁课程列表 ──────────────────────────────────── */
.flat-course-list {
  display: flex;
  flex-direction: column;
  border-top: 1px solid var(--ws-border, #e1e4df);
}

.flat-course-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px 16px;
  width: 100%;
  min-height: 58px;
  padding: 12px 4px;
  border: 0;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
  background: transparent;
  text-align: left;
  cursor: pointer;
}

.flat-course-row:hover {
  background: #fafaf7;
}

.flat-course-main {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}

.flat-course-title {
  font-size: 15px;
  font-weight: 600;
  color: var(--ws-ink, #222a29);
}

.flat-course-meta {
  font-size: 13px;
  color: var(--ws-muted, #596862);
}

.flat-course-right {
  display: inline-flex;
  align-items: center;
  gap: 16px;
  font-size: 13px;
}

/* ── 底部快捷行 ───────────────────────────────────────────────── */
.dash-utility-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px 24px;
  margin-top: 12px;
  padding-top: 16px;
  border-top: 1px solid var(--ws-border, #e1e4df);
  font-size: 13px;
}

.utility-group {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 16px;
}

.utility-label {
  color: var(--ws-muted, #596862);
  font-weight: 500;
}

.empty-inline {
  margin: 0;
  padding: 14px 0;
  font-size: 13px;
  color: var(--ws-muted, #596862);
}

/* ── 抽屉内容 ─────────────────────────────────────────────────── */
.drawer-tabs {
  margin-bottom: 16px;
}

.drawer-section {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.drawer-note {
  margin: 0;
  font-size: 13px;
}

.drawer-list {
  display: flex;
  flex-direction: column;
}

.drawer-item {
  display: flex;
  align-items: center;
  gap: 14px;
  width: 100%;
  padding: 12px 4px;
  border: 0;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
  background: transparent;
  text-align: left;
  cursor: pointer;
}

.drawer-item:hover:not(:disabled) {
  background: #fafaf7;
}

.schedule-time {
  flex-shrink: 0;
  font-size: 13px;
  color: var(--ws-muted, #596862);
  min-width: 56px;
}

.drawer-item-copy {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
  flex: 1;
}

.drawer-item-copy strong {
  font-size: 14px;
  color: var(--ws-ink, #222a29);
}

.drawer-item-copy small {
  font-size: 12px;
  color: var(--ws-muted, #596862);
}

.drawer-notice {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 14px 0;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
}

.drawer-notice-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
}

.drawer-notice-body {
  margin: 0;
  font-size: 13px;
  line-height: 1.65;
  color: var(--ws-ink, #222a29);
  white-space: pre-wrap;
}

.drawer-notice-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  font-size: 12px;
}

.notice-state {
  font-size: 12px;
  color: var(--ws-muted, #596862);
}

.notice-state.is-unread {
  color: var(--ws-primary, #136548);
  font-weight: 600;
}

.drawer-terms {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-bottom: 6px;
}

.term-chip-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.drawer-course-list {
  margin-top: 4px;
}

/* ── 响应式（<= 1120px / <= 720px S56） ───────────────────────── */
@media (max-width: 1120px) {
  .mobile-course-trigger {
    display: inline-flex;
  }
}

@media (max-width: 820px) {
  .dash-date-btn,
  .hide-mobile {
    display: none;
  }
  .dash-title {
    font-size: 26px;
  }
  .dash-head {
    padding-bottom: 16px;
  }
  .continue-section {
    padding: 18px 0 20px;
    border-bottom: 0;
  }
  .continue-row {
    flex-direction: column;
    gap: 14px;
  }
  .is-desktop-inline,
  .continue-progress,
  .seg-bar-scroll,
  .tasks-controls,
  .task-table-head {
    display: none;
  }
  .is-mobile-block {
    display: block;
    margin-top: 10px;
    font-size: 18px;
  }
  .mobile-progress-inline {
    display: inline-flex;
    align-items: baseline;
    gap: 8px;
    font-size: 13px;
    color: var(--ws-muted, #596862);
  }
  .mobile-progress-track {
    display: block;
    width: 100%;
    height: 5px;
    margin-top: 14px;
    border-radius: 3px;
    background: #e4e7e2;
    overflow: hidden;
  }
  .mobile-progress-fill {
    display: block;
    height: 100%;
    background: var(--ws-primary, #136548);
  }
  .continue-actions {
    width: 100%;
    justify-content: space-between;
  }
  .catalog-btn {
    border-color: transparent;
    padding-inline: 0;
    color: var(--ws-primary, #136548);
  }
  .continue-btn {
    min-height: 44px;
    height: 44px;
    padding-inline: 22px;
  }
  .task-row {
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    gap: 6px 10px;
    padding: 14px 0;
    min-height: 68px;
  }
  .task-col-kind { order: 1; flex: 0 0 auto; }
  .task-kind-icon { display: none; }
  .task-col-title { order: 2; flex: 1 1 calc(100% - 64px); }
  .task-col-due { order: 3; flex: 0 0 auto; font-size: 12px; color: var(--ws-muted, #596862); }
  .task-col-status { order: 4; flex: 1 1 auto; font-size: 12px; }
  .task-status-hint { display: none; }
  .task-col-action { order: 5; flex: 0 0 auto; margin-left: auto; }
  .feedback-bottom {
    flex-direction: column;
    align-items: flex-start;
  }
  .feedback-time {
    margin-left: 0;
  }
}
</style>
