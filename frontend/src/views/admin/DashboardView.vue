<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'

import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import { useAuthStore } from '../../stores/auth.js'
import { usersAPI } from '../../api/users.js'
import { coursesAPI } from '../../api/courses.js'
import { experimentsAPI } from '../../api/experiments.js'
import { environmentsAPI } from '../../api/environments.js'
import { adminPracticeAPI } from '../../api/practice.js'
import { aiGradingAPI } from '../../api/aiGrading.js'
import { accountAPI } from '../../api/accountManagement.js'
import client from '../../api/client.js'

const router = useRouter()
const auth = useAuthStore()

const adminName = computed(() => (auth.user?.real_name || auth.user?.username || '管理员').slice(0, 8))
const now = new Date()
const todayText = `${new Intl.DateTimeFormat('zh-CN', {
  month: 'long', day: 'numeric',
}).format(now)} ${new Intl.DateTimeFormat('zh-CN', { weekday: 'long' }).format(now)}`
const numberFmt = new Intl.NumberFormat('zh-CN')
const clockFmt = new Intl.DateTimeFormat('zh-CN', {
  hour: '2-digit', minute: '2-digit', hour12: false,
})

const loading = ref(true)
const refreshing = ref(false)
const loadError = ref('')
const lastUpdated = ref(null)

const overview = reactive({
  students: null,
  teachers: null,
  admins: null,
  users: null,
  courses: null,
  publishedCourses: null,
  draftCourses: null,
  modules: null,
  publishedModules: null,
  environments: null,
  activeEnvironments: null,
  problems: null,
  publishedProblems: null,
  pendingReviews: null,
  pendingAppeals: null,
})

const health = reactive({ api: null, mysql: null, redis: null, ai: null })
const usage = reactive({
  submissions: null,
  tokens: null,
  amount: null,
  queued: null,
  running: null,
  maxConcurrent: null,
})
const ledger = ref([])
const auditTotal = ref(0)
const auditFailed = ref(false)
const actors = reactive({})

const metrics = computed(() => [
  {
    key: 'users',
    label: '平台用户',
    icon: 'user',
    value: overview.users,
    unit: '人',
    sub: overview.users == null ? '正在读取账号规模' : `${num(overview.students)} 学生 · ${num(overview.teachers)} 教师 · ${num(overview.admins)} 管理员`,
  },
  {
    key: 'courses',
    label: '课程总数',
    icon: 'course',
    value: overview.courses,
    unit: '门',
    sub: overview.courses == null ? '正在读取课程状态' : `已发布 ${num(overview.publishedCourses)} 门 · 草稿 ${num(overview.draftCourses)} 门`,
  },
  {
    key: 'modules',
    label: '实验模块',
    icon: 'experiment',
    value: overview.modules,
    unit: '个',
    sub: overview.modules == null
      ? '正在读取实验配置'
      : `已发布 ${num(overview.publishedModules)} 个 · 环境档位 ${num(overview.activeEnvironments)}/${num(overview.environments)} 启用`,
  },
  {
    key: 'practice',
    label: '练习题库',
    icon: 'code',
    value: overview.problems,
    unit: '道',
    sub: overview.problems == null ? '正在读取题库规模' : `已发布 ${num(overview.publishedProblems)} 道 · 支撑自主练习`,
  },
])

const attentionItems = computed(() => [
  {
    key: 'reviews',
    label: 'AI 评分待复核',
    sub: taskSub(overview.pendingReviews, '等待教师或管理员完成终审', '当前没有待复核的评分结果'),
    icon: 'brain',
    count: overview.pendingReviews,
    tone: taskTone(overview.pendingReviews, 'warning'),
    path: '/admin/ai-grading',
  },
  {
    key: 'appeals',
    label: '练习申诉待处理',
    sub: taskSub(overview.pendingAppeals, '学生对判题结果提出了申诉', '没有待处理的练习申诉'),
    icon: 'clipboard',
    count: overview.pendingAppeals,
    tone: taskTone(overview.pendingAppeals, 'warning'),
    path: '/admin/practice/appeals',
  },
  {
    key: 'drafts',
    label: '课程草稿待发布',
    sub: taskSub(overview.draftCourses, '课程已建立，尚未对学生发布', '所有课程均已发布或归档'),
    icon: 'course',
    count: overview.draftCourses,
    tone: taskTone(overview.draftCourses, 'neutral'),
    path: '/admin/courses',
  },
])

const attentionCount = computed(() => attentionItems.value.reduce((total, item) => (
  total + (Number.isFinite(item.count) ? item.count : 0)
), 0))

