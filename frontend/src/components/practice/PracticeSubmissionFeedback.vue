<script setup>
// 练习作答反馈：排队 → 判题 → 确定性测试结果 → AI 四维反馈 → 异议入口。
// 硬约束：AI 未完成时只展示已完成的确定性分 + 「AI 评分未完成」，
// 不显示 0 分、不显示完整 AI 成绩；判题失败同样不折算成分数。
import { computed, ref, watch } from 'vue'
import AppIcon from '../ui/AppIcon.vue'
import StudentAIGradingResult from '../ai/StudentAIGradingResult.vue'
import PracticeNotice from './PracticeNotice.vue'
import PracticeTestResults from './PracticeTestResults.vue'
import PracticeAppealPanel from './PracticeAppealPanel.vue'
import PracticeCodeEditor from './PracticeCodeEditor.vue'
import {
  aiIncomplete, aiStatusText, gradingModeMeta, gradingStatusMeta,
  isActiveStatus, queuePositionText, scoreText, testSummary,
} from './practiceHelpers.js'
import { extractApiQuotaResetAt } from './practiceNavigation.js'
import { formatDateTime } from '../../utils/format.js'

const props = defineProps({
  submission: { type: Object, required: true },
  headingTag: { type: String, default: 'h2', validator: value => ['h1', 'h2'].includes(value) },
  /** Hide heading/score summary when parent page (S40) renders them in its own header & right rail. */
  hideHeader: { type: Boolean, default: false },
  hideScore: { type: Boolean, default: false },
  showCodeTab: { type: Boolean, default: true },
})

const selectedPanel = ref('tests')
watch(() => props.submission.id, () => { selectedPanel.value = 'tests' })
const emit = defineEmits(['changed'])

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
const scoreVisible = computed(() => {
  if (active.value || failed.value || quota.value) return false
  return props.submission.score !== null && props.submission.score !== undefined
})
const tests = computed(() => testSummary(props.submission))
const code = computed(() => props.submission.code || '')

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
      tone="warning"
      :title="queuedText"
      assertive
    >
      练习使用独立判题队列，前方的提交判完后会自动开始，本页会自动刷新。
    </PracticeNotice>

    <PracticeNotice
      v-else-if="submission.grading_status === 'running'"
      tone="info"
      title="判题中"
    >
      正在运行公开与隐藏测试，完成后自动刷新结果。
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
      判题过程出错，成绩按未完成处理，不会记为 0 分；可稍后重新提交。
    </PracticeNotice>

    <PracticeNotice
      v-if="needsReview"
      tone="warning"
      title="待人工复核"
      assertive
    >
      本次评分需要人工确认后才会计入排名。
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
