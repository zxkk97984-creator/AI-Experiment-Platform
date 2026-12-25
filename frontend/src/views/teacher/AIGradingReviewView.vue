<script setup>
// F06 AI 评分复核列表 + F09 成绩异议（同一路由，?appeal=1 激活异议）。
// - 复核列表默认「需复核」+ 全部类型；status / kind / course / question / student
//   与页码写入 URL，并在进入详情时通过受限 return_to 带回。
// - 空列表 / 筛选无结果 / 加载失败分开；已处理记录可从「已完成 / 全部记录」查看。
// - 异议页签按后端 status_group 分页；重评中记录禁用处理按钮并说明原因。
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import SubmissionFilterSelect from '../../components/submission/SubmissionFilterSelect.vue'
import SubmissionPager from '../../components/submission/SubmissionPager.vue'
import TeacherDialog from '../../components/teacher/ui/TeacherDialog.vue'
import { useAuthStore } from '../../stores/auth.js'
import { aiGradingAPI } from '../../api/aiGrading.js'
import { appealsAPI } from '../../api/appeals.js'
import { coursesAPI } from '../../api/courses.js'
import { createLatestRequestGuard } from '../../utils/latestRequest.js'
import { formatDateTime } from '../../utils/format.js'
import {
  buildPath, cleanQuery, consumeFocusHint, positiveInt, querySignature, readString, rememberScroll, restoreScroll,
} from '../../components/submission/queryState.js'
import { appealStatusLabel, modeText, resolveRawScore, statusText } from '../../components/ai-grading/aiReview.js'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const isAdmin = computed(() => Boolean(auth.isAdmin || auth.role === 'admin' || String(route.path || '').startsWith('/admin')))
const basePath = computed(() => (isAdmin.value ? '/admin/ai-grading' : '/teacher/ai-grading'))
const isAppealsQuery = (query) => String(query?.appeal ?? '') === '1' || String(query?.appeal ?? '').toLowerCase() === 'true'

const PAGE_SIZE = 10
const APPEAL_PAGE_SIZE = 20
const GRADE_STATUSES = ['review_required', 'completed', 'all']
const APPEAL_GROUPS = ['pending', 'regrading', 'processed', 'withdrawn']
const APPEAL_KINDS = ['submission', 'exam_answer', 'lab_submission']

function parseGradeQuery(query) {
  const raw = query && typeof query === 'object' ? query : {}
  const rawStatus = typeof raw.status === 'string' ? raw.status : undefined
  let status = 'review_required'
  if (rawStatus === 'all') status = 'all'
  else if (GRADE_STATUSES.includes(rawStatus)) status = rawStatus
  return {
    status,
    kind: ['assignment', 'exam'].includes(readString(raw.kind, '')) ? readString(raw.kind, '') : '',
    courseId: positiveInt(raw.course_id) ? String(positiveInt(raw.course_id)) : '',
    offeringId: positiveInt(raw.offering_id) ? String(positiveInt(raw.offering_id)) : '',
    entryId: ['assignment', 'exam'].includes(raw.kind) && positiveInt(raw.entry_id) ? String(positiveInt(raw.entry_id)) : '',
    questionId: positiveInt(raw.question_id) ? String(positiveInt(raw.question_id)) : '',
    student: readString(raw.student, ''),
    page: positiveInt(raw.page) || 1,
  }
}
function parseAppealQuery(query) {
  const raw = query && typeof query === 'object' ? query : {}
  return {
    group: APPEAL_GROUPS.includes(readString(raw.appeal_group, '')) ? readString(raw.appeal_group, '') : 'pending',
    kind: APPEAL_KINDS.includes(readString(raw.appeal_kind, '')) ? readString(raw.appeal_kind, '') : '',
    page: positiveInt(raw.appeal_page) || 1,
  }
}

const initialGrade = parseGradeQuery(route.query)
const initialAppeal = parseAppealQuery(route.query)
const viewMode = ref(isAppealsQuery(route.query) ? 'appeals' : 'grades')

// ── 复核列表 ────────────────────────────────────────────────────
const filters = reactive({ ...initialGrade })
delete filters.page
const page = ref(initialGrade.page)
const items = ref([])
const loading = ref(false)
const error = ref('')
const total = ref(0)
const summary = reactive({ total: null, review: null, completed: null })
// idle | loading | ready | partial | failed. Counts are never a fake zero while
// the three server summaries are still in flight or failed.
const summaryState = ref('idle')
const summaryFailed = computed(() => ['partial', 'failed'].includes(summaryState.value))
const summaryLoaded = computed(() => summaryState.value === 'ready')
const listPanelRef = ref(null)
const courses = ref([])
const courseOptions = computed(() => [
  { value: '', label: '全部课程' },
  ...courses.value.map((course) => ({
    value: String(course.id),
    label: [course.name || course.title, course.code].filter(Boolean).join(' · '),
  })),
  ...(filters.courseId && !courses.value.some((c) => String(c.id) === String(filters.courseId))
    ? [{ value: String(filters.courseId), label: `课程 #${filters.courseId}` }] : []),
])
const kindOptions = [
  { value: '', label: '全部类型' },
  { value: 'assignment', label: '作业' },
  { value: 'exam', label: '考试' },
]
function summaryTabCount(key) {
  return ['ready', 'partial'].includes(summaryState.value) && summary[key] != null
    ? summary[key] : '—'
}
const gradeTabs = computed(() => [
  { key: 'review_required', label: '需复核', count: summaryTabCount('review') },
  { key: 'completed', label: '已完成', count: summaryTabCount('completed') },
  { key: 'all', label: '全部记录', count: summaryTabCount('total') },
])
const totalPages = computed(() => Math.max(1, Math.ceil(total.value / PAGE_SIZE)))
const hasGradeFilters = computed(() => Boolean(filters.kind || filters.courseId || filters.offeringId || filters.entryId || filters.questionId || filters.student.trim()))
const gradeQuery = computed(() => cleanQuery({
  status: filters.status,
  kind: filters.kind,
  course_id: filters.courseId,
  offering_id: filters.offeringId,
  entry_id: filters.entryId,
  question_id: filters.questionId,
  student: filters.student.trim(),
  page: page.value > 1 ? page.value : '',
}))
const currentGradePath = computed(() => buildPath(basePath.value, gradeQuery.value))
const currentModeQuery = computed(() => (viewMode.value === 'appeals' ? appealQuery.value : gradeQuery.value))