const coreStates = computed(() => [health.api, health.mysql, health.redis])
const coreOnline = computed(() => coreStates.value.filter((state) => state === 'ok').length)
const coreHealthy = computed(() => coreStates.value.every((state) => state === 'ok'))
const aiLabel = computed(() => {
  if (health.ai === 'ready') return 'AI 已就绪'
  if (health.ai === 'degraded') return 'AI 待完善'
  if (health.ai === 'disabled') return 'AI 未启用'
  return 'AI 检查中'
})
const serviceTitle = computed(() => {
  if (!lastUpdated.value && loading.value) return '正在检查服务'
  if (coreHealthy.value) return '核心服务运行正常'
  return '部分服务需要关注'
})
const serviceSummary = computed(() => (
  `${coreOnline.value}/3 核心服务在线 · ${aiLabel.value}`
))

const healthItems = computed(() => [
  { label: 'Web / API 服务', state: stateText(health.api), ok: health.api === 'ok', warn: health.api === 'error' },
  { label: 'MySQL 数据库', state: stateText(health.mysql), ok: health.mysql === 'ok', warn: health.mysql === 'error' },
  { label: 'Redis 缓存', state: stateText(health.redis), ok: health.redis === 'ok', warn: health.redis === 'error' },
  { label: 'AI 评分服务', state: aiLabel.value.replace('AI ', ''), ok: health.ai === 'ready', warn: health.ai === 'degraded' },
])

const lastUpdatedText = computed(() => (
  lastUpdated.value ? `更新于 ${formatClock(lastUpdated.value)}` : '等待同步'
))

const moduleGroups = [
  {
    label: '用户与教务',
    items: [
      { label: '用户管理', desc: '账号、角色与状态维护', path: '/admin/users', icon: 'user' },
      { label: '教务管理', desc: '学期、教学班与学生名单', path: '/admin/academics', icon: 'building' },
    ],
  },
  {
    label: '课程与实验',
    items: [
      { label: '课程管理', desc: '课程、章节与发布状态', path: '/admin/courses', icon: 'course' },
      { label: '实验管理', desc: '实验模块与共享运行模板', path: '/admin/experiments', icon: 'experiment' },
    ],
  },
  {
    label: '评分与练习',
    items: [
      { label: 'AI 评分复核', desc: '待复核结果与教师终审', path: '/admin/ai-grading', icon: 'brain' },
      { label: '练习题库', desc: '题目、判题方式与 AI 额度', path: '/admin/practice/problems', icon: 'code' },
    ],
  },
  {
    label: '平台治理',
    items: [
      { label: '环境档位', desc: '受控包目录与不可变环境', path: '/admin/environments', icon: 'server' },
      { label: '系统日志', desc: 'API 与判题 Worker 运行记录', path: '/admin/logs', icon: 'assignment' },
    ],
  },
]

const ACTION_META = {
  'practice.settings_updated': { label: '练习设置已更新', unit: '次', icon: 'settings', tone: 'accent' },
  'practice.ai_bulk_configure': { label: '批量配置 AI 评分', unit: '题', icon: 'brain', tone: 'info' },
  'offering.experiment.release': { label: '发布课程实验', unit: '项', icon: 'experiment', tone: 'success' },
  'practice.problem_published': { label: '练习题已发布', unit: '道', icon: 'code', tone: 'success' },
  'practice.problem_created': { label: '新建练习题', unit: '道', icon: 'plus', tone: 'accent' },
  'practice.bank_imported': { label: '题库批量导入', unit: '次', icon: 'upload', tone: 'accent' },
  'gradebook.bind': { label: '成绩册已绑定', unit: '次', icon: 'chart', tone: 'info' },
  'offering.task.copy': { label: '复制教学任务', unit: '项', icon: 'copy', tone: 'neutral' },
  'offering.update': { label: '授课安排已更新', unit: '次', icon: 'calendar', tone: 'neutral' },
  'class.members_change': { label: '班级成员已调整', unit: '次', icon: 'user', tone: 'neutral' },
  'password.cli_reset': { label: '账号密码已重置', unit: '次', icon: 'lock', tone: 'warning' },
}

function num(value) {
  return Number.isFinite(value) ? numberFmt.format(value) : '—'
}

function taskSub(value, activeText, clearText) {
  if (value == null) return loading.value ? '正在读取待办数据' : '数据暂不可用'
  return value ? activeText : clearText
}

function taskTone(value, activeTone) {
  if (value == null) return 'unknown'
  return value ? activeTone : 'clear'
}

function money(value) {
  return Number.isFinite(value) ? `¥${Number(value).toFixed(2)}` : '—'
}

function stateText(value) {
  if (value === 'ok') return '正常'
  if (value === 'error') return '异常'
  return loading.value ? '检查中' : '未知'
}

function formatClock(value) {
  return clockFmt.format(value)
}

function formatWhen(value) {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '—'
  const now = new Date()
  const startOfDay = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime()
  const days = Math.round((startOfDay(now) - startOfDay(date)) / 86400000)
  const clock = clockFmt.format(date)
  if (days === 0) return `今天 ${clock}`
  if (days === 1) return `昨天 ${clock}`
  return `${date.getMonth() + 1}.${String(date.getDate()).padStart(2, '0')} ${clock}`
}

