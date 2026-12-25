<script setup>
// 练习作答反馈：排队 → 判题 → 确定性测试结果 → AI 四维反馈 → 异议入口。
// 硬约束：AI 未完成时只展示已完成的确定性分 + 「AI 评分未完成」，
// 不显示 0 分、不显示完整 AI 成绩；判题失败同样不折算成分数。
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import AppIcon from '../ui/AppIcon.vue'
import StudentAIGradingResult from '../ai/StudentAIGradingResult.vue'
import PracticeNotice from './PracticeNotice.vue'
import PracticeTestResults from './PracticeTestResults.vue'
import PracticeAppealPanel from './PracticeAppealPanel.vue'
import PracticeCodeEditor from './PracticeCodeEditor.vue'
import {
  aiIncomplete, aiStatusText, computeClockOffsetMs, formatDurationSeconds,
  gradingModeMeta, gradingStatusMeta, isActiveStatus, queuePositionText,
  scoreText, submissionElapsedSeconds, testSummary,
} from './practiceHelpers.js'
import { extractApiQuotaResetAt } from './practiceNavigation.js'
import { formatDateTime } from '../../utils/format.js'

const QUEUED_DELAY_WARN_SECONDS = 30
const RUNNING_DELAY_WARN_SECONDS = 60

const props = defineProps({
  submission: { type: Object, required: true },
  headingTag: { type: String, default: 'h2', validator: value => ['h1', 'h2'].includes(value) },
  /** Hide heading/score summary when parent page (S40) renders them in its own header & right rail. */
  hideHeader: { type: Boolean, default: false },
  hideScore: { type: Boolean, default: false },
  showCodeTab: { type: Boolean, default: true },
  /** 自动轮询是否因等待超时而暂停 */
  pollingPaused: { type: Boolean, default: false },
  /** 是否正在手动刷新状态 */
  refreshing: { type: Boolean, default: false },
  /** 是否在排队/判题提示中提供手动刷新按钮 */
  showRefresh: { type: Boolean, default: false },
  /** 是否在失败/待复核时提供安全的重新提交按钮 */
  canRetry: { type: Boolean, default: false },
})

const selectedPanel = ref('tests')
watch(() => props.submission.id, () => { selectedPanel.value = 'tests' })
const emit = defineEmits(['changed', 'refresh', 'retry'])

const nowTick = ref(Date.now())
const clockOffsetMs = ref(0)
let elapsedTimer = null

const status = computed(() => gradingStatusMeta(props.submission.grading_status))
const mode = computed(() => gradingModeMeta(props.submission.grading_mode))
const queuedText = computed(() => queuePositionText(props.submission))
const active = computed(() => isActiveStatus(props.submission.grading_status))
const failed = computed(() => props.submission.grading_status === 'failed')
const quota = computed(() => props.submission.grading_status === 'quota_exhausted')
const needsReview = computed(() => props.submission.grading_status === 'review_required')
const aiPending = computed(() => aiIncomplete(props.submission))
const aiResult = computed(() => props.submission.ai_result || null)
const deterministic = computed(() => props.submission.deterministic || null)
const versionStale = computed(() => props.submission.grading_version_stale === true)
const quotaResetAt = computed(() => extractApiQuotaResetAt(props.submission, props.submission.meta))
const queueHealth = computed(() => props.submission.queue_health || null)
const failureReason = computed(() => String(props.submission.failure_reason || props.submission.last_error || '').trim())
const scoreVisible = computed(() => {
  if (active.value || failed.value || quota.value) return false
  return props.submission.score !== null && props.submission.score !== undefined
})
const tests = computed(() => testSummary(props.submission))
const code = computed(() => props.submission.code || '')