function detailLink(item) {
  return { path: `${basePath.value}/${item.id}`, query: { return_to: currentGradePath.value } }
}
function kindLabel(item) {
  if (item.kind === 'exam' || (!item.kind && item.exam_answer_id && !item.submission_id)) return '考试'
  if (item.kind === 'assignment' || item.submission_id) return '作业'
  return '评分'
}
function kindBadge(item) { return kindLabel(item) === '考试' ? 'is-info' : 'is-green' }
function displayScore(value) { return value == null || value === '' ? '—' : String(value) }
function taskTitle(item) {
  return item.task_title || item.entry_title || item.question_title || `评分记录 #${item.id}`
}
function rowStudentMeta(item) {
  return item.student_no || item.student_username || (item.student_id != null ? `学生 ID：${item.student_id}` : '学生 ID：—')
}
function statusBadgeClass(status) {
  if (status === 'completed') return 'is-green'
  if (['pending', 'queued'].includes(status)) return 'is-warn'
  if (status === 'running') return 'is-info'
  if (status === 'review_required') return 'is-warn'
  if (status === 'system_error') return 'is-danger'
  return ''
}
let searchTimer = null
const gradeGuard = createLatestRequestGuard()
const summaryGuard = createLatestRequestGuard()
let failedSummaryKeys = []

function syncUrl(push = false) {
  const query = viewMode.value === 'appeals' ? appealQueryObject() : gradeQueryObject()
  try {
    const call = push ? router.push({ path: basePath.value, query }) : router.replace({ path: basePath.value, query })
    Promise.resolve(call).catch(() => {})
  } catch { /* router unavailable in isolation */ }
}
function gradeQueryObject() { return gradeQuery.value }
function appealQueryObject() {
  return cleanQuery({
    appeal: '1',
    appeal_group: appealGroup.value !== 'pending' ? appealGroup.value : '',
    appeal_kind: appealKind.value,
    appeal_page: appealPage.value > 1 ? appealPage.value : '',
  })
}
const appealQuery = computed(() => appealQueryObject())

async function loadCourses() {
  if (typeof coursesAPI.list !== 'function') return
  try {
    const res = await coursesAPI.list({ page: 1, page_size: 100 })
    const data = res?.data
    courses.value = Array.isArray(data) ? data : Array.isArray(data?.items) ? data.items : []
  } catch { courses.value = [] }
}

function gradeScope() {
  const params = {}
  if (filters.kind) params.kind = filters.kind
  if (filters.courseId) params.course_id = Number(filters.courseId)
  if (filters.offeringId) params.offering_id = Number(filters.offeringId)
  if (filters.kind && filters.entryId) params.entry_id = Number(filters.entryId)
  if (filters.questionId) params.question_id = Number(filters.questionId)
  const student = filters.student.trim()
  if (student) {
    if (/^\d+$/.test(student)) params.student_id = Number(student)
    else params.student_name = student
  }
  return params
}

async function loadGrades({ silent = false } = {}) {
  const token = gradeGuard.begin()
  if (!silent) {
    loading.value = true
    // New query/scope: drop old rows immediately so they cannot look like
    // results for the newly selected filters while the server responds.
    items.value = []
    total.value = 0
  }
  error.value = ''
  try {
    const params = { ...gradeScope(), page: page.value, page_size: PAGE_SIZE }
    if (filters.status !== 'all') params.status = filters.status
    const res = await aiGradingAPI.listGrades(params)
    if (!gradeGuard.isLatest(token)) return
    items.value = Array.isArray(res.data?.items) ? res.data.items : []
    total.value = Number(res.data?.total || 0)
  } catch (e) {
    if (!gradeGuard.isLatest(token)) return
    error.value = e?.response?.data?.detail?.message || e?.message || '加载失败，请稍后重试'
    items.value = []
    total.value = 0
  } finally {
    if (gradeGuard.isLatest(token)) loading.value = false
  }
}

function summaryParams(key, scope) {
  if (key === 'review') return { ...scope, status: 'review_required' }
  if (key === 'completed') return { ...scope, status: 'completed' }
  return scope
}

async function loadSummary({ onlyFailed = false } = {}) {
  const token = summaryGuard.begin()
  const retryOnly = onlyFailed && ['partial', 'failed'].includes(summaryState.value) && failedSummaryKeys.length > 0
  const keys = retryOnly ? [...failedSummaryKeys] : ['total', 'review', 'completed']
  if (!retryOnly) {
    summaryState.value = 'loading'
    summary.total = null
    summary.review = null
    summary.completed = null
    failedSummaryKeys = []
  }
  try {
    const scope = { ...gradeScope(), page: 1, page_size: 1 }
    const results = await Promise.allSettled(
      keys.map((key) => aiGradingAPI.listGrades(summaryParams(key, scope))),
    )
    if (!summaryGuard.isLatest(token)) return
    const failed = []
    results.forEach((result, index) => {
      const key = keys[index]
      if (result.status === 'fulfilled') {
        summary[key] = Number(result.value?.data?.total || 0)
      } else {
        summary[key] = null
        failed.push(key)
      }
    })
    failedSummaryKeys = failed
    summaryState.value = failed.length === 0 ? 'ready' : (failed.length === 3 ? 'failed' : 'partial')
  } catch {
    if (!summaryGuard.isLatest(token)) return
    summary.total = null
    summary.review = null
    summary.completed = null
    failedSummaryKeys = ['total', 'review', 'completed']
    summaryState.value = 'failed'
  }
}

function retrySummary() {
  // Partial failure retries ONLY the missing aggregate(s); already returned
  // tab counts stay readable and no list request is issued.
  return loadSummary({ onlyFailed: true })
}

// A failed page load usually also failed the three summary requests. Retrying
// must refresh both the list and the tab counts so the queue never shows a
// successful list next to stale zeros.
async function retryGrades() {
  await Promise.all([loadGrades(), loadSummary()])
}

