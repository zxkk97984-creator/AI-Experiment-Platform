<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'

import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import { useAuthStore } from '../../stores/auth.js'
import { useAdminContext } from '../../stores/adminContext.js'
import { usersAPI } from '../../api/users.js'
import { coursesAPI } from '../../api/courses.js'
import { experimentsAPI } from '../../api/experiments.js'
import { adminPracticeAPI } from '../../api/practice.js'
import { aiGradingAPI } from '../../api/aiGrading.js'
import { accountAPI } from '../../api/accountManagement.js'
import client from '../../api/client.js'
import { parseApiDateTime } from '../../utils/format.js'

const router = useRouter()
const auth = useAuthStore()
const adminContext = useAdminContext()

const numberFmt = new Intl.NumberFormat('zh-CN')
const clockFmt = new Intl.DateTimeFormat('zh-CN', {
  hour: '2-digit',
  minute: '2-digit',
  hour12: false,
})

const refreshing = ref(false)
const lastUpdated = ref(null)

let generation = 0
let disposed = false

function makeBlockState() {
  return { loading: true, failed: false, lastOkAt: null }
}

const block = reactive({
  scale: makeBlockState(),
  attention: makeBlockState(),
  audit: makeBlockState(),
  health: makeBlockState(),
  usage: makeBlockState(),
})

const failedFields = reactive({
  students: false,
  teachers: false,
  admins: false,
  courses: false,
  modules: false,
  problems: false,
  reviews: false,
  appeals: false,
  drafts: false,
  ready: false,
  ai: false,
})

const overview = reactive({
  students: null,
  teachers: null,
  admins: null,
  users: null,
  courses: null,
  draftCourses: null,
  modules: null,
  problems: null,
  pendingReviews: null,
  pendingAppeals: null,
})

const health = reactive({
  api: null,
  mysql: null,
  redis: null,
  ai: null,
})

const usage = reactive({
  submissions: null,
  tokens: null,
  budgetTokens: null,
  amount: null,
  queued: null,
  running: null,
  maxConcurrent: null,
})

const ledger = ref([])
const actors = reactive({})

const ACTION_META = {
  'practice.settings_updated': { label: '更新自主练习设置', unit: '次', linkLabel: '查看设置', path: () => '/admin/practice/settings' },
  'practice.ai_bulk_configure': { label: '批量配置 AI 评分', unit: '题', linkLabel: '查看题目', path: () => '/admin/practice/problems' },
  'practice.problem_published': { label: '发布练习题', unit: '道', linkLabel: '查看题目', path: (e) => (e.target_id ? `/admin/practice/problems/${e.target_id}/edit` : '/admin/practice/problems') },
  'practice.problem_created': { label: '新建练习题', unit: '道', linkLabel: '查看题目', path: (e) => (e.target_id ? `/admin/practice/problems/${e.target_id}/edit` : '/admin/practice/problems') },
  'practice.problem_updated': { label: '更新练习题', unit: '道', linkLabel: '查看题目', path: (e) => (e.target_id ? `/admin/practice/problems/${e.target_id}/edit` : '/admin/practice/problems') },
  'practice.problem_archived': { label: '归档练习题', unit: '道', linkLabel: '查看题目', path: (e) => (e.target_id ? `/admin/practice/problems/${e.target_id}/edit` : '/admin/practice/problems') },
  'practice.problem_deleted': { label: '删除练习题', unit: '道', linkLabel: '查看题目', path: () => '/admin/practice/problems' },
  'practice.problem_copied': { label: '复制练习题', unit: '道', linkLabel: '查看题目', path: (e) => (e.target_id ? `/admin/practice/problems/${e.target_id}/edit` : '/admin/practice/problems') },
  'practice.bank_imported': { label: '题库批量导入', unit: '次', linkLabel: '查看题目', path: () => '/admin/practice/problems' },
  'ops.notification_channel.create': { label: '创建通知渠道', unit: '个', linkLabel: '查看监控', path: () => '/admin/monitoring' },
  'ops.notification_channel.update': { label: '更新通知渠道', unit: '次', linkLabel: '查看监控', path: () => '/admin/monitoring' },
  'ops.notification_channel.disable': { label: '停用通知渠道', unit: '次', linkLabel: '查看监控', path: () => '/admin/monitoring' },
  'ops.notification_channel.enable': { label: '启用通知渠道', unit: '次', linkLabel: '查看监控', path: () => '/admin/monitoring' },
  'ops.alert.acknowledge': { label: '确认告警', unit: '次', linkLabel: '查看告警', path: () => '/admin/alerts' },
  'ops.alert.resolve': { label: '解决告警', unit: '次', linkLabel: '查看告警', path: () => '/admin/alerts' },
  'ops.alert.silence_create': { label: '创建告警静默', unit: '次', linkLabel: '查看告警', path: () => '/admin/alerts' },
  'ops.alert.silence_cancel': { label: '取消告警静默', unit: '次', linkLabel: '查看告警', path: () => '/admin/alerts' },
  'ops.alert_rule.update': { label: '更新告警规则', unit: '次', linkLabel: '查看告警', path: () => '/admin/alerts' },
  'ops.task_recovery.execute': { label: '执行任务恢复', unit: '次', linkLabel: '任务恢复', path: () => '/admin/task-recovery' },
  'ops.maintenance.transition': { label: '切换维护模式', unit: '次', linkLabel: '查看监控', path: () => '/admin/monitoring' },
  'gradebook.configure': { label: '保存计分设置', unit: '次', linkLabel: '成绩簿', path: () => '/admin/gradebook' },
  'gradebook.publish': { label: '发布成绩簿', unit: '次', linkLabel: '成绩簿', path: () => '/admin/gradebook' },
  'gradebook.archive': { label: '归档成绩簿', unit: '次', linkLabel: '成绩簿', path: () => '/admin/gradebook' },
  'term.create': { label: '创建学期', unit: '个', linkLabel: '教务管理', path: () => '/admin/academics' },
  'term.update': { label: '更新学期设置', unit: '次', linkLabel: '教务管理', path: () => '/admin/academics' },
  'term.close': { label: '关闭学期', unit: '次', linkLabel: '教务管理', path: () => '/admin/academics' },
  'term.reopen': { label: '重新开放学期', unit: '次', linkLabel: '教务管理', path: () => '/admin/academics' },
  'ai.pricing.create': { label: '创建 AI 价格配置', unit: '次', linkLabel: 'AI 治理', path: () => '/admin/ai-governance' },
  'ai.budget.upsert': { label: '更新 AI 预算', unit: '次', linkLabel: 'AI 治理', path: () => '/admin/ai-governance' },
  'ai.budget.update': { label: '更新 AI 预算', unit: '次', linkLabel: 'AI 治理', path: () => '/admin/ai-governance' },
  'ai.bill.reconcile': { label: '核销 AI 账单', unit: '次', linkLabel: 'AI 治理', path: () => '/admin/ai-governance' },
  'ai.policy_blocked': { label: 'AI 策略拦截', unit: '次', linkLabel: 'AI 治理', path: () => '/admin/ai-governance' },
  'offering.experiment.release': { label: '发布本班实验', unit: '项', linkLabel: '授课安排', path: (e) => (e.target_id ? `/admin/offerings/${e.target_id}` : '/admin/offerings') },
  'offering.task.copy': { label: '复制教学任务', unit: '项', linkLabel: '授课安排', path: (e) => (e.target_id ? `/admin/offerings/${e.target_id}` : '/admin/offerings') },
  'offering.update': { label: '更新授课安排', unit: '次', linkLabel: '授课安排', path: (e) => (e.target_id ? `/admin/offerings/${e.target_id}` : '/admin/offerings') },
  'offering.create': { label: '新建教学班', unit: '个', linkLabel: '授课安排', path: (e) => (e.target_id ? `/admin/offerings/${e.target_id}` : '/admin/offerings') },
  'gradebook.bind': { label: '绑定课程成绩册', unit: '次', linkLabel: '课程管理', path: () => '/admin/courses' },
  'class.members_change': { label: '调整班级成员', unit: '次', linkLabel: '教务管理', path: () => '/admin/academics' },
  'administrative_class.create': { label: '新建行政班', unit: '个', linkLabel: '教务管理', path: () => '/admin/academics' },
  'user.create': { label: '创建用户账号', unit: '个', linkLabel: '查看用户', path: (e) => (e.target_id ? `/admin/users/${e.target_id}/edit` : '/admin/users') },
  'password.reset': { label: '重置账号密码', unit: '次', linkLabel: '查看记录', path: () => '/admin/account-security' },
  'password.cli_reset': { label: '重置账号密码', unit: '次', linkLabel: '查看记录', path: () => '/admin/account-security' },
  'roster_import.confirm': { label: '确认名单导入', unit: '次', linkLabel: '查看批次', path: (e) => (e.batch_id ? `/admin/batches/${e.batch_id}` : '/admin/accounts?tab=batches') },
  'account_policy.update': { label: '更新临时密码策略', unit: '次', linkLabel: '查看策略', path: () => '/admin/account-security' },
  'credential.export': { label: '导出临时凭据', unit: '次', linkLabel: '查看记录', path: () => '/admin/account-security' },
}