const elapsedSeconds = computed(() => (
  active.value ? submissionElapsedSeconds(props.submission, nowTick.value, clockOffsetMs.value) : null
))
const elapsedLabel = computed(() => (
  elapsedSeconds.value !== null ? formatDurationSeconds(elapsedSeconds.value) : ''
))
const workerOffline = computed(() => (
  queueHealth.value?.worker_online === false
  || ['NO_ACTIVE_WORKER', 'WORKER_HEARTBEAT_STALE'].includes(queueHealth.value?.diagnostic_code)
))
const queueDelayed = computed(() => (
  elapsedSeconds.value !== null && elapsedSeconds.value >= QUEUED_DELAY_WARN_SECONDS
))
const runningDelayed = computed(() => (
  elapsedSeconds.value !== null && elapsedSeconds.value >= RUNNING_DELAY_WARN_SECONDS
))
const queuedTone = computed(() => (workerOffline.value ? 'danger' : 'warning'))
const queuedExplanation = computed(() => {
  if (props.pollingPaused) {
    return '等待时间较长，自动刷新已暂停。你的提交仍在队列中，请点击「刷新状态」核对最新进度，无需重复提交。'
  }
  if (workerOffline.value) {
    return queueHealth.value?.diagnostic_message
      || '当前练习判题服务暂未响应或未启动，你的提交已保存，服务恢复后将自动完成判题；如持续排队请联系管理员。'
  }
  if (queueHealth.value?.diagnostic_message && queueDelayed.value) {
    return queueHealth.value.diagnostic_message
  }
  if (queueDelayed.value) {
    return '当前排队等待时间较长，可能由于判题队列繁忙或判题 Worker 暂未响应。你的提交已保存，可点击「刷新状态」核对，无需重复提交。'
  }
  if (queueHealth.value?.diagnostic_message) {
    return queueHealth.value.diagnostic_message
  }
  return '练习使用独立判题队列，前方的提交判完后会自动开始，本页会自动刷新。'
})

function stopElapsedTimer() {
  if (elapsedTimer !== null) {
    window.clearInterval(elapsedTimer)
    elapsedTimer = null
  }
}

watch(() => props.submission?.server_time, (serverTime) => {
  const localNow = Date.now()
  clockOffsetMs.value = computeClockOffsetMs(serverTime, localNow)
  nowTick.value = localNow
}, { immediate: true })

watch(active, (isActive) => {
  stopElapsedTimer()
  if (isActive) {
    nowTick.value = Date.now()
    elapsedTimer = window.setInterval(() => {
      nowTick.value = Date.now()
    }, 1000)
  }
}, { immediate: true })

onBeforeUnmount(stopElapsedTimer)

const statusToneClass = computed(() => {
  const tone = status.value.tone
  if (tone === 'success') return 'is-primary'
  if (tone === 'warning') return 'is-warning'
  if (tone === 'danger') return 'is-danger'
  if (tone === 'info') return 'is-info'
  return ''
})

function onAppealChanged() {
  emit('changed')
}
</script>

