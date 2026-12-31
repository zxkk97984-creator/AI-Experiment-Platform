<script setup>
// 告警与通知中心（02.1 / 02.2）：分级事件、确认/恢复、静默、规则与通知渠道、投递记录。
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import { adminAlertsAPI, opsErrorMessage, requestIdOf } from '../../api/adminMonitoring.js'
import { createLatestRequestGuard } from '../../utils/latestRequest.js'
import { formatDateTime } from '../../utils/format.js'

const route = useRoute()
const guard = createLatestRequestGuard()
const activeView = ref('events')
const loading = ref(false)
const error = ref('')
const actionError = ref('')
const actionNotice = ref('')
const events = ref([])
const rules = ref([])
const silences = ref([])
const channels = ref([])
const deliveries = ref([])
const statusFilter = ref(typeof route.query.status === 'string' ? route.query.status : '')
const severityFilter = ref('')
const ruleNameFilter = ref(typeof route.query.rule_name === 'string' ? route.query.rule_name : '')
const busyId = ref(null)
const resolveDrafts = reactive({})
const silenceForm = reactive({ rule_name: '', scope_type: '', scope_id: '', duration_minutes: 30, reason: '' })
const channelForm = reactive({
  name: '', kind: 'webhook', min_severity: 'P2', enabled: true, configText: '{\n  "url_env": "DAI_ALERT_WEBHOOK_URL",\n  "secret_env": "DAI_ALERT_WEBHOOK_SECRET"\n}',
})
const channelProblems = ref('')
const ruleDrafts = reactive({})

const VIEWS = [
  { key: 'events', label: '告警事件' },
  { key: 'rules', label: '告警规则' },
  { key: 'silences', label: '维护静默' },
  { key: 'channels', label: '通知渠道' },
  { key: 'deliveries', label: '投递记录' },
]
const SEVERITIES = ['P1', 'P2', 'P3']
const STATUS_LABELS = { firing: '触发中', acknowledged: '已确认', resolved: '已恢复' }
const PHASE_LABELS = { trigger: '首次通知', escalation: '升级通知', recovery: '恢复通知' }
const CHANNEL_KIND_LABELS = { webhook: 'Webhook', wecom: '企业微信', dingtalk: '钉钉', feishu: '飞书', smtp: 'SMTP 邮件' }

function stamp(value) { return value ? formatDateTime(value, { seconds: true }) : '—' }

async function runAction(fn) {
  actionError.value = ''
  actionNotice.value = ''
  try {
    const result = await fn()
    if (result?.notice) actionNotice.value = result.notice
    return result
  } catch (e) {
    const rid = requestIdOf(e)
    actionError.value = rid ? `${opsErrorMessage(e)}（请求编号 ${rid}）` : opsErrorMessage(e)
    return null
  }
}

async function loadAll() {
  const token = guard.begin()
  loading.value = true
  error.value = ''
  try {
    const params = {}
    if (statusFilter.value) params.status = statusFilter.value
    if (severityFilter.value) params.severity = severityFilter.value
    if (ruleNameFilter.value) params.rule_name = ruleNameFilter.value
    const [ev, ru, si, ch, de] = await Promise.all([
      adminAlertsAPI.list(params),
      adminAlertsAPI.rules(),
      adminAlertsAPI.silences({ include_cancelled: true }),
      adminAlertsAPI.channels(),
      adminAlertsAPI.deliveries({ limit: 100 }),
    ])
    if (!guard.isLatest(token)) return
    events.value = ev.data.items || []
    rules.value = ru.data.items || []
    silences.value = si.data.items || []
    channels.value = ch.data.items || []
    deliveries.value = de.data.items || []
    for (const rule of rules.value) {
      ruleDrafts[rule.name] = { severity: rule.severity, enabled: rule.enabled, recipients: (rule.recipients || []).join(',') }
    }
  } catch (e) {
    if (!guard.isLatest(token)) return
    const rid = requestIdOf(e)
    error.value = rid ? `${opsErrorMessage(e, '加载告警数据失败')}（请求编号 ${rid}）` : opsErrorMessage(e, '加载告警数据失败')
  } finally {
    if (guard.isLatest(token)) loading.value = false
  }
}