const currentTermName = computed(() => adminContext.currentTermName.value)
const subtitleText = computed(() => (currentTermName.value ? `${currentTermName.value}  /  全平台` : '全平台'))

const lastUpdatedText = computed(() => (
  lastUpdated.value ? `${formatMonthDayClock(lastUpdated.value)} 更新` : '等待同步'
))

const scaleStats = computed(() => [
  { key: 'users', label: '用户', value: overview.users, unit: '人', failed: failedFields.students || failedFields.teachers || failedFields.admins },
  { key: 'courses', label: '课程', value: overview.courses, unit: '门', failed: failedFields.courses },
  { key: 'modules', label: '实验模块', value: overview.modules, unit: '个', failed: failedFields.modules },
  { key: 'problems', label: '练习题库', value: overview.problems, unit: '道', failed: failedFields.problems },
])

const roleBreakdown = computed(() => [
  { key: 'students', label: '名学生', value: overview.students, failed: failedFields.students },
  { key: 'teachers', label: '名教师', value: overview.teachers, failed: failedFields.teachers },
  { key: 'admins', label: '名管理员', value: overview.admins, failed: failedFields.admins },
])

const scaleHasFailure = computed(() => (
  failedFields.students || failedFields.teachers || failedFields.admins
  || failedFields.courses || failedFields.modules || failedFields.problems
))

const attentionItems = computed(() => [
  {
    key: 'reviews',
    label: 'AI 评分待复核',
    count: overview.pendingReviews,
    unit: '份',
    scope: '正式作业与考试',
    actionLabel: '查看评分',
    failed: failedFields.reviews,
    to: '/admin/ai-grading?status=review_required',
  },
  {
    key: 'appeals',
    label: '练习成绩异议',
    count: overview.pendingAppeals,
    unit: '条',
    scope: '自主练习',
    actionLabel: '处理异议',
    failed: failedFields.appeals,
    to: '/admin/practice/appeals?status=pending',
  },
  {
    key: 'drafts',
    label: '课程草稿',
    count: overview.draftCourses,
    unit: '门',
    scope: '待核对发布范围',
    actionLabel: '查看课程',
    failed: failedFields.drafts,
    to: '/admin/courses?status=draft',
  },
])

const failedAttentionLabels = computed(() => (
  attentionItems.value.filter(item => item.failed).map(item => item.label)
))

const coreStates = computed(() => [health.api, health.mysql, health.redis])
const coreOnline = computed(() => coreStates.value.filter(state => state === 'ok').length)
const coreKnown = computed(() => coreStates.value.filter(state => state === 'ok' || state === 'error').length)

const aiStateText = computed(() => {
  if (health.ai === 'ready') return '已就绪'
  if (health.ai === 'degraded') return '待完善'
  if (health.ai === 'disabled') return '未启用'
  if (failedFields.ai) return '未知'
  return block.health.loading ? '检查中' : '未知'
})

