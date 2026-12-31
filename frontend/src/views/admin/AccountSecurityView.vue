<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import WsSelect from '../../components/workspace/WsSelect.vue'
import WsPagination from '../../components/workspace/WsPagination.vue'
import { accountAPI, errorMessage } from '../../api/accountManagement.js'
import { parseApiDateTime } from '../../utils/format.js'
import { DEFAULT_TEACHING_TIMEZONE, fromTeachingLocal, zonedParts } from '../../utils/teacherTime.js'
import { teachingTimeZoneOffsetLabel } from '../../components/teacher/exam/examMeta.js'

const route = useRoute()

const policy = ref(null)
const policyLoading = ref(true)
const policyError = ref('')
const days = ref(7)
const current = ref('')
const busy = ref(false)
const saveError = ref('')
const message = ref('')

const events = ref([])
const auditLoading = ref(true)
const auditError = ref('')
const auditLastOkAt = ref(null)
const page = ref(1)
const total = ref(0)
const actionFilter = ref('')
const target = ref(typeof route?.query?.target_id === 'string' ? route.query.target_id : '')
const sortOrder = ref('time_desc')
const dateFrom = ref('')
const dateTo = ref('')
const timeFilterError = ref('')

const timeZoneOffset = teachingTimeZoneOffsetLabel(DEFAULT_TEACHING_TIMEZONE)
const timeZoneDisplay = `${timeZoneOffset} (${DEFAULT_TEACHING_TIMEZONE})`

const SORT_OPTIONS = [
  { value: 'time_desc', label: '按操作时间倒序（最新在前）' },
  { value: 'time_asc', label: '按操作时间正序（最早在前）' },
  { value: 'id_desc', label: '按记录编号倒序' },
]
const activeSortLabel = computed(() => SORT_OPTIONS.find(item => item.value === sortOrder.value)?.label || SORT_OPTIONS[0].label)
const hasAuditFilters = computed(() => Boolean(
  actionFilter.value || target.value.trim() || dateFrom.value || dateTo.value || sortOrder.value !== 'time_desc',
))

let disposed = false
let auditSeq = 0
let composing = false

const ACTION_LABELS = {
  'user.create': '创建账号',
  'user.update': '更新用户资料',
  'user.department_fill': '补全院系',
  'user.status_update': '变更账号状态',
  'password.change': '修改本人密码',
  'password.reset': '重置账号密码',
  'password.cli_reset': '重置账号密码',
  'credential.export': '导出临时凭据',
  'roster_import.confirm': '学生名单导入',
  'batch.confirm': '确认批次',
  'batch.complete': '批次完成',
  'account_policy.update': '更新账号策略',
  'administrative_class.create': '创建行政班',
  'administrative_class.assign': '分配行政班',
  'offering.create': '创建教学班',
  'offering.update': '更新授课安排',
  'offering.students.add': '加入课程名单',
  'offering.student.remove': '移出课程名单',
  'offering.student.transfer': '课程转班',
  'offering.experiment.release': '发布本班实验',
  'practice.settings_updated': '更新练习设置',
  'practice.bank_imported': '导入练习题库',
  'practice.problem_created': '新建练习题',
  'practice.problem_updated': '更新练习题',
  'practice.problem_published': '发布练习题',
  'practice.problem_archived': '归档练习题',
  'practice.problem_deleted': '删除练习题',
  'practice.problem_copied': '复制练习题',
  'practice.ai_bulk_configure': '批量配置 AI 评分',
  'ops.notification_channel.create': '创建通知渠道',
  'ops.notification_channel.update': '更新通知渠道',
  'ops.notification_channel.disable': '停用通知渠道',
  'ops.notification_channel.enable': '启用通知渠道',
  'ops.alert.acknowledge': '确认告警',
  'ops.alert.resolve': '解决告警',
  'ops.alert.silence_create': '创建告警静默',
  'ops.alert.silence_cancel': '取消告警静默',
  'ops.alert_rule.update': '更新告警规则',
  'ops.task_recovery.execute': '执行任务恢复',
  'ops.maintenance.transition': '切换维护模式',
  'appeal.created': '提交成绩异议',
  'appeal.resolved': '处理成绩异议',
  'appeal.withdrawn': '撤回成绩异议',
  'appeal.regrade': '触发异议重评',
  'appeal.reply': '回复成绩异议',
  'ai_grade.review_confirmed': '确认 AI 复核结果',
  'term.create': '创建学期',
  'term.update': '更新学期设置',
  'term.close': '关闭学期',
  'term.reopen': '重新开放学期',
  'gradebook.config': '保存计分设置',
  'gradebook.configure': '保存计分设置',
  'gradebook.entry': '更新成绩簿录入',
  'gradebook.adjust': '调整总评成绩',
  'gradebook.publish': '发布成绩簿',
  'gradebook.archive': '归档成绩簿',
  'gradebook.bind': '绑定成绩簿栏目',
  'ai.pricing.create': '创建 AI 价格配置',
  'ai.budget.upsert': '更新 AI 预算',
  'ai.budget.update': '更新 AI 预算',
  'ai.bill.reconcile': '核销 AI 账单',
  'ai.policy_blocked': 'AI 策略拦截',
  'ai_setup.enable': '启用 AI 模块',
}

