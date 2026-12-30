<script setup>
// 任务恢复中心（02.4）：按分类查看中断任务、影响预览、带原因与幂等标识执行恢复、审计记录。
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import { adminTaskRecoveryAPI, opsErrorMessage, requestIdOf } from '../../api/adminMonitoring.js'
import { createLatestRequestGuard } from '../../utils/latestRequest.js'
import { formatDateTime } from '../../utils/format.js'

const route = useRoute()
const router = useRouter()
const guard = createLatestRequestGuard()
const previewGuard = createLatestRequestGuard()

const TASK_TYPES = [
  { value: '', label: '全部类型' },
  { value: 'judge_assignment', label: '作业判题' },
  { value: 'judge_exam', label: '考试判题' },
  { value: 'ai_grade_formal', label: '正式 AI 评分' },
  { value: 'ai_grade_practice', label: '练习 AI 评分' },
  { value: 'lab_run', label: '实验运行' },
  { value: 'kernel_exec', label: '内核执行' },
  { value: 'account_batch', label: '账号批处理' },
  { value: 'environment_build', label: '环境镜像构建' },
]
const CATEGORY_LABELS = {
  unclaimed: '已入库未认领',
  interrupted: '执行中断',
  result_written_receipt_missing: '结果已写、回执缺失',
  manual_finalized: '人工已定分',
  ownership_conflict_or_external_unknown: '归属冲突或外部结果未知',
}
const ACTION_LABELS = {
  requeue: '补发唤醒 / 重新入队',
  rebuild_receipt: '重建回执 / 汇总',
  to_review: '转人工复核',
  freeze: '冻结自动重试',
  preserve: '保留人工最终分',
}

const loading = ref(false)
const error = ref('')
const actionError = ref('')
const actionNotice = ref('')
const tasks = ref([])
const counts = ref({})
const audits = ref([])
const taskType = ref(typeof route.query.task_type === 'string' ? route.query.task_type : '')
const category = ref('')
const selected = ref(null)
const preview = ref(null)
const previewLoading = ref(false)
const panelRef = ref(null)
const executeForm = reactive({ action: '', reason: '', idempotencyKey: '' })
const executing = ref(false)
const canExecute = computed(() => !executing.value && !previewLoading.value
  && preview.value?.allowed === true && preview.value.action === executeForm.action
  && Boolean(selected.value?.state_version) && preview.value.task.state_version === selected.value.state_version)

function stamp(value) { return value ? formatDateTime(value, { seconds: true }) : '—' }

// 将原始秒数格式化为可读中文时长，避免表格里出现「1433944 秒前」。
function relativeAge(value) {
  if (value == null || value === '') return ''
  const numeric = Number(value)
  if (!Number.isFinite(numeric)) return ''
  const sec = Math.max(0, Math.round(numeric))
  if (sec < 60) return `${sec} 秒前`
  if (sec < 3600) return `${Math.floor(sec / 60)} 分钟前`
  if (sec < 86400) {
    const hours = Math.floor(sec / 3600)
    const minutes = Math.floor((sec % 3600) / 60)
    return `${hours} 小时 ${minutes} 分钟前`
  }
  const days = Math.floor(sec / 86400)
  const hours = Math.floor((sec % 86400) / 3600)
  return `${days} 天 ${hours} 小时前`
}

function revealOperationPanel() {
  const panel = panelRef.value
  if (!panel) return
  if (typeof panel.scrollIntoView === 'function') {
    panel.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
  }
  if (typeof panel.focus === 'function') panel.focus({ preventScroll: true })
}

function syncQuery() {
  const query = { ...route.query }
  if (taskType.value) query.task_type = taskType.value
  else delete query.task_type
  Promise.resolve(router.replace({ query })).catch(() => {})
}

async function loadTasks() {
  const token = guard.begin()
  loading.value = true
  error.value = ''
  try {
    const params = { limit: 200 }
    if (taskType.value) params.task_type = taskType.value
    if (category.value) params.category = category.value
    const [listRes, auditRes] = await Promise.all([
      adminTaskRecoveryAPI.tasks(params),
      adminTaskRecoveryAPI.audits({ limit: 100, task_type: taskType.value || undefined }),
    ])
    if (!guard.isLatest(token)) return
    tasks.value = listRes.data.items || []
    counts.value = listRes.data.counts || {}
    audits.value = auditRes.data.items || []
  } catch (e) {
    if (!guard.isLatest(token)) return
    const rid = requestIdOf(e)
    error.value = rid ? `${opsErrorMessage(e, '加载恢复任务失败')}（请求编号 ${rid}）` : opsErrorMessage(e, '加载恢复任务失败')
  } finally {
    if (guard.isLatest(token)) loading.value = false
  }
}

function clearSelection() {
  previewGuard.invalidate()
  selected.value = null
  preview.value = null
  previewLoading.value = false
  actionError.value = ''
}

