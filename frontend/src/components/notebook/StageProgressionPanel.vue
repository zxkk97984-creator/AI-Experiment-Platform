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

const emit = defineEmits(['submitted'])
const progression = useProgressionStore()
const experiment = useExperimentStore()
const expandedAttempts = ref({})
const selectedOptionalStageIds = ref([])
const eligibleOptionalStageIds = computed(() => (progression.stages || [])
  .filter(stage => stage.required === false && ['program_passed', 'teacher_confirmed'].includes(stage.state))
  .map(stage => stage.id))

watch([() => experiment.recordId, eligibleOptionalStageIds], ([recordId, eligible], [previousId, previous] = []) => {
  if (recordId !== previousId || !previous) {
    selectedOptionalStageIds.value = [...eligible]
    return
  }
  selectedOptionalStageIds.value = eligible.filter(id => selectedOptionalStageIds.value.includes(id) || !previous.includes(id))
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
  // 服务端按新到旧分页；新增尝试后页边界已变，应回到最新记录。
  for (const stage of stages) {
    if (!expandedAttempts.value[stage.id]) continue
    const before = previous.find(item => item.id === stage.id)
    if (before?.attempt_count !== stage.attempt_count) {
      progression.clearAttempts(stage.id)
      progression.loadAttempts(stage.id)
    }
  }
})

function attemptChecks(attempt) {
  return attempt.checks || []
}
async function submitStages() {
  if (!progression.canSubmit || progression.busy || experiment.submitting) return
  const optionalStageIds = eligibleOptionalStageIds.value.filter(id => selectedOptionalStageIds.value.includes(id))
  const ok = await experiment.submitExperiment({ optional_stage_ids: optionalStageIds })
  if (!ok) return
  try { await progression.refresh() }
  finally { emit('submitted') }
}

defineExpose({ submitStages, selectedOptionalStageIds })
</script>