const healthRows = computed(() => [
  { key: 'api', label: 'Web / API', text: serviceText(health.api, failedFields.ready), tone: serviceTone(health.api, failedFields.ready) },
  { key: 'mysql', label: 'MySQL', text: serviceText(health.mysql, failedFields.ready), tone: serviceTone(health.mysql, failedFields.ready) },
  { key: 'redis', label: 'Redis', text: serviceText(health.redis, failedFields.ready), tone: serviceTone(health.redis, failedFields.ready) },
  {
    key: 'ai',
    label: 'AI 评分服务',
    text: aiStateText.value,
    tone: health.ai === 'ready' ? 'ok' : health.ai === 'degraded' ? 'warn' : failedFields.ai ? 'danger' : 'muted',
  },
])

const mobileHealthSummary = computed(() => {
  if (failedFields.ready && failedFields.ai) return '服务健康检查暂不可用，请重试。'
  if (failedFields.ready) return `核心服务状态未知，AI 评分${aiStateText.value}。`
  if (coreKnown.value === 0 && block.health.loading) return '正在检查服务运行状态…'
  const corePart = coreOnline.value === 3 ? '3 个核心服务在线' : `${coreOnline.value}/3 核心服务在线`
  return `${corePart}，AI 评分${aiStateText.value}。`
})

const aiUsagePercent = computed(() => {
  if (!Number.isFinite(usage.tokens) || !Number.isFinite(usage.budgetTokens) || usage.budgetTokens <= 0) return null
  return Math.min(100, Math.max(0, Math.round((usage.tokens / usage.budgetTokens) * 100)))
})

const aiUsageText = computed(() => {
  if (!Number.isFinite(usage.tokens)) return block.usage.loading ? '—' : '未知'
  if (Number.isFinite(usage.budgetTokens) && usage.budgetTokens > 0) {
    return `${num(usage.tokens)} / ${num(usage.budgetTokens)} tokens`
  }
  return Number.isFinite(usage.amount)
    ? `${num(usage.tokens)} tokens · ¥${Number(usage.amount).toFixed(2)}`
    : `${num(usage.tokens)} tokens`
})

function num(value) {
  return Number.isFinite(value) ? numberFmt.format(value) : '—'
}

function statDisplay(value, failed, isLoading) {
  if (Number.isFinite(value)) return num(value)
  if (failed) return '未知'
  return isLoading ? '—' : '未知'
}

function serviceText(value, failed) {
  if (value === 'ok') return '在线'
  if (value === 'error') return '异常'
  if (failed) return '未知'
  return block.health.loading ? '检查中' : '未知'
}

function serviceTone(value, failed) {
  if (value === 'ok') return 'ok'
  if (value === 'error') return 'danger'
  if (failed) return 'muted'
  return 'muted'
}

function formatMonthDayClock(value) {
  if (!value) return '—'
  const date = value instanceof Date ? value : parseApiDateTime(value)
  if (Number.isNaN(date.getTime())) return '—'
  return `${date.getMonth() + 1} 月 ${date.getDate()} 日 ${clockFmt.format(date)}`
}

function isCurrent(ticket) {
  return !disposed && ticket === generation
}

function markUpdated(now) {
  if (!lastUpdated.value || now > lastUpdated.value) lastUpdated.value = now
}

function eventTitle(event, meta) {
  if (event.action === 'practice.settings_updated') {
    const mode = event.changes?.grading_mode
    if (mode === 'ai') return '将自主练习切换为 AI 评分'
    if (mode === 'deterministic') return '将自主练习切换为确定性判题'
  }
  return meta.label
}

function buildLedger(items) {
  const groups = new Map()
  for (const event of items) {
    const key = event.action === 'practice.ai_bulk_configure'
      ? event.action
      : `${event.action}-${event.target_type}-${event.target_id}`
    const current = groups.get(key)
    if (!current) {
      groups.set(key, { ...event, count: 1, latest: event.created_at })
      continue
    }
    current.count += 1
    if (String(event.created_at || '') > String(current.latest || '')) {
      current.latest = event.created_at
      current.actor_id = event.actor_id
      current.changes = event.changes
      current.reason = event.reason
      current.batch_id = event.batch_id
    }
  }
  return [...groups.values()]
    .sort((a, b) => String(b.latest || '').localeCompare(String(a.latest || '')))
    .slice(0, 6)
    .map(event => {
      const meta = ACTION_META[event.action] || {
        label: event.action ? `其他管理操作（${event.action}）` : '管理操作',
        unit: '次',
        linkLabel: '查看记录',
        path: () => '/admin/account-security',
      }
      const actor = actors[event.actor_id]
      const actorName = actor?.real_name || actor?.username || (event.actor_id ? `账号 #${event.actor_id}` : '系统')
      const time = formatMonthDayClock(event.latest || event.created_at)
      return {
        key: `${event.action}-${event.target_type}-${event.target_id}`,
        title: eventTitle(event, meta),
        count: event.count,
        unit: meta.unit,
        metaText: `${actorName}  /  ${time}`,
        detail: event.reason || '',
        latest: event.latest,
        linkLabel: meta.linkLabel,
        to: meta.path(event),
      }
    })
}

