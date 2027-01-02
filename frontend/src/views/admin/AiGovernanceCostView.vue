<script setup>
// AI 治理与成本（07.1 / 07.2 / 07.3）：启用范围、用量与费用台账、积压与质量、
// 计价版本、预算提醒与账单核对。默认关闭外部 AI 时页面明确显示受影响功能。
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import { adminMonitoringAPI } from '../../api/adminMonitoring.js'
import client from '../../api/client.js'
import { opsErrorMessage, requestIdOf } from '../../api/adminMonitoring.js'
import { createLatestRequestGuard } from '../../utils/latestRequest.js'
import { formatAiCosts, formatDateTime } from '../../utils/format.js'

const router = useRouter()
const guard = createLatestRequestGuard()
const loading = ref(false)
const error = ref('')
const actionError = ref('')
const actionNotice = ref('')
const overview = ref(null)
const pricing = ref([])
const budgets = ref([])
const reconciliations = ref([])
const hours = ref(24)
const moduleFilter = ref('')
const pricingForm = reactive({
  provider: 'school-gateway', model: '', currency: 'CNY', unit: 'per_1k_tokens',
  prompt_price: 0, completion_price: 0, version: 'v1', note: '',
})
const budgetForm = reactive({
  scope: 'global', currency: 'CNY', timezone: 'UTC', period: 'monthly',
  amount: 100, alert_ratios: '0.8,1.0',
})
const reconcileForm = reactive({
  period_start: '', period_end: '', provider: '', model: '', currency: '',
  provider_amount: '0', provider_tokens: '0', adjustment: '0', adjustment_reason: '',
})

const status = computed(() => overview.value?.status || {})
const summary = computed(() => overview.value?.summary || {})
const modules = computed(() => overview.value?.items || [])
const budgetsActive = computed(() => budgets.value.filter(b => b.active !== false))

// 后端 ai_accounting_service 目前产出 pending / matched 两种状态。
const RECONCILIATION_STATUS_LABELS = { pending: '待核对', matched: '已匹配', adjusted: '已调整' }
function reconciliationStatusLabel(value) {
  return RECONCILIATION_STATUS_LABELS[value] || value || '—'
}

function stamp(value) { return value ? formatDateTime(value, { seconds: true }) : '—' }
function number(value) { return value == null ? '—' : new Intl.NumberFormat('zh-CN').format(Number(value) || 0) }
function percent(value) { return value == null ? '无样本' : `${(Number(value) * 100).toFixed(1)}%` }
function money(value, currency) { return value == null || !currency ? '待核对' : `${Number(value).toFixed(4)} ${currency}` }

async function load() {
  const token = guard.begin()
  loading.value = true
  error.value = ''
  try {
    const [ov, pr, bu, re] = await Promise.all([
      adminMonitoringAPI.aiOverview({ hours: hours.value, module: moduleFilter.value || undefined }),
      client.get('/ai-grading/governance/pricing'),
      client.get('/ai-grading/governance/budgets'),
      client.get('/ai-grading/governance/reconciliations'),
    ])
    if (!guard.isLatest(token)) return
    overview.value = ov.data
    pricing.value = pr.data.items || []
    budgets.value = bu.data.items || []
    reconciliations.value = re.data.items || []
  } catch (e) {
    if (!guard.isLatest(token)) return
    const rid = requestIdOf(e)
    error.value = rid ? `${opsErrorMessage(e, '加载 AI 用量数据失败')}（请求编号 ${rid}）` : opsErrorMessage(e, '加载 AI 用量数据失败')
  } finally {
    if (guard.isLatest(token)) loading.value = false
  }
}

async function reloadOverview() {
  const token = guard.begin()
  loading.value = true
  error.value = ''
  try {
    const res = await adminMonitoringAPI.aiOverview({ hours: hours.value, module: moduleFilter.value || undefined })
    if (!guard.isLatest(token)) return
    overview.value = res.data
  } catch (e) {
    if (!guard.isLatest(token)) return
    error.value = opsErrorMessage(e, '刷新 AI 用量失败')
  } finally {
    if (guard.isLatest(token)) loading.value = false
  }
}

async function runAction(fn, notice) {
  actionError.value = ''
  actionNotice.value = ''
  try {
    await fn()
    actionNotice.value = notice
    await load()
  } catch (e) {
    const rid = requestIdOf(e)
    const message = opsErrorMessage(e, '操作失败')
    actionError.value = rid ? `${message}（请求编号 ${rid}）` : message
  }
}