function eventDetail(event) {
  const target = event.target_id ? `#${event.target_id}` : ''
  let detail = event.reason || ''
  if (event.action === 'practice.settings_updated') {
    const mode = event.changes?.grading_mode
    detail = mode === 'ai' ? '评分方式切换为 AI 评分' : mode === 'deterministic' ? '评分方式切换为确定性判题' : '练习评分与额度设置已调整'
  } else if (event.action === 'practice.ai_bulk_configure') {
    detail = '为练习题启用 AI 判题'
  } else if (event.action === 'offering.experiment.release') {
    detail = `教学班 ${target} 的实验已发布`
  } else if (!detail) {
    detail = `${event.target_type || '对象'} ${target}`.trim()
  }
  return detail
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
    }
  }
  return [...groups.values()]
    .sort((a, b) => String(b.latest || '').localeCompare(String(a.latest || '')))
    .slice(0, 6)
    .map((event) => {
      const meta = ACTION_META[event.action] || {
        label: event.action || '管理操作',
        unit: '次',
        icon: 'settings',
        tone: 'neutral',
      }
      const actor = actors[event.actor_id]
      const item = {
        key: `${event.action}-${event.target_type}-${event.target_id}`,
        action: event.action,
        label: meta.label,
        icon: meta.icon,
        tone: meta.tone,
        count: event.count,
        meta,
        target_id: event.target_id,
        target_type: event.target_type,
        reason: event.reason,
        changes: event.changes,
        detail: '',
        actor: actor?.real_name || actor?.username || (event.actor_id ? `账号 #${event.actor_id}` : '系统'),
        time: formatWhen(event.latest || event.created_at),
        latest: event.latest,
      }
      item.detail = eventDetail(item)
      return item
    })
}

async function load({ silent = false } = {}) {
  if (!silent) loading.value = true
  refreshing.value = true
  loadError.value = ''
  try {
    const results = await Promise.allSettled([
      usersAPI.list({ page: 1, page_size: 1, role: 'student' }),
      usersAPI.list({ page: 1, page_size: 1, role: 'teacher' }),
      usersAPI.list({ page: 1, page_size: 100, role: 'admin' }),
      coursesAPI.list({ page: 1, page_size: 1 }),
      experimentsAPI.listModules({ page: 1, page_size: 1 }),
      environmentsAPI.listProfiles(),
      adminPracticeAPI.listProblems({ page: 1, page_size: 1 }),
      adminPracticeAPI.listAppeals({ page: 1, page_size: 1, status: 'pending' }),
      aiGradingAPI.listGrades({ page: 1, page_size: 1, status: 'review_required' }),
      accountAPI.audit({ page: 1, page_size: 100 }),
      client.get('/health/ready'),
      aiGradingAPI.getStatus(),
      adminPracticeAPI.getUsage(),
    ])
    const data = (index) => (results[index].status === 'fulfilled' ? results[index].value.data : null)
    const failed = results.filter((result) => result.status === 'rejected').length

    const studentData = data(0)
    const teacherData = data(1)
    const adminData = data(2)
    overview.students = studentData?.total ?? null
    overview.teachers = teacherData?.total ?? null
    overview.admins = adminData?.total ?? null
    overview.users = [overview.students, overview.teachers, overview.admins].every(Number.isFinite)
      ? overview.students + overview.teachers + overview.admins
      : null
    Object.keys(actors).forEach((key) => delete actors[key])
    for (const user of adminData?.items || []) actors[user.id] = user

    const courseData = data(3)
    overview.courses = courseData?.total ?? null
    overview.publishedCourses = courseData?.summary?.published ?? null
    overview.draftCourses = courseData?.summary?.draft ?? null

    const moduleData = data(4)
    const moduleItems = moduleData?.items || []
    overview.modules = moduleData ? (moduleData.total ?? moduleItems.length) : null
    overview.publishedModules = moduleData
      ? moduleItems.filter((item) => item.status === 'published').length
      : null

    const environmentData = data(5)
    if (Array.isArray(environmentData)) {
      overview.environments = environmentData.length
      overview.activeEnvironments = environmentData.filter((item) => item.status === 'active').length
    }

    const problemData = data(6)
    overview.problems = problemData?.total ?? null
    overview.publishedProblems = problemData?.summary?.published ?? null

    const appealData = data(7)
    overview.pendingAppeals = appealData?.total ?? null

    const gradeData = data(8)
    overview.pendingReviews = gradeData?.total ?? null

    const auditData = data(9)
    ledger.value = auditData?.items?.length ? buildLedger(auditData.items) : []
    auditTotal.value = auditData?.total ?? 0
    auditFailed.value = results[9].status === 'rejected'

    const readyData = data(10)
    if (readyData?.checks) {
      health.api = 'ok'
      health.mysql = readyData.checks.mysql === 'ok' ? 'ok' : 'error'
      health.redis = readyData.checks.redis === 'ok' ? 'ok' : 'error'
    } else {
      health.api = results[10].status === 'rejected' ? 'error' : null
      health.mysql = results[10].status === 'rejected' ? 'error' : null
      health.redis = results[10].status === 'rejected' ? 'error' : null
    }
    const aiData = data(11)
    if (aiData) health.ai = aiData.ready ? 'ready' : aiData.enabled ? 'degraded' : 'disabled'
    else health.ai = results[11].status === 'rejected' ? 'degraded' : null

    const usageData = data(12)
    usage.submissions = usageData?.submissions_today ?? null
    usage.tokens = usageData?.ai_tokens_used ?? null
    usage.amount = usageData?.ai_amount_used ?? null
    usage.queued = usageData?.queue?.queued ?? null
    usage.running = usageData?.queue?.running ?? null
    usage.maxConcurrent = usageData?.queue?.max_concurrent ?? null

    if (failed === results.length) {
      loadError.value = '无法读取平台概览数据，请检查 API 服务后重试。'
    } else if (failed > results.length / 2) {
      loadError.value = '部分概览数据暂时不可用，已展示可读取的内容。'
    }
    if (failed < results.length) lastUpdated.value = new Date()
  } catch (error) {
    loadError.value = error?.response?.data?.detail?.message || '概览数据加载失败，请稍后重试。'
  } finally {
    loading.value = false
    refreshing.value = false
  }
}

