<script setup>
// 管理员练习设置页：判题方式切换（普通 / AI）+ 额度与并发配置 + AI 预检未就绪清单。
// 六态：加载 / 空数据（暂无未就绪题目）/ 失败 / 排队（队列积压）/ 额度耗尽 / 权限不足。
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { onBeforeRouteLeave, RouterLink, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import DashboardAsyncState from '../../components/dashboard/DashboardAsyncState.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import PracticeNotice from '../../components/practice/PracticeNotice.vue'
import {
  formatTokenCount,
  gradingModeMeta,
  missingRequirementsText,
  practiceErrorMessage,
} from '../../components/practice/practiceHelpers.js'
import { adminPracticeAPI } from '../../api/practice.js'
import { isNavigationApproved, registerDraftSource, requestNavigation } from '../../composables/useLeaveGuard.js'
import { formatDateTime } from '../../utils/format.js'
import { useAppStore } from '../../stores/app.js'

const app = useAppStore()
const router = useRouter()

const loading = ref(true)
const error = ref('')
const forbidden = ref(false)
const saving = ref(false)
const switching = ref(false)
const quotaExhausted = ref(false)
const settings = ref(null)
const preflight = ref(null)
const blocked = ref([])

const quotaFields = [
  { key: 'daily_submission_cap_per_student', label: '每生每日提交上限', min: 0, max: 10000 },
  { key: 'daily_ai_budget_tokens', label: '每日 AI 预算（tokens）', min: 0, max: 100000000 },
  { key: 'daily_ai_budget_amount', label: '每日 AI 预算（金额）', min: 0, max: 1000000, decimal: true },
  { key: 'max_concurrent_practice_jobs', label: '练习队列并发上限', min: 1, max: 16 },
]

const form = ref({})
const busy = computed(() => switching.value || saving.value)

const quotaChanges = computed(() => {
  if (!settings.value) return {}
  return Object.fromEntries(quotaFields
    .filter(({ key }) => form.value[key] !== settings.value[key])
    .map(({ key }) => [key, form.value[key]]))
})

// 前三项 0 明确表示不限，空值/空白一律视为无效（绝不转成 0）。
const quotaError = computed(() => {
  if (!settings.value) return ''
  for (const { key, label, min, max, decimal } of quotaFields) {
    const value = form.value[key]
    if (value === '' || value === null || value === undefined || typeof value === 'boolean' || !Number.isFinite(value)) {
      return `${label}不能为空，须填写 ${min} 至 ${max}${decimal ? ' 的数值' : ' 的整数'}${min === 0 ? '（0 表示不限）' : ''}`
    }
    if (value < min || value > max || (!decimal && !Number.isInteger(value))) {
      return `${label}须填写 ${min} 至 ${max}${decimal ? ' 的数值' : ' 的整数'}`
    }
  }
  return ''
})

const canSave = computed(() => !busy.value && !quotaError.value && Object.keys(quotaChanges.value).length > 0)

function applySettings(data, edits = {}) {
  settings.value = data
  form.value = { ...Object.fromEntries(quotaFields.map(({ key }) => [key, data[key]])), ...edits }
}

const currentMode = computed(() => settings.value?.grading_mode || 'deterministic')
const modeMeta = computed(() => gradingModeMeta(currentMode.value))
const notReady = computed(() => preflight.value?.problems || [])
const preflightReady = computed(() => preflight.value?.ready === true)
const queue = computed(() => preflight.value?.queue || {})
const aiBudget = computed(() => preflight.value?.ai_budget || {})
const aiServiceReady = computed(() => preflight.value?.ai_service_ready !== false)

async function load() {
  const edits = quotaChanges.value
  loading.value = true
  error.value = ''
  forbidden.value = false
  try {
    const [settingsRes, preflightRes] = await Promise.all([
      adminPracticeAPI.getSettings(),
      adminPracticeAPI.getAiPreflight(),
    ])
    applySettings(settingsRes.data, edits)
    blocked.value = []
    preflight.value = preflightRes.data
    quotaExhausted.value = preflightRes.data?.ai_budget?.exhausted === true
  } catch (e) {
    if (e.response?.status === 403) forbidden.value = true
    error.value = practiceErrorMessage(e, '练习设置加载失败，请稍后重试')
    app.showToast(error.value, 'error')
  } finally {
    loading.value = false
  }
}

async function switchMode(mode) {
  if (mode === currentMode.value || busy.value) return
  switching.value = true
  blocked.value = []
  try {
    // 切换至 AI 综合判题前先对全部已发布题目执行全量预检，未就绪则阻止切换。
    if (mode === 'ai') {
      const checkRes = await adminPracticeAPI.getAiPreflight()
      preflight.value = checkRes.data
      quotaExhausted.value = checkRes.data?.ai_budget?.exhausted === true
      if (checkRes.data?.ready !== true) {
        blocked.value = checkRes.data?.problems || []
        app.showToast(`AI 预检未通过，共有 ${blocked.value.length} 道已发布题目未就绪`, 'error')
        return
      }
    }
    await adminPracticeAPI.updateSettings({ grading_mode: mode })
    app.showToast(mode === 'ai' ? '已切换为 AI 综合判题，仅影响新提交' : '已切换为普通判题，仅影响新提交', 'success')
    await load()
  } catch (e) {
    const detail = e.response?.data?.detail
    if (detail?.code === 'AI_PREFLIGHT_FAILED') {
      blocked.value = detail.fields?.problems || []
      app.showToast('AI 预检未通过，请先补齐未就绪题目', 'error')
    } else {
      app.showToast(practiceErrorMessage(e, '切换失败，请稍后重试'), 'error')
    }
  } finally {
    switching.value = false
  }
}

async function saveQuota() {
  if (!canSave.value) return
  saving.value = true
  try {
    const res = await adminPracticeAPI.updateSettings(quotaChanges.value)
    applySettings(res.data)
    app.showToast('额度与并发配置已保存', 'success')
  } catch (e) {
    if (e.response?.status === 429) quotaExhausted.value = true
    app.showToast(practiceErrorMessage(e, '保存失败，请稍后重试'), 'error')
  } finally {
    saving.value = false
  }
}

const unregisterDraft = registerDraftSource('practice-settings-quota', {
  label: '练习额度与并发配置',
  isDirty: () => !forbidden.value && Object.keys(quotaChanges.value).length > 0,
})

onBeforeRouteLeave((to) => {
  if (isNavigationApproved()) return true
  if (forbidden.value || !Object.keys(quotaChanges.value).length) return true
  requestNavigation(() => router.push(to.fullPath), { actionLabel: '离开练习设置' })
  return false
})

onMounted(load)
onBeforeUnmount(unregisterDraft)
</script>

<template>
  <AppLayout content-mode="form" mobile-title="练习设置">
    <section class="ws-page practice-settings">
      <header class="ws-page-head">
        <div>
          <h1 class="ws-page-title">练习设置</h1>
          <p class="ws-page-sub">
            设置新提交使用的判题模式与队列额度。
            <span v-if="!forbidden && settings" class="ws-badge" :class="currentMode === 'ai' ? 'is-primary' : ''">
              当前：{{ modeMeta.label }}
            </span>
          </p>
        </div>
        <div v-if="!forbidden" class="ws-page-actions">
          <RouterLink to="/admin/practice/usage" class="ws-btn">查看用量</RouterLink>
        </div>
      </header>

      <PracticeNotice v-if="forbidden" tone="danger" title="权限不足" assertive>
        练习设置仅管理员可修改，教师账号只能查看只读排行榜。
      </PracticeNotice>

      <template v-else>
        <PracticeNotice v-if="!aiServiceReady" tone="warning" title="AI 判题服务未启用">
          当前环境未启用 AI 服务（或缺少 API Key），AI 判题任务将转入人工复核队列。
        </PracticeNotice>

        <PracticeNotice v-if="quotaExhausted" tone="danger" title="今日额度已用完" assertive>
          AI 预算已用尽，新的 AI 判题提交会被拒绝并显示「今日额度已用完」；普通判题不受影响。
        </PracticeNotice>

        <PracticeNotice v-if="queue.available === false" tone="warning" title="练习判题队列状态暂不可用">
          请稍后刷新查看排队情况。
        </PracticeNotice>
        <PracticeNotice
          v-else-if="Number(queue.queued) > 0"
          tone="warning"
          :title="`练习判题队列积压 ${queue.queued} 项`"
        >
          当前运行 {{ queue.running ?? 0 }} / 上限 {{ queue.max_concurrent ?? form.max_concurrent_practice_jobs }}，超额提交会排队并显示名次。
        </PracticeNotice>

        <DashboardAsyncState :loading="loading" :error="Boolean(error)" :empty="false" @retry="load">
          <div class="settings-grid">
            <section class="settings-main" aria-label="判题方式与预检">
              <h2 class="ws-section-title">判题方式</h2>
              <div class="mode-radios" role="group" aria-label="判题方式">
                <button
                  type="button"
                  class="mode-option"
                  :class="{ 'is-active': currentMode === 'deterministic' }"
                  :aria-pressed="currentMode === 'deterministic'"
                  :disabled="busy"
                  @click="switchMode('deterministic')"
                >
                  <span class="mode-dot" aria-hidden="true"></span>
                  普通判题
                </button>
                <button
                  type="button"
                  class="mode-option"
                  :class="{ 'is-active': currentMode === 'ai' }"
                  :aria-pressed="currentMode === 'ai'"
                  :disabled="busy"
                  @click="switchMode('ai')"
                >
                  <span class="mode-dot" aria-hidden="true"></span>
                  AI 综合判题
                </button>
              </div>

              <div v-if="blocked.length" class="ws-alert is-danger blocked-box" role="alert">
                <p class="blocked-title">
                  切换被拒绝，以下题目尚未准备完成（共 {{ blocked.length }} 道）：
                </p>
                <ul class="blocked-list">
                  <li v-for="item in blocked" :key="item.id">
                    <span>
                      <strong>{{ item.title }}</strong>
                      <span class="blocked-reason"> — {{ missingRequirementsText(item.missing) || '评分标准未锁定或未启用' }}</span>
                    </span>
                    <RouterLink :to="`/admin/practice/problems/${item.id}/edit`" class="ws-link">去补齐</RouterLink>
                  </li>
                </ul>
              </div>

              <div v-else-if="preflight && !preflightReady" class="ws-alert is-warning" role="status">
                当前仍使用{{ modeMeta.label }}。AI 预检有 <strong class="ws-mono">{{ notReady.length }}</strong> 道题未就绪，补齐前无法切换至 AI 综合判题。
              </div>

              <div v-else-if="preflight && preflightReady" class="ws-alert" role="status">
                AI 预检通过：全部已发布题目已具备锁定的评分标准与已启用的评分版本。
              </div>

              <div v-if="notReady.length" class="ws-table-wrap" tabindex="0" role="region" aria-label="AI 预检未就绪清单">
                <table class="ws-table is-stackable">
                  <thead>
                    <tr>
                      <th scope="col">题目</th>
                      <th scope="col">缺少内容</th>
                      <th scope="col" class="is-actions">操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="item in notReady" :key="item.id">
                      <td data-label="题目" class="item-title">{{ item.title }}</td>
                      <td data-label="缺少内容" class="ws-muted">
                        {{ missingRequirementsText(item.missing) || '评分标准或评分版本' }}
                      </td>
                      <td data-label="操作" class="is-actions">
                        <RouterLink :to="`/admin/practice/problems/${item.id}/edit`" class="ws-link">去补齐</RouterLink>
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>

              <div class="preflight-foot">
                <span v-if="preflight?.checked_at" class="ws-help">
                  预检时间：<span class="ws-mono">{{ formatDateTime(preflight.checked_at) }}</span>
                </span>
                <button type="button" class="ws-btn ws-btn-sm preflight-btn" :disabled="busy" @click="load">
                  <AppIcon name="refresh" :size="14" aria-hidden="true" />重新预检
                </button>
              </div>

              <p class="ws-alert neutral-note">
                切换只影响新提交。历史提交保留提交时刻的判题方式与成绩，不重算、不迁移；两种模式的排行榜分别统计。
              </p>
            </section>

            <aside class="settings-rail" aria-label="额度与并发">
              <h2 class="ws-section-title">额度与并发</h2>
              <div class="rail-fields">
                <label v-for="field in quotaFields" :key="field.key" class="ws-field">
                  <span>{{ field.label }}</span>
                  <input
                    v-model.number="form[field.key]"
                    class="ws-input ws-mono"
                    type="number"
                    required
                    :disabled="busy"
                    :min="field.min"
                    :max="field.max"
                    :step="field.decimal ? 'any' : 1"
                    :aria-invalid="Boolean(quotaError && (form[field.key] === '' || !Number.isFinite(form[field.key]) || form[field.key] < field.min || form[field.key] > field.max || (!field.decimal && !Number.isInteger(form[field.key]))))"
                  />
                  <span v-if="field.key === 'daily_ai_budget_amount'" class="ws-help">
                    前三项填 0 表示不限制，留空无效。
                  </span>
                  <span v-if="field.key === 'max_concurrent_practice_jobs'" class="ws-help">
                    支持 1 至 16。
                  </span>
                </label>
              </div>

              <p v-if="quotaError" class="ws-error" role="alert">{{ quotaError }}</p>

              <div class="rail-actions">
                <button type="button" class="ws-btn ws-btn-primary" :disabled="!canSave" @click="saveQuota">
                  {{ saving ? '保存中…' : '保存配置' }}
                </button>
              </div>

              <p v-if="aiBudget.tokens_budget" class="ws-help">
                今日 AI 用量 {{ formatTokenCount(aiBudget.tokens_used ?? 0) }} / {{ formatTokenCount(aiBudget.tokens_budget) }} tokens
              </p>
              <p v-if="aiBudget.amount_budget" class="ws-help">
                今日 AI 费用 {{ Number(aiBudget.amount_used ?? 0).toFixed(2) }} / {{ Number(aiBudget.amount_budget).toFixed(2) }}
              </p>
            </aside>
          </div>
        </DashboardAsyncState>
      </template>
    </section>
  </AppLayout>
</template>

<style scoped>
.practice-settings { display: flex; flex-direction: column; gap: 20px; }

.settings-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 310px;
  gap: 36px;
  align-items: start;
  padding-top: 22px;
  border-top: 1px solid var(--ws-border);
}
.settings-main { display: flex; flex-direction: column; gap: 18px; min-width: 0; }