async function fetchScaleAndAttention(ticket, { scale = true, attention = true } = {}) {
  if (scale) block.scale.loading = true
  if (attention) block.attention.loading = true

  const needCourses = scale || attention
  const [studentsRes, teachersRes, adminsRes, coursesRes, modulesRes, problemsRes, appealsRes, reviewsRes] = await Promise.allSettled([
    scale ? usersAPI.list({ page: 1, page_size: 1, role: 'student' }) : Promise.resolve(null),
    scale ? usersAPI.list({ page: 1, page_size: 1, role: 'teacher' }) : Promise.resolve(null),
    scale ? usersAPI.list({ page: 1, page_size: 100, role: 'admin' }) : Promise.resolve(null),
    needCourses ? coursesAPI.list({ page: 1, page_size: 1 }) : Promise.resolve(null),
    scale ? experimentsAPI.listModules({ page: 1, page_size: 1 }) : Promise.resolve(null),
    scale ? adminPracticeAPI.listProblems({ page: 1, page_size: 1 }) : Promise.resolve(null),
    attention ? adminPracticeAPI.listAppeals({ page: 1, page_size: 1, status: 'pending' }) : Promise.resolve(null),
    attention ? aiGradingAPI.listGrades({ page: 1, page_size: 1, status: 'review_required' }) : Promise.resolve(null),
  ])
  if (!isCurrent(ticket)) return

  const now = new Date()
  if (scale) {
    let anyOk = false
    if (studentsRes.status === 'fulfilled' && studentsRes.value) {
      overview.students = studentsRes.value.data?.total ?? null
      failedFields.students = false
      anyOk = true
    } else {
      failedFields.students = true
      overview.students = null
    }
    if (teachersRes.status === 'fulfilled' && teachersRes.value) {
      overview.teachers = teachersRes.value.data?.total ?? null
      failedFields.teachers = false
      anyOk = true
    } else {
      failedFields.teachers = true
      overview.teachers = null
    }
    if (adminsRes.status === 'fulfilled' && adminsRes.value) {
      overview.admins = adminsRes.value.data?.total ?? null
      failedFields.admins = false
      Object.keys(actors).forEach(key => delete actors[key])
      for (const user of adminsRes.value.data?.items || []) actors[user.id] = user
      anyOk = true
    } else {
      failedFields.admins = true
      overview.admins = null
    }
    overview.users = [overview.students, overview.teachers, overview.admins].every(Number.isFinite)
      ? overview.students + overview.teachers + overview.admins
      : null

    if (coursesRes.status === 'fulfilled' && coursesRes.value) {
      overview.courses = coursesRes.value.data?.total ?? null
      failedFields.courses = false
      anyOk = true
    } else {
      failedFields.courses = true
      overview.courses = null
    }
    if (modulesRes.status === 'fulfilled' && modulesRes.value) {
      overview.modules = modulesRes.value.data?.total ?? null
      failedFields.modules = false
      anyOk = true
    } else {
      failedFields.modules = true
      overview.modules = null
    }
    if (problemsRes.status === 'fulfilled' && problemsRes.value) {
      overview.problems = problemsRes.value.data?.total ?? null
      failedFields.problems = false
      anyOk = true
    } else {
      failedFields.problems = true
      overview.problems = null
    }
    block.scale.failed = scaleHasFailure.value
    if (anyOk && !block.scale.failed) {
      block.scale.lastOkAt = now
      markUpdated(now)
    } else if (anyOk) {
      markUpdated(now)
    }
    block.scale.loading = false
  }

  if (attention) {
    let anyOk = false
    if (reviewsRes.status === 'fulfilled' && reviewsRes.value) {
      overview.pendingReviews = reviewsRes.value.data?.total ?? null
      failedFields.reviews = false
      anyOk = true
    } else {
      failedFields.reviews = true
      overview.pendingReviews = null
    }
    if (appealsRes.status === 'fulfilled' && appealsRes.value) {
      overview.pendingAppeals = appealsRes.value.data?.total ?? null
      failedFields.appeals = false
      anyOk = true
    } else {
      failedFields.appeals = true
      overview.pendingAppeals = null
    }
    if (coursesRes.status === 'fulfilled' && coursesRes.value) {
      overview.draftCourses = coursesRes.value.data?.summary?.draft ?? null
      failedFields.drafts = false
      anyOk = true
    } else {
      failedFields.drafts = true
      overview.draftCourses = null
    }
    block.attention.failed = failedFields.reviews || failedFields.appeals || failedFields.drafts
    if (anyOk) {
      if (!block.attention.failed) block.attention.lastOkAt = now
      markUpdated(now)
      adminContext.setPendingCounts({
        reviews: overview.pendingReviews,
        appeals: overview.pendingAppeals,
        drafts: overview.draftCourses,
      })
    }
    block.attention.loading = false
  }
}

let rawAuditItems = []

async function fetchAudit(ticket) {
  block.audit.loading = true
  try {
    const res = await accountAPI.audit({ page: 1, page_size: 100 })
    if (!isCurrent(ticket)) return
    rawAuditItems = Array.isArray(res.data?.items) ? res.data.items : []
    ledger.value = rawAuditItems.length ? buildLedger(rawAuditItems) : []
    block.audit.failed = false
    const now = new Date()
    block.audit.lastOkAt = now
    markUpdated(now)
  } catch {
    if (!isCurrent(ticket)) return
    block.audit.failed = true
  } finally {
    if (isCurrent(ticket)) block.audit.loading = false
  }
}

async function fetchHealth(ticket) {
  block.health.loading = true
  const [readyRes, aiRes] = await Promise.allSettled([
    client.get('/health/ready'),
    aiGradingAPI.getStatus(),
  ])
  if (!isCurrent(ticket)) return
  const now = new Date()
  let anyOk = false

  if (readyRes.status === 'fulfilled' && readyRes.value?.data?.checks) {
    const checks = readyRes.value.data.checks
    health.api = 'ok'
    health.mysql = checks.mysql === 'ok' ? 'ok' : 'error'
    health.redis = checks.redis === 'ok' ? 'ok' : 'error'
    failedFields.ready = false
    anyOk = true
  } else {
    const errChecks = readyRes.status === 'rejected' ? readyRes.reason?.response?.data?.checks : null
    if (errChecks) {
      health.api = 'ok'
      health.mysql = errChecks.mysql === 'ok' ? 'ok' : 'error'
      health.redis = errChecks.redis === 'ok' ? 'ok' : 'error'
      failedFields.ready = false
      anyOk = true
    } else {
      health.api = null
      health.mysql = null
      health.redis = null
      failedFields.ready = true
    }
  }

  if (aiRes.status === 'fulfilled' && aiRes.value?.data) {
    const aiData = aiRes.value.data
    health.ai = aiData.ready ? 'ready' : aiData.enabled ? 'degraded' : 'disabled'
    failedFields.ai = false
    anyOk = true
  } else {
    health.ai = null
    failedFields.ai = true
  }

  block.health.failed = failedFields.ready || failedFields.ai
  if (anyOk) {
    if (!block.health.failed) block.health.lastOkAt = now
    markUpdated(now)
  }
  block.health.loading = false
}

