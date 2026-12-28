<script setup>
import { parseApiDateTime } from '../../utils/format.js'
import { computed, ref, watch } from 'vue'
import { useProgressionStore } from '../../stores/progression.js'
import { useExperimentStore } from '../../stores/experiment.js'
import NotebookDataFiles from './NotebookDataFiles.vue'
import { statusLabel } from '../labs/labHelpers.js'
import {
  stageStateLabel,
  stageStateTone,
  taskStateLabel,
} from '../labs/labProgressionHelpers.js'

const props = defineProps({
  selectedStageId: { type: String, default: '' },
})
const emit = defineEmits(['submitted', 'select-stage'])
const progression = useProgressionStore()
const experiment = useExperimentStore()
const expandedAttempts = ref({})
const selectedOptionalStageIds = ref([])
const eligibleOptionalStageIds = computed(() => (progression.stages || [])
  .filter((stage) => stage.required === false && ['program_passed', 'teacher_confirmed'].includes(stage.state))
  .map((stage) => stage.id))

watch([() => experiment.recordId, eligibleOptionalStageIds], ([recordId, eligible], [previousId, previous] = []) => {
  if (recordId !== previousId || !previous) {
    selectedOptionalStageIds.value = [...eligible]
    return
  }
  selectedOptionalStageIds.value = eligible.filter((id) => selectedOptionalStageIds.value.includes(id) || !previous.includes(id))
}, { immediate: true })

const feedbackLabels = {
  queued: 'AI 反馈排队中',
  running: '正在生成 AI 反馈',
  ready: 'AI 学习反馈',
  failed: 'AI 反馈暂不可用，不影响过关',
}

const cancelLabel = computed(() => {
  const kind = progression.activeTask?.kind
  if (kind === 'stage_check') return '停止等待检查'
  if (kind === 'recovery') return '取消恢复'
  return '取消执行'
})

const progressText = computed(() => {
  const task = progression.activeTask
  if (!task) return ''
  const progress = task.progress || {}
  const kindLabel = { execution: '代码执行', stage_check: '程序检查', recovery: '前置状态恢复' }[task.kind] || '任务'
  const position = progress.index != null && progress.total != null ? `（${progress.index}/${progress.total}）` : ''
  return `${kindLabel}${position}：${taskStateLabel(task.status)}`
})

const recoveryRange = computed(() => progression.recoveryCellIds || [])

// 长任务手动继续后执行结束时，主动拉取一次关卡进度，接上服务端自动检查/解锁结果。
watch(() => experiment.executingCellId, (next, previous) => {
  if (previous && !next && progression.enabled) progression.refresh()
})
// 保存失效/执行隐式保存会递增进度版本：同步刷新关卡状态（待重新验证/解锁）。
watch(() => experiment.progressionRevision, (next, previous) => {
  if (next !== previous && progression.enabled) progression.refresh()
})

const attemptOf = (stageId) => progression.attemptsByStage[stageId] || { loading: false, items: [], total: 0 }

function cellLabel(cellId) {
  const cell = (experiment.cells || []).find((item) => item.id === cellId)
  if (!cell) return cellId
  return `${cell.id}（${cell.type === 'code' ? '代码' : 'Markdown'}）`
}
function checksOf(stage) {
  return progression.stageChecks(stage.id)
}
function checkTone(check) {
  if (check.status === 'passed') return 'passed'
  if (check.status === 'failed') return 'failed'
  if (check.status === 'unavailable') return 'unavailable'
  return 'pending'
}
function checkText(check) {
  if (check.status === 'passed') return check.message || check.message_pass || '检查通过'
  if (check.status === 'failed') return check.message || check.message_fail || '尚未通过，请根据提示修正后重试'
  if (check.status === 'unavailable') return check.message || '检查暂不可用，可稍后重试'
  return check.message || '等待检查结果…'
}
function stageTaskLabel(stageId) {
  const task = progression.activeTask
  if (!task || task.stage_id !== stageId) return ''
  return progressText.value
}
async function toggleAttempts(stageId) {
  expandedAttempts.value = { ...expandedAttempts.value, [stageId]: !expandedAttempts.value[stageId] }
  if (expandedAttempts.value[stageId]) await progression.loadAttempts(stageId)
  else progression.clearAttempts(stageId)
}

