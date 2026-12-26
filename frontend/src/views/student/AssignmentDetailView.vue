<script setup>
import { ref, reactive, computed, nextTick, onMounted, onUnmounted } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import WsDialog from '../../components/workspace/WsDialog.vue'
import WsSelect from '../../components/workspace/WsSelect.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import StudentAIGradingResult from '../../components/ai/StudentAIGradingResult.vue'
import SafeHtml from '../../components/common/SafeHtml.vue'
import { assignmentsAPI } from '../../api/assignments.js'
import { judgeAPI } from '../../api/judge.js'
import { useAppStore } from '../../stores/app.js'
import { useStudentContext } from '../../stores/studentContext.js'
import {
  gradingSourceLabel, hasHistoricalAIGradingBreakdown, hasPublishedScore,
  isSubmissionComplete, resultStatus, reviewHistoryText, showGradingBreakdown,
} from '../../utils/submissionResult.js'
import { renderMarkdown } from '../../utils/markdown.js'
import { formatDateTime, parseApiDateTime } from '../../utils/format.js'
import { createLatestRequestGuard } from '../../utils/latestRequest.js'

const route = useRoute()
const router = useRouter()
const app = useAppStore()
const studentContext = useStudentContext()

const assignment = ref(null)
const questions = ref([])
const loadError = ref(false)
const questionsError = ref(false)
const activeQ = ref(0)

// 草稿仅归属当前挂载页面与各自题目，不写入跨账号共享存储。
const drafts = reactive(new Map())
const codeEditorRef = ref(null)
const codeGutterRef = ref(null)
const fullscreen = ref(false)
const mobileTab = ref('code')
const visualViewportOffset = ref(0)

const currentQuestion = computed(() => questions.value[activeQ.value] || null)
const currentDraft = computed(() => {
  const qid = currentQuestion.value?.id
  return qid != null ? drafts.get(qid) : null
})

const code = computed({
  get: () => currentDraft.value?.code || '',
  set: (value) => {
    const draft = currentDraft.value
    if (draft && draft.code !== value) {
      draft.code = value
      draft.edited = true
    }
  },
})

const hasUnsavedDrafts = computed(() => [...drafts.values()].some((draft) => draft.code !== draft.baseline))
const currentDraftDirty = computed(() => {
  const draft = currentDraft.value
  return Boolean(draft && draft.code !== draft.baseline)
})
const canResetCode = computed(() => {
  const q = currentQuestion.value
  if (!q || currentSubmitBlocked.value || deadlineClosed.value) return false
  return code.value !== (q.starter_code || '')
})

const leaveTarget = ref(null)
const allowLeave = ref(false)
const submitConfirmOpen = ref(false)
const resetConfirmOpen = ref(false)
const refreshingDeadline = ref(false)
const signatureCopied = ref(false)

const submitting = ref(false)
const testing = ref(false)
const bottomTab = ref('self-test')
const testResult = ref(null)
const lastTestAt = ref(null)
const testResultsByQuestion = new Map()
const deadlineClock = ref(Date.now())
// 服务端明确拒绝（ASSIGNMENT_DEADLINE_PASSED）或已观察截止后，绝不因客户端回拨时钟解锁。
const serverRejectedDueAt = ref(null)
let submitInFlight = false

const MAX_POLL_COUNT = 120
let pageActive = true
let questionGeneration = 0
const assignmentRequests = createLatestRequestGuard()
const sampleRequests = createLatestRequestGuard()
// 历史恢复、正式提交与轮询共享同一结果面板，由递增请求令牌隔离。
const resultRequests = createLatestRequestGuard()
let submissionSequence = 0
const acknowledgedSubmissions = new Map()

function questionContext(question) {
  return { questionId: question.id, generation: questionGeneration }
}

function isCurrentQuestion(context) {
  return pageActive && context.generation === questionGeneration
    && questions.value[activeQ.value]?.id === context.questionId
}

const lineCount = computed(() => {
  let count = 1
  const s = code.value || ''
  for (let i = 0; i < s.length; i++) {
    if (s[i] === '\n') count++
  }
  return count
})

const lineNumbers = computed(() => {
  const nums = []
  for (let i = 1; i <= lineCount.value; i++) nums.push(i)
  return nums.join('\n')
})

const descriptionHtml = computed(() => renderMarkdown(currentQuestion.value?.description))

const signatureText = computed(() => currentQuestion.value?.signature || currentQuestion.value?.function_name || '')

function formatCaseValue(value) {
  if (value === undefined) return '—'
  if (typeof value === 'string') return value
  try {
    return JSON.stringify(value)
  } catch {
    return String(value)
  }
}

const publicCaseRows = computed(() => {
  const cases = currentQuestion.value?.public_cases
  if (!Array.isArray(cases) || !cases.length) return []
  return cases.map((item, index) => {
    if (item && typeof item === 'object' && !Array.isArray(item)) {
      const rawArgs = 'args' in item ? item.args : item.input
      const inputText = Array.isArray(rawArgs)
        ? (rawArgs.length === 1 ? formatCaseValue(rawArgs[0]) : rawArgs.map(formatCaseValue).join(', '))
        : formatCaseValue(rawArgs)
      const expectedText = 'expected' in item ? formatCaseValue(item.expected) : formatCaseValue(item.output)
      return { key: index, input: inputText, expected: expectedText }
    }
    return { key: index, input: formatCaseValue(item), expected: '—' }
  })
})

const TEST_STATUS_LABEL = {
  queued: '排队等待判题…',
  running: '正在判题中…',
  accepted: '全部测试通过',
  wrong_answer: '答案错误',
  compile_error: '语法 / 编译错误',
  runtime_error: '运行错误',
  time_limit_exceeded: '执行超时',
  import_not_allowed: '导入受限',
  import_not_installed: '环境缺少依赖',
  system_error: '系统错误',
  no_public_cases: '无公开样例',
}

const TEST_STATUS_ALERT = {
  queued: 'is-info',
  running: 'is-info',
  accepted: '',
  wrong_answer: 'is-danger',
  compile_error: 'is-danger',
  runtime_error: 'is-danger',
  time_limit_exceeded: 'is-warning',
  import_not_allowed: 'is-danger',
  import_not_installed: 'is-warning',
  system_error: 'is-danger',
  no_public_cases: 'is-info',
}

const TEST_ERROR_CATEGORY_LABEL = {
  compile_error: '编译 / 语法错误',
  runtime_error: '运行错误',
  wrong_answer: '答案错误',
  time_limit_exceeded: '执行超时',
  import_error: '导入限制',
  system_error: '系统错误',
}

const SUBMIT_STATUS_LABEL = {
  queued: '排队等待判题…',
  running: '正在判题中…',
  accepted: '✓ 全部通过',
  manual: '✓ 教师已人工评定',
  review_required: '待教师复核',
  wrong_answer: '未通过：答案错误',
  runtime_error: '未通过：运行错误',
  time_limit_exceeded: '未通过：执行超时',
  system_error: '系统错误',
}

const submitResult = ref(null)
const submitPolling = ref(false)
const readingResult = ref(false)
const resultError = ref('')
// 已完成/已通过（历史成功）；已提交（任意提交）；次数用尽的题单独阻止重交。
const completedQuestions = ref(new Set())
const submittedQuestions = ref(new Set())
const submitBlockedQuestions = ref(new Set())
const latestSubmissionByQuestion = reactive(new Map())

const currentGradingMode = computed(() => currentQuestion.value?.grading_mode || 'legacy')
function submissionPassed(result) {
  if (!result) return false
  const status = resultStatus(result)
  if (status === 'accepted') return true
  if (status === 'graded' || status === 'manual') {
    if (typeof result.score === 'number') return result.score > 0
    if (typeof result.tests_passed === 'number' && typeof result.tests_total === 'number') {
      return result.tests_total > 0 && result.tests_passed > 0
    }
    return status === 'manual'
  }
  return false
}

const displayStatus = computed(() => resultStatus(submitResult.value))
const resultPassed = computed(() => submissionPassed(submitResult.value))
const resultLabel = computed(() => {
  const status = displayStatus.value
  if (status === 'manual' || submitResult.value?.grading_source === 'manual') {
    const label = gradingSourceLabel(submitResult.value) || '教师已人工评定'
    return resultPassed.value ? `✓ ${label}` : label
  }
  if (status !== 'graded') return SUBMIT_STATUS_LABEL[status] || status
  if (!resultPassed.value) {
    const score = submitResult.value?.score
    return Number.isFinite(Number(score)) ? `未通过（${score} 分）` : '已评分，未通过'
  }
  const source = submitResult.value?.grading_source
  if (source === 'ai') return '✓ AI 评分完成'
  if (source === 'auto') return '✓ 自动判题完成'
  return '✓ 评分完成'
})
const teacherReviewHistory = computed(() => (
  Array.isArray(submitResult.value?.review_history) ? submitResult.value.review_history : []
))
const showOriginalAiReference = computed(() => (
  submitResult.value?.grading_source === 'manual'
  && submitResult.value?.original_ai_score != null
))
const submitSucceeded = computed(() => ['accepted', 'graded', 'manual'].includes(displayStatus.value) && resultPassed.value)

const currentCompleted = computed(() => {
  const qid = currentQuestion.value?.id
  return qid != null && completedQuestions.value.has(qid)
})
const currentSubmitBlocked = computed(() => {
  const qid = currentQuestion.value?.id
  return qid != null && submitBlockedQuestions.value.has(qid)
})

const currentLatestSubmission = computed(() => {
  const qid = currentQuestion.value?.id
  return qid != null ? latestSubmissionByQuestion.get(qid) || null : null
})

const submittedCount = computed(() => submittedQuestions.value.size)
const allQuestionsSubmitted = computed(() => (
  questions.value.length > 0 && submittedCount.value >= questions.value.length
))

const submittedRecordsList = computed(() => (
  questions.value
    .map((q, index) => ({
      question: q,
      index,
      submission: latestSubmissionByQuestion.get(q.id) || null,
    }))
    .filter((entry) => entry.submission != null)
))

// 题目切换下拉选项（WsSelect）
const questionSelectOptions = computed(() => questions.value.map((q, index) => {
  const done = completedQuestions.value.has(q.id) || submittedQuestions.value.has(q.id)
  const num = String(index + 1).padStart(2, '0')
  return {
    value: index,
    label: `${num} ${q.title || `第 ${index + 1} 题`}${done ? ' ✓' : ''}`,
    description: completedQuestions.value.has(q.id) ? '已通过' : submittedQuestions.value.has(q.id) ? '已提交' : '未提交',
  }
}))

