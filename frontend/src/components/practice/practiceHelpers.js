// 自主练习（批次 5）共享展示逻辑：状态枚举 → 文案/色调、六态判定与错误映射。
// 页面与组件只从这里取文案，避免同一状态在多个视图里各写一套。
import { parseApiDateTime } from '../../utils/format.js'
import { validTestCounts } from '../../utils/testGroupNormalize.js'

export const DIFFICULTY_META = {
  easy: { label: '简单', tone: 'success' },
  medium: { label: '中等', tone: 'warning' },
  hard: { label: '困难', tone: 'danger' },
}

export const PROBLEM_STATUS_META = {
  draft: { label: '草稿', tone: 'neutral' },
  published: { label: '已发布', tone: 'success' },
  archived: { label: '已归档', tone: 'info' },
}

export const GRADING_MODE_META = {
  deterministic: { label: '普通判题', tone: 'neutral' },
  ai: { label: 'AI 综合判题', tone: 'accent' },
}

// 提交终态：queued/running 之后才会进入其中之一。AI 未完成绝不等于 0 分。
export const GRADING_STATUS_META = {
  queued: { label: '排队中', tone: 'warning' },
  pending: { label: '排队中', tone: 'warning' },
  running: { label: '判题中', tone: 'info' },
  completed: { label: '已完成', tone: 'success' },
  failed: { label: '判题失败', tone: 'danger' },
  review_required: { label: '待人工复核', tone: 'warning' },
  quota_exhausted: { label: '今日额度已用完', tone: 'danger' },
}

export const AI_STATUS_META = {
  pending: 'AI 评分未完成',
  running: 'AI 评分未完成',
  failed: 'AI 评分未完成',
  skipped: '本次未启用 AI 评分',
  completed: 'AI 评分已完成',
}

export const ACTIVE_STATUSES = ['queued', 'pending', 'running']
const TERMINAL_STATUSES = ['completed', 'failed', 'review_required', 'quota_exhausted']

export function difficultyMeta(value) {
  return DIFFICULTY_META[value] || { label: '未标注', tone: 'neutral' }
}

export function problemStatusMeta(value) {
  return PROBLEM_STATUS_META[value] || { label: value || '未知', tone: 'neutral' }
}

export function gradingModeMeta(value) {
  return GRADING_MODE_META[value] || { label: '普通判题', tone: 'neutral' }
}

export function gradingStatusMeta(value) {
  return GRADING_STATUS_META[value] || { label: value || '未知状态', tone: 'neutral' }
}

export function isActiveStatus(value) {
  return ACTIVE_STATUSES.includes(value)
}

export function isTerminalStatus(value) {
  return TERMINAL_STATUSES.includes(value)
}

/** 列表接口既可能返回数组，也可能返回 { items, total }（既有页面同样兼容两种） */
export function listOf(data) {
  if (Array.isArray(data)) return data
  return data?.items || []
}

/** 排队名次只在排队中展示；后端未给出名次时返回 null（不猜名次） */
export function queuePositionText(submission) {
  if (!submission || submission.grading_status !== 'queued') return null
  const position = Number(submission.queue_position)
  if (!Number.isFinite(position) || position <= 0) return '排队中，等待判题'
  return `排队中（第 ${position} 位）`
}

// 服务端按 UTC 日期结算；本地时钟只用于显示和恢复手动重试，额度仍由服务端判定。
export function nextPracticeReset(now = Date.now()) {
  const next = new Date(now)
  return next.setUTCHours(24, 0, 0, 0)
}

export function practiceResetTime(at) {
  return new Date(at ?? nextPracticeReset()).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false })
}

export function isQuotaError(error) {
  const detail = error?.response?.data?.detail
  const code = typeof detail === 'string' ? detail : detail?.code
  return code === 'QUOTA_EXHAUSTED'
}

export function isPermissionError(error) {
  return error?.response?.status === 403
}

export function isNotFoundError(error) {
  return error?.response?.status === 404
}

const ERROR_CODE_TEXT = {
  QUOTA_EXHAUSTED: '今日额度已用完',
  AI_PREFLIGHT_FAILED: 'AI 评分标准尚未准备完成，请先补齐未就绪题目',
  DEVICE_SUPERSEDED: '当前提交已被更新的请求取代，请刷新后重试',
  GRADING_IN_PROGRESS: '判题仍在进行，请稍后重试',
  AI_GRADING_IN_PROGRESS: 'AI 评分仍在进行，请稍后重试',
  PROBLEM_NOT_FOUND: '题目不存在或已下架',
  SUBMISSION_NOT_FOUND: '提交记录不存在',
}

