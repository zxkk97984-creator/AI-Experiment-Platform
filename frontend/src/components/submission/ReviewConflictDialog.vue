<script setup>
// F04: a 409 REVIEW_CONFLICT is never auto-retried. This dialog compares the
// version opened by this page, the currently effective version and the local
// draft, and requires an explicit re-review confirmation on top of the latest
// revision before anything can be submitted again.
import { computed, ref, watch } from 'vue'
import TeacherDialog from '../teacher/ui/TeacherDialog.vue'
import { formatDateTime } from '../../utils/format.js'
import { displayExactScore } from './experimentReview.js'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  baseline: { type: Object, default: () => ({}) },
  current: { type: Object, default: null },
  currentRevision: { type: [Number, null], default: null },
  draft: { type: Object, default: () => ({}) },
  loadingCurrent: { type: Boolean, default: false },
  permissionLost: { type: Boolean, default: false },
  loadError: { type: String, default: '' },
  submitting: { type: Boolean, default: false },
  submitError: { type: String, default: '' },
})
const emit = defineEmits(['update:modelValue', 'adopt-current', 'reconfirm', 'close'])

const reconfirming = ref(false)
const reconfirmReason = ref('')
const copied = ref(false)
const copyFailed = ref(false)
let copyTimer = null

const baseline = computed(() => props.baseline || {})
const current = computed(() => props.current || null)
const draft = computed(() => props.draft || {})
const currentRevision = computed(() => {
  if (Number.isInteger(props.currentRevision)) return props.currentRevision
  const value = current.value?.review_revision
  return Number.isInteger(value) ? value : null
})
const currentName = computed(() => current.value?.reviewed_by_name || current.value?.reviewed_by || current.value?.reviewer_name || '未记录评分人')
const currentTime = computed(() => (current.value?.reviewed_at ? formatDateTime(current.value.reviewed_at) : '时间未记录'))
const baselineName = computed(() => baseline.value.reviewerName || '')
const baselineTime = computed(() => (baseline.value.reviewedAt ? formatDateTime(baseline.value.reviewedAt) : ''))
const hasCurrent = computed(() => Boolean(current.value) && !props.permissionLost && !props.loadingCurrent && !props.loadError)
const canReconfirm = computed(() => hasCurrent.value && currentRevision.value != null && !props.submitting)
const currentScoreText = computed(() => {
  if (props.permissionLost) return '不可查看'
  if (props.loadingCurrent) return '读取中…'
  if (props.loadError) return '读取失败'
  if (!current.value) return '—'
  return displayExactScore(current.value.score)
})
const currentFeedbackText = computed(() => {
  if (props.permissionLost) return '当前账号无权查看最新评分'
  if (props.loadingCurrent) return '正在读取当前生效版本…'
  if (props.loadError) return props.loadError
  if (!current.value) return '当前版本暂不可用'
  return current.value.feedback || '—'
})
const draftScoreText = computed(() => draft.value.scoreText || '未填写')
const draftFeedbackText = computed(() => draft.value.feedback || '—')
const draftFeedbackCopyable = computed(() => Boolean(String(draft.value.feedback || '').trim()))
const draftHasReason = computed(() => Boolean(String(draft.value.reason || '').trim()))
const draftNumericScore = computed(() => {
  if (draft.value.score != null && Number.isFinite(Number(draft.value.score))) return Number(draft.value.score)
  return null
})
const scoreChangesCurrent = computed(() => {
  if (current.value?.score == null) return false
  if (draft.value.scoreChanged === false) return false
  if (draftNumericScore.value == null) return false
  return draftNumericScore.value !== Number(current.value.score)
})
const needsReason = computed(() => scoreChangesCurrent.value && !draftHasReason.value)
const reasonMissing = computed(() => needsReason.value && !reconfirmReason.value.trim())
const effectiveReason = computed(() => (needsReason.value ? reconfirmReason.value.trim() : String(draft.value.reason || '').trim()))
const reconfirmDisabledReason = computed(() => {
  if (props.loadingCurrent) return '正在读取当前生效版本，请稍候。'
  if (props.permissionLost) return '你已无权查看这份提交的最新评分，不能重新提交。'
  if (props.loadError) return '当前生效版本尚未读取成功，请稍后重试。'
  if (!current.value) return '缺少当前生效版本，无法基于最新版本重新提交。'
  if (currentRevision.value == null) return '当前版本缺少修订号，请刷新详情后再试。'
  return ''
})

watch(() => props.modelValue, (open) => {
  if (open) {
    reconfirming.value = false
    reconfirmReason.value = ''
    copied.value = false
    copyFailed.value = false
  }
})
watch(() => [props.currentRevision, props.current, props.permissionLost, props.loadError], () => {
  // A new conflict / freshly loaded current version always requires a fresh
  // explicit re-review confirmation.
  reconfirming.value = false
})