function createPricing() {
  actionError.value = ''
  actionNotice.value = ''
  if (!pricingForm.model.trim() || !pricingForm.version.trim()) {
    actionError.value = '模型与计价版本必填'
    return
  }
  runAction(() => client.post('/ai-grading/governance/pricing', {
    provider: pricingForm.provider, model: pricingForm.model.trim(),
    currency: pricingForm.currency, unit: pricingForm.unit,
    prompt_price: Number(pricingForm.prompt_price) || 0,
    completion_price: Number(pricingForm.completion_price) || 0,
    version: pricingForm.version.trim(), note: pricingForm.note,
  }), '已新增计价版本（已使用版本保留原值）')
}

function parseAlertRatios(raw) {
  const message = '提醒比例必须为逗号分隔的正数（如 0.8,1.0）'
  const parts = String(raw ?? '').split(',').map(v => v.trim()).filter(Boolean)
  if (!parts.length) return { ratios: null, normalized: '', error: message }
  const ratios = []
  for (const part of parts) {
    const value = Number(part)
    if (!Number.isFinite(value) || value <= 0) return { ratios: null, normalized: '', error: message }
    if (!ratios.includes(value)) ratios.push(value)
  }
  ratios.sort((a, b) => a - b)
  return { ratios, normalized: ratios.join(','), error: '' }
}

function saveBudget() {
  actionError.value = ''
  actionNotice.value = ''
  const { ratios, normalized, error: ratiosError } = parseAlertRatios(budgetForm.alert_ratios)
  if (ratiosError) {
    actionError.value = ratiosError
    return
  }
  runAction(async () => {
    await client.put('/ai-grading/governance/budgets', {
      scope: budgetForm.scope.trim() || 'global', currency: budgetForm.currency,
      timezone: budgetForm.timezone || 'UTC', period: budgetForm.period,
      amount: Number(budgetForm.amount), alert_ratios: ratios,
    })
    budgetForm.alert_ratios = normalized
  }, '预算配置已保存')
}

function createReconciliation() {
  actionError.value = ''
  actionNotice.value = ''
  if (!reconcileForm.period_start || !reconcileForm.period_end) {
    actionError.value = '请填写结算区间起止时间'
    return
  }
  const start = new Date(reconcileForm.period_start)
  const end = new Date(reconcileForm.period_end)
  if (Number.isNaN(start.getTime()) || Number.isNaN(end.getTime())) {
    actionError.value = '结算区间时间格式无效'
    return
  }
  if (end <= start) {
    actionError.value = '结算结束时间必须晚于开始时间'
    return
  }
  runAction(() => client.post('/ai-grading/governance/reconciliations', {
    period_start: start.toISOString(),
    period_end: end.toISOString(),
    provider: reconcileForm.provider, model: reconcileForm.model,
    currency: reconcileForm.currency.trim().toUpperCase() || undefined,
    provider_usage: {
      amount: Number(reconcileForm.provider_amount) || 0,
      tokens: Number(reconcileForm.provider_tokens) || 0,
    },
    adjustment: Number(reconcileForm.adjustment) || 0,
    adjustment_reason: reconcileForm.adjustment_reason,
  }), '已保存账单核对记录')
}

function go(path) { router.push(path) }

onMounted(load)
</script>