// 课程/教学班身份（仅读取接口字段或已加载的 studentContext，不触发额外请求）
const contextIdentity = computed(() => {
  const a = assignment.value
  if (!a) return []
  const parts = []
  const matched = (studentContext.visibleCourses.value || []).find((entry) => (
    a.offering_id != null ? entry.offeringId === a.offering_id : entry.courseId === a.course_id
  ))
  const courseTitle = a.course_title || matched?.title || ''
  const className = a.class_name || a.offering_name || matched?.className || ''
  const termName = a.term_name || matched?.termName || ''
  if (courseTitle) parts.push(courseTitle)
  if (className || termName) parts.push([className, termName].filter(Boolean).join(' · '))
  return parts
})

const draftStatusLabel = computed(() => {
  if (currentSubmitBlocked.value) return currentCompleted.value ? '已通过（提交次数已用完）' : '未通过（提交次数已用完）'
  if (deadlineClosed.value) return currentDraftDirty.value ? '本地草稿仅在当前页面（未提交）' : '只读'
  if (currentDraftDirty.value) return '仅当前页面暂存（未提交）'
  if (currentLatestSubmission.value) return '与最近提交一致'
  return '初始模板'
})

// ── Phase 5：学生端环境提示与 import 诊断 ────────────────────
const currentEnvSummary = computed(() => (
  currentQuestion.value?.environment_summary || assignment.value?.environment_summary || null
))
const envLabel = computed(() => (
  currentQuestion.value?.environment_summary ? '本题环境' : '本作业环境'
))
const envImportsText = computed(() => (currentEnvSummary.value?.imports || []).join(' · '))
const envAllowedText = computed(() => {
  const summary = currentEnvSummary.value
  if (!summary || summary.import_policy_mode !== 'restricted') return ''
  return (summary.allowed_imports || []).join(' · ')
})
const submitDiagnostic = computed(() => (
  submitResult.value?.grading_source === 'manual' ? null : submitResult.value?.diagnostic || null
))
const historicalSubmitDiagnostic = computed(() => (
  submitResult.value?.grading_source === 'manual' ? submitResult.value?.diagnostic || null : null
))
const testDiagnostic = computed(() => testResult.value?.diagnostic || null)

const selfTestCases = computed(() => (
  Array.isArray(testResult.value?.cases) ? testResult.value.cases : []
))

const failedSelfTestCases = computed(() => selfTestCases.value.filter((item) => !item.passed))

const selfTestCategoryLabel = computed(() => {
  const res = testResult.value
  if (!res || res.status === 'accepted' || res.status === 'no_public_cases') return ''
  const key = res.error_category || res.status
  return TEST_ERROR_CATEGORY_LABEL[key] || ''
})