/** 学生可见的错误文案：额度、权限、未找到、限流各有明确说法 */
export function practiceErrorMessage(error, fallback = '操作失败，请稍后重试') {
  if (!error?.response) return '网络异常，请检查连接后重试'
  const detail = error.response.data?.detail
  // 成绩异议与练习提交共用 429，但次数限制彼此独立。
  if (detail?.code === 'APPEAL_DAILY_LIMITED') return detail.message || '今日成绩异议次数已达上限，请明天再试'
  if (isQuotaError(error)) return ERROR_CODE_TEXT.QUOTA_EXHAUSTED
  if (isPermissionError(error)) return '当前账号没有自主练习的管理权限'
  if (isNotFoundError(error)) return '题目或提交记录不存在'
  if (error.response.status === 429) return '操作过于频繁，请稍后再试'
  const code = detail?.code
  if (code && ERROR_CODE_TEXT[code]) return ERROR_CODE_TEXT[code]
  if (detail?.message) return detail.message
  if (typeof detail === 'string' && detail) return detail
  return fallback
}

/** AI 未完成/失败：只展示已完成的确定性分，绝不显示 0 分或完整 AI 成绩 */
export function aiIncomplete(submission) {
  if (!submission) return false
  if (submission.grading_mode !== 'ai') return false
  return submission.ai_status !== 'completed'
}

export function aiStatusText(submission) {
  if (!submission?.grading_mode || submission.grading_mode !== 'ai') return ''
  return AI_STATUS_META[submission.ai_status] || 'AI 评分未完成'
}

export function scoreText(submission) {
  if (!submission) return '—'
  const score = submission.score
  const max = submission.max_score
  if (score === null || score === undefined) return '—'
  if (max === null || max === undefined) return String(score)
  return `${formatScore(score)} / ${formatScore(max)}`
}

export function formatScore(value) {
  const num = Number(value)
  if (!Number.isFinite(num)) return '—'
  return Number.isInteger(num) ? String(num) : num.toFixed(1)
}

// token 用量只用来看量级，1e3 起依次换成 k / M / B，避免指标条被长数字撑破。
const TOKEN_UNITS = [
  { limit: 1e3, suffix: 'k', digits: 1 },
  { limit: 1e6, suffix: 'M', digits: 2 },
  { limit: 1e9, suffix: 'B', digits: 2 },
]

function trimZeros(text) {
  return text.includes('.') ? text.replace(/\.?0+$/, '') : text
}

export function formatTokenCount(value) {
  const num = Number(value)
  if (!Number.isFinite(num)) return '0'
  let index = -1
  while (index + 1 < TOKEN_UNITS.length && Math.abs(num) >= TOKEN_UNITS[index + 1].limit) index += 1
  if (index < 0) return String(Math.round(num))
  let unit = TOKEN_UNITS[index]
  let text = trimZeros((num / unit.limit).toFixed(unit.digits))
  // 999,999 保留一位小数后会变成 1000k，改走下一档单位显示成 1M。
  if (Math.abs(Number(text)) >= 1000 && index + 1 < TOKEN_UNITS.length) {
    unit = TOKEN_UNITS[index + 1]
    text = trimZeros((num / unit.limit).toFixed(unit.digits))
  }
  return `${text}${unit.suffix}`
}

const AMOUNT_FORMATTER = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 2 })
const TINY_AMOUNT_FORMATTER = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 4 })

// 金额不是结算凭证：常规保留 2 位小数，不足 0.01 的小额保留 4 位，避免直接显示成 0。
export function formatAmount(value) {
  const num = Number(value)
  if (!Number.isFinite(num)) return '0'
  const formatter = Math.abs(num) > 0 && Math.abs(num) < 0.01 ? TINY_AMOUNT_FORMATTER : AMOUNT_FORMATTER
  return formatter.format(num)
}

export function testSummary(submission) {
  const deterministic = submission?.deterministic
  if (!deterministic) return ''
  const counts = validTestCounts(deterministic.passed_count, deterministic.total_count)
  return counts ? `${counts.passed} / ${counts.total} 个测试用例通过` : ''
}

/** 完成状态筛选（学生视角） */
export const COMPLETION_OPTIONS = [
  { value: 'all', label: '全部题目' },
  { value: 'unsolved', label: '未通过' },
  { value: 'attempted', label: '做过未通过' },
  { value: 'solved', label: '已通过' },
]

export const DIFFICULTY_OPTIONS = [
  { value: '', label: '全部难度' },
  { value: 'easy', label: '简单' },
  { value: 'medium', label: '中等' },
  { value: 'hard', label: '困难' },
]

export const BOARD_OPTIONS = [
  { value: 'deterministic', label: '普通测试榜' },
  { value: 'ai', label: 'AI 综合榜' },
]

// AI 预检未就绪原因：后端 missing 取值是稳定代码，前端统一翻成中文再展示
export const MISSING_REQUIREMENT_LABELS = {
  locked_rubric: '评分标准未锁定',
  frozen_rubric: '评分标准未随发布冻结',
  active_version: '缺少已启用的评分版本',
  test_groups: '缺少测试组',
}

export function missingRequirementsText(missing) {
  const list = Array.isArray(missing) ? missing : []
  if (!list.length) return ''
  return list.map((item) => MISSING_REQUIREMENT_LABELS[item] || String(item)).join('、')
}

export function newClientRequestId() {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') return crypto.randomUUID()
  return `practice-${Date.now()}-${Math.random().toString(16).slice(2)}`
}