function close() {
  if (props.submitting) return
  reconfirming.value = false
  reconfirmReason.value = ''
  emit('update:modelValue', false)
  emit('close', 'cancel')
}
function onModelValue(value) {
  if (!value) close()
  else emit('update:modelValue', true)
}
function startReconfirm() {
  if (!canReconfirm.value) return
  reconfirming.value = true
}
function confirmReconfirm() {
  if (!canReconfirm.value || !reconfirming.value || reasonMissing.value) return
  emit('reconfirm', effectiveReason.value ? { reason: effectiveReason.value } : {})
}

async function copyDraftFeedback() {
  if (!draftFeedbackCopyable.value) return
  const text = String(draft.value.feedback || '')
  copyFailed.value = false
  try {
    if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(text)
    else fallbackCopy(text)
    copied.value = true
    window.clearTimeout(copyTimer)
    copyTimer = window.setTimeout(() => { copied.value = false }, 2200)
  } catch {
    try {
      fallbackCopy(text)
      copied.value = true
    } catch {
      copyFailed.value = true
    }
  }
}
function fallbackCopy(text) {
  const area = document.createElement('textarea')
  area.value = text
  area.style.position = 'fixed'
  area.style.opacity = '0'
  document.body.appendChild(area)
  area.select()
  const ok = document.execCommand('copy')
  area.remove()
  if (!ok) throw new Error('copy failed')
}
</script>

<template>
  <TeacherDialog
    :model-value="props.modelValue"
    title="这份提交已有新评分"
    size="form"
    :busy="props.submitting"
    :close-on-backdrop="!props.submitting"
    @update:model-value="onModelValue"
  >
    <div class="sm-conflict">
      <p class="sm-conflict-meta">
        <span>{{ baseline.studentName || '本份提交' }}</span>
        <span class="sm-slash">/</span>
        <span>{{ baseline.entryName || '未命名实验' }}</span>
        <template v-if="baseline.attemptNumber"><span class="sm-slash">/</span><span>第 {{ baseline.attemptNumber }} 次提交</span></template>
      </p>

      <div class="sm-conflict-table-wrap">
        <table class="sm-conflict-table">
          <thead>
            <tr>
              <th scope="col">版本</th>
              <th scope="col">成绩</th>
              <th scope="col">教师反馈</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <th scope="row">
                <span>打开页面时</span>
                <small v-if="baselineName || baselineTime">{{ baselineName || '教师' }} {{ baselineTime }}</small>
                <small v-if="baseline.revision != null">修订号 {{ baseline.revision }}</small>
              </th>
              <td class="sm-conflict-score">{{ displayExactScore(baseline.score) }}</td>
              <td class="sm-conflict-feedback">{{ baseline.feedback || '—' }}</td>
            </tr>
            <tr class="sm-conflict-current">
              <th scope="row">
                <span>当前已生效</span>
                <small v-if="!props.loadingCurrent && !props.loadError && !props.permissionLost">
                  {{ currentName }} {{ currentTime }}
                </small>
                <small v-if="currentRevision != null">修订号 {{ currentRevision }}</small>
              </th>
              <td class="sm-conflict-score">{{ currentScoreText }}</td>
              <td class="sm-conflict-feedback">{{ currentFeedbackText }}</td>
            </tr>
            <tr class="sm-conflict-draft">
              <th scope="row">
                <span>本页草稿</span>
                <small>尚未提交</small>
              </th>
              <td class="sm-conflict-score">{{ draftScoreText }}</td>
              <td class="sm-conflict-feedback">{{ draftFeedbackText }}</td>
            </tr>
          </tbody>
        </table>
      </div>

      <div v-if="props.permissionLost" class="ta-alert is-danger sm-conflict-alert" role="alert">
        你已无权查看这份提交的最新评分，不能采用当前版本或基于最新版本重新提交。本页草稿仍保留在本机，可复制评语后返回列表。
      </div>
      <div v-else-if="props.loadError" class="ta-alert is-danger sm-conflict-alert" role="alert">
        {{ props.loadError }} 本页草稿已保留；请返回核对或稍后重试，不会自动覆盖当前评分。
      </div>
      <div v-else class="ta-alert is-warning sm-conflict-alert" role="status">
        本页草稿已保留。请先核对当前成绩，再决定要不要重新评分。系统不会自动重试或覆盖已生效的评分。
      </div>

      <div v-if="props.submitError" class="ta-alert is-danger sm-conflict-alert" role="alert">{{ props.submitError }}</div>

      <div v-if="reconfirming" class="sm-reconfirm" role="group" aria-label="确认重新评分">
        <h3>确认基于最新版本重新评分？</h3>
        <p>
          你将以<strong>修订号 {{ currentRevision ?? '—' }}</strong>
          （评分人：{{ currentName }}，时间：{{ currentTime }}）为最新版本，重新提交本页草稿：
          <strong>{{ draftScoreText }}</strong> 分{{ draftFeedbackText !== '—' ? '，并更新教师反馈' : '' }}。
        </p>
        <div v-if="needsReason" class="sm-reconfirm-reason">
          <label for="conflict-reconfirm-reason">改分原因（必填）</label>
          <textarea
            id="conflict-reconfirm-reason"
            v-model="reconfirmReason"
            class="ta-textarea"
            rows="2"
            :disabled="props.submitting"
            placeholder="当前已存在生效分数，覆盖为新分数时必须填写改分原因"
          ></textarea>
          <p v-if="reasonMissing" class="ta-help sm-reconfirm-reason-hint">请填写改分原因后再确认重新提交。</p>
        </div>
        <p class="ta-help">这是一次新的重审提交，不会自动通过；若期间再次被更新，仍需重新核对。</p>
        <div class="sm-reconfirm-actions">
          <button type="button" class="ta-btn ta-btn-ghost" :disabled="props.submitting" @click="reconfirming = false">返回核对</button>
          <button type="button" class="ta-btn ta-btn-primary sm-reconfirm-submit" :disabled="props.submitting || reasonMissing" @click="confirmReconfirm">
            {{ props.submitting ? '正在重新提交…' : '确认重新提交' }}
          </button>
        </div>
      </div>

      <p v-if="!reconfirming && reconfirmDisabledReason" class="ta-help">{{ reconfirmDisabledReason }}</p>
      <p v-if="copied" class="sm-copy-status" role="status">已复制本页评语。</p>
      <p v-if="copyFailed" class="ta-error" role="alert">复制失败，请手动选择评语文本。</p>
    </div>

    <template #footer>
      <template v-if="!reconfirming">
        <button
          type="button"
          class="ta-btn ta-btn-ghost sm-copy-feedback"
          :disabled="!draftFeedbackCopyable || props.submitting"
          @click="copyDraftFeedback"
        >{{ copied ? '已复制本页评语' : '复制本页评语' }}</button>
        <span class="sm-foot-spacer"></span>
        <button type="button" class="ta-btn ta-btn-ghost" data-cancel :disabled="props.submitting" @click="close">返回核对两版</button>
        <button type="button" class="ta-btn ta-btn-ghost" :disabled="!hasCurrent || props.submitting" @click="emit('adopt-current')">采用当前版本</button>
        <button
          type="button"
          class="ta-btn ta-btn-primary sm-reconfirm-open"
          :disabled="!canReconfirm"
          :title="reconfirmDisabledReason || undefined"
          @click="startReconfirm"
        >基于最新版本重新提交</button>
      </template>
    </template>
  </TeacherDialog>