const ACTOR_ROLES = {
  admin: '管理员',
  teacher: '教师',
  student: '学生',
}

const actionOptions = [
  { value: '', label: '全部操作' },
  { value: 'user.create', label: '创建账号' },
  { value: 'user.update', label: '更新用户资料' },
  { value: 'password.change', label: '修改本人密码' },
  { value: 'password.reset', label: '重置账号密码' },
  { value: 'credential.export', label: '导出临时凭据' },
  { value: 'roster_import.confirm', label: '学生名单导入' },
  { value: 'batch.confirm', label: '确认批次' },
  { value: 'account_policy.update', label: '更新账号策略' },
  { value: 'administrative_class.create', label: '创建行政班' },
  { value: 'administrative_class.assign', label: '分配行政班' },
  { value: 'practice.settings_updated', label: '更新练习设置' },
  { value: 'practice.problem_created', label: '新建练习题' },
  { value: 'practice.problem_published', label: '发布练习题' },
  { value: 'gradebook.configure', label: '保存计分设置' },
  { value: 'term.close', label: '关闭学期' },
  { value: 'term.reopen', label: '重新开放学期' },
  { value: 'ops.notification_channel.create', label: '创建通知渠道' },
  { value: 'ops.alert.acknowledge', label: '确认告警' },
  { value: 'ops.task_recovery.execute', label: '执行任务恢复' },
  { value: 'ai.pricing.create', label: '创建 AI 价格配置' },
  { value: 'ai.budget.upsert', label: '更新 AI 预算' },
  { value: 'ai.bill.reconcile', label: '核销 AI 账单' },
]

function actionLabel(action) {
  return ACTION_LABELS[action] || (action ? `其他管理操作（${action}）` : '管理操作')
}

function actorLabel(event) {
  if (event.actor_name) return event.actor_name
  const role = event.actor_role || event.changes?.actor_role
  if (event.actor_id) {
    return role && ACTOR_ROLES[role] ? `${ACTOR_ROLES[role]} #${event.actor_id}` : `账号 #${event.actor_id}`
  }
  return '系统'
}

const pad2 = value => String(value).padStart(2, '0')

function formatDatePart(value) {
  if (!value) return '—'
  const date = parseApiDateTime(value)
  if (Number.isNaN(date.getTime())) return '—'
  const parts = zonedParts(date, DEFAULT_TEACHING_TIMEZONE)
  if (!parts) return '—'
  return `${parts.year}-${pad2(parts.month)}-${pad2(parts.day)}`
}

function formatTimePart(value) {
  if (!value) return ''
  const date = parseApiDateTime(value)
  if (Number.isNaN(date.getTime())) return ''
  const parts = zonedParts(date, DEFAULT_TEACHING_TIMEZONE)
  if (!parts) return ''
  return `${pad2(parts.hour)}:${pad2(parts.minute)}:${pad2(parts.second)}`
}