/** 将秒数格式化为可读中文耗时（用于排队等待、判题耗时与最久积压时长）。 */
export function formatDurationSeconds(seconds) {
  if (seconds === null || seconds === undefined) return '—'
  const num = Number(seconds)
  if (!Number.isFinite(num) || num < 0) return '—'
  const total = Math.floor(num)
  if (total < 60) return `${total} 秒`
  const hours = Math.floor(total / 3600)
  const mins = Math.floor((total % 3600) / 60)
  const secs = total % 60
  const padSecs = String(secs).padStart(2, '0')
  if (hours > 0) return `${hours} 小时 ${mins} 分 ${padSecs} 秒`
  return `${mins} 分 ${padSecs} 秒`
}

/** 计算服务端时间与本地时钟偏差（毫秒），避免客户端时钟偏移导致负耗时。 */
export function computeClockOffsetMs(serverTimeIso, localNowMs = Date.now()) {
  if (!serverTimeIso) return 0
  const parsed = parseApiDateTime(serverTimeIso)
  const ms = parsed.getTime()
  return Number.isFinite(ms) ? ms - localNowMs : 0
}

/** 计算某个 UTC/ISO 时间戳至今已过去的秒数。 */
export function elapsedSecondsSince(iso, nowMs = Date.now(), offsetMs = 0) {
  if (!iso) return null
  const parsed = parseApiDateTime(iso)
  const ms = parsed.getTime()
  if (!Number.isFinite(ms)) return null
  return Math.max(0, Math.floor((nowMs + offsetMs - ms) / 1000))
}

/** 计算在途提交的等待/运行已耗时（秒）。 */
export function submissionElapsedSeconds(submission, nowMs = Date.now(), offsetMs = 0) {
  if (!submission) return null
  const status = submission.grading_status
  if (status === 'running') {
    const anchor = submission.started_at || submission.queued_at || submission.created_at
    return elapsedSecondsSince(anchor, nowMs, offsetMs)
  }
  if (status === 'queued' || status === 'pending') {
    const anchor = submission.created_at || submission.queued_at
    return elapsedSecondsSince(anchor, nowMs, offsetMs)
  }
  return null
}

/** 当管理端接口仅返回基础队列字段时的诊断兜底（有服务端 diagnosis 时直接使用服务端结论）。 */
export function resolveQueueDiagnosis(queue) {
  if (!queue || typeof queue !== 'object') return null
  if (queue.diagnosis && queue.diagnosis.code) return queue.diagnosis
  const worker = queue.worker
  if (!worker || typeof worker !== 'object') return null
  const queued = Number(queue.queued ?? 0)
  const running = Number(queue.running ?? 0)
  const maxConcurrent = Number(queue.max_concurrent ?? 1)
  const activeWorkers = Number(worker.active_workers ?? 0)
  if (worker.redis_available === false) {
    return {
      code: 'REDIS_UNAVAILABLE',
      severity: queued > 0 ? 'danger' : 'warning',
      title: 'Redis 不可用，无法确认判题 Worker 状态',
      message: '无法连接 Redis 读取队列与 Worker 心跳。',
    }
  }
  if (queued > 0 && activeWorkers <= 0) {
    return {
      code: worker.last_heartbeat_at ? 'WORKER_HEARTBEAT_STALE' : 'NO_ACTIVE_WORKER',
      severity: 'danger',
      title: worker.last_heartbeat_at ? '无活跃判题 Worker 心跳（心跳已超时或已停止）' : '无活跃判题 Worker 心跳',
      message: `队列有 ${queued} 项等待、运行 ${running} / 上限 ${maxConcurrent}，未检测到在线练习 Worker。`,
    }
  }
  if (queued > 0 && running >= maxConcurrent) {
    return {
      code: 'AT_CAPACITY',
      severity: 'warning',
      title: '超过并发上限排队',
      message: `当前运行 ${running} / 上限 ${maxConcurrent}，剩余 ${queued} 项按顺序等待释放并发槽位。`,
    }
  }
  if (queued > 0 && running < maxConcurrent && activeWorkers > 0) {
    return {
      code: 'WORKER_IDLE_WITH_BACKLOG',
      severity: 'warning',
      title: '存在空闲并发但排队任务尚未被认领',
      message: `活跃 Worker ${activeWorkers} 个、运行 ${running} / 上限 ${maxConcurrent}，但仍有 ${queued} 项排队。`,
    }
  }
  if (queued === 0 && running === 0 && activeWorkers <= 0) {
    return {
      code: 'NO_ACTIVE_WORKER',
      severity: 'warning',
      title: '无活跃判题 Worker 心跳（当前无积压）',
      message: '当前队列空闲，但未检测到在线练习 Worker，新提交将会持续排队。',
    }
  }
  return {
    code: 'IDLE',
    severity: 'info',
    title: '练习判题队列与 Worker 正常',
    message: `当前无积压，${activeWorkers} 个练习 Worker 心跳正常。`,
  }
}