<template>
  <section class="feedback" aria-label="练习作答反馈">
    <header v-if="!hideHeader" class="feedback-head">
      <div class="head-main">
        <component :is="headingTag" class="feedback-title">{{ submission.problem?.title || '练习提交' }}</component>
        <p class="meta">
          <span v-if="submission.created_at">提交于 {{ formatDateTime(submission.created_at) }}</span>
          <span>{{ mode.label }}</span>
          <span v-if="submission.grading_version_id != null" class="ws-mono">版本 #{{ submission.grading_version_id }}</span>
          <span v-if="tests">{{ tests }}</span>
        </p>
      </div>
      <span class="ws-badge" :class="statusToneClass">{{ status.label }}</span>
    </header>

    <PracticeNotice
      v-if="queuedText"
      :tone="queuedTone"
      :title="queuedText"
      assertive
    >
      <div class="notice-status-body">
        <p v-if="elapsedLabel" class="notice-elapsed">
          已等待 <strong class="ws-mono">{{ elapsedLabel }}</strong>
          <template v-if="submission.attempt_count > 0">
            · 已尝试 <span class="ws-mono">{{ submission.attempt_count }}</span> 次
          </template>
        </p>
        <p class="notice-copy">{{ queuedExplanation }}</p>
        <div v-if="showRefresh" class="notice-actions">
          <button
            type="button"
            class="ws-btn ws-btn-sm notice-refresh-btn"
            :disabled="refreshing"
            @click="emit('refresh')"
          >
            {{ refreshing ? '刷新中…' : '刷新状态' }}
          </button>
        </div>
      </div>
    </PracticeNotice>

    <PracticeNotice
      v-else-if="submission.grading_status === 'running'"
      :tone="runningDelayed || pollingPaused ? 'warning' : 'info'"
      title="判题中"
    >
      <div class="notice-status-body">
        <p v-if="elapsedLabel" class="notice-elapsed">
          已判题 <strong class="ws-mono">{{ elapsedLabel }}</strong>
        </p>
        <p class="notice-copy">
          <template v-if="pollingPaused">
            判题耗时较长，自动刷新已暂停；请点击「刷新状态」获取最新结果。
          </template>
          <template v-else-if="runningDelayed">
            判题已运行较长时间，可能正在执行复杂用例或等待资源释放；完成后将自动更新，也可手动刷新。
          </template>
          <template v-else>
            正在运行公开与隐藏测试，完成后自动刷新结果。
          </template>
        </p>
        <div v-if="showRefresh" class="notice-actions">
          <button
            type="button"
            class="ws-btn ws-btn-sm notice-refresh-btn"
            :disabled="refreshing"
            @click="emit('refresh')"
          >
            {{ refreshing ? '刷新中…' : '刷新状态' }}
          </button>
        </div>
      </div>
    </PracticeNotice>

    <PracticeNotice
      v-if="quota"
      tone="warning"
      title="今日额度已用完"
      assertive
    >
      今日练习提交额度或 AI 预算已用尽<template v-if="quotaResetAt">，下次重置时间 {{ formatDateTime(quotaResetAt) }}</template>；已完成的成绩不受影响。
    </PracticeNotice>

    <PracticeNotice
      v-if="failed"
      tone="danger"
      title="判题失败，本次不计分"
      assertive
    >
      <div class="notice-status-body">
        <p class="notice-copy">
          <template v-if="failureReason">失败原因：{{ failureReason }}</template>
          <template v-else>判题过程出错，成绩按未完成处理，不会记为 0 分；可稍后重新提交。</template>
        </p>
        <div v-if="canRetry" class="notice-actions">
          <button type="button" class="ws-btn ws-btn-sm notice-retry-btn" @click="emit('retry')">
            重新提交
          </button>
        </div>
      </div>
    </PracticeNotice>

    <PracticeNotice
      v-if="needsReview"
      tone="warning"
      title="待人工复核"
      assertive
    >
      <div class="notice-status-body">
        <p class="notice-copy">
          本次评分需要人工确认后才会计入排名。<template v-if="failureReason">原因：{{ failureReason }}</template>
        </p>
        <div v-if="canRetry" class="notice-actions">
          <button type="button" class="ws-btn ws-btn-sm notice-retry-btn" @click="emit('retry')">
            重新提交
          </button>
        </div>
      </div>
    </PracticeNotice>

    <PracticeNotice
      v-if="aiPending"
      tone="warning"
      title="AI 评分未完成"
      assertive
    >
      {{ aiStatusText(submission) }}。当前只展示已完成的确定性测试结果，AI 四维分在评分完成后才会出现，不会用 0 分代替。
    </PracticeNotice>

    <PracticeNotice v-if="versionStale" tone="info" title="本题评分标准已更新">
      历史成绩保留在提交记录中，排行榜只统计当前评分版本的成绩。
    </PracticeNotice>

    <div v-if="!hideScore" class="score-row">
      <template v-if="scoreVisible">
        <div class="score-block">
          <span class="score-label">本次得分</span>
          <strong class="score-value ws-mono">{{ scoreText(submission) }}</strong>
        </div>
        <div v-if="submission.grading_status === 'completed'" class="score-note">
          <AppIcon name="check" :size="14" aria-hidden="true" />
          已计入练习记录统计（每题取当前评分版本下的历史最高分）
        </div>
      </template>
      <p v-else-if="active" class="score-pending">判题完成后才会给出分数，排队期间不计分。</p>
      <p v-else class="score-pending">本次没有可展示的分数。</p>
    </div>

    <div class="ws-tabs feedback-tabs" role="group" aria-label="反馈内容">
      <button type="button" class="ws-tab" :class="{ 'is-active': selectedPanel === 'tests' }" :aria-pressed="selectedPanel === 'tests'" @click="selectedPanel = 'tests'">测试结果</button>
      <button v-if="submission.grading_mode === 'ai'" type="button" class="ws-tab" :class="{ 'is-active': selectedPanel === 'ai' }" :aria-pressed="selectedPanel === 'ai'" @click="selectedPanel = 'ai'">AI 反馈</button>
      <button v-if="showCodeTab" type="button" class="ws-tab" :class="{ 'is-active': selectedPanel === 'code' }" :aria-pressed="selectedPanel === 'code'" @click="selectedPanel = 'code'">提交代码</button>
    </div>

    <section v-if="selectedPanel === 'tests'">
      <PracticeTestResults v-if="deterministic" :deterministic="deterministic" />
      <p v-else class="score-pending">测试结果尚未生成。</p>
    </section>

    <!-- 查看代码、测试结果时保留正在编写或提交的异议；记录切换不得沿用。 -->
    <section v-if="submission.grading_mode === 'ai'" v-show="selectedPanel === 'ai'" :key="submission.id" class="ai-panel" aria-label="AI 反馈">
      <StudentAIGradingResult v-if="aiResult && !aiPending && !active && !failed" :breakdown="aiResult" heading="AI 四维评分" />
      <p v-else class="score-pending">AI 反馈尚未完成，请查看上方评分状态。</p>
      <PracticeAppealPanel v-if="!active && !failed && !quota" :key="submission.appeal?.id" :submission="submission" @changed="onAppealChanged" />
    </section>

    <PracticeCodeEditor v-if="showCodeTab && selectedPanel === 'code'" :model-value="code" readonly filename="submission.py" label="本次提交的代码" />
  </section>
