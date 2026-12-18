<script setup>
// F03 ordinary experiment grading panel.
// - Drafts are isolated by teacher + submission + source and never reused for
//   the next student.
// - Only the changed score / feedback is sent. Historical 88.3 stays 88.3 when
//   editing feedback only; 0 is a real score; new scores use 0.5 steps with an
//   inline adjacent-value hint and no silent rounding.
// - Every publish carries expected_revision and an idempotent operation_id.
import { computed, nextTick, ref, watch } from 'vue'
import { formatDateTime } from '../../utils/format.js'
import {
  buildExperimentDraftKey, displayExactScore, newOperationId,
  readExperimentDraft, removeExperimentDraft, validateScoreInput, writeExperimentDraft,
} from './experimentReview.js'

const props = defineProps({
  submission: { type: Object, required: true },
  saving: { type: Boolean, default: false },
  readOnly: { type: Boolean, default: false },
  blockedReason: { type: String, default: '' },
  serverError: { type: String, default: '' },
  teacherId: { type: [Number, String, null], default: null },
  sourceKey: { type: String, default: 'unified' },
})
const emit = defineEmits(['publish', 'open-history', 'draft-saved'])

const scoreInput = ref('')
const feedback = ref('')
const reason = ref('')
const restoredTip = ref(false)
const localNotice = ref('')
const showTemplates = ref(false)
const suppressAutoSave = ref(false)
let lastOperation = null

const quickScores = [60, 70, 80, 85, 90, 95, 100]
const feedbackTemplates = [
  '请补全函数，并补充空列表的处理。',
  '思路正确，注意边界条件。',
  '结果正确，建议补充必要的注释与复杂度说明。',
]

const draftKey = computed(() => buildExperimentDraftKey({
  teacherId: props.teacherId, submissionId: props.submission?.id, source: props.sourceKey,
}))
const baseline = computed(() => props.submission || {})
const originalScore = computed(() => (baseline.value.score == null ? null : Number(baseline.value.score)))
const originalFeedback = computed(() => String(baseline.value.feedback || ''))
const revisionKnown = computed(() => Number.isInteger(baseline.value.review_revision) && baseline.value.review_revision >= 1)
const currentRevision = computed(() => (revisionKnown.value ? baseline.value.review_revision : null))
const reviewerName = computed(() => baseline.value.reviewed_by_name || baseline.value.reviewed_by || baseline.value.reviewer_name || '')
const reviewedAtText = computed(() => (baseline.value.reviewed_at ? formatDateTime(baseline.value.reviewed_at) : ''))
const disabledReason = computed(() => props.blockedReason || (props.readOnly ? '当前学期或教学班只读，不能修改评分。' : ''))

const scoreState = computed(() => validateScoreInput(scoreInput.value, originalScore.value))
const scoreChanged = computed(() => scoreState.value.ok && scoreState.value.changed)
const feedbackChanged = computed(() => feedback.value.trim() !== originalFeedback.value.trim())
const reasonRequired = computed(() => scoreChanged.value && originalScore.value != null)
const reasonError = computed(() => (reasonRequired.value && !reason.value.trim()
  ? '已有分数再次改分时，请填写改分原因（将写入评分历史与审计记录）。' : ''))
const hasChanges = computed(() => scoreState.value.ok && (scoreChanged.value || feedbackChanged.value))
const canPublish = computed(() => hasChanges.value && !reasonError.value && !props.saving && !disabledReason.value)
const dirtyForDraft = computed(() => {
  const raw = String(scoreInput.value ?? '').trim()
  const scoreDirty = originalScore.value == null
    ? raw !== ''
    : raw === '' || Number(raw) !== originalScore.value
  return scoreDirty || feedback.value !== originalFeedback.value || reason.value.trim() !== ''
})
const feedbackCount = computed(() => feedback.value.length)

function persistDraft() {
  if (suppressAutoSave.value) return
  if (!dirtyForDraft.value) {
    removeExperimentDraft(draftKey.value)
    return
  }
  writeExperimentDraft(draftKey.value, {
    version: 1,
    savedAt: new Date().toISOString(),
    teacherId: props.teacherId ?? 'anon',
    submissionId: props.submission?.id,
    source: props.sourceKey,
    scoreInput: scoreInput.value,
    feedback: feedback.value,
    reason: reason.value,
  })
}