function formatFullTimestamp(value) {
  const datePart = formatDatePart(value)
  if (datePart === '—') return '—'
  const timePart = formatTimePart(value)
  return `${datePart}${timePart ? ` ${timePart}` : ''} ${timeZoneOffset}`
}

async function loadPolicy() {
  policyLoading.value = true
  policyError.value = ''
  try {
    const { data } = await accountAPI.policy()
    if (disposed) return
    policy.value = data
    days.value = data.temporary_days
  } catch (e) {
    if (!disposed) policyError.value = errorMessage(e)
  } finally {
    if (!disposed) policyLoading.value = false
  }
}

function buildAuditParams() {
  const params = {
    page: page.value,
    action: actionFilter.value || undefined,
    target_id: target.value.trim() || undefined,
    sort: sortOrder.value || 'time_desc',
  }
  if (dateFrom.value) {
    const startIso = fromTeachingLocal(`${dateFrom.value} 00:00`, DEFAULT_TEACHING_TIMEZONE)
    if (startIso) params.start_at = startIso
  }
  if (dateTo.value) {
    const endStartIso = fromTeachingLocal(`${dateTo.value} 23:59`, DEFAULT_TEACHING_TIMEZONE)
    if (endStartIso) params.end_at = new Date(new Date(endStartIso).getTime() + 59_999).toISOString()
  }
  return params
}

async function loadAudit() {
  if (dateFrom.value && dateTo.value && dateFrom.value > dateTo.value) {
    timeFilterError.value = '结束日期不能早于开始日期'
    return
  }
  timeFilterError.value = ''
  const seq = ++auditSeq
  auditLoading.value = true
  auditError.value = ''
  try {
    const { data } = await accountAPI.audit(buildAuditParams())
    if (disposed || seq !== auditSeq) return
    events.value = data.items || []
    total.value = data.total || 0
    auditLastOkAt.value = new Date()
  } catch (e) {
    if (!disposed && seq === auditSeq) auditError.value = errorMessage(e)
  } finally {
    if (!disposed && seq === auditSeq) auditLoading.value = false
  }
}

function searchAudit() {
  if (composing) return
  page.value = 1
  loadAudit()
}

function onActionChange(value) {
  actionFilter.value = value ?? ''
  page.value = 1
  loadAudit()
}

function onSortChange(value) {
  sortOrder.value = value || 'time_desc'
  page.value = 1
  loadAudit()
}

function onDateRangeChange() {
  if (dateFrom.value && dateTo.value && dateFrom.value > dateTo.value) {
    timeFilterError.value = '结束日期不能早于开始日期'
    return
  }
  timeFilterError.value = ''
  page.value = 1
  loadAudit()
}

function clearAuditFilters() {
  actionFilter.value = ''
  target.value = ''
  dateFrom.value = ''
  dateTo.value = ''
  sortOrder.value = 'time_desc'
  timeFilterError.value = ''
  page.value = 1
  loadAudit()
}

async function save() {
  if (busy.value || !policy.value?.encryption_ready) return
  busy.value = true
  saveError.value = ''
  message.value = ''
  try {
    // Backend PolicyUpdate forbids extra fields; send only current_password and temporary_days.
    const { data } = await accountAPI.updatePolicy({
      current_password: current.value,
      temporary_days: days.value,
    })
    if (disposed) return
    policy.value = data
    days.value = data.temporary_days
    message.value = '策略已保存，仅影响之后确认的新建或重置操作。'
    await loadAudit()
  } catch (e) {
    if (!disposed) saveError.value = errorMessage(e)
  } finally {
    current.value = ''
    if (!disposed) busy.value = false
  }
}

watch(() => route?.query?.target_id, nextTarget => {
  const normalized = typeof nextTarget === 'string' ? nextTarget : ''
  if (normalized !== target.value) {
    target.value = normalized
    page.value = 1
    loadAudit()
  }
})

onMounted(() => {
  loadPolicy()
  loadAudit()
})

onBeforeUnmount(() => {
  disposed = true
  auditSeq += 1
  current.value = ''
})
</script>