watch(() => progression.recordId, () => { expandedAttempts.value = {} })
watch(() => progression.stages, (stages, previous) => {
  for (const stage of stages) {
    if (!expandedAttempts.value[stage.id]) continue
    const before = previous?.find((item) => item.id === stage.id)
    if (before?.attempt_count !== stage.attempt_count) {
      progression.clearAttempts(stage.id)
      progression.loadAttempts(stage.id)
    }
  }
})

function attemptChecks(attempt) {
  return attempt.checks || []
}

async function saveDraft() {
  if (experiment.recordReadOnly || experiment.saving || experiment.conflict) return
  await experiment.flushSave()
}

async function submitStages() {
  if (experiment.recordReadOnly || !progression.canSubmit || progression.busy || experiment.submitting) return
  const optionalStageIds = eligibleOptionalStageIds.value.filter((id) => selectedOptionalStageIds.value.includes(id))
  const ok = await experiment.submitExperiment({ optional_stage_ids: optionalStageIds })
  if (!ok) return
  try { await progression.refresh() }
  finally { emit('submitted') }
}

function isStageFocused(stage) {
  if (props.selectedStageId) return props.selectedStageId === stage.id
  return progression.currentStage?.id === stage.id
}

defineExpose({ submitStages, selectedOptionalStageIds })
</script>