</template>

<style scoped>
.feedback {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-width: 0;
}

.feedback :deep(.practice-notice) {
  border: 0;
  border-left: 3px solid var(--ws-border-strong, #cfd5cf);
  border-radius: var(--ws-radius, 4px);
  padding: 10px 14px;
  background: var(--ws-surface-subtle, #f6f6f2);
}

.feedback :deep(.practice-notice.is-warning) {
  border-left-color: #b67b25;
  background: var(--ws-warning-bg, #fff6df);
}

.feedback :deep(.practice-notice.is-danger) {
  border-left-color: var(--ws-danger, #a23e33);
  background: var(--ws-danger-bg, #faeae6);
}

.feedback :deep(.practice-notice.is-info) {
  border-left-color: var(--ws-info, #3e6a9a);
  background: var(--ws-info-bg, #edf3f8);
}

.feedback :deep(.practice-notice.is-success) {
  border-left-color: var(--ws-primary, #136548);
  background: #eef4ef;
}

.notice-status-body {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.notice-elapsed,
.notice-copy {
  margin: 0;
  line-height: 1.55;
}

.notice-elapsed {
  font-size: 13px;
  color: var(--ws-ink, var(--fg));
}

.notice-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 2px;
}

.feedback-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}

.head-main {
  min-width: 0;
}

.feedback-title {
  margin: 0;
  font: 600 18px/1.35 var(--ws-font-title, var(--font-display));
  color: var(--ws-ink, var(--fg));
  overflow-wrap: anywhere;
}

.head-main .meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 14px;
  margin: 6px 0 0;
  color: var(--ws-muted, var(--muted));
  font-size: 13px;
}

.score-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px 20px;
  flex-wrap: wrap;
  padding: 12px 0;
  border-top: 1px solid var(--ws-border, var(--border));
  border-bottom: 1px solid var(--ws-border, var(--border));
}

.score-block {
  display: flex;
  align-items: baseline;
  gap: 10px;
}

.score-label {
  color: var(--ws-muted, var(--muted));
  font-size: 13px;
}

.score-value {
  font-size: 26px;
  font-weight: 700;
  color: var(--ws-ink, var(--fg));
  line-height: 1.1;
}

.score-note {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--ws-primary, var(--accent));
  font-size: 13px;
}

.score-pending {
  margin: 0;
  color: var(--ws-muted, var(--muted));
  font-size: 13px;
}

.feedback-tabs {
  gap: 20px;
}

.ai-panel {
  display: grid;
  gap: 16px;
  min-width: 0;
}
</style>