</template>

<style scoped>
.sm-conflict { display: flex; flex-direction: column; gap: 16px; }
.sm-conflict-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; margin: 0; color: #4a5753; font-size: 13px; }
.sm-slash { color: #9aa49f; }
.sm-conflict-table-wrap { overflow-x: auto; border-top: 1px solid var(--ta-line, #e1e4df); }
.sm-conflict-table { width: 100%; min-width: 440px; border-collapse: collapse; font-size: 13px; }
.sm-conflict-table th, .sm-conflict-table td { padding: 12px 10px; border-bottom: 1px solid var(--ta-line, #e1e4df); text-align: left; vertical-align: top; }
.sm-conflict-table thead th { background: #f6f6f2; color: #37433f; font-weight: 500; white-space: nowrap; }
.sm-conflict-table tbody th { width: 112px; font-weight: 400; color: #222a29; white-space: nowrap; }
.sm-conflict-table tbody th span { display: block; }
.sm-conflict-table tbody th small { display: block; margin-top: 3px; color: #78827e; font-size: 11px; white-space: normal; }
.sm-conflict-score { width: 84px; font-family: var(--ta-mono, Consolas, monospace); font-variant-numeric: tabular-nums; white-space: nowrap; color: #222a29; }
.sm-conflict-current .sm-conflict-score { font-weight: 700; }
.sm-conflict-draft .sm-conflict-score { font-weight: 700; color: var(--ta-green, #136548); }
.sm-conflict-draft tbody th, .sm-conflict-draft th, .sm-conflict-draft td { background: #fafaf7; }
.sm-conflict-feedback { white-space: pre-wrap; word-break: break-word; color: #37433f; line-height: 1.65; }
.sm-conflict-alert { margin: 0; }
.sm-reconfirm { display: flex; flex-direction: column; gap: 8px; padding: 14px 16px; border: 1px solid #b9cdbf; border-radius: 5px; background: #f3f8f4; }
.sm-reconfirm h3 { margin: 0; font-size: 15px; color: #1c4534; }
.sm-reconfirm p { margin: 0; color: #2e443a; font-size: 13px; line-height: 1.7; }
.sm-reconfirm-reason { display: flex; flex-direction: column; gap: 6px; margin-top: 2px; }
.sm-reconfirm-reason label { color: #1c4534; font-size: 13px; font-weight: 500; }
.sm-reconfirm-reason-hint { margin: 0; color: #8a5417; font-size: 12px; }
.sm-reconfirm-actions { display: flex; justify-content: flex-end; gap: 10px; margin-top: 4px; }
.sm-copy-status { margin: 0; color: #2f6a52; font-size: 12px; }
.sm-foot-spacer { flex: 1; }
:deep(.ta-dialog-foot) { flex-wrap: wrap; }
@media (max-width: 640px) {
  .sm-conflict-table tbody th { width: 92px; white-space: normal; }
  .sm-foot-spacer { display: none; }
  .sm-copy-feedback { width: 100%; }
}
</style>
