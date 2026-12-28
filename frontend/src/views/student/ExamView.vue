<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import WsDialog from '../../components/workspace/WsDialog.vue'
import WsDrawer from '../../components/workspace/WsDrawer.vue'
import {
  getFocusableElements,
  getOverlayLayerZIndex,
  isTopOverlayLayer,
  lockBodyScroll,
  popOverlayLayer,
  pushOverlayLayer,
  trapFocusInContainer,
  unlockBodyScroll,
} from '../../components/workspace/overlayStack.js'
import ExamCodeQuestion from '../../components/student/exam/ExamCodeQuestion.vue'
import ExamPromptContent from '../../components/student/exam/ExamPromptContent.vue'
import ExamReviewView from '../../components/student/exam/ExamReviewView.vue'
import ExamStatusScreen from '../../components/student/exam/ExamStatusScreen.vue'
import {
  EXAM_KIND_LABELS,
  QUESTION_TYPE_LABELS,
  computeLateEntryTime,
  formatBeijingDisplay,
  formatBeijingFull,
  formatBeijingTime,
  formatQuestionNumbers,
} from '../../components/student/exam/examFormat.js'
import { examsAPI } from '../../api/exams.js'
import { useAppStore } from '../../stores/app.js'
import { useAuthStore } from '../../stores/auth.js'
import { useStudentContext } from '../../stores/studentContext.js'
import { useServerClock } from '../../composables/useServerClock.js'
import { formatDateTime } from '../../utils/format.js'
import { selectExamSaveBatch } from '../../utils/examSaveBatch.js'

const route = useRoute()
const router = useRouter()
const app = useAppStore()
const auth = useAuthStore()
const studentContext = useStudentContext()
const examId = Number(route.params.id)

const loading = ref(true)
const loadFailed = ref(false)
const loadError = ref('')
const session = ref(null)
const exam = computed(() => session.value?.exam || null)
const submission = computed(() => session.value?.submission || null)
const questions = computed(() => session.value?.questions || [])
const visibility = computed(() => session.value?.visibility || {})
const savedAnswerMap = computed(() => new Map((session.value?.saved_answers || []).map((answer) => [answer.question_id, answer])))
const answers = ref({})
const versions = ref({})
const codeRunVersions = ref({})
const codeRuns = ref({})
const pending = ref({})
// 逐题编辑序号：只有"确认保存的还是同一序号"时才清除 pending，
// 保存期间的新编辑一定排进下一批（旧响应不得清除新答案）。
const editSeq = ref({})
// 与服务器答案冲突的题：停止自动重试，等学生明确选择本地或服务器版本。
const conflicted = ref(new Set())
const conflict = ref(null)
const conflictQueue = ref([])
const conflictPanelRef = ref(null)
const conflictZIndex = ref(1000)
const conflictTitleId = `exam-conflict-title-${Math.random().toString(36).slice(2, 8)}`
const saveState = ref('saved')
const lastSyncedAt = ref('')
const localBackupUnavailable = ref(false)
const isOffline = ref(typeof navigator !== 'undefined' && navigator.onLine === false)
const locked = ref(false)
const expiredOffline = ref(false)
const receiptUncertain = ref(false)
const checkingReceipt = ref(false)
const retryingSync = ref(false)
const warningVisible = ref(false)
const dialog = ref(null)
const startBusy = ref(false)
const startUncertain = ref(false)
const startError = ref('')
const proctorInfoOpen = ref(false)
const sheetDrawerOpen = ref(false)
const secondaryTab = ref(false)
const autoSubmitting = ref(false)
const currentQuestion = ref(null)
const allowLeave = ref(false)
// 写入代次：换机接管后旧设备停留在旧代次，服务端 409 DEVICE_SUPERSEDED 拒绝其写入。
const writeGeneration = ref(1)
const deviceSuperseded = ref(false)
// 口令独立存于内存 ref，绝不进入 dialog 对象、localStorage、sessionStorage、日志或 URL。
const takeoverPassword = ref('')
const takeoverError = ref('')
const takeoverBusy = ref(false)
// 监考事件队列：切屏/回到页面/重连，与答案一起在 800ms 防抖批次里上报，断网时本地缓存补报。
const monitorEvents = ref([])
let awayStartedAt = null
// single-flight：保存与同步各自最多一个在途请求
let saveInFlight = null
let syncInFlight = null
let sessionGeneration = 0
let expiredHandled = false
let debounceTimer = null
let fallbackTimer = null
let recoveryTimer = null
let warningTimer = null
let channel = null
let conflictOverlayToken = null
let conflictPrevFocus = null
const compactMedia = typeof window !== 'undefined' ? window.matchMedia?.('(max-width: 860px)') : null
const isCompactViewport = ref(Boolean(compactMedia?.matches))
const joinedAt = typeof performance !== 'undefined' && Number.isFinite(performance.timeOrigin)
  ? performance.timeOrigin + performance.now()
  : Date.now()
