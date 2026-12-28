<script setup>
// 课程详情页（S03–S04, S06–S12, S52）：
// 8 个页签通过 ?tab=... 双向同步，支持浏览器前进/后退并保留 offering_id。
// 未加入（S12）绝不请求章节、作业、考试、实验、进度或 dashboard；仅 can_enroll === true 展示加入按钮。
// 局部失败（S52）保留已加载页头与其他可用页签，提供按范围重试并隔离迟到响应。

import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import AppLayout from '../../components/layout/AppLayout.vue'
import StudentCourseHero from '../../components/student/StudentCourseHero.vue'
import StudentCourseTabs from '../../components/student/StudentCourseTabs.vue'
import StudentCourseGrades from '../../components/student/StudentCourseGrades.vue'
import CourseMaterialsView from '../shared/CourseMaterialsView.vue'
import SafeHtml from '../../components/common/SafeHtml.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import { announcementsAPI } from '../../api/announcements.js'
import { assignmentsAPI } from '../../api/assignments.js'
import { coursesAPI } from '../../api/courses.js'
import { dashboardAPI } from '../../api/dashboard.js'
import { examsAPI } from '../../api/exams.js'
import { offeringsAPI } from '../../api/offerings.js'
import { progressAPI } from '../../api/progress.js'
import { emitStudentUnreadCount } from '../../components/student/layout/studentNavigation.js'
import { useAppStore } from '../../stores/app.js'
import { useStudentContext } from '../../stores/studentContext.js'
import { getCourseCoverUrl } from '../../utils/courseCover.js'
import { parseApiDateTime } from '../../utils/format.js'
import { createLatestRequestGuard } from '../../utils/latestRequest.js'
import { renderMarkdown } from '../../utils/markdown.js'
import { fetchAllPages } from '../../utils/pagination.js'
import { feedbackStatus } from '../../utils/studentUi.js'

const route = useRoute()
const router = useRouter()
const app = useAppStore()
const studentContext = useStudentContext()

const TAB_KEYS = ['overview', 'chapters', 'assignments', 'experiments', 'exams', 'announcements', 'materials', 'grades']
const selectedTab = () => (TAB_KEYS.includes(route.query?.tab) ? route.query.tab : 'overview')
const tab = ref(selectedTab())

const course = ref(null)
const chapters = ref([])
const allAssignments = ref([])
const allExams = ref([])
const dashboard = ref(null)
const releasedExperiments = ref([])
const courseProgress = ref(null)

const loading = ref(true)
const enrolling = ref(false)
const enrolled = ref(false)
const fetchError = ref(false)
const notFound = ref(false)
const forbidden = ref(false)
const gradeCourseTitle = ref('')

// 独立子资源状态：'idle' | 'loading' | 'ok' | 'error' | 'forbidden'
const chaptersState = ref('idle')
const assignmentsState = ref('idle')
const examsState = ref('idle')
const experimentsState = ref('idle')
const dashboardState = ref('idle')
const progressState = ref('idle')

const expandedChapters = reactive({})
const expandedOverviewChapters = reactive({})
const expandedAnnouncements = reactive({})
const markingNoticeIds = reactive({})
const noticeError = ref('')
const selectedOverviewChapterId = ref(null)

let fetchGeneration = 0
let lastExperimentsOfferingId = null

const chaptersGuard = createLatestRequestGuard()
const assignmentsGuard = createLatestRequestGuard()
const examsGuard = createLatestRequestGuard()
const experimentsGuard = createLatestRequestGuard()
const progressGuard = createLatestRequestGuard()
const dashboardGuard = createLatestRequestGuard()

const courseId = computed(() => route.params.id)
const canEnroll = computed(() => course.value?.can_enroll === true)
const courseCoverUrl = computed(() => (course.value ? getCourseCoverUrl(course.value) : ''))
const courseDescriptionHtml = computed(() => renderMarkdown(course.value?.description))
const courseOfferings = computed(() => course.value?.course_offerings || [])

const experimentsLoadFailed = computed(() => experimentsState.value === 'error')
const experimentsLoading = computed(() => experimentsState.value === 'loading')
const progressKnown = computed(() => progressState.value === 'ok' && courseProgress.value != null)

const timeFmt = new Intl.DateTimeFormat('zh-CN', {
  month: 'numeric',
  day: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  hour12: false,
})
const kindLabel = { assignment: '作业', exam: '考试', experiment: '实验' }
const contentTypeLabel = { markdown: '讲义', video: '视频', notebook: 'Notebook' }

const examStatusMap = {
  scheduled: { label: '未开始', tone: 'muted', action: '查看安排' },
  ready: { label: '可入场', tone: 'primary', action: '进入考场' },
  in_progress: { label: '作答中', tone: 'danger', action: '继续考试' },
  submitted: { label: '已交卷', tone: 'muted', action: '查看提交' },
  grading: { label: '评分中', tone: 'muted', action: '查看提交' },
  review_required: { label: '待复核', tone: 'warning', action: '查看提交' },
  graded: { label: '已评分', tone: 'primary', action: '查看结果' },
  missed: { label: '已错过', tone: 'muted', action: '查看详情' },
}

const currentOffering = computed(() => {
  const offerings = courseOfferings.value
  const requested = route.query?.offering_id ? Number(route.query.offering_id) : null
  // 详情接口也会返回已关闭学期，不能直接把最早的旧班当成当前班。
  return offerings.find(item => Number(item.id) === requested)
    || offerings.find(item => item.term_status !== 'closed' && !item.read_only)
    || offerings.find(item => item.term_status !== 'closed')
    || offerings[0]
    || null
})

const offeringId = computed(() => (currentOffering.value ? Number(currentOffering.value.id) : null))
const displayedCourse = computed(() => (
  currentOffering.value && course.value
    ? { ...course.value, course_offerings: [currentOffering.value] }
    : course.value
))

const completedLessonSet = computed(() => {
  const set = new Set()
  for (const item of courseProgress.value?.items || []) {
    if (item?.status === 'completed') set.add(Number(item.lesson_id))
  }
  return set
})

const totalLessons = computed(() => {
  if (chapters.value.length) {
    let count = 0
    for (const ch of chapters.value) count += ch?.lessons?.length || 0
    return count
  }
  return Number(courseProgress.value?.total ?? 0)
})

const progressPercent = computed(() => (
  progressKnown.value && courseProgress.value?.percent != null
    ? courseProgress.value.percent
    : null
))

const progressTotal = computed(() => (
  progressKnown.value && courseProgress.value?.total != null
    ? courseProgress.value.total
    : totalLessons.value
))

const progressCompleted = computed(() => (
  progressKnown.value && courseProgress.value?.completed != null
    ? courseProgress.value.completed
    : completedLessonSet.value.size
))

const nextLesson = computed(() => {
  const nextId = courseProgress.value?.next_lesson_id
  if (nextId == null) return null
  for (const ch of chapters.value) {
    for (const l of ch?.lessons || []) {
      if (l.id === nextId) return l
    }
  }
  return null
})

/**
 * 课时状态：
 * - completed：服务端已完成
 * - current：仅服务端 next_lesson_id（且未完成）；绝不把所有 in_progress 当作当前一步
 * - locked：其余未完成课时（保留类名兼容既有测试，展示文案为“未学习”，仍可点击阅读）
 * - unknown：进度未加载或失败
 */
const lessonStates = computed(() => {
  const states = new Map()
  if (!progressKnown.value) {
    for (const ch of chapters.value) {
      for (const l of ch?.lessons || []) states.set(l.id, 'unknown')
    }
    return states
  }
  const completed = completedLessonSet.value
  const nextId = courseProgress.value?.next_lesson_id ?? null
  for (const ch of chapters.value) {
    for (const l of ch?.lessons || []) {
      if (completed.has(Number(l.id))) states.set(l.id, 'completed')
      else if (nextId != null && Number(l.id) === Number(nextId)) states.set(l.id, 'current')
      else states.set(l.id, 'locked')
    }
  }
  return states
})

const chapterSegments = computed(() => {
  const nextId = courseProgress.value?.next_lesson_id ?? null
  return chapters.value.map((ch, index) => {
    const num = (ch.order_index ?? index) + 1
    const list = ch?.lessons || []
    let completedCount = 0
    let isCurrent = false
    const lessons = list.map((l, li) => {
      const state = lessonStates.value.get(l.id) || (progressKnown.value ? 'locked' : 'unknown')
      if (state === 'completed') completedCount += 1
      if (nextId != null && Number(l.id) === Number(nextId)) isCurrent = true
      return { id: l.id, title: l.title, code: `${num}.${li + 1}`, state }
    })
    return {
      id: ch.id,
      index,
      num,
      padded: String(num).padStart(2, '0'),
      title: ch.title,
      shortTitle: stripChapterPrefix(ch.title),
      totalCount: list.length,
      completedCount,
      isCurrent,
      lessons,
      weight: Math.max(list.length, 1),
    }
  })
})