async function openTask(task) {
  if (executing.value) return
  clearSelection()
  selected.value = task
  actionNotice.value = ''
  executeForm.reason = ''
  executeForm.idempotencyKey = `rec-${task.task_type}-${task.task_id}-${Date.now().toString(36)}`
  executeForm.action = task.allowed_actions?.[0] || ''
  const previewPromise = executeForm.action ? loadPreview() : Promise.resolve()
  await nextTick()
  revealOperationPanel()
  await previewPromise
}

async function loadPreview() {
  if (executing.value || !selected.value || !executeForm.action) return
  const token = previewGuard.begin()
  preview.value = null
  previewLoading.value = true
  actionError.value = ''
  try {
    const res = await adminTaskRecoveryAPI.preview({
      task_type: selected.value.task_type, task_id: selected.value.task_id, action: executeForm.action,
    })
    if (!previewGuard.isLatest(token)) return
    const { task, action } = res.data
    if (task?.task_id !== selected.value.task_id || task.task_type !== selected.value.task_type
        || task.state_version !== selected.value.state_version || action !== executeForm.action) {
      actionError.value = '任务状态或处理动作已变化，请刷新列表后重新预览。'
      return
    }
    preview.value = res.data
  } catch (e) {
    if (!previewGuard.isLatest(token)) return
    preview.value = null
    const rid = requestIdOf(e)
    actionError.value = rid ? `${opsErrorMessage(e, '预览失败')}（请求编号 ${rid}）` : opsErrorMessage(e, '预览失败')
  } finally {
    if (previewGuard.isLatest(token)) previewLoading.value = false
  }
}

async function executeRecovery() {
  if (!canExecute.value) return
  if (executeForm.reason.trim().length < 2) { actionError.value = '必须填写处理原因（至少 2 个字符）'; return }
  if (!executeForm.idempotencyKey.trim()) { actionError.value = '缺少幂等标识，请刷新后重试'; return }
  executing.value = true
  actionError.value = ''
  actionNotice.value = ''
  try {
    const res = await adminTaskRecoveryAPI.execute({
      task_type: selected.value.task_type,
      task_id: selected.value.task_id,
      action: executeForm.action,
      reason: executeForm.reason.trim(),
      idempotency_key: executeForm.idempotencyKey.trim(),
      expected_state: selected.value.state_version,
    })
    const data = res.data
    if (data.idempotent_replay) {
      actionNotice.value = `该幂等标识已执行过（审计记录 #${data.audit?.id}），未重复处理。`
    } else {
      actionNotice.value = `已执行「${ACTION_LABELS[data.audit?.action] || data.audit?.action}」，结果：${data.audit?.result}`
    }
    clearSelection()
    await loadTasks()
  } catch (e) {
    const rid = requestIdOf(e)
    const message = opsErrorMessage(e, '执行恢复失败')
    actionError.value = rid ? `${message}（请求编号 ${rid}）` : message
  } finally {
    executing.value = false
  }
}

async function filterChanged() {
  if (executing.value) return
  clearSelection()
  actionNotice.value = ''
  syncQuery()
  await loadTasks()
}

function stateSummary(task) {
  const s = task.state || {}
  const parts = []
  if (s.grading_status) parts.push(`判题=${s.grading_status}`)
  if (s.status && !s.grading_status) parts.push(`状态=${s.status}`)
  if (s.grading_status && s.status) parts.push(`展示=${s.status}`)
  if (s.attempts != null) parts.push(`尝试=${s.attempts}`)
  if (s.attempt_number != null) parts.push(`构建轮次=${s.attempt_number}`)
  if (s.has_claim) parts.push('持有认领')
  if (s.has_lease) parts.push('持有租约')
  if (s.manual_score_at) parts.push('人工定分')
  if (s.score != null) parts.push(`分数=${s.score}`)
  return parts.join(' · ') || '—'
}

const visibleActions = computed(() => selected.value?.allowed_actions || [])
const operationCounts = computed(() => Object.entries(counts.value).filter(([, n]) => n > 0))

onMounted(loadTasks)
onBeforeUnmount(() => {
  guard.invalidate()
  previewGuard.invalidate()
})
</script>