function go(path) {
  router.push(path)
}

onMounted(load)
</script>

<template>
  <AppLayout content-mode="list">
    <div class="admin-home">
      <header class="admin-head">
        <div class="head-copy">
          <p class="eyebrow">平台运营</p>
          <h1>管理概览</h1>
          <p class="lead">
            {{ adminName }}，{{ todayText }}。平台现有
            <strong class="num">{{ num(overview.users) }}</strong> 位用户、
            <strong class="num">{{ num(overview.courses) }}</strong> 门课程。
            <template v-if="attentionCount > 0">
              还有 <strong class="attention-text">{{ attentionCount }}</strong> 项待办需要处理。
            </template>
            <template v-else-if="overview.users != null">当前没有需要立即处理的事项。</template>
          </p>
        </div>
        <div class="head-side">
          <div class="service-chip" :class="{ 'is-alert': lastUpdated && !coreHealthy }" role="status" aria-live="polite">
            <span class="service-dot" aria-hidden="true"></span>
            <div class="service-copy">
              <strong>{{ serviceTitle }}</strong>
              <small>{{ serviceSummary }}</small>
            </div>
          </div>
          <div class="head-actions">
            <button
              type="button"
              class="btn btn-ghost btn-icon refresh-btn"
              :class="{ 'is-spinning': refreshing }"
              :aria-label="refreshing ? '正在刷新概览' : '刷新概览数据'"
              :disabled="loading || refreshing"
              @click="load({ silent: true })"
            >
              <AppIcon name="refresh" :size="16" aria-hidden="true" />
            </button>
            <button type="button" class="btn btn-primary" @click="go('/admin/users')">
              用户管理
              <AppIcon name="arrow-right" :size="15" aria-hidden="true" />
            </button>
          </div>
        </div>
      </header>

      <div v-if="loadError" class="error-panel" role="alert">
        <div class="grow">
          <p class="e-title">概览数据未能完整加载</p>
          <p class="e-body">{{ loadError }}</p>
        </div>
        <button type="button" class="btn btn-secondary btn-sm" @click="load()">重试</button>
      </div>

      <section class="metric-strip" aria-label="平台规模">
        <div v-for="metric in metrics" :key="metric.key" class="metric">
          <div class="metric-top">
            <span class="m-label">{{ metric.label }}</span>
            <AppIcon class="m-icon" :name="metric.icon" :size="15" aria-hidden="true" />
          </div>
          <div class="m-line">
            <strong class="m-value">{{ metric.value == null ? '—' : num(metric.value) }}</strong>
            <span class="m-unit">{{ metric.unit }}</span>
          </div>
          <span class="m-sub">{{ metric.sub }}</span>
        </div>
      </section>

      <div class="dashboard-columns">
        <div class="main-column">
          <section class="panel changes-panel" aria-labelledby="changes-title">
          <header class="panel-head">
            <div class="ph-label">
              <span class="eyebrow">Audit ledger</span>
              <h2 id="changes-title">最近变更</h2>
            </div>
            <button type="button" class="quiet-link" @click="go('/admin/account-security')">
              全部记录
              <AppIcon name="chevron-right" :size="14" aria-hidden="true" />
            </button>
          </header>

          <div v-if="loading && !ledger.length" class="ledger-skeleton" aria-hidden="true">
            <div v-for="i in 4" :key="i" class="skeleton-row">
              <span class="skeleton skeleton-icon"></span>
              <span class="skeleton skeleton-line"></span>
              <span class="skeleton skeleton-meta"></span>
            </div>
          </div>
          <ol v-else-if="ledger.length" class="ledger">
            <li v-for="item in ledger" :key="item.key" class="ledger-row">
              <span class="ledger-icon" :class="'tone-' + item.tone">
                <AppIcon :name="item.icon" :size="16" aria-hidden="true" />
              </span>
              <div class="ledger-main">
                <p class="ledger-title">
                  {{ item.label }}
                  <span v-if="item.count > 1" class="ledger-count">{{ item.count }} {{ item.meta.unit }}</span>
                </p>
                <p class="ledger-detail">{{ item.detail }}</p>
              </div>
              <div class="ledger-meta">
                <span class="ledger-actor">{{ item.actor }}</span>
                <time :datetime="item.latest">{{ item.time }}</time>
              </div>
            </li>
          </ol>
          <div v-else class="empty compact">
            <span class="empty-mark"><AppIcon :name="auditFailed ? 'warning' : 'check'" :size="20" aria-hidden="true" /></span>
            <h3>{{ auditFailed ? '暂无法读取变更记录' : '暂无变更记录' }}</h3>
            <p>{{ auditFailed ? '审计事件接口暂时不可用，请稍后刷新。' : '管理操作发生后会记录在这里。' }}</p>
          </div>
          <div v-if="auditTotal" class="ledger-foot">
            <span>共记录 <strong class="num">{{ num(auditTotal) }}</strong> 条管理操作</span>
            <span class="ledger-foot-note">数据来自管理审计事件</span>
          </div>
        </section>

          <section class="panel modules-panel" aria-labelledby="modules-title">
            <header class="panel-head">
              <div class="ph-label">
                <span class="eyebrow">Directory</span>
                <h2 id="modules-title">管理模块</h2>
              </div>
              <span class="panel-meta">按职责分组</span>
            </header>
            <div class="module-grid">
              <div v-for="group in moduleGroups" :key="group.label" class="module-group">
                <h3>{{ group.label }}</h3>
                <RouterLink v-for="entry in group.items" :key="entry.path" :to="entry.path" class="module-link">
                  <span class="module-icon"><AppIcon :name="entry.icon" :size="16" aria-hidden="true" /></span>
                  <span class="module-copy">
                    <strong>{{ entry.label }}</strong>
                    <small>{{ entry.desc }}</small>
                  </span>
                  <AppIcon name="chevron-right" :size="14" class="module-arrow" aria-hidden="true" />
                </RouterLink>
              </div>
            </div>
          </section>
        </div>

        <aside class="side-column" aria-label="待办与运行状态">
          <section class="panel task-panel" aria-labelledby="tasks-title">
            <header class="panel-head">
              <div class="ph-label">
                <span class="eyebrow">Attention</span>
                <h2 id="tasks-title">待办与提醒</h2>
              </div>
              <span v-if="attentionCount > 0" class="attention-total">{{ attentionCount }}</span>
            </header>
            <div class="task-list">
              <button
                v-for="task in attentionItems"
                :key="task.key"
                type="button"
                class="task-row"
                @click="go(task.path)"
              >
                <span class="task-state" :class="'tone-' + task.tone" aria-hidden="true"></span>
                <span class="task-main">
                  <strong>{{ task.label }}</strong>
                  <small>{{ task.sub }}</small>
                </span>
                <span class="task-count" :class="{ 'has-count': task.count > 0, 'is-alert': task.count > 0 && task.tone === 'warning' }">
                  {{ task.count == null ? '—' : num(task.count) }}
                </span>
                <AppIcon name="chevron-right" :size="14" class="task-arrow" aria-hidden="true" />
              </button>
            </div>
          </section>

          <section class="panel health-panel" aria-labelledby="health-title">
            <header class="panel-head">
              <div class="ph-label">
                <span class="eyebrow">Runtime</span>
                <h2 id="health-title">运行状态</h2>
              </div>
              <span class="panel-meta">{{ lastUpdatedText }}</span>
            </header>
            <ul class="health-list">
              <li v-for="item in healthItems" :key="item.label" class="health-row">
                <span class="health-name">{{ item.label }}</span>
                <span class="health-state" :class="item.ok ? 'is-ok' : item.warn ? 'is-warn' : 'is-waiting'">
                  <span class="dot" aria-hidden="true"></span>{{ item.state }}
                </span>
              </li>
            </ul>
          </section>

          <section class="panel usage-panel" aria-labelledby="usage-title">
            <header class="panel-head">
              <div class="ph-label">
                <span class="eyebrow">Practice runtime</span>
                <h2 id="usage-title">练习运行</h2>
              </div>
              <span class="panel-meta">今日</span>
            </header>
            <dl class="usage-list">
              <div class="usage-row">
                <dt>今日提交</dt>
                <dd>{{ usage.submissions == null ? '—' : num(usage.submissions) }} <small>次</small></dd>
              </div>
              <div class="usage-row">
                <dt>AI 评分用量</dt>
                <dd>{{ usage.tokens == null ? '—' : num(usage.tokens) }} <small>tokens · {{ money(usage.amount) }}</small></dd>
              </div>
              <div class="usage-row">
                <dt>判题队列</dt>
                <dd>{{ usage.queued == null ? '—' : num(usage.queued) }} 排队 · {{ usage.running == null ? '—' : num(usage.running) }} 运行</dd>
              </div>
            </dl>
            <div class="usage-foot">
              <span>并发上限 {{ usage.maxConcurrent == null ? '—' : num(usage.maxConcurrent) }}</span>
              <button type="button" class="quiet-link" @click="go('/admin/practice/usage')">
                查看用量
                <AppIcon name="chevron-right" :size="14" aria-hidden="true" />
              </button>
            </div>
          </section>
        </aside>
      </div>
    </div>
  </AppLayout>