async function fetchUsage(ticket) {
  block.usage.loading = true
  try {
    const res = await adminPracticeAPI.getUsage()
    if (!isCurrent(ticket)) return
    const data = res.data || {}
    usage.submissions = Number.isFinite(data.submissions_today) ? data.submissions_today : null
    usage.tokens = Number.isFinite(data.ai_tokens_used) ? data.ai_tokens_used : null
    usage.budgetTokens = Number.isFinite(data.ai_budget_tokens) ? data.ai_budget_tokens : null
    usage.amount = Number.isFinite(data.ai_amount_used) ? data.ai_amount_used : null
    usage.queued = Number.isFinite(data.queue?.queued) ? data.queue.queued : null
    usage.running = Number.isFinite(data.queue?.running) ? data.queue.running : null
    usage.maxConcurrent = Number.isFinite(data.queue?.max_concurrent) ? data.queue.max_concurrent : null
    block.usage.failed = false
    const now = new Date()
    block.usage.lastOkAt = now
    markUpdated(now)
  } catch {
    if (!isCurrent(ticket)) return
    usage.submissions = null
    usage.tokens = null
    usage.budgetTokens = null
    usage.amount = null
    usage.queued = null
    usage.running = null
    usage.maxConcurrent = null
    block.usage.failed = true
  } finally {
    if (isCurrent(ticket)) block.usage.loading = false
  }
}

async function loadAll({ forceTerm = false } = {}) {
  const ticket = ++generation
  refreshing.value = true
  adminContext.load({ force: forceTerm, userId: auth.user?.id }).catch(() => {})
  await Promise.all([
    fetchScaleAndAttention(ticket),
    fetchAudit(ticket),
    fetchHealth(ticket),
    fetchUsage(ticket),
  ])
  if (isCurrent(ticket)) {
    // Re-resolve audit actor display names after admin list finishes.
    if (rawAuditItems.length) ledger.value = buildLedger(rawAuditItems)
    refreshing.value = false
  }
}

async function retryBlock(name) {
  const ticket = generation
  if (name === 'scale') {
    await fetchScaleAndAttention(ticket, { scale: true, attention: false })
    if (isCurrent(ticket) && rawAuditItems.length) ledger.value = buildLedger(rawAuditItems)
  } else if (name === 'attention') {
    await fetchScaleAndAttention(ticket, { scale: false, attention: true })
  } else if (name === 'audit') {
    await fetchAudit(ticket)
  } else if (name === 'health') {
    await fetchHealth(ticket)
  } else if (name === 'usage') {
    await fetchUsage(ticket)
  }
}

function go(path) {
  router.push(path)
}

function resetState() {
  rawAuditItems = []
  ledger.value = []
  lastUpdated.value = null
  Object.keys(actors).forEach(key => delete actors[key])
  Object.keys(overview).forEach(key => { overview[key] = null })
  Object.keys(health).forEach(key => { health[key] = null })
  Object.keys(usage).forEach(key => { usage[key] = null })
  Object.keys(failedFields).forEach(key => { failedFields[key] = false })
  Object.values(block).forEach(b => { b.loading = true; b.failed = false; b.lastOkAt = null })
}

watch(() => [auth.user?.id ?? null, auth.role ?? null], () => {
  resetState()
  loadAll({ forceTerm: true })
})

onMounted(() => loadAll())
onBeforeUnmount(() => { disposed = true; generation += 1 })
</script>