<template>
  <section v-if="progression.enabled" class="stage-progression" aria-label="分关学习">
    <div class="stage-progression-head">
      <div>
        <h2 class="ws-section-title stage-heading">分关学习</h2>
        <span class="stage-progress-pill ws-mono">
          必做关 {{ progression.passedRequiredCount }} / {{ progression.requiredStages.length }} 已通过
        </span>
      </div>
      <button class="ws-btn ws-btn-sm ws-btn-ghost" type="button" :disabled="progression.loading" @click="progression.refresh()">
        刷新状态
      </button>
    </div>

    <p v-if="progression.loading" class="stage-status" role="status">正在加载关卡进度…</p>

    <div v-if="progression.error" class="ws-alert is-danger stage-alert error" role="alert">
      <span>{{ progression.error }}</span>
      <button class="ws-btn ws-btn-sm ws-btn-ghost" type="button" @click="progression.refresh()">重试加载</button>
    </div>
    <p v-if="progression.note" class="stage-note" role="status">{{ progression.note }}</p>
    <div v-if="progression.kernelUnavailable && !progression.recoveryRequired" class="ws-alert is-danger stage-alert error" role="alert">
      运行环境暂不可用，请稍后刷新或联系教师；已保存的作答、输出和过关历史不受影响。
    </div>

    <div v-if="progression.recoveryRequired" class="ws-alert is-warning stage-alert warning stage-recovery" role="alert">
      <strong>运行环境需要恢复</strong>
      <p>内核状态已丢失。代码、输出和过关历史均已保留，可一键在新内核中按顺序重跑前置代码，失败时会停在具体单元格。</p>
      <p v-if="recoveryRange.length" class="stage-recovery-range">待重跑：{{ recoveryRange.map(cellLabel).join(' → ') }}</p>
      <p v-else-if="progression.recoveryTotalCells" class="stage-recovery-range">将按顺序重跑 {{ progression.recoveryTotalCells }} 个前置代码格，失败时停在具体单元格。</p>
      <button class="ws-btn ws-btn-sm ws-btn-primary" type="button" :disabled="experiment.recordReadOnly || !progression.canRecover()" @click="progression.recover()">
        一键恢复前置状态
      </button>
    </div>

    <div v-if="progression.hasActiveTask" class="ws-alert is-info stage-alert running stage-task" role="status">
      <div class="stage-task-copy">
        <span>{{ progressText }}</span>
        <span v-if="progression.executionTask && experiment.executingCellId" class="stage-task-cell">
          当前单元格：{{ experiment.executingCellId }}
        </span>
      </div>
      <button class="ws-btn ws-btn-sm ws-btn-ghost" type="button" :disabled="!progression.canCancelActive()" @click="progression.cancelActive()">
        {{ cancelLabel }}
      </button>
    </div>

    <div v-if="experiment.executionPollingPaused" class="ws-alert is-warning stage-alert warning stage-paused" role="alert">
      <span>本关代码仍在运行，已暂停自动刷新（执行仍在服务端继续）。可继续等待，或刷新页面后从原任务接续。</span>
      <button class="ws-btn ws-btn-sm ws-btn-ghost" type="button" @click="experiment.resumeExecutionPolling()">继续等待执行结果</button>
    </div>

    <p v-if="progression.readOnlyReason()" class="ws-alert is-info stage-readonly" role="status">
      {{ progression.readOnlyReason() }}
    </p>

    <!-- 自检与保存区（明确与正式提交分离） -->
    <div class="stage-actions" aria-label="关卡检查操作">
      <button
        class="ws-btn ws-btn-sm ws-btn-primary"
        type="button"
        :disabled="experiment.recordReadOnly || !progression.currentStage || !progression.canRunStage(progression.currentStage) || progression.busy || experiment.executionPollingPaused"
        @click="progression.currentStage && progression.runStage(progression.currentStage.id)"
      >
        运行当前关
      </button>
      <button
        class="ws-btn ws-btn-sm"
        type="button"
        :disabled="experiment.recordReadOnly || progression.busy || experiment.executionPollingPaused || !progression.runnableStages.length"
        @click="progression.runAll()"
      >
        运行全部
      </button>
      <button
        v-if="experiment.dirty"
        class="ws-btn ws-btn-sm ws-btn-ghost"
        type="button"
        :disabled="experiment.recordReadOnly || experiment.saving || experiment.conflict"
        @click="saveDraft"
      >
        {{ experiment.saving ? '保存中…' : '保存草稿' }}
      </button>
    </div>

    <p v-if="!progression.canExecute && !experiment.recordReadOnly" class="stage-status" role="status">当前关卡权限不允许执行，请先完成前面的必做关。</p>
    <p v-if="progression.runningAll" class="stage-status" role="status">正在按关卡顺序运行，每个关卡边界等待程序检查…</p>
    <p v-else-if="progression.checkingStageId" class="stage-status" role="status">正在等待程序检查结果…</p>

    <!-- 过关条件列表 -->
    <div class="stage-list-section">
      <h3 class="sub-heading">过关条件</h3>
      <ol class="stage-list">
        <li
          v-for="(stage, index) in progression.stages"
          :key="stage.id"
          class="stage-item"
          :class="[stageStateTone(stage.state), { current: isStageFocused(stage) }]"
          :data-stage-id="stage.id"
        >
          <div class="stage-item-head" @click="emit('select-stage', stage.id)">
            <span class="stage-index ws-mono">{{ String(index + 1).padStart(2, '0') }}</span>
            <span class="stage-title">{{ stage.title || stage.id }}</span>
            <span class="stage-state-badge" :class="stageStateTone(stage.state)">{{ stageStateLabel(stage.state) }}</span>
          </div>

          <div class="stage-item-meta">
            <span class="stage-kind-pill">{{ stage.required === false ? '选做' : '必做' }}</span>
            <span v-if="stage.attempt_count" class="stage-attempt-count">尝试 {{ stage.attempt_count }} 次</span>
            <span v-if="stage.report_cell_ids?.length" class="stage-report-pill">报告格 {{ stage.report_cell_ids.length }}</span>
          </div>

          <label v-if="eligibleOptionalStageIds.includes(stage.id)" class="optional-check">
            <input v-model="selectedOptionalStageIds" type="checkbox" :value="stage.id" :disabled="experiment.submitting || experiment.recordReadOnly" />
            <span>提交时计入选做加分</span>
          </label>

          <div
            v-if="feedbackLabels[stage.feedback?.status] || stage.feedback?.message"
            class="stage-feedback"
            :class="{ stale: stage.feedback.stale }"
            role="status"
          >
            <strong v-if="feedbackLabels[stage.feedback.status]">{{ feedbackLabels[stage.feedback.status] }}</strong>
            <p v-if="stage.feedback.result?.summary || stage.feedback.message">{{ stage.feedback.result?.summary || stage.feedback.message }}</p>
            <ul v-if="stage.feedback.result?.strengths?.length">
              <li v-for="(item, i) in stage.feedback.result.strengths" :key="i">亮点：{{ item }}</li>
            </ul>
            <ul v-if="stage.feedback.result?.suggestions?.length">
              <li v-for="(item, i) in stage.feedback.result.suggestions" :key="i">建议：{{ item }}</li>
            </ul>
            <span v-if="stage.feedback.stale" class="stale-tag">该反馈已过期</span>
          </div>

          <ul v-if="checksOf(stage).length" class="stage-checks" aria-label="本关检查结果">
            <li v-for="check in checksOf(stage)" :key="check.id" class="stage-check" :class="checkTone(check)">
              <span class="check-mark" aria-hidden="true">{{ check.status === 'passed' ? '✓' : check.status === 'failed' ? '✗' : '…' }}</span>
              <span class="check-message">{{ checkText(check) }}</span>
            </li>
          </ul>

          <p v-if="stage.state === 'locked'" class="stage-locked-hint">完成前面的必做关后自动解锁，可以预览内容但暂不能作答或运行。</p>
          <p v-else-if="stage.state === 'needs_reverify'" class="stage-stale-hint">前面关卡的内容已修改，本关结果需要重新运行验证。</p>
          <p v-if="stageTaskLabel(stage.id)" class="stage-status" role="status">{{ stageTaskLabel(stage.id) }}</p>

          <div class="stage-item-actions">
            <button
              class="ws-btn ws-btn-sm"
              type="button"
              :disabled="experiment.recordReadOnly || !progression.canRunStage(stage) || experiment.executionPollingPaused"
              @click="progression.runStage(stage.id)"
            >运行本关</button>
            <button
              v-if="!experiment.recordReadOnly && progression.canRetryCheck(stage)"
              class="ws-btn ws-btn-sm ws-btn-ghost"
              type="button"
              :disabled="experiment.recordReadOnly || progression.busy"
              @click="progression.retryCheck(stage.id)"
            >重试检查</button>
            <button class="ws-btn ws-btn-sm ws-btn-text" type="button" @click="toggleAttempts(stage.id)">
              {{ expandedAttempts[stage.id] ? '收起尝试' : '查看尝试记录' }}
            </button>
          </div>

          <div v-if="expandedAttempts[stage.id]" class="stage-attempts" aria-label="尝试历史">
            <p v-if="attemptOf(stage.id).loading" class="stage-status" role="status">正在加载尝试记录…</p>
            <div v-else-if="attemptOf(stage.id).error" role="alert" class="stage-actions">
              {{ attemptOf(stage.id).error }}
              <button type="button" class="ws-btn ws-btn-sm ws-btn-ghost" @click="progression.loadAttempts(stage.id, attemptOf(stage.id).page)">重试</button>
            </div>
            <p v-else-if="!attemptOf(stage.id).items.length" class="stage-status">暂无尝试记录。</p>
            <ul v-else class="stage-attempt-list">
              <li v-for="attempt in attemptOf(stage.id).items" :key="attempt.id" class="stage-attempt-item">
                <span>第 {{ attempt.attempt_number || attempt.id }} 次 · {{ statusLabel(attempt.status) }}</span>
                <span v-if="attempt.created_at" class="stage-attempt-time ws-mono">{{ parseApiDateTime(attempt.created_at).toLocaleString('zh-CN') }}</span>
                <ul v-if="attemptChecks(attempt).length">
                  <li v-for="check in attemptChecks(attempt)" :key="check.id" :class="checkTone(check)">
                    {{ check.status === 'passed' ? '通过' : '未通过' }} · {{ check.id }}{{ check.message ? `：${check.message}` : '' }}
                  </li>
                </ul>
                <p v-if="attempt.teacher_decision?.action" class="stage-teacher-decision">
                  教师{{ attempt.teacher_decision.action === 'confirm' ? '确认通过' : '撤销确认' }}<span v-if="attempt.teacher_decision.reason">：{{ attempt.teacher_decision.reason }}</span>
                </p>
              </li>
            </ul>
            <nav v-if="attemptOf(stage.id).pageCount > 1" class="stage-actions" :aria-label="stage.title + '尝试记录分页'">
              <button
                type="button"
                class="ws-btn ws-btn-sm ws-btn-ghost"
                :disabled="attemptOf(stage.id).page === 1"
                @click="progression.loadAttempts(stage.id, attemptOf(stage.id).page - 1)"
              >上一页</button>
              <span class="stage-status ws-mono" aria-live="polite">
                {{ attemptOf(stage.id).page }} / {{ attemptOf(stage.id).pageCount }} · 共 {{ attemptOf(stage.id).total }} 条
              </span>
              <button
                type="button"
                class="ws-btn ws-btn-sm ws-btn-ghost"
                :disabled="attemptOf(stage.id).page >= attemptOf(stage.id).pageCount"
                @click="progression.loadAttempts(stage.id, attemptOf(stage.id).page + 1)"
              >下一页</button>
            </nav>
          </div>
        </li>
      </ol>
    </div>

    <!-- 成绩规则与正式提交（S21 独立分离） -->
    <div class="stage-rules">
      <h3 class="sub-heading">成绩规则</h3>
      <p class="rules-copy">
        按本次评测版本计分。运行与检查结果仅用于核对，全部必做关通过后方可正式提交。
      </p>
      <button
        class="ws-btn stage-submit-btn"
        :class="{ 'ws-btn-primary': progression.canSubmit }"
        type="button"
        :disabled="experiment.recordReadOnly || !progression.canSubmit || progression.busy || experiment.submitting"
        :title="experiment.recordReadOnly ? '当前实验为只读查看模式，无法提交' : progression.allRequiredPassed ? '正式提交当前作答快照' : '全部必做关通过后才能提交'"
        @click="submitStages"
      >
        {{ experiment.submitting ? '提交中…' : '提交实验' }}
      </button>
    </div>

    <NotebookDataFiles :datasets="progression.datasets" />
  </section>