function sanitizeSelfTestOutput(raw) {
  if (!raw || typeof raw !== 'string') return ''
  return raw
    .split('\n')
    .filter((line) => !/__DAI_[A-Z0-9_]+__/i.test(line))
    .map((line) => line
      .replace(/File\s+"[^"]+"/g, 'File "<submission>"')
      .replace(/(?:\/(?:work|app|opt|var|tmp|home|usr|srv|etc|root|Users|sandbox)\/[^\s:'",)]+)/g, '<path>')
      .replace(/[A-Za-z]:\\[^\s:'",)]+/g, '<path>')
      .trimEnd())
    .filter((line) => line.trim().length > 0)
    .slice(0, 8)
    .join('\n')
    .trim()
}

const selfTestErrorMessage = computed(() => {
  const res = testResult.value
  if (!res || res.status === 'accepted' || res.status === 'no_public_cases') return ''
  if (res.error_message) return res.error_message
  if (testDiagnostic.value?.message) return ''
  if (failedSelfTestCases.value.length > 0) return ''
  if (res.status === 'time_limit_exceeded') {
    return '代码执行超过时间限制，请检查是否存在死循环或过高时间复杂度。'
  }
  const fallback = sanitizeSelfTestOutput(res.output)
  if (fallback) return fallback
  if (res.status === 'wrong_answer') return '公开样例输出与预期不符，请检查函数返回值与边界条件。'
  if (res.status === 'runtime_error') return '代码在运行公开样例时发生异常，请检查语法、变量与类型处理。'
  return ''
})

const selfTestPassBadge = computed(() => {
  const res = testResult.value
  if (!res) return ''
  if (res.tests_passed != null && res.tests_total != null) {
    return `公开样例 ${res.tests_passed} / ${res.tests_total} 通过`
  }
  if (selfTestCases.value.length > 0) {
    const passed = selfTestCases.value.filter((item) => item.passed).length
    return `公开样例 ${passed} / ${selfTestCases.value.length} 通过`
  }
  return ''
})

const selfTestSummaryText = computed(() => {
  const res = testResult.value
  if (!res) return '尚未自测'
  if (res.tests_passed != null && res.tests_total != null) {
    return `${res.tests_passed} / ${res.tests_total} 通过`
  }
  if (res.status === 'accepted' && publicCaseRows.value.length > 0) {
    return `${publicCaseRows.value.length} / ${publicCaseRows.value.length} 通过`
  }
  return TEST_STATUS_LABEL[res.status] || '已运行'
})

const selfTestBannerText = computed(() => {
  const res = testResult.value
  if (!res) return ''
  if (res.status === 'accepted') {
    const total = res.tests_total ?? publicCaseRows.value.length
    return total > 0 ? `${total} 条公开样例全部通过。` : '全部测试通过。'
  }
  return TEST_STATUS_LABEL[res.status] || res.status || '自测已完成'
})

const deadlineClosed = computed(() => {
  const dueRaw = assignment.value?.due_at
  if (serverRejectedDueAt.value != null) {
    if (dueRaw == null) return false
    if (serverRejectedDueAt.value === dueRaw || serverRejectedDueAt.value === '__closed__') return true
  }
  if (!dueRaw) return false
  const due = parseApiDateTime(dueRaw).getTime()
  return !Number.isNaN(due) && deadlineClock.value >= due
})

function tickDeadlineClock() {
  // 客户端定时器只能单调前进，不能因本地回拨时钟而解锁已截止作业。
  const now = Date.now()
  if (now > deadlineClock.value) deadlineClock.value = now
}

function applyServerAssignment(data) {
  const prevDue = assignment.value?.due_at ?? null
  assignment.value = data
  const now = Date.now()
  const nextDue = data?.due_at ?? null
  // 若截止时间未变化，时钟保持单调前进，避免客户端回拨本地时间后经聚焦/刷新解锁。
  deadlineClock.value = nextDue !== null && nextDue === prevDue
    ? Math.max(deadlineClock.value, now)
    : now
  if (nextDue == null) {
    serverRejectedDueAt.value = null
  } else if (serverRejectedDueAt.value != null && nextDue !== serverRejectedDueAt.value) {
    const dueTs = parseApiDateTime(nextDue).getTime()
    if (!Number.isNaN(dueTs) && dueTs > now) {
      serverRejectedDueAt.value = null
    }
  }
}

async function refreshAssignment(isRelevant = () => true, { manual = false } = {}) {
  if (!pageActive || !isRelevant()) return
  const request = assignmentRequests.begin()
  tickDeadlineClock()
  if (manual) refreshingDeadline.value = true
  try {
    const response = await assignmentsAPI.get(route.params.id)
    if (pageActive && assignmentRequests.isLatest(request) && isRelevant()) {
      const wasClosed = deadlineClosed.value
      applyServerAssignment(response.data)
      if (manual) {
        if (wasClosed && !deadlineClosed.value) app.showToast('截止时间已延长，可继续自测和提交', 'success')
        else if (deadlineClosed.value) app.showToast('当前仍处于截止状态，修改仅保留在当前页面', 'info')
        else app.showToast('已同步最新截止时间', 'success')
      }
    }
  } catch {
    if (manual && pageActive) {
      app.showToast('刷新截止时间失败，请稍后重试', 'error')
    }
  } finally {
    if (manual && pageActive) refreshingDeadline.value = false
  }
}

function handleFocus() { refreshAssignment() }

function handleVisibilityChange() {
  if (document.visibilityState === 'visible') refreshAssignment()
}

function isDeadlineError(error) {
  return error?.response?.data?.detail?.code === 'ASSIGNMENT_DEADLINE_PASSED'
}

function isUnknownOutcomeError(error) {
  const status = error?.response?.status
  return status === undefined || error?.code === 'ECONNABORTED' || status === 408 || status === 504
}

function onBeforeUnload(event) {
  if (!hasUnsavedDrafts.value) return
  event.preventDefault()
  event.returnValue = ''
}

function checkUnsavedDrafts(to, _from, next) {
  if (allowLeave.value || !hasUnsavedDrafts.value) { next(); return }
  next(false)
  leaveTarget.value = to.fullPath
}

onBeforeRouteLeave(checkUnsavedDrafts)
onBeforeRouteUpdate((to, from, next) => {
  if (to.path === from.path) next()
  else checkUnsavedDrafts(to, from, next)
})

async function confirmLeave() {
  const target = leaveTarget.value
  leaveTarget.value = null
  allowLeave.value = true
  try { await router.push(target) }
  finally { allowLeave.value = false }
}

function applyProgressItems(subs) {
  const nextCompleted = new Set()
  const nextSubmitted = new Set()
  const nextBlocked = new Set()
  for (const s of subs || []) {
    if (s.latest_submission_id != null) {
      latestSubmissionByQuestion.set(s.question_id, {
        id: s.latest_submission_id,
        question_id: s.question_id,
        status: s.status,
      })
      nextSubmitted.add(s.question_id)
    }
    const passed = typeof s.passed === 'boolean' ? s.passed : Boolean(s.completed)
    if (passed) {
      nextCompleted.add(s.question_id)
      nextSubmitted.add(s.question_id)
    }
    // 新版后端总是返回 can_submit；旧测试/夹具没有该字段时沿用历史 completed 锁定。
    const blocked = typeof s.can_submit === 'boolean' ? !s.can_submit : Boolean(s.completed)
    if (blocked) nextBlocked.add(s.question_id)
  }
  completedQuestions.value = nextCompleted
  submittedQuestions.value = nextSubmitted
  submitBlockedQuestions.value = nextBlocked
}

async function loadPage() {
  loadError.value = false
  const assignmentRequest = assignmentRequests.begin()
  const results = await Promise.allSettled([
    assignmentsAPI.get(route.params.id),
    assignmentsAPI.getQuestions(route.params.id),
    assignmentsAPI.myProgress(route.params.id),
  ])
  if (!pageActive) return
  if (results[0].status === 'fulfilled') {
    if (!assignment.value || assignmentRequests.isLatest(assignmentRequest)) {
      applyServerAssignment(results[0].value.data)
    }
  }
  if (results[1].status === 'fulfilled') {
    questionsError.value = false
    const qData = results[1].value.data
    questions.value = qData.items || qData || []
    for (const question of questions.value) {
      if (!drafts.has(question.id)) {
        const initial = question.starter_code || ''
        drafts.set(question.id, {
          code: initial,
          baseline: initial,
          edited: false,
          selectionStart: 0,
          selectionEnd: 0,
          scrollTop: 0,
        })
      }
    }
  } else if (questions.value.length === 0) {
    questionsError.value = true
  } else {
    app.showToast('题目刷新失败，继续显示已加载的题目', 'error')
  }
  if (results[2].status === 'fulfilled') {
    const subs = results[2].value.data?.items || results[2].value.data || []
    applyProgressItems(subs)
  }
  if (!assignment.value) {
    loadError.value = true
    app.showToast('加载作业失败', 'error')
  }
  if (questions.value.length > 0) {
    await restoreLatestSubmission(questions.value[0])
  }
}

function updateVisualViewport() {
  if (typeof window === 'undefined' || !window.visualViewport) {
    visualViewportOffset.value = 0
    return
  }
  const vv = window.visualViewport
  const offset = Math.max(0, window.innerHeight - vv.height - vv.offsetTop)
  visualViewportOffset.value = Math.round(offset)
}

function onGlobalKeydown(event) {
  if (event.key === 'Escape' && fullscreen.value && !submitConfirmOpen.value && !resetConfirmOpen.value && !leaveTarget.value) {
    fullscreen.value = false
  }
}

let deadlineTimer = null
onMounted(async () => {
  window.addEventListener('beforeunload', onBeforeUnload)
  window.addEventListener('focus', handleFocus)
  document.addEventListener('visibilitychange', handleVisibilityChange)
  window.addEventListener('keydown', onGlobalKeydown)
  window.visualViewport?.addEventListener?.('resize', updateVisualViewport)
  window.visualViewport?.addEventListener?.('scroll', updateVisualViewport)
  updateVisualViewport()
  deadlineTimer = window.setInterval(tickDeadlineClock, 30000)
  await loadPage()
})

onUnmounted(() => {
  pageActive = false
  questionGeneration++
  assignmentRequests.invalidate()
  sampleRequests.invalidate()
  stopSubmitPolling()
  onEditorDragEnd()
  if (deadlineTimer) window.clearInterval(deadlineTimer)
  window.removeEventListener('focus', handleFocus)
  window.removeEventListener('beforeunload', onBeforeUnload)
  document.removeEventListener('visibilitychange', handleVisibilityChange)
  window.removeEventListener('keydown', onGlobalKeydown)
  window.visualViewport?.removeEventListener?.('resize', updateVisualViewport)
  window.visualViewport?.removeEventListener?.('scroll', updateVisualViewport)
})

function saveCurrentCursor() {
  const draft = currentDraft.value
  const el = codeEditorRef.value
  if (!draft || !el) return
  draft.selectionStart = el.selectionStart ?? 0
  draft.selectionEnd = el.selectionEnd ?? 0
  draft.scrollTop = el.scrollTop ?? 0
}

function restoreCurrentCursor() {
  nextTick(() => {
    const draft = currentDraft.value
    const el = codeEditorRef.value
    if (!draft || !el) return
    const len = (draft.code || '').length
    try {
      el.setSelectionRange(Math.min(draft.selectionStart, len), Math.min(draft.selectionEnd, len))
    } catch { /* ignore when hidden */ }
    el.scrollTop = draft.scrollTop || 0
    syncScroll()
  })
}

async function selectQuestion(idx) {
  const numeric = Number(idx)
  if (!Number.isInteger(numeric) || numeric < 0 || numeric >= questions.value.length) return
  if (numeric === activeQ.value && !submitConfirmOpen.value) return
  saveCurrentCursor()
  questionGeneration++
  sampleRequests.invalidate()
  stopSubmitPolling()
  submitConfirmOpen.value = false
  resetConfirmOpen.value = false
  submitInFlight = false
  resultError.value = ''
  activeQ.value = numeric
  const nextQ = questions.value[numeric]
  const cachedTest = nextQ ? testResultsByQuestion.get(nextQ.id) || null : null
  testResult.value = cachedTest?.data || null
  lastTestAt.value = cachedTest?.at || null
  submitResult.value = null
  submitting.value = false
  testing.value = false
  submitPolling.value = false
  bottomTab.value = 'self-test'
  restoreCurrentCursor()
  await restoreLatestSubmission(nextQ)
}

async function restoreLatestSubmission(question) {
  if (!question || !pageActive) return
  const latest = latestSubmissionByQuestion.get(question.id)
  if (!latest) return

  stopSubmitPolling()
  const context = questionContext(question)
  const request = resultRequests.begin()
  const isCurrent = () => isCurrentQuestion(context) && resultRequests.isLatest(request)
  bottomTab.value = 'submit'
  try {
    resultError.value = ''
    readingResult.value = true
    const res = await judgeAPI.getResult(latest.id)
    if (!isCurrent()) return
    submitResult.value = res.data
    const complete = isSubmissionComplete(res.data, question.grading_mode || 'legacy')
    if (complete && submissionPassed(res.data)) {
      const next = new Set(completedQuestions.value)
      next.add(question.id)
      completedQuestions.value = next
    }
    const draft = drafts.get(question.id)
    if (draft && !draft.edited && typeof res.data.code === 'string') {
      draft.code = res.data.code
      draft.baseline = res.data.code
    }
    if (!complete) {
      submitting.value = true
      pollSubmitResult(latest.id, question.id, question.grading_mode || 'legacy', isCurrent)
    }
  } catch (error) {
    if (isCurrent()) resultError.value = resultErrorText(error)
  } finally {
    if (isCurrent()) readingResult.value = false
  }
}

async function recheckResult() {
  const q = currentQuestion.value
  if (!q) return
  const latest = latestSubmissionByQuestion.get(q.id)
  if (latest) {
    await restoreLatestSubmission(q)
    return
  }
  const context = questionContext(q)
  readingResult.value = true
  resultError.value = ''
  try {
    const progressRes = await assignmentsAPI.myProgress(route.params.id)
    if (!isCurrentQuestion(context)) return
    const subs = progressRes.data?.items || progressRes.data || []
    applyProgressItems(subs)
    if (latestSubmissionByQuestion.has(q.id)) {
      await restoreLatestSubmission(q)
    } else {
      resultError.value = '服务器暂未收到本次提交记录，确认代码后可重新提交。'
    }
  } catch (err) {
    if (isCurrentQuestion(context)) resultError.value = resultErrorText(err)
  } finally {
    if (isCurrentQuestion(context)) readingResult.value = false
  }
}

function syncScroll() {
  const editor = codeEditorRef.value || document.getElementById('code-editor')
  const gutter = codeGutterRef.value || document.getElementById('code-gutter')
  if (editor && gutter) gutter.scrollTop = editor.scrollTop
}

function applyIndentation(outdent = false) {
  if (currentSubmitBlocked.value || deadlineClosed.value) return
  const el = codeEditorRef.value
  const value = code.value || ''
  if (!el) {
    if (!outdent) code.value = `${value}    `
    return
  }
  const start = el.selectionStart ?? value.length
  const end = el.selectionEnd ?? value.length
  if (!outdent && start === end) {
    code.value = `${value.slice(0, start)}    ${value.slice(end)}`
    nextTick(() => {
      el.focus()
      el.setSelectionRange(start + 4, start + 4)
    })
    return
  }
  const lineStart = value.lastIndexOf('\n', start - 1) + 1
  const selected = value.slice(lineStart, end)
  const lines = selected.split('\n')
  let firstDelta = 0
  let totalDelta = 0
  const updated = lines.map((line, i) => {
    if (outdent) {
      const removed = line.startsWith('    ') ? 4 : line.startsWith('\t') ? 1 : (line.match(/^ +/)?.[0].length || 0)
      if (i === 0) firstDelta = -Math.min(removed, start - lineStart)
      totalDelta -= removed
      return line.slice(removed)
    }
    if (i === 0) firstDelta = 4
    totalDelta += 4
    return `    ${line}`
  }).join('\n')
  code.value = `${value.slice(0, lineStart)}${updated}${value.slice(end)}`
  nextTick(() => {
    el.focus()
    el.setSelectionRange(Math.max(lineStart, start + firstDelta), Math.max(lineStart, end + totalDelta))
  })
}

function onEditorKeydown(event) {
  if (event.key === 'Tab') {
    event.preventDefault()
    applyIndentation(event.shiftKey)
  }
}

function execHistory(command) {
  if (currentSubmitBlocked.value || deadlineClosed.value) return
  const el = codeEditorRef.value
  if (!el) return
  el.focus()
  try { document.execCommand?.(command) } catch { /* ignore */ }
}

async function copySignature() {
  const text = signatureText.value
  if (!text) return
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text)
    } else {
      const area = document.createElement('textarea')
      area.value = text
      document.body.appendChild(area)
      area.select()
      document.execCommand?.('copy')
      area.remove()
    }
    signatureCopied.value = true
    app.showToast('函数签名已复制', 'success')
    window.setTimeout(() => { signatureCopied.value = false }, 2000)
  } catch {
    app.showToast('复制失败，请手动选择复制', 'warning')
  }
}

function confirmResetCode() {
  const q = currentQuestion.value
  const draft = currentDraft.value
  resetConfirmOpen.value = false
  if (!q || !draft || currentSubmitBlocked.value || deadlineClosed.value) return
  const starter = q.starter_code || ''
  draft.code = starter
  draft.edited = starter !== draft.baseline
  app.showToast('已重置为初始代码模板', 'info')
  nextTick(() => codeEditorRef.value?.focus?.())
}

// ── Self-test ─────────────────────────────────────────────────────────
async function handleSelfTest() {
  const q = currentQuestion.value
  if (!q) return
  tickDeadlineClock()
  if (deadlineClosed.value) {
    app.showToast('作业已截止，请联系教师延长截止时间后再试', 'error')
    return
  }
  const context = questionContext(q)
  const request = sampleRequests.begin()
  const isCurrent = () => isCurrentQuestion(context) && sampleRequests.isLatest(request)
  testing.value = true
  testResult.value = null
  bottomTab.value = 'self-test'
  try {
    const res = await judgeAPI.sampleRun(q.id, {
      question_id: q.id,
      code: code.value,
    })
    if (!isCurrent()) return
    testResult.value = res.data
    lastTestAt.value = Date.now()
    testResultsByQuestion.set(q.id, { data: res.data, at: lastTestAt.value })
  } catch (e) {
    if (!isCurrent()) return
    if (isDeadlineError(e)) {
      const rejectedAt = assignment.value?.due_at || '__closed__'
      await refreshAssignment(isCurrent)
      if (!isCurrent()) return
      if (!deadlineClosed.value && (assignment.value?.due_at || '__closed__') === rejectedAt) {
        serverRejectedDueAt.value = rejectedAt
      }
    }
    if (!isCurrent()) return
    const msg = e.response?.data?.detail?.message || '自测请求失败'
    app.showToast(msg, 'error')
  } finally {
    if (isCurrent()) testing.value = false
  }
}

// ── Submit (S15: 二次确认弹窗，明确仅提交当前题) ─────────────────────
function openSubmitConfirm() {
  const q = currentQuestion.value
  if (!q || currentSubmitBlocked.value || submitting.value || testing.value || submitInFlight || submitConfirmOpen.value) return
  tickDeadlineClock()
  if (deadlineClosed.value) {
    app.showToast('作业已截止，请联系教师延长截止时间后再试', 'error')
    return
  }
  submitConfirmOpen.value = true
}

function closeSubmitConfirm() {
  if (submitting.value || submitInFlight) return
  submitConfirmOpen.value = false
}

async function handleSubmit() {
  const q = currentQuestion.value
  if (!q || currentSubmitBlocked.value || submitInFlight || submitting.value) return
  submitConfirmOpen.value = false
  tickDeadlineClock()
  if (deadlineClosed.value) {
    app.showToast('作业已截止，请联系教师延长截止时间后再试', 'error')
    return
  }
  stopSubmitPolling()
  const context = questionContext(q)
  const request = resultRequests.begin()
  const isCurrent = () => isCurrentQuestion(context) && resultRequests.isLatest(request)
  resultError.value = ''
  const sequence = ++submissionSequence
  submitInFlight = true
  submitting.value = true
  submitResult.value = null
  bottomTab.value = 'submit'
  const submittingQId = q.id
  const submittedCode = code.value
  const previousLatestId = latestSubmissionByQuestion.get(submittingQId)?.id ?? null

  try {
    const res = await judgeAPI.submit({ question_id: q.id, code: submittedCode })
    if (isCurrent()) submitInFlight = false
    if (!pageActive) return
    if (res.data?.id != null) {
      if (sequence > (acknowledgedSubmissions.get(submittingQId) || 0)) {
        acknowledgedSubmissions.set(submittingQId, sequence)
        latestSubmissionByQuestion.set(submittingQId, { ...res.data, question_id: submittingQId })
        const nextSubmitted = new Set(submittedQuestions.value)
        nextSubmitted.add(submittingQId)
        submittedQuestions.value = nextSubmitted
        const draft = drafts.get(submittingQId)
        if (draft) {
          draft.baseline = submittedCode
          draft.edited = true
        }
      }
      if (isCurrent()) pollSubmitResult(res.data.id, submittingQId, q.grading_mode || 'legacy', isCurrent)
    } else if (isCurrent()) {
      app.showToast('提交未返回有效ID', 'error')
    }
  } catch (e) {
    if (isCurrent()) submitInFlight = false
    if (!isCurrent()) return
    const codeKey = e.response?.data?.detail?.code
    const status = e.response?.status
    if (isDeadlineError(e)) {
      const rejectedAt = assignment.value?.due_at || '__closed__'
      await refreshAssignment(isCurrent)
      if (!isCurrent()) return
      if (!deadlineClosed.value && (assignment.value?.due_at || '__closed__') === rejectedAt) {
        serverRejectedDueAt.value = rejectedAt
      }
    } else if (isUnknownOutcomeError(e)) {
      // 超时或断网结果未知：先向服务器核对是否已生成新提交，避免盲目重发。
      try {
        const progressRes = await assignmentsAPI.myProgress(route.params.id)
        if (!isCurrent()) return
        const subs = progressRes.data?.items || progressRes.data || []
        const found = subs.find((item) => item.question_id === submittingQId)
        if (found?.latest_submission_id != null && found.latest_submission_id !== previousLatestId) {
          applyProgressItems(subs)
          const draft = drafts.get(submittingQId)
          if (draft) {
            draft.baseline = submittedCode
            draft.edited = true
          }
          app.showToast('服务器已收到本次提交，正在查询判题结果', 'info')
          pollSubmitResult(found.latest_submission_id, submittingQId, q.grading_mode || 'legacy', isCurrent)
          return
        }
      } catch {
        if (!isCurrent()) return
      }
      resultError.value = '提交请求超时或网络中断，结果未知。请先点击“重新查询结果”核对服务器状态，再决定是否重试。'
    } else if (status === 409 || ['MAX_ATTEMPTS_REACHED', 'MAX_ATTEMPTS_EXCEEDED', 'ALREADY_SUBMITTED'].includes(codeKey)) {
      try {
        const progressRes = await assignmentsAPI.myProgress(route.params.id)
        if (isCurrent()) applyProgressItems(progressRes.data?.items || progressRes.data || [])
      } catch { /* ignore */ }
      if (!isCurrent()) return
    }
    const msg = e.response?.data?.detail?.message || '提交失败'
    app.showToast(msg, 'error')
  } finally {
    if (isCurrent() && !submitPolling.value) submitting.value = false
  }
}

let submitPollTimer = null

// Resizable editor
const editorHeight = ref(320)
let editorDragStartY = 0
let editorDragStartH = 0
let editorDragging = false

function onEditorDragStart(e) {
  e.preventDefault()
  editorDragging = true
  editorDragStartY = e.clientY
  const el = codeEditorRef.value || document.getElementById('code-editor')
  editorDragStartH = el?.offsetHeight || editorHeight.value
  document.body.style.userSelect = 'none'
  document.body.style.cursor = 'ns-resize'
  document.addEventListener('mousemove', onEditorDragMove)
  document.addEventListener('mouseup', onEditorDragEnd)
}

function onEditorDragMove(e) {
  if (!editorDragging) return
  const delta = e.clientY - editorDragStartY
  if (Math.abs(delta) < 5) return
  e.preventDefault()
  editorHeight.value = Math.max(160, editorDragStartH + delta)
}

function onEditorDragEnd() {
  if (!editorDragging) return
  editorDragging = false
  document.body.style.userSelect = ''
  document.body.style.cursor = ''
  document.removeEventListener('mousemove', onEditorDragMove)
  document.removeEventListener('mouseup', onEditorDragEnd)
}

function resultErrorText(error) {
  if (error.response?.status === 403) return '无权查看该提交'
  if (error.response?.status === 404) return '提交不存在或已不可访问'
  return '暂时无法读取提交结果，请稍后重新查询，无需重复提交。'
}

function pollSubmitResult(submissionId, questionId, gradingMode, isCurrent) {
  if (!isCurrent()) return
  submitPolling.value = true
  let submitPollCount = 0
  let failures = 0
  function pause(message) {
    stopSubmitPolling()
    submitting.value = false
    submitResult.value = null
    resultError.value = message
  }
  const poll = async () => {
    if (!isCurrent()) return
    submitPollTimer = null
    submitPollCount++
    try {
      const res = await judgeAPI.getResult(submissionId)
      if (!isCurrent()) return
      failures = 0
      submitResult.value = res.data
      if (isSubmissionComplete(res.data, gradingMode)) {
        stopSubmitPolling()
        submitting.value = false
        submitPolling.value = false
        if (questionId != null && submissionPassed(res.data)) {
          const next = new Set(completedQuestions.value)
          next.add(questionId)
          completedQuestions.value = next
        }
        return
      }
    } catch (error) {
      if (!isCurrent()) return
      const status = error.response?.status
      const permanent = status >= 400 && status < 500 && ![408, 429].includes(status)
      failures++
      if (permanent || failures >= 5) return pause(resultErrorText(error))
    }
    if (submitPollCount >= MAX_POLL_COUNT) {
      return pause('已收到提交，尚未获取最终结果，请重新查询，无需重复提交。')
    }
    submitPollTimer = setTimeout(poll, 1000 * 2 ** failures)
  }
  submitPollTimer = setTimeout(poll, 1000)
}

function stopSubmitPolling() {
  resultRequests.invalidate()
  readingResult.value = false
  if (submitPollTimer) { clearTimeout(submitPollTimer); submitPollTimer = null }
  submitPolling.value = false
}

function openSubmissionDetail(submissionId) {
  if (submissionId != null) router.push(`/student/submissions/${submissionId}`)
}
</script>

<template>
  <AppLayout content-mode="workspace" mobile-title="作业">
    <div
      class="ws-page assignment-detail-page"
      :class="{ 'is-fullscreen': fullscreen }"
      :style="{ '--vv-bottom-offset': `${visualViewportOffset}px` }"
    >
      <div v-if="loadError && !assignment" class="ws-empty empty-state">
        <strong>作业加载失败</strong>
        <p>请检查网络后重试。</p>
        <button type="button" class="ws-btn ws-btn-primary ws-btn-sm" @click="loadPage">重新加载</button>
      </div>

      <div v-else-if="!assignment" class="ws-empty empty-state" role="status">
        <strong>正在加载作业…</strong>
        <p>正在获取题目与最近提交状态。</p>
      </div>

      <template v-else>
        <!-- ── Header (S14 / S16 / S57 / S60) ───────────────────────── -->
        <header class="ws-page-head detail-head">
          <div class="detail-head-left">
            <h1 class="ws-page-title assignment-title">{{ assignment.title }}</h1>
            <p class="ws-page-sub detail-sub">
              <button
                type="button"
                class="ws-link back-btn"
                @click="router.push('/student/assignments')"
              >
                <AppIcon name="back" :size="14" aria-hidden="true" />
                我的作业
              </button>
              <template v-for="(part, idx) in contextIdentity" :key="idx">
                <span class="sub-sep" aria-hidden="true">/</span>
                <button
                  v-if="idx === 0 && assignment.course_id"
                  type="button"
                  class="context-link"
                  @click="router.push(`/student/courses/${assignment.course_id}`)"
                >
                  {{ part }}
                </button>
                <span v-else>{{ part }}</span>
              </template>
            </p>
          </div>
          <div class="ws-page-actions detail-head-right">
            <span v-if="!deadlineClosed" class="deadline-banner deadline-inline" role="status">
              <strong class="deadline-state-tag">{{ assignment.due_at ? '作业进行中' : '长期开放' }}</strong>
              <span class="ws-mono">
                {{ assignment.due_at ? `${formatDateTime(assignment.due_at)} 截止` : '无截止时间' }}
              </span>
            </span>
            <button
              v-if="deadlineClosed"
              type="button"
              class="ws-btn refresh-deadline-btn"
              :disabled="refreshingDeadline"
              @click="refreshAssignment(() => true, { manual: true })"
            >
              {{ refreshingDeadline ? '正在刷新…' : '刷新截止时间' }}
            </button>
            <div v-if="questions.length > 0" class="question-switcher">
              <WsSelect
                :model-value="activeQ"
                :options="questionSelectOptions"
                placeholder="切换题目"
                aria-label="切换题目"
                align="right"
                :min-width="220"
                @update:model-value="selectQuestion"
              />
            </div>
          </div>
        </header>

        <!-- S16: 截止后醒目只读提示条 -->
        <div v-if="deadlineClosed" class="ws-alert is-warning deadline-banner closed" role="status">
          <strong>作业已截止</strong>
          <span>
            {{ assignment.due_at ? `${formatDateTime(assignment.due_at)} 已截止。` : '当前作业已截止。' }}
            <template v-if="currentDraftDirty">第 {{ activeQ + 1 }} 题的修改仅保留在当前页面，尚未提交。</template>
            <template v-else-if="hasUnsavedDrafts">存在未提交的本地草稿，已保留在当前页面。</template>
            教师延长截止时间后，重新聚焦或刷新截止时间即可继续。
          </span>
        </div>

        <!-- ── Horizontal Question Strip (S14 / S60) ────────────────── -->
        <nav v-if="questions.length > 0" class="question-strip" aria-label="题目列表">
          <div class="question-tabs">
            <button
              v-for="(q, i) in questions"
              :key="q.id"
              type="button"
              class="ws-tab q-dot"
              :class="{
                active: i === activeQ,
                'is-active': i === activeQ,
                done: completedQuestions.has(q.id),
                submitted: submittedQuestions.has(q.id),
              }"
              :aria-current="i === activeQ ? 'step' : undefined"
              :title="q.title"
              @click="selectQuestion(i)"
            >
              <span class="q-num ws-mono">{{ String(i + 1).padStart(2, '0') }}</span>
              <span class="q-title">{{ q.title }}</span>
              <AppIcon
                v-if="completedQuestions.has(q.id) || submittedQuestions.has(q.id)"
                name="check"
                :size="14"
                class="q-check"
                aria-hidden="true"
              />
            </button>
          </div>
          <span class="progress-counter ws-mono">
            已提交 {{ submittedCount }} / {{ questions.length }} 题
            <template v-if="allQuestionsSubmitted"> · 全部已提交</template>
          </span>
        </nav>

        <!-- ── Mobile Tab Switcher (S57, <=768px) ───────────────────── -->
        <div v-if="questions.length > 0" class="ws-tabs mobile-tabs" role="tablist" aria-label="作答视图切换">
          <button
            type="button"
            role="tab"
            class="ws-tab"
            :class="{ 'is-active': mobileTab === 'problem' }"
            :aria-selected="mobileTab === 'problem'"
            @click="mobileTab = 'problem'"
          >题目</button>
          <button
            type="button"
            role="tab"
            class="ws-tab"
            :class="{ 'is-active': mobileTab === 'code' }"
            :aria-selected="mobileTab === 'code'"
            @click="mobileTab = 'code'"
          >代码</button>
          <button
            type="button"
            role="tab"
            class="ws-tab"
            :class="{ 'is-active': mobileTab === 'result' }"
            :aria-selected="mobileTab === 'result'"
            @click="mobileTab = 'result'"
          >结果</button>
        </div>

        <div v-if="questions.length === 0 && questionsError" class="ws-empty empty-state">
          <strong>题目加载失败</strong>
          <p>请检查网络后重试。</p>
          <button type="button" class="ws-btn" @click="loadPage">重新加载题目</button>
        </div>

        <div v-else-if="questions.length === 0" class="ws-empty empty-state">
          <strong>暂无题目</strong>
          <p>教师暂未向本作业添加题目。</p>
        </div>

        <!-- ── Main Two-Column Workspace (S14 / S60 / S57) ──────────── -->
        <div v-else class="assignment-workspace">
          <!-- Left Pane: Statement -->
          <section
            class="problem-pane"
            :class="{ 'is-mobile-hidden': mobileTab !== 'problem' }"
            aria-label="题目描述"
          >
            <h2 class="ws-section-title question-heading">{{ currentQuestion?.title }}</h2>
            <SafeHtml v-if="descriptionHtml" class="problem-desc" :html="descriptionHtml" />
            <p v-else class="ws-muted">暂无题目说明。</p>

            <!-- Function signature -->
            <div v-if="signatureText" class="spec-block">
              <h3 class="spec-heading">函数签名</h3>
              <div class="sig-box">
                <div class="sig-head">
                  <span>Python</span>
                  <button type="button" class="ws-link copy-sig-btn" @click="copySignature">
                    <AppIcon name="copy" :size="14" aria-hidden="true" />
                    {{ signatureCopied ? '已复制' : '复制' }}
                  </button>
                </div>
                <pre class="sig-code"><code><span class="sig-ln" aria-hidden="true">1</span>{{ signatureText }}</code></pre>
              </div>
            </div>

            <!-- Public samples table -->
            <div v-if="publicCaseRows.length" class="spec-block">
              <h3 class="spec-heading">公开样例</h3>
              <div class="ws-table-wrap">
                <table class="ws-table samples-table">
                  <thead>
                    <tr>
                      <th style="width: 52%">输入</th>
                      <th style="width: 48%">预期输出</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="row in publicCaseRows" :key="row.key">
                      <td class="ws-mono sample-cell">{{ row.input }}</td>
                      <td class="ws-mono sample-cell">{{ row.expected }}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>

            <!-- Environment summary (Phase 5: read-only, hairline rows) -->
            <dl v-if="currentEnvSummary" class="env-banner" aria-label="运行环境与导入规则">
              <div class="env-row">
                <dt>{{ envLabel }}</dt>
                <dd>
                  <span class="ws-sr-only">{{ envLabel }}：</span>{{ currentEnvSummary.display_name }} {{ currentEnvSummary.version_label }}
                </dd>
              </div>
              <div v-if="envImportsText" class="env-row">
                <dt>可用库</dt>
                <dd class="ws-mono env-imports">
                  <span class="ws-sr-only">可用库：</span>{{ envImportsText }}
                </dd>
              </div>
              <div class="env-row">
                <dt>{{ envAllowedText ? '本题允许导入' : '导入规则' }}</dt>
                <dd class="env-imports" :class="{ 'ws-mono': Boolean(envAllowedText) }">
                  <template v-if="envAllowedText">
                    <span class="ws-sr-only">本题允许导入：</span>{{ envAllowedText }}
                  </template>
                  <template v-else>不限制</template>
                </dd>
              </div>
            </dl>
          </section>

          <!-- Right Pane: Editor + Results (kept mounted across mobile tabs!) -->
          <section class="editor-pane" aria-label="代码作答与评测">
            <div class="editor-wrapper" :class="{ 'is-mobile-hidden': mobileTab !== 'code', 'is-fullscreen': fullscreen }">
              <div class="editor-section-head">
                <h2 class="editor-section-title">{{ deadlineClosed ? '我的草稿' : '我的作答' }}</h2>
                <span class="draft-status" :class="{ 'is-primary': currentDraftDirty && !deadlineClosed, 'is-warning': deadlineClosed && currentDraftDirty }">
                  {{ draftStatusLabel }}
                </span>
              </div>

              <div class="editor-panel">
                <div class="file-tabs">
                  <span class="file-name">
                    {{ currentQuestion?.title || 'solution' }}.py
                    <template v-if="deadlineClosed || currentSubmitBlocked"> · 只读</template>
                  </span>
                  <div class="file-meta">
                    <span class="file-lang">Python</span>
                    <button
                      type="button"
                      class="ws-icon-btn fullscreen-btn"
                      :aria-label="fullscreen ? '退出全屏编辑' : '全屏编辑'"
                      :aria-pressed="fullscreen"
                      @click="fullscreen = !fullscreen"
                    >
                      <AppIcon :name="fullscreen ? 'contract-left' : 'expand-right'" :size="15" aria-hidden="true" />
                    </button>
                  </div>
                </div>

                <div class="editor-body" :style="fullscreen ? undefined : { height: editorHeight + 'px' }">
                  <div id="code-gutter" ref="codeGutterRef" class="editor-gutter" aria-hidden="true">
                    <pre>{{ lineNumbers }}</pre>
                  </div>
                  <textarea
                    id="code-editor"
                    ref="codeEditorRef"
                    v-model="code"
                    class="editor-textarea"
                    :class="{ completed: currentCompleted, 'is-readonly': deadlineClosed }"
                    spellcheck="false"
                    aria-label="Python 作答代码"
                    :placeholder="currentSubmitBlocked ? (currentCompleted ? '该题目已完成' : '已用完提交次数') : '# 在这里编写 Python 代码…'"
                    :disabled="currentSubmitBlocked"
                    :readonly="deadlineClosed"
                    @scroll="syncScroll"
                    @keydown="onEditorKeydown"
                  ></textarea>
                </div>

                <div v-if="!fullscreen" class="editor-resize-handle" @mousedown="onEditorDragStart">
                  <span class="editor-resize-grip" aria-hidden="true"></span>
                </div>

                <div class="action-bar">
                  <div v-if="currentSubmitBlocked" class="completed-row">
                    <span class="completed-badge">{{ currentCompleted ? '✓ 已完成' : '提交次数已用完' }}</span>
                    <button
                      v-if="currentLatestSubmission?.id != null"
                      type="button"
                      class="ws-link"
                      @click="openSubmissionDetail(currentLatestSubmission.id)"
                    >
                      查看完整结果
                    </button>
                  </div>
                  <template v-else>
                    <button
                      v-if="!deadlineClosed"
                      type="button"
                      class="ws-btn ws-btn-text btn-reset-code"
                      :disabled="!canResetCode || testing || submitting"
                      @click="resetConfirmOpen = true"
                    >
                      重置代码
                    </button>
                    <button
                      type="button"
                      class="ws-btn btn-self-test"
                      :disabled="testing || submitting || deadlineClosed"
                      @click="handleSelfTest"
                    >
                      {{ testing ? '运行中…' : '自测' }}
                    </button>
                    <button
                      type="button"
                      class="ws-btn ws-btn-primary btn-submit-code"
                      :disabled="testing || submitting || deadlineClosed"
                      @click="openSubmitConfirm"
                    >
                      {{ submitting ? '提交中…' : '提交本题' }}
                    </button>
                  </template>
                </div>
              </div>

              <!-- S57: Mobile quick edit tools -->
              <div v-if="!currentSubmitBlocked && !deadlineClosed" class="mobile-edit-tools" aria-label="代码快捷编辑">
                <button type="button" class="ws-link" @click="applyIndentation(false)">缩进</button>
                <button type="button" class="ws-link" @click="applyIndentation(true)">取消缩进</button>
                <button type="button" class="ws-link" @click="execHistory('undo')">撤销</button>
                <button type="button" class="ws-link" @click="execHistory('redo')">恢复</button>
              </div>

              <!-- S57: Compact last self-test preview under mobile code editor -->
              <div v-if="testResult && !testing" class="mobile-last-test">
                <h3 class="spec-heading">上次自测</h3>
                <div class="ws-alert" :class="TEST_STATUS_ALERT[testResult.status] || 'is-info'">
                  <strong>{{ selfTestBannerText }}</strong>
                  <span v-if="selfTestPassBadge" class="ws-mono result-ms">{{ selfTestPassBadge }}</span>
                  <p v-if="selfTestErrorMessage" class="self-test-error-msg">{{ selfTestErrorMessage }}</p>
                </div>
                <p class="ws-help" style="margin-top:6px">自测结果不会计入最终成绩。</p>
              </div>
            </div>

            <!-- S16: Submitted records list when closed -->
            <section v-if="deadlineClosed && submittedRecordsList.length" class="submitted-records" :class="{ 'is-mobile-hidden': mobileTab === 'problem' }">
              <h3 class="spec-heading">已交记录</h3>
              <ul class="record-list">
                <li v-for="entry in submittedRecordsList" :key="entry.question.id" class="record-row">
                  <div>
                    <strong>第 {{ entry.index + 1 }} 题 {{ entry.question.title }}</strong>
                    <span class="record-meta">
                      {{ completedQuestions.has(entry.question.id) ? '已通过' : '已提交' }}
                    </span>
                  </div>
                  <button
                    type="button"
                    class="ws-link"
                    @click="openSubmissionDetail(entry.submission.id)"
                  >
                    查看结果
                  </button>
                </li>
              </ul>
            </section>

            <!-- Results Section (Self-test vs Formal Submit) -->
            <div class="bottom-section" :class="{ 'is-mobile-hidden': mobileTab !== 'result' }">
              <div class="bottom-tabs-row">
                <div class="ws-tabs bottom-tabs" role="tablist" aria-label="评测结果">
                  <button
                    type="button"
                    role="tab"
                    class="ws-tab bottom-tab"
                    :class="{ active: bottomTab === 'self-test', 'is-active': bottomTab === 'self-test' }"
                    :aria-selected="bottomTab === 'self-test'"
                    @click="bottomTab = 'self-test'"
                  >自测结果</button>
                  <button
                    type="button"
                    role="tab"
                    class="ws-tab bottom-tab"
                    :class="{ active: bottomTab === 'submit', 'is-active': bottomTab === 'submit' }"
                    :aria-selected="bottomTab === 'submit'"
                    @click="bottomTab = 'submit'"
                  >正式提交</button>
                </div>
                <span v-if="bottomTab === 'self-test' && lastTestAt && !testing" class="run-stamp">
                  <template v-if="testResult?.execution_time_ms != null">{{ testResult.execution_time_ms }} ms</template>
                  <template v-else>刚刚运行</template>
                </span>
              </div>

              <!-- Self-test result pane -->
              <div v-if="bottomTab === 'self-test'" class="tab-content">
                <div v-if="testing" class="ws-alert is-info" role="status">
                  正在运行公开样例…
                </div>
                <template v-else-if="testResult">
                  <div v-if="testDiagnostic" class="ws-alert is-danger diag-alert" role="alert">
                    {{ testDiagnostic.message }}
                  </div>
                  <div
                    class="ws-alert self-test-banner"
                    :class="TEST_STATUS_ALERT[testResult.status] || 'is-info'"
                    role="status"
                    data-testid="self-test-banner"
                  >
                    <div class="self-test-banner-head">
                      <strong>{{ selfTestBannerText }}</strong>
                      <span v-if="selfTestCategoryLabel && testResult.status !== 'accepted'" class="ws-badge is-danger">
                        {{ selfTestCategoryLabel }}
                      </span>
                      <span v-if="selfTestPassBadge" class="ws-mono self-test-ratio">
                        {{ selfTestPassBadge }}
                      </span>
                      <span v-if="testResult.execution_time_ms != null" class="ws-mono result-ms">
                        {{ testResult.execution_time_ms }} ms
                      </span>
                    </div>
                    <p
                      v-if="selfTestErrorMessage"
                      class="self-test-error-msg"
                      data-testid="self-test-error-message"
                    >
                      {{ selfTestErrorMessage }}
                    </p>
                  </div>

                  <div
                    v-if="selfTestCases.length"
                    class="self-test-cases"
                    aria-label="公开样例自测诊断"
                    data-testid="self-test-cases"
                  >
                    <article
                      v-for="item in selfTestCases"
                      :key="item.index"
                      class="self-test-case"
                      :class="item.passed ? 'is-passed' : 'is-failed'"
                      :data-testid="`self-test-case-${item.index}`"
                    >
                      <header class="self-test-case-head">
                        <span class="ws-mono self-test-case-title">公开样例 #{{ item.index }}</span>
                        <span class="ws-badge" :class="item.passed ? 'is-primary' : 'is-danger'">
                          {{ item.passed ? '通过' : (item.error_type ? '运行错误' : '答案不符') }}
                        </span>
                      </header>
                      <dl v-if="!item.passed" class="self-test-diff">
                        <div class="self-test-diff-row">
                          <dt>输入</dt>
                          <dd><pre class="self-test-val"><code>{{ item.input || '—' }}</code></pre></dd>
                        </div>
                        <div class="self-test-diff-row">
                          <dt>预期输出</dt>
                          <dd><pre class="self-test-val"><code>{{ item.expected || '—' }}</code></pre></dd>
                        </div>
                        <div v-if="item.error_type || item.error_message" class="self-test-diff-row is-err">
                          <dt>异常信息</dt>
                          <dd>
                            <pre class="self-test-val is-err"><code>{{ item.error_type ? `${item.error_type}: ` : '' }}{{ item.error_message || '' }}</code></pre>
                          </dd>
                        </div>
                        <div v-else class="self-test-diff-row is-err">
                          <dt>实际输出</dt>
                          <dd><pre class="self-test-val is-err"><code>{{ item.actual ?? 'None' }}</code></pre></dd>
                        </div>
                        <div v-if="item.detail" class="self-test-diff-row">
                          <dt>对比说明</dt>
                          <dd class="self-test-detail-note">{{ item.detail }}</dd>
                        </div>
                      </dl>
                    </article>
                  </div>

                  <p class="ws-help result-footnote">
                    自测仅运行公开样例，自测结果不会计入正式成绩。隐藏测试用例仅在正式提交时评测。
                  </p>
                </template>
                <p v-else class="ws-help">点击“自测”使用公开样例运行当前代码。自测结果不会计入正式成绩。</p>
              </div>

              <!-- Formal submit result pane -->
              <div v-else class="tab-content submit-tab">
                <div v-if="resultError" role="alert" class="ws-alert is-danger submit-hint">
                  <span>{{ resultError }}</span>
                  <button type="button" class="ws-btn ws-btn-sm ws-btn-ghost" @click="recheckResult">重新查询结果</button>
                </div>
                <div v-else-if="readingResult" class="ws-help" role="status">正在读取提交结果…</div>
                <div v-else-if="!submitResult && !submitPolling && !submitting" class="ws-alert is-info submit-hint">
                  <span>正式提交仅针对当前题目。建议先通过自测验证代码正确性。</span>
                </div>

                <div
                  v-if="submitPolling || submitResult"
                  class="ws-alert submit-result-card"
                  :class="{
                    'result-pass': !submitPolling && submitSucceeded,
                    'result-fail is-danger': !submitPolling && submitResult && !submitSucceeded,
                    'result-pending is-info': submitPolling,
                  }"
                  role="status"
                >
                  <div v-if="submitPolling" class="result-status">
                    {{ currentGradingMode === 'active' ? 'AI 评分中...' : '判题中...' }}
                  </div>
                  <template v-else>
                    <div class="result-status-row">
                      <strong class="result-status">{{ resultLabel }}</strong>
                      <button
                        v-if="submitResult?.id != null"
                        type="button"
                        class="ws-link"
                        @click="openSubmissionDetail(submitResult.id)"
                      >
                        查看详情
                      </button>
                    </div>
                    <p v-if="submitDiagnostic" class="result-diagnostic">
                      {{ submitDiagnostic.message }}
                    </p>
                    <details v-if="historicalSubmitDiagnostic" class="diagnostic-history">
                      <summary>历史运行诊断（教师评定前）</summary>
                      <p class="result-diagnostic">{{ historicalSubmitDiagnostic.message }}</p>
                    </details>
                    <div class="result-meta ws-mono">
                      <span v-if="hasPublishedScore(submitResult) && submitResult.score != null && !showGradingBreakdown(submitResult)">
                        得分：{{ submitResult.score }}
                      </span>
                      <span v-if="submitResult?.execution_time_ms != null">{{ submitResult.execution_time_ms }} ms</span>
                    </div>
                    <div
                      v-if="submitResult?.grading_source === 'manual' && (showOriginalAiReference || teacherReviewHistory.length)"
                      class="teacher-review-evidence"
                      data-testid="teacher-review-evidence"
                    >
                      <p v-if="showOriginalAiReference">
                        原始 AI 参考：{{ submitResult.original_ai_score }} 分
                        <template v-if="submitResult.score != null"> · 当前最终得分：{{ submitResult.score }} 分</template>
                      </p>
                      <details v-if="teacherReviewHistory.length">
                        <summary>教师复核记录（{{ teacherReviewHistory.length }} 次）</summary>
                        <ol>
                          <li v-for="(entry, index) in teacherReviewHistory" :key="index">
                            {{ reviewHistoryText(entry) }}
                          </li>
                        </ol>
                      </details>
                    </div>
                  </template>
                </div>

                <StudentAIGradingResult
                  v-if="!submitPolling && showGradingBreakdown(submitResult)"
                  :breakdown="submitResult.grading_breakdown"
                  class="ai-breakdown-wrap"
                />
                <details
                  v-if="!submitPolling && hasHistoricalAIGradingBreakdown(submitResult)"
                  class="ai-history-details"
                >
                  <summary>原始 AI 评分详情（历史参考）</summary>
                  <p class="ws-help">以下为教师复核前的 AI 建议与依据，最终成绩以教师复核结果为准。</p>
                  <StudentAIGradingResult
                    :breakdown="submitResult.grading_breakdown"
                    heading="原始 AI 评分详情"
                    score-label="原始 AI 参考"
                  />
                </details>

                <div
                  v-if="!submitPolling && !submitResult?.grading_breakdown && currentGradingMode === 'shadow' && displayStatus === 'accepted'"
                  class="ws-alert is-info shadow-mode-note"
                >
                  <strong>影子评分：</strong>AI 评分结果仅供教师复核，不向学生展示，也不影响本次成绩。
                </div>
              </div>
            </div>
          </section>
        </div>

        <!-- ── S57: Mobile Fixed Bottom Bar (visualViewport + safe-area) ─ -->
        <div v-if="questions.length > 0 && !fullscreen" class="mobile-bottom-bar" role="region" aria-label="快捷操作">
          <div class="mobile-nav-step">
            <button
              v-if="activeQ > 0"
              type="button"
              class="ws-link"
              @click="selectQuestion(activeQ - 1)"
            >上一题</button>
            <button
              v-if="activeQ < questions.length - 1"
              type="button"
              class="ws-link"
              @click="selectQuestion(activeQ + 1)"
            >下一题</button>
            <span v-if="questions.length <= 1" class="ws-help">共 1 题</span>
          </div>
          <div class="mobile-bar-actions">
            <span v-if="currentSubmitBlocked" class="completed-badge">{{ currentCompleted ? '✓ 已完成' : '提交次数已用完' }}</span>
            <template v-else>
              <button
                type="button"
                class="ws-btn"
                :disabled="testing || submitting || deadlineClosed"
                @click="handleSelfTest"
              >{{ testing ? '运行中…' : '自测' }}</button>
              <button
                type="button"
                class="ws-btn ws-btn-primary"
                :disabled="testing || submitting || deadlineClosed"
                @click="openSubmitConfirm"
              >{{ submitting ? '提交中…' : '提交本题' }}</button>
            </template>
          </div>
        </div>
      </template>
    </div>

    <!-- S15: Submit Confirmation Dialog (only current question!) -->
    <WsDialog
      :model-value="submitConfirmOpen"
      :title="`提交第 ${activeQ + 1} 题「${currentQuestion?.title || ''}」？`"
      size="confirm"
      :busy="submitting"
      :close-on-backdrop="false"
      @update:model-value="closeSubmitConfirm"
    >
      <dl class="confirm-kv">
        <div class="confirm-kv-row">
          <dt>作业</dt>
          <dd>{{ assignment?.title }}</dd>
        </div>
        <div class="confirm-kv-row">
          <dt>当前进度</dt>
          <dd class="ws-mono">已提交 {{ submittedCount }} / {{ questions.length }} 题</dd>
        </div>
        <div class="confirm-kv-row">
          <dt>本次自测</dt>
          <dd>{{ selfTestSummaryText }}</dd>
        </div>
      </dl>
      <p class="ws-alert is-info confirm-note">
        本次<strong>仅提交当前第 {{ activeQ + 1 }} 题</strong>，不会一并提交其他题目。提交后将使用本次代码进行正式判题，自测通过不代表所有测试均能通过。
      </p>
      <template #footer>
        <button type="button" class="ws-btn ws-btn-ghost" data-cancel :disabled="submitting" @click="closeSubmitConfirm">
          返回检查
        </button>
        <button
          type="button"
          class="ws-btn ws-btn-primary"
          data-testid="confirm-submit-btn"
          :disabled="submitting || deadlineClosed"
          @click="handleSubmit"
        >
          {{ submitting ? '正在提交…' : '提交本题' }}
        </button>
      </template>
    </WsDialog>

    <!-- Reset Code Confirmation Dialog -->
    <WsDialog
      :model-value="resetConfirmOpen"
      :title="`重置第 ${activeQ + 1} 题代码？`"
      size="confirm"
      danger
      @update:model-value="resetConfirmOpen = false"
    >
      <p style="margin:0;color:var(--ws-muted);line-height:1.65">
        将把当前编辑区还原为本题初始代码模板，未提交的修改将被清空（其他题目的草稿不受影响）。
      </p>
      <template #footer>
        <button type="button" class="ws-btn ws-btn-ghost" data-cancel @click="resetConfirmOpen = false">取消</button>
        <button type="button" class="ws-btn ws-btn-danger" data-testid="confirm-reset-btn" @click="confirmResetCode">
          确认重置
        </button>
      </template>
    </WsDialog>

    <!-- Unsaved Leave Confirmation Dialog -->
    <WsDialog
      :model-value="Boolean(leaveTarget)"
      title="有尚未提交的代码"
      size="confirm"
      :close-on-backdrop="false"
      @update:model-value="leaveTarget = null"
    >
      <p style="margin:0;color:var(--ws-muted);line-height:1.65">
        未提交的修改仅保留在当前页面。离开后这些修改将丢失，确定离开吗？
      </p>
      <template #footer>
        <button type="button" class="ws-btn ws-btn-ghost btn-ghost" data-cancel @click="leaveTarget = null">
          继续编辑
        </button>
        <button type="button" class="ws-btn ws-btn-primary btn-primary" data-testid="confirm-leave-btn" @click="confirmLeave">
          放弃草稿并离开
        </button>
      </template>
    </WsDialog>
  </AppLayout>