const activeSegmentChapter = computed(() => {
  if (!chapterSegments.value.length) return null
  if (selectedOverviewChapterId.value != null) {
    const explicit = chapterSegments.value.find(c => c.id === selectedOverviewChapterId.value)
    if (explicit) return explicit
  }
  return chapterSegments.value.find(c => c.isCurrent)
    || chapterSegments.value.find(c => progressKnown.value && c.completedCount < c.totalCount)
    || chapterSegments.value[0]
})

function matchesOffering(item) {
  return (!item.course_id || Number(item.course_id) === Number(courseId.value))
    && (!item.offering_id || Number(item.offering_id) === offeringId.value)
}

function matchesCourse(item) {
  return matchesOffering(item) && (item.course_id != null || item.course_title === course.value?.title)
}

const assignments = computed(() => allAssignments.value.filter(matchesOffering))
const exams = computed(() => allExams.value.filter(matchesOffering))
const pendingTasks = computed(() => (dashboard.value?.priority_items || []).filter(matchesCourse).slice(0, 3))
const courseFeedback = computed(() => (dashboard.value?.recent_feedback || []).filter(matchesCourse))
const courseAnnouncements = computed(() => (
  (dashboard.value?.announcements || []).filter((a) => Number(a.course_id) === Number(courseId.value))
))

const nextExam = computed(() => {
  const now = Date.now()
  const future = exams.value.filter((e) => {
    if (!e.start_at) return false
    const ts = parseApiDateTime(e.start_at).getTime()
    return !Number.isNaN(ts) && ts > now
  })
  return future.sort((a, b) => parseApiDateTime(a.start_at) - parseApiDateTime(b.start_at))[0] || null
})

const releasedExperimentByLesson = computed(() => {
  const map = new Map()
  for (const row of releasedExperiments.value) {
    if (row.entry_kind === 'lesson' && row.status === 'published') {
      map.set(Number(row.entry_id), row)
    }
  }
  return map
})

const experimentLessons = computed(() => {
  const activePriority = new Set(
    (dashboard.value?.priority_items || [])
      .filter(i => i.kind === 'experiment' && typeof i.route === 'string')
      .map(i => i.route.match(/\/notebook\/(\d+)/)?.[1])
      .filter(Boolean)
      .map(Number),
  )
  const gradedFeedback = new Set(
    (dashboard.value?.recent_feedback || [])
      .filter(i => i.kind === 'experiment' && typeof i.route === 'string')
      .map(i => i.route.match(/\/notebook\/(\d+)/)?.[1])
      .filter(Boolean)
      .map(Number),
  )
  const now = Date.now()
  return chapters.value
    .flatMap((ch) => (ch?.lessons || []).filter((l) => l.content_type === 'notebook'))
    .filter((l) => releasedExperimentByLesson.value.has(Number(l.id)))
    .map((l) => {
      const release = releasedExperimentByLesson.value.get(Number(l.id))
      const opensTs = release?.opens_at ? parseApiDateTime(release.opens_at).getTime() : null
      const deadline = release?.deadline || l.due_at || null
      const isNotOpen = opensTs != null && !Number.isNaN(opensTs) && opensTs > now
      let statusLabel = '已发布'
      let statusTone = 'muted'
      let actionLabel = '进入实验'
      if (isNotOpen) {
        statusLabel = '未开放'
      } else if (gradedFeedback.has(Number(l.id))) {
        statusLabel = '已评分'
        statusTone = 'primary'
        actionLabel = '查看反馈'
      } else if (activePriority.has(Number(l.id))) {
        statusLabel = '草稿已保存'
        statusTone = 'primary'
        actionLabel = '继续实验'
      }
      return { lesson: l, deadline, statusLabel, statusTone, actionLabel, isNotOpen }
    })
})

function stripChapterPrefix(title) {
  return String(title || '').replace(/^第\s*\d+\s*章\s*/, '').trim() || String(title || '')
}

function formatChapterHeading(ch, index) {
  const num = (ch.order_index ?? index) + 1
  const title = String(ch.title || '').trim()
  if (/^第\s*[0-9一二三四五六七八九十百]+\s*章/.test(title)) return title
  return `第 ${num} 章  ${title}`
}

function formatTime(value) {
  if (!value) return '—'
  const date = parseApiDateTime(value)
  return Number.isNaN(date.getTime()) ? '—' : timeFmt.format(date)
}

function stateClass(lesson) {
  return `is-${lessonStates.value.get(lesson.id) || (progressKnown.value ? 'locked' : 'unknown')}`
}

function stateText(lesson) {
  const s = lessonStates.value.get(lesson.id)
  if (s === 'completed') return '已完成'
  if (s === 'current') return '学习中'
  if (s === 'unknown') return '—'
  return '未学习'
}

function lessonActionText(lesson) {
  const s = lessonStates.value.get(lesson.id)
  if (lesson.content_type === 'notebook') {
    return s === 'completed' ? '复习实验' : s === 'current' ? '继续实验' : '进入实验'
  }
  if (s === 'completed') return '复习'
  if (s === 'current') return '继续学习'
  return '打开'
}

function stateLabel(lesson, fallback) {
  return `${fallback}，${stateText(lesson)}`
}

function assignmentStatus(a) {
  if (a.is_submitted) return { label: '已提交', tone: 'muted', action: '查看提交' }
  const dueTs = a.due_at ? parseApiDateTime(a.due_at).getTime() : null
  if (dueTs != null && !Number.isNaN(dueTs) && dueTs <= Date.now()) {
    return { label: '已截止', tone: 'danger', action: '查看详情' }
  }
  return { label: '待完成', tone: 'primary', action: '开始作答' }
}

function examStatus(e) {
  if (e.student_status && examStatusMap[e.student_status]) {
    const base = examStatusMap[e.student_status]
    if (e.review_released_at && (e.student_status === 'graded' || e.student_status === 'missed')) {
      return { ...base, action: '查看讲评' }
    }
    return base
  }
  if (e.is_submitted || e.is_completed) return { label: '已交卷', tone: 'muted', action: '查看提交' }
  const endTs = e.end_at ? parseApiDateTime(e.end_at).getTime() : null
  if (endTs != null && !Number.isNaN(endTs) && endTs <= Date.now()) {
    return { label: '已结束', tone: 'muted', action: e.review_released_at ? '查看讲评' : '查看详情' }
  }
  const startTs = e.start_at ? parseApiDateTime(e.start_at).getTime() : null
  if (startTs != null && !Number.isNaN(startTs) && startTs > Date.now()) {
    return { label: '未开始', tone: 'muted', action: '查看安排' }
  }
  return { label: '可入场', tone: 'primary', action: '进入考场' }
}

function scoreTone(item) {
  return { needs_revision: 'is-needs-revision', passed: 'is-passed' }[feedbackStatus(item)] || ''
}

function formatFeedbackScore(item) {
  if (item?.score == null || item?.score === '') return '待评分'
  return item.max_score ? `${item.score} / ${item.max_score} 分` : `${item.score} 分`
}

function isChapterTabExpanded(ch, index) {
  if (ch.id in expandedChapters) return expandedChapters[ch.id]
  const active = activeSegmentChapter.value
  if (active) return active.id === ch.id
  return index === 0
}

function toggleChapterTab(ch, index) {
  expandedChapters[ch.id] = !isChapterTabExpanded(ch, index)
}

function isOverviewChapterExpanded(ch, index) {
  if (ch.id in expandedOverviewChapters) return expandedOverviewChapters[ch.id]
  if (chapters.value.length <= 3) return true
  const active = activeSegmentChapter.value
  if (active) return active.id === ch.id
  return index === 0
}

function toggleOverviewChapter(ch, index) {
  expandedOverviewChapters[ch.id] = !isOverviewChapterExpanded(ch, index)
}

function selectSegmentChapter(seg) {
  selectedOverviewChapterId.value = seg.id
  expandedOverviewChapters[seg.id] = true
}

function isNoticeExpanded(notice, index) {
  if (notice.id in expandedAnnouncements) return expandedAnnouncements[notice.id]
  const firstUnread = courseAnnouncements.value.find(n => !n.is_read)
  if (firstUnread) return firstUnread.id === notice.id
  return index === 0
}

function toggleNotice(notice, index) {
  expandedAnnouncements[notice.id] = !isNoticeExpanded(notice, index)
}

function changeTab(value) {
  tab.value = value
  const query = { ...route.query }
  if (value === 'overview') delete query.tab
  else query.tab = value
  router.push({ path: route.path, query })
}

function switchOffering(nextId) {
  if (!nextId || String(nextId) === String(offeringId.value ?? '')) return
  router.push({ path: route.path, query: { ...route.query, offering_id: String(nextId) } })
}