<template>
  <section v-if="progression.enabled" class="stage-progression" aria-label="分关学习">
    <div class="stage-progression-head">
      <h2>分关学习</h2>
      <span class="stage-progress-pill">必做关 {{ progression.passedRequiredCount }} / {{ progression.requiredStages.length }} 已通过</span>
      <button class="btn btn-ghost btn-sm" type="button" :disabled="progression.loading" @click="progression.refresh()">刷新状态</button>
    </div>
    <p v-if="progression.loading" class="stage-status" role="status">正在加载关卡进度…</p>

    <div v-if="progression.error" class="stage-alert error" role="alert">
      {{ progression.error }}
      <button class="btn btn-ghost btn-sm" type="button" @click="progression.refresh()">重试加载</button>
    </div>
    <p v-if="progression.note" class="stage-note" role="status">{{ progression.note }}</p>
    <div v-if="progression.kernelUnavailable && !progression.recoveryRequired" class="stage-alert error" role="alert">
      运行环境暂不可用，请稍后刷新或联系教师；已保存的作答、输出和过关历史不受影响。
    </div>

    <div v-if="progression.recoveryRequired" class="stage-alert warning stage-recovery" role="alert">
      <strong>运行环境需要恢复</strong>
      <p>内核状态已丢失。代码、输出和过关历史均已保留，可一键在新内核中按顺序重跑前置代码，失败时会停在具体单元格。</p>
      <p v-if="recoveryRange.length" class="stage-recovery-range">待重跑：{{ recoveryRange.map(cellLabel).join(' → ') }}</p>
      <p v-else-if="progression.recoveryTotalCells" class="stage-recovery-range">将按顺序重跑 {{ progression.recoveryTotalCells }} 个前置代码格，失败时停在具体单元格。</p>
      <button class="btn btn-primary btn-sm" type="button" :disabled="!progression.canRecover()" @click="progression.recover()">一键恢复前置状态</button>
    </div>

    <div v-if="progression.hasActiveTask" class="stage-alert running stage-task" role="status">
      {{ progressText }}
      <span v-if="progression.executionTask && experiment.executingCellId" class="stage-task-cell">当前单元格：{{ experiment.executingCellId }}</span>
      <button class="btn btn-ghost btn-sm" type="button" :disabled="!progression.canCancelActive()" @click="progression.cancelActive()">{{ cancelLabel }}</button>
    </div>

    <div v-if="experiment.executionPollingPaused" class="stage-alert warning stage-paused" role="alert">
      本关代码仍在运行，已暂停自动刷新（执行仍在服务端继续）。可继续等待，或刷新页面后从原任务接续。
      <button class="btn btn-ghost btn-sm" type="button" @click="experiment.resumeExecutionPolling()">继续等待执行结果</button>
    </div>

    <p v-if="progression.readOnlyReason()" class="stage-readonly" role="status">
      {{ progression.readOnlyReason() }}
    </p>

    <div class="stage-actions">
      <button
        class="btn btn-primary btn-sm"
        type="button"
        :disabled="!progression.currentStage || !progression.canRunStage(progression.currentStage) || progression.busy || experiment.executionPollingPaused"
        @click="progression.currentStage && progression.runStage(progression.currentStage.id)"
      >运行当前关</button>
      <button
        class="btn btn-secondary btn-sm"
        type="button"
        :disabled="progression.busy || experiment.executionPollingPaused || !progression.runnableStages.length"
        @click="progression.runAll()"
      >运行全部</button>
      <button
        class="btn btn-primary btn-sm"
        type="button"
        :disabled="!progression.canSubmit || progression.busy || experiment.submitting"
        :title="progression.allRequiredPassed ? '正式提交当前作答快照' : '全部必做关通过后才能提交'"
        @click="submitStages"
      >{{ experiment.submitting ? '提交中…' : '提交实验' }}</button>
      <span v-if="!progression.canExecute" class="stage-status" role="status">当前关卡权限不允许执行，请先完成前面的必做关。</span>
      <span v-if="progression.runningAll" class="stage-status" role="status">正在按关卡顺序运行，每个关卡边界等待程序检查…</span>
      <span v-else-if="progression.checkingStageId" class="stage-status" role="status">正在等待程序检查结果…</span>
    </div>

    <ol class="stage-list">
      <li
        v-for="(stage, index) in progression.stages"
        :key="stage.id"
        class="stage-item"
        :class="[stageStateTone(stage.state), { current: progression.currentStage?.id === stage.id }]"
        :data-stage-id="stage.id"
      >
        <div class="stage-item-head">
          <span class="stage-index">{{ index + 1 }}</span>
          <span class="stage-title">{{ stage.title || stage.id }}</span>
          <span class="stage-kind-pill">{{ stage.required === false ? '选做' : '必做' }}</span>
          <span class="stage-state-badge" :class="stageStateTone(stage.state)">{{ stageStateLabel(stage.state) }}</span>
          <span v-if="stage.attempt_count" class="stage-attempt-count">尝试 {{ stage.attempt_count }} 次</span>
          <label class="stage-report-progress" v-if="stage.report_cell_ids?.length">
            <span class="stage-report-pill">报告格 {{ stage.report_cell_ids.length }}</span>
          </label>
        </div>

        <label v-if="eligibleOptionalStageIds.includes(stage.id)">
          <input v-model="selectedOptionalStageIds" type="checkbox" :value="stage.id" :disabled="experiment.submitting" />
          提交时计入选做加分
        </label>

        <div v-if="feedbackLabels[stage.feedback?.status] || stage.feedback?.message" class="stage-feedback" :class="{ stale: stage.feedback.stale }" role="status">
          <strong v-if="feedbackLabels[stage.feedback.status]">{{ feedbackLabels[stage.feedback.status] }}</strong>
          <p v-if="stage.feedback.result?.summary || stage.feedback.message">{{ stage.feedback.result?.summary || stage.feedback.message }}</p>
          <ul v-if="stage.feedback.result?.strengths?.length">
            <li v-for="(item, i) in stage.feedback.result.strengths" :key="i">亮点：{{ item }}</li>
          </ul>
          <ul v-if="stage.feedback.result?.suggestions?.length">
            <li v-for="(item, i) in stage.feedback.result.suggestions" :key="i">建议：{{ item }}</li>
          </ul>
          <span v-if="stage.feedback.stale">该反馈已过期</span>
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
          <button class="btn btn-secondary btn-sm" type="button" :disabled="!progression.canRunStage(stage) || experiment.executionPollingPaused" @click="progression.runStage(stage.id)">运行本关</button>
          <button v-if="progression.canRetryCheck(stage)" class="btn btn-ghost btn-sm" type="button" :disabled="progression.busy" @click="progression.retryCheck(stage.id)">重试检查</button>
          <button class="btn btn-ghost btn-sm" type="button" @click="toggleAttempts(stage.id)">{{ expandedAttempts[stage.id] ? '收起尝试' : '查看尝试记录' }}</button>
        </div>

        <div v-if="expandedAttempts[stage.id]" class="stage-attempts" aria-label="尝试历史">
          <p v-if="attemptOf(stage.id).loading" class="stage-status" role="status">正在加载尝试记录…</p>
          <div v-else-if="attemptOf(stage.id).error" role="alert" class="stage-actions">
            {{ attemptOf(stage.id).error }}
            <button type="button" class="btn btn-ghost btn-sm" @click="progression.loadAttempts(stage.id, attemptOf(stage.id).page)">重试</button>
          </div>
          <p v-else-if="!attemptOf(stage.id).items.length" class="stage-status">暂无尝试记录。</p>
          <ul v-else class="stage-attempt-list">
            <li v-for="attempt in attemptOf(stage.id).items" :key="attempt.id" class="stage-attempt-item">
              <span>第 {{ attempt.attempt_number || attempt.id }} 次 · {{ statusLabel(attempt.status) }}</span>
              <span v-if="attempt.created_at" class="stage-attempt-time">{{ parseApiDateTime(attempt.created_at).toLocaleString('zh-CN') }}</span>
              <ul v-if="attemptChecks(attempt).length">
                <li v-for="check in attemptChecks(attempt)" :key="check.id" :class="checkTone(check)">{{ check.status === 'passed' ? '通过' : '未通过' }} · {{ check.id }}{{ check.message ? `：${check.message}` : '' }}</li>
              </ul>
              <p v-if="attempt.teacher_decision?.action" class="stage-teacher-decision">
                教师{{ attempt.teacher_decision.action === 'confirm' ? '确认通过' : '撤销确认' }}<span v-if="attempt.teacher_decision.reason">：{{ attempt.teacher_decision.reason }}</span>
              </p>
            </li>
          </ul>
          <nav v-if="attemptOf(stage.id).pageCount > 1" class="stage-actions" :aria-label="stage.title + '尝试记录分页'">
            <button type="button" class="btn btn-ghost btn-sm" :disabled="attemptOf(stage.id).page === 1"
              @click="progression.loadAttempts(stage.id, attemptOf(stage.id).page - 1)">上一页</button>
            <span class="stage-status" aria-live="polite">{{ attemptOf(stage.id).page }} / {{ attemptOf(stage.id).pageCount }} · 共 {{ attemptOf(stage.id).total }} 条</span>
            <button type="button" class="btn btn-ghost btn-sm" :disabled="attemptOf(stage.id).page >= attemptOf(stage.id).pageCount"
              @click="progression.loadAttempts(stage.id, attemptOf(stage.id).page + 1)">下一页</button>
          </nav>
        </div>
      </li>
    </ol>

    <NotebookDataFiles :datasets="progression.datasets" />
  </section>