</template>

<style scoped>
.assignment-detail-page {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.detail-head {
  margin-bottom: 14px;
}

.detail-head-left {
  min-width: 0;
}

.detail-head-right {
  gap: 12px 16px;
}

.assignment-title {
  overflow-wrap: anywhere;
}

.sub-sep {
  color: var(--ws-border-strong);
}

.context-link {
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--ws-muted);
  font: inherit;
  text-decoration: none;
}

.context-link:hover {
  color: var(--ws-primary);
  text-decoration: underline;
}

.deadline-inline {
  display: inline-flex;
  align-items: baseline;
  gap: 8px;
  color: var(--ws-muted);
  font-size: 13px;
  white-space: nowrap;
}

.deadline-state-tag {
  font-weight: 500;
  color: var(--ws-muted);
}

.deadline-banner.closed {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 6px 10px;
  margin-bottom: 18px;
}

.question-switcher {
  width: 196px;
}

/* ── Horizontal Question Strip ──────────────────────────────────────── */
.question-strip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  border-bottom: 1px solid var(--ws-border);
  margin-bottom: 24px;
}

.question-tabs {
  display: flex;
  align-items: center;
  gap: 24px;
  overflow-x: auto;
  min-width: 0;
}

.q-dot {
  flex: none;
}

.q-num {
  color: inherit;
  font-size: 13px;
  opacity: 0.78;
}