function applyGradeFilters(event) {
  window.clearTimeout(searchTimer)
  page.value = 1
  syncUrl()
  loadGrades()
  if (event !== 'status-only') loadSummary()
}
function setGradeStatus(status) {
  if (filters.status === status) return
  filters.status = status
  applyGradeFilters('status-only')
}
function clearGradeFilters() {
  window.clearTimeout(searchTimer)
  filters.kind = ''
  filters.courseId = ''
  filters.offeringId = ''
  filters.entryId = ''
  filters.questionId = ''
  filters.student = ''
  filters.status = 'review_required'
  applyGradeFilters()
}
function goGradePage(nextPage) {
  if (nextPage < 1 || nextPage > totalPages.value || nextPage === page.value) return
  page.value = nextPage
  syncUrl()
  loadGrades()
}
function onStudentInput() {
  window.clearTimeout(searchTimer)
  searchTimer = window.setTimeout(() => { if (viewMode.value === 'grades') applyGradeFilters() }, 320)
}

// ── 成绩异议 ────────────────────────────────────────────────────
const appealGroup = ref(initialAppeal.group)
const appealKind = ref(initialAppeal.kind)
const appealPage = ref(initialAppeal.page)
const appeals = ref([])
const appealLoading = ref(false)
const appealError = ref('')
const appealTotal = ref(0)
const appealPageSize = APPEAL_PAGE_SIZE
const appealCounts = reactive({ pending: 0, regrading: 0, processed: 0, withdrawn: 0, all: 0 })
const appealCountsAvailable = ref(false)
const appealPages = computed(() => Math.max(1, Math.ceil(appealTotal.value / appealPageSize)))
const appealTabs = [
  { key: 'pending', label: '待处理' },
  { key: 'regrading', label: '重评中' },
  { key: 'processed', label: '已处理' },
  { key: 'withdrawn', label: '已撤回' },
]
const appealKindOptions = [
  { value: '', label: '全部类型' },
  { value: 'submission', label: '作业提交' },
  { value: 'exam_answer', label: '考试编程题' },
  { value: 'lab_submission', label: '实验提交' },
]
const targetKindMap = { submission: '作业提交', exam_answer: '考试编程题', lab_submission: '实验提交', practice_submission: '自主练习' }
const handleActionMap = { uphold: '维持', adjust: '改分', regrade: '重评' }
const handleTarget = ref(null)
const handleAction = ref('uphold')
const handleComment = ref('')
const adjustScore = ref('')
const handleBusy = ref(false)
const handleError = ref('')
const handleOpen = computed(() => Boolean(handleTarget.value))
const handleTitle = computed(() => `${handleActionMap[handleAction.value] || '处理'}成绩异议${handleTarget.value ? ` #${handleTarget.value.id}` : ''}`)
const appealGuard = createLatestRequestGuard()

function appealBadgeClass(status) {
  if (status === 'adjusted') return 'is-green'
  if (status === 'regrading') return 'is-info'
  if (status === 'pending') return 'is-warn'
  if (status === 'rejected') return 'is-danger'
  return ''
}
function handleAppealError(e) {
  const detailData = e?.response?.data?.detail
  const code = detailData?.code || e?.code
  if (e?.response?.status === 409 && code === 'APPEAL_REGRADING') return '重评仍在进行，完成前不能提前关闭或再次处理该异议。'
  if (e?.response?.status === 409 && ['APPEAL_RESULT_CHANGED', 'RESULT_REVISION_CONFLICT'].includes(code)) return '评分结果已更新，请刷新异议列表后重新核对。'
  if (code === 'APPEAL_EXPECTED_REVISION_REQUIRED') return '当前异议缺少评分结果修订号，请刷新异议列表后重试。'
  if (e?.response?.status === 409 && code === 'GRADING_IN_PROGRESS') return '判题仍在进行，请稍后重试'
  if (e?.response?.status === 409 && code === 'AI_GRADING_IN_PROGRESS') return 'AI 评分仍在进行，请稍后重试'
  if (e?.response?.status === 409 && code === 'MANUAL_SCORE_FINAL') return '人工最终分已生效，请改用人工评分通道'
  return detailData?.message || e?.message || '处理失败，请稍后重试'
}
function syncAppealUrl() { if (viewMode.value === 'appeals') syncUrl() }

async function loadAppeals({ keepPage = true } = {}) {
  const token = appealGuard.begin()
  appealLoading.value = true
  appealError.value = ''
  try {
    const params = { page: appealPage.value, page_size: appealPageSize, status_group: appealGroup.value }
    if (appealKind.value) params.kind = appealKind.value
    const res = await appealsAPI.list(params)
    if (!appealGuard.isLatest(token)) return
    appeals.value = Array.isArray(res.data?.items) ? res.data.items : []
    appealTotal.value = Number(res.data?.total ?? appeals.value.length)
    if (res.data?.status_counts && typeof res.data.status_counts === 'object') {
      appealCountsAvailable.value = true
      Object.assign(appealCounts, {
        pending: Number(res.data.status_counts.pending || 0),
        regrading: Number(res.data.status_counts.regrading || 0),
        processed: Number(res.data.status_counts.processed || 0),
        withdrawn: Number(res.data.status_counts.withdrawn || 0),
        all: Number(res.data.status_counts.all || 0),
      })
    }
    const pages = Math.max(1, Math.ceil(appealTotal.value / appealPageSize))
    if (keepPage && appealPage.value > pages) {
      appealPage.value = pages
      syncAppealUrl()
      return loadAppeals({ keepPage: false })
    }
  } catch (e) {
    if (!appealGuard.isLatest(token)) return
    appealError.value = e?.response?.data?.detail?.message || e?.message || '加载失败，请稍后重试'
    appeals.value = []
    appealTotal.value = 0
  } finally {
    if (appealGuard.isLatest(token)) appealLoading.value = false
  }
}

function switchMode(mode) {
  if (viewMode.value === mode) return
  viewMode.value = mode
  window.clearTimeout(searchTimer)
  syncUrl()
  if (mode === 'appeals') loadAppeals()
  else {
    loadGrades()
    if (!['ready', 'loading'].includes(summaryState.value)) loadSummary()
  }
}
function setAppealGroup(group) {
  if (appealGroup.value === group) return
  appealGroup.value = group
  appealPage.value = 1
  syncAppealUrl()
  loadAppeals()
}
function setAppealKind() {
  appealPage.value = 1
  syncAppealUrl()
  loadAppeals()
}
function changeAppealPage(nextPage) {
  if (!Number.isInteger(nextPage) || nextPage < 1 || nextPage > appealPages.value || nextPage === appealPage.value) return
  appealPage.value = nextPage
  syncAppealUrl()
  return loadAppeals()
}
function clearAppealKind() {
  appealKind.value = ''
  setAppealKind()
}

function openHandle(appeal, action) {
  if (!appeal || appeal.status !== 'pending' || appeal.target_kind === 'practice_submission') return
  handleTarget.value = appeal
  handleAction.value = action
  handleComment.value = ''
  adjustScore.value = ''
  handleError.value = ''
}
function closeHandle() {
  if (handleBusy.value) return
  handleTarget.value = null
  handleError.value = ''
}
function onHandleModelValue(value) {
  if (!value) closeHandle()
}
async function submitHandle() {
  if (!handleTarget.value || handleBusy.value) return
  const payload = { action: handleAction.value, comment: handleComment.value.trim() }
  if (handleAction.value === 'adjust') {
    if (!payload.comment) { handleError.value = '改分必须填写处理说明'; return }
    const rawScore = adjustScore.value
    if (rawScore === '' || rawScore == null || !Number.isFinite(Number(rawScore))) { handleError.value = '请填写改分后的总分'; return }
    const score = Number(rawScore)
    const maximum = Number(handleTarget.value.score_max ?? 100)
    if (score < 0 || score > maximum) { handleError.value = `分数必须在 0 到 ${maximum} 之间`; return }
    payload.score = score
  }
  if (!payload.comment && handleAction.value === 'uphold') { handleError.value = '请填写处理说明'; return }
  if (!payload.comment && handleAction.value === 'regrade') { handleError.value = '请填写重评原因'; return }
  if (Number.isInteger(handleTarget.value.result_revision_snapshot)) {
    payload.expected_result_revision = handleTarget.value.result_revision_snapshot
  }
  handleBusy.value = true
  handleError.value = ''
  try {
    await appealsAPI.handle(handleTarget.value.id, payload)
    handleTarget.value = null
    await loadAppeals()
  } catch (e) {
    handleError.value = handleAppealError(e)
  } finally {
    handleBusy.value = false
  }
}

const appealEmptyTitle = computed(() => {
  if (appealKind.value) return '当前筛选下没有符合条件的异议'
  if (appealCountsAvailable.value && appealCounts.all === 0) {
    if (appealGroup.value === 'pending') return '当前没有待处理异议'
    if (appealGroup.value === 'regrading') return '当前没有重评中的异议'
    if (appealGroup.value === 'processed') return '暂无已处理的异议'
    return '暂无已撤回的异议'
  }
  return {
    pending: '当前没有待处理异议', regrading: '当前没有重评中的异议',
    processed: '暂无已处理的异议', withdrawn: '暂无已撤回的异议',
  }[appealGroup.value] || '暂无成绩异议'
})
const appealEmptyBody = computed(() => {
  if (appealKind.value) return '调整筛选条件后再试试，或清除类型筛选查看全部异议。'
  if (appealCountsAvailable.value && appealCounts.all === 0) {
    return '暂无任何成绩异议记录；收到异议后，教师可以在这里核对原提交、复核理由和处理记录。'
  }
  return {
    pending: '收到异议后，教师可以在这里核对原提交、复核理由和处理记录。',
    regrading: '学生申请重评后，重评完成前会保留在这里，且不能提前关闭或再次处理。',
    processed: '已改分、维持原分或未受理的记录会保留在这里，便于历史核对。',
    withdrawn: '学生撤回的申请会保留记录，便于核对处理历史。',
  }[appealGroup.value] || '学生提交异议后会出现在这里。'
})
const gradeEmptyTitle = computed(() => {
  if (error.value) return ''
  if (['idle', 'loading'].includes(summaryState.value)) return '正在核对记录总数…'
  if (summaryFailed.value) return '暂无法确认记录总数'
  if (summaryLoaded.value && summary.total === 0 && !hasGradeFilters.value) return '暂无 AI 评分记录'
  if (filters.status === 'review_required' && !hasGradeFilters.value) return '当前没有需复核的记录'
  if (!hasGradeFilters.value && filters.status === 'completed') return '暂无已完成的 AI 评分记录'
  return '没有符合筛选条件的记录'
})
const gradeEmptyBody = computed(() => {
  if (['idle', 'loading'].includes(summaryState.value)) {
    return '列表请求已完成，正在等待服务器返回当前范围的页签计数。'
  }
  if (summaryFailed.value) return '评分汇总暂不可用，请重试后核对；已返回的列表与筛选仍可使用。'
  if (filters.status === 'review_required' && !hasGradeFilters.value && summaryLoaded.value && summary.total > 0) {
    return '所有记录都已处理完；可以查看已完成或全部记录，继续处理历史评分与改分。'
  }
  if (!hasGradeFilters.value) return '产生自动评分结果后，记录会显示在这里。'
  return '可以调整筛选条件或清除筛选后再试。'
})

function applyRouteQuery(query) {
  const appealsMode = isAppealsQuery(query)
  viewMode.value = appealsMode ? 'appeals' : 'grades'
  if (appealsMode) {
    const parsed = parseAppealQuery(query)
    appealGroup.value = parsed.group
    appealKind.value = parsed.kind
    appealPage.value = parsed.page
  } else {
    const parsed = parseGradeQuery(query)
    Object.assign(filters, { status: parsed.status, kind: parsed.kind, courseId: parsed.courseId, offeringId: parsed.offeringId, entryId: parsed.entryId, questionId: parsed.questionId, student: parsed.student })
    page.value = parsed.page
  }
}

watch(() => route.query, (next) => {
  if (!mounted) return
  if (querySignature(next) === querySignature(currentModeQuery.value)) return
  applyRouteQuery(next)
  if (viewMode.value === 'appeals') loadAppeals()
  else retryGrades()
})

let mounted = false
let initialScrollRestored = false
function restoreGradeFocus() {
  if (viewMode.value !== 'grades') return
  const lastViewedId = consumeFocusHint(currentGradePath.value)
  const panel = listPanelRef.value
  if (!lastViewedId || !panel) return
  const links = Array.from(panel.querySelectorAll('.ai-row-action'))
  const target = links.find((link) => String(link.closest('[data-grade-id]')?.getAttribute('data-grade-id')) === String(lastViewedId))
  const fallback = links[0] || panel
  ;(target || fallback)?.focus?.()
}
onMounted(async () => {
  mounted = true
  loadCourses()
  if (viewMode.value === 'appeals') {
    await loadAppeals()
  } else {
    loadSummary()
    await loadGrades()
  }
  await nextTick()
  if (!initialScrollRestored && viewMode.value === 'grades') {
    initialScrollRestored = true
    restoreScroll(`ai-grades:${buildPath(basePath.value, gradeQuery.value)}`)
  }
  restoreGradeFocus()
  rememberScroll(`ai-grades:${buildPath(basePath.value, gradeQuery.value)}`)
})
onBeforeUnmount(() => {
  mounted = false
  window.clearTimeout(searchTimer)
  gradeGuard.invalidate()
  summaryGuard.invalidate()
  appealGuard.invalidate()
  if (viewMode.value === 'grades') rememberScroll(`ai-grades:${buildPath(basePath.value, gradeQuery.value)}`)
})
</script>

<template>
  <AppLayout content-mode="list">
    <section class="ta-page ai-grading-review">
      <header class="ta-page-head">
        <div>
          <h1 class="ta-page-title">{{ viewMode === 'appeals' ? '成绩异议' : 'AI 评分复核' }}</h1>
          <p class="ta-page-sub">
            <template v-if="viewMode === 'appeals'">核对原提交、复核理由与处理记录；重评完成前不会提前关闭异议。</template>
            <template v-else>先看学生代码与评分依据，再决定核对无误或调整评分。</template>
          </p>
        </div>
        <div class="ta-page-actions">
          <button v-if="viewMode === 'grades'" type="button" class="ta-btn ta-btn-ghost" @click="switchMode('appeals')">查看异议</button>
          <template v-else>
            <router-link v-if="isAdmin" class="ta-btn ta-btn-ghost" to="/admin/practice/appeals">练习复核</router-link>
            <button type="button" class="ta-btn ta-btn-ghost" @click="switchMode('grades')">返回 AI 复核</button>
          </template>
        </div>
      </header>

      <!-- F06 复核列表 -->
      <template v-if="viewMode === 'grades'">
        <nav class="ta-tabs ai-tabs" role="tablist" aria-label="复核视图" :aria-busy="summaryState === 'loading' ? 'true' : 'false'">
          <button
            v-for="tab in gradeTabs"
            :key="tab.key"
            type="button"
            role="tab"
            class="ta-tab"
            :class="{ 'is-active': filters.status === tab.key }"
            :aria-selected="filters.status === tab.key"
            @click="setGradeStatus(tab.key)"
          >{{ tab.label }} <span class="ai-tab-count">{{ tab.count }}</span></button>
        </nav>
        <div v-if="summaryFailed" class="ta-alert is-warning ai-summary-warning" role="alert">
          <span>统计加载失败，重试；部分评分汇总暂不可用，缺失的页签数字以“—”显示；已返回的列表仍可继续查看。</span>
          <button type="button" class="ta-btn ta-btn-ghost" data-retry-summary @click="retrySummary">重试统计</button>
        </div>

        <form class="ai-filters filter-bar" aria-label="复核筛选" @submit.prevent="applyGradeFilters">
          <div class="ai-search">
            <AppIcon name="search" :size="16" />
            <input
              v-model="filters.student"
              type="search"
              class="ai-search-input"
              placeholder="学生姓名或学号"
              aria-label="搜索学生姓名或学号"
              @input="onStudentInput"
              @keydown.enter.prevent="applyGradeFilters"
            />
            <button v-if="filters.student" type="button" class="ai-search-clear" aria-label="清空搜索" @click="filters.student = ''; applyGradeFilters()"><AppIcon name="close" :size="14" /></button>
          </div>
          <SubmissionFilterSelect v-model="filters.kind" aria-label="评分类型" :options="kindOptions" width="132px" @change="filters.entryId = ''; applyGradeFilters()" />
          <SubmissionFilterSelect v-model="filters.courseId" aria-label="按课程筛选" :options="courseOptions" width="166px" @change="filters.offeringId = ''; filters.entryId = ''; applyGradeFilters()" />
          <label class="ai-question-field">
            <span class="sr-only">按题目筛选</span>
            <input
              v-model="filters.questionId"
              type="number"
              min="1"
              step="1"
              inputmode="numeric"
              class="ta-input ai-question-input"
              aria-label="按题目筛选"
              placeholder="题目 ID"
              @change="applyGradeFilters"
            />
          </label>
          <button v-if="hasGradeFilters || filters.status !== 'review_required'" type="button" class="ta-btn ta-btn-text ai-clear-filters" @click="clearGradeFilters">清除筛选</button>
        </form>

        <p v-if="filters.entryId" class="ta-help">
          仅查看{{ filters.kind === 'exam' ? '考试' : '作业' }} #{{ filters.entryId }} 的评分
          <button class="ta-btn ta-btn-text" type="button" @click="filters.entryId = ''; applyGradeFilters()">移除任务筛选</button>
        </p>
        <section ref="listPanelRef" class="ai-list-panel" aria-label="AI 评分记录" tabindex="-1">
          <div v-if="loading" class="ai-skeleton" aria-label="正在加载评分记录" aria-busy="true">
            <div v-for="row in 5" :key="row" class="ai-skeleton-row"><span></span><span></span><span></span><span></span><span></span><span></span></div>
          </div>

          <div v-else-if="error" class="ai-state" role="alert">
            <AppIcon name="warning" :size="24" />
            <h2>评分记录加载失败</h2>
            <p>{{ error }}</p>
            <button type="button" class="ta-btn ta-btn-ghost" @click="retryGrades">重新加载</button>
          </div>

          <template v-else-if="items.length">
            <div class="ta-table-wrap">
              <table class="ta-table grade-table ai-table">
                <thead>
                  <tr>
                    <th scope="col">学生</th>
                    <th scope="col">任务</th>
                    <th scope="col">评分来源</th>
                    <th scope="col" class="is-numeric">原始分</th>
                    <th scope="col" class="is-numeric">最终得分</th>
                    <th scope="col">状态</th>
                    <th scope="col" class="is-actions">操作</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="item in items" :key="item.id" :data-grade-id="item.id">
                    <td>
                      <span class="ai-cell-main">{{ item.student_name || '未知学生' }}</span>
                      <div class="ai-cell-sub">{{ rowStudentMeta(item) }}</div>
                    </td>
                    <td class="ai-task-cell">
                      <span class="ai-cell-main ai-wrap">{{ taskTitle(item) }}</span>
                      <div class="ai-cell-sub">{{ item.course_title || '课程未记录' }}<template v-if="item.question_title && item.question_title !== taskTitle(item)"> · {{ item.question_title }}</template></div>
                    </td>
                    <td>
                      <span class="ta-badge" :class="kindBadge(item)">{{ kindLabel(item) }}</span>
                      <div class="ai-cell-sub">{{ modeText(item.mode) }}<template v-if="item.created_at"> · {{ formatDateTime(item.created_at) }}</template></div>
                    </td>
                    <td class="is-numeric">
                      <span class="raw-score">{{ displayScore(resolveRawScore(item)) }}</span>
                      <div v-if="item.score_cap != null" class="ai-cell-sub">上限 {{ item.score_cap }}</div>
                    </td>
                    <td class="is-numeric final-score">
                      <template v-if="item.assignment_manual_score_100 != null">
                        <strong>{{ displayScore(item.assignment_manual_score_100) }}</strong>
                        <div class="ai-cell-sub">人工评分 · AI 记录 {{ displayScore(item.final_score_100) }}</div>
                      </template>
                      <template v-else>{{ displayScore(item.final_score_100) }}</template>
                    </td>
                    <td>
                      <span class="ta-badge" :class="statusBadgeClass(item.status)">{{ statusText(item.status) }}</span>
                      <div class="ai-cell-sub">{{ item.needs_teacher_review ? '需教师复核' : (item.status === 'completed' ? '已完成' : '等待处理') }}</div>
                    </td>
                    <td class="is-actions">
                      <router-link class="ta-link row-action ai-row-action" :to="detailLink(item)">查看依据</router-link>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
            <SubmissionPager
              :current-page="page"
              :total="total"
              :page-size="PAGE_SIZE"
              aria-label="评分记录分页"
              :summary-text="`共 ${total} 条记录`"
              @change="goGradePage"
            />
          </template>

          <div v-else-if="summaryState === 'idle' || summaryState === 'loading'" class="ai-state" role="status" aria-busy="true">
            <AppIcon name="assignment" :size="24" />
            <h2>{{ gradeEmptyTitle }}</h2>
            <p>{{ gradeEmptyBody }}</p>
          </div>

          <div v-else class="ai-state">
            <AppIcon name="assignment" :size="24" />
            <h2>{{ gradeEmptyTitle }}</h2>
            <p>{{ gradeEmptyBody }}</p>
            <div class="ai-state-actions">
              <template v-if="!hasGradeFilters && filters.status === 'review_required' && summaryState === 'ready' && summary.total > 0">
                <button type="button" class="ta-btn ta-btn-ghost" @click="setGradeStatus('completed')">查看已完成</button>
                <button type="button" class="ta-btn ta-btn-ghost" @click="setGradeStatus('all')">查看全部记录</button>
              </template>
              <button v-else-if="hasGradeFilters" type="button" class="ta-btn ta-btn-ghost" @click="clearGradeFilters">清除筛选</button>
            </div>
          </div>
        </section>
      </template>

      <!-- F09 成绩异议 -->
      <template v-else>
        <nav class="ta-tabs ai-tabs" role="tablist" aria-label="成绩异议状态">
          <button
            v-for="tab in appealTabs"
            :key="tab.key"
            type="button"
            role="tab"
            class="ta-tab"
            :class="{ 'is-active': appealGroup === tab.key }"
            :aria-selected="appealGroup === tab.key"
            @click="setAppealGroup(tab.key)"
          >{{ tab.label }}</button>
        </nav>

        <form class="ai-filters" aria-label="异议筛选" @submit.prevent="setAppealKind">
          <SubmissionFilterSelect v-model="appealKind" aria-label="异议类型" :options="appealKindOptions" width="160px" @change="setAppealKind" />
          <button v-if="appealKind" type="button" class="ta-btn ta-btn-text" @click="clearAppealKind">清除筛选</button>
          <p class="ai-appeal-rule">重评完成前异议保持处理中，不会提前关闭；重评中的记录不能维持、改分或再次重评。</p>
        </form>

        <section class="ai-list-panel" aria-label="成绩异议">
          <div v-if="appealLoading" class="ai-skeleton" aria-label="正在加载成绩异议" aria-busy="true">
            <div v-for="row in 4" :key="row" class="ai-skeleton-row"><span></span><span></span><span></span><span></span><span></span></div>
          </div>

          <div v-else-if="appealError" class="ai-state" role="alert">
            <AppIcon name="warning" :size="24" />
            <h2>成绩异议加载失败</h2>
            <p>{{ appealError }}</p>
            <button type="button" class="ta-btn ta-btn-ghost" @click="loadAppeals()">重新加载</button>
          </div>

          <template v-else-if="appeals.length">
            <div class="ta-table-wrap">
              <table class="ta-table grade-table ai-table">
                <thead>
                  <tr>
                    <th scope="col">学生</th>
                    <th scope="col">成绩来源</th>
                    <th scope="col" class="is-numeric">申请时分数</th>
                    <th scope="col">申请说明</th>
                    <th scope="col">状态</th>
                    <th scope="col" class="is-actions">操作</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="appeal in appeals" :key="appeal.id">
                    <td>
                      <span class="ai-cell-main">{{ appeal.student_name || '未知学生' }}</span>
                      <div class="ai-cell-sub">{{ appeal.student_no || `ID ${appeal.student_id ?? '—'}` }}</div>
                    </td>
                    <td class="ai-task-cell">
                      <span class="ai-cell-main ai-wrap">{{ targetKindMap[appeal.target_kind] || appeal.target_kind }} #{{ appeal.target_id }}</span>
                      <div class="ai-cell-sub">{{ appeal.title || '—' }}<template v-if="appeal.created_at"> · {{ formatDateTime(appeal.created_at) }}</template></div>
                    </td>
                    <td class="is-numeric">{{ displayScore(appeal.score_before) }} / {{ displayScore(appeal.score_max) }}</td>
                    <td class="ai-appeal-reason">{{ appeal.reason }}</td>
                    <td>
                      <span class="ta-badge" :class="appealBadgeClass(appeal.status)">{{ appealStatusLabel(appeal.status) }}</span>
                      <div v-if="appeal.status === 'regrading'" class="ai-appeal-lock">重评进行中，完成前不可提前关闭或处理</div>
                    </td>
                    <td class="is-actions">
                      <template v-if="appeal.target_kind === 'practice_submission'">
                        <router-link class="ta-link" to="/admin/practice/appeals">前往练习复核</router-link>
                      </template>
                      <template v-else-if="appeal.status === 'pending'">
                        <div class="ai-appeal-actions">
                          <button type="button" class="ta-link ai-appeal-action" @click="openHandle(appeal, 'uphold')">维持</button>
                          <button type="button" class="ta-link ai-appeal-action" @click="openHandle(appeal, 'adjust')">改分</button>
                          <button type="button" class="ta-link ai-appeal-action" @click="openHandle(appeal, 'regrade')">重评</button>
                        </div>
                      </template>
                      <template v-else-if="appeal.status === 'regrading'">
                        <div class="ai-appeal-actions">
                          <button type="button" class="ta-link ai-appeal-action" disabled title="重评完成前不可提前关闭或处理">维持</button>
                          <button type="button" class="ta-link ai-appeal-action" disabled title="重评完成前不可提前关闭或处理">改分</button>
                          <button type="button" class="ta-link ai-appeal-action" disabled title="重评进行中">重评中</button>
                        </div>
                      </template>
                      <span v-else class="ai-cell-sub">—</span>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
            <SubmissionPager
              :current-page="appealPage"
              :total="appealTotal"
              :page-size="appealPageSize"
              aria-label="成绩异议分页"
              :summary-text="`共 ${appealTotal} 条异议`"
              @change="changeAppealPage"
            />
          </template>

          <div v-else class="ai-state">
            <AppIcon name="clipboard" :size="24" />
            <h2>{{ appealEmptyTitle }}</h2>
            <p>{{ appealEmptyBody }}</p>
            <div class="ai-state-actions">
              <button v-if="appealKind" type="button" class="ta-btn ta-btn-ghost" @click="clearAppealKind">清除筛选</button>
              <button
                v-if="!appealKind && appealGroup === 'pending'"
                type="button"
                class="ta-btn ta-btn-ghost"
                @click="setAppealGroup('processed')"
              >查看已处理记录</button>
            </div>
          </div>
        </section>
        <p v-if="isAdmin" class="ai-appeal-boundary">
          <strong>处理边界：</strong>按实际授权查看或处理正式教学任务异议。公共题库的自主练习异议请前往
          <router-link class="ta-link" to="/admin/practice/appeals">自主练习复核</router-link>。
        </p>
      </template>

      <TeacherDialog
        :model-value="handleOpen"
        :title="handleTitle"
        size="form"
        :busy="handleBusy"
        :close-on-backdrop="!handleBusy"
        @update:model-value="onHandleModelValue"
      >
        <div v-if="handleTarget" class="ai-handle-dialog">
          <p class="ai-handle-meta">
            {{ targetKindMap[handleTarget.target_kind] || handleTarget.target_kind }} #{{ handleTarget.target_id }}
            · 申请时分数 {{ displayScore(handleTarget.score_before) }} / {{ displayScore(handleTarget.score_max) }}
          </p>
          <p class="ai-handle-reason">{{ handleTarget.reason }}</p>
          <p v-if="handleTarget.status === 'regrading'" class="ta-alert is-warning" role="status">重评仍在进行，完成前不能提前关闭该异议。</p>
          <label v-if="handleAction === 'adjust'" class="ai-field" for="appeal-adjust-score">
            <span>改分后总分（0-{{ displayScore(handleTarget.score_max ?? 100) }}）</span>
            <input id="appeal-adjust-score" v-model="adjustScore" class="ta-input" type="number" min="0" :max="handleTarget.score_max ?? 100" step="0.01" :disabled="handleBusy" />
          </label>
          <label class="ai-field" for="appeal-handle-comment">
            <span>{{ handleAction === 'adjust' ? '处理说明（必填）' : '处理说明（必填）' }}</span>
            <textarea id="appeal-handle-comment" v-model="handleComment" class="ta-textarea" rows="3" placeholder="说明维持原因、改分依据或重评理由" :disabled="handleBusy"></textarea>
          </label>
          <p v-if="handleError" class="ta-error" role="alert">{{ handleError }}</p>
          <p v-if="handleTarget.result_revision_snapshot != null" class="ta-help">将按申请时的结果修订号 {{ handleTarget.result_revision_snapshot }} 提交；评分结果已更新时会被拒绝而不会静默覆盖。</p>
        </div>
        <template #footer>
          <button type="button" class="ta-btn ta-btn-ghost" :disabled="handleBusy" @click="closeHandle">取消</button>
          <button type="button" class="ta-btn ta-btn-primary btn-primary" :disabled="handleBusy" @click="submitHandle">
            {{ handleBusy ? '处理中…' : '确认处理' }}
          </button>
        </template>
      </TeacherDialog>
    </section>
  </AppLayout>
</template>

<style scoped>
.ai-grading-review { display: flex; flex-direction: column; min-width: 0; }
.ai-tabs { margin-top: 22px; }
.ai-tab-count { margin-left: 4px; font-variant-numeric: tabular-nums; }
.ai-filters { display: flex; flex-wrap: wrap; align-items: center; gap: 10px 12px; margin: 22px 0 18px; }
.ai-search { order: 5; display: flex; align-items: center; gap: 8px; width: 252px; height: var(--ta-h-input, 40px); margin-left: auto; padding: 0 11px; border: 1px solid var(--ta-line-strong, #cfd5cf); border-radius: var(--ta-radius, 4px); background: #fff; color: #53615c; }
.ai-search:focus-within { border-color: var(--ta-green, #136548); box-shadow: 0 0 0 3px rgb(19 101 72 / 10%); }
.ai-search-input { flex: 1; min-width: 0; height: 36px; padding: 0; border: 0; outline: 0; background: transparent; color: var(--ta-ink, #222a29); font-size: 13px; }
.ai-search-clear { display: inline-grid; place-items: center; width: 26px; height: 26px; padding: 0; border: 0; border-radius: 4px; background: transparent; color: #66706c; }
.ai-search-clear:hover { background: #f0f2ed; color: var(--ta-green, #136548); }
.ai-question-field { order: 4; }
.ai-question-input { width: 118px; min-height: var(--ta-h-input, 40px); }
.ai-appeal-rule { margin: 0 0 0 auto; color: var(--ta-muted, #66706c); font-size: 12.5px; line-height: 1.6; }
.ai-appeal-boundary { margin: 18px 0 0; color: var(--ta-muted, #66706c); font-size: 13px; line-height: 1.65; }
.ai-appeal-boundary strong { color: var(--ta-ink, #222a29); font-weight: 600; }
.ai-list-panel { min-width: 0; }
.ai-table { min-width: 900px; }
.ai-table th { padding-inline: 13px; }
.ai-table td { padding: 10px 13px; height: 59px; vertical-align: middle; }
.ai-cell-main { display: block; color: #222a29; font-weight: 500; }
.ai-cell-sub { margin-top: 2px; color: var(--ta-muted, #66706c); font-size: 12px; }
.ai-wrap { overflow-wrap: anywhere; }
.ai-task-cell { min-width: 160px; }
.raw-score { font-family: var(--ta-mono, Consolas, monospace); font-variant-numeric: tabular-nums; }
.final-score { font-weight: 600; font-family: var(--ta-mono, Consolas, monospace); font-variant-numeric: tabular-nums; }
.ai-row-action { white-space: nowrap; min-height: 32px; padding: 0; font-size: 14px; }
.ai-state { display: grid; place-items: center; gap: 9px; min-height: 300px; padding: 38px 18px; border-top: 1px solid var(--ta-line, #e1e4df); color: var(--ta-muted, #66706c); text-align: center; }
.ai-state h2 { margin: 4px 0 0; color: #202827; font: 600 21px/1.4 var(--ta-title-font, Georgia, "Noto Serif SC", SimSun, serif); }
.ai-state p { margin: 0; max-width: 540px; font-size: 13px; line-height: 1.7; }
.ai-state-actions { display: flex; flex-wrap: wrap; justify-content: center; gap: 10px; margin-top: 4px; }
.ai-skeleton { display: grid; gap: 1px; border-top: 1px solid var(--ta-line, #e1e4df); }
.ai-skeleton-row { display: grid; grid-template-columns: 1.1fr 1.5fr 1fr .7fr 1fr; gap: 24px; padding: 18px 14px; border-bottom: 1px solid var(--ta-line, #e1e4df); }
.ai-skeleton-row span { height: 14px; border-radius: 3px; background: linear-gradient(90deg, #eef0eb, #f6f7f4, #eef0eb); background-size: 200% 100%; animation: ai-shimmer 1.4s linear infinite; }
.ai-skeleton-row span:nth-child(6) { display: none; }
@keyframes ai-shimmer { to { background-position: -200% 0; } }
.ai-appeal-reason { max-width: 320px; color: #3f4d48; font-size: 13px; line-height: 1.65; white-space: pre-wrap; overflow-wrap: anywhere; }
.ai-appeal-actions { display: inline-flex; flex-wrap: wrap; justify-content: flex-end; gap: 10px; }
.ai-appeal-action { min-height: 32px; padding: 0; font-size: 13px; }
.ai-appeal-action:disabled { color: #9aa39e; text-decoration: none; cursor: not-allowed; }
.ai-appeal-lock { margin-top: 3px; color: #8a5417; font-size: 11.5px; line-height: 1.5; }
.ai-handle-dialog { display: flex; flex-direction: column; gap: 13px; }
.ai-handle-meta { margin: 0; color: var(--ta-muted, #66706c); font-size: 12.5px; }
.ai-handle-reason { margin: 0; padding: 11px 13px; border-radius: 4px; background: #f7f8f5; color: #3f4d48; font-size: 13px; line-height: 1.7; white-space: pre-wrap; overflow-wrap: anywhere; }
.ai-field { display: flex; flex-direction: column; gap: 6px; color: #2e3835; font-size: 13px; font-weight: 500; }
.ai-field input, .ai-field textarea { font-weight: 400; }
@media (max-width: 1024px) {
  .ai-search { order: 0; width: 100%; margin-left: 0; }
  .ai-question-field { order: 0; }
  .ai-filters :deep(.sm-select) { flex: 1 1 160px; }
  .ai-filters :deep(.sm-select-native) { min-width: 0; }
  .ai-question-input { width: 100%; }
  .ai-appeal-rule { margin-left: 0; flex-basis: 100%; }
}
@media (max-width: 640px) {
  .ai-table { min-width: 840px; }
  .ai-state { min-height: 230px; }
  .ai-search { height: 44px; }
}
@media (prefers-reduced-motion: reduce) {
  .ai-skeleton-row span { animation: none; }
}
</style>