</template>

<style scoped>
.admin-home {
  width: min(1480px, 100%);
  margin: 0 auto;
  display: flex;
  flex-direction: column;
  gap: var(--space-6);
  padding-bottom: var(--space-6);
}

/* ── Page head ──────────────────────────────────────────────────────── */
.admin-head {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: var(--space-8);
  align-items: end;
  padding-top: var(--space-1);
}
.head-copy { min-width: 0; }
.eyebrow {
  margin: 0;
  color: var(--accent);
  font-family: var(--font-mono);
  font-size: var(--text-xs);
  font-weight: 500;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}
.head-copy h1 {
  margin: 6px 0 0;
  font-family: var(--font-display);
  font-size: 32px;
  font-weight: 600;
  line-height: 1.18;
  letter-spacing: -0.02em;
}
.lead {
  max-width: 78ch;
  margin: 8px 0 0;
  color: var(--muted);
  font-size: var(--text-md);
}
.lead strong { color: var(--fg); font-weight: 600; }
.lead .num { font-family: var(--font-mono); font-variant-numeric: tabular-nums; }
.lead .attention-text { color: var(--warning); }

.head-side {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: var(--space-3);
}
.service-chip {
  min-width: 236px;
  display: flex;
  align-items: center;
  gap: var(--space-3);
  padding: 9px 13px;
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  background: var(--surface);
}
.service-dot {
  width: 8px;
  height: 8px;
  flex: none;
  border-radius: 50%;
  background: var(--success);
  box-shadow: 0 0 0 3px var(--success-bg);
}
.service-chip.is-alert .service-dot {
  background: var(--warning);
  box-shadow: 0 0 0 3px var(--warning-bg);
}
.service-copy { min-width: 0; display: flex; flex-direction: column; gap: 1px; }
.service-copy strong { font-size: var(--text-sm); font-weight: 600; color: var(--fg); }
.service-copy small { color: var(--muted); font-size: var(--text-xs); white-space: nowrap; }
.head-actions { display: flex; align-items: center; gap: var(--space-2); }
.refresh-btn { color: var(--muted); }
.refresh-btn:hover { color: var(--fg); }
.refresh-btn.is-spinning :deep(svg) { animation: spin 0.9s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }

/* ── Metric strip ───────────────────────────────────────────────────── */
.admin-home .metric-strip {
  grid-template-columns: repeat(4, minmax(0, 1fr));
}
.admin-home .metric {
  min-height: 92px;
  justify-content: center;
  padding: 14px 18px;
}
.metric-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
}
.m-label {
  color: var(--muted);
  font-family: var(--font-mono);
  font-size: var(--text-xs);
  letter-spacing: 0.04em;
}
.m-icon { color: var(--faint); }
.m-line { display: flex; align-items: baseline; gap: 4px; margin-top: 8px; }
.m-value {
  font-family: var(--font-mono);
  font-size: 27px;
  font-weight: 600;
  line-height: 1;
  letter-spacing: -0.03em;
  font-variant-numeric: tabular-nums;
}
.m-unit { color: var(--faint); font-size: var(--text-xs); }
.m-sub {
  margin-top: 7px;
  overflow: hidden;
  color: var(--muted);
  font-size: var(--text-xs);
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* ── Main columns ───────────────────────────────────────────────────── */
.dashboard-columns {
  display: grid;
  grid-template-columns: minmax(0, 1.55fr) minmax(320px, 0.85fr);
  gap: var(--space-4);
  align-items: start;
}
.main-column,
.side-column {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
}
.panel-head {
  min-height: 58px;
  padding: 12px 18px;
}
.ph-label { min-width: 0; gap: 3px; }
.ph-label h2 {
  font-family: var(--font-display);
  font-size: var(--text-2xl);
  line-height: 1.25;
}
.quiet-link {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  min-height: 30px;
  padding: 0 4px;
  border: 0;
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--muted);
  font-size: var(--text-sm);
  white-space: nowrap;
}
.quiet-link:hover { color: var(--accent); }