<template>
  <AppLayout content-mode="list">
    <div class="ws-page adm-dash">
      <header class="ws-page-head adm-dash-head">
        <div class="adm-dash-title-wrap">
          <h1 class="ws-page-title">管理概览</h1>
          <p class="ws-page-sub adm-dash-sub-desktop">{{ subtitleText }}</p>
          <p class="ws-page-sub adm-dash-sub-mobile">{{ lastUpdatedText }}</p>
        </div>
        <div class="ws-page-actions adm-dash-actions">
          <span class="adm-updated-at">{{ lastUpdatedText }}</span>
          <button
            type="button"
            class="ws-btn adm-refresh-btn"
            :class="{ 'is-spinning': refreshing }"
            :disabled="refreshing"
            :aria-label="refreshing ? '正在刷新概览' : '刷新概览'"
            @click="loadAll({ forceTerm: true })"
          >
            <AppIcon name="refresh" :size="15" aria-hidden="true" />
            <span class="adm-refresh-label-desktop">{{ refreshing ? '刷新中…' : '刷新概览' }}</span>
            <span class="adm-refresh-label-mobile">{{ refreshing ? '刷新中' : '刷新' }}</span>
          </button>
        </div>
      </header>

      <section class="adm-stats-strip" aria-label="平台规模">
        <div class="adm-stats-row">
          <div class="adm-stats-primary">
            <span v-for="stat in scaleStats" :key="stat.key" class="adm-stat-item">
              <span class="adm-stat-label">{{ stat.label }}</span>
              <strong class="adm-stat-value ws-mono" :class="{ 'is-unknown': stat.failed }">
                {{ statDisplay(stat.value, stat.failed, block.scale.loading) }}
              </strong>
              <span v-if="!stat.failed" class="adm-stat-unit">{{ stat.unit }}</span>
            </span>
          </div>
          <div class="adm-stats-roles">
            <template v-for="(item, idx) in roleBreakdown" :key="item.key">
              <span v-if="idx > 0" class="adm-dot" aria-hidden="true">·</span>
              <span>
                <span class="ws-mono">{{ statDisplay(item.value, item.failed, block.scale.loading) }}</span>{{ item.failed ? `（${item.label.replace(/^名/, '')}）` : ` ${item.label}` }}
              </span>
            </template>
          </div>
        </div>
        <div v-if="block.scale.failed" class="adm-block-error" role="alert">
          <span>
            部分平台规模统计读取失败。
            <template v-if="block.scale.lastOkAt">上次成功：{{ formatMonthDayClock(block.scale.lastOkAt) }}。</template>
          </span>
          <button type="button" class="ws-link" :disabled="block.scale.loading" @click="retryBlock('scale')">重试</button>
        </div>
      </section>

      <div class="adm-dash-grid">
        <div class="adm-dash-main">
          <section class="adm-section adm-section-attention" aria-labelledby="adm-attention-title">
            <header class="adm-section-head">
              <h2 id="adm-attention-title" class="ws-section-title">待处理事项</h2>
            </header>

            <div v-if="block.attention.failed" class="adm-block-error" role="alert">
              <span>
                {{ failedAttentionLabels.join('、') }} 统计暂不可用。
                <template v-if="block.attention.lastOkAt">上次成功：{{ formatMonthDayClock(block.attention.lastOkAt) }}。</template>
              </span>
              <button type="button" class="ws-link" :disabled="block.attention.loading" @click="retryBlock('attention')">重试</button>
            </div>

            <div class="ws-table-wrap adm-attention-table-wrap">
              <table class="ws-table adm-attention-table">
                <thead>
                  <tr>
                    <th scope="col">事项</th>
                    <th scope="col">数量</th>
                    <th scope="col">处理范围</th>
                    <th scope="col" class="is-actions">操作</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="item in attentionItems" :key="item.key" class="task-row" @click="go(item.to)">
                    <td class="adm-task-name">{{ item.label }}</td>
                    <td class="is-numeric" :class="{ 'is-unknown': item.failed }">
                      <template v-if="item.failed">未知</template>
                      <template v-else-if="Number.isFinite(item.count)">{{ num(item.count) }} {{ item.unit }}</template>
                      <template v-else>—</template>
                    </td>
                    <td class="ws-muted">{{ item.scope }}</td>
                    <td class="is-actions">
                      <RouterLink class="ws-link adm-inline-link" :to="item.to" @click.stop>
                        {{ item.actionLabel }}
                        <AppIcon name="chevron-right" :size="14" aria-hidden="true" />
                      </RouterLink>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>

            <ul class="adm-attention-mobile">
              <li v-for="item in attentionItems" :key="`${item.key}-m`">
                <RouterLink :to="item.to" class="adm-attention-mobile-row">
                  <span class="adm-attention-mobile-copy">
                    <strong>{{ item.label }}</strong>
                    <small>{{ item.scope }}</small>
                  </span>
                  <span class="adm-attention-mobile-val ws-mono" :class="{ 'is-unknown': item.failed }">
                    <template v-if="item.failed">未知</template>
                    <template v-else-if="Number.isFinite(item.count)">{{ num(item.count) }} {{ item.unit }}</template>
                    <template v-else>—</template>
                    <AppIcon name="chevron-right" :size="15" aria-hidden="true" />
                  </span>
                </RouterLink>
              </li>
            </ul>
          </section>

          <section class="adm-section adm-section-audit" aria-labelledby="adm-audit-title">
            <header class="adm-section-head">
              <h2 id="adm-audit-title" class="ws-section-title">最近变更</h2>
              <RouterLink class="ws-link adm-head-link" to="/admin/account-security">
                全部记录
              </RouterLink>
            </header>

            <div v-if="block.audit.failed" class="adm-block-error" role="alert">
              <span>
                暂无法读取变更记录（平台审计事件接口不可用）。
                <template v-if="block.audit.lastOkAt">上次成功：{{ formatMonthDayClock(block.audit.lastOkAt) }}。</template>
              </span>
              <button type="button" class="ws-link" :disabled="block.audit.loading" @click="retryBlock('audit')">重试</button>
            </div>

            <div v-if="block.audit.loading && !ledger.length && !block.audit.failed" class="adm-skeleton-list" aria-hidden="true">
              <div v-for="i in 3" :key="i" class="adm-skeleton-row">
                <span class="adm-skeleton-line is-wide"></span>
                <span class="adm-skeleton-line is-narrow"></span>
              </div>
            </div>
            <ol v-else-if="ledger.length" class="adm-audit-list">
              <li v-for="item in ledger" :key="item.key" class="adm-audit-row">
                <div class="adm-audit-copy">
                  <p class="adm-audit-title">
                    {{ item.title }}
                    <span v-if="item.count > 1" class="adm-audit-count ws-mono">{{ item.count }} {{ item.unit }}</span>
                  </p>
                  <p class="adm-audit-meta">{{ item.metaText }}</p>
                </div>
                <RouterLink class="ws-link adm-audit-action" :to="item.to">{{ item.linkLabel }}</RouterLink>
              </li>
            </ol>
            <p v-else-if="!block.audit.failed" class="adm-empty-note">暂无变更记录。平台级管理审计操作将显示在这里。</p>
          </section>
        </div>

        <aside class="adm-dash-rail" aria-label="服务运行状态与今日自主练习">
          <section class="adm-section adm-section-health" aria-labelledby="adm-health-title">
            <header class="adm-section-head">
              <h2 id="adm-health-title" class="ws-section-title">服务运行状态</h2>
            </header>

            <p
              class="ws-alert adm-mobile-health-banner"
              :class="{ 'is-danger': !block.health.loading && (failedFields.ready || coreOnline < 3) }"
              role="status"
            >
              {{ mobileHealthSummary }}
            </p>

            <div v-if="block.health.failed" class="adm-block-error" role="alert">
              <span>
                {{ failedFields.ready && failedFields.ai ? '健康检查与 AI 服务状态暂不可用。' : failedFields.ready ? '核心服务健康检查暂不可用。' : 'AI 评分服务状态暂不可用。' }}
                <template v-if="block.health.lastOkAt">上次成功：{{ formatMonthDayClock(block.health.lastOkAt) }}。</template>
              </span>
              <button type="button" class="ws-link" :disabled="block.health.loading" @click="retryBlock('health')">重试</button>
            </div>

            <dl class="adm-kv-list adm-health-list">
              <div v-for="row in healthRows" :key="row.key" class="adm-kv-row">
                <dt>{{ row.label }}</dt>
                <dd class="adm-state-text" :class="`is-${row.tone}`">{{ row.text }}</dd>
              </div>
            </dl>
            <div class="adm-usage-links">
              <RouterLink class="ws-link" to="/admin/monitoring">进入运行监控中心</RouterLink>
              <RouterLink class="ws-link" to="/admin/alerts">告警中心</RouterLink>
            </div>
          </section>

          <section class="adm-section adm-section-usage" aria-labelledby="adm-usage-title">
            <header class="adm-section-head">
              <h2 id="adm-usage-title" class="ws-section-title">今日自主练习</h2>
            </header>

            <div v-if="block.usage.failed" class="adm-block-error" role="alert">
              <span>
                练习用量与评测队列读取失败。
                <template v-if="block.usage.lastOkAt">上次成功：{{ formatMonthDayClock(block.usage.lastOkAt) }}。</template>
              </span>
              <button type="button" class="ws-link" :disabled="block.usage.loading" @click="retryBlock('usage')">重试</button>
            </div>

            <dl class="adm-kv-list">
              <div class="adm-kv-row">
                <dt>已提交</dt>
                <dd class="ws-mono" :class="{ 'is-unknown': block.usage.failed }">
                  <template v-if="Number.isFinite(usage.submissions)">{{ num(usage.submissions) }} 次</template>
                  <template v-else>{{ block.usage.loading ? '—' : '未知' }}</template>
                </dd>
              </div>
              <div class="adm-kv-row">
                <dt>评测队列</dt>
                <dd class="ws-mono" :class="{ 'is-unknown': block.usage.failed }">
                  <template v-if="Number.isFinite(usage.queued) || Number.isFinite(usage.running)">
                    {{ num(usage.queued) }} 排队 / {{ num(usage.running) }} 运行
                  </template>
                  <template v-else>{{ block.usage.loading ? '—' : '未知' }}</template>
                </dd>
              </div>
              <div class="adm-kv-row is-no-border">
                <dt>AI 用量</dt>
                <dd class="ws-mono" :class="{ 'is-unknown': block.usage.failed }">{{ aiUsageText }}</dd>
              </div>
            </dl>
            <div v-if="aiUsagePercent !== null" class="adm-usage-bar" role="progressbar" :aria-valuenow="aiUsagePercent" aria-valuemin="0" aria-valuemax="100" aria-label="今日 AI 用量占比">
              <span class="adm-usage-bar-fill" :style="{ width: `${aiUsagePercent}%` }"></span>
            </div>

            <div class="adm-usage-links">
              <RouterLink class="ws-link" to="/admin/practice/usage">查看用量</RouterLink>
              <RouterLink class="ws-link" to="/admin/practice/settings">练习设置</RouterLink>
            </div>
          </section>
        </aside>
      </div>
    </div>
  </AppLayout>