function resetFromBaseline(submission = props.submission, { restoreDraft = true } = {}) {
  suppressAutoSave.value = true
  scoreInput.value = submission?.score == null ? '' : String(submission.score)
  feedback.value = String(submission?.feedback || '')
  reason.value = ''
  restoredTip.value = false
  localNotice.value = ''
  showTemplates.value = false
  lastOperation = null
  if (restoreDraft) {
    const draft = readExperimentDraft({
      key: draftKey.value, teacherId: props.teacherId ?? 'anon',
      submissionId: submission?.id, source: props.sourceKey,
    })
    if (draft) {
      scoreInput.value = draft.scoreInput ?? ''
      feedback.value = draft.feedback ?? ''
      reason.value = draft.reason ?? ''
      restoredTip.value = true
    }
  }
  nextTick(() => { suppressAutoSave.value = false })
}

watch(
  () => [props.submission?.id, props.submission?.review_revision, props.teacherId, props.sourceKey],
  () => { resetFromBaseline() },
  { immediate: true },
)
watch([scoreInput, feedback, reason], () => {
  if (suppressAutoSave.value) return
  persistDraft()
  localNotice.value = ''
})

function applyQuickScore(value) {
  if (disabledReason.value || props.saving) return
  scoreInput.value = String(value)
}
function toggleTemplates() {
  showTemplates.value = !showTemplates.value
}
function applyTemplate(text) {
  if (disabledReason.value || props.saving) return
  feedback.value = feedback.value.trim() ? `${feedback.value.trim()}\n${text}` : text
  showTemplates.value = false
}

function saveDraft() {
  if (disabledReason.value) return
  if (!dirtyForDraft.value) {
    localNotice.value = '当前没有未发布的修改。'
    return
  }
  const saved = writeExperimentDraft(draftKey.value, {
    version: 1,
    savedAt: new Date().toISOString(),
    teacherId: props.teacherId ?? 'anon',
    submissionId: props.submission?.id,
    source: props.sourceKey,
    scoreInput: scoreInput.value,
    feedback: feedback.value,
    reason: reason.value,
  })
  localNotice.value = saved ? '草稿已保存在本机（仅本页可见，尚未发布）。' : '浏览器存储不可用，草稿未写入本机；发布前请勿关闭页面。'
  emit('draft-saved', { saved })
}

function buildPayload() {
  const payload = {}
  if (revisionKnown.value) payload.expected_revision = currentRevision.value
  if (scoreChanged.value) payload.score = scoreState.value.value
  if (feedbackChanged.value) payload.feedback = feedback.value.trim()
  if (scoreChanged.value && reason.value.trim()) payload.reason = reason.value.trim()
  return payload
}

function submit(intent = 'next') {
  if (!canPublish.value) return
  const payload = buildPayload()
  const signature = JSON.stringify(payload)
  if (!lastOperation || lastOperation.signature !== signature) {
    lastOperation = { signature, id: newOperationId() }
  }
  localNotice.value = ''
  emit('publish', { intent, payload: { ...payload, operation_id: lastOperation.id } })
}

function getDraft() {
  const raw = String(scoreInput.value ?? '').trim()
  let scoreText = raw
  if (raw === '') scoreText = originalScore.value == null ? '未评分' : '未填写'
  return {
    scoreText,
    scoreRaw: raw,
    score: scoreState.value.ok ? scoreState.value.value : null,
    scoreChanged: scoreChanged.value,
    scoreInvalid: !scoreState.value.ok,
    feedback: feedback.value,
    feedbackChanged: feedbackChanged.value,
    reason: reason.value,
  }
}