.q-check {
  color: var(--ws-primary);
  margin-left: 2px;
}

.progress-counter {
  flex-shrink: 0;
  color: var(--ws-muted);
  font-size: 13px;
  white-space: nowrap;
}

.mobile-tabs {
  display: none;
}

/* ── Side-by-side Workspace (editor >= 50% on desktop & 1024px tablet) ─ */
.assignment-workspace {
  display: grid;
  grid-template-columns: minmax(320px, 0.88fr) minmax(0, 1.12fr);
  align-items: start;
  min-width: 0;
}

.problem-pane {
  min-width: 0;
  padding-right: 32px;
}

.question-heading {
  margin-bottom: 12px;
}

.problem-desc {
  color: var(--ws-ink);
  font-size: 14px;
  line-height: 1.75;
  overflow-wrap: break-word;
  min-width: 0;
}

.problem-desc :deep(> :first-child) {
  margin-top: 0;
}

.problem-desc :deep(> :last-child) {
  margin-bottom: 0;
}

.problem-desc :deep(h1),
.problem-desc :deep(h2),
.problem-desc :deep(h3),
.problem-desc :deep(h4) {
  margin: 18px 0 8px;
  font-weight: 600;
  line-height: 1.4;
  color: var(--ws-ink);
}

.problem-desc :deep(h1) { font-size: 19px; }
.problem-desc :deep(h2) { font-size: 16px; }
.problem-desc :deep(h3) { font-size: 15px; }
.problem-desc :deep(h4) { font-size: 14px; }