<template>
  <AppLayout mobile-title="任务恢复" content-mode="workspace">
    <div class="rec-page">
      <header class="ws-page-head rec-head">
        <div>
          <p class="ws-page-sub">按任务分类恢复中断工作，保留操作人、原因与处理前后结果</p>
          <h1 class="ws-page-title">任务恢复</h1>
        </div>
        <div class="ws-page-actions rec-actions">
          <label class="rec-field">
            <span>任务类型</span>
            <select :disabled="executing" v-model="taskType" class="ws-input" aria-label="任务类型" @change="filterChanged">
              <option v-for="item in TASK_TYPES" :key="item.value" :value="item.value">{{ item.label }}</option>
            </select>
          </label>
          <label class="rec-field">
            <span>异常分类</span>
            <select :disabled="executing" v-model="category" class="ws-input" aria-label="异常分类" @change="filterChanged">
              <option value="">全部分类</option>
              <option v-for="(label, key) in CATEGORY_LABELS" :key="key" :value="key">{{ label }}</option>
            </select>
          </label>
          <button type="button" class="ws-btn ws-btn-sm ws-btn-primary" :disabled="loading || executing" @click="filterChanged">刷新</button>
        </div>
      </header>

      <div class="rec-summary">
        <span v-for="[key, count] in operationCounts" :key="key" class="ws-badge" :class="key === 'manual_finalized' ? 'is-info' : 'is-warning'">
          {{ CATEGORY_LABELS[key] || key }}：{{ count }}
        </span>
        <span v-if="!operationCounts.length && !loading" class="ws-muted">未发现需要恢复的异常任务。</span>
      </div>

      <p v-if="actionError" class="ws-alert is-danger" role="alert">{{ actionError }}</p>
      <p v-if="actionNotice" class="ws-alert is-info" role="status">{{ actionNotice }}</p>

      <div v-if="loading && !tasks.length" class="rec-state" role="status">正在加载恢复任务…</div>
      <div v-else-if="error" class="ws-alert is-danger" role="alert">
        <span>{{ error }}</span>
        <button type="button" class="ws-btn ws-btn-sm" @click="loadTasks">重试</button>
      </div>

      <template v-else>
        <div v-if="!tasks.length" class="ws-empty">
          <strong>当前条件下没有异常任务</strong>
          <p>未认领、执行中断、回执缺失、人工定分与归属冲突任务会在这里分类列出。</p>
        </div>
        <div v-else class="ws-table-wrap" tabindex="0" role="region" aria-label="异常任务列表">
          <table class="ws-table is-stackable">
            <thead>
              <tr>
                <th scope="col">任务</th><th scope="col">分类</th><th scope="col">原因</th>
                <th scope="col">状态摘要</th><th scope="col">最后活动</th><th scope="col">允许动作</th><th scope="col">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="task in tasks" :key="`${task.task_type}-${task.task_id}`" :data-task="`${task.task_type}:${task.task_id}`">
                <td data-label="任务">
                  <strong class="ws-mono">{{ task.task_type }}#{{ task.task_id }}</strong>
                </td>
                <td data-label="分类">
                  <span class="ws-badge" :class="task.category === 'manual_finalized' ? 'is-info' : 'is-warning'">
                    {{ task.category_label || CATEGORY_LABELS[task.category] || task.category }}
                  </span>
                </td>
                <td data-label="原因">{{ task.reason }}</td>
                <td data-label="状态摘要">{{ stateSummary(task) }}</td>
                <td data-label="最后活动">
                  {{ stamp(task.last_activity_at) }}
                  <small v-if="task.last_activity_age_seconds != null" class="ws-muted">（{{ relativeAge(task.last_activity_age_seconds) }}）</small>
                </td>
                <td data-label="允许动作">
                  <span v-for="action in task.allowed_actions" :key="action" class="ws-badge">{{ ACTION_LABELS[action] || action }}</span>
                </td>
                <td data-label="操作" class="is-actions">
                  <button type="button" class="ws-btn ws-btn-sm" :disabled="executing" @click="openTask(task)">预览与处理</button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <section v-if="selected" ref="panelRef" class="rec-card rec-card-focus" tabindex="-1" aria-label="任务恢复操作">
          <header class="rec-detail-head">
            <h2 class="ws-section-title">
              {{ selected.task_type }}#{{ selected.task_id }} · {{ selected.category_label }}
            </h2>
            <button type="button" class="ws-btn ws-btn-sm" :disabled="executing" @click="clearSelection">取消</button>
          </header>
          <p class="ws-muted rec-reason">{{ selected.reason }}</p>
          <p class="ws-muted rec-meta">状态版本：<span class="ws-mono">{{ selected.state_version }}</span></p>

          <div class="rec-form">
            <label class="rec-field">
              <span>处理动作</span>
              <select :disabled="executing" v-model="executeForm.action" class="ws-input" aria-label="处理动作" @change="loadPreview">
                <option v-for="action in visibleActions" :key="action" :value="action">{{ ACTION_LABELS[action] || action }}</option>
              </select>
            </label>
            <label class="rec-field rec-grow">
              <span>处理原因（必填）</span>
              <input :disabled="executing" v-model="executeForm.reason" class="ws-input" maxlength="500" placeholder="例如：Worker 崩溃后核对认领已过期">
            </label>
            <label class="rec-field">
              <span>幂等标识</span>
              <input :disabled="executing" v-model="executeForm.idempotencyKey" class="ws-input ws-mono" maxlength="80" aria-label="幂等标识">
            </label>
          </div>

          <div v-if="previewLoading" class="rec-state" role="status">正在生成影响预览…</div>
          <div v-else-if="preview" class="rec-preview">
            <h3>影响预览</h3>
            <p v-if="!preview.allowed" class="ws-error">{{ preview.blocking_reason || '当前状态不允许该操作' }}</p>
            <template v-else>
              <p class="ws-muted">{{ preview.note }}</p>
              <pre>{{ JSON.stringify(preview.planned_changes, null, 2) }}</pre>
            </template>
          </div>

          <details class="rec-details">
            <summary>处理前状态</summary>
            <pre>{{ JSON.stringify(selected.state, null, 2) }}</pre>
          </details>

          <div>
            <button
              type="button"
              class="ws-btn ws-btn-primary"
              :disabled="!canExecute"
              @click="executeRecovery"
            >
              {{ executing ? '执行中…' : '执行恢复' }}
            </button>
          </div>
        </section>

        <section class="rec-card" aria-label="恢复审计记录">
          <h2 class="ws-section-title">恢复审计记录</h2>
          <div class="ws-table-wrap" tabindex="0" role="region" aria-label="恢复审计">
            <table class="ws-table is-stackable">
              <thead>
                <tr>
                  <th scope="col">时间</th><th scope="col">任务</th><th scope="col">分类</th>
                  <th scope="col">动作</th><th scope="col">原因</th><th scope="col">结果</th>
                  <th scope="col">幂等标识</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="audit in audits" :key="audit.id">
                  <td data-label="时间">{{ stamp(audit.created_at) }}</td>
                  <td data-label="任务" class="ws-mono">{{ audit.task_type }}#{{ audit.task_id }}</td>
                  <td data-label="分类">{{ CATEGORY_LABELS[audit.category] || audit.category }}</td>
                  <td data-label="动作">{{ ACTION_LABELS[audit.action] || audit.action }}</td>
                  <td data-label="原因">{{ audit.reason }}</td>
                  <td data-label="结果"><span class="ws-badge" :class="audit.result === 'succeeded' ? 'is-primary' : 'is-danger'">{{ audit.result }}</span></td>
                  <td data-label="幂等标识" class="ws-mono">{{ audit.idempotency_key }}</td>
                </tr>
                <tr v-if="!audits.length">
                  <td colspan="7" class="ws-muted rec-empty-cell">暂无恢复操作记录。</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>
      </template>
    </div>
  </AppLayout>