/** Apply the current server version after a conflict and discard the stale draft. */
function adoptCurrent(current = {}) {
  suppressAutoSave.value = true
  removeExperimentDraft(draftKey.value)
  lastOperation = null
  scoreInput.value = current?.score == null ? '' : String(current.score)
  feedback.value = String(current?.feedback || '')
  reason.value = ''
  restoredTip.value = false
  localNotice.value = '已采用当前生效版本，可在此基础再修改。'
  nextTick(() => { suppressAutoSave.value = false })
}

/** Called only after the server confirmed the publish. */
function markPublished(latest = null) {
  removeExperimentDraft(draftKey.value)
  lastOperation = null
  suppressAutoSave.value = true
  const source = latest && typeof latest === 'object' && 'score' in latest ? latest : props.submission
  scoreInput.value = source?.score == null ? '' : String(source.score)
  feedback.value = String(source?.feedback || '')
  reason.value = ''
  restoredTip.value = false
  localNotice.value = ''
  nextTick(() => { suppressAutoSave.value = false })
}

function clearDraft() {
  removeExperimentDraft(draftKey.value)
  restoredTip.value = false
}

defineExpose({ adoptCurrent, markPublished, getDraft, clearDraft, submit })
</script>

<template>
  <aside class="sm-review-panel" aria-label="教师评分">
    <header class="sm-panel-head">
      <h2>教师评分</h2>
      <span class="sm-exact-tag">修订号 {{ currentRevision ?? '未提供' }}</span>
    </header>

    <div class="sm-panel-fields">
      <div v-if="disabledReason" class="ta-alert is-warning" role="status">{{ disabledReason }}</div>
      <div v-else-if="!revisionKnown" class="ta-alert is-warning" role="status">
        当前服务未返回评分修订号：保存可能被服务端拒绝，或无法检测其他页面的并发修改；请刷新详情后再试。
      </div>

      <div class="sm-student-line">
        <span class="sm-label">学生</span>
        <span class="sm-student-value">{{ submission.student_name || '未命名学生' }} <small>{{ submission.student_username || '' }}</small></span>
      </div>

      <div class="sm-current-line">
        <template v-if="originalScore != null">
          <span>当前已生效 <strong class="sm-exact">{{ displayExactScore(submission.score) }}</strong> 分</span>
          <span v-if="reviewerName || reviewedAtText" class="sm-muted-inline">· {{ reviewerName || '教师' }} {{ reviewedAtText }}</span>
        </template>
        <template v-else>
          <span>尚未评分</span>
          <span v-if="submission.submitted_at" class="sm-muted-inline">· 本次为第 {{ submission.attempt_number || 1 }} 次提交</span>
        </template>
      </div>

      <label class="sm-field" for="review-score">
        <span class="sm-field-label">最终成绩 · 满分 100</span>
        <input
          id="review-score"
          v-model="scoreInput"
          class="ta-input sm-score-input"
          type="number"
          min="0"
          max="100"
          step="0.5"
          inputmode="decimal"
          :disabled="saving || Boolean(disabledReason)"
          :aria-invalid="!scoreState.ok || undefined"
          aria-describedby="review-score-help"
        />
        <span id="review-score-help" class="ta-help">
          <template v-if="originalScore != null && !Number.isInteger(originalScore * 2)">
            历史分数 {{ displayExactScore(submission.score) }} 原样保留；仅修改评语不会重算、取整或改动分数。
          </template>
          <template v-else>按 0.5 分调整，系统不会自动取整；哪项没改就不提交哪项。</template>
        </span>
        <span v-if="scoreState.error" class="ta-error" role="alert">{{ scoreState.error }}</span>
      </label>

      <div class="sm-quick" aria-label="快捷分数">
        <button
          v-for="value in quickScores"
          :key="value"
          type="button"
          class="sm-chip"
          :class="{ 'is-active': String(scoreState.value ?? '') === String(value) }"
          :disabled="saving || Boolean(disabledReason)"
          @click="applyQuickScore(value)"
        >{{ value }}</button>
      </div>

      <label class="sm-field" for="review-feedback">
        <span class="sm-field-label">给学生的反馈 <small class="sm-count">{{ feedbackCount }} / 500</small></span>
        <textarea
          id="review-feedback"
          v-model="feedback"
          class="ta-textarea sm-feedback"
          maxlength="500"
          rows="5"
          placeholder="请补全函数，并补充空列表的处理。"
          :disabled="saving || Boolean(disabledReason)"
        ></textarea>
        <span class="sm-inline-actions">
          <button type="button" class="ta-link sm-small-link" :disabled="saving || Boolean(disabledReason)" @click="toggleTemplates">常用评语</button>
          <button type="button" class="ta-link sm-small-link" @click="emit('open-history')">评分历史</button>
        </span>
        <div v-if="showTemplates" class="sm-template-list">
          <button v-for="template in feedbackTemplates" :key="template" type="button" class="sm-template" @click="applyTemplate(template)">{{ template }}</button>
        </div>
      </label>

      <label v-if="originalScore != null" class="sm-field" for="review-reason">
        <span class="sm-field-label">改分原因 <small class="sm-required" :class="{ 'is-muted': !reasonRequired }">{{ reasonRequired ? '必填' : '仅改分时需要' }}</small></span>
        <textarea
          id="review-reason"
          v-model="reason"
          class="ta-textarea sm-reason"
          maxlength="500"
          rows="3"
          placeholder="说明改分依据，将写入评分历史与审计记录。"
          :disabled="saving || Boolean(disabledReason)"
          :aria-invalid="Boolean(reasonError) || undefined"
        ></textarea>
        <span v-if="reasonError" class="ta-error" role="alert">{{ reasonError }}</span>
        <span v-else class="ta-help">仅修改评语时无需填写改分原因。</span>
      </label>

      <p v-if="restoredTip" class="sm-draft-tip" role="status">已恢复本机保存的未发布草稿（仅本页可见，未同步给学生）。</p>
      <div v-if="serverError" class="ta-alert is-danger sm-server-error" role="alert">{{ serverError }}</div>
      <p v-if="localNotice" class="sm-local-notice" role="status" aria-live="polite">{{ localNotice }}</p>
      <p v-if="saving" class="sm-saving" role="status" aria-live="polite">正在提交评分，服务端确认前不会跳转…</p>

    </div>

    <div class="sm-publish-block">
      <p class="ta-help sm-publish-help">发布后学生可以查看本次分数与反馈；仅在服务端确认成功后进入下一份。</p>
      <button
        type="button"
        class="ta-btn ta-btn-primary sm-publish-main save-button"
        :disabled="!canPublish"
        @click="submit('next')"
      >{{ saving ? '发布中…' : '发布并评下一份' }}<span aria-hidden="true">→</span></button>
      <div class="sm-publish-row">
        <button type="button" class="ta-btn ta-btn-ghost" :disabled="saving || Boolean(disabledReason)" @click="saveDraft">保存草稿</button>
        <button type="button" class="ta-btn ta-btn-text" :disabled="!canPublish" @click="submit('stay')">仅发布本份</button>
      </div>
      <p v-if="!hasChanges && scoreState.ok && !disabledReason" class="ta-help sm-nochange">评分和反馈没有修改；修改分数或评语后才能发布。</p>
    </div>
  </aside>