async function loadEvents() {
  const result = await runAction(async () => {
    const params = {}
    if (statusFilter.value) params.status = statusFilter.value
    if (severityFilter.value) params.severity = severityFilter.value
    if (ruleNameFilter.value) params.rule_name = ruleNameFilter.value
    const res = await adminAlertsAPI.list(params)
    events.value = res.data.items || []
  })
  return result
}

async function acknowledge(event) {
  busyId.value = event.id
  await runAction(async () => {
    await adminAlertsAPI.acknowledge(event.id, '管理员在告警中心确认')
    await loadAll()
    return { notice: `已确认告警 #${event.id}` }
  })
  busyId.value = null
}

async function resolveEvent(event) {
  const reason = (resolveDrafts[event.id] || '').trim()
  if (!reason) {
    actionError.value = '手动恢复告警必须填写原因'
    return
  }
  busyId.value = event.id
  await runAction(async () => {
    await adminAlertsAPI.resolve(event.id, reason)
    delete resolveDrafts[event.id]
    await loadAll()
    return { notice: `已恢复告警 #${event.id}` }
  })
  busyId.value = null
}

async function saveRule(rule) {
  const draft = ruleDrafts[rule.name]
  busyId.value = rule.name
  await runAction(async () => {
    await adminAlertsAPI.updateRule(rule.name, {
      severity: draft.severity,
      enabled: Boolean(draft.enabled),
      recipients: String(draft.recipients || '').split(',').map(v => v.trim()).filter(Boolean),
    })
    await loadAll()
    return { notice: `规则 ${rule.name} 已保存` }
  })
  busyId.value = null
}

async function createSilence() {
  actionError.value = ''
  actionNotice.value = ''
  channelProblems.value = ''
  if (!silenceForm.reason.trim()) {
    actionError.value = '维护静默必须填写原因'
    return
  }
  await runAction(async () => {
    const payload = {
      reason: silenceForm.reason.trim(),
      duration_minutes: Number(silenceForm.duration_minutes) || 30,
    }
    if (silenceForm.rule_name.trim()) payload.rule_name = silenceForm.rule_name.trim()
    if (silenceForm.scope_type.trim()) payload.scope_type = silenceForm.scope_type.trim()
    if (silenceForm.scope_id.trim()) payload.scope_id = silenceForm.scope_id.trim()
    await adminAlertsAPI.createSilence(payload)
    silenceForm.reason = ''
    await loadAll()
    return { notice: '已创建维护静默' }
  })
}

async function cancelSilence(silence) {
  await runAction(async () => {
    await adminAlertsAPI.cancelSilence(silence.id)
    await loadAll()
    return { notice: `已取消静默 #${silence.id}` }
  })
}

function parseChannelConfig() {
  try {
    const parsed = JSON.parse(channelForm.configText || '{}')
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw new Error('配置必须是 JSON 对象')
    return { config: parsed, error: '' }
  } catch (e) {
    return { config: null, error: `配置 JSON 无效：${e.message}` }
  }
}

async function createChannel() {
  actionError.value = ''
  actionNotice.value = ''
  channelProblems.value = ''
  const { config, error: parseError } = parseChannelConfig()
  if (parseError) { channelProblems.value = parseError; return }
  if (!channelForm.name.trim()) { channelProblems.value = '请填写渠道名称'; return }
  await runAction(async () => {
    await adminAlertsAPI.createChannel({
      name: channelForm.name.trim(), kind: channelForm.kind,
      min_severity: channelForm.min_severity, enabled: Boolean(channelForm.enabled),
      config,
    })
    channelForm.name = ''
    await loadAll()
    return { notice: '已创建通知渠道' }
  })
}