.problem-desc :deep(p) {
  margin: 10px 0;
}

.problem-desc :deep(ul),
.problem-desc :deep(ol) {
  margin: 10px 0;
  padding-left: 22px;
}

.problem-desc :deep(li) {
  margin: 4px 0;
}

.problem-desc :deep(blockquote) {
  margin: 12px 0;
  padding: 10px 14px;
  border-left: 3px solid var(--ws-border-strong);
  background: var(--ws-surface-subtle);
  color: var(--ws-ink);
}

.problem-desc :deep(blockquote p) {
  margin: 0;
}

.problem-desc :deep(code:not(pre code)) {
  padding: 1px 5px;
  border: 1px solid var(--ws-border);
  border-radius: 3px;
  background: var(--ws-sidebar);
  font-family: var(--ws-font-mono);
  font-size: 0.9em;
  color: var(--ws-ink);
}

.problem-desc :deep(pre) {
  margin: 12px 0;
  padding: 12px 14px;
  max-width: 100%;
  overflow-x: auto;
  border: 1px solid var(--ws-border);
  border-radius: var(--ws-radius);
  background: var(--ws-surface-subtle);
  color: var(--ws-ink);
  font-family: var(--ws-font-mono);
  font-size: 13px;
  line-height: 1.65;
  white-space: pre;
  word-break: normal;
  overflow-wrap: normal;
}