</template>

<style scoped>
.sm-review-panel {
  display: flex; flex-direction: column; gap: 15px; min-width: 0;
  padding-left: 32px; border-left: 1px solid var(--ta-line, #e1e4df);
  color: var(--ta-ink, #222a29);
}
.sm-panel-head { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; }
.sm-panel-head h2 { margin: 0; font: 600 22px/1.3 var(--ta-title-font, Georgia, "Noto Serif SC", SimSun, serif); color: #202827; }
.sm-exact-tag { color: var(--ta-muted, #66706c); font-size: 12px; white-space: nowrap; }
.sm-student-line { display: flex; align-items: baseline; justify-content: space-between; gap: 14px; padding-bottom: 12px; border-bottom: 1px solid var(--ta-line, #e1e4df); }
.sm-label { font-weight: 600; font-size: 14px; }
.sm-student-value { color: #3f4d48; text-align: right; }
.sm-student-value small { margin-left: 8px; color: var(--ta-muted, #66706c); font-family: var(--ta-mono, Consolas, monospace); }
.sm-current-line { display: flex; flex-wrap: wrap; gap: 4px 8px; color: var(--ta-muted, #66706c); font-size: 13px; }
.sm-exact { color: var(--ta-ink, #222a29); font-family: var(--ta-mono, Consolas, monospace); font-weight: 600; }
.sm-muted-inline { color: #7b8580; }
.sm-field { display: flex; flex-direction: column; gap: 7px; min-width: 0; }
.sm-field-label { display: flex; align-items: baseline; justify-content: space-between; gap: 10px; font-size: 13px; font-weight: 600; color: #2e3835; }
.sm-count { font-weight: 400; color: #8a938f; }
.sm-required { color: #9a5a16; font-weight: 500; }
.sm-required.is-muted { color: #7b8580; }
.sm-score-input { height: 48px; padding-inline: 14px; font-family: var(--ta-mono, Consolas, monospace); font-size: 17px; }
.sm-feedback { min-height: 142px; }
.sm-reason { min-height: 82px; }
.sm-quick { display: flex; flex-wrap: wrap; gap: 6px; margin-top: -7px; }
.sm-chip {
  min-width: 42px; height: 30px; padding: 0 8px; border: 1px solid var(--ta-line, #e1e4df); border-radius: 4px;
  background: #fff; color: var(--ta-muted, #66706c); font-size: 12px; font-variant-numeric: tabular-nums;
}
.sm-chip:hover:not(:disabled), .sm-chip.is-active { border-color: var(--ta-green, #136548); color: var(--ta-green, #136548); background: #f1f7f2; }
.sm-chip:disabled { opacity: .45; cursor: not-allowed; }
.sm-inline-actions { display: flex; align-items: center; gap: 18px; }
.sm-small-link { font-size: 13px; min-height: 28px; }
.sm-small-link:disabled { opacity: .5; text-decoration: none; }
.sm-template-list { display: grid; gap: 6px; }
.sm-template {
  padding: 9px 11px; border: 1px solid var(--ta-line, #e1e4df); border-radius: 4px; background: #fafaf7;
  color: #33423e; text-align: left; font-size: 13px; line-height: 1.55;
}
.sm-template:hover { border-color: #9bb3a6; color: var(--ta-green, #136548); }
.sm-draft-tip { margin: 0; padding: 9px 12px; border-left: 3px solid #b67b25; background: var(--ta-warm, #fff6df); color: #694817; font-size: 12px; }
.sm-local-notice { margin: 0; color: #3c5d50; font-size: 12px; }
.sm-saving { margin: 0; color: #3c5d50; font-size: 12px; }
.sm-server-error { margin: 0; }
.sm-publish-block { display: flex; flex-direction: column; gap: 10px; margin-top: 2px; }
.sm-publish-help { line-height: 1.65; }
.sm-publish-main { width: 100%; min-height: 45px; font-weight: 600; gap: 8px; }
.sm-publish-row { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.sm-nochange { line-height: 1.5; }
.sm-panel-fields { display: contents; }
@media (min-width: 1025px) and (min-height: 560px) and (max-height: 900px) {
  .sm-review-panel {
    display: grid; grid-template-rows: auto minmax(0, 1fr) auto;
    height: clamp(300px, calc(100dvh - 320px), 600px);
  }
  .sm-panel-fields {
    display: flex; flex-direction: column; gap: 15px; min-height: 0;
    overflow-y: auto; overscroll-behavior: contain; padding: 2px 6px 6px 2px;
  }
  .sm-publish-block { border-top: 1px solid var(--ta-line, #e1e4df); padding-top: 8px; }
}
@media (max-width: 1024px) {
  .sm-review-panel { padding-left: 0; border-left: 0; border-top: 1px solid var(--ta-line, #e1e4df); padding-top: 20px; }
}
@media (max-width: 640px) {
  .sm-review-panel { padding-bottom: calc(16px + env(safe-area-inset-bottom, 0px)); }
  .sm-publish-main, .sm-publish-row .ta-btn { min-height: 44px; }
  .sm-publish-row { flex-wrap: wrap; }
}
</style>