async function toggleChannel(channel) {
  await runAction(async () => {
    if (channel.enabled) await adminAlertsAPI.disableChannel(channel.id)
    else await adminAlertsAPI.updateChannel(channel.id, {
      name: channel.name, kind: channel.kind, min_severity: channel.min_severity,
      enabled: true, config: channel.config,
    })
    await loadAll()
    return { notice: `${channel.name} 已${channel.enabled ? '停用' : '启用'}` }
  })
}

async function processDeliveries() {
  await runAction(async () => {
    const res = await adminAlertsAPI.processDeliveries()
    const stats = res.data || {}
    await loadAll()
    return { notice: `投递处理完成：成功 ${stats.sent || 0}，重试 ${stats.retried || 0}，失败 ${stats.failed || 0}` }
  })
}

async function evaluateNow() {
  await runAction(async () => {
    const res = await adminAlertsAPI.evaluate()
    const evalStats = res.data?.evaluation || {}
    await loadAll()
    return { notice: `规则评估完成：触发 ${evalStats.triggered || 0}，恢复 ${evalStats.resolved || 0}` }
  })
}

function applyEventFilter() { loadEvents() }

const activeSilences = computed(() => silences.value.filter(s => s.active))
const openEvents = computed(() => events.value.filter(e => e.status !== 'resolved'))

onMounted(loadAll)
</script>