<template>
  <AppLayout content-mode="list">
    <div class="ws-page account-page--admin as-page">
      <header class="ws-page-head as-head">
        <div>
          <h1 class="ws-page-title">账号安全与审计</h1>
          <p class="ws-page-sub">学生初始化与重置使用独立随机临时密码。</p>
        </div>
        <div class="ws-page-actions">
          <RouterLink class="ws-link as-self-link" to="/account/profile?tab=security">
            修改本人密码
          </RouterLink>
        </div>
      </header>

      <hr class="ws-divider as-divider" />

      <div class="as-grid">
        <section class="as-main" aria-labelledby="as-audit-title">
          <h2 id="as-audit-title" class="ws-section-title as-section-title">管理操作记录</h2>

          <form class="ws-toolbar as-toolbar" @submit.prevent="searchAudit">
            <div class="as-action-select">
              <WsSelect
                :model-value="actionFilter"
                :options="actionOptions"
                aria-label="按操作类型筛选"
                :min-width="156"
                @change="onActionChange"
              />
            </div>

            <div class="as-sort-select">
              <WsSelect
                :model-value="sortOrder"
                :options="SORT_OPTIONS"
                aria-label="按时间排序"
                :min-width="206"
                @change="onSortChange"
              />
            </div>

            <div class="as-date-range" role="group" aria-label="按日期范围筛选">
              <input
                v-model="dateFrom"
                type="date"
                class="ws-input ws-mono as-date-input"
                aria-label="开始日期"
                @change="onDateRangeChange"
              />
              <span class="as-date-sep" aria-hidden="true">至</span>
              <input
                v-model="dateTo"
                type="date"
                class="ws-input ws-mono as-date-input"
                aria-label="结束日期"
                @change="onDateRangeChange"
              />
            </div>

            <div class="as-search-group">
              <label class="as-searchbox">
                <AppIcon name="search" :size="15" class="as-search-icon" aria-hidden="true" />
                <input
                  v-model="target"
                  type="search"
                  class="ws-input as-search-input"
                  placeholder="按目标 ID 查询"
                  aria-label="按目标 ID 查询"
                  @compositionstart="composing = true"
                  @compositionend="composing = false"
                />
                <button
                  v-if="target"
                  type="button"
                  class="as-search-clear"
                  aria-label="清空目标 ID"
                  @click="target = ''; searchAudit()"
                >
                  <AppIcon name="close" :size="13" aria-hidden="true" />
                </button>
              </label>
              <button type="submit" class="ws-btn">查询</button>
              <button v-if="hasAuditFilters" type="button" class="ws-link as-clear-filters" @click="clearAuditFilters">重置</button>
            </div>
          </form>

          <p v-if="timeFilterError" role="alert" class="ws-alert is-danger as-time-error">{{ timeFilterError }}</p>

          <p class="as-audit-meta" data-testid="audit-sort-meta">
            <span>当前排序：<strong>{{ activeSortLabel }}</strong></span>
            <span class="as-meta-sep" aria-hidden="true">·</span>
            <span>显示时区：<span class="ws-mono">{{ timeZoneDisplay }}</span></span>
          </p>

          <div v-if="auditError" role="alert" class="ws-alert is-danger as-err-row">
            <span>
              {{ auditError }}
              <template v-if="auditLastOkAt">（上次成功：{{ formatFullTimestamp(auditLastOkAt) }}）</template>
            </span>
            <button type="button" class="ws-link" @click="loadAudit">重试</button>
          </div>

          <p v-if="auditLoading && !events.length && !auditError" class="ws-muted" role="status">正在加载操作记录…</p>
          <div v-else-if="!events.length && !auditError" class="ws-empty">
            <strong>暂无符合条件的操作记录</strong>
            <button v-if="hasAuditFilters" type="button" class="ws-btn" @click="clearAuditFilters">清空筛选</button>
          </div>
          <div v-else-if="events.length" class="ws-table-wrap">
            <table class="ws-table is-stackable">
              <thead>
                <tr>
                  <th scope="col" class="as-col-time" :title="`时区：${timeZoneDisplay}`">时间（{{ timeZoneOffset }}）</th>
                  <th scope="col" class="as-col-actor">操作人</th>
                  <th scope="col">操作与原因</th>
                  <th scope="col" class="is-actions">详情</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="event in events" :key="event.id">
                  <td data-label="时间" :title="formatFullTimestamp(event.created_at)">
                    <strong class="as-date as-ts-num">{{ formatDatePart(event.created_at) }}</strong>
                    <span class="as-sub as-time as-ts-num">{{ formatTimePart(event.created_at) }} {{ timeZoneOffset }}</span>
                  </td>
                  <td data-label="操作人">{{ actorLabel(event) }}</td>
                  <td data-label="操作与原因">
                    <strong class="as-action" :title="event.action">{{ actionLabel(event.action) }}</strong>
                    <span class="as-sub">{{ event.reason || event.target_label || '—' }}</span>
                  </td>
                  <td data-label="详情" class="is-actions">
                    <RouterLink v-if="event.batch_id" class="ws-link" :to="`/admin/batches/${event.batch_id}`">查看批次</RouterLink>
                    <RouterLink v-else-if="event.target_type === 'user' && event.target_id" class="ws-link" :to="`/admin/users/${event.target_id}/edit`">
                      用户 {{ event.target_id }}
                    </RouterLink>
                    <span v-else class="ws-muted">{{ event.target_label || `${event.target_type} #${event.target_id}` }}</span>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>

          <WsPagination
            v-if="total > 0"
            :page="page"
            :page-size="20"
            :show-page-size="false"
            :total="total"
            aria-label="管理操作记录分页"
            @change="next => { page = next; loadAudit() }"
          />
        </section>

        <aside class="as-rail" aria-labelledby="as-policy-title">
          <h2 id="as-policy-title" class="ws-section-title as-section-title">临时密码策略</h2>

          <div v-if="policyError" role="alert" class="ws-alert is-danger as-err-row">
            <span>{{ policyError }}</span>
            <button type="button" class="ws-link" @click="loadPolicy">重试</button>
          </div>

          <p v-if="policy && !policy.encryption_ready" role="alert" class="ws-alert is-warning">
            独立加密密钥尚未配置。请先按部署文档配置，再修改策略或发起需要密钥的批次。当前仍可查看说明与操作记录。
          </p>

          <dl class="as-kv">
            <div>
              <dt>当前策略</dt>
              <dd class="ws-mono">
                <template v-if="policyLoading && !policy">—</template>
                <template v-else-if="policy?.version != null">第 {{ policy.version }} 版</template>
                <template v-else>未知</template>
              </dd>
            </div>
          </dl>

          <form class="as-policy-form" @submit.prevent="save">
            <div class="ws-field">
              <label for="policy-days">临时密码有效天数</label>
              <input
                id="policy-days"
                v-model.number="days"
                class="ws-input ws-mono"
                type="number"
                min="1"
                max="30"
                required
                :disabled="busy || !policy?.encryption_ready"
              />
            </div>

            <div class="ws-field">
              <label for="policy-current-pwd">管理员当前密码</label>
              <input
                id="policy-current-pwd"
                v-model="current"
                class="ws-input"
                type="password"
                autocomplete="current-password"
                required
                placeholder="请验证身份"
                :disabled="busy || !policy?.encryption_ready"
              />
            </div>

            <p v-if="saveError" role="alert" class="ws-alert is-danger">{{ saveError }}</p>
            <p v-if="message" role="status" class="ws-alert">{{ message }}</p>

            <button type="submit" class="ws-btn ws-btn-primary" :disabled="busy || !policy?.encryption_ready">
              {{ busy ? '保存中…' : '保存策略' }}
            </button>
          </form>

          <section class="as-export-note" aria-label="凭据下载说明">
            <h3>凭据下载</h3>
            <p>
              以服务端下发的窗口为准（当前 <span class="ws-mono">{{ policy?.credential_export_hours ?? 24 }}</span> 小时）。仅原操作人重新验证后可下载。
            </p>
          </section>
        </aside>
      </div>
    </div>
  </AppLayout>