<template>
  <AppLayout mobile-title="AI 治理与成本" content-mode="workspace">
    <div class="aig-page">
      <header class="ws-page-head aig-head">
        <div>
          <p class="ws-page-sub">按模块、模型与计价版本核算用量、费用与人工接管</p>
          <h1 class="ws-page-title">AI 治理与成本</h1>
        </div>
        <div class="ws-page-actions aig-actions">
          <label class="aig-field">
            <span>统计范围</span>
            <select v-model="hours" class="ws-input" aria-label="统计小时数" @change="reloadOverview">
              <option :value="1">最近 1 小时</option>
              <option :value="24">最近 24 小时</option>
              <option :value="168">最近 7 天</option>
              <option :value="720">最近 30 天</option>
            </select>
          </label>
          <label class="aig-field">
            <span>模块</span>
            <select v-model="moduleFilter" class="ws-input" aria-label="AI 模块筛选" @change="reloadOverview">
              <option value="">全部模块</option>
              <option value="assignment">作业（assignment）</option>
              <option value="exam">考试（exam）</option>
              <option value="lab">实验（lab）</option>
              <option value="practice">自主练习（practice）</option>
            </select>
          </label>
          <button type="button" class="ws-btn ws-btn-sm ws-btn-primary" :disabled="loading" @click="load">刷新</button>
        </div>
      </header>

      <p v-if="actionError" class="ws-alert is-danger" role="alert">{{ actionError }}</p>
      <p v-if="actionNotice" class="ws-alert is-info" role="status">{{ actionNotice }}</p>

      <div v-if="loading && !overview" class="aig-state" role="status">正在加载 AI 用量与成本…</div>
      <div v-else-if="error && !overview" class="ws-alert is-danger" role="alert">
        <span>{{ error }}</span>
        <button type="button" class="ws-btn ws-btn-sm" @click="load">重试</button>
      </div>

      <template v-else-if="overview">
        <div v-if="error" class="ws-alert is-danger" role="alert">
          <span>刷新失败：{{ error }}（以下为上次成功读取的数据）</span>
          <button type="button" class="ws-btn ws-btn-sm" @click="load">重试</button>
        </div>

        <p v-if="!status.enabled" class="ws-alert is-warning">
          外部 AI 默认关闭（DAI_AI_ENABLED=false）：不会发出任何外部请求；
          受影响功能：作业 AI 评分、考试 AI 评分、实验 AI 评分、自主练习 AI、Rubric/测试组生成。
        </p>
        <p v-else-if="status.disabled_modules?.length" class="ws-alert is-warning">
          已启用 AI，但以下模块未在允许清单中，保持关闭：{{ status.disabled_modules.join('、') }}。
        </p>

        <div class="aig-stat-grid">
          <div class="aig-stat">
            <span class="ws-muted">总开关 / 配置就绪</span>
            <strong>{{ status.enabled ? '已启用' : '未启用' }} · {{ status.ready ? '就绪' : '未就绪' }}</strong>
            <small>允许模块：{{ (status.allowed_modules || []).join('、') || '无' }} · 模型 {{ status.model || '—' }}</small>
          </div>
          <div class="aig-stat">
            <span class="ws-muted">实际网络尝试</span>
            <strong class="ws-mono">{{ number(summary.attempts) }}</strong>
            <small>逻辑调用 {{ number(summary.logical_calls) }} · 失败率 {{ percent(summary.failure_rate) }}</small>
          </div>
          <div class="aig-stat">
            <span class="ws-muted">估算费用</span>
            <strong class="ws-mono">{{ formatAiCosts(summary) }}</strong>
            <small>未知费用 {{ summary.billed_unknown ?? 0 }} 笔 · 计量缺失 {{ summary.usage_missing ?? 0 }} 笔</small>
          </div>
          <div class="aig-stat">
            <span class="ws-muted">转复核 / 教师改分</span>
            <strong class="ws-mono">{{ number(summary.review_required) }} / {{ number(summary.teacher_overrides) }}</strong>
            <small>教师改分率 {{ percent(summary.teacher_override_rate) }}</small>
          </div>
        </div>

        <section class="aig-card">
          <h2 class="ws-section-title">按模块、用途与模型汇总</h2>
          <div class="ws-table-wrap" tabindex="0" role="region" aria-label="AI 用量台账">
            <table class="ws-table is-stackable">
              <thead>
                <tr>
                  <th scope="col">模块</th><th scope="col">用途</th><th scope="col">模型</th><th scope="col">计价版本</th>
                  <th scope="col">尝试数</th><th scope="col">输入 Token</th><th scope="col">输出 Token</th>
                  <th scope="col">估算费用</th><th scope="col">失败率</th><th scope="col">转复核率</th>
                  <th scope="col">未知费用</th><th scope="col">待核对</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="row in modules" :key="`${row.module}-${row.purpose}-${row.model}-${row.pricing_version_id ?? row.pricing_version}-${row.currency}`">
                  <td data-label="模块">{{ row.module }}</td>
                  <td data-label="用途">{{ row.purpose }}</td>
                  <td data-label="模型" class="ws-mono">{{ row.model }}</td>
                  <td data-label="计价版本" class="ws-mono">{{ row.pricing_version || '未定价' }}</td>
                  <td data-label="尝试数" class="is-numeric">{{ number(row.attempts) }}</td>
                  <td data-label="输入 Token" class="is-numeric">{{ number(row.prompt_tokens) }}</td>
                  <td data-label="输出 Token" class="is-numeric">{{ number(row.completion_tokens) }}</td>
                  <td data-label="估算费用" class="is-numeric">{{ money(row.estimated_cost, row.currency) }}</td>
                  <td data-label="失败率" class="is-numeric">{{ percent(row.failure_rate) }} <small class="ws-muted">n={{ row.attempts }}</small></td>
                  <td data-label="转复核率" class="is-numeric">{{ percent(row.review_required_rate) }} <small class="ws-muted">n={{ row.eligible_results ?? 0 }}</small></td>
                  <td data-label="未知费用" class="is-numeric">{{ row.billed_unknown ?? 0 }}</td>
                  <td data-label="待核对" class="is-numeric">{{ (row.usage_missing || 0) + (row.priced_missing || 0) }}</td>
                </tr>
                <tr v-if="!modules.length">
                  <td colspan="12" class="ws-muted aig-empty-cell">所选范围内没有实际 AI 调用记录。</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>

        <section class="aig-card">
          <h2 class="ws-section-title">积压与人工接管</h2>
          <div class="ws-table-wrap" tabindex="0" role="region" aria-label="AI 积压队列">
            <table class="ws-table is-stackable">
              <thead>
                <tr>
                  <th scope="col">队列</th><th scope="col">待处理</th><th scope="col">运行</th>
                  <th scope="col">待复核</th><th scope="col">最久等待</th><th scope="col">在线 Worker</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="item in overview.backlog || []" :key="item.workload">
                  <td data-label="队列">{{ item.label }}</td>
                  <td data-label="待处理" class="is-numeric">{{ item.pending }}</td>
                  <td data-label="运行" class="is-numeric">{{ item.running }}</td>
                  <td data-label="待复核" class="is-numeric">{{ item.pending_review }}</td>
                  <td data-label="最久等待" class="is-numeric">{{ item.oldest_wait_seconds == null ? '—' : `${item.oldest_wait_seconds} 秒` }}</td>
                  <td data-label="在线 Worker" class="is-numeric">{{ item.online_replicas }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <div class="aig-links">
            <button type="button" class="ws-link" @click="go('/admin/ai-grading')">进入 AI 评分复核</button>
            <button type="button" class="ws-link" @click="go('/admin/monitoring?tab=ai')">运行监控 · AI</button>
          </div>
        </section>

        <section class="aig-card">
          <h2 class="ws-section-title">预算与提醒</h2>
          <form class="aig-form" novalidate @submit.prevent="saveBudget">
            <label class="aig-field"><span>范围</span><input v-model="budgetForm.scope" class="ws-input" placeholder="global / module:exam"></label>
            <label class="aig-field"><span>周期</span>
              <select v-model="budgetForm.period" class="ws-input"><option value="daily">每日</option><option value="monthly">每月</option></select>
            </label>
            <label class="aig-field"><span>币种</span><input v-model="budgetForm.currency" class="ws-input"></label>
            <label class="aig-field"><span>预算金额</span><input v-model.number="budgetForm.amount" class="ws-input" type="number" min="0" step="0.01"></label>
            <label class="aig-field"><span>提醒比例（逗号分隔）</span><input v-model="budgetForm.alert_ratios" class="ws-input"></label>
            <button type="submit" class="ws-btn ws-btn-primary">保存预算</button>
          </form>
          <div class="ws-table-wrap" tabindex="0" role="region" aria-label="预算配置">
            <table class="ws-table is-stackable">
              <thead>
                <tr><th scope="col">范围</th><th scope="col">周期</th><th scope="col">币种</th><th scope="col">金额</th><th scope="col">当前用量</th><th scope="col">使用率</th><th scope="col">提醒比例</th><th scope="col">生效</th></tr>
              </thead>
              <tbody>
                <tr v-for="budget in budgets" :key="budget.id">
                  <td data-label="范围" class="ws-mono">{{ budget.scope }}</td>
                  <td data-label="周期">{{ budget.period }}</td>
                  <td data-label="币种">{{ budget.currency }}</td>
                  <td data-label="金额" class="is-numeric">{{ budget.amount }}</td>
                  <td data-label="当前用量" class="is-numeric">{{ budget.used ?? '—' }}</td>
                  <td data-label="使用率" class="is-numeric">
                    <span class="ws-badge" :class="(budget.ratio ?? 0) >= 1 ? 'is-danger' : ((budget.ratio ?? 0) >= 0.8 ? 'is-warning' : 'is-primary')">
                      {{ budget.ratio == null ? '—' : `${Math.round(budget.ratio * 100)}%` }}
                    </span>
                  </td>
                  <td data-label="提醒比例">{{ (budget.alert_ratios || []).join(' / ') }}</td>
                  <td data-label="生效">{{ budget.active === false ? '否' : '是' }} · v{{ budget.version }}</td>
                </tr>
                <tr v-if="!budgets.length"><td colspan="8" class="ws-muted aig-empty-cell">尚未配置预算。</td></tr>
              </tbody>
            </table>
          </div>
          <p v-if="budgetsActive.length" class="ws-muted aig-meta">预算提醒由告警规则 ai_budget 评估；达到比例发送事件通知，不阻断教学评分（按策略转入复核）。</p>
        </section>

        <section class="aig-card">
          <h2 class="ws-section-title">计价版本</h2>
          <form class="aig-form" novalidate @submit.prevent="createPricing">
            <label class="aig-field"><span>供应方</span><input v-model="pricingForm.provider" class="ws-input" required></label>
            <label class="aig-field"><span>模型</span><input v-model="pricingForm.model" class="ws-input" required></label>
            <label class="aig-field"><span>币种</span><input v-model="pricingForm.currency" class="ws-input"></label>
            <label class="aig-field"><span>计价单位</span>
              <select v-model="pricingForm.unit" class="ws-input">
                <option value="per_1k_tokens">每千 Token</option>
                <option value="per_1m_tokens">每百万 Token</option>
              </select>
            </label>
            <label class="aig-field"><span>输入单价</span><input v-model.number="pricingForm.prompt_price" class="ws-input" type="number" step="0.0001" min="0"></label>
            <label class="aig-field"><span>输出单价</span><input v-model.number="pricingForm.completion_price" class="ws-input" type="number" step="0.0001" min="0"></label>
            <label class="aig-field"><span>版本</span><input v-model="pricingForm.version" class="ws-input" required></label>
            <label class="aig-field aig-grow"><span>备注</span><input v-model="pricingForm.note" class="ws-input"></label>
            <button type="submit" class="ws-btn ws-btn-primary">新增计价版本</button>
          </form>
          <div class="ws-table-wrap" tabindex="0" role="region" aria-label="计价版本">
            <table class="ws-table is-stackable">
              <thead>
                <tr><th scope="col">供应方</th><th scope="col">模型</th><th scope="col">版本</th><th scope="col">币种</th><th scope="col">单位</th><th scope="col">输入价</th><th scope="col">输出价</th><th scope="col">生效区间</th></tr>
              </thead>
              <tbody>
                <tr v-for="row in pricing" :key="row.id">
                  <td data-label="供应方">{{ row.provider }}</td>
                  <td data-label="模型" class="ws-mono">{{ row.model }}</td>
                  <td data-label="版本" class="ws-mono">{{ row.version }}</td>
                  <td data-label="币种">{{ row.currency }}</td>
                  <td data-label="单位">{{ row.unit }}</td>
                  <td data-label="输入价" class="is-numeric">{{ row.prompt_price }}</td>
                  <td data-label="输出价" class="is-numeric">{{ row.completion_price }}</td>
                  <td data-label="生效区间">{{ stamp(row.effective_from) }} ~ {{ row.effective_to ? stamp(row.effective_to) : '长期' }}</td>
                </tr>
                <tr v-if="!pricing.length"><td colspan="8" class="ws-muted aig-empty-cell">尚未配置计价版本；未定价调用费用显示为待核对。</td></tr>
              </tbody>
            </table>
          </div>
        </section>

        <section class="aig-card">
          <h2 class="ws-section-title">供应方账单核对</h2>
          <form class="aig-form" novalidate @submit.prevent="createReconciliation">
            <label class="aig-field"><span>区间开始</span><input v-model="reconcileForm.period_start" class="ws-input" type="datetime-local" required></label>
            <label class="aig-field"><span>区间结束</span><input v-model="reconcileForm.period_end" class="ws-input" type="datetime-local" required></label>
            <label class="aig-field"><span>供应方</span><input v-model="reconcileForm.provider" class="ws-input"></label>
            <label class="aig-field"><span>模型</span><input v-model="reconcileForm.model" class="ws-input"></label>
            <label class="aig-field"><span>账单币种</span><input v-model="reconcileForm.currency" class="ws-input" maxlength="8" placeholder="单一币种自动识别"></label>
            <label class="aig-field"><span>账单金额</span><input v-model="reconcileForm.provider_amount" class="ws-input" type="number" step="0.0001"></label>
            <label class="aig-field"><span>账单 Token</span><input v-model="reconcileForm.provider_tokens" class="ws-input" type="number" step="1"></label>
            <label class="aig-field"><span>调整金额</span><input v-model="reconcileForm.adjustment" class="ws-input" type="number" step="0.0001"></label>
            <label class="aig-field aig-grow"><span>调整依据</span><input v-model="reconcileForm.adjustment_reason" class="ws-input"></label>
            <button type="submit" class="ws-btn ws-btn-primary">保存核对记录</button>
          </form>
          <div class="ws-table-wrap" tabindex="0" role="region" aria-label="账单核对记录">
            <table class="ws-table is-stackable">
              <thead>
                <tr><th scope="col">区间</th><th scope="col">供应方</th><th scope="col">模型</th><th scope="col">账单金额</th><th scope="col">平台估算</th><th scope="col">调整金额</th><th scope="col">差异</th><th scope="col">缺失用量</th><th scope="col">状态</th><th scope="col">调整依据</th></tr>
              </thead>
              <tbody>
                <tr v-for="row in reconciliations" :key="row.id">
                  <td data-label="区间">{{ stamp(row.period_start) }} ~ {{ stamp(row.period_end) }}</td>
                  <td data-label="供应方">{{ row.provider || '—' }}</td>
                  <td data-label="模型" class="ws-mono">{{ row.model || '—' }}</td>
                  <td data-label="账单金额" class="is-numeric">{{ money(row.provider_usage?.amount, row.currency || '币种未记录') }}</td>
                  <td data-label="平台估算" class="is-numeric">{{ money(row.platform_estimated, row.currency || '币种未记录') }}</td>
                  <td data-label="调整金额" class="is-numeric">{{ money(row.adjustment, row.currency || '币种未记录') }}</td>
                  <td data-label="差异" class="is-numeric">{{ money(row.difference, row.currency || '币种未记录') }}</td>
                  <td data-label="缺失用量" class="is-numeric">{{ row.missing_usage_count }}</td>
                  <td data-label="状态">{{ reconciliationStatusLabel(row.status) }}</td>
                  <td data-label="调整依据">{{ row.adjustment_reason || '—' }}</td>
                </tr>
                <tr v-if="!reconciliations.length"><td colspan="10" class="ws-muted aig-empty-cell">暂无账单核对记录。</td></tr>
              </tbody>
            </table>
          </div>
        </section>
      </template>
    </div>
  </AppLayout>
</template>

<style scoped>
.aig-page { display: flex; flex-direction: column; gap: 16px; min-width: 0; }
.aig-head { display: flex; justify-content: space-between; gap: 12px; flex-wrap: wrap; align-items: flex-start; }
.aig-actions { display: flex; gap: 8px; align-items: flex-end; flex-wrap: wrap; }
.aig-field { display: flex; flex-direction: column; gap: 4px; font-size: 13px; color: var(--ws-muted); min-width: 120px; }
.aig-field .ws-input { min-height: var(--ws-input-h, 40px); }
.aig-grow { flex: 1 1 200px; }
.aig-stat-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 12px; }
.aig-stat {
  display: flex; flex-direction: column; gap: 4px; padding: 14px 16px;
  border: 1px solid var(--ws-border); border-radius: var(--ws-radius-md, 6px);
  background: var(--ws-surface); min-width: 0;
}
.aig-stat strong { font-size: 20px; word-break: break-word; }
.aig-stat small { color: var(--ws-muted); font-size: 12px; word-break: break-word; }
.aig-card {
  background: var(--ws-surface); border: 1px solid var(--ws-border);
  border-radius: var(--ws-radius-md, 6px); padding: 16px;
  display: flex; flex-direction: column; gap: 12px; min-width: 0;
}
.aig-form { display: flex; gap: 10px; flex-wrap: wrap; align-items: flex-end; }
.aig-meta { margin: 0; font-size: 12px; }
.aig-state { padding: 24px; text-align: center; color: var(--ws-muted); }
.aig-empty-cell { text-align: center; padding: 16px; }
.aig-links { display: flex; gap: 12px; flex-wrap: wrap; }
.aig-links .ws-link { background: none; border: none; padding: 0; cursor: pointer; text-decoration: underline; color: var(--ws-primary); min-height: 32px; }
@media (max-width: 720px) {
  .aig-form { flex-direction: column; align-items: stretch; }
  .aig-field { min-width: 0; }
  .aig-grow { flex: 0 0 auto; width: 100%; }
  .aig-actions { width: 100%; }
}
</style>