.problem-desc :deep(pre code) {
  display: block;
  width: max-content;
  min-width: 100%;
  padding: 0;
  border: 0;
  background: transparent;
  color: inherit;
  font: inherit;
  white-space: pre;
  word-break: normal;
  overflow-wrap: normal;
}

.problem-desc :deep(table) {
  width: 100%;
  border-collapse: collapse;
  margin: 12px 0;
  font-size: 13px;
}

.problem-desc :deep(th),
.problem-desc :deep(td) {
  padding: 7px 10px;
  border: 1px solid var(--ws-border);
  text-align: left;
}

.problem-desc :deep(th) {
  background: var(--ws-surface-subtle);
  font-weight: 500;
}

.problem-desc :deep(a) {
  color: var(--ws-primary);
  text-decoration: underline;
  text-underline-offset: 2px;
}

.problem-desc :deep(hr) {
  border: 0;
  height: 1px;
  margin: 16px 0;
  background: var(--ws-border);
}

.spec-block {
  margin-top: 24px;
}

.spec-heading {
  margin: 0 0 10px;
  font-size: 14px;
  font-weight: 600;
  color: var(--ws-ink);
}

.sig-box {
  border: 1px solid var(--ws-border);
  border-radius: var(--ws-radius);
  overflow: hidden;
  background: var(--ws-canvas);
}

.sig-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 14px;
  border-bottom: 1px solid var(--ws-border);
  background: var(--ws-sidebar);
  color: var(--ws-muted);
  font-size: 13px;
}

.copy-sig-btn {
  font-size: 13px;
}

.sig-code {
  margin: 0;
  padding: 12px 14px;
  overflow-x: auto;
  font-family: var(--ws-font-mono);
  font-size: 13px;
  line-height: 1.6;
  color: var(--ws-ink);
  background: var(--ws-canvas);
}

.sig-ln {
  display: inline-block;
  width: 24px;
  color: var(--ws-faint);
  user-select: none;
  font-variant-numeric: tabular-nums;
}

.samples-table tbody td {
  height: 46px;
  min-height: 46px;
  font-size: 13px;
}

.sample-cell {
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}

.env-banner {
  margin: 24px 0 0;
  padding: 0;
  border-top: 1px solid var(--ws-border);
}

.env-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 16px;
  padding: 12px 0;
  border-bottom: 1px solid var(--ws-border);
  font-size: 13px;
}

.env-row dt {
  color: var(--ws-ink);
  font-weight: 500;
  flex-shrink: 0;
}