/* ── Ledger ─────────────────────────────────────────────────────────── */
.changes-panel { display: flex; flex-direction: column; }
.ledger { list-style: none; margin: 0; padding: 0; flex: 1; }
.ledger-row {
  display: grid;
  grid-template-columns: 34px minmax(0, 1fr) auto;
  gap: var(--space-3);
  align-items: start;
  min-height: 64px;
  padding: 13px 18px;
}
.ledger-row + .ledger-row { border-top: 1px solid var(--border); }
.ledger-icon {
  width: 32px;
  height: 32px;
  display: grid;
  place-items: center;
  border-radius: var(--radius-md);
  background: var(--surface-sunken);
  color: var(--muted);
}
.ledger-icon.tone-accent { background: var(--accent-faint); color: var(--accent); }
.ledger-icon.tone-info { background: var(--info-bg); color: var(--info); }
.ledger-icon.tone-success { background: var(--success-bg); color: var(--success); }
.ledger-icon.tone-warning { background: var(--warning-bg); color: var(--warning); }
.ledger-main { min-width: 0; }
.ledger-title {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 1px 0 0;
  color: var(--fg);
  font-size: var(--text-md);
  font-weight: 500;
}
.ledger-count {
  flex: none;
  padding: 1px 6px;
  border-radius: var(--radius-sm);
  background: var(--surface-sunken);
  color: var(--muted);
  font-family: var(--font-mono);
  font-size: var(--text-xs);
  font-weight: 500;
}
.ledger-detail {
  margin: 3px 0 0;
  overflow: hidden;
  color: var(--muted);
  font-size: var(--text-xs);
  text-overflow: ellipsis;
  white-space: nowrap;
}
.ledger-meta {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 3px;
  padding-top: 1px;
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: var(--text-xs);
  white-space: nowrap;
}
.ledger-actor { color: var(--muted); }
.ledger-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  margin-top: auto;
  padding: 9px 18px;
  border-top: 1px solid var(--border);
  color: var(--muted);
  font-size: var(--text-xs);
}
.ledger-foot .num { color: var(--fg); font-family: var(--font-mono); font-weight: 500; }
.ledger-foot-note { color: var(--faint); font-family: var(--font-mono); font-size: var(--text-xs); }
.ledger-skeleton { padding: 6px 0; }
.skeleton-row {
  display: grid;
  grid-template-columns: 34px minmax(0, 1fr) 120px;
  gap: var(--space-3);
  align-items: center;
  min-height: 64px;
  padding: 0 18px;
}
.skeleton-row + .skeleton-row { border-top: 1px solid var(--border); }
.skeleton-icon { width: 32px; height: 32px; border-radius: var(--radius-md); }
.skeleton-line { height: 12px; max-width: 300px; }
.skeleton-meta { height: 10px; }
.empty.compact { padding: 38px 24px; }
.empty.compact .empty-mark { width: 38px; height: 38px; }

/* ── Side column ────────────────────────────────────────────────────── */
.task-panel { flex: 0 0 auto; }
.attention-total {
  min-width: 22px;
  height: 22px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 0 7px;
  border-radius: var(--radius-sm);
  background: var(--warning-bg);
  color: var(--warning);
  font-family: var(--font-mono);
  font-size: var(--text-xs);
  font-weight: 600;
}
.task-list { display: flex; flex-direction: column; }
.task-row {
  width: 100%;
  min-height: 60px;
  display: grid;
  grid-template-columns: 8px minmax(0, 1fr) auto 14px;
  gap: var(--space-3);
  align-items: center;
  padding: 11px 18px;
  border: 0;
  border-radius: 0;
  background: transparent;
  color: var(--fg);
  text-align: left;
}
.task-row + .task-row { border-top: 1px solid var(--border); }
.task-row:hover { background: var(--surface-sunken); }
.task-row:hover .task-arrow { color: var(--accent); transform: translateX(2px); }
.task-state { width: 8px; height: 8px; border-radius: 50%; background: var(--faint); }
.task-state.tone-warning { background: var(--warning); box-shadow: 0 0 0 3px var(--warning-bg); }
.task-state.tone-neutral { background: var(--info); box-shadow: 0 0 0 3px var(--info-bg); }
.task-state.tone-clear { background: var(--success); box-shadow: 0 0 0 3px var(--success-bg); }
.task-main { min-width: 0; display: flex; flex-direction: column; gap: 2px; }
.task-main strong { overflow: hidden; font-size: var(--text-base); font-weight: 500; text-overflow: ellipsis; white-space: nowrap; }
.task-main small { overflow: hidden; color: var(--muted); font-size: var(--text-xs); text-overflow: ellipsis; white-space: nowrap; }
.task-count {
  min-width: 22px;
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 17px;
  font-weight: 600;
  text-align: right;
  font-variant-numeric: tabular-nums;
}
.task-count.has-count { color: var(--fg); }
.task-count.is-alert { color: var(--warning); }
.task-arrow { color: var(--faint); transition: color 120ms ease, transform 120ms ease; }

.health-panel { flex: 1; }
.panel-meta {
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: var(--text-xs);
  white-space: nowrap;
}
.health-list { list-style: none; margin: 0; padding: 4px 0; }
.health-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-4);
  min-height: 38px;
  padding: 0 18px;
}
.health-name { color: var(--muted); font-size: var(--text-xs); }
.health-state {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--faint);
  font-size: var(--text-xs);
  white-space: nowrap;
}
.health-state .dot { width: 6px; height: 6px; border-radius: 50%; background: currentColor; }
.health-state.is-ok { color: var(--success); }
.health-state.is-warn { color: var(--warning); }