<template>
  <AppLayout mobile-title="告警中心" content-mode="workspace">
    <div class="alerts-page">
      <header class="ws-page-head al-head">
        <div>
          <p class="ws-page-sub">分级告警、独立通知渠道与维护静默</p>
          <h1 class="ws-page-title">告警中心</h1>
        </div>
        <div class="ws-page-actions al-actions">
          <span class="ws-badge is-danger">未恢复 {{ openEvents.length }}</span>
          <span class="ws-badge is-warning">生效静默 {{ activeSilences.length }}</span>
          <button type="button" class="ws-btn ws-btn-sm" :disabled="loading" @click="loadAll">刷新</button>
          <button type="button" class="ws-btn ws-btn-sm ws-btn-primary" @click="evaluateNow">立即评估规则</button>
        </div>
      </header>

      <p v-if="actionError" class="ws-alert is-danger" role="alert">{{ actionError }}</p>
      <p v-if="actionNotice" class="ws-alert is-info" role="status">{{ actionNotice }}</p>

      <nav class="ws-tabs" role="tablist" aria-label="告警视图">
        <button
          v-for="view in VIEWS"
          :key="view.key"
          type="button"
          role="tab"
          class="ws-tab"
          :class="{ 'is-active': activeView === view.key }"
          :aria-selected="activeView === view.key"
          @click="activeView = view.key"
        >{{ view.label }}</button>
      </nav>

      <div v-if="loading && !events.length && !rules.length" class="al-state" role="status">正在加载告警数据…</div>
      <div v-else-if="error" class="ws-alert is-danger" role="alert">
        <span>{{ error }}</span>
        <button type="button" class="ws-btn ws-btn-sm" @click="loadAll">重试</button>
      </div>

      <!-- 告警事件 -->
      <section v-if="activeView === 'events'" class="al-panel" role="tabpanel" aria-label="告警事件">
        <div class="al-filters">
          <label class="al-field">
            <span>状态</span>
            <select v-model="statusFilter" class="ws-input" aria-label="告警状态" @change="applyEventFilter">
              <option value="">全部状态</option>
              <option value="firing">触发中</option>
              <option value="acknowledged">已确认</option>
              <option value="resolved">已恢复</option>
            </select>
          </label>
          <label class="al-field">
            <span>级别</span>
            <select v-model="severityFilter" class="ws-input" aria-label="告警级别" @change="applyEventFilter">
              <option value="">全部级别</option>
              <option v-for="s in SEVERITIES" :key="s" :value="s">{{ s }}</option>
            </select>
          </label>
          <label class="al-field">
            <span>规则</span>
            <select v-model="ruleNameFilter" class="ws-input" aria-label="告警规则" @change="applyEventFilter">
              <option value="">全部规则</option>
              <option v-for="rule in rules" :key="rule.name" :value="rule.name">{{ rule.title || rule.name }}</option>
            </select>
          </label>
        </div>
        <div v-if="!events.length" class="ws-empty">
          <strong>当前筛选条件下没有告警事件</strong>
          <p>告警事件会保留触发、确认、静默与恢复轨迹。</p>
        </div>
        <article v-for="event in events" :key="event.id" class="al-card" :data-event="event.id">
          <header class="al-event-head">
            <div class="al-event-title">
              <span class="ws-badge" :class="event.severity === 'P1' ? 'is-danger' : 'is-warning'">{{ event.severity }}</span>
              <strong>{{ event.title }}</strong>
              <span class="ws-badge" :class="event.status === 'resolved' ? 'is-primary' : (event.status === 'firing' ? 'is-danger' : 'is-info')">
                {{ STATUS_LABELS[event.status] || event.status }}
              </span>
              <span v-if="event.escalation_level > 0" class="ws-badge is-danger">已升级</span>
              <span v-if="event.silent_until" class="ws-badge is-info">静默至 {{ stamp(event.silent_until) }}</span>
            </div>
            <div class="al-event-actions">
              <button
                v-if="event.status === 'firing'"
                type="button"
                class="ws-btn ws-btn-sm"
                :disabled="busyId === event.id"
                @click="acknowledge(event)"
              >确认告警</button>
            </div>
          </header>
          <p class="al-summary">{{ event.summary }}</p>
          <dl class="al-kv">
            <div><dt>规则</dt><dd class="ws-mono">{{ event.rule_name }}</dd></div>
            <div><dt>范围</dt><dd>{{ event.scope_type }} / {{ event.scope_id || '全局' }}</dd></div>
            <div><dt>首次触发</dt><dd>{{ stamp(event.first_seen_at) }}</dd></div>
            <div><dt>最近触发</dt><dd>{{ stamp(event.last_seen_at) }}</dd></div>
            <div><dt>累计次数</dt><dd>{{ event.occurrence_count }}</dd></div>
            <div><dt>确认时间</dt><dd>{{ stamp(event.acknowledged_at) }}</dd></div>
            <div><dt>恢复时间</dt><dd>{{ stamp(event.resolved_at) }}</dd></div>
            <div><dt>影响</dt><dd>{{ event.impact?.description || '—' }}</dd></div>
          </dl>
          <p v-if="event.suppression_note" class="ws-muted al-note">{{ event.suppression_note }}</p>
          <div v-if="event.deliveries?.length" class="al-deliveries">
            <span class="ws-muted">通知投递：</span>
            <span v-for="delivery in event.deliveries" :key="delivery.id" class="ws-badge" :class="delivery.status === 'sent' ? 'is-primary' : (delivery.status === 'failed' ? 'is-danger' : 'is-warning')">
              {{ PHASE_LABELS[delivery.phase] || delivery.phase }} · {{ delivery.status }} · 尝试 {{ delivery.attempts }}
            </span>
          </div>
          <div v-if="event.status !== 'resolved'" class="al-resolve">
            <label class="al-field al-grow">
              <span>手动恢复原因（必须核对确认）</span>
              <input v-model="resolveDrafts[event.id]" class="ws-input" type="text" maxlength="500" aria-label="恢复原因">
            </label>
            <button type="button" class="ws-btn ws-btn-sm ws-btn-danger" :disabled="busyId === event.id" @click="resolveEvent(event)">标记恢复</button>
          </div>
        </article>
      </section>

      <!-- 告警规则 -->
      <section v-if="activeView === 'rules'" class="al-panel" role="tabpanel" aria-label="告警规则">
        <div class="ws-table-wrap" tabindex="0" role="region" aria-label="告警规则列表">
          <table class="ws-table is-stackable">
            <thead>
              <tr>
                <th scope="col">规则</th><th scope="col">级别</th><th scope="col">启用</th>
                <th scope="col">接收人</th><th scope="col">影响范围</th><th scope="col">触发条件</th><th scope="col">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="rule in rules" :key="rule.name" :data-rule="rule.name">
                <td data-label="规则"><strong>{{ rule.title }}</strong><br><span class="ws-mono ws-muted">{{ rule.name }}</span></td>
                <td data-label="级别">
                  <select v-model="ruleDrafts[rule.name].severity" class="ws-input" :aria-label="`${rule.name} 级别`">
                    <option v-for="s in SEVERITIES" :key="s" :value="s">{{ s }}</option>
                  </select>
                </td>
                <td data-label="启用">
                  <input v-model="ruleDrafts[rule.name].enabled" type="checkbox" :aria-label="`${rule.name} 启用`">
                </td>
                <td data-label="接收人">
                  <input v-model="ruleDrafts[rule.name].recipients" class="ws-input" type="text" :aria-label="`${rule.name} 接收人`">
                </td>
                <td data-label="影响范围">{{ rule.impact || '—' }}</td>
                <td data-label="触发条件"><code class="al-code">{{ JSON.stringify(rule.condition || {}) }}</code></td>
                <td data-label="操作" class="is-actions">
                  <button type="button" class="ws-btn ws-btn-sm" :disabled="busyId === rule.name" @click="saveRule(rule)">保存</button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <!-- 维护静默 -->
      <section v-if="activeView === 'silences'" class="al-panel" role="tabpanel" aria-label="维护静默">
        <form class="al-card al-form" novalidate @submit.prevent="createSilence">
          <h2 class="ws-section-title">新建维护静默</h2>
          <div class="al-form-grid">
            <label class="al-field">
              <span>规则（留空表示全部）</span>
              <input v-model="silenceForm.rule_name" class="ws-input" list="al-rule-list" placeholder="例如 login_outage">
              <datalist id="al-rule-list">
                <option v-for="rule in rules" :key="rule.name" :value="rule.name">{{ rule.title }}</option>
              </datalist>
            </label>
            <label class="al-field">
              <span>范围类型（可选）</span>
              <input v-model="silenceForm.scope_type" class="ws-input" placeholder="global / exam / queue">
            </label>
            <label class="al-field">
              <span>范围编号（可选）</span>
              <input v-model="silenceForm.scope_id" class="ws-input" placeholder="例如 42">
            </label>
            <label class="al-field">
              <span>时长（分钟）</span>
              <input v-model.number="silenceForm.duration_minutes" class="ws-input" type="number" min="1" max="10080">
            </label>
            <label class="al-field al-grow">
              <span>静默原因</span>
              <input v-model="silenceForm.reason" class="ws-input" maxlength="255" placeholder="必须填写：例如计划升级窗口">
            </label>
          </div>
          <div><button type="submit" class="ws-btn ws-btn-primary">创建静默</button></div>
        </form>
        <div class="ws-table-wrap" tabindex="0" role="region" aria-label="维护静默列表">
          <table class="ws-table is-stackable">
            <thead>
              <tr>
                <th scope="col">规则/范围</th><th scope="col">原因</th><th scope="col">开始</th>
                <th scope="col">结束</th><th scope="col">状态</th><th scope="col">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="silence in silences" :key="silence.id">
                <td data-label="规则/范围">{{ silence.rule_name || '全部规则' }} / {{ silence.scope_type ? `${silence.scope_type}:${silence.scope_id || '*'}` : '全部范围' }}</td>
                <td data-label="原因">{{ silence.reason }}</td>
                <td data-label="开始">{{ stamp(silence.starts_at) }}</td>
                <td data-label="结束">{{ stamp(silence.ends_at) }}</td>
                <td data-label="状态">
                  <span class="ws-badge" :class="silence.active ? 'is-warning' : ''">
                    {{ silence.cancelled_at ? '已取消' : (silence.active ? '生效中' : '未生效/已过期') }}
                  </span>
                </td>
                <td data-label="操作" class="is-actions">
                  <button v-if="!silence.cancelled_at" type="button" class="ws-btn ws-btn-sm" @click="cancelSilence(silence)">取消</button>
                </td>
              </tr>
              <tr v-if="!silences.length">
                <td colspan="6" class="ws-muted al-empty-cell">暂无维护静默记录。</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <!-- 通知渠道 -->
      <section v-if="activeView === 'channels'" class="al-panel" role="tabpanel" aria-label="通知渠道">
        <form class="al-card al-form" novalidate @submit.prevent="createChannel">
          <h2 class="ws-section-title">新增通知渠道</h2>
          <p class="ws-muted al-note">渠道配置可填写直接地址 url，或已在服务端环境变量中配置的 url_env（例如 DAI_ALERT_WEBHOOK_URL）；只保存地址与环境变量引用（*_env），明文密钥会被服务端拒绝。</p>
          <div class="al-form-grid">
            <label class="al-field">
              <span>名称</span>
              <input v-model="channelForm.name" class="ws-input" maxlength="80" required>
            </label>
            <label class="al-field">
              <span>类型</span>
              <select v-model="channelForm.kind" class="ws-input">
                <option v-for="(label, kind) in CHANNEL_KIND_LABELS" :key="kind" :value="kind">{{ label }}</option>
              </select>
            </label>
            <label class="al-field">
              <span>最低级别</span>
              <select v-model="channelForm.min_severity" class="ws-input">
                <option v-for="s in SEVERITIES" :key="s" :value="s">{{ s }}</option>
              </select>
            </label>
            <label class="al-field al-grow">
              <span>配置 JSON</span>
              <textarea v-model="channelForm.configText" class="ws-textarea ws-mono" rows="4" aria-label="渠道配置 JSON"></textarea>
            </label>
          </div>
          <p v-if="channelProblems" class="ws-error" role="alert">{{ channelProblems }}</p>
          <div><button type="submit" class="ws-btn ws-btn-primary">添加渠道</button></div>
        </form>
        <div class="ws-table-wrap" tabindex="0" role="region" aria-label="通知渠道列表">
          <table class="ws-table is-stackable">
            <thead>
              <tr>
                <th scope="col">名称</th><th scope="col">类型</th><th scope="col">最低级别</th>
                <th scope="col">状态</th><th scope="col">配置（密钥以引用显示）</th><th scope="col">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="channel in channels" :key="channel.id">
                <td data-label="名称"><strong>{{ channel.name }}</strong></td>
                <td data-label="类型">{{ CHANNEL_KIND_LABELS[channel.kind] || channel.kind }}</td>
                <td data-label="最低级别">{{ channel.min_severity }}</td>
                <td data-label="状态">
                  <span class="ws-badge" :class="channel.enabled ? (channel.problems?.length ? 'is-warning' : 'is-primary') : ''">
                    {{ channel.enabled ? '已启用' : '已停用' }}
                  </span>
                  <span v-if="channel.problems?.length" class="ws-error">{{ channel.problems.join('；') }}</span>
                </td>
                <td data-label="配置"><code class="al-code">{{ JSON.stringify(channel.config) }}</code></td>
                <td data-label="操作" class="is-actions">
                  <button type="button" class="ws-btn ws-btn-sm" @click="toggleChannel(channel)">{{ channel.enabled ? '停用' : '启用' }}</button>
                </td>
              </tr>
              <tr v-if="!channels.length">
                <td colspan="6" class="ws-muted al-empty-cell">尚未配置通知渠道；告警事件仍会记录在管理端。</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <!-- 投递记录 -->
      <section v-if="activeView === 'deliveries'" class="al-panel" role="tabpanel" aria-label="投递记录">
        <div class="al-filters">
          <button type="button" class="ws-btn ws-btn-sm ws-btn-primary" @click="processDeliveries">处理待投递队列</button>
        </div>
        <div class="ws-table-wrap" tabindex="0" role="region" aria-label="投递记录列表">
          <table class="ws-table is-stackable">
            <thead>
              <tr>
                <th scope="col">事件</th><th scope="col">阶段</th><th scope="col">渠道</th>
                <th scope="col">状态</th><th scope="col">尝试次数</th><th scope="col">下次尝试</th>
                <th scope="col">发送时间</th><th scope="col">最近错误</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="delivery in deliveries" :key="delivery.id">
                <td data-label="事件" class="ws-mono">#{{ delivery.event_id }}</td>
                <td data-label="阶段">{{ PHASE_LABELS[delivery.phase] || delivery.phase }}</td>
                <td data-label="渠道" class="ws-mono">#{{ delivery.channel_id }}</td>
                <td data-label="状态">
                  <span class="ws-badge" :class="delivery.status === 'sent' ? 'is-primary' : (delivery.status === 'failed' ? 'is-danger' : 'is-warning')">{{ delivery.status }}</span>
                </td>
                <td data-label="尝试次数" class="is-numeric">{{ delivery.attempts }}</td>
                <td data-label="下次尝试">{{ stamp(delivery.next_attempt_at) }}</td>
                <td data-label="发送时间">{{ stamp(delivery.sent_at) }}</td>
                <td data-label="最近错误">{{ delivery.last_error || '—' }}</td>
              </tr>
              <tr v-if="!deliveries.length">
                <td colspan="8" class="ws-muted al-empty-cell">暂无投递记录。</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </div>
  </AppLayout>