// ── 独立受守卫的加载函数（支持 S52 局部失败与重试） ───────────────────
function stateFromError(err) {
  return err?.response?.status === 403 ? 'forbidden' : 'error'
}

async function loadChapters(id) {
  const token = chaptersGuard.begin()
  chaptersState.value = 'loading'
  try {
    const list = await fetchAllPages((params) => coursesAPI.getChapters(id, params))
    if (!chaptersGuard.isLatest(token)) return
    chapters.value = list
    chaptersState.value = 'ok'
  } catch (err) {
    if (!chaptersGuard.isLatest(token)) return
    chapters.value = []
    chaptersState.value = stateFromError(err)
  }
}

async function loadAssignments(id) {
  const token = assignmentsGuard.begin()
  assignmentsState.value = 'loading'
  try {
    const list = await fetchAllPages((params) => assignmentsAPI.list({ course_id: id, ...params }))
    if (!assignmentsGuard.isLatest(token)) return
    allAssignments.value = list
    assignmentsState.value = 'ok'
  } catch (err) {
    if (!assignmentsGuard.isLatest(token)) return
    allAssignments.value = []
    assignmentsState.value = stateFromError(err)
  }
}

async function loadExams(id) {
  const token = examsGuard.begin()
  examsState.value = 'loading'
  try {
    const list = await fetchAllPages((params) => examsAPI.list({ course_id: id, ...params }))
    if (!examsGuard.isLatest(token)) return
    allExams.value = list
    examsState.value = 'ok'
  } catch (err) {
    if (!examsGuard.isLatest(token)) return
    allExams.value = []
    examsState.value = stateFromError(err)
  }
}

async function loadOfferingExperiments(offering) {
  const token = experimentsGuard.begin()
  releasedExperiments.value = []
  if (!offering) {
    experimentsState.value = 'ok'
    return
  }
  experimentsState.value = 'loading'
  try {
    const res = await offeringsAPI.experiments(offering)
    if (!experimentsGuard.isLatest(token)) return
    releasedExperiments.value = res.data?.items || []
    experimentsState.value = 'ok'
  } catch (err) {
    if (!experimentsGuard.isLatest(token)) return
    releasedExperiments.value = []
    experimentsState.value = stateFromError(err)
  }
}

async function loadCourseProgress(id, offering) {
  const token = progressGuard.begin()
  courseProgress.value = null
  progressState.value = 'loading'
  try {
    const res = await progressAPI.getCourse(id, offering)
    if (!progressGuard.isLatest(token)) return
    courseProgress.value = res.data || null
    progressState.value = 'ok'
  } catch (err) {
    if (!progressGuard.isLatest(token)) return
    courseProgress.value = null
    progressState.value = stateFromError(err)
  }
}

async function loadDashboard(id, offering) {
  const token = dashboardGuard.begin()
  dashboard.value = null
  dashboardState.value = 'loading'
  try {
    const { data } = await dashboardAPI.student({ course_id: id, offering_id: offering })
    if (!dashboardGuard.isLatest(token)) return
    dashboard.value = data
    dashboardState.value = 'ok'
  } catch (err) {
    if (!dashboardGuard.isLatest(token)) return
    dashboard.value = null
    dashboardState.value = stateFromError(err)
  }
}

async function fetchAll() {
  const generation = ++fetchGeneration
  chaptersGuard.invalidate()
  assignmentsGuard.invalidate()
  examsGuard.invalidate()
  experimentsGuard.invalidate()
  progressGuard.invalidate()
  dashboardGuard.invalidate()
  lastExperimentsOfferingId = null
  selectedOverviewChapterId.value = null
  noticeError.value = ''

  const id = courseId.value
  course.value = null
  chapters.value = []
  allAssignments.value = []
  allExams.value = []
  dashboard.value = null
  courseProgress.value = null
  releasedExperiments.value = []
  enrolled.value = false
  chaptersState.value = 'idle'
  assignmentsState.value = 'idle'
  examsState.value = 'idle'
  experimentsState.value = 'idle'
  dashboardState.value = 'idle'
  progressState.value = 'idle'
  loading.value = true
  fetchError.value = false
  notFound.value = false
  forbidden.value = false

  let courseRes
  try {
    courseRes = await coursesAPI.get(id)
    if (generation !== fetchGeneration) return
  } catch (e) {
    if (generation !== fetchGeneration) return
    const status = e.response?.status
    if (status === 403) forbidden.value = true
    else if (status === 404) notFound.value = true
    else {
      fetchError.value = true
      app.showToast('加载课程失败', 'error')
    }
    loading.value = false
    return
  }

  course.value = courseRes.data
  enrolled.value = course.value.is_enrolled === true
  if (enrolled.value) {
    const offering = offeringId.value
    lastExperimentsOfferingId = offering
    // 本班实验独立异步加载，不阻塞课程主体展示
    loadOfferingExperiments(offering)
    await Promise.allSettled([
      loadChapters(id),
      loadAssignments(id),
      loadExams(id),
      loadDashboard(id, offering),
      loadCourseProgress(id, offering),
    ])
    if (generation !== fetchGeneration) return
  }
  loading.value = false
}

async function handleEnroll() {
  if (!canEnroll.value || enrolling.value) return
  enrolling.value = true
  try {
    await coursesAPI.enroll(courseId.value)
    app.showToast('选课成功', 'success')
    enrolled.value = true
    await fetchAll()
  } catch (e) {
    const msg = e.response?.data?.detail?.message || '选课失败'
    app.showToast(msg, 'error')
  } finally {
    enrolling.value = false
  }
}

function patchLocalNoticeRead(id, isRead) {
  if (!dashboard.value || !Array.isArray(dashboard.value.announcements)) return
  let delta = 0
  const next = dashboard.value.announcements.map((item) => {
    if (item.id !== id) return item
    if (!item.is_read && isRead) delta = -1
    else if (item.is_read && !isRead) delta = 1
    return { ...item, is_read: isRead }
  })
  dashboard.value = {
    ...dashboard.value,
    announcements: next,
    summary: dashboard.value.summary
      ? {
          ...dashboard.value.summary,
          unread_announcement_count: Math.max(0, (dashboard.value.summary.unread_announcement_count || 0) + delta),
        }
      : dashboard.value.summary,
  }
}

async function markNoticeRead(notice) {
  if (!notice || notice.is_read || markingNoticeIds[notice.id]) return
  noticeError.value = ''
  markingNoticeIds[notice.id] = true
  patchLocalNoticeRead(notice.id, true)
  try {
    const res = await announcementsAPI.markRead(notice.id)
    const returnedUnread = res?.data?.unread_count ?? res?.data?.unread_total
    if (typeof returnedUnread === 'number' && Number.isFinite(returnedUnread)) {
      emitStudentUnreadCount(returnedUnread)
    }
    // 同步侧栏上下文（若已加载且仍未读，避免重复请求，仅触发轻刷新）
    if (studentContext.announcements.value.some(n => n.id === notice.id && !n.is_read)) {
      studentContext.loadScope(courseId.value, offeringId.value)
    }
  } catch {
    patchLocalNoticeRead(notice.id, false)
    noticeError.value = '标记已读失败，已恢复为未读状态，请稍后重试。'
    app.showToast('标记已读失败，请稍后重试', 'error')
  } finally {
    delete markingNoticeIds[notice.id]
  }
}

function goLesson(lesson) {
  const path = `/student/courses/${courseId.value}/lessons/${lesson.id}`
  const hasOfferingContext = route.query?.offering_id || courseOfferings.value.length > 1
  const query = hasOfferingContext && offeringId.value ? { offering_id: String(offeringId.value) } : null
  router.push(query ? { path, query } : path)
}

function goAssignment(id) {
  router.push(`/student/assignments/${id}`)
}

function goExam(id) {
  router.push(`/student/exams/${id}`)
}

function goExperiment(lessonId) {
  const resolvedOfferingId = offeringId.value
  router.push({
    name: 'StudentNotebook',
    params: { id: courseId.value, lid: lessonId },
    query: resolvedOfferingId ? { offering_id: String(resolvedOfferingId) } : {},
  })
}

function goNext() {
  if (nextLesson.value) goLesson(nextLesson.value)
  else changeTab('chapters')
}

function goBack() {
  router.push('/student/courses')
}

function go(target) {
  if (target === '/student' || (typeof target === 'string' && target.startsWith('/student/'))) {
    router.push(target)
  }
}

watch(() => route.query?.tab, () => { tab.value = selectedTab() })
watch(courseId, fetchAll, { immediate: true })
watch(offeringId, (next) => {
  if (!enrolled.value) return
  if (next === lastExperimentsOfferingId) return
  lastExperimentsOfferingId = next
  selectedOverviewChapterId.value = null
  loadOfferingExperiments(next)
  loadCourseProgress(courseId.value, next)
  loadDashboard(courseId.value, next)
})