</template>

<style scoped>
.stage-progression {
  min-width: 0;
  color: var(--ws-ink, var(--fg));
}

.stage-progression-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding-bottom: 14px;
  border-bottom: 1px solid var(--ws-border, var(--border));
}

.stage-heading {
  font-size: 18px;
}

.stage-progress-pill {
  display: inline-block;
  margin-top: 4px;
  color: var(--ws-primary, #136548);
  font-size: 12px;
  font-weight: 500;
}

.stage-status {
  margin: 8px 0 0;
  color: var(--ws-muted, var(--muted));
  font-size: 12px;
  line-height: 1.55;
}

.stage-alert {
  margin-top: 12px;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 8px;
}

.stage-alert p {
  margin: 0;
  line-height: 1.55;
}

.stage-task-copy {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.stage-recovery-range,
.stage-task-cell {
  font-family: var(--ws-font-mono, var(--font-mono));
  font-size: 12px;
  overflow-wrap: anywhere;
}

.stage-note {
  margin: 10px 0 0;
  color: var(--ws-primary, #136548);
  font-size: 12px;
  line-height: 1.5;
}

.stage-readonly {
  margin: 12px 0 0;
}

.stage-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-top: 14px;
}

.stage-list-section {
  margin-top: 18px;
}

.sub-heading {
  margin: 0 0 10px;
  font-size: 14px;
  font-weight: 600;
  color: var(--ws-ink, var(--fg));
}

.stage-list {
  list-style: none;
  margin: 0;
  padding: 0;
  border-top: 1px solid var(--ws-border, var(--border));
}

.stage-item {
  padding: 12px 0;
  border-bottom: 1px solid var(--ws-border, var(--border));
}

.stage-item.locked {
  opacity: 0.72;
}

.stage-item-head {
  display: flex;
  align-items: baseline;
  gap: 8px;
  cursor: pointer;
}

.stage-index {
  flex: none;
  font-size: 12px;
  font-weight: 600;
  color: var(--ws-muted, var(--muted));
}

.stage-title {
  flex: 1;
  min-width: 0;
  font-size: 14px;
  font-weight: 600;
  color: var(--ws-ink, var(--fg));
  overflow-wrap: anywhere;
}

.stage-item.current .stage-title {
  color: var(--ws-primary, #136548);
}

.stage-state-badge {
  flex: none;
  font-size: 12px;
  font-weight: 500;
  color: var(--ws-muted, var(--muted));
  white-space: nowrap;
}

.stage-state-badge.passed { color: var(--ws-primary, #136548); }
.stage-state-badge.failed { color: var(--ws-danger, #a23e33); }
.stage-state-badge.available { color: var(--ws-primary, #136548); }
.stage-state-badge.stale { color: var(--ws-warning, #9a5a16); }

.stage-item-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 10px;
  margin-top: 4px;
  font-size: 12px;
  color: var(--ws-muted, var(--muted));
}

.optional-check {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  margin-top: 8px;
  font-size: 12px;
  color: var(--ws-ink, var(--fg));
  cursor: pointer;
}

.optional-check input[type="checkbox"] {
  width: auto;
  height: auto;
  min-height: 0;
  margin: 0;
}

.stage-feedback {
  margin-top: 8px;
  padding: 8px 10px;
  border-left: 2px solid var(--ws-info, #3e6a9a);
  background: var(--ws-sidebar, #f7f7f3);
  font-size: 12px;
  color: var(--ws-ink, var(--fg));
  line-height: 1.55;
}

.stage-feedback.stale {
  border-left-color: var(--ws-warning, #9a5a16);
}

.stage-feedback p {
  margin: 4px 0 0;
}

.stage-feedback ul {
  margin: 4px 0 0;
  padding-left: 16px;
}

.stale-tag {
  display: inline-block;
  margin-top: 4px;
  color: var(--ws-warning, #9a5a16);
  font-weight: 500;
}

.stage-checks {
  list-style: none;
  padding: 0;
  margin: 8px 0 0;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.stage-check {
  display: flex;
  gap: 6px;
  align-items: baseline;
  font-size: 12px;
  line-height: 1.5;
}

.stage-check.passed { color: var(--ws-primary, #136548); }
.stage-check.failed { color: var(--ws-danger, #a23e33); }
.stage-check.pending,
.stage-check.unavailable { color: var(--ws-muted, var(--muted)); }
.check-mark { font-weight: 700; flex: none; }

.stage-locked-hint,
.stage-stale-hint {
  margin: 6px 0 0;
  font-size: 12px;
  line-height: 1.5;
  color: var(--ws-muted, var(--muted));
}

.stage-stale-hint {
  color: var(--ws-warning, #9a5a16);
}

.stage-item-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin-top: 10px;
}

.stage-attempts {
  margin-top: 10px;
  padding-top: 10px;
  border-top: 1px dashed var(--ws-border, var(--border));
}

.stage-attempt-list {
  list-style: none;
  padding: 0;
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.stage-attempt-item {
  font-size: 12px;
  color: var(--ws-muted, var(--muted));
  line-height: 1.5;
}

.stage-attempt-item ul {
  margin: 4px 0 0;
  padding-left: 16px;
}

.stage-attempt-item li.passed { color: var(--ws-primary, #136548); }
.stage-attempt-item li.failed { color: var(--ws-danger, #a23e33); }
.stage-attempt-time { margin-left: 8px; }
.stage-teacher-decision { margin: 4px 0 0; color: var(--ws-primary, #136548); }

.stage-rules {
  margin-top: 20px;
  padding-top: 16px;
}

.rules-copy {
  margin: 0 0 12px;
  color: var(--ws-muted, var(--muted));
  font-size: 13px;
  line-height: 1.6;
}

.stage-submit-btn {
  min-width: 112px;
}
</style>