</template>

<style scoped>
.alerts-page { display: flex; flex-direction: column; gap: 16px; min-width: 0; }
.al-head { display: flex; justify-content: space-between; gap: 12px; flex-wrap: wrap; align-items: flex-start; }
.al-actions { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.al-panel { display: flex; flex-direction: column; gap: 12px; min-width: 0; }
.al-card {
  background: var(--ws-surface);
  border: 1px solid var(--ws-border);
  border-radius: var(--ws-radius-md, 6px);
  padding: 16px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
}
.al-filters { display: flex; gap: 12px; flex-wrap: wrap; align-items: flex-end; }
.al-field { display: flex; flex-direction: column; gap: 4px; font-size: 13px; color: var(--ws-muted); min-width: 120px; }
.al-field .ws-input, .al-field .ws-textarea { min-height: var(--ws-input-h, 40px); }
.al-grow { flex: 1 1 240px; }
.al-event-head { display: flex; justify-content: space-between; gap: 8px; flex-wrap: wrap; align-items: center; }
.al-event-title { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.al-event-actions { display: flex; gap: 8px; }
.al-summary { margin: 0; font-size: 14px; }
.al-kv { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 8px; margin: 0; }
.al-kv dt { font-size: 12px; color: var(--ws-muted); }
.al-kv dd { margin: 2px 0 0; font-size: 13px; word-break: break-word; }
.al-note { font-size: 12px; margin: 0; }
.al-deliveries { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
.al-resolve { display: flex; gap: 8px; align-items: flex-end; flex-wrap: wrap; }
.al-form-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 10px; }
.al-code { font-family: var(--ws-font-mono); font-size: 12px; word-break: break-word; }
.al-state { padding: 24px; text-align: center; color: var(--ws-muted); }
.al-empty-cell { text-align: center; padding: 16px; }
@media (max-width: 720px) {
  .al-filters, .al-resolve { flex-direction: column; align-items: stretch; }
  .al-field { min-width: 0; }
  .al-grow { flex: 0 0 auto; width: 100%; }
  .al-btn, .ws-btn { min-height: var(--ws-touch-h, 44px); }
}
</style>