</template>

<style scoped>
.as-page { gap: 0; }
.as-head { margin-bottom: 14px; }
.as-self-link { font-size: var(--ws-secondary-size); padding-top: 8px; }
.as-divider { margin: 0 0 28px; }
.as-grid { display: grid; grid-template-columns: minmax(0, 1fr) 320px; gap: 40px; align-items: start; }
.as-main { min-width: 0; display: flex; flex-direction: column; gap: 16px; }
.as-section-title { margin-bottom: 14px; }
.as-toolbar { flex-wrap: wrap; justify-content: flex-start; gap: 10px 12px; }
.as-action-select { min-width: 156px; }
.as-sort-select { min-width: 206px; }
.as-date-range { display: inline-flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.as-date-input { width: 142px; min-height: 36px; padding: 6px 8px; font-size: 13px; }
.as-date-sep { color: var(--ws-muted); font-size: 12px; }
.as-search-group { display: flex; align-items: center; gap: 8px; max-width: 100%; margin-left: auto; }
.as-clear-filters { font-size: 13px; white-space: nowrap; }
.as-time-error { margin: 0; }
.as-audit-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 8px; margin: -4px 0 0; color: var(--ws-muted); font-size: 12.5px; }
.as-audit-meta strong { color: var(--ws-ink); font-weight: 500; }
.as-meta-sep { color: var(--ws-border-strong, #cfd5cf); }
.as-searchbox { position: relative; display: flex; align-items: center; width: 200px; max-width: 100%; }
.as-search-icon { position: absolute; left: 12px; color: var(--ws-muted); pointer-events: none; }
.as-search-input { -webkit-appearance: none; appearance: none; padding-left: 34px; padding-right: 30px; }
.as-search-input::-webkit-search-cancel-button { -webkit-appearance: none; appearance: none; }
.as-search-clear { position: absolute; right: 6px; display: inline-grid; place-items: center; width: 26px; height: 26px; padding: 0; border: 0; border-radius: var(--ws-radius); background: transparent; color: var(--ws-muted); }
.as-err-row { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; margin: 0; }
.as-err-row .ws-link { flex: none; color: #7a3028; text-decoration: underline; }
.as-col-time { width: 176px; }
.as-col-actor { width: 130px; }
.as-date, .as-action { display: block; color: var(--ws-ink); font-weight: 600; }
.as-ts-num { font-family: var(--font-body, system-ui, -apple-system, sans-serif); font-variant-numeric: tabular-nums; font-feature-settings: "tnum" 1, "zero" 0; letter-spacing: 0.01em; }
.as-sub { display: block; margin-top: 2px; color: var(--ws-muted); font-size: 12px; overflow-wrap: anywhere; }
.as-time { font-size: 12.5px; color: var(--ws-ink-muted, var(--ws-ink)); opacity: 0.84; white-space: nowrap; }
.as-rail { min-width: 0; padding-left: 32px; border-left: 1px solid var(--ws-border); display: flex; flex-direction: column; gap: 16px; }
.as-rail .ws-alert { margin: 0; }
.as-kv { margin: 0; border-top: 1px solid var(--ws-border); }
.as-kv > div { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; padding: 12px 0; border-bottom: 1px solid var(--ws-border); font-size: var(--ws-secondary-size); }
.as-kv dt { color: var(--ws-muted); }
.as-kv dd { margin: 0; color: var(--ws-ink); text-align: right; }
.as-policy-form { display: grid; gap: 16px; }
.as-policy-form .ws-btn { justify-self: start; }
.as-export-note { margin-top: 8px; padding-top: 18px; border-top: 1px solid var(--ws-border); }
.as-export-note h3 { margin: 0 0 6px; font-size: var(--ws-body-size); font-weight: 600; color: var(--ws-ink); }
.as-export-note p { margin: 0; color: var(--ws-muted); font-size: var(--ws-secondary-size); line-height: 1.65; }
@media (max-width: 980px) {
  .as-grid { grid-template-columns: 1fr; gap: 28px; }
  .as-rail { padding-left: 0; padding-top: 24px; border-left: 0; border-top: 1px solid var(--ws-border); }
}
@media (max-width: 600px) {
  .as-search-group { width: 100%; }
  .as-searchbox { flex: 1; width: auto; }
}
</style>