</template>

<style scoped>
.adm-dash {
  display: flex;
  flex-direction: column;
  gap: 0;
}

.adm-dash-head {
  align-items: flex-start;
  margin-bottom: 18px;
}

.adm-dash-title-wrap {
  min-width: 0;
}

.adm-dash-sub-mobile {
  display: none;
}

.adm-dash-actions {
  align-items: center;
  gap: 14px;
  padding-top: 4px;
}

.adm-updated-at {
  color: var(--ws-muted);
  font-size: var(--ws-secondary-size);
  white-space: nowrap;
}

.adm-refresh-label-mobile {
  display: none;
}

.adm-refresh-btn.is-spinning :deep(svg) {
  animation: adm-spin 0.9s linear infinite;
}

@keyframes adm-spin {
  to { transform: rotate(360deg); }
}

/* ── Horizontal inline stats strip ───────────────────────────────────── */
.adm-stats-strip {
  border-top: 1px solid var(--ws-border-strong);
  border-bottom: 1px solid var(--ws-border);
  padding: 14px 0;
}

.adm-stats-row {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px 24px;
}

.adm-stats-primary {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 10px 28px;
}

.adm-stat-item {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
}

.adm-stat-label {
  color: var(--ws-muted);
  font-size: var(--ws-secondary-size);
}

.adm-stat-value {
  color: var(--ws-ink);
  font-size: 20px;
  font-weight: 600;
  line-height: 1.1;
}

.adm-stat-unit {
  color: var(--ws-ink);
  font-size: var(--ws-body-size);
  font-weight: 500;
}

.adm-stats-roles {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  color: var(--ws-muted);
  font-size: var(--ws-secondary-size);
}

.adm-dot {
  color: var(--ws-border-strong);
}

.is-unknown {
  color: var(--ws-muted);
}

/* ── Two-column layout ───────────────────────────────────────────────── */
.adm-dash-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 320px;
  gap: 36px;
  align-items: start;
  padding-top: 28px;
}

.adm-dash-main {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 36px;
}

.adm-dash-rail {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 36px;
  padding-left: 32px;
  border-left: 1px solid var(--ws-border);
}

.adm-section-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 14px;
}

.adm-head-link {
  font-size: var(--ws-body-size);
  white-space: nowrap;
}

/* ── Per-block inline error ──────────────────────────────────────────── */
.adm-block-error {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  margin: 0 0 12px;
  padding: 9px 12px;
  border-left: 3px solid var(--ws-danger);
  border-radius: var(--ws-radius);
  background: var(--ws-danger-bg);
  color: #7a3028;
  font-size: var(--ws-secondary-size);
  line-height: 1.5;
}

.adm-stats-strip .adm-block-error {
  margin: 10px 0 0;
}

.adm-block-error .ws-link {
  flex: none;
  color: #7a3028;
  text-decoration: underline;
}

/* ── Attention table ─────────────────────────────────────────────────── */
.adm-attention-table tbody tr {
  cursor: pointer;
}

.adm-task-name {
  font-weight: 600;
  color: var(--ws-ink);
}

.adm-inline-link {
  justify-content: flex-end;
  font-size: var(--ws-secondary-size);
}

.adm-attention-mobile {
  display: none;
  list-style: none;
  margin: 0;
  padding: 0;
}