onBeforeUnmount(() => {
  ++fetchGeneration
  chaptersGuard.invalidate()
  assignmentsGuard.invalidate()
  examsGuard.invalidate()
  experimentsGuard.invalidate()
  progressGuard.invalidate()
  dashboardGuard.invalidate()
})
</script>

<template>
  <AppLayout content-mode="list" :mobile-title="course?.title || '课程详情'">
    <!-- ── 独立授权的课程成绩（兼容内容权限失效时的往期成绩） ── -->
    <section v-if="tab === 'grades'" class="ws-page course-detail">
      <StudentCourseHero
        v-if="course && enrolled"
        :course="displayedCourse"
        :offerings="courseOfferings"
        :selected-offering-id="offeringId || ''"
        :progress="progressKnown ? progressPercent : null"
        :progress-known="progressKnown"
        :total-lessons="totalLessons"
        :completed-lessons="progressCompleted"
        :total-chapters="chapters.length"
        :enrolled="true"
        :show-cover="Boolean(courseCoverUrl)"
        :show-progress="false"
        @continue="goNext"
        @catalog="changeTab('chapters')"
        @select-offering="switchOffering"
        @back="goBack"
      />
      <header v-else class="grades-only-head">
        <button type="button" class="ws-link" @click="goBack">
          <AppIcon name="back" :size="14" aria-hidden="true" />
          返回课程列表
        </button>
        <h1 class="ws-page-title">{{ gradeCourseTitle || '课程成绩' }}</h1>
      </header>

      <StudentCourseTabs :active="tab" :grade-only="!enrolled" @change="changeTab" />

      <!-- 往期成绩可独立授权，显式指定的班级由成绩簿校验，仅缺省时使用课程当前班级。 -->
      <StudentCourseGrades
        :key="courseId"
        :course-id="courseId"
        :offering-id="route.query?.offering_id || offeringId || ''"
        @course-title="gradeCourseTitle = $event"
      />
    </section>

    <!-- ── 加载中 ──────────────────────────────────────────────── -->
    <div v-else-if="loading" class="detail-loading" aria-busy="true">
      <div class="skel is-title"></div>
      <div class="skel is-meta"></div>
      <div class="skel is-tabs"></div>
      <div class="skel is-block"></div>
    </div>

    <!-- ── 通用失败 / 403 / 404 ──────────────────────────────── -->
    <div v-else-if="fetchError" class="ws-empty empty-state" role="alert">
      <strong>加载课程失败</strong>
      <p>请检查网络后重试。</p>
      <button type="button" class="ws-btn ws-btn-primary retry-btn" @click="fetchAll">重试</button>
    </div>

    <div v-else-if="forbidden" class="ws-empty empty-state">
      <strong>无权访问或课程不可见</strong>
      <p>当前账号没有查看该课程内容的权限。</p>
      <button type="button" class="ws-btn ws-btn-primary back-list-btn" @click="goBack">返回课程列表</button>
    </div>

    <div v-else-if="notFound || !course" class="ws-empty empty-state">
      <strong>课程不存在</strong>
      <p>请确认课程链接是否正确或返回课程列表重新选择。</p>
      <button type="button" class="ws-btn ws-btn-primary back-list-btn" @click="goBack">返回课程列表</button>
    </div>

    <!-- ── S12 未选课：仅展示简介与选课边界，绝不加载受限内容 ── -->
    <section v-else-if="!enrolled" class="ws-page course-detail unenrolled-page">
      <header class="unenrolled-head">
        <nav class="hero-breadcrumb" aria-label="面包屑导航">
          <button type="button" class="ws-link is-muted-link" @click="goBack">我的课程</button>
          <AppIcon name="chevron-right" :size="13" aria-hidden="true" />
          <span class="ws-muted">{{ course.title }}</span>
        </nav>
        <h1 class="ws-page-title">{{ course.title }}</h1>
        <p class="ws-page-sub">
          <span v-if="course.teacher_name">{{ course.teacher_name }}</span>
          <span v-if="course.teacher_name && (course.term_name || course.academic_term?.name)" aria-hidden="true">/</span>
          <span v-if="course.term_name || course.academic_term?.name">{{ course.term_name || course.academic_term?.name }}</span>
          <span v-if="course.code" class="ws-mono">· {{ course.code }}</span>
        </p>
      </header>

      <div class="unenrolled-grid">
        <div class="unenrolled-main">
          <h2 class="ws-section-title">课程简介</h2>
          <SafeHtml v-if="courseDescriptionHtml" class="unenrolled-desc" :html="courseDescriptionHtml" />
          <p v-else class="unenrolled-desc">该课程暂未填写简介。</p>
          <div class="unenrolled-notice">
            你还未选这门课，加入后即可查看对你开放的课程内容。
          </div>
        </div>

        <aside class="unenrolled-aside" aria-label="选课信息">
          <h2 class="ws-section-title">选课信息</h2>
          <dl class="enroll-meta-list">
            <div class="enroll-meta-row">
              <dt>课程状态</dt>
              <dd>{{ canEnroll ? '可加入' : '待安排教学班' }}</dd>
            </div>
            <div v-if="course.term_name || course.academic_term?.name" class="enroll-meta-row">
              <dt>学期</dt>
              <dd>{{ course.term_name || course.academic_term?.name }}</dd>
            </div>
            <div v-if="course.teacher_name" class="enroll-meta-row">
              <dt>授课教师</dt>
              <dd>{{ course.teacher_name }}</dd>
            </div>
            <div v-if="course.code" class="enroll-meta-row">
              <dt>课程编号</dt>
              <dd class="ws-mono">{{ course.code }}</dd>
            </div>
          </dl>

          <button
            v-if="canEnroll"
            type="button"
            class="ws-btn ws-btn-primary enroll-submit-btn hero-enroll-btn"
            :disabled="enrolling"
            @click="handleEnroll"
          >
            {{ enrolling ? '选课中…' : '加入课程' }}
          </button>
          <div v-else class="ws-alert is-warning enroll-blocked">
            课程名单由授课教师或管理员安排教学班，暂不支持自主加入。
          </div>
          <button type="button" class="ws-btn enroll-back-btn back-list-btn" @click="goBack">
            返回课程列表
          </button>
        </aside>
      </div>
    </section>

    <!-- ── 已选课主工作区 ──────────────────────────────────────── -->
    <section v-else class="ws-page course-detail">
      <StudentCourseHero
        :course="displayedCourse"
        :offerings="courseOfferings"
        :selected-offering-id="offeringId || ''"
        :progress="progressKnown ? progressPercent : null"
        :progress-known="progressKnown"
        :total-lessons="totalLessons"
        :completed-lessons="progressCompleted"
        :total-chapters="chapters.length"
        :enrolled="true"
        :show-cover="Boolean(courseCoverUrl)"
        :show-progress="false"
        @continue="goNext"
        @catalog="changeTab('chapters')"
        @select-offering="switchOffering"
        @back="goBack"
      />

      <StudentCourseTabs :active="tab" @change="changeTab" />

      <!-- ── S03 概览 ────────────────────────────────────────── -->
      <div v-if="tab === 'overview'" class="overview-wrap">
        <section class="segment-section" aria-label="课程章节进度">
          <div class="segment-head">
            <h2 class="ws-section-title">
              {{ activeSegmentChapter ? formatChapterHeading(activeSegmentChapter, activeSegmentChapter.index) : '课程进度' }}
            </h2>
            <div class="segment-stat">
              <span v-if="progressState === 'loading'" class="ws-muted">正在加载进度…</span>
              <span v-else-if="!progressKnown" class="ws-muted">
                进度未知
                <button type="button" class="ws-link retry-inline" @click="loadCourseProgress(courseId, offeringId)">重试</button>
              </span>
              <span v-else-if="progressTotal === 0" class="ws-muted">暂无已发布课时</span>
              <span v-else class="ws-muted ws-mono">
                已完成 {{ progressCompleted }} / {{ progressTotal }} 课时
                <template v-if="progressPercent != null && !(progressPercent === 100 && progressCompleted < progressTotal)">
                  · 学习进度 {{ progressPercent }}%
                </template>
              </span>
            </div>
          </div>

          <div
            v-if="progressKnown && chapterSegments.length"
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
                    :title="`${cell.code} ${cell.title}（${cell.state === 'completed' ? '已完成' : cell.state === 'current' ? '当前学习' : '未学习'}）`"
                  ></span>
                  <span v-if="!seg.lessons.length" class="seg-cell is-empty" title="本章节暂无课时"></span>
                </div>
                <button
                  type="button"
                  class="seg-label"
                  :class="{ 'is-active': activeSegmentChapter?.id === seg.id || seg.isCurrent }"
                  @click="selectSegmentChapter(seg)"
                >
                  <span class="ws-mono">{{ seg.padded }}</span>
                  <span class="seg-label-text">{{ seg.shortTitle }}</span>
                </button>
              </div>
            </div>
          </div>
          <p v-else-if="!progressKnown && progressState !== 'loading'" class="ws-help">
            当前无法读取服务端进度记录，暂不展示逐课时进度格。
          </p>
        </section>

        <div class="overview-grid">
          <div class="overview-left">
            <section class="editorial-block">
              <div class="block-head">
                <h3 class="block-title">章节路径</h3>
                <button type="button" class="ws-link block-more" @click="changeTab('chapters')">
                  全部章节
                  <AppIcon name="arrow-right" :size="14" aria-hidden="true" />
                </button>
              </div>

              <div v-if="chaptersState === 'error' || chaptersState === 'forbidden'" class="ws-empty compact-empty" role="alert">
                <strong>{{ chaptersState === 'forbidden' ? '无权查看章节内容' : '章节加载失败' }}</strong>
                <button v-if="chaptersState === 'error'" type="button" class="ws-btn ws-btn-sm retry-btn" @click="loadChapters(courseId)">重试</button>
              </div>
              <ul v-else-if="chapters.length" class="chapter-list">
                <li v-for="(ch, ci) in chapters" :key="ch.id" class="chapter-group">
                  <button
                    type="button"
                    class="chapter-group-toggle"
                    :aria-expanded="isOverviewChapterExpanded(ch, ci)"
                    @click="toggleOverviewChapter(ch, ci)"
                  >
                    <AppIcon :name="isOverviewChapterExpanded(ch, ci) ? 'chevron-down' : 'chevron-right'" :size="15" aria-hidden="true" />
                    <span class="chapter-group-title">{{ formatChapterHeading(ch, ci) }}</span>
                    <span class="ws-muted ws-mono chapter-group-count">{{ ch.lessons?.length || 0 }} 课时</span>
                  </button>

                  <div v-if="isOverviewChapterExpanded(ch, ci)" class="chapter-group-rows">
                    <button
                      v-for="(l, li) in ch.lessons || []"
                      :key="l.id"
                      type="button"
                      class="chapter-row"
                      :class="stateClass(l)"
                      :aria-label="stateLabel(l, l.title)"
                      @click="goLesson(l)"
                    >
                      <span class="chapter-row-main">
                        <span class="chapter-row-title">
                          <span class="ws-mono chapter-row-code">{{ (ch.order_index ?? ci) + 1 }}.{{ li + 1 }}</span>
                          {{ l.title }}
                        </span>
                        <span class="chapter-row-type">{{ contentTypeLabel[l.content_type] || '课时' }}</span>
                      </span>
                      <span class="chapter-row-state" :class="stateClass(l)">
                        <template v-if="lessonStates.get(l.id) === 'completed'">
                          已完成 <AppIcon name="check" :size="14" aria-hidden="true" />
                        </template>
                        <template v-else>
                          {{ lessonActionText(l) }}
                        </template>
                      </span>
                    </button>
                  </div>
                </li>
              </ul>
              <p v-else class="empty-inline">暂无章节内容</p>
            </section>

            <section v-if="assignments.length || exams.length" class="editorial-block">
              <div class="block-head">
                <h3 class="block-title">最近作业与考试</h3>
              </div>
              <div class="flat-list">
                <button
                  v-for="a in assignments.slice(0, 3)"
                  :key="`a-${a.id}`"
                  type="button"
                  class="flat-row"
                  @click="goAssignment(a.id)"
                >
                  <span class="flat-row-copy">
                    <span class="flat-row-title">{{ a.title }}</span>
                    <span class="flat-row-meta">作业 · 截止 {{ formatTime(a.due_at) }}</span>
                  </span>
                  <span class="ws-link flat-row-action">{{ assignmentStatus(a).action }}</span>
                </button>
                <button
                  v-for="e in exams.slice(0, 3)"
                  :key="`e-${e.id}`"
                  type="button"
                  class="flat-row"
                  @click="goExam(e.id)"
                >
                  <span class="flat-row-copy">
                    <span class="flat-row-title">{{ e.title }}</span>
                    <span class="flat-row-meta">考试 · {{ formatTime(e.start_at) }}</span>
                  </span>
                  <span class="ws-link flat-row-action">{{ examStatus(e).action }}</span>
                </button>
              </div>
            </section>
          </div>

          <aside class="overview-right" aria-label="近期安排与动态">
            <section class="aside-block">
              <h3 class="ws-section-title aside-heading">近期安排</h3>
              <div v-if="pendingTasks.length || nextExam" class="flat-list">
                <button
                  v-for="item in pendingTasks"
                  :key="`${item.kind}-${item.id}`"
                  type="button"
                  class="aside-row"
                  @click="go(item.route)"
                >
                  <span class="aside-row-copy">
                    <span class="aside-row-title">{{ item.title }}</span>
                    <span class="aside-row-meta">
                      {{ kindLabel[item.kind] || item.kind }}
                      <template v-if="item.time_at"> · {{ formatTime(item.time_at) }}</template>
                    </span>
                  </span>
                  <span class="ws-link aside-row-link">前往</span>
                </button>
                <button
                  v-if="nextExam"
                  type="button"
                  class="aside-row"
                  @click="goExam(nextExam.id)"
                >
                  <span class="aside-row-copy">
                    <span class="aside-row-title">下一场考试：{{ nextExam.title }}</span>
                    <span class="aside-row-meta">
                      {{ formatTime(nextExam.start_at) }} · {{ nextExam.duration_minutes }} 分钟
                    </span>
                  </span>
                  <span class="ws-link aside-row-link">{{ examStatus(nextExam).action }}</span>
                </button>
              </div>
              <p v-else-if="dashboardState === 'error'" class="empty-inline">
                近期安排加载失败。
                <button type="button" class="ws-link retry-inline" @click="loadDashboard(courseId, offeringId)">重试</button>
              </p>
              <p v-else class="empty-inline">暂无待办任务</p>
            </section>

            <section class="aside-block">
              <div class="block-head">
                <h3 class="aside-sub">课程公告</h3>
                <button type="button" class="ws-link block-more" @click="changeTab('announcements')">查看全部</button>
              </div>
              <div v-if="courseAnnouncements.length" class="flat-list">
                <button
                  v-for="a in courseAnnouncements.slice(0, 3)"
                  :key="a.id"
                  type="button"
                  class="aside-notice"
                  @click="expandedAnnouncements[a.id] = true; changeTab('announcements')"
                >
                  <span class="aside-notice-title" :class="{ 'is-unread': !a.is_read }">{{ a.title }}</span>
                  <span class="aside-row-meta">{{ [a.author_name, formatTime(a.published_at)].filter(Boolean).join(' · ') }}</span>
                </button>
              </div>
              <p v-else class="empty-inline">暂无公告</p>
            </section>

            <section class="aside-block">
              <div class="block-head">
                <h3 class="aside-sub">课程反馈</h3>
                <button type="button" class="ws-link block-more" @click="go('/student/feedback')">全部反馈</button>
              </div>
              <div v-if="courseFeedback.length" class="flat-list">
                <button
                  v-for="item in courseFeedback.slice(0, 3)"
                  :key="`${item.kind}-${item.id}`"
                  type="button"
                  class="aside-row"
                  @click="go(item.route)"
                >
                  <span class="aside-row-copy">
                    <span class="aside-row-title">{{ item.title }}</span>
                    <span v-if="item.grading_source_label" class="aside-row-meta">
                      {{ item.grading_source_label }}
                    </span>
                    <span class="aside-row-meta">{{ item.feedback || '暂无文字反馈' }}</span>
                  </span>
                  <span class="ws-mono aside-score" :class="scoreTone(item)">
                    {{ formatFeedbackScore(item) }}
                  </span>
                </button>
              </div>
              <p v-else class="empty-inline">暂无反馈</p>
            </section>
          </aside>
        </div>
      </div>

      <!-- ── S04 章节内容 ────────────────────────────────────── -->
      <section v-else-if="tab === 'chapters'" class="tab-panel" aria-label="章节与课时">
        <div v-if="chaptersState === 'error'" class="partial-fail" role="alert">
          <p class="ws-alert is-danger">未能读取章节内容。其他课程内容仍可查看。</p>
          <div class="ws-empty">
            <strong>章节列表暂不可用</strong>
            <p>请检查网络后重试。</p>
            <button type="button" class="ws-btn retry-btn" @click="loadChapters(courseId)">
              <AppIcon name="refresh" :size="14" aria-hidden="true" />
              重新加载章节
            </button>
          </div>
        </div>
        <div v-else-if="chaptersState === 'forbidden'" class="ws-empty">
          <strong>无权查看章节内容</strong>
        </div>
        <div v-else-if="chapters.length" class="accordion-list">
          <div v-for="(ch, ci) in chapters" :key="ch.id" class="accordion-item">
            <button
              type="button"
              class="chapter-accordion-head"
              :aria-expanded="isChapterTabExpanded(ch, ci)"
              @click="toggleChapterTab(ch, ci)"
            >
              <AppIcon
                :name="isChapterTabExpanded(ch, ci) ? 'chevron-down' : 'chevron-right'"
                :size="16"
                class="accordion-chevron"
                aria-hidden="true"
              />
              <span class="ws-mono accordion-index">{{ String((ch.order_index ?? ci) + 1).padStart(2, '0') }}</span>
              <span class="accordion-title">{{ stripChapterPrefix(ch.title) }}</span>
              <span class="ws-muted ws-mono accordion-count">
                <template v-if="progressKnown">
                  {{ chapterSegments[ci]?.completedCount ?? 0 }} / {{ ch.lessons?.length || 0 }} 已完成
                </template>
                <template v-else>
                  {{ ch.lessons?.length || 0 }} 课时
                </template>
              </span>
            </button>

            <div v-if="isChapterTabExpanded(ch, ci)" class="accordion-body">
              <div v-if="ch.lessons?.length" class="ws-table-wrap" tabindex="0" role="region" :aria-label="ch.title">
                <table class="ws-table is-stackable">
                  <thead>
                    <tr>
                      <th scope="col">课时</th>
                      <th scope="col">内容形式</th>
                      <th scope="col">学习状态</th>
                      <th scope="col" class="is-actions">操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="(l, li) in ch.lessons" :key="l.id">
                      <td data-label="课时">
                        <span class="ws-mono lesson-cell-code">{{ (ch.order_index ?? ci) + 1 }}.{{ li + 1 }}</span>
                        <span class="lesson-cell-title">{{ l.title }}</span>
                      </td>
                      <td data-label="内容形式" class="ws-muted">{{ contentTypeLabel[l.content_type] || '课时' }}</td>
                      <td data-label="学习状态">
                        <span class="status-label" :class="stateClass(l)">{{ stateText(l) }}</span>
                      </td>
                      <td data-label="操作" class="is-actions">
                        <button
                          type="button"
                          class="ws-link chapter-row-inline"
                          :class="stateClass(l)"
                          @click="goLesson(l)"
                        >
                          {{ lessonActionText(l) }}
                        </button>
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
              <p v-else class="empty-inline">本章节暂无已发布课时</p>
            </div>
          </div>
        </div>
        <div v-else class="ws-empty">
          <strong>暂无章节内容</strong>
        </div>
      </section>

      <!-- ── S09 作业 ────────────────────────────────────────── -->
      <section v-else-if="tab === 'assignments'" class="tab-panel" aria-label="课程作业">
        <div class="tab-panel-head">
          <h2 class="block-title">课程作业</h2>
          <span v-if="assignmentsState === 'ok'" class="ws-muted ws-mono">{{ assignments.length }} 项</span>
        </div>

        <div v-if="assignmentsState === 'error'" class="partial-fail" role="alert">
          <p class="ws-alert is-danger">未能读取本班作业。其他课程内容仍可查看。</p>
          <div class="ws-empty">
            <strong>作业列表暂不可用</strong>
            <p>请检查网络后重试。</p>
            <button type="button" class="ws-btn retry-btn" @click="loadAssignments(courseId)">
              <AppIcon name="refresh" :size="14" aria-hidden="true" />
              重新加载作业
            </button>
          </div>
        </div>
        <div v-else-if="assignmentsState === 'forbidden'" class="ws-empty">
          <strong>无权查看课程作业</strong>
        </div>
        <div v-else-if="assignments.length" class="ws-table-wrap" tabindex="0" role="region" aria-label="课程作业列表">
          <table class="ws-table is-stackable">
            <thead>
              <tr>
                <th scope="col">名称</th>
                <th scope="col">截止时间</th>
                <th scope="col">状态</th>
                <th scope="col" class="is-actions">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="a in assignments" :key="a.id">
                <td data-label="名称" class="row-primary-text">{{ a.title }}</td>
                <td data-label="截止时间" class="is-numeric">{{ formatTime(a.due_at) }}</td>
                <td data-label="状态">
                  <span class="status-label" :class="`is-${assignmentStatus(a).tone}`">{{ assignmentStatus(a).label }}</span>
                </td>
                <td data-label="操作" class="is-actions">
                  <button type="button" class="ws-link recent-row" @click="goAssignment(a.id)">
                    {{ assignmentStatus(a).action }}
                    <AppIcon name="chevron-right" :size="14" aria-hidden="true" />
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-else class="ws-empty">
          <strong>暂无作业</strong>
        </div>

        <div class="tab-panel-foot">
          <button
            type="button"
            class="ws-link"
            @click="router.push({ path: '/student/assignments', query: { course_id: String(courseId) } })"
          >
            查看全部作业
            <AppIcon name="arrow-right" :size="14" aria-hidden="true" />
          </button>
        </div>
      </section>

      <!-- ── S10 / S52 实验 ─────────────────────────────────── -->
      <section v-else-if="tab === 'experiments'" class="tab-panel" aria-label="本班实验">
        <div class="tab-panel-head">
          <h2 class="block-title">本班实验</h2>
          <span v-if="experimentsState === 'ok'" class="ws-muted ws-mono">{{ experimentLessons.length }} 项</span>
        </div>

        <div v-if="experimentsLoadFailed" class="partial-fail" role="alert">
          <p class="ws-alert is-danger">未能读取本班实验。其他课程内容仍可查看。</p>
          <div class="ws-empty">
            <strong>实验列表暂不可用</strong>
            <p>请检查网络后重试。</p>
            <button type="button" class="ws-btn retry-btn" @click="loadOfferingExperiments(offeringId)">
              <AppIcon name="refresh" :size="14" aria-hidden="true" />
              重新加载实验
            </button>
          </div>
        </div>
        <div v-else-if="experimentsState === 'forbidden'" class="ws-empty">
          <strong>无权查看本班实验</strong>
        </div>
        <div v-else-if="experimentsLoading" class="ws-empty" role="status" aria-busy="true">
          <p>正在加载本班实验…</p>
        </div>
        <div v-else-if="experimentLessons.length" class="ws-table-wrap" tabindex="0" role="region" aria-label="本班实验列表">
          <table class="ws-table is-stackable">
            <thead>
              <tr>
                <th scope="col">名称</th>
                <th scope="col">截止时间</th>
                <th scope="col">状态</th>
                <th scope="col" class="is-actions">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="entry in experimentLessons" :key="entry.lesson.id">
                <td data-label="名称" class="row-primary-text">{{ entry.lesson.title }}</td>
                <td data-label="截止时间" class="is-numeric">{{ formatTime(entry.deadline) }}</td>
                <td data-label="状态">
                  <span class="status-label" :class="`is-${entry.statusTone}`">{{ entry.statusLabel }}</span>
                </td>
                <td data-label="操作" class="is-actions">
                  <button
                    type="button"
                    class="ws-link recent-row"
                    :disabled="entry.isNotOpen"
                    @click="goExperiment(entry.lesson.id)"
                  >
                    {{ entry.isNotOpen ? '尚未开放' : entry.actionLabel }}
                    <AppIcon v-if="!entry.isNotOpen" name="chevron-right" :size="14" aria-hidden="true" />
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-else class="ws-empty">
          <strong>本班暂未发布实验</strong>
          <p>教师向当前教学班发布实验后将显示在这里。</p>
        </div>

        <div class="tab-panel-foot">
          <button type="button" class="ws-link" @click="router.push('/student/experiments')">
            查看全部实验
            <AppIcon name="arrow-right" :size="14" aria-hidden="true" />
          </button>
        </div>
      </section>

      <!-- ── S11 考试 ────────────────────────────────────────── -->
      <section v-else-if="tab === 'exams'" class="tab-panel" aria-label="课程考试">
        <div class="tab-panel-head">
          <h2 class="block-title">课程考试</h2>
          <span v-if="examsState === 'ok'" class="ws-muted ws-mono">{{ exams.length }} 项</span>
        </div>

        <div v-if="examsState === 'error'" class="partial-fail" role="alert">
          <p class="ws-alert is-danger">未能读取本班考试。其他课程内容仍可查看。</p>
          <div class="ws-empty">
            <strong>考试列表暂不可用</strong>
            <p>请检查网络后重试。</p>
            <button type="button" class="ws-btn retry-btn" @click="loadExams(courseId)">
              <AppIcon name="refresh" :size="14" aria-hidden="true" />
              重新加载考试
            </button>
          </div>
        </div>
        <div v-else-if="examsState === 'forbidden'" class="ws-empty">
          <strong>无权查看课程考试</strong>
        </div>
        <div v-else-if="exams.length" class="ws-table-wrap" tabindex="0" role="region" aria-label="课程考试列表">
          <table class="ws-table is-stackable">
            <thead>
              <tr>
                <th scope="col">考试</th>
                <th scope="col">开始时间</th>
                <th scope="col">统一收卷</th>
                <th scope="col">状态</th>
                <th scope="col" class="is-actions">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="e in exams" :key="e.id">
                <td data-label="考试" class="row-primary-text">{{ e.title }}</td>
                <td data-label="开始时间" class="is-numeric">{{ formatTime(e.start_at) }}</td>
                <td data-label="统一收卷" class="is-numeric">{{ formatTime(e.end_at) }}</td>
                <td data-label="状态">
                  <span class="status-label" :class="`is-${examStatus(e).tone}`">{{ examStatus(e).label }}</span>
                </td>
                <td data-label="操作" class="is-actions">
                  <button type="button" class="ws-link exam-row-link" @click="goExam(e.id)">
                    {{ examStatus(e).action }}
                    <AppIcon name="chevron-right" :size="14" aria-hidden="true" />
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-else class="ws-empty">
          <strong>暂无考试</strong>
        </div>

        <div class="tab-panel-foot">
          <button type="button" class="ws-link" @click="router.push('/student/exams')">
            查看全部考试
            <AppIcon name="arrow-right" :size="14" aria-hidden="true" />
          </button>
        </div>
      </section>

      <!-- ── S08 公告 ────────────────────────────────────────── -->
      <section v-else-if="tab === 'announcements'" class="tab-panel" aria-label="课程公告">
        <p v-if="noticeError" class="ws-alert is-danger" role="alert">{{ noticeError }}</p>

        <div v-if="dashboardState === 'error'" class="partial-fail" role="alert">
          <p class="ws-alert is-danger">未能读取课程公告。其他课程内容仍可查看。</p>
          <div class="ws-empty">
            <strong>公告暂不可用</strong>
            <p>请检查网络后重试。</p>
            <button type="button" class="ws-btn retry-btn" @click="loadDashboard(courseId, offeringId)">
              <AppIcon name="refresh" :size="14" aria-hidden="true" />
              重新加载公告
            </button>
          </div>
        </div>
        <div v-else-if="courseAnnouncements.length" class="notice-list">
          <article
            v-for="(a, idx) in courseAnnouncements"
            :key="a.id"
            class="notice-item"
            :class="{ 'is-unread': !a.is_read }"
          >
            <button
              type="button"
              class="notice-head"
              :aria-expanded="isNoticeExpanded(a, idx)"
              @click="toggleNotice(a, idx)"
            >
              <div class="notice-head-copy">
                <div class="notice-title-row">
                  <h3 class="notice-title">{{ a.title }}</h3>
                  <span v-if="a.priority === 'urgent'" class="ws-badge is-danger">紧急</span>
                  <span v-else-if="a.priority === 'important'" class="ws-badge is-warning">重要</span>
                </div>
                <p class="notice-meta">
                  {{ [a.author_name, formatTime(a.published_at)].filter(Boolean).join('  ') }}
                </p>
              </div>
              <span class="notice-read-state" :class="{ 'is-unread': !a.is_read }">
                {{ a.is_read ? '已读' : '未读' }}
              </span>
            </button>

            <div v-if="isNoticeExpanded(a, idx)" class="notice-body">
              <p class="notice-content">{{ a.content }}</p>
              <div v-if="!a.is_read" class="notice-actions">
                <button
                  type="button"
                  class="ws-link mark-read-btn"
                  :disabled="Boolean(markingNoticeIds[a.id])"
                  @click="markNoticeRead(a)"
                >
                  {{ markingNoticeIds[a.id] ? '正在标记…' : '标记已读' }}
                </button>
              </div>
            </div>
          </article>
        </div>
        <div v-else class="ws-empty">
          <strong>暂无公告</strong>
        </div>
      </section>

      <!-- ── S06 课程资料 ────────────────────────────────────── -->
      <CourseMaterialsView
        v-else-if="tab === 'materials'"
        :key="`${courseId}:${offeringId || ''}`"
        embedded
        :course-id="courseId"
        :offering-id="String(route.query?.offering_id || offeringId || '')"
      />
    </section>
  </AppLayout>