</template>

<style scoped>
.rec-page { display: flex; flex-direction: column; gap: 16px; min-width: 0; }
.rec-head { display: flex; justify-content: space-between; gap: 12px; flex-wrap: wrap; align-items: flex-start; }
.rec-actions { display: flex; gap: 8px; align-items: flex-end; flex-wrap: wrap; }
.rec-field { display: flex; flex-direction: column; gap: 4px; font-size: 13px; color: var(--ws-muted); min-width: 140px; }
.rec-field .ws-input { min-height: var(--ws-input-h, 40px); }
.rec-grow { flex: 1 1 260px; }
.rec-summary { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
.rec-card {
  background: var(--ws-surface);
  border: 1px solid var(--ws-border);
  border-radius: var(--ws-radius-md, 6px);
  padding: 16px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
}
.rec-card-focus:focus { outline: 2px solid var(--ws-primary); outline-offset: 2px; }
.rec-detail-head { display: flex; justify-content: space-between; gap: 8px; align-items: center; flex-wrap: wrap; }
.rec-reason { margin: 0; }
.rec-meta { margin: 0; font-size: 12px; }
.rec-form { display: flex; gap: 10px; flex-wrap: wrap; align-items: flex-end; }
.rec-preview { background: var(--ws-surface-subtle); border-radius: var(--ws-radius-md, 6px); padding: 12px; }
.rec-preview h3 { margin: 0 0 6px; font-size: 14px; }
.rec-preview pre, .rec-details pre {
  margin: 6px 0 0;
  padding: 8px;
  background: var(--ws-surface-subtle);
  border-radius: var(--ws-radius, 4px);
  font-size: 12px;
  overflow: auto;
  max-height: 240px;
  white-space: pre-wrap;
  word-break: break-word;
}
.rec-details summary { cursor: pointer; color: var(--ws-primary); font-size: 13px; }
.rec-state { padding: 24px; text-align: center; color: var(--ws-muted); }
.rec-empty-cell { text-align: center; padding: 16px; }
@media (max-width: 720px) {
  .rec-form { flex-direction: column; align-items: stretch; }
  .rec-field { min-width: 0; }
  .rec-grow { flex: 0 0 auto; width: 100%; }
  .rec-actions { width: 100%; }
}
</style>