</template>
<style scoped>
.stage-progression { margin-block: var(--space-4); padding: var(--space-4); border: 1px solid var(--border); border-radius: var(--radius-md); background: var(--surface); }
.stage-progression-head { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2); }
.stage-progression-head h2 { font-size: var(--text-lg); margin: 0; }
.stage-progress-pill { border-radius: var(--radius-full); padding: 2px 10px; background: var(--accent-soft); color: var(--accent); font-size: var(--text-xs); }
.stage-status { color: var(--muted); font-size: var(--text-xs); }
.stage-alert { margin-block: var(--space-3); padding: var(--space-3); border-radius: var(--radius-md); font-size: var(--text-sm); }
.stage-alert.error { border-left: 3px solid var(--danger); background: var(--danger-bg); color: var(--danger); }
.stage-alert.warning { border-left: 3px solid var(--warning, var(--accent)); background: var(--warning-bg, var(--accent-soft)); color: var(--fg); }
.stage-alert.running { border-left: 3px solid var(--accent); background: var(--accent-soft); color: var(--accent); }
.stage-alert p { margin: var(--space-1) 0; line-height: 1.6; }
.stage-recovery-range { font-family: var(--font-mono); font-size: var(--text-xs); overflow-wrap: anywhere; }
.stage-task-cell { margin-inline: var(--space-2); font-family: var(--font-mono); font-size: var(--text-xs); }
.stage-note { color: var(--accent); font-size: var(--text-xs); }
.stage-readonly { color: var(--muted); font-size: var(--text-xs); padding: var(--space-2); background: var(--surface-subtle); border-radius: var(--radius-sm); }
.stage-actions { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2); margin-block: var(--space-3); }
.stage-list { list-style: none; padding: 0; margin: 0; display: flex; flex-direction: column; gap: var(--space-2); }
.stage-item { border: 1px solid var(--border); border-radius: var(--radius-md); padding: var(--space-3); }
.stage-item.current { border-color: var(--accent); }
.stage-item.locked { opacity: 0.78; }
.stage-item.passed { border-left: 3px solid var(--success, var(--accent)); }
.stage-item.failed { border-left: 3px solid var(--danger); }
.stage-item.stale { border-left: 3px solid var(--warning, var(--accent)); }
.stage-item.available { border-left: 3px solid var(--accent); }
.stage-item-head { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2); }
.stage-index { font-weight: 600; color: var(--muted); }
.stage-title { font-weight: 600; overflow-wrap: anywhere; }
.stage-kind-pill, .stage-report-pill { border: 1px solid var(--border); border-radius: var(--radius-sm); padding: 0 6px; font-size: var(--text-xs); color: var(--muted); }
.stage-state-badge { border-radius: var(--radius-full); padding: 1px 8px; font-size: var(--text-xs); background: var(--surface-subtle); color: var(--muted); }
.stage-state-badge.passed { background: var(--success-bg, var(--accent-soft)); color: var(--success, var(--accent)); }
.stage-state-badge.failed { background: var(--danger-bg); color: var(--danger); }
.stage-state-badge.available { background: var(--accent-soft); color: var(--accent); }
.stage-state-badge.stale { background: var(--warning-bg, var(--accent-soft)); color: var(--warning, var(--accent)); }
.stage-attempt-count { color: var(--muted); font-size: var(--text-xs); }
.stage-feedback { font-size: var(--text-sm); color: var(--muted); margin: var(--space-2) 0 0; }
.stage-feedback.stale { color: var(--warning, var(--muted)); }
.stage-checks { list-style: none; padding: 0; margin: var(--space-2) 0 0; display: flex; flex-direction: column; gap: 2px; }
.stage-check { display: flex; gap: var(--space-2); align-items: baseline; font-size: var(--text-xs); }
.stage-check.passed { color: var(--success, var(--accent)); }
.stage-check.failed { color: var(--danger); }
.stage-check.pending, .stage-check.unavailable { color: var(--muted); }
.check-mark { font-weight: 700; }
.stage-locked-hint, .stage-stale-hint { color: var(--muted); font-size: var(--text-xs); margin: var(--space-2) 0 0; }
.stage-stale-hint { color: var(--warning, var(--accent)); }
.stage-item-actions { display: flex; flex-wrap: wrap; gap: var(--space-2); margin-top: var(--space-2); }
.stage-attempts { margin-top: var(--space-2); border-top: 1px dashed var(--border); padding-top: var(--space-2); }
.stage-attempt-list { list-style: none; padding: 0; margin: 0; display: flex; flex-direction: column; gap: var(--space-2); }
.stage-attempt-item { font-size: var(--text-xs); color: var(--muted); }
.stage-attempt-item ul { margin: var(--space-1) 0 0; padding-left: var(--space-4); }
.stage-attempt-item li.passed { color: var(--success, var(--accent)); }
.stage-attempt-item li.failed { color: var(--danger); }
.stage-attempt-time { margin-left: var(--space-2); }
.stage-teacher-decision { margin: var(--space-1) 0 0; color: var(--accent); }
</style>