</template>

<style scoped>
.course-detail {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.grades-only-head {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 10px;
}

.detail-loading {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 8px 0;
}

.skel {
  border-radius: var(--ws-radius, 4px);
  background: var(--ws-surface-subtle, #f0f2ed);
}
.skel.is-title { height: 34px; width: 46%; }
.skel.is-meta { height: 18px; width: 32%; }
.skel.is-tabs { height: 42px; width: 100%; margin-top: 8px; }
.skel.is-block { height: 180px; width: 100%; }

/* ── S12 未选课 ────────────────────────────────────────────────── */
.unenrolled-head {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-bottom: 20px;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
}

.hero-breadcrumb {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
}

.is-muted-link {
  color: var(--ws-muted, #596862);
  font-weight: 400;
}

.is-muted-link:hover {
  color: var(--ws-primary, #136548);
}

.unenrolled-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 320px;
  gap: 28px 40px;
  align-items: start;
}

.unenrolled-main {
  display: flex;
  flex-direction: column;
  gap: 14px;
  min-width: 0;
}

.unenrolled-desc {
  margin: 0;
  font-size: 14px;
  line-height: 1.75;
  color: var(--ws-ink, #222a29);
  overflow-wrap: break-word;
  min-width: 0;
}

.unenrolled-desc :deep(> :first-child) {
  margin-top: 0;
}

.unenrolled-desc :deep(> :last-child) {
  margin-bottom: 0;
}

.unenrolled-desc :deep(h1),
.unenrolled-desc :deep(h2),
.unenrolled-desc :deep(h3),
.unenrolled-desc :deep(h4) {
  margin: 14px 0 6px;
  font-weight: 600;
  line-height: 1.4;
  color: var(--ws-ink, #222a29);
}

.unenrolled-desc :deep(h1),
.unenrolled-desc :deep(h2) {
  font-size: 16px;
}

.unenrolled-desc :deep(h3),
.unenrolled-desc :deep(h4) {
  font-size: 14.5px;
}

.unenrolled-desc :deep(p) {
  margin: 8px 0;
}

.unenrolled-desc :deep(ul),
.unenrolled-desc :deep(ol) {
  margin: 8px 0;
  padding-left: 22px;
}

.unenrolled-desc :deep(li) {
  margin: 4px 0;
}

.unenrolled-desc :deep(code:not(pre code)) {
  padding: 1px 5px;
  border: 1px solid var(--ws-border, #e1e4df);
  border-radius: 3px;
  background: var(--ws-surface-subtle, #f6f6f2);
  font-family: var(--ws-font-mono, monospace);
  font-size: 0.9em;
}

.unenrolled-desc :deep(pre) {
  margin: 10px 0;
  padding: 12px 14px;
  max-width: 100%;
  overflow-x: auto;
  border: 1px solid var(--ws-border, #e1e4df);
  border-radius: var(--ws-radius, 4px);
  background: var(--ws-surface-subtle, #f6f6f2);
  font-family: var(--ws-font-mono, monospace);
  font-size: 13px;
  line-height: 1.6;
  white-space: pre;
  word-break: normal;
  overflow-wrap: normal;
}

.unenrolled-desc :deep(pre code) {
  padding: 0;
  border: 0;
  background: transparent;
  font: inherit;
  white-space: pre;
  word-break: normal;
  overflow-wrap: normal;
}

.unenrolled-notice {
  padding: 14px 16px;
  border-left: 3px solid #8a9b93;
  border-radius: 0 var(--ws-radius, 4px) var(--ws-radius, 4px) 0;
  background: var(--ws-surface-subtle, #f4f5f1);
  color: var(--ws-ink, #222a29);
  font-size: 14px;
}

.unenrolled-aside {
  display: flex;
  flex-direction: column;
  gap: 16px;
  padding-left: 32px;
  border-left: 1px solid var(--ws-border, #e1e4df);
}

.enroll-meta-list {
  margin: 0;
  display: flex;
  flex-direction: column;
}

.enroll-meta-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 0;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
  font-size: 14px;
}

.enroll-meta-row dt { color: var(--ws-muted, #596862); }
.enroll-meta-row dd { margin: 0; font-weight: 500; color: var(--ws-ink, #222a29); text-align: right; }

.enroll-submit-btn,
.enroll-back-btn {
  width: 100%;
  min-height: 42px;
}

.enroll-blocked {
  margin: 0;
}

/* ── S03 分段进度条 ────────────────────────────────────────────── */
.overview-wrap {
  display: flex;
  flex-direction: column;
  gap: 28px;
}

.segment-section {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.segment-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px 20px;
}

.segment-stat {
  font-size: 13px;
}

.retry-inline {
  margin-left: 6px;
  font-size: 13px;
}

.seg-bar-scroll {
  width: 100%;
  overflow-x: auto;
  padding-bottom: 4px;
}

.seg-bar {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  min-width: min(100%, 560px);
}

.seg-chapter {
  min-width: 72px;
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
  width: 100%;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--ws-muted, #596862);
  font-size: 12px;
  text-align: left;
  cursor: pointer;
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

/* ── S03 概览双栏 ──────────────────────────────────────────────── */
.overview-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 310px;
  gap: 28px 36px;
  align-items: start;
}

.overview-left {
  display: flex;
  flex-direction: column;
  gap: 28px;
  min-width: 0;
}

.overview-right {
  display: flex;
  flex-direction: column;
  gap: 26px;
  min-width: 0;
  padding-left: 30px;
  border-left: 1px solid var(--ws-border, #e1e4df);
}

.editorial-block,
.aside-block {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.block-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.block-title {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
  color: var(--ws-ink, #222a29);
}

.block-more {
  font-size: 13px;
}

.aside-heading {
  font-size: 19px;
}

.aside-sub {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  color: var(--ws-ink, #222a29);
}

.chapter-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.chapter-group-toggle {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 8px 0;
  border: 0;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
  background: transparent;
  color: var(--ws-ink, #222a29);
  font-size: 14px;
  font-weight: 600;
  text-align: left;
  cursor: pointer;
}

.chapter-group-toggle:hover {
  color: var(--ws-primary, #136548);
}

.chapter-group-title {
  flex: 1;
  min-width: 0;
  overflow-wrap: anywhere;
}

.chapter-group-count {
  font-size: 12px;
  font-weight: 400;
}

.chapter-group-rows {
  display: flex;
  flex-direction: column;
}

.chapter-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  width: 100%;
  min-height: 58px;
  padding: 12px 4px;
  border: 0;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
  background: transparent;
  text-align: left;
  cursor: pointer;
}

.chapter-row:hover {
  background: #fafaf7;
}

.chapter-row-main {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}

.chapter-row-title {
  display: flex;
  align-items: baseline;
  gap: 8px;
  font-size: 14px;
  font-weight: 500;
  color: var(--ws-ink, #222a29);
  overflow-wrap: anywhere;
}

.chapter-row.is-current .chapter-row-title {
  color: var(--ws-primary, #136548);
  font-weight: 600;
}

.chapter-row-code {
  color: var(--ws-muted, #596862);
  font-size: 13px;
}

.chapter-row-type {
  font-size: 12px;
  color: var(--ws-muted, #596862);
}

.chapter-row-state {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 13px;
  font-weight: 500;
  color: var(--ws-primary, #136548);
  white-space: nowrap;
  flex-shrink: 0;
}

.chapter-row-state.is-completed {
  color: var(--ws-primary, #136548);
}

.flat-list {
  display: flex;
  flex-direction: column;
}

.flat-row,
.aside-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  width: 100%;
  min-height: 52px;
  padding: 10px 2px;
  border: 0;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
  background: transparent;
  text-align: left;
  cursor: pointer;
}

.flat-row:hover,
.aside-row:hover {
  background: #fafaf7;
}

.flat-row-copy,
.aside-row-copy {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}

.flat-row-title,
.aside-row-title {
  font-size: 14px;
  font-weight: 500;
  color: var(--ws-ink, #222a29);
  overflow-wrap: anywhere;
}

.flat-row-meta,
.aside-row-meta {
  font-size: 12px;
  color: var(--ws-muted, #596862);
  overflow-wrap: anywhere;
}

.flat-row-action,
.aside-row-link {
  font-size: 13px;
  white-space: nowrap;
  flex-shrink: 0;
}

.aside-notice {
  display: flex;
  flex-direction: column;
  gap: 4px;
  width: 100%;
  padding: 10px 2px;
  border: 0;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
  background: transparent;
  text-align: left;
  cursor: pointer;
}

.aside-notice-title {
  font-size: 14px;
  color: var(--ws-ink, #222a29);
}

.aside-notice-title.is-unread {
  color: var(--ws-primary, #136548);
  font-weight: 600;
}

.aside-score {
  font-size: 13px;
  font-weight: 600;
  color: var(--ws-ink, #222a29);
  white-space: nowrap;
}

.aside-score.is-passed { color: var(--ws-primary, #136548); }
.aside-score.is-needs-revision { color: var(--ws-danger, #a23e33); }

/* ── S04 章节折叠 ──────────────────────────────────────────────── */
.tab-panel {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.tab-panel-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
}

.tab-panel-foot {
  margin-top: 4px;
  font-size: 14px;
}

.accordion-list {
  display: flex;
  flex-direction: column;
}

.accordion-item {
  border-bottom: 1px solid var(--ws-border, #e1e4df);
}

.chapter-accordion-head {
  display: flex;
  align-items: center;
  gap: 12px;
  width: 100%;
  min-height: 54px;
  padding: 12px 4px;
  border: 0;
  background: transparent;
  color: var(--ws-ink, #222a29);
  text-align: left;
  cursor: pointer;
}

.chapter-accordion-head:hover {
  background: #fafaf7;
}

.accordion-chevron {
  flex-shrink: 0;
  color: var(--ws-muted, #596862);
}

.accordion-index {
  font-size: 14px;
  font-weight: 600;
  color: var(--ws-ink, #222a29);
}

.accordion-title {
  flex: 1;
  min-width: 0;
  font-size: 15px;
  font-weight: 500;
  overflow-wrap: anywhere;
}

.chapter-accordion-head[aria-expanded="true"] .accordion-title {
  font-weight: 600;
}

.accordion-count {
  font-size: 13px;
  white-space: nowrap;
}

.accordion-body {
  padding: 0 0 18px;
}

.lesson-cell-code {
  margin-right: 10px;
  color: var(--ws-muted, #596862);
  font-size: 13px;
}

.lesson-cell-title {
  font-weight: 500;
}

.row-primary-text {
  font-weight: 500;
  overflow-wrap: anywhere;
}

.status-label {
  font-size: 13px;
  font-weight: 500;
  white-space: nowrap;
}

.status-label.is-completed,
.status-label.is-primary { color: var(--ws-primary, #136548); }
.status-label.is-current,
.status-label.is-warning { color: var(--ws-warning, #9a5a16); }
.status-label.is-danger { color: var(--ws-danger, #a23e33); }
.status-label.is-locked,
.status-label.is-muted,
.status-label.is-unknown { color: var(--ws-muted, #596862); }

/* ── S52 局部失败 ──────────────────────────────────────────────── */
.partial-fail {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.compact-empty {
  min-height: 110px;
  padding: 16px;
}

.empty-inline {
  margin: 0;
  padding: 16px 0;
  font-size: 13px;
  color: var(--ws-muted, #596862);
}

/* ── S08 公告 ──────────────────────────────────────────────────── */
.notice-list {
  display: flex;
  flex-direction: column;
}

.notice-item {
  border-bottom: 1px solid var(--ws-border, #e1e4df);
}

.notice-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  width: 100%;
  padding: 18px 2px;
  border: 0;
  background: transparent;
  text-align: left;
  cursor: pointer;
}

.notice-head:hover {
  background: #fafaf7;
}

.notice-head-copy {
  min-width: 0;
  flex: 1;
}

.notice-title-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.notice-title {
  margin: 0;
  font-size: 16px;
  font-weight: 500;
  color: var(--ws-ink, #222a29);
}

.notice-item.is-unread .notice-title {
  font-weight: 600;
}

.notice-meta {
  margin: 6px 0 0;
  font-size: 13px;
  color: var(--ws-muted, #596862);
}

.notice-read-state {
  font-size: 13px;
  color: var(--ws-muted, #596862);
  white-space: nowrap;
  flex-shrink: 0;
}

.notice-read-state.is-unread {
  color: var(--ws-primary, #136548);
  font-weight: 600;
}

.notice-body {
  padding: 0 2px 18px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.notice-content {
  margin: 0;
  font-size: 14px;
  line-height: 1.75;
  color: var(--ws-ink, #222a29);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.notice-actions {
  display: flex;
  align-items: center;
  gap: 16px;
  font-size: 13px;
}

@media (max-width: 960px) {
  .overview-grid,
  .unenrolled-grid {
    grid-template-columns: minmax(0, 1fr);
    gap: 24px;
  }
  .overview-right,
  .unenrolled-aside {
    padding-left: 0;
    padding-top: 20px;
    border-left: 0;
    border-top: 1px solid var(--ws-border, #e1e4df);
  }
}
</style>