.mode-radios { display: flex; flex-wrap: wrap; align-items: center; gap: 24px; }
.mode-option {
  display: inline-flex;
  align-items: center;
  gap: 9px;
  padding: 4px 0;
  border: 0;
  background: transparent;
  color: var(--ws-ink);
  font-size: var(--ws-body-size);
  font-weight: 500;
}
.mode-option:disabled { opacity: 0.55; }
.mode-dot {
  position: relative;
  width: 16px;
  height: 16px;
  border-radius: 50%;
  border: 1.5px solid var(--ws-border-strong);
  background: var(--ws-canvas);
  flex: none;
}
.mode-option.is-active .mode-dot { border-color: var(--ws-primary); }
.mode-option.is-active .mode-dot::after {
  content: "";
  position: absolute;
  inset: 3px;
  border-radius: 50%;
  background: var(--ws-primary);
}

.blocked-box { display: flex; flex-direction: column; gap: 8px; }
.blocked-title { margin: 0; font-weight: 600; }
.blocked-list { margin: 0; padding-left: 18px; display: flex; flex-direction: column; gap: 6px; }
.blocked-list li { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.blocked-reason { color: var(--ws-muted); }

.item-title { font-weight: 500; overflow-wrap: anywhere; }

.preflight-foot { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.preflight-btn { margin-left: auto; }
.neutral-note {
  margin: 0;
  border-left-color: var(--ws-muted);
  background: var(--ws-surface-subtle);
  color: var(--ws-ink);
}

.settings-rail {
  padding-left: 28px;
  border-left: 1px solid var(--ws-border);
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-width: 0;
}
.rail-fields { display: flex; flex-direction: column; gap: 14px; }
.rail-actions { display: flex; gap: 10px; margin-top: 2px; }

@media (max-width: 960px) {
  .settings-grid { grid-template-columns: 1fr; gap: 24px; }
  .settings-rail { padding-left: 0; padding-top: 20px; border-left: 0; border-top: 1px solid var(--ws-border); }
}
</style>