const tabId = globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random()}`
const TERMINAL_STATUSES = ['submitted', 'grading', 'graded', 'review_required']


const queueKey = computed(() => `exam-answer-queue:${examId}:${submission.value?.id || 'pending'}`)
const codeRunKey = computed(() => `exam-code-runs:${examId}:${submission.value?.id || 'pending'}`)
const active = computed(() => submission.value?.status === 'started' && exam.value?.student_status === 'in_progress')
const completed = computed(() => Boolean(submission.value && submission.value.status !== 'started'))
const canWrite = computed(() => !active.value || session.value?.can_write === true)
const scoreVisible = computed(() => Boolean(visibility.value.score && submission.value?.score_visible && submission.value?.score != null))
const canEdit = computed(() => active.value && canWrite.value && !locked.value && !deviceSuperseded.value && !secondaryTab.value && !autoSubmitting.value)
const showReadOnlyScreen = computed(() => active.value && (deviceSuperseded.value || secondaryTab.value || expiredOffline.value || receiptUncertain.value))
const conflictVisible = computed(() => Boolean(conflict.value && canEdit.value && !showReadOnlyScreen.value))

// 时间模式文案：统一时间交卷 vs 进入后完整时长（后者 end_at 只是最晚可开考时间）
const timingMode = computed(() => exam.value?.timing_mode || 'unified')
const serverNowRef = computed(() => session.value?.server_now || exam.value?.server_now || null)
const timingNote = computed(() => {
  const minutes = exam.value?.duration_minutes ?? '—'
  const end = exam.value?.end_at
  if (!end) return `开始后可获得完整 ${minutes} 分钟作答时间。`
  if (timingMode.value === 'per_student') return `进入后可获得完整 ${minutes} 分钟作答时间，最晚须在 ${formatDateTime(end)} 前开考。`
  return `作答最多 ${minutes} 分钟，最迟 ${formatDateTime(end)} 统一收卷。晚入场可能不足 ${minutes} 分钟。`
})
const lateEntryCutoff = computed(() => (
  timingMode.value === 'unified'
    ? computeLateEntryTime(exam.value?.end_at, exam.value?.duration_minutes, serverNowRef.value)
    : ''
))
const startNote = computed(() => `${timingNote.value}确认开始后立即计时，退出或刷新不会暂停倒计时。`)

// 被动读取学生上下文以展示课程/班级标识，不主动发起额外网络请求。
const contextMeta = computed(() => {
  const currentExam = exam.value
  if (!currentExam) return ''
  const offerings = studentContext.offerings.value || []
  const oid = currentExam.offering_id != null ? Number(currentExam.offering_id) : null
  const cid = currentExam.course_id != null ? Number(currentExam.course_id) : null
  const matched = (oid != null ? offerings.find(item => Number(item.offeringId) === oid) : null)
    || (cid != null ? offerings.find(item => Number(item.courseId) === cid) : null)
    || null
  const courseTitle = currentExam.course_title || matched?.title || ''
  const classParts = [currentExam.class_name || matched?.className || '', currentExam.offering_code || matched?.code || ''].filter(Boolean)
  const parts = []
  if (courseTitle) parts.push(courseTitle)
  if (classParts.length) parts.push(classParts.join(' · '))
  return parts.join(' / ')
})

const hasPendingAnswers = computed(() => Object.keys(pending.value).length > 0)
const pendingQuestionLabels = computed(() => formatQuestionNumbers(questions.value, Object.keys(pending.value)))
const lastSyncedClock = computed(() => formatBeijingTime(lastSyncedAt.value, { seconds: true }))

const saveLabel = computed(() => {
  if (saveState.value === 'saving') return '保存中…'
  if (saveState.value === 'saved') return '已保存 · 服务器已同步'
  if (saveState.value === 'pending') {
    return localBackupUnavailable.value ? '等待保存 · 本机无法备份' : '仅本地暂存 · 等待保存'
  }
  if (saveState.value === 'offline') {
    return localBackupUnavailable.value ? '离线待同步 · 本机无法备份' : '离线待同步 · 仅本地暂存'
  }
  if (saveState.value === 'error') {
    return localBackupUnavailable.value ? '保存失败 · 本机无法备份' : hasPendingAnswers.value ? '保存失败 · 仅本地暂存' : '保存失败'
  }
  return '已保存 · 服务器已同步'
})
const saveTone = computed(() => {
  if (['offline', 'error'].includes(saveState.value) || (localBackupUnavailable.value && hasPendingAnswers.value)) return 'danger'
  return saveState.value
})

const mobileSyncLabel = computed(() => {
  if (saveState.value === 'saving') return '正在同步到服务器…'
  if (saveState.value === 'saved') return lastSyncedClock.value ? `已同步到服务器 ${lastSyncedClock.value}` : '已同步到服务器'
  return saveLabel.value
})

const showOfflineSyncPanel = computed(() => (
  isOffline.value || saveState.value === 'offline' || saveState.value === 'error' || conflicted.value.size > 0
))

const syncStatusRows = computed(() => {
  if (!showOfflineSyncPanel.value) return []
  const rows = []
  questions.value.forEach((question, index) => {
    const qid = Number(question.id)
    if (conflicted.value.has(qid)) {
      rows.push({ id: qid, label: `第 ${index + 1} 题`, status: '待核对冲突', tone: 'danger' })
    } else if (Object.hasOwn(pending.value, question.id)) {
      rows.push({ id: qid, label: `第 ${index + 1} 题`, status: '待同步', tone: 'warn' })
    }
  })
  if (rows.length < 6) {
    questions.value.forEach((question, index) => {
      if (rows.length >= 6) return
      const qid = Number(question.id)
      if (!conflicted.value.has(qid) && !Object.hasOwn(pending.value, question.id) && (versions.value[qid] || 0) > 0) {
        rows.push({ id: qid, label: `第 ${index + 1} 题`, status: '已同步', tone: 'ok' })
      }
    })
  }
  return rows.sort((a, b) => (
    questions.value.findIndex(q => q.id === a.id) - questions.value.findIndex(q => q.id === b.id)
  ))
})

const { nowMs, calibrate } = useServerClock(async () => {
  if (loading.value || deviceSuperseded.value || secondaryTab.value) return null
  // 复用同一个 single-flight 会话同步：一次请求同时完成时钟校准与元数据合并，
  // 且不会覆盖本地答案（见 syncSession 的 syncOnly 分支）。
  const payload = await syncSession()
  return payload?.server_now ?? null
})

function parseServerTimestamp(value) {
  if (!value) return Number.NaN
  const raw = String(value)
  const normalized = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(raw) ? raw : `${raw}Z`
  return Date.parse(normalized)
}

const attemptExpiresAt = computed(() => submission.value?.expires_at || session.value?.expires_at || null)
const secondsLeft = computed(() => {
  if (!active.value) return 0
  const expiresMs = parseServerTimestamp(attemptExpiresAt.value)
  if (!Number.isFinite(expiresMs) || !nowMs.value) return null
  return Math.max(0, Math.ceil((expiresMs - nowMs.value) / 1000))
})
const timeDisplay = computed(() => {
  if (secondsLeft.value == null) return '--:--:--'
  const hours = Math.floor(secondsLeft.value / 3600)
  const minutes = Math.floor((secondsLeft.value % 3600) / 60)
  const seconds = secondsLeft.value % 60
  return [hours, minutes, seconds].map(value => String(value).padStart(2, '0')).join(':')
})
const answeredCount = computed(() => questions.value.filter(question => isAnswered(question, answers.value[question.id])).length)
const unansweredItems = computed(() => questions.value
  .map((question, index) => ({ id: question.id, number: index + 1, question }))
  .filter(item => !isAnswered(item.question, answers.value[item.id])))
const unansweredCount = computed(() => unansweredItems.value.length)
const hasUnanswered = computed(() => active.value && unansweredCount.value > 0)
const currentQuestionIndex = computed(() => {
  const idx = questions.value.findIndex(q => q.id === currentQuestion.value)
  return idx >= 0 ? idx : 0
})

const conflictQuestionIndex = computed(() => {
  if (!conflict.value) return -1
  return questions.value.findIndex(q => q.id === conflict.value.questionId)
})
const conflictQuestionNumber = computed(() => (
  conflictQuestionIndex.value >= 0 ? conflictQuestionIndex.value + 1 : '?'
))
const conflictDialogTitle = computed(() => `核对第 ${conflictQuestionNumber.value} 题的答案`)

const resultTitle = computed(() => {
  if (submission.value?.status === 'review_required') return '已交卷，等待教师复核'
  if (['submitted', 'grading'].includes(submission.value?.status)) return '已交卷，等待评分'
  if (scoreVisible.value) return '成绩已开放'
  return '考试已完成'
})
const resultMessage = computed(() => {
  if (submission.value?.status === 'review_required') return '评分遇到异常，已转教师人工处理，不会按 0 分计入。'
  if (['submitted', 'grading'].includes(submission.value?.status)) return '系统正在处理试卷，成绩完成后仍需由教师决定是否公开。'
  if (!scoreVisible.value) return '成绩暂未开放，请等待教师通知。'
  return visibility.value.review_released ? '讲评已开放，可在下方查看教师允许公开的内容。' : '逐题讲评尚未开放。'
})

const examRuleMeta = computed(() => {
  const current = exam.value
  if (!current) return []
  const items = [timingMode.value === 'per_student' ? '个人计时' : '统一收卷']
  items.push(timingMode.value === 'per_student' ? `完整作答 ${current.duration_minutes} 分钟` : `最多作答 ${current.duration_minutes} 分钟`)
  if (current.end_at) {
    const endClock = formatBeijingTime(current.end_at) || formatDateTime(current.end_at)
    items.push(timingMode.value === 'per_student' ? `${endClock} 最晚开考` : `${endClock} 统一结束`)
  }
  if (current.shuffle_questions) items.push('题目乱序')
  if (current.shuffle_options) items.push('选项乱序')
  return items
})

const headerSubMode = computed(() => {
  if (exam.value?.exam_kind) return EXAM_KIND_LABELS[exam.value.exam_kind] || ''
  return ''
})

function isAnswered(question, value) {
  if (question.question_type === 'code') {
    const code = String(value || '')
    return code.trim().length > 0 &&
      Object.hasOwn(codeRunVersions.value, question.id) &&
      codeRunVersions.value[question.id] === (versions.value[question.id] || 0)
  }
  if (question.question_type === 'fill_blank') {
    const ids = blankIds(question)
    return ids.length > 0 && ids.every(id => String(value?.[id] || '').trim())
  }
  if (Array.isArray(value)) return value.length > 0
  return String(value || '').trim().length > 0
}

function questionSyncTag(questionId) {
  const qid = Number(questionId)
  if (conflicted.value.has(qid)) return { text: '版本冲突', tone: 'is-danger' }
  if (Object.hasOwn(pending.value, questionId)) {
    return localBackupUnavailable.value
      ? { text: '待同步 · 未备份', tone: 'is-danger' }
      : { text: isOffline.value || saveState.value === 'offline' ? '仅本地暂存' : '待同步', tone: 'is-warn' }
  }
  return null
}

function blankIds(question) {
  return [...String(question.prompt || '').matchAll(/\[\[blank:([A-Za-z0-9_-]+)\]\]/g)].map(match => match[1])
}

function promptSegments(question) {
  const text = String(question.prompt || '')
  const segments = []
  let lastIndex = 0
  for (const match of text.matchAll(/\[\[blank:([A-Za-z0-9_-]+)\]\]/g)) {
    if (match.index > lastIndex) segments.push({ type: 'text', text: text.slice(lastIndex, match.index) })
    segments.push({ type: 'blank', id: match[1] })
    lastIndex = match.index + match[0].length
  }
  if (lastIndex < text.length) segments.push({ type: 'text', text: text.slice(lastIndex) })
  return segments
}

function typeLabel(type) {
  return QUESTION_TYPE_LABELS[type] || type
}
// 判断题固定 T/F 两个选项：答案仍按原选项键 ["T"] / ["F"] 提交
const TRUE_FALSE_OPTIONS = Object.freeze([
  { key: 'T', label: '正确' },
  { key: 'F', label: '错误' },
])

function isTerminalStatus(status) {
  return TERMINAL_STATUSES.includes(status)
}

function serverAnswerValue(question, saved) {
  if (!question || !saved) return undefined
  if (question.question_type === 'fill_blank') return saved.text_answers || {}
  if (question.question_type === 'code') return saved.code_answer || ''
  return saved.selected_options || []
}

function initialAnswer(question) {
  if (question.question_type === 'fill_blank') return {}
  if (question.question_type === 'code') return question.starter_code || ''
  return []
}

function buildAnswers(payload) {
  const nextAnswers = {}
  for (const question of payload.questions || []) {
    nextAnswers[question.id] = initialAnswer(question)
  }
  for (const saved of payload.saved_answers || []) {
    const question = (payload.questions || []).find(item => item.id === saved.question_id)
    if (!question) continue
    nextAnswers[saved.question_id] = serverAnswerValue(question, saved)
  }
  return nextAnswers
}

function stopActiveBackgroundWork({ keepTakeoverDialog = false } = {}) {
  awayStartedAt = null
  window.clearTimeout(debounceTimer)
  window.clearTimeout(recoveryTimer)
  window.clearTimeout(warningTimer)
  resetForcedRetry()
  sheetDrawerOpen.value = false
  proctorInfoOpen.value = false
  if (!keepTakeoverDialog || dialog.value?.kind !== 'takeover') {
    if (dialog.value?.kind === 'takeover') takeoverPassword.value = ''
    dialog.value = null
  }
}

function hydrate(payload, { mergeQueue = true, syncOnly = false } = {}) {
  calibrate(payload.server_now)
  const previous = session.value
  const sameAttempt = Boolean(previous?.submission?.id) && previous?.submission?.id === payload.submission?.id
  if (syncOnly && sameAttempt && active.value) {
    // 活动期间只同步会话元数据（截止时间、状态、公开策略、服务器时间），
    // 冻结题目内容与本地答案/版本/当前题/pending——刷新不得覆盖学生正在作答的内容。
    // 刻意不同步 write_generation：若代次已在别处提升，本设备必须继续保持旧代次并被服务端拒绝，
    // 而不是静默"追上"新代次继续写入。
    session.value = { ...payload, questions: previous.questions }
    if (payload.submission?.last_saved_at && !lastSyncedAt.value) {
      lastSyncedAt.value = payload.submission.last_saved_at
    }
    if (isTerminalStatus(payload.submission?.status)) {
      expiredOffline.value = false
      receiptUncertain.value = false
      clearLocalQueue()
      resetForcedRetry()
    }
    return
  }
  session.value = payload
  loadFailed.value = false
  loadError.value = ''
  startUncertain.value = false
  startError.value = ''
  if (payload.submission) writeGeneration.value = Number(payload.submission.write_generation || 1)
  lastSyncedAt.value = payload.submission?.last_saved_at || ''
  if (payload.submission?.id) {
    // Older builds stored device tokens in localStorage; new credentials stay in HttpOnly cookies.
    try { localStorage.removeItem(`exam-device-token:${examId}:${payload.submission.id}`) } catch { /* storage may be unavailable */ }
  }
  const nextVersions = {}
  for (const saved of payload.saved_answers || []) {
    nextVersions[saved.question_id] = saved.version || 0
  }
  answers.value = buildAnswers(payload)
  versions.value = nextVersions
  editSeq.value = {}
  conflicted.value = new Set()
  conflict.value = null
  conflictQueue.value = []
  codeRunVersions.value = {}
  restoreCodeRuns()
  currentQuestion.value = payload.questions?.[0]?.id || null
  if (mergeQueue && active.value && canWrite.value) restoreLocalQueue()
  if (!active.value) {
    expiredOffline.value = false
    receiptUncertain.value = false
    clearLocalQueue()
  }
  if (active.value) activateTabCoordination()
}

async function load({ preserveOnError = false } = {}) {
  loading.value = true
  sessionGeneration += 1
  const generation = sessionGeneration
  try {
    const response = await examsAPI.getSession(examId)
    if (generation !== sessionGeneration) return false
    hydrate(response.data)
    if (response.data.exam?.student_status === 'scheduled') {
      dialog.value = { kind: 'scheduled' }
    }
    // 进入页面时倒计时就已经是 0（例如刷新前刚好到点）：走同一套服务器确认流程，
    // 不会因为"数值没有变化"而漏掉到期处理。
    if (active.value && secondsLeft.value === 0) onTimeExpired()
    return true
  } catch (error) {
    if (generation !== sessionGeneration) return false
    const message = error.response?.data?.detail?.message || '考试信息加载失败'
    if (error.response?.status === 403 || !preserveOnError) {
      session.value = null
      loadFailed.value = true
      loadError.value = message
    }
    app.showToast(message, 'error')
    return false
  } finally {
    if (generation === sessionGeneration) loading.value = false
  }
}

/** 会话同步：single-flight + 绑定 attempt 与页面 generation。
 *
 * - 已看到终态的同一 attempt 不被迟到的 started 响应复活；
 * - 同步期间发生的新节点（重新开始/换 attempt）会让迟到响应直接作废。
 */
function syncSession() {
  if (syncInFlight) return syncInFlight
  const attemptId = submission.value?.id
  const generation = sessionGeneration
  syncInFlight = (async () => {
    try {
      const response = await examsAPI.getSession(examId)
      if (generation !== sessionGeneration) return null
      if (attemptId && submission.value?.id !== attemptId) return null
      const incoming = response.data?.submission?.status
      if (isTerminalStatus(submission.value?.status) && incoming === 'started') return null
      hydrate(response.data, { mergeQueue: false, syncOnly: true })
      isOffline.value = false
      return response.data
    } catch {
      // 同步失败不改变本地状态：仍按当前会话继续作答，下一次同步再试
      return null
    } finally {
      syncInFlight = null
    }
  })()
  return syncInFlight
}

function answerPayload(questionId, value) {
  const question = questions.value.find(item => item.id === Number(questionId))
  const base = { question_id: Number(questionId), expected_version: versions.value[questionId] || 0 }
  if (question?.question_type === 'fill_blank') return { ...base, text_answers: value || {} }
  if (question?.question_type === 'code') return { ...base, code_answer: value || '' }
  // 判断题同样沿用 selected_options 的 ["T"] / ["F"]，答案始终关联原选项标识
  return { ...base, selected_options: value || [] }
}

/** 服务端判定本设备已被换机取代（写入代次过期）。 */
function isDeviceSuperseded(error) {
  const detail = error?.response?.data?.detail
  return error?.response?.status === 409 && detail?.code === 'DEVICE_SUPERSEDED'
}

function markDeviceSuperseded() {
  if (deviceSuperseded.value) return
  deviceSuperseded.value = true
  saveState.value = 'error'
  stopActiveBackgroundWork({ keepTakeoverDialog: true })
  app.showToast('本设备已失去答题写入权限，请在新设备继续作答', 'error')
}

/** 监考事件只记录过程：不自动判作弊、不自动扣分，因此失败也不阻断答题。 */
function pushMonitorEvent(kind, durationMs = null) {
  if (!active.value || deviceSuperseded.value || secondaryTab.value) return
  monitorEvents.value = [...monitorEvents.value, {
    kind,
    client_ts: new Date().toISOString(),
    ...(durationMs == null ? {} : { duration_ms: Math.max(0, Math.round(durationMs)) }),
  }]
  persistLocalQueue()
}

/** 同一次离开只记一条 blur：blur 与 visibilitychange 常常同时触发。 */
function onPageHidden() {
  if (!active.value || deviceSuperseded.value || secondaryTab.value || awayStartedAt !== null) return
  awayStartedAt = Date.now()
  pushMonitorEvent('blur')
}

function onPageVisible() {
  if (awayStartedAt === null) return
  const duration = Date.now() - awayStartedAt
  awayStartedAt = null
  if (!active.value || deviceSuperseded.value || secondaryTab.value) return
  pushMonitorEvent('focus', duration)
  if (navigator.onLine && canEdit.value) flushPending()
}

function onVisibilityChange() {
  if (document.hidden) onPageHidden()
  else onPageVisible()
}

function nextEditSeq(questionId) {
  const value = (editSeq.value[questionId] || 0) + 1
  editSeq.value = { ...editSeq.value, [questionId]: value }
  return value
}

function stageAnswer(questionId, value) {
  if (!canEdit.value) return
  answers.value = { ...answers.value, [questionId]: value }
  nextEditSeq(questionId)
  const question = questions.value.find(item => item.id === Number(questionId))
  if (question?.question_type === 'code' && Object.hasOwn(codeRunVersions.value, questionId)) {
    const nextRuns = { ...codeRunVersions.value }
    delete nextRuns[questionId]
    codeRunVersions.value = nextRuns
    persistCodeRuns()
  }
  pending.value = { ...pending.value, [questionId]: value }
  // 已有保存在途时显示"保存中"（新编辑已排队），否则显示等待保存
  const online = navigator.onLine !== false
  isOffline.value = !online
  saveState.value = saveInFlight ? 'saving' : (online ? 'pending' : 'offline')
  persistLocalQueue()
  window.clearTimeout(debounceTimer)
  debounceTimer = window.setTimeout(flushPending, 800)
}

function stageBlank(questionId, blankId, value) {
  stageAnswer(questionId, { ...(answers.value[questionId] || {}), [blankId]: value })
}

function clearQuestionChoice(question) {
  if (!canEdit.value) return
  stageAnswer(question.id, [])
}

function hasChoiceValue(question) {
  const val = answers.value[question.id]
  return Array.isArray(val) && val.length > 0
}

/** 所有保存触发的唯一入口：同一时刻最多一个批量请求在途；分块顺序发送。 */
function flushPending() {
  if (saveInFlight) return saveInFlight
  saveInFlight = (async () => {
    let last
    for (;;) {
      last = await drainPending()
      if (!last.ok) return last
      const pendingIds = Object.keys(pending.value)
      const sendable = pendingIds.some(id => !conflicted.value.has(Number(id)))
      if (sendable || monitorEvents.value.length) continue
      return pendingIds.length ? { ...last, ok: false, blocked: true } : last
    }
  })().finally(() => { saveInFlight = null })
  return saveInFlight
}

async function drainPending() {
  const entryIds = Object.keys(pending.value).filter(id => !conflicted.value.has(Number(id)))
  const queuedEvents = [...monitorEvents.value]
  if (!active.value || secondaryTab.value) {
    return { ok: false, skipped: true }
  }
  if (!Object.keys(pending.value).length && !queuedEvents.length) {
    return { ok: true }
  }
  if (!canWrite.value) return { ok: false, takeoverRequired: true }
  if (deviceSuperseded.value) return { ok: false, superseded: true }
  if (!entryIds.length && !queuedEvents.length) {
    // 只剩冲突题：停止自动重试，等学生明确选择
    saveState.value = 'error'
    return { ok: false, blocked: true }
  }
  if (!navigator.onLine) {
    isOffline.value = true
    saveState.value = 'offline'
    return { ok: false, offline: true }
  }
  saveState.value = 'saving'
  // Select a bounded chunk by item count AND serialized bytes, so long code
  // answers and monitoring events cannot exceed the proxy/validation caps.
  const chosen = selectExamSaveBatch({
    entryIds,
    pending: pending.value,
    events: queuedEvents,
    makePayload: answerPayload,
  })
  const chosenEvents = chosen.events
  const entries = chosen.entries.map(({ id, value }) => [id, value])
  const snapshot = Object.fromEntries(entries)
  const seqs = Object.fromEntries(entries.map(([id]) => [id, editSeq.value[id] || 0]))
  try {
    const response = await examsAPI.saveAnswers(
      examId,
      chosen.entries.map(item => item.payload),
      writeGeneration.value,
      chosenEvents,
    )
    isOffline.value = false
    calibrate(response.data.server_now)
    // 事件已确认送达（服务端按 client_ts 幂等去重），只清掉本批发送的那些
    if (chosenEvents.length) {
      const sent = new Set(chosenEvents)
      monitorEvents.value = monitorEvents.value.filter(event => !sent.has(event))
      persistLocalQueue()
    }
    // 先校验整批响应：重复/缺失/未知题目/结构非法一律整批不应用，
    // 保留草稿与本地版本（绝不因为坏响应清掉待确认的答案）。
    const validation = validateBatchResults(response.data.results, entries)
    if (!validation.ok) {
      saveState.value = 'error'
      persistLocalQueue()
      return { ok: false, invalid: true, reason: validation.reason, snapshot }
    }
    let allOk = true
    let anySaved = false
    const nextPending = { ...pending.value }
    for (const result of validation.results) {
      const qid = result.question_id
      if (!result.ok) {
        allOk = false
        if (result.code === 'ANSWER_VERSION_CONFLICT') {
          // 冲突题：停止自动重试，展示本地与服务器答案由学生选择
          openConflict(qid)
        }
        if (result.code === 'DEVICE_SUPERSEDED') markDeviceSuperseded()
        continue
      }
      anySaved = true
      const currentVersion = versions.value[qid] || 0
      if (typeof result.version === 'number' && result.version > currentVersion) {
        // 版本只能增加：旧响应不得降低版本
        versions.value = { ...versions.value, [qid]: result.version }
      }
      // 只清除与发送序号相同的 pending：保存期间的新编辑排下一批
      if ((editSeq.value[qid] || 0) === seqs[qid]) delete nextPending[qid]
    }
    if (anySaved && response.data.server_now) {
      lastSyncedAt.value = response.data.server_now
    }
    pending.value = nextPending
    if (deviceSuperseded.value) {
      saveState.value = 'error'
      return { ok: false, superseded: true, snapshot }
    }
    saveState.value = Object.keys(nextPending).length ? (allOk ? 'pending' : 'error') : 'saved'
    persistLocalQueue()
    const more = allOk && (Object.keys(nextPending).length > 0 || monitorEvents.value.length > 0)
    // One drain sends one bounded batch; flushPending loops while more is true.
    return { ok: allOk, more, stopped: !allOk, snapshot }
  } catch (error) {
    if (isDeviceSuperseded(error)) {
      markDeviceSuperseded()
      return { ok: false, superseded: true, snapshot }
    }
    const online = navigator.onLine !== false
    isOffline.value = !online
    saveState.value = online ? 'error' : 'offline'
    persistLocalQueue()
    return { ok: false, error }
  }
}

/** 校验批量保存响应：返回 {ok, results} 或 {ok:false, reason}。 */
function validateBatchResults(rawResults, entries) {
  if (!Array.isArray(rawResults)) return { ok: false, reason: 'missing-results' }
  const expected = new Set(entries.map(([id]) => Number(id)))
  const seen = new Set()
  const results = []
  for (const result of rawResults) {
    if (!result || typeof result !== 'object') return { ok: false, reason: 'malformed' }
    const qid = Number(result.question_id)
    if (!Number.isFinite(qid) || !expected.has(qid)) return { ok: false, reason: 'unknown-question' }
    if (seen.has(qid)) return { ok: false, reason: 'duplicate' }
    if (typeof result.ok !== 'boolean') return { ok: false, reason: 'malformed' }
    seen.add(qid)
    results.push({ ...result, question_id: qid })
  }
  if (seen.size !== expected.size) return { ok: false, reason: 'missing-results' }
  return { ok: true, results }
}

async function openConflict(questionId, snapshot) {
  const qid = Number(questionId)
  if (conflicted.value.has(qid)) return
  conflicted.value = new Set([...conflicted.value, qid])
  const question = questions.value.find(item => item.id === qid)
  const entry = { questionId: qid, prompt: question?.prompt || '', loading: false, ready: false }
  conflictQueue.value = [...conflictQueue.value, entry]
  if (!conflict.value) conflict.value = conflictQueue.value[0]
  saveState.value = 'error'
  await readConflict(conflictQueue.value[conflictQueue.value.length - 1], snapshot)
}

async function readConflict(entry, snapshot) {
  if (!entry || entry.loading) return
  entry.loading = true
  const data = snapshot || await syncSession()
  entry.loading = false
  // 读取失败不是“服务器没有答案”，必须先重试，不能清除本地未保存内容。
  if (!data || !active.value || data.submission?.id !== submission.value?.id || !Array.isArray(data.saved_answers)) return
  const question = questions.value.find(item => item.id === entry.questionId)
  if (!question) return
  const saved = data.saved_answers.find(item => item.question_id === entry.questionId)
  if (saved && (!Number.isInteger(saved.version) || saved.version < 0)) return
  entry.server = saved ? serverAnswerValue(question, saved) : initialAnswer(question)
  entry.serverVersion = saved?.version ?? 0
  entry.ready = true
}

/** 弹出一题冲突：队列中还有下一题时继续展示，否则清空。 */
function shiftConflict() {
  conflictQueue.value = conflictQueue.value.slice(1)
  conflict.value = conflictQueue.value[0] || null
}

function displayAnswer(side) {
  const current = conflict.value
  if (!current) return ''
  const question = questions.value.find(item => item.id === current.questionId)
  const value = side === 'local' ? answers.value[current.questionId] : current.server
  if (question?.question_type === 'fill_blank') {
    return Object.entries(value || {}).map(([key, text]) => `${key}: ${text}`).join('\n') || '（空）'
  }
  if (question?.question_type === 'code') return String(value || '（空）')
  return (Array.isArray(value) ? value : []).join('、') || '（空）'
}

function conflictOptionHint(side) {
  const current = conflict.value
  if (!current) return ''
  const question = questions.value.find(item => item.id === current.questionId)
  if (!question) return ''
  const value = side === 'local' ? answers.value[current.questionId] : current.server
  if (!Array.isArray(value) || !value.length) return ''
  if (question.question_type === 'true_false') {
    return value.map(k => ({ T: '正确', F: '错误' }[k] || '')).filter(Boolean).join('；')
  }
  if (['single_choice', 'multi_choice'].includes(question.question_type)) {
    return value.map(k => question.options?.[k]).filter(Boolean).join('；')
  }
  return ''
}

function resolveConflict(choice) {
  const current = conflict.value
  if (!current?.ready || !canEdit.value) return
  const qid = current.questionId
  if (choice === 'server') {
    // 明确采用服务器版本
    answers.value = { ...answers.value, [qid]: current.server }
    versions.value = { ...versions.value, [qid]: current.serverVersion }
    const nextPending = { ...pending.value }
    delete nextPending[qid]
    pending.value = nextPending
  } else {
    // 确认使用本地答案：以最新已读取的服务器版本作为 expected_version 重新提交
    versions.value = { ...versions.value, [qid]: current.serverVersion }
    nextEditSeq(qid)
    pending.value = { ...pending.value, [qid]: answers.value[qid] }
  }
  const nextConflicted = new Set(conflicted.value)
  nextConflicted.delete(qid)
  conflicted.value = nextConflicted
  shiftConflict()
  persistLocalQueue()
  if (!Object.keys(pending.value).length && !monitorEvents.value.length) {
    saveState.value = 'saved'
    // 采用服务器版本后无待写草稿时，再次向服务器核对写入资格与会话状态。
    if (canEdit.value) syncSession()
    return
  }
  saveState.value = navigator.onLine ? 'pending' : 'offline'
  flushPending()
}

function writeLocalBackup(key, payload) {
  try {
    if (payload === undefined) localStorage.removeItem(key)
    else localStorage.setItem(key, JSON.stringify(payload))
    if (payload !== undefined) localBackupUnavailable.value = false
  } catch {
    localBackupUnavailable.value = true
  }
}

function persistLocalQueue() {
  // 等待换机验证的只读页不得用切屏事件覆盖本机旧草稿。
  if (!submission.value?.id || !canWrite.value || secondaryTab.value || deviceSuperseded.value) return
  if (!Object.keys(pending.value).length && !monitorEvents.value.length) {
    writeLocalBackup(queueKey.value)
    return
  }
  writeLocalBackup(queueKey.value, {
    submissionId: submission.value.id,
    // 只备份待确认的题，并绑定编辑基线。冲突未解决时即使再次刷新也必须确认。
    pending: pending.value,
    baseVersions: Object.fromEntries(Object.keys(pending.value).map(id =>
      [id, conflicted.value.has(Number(id)) ? null : versions.value[id] ?? 0],
    )),
    // 断网期间的监考事件随答案一起缓存，联网后原样补报（client_ts 不变，服务端幂等去重）
    events: monitorEvents.value,
  })
}

function restoreLocalQueue() {
  try {
    const raw = localStorage.getItem(queueKey.value)
    if (!raw) return
    const saved = JSON.parse(raw)
    if (saved.submissionId !== submission.value?.id) { clearLocalQueue(); return }
    // 旧缓存的 answers 是整卷快照，不得覆盖服务器已确认的其他题。
    pending.value = saved.pending || {}
    answers.value = { ...answers.value, ...pending.value }
    for (const id of Object.keys(pending.value)) {
      const base = saved.baseVersions?.[id]
      if (base !== (versions.value[id] ?? 0)) {
        // 服务器有更新，或旧版缓存缺失编辑基线：保留本地答案，交由学生选择。
        openConflict(id, session.value)
      }
    }
    monitorEvents.value = Array.isArray(saved.events) ? saved.events : []
    if (Object.keys(pending.value).length || monitorEvents.value.length) {
      if (!conflict.value) saveState.value = navigator.onLine ? 'pending' : 'offline'
      window.clearTimeout(recoveryTimer)
      recoveryTimer = window.setTimeout(flushPending, 100)
    }
  } catch { clearLocalQueue() }
}

function clearLocalQueue() {
  writeLocalBackup(queueKey.value)
  pending.value = {}
  monitorEvents.value = []
  saveState.value = 'saved'
}

function persistCodeRuns() {
  if (!submission.value?.id) return
  writeLocalBackup(codeRunKey.value, Object.keys(codeRunVersions.value).length ? codeRunVersions.value : undefined)
}

function restoreCodeRuns() {
  try {
    const raw = localStorage.getItem(codeRunKey.value)
    const parsed = raw ? JSON.parse(raw) : {}
    codeRunVersions.value = parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : {}
  } catch {
    writeLocalBackup(codeRunKey.value)
    codeRunVersions.value = {}
  }
}

async function saveCodeQuestion(question) {
  if (!canEdit.value) return
  if (!Object.hasOwn(pending.value, question.id)) return
  window.clearTimeout(debounceTimer)
  const saved = await flushPending()
  if (saved.ok) app.showToast('当前题目代码已保存', 'success')
}

async function runCode(question) {
  if (!canEdit.value || codeRuns.value[question.id]?.running) return
  const gen = sessionGeneration
  const code = String(answers.value[question.id] || '')
  codeRuns.value = { ...codeRuns.value, [question.id]: { running: true, result: null } }
  stageAnswer(question.id, code)
  const runSeq = editSeq.value[question.id] || 0
  window.clearTimeout(debounceTimer)
  const saved = await flushPending()
  if (gen !== sessionGeneration) return
  if (!saved.ok) {
    codeRuns.value = { ...codeRuns.value, [question.id]: { running: false, result: { status: 'error', output: '答案保存失败，请检查网络后重试。' } } }
    return
  }
  const runVersion = versions.value[question.id] || 0
  try {
    const response = await examsAPI.sampleRun(examId, question.id, {
      code, expected_write_generation: writeGeneration.value,
    })
    if (gen !== sessionGeneration) return
    if ((editSeq.value[question.id] || 0) === runSeq) {
      codeRunVersions.value = { ...codeRunVersions.value, [question.id]: runVersion }
      persistCodeRuns()
      codeRuns.value = { ...codeRuns.value, [question.id]: { running: false, result: response.data } }
    } else {
      codeRuns.value = { ...codeRuns.value, [question.id]: { running: false, result: null } }
    }
  } catch (error) {
    if (gen !== sessionGeneration) return
    if (isDeviceSuperseded(error)) {
      codeRuns.value = { ...codeRuns.value, [question.id]: { running: false, result: null } }
      markDeviceSuperseded()
      return
    }
    const message = error.response?.data?.detail?.message || '自测请求失败'
    if ((editSeq.value[question.id] || 0) === runSeq) {
      codeRuns.value = { ...codeRuns.value, [question.id]: { running: false, result: { status: 'error', output: message } } }
    } else {
      codeRuns.value = { ...codeRuns.value, [question.id]: { running: false, result: null } }
    }
    app.showToast(message, 'error')
  }
}

function runStatusLabel(status) {
  return {
    accepted: '公开样例全部通过', wrong_answer: '公开样例未通过', runtime_error: '代码运行错误',
    time_limit_exceeded: '运行超时', system_error: '判题服务异常', no_public_cases: '暂无公开样例', error: '自测失败',
  }[status] || '自测完成'
}

function activateTabCoordination() {
  if (channel || !('BroadcastChannel' in window)) return
  channel = new BroadcastChannel(`exam-attempt:${examId}:${submission.value?.id}`)
  channel.onmessage = ({ data }) => {
    if (!data || data.sender === tabId) return
    const isOlderTab = joinedAt < data.joinedAt || (joinedAt === data.joinedAt && String(tabId) < String(data.sender))
    if (data.type === 'hello' && isOlderTab) {
      channel.postMessage({ type: 'active', target: data.sender, sender: tabId })
    }
    if (data.type === 'active' && data.target === tabId) {
      secondaryTab.value = true
      stopActiveBackgroundWork()
    }
  }
  channel.postMessage({ type: 'hello', sender: tabId, joinedAt })
}

async function startExam() {
  if (startBusy.value) return
  startBusy.value = true
  startError.value = ''
  try {
    const response = await examsAPI.start(examId)
    dialog.value = null
    startUncertain.value = false
    hydrate(response.data)
    app.showToast('考试已开始，计时以服务器时间为准', 'success')
  } catch (error) {
    dialog.value = null
    app.showToast(error.response?.data?.detail?.message || '暂时无法开始考试', 'error')
    // 首次开考请求失败/超时：先查询服务器是否已创建答卷，确认前不允许盲目重复发起 start。
    const ok = await load({ preserveOnError: true })
    if (!ok) {
      startUncertain.value = true
      startError.value = '网络异常，尚未确认服务器是否已创建答卷。请先查询服务器状态，不要重复开考。'
    } else if (active.value) {
      app.showToast('检测到答卷已创建，已进入当前考试', 'info')
    }
  } finally {
    startBusy.value = false
  }
}

let forcedRetryTimer = null
let forcedRetryAttempt = 0
const FORCED_RETRY_DELAYS = [1000, 2000, 4000]

function resetForcedRetry() {
  if (forcedRetryTimer) { window.clearTimeout(forcedRetryTimer); forcedRetryTimer = null }
  forcedRetryAttempt = 0
}

function scheduleForcedRetry() {
  if (forcedRetryTimer || forcedRetryAttempt >= FORCED_RETRY_DELAYS.length) return
  const delay = FORCED_RETRY_DELAYS[forcedRetryAttempt]
  forcedRetryAttempt += 1
  forcedRetryTimer = window.setTimeout(() => {
    forcedRetryTimer = null
    submitExam({ forced: true, retry: true })
  }, delay)
}

async function submitExam({ forced = false, confirmed = false, retry = false } = {}) {
  if (autoSubmitting.value || completed.value || deviceSuperseded.value || secondaryTab.value) return
  // 用户主动交卷或首次到时自动交卷都重置重试预算；自动重试不重置。
  if (!retry) resetForcedRetry()
  if (active.value && !canWrite.value) {
    app.showToast('本设备没有当前考试写入凭证，请先验证密码接管', 'error')
    return
  }
  if (!forced && !confirmed) {
    sheetDrawerOpen.value = false
    dialog.value = { kind: hasUnanswered.value ? 'submit-incomplete' : 'submit' }
    return
  }
  dialog.value = null
  autoSubmitting.value = true
  locked.value = true
  // 主动交卷：先等待保存完成；失败时保留草稿并且不发交卷请求
  if (secondsLeft.value > 0 || Object.keys(pending.value).length) {
    const saved = await flushPending()
    if (!saved.ok && !forced) {
      app.showToast('仍有答案未成功保存，请检查网络后再交卷', 'error')
      locked.value = false
      autoSubmitting.value = false
      return
    }
  }
  try {
    const response = await examsAPI.submit(examId, writeGeneration.value)
    sessionGeneration += 1
    hydrate(response.data, { mergeQueue: false })
    clearLocalQueue()
    resetForcedRetry()
    expiredOffline.value = false
    receiptUncertain.value = false
    const reason = response.data.submission?.submission_reason
    const message = reason === 'time_expired' ? '考试时间已到，系统已自动交卷'
      : reason === 'teacher_forced' ? '教师已收卷' : '交卷成功'
    app.showToast(message, 'success')
  } catch (error) {
    if (isDeviceSuperseded(error)) {
      markDeviceSuperseded()
      resetForcedRetry()
      autoSubmitting.value = false
      return
    }
    // 响应未知（超时/断网）：先向服务器确认状态，再决定是否重试
    const confirmedState = await syncSession()
    const terminal = isTerminalStatus(confirmedState?.submission?.status) || completed.value
    if (terminal) {
      clearLocalQueue()
      resetForcedRetry()
      expiredOffline.value = false
      receiptUncertain.value = false
    } else if (!confirmedState) {
      // 无法确认服务器是否已收卷：保持锁定并展示回执核实页（S35），禁止盲目重发。
      receiptUncertain.value = true
      locked.value = true
      app.showToast('未收到交卷回执，已保留草稿。请联网后先核对服务器状态。', 'error')
      if (forced && secondsLeft.value === 0 && navigator.onLine && !deviceSuperseded.value && !secondaryTab.value) {
        scheduleForcedRetry()
      }
    } else {
      app.showToast(error.response?.data?.detail?.message || '交卷请求失败，请检查网络后重试', 'error')
      locked.value = false
      // 到时自动交卷：最多重试 3 次（1s/2s/4s），离线或设备被顶替时立即停止。
      if (forced && secondsLeft.value === 0 && navigator.onLine && !deviceSuperseded.value && !secondaryTab.value) {
        scheduleForcedRetry()
      }
    }
  } finally {
    autoSubmitting.value = false
  }
}

/** 倒计时到零：先向服务器确认状态，绝不依据本地旧截止直接交卷。 */
async function onTimeExpired() {
  if (expiredHandled || !active.value || completed.value || deviceSuperseded.value || secondaryTab.value) return
  expiredHandled = true
  locked.value = true
  window.clearTimeout(debounceTimer)
  const data = await syncSession()
  if (!data) {
    // 离线或无法确认：保留草稿并锁定，等待学生核实服务器状态或手动确认
    saveState.value = 'offline'
    isOffline.value = true
    expiredOffline.value = true
    dialog.value = null
    return
  }
  if (completed.value) return                       // 服务器已终态
  // 用服务器时钟判断是否真的已延时：客户端本地时间可能不准
  if (resumeIfExtended(data)) {
    app.showToast('考试时间已延长，可继续作答', 'success')
    return
  }
  if (data.submission?.status !== 'started') return
  // 服务器确认仍未结束但已到截止：由服务器自身判定收卷
  await flushPending()
  await submitExam({ forced: true })
}

/** S35 回执核实：先查询服务器状态，绝不擅自补交覆盖。 */
async function verifyReceipt() {
  if (checkingReceipt.value) return
  checkingReceipt.value = true
  try {
    const data = await syncSession()
    if (!data) {
      app.showToast('仍无法连接服务器，请稍后再试', 'error')
      return
    }
    if (completed.value) {
      clearLocalQueue()
      resetForcedRetry()
      expiredOffline.value = false
      receiptUncertain.value = false
      app.showToast('服务器已确认收到本次答卷', 'success')
      return
    }
    if (resumeIfExtended(data)) {
      receiptUncertain.value = false
      app.showToast('考试时间已延长，可继续作答', 'success')
      return
    }
    if (data.submission?.status === 'started' && secondsLeft.value > 0) {
      receiptUncertain.value = false
      expiredOffline.value = false
      locked.value = false
      app.showToast('服务器尚未收到交卷记录，请核对后重新提交', 'info')
      return
    }
    app.showToast('服务器尚未收到交卷记录，如需提交请点击“立即尝试交卷”', 'warning')
  } finally {
    checkingReceipt.value = false
  }
}

async function retrySyncNow() {
  if (retryingSync.value || !active.value || deviceSuperseded.value || secondaryTab.value) return
  retryingSync.value = true
  try {
    const data = await syncSession()
    if (!data) {
      app.showToast('仍无法连接服务器，请检查网络', 'error')
      return
    }
    if (completed.value) {
      app.showToast('服务器已确认收到本次答卷', 'success')
      return
    }
    if (resumeIfExtended(data)) {
      app.showToast('考试时间已延长，可继续作答', 'success')
    }
    if (canEdit.value) {
      const result = await flushPending()
      if (result.ok) app.showToast('答案已同步到服务器', 'success')
    }
  } finally {
    retryingSync.value = false
  }
}

/** 离线到点后的学生确认：仅在明确选择时才交卷（否则保留草稿）。 */
function confirmExpiredOffline() {
  dialog.value = null
  submitExam({ forced: true })
}

function confirmDialog() {
  if (dialog.value?.kind === 'start') return startExam()
  if (dialog.value?.kind === 'expired-offline') return confirmExpiredOffline()
  if (['submit', 'submit-incomplete'].includes(dialog.value?.kind)) return submitExam({ confirmed: true })
  if (['leave-incomplete', 'leave-unsynced'].includes(dialog.value?.kind)) {
    const target = dialog.value.target
    // 离开页面：保存失败不得无条件跳转（否则学生会以为草稿已同步）
    return flushPending().then((saved) => {
      if (!saved.ok && !saved.offline) {
        app.showToast('答案仍未保存成功，已保留在本地草稿中', 'error')
        dialog.value = null
        return
      }
      dialog.value = null
      allowLeave.value = true
      router.push(target)
    })
  }
  dialog.value = null
  if (exam.value?.student_status === 'scheduled') router.replace('/student/exams')
}

function cancelDialog() {
  if (dialog.value?.kind === 'scheduled') router.replace('/student/exams')
  if (dialog.value?.kind === 'takeover') {
    takeoverPassword.value = ''
    takeoverError.value = ''
  }
  dialog.value = null
}

/** 换机接管：再次验证密码后提升写入代次，旧设备立即失去写入权限，剩余时间不重置。 */
function openTakeover() {
  takeoverPassword.value = ''
  takeoverError.value = ''
  takeoverBusy.value = false
  sheetDrawerOpen.value = false
  dialog.value = { kind: 'takeover' }
}

async function confirmTakeover() {
  if (takeoverBusy.value) return
  if (!takeoverPassword.value.trim()) {
    takeoverError.value = '请输入当前密码'
    return
  }
  takeoverError.value = ''
  takeoverBusy.value = true
  const gen = sessionGeneration
  const password = String(takeoverPassword.value)
  try {
    let expectedGeneration = writeGeneration.value
    if (deviceSuperseded.value) {
      const latest = await examsAPI.getSession(examId)
      if (gen !== sessionGeneration) return
      const latestGen = Number(latest?.data?.submission?.write_generation)
      if (Number.isInteger(latestGen) && latestGen > 0) {
        expectedGeneration = latestGen
      }
    }
    const response = await examsAPI.takeover(examId, {
      current_password: password,
      expected_write_generation: expectedGeneration,
      device_id: tabId,
    })
    if (gen !== sessionGeneration) return
    const payload = response.data
    takeoverPassword.value = ''
    writeGeneration.value = Number(payload.submission?.write_generation || expectedGeneration)
    deviceSuperseded.value = false
    secondaryTab.value = false
    expiredOffline.value = false
    receiptUncertain.value = false
    locked.value = false
    dialog.value = null
    // 重新拉取完整会话：恢复已保存答案与剩余时间（服务端不重置剩余时间）
    await load()
    app.showToast('已在本设备接管本场考试，剩余作答时间不变', 'success')
  } catch (error) {
    if (gen !== sessionGeneration) return
    const detail = error.response?.data?.detail
    takeoverError.value = detail?.code === 'DEVICE_SUPERSEDED'
      ? '写入代次已变化（可能已在另一台设备接管），请刷新页面后重试'
      : detail?.code === 'CURRENT_PASSWORD_INVALID'
        ? '当前密码不正确'
        : (detail?.message || '换机失败，请检查网络后重试')
  } finally {
    takeoverBusy.value = false
  }
}

function questionScrollMargin() {
  if (typeof window === 'undefined' || !window.matchMedia?.('(max-width: 860px)').matches) return 12
  const topbar = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--ws-topbar-h')) || 58
  const bar = document.querySelector('.ex-mobile-bar')
  const barHeight = bar && bar.getBoundingClientRect ? bar.getBoundingClientRect().height : 0
  return Math.ceil(topbar + barHeight + 12)
}

function revealQuestion(id) {
  const el = document.getElementById(`question-${id}`)
  if (!el) return
  el.style.scrollMarginTop = `${questionScrollMargin()}px`
  el.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
}

function scrollToQuestion(id, { closeDrawer = false, flush = false } = {}) {
  currentQuestion.value = id
  if (closeDrawer) sheetDrawerOpen.value = false
  const schedule = window.requestAnimationFrame
    ? (callback) => window.requestAnimationFrame(callback)
    : (callback) => window.setTimeout(callback, 0)
  nextTick(() => {
    if (closeDrawer) schedule(() => schedule(() => revealQuestion(id)))
    else schedule(() => revealQuestion(id))
  })
  if (flush && canEdit.value && hasPendingAnswers.value && navigator.onLine) {
    window.clearTimeout(debounceTimer)
    flushPending()
  }
}

function jumpFromSubmitDialog(id) {
  dialog.value = null
  nextTick(() => scrollToQuestion(id))
}

function onBeforeUnload(event) {
  if (!active.value || deviceSuperseded.value || secondaryTab.value) return
  if (!hasUnanswered.value && !Object.keys(pending.value).length) return
  event.preventDefault()
  event.returnValue = ''
}

/** 服务器确认"仍在进行且截止已延后"→ 解除到期锁（离线到点后恢复网络也适用）。 */
function resumeIfExtended(data) {
  if (!data) return false
  const expiresMs = parseServerTimestamp(data.submission?.expires_at || data.expires_at)
  const stillRunning = data.submission?.status === 'started'
  const referenceNow = nowMs.value || Date.now()
  if (stillRunning && Number.isFinite(expiresMs) && expiresMs > referenceNow) {
    locked.value = false
    expiredHandled = false
    expiredOffline.value = false
    receiptUncertain.value = false
    if (dialog.value?.kind === 'expired-offline') dialog.value = null
    return true
  }
  return false
}

function onOffline() {
  isOffline.value = true
  if (active.value && canEdit.value && (hasPendingAnswers.value || monitorEvents.value.length)) {
    saveState.value = 'offline'
  }
}

function onOnline() {
  isOffline.value = false
  if (!active.value || deviceSuperseded.value || secondaryTab.value) return
  // 断网期间缓存的监考事件在重连时补报（client_ts 原样回传，服务端幂等去重）
  pushMonitorEvent('reconnect')
  // 先同步会话（可能已延时/已收卷）：离线到点后若教师已延时，必须解锁并恢复编辑，
  // 否则学生会一直卡在"时间已到"的锁定状态。绝不擅自补交覆盖服务器状态。
  syncSession().then((data) => {
    if (completed.value) {
      clearLocalQueue()
      resetForcedRetry()
      expiredOffline.value = false
      receiptUncertain.value = false
      return
    }
    if (resumeIfExtended(data)) {
      app.showToast('考试时间已延长，可继续作答', 'success')
    }
  }).finally(() => { if (canEdit.value) flushPending() })
}

function onConflictKeydown(event) {
  if (!isTopOverlayLayer(conflictOverlayToken)) return
  if (event.key === 'Escape') {
    // 冲突弹窗禁止静默 Esc 关闭，避免误以为已采用服务器版本。
    event.preventDefault()
    event.stopPropagation()
    return
  }
  if (event.key === 'Tab') {
    trapFocusInContainer(event, conflictPanelRef.value)
  }
}

function activateConflictOverlay() {
  if (conflictOverlayToken) return
  conflictPrevFocus = typeof document !== 'undefined' ? document.activeElement : null
  conflictOverlayToken = Symbol('exam-conflict')
  pushOverlayLayer(conflictOverlayToken)
  conflictZIndex.value = getOverlayLayerZIndex(conflictOverlayToken, 1000)
  lockBodyScroll()
  window.addEventListener('keydown', onConflictKeydown, true)
  nextTick(() => {
    const target = getFocusableElements(conflictPanelRef.value)[0] || conflictPanelRef.value
    target?.focus?.()
  })
}

function deactivateConflictOverlay({ restore = true } = {}) {
  if (!conflictOverlayToken) return
  popOverlayLayer(conflictOverlayToken)
  conflictOverlayToken = null
  unlockBodyScroll()
  window.removeEventListener('keydown', onConflictKeydown, true)
  const target = conflictPrevFocus
  conflictPrevFocus = null
  if (restore && target?.isConnected) nextTick(() => target.focus?.())
}

watch(conflictVisible, (visible) => {
  if (visible) activateConflictOverlay()
  else deactivateConflictOverlay({ restore: true })
}, { immediate: true })

const warningsShown = new Set()
watch(secondsLeft, (seconds, previous) => {
  if (!active.value || deviceSuperseded.value || secondaryTab.value) return
  const warningKey = `exam-one-minute-warning:${submission.value?.id}`
  if (seconds > 0 && seconds <= 60) {
    let shown = warningsShown.has(warningKey)
    try { shown ||= sessionStorage.getItem(warningKey) === '1' } catch { /* may be unavailable */ }
    if (shown && previous <= 60) return
    warningsShown.add(warningKey)
    try { sessionStorage.setItem(warningKey, '1') } catch { /* memory fallback */ }
    warningVisible.value = true
    window.clearTimeout(warningTimer)
    warningTimer = window.setTimeout(() => { warningVisible.value = false }, 3000)
  }
  if (seconds === 0) onTimeExpired()
}, { immediate: true })

// 切换账号时立即清空上一个账号的会话、草稿引用与口令内存。
watch(() => auth.user?.id ?? null, (nextId, prevId) => {
  if (prevId != null && nextId !== prevId) {
    sessionGeneration += 1
    stopActiveBackgroundWork()
    deactivateConflictOverlay({ restore: false })
    takeoverPassword.value = ''
    channel?.close()
    channel = null
    session.value = null
    answers.value = {}
    versions.value = {}
    pending.value = {}
    editSeq.value = {}
    conflicted.value = new Set()
    conflict.value = null
    conflictQueue.value = []
    monitorEvents.value = []
    codeRuns.value = {}
    codeRunVersions.value = {}
    lastSyncedAt.value = ''
    deviceSuperseded.value = false
    secondaryTab.value = false
    expiredOffline.value = false
    receiptUncertain.value = false
    locked.value = false
    expiredHandled = false
    if (nextId != null) load()
  }
})

function checkPendingAnswers(to, _from, next) {
  if (allowLeave.value || !active.value || deviceSuperseded.value || secondaryTab.value) { next(); return }
  if (expiredOffline.value || receiptUncertain.value) {
    if (hasPendingAnswers.value) {
      next(false)
      dialog.value = { kind: 'leave-unsynced', target: to.fullPath }
      return
    }
    next()
    return
  }
  if (hasUnanswered.value) {
    next(false)
    dialog.value = { kind: 'leave-incomplete', target: to.fullPath }
    return
  }
  if (Object.keys(pending.value).length) {
    next(false)
    dialog.value = { kind: 'leave-unsynced', target: to.fullPath }
    return
  }
  next()
}

onBeforeRouteLeave(checkPendingAnswers)
onBeforeRouteUpdate((to, from, next) => {
  if (to.path === from.path) next()
  else checkPendingAnswers(to, from, next)
})

function handleCompactChange(event) {
  isCompactViewport.value = Boolean(event?.matches ?? compactMedia?.matches)
}

function goBackToList() {
  router.push('/student/exams')
}

function reloadFromSecondaryTab() {
  channel?.close()
  channel = null
  secondaryTab.value = false
  load()
}

onMounted(() => {
  load()
  compactMedia?.addEventListener?.('change', handleCompactChange)
  fallbackTimer = window.setInterval(() => { if (active.value && canEdit.value) flushPending() }, 10_000)
  window.addEventListener('beforeunload', onBeforeUnload)
  window.addEventListener('online', onOnline)
  window.addEventListener('offline', onOffline)
  window.addEventListener('blur', onPageHidden)
  window.addEventListener('focus', onPageVisible)
  document.addEventListener('visibilitychange', onVisibilityChange)
})

onBeforeUnmount(() => {
  sessionGeneration += 1
  takeoverPassword.value = ''
  deactivateConflictOverlay({ restore: false })
  compactMedia?.removeEventListener?.('change', handleCompactChange)
  window.clearTimeout(recoveryTimer)
  window.clearTimeout(debounceTimer)
  window.clearTimeout(warningTimer)
  window.clearInterval(fallbackTimer)
  resetForcedRetry()
  window.removeEventListener('beforeunload', onBeforeUnload)
  window.removeEventListener('online', onOnline)
  window.removeEventListener('offline', onOffline)
  window.removeEventListener('blur', onPageHidden)
  window.removeEventListener('focus', onPageVisible)
  document.removeEventListener('visibilitychange', onVisibilityChange)
  channel?.close()
})
</script>

<template>
  <AppLayout content-mode="workspace" mobile-title="考试">
    <div v-if="loading && !exam" class="loading-card" role="status" aria-label="正在加载考试">
      <div class="ex-skel-title"></div>
      <div class="ex-skel-line"></div>
      <div class="ex-skel-line is-short"></div>
    </div>

    <ExamStatusScreen
      v-else-if="!exam && loadFailed"
      mode="error"
      :error-message="loadError"
      @back="goBackToList"
      @retry="load()"
    />

    <section
      v-else-if="exam"
      class="ws-page exam-page"
      :class="{
        'exam-active': active && !showReadOnlyScreen,
        'is-review': completed && visibility.questions,
      }"
    >
      <!-- 1. S34 Post-exam review (questions authorized) -->
      <ExamReviewView
        v-if="completed && visibility.questions"
        :exam="exam"
        :submission="submission"
        :questions="questions"
        :saved-answer-map="savedAnswerMap"
        :visibility="visibility"
        :score-visible="scoreVisible"
        :result-title="resultTitle"
        :result-message="resultMessage"
        :context-meta="contextMeta"
        :true-false-options="TRUE_FALSE_OPTIONS"
        @back="goBackToList"
      />

      <!-- 2. S33 Post-submit unpublished / pending review -->
      <ExamStatusScreen
        v-else-if="completed"
        mode="completed"
        :exam="exam"
        :submission="submission"
        :visibility="visibility"
        :score-visible="scoreVisible"
        :result-title="resultTitle"
        :result-message="resultMessage"
        :context-meta="contextMeta"
        @back="goBackToList"
      />

      <!-- 3. S53 Another device took over (editable inputs removed immediately) -->
      <ExamStatusScreen
        v-else-if="active && deviceSuperseded"
        mode="superseded"
        :exam="exam"
        :context-meta="contextMeta"
        :last-synced-at="lastSyncedAt"
        @back="goBackToList"
        @takeover="openTakeover"
      />

      <!-- 4. S35b Same-browser secondary tab (editable inputs removed immediately) -->
      <ExamStatusScreen
        v-else-if="active && secondaryTab"
        mode="secondary-tab"
        :exam="exam"
        :context-meta="contextMeta"
        :last-synced-at="lastSyncedAt"
        @back="goBackToList"
        @retry="reloadFromSecondaryTab"
      />

      <!-- 5. S35a Expired offline / submit timeout awaiting receipt -->
      <ExamStatusScreen
        v-else-if="active && (expiredOffline || receiptUncertain)"
        mode="receipt-uncertain"
        :exam="exam"
        :context-meta="contextMeta"
        :last-synced-at="lastSyncedAt"
        :pending-labels="pendingQuestionLabels"
        :local-backup-unavailable="localBackupUnavailable"
        :expired-offline="expiredOffline"
        :checking-receipt="checkingReceipt"
        :auto-submitting="autoSubmitting"
        @verify-receipt="verifyReceipt"
        @manual-submit="confirmExpiredOffline"
        @back="goBackToList"
      />

      <!-- 6. S26 Pre-exam instruction page (timer not started, questions not fetched) -->
      <section v-else-if="!active && exam.student_status === 'ready'" class="ex-pre-page">
        <header class="ex-pre-head">
          <h1 class="ws-page-title">{{ exam.title }}</h1>
          <div class="ws-page-sub ex-pre-sub">
            <button type="button" class="ws-link back-link" aria-label="返回考试中心" @click="goBackToList">
              <AppIcon name="back" :size="15" aria-hidden="true" />
              考试中心
            </button>
            <span v-if="contextMeta">{{ contextMeta }}</span>
            <span v-if="headerSubMode" class="ws-muted">{{ headerSubMode }}</span>
          </div>
        </header>

        <section class="start-panel ex-pre-body">
          <h2 class="ws-section-title">准备开始考试</h2>
          <dl class="ex-pre-kv">
            <div v-if="exam.start_at">
              <dt>开放时间</dt>
              <dd class="ws-mono" :title="formatBeijingFull(exam.start_at)">
                {{ formatBeijingDisplay(exam.start_at, { serverNow: serverNowRef, includeYear: false }) }}
              </dd>
            </div>
            <div v-if="exam.end_at">
              <dt>{{ timingMode === 'per_student' ? '最晚可开考' : '统一收卷时间' }}</dt>
              <dd class="ws-mono" :title="formatBeijingFull(exam.end_at)">
                {{ formatBeijingDisplay(exam.end_at, { serverNow: serverNowRef, includeYear: false }) }}
              </dd>
            </div>
            <div>
              <dt>{{ timingMode === 'per_student' ? '个人作答时长' : '个人最长作答时间' }}</dt>
              <dd>{{ exam.duration_minutes }} 分钟</dd>
            </div>
            <div>
              <dt>试卷满分</dt>
              <dd>{{ exam.max_score ?? '—' }} 分</dd>
            </div>
            <div v-if="exam.shuffle_questions || exam.shuffle_options">
              <dt>试卷展示</dt>
              <dd>{{ [exam.shuffle_questions ? '题目乱序' : '', exam.shuffle_options ? '选项乱序' : ''].filter(Boolean).join(' · ') }}</dd>
            </div>
          </dl>

          <div class="ws-alert is-warning ex-pre-warning">
            <p class="ex-pre-note">
              <template v-if="lateEntryCutoff">{{ lateEntryCutoff }} 后入场，实际答题时间将不足 {{ exam.duration_minutes }} 分钟。</template>
              {{ startNote }}
            </p>
          </div>

          <div v-if="startUncertain" class="ws-alert is-danger ex-pre-uncertain" role="alert">
            <span>{{ startError }}</span>
            <button type="button" class="ws-btn ws-btn-sm" :disabled="loading" data-testid="check-start-status" @click="load({ preserveOnError: true })">
              {{ loading ? '查询中…' : '查询服务器状态' }}
            </button>
          </div>

          <div class="ex-pre-privacy">
            <h3>考试秩序与隐私</h3>
            <p>本场考试记录切屏次数、离开时长与换机事件。设备标识（IP / 浏览器标识）仅保存不可逆摘要，记录供教师了解考试过程，不自动认定作弊，也不自动扣分。</p>
          </div>

          <footer class="ex-pre-foot">
            <span class="ws-muted">进入此页尚未开始计时。</span>
            <button
              type="button"
              class="ws-btn ws-btn-primary start-button"
              :disabled="startBusy || startUncertain"
              @click="dialog = { kind: 'start' }"
            >
              <span>确认并开始考试</span>
              <AppIcon name="arrow-right" :size="15" aria-hidden="true" />
            </button>
          </footer>
        </section>
      </section>

      <!-- 7. Missed exam -->
      <ExamStatusScreen
        v-else-if="!active && exam.student_status === 'missed'"
        mode="missed"
        :exam="exam"
        :context-meta="contextMeta"
        @back="goBackToList"
      />

      <!-- 8. Scheduled / not yet open -->
      <section v-else-if="!active" class="ex-pre-page">
        <header class="ex-pre-head">
          <h1 class="ws-page-title">{{ exam.title }}</h1>
          <div class="ws-page-sub ex-pre-sub">
            <button type="button" class="ws-link back-link" aria-label="返回考试中心" @click="goBackToList">
              <AppIcon name="back" :size="15" aria-hidden="true" />
              考试中心
            </button>
          </div>
        </header>
        <div class="ex-pre-body">
          <h2 class="ws-section-title">考试尚未开始</h2>
          <p class="ws-alert is-info">
            本场考试将于 {{ formatBeijingFull(exam.start_at) }} 开放，系统以服务器时间为准。
          </p>
        </div>
      </section>

      <!-- 9. Active exam workspace (S27, S29, S30, S58, S61) -->
      <template v-else-if="active">
        <header class="exam-heading">
          <div class="ex-heading-copy">
            <h1 class="ws-page-title">{{ exam.title }}</h1>
            <p class="ws-page-sub ex-rule-meta">
              <template v-for="(item, idx) in examRuleMeta" :key="item">
                <span v-if="idx > 0" class="ex-sep" aria-hidden="true">/</span>
                <span>{{ item }}</span>
              </template>
            </p>
          </div>
          <button type="button" class="ws-link back-link" aria-label="返回考试中心" @click="goBackToList">
            <AppIcon name="back" :size="15" aria-hidden="true" />
            考试中心
          </button>
        </header>

        <!-- Compact editorial notice keeping integrity & observation copy visible -->
        <section class="integrity-note" aria-label="考试秩序与隐私告知">
          <strong>{{ timingMode === 'per_student' ? '进入后完整时长' : '统一时间交卷' }}</strong>
          <span class="ex-note-copy">
            {{ timingNote }} 监考记录说明：记录切屏次数、离开时长、换机事件与设备标识摘要（IP / 浏览器标识仅保存不可逆摘要），不会自动认定作弊，也不会自动扣分。
          </span>
        </section>

        <!-- S58 mobile sticky bar (only rendered on <=860px to avoid duplicate controls) -->
        <div v-if="isCompactViewport" class="ex-mobile-bar">
          <div class="ex-mobile-bar-left">
            <strong class="ex-mobile-title">{{ exam.title }}</strong>
            <span class="ex-mobile-count">已答 {{ answeredCount }} / {{ questions.length }} 题</span>
          </div>
          <div class="ex-mobile-bar-right">
            <span class="ws-mono ex-mobile-timer" :class="{ urgent: secondsLeft != null && secondsLeft <= 60 }">
              {{ timeDisplay }}
            </span>
            <button type="button" class="ws-link ex-mobile-sheet-btn" @click="sheetDrawerOpen = true">
              答题卡
              <AppIcon name="chevron-down" :size="15" aria-hidden="true" />
            </button>
          </div>
        </div>

        <p v-if="localBackupUnavailable" class="ws-alert is-danger minute-warning ex-backup-alert" role="status">
          本机无法备份未同步的答案，请联网保存后再关闭页面。
        </p>

        <div v-if="warningVisible" class="minute-warning ex-minute-toast" role="alert">
          <strong>考试即将结束</strong>
          <span>剩余不足 1 分钟，请尽快完成并检查答案。</span>
        </div>

        <section v-if="session?.takeover_required" class="ws-alert is-danger integrity-banner ex-inline-banner" role="alert">
          <div class="ex-banner-copy">
            <strong>本设备需要重新验证</strong>
            <span>此浏览器没有本场考试的写入凭证。已保存答案和剩余时间会保留，验证当前密码后可在本设备继续。</span>
          </div>
          <button type="button" class="ws-btn ws-btn-sm" @click="openTakeover">验证密码并接管</button>
        </section>

        <section
          v-if="showOfflineSyncPanel && !localBackupUnavailable"
          class="ws-alert ex-offline-banner"
          :class="saveState === 'error' ? 'is-danger' : 'is-warning'"
          role="status"
        >
          <template v-if="isOffline || saveState === 'offline'">
            网络连接已中断。
            <template v-if="pendingQuestionLabels.length">{{ pendingQuestionLabels.join('、') }}已暂存在本机（仅本地暂存），尚未同步到服务器。请不要关闭页面。</template>
            <template v-else>当前没有待同步的答案，请保持页面等待网络恢复。</template>
          </template>
          <template v-else-if="conflicted.size > 0">
            有 {{ conflicted.size }} 道题存在答案版本冲突，请先核对后继续。
          </template>
          <template v-else>
            部分答案保存失败。
            <template v-if="pendingQuestionLabels.length">{{ pendingQuestionLabels.join('、') }}仍仅本地暂存，尚未同步到服务器。</template>
          </template>
        </section>

        <div class="workspace">
          <section class="questions-column" aria-label="试题作答区">
            <article
              v-for="(question, index) in questions"
              :id="`question-${question.id}`"
              :key="question.id"
              class="question-card"
              :class="[`is-${question.question_type}`, { 'is-current': currentQuestion === question.id }]"
              @focusin="currentQuestion = question.id"
            >
              <header class="ex-q-head">
                <div class="ex-q-head-left">
                  <span class="question-index">{{ String(index + 1).padStart(2, '0') }}</span>
                  <span class="type-chip">{{ typeLabel(question.question_type) }}</span>
                  <span class="ex-q-points">{{ question.points ?? '—' }} 分</span>
                </div>
                <span v-if="questionSyncTag(question.id)" class="ws-badge" :class="questionSyncTag(question.id).tone === 'is-danger' ? 'is-danger' : 'is-warning'">
                  {{ questionSyncTag(question.id).text }}
                </span>
              </header>

              <ExamCodeQuestion
                v-if="question.question_type === 'code'"
                :question="question"
                :index="index"
                :code="answers[question.id] || ''"
                :can-edit="canEdit"
                :running="Boolean(codeRuns[question.id]?.running)"
                :run-result="codeRuns[question.id]?.result || null"
                :run-status-label="runStatusLabel(codeRuns[question.id]?.result?.status)"
                :is-pending="Object.hasOwn(pending, question.id)"
                :has-run-current="Object.hasOwn(codeRunVersions, question.id) && codeRunVersions[question.id] === (versions[question.id] || 0)"
                :environment-name="question.environment_name || exam.environment_name || ''"
                :saving="saveState === 'saving'"
                @update:code="stageAnswer(question.id, $event)"
                @blur="flushPending"
                @run="runCode(question)"
                @save="saveCodeQuestion(question)"
              />

              <template v-else>
                <div v-if="question.question_type === 'fill_blank'" class="fill-prompt">
                  <template v-for="(segment, segmentIndex) in promptSegments(question)" :key="`${segment.type}-${segmentIndex}`">
                    <span v-if="segment.type === 'text'">{{ segment.text }}</span>
                    <input
                      v-else
                      class="ex-blank-input"
                      :value="answers[question.id]?.[segment.id] || ''"
                      :disabled="!canEdit"
                      :aria-label="`填空 ${segment.id}`"
                      autocomplete="off"
                      @input="stageBlank(question.id, segment.id, $event.target.value)"
                      @blur="flushPending"
                    />
                  </template>
                </div>
                <ExamPromptContent v-else :prompt="question.prompt" />

                <div v-if="question.question_type === 'single_choice'" class="options">
                  <label
                    v-for="(option, key) in question.options"
                    :key="key"
                    :class="{ selected: (answers[question.id] || []).includes(key), 'is-disabled': !canEdit }"
                  >
                    <input
                      type="radio"
                      :name="`q-${question.id}`"
                      :disabled="!canEdit"
                      :checked="(answers[question.id] || []).includes(key)"
                      @change="stageAnswer(question.id, [key])"
                    />
                    <b>{{ key }}</b>
                    <span>{{ option }}</span>
                  </label>
                </div>

                <div v-else-if="question.question_type === 'multi_choice'" class="options">
                  <label
                    v-for="(option, key) in question.options"
                    :key="key"
                    :class="{ selected: (answers[question.id] || []).includes(key), 'is-disabled': !canEdit }"
                  >
                    <input
                      type="checkbox"
                      :disabled="!canEdit"
                      :checked="(answers[question.id] || []).includes(key)"
                      @change="stageAnswer(question.id, (answers[question.id] || []).includes(key) ? answers[question.id].filter(item => item !== key) : [...(answers[question.id] || []), key])"
                    />
                    <b>{{ key }}</b>
                    <span>{{ option }}</span>
                  </label>
                </div>

                <div v-else-if="question.question_type === 'true_false'" class="options" aria-label="判断题选项">
                  <label
                    v-for="option in TRUE_FALSE_OPTIONS"
                    :key="option.key"
                    :class="{ selected: (answers[question.id] || []).includes(option.key), 'is-disabled': !canEdit }"
                  >
                    <input
                      type="radio"
                      :name="`q-${question.id}`"
                      :disabled="!canEdit"
                      :checked="(answers[question.id] || []).includes(option.key)"
                      @change="stageAnswer(question.id, [option.key])"
                    />
                    <b>{{ option.key }}</b>
                    <span>{{ option.label }}</span>
                  </label>
                </div>
              </template>

              <footer v-if="!isCompactViewport || ['single_choice', 'multi_choice', 'true_false'].includes(question.question_type)" class="ex-q-foot">
                <div class="ex-q-nav-btns">
                  <button
                    v-if="!isCompactViewport && index > 0"
                    type="button"
                    class="ws-btn"
                    @click="scrollToQuestion(questions[index - 1].id, { flush: true })"
                  >
                    上一题
                  </button>
                  <button
                    v-if="!isCompactViewport && index < questions.length - 1"
                    type="button"
                    class="ws-btn"
                    @click="scrollToQuestion(questions[index + 1].id, { flush: true })"
                  >
                    下一题
                  </button>
                </div>
                <button
                  v-if="['single_choice', 'multi_choice', 'true_false'].includes(question.question_type) && canEdit && hasChoiceValue(question)"
                  type="button"
                  class="ws-link ex-clear-choice"
                  @click="clearQuestionChoice(question)"
                >
                  清除本题选择
                </button>
              </footer>
            </article>

            <div v-if="isCompactViewport" class="ex-mobile-sync" aria-live="polite" aria-atomic="true">
              <AppIcon
                :name="saveState === 'saved' ? 'check' : saveTone === 'danger' ? 'warning' : 'clock'"
                :size="15"
                :class="`is-${saveTone}`"
                aria-hidden="true"
              />
              <span>{{ mobileSyncLabel }}</span>
              <button
                v-if="showOfflineSyncPanel"
                type="button"
                class="ws-link"
                :disabled="retryingSync"
                @click="retrySyncNow"
              >
                {{ retryingSync ? '同步中…' : '重试同步' }}
              </button>
            </div>
          </section>

          <aside class="exam-sidebar" aria-label="考试计时与答题卡">
            <!-- 倒计时刻意不加 aria-live，避免读屏软件逐秒播报。 -->
            <div class="timer" :class="{ urgent: secondsLeft != null && secondsLeft <= 60 }">
              <span class="ex-timer-label">剩余时间</span>
              <strong class="ws-mono ex-timer-val">{{ timeDisplay }}</strong>
              <small class="ex-timer-note">
                {{ isOffline || saveState === 'offline' ? '正在尝试重新连接…' : '按服务器时间计时' }}
              </small>
            </div>

            <div v-if="showOfflineSyncPanel && syncStatusRows.length" class="ex-sync-panel">
              <h2 class="ex-side-heading">保存状态</h2>
              <ul class="ex-sync-list">
                <li v-for="row in syncStatusRows" :key="row.id">
                  <span>{{ row.label }}</span>
                  <span :class="`is-${row.tone}`">{{ row.status }}</span>
                </li>
              </ul>
            </div>

            <div class="ex-sheet-head">
              <h2 class="ex-side-heading">答题卡</h2>
              <span class="ws-muted ex-sheet-count">已答 {{ answeredCount }} / {{ questions.length }} 题</span>
            </div>

            <nav class="question-nav" aria-label="题目导航">
              <button
                v-for="(question, index) in questions"
                :key="question.id"
                type="button"
                :class="{
                  answered: isAnswered(question, answers[question.id]),
                  current: currentQuestion === question.id,
                  'is-pending': Object.hasOwn(pending, question.id),
                  'is-conflicted': conflicted.has(question.id),
                }"
                :aria-label="`第 ${index + 1} 题，${isAnswered(question, answers[question.id]) ? '已作答' : '未作答'}`"
                :aria-current="currentQuestion === question.id ? 'true' : undefined"
                @click="scrollToQuestion(question.id, { flush: true })"
              >
                {{ index + 1 }}
              </button>
            </nav>

            <div class="save-row" aria-live="polite" aria-atomic="true">
              <span class="save-dot" :class="saveTone" aria-hidden="true"></span>
              <strong class="ex-save-text">{{ saveLabel }}</strong>
              <span v-if="saveState === 'saved' && lastSyncedClock" class="ws-mono ex-sync-time">{{ lastSyncedClock }}</span>
            </div>

            <div class="ex-side-actions">
              <button
                v-if="showOfflineSyncPanel"
                type="button"
                class="ws-btn ws-btn-primary ex-full-btn"
                :disabled="retryingSync"
                @click="retrySyncNow"
              >
                {{ retryingSync ? '同步中…' : '重试同步' }}
              </button>
              <button
                type="button"
                class="ws-btn submit-button ex-full-btn"
                :class="showOfflineSyncPanel ? 'is-muted-submit' : 'ws-btn-primary'"
                :disabled="autoSubmitting || secondaryTab || !canWrite"
                @click="submitExam()"
              >
                {{ autoSubmitting ? '正在交卷…' : '提交试卷' }}
              </button>
              <small v-if="isOffline || saveState === 'offline'" class="ex-submit-hint">
                离线期间暂不能主动交卷，考试仍在计时。
              </small>
            </div>

            <div class="ex-side-links">
              <button type="button" class="ws-link" @click="proctorInfoOpen = true">监考记录说明</button>
              <button v-if="canWrite && !deviceSuperseded" type="button" class="ws-link" @click="openTakeover">换台设备继续</button>
            </div>
          </aside>
        </div>

        <!-- S58 mobile fixed bottom bar -->
        <div v-if="isCompactViewport" class="ex-mobile-foot">
          <div class="ex-mobile-foot-nav">
            <button
              type="button"
              class="ws-btn"
              :disabled="currentQuestionIndex <= 0"
              @click="scrollToQuestion(questions[currentQuestionIndex - 1].id, { flush: true })"
            >
              上一题
            </button>
            <button
              v-if="currentQuestionIndex < questions.length - 1"
              type="button"
              class="ws-btn"
              @click="scrollToQuestion(questions[currentQuestionIndex + 1].id, { flush: true })"
            >
              下一题
            </button>
          </div>
          <button
            type="button"
            class="ws-btn ws-btn-primary ex-mobile-submit"
            :disabled="autoSubmitting || secondaryTab || !canWrite"
            @click="submitExam()"
          >
            {{ autoSubmitting ? '正在交卷…' : '提交试卷' }}
          </button>
        </div>
      </template>
    </section>

    <!-- S58 Mobile Answer Sheet Drawer -->
    <WsDrawer
      v-model="sheetDrawerOpen"
      title="答题卡"
      :subtitle="`已答 ${answeredCount} / ${questions.length} 题，未答 ${unansweredCount} 题`"
      :width="360"
    >
      <div class="ex-drawer-legend">
        <span><i class="is-answered"></i>已答</span>
        <span><i class="is-unanswered"></i>未答</span>
        <span><i class="is-current"></i>当前题</span>
      </div>
      <nav class="ex-drawer-grid" aria-label="移动端题目导航">
        <button
          v-for="(question, index) in questions"
          :key="question.id"
          type="button"
          class="ex-sheet-btn"
          :class="{
            answered: isAnswered(question, answers[question.id]),
            'is-unanswered': !isAnswered(question, answers[question.id]),
            current: currentQuestion === question.id,
          }"
          @click="scrollToQuestion(question.id, { closeDrawer: true, flush: true })"
        >
          {{ index + 1 }}
        </button>
      </nav>
      <div v-if="unansweredItems.length" class="ex-drawer-unanswered">
        <strong>未答题号：</strong>
        <span>{{ unansweredItems.map(item => `第 ${item.number} 题`).join('、') }}</span>
      </div>
      <div class="ex-drawer-links">
        <button type="button" class="ws-link" @click="sheetDrawerOpen = false; proctorInfoOpen = true">监考记录说明</button>
        <button v-if="canWrite && !deviceSuperseded" type="button" class="ws-link" @click="openTakeover">换台设备继续</button>
      </div>
      <template #footer>
        <button type="button" class="ws-btn" @click="sheetDrawerOpen = false">继续作答</button>
        <button
          type="button"
          class="ws-btn ws-btn-primary"
          :disabled="autoSubmitting || secondaryTab || !canWrite"
          @click="submitExam()"
        >
          提交试卷
        </button>
      </template>
    </WsDrawer>

    <!-- S32 Draft Conflict Overlay (non-dismissing so clicking backdrop / Esc never drops local draft) -->
    <div
      v-if="conflictVisible"
      class="ws-overlay-root ws-dialog-backdrop conflict-backdrop"
      data-role="student"
      :style="{ zIndex: conflictZIndex }"
      @mousedown.self.prevent
      @click.self.prevent
    >
      <section
        ref="conflictPanelRef"
        class="ws-dialog is-form conflict-panel"
        role="dialog"
        aria-modal="true"
        :aria-labelledby="conflictTitleId"
        tabindex="-1"
      >
        <header class="ws-dialog-head">
          <h2 :id="conflictTitleId">{{ conflictDialogTitle }}</h2>
          <span v-if="conflictQueue.length > 1" class="ws-badge is-warning">
            共 {{ conflictQueue.length }} 题待核对
          </span>
        </header>
        <div class="ws-dialog-body">
          <p class="ex-conflict-intro">本地草稿与服务器已保存的答案不同。请选择要保留的版本，系统不会自动覆盖。</p>
          <p v-if="conflict.prompt" class="conflict-prompt">{{ conflict.prompt }}</p>
          <div class="conflict-grid">
            <div class="conflict-side">
              <div class="ex-conflict-side-head">
                <strong>本地草稿</strong>
                <span class="ws-muted">本机待同步</span>
              </div>
              <pre class="conflict-value" data-testid="conflict-local">{{ displayAnswer('local') }}</pre>
              <span v-if="conflictOptionHint('local')" class="ex-conflict-hint">{{ conflictOptionHint('local') }}</span>
              <button
                v-if="conflict.ready"
                type="button"
                class="ws-btn ws-btn-primary"
                data-testid="conflict-use-local"
                @click="resolveConflict('local')"
              >
                使用本地答案
              </button>
            </div>
            <div class="conflict-side">
              <div class="ex-conflict-side-head">
                <strong>服务器当前答案</strong>
                <span class="ws-muted">已保存版本</span>
              </div>
              <template v-if="conflict.ready">
                <pre class="conflict-value" data-testid="conflict-server">{{ displayAnswer('server') }}</pre>
                <span v-if="conflictOptionHint('server')" class="ex-conflict-hint">{{ conflictOptionHint('server') }}</span>
                <button
                  type="button"
                  class="ws-btn"
                  data-testid="conflict-use-server"
                  @click="resolveConflict('server')"
                >
                  采用服务器答案
                </button>
              </template>
              <p v-else-if="conflict.loading" class="ws-muted" role="status">正在读取服务器答案…</p>
              <template v-else>
                <p class="ws-error" role="alert">暂时无法核对服务器答案，本地草稿已保留。</p>
                <button type="button" class="ws-btn" data-testid="conflict-retry" @click="readConflict(conflict)">
                  重新读取
                </button>
              </template>
            </div>
          </div>
          <p class="ws-alert is-info ex-conflict-note">
            选择后只处理第 {{ conflictQuestionNumber }} 题，不会清除其他待确认答案；考试仍在计时。
          </p>
        </div>
      </section>
    </div>

    <!-- S31 Device Takeover Dialog -->
    <WsDialog
      :model-value="dialog?.kind === 'takeover'"
      title="在这台设备继续考试？"
      size="confirm"
      :busy="takeoverBusy"
      :close-on-backdrop="false"
      @update:model-value="val => { if (!val) cancelDialog() }"
    >
      <p class="ex-dialog-lead">
        服务器会保留已同步的答案和剩余时间。接管成功后，原设备立即失去答题写入权限；<strong>剩余作答时间不会重置</strong>。请输入当前账号密码完成验证。
      </p>
      <div class="ws-field ex-takeover-field">
        <label for="exam-takeover-password">当前账号密码</label>
        <input
          id="exam-takeover-password"
          v-model="takeoverPassword"
          type="password"
          class="ws-input"
          autocomplete="current-password"
          placeholder="输入当前密码验证身份"
          data-testid="takeover-password"
          :aria-invalid="Boolean(takeoverError) || undefined"
          @keyup.enter="confirmTakeover"
        />
        <p v-if="takeoverError" class="ws-error" role="alert">{{ takeoverError }}</p>
      </div>
      <p class="ws-alert is-warning ex-dialog-note">
        另一设备上尚未同步的修改可能无法带到这里。
      </p>
      <template #footer>
        <div class="confirm-actions">
          <button type="button" class="ws-btn btn-ghost" data-cancel :disabled="takeoverBusy" @click="cancelDialog">
            取消
          </button>
          <button
            type="button"
            class="ws-btn ws-btn-primary btn-primary"
            :disabled="takeoverBusy"
            data-testid="takeover-confirm"
            @click="confirmTakeover"
          >
            {{ takeoverBusy ? '处理中…' : '验证并接管' }}
          </button>
        </div>
      </template>
    </WsDialog>

    <!-- S55 Start Exam Confirmation Dialog -->
    <WsDialog
      :model-value="dialog?.kind === 'start'"
      title="确认开始考试？"
      size="confirm"
      :busy="startBusy"
      :close-on-backdrop="!startBusy"
      @update:model-value="val => { if (!val) cancelDialog() }"
    >
      <p v-if="exam" class="ex-dialog-lead">{{ exam.title }}</p>
      <dl v-if="exam" class="ex-dialog-kv">
        <div>
          <dt>个人时长</dt>
          <dd>{{ timingMode === 'per_student' ? `完整 ${exam.duration_minutes} 分钟` : `最多 ${exam.duration_minutes} 分钟` }}</dd>
        </div>
        <div v-if="exam.end_at">
          <dt>{{ timingMode === 'per_student' ? '最晚可开考' : '统一收卷时间' }}</dt>
          <dd class="ws-mono">{{ formatBeijingDisplay(exam.end_at, { serverNow: serverNowRef }) }}</dd>
        </div>
        <div>
          <dt>试卷满分</dt>
          <dd>{{ exam.max_score ?? '—' }} 分</dd>
        </div>
      </dl>
      <p class="ws-alert is-warning ex-dialog-note">{{ startNote }}</p>
      <template #footer>
        <div class="confirm-actions">
          <button type="button" class="ws-btn btn-ghost" data-cancel :disabled="startBusy" @click="cancelDialog">
            暂不开始
          </button>
          <button type="button" class="ws-btn ws-btn-primary btn-primary" :disabled="startBusy" @click="confirmDialog">
            {{ startBusy ? '正在开考…' : '开始计时' }}
          </button>
        </div>
      </template>
    </WsDialog>

    <!-- S28 Submit Confirmation Dialog (danger: safe cancel focus & unintended Enter blocked) -->
    <WsDialog
      :model-value="dialog?.kind === 'submit' || dialog?.kind === 'submit-incomplete'"
      :title="dialog?.kind === 'submit-incomplete' ? `还有 ${unansweredCount} 道题未作答` : '确认提交试卷'"
      size="confirm"
      :danger="true"
      :busy="autoSubmitting"
      :close-on-backdrop="false"
      @update:model-value="val => { if (!val) cancelDialog() }"
    >
      <p v-if="exam" class="ex-dialog-lead">{{ exam.title }}</p>
      <dl class="ex-dialog-kv">
        <div>
          <dt>已作答</dt>
          <dd class="ws-mono">{{ answeredCount }} / {{ questions.length }} 题</dd>
        </div>
        <div v-if="unansweredItems.length">
          <dt>未作答</dt>
          <dd class="ex-unanswered-jumps">
            <button
              v-for="item in unansweredItems"
              :key="item.id"
              type="button"
              class="ws-link ex-jump-q"
              :data-testid="`jump-unanswered-${item.id}`"
              @click="jumpFromSubmitDialog(item.id)"
            >
              第 {{ item.number }} 题
            </button>
          </dd>
        </div>
      </dl>
      <p class="ws-alert is-warning ex-dialog-note">
        <template v-if="dialog?.kind === 'submit-incomplete'">
          当前尚有未完成的题目，确定交卷吗。交卷前会先同步答案，确认交卷后不能再修改本次试卷。
        </template>
        <template v-else>
          系统会先保存最新答案。交卷完成后将无法继续修改。
        </template>
      </p>
      <template #footer>
        <div class="confirm-actions">
          <button
            type="button"
            class="ws-btn btn-ghost"
            data-cancel
            :disabled="autoSubmitting"
            @click="cancelDialog"
          >
            取消
          </button>
          <button
            type="button"
            class="ws-btn ws-btn-danger btn-danger-solid"
            :disabled="autoSubmitting"
            data-testid="confirm-submit-exam"
            @click="confirmDialog"
          >
            {{ autoSubmitting ? '正在交卷…' : dialog?.kind === 'submit-incomplete' ? '确定' : '确认交卷' }}
          </button>
        </div>
      </template>
    </WsDialog>

    <!-- Scheduled / Leave Confirmation Dialog -->
    <WsDialog
      :model-value="['scheduled', 'leave-incomplete', 'leave-unsynced'].includes(dialog?.kind)"
      :title="dialog?.kind === 'scheduled' ? '考试尚未开始' : '确认退出考试'"
      size="confirm"
      @update:model-value="val => { if (!val) cancelDialog() }"
    >
      <p class="ex-dialog-text">
        <template v-if="dialog?.kind === 'scheduled'">
          本场考试将于 {{ formatBeijingFull(exam?.start_at) }} 开放，系统以服务器时间为准。
        </template>
        <template v-else-if="dialog?.kind === 'leave-incomplete'">
          当前尚有未完成的题目，退出将暂存题目
        </template>
        <template v-else>
          仍有答案尚未同步，确定保存并退出吗？
        </template>
      </p>
      <template #footer>
        <div class="confirm-actions">
          <button type="button" class="ws-btn btn-ghost" data-cancel @click="cancelDialog">
            {{ dialog?.kind === 'scheduled' ? '关闭' : '取消' }}
          </button>
          <button type="button" class="ws-btn ws-btn-primary btn-primary" @click="confirmDialog">
            {{ dialog?.kind === 'scheduled' ? '返回考试中心' : dialog?.kind === 'leave-incomplete' ? '确定' : '保存并离开' }}
          </button>
        </div>
      </template>
    </WsDialog>

    <!-- Proctor & Privacy Details Dialog -->
    <WsDialog v-model="proctorInfoOpen" title="监考记录说明" size="confirm">
      <p class="ex-dialog-text">
        为帮助教师了解考试过程，系统会在答题期间记录以下客观事件：离开当前页面（切屏）次数与时长、网络断开后重连时间，以及换台设备接管记录。
      </p>
      <p class="ex-dialog-text" style="margin-top: 10px">
        IP 地址与浏览器标识仅在服务端保存不可逆摘要，不会保存明文设备指纹或账号口令。所有记录仅供教师参考，<strong>不会自动认定作弊，也不会自动扣分</strong>。
      </p>
      <template #footer>
        <button type="button" class="ws-btn ws-btn-primary" data-cancel @click="proctorInfoOpen = false">我知道了</button>
      </template>
    </WsDialog>
  </AppLayout>
</template>

<style scoped>
.loading-card {
  width: min(860px, 100%);
  margin: 0 auto;
  padding: 28px 0;
  display: grid;
  gap: 14px;
}

.ex-skel-title {
  height: 28px;
  width: 280px;
  border-radius: var(--ws-radius, 4px);
  background: #eceee9;
}

.ex-skel-line {
  height: 15px;
  width: 72%;
  border-radius: var(--ws-radius, 4px);
  background: #eceee9;
}

.ex-skel-line.is-short {
  width: 44%;
}

.exam-page {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

/* ── S26 Pre-exam instruction ─────────────────────────────────────────── */
.ex-pre-page {
  width: min(860px, 100%);
  margin: 0 auto;
}

.ex-pre-head {
  padding-bottom: 16px;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
}

.ex-pre-sub {
  margin-top: 10px;
  gap: 8px 16px;
}

.ex-pre-body {
  padding-top: 22px;
  display: grid;
  gap: 18px;
}

.ex-pre-kv {
  margin: 0;
}

.ex-pre-kv > div {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  gap: 20px;
  min-height: 46px;
  padding: 12px 0;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
  font-size: 14px;
}

.ex-pre-kv dt {
  color: var(--ws-ink, #222a29);
  font-weight: 500;
}

.ex-pre-kv dd {
  margin: 0;
  color: var(--ws-muted, #596862);
  text-align: right;
}

.ex-pre-warning .ex-pre-note {
  margin: 0;
}

.ex-pre-uncertain {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.ex-pre-privacy {
  padding-bottom: 18px;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
}

.ex-pre-privacy h3 {
  margin: 0 0 6px;
  font-size: 14px;
  font-weight: 600;
  color: var(--ws-ink, #222a29);
}

.ex-pre-privacy p {
  margin: 0;
  font-size: 13px;
  line-height: 1.7;
  color: var(--ws-muted, #596862);
}

.ex-pre-foot {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  font-size: 13px;
}

/* ── S27 / S61 Active exam header ─────────────────────────────────────── */
.exam-heading {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 20px;
  padding-bottom: 14px;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
}

.ex-heading-copy {
  min-width: 0;
}

.ex-rule-meta {
  margin-top: 6px;
  font-size: 13px;
  gap: 6px 10px;
}

.ex-sep {
  color: var(--ws-border-strong, #cfd5cf);
}

.exam-heading .back-link {
  flex-shrink: 0;
  margin-top: 6px;
  font-size: 13px;
}

.integrity-note {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 4px 10px;
  padding: 8px 0;
  border-bottom: 1px solid var(--ws-border-soft, #eef0ec);
  font-size: 12px;
  line-height: 1.5;
  color: var(--ws-muted, #596862);
}

.integrity-note strong {
  color: var(--ws-ink, #222a29);
  font-weight: 600;
  white-space: nowrap;
}

.ex-note-copy {
  min-width: 0;
  flex: 1;
}

.ex-inline-banner {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.ex-banner-copy {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 10px;
  min-width: 0;
  flex: 1;
}

.ex-backup-alert,
.ex-offline-banner {
  margin: 0;
}

.ex-minute-toast {
  position: fixed;
  z-index: 70;
  top: 18px;
  left: 50%;
  transform: translateX(-50%);
  display: flex;
  align-items: center;
  gap: 12px;
  max-width: calc(100vw - 24px);
  padding: 12px 18px;
  border-radius: var(--ws-radius-md, 6px);
  background: var(--ws-danger, #a23e33);
  color: #ffffff;
  font-size: 13px;
  box-shadow: 0 12px 32px rgb(34 42 41 / 22%);
}

/* ── Active workspace grid ────────────────────────────────────────────── */
.workspace {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 316px;
  gap: 32px;
  align-items: start;
  min-height: 0;
  padding-top: 20px;
}

.questions-column {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 32px;
}

.question-card {
  min-width: 0;
  padding-bottom: 32px;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
  scroll-margin-top: 12px;
}

.question-card:last-of-type {
  border-bottom: 0;
}

.ex-q-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 16px;
}

.ex-q-head-left {
  display: flex;
  align-items: baseline;
  gap: 10px;
}

.question-index {
  font: 700 20px/1.2 var(--ws-font-title, serif);
  color: var(--ws-ink, #222a29);
}

.type-chip {
  font: 600 18px/1.25 var(--ws-font-title, serif);
  color: var(--ws-ink, #222a29);
}

.ex-q-points {
  color: var(--ws-muted, #596862);
  font-size: 13px;
}

.prompt,
.fill-prompt {
  margin: 0 0 20px;
  color: var(--ws-ink, #222a29);
  font-size: 15px;
  line-height: 1.8;
  white-space: pre-wrap;
  word-break: break-word;
}

.ex-blank-input {
  display: inline-block;
  width: 160px;
  max-width: 100%;
  height: 36px;
  margin: 2px 6px;
  padding: 0 10px;
  border: 0;
  border-bottom: 1.5px solid var(--ws-border-strong, #cfd5cf);
  border-radius: var(--ws-radius, 4px) var(--ws-radius, 4px) 0 0;
  background: var(--ws-surface-subtle, #f6f6f2);
  color: var(--ws-ink, #222a29);
  font-size: 14px;
  outline: none;
}

.ex-blank-input:focus {
  border-bottom-color: var(--ws-primary, #136548);
  background: var(--ws-selected, #e1ebe3);
}

.ex-blank-input:disabled {
  color: var(--ws-muted, #596862);
  cursor: not-allowed;
}

.options {
  display: grid;
  gap: 10px;
}

.options label {
  display: grid;
  grid-template-columns: 18px 20px minmax(0, 1fr);
  align-items: center;
  gap: 10px;
  min-height: 50px;
  padding: 12px 16px;
  border: 1px solid var(--ws-border, #e1e4df);
  border-radius: var(--ws-radius, 4px);
  background: var(--ws-canvas, #ffffff);
  color: var(--ws-ink, #222a29);
  font-size: 14px;
  cursor: pointer;
  transition: border-color var(--ws-duration, 150ms) ease, background var(--ws-duration, 150ms) ease;
}

.options label:hover:not(.is-disabled) {
  border-color: #93a19b;
  background: #fafaf7;
}

.options label.selected {
  border-color: var(--ws-primary, #136548);
  background: var(--ws-selected, #e1ebe3);
}

.options label.is-disabled {
  cursor: not-allowed;
  opacity: 0.72;
}

.options input {
  width: 16px;
  height: 16px;
  margin: 0;
  accent-color: var(--ws-primary, #136548);
  cursor: inherit;
}

.options b {
  font-weight: 500;
  color: var(--ws-ink, #222a29);
}

.options span {
  line-height: 1.55;
  word-break: break-word;
}

.ex-q-foot {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-top: 20px;
}

.ex-q-nav-btns {
  display: inline-flex;
  align-items: center;
  gap: 10px;
}

.ex-clear-choice {
  font-size: 13px;
}

/* ── Right sidebar (timer + answer sheet) ─────────────────────────────── */
.exam-sidebar {
  min-width: 0;
  padding-left: 28px;
  border-left: 1px solid var(--ws-border, #e1e4df);
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.timer {
  flex: none;
  padding-bottom: 14px;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
}

.ex-timer-label {
  display: block;
  font: 600 16px/1.3 var(--ws-font-title, serif);
  color: var(--ws-ink, #222a29);
}

.ex-timer-val {
  display: block;
  margin: 8px 0 4px;
  font-size: 32px;
  font-weight: 700;
  line-height: 1.15;
  letter-spacing: 0.02em;
  color: var(--ws-primary, #136548);
}

.timer.urgent .ex-timer-val {
  color: var(--ws-danger, #a23e33);
}

.ex-timer-note {
  display: block;
  color: var(--ws-muted, #596862);
  font-size: 12px;
}

.ex-side-heading {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  color: var(--ws-ink, #222a29);
}

.ex-sync-panel {
  flex: none;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
}

.ex-sync-list {
  margin: 8px 0 0;
  padding: 0;
  list-style: none;
  display: grid;
  gap: 6px;
  font-size: 13px;
}

.ex-sync-list li {
  display: flex;
  justify-content: space-between;
  gap: 10px;
}

.ex-sync-list .is-ok { color: var(--ws-primary, #136548); }
.ex-sync-list .is-warn { color: var(--ws-warning, #9a5a16); }
.ex-sync-list .is-danger { color: var(--ws-danger, #a23e33); }

.ex-sheet-head {
  flex: none;
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
}

.ex-sheet-count {
  font-size: 12px;
}

.question-nav {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 8px;
  align-content: start;
  padding: 2px 4px 2px 2px;
}

.question-nav button,
.ex-sheet-btn {
  display: inline-grid;
  place-items: center;
  width: 100%;
  min-width: 0;
  min-height: 44px;
  padding: 0;
  border: 1px solid var(--ws-border, #e1e4df);
  border-radius: var(--ws-radius, 4px);
  background: var(--ws-canvas, #ffffff);
  color: var(--ws-muted, #596862);
  font-family: var(--ws-font-mono, monospace);
  font-size: 13px;
  font-variant-numeric: tabular-nums;
  transition: border-color var(--ws-duration, 150ms) ease, background var(--ws-duration, 150ms) ease;
}

.question-nav button:hover,
.ex-sheet-btn:hover {
  border-color: var(--ws-primary, #136548);
  color: var(--ws-primary, #136548);
}

.question-nav button.answered,
.ex-sheet-btn.answered {
  border-color: #c5d9c9;
  background: var(--ws-selected, #e1ebe3);
  color: var(--ws-primary, #136548);
  font-weight: 600;
}

.question-nav button.is-pending {
  border-color: var(--ws-warning-line, #e3c98e);
  background: var(--ws-warning-bg, #fff6df);
  color: var(--ws-warning, #9a5a16);
}

.question-nav button.is-conflicted {
  border-color: var(--ws-danger, #a23e33);
  background: var(--ws-danger-bg, #faeae6);
  color: var(--ws-danger, #a23e33);
}

.question-nav button.current,
.ex-sheet-btn.current {
  border: 2px solid var(--ws-primary, #136548);
  color: var(--ws-ink, #222a29);
  font-weight: 600;
}

.save-row {
  flex: none;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 8px;
  padding-top: 8px;
  border-top: 1px solid var(--ws-border-soft, #eef0ec);
  font-size: 12px;
  color: var(--ws-muted, #596862);
}

.save-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--ws-primary, #136548);
  flex-shrink: 0;
}

.save-dot.saving,
.save-dot.pending {
  background: var(--ws-warning, #9a5a16);
}

.save-dot.danger {
  background: var(--ws-danger, #a23e33);
}

.ex-save-text {
  font-weight: 500;
  color: var(--ws-ink, #222a29);
}

.ex-sync-time {
  color: var(--ws-muted, #596862);
}

.ex-side-actions {
  flex: none;
  display: grid;
  gap: 8px;
}

.ex-full-btn {
  width: 100%;
  height: 40px;
}

.submit-button.is-muted-submit {
  background: var(--ws-surface-subtle, #f6f6f2);
  color: var(--ws-muted, #596862);
  border-color: var(--ws-border, #e1e4df);
}

.ex-submit-hint {
  display: block;
  color: var(--ws-muted, #596862);
  font-size: 12px;
  line-height: 1.45;
}

.ex-side-links {
  flex: none;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 8px;
  padding-top: 2px;
  font-size: 13px;
}

/* ── Desktop & short screen (1366x768) viewport lock ──────────────────── */
@media (min-width: 861px) {
  .exam-page.exam-active {
    height: calc(100dvh - var(--ws-topbar-h, var(--header-height, 70px)) - var(--ws-content-y, 28px) - 16px);
    min-height: 440px;
    margin-bottom: -48px;
    gap: 10px;
  }

  .exam-page.exam-active > :not(.workspace) {
    flex-shrink: 0;
  }

  .exam-page.exam-active .workspace {
    flex: 1 1 auto;
    min-height: 200px;
    align-items: stretch;
    grid-template-rows: minmax(0, 1fr);
    padding-top: 14px;
  }

  .exam-page.exam-active .questions-column {
    min-height: 0;
    overflow-y: auto;
    overscroll-behavior: contain;
    padding-right: 10px;
    padding-bottom: 24px;
  }

  .exam-page.exam-active .exam-sidebar {
    height: 100%;
    max-height: 100%;
    min-height: 0;
  }
}

@media (min-width: 861px) and (max-height: 820px), (max-width: 1380px) {
  .exam-page.exam-active .exam-heading {
    padding-bottom: 10px;
  }

  .exam-page.exam-active .exam-heading .ws-page-title {
    font-size: 26px;
  }

  .exam-page.exam-active .integrity-note {
    padding: 6px 0;
  }

  .exam-page.exam-active .ex-timer-val {
    font-size: 28px;
    margin: 4px 0 2px;
  }

  .exam-page.exam-active .timer {
    padding-bottom: 10px;
  }

  .exam-page.exam-active .exam-sidebar {
    gap: 10px;
  }
}

/* ── Mobile (<=860px / S58 390x844) ───────────────────────────────────── */
.ex-mobile-bar {
  position: sticky;
  top: var(--ws-topbar-h, 58px);
  z-index: 15;
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin: 0 calc(-1 * var(--ws-content-x, 16px));
  padding: 12px var(--ws-content-x, 16px);
  border-bottom: 1px solid var(--ws-border, #e1e4df);
  background: var(--ws-canvas, #ffffff);
}

.ex-mobile-bar-left {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.ex-mobile-title {
  font: 600 18px/1.25 var(--ws-font-title, serif);
  color: var(--ws-ink, #222a29);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ex-mobile-count {
  font-size: 13px;
  color: var(--ws-muted, #596862);
}

.ex-mobile-bar-right {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 4px;
  flex-shrink: 0;
}

.ex-mobile-timer {
  font-size: 22px;
  font-weight: 700;
  line-height: 1.15;
  color: var(--ws-primary, #136548);
}

.ex-mobile-timer.urgent {
  color: var(--ws-danger, #a23e33);
}

.ex-mobile-sheet-btn {
  font-size: 13px;
}

.ex-mobile-sync {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: var(--ws-primary, #136548);
}

.ex-mobile-sync .is-danger { color: var(--ws-danger, #a23e33); }
.ex-mobile-sync .is-saving,
.ex-mobile-sync .is-pending { color: var(--ws-warning, #9a5a16); }

.ex-mobile-foot {
  position: fixed;
  left: 0;
  right: 0;
  bottom: 0;
  z-index: 25;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 16px calc(10px + env(safe-area-inset-bottom, 0px));
  border-top: 1px solid var(--ws-border, #e1e4df);
  background: var(--ws-canvas, #ffffff);
}

.ex-mobile-foot-nav {
  display: inline-flex;
  gap: 8px;
}

.ex-mobile-submit {
  min-width: 112px;
}

@media (max-width: 860px) {
  .exam-page.exam-active {
    gap: 12px;
  }

  .exam-page.exam-active .exam-heading {
    display: none;
  }

  .exam-page.exam-active .workspace {
    grid-template-columns: minmax(0, 1fr);
    padding-top: 8px;
  }

  .exam-page.exam-active .exam-sidebar {
    display: none;
  }

  .exam-page.exam-active .questions-column {
    padding-bottom: calc(92px + env(safe-area-inset-bottom, 0px));
  }

  .options label {
    min-height: 52px;
    padding: 13px 14px;
  }
}

/* ── Answer-sheet drawer ──────────────────────────────────────────────── */
.ex-drawer-legend {
  display: flex;
  gap: 16px;
  margin-bottom: 14px;
  font-size: 12px;
  color: var(--ws-muted, #596862);
}

.ex-drawer-legend span {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.ex-drawer-legend i {
  display: inline-block;
  width: 12px;
  height: 12px;
  border-radius: 2px;
  border: 1px solid var(--ws-border, #e1e4df);
}

.ex-drawer-legend i.is-answered {
  background: var(--ws-selected, #e1ebe3);
  border-color: #c5d9c9;
}

.ex-drawer-legend i.is-current {
  border: 2px solid var(--ws-primary, #136548);
}

.ex-drawer-grid {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 8px;
}

.ex-sheet-btn.is-unanswered {
  border-color: var(--ws-warning-line, #e3c98e);
  color: var(--ws-warning, #9a5a16);
}

.ex-drawer-unanswered {
  margin-top: 16px;
  padding: 10px 12px;
  border-radius: var(--ws-radius, 4px);
  background: var(--ws-warning-bg, #fff6df);
  color: #694817;
  font-size: 13px;
  line-height: 1.55;
}

.ex-drawer-links {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 10px;
  margin-top: 18px;
  padding-top: 14px;
  border-top: 1px solid var(--ws-border, #e1e4df);
  font-size: 13px;
}

/* ── Dialog bodies & conflict overlay ─────────────────────────────────── */
.ex-dialog-lead {
  margin: 0 0 14px;
  color: var(--ws-muted, #596862);
  font-size: 14px;
  line-height: 1.6;
}

.ex-dialog-text {
  margin: 0;
  color: var(--ws-ink, #222a29);
  font-size: 14px;
  line-height: 1.7;
}

.ex-dialog-kv {
  margin: 0 0 16px;
  border-top: 1px solid var(--ws-border, #e1e4df);
}

.ex-dialog-kv > div {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  gap: 16px;
  padding: 12px 0;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
  font-size: 14px;
}

.ex-dialog-kv dt {
  color: var(--ws-ink, #222a29);
  flex-shrink: 0;
}

.ex-dialog-kv dd {
  margin: 0;
  color: var(--ws-muted, #596862);
  text-align: right;
}

.ex-unanswered-jumps {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 6px 12px;
}

.ex-jump-q {
  font-size: 13px;
}

.ex-dialog-note {
  margin: 0;
}

.ex-takeover-field {
  margin-bottom: 14px;
}

.confirm-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  align-items: center;
  gap: 10px;
}

.conflict-panel {
  --ws-dialog-w: 640px;
}

.ex-conflict-intro {
  margin: 0 0 8px;
  font-size: 14px;
  color: var(--ws-ink, #222a29);
}

.conflict-prompt {
  margin: 0 0 14px;
  color: var(--ws-muted, #596862);
  font-size: 13px;
  line-height: 1.6;
  white-space: pre-wrap;
}

.conflict-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 12px;
}

.conflict-side {
  display: grid;
  gap: 8px;
  padding: 14px 16px;
  border: 1px solid var(--ws-border, #e1e4df);
  border-radius: var(--ws-radius, 4px);
  background: var(--ws-canvas, #ffffff);
}

.ex-conflict-side-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  font-size: 13px;
}

.conflict-value {
  margin: 0;
  max-height: 160px;
  overflow: auto;
  padding: 8px 10px;
  border-radius: var(--ws-radius, 4px);
  background: var(--ws-surface-subtle, #f6f6f2);
  white-space: pre-wrap;
  word-break: break-word;
  font: 13px/1.55 var(--ws-font-mono, monospace);
  color: var(--ws-ink, #222a29);
}

.ex-conflict-hint {
  color: var(--ws-muted, #596862);
  font-size: 12px;
}

.conflict-side .ws-btn {
  justify-self: end;
}

.ex-conflict-note {
  margin: 14px 0 0;
}
</style>