.env-row dd {
  margin: 0;
  color: var(--ws-muted);
  text-align: right;
  overflow-wrap: anywhere;
}

.env-imports {
  color: var(--ws-muted);
}

/* ── Editor Pane ────────────────────────────────────────────────────── */
.editor-pane {
  min-width: 0;
  padding-left: 32px;
  border-left: 1px solid var(--ws-border);
}

.editor-wrapper.is-fullscreen {
  position: fixed;
  inset: 12px;
  z-index: 60;
  display: flex;
  flex-direction: column;
  padding: 16px 20px;
  border: 1px solid var(--ws-border);
  border-radius: var(--ws-radius-md);
  background: var(--ws-canvas);
  box-shadow: 0 0 0 100vmax rgb(23 34 30 / 42%);
}

.editor-wrapper.is-fullscreen .editor-panel {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.editor-wrapper.is-fullscreen .editor-body {
  flex: 1;
  min-height: 0;
}

.editor-section-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
}

.editor-section-title {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  color: var(--ws-ink);
}

.draft-status {
  font-size: 13px;
  color: var(--ws-muted);
}

.draft-status.is-primary { color: var(--ws-primary); }
.draft-status.is-warning { color: var(--ws-warning); }

.editor-panel {
  border: 1px solid var(--ws-border);
  border-radius: var(--ws-radius);
  background: var(--ws-canvas);
  overflow: hidden;
  min-width: 0;
}

.editor-panel:focus-within {
  border-color: var(--ws-primary);
}

.file-tabs {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 6px 10px 6px 14px;
  border-bottom: 1px solid var(--ws-border);
  background: var(--ws-sidebar);
}

.file-name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--ws-primary);
  font-family: var(--ws-font-mono);
  font-size: 13px;
  font-weight: 500;
}

.file-meta {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}

.file-lang {
  color: var(--ws-muted);
  font-size: 13px;
}

.fullscreen-btn {
  width: 28px;
  height: 28px;
  min-width: 28px;
  min-height: 28px;
}

.editor-body {
  display: flex;
  min-height: 200px;
  background: var(--ws-canvas);
}

.editor-gutter {
  flex-shrink: 0;
  width: 44px;
  padding: 14px 0;
  background: var(--ws-canvas);
  overflow: hidden;
  user-select: none;
}

.editor-gutter pre {
  margin: 0;
  padding: 0 12px 0 8px;
  font-family: var(--ws-font-mono);
  font-size: 13.5px;
  line-height: 1.75;
  color: var(--ws-faint);
  text-align: right;
  font-variant-numeric: tabular-nums;
}

.editor-textarea {
  flex: 1;
  min-width: 0;
  padding: 14px 16px 14px 4px;
  border: 0;
  border-radius: 0;
  background: var(--ws-canvas);
  color: var(--ws-ink);
  caret-color: var(--ws-primary);
  font-family: var(--ws-font-mono);
  font-size: 13.5px;
  line-height: 1.75;
  resize: none;
  tab-size: 4;
  overflow: auto;
  outline: none;
  box-shadow: none;
}

.editor-textarea::placeholder {
  color: var(--ws-faint);
}

.editor-textarea.completed,
.editor-textarea.is-readonly {
  background: var(--ws-surface-subtle);
  color: var(--ws-muted);
}

.editor-resize-handle {
  height: 4px;
  background: var(--ws-border-soft);
  cursor: ns-resize;
  display: flex;
  align-items: center;
  justify-content: center;
}

.editor-resize-handle:hover {
  background: var(--ws-border-strong);
}

.editor-resize-grip {
  width: 36px;
  height: 2px;
  background: var(--ws-muted);
  opacity: 0.4;
}

.action-bar {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 10px;
  padding: 12px 14px;
  border-top: 1px solid var(--ws-border);
  background: var(--ws-canvas);
}

.completed-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;
  gap: 12px;
}

.completed-badge {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 12px;
  border-radius: var(--ws-radius);
  background: var(--ws-selected);
  color: var(--ws-primary);
  font-size: 13px;
  font-weight: 600;
}

.mobile-edit-tools,
.mobile-last-test,
.mobile-bottom-bar {
  display: none;
}

/* ── Submitted Records (S16) ────────────────────────────────────────── */
.submitted-records {
  margin-top: 24px;
}

.record-list {
  list-style: none;
  margin: 0;
  padding: 0;
  border-top: 1px solid var(--ws-border);
}

.record-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 0;
  border-bottom: 1px solid var(--ws-border);
  font-size: 14px;
}

.record-row strong {
  display: block;
  font-weight: 600;
  color: var(--ws-ink);
}

.record-meta {
  display: block;
  margin-top: 2px;
  color: var(--ws-muted);
  font-size: 12px;
}

/* ── Results Tabs & Panes ───────────────────────────────────────────── */
.bottom-section {
  margin-top: 20px;
  min-width: 0;
}

.bottom-tabs-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  border-bottom: 1px solid var(--ws-border);
}

.bottom-tabs {
  border-bottom: 0;
}

.run-stamp {
  color: var(--ws-muted);
  font-size: 12px;
  white-space: nowrap;
}

.tab-content {
  padding: 16px 0 4px;
}

.diag-alert {
  margin-bottom: 10px;
}

.self-test-banner {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.self-test-banner-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 10px;
}

.self-test-ratio {
  font-size: 12px;
  color: var(--ws-muted);
}

.self-test-error-msg {
  margin: 4px 0 0;
  font-family: var(--ws-font-mono);
  font-size: 12.5px;
  line-height: 1.55;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.self-test-cases {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-top: 12px;
}

.self-test-case {
  border: 1px solid var(--ws-border);
  border-radius: var(--ws-radius);
  background: var(--ws-canvas);
  overflow: hidden;
}

.self-test-case.is-failed {
  border-color: rgb(162 62 51 / 32%);
}

.self-test-case-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 12px;
  background: var(--ws-surface-subtle);
}

.self-test-case.is-failed .self-test-case-head {
  border-bottom: 1px solid var(--ws-border);
}

.self-test-case-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--ws-ink);
}

.self-test-diff {
  margin: 0;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.self-test-diff-row {
  display: grid;
  grid-template-columns: 72px minmax(0, 1fr);
  align-items: start;
  gap: 8px 12px;
  font-size: 12.5px;
}

.self-test-diff-row dt {
  color: var(--ws-muted);
  font-weight: 500;
  padding-top: 4px;
}

.self-test-diff-row dd {
  margin: 0;
  min-width: 0;
}

.self-test-val {
  margin: 0;
  padding: 5px 8px;
  max-width: 100%;
  overflow-x: auto;
  border: 1px solid var(--ws-border);
  border-radius: 3px;
  background: var(--ws-surface-subtle);
  color: var(--ws-ink);
  font-family: var(--ws-font-mono);
  font-size: 12.5px;
  line-height: 1.5;
  white-space: pre;
  word-break: normal;
  overflow-wrap: normal;
}

.self-test-val.is-err {
  border-color: rgb(162 62 51 / 30%);
  background: var(--ws-danger-bg);
  color: #7a3028;
}

.self-test-val code {
  padding: 0;
  border: 0;
  background: transparent;
  color: inherit;
  font: inherit;
}

.self-test-detail-note {
  color: var(--ws-muted);
  line-height: 1.55;
  padding-top: 4px;
}

.result-ms {
  margin-left: 10px;
  color: var(--ws-muted);
  font-size: 12px;
}

.result-footnote {
  margin-top: 10px;
}

.submit-hint {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.submit-result-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.result-status-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.result-status {
  font-size: 14px;
  font-weight: 600;
}

.result-diagnostic {
  margin: 0;
  font-size: 13px;
  line-height: 1.55;
}

.result-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  font-size: 13px;
  color: var(--ws-muted);
}

.ai-breakdown-wrap {
  margin-top: 16px;
}

.shadow-mode-note {
  margin-top: 12px;
}

/* ── Confirmation Dialog KV ─────────────────────────────────────────── */
.confirm-kv {
  margin: 0;
  padding: 0;
}

.confirm-kv-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 16px;
  padding: 12px 0;
  border-bottom: 1px solid var(--ws-border);
  font-size: 14px;
}

.confirm-kv-row dt {
  color: var(--ws-ink);
  font-weight: 500;
  flex-shrink: 0;
}

.confirm-kv-row dd {
  margin: 0;
  color: var(--ws-muted);
  text-align: right;
  overflow-wrap: anywhere;
}

.confirm-note {
  margin: 16px 0 0;
}

/* ── Tablet (S60: 1024×768) — keep side-by-side with editor >= 50% ─── */
@media (max-width: 1120px) {
  .assignment-workspace {
    grid-template-columns: minmax(280px, 0.86fr) minmax(0, 1.14fr);
  }
  .problem-pane {
    padding-right: 20px;
  }
  .editor-pane {
    padding-left: 20px;
  }
}

/* ── Mobile (S57: 390×844) — v-show/CSS tabs preserve textarea & cursor */
@media (max-width: 768px) {
  .assignment-detail-page {
    padding-bottom: calc(80px + env(safe-area-inset-bottom, 0px) + var(--vv-bottom-offset, 0px));
  }
  .detail-head-right {
    width: 100%;
    justify-content: space-between;
  }
  .question-switcher {
    width: 152px;
  }
  .question-strip {
    display: none;
  }
  .mobile-tabs {
    display: flex;
    margin-bottom: 16px;
  }
  .assignment-workspace {
    grid-template-columns: minmax(0, 1fr);
  }
  .problem-pane {
    padding-right: 0;
  }
  .context-link {
    display: inline-flex;
    align-items: center;
    min-height: var(--ws-touch-h);
  }
  .editor-pane {
    padding-left: 0;
    border-left: 0;
  }
  .is-mobile-hidden {
    display: none;
  }
  .editor-gutter {
    width: 34px;
  }
  .editor-textarea,
  .editor-gutter pre {
    font-size: 13px;
  }
  .mobile-edit-tools {
    display: flex;
    flex-wrap: wrap;
    gap: 16px;
    padding: 12px 2px 0;
    font-size: 14px;
  }
  .mobile-last-test {
    display: block;
    margin-top: 20px;
    padding-top: 16px;
    border-top: 1px solid var(--ws-border);
  }
  .mobile-bottom-bar {
    position: fixed;
    left: 0;
    right: 0;
    bottom: var(--vv-bottom-offset, 0px);
    z-index: 35;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 10px 16px calc(10px + env(safe-area-inset-bottom, 0px));
    border-top: 1px solid var(--ws-border);
    background: var(--ws-canvas);
  }
  .mobile-nav-step {
    display: flex;
    align-items: center;
    gap: 12px;
  }
  .mobile-bar-actions {
    display: flex;
    align-items: center;
    gap: 8px;
  }
}
</style>