/* ── Practice runtime ───────────────────────────────────────────────── */
.usage-list { margin: 0; padding: 5px 0 2px; }
.usage-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: var(--space-4);
  min-height: 36px;
  padding: 0 18px;
}
.usage-row dt { color: var(--muted); font-size: var(--text-xs); }
.usage-row dd {
  margin: 0;
  color: var(--fg);
  font-family: var(--font-mono);
  font-size: var(--text-base);
  font-weight: 500;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.usage-row dd small { color: var(--faint); font-size: 10px; font-weight: 400; }
.usage-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  padding: 7px 18px 9px;
  border-top: 1px solid var(--border);
  color: var(--faint);
  font-size: var(--text-xs);
}
.usage-foot .quiet-link { min-height: 24px; }

/* ── Module directory ───────────────────────────────────────────────── */
.modules-panel { overflow: hidden; }
.module-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  column-gap: var(--space-6);
  padding: 4px 18px 14px;
}
.module-group {
  min-width: 0;
  padding-top: 10px;
  border-top: 1px solid var(--border);
}
.module-group h3 {
  margin: 0 0 2px;
  color: var(--muted);
  font-family: var(--font-mono);
  font-size: var(--text-xs);
  font-weight: 500;
  letter-spacing: 0.05em;
}
.module-link {
  display: grid;
  grid-template-columns: 30px minmax(0, 1fr) 14px;
  gap: var(--space-3);
  align-items: center;
  min-height: 54px;
  padding: 7px 6px;
  border-radius: var(--radius-md);
  color: var(--fg);
  text-decoration: none;
  transition: background 120ms ease;
}
.module-link + .module-link { border-top: 1px solid var(--border); }
.module-link:hover { background: var(--surface-sunken); }
.module-link:hover .module-arrow { color: var(--accent); transform: translateX(2px); }
.module-icon {
  width: 30px;
  height: 30px;
  display: grid;
  place-items: center;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--surface);
  color: var(--muted);
}
.module-link:hover .module-icon { border-color: var(--border-strong); color: var(--accent); }
.module-copy { min-width: 0; display: flex; flex-direction: column; gap: 2px; }
.module-copy strong { font-size: var(--text-base); font-weight: 500; }
.module-copy small {
  overflow: hidden;
  color: var(--muted);
  font-size: var(--text-xs);
  text-overflow: ellipsis;
  white-space: nowrap;
}
.module-arrow { color: var(--faint); transition: color 120ms ease, transform 120ms ease; }

/* ── Responsive ─────────────────────────────────────────────────────── */
@media (max-width: 1180px) {
  .dashboard-columns { grid-template-columns: minmax(0, 1.35fr) minmax(300px, 0.85fr); }
  .module-grid { column-gap: var(--space-5); }
}
@media (max-width: 1024px) {
  .admin-home .metric-strip { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .admin-home .metric:nth-child(2) { border-right: 0; }
  .admin-home .metric:nth-child(-n+2) { border-bottom: 1px solid var(--border); }
  .dashboard-columns { grid-template-columns: 1fr; }
  .side-column { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); align-items: start; }
  .usage-panel { grid-column: 1 / -1; }
}
@media (max-width: 820px) {
  .admin-head { grid-template-columns: 1fr; align-items: start; gap: var(--space-4); }
  .head-side { flex-direction: row; align-items: center; justify-content: space-between; flex-wrap: wrap; }
  .service-chip { min-width: 0; }
  .head-copy h1 { font-size: var(--text-3xl); }
  .side-column { grid-template-columns: 1fr; }
  .usage-panel { grid-column: auto; }
}
@media (max-width: 560px) {
  .admin-home .metric-strip { grid-template-columns: 1fr; }
  .admin-home .metric { border-right: 0; border-bottom: 1px solid var(--border); }
  .admin-home .metric:last-child { border-bottom: 0; }
  .head-side { align-items: flex-start; flex-direction: column; }
  .head-actions { width: 100%; }
  .head-actions .btn { height: 44px; }
  .head-actions .btn-icon { width: 44px; }
  .head-actions .btn-primary { flex: 1; }
  .service-chip { width: 100%; }
  .ledger-row { grid-template-columns: 32px minmax(0, 1fr); }
  .ledger-meta { grid-column: 2; flex-direction: row; align-items: center; gap: 8px; }
  .ledger-detail { white-space: normal; }
  .module-grid { grid-template-columns: 1fr; padding-bottom: 16px; }
  .usage-row { align-items: flex-start; flex-direction: column; gap: 2px; padding-block: 7px; }
}
@media (prefers-reduced-motion: reduce) {
  .refresh-btn.is-spinning :deep(svg) { animation: none; }
  .task-arrow, .module-arrow { transition: none; }
}
</style>