/* ── Audit ledger ────────────────────────────────────────────────────── */
.adm-audit-list {
  list-style: none;
  margin: 0;
  padding: 0;
  border-top: 1px solid var(--ws-border);
}

.adm-audit-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 15px 0;
  border-bottom: 1px solid var(--ws-border);
}

.adm-audit-copy {
  min-width: 0;
}

.adm-audit-title {
  margin: 0;
  color: var(--ws-ink);
  font-size: var(--ws-body-size);
  font-weight: 500;
  line-height: 1.45;
  overflow-wrap: anywhere;
}

.adm-audit-count {
  margin-left: 6px;
  color: var(--ws-muted);
  font-size: 12px;
  font-weight: 400;
}

.adm-audit-meta {
  margin: 4px 0 0;
  color: var(--ws-muted);
  font-size: var(--ws-secondary-size);
}

.adm-audit-action {
  flex: none;
  font-size: var(--ws-secondary-size);
  white-space: nowrap;
}

.adm-empty-note {
  margin: 0;
  padding: 20px 0;
  border-top: 1px solid var(--ws-border);
  color: var(--ws-muted);
  font-size: var(--ws-secondary-size);
}

.adm-skeleton-list {
  border-top: 1px solid var(--ws-border);
}

.adm-skeleton-row {
  display: grid;
  gap: 8px;
  padding: 16px 0;
  border-bottom: 1px solid var(--ws-border);
}

.adm-skeleton-line {
  height: 12px;
  border-radius: var(--ws-radius);
  background: #eceee9;
}

.adm-skeleton-line.is-wide { width: 58%; }
.adm-skeleton-line.is-narrow { width: 32%; }

/* ── Right rail key-value lists ──────────────────────────────────────── */
.adm-mobile-health-banner {
  display: none;
  margin: 0 0 12px;
}

.adm-kv-list {
  margin: 0;
  border-top: 1px solid var(--ws-border);
}

.adm-kv-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  padding: 13px 0;
  border-bottom: 1px solid var(--ws-border);
  font-size: var(--ws-body-size);
}

.adm-kv-row.is-no-border {
  border-bottom: 0;
  padding-bottom: 10px;
}

.adm-kv-row dt {
  color: var(--ws-ink);
  font-weight: 400;
}

.adm-kv-row dd {
  margin: 0;
  color: var(--ws-muted);
  font-size: var(--ws-secondary-size);
  text-align: right;
  white-space: nowrap;
}

.adm-state-text.is-ok { color: var(--ws-primary); }
.adm-state-text.is-warn { color: var(--ws-warning); }
.adm-state-text.is-danger { color: var(--ws-danger); }
.adm-state-text.is-muted { color: var(--ws-muted); }

.adm-usage-bar {
  height: 5px;
  width: 100%;
  border-radius: 999px;
  background: #e9ece7;
  overflow: hidden;
}

.adm-usage-bar-fill {
  display: block;
  height: 100%;
  background: var(--ws-primary);
  border-radius: 999px;
}

.adm-usage-links {
  display: flex;
  align-items: center;
  gap: 18px;
  margin-top: 18px;
  font-size: var(--ws-secondary-size);
}

/* ── Responsive ──────────────────────────────────────────────────────── */
@media (max-width: 1080px) {
  .adm-dash-grid {
    grid-template-columns: minmax(0, 1fr);
    gap: 28px;
    padding-top: 22px;
  }
  .adm-dash-rail {
    padding-left: 0;
    padding-top: 24px;
    border-left: 0;
    border-top: 1px solid var(--ws-border);
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 28px;
  }
}

@media (max-width: 720px) {
  .adm-dash-head {
    flex-direction: row;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    margin-bottom: 14px;
    padding-bottom: 14px;
    border-bottom: 1px solid var(--ws-border);
  }
  .adm-dash-actions {
    width: auto;
    padding-top: 0;
  }
  .adm-dash-sub-desktop,
  .adm-updated-at,
  .adm-refresh-label-desktop {
    display: none;
  }
  .adm-dash-sub-mobile {
    display: block;
    font-size: var(--ws-secondary-size);
  }
  .adm-refresh-label-mobile {
    display: inline;
  }
  .adm-stats-strip {
    order: 3;
    margin-top: 24px;
    border-top: 1px solid var(--ws-border);
    border-bottom: 0;
    padding: 18px 0 0;
  }
  .adm-stats-primary {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 12px 16px;
    width: 100%;
  }
  .adm-dash-grid {
    order: 1;
    padding-top: 6px;
    gap: 24px;
  }
  .adm-dash-main {
    display: contents;
  }
  .adm-section-attention {
    order: 1;
  }
  .adm-dash-rail {
    order: 2;
    grid-template-columns: 1fr;
    gap: 22px;
    padding-top: 20px;
  }
  .adm-section-audit {
    order: 3;
    padding-top: 20px;
    border-top: 1px solid var(--ws-border);
  }
  .adm-attention-table-wrap {
    display: none;
  }
  .adm-attention-mobile {
    display: block;
    border-top: 1px solid var(--ws-border);
  }
  .adm-attention-mobile-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    min-height: 60px;
    padding: 12px 0;
    border-bottom: 1px solid var(--ws-border);
    text-decoration: none;
  }
  .adm-attention-mobile-copy {
    display: flex;
    flex-direction: column;
    gap: 3px;
    min-width: 0;
  }
  .adm-attention-mobile-copy strong {
    color: var(--ws-ink);
    font-size: 15px;
    font-weight: 600;
  }
  .adm-attention-mobile-copy small {
    color: var(--ws-muted);
    font-size: var(--ws-secondary-size);
  }
  .adm-attention-mobile-val {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    color: var(--ws-primary);
    font-size: var(--ws-body-size);
    font-weight: 600;
    white-space: nowrap;
  }
  .adm-mobile-health-banner {
    display: block;
  }
  .adm-health-list {
    display: none;
  }
  .adm-audit-row {
    flex-direction: column;
    align-items: flex-start;
    gap: 6px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .adm-refresh-btn.is-spinning :deep(svg) {
    animation: none;
  }
}
</style>
