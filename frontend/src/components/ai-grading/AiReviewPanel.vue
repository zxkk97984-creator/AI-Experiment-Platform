<script setup>
// F07/F08 教师复核面板（内嵌右栏，不遮挡左侧证据）。
// 两条路径共用同一份理由与草稿：
// - 调整评分：只提交实际改动的分项/总分，小数点按字符串传输，不丢精度。
// - 核对无误：不改任何分数，调用独立确认事件接口；后端未提供时由父组件优雅告知。
// 面板本身不弹任何确认框；父组件统一打开唯一一层“让本次复核生效？”。
import { computed, nextTick, ref, watch } from 'vue'
import { formatDateTime } from '../../utils/format.js'
import {
  exactText, feedbackSummaryText, hasHiddenPrecision, modeText, previewAdjustedTotal,
  resolveRawScore, resultRevision, reviewDimensions, reviewHistoryRows, reviewImpact, reviewReason, toFiniteScore,
} from './aiReview.js'

const props = defineProps({
  detail: { type: Object, required: true },
  teacherId: { type: [Number, String, null], default: null },
  submitting: { type: Boolean, default: false },
  error: { type: String, default: '' },
  blockedReason: { type: String, default: '' },
})
const emit = defineEmits(['submit', 'open-manual'])

const DRAFT_VERSION = 1
const DRAFT_TTL_MS = 24 * 60 * 60 * 1000

const mode = ref('view')
const a = ref('')
const q = ref('')
const f = ref('')
const r = ref('')
const useFinal = ref(false)
const final = ref('')
const reason = ref('')
const restoredTip = ref(false)
const suppressSave = ref(false)
let currentId = null

const manualScore = computed(() => props.detail?.assignment_manual_score_100)
const isReview = computed(() => props.detail?.status === 'review_required' ||
  (props.detail?.mode === 'active' && props.detail?.status === 'completed' && props.detail?.needs_teacher_review))
const dimensions = computed(() => reviewDimensions(props.detail))
const historyRows = computed(() => reviewHistoryRows(props.detail))
const expectedRevision = computed(() => resultRevision(props.detail))
const origA = computed(() => toFiniteScore(props.detail?.algorithm_score))
const origQ = computed(() => toFiniteScore(props.detail?.quality_score))
const origF = computed(() => toFiniteScore(props.detail?.functional_score))
const origR = computed(() => toFiniteScore(props.detail?.robustness_score))
const origRaw = computed(() => resolveRawScore(props.detail))
const origFinal = computed(() => toFiniteScore(props.detail?.final_score_100))
const scoreCap = computed(() => toFiniteScore(props.detail?.score_cap))
const oracleMissing = computed(() => expectedRevision.value == null)
const blocked = computed(() => Boolean(props.blockedReason) || manualScore.value != null)
const draftKey = computed(() => `ai_grade_draft_v1_${props.teacherId ?? 'anon'}_${props.detail?.id}`)

function toInput(value) {
  return value == null ? '' : String(value)
}
function numericOrShifted(value, original) {
  if (value === '' || value == null) return original
  const number = Number(value)
  return Number.isFinite(number) ? number : original
}
function changed(value, original) {
  if (value === '' || value == null) return false
  const number = Number(value)
  return Number.isFinite(number) && number !== original
}
const changedA = computed(() => !useFinal.value && changed(a.value, origA.value))
const changedQ = computed(() => !useFinal.value && changed(q.value, origQ.value))
const changedF = computed(() => !useFinal.value && changed(f.value, origF.value))
const changedR = computed(() => !useFinal.value && changed(r.value, origR.value))
const changedFinal = computed(() => changed(final.value, origFinal.value))
const hasChanges = computed(() => (useFinal.value ? changedFinal.value : (changedA.value || changedQ.value || changedF.value || changedR.value)))

function rangeError(value, min, max, label) {
  if (value === '' || value == null) return ''
  const number = Number(value)
  if (!Number.isFinite(number)) return `${label}必须是数字`
  if (number < min || number > max) return `${label}应在 ${min}–${max} 之间`
  return ''
}
const scoreError = computed(() => {
  if (useFinal.value) return rangeError(final.value, 0, 100, '调整后总分')
  return rangeError(a.value, 0, 20, '算法关键步骤分数') ||
    rangeError(q.value, 0, 10, '代码质量分数') ||
    rangeError(f.value, 0, 60, '功能分数') ||
    rangeError(r.value, 0, 10, '稳健性分数')
})
const reasonText = computed(() => String(reason.value || '').trim())
const reasonError = computed(() => {
  if (mode.value === 'adjust') {
    if (!hasChanges.value) return '请至少修改一个评分项；不想改分请使用“核对无误”。'
    if (!reasonText.value) return '请填写调整理由（将记录在评分历史中）。'
    if (reasonText.value.length < 3) return '调整理由至少需要 3 个字符。'
  }
  if (mode.value === 'confirmNoChange') {
    if (!reasonText.value) return '核对无误需要填写理由（将记录为独立确认事件，不生成改分记录）。'
  }
  return ''
})
const preview = computed(() => previewAdjustedTotal(props.detail, {
  f: numericOrShifted(f.value, origF.value),
  r: numericOrShifted(r.value, origR.value),
  a: numericOrShifted(a.value, origA.value),
  q: numericOrShifted(q.value, origQ.value),
  useFinal: useFinal.value,
  final: final.value,
}))
const previewText = computed(() => {
  const value = preview.value
  if (value == null || !Number.isFinite(value)) return '—'
  return String(Math.round(value * 1e6) / 1e6)
})
const validAdjust = computed(() => !scoreError.value && hasChanges.value && !reasonError.value)
const validConfirm = computed(() => reasonText.value.length > 0 && isReview.value && !blocked.value)
const panelStatus = computed(() => {
  if (manualScore.value != null) return '人工评分已生效'
  if (isReview.value) return '等待教师复核'
  if (props.detail?.status === 'completed') return '评分已生效'
  return props.detail?.status || ''
})

function canStore() {
  try { return typeof localStorage !== 'undefined' && localStorage.getItem != null } catch { return false }
}
function loadDraft() {
  if (!canStore()) return null
  try {
    const raw = localStorage.getItem(draftKey.value)
    if (!raw) return null
    const draft = JSON.parse(raw)
    if (draft?.version !== DRAFT_VERSION || !draft.savedAt) return null
    const age = Date.now() - new Date(draft.savedAt).getTime()
    if (!Number.isFinite(age) || age < 0 || age > DRAFT_TTL_MS) {
      localStorage.removeItem(draftKey.value)
      return null
    }
    return draft
  } catch {
    return null
  }
}
function draftIsDirty() {
  return (mode.value === 'adjust' || mode.value === 'confirmNoChange') && (
    a.value !== toInput(origA.value) || q.value !== toInput(origQ.value) || f.value !== toInput(origF.value) ||
    r.value !== toInput(origR.value) || useFinal.value !== false || final.value !== toInput(origFinal.value) ||
    reasonText.value !== ''
  )
}
function saveDraft() {
  if (suppressSave.value || !canStore()) return
  try {
    if (!draftIsDirty()) {
      localStorage.removeItem(draftKey.value)
      return
    }
    localStorage.setItem(draftKey.value, JSON.stringify({
      version: DRAFT_VERSION,
      savedAt: new Date().toISOString(),
      mode: mode.value === 'confirmNoChange' ? 'confirmNoChange' : 'adjust',
      a: a.value, q: q.value, f: f.value, r: r.value,
      useFinal: useFinal.value, final: final.value, reason: reason.value,
    }))
  } catch { /* storage is optional */ }
}
watch([mode, a, q, f, r, useFinal, final, reason], saveDraft)

function resetFromDetail({ restoreDraft = true } = {}) {
  suppressSave.value = true
  a.value = toInput(origA.value)
  q.value = toInput(origQ.value)
  f.value = toInput(origF.value)
  r.value = toInput(origR.value)
  useFinal.value = false
  final.value = toInput(origFinal.value)
  reason.value = ''
  restoredTip.value = false
  mode.value = isReview.value && manualScore.value == null && !props.blockedReason ? 'adjust' : 'view'
  if (restoreDraft && manualScore.value == null && !props.blockedReason) {
    const draft = loadDraft()
    if (draft) {
      a.value = draft.a ?? a.value
      q.value = draft.q ?? q.value
      f.value = draft.f ?? f.value
      r.value = draft.r ?? r.value
      useFinal.value = Boolean(draft.useFinal)
      final.value = draft.final ?? final.value
      reason.value = draft.reason ?? ''
      if (draft.mode === 'confirmNoChange' && isReview.value) mode.value = 'confirmNoChange'
      restoredTip.value = true
    }
  }
  nextTick(() => { suppressSave.value = false })
}

watch(
  () => [props.detail?.id, props.detail?.result_revision, props.detail?.status, props.detail?.assignment_manual_score_100],
  () => {
    const idChanged = String(props.detail?.id) !== String(currentId)
    currentId = props.detail?.id ?? null
    resetFromDetail({ restoreDraft: idChanged || currentId == null })
  },
  { immediate: true },
)
watch(() => props.blockedReason, (value) => {
  if (value) mode.value = 'view'
})

function buildChanges() {
  if (useFinal.value) {
    return changedFinal.value ? [{ label: '最终成绩', before: exactText(origFinal.value), after: exactText(preview.value) }] : []
  }
  const rows = []
  if (changedF.value) rows.push({ label: '功能', before: exactText(origF.value), after: exactText(f.value) })
  if (changedA.value) rows.push({ label: '算法关键步骤', before: exactText(origA.value), after: exactText(a.value) })
  if (changedR.value) rows.push({ label: '稳健性', before: exactText(origR.value), after: exactText(r.value) })
  if (changedQ.value) rows.push({ label: '代码质量', before: exactText(origQ.value), after: exactText(q.value) })
  return rows
}

function buildOverridePayload() {
  const payload = { reason: reasonText.value, expected_result_revision: expectedRevision.value ?? 0 }
  if (useFinal.value) {
    payload.final_score_100 = String(preview.value)
  } else {
    if (changedF.value) payload.functional_score = String(f.value)
    if (changedA.value) payload.algorithm_score = String(a.value)
    if (changedR.value) payload.robustness_score = String(r.value)
    if (changedQ.value) payload.quality_score = String(q.value)
  }
  return payload
}

function summaryFor(kind) {
  const baselineScore = origFinal.value ?? origRaw.value
  return {
    kind,
    studentName: props.detail?.student_name || '未命名学生',
    taskTitle: props.detail?.question_title || props.detail?.task_title || `评分记录 #${props.detail?.id ?? ''}`,
    scoreBefore: baselineScore,
    scoreAfter: kind === 'confirm' ? baselineScore : preview.value,
    changes: kind === 'confirm' ? [] : buildChanges(),
    reason: reasonText.value,
    impactVersion: `结果修订 r${expectedRevision.value ?? 0} → r${(expectedRevision.value ?? 0) + 1}`,
    feedbackText: feedbackSummaryText(props.detail),
    mode: props.detail?.mode || '',
    modeLabel: modeText(props.detail?.mode),
    revisionBefore: expectedRevision.value,
  }
}

function requestOverride() {
  if (props.submitting || blocked.value || !validAdjust.value) return
  const payload = buildOverridePayload()
  emit('submit', { kind: 'override', payload, summary: summaryFor('override') })
}
function requestConfirm() {
  if (props.submitting || blocked.value || !validConfirm.value) return
  const payload = { reason: reasonText.value, expected_result_revision: expectedRevision.value ?? 0 }
  emit('submit', { kind: 'confirm', payload, summary: summaryFor('confirm') })
}
function startAdjust() {
  if (blocked.value) return
  mode.value = 'adjust'
}
function startConfirm() {
  if (blocked.value || !isReview.value) return
  mode.value = 'confirmNoChange'
}
function cancelEdit() {
  mode.value = 'view'
}

function clearDraft() {
  if (!canStore()) return
  try { localStorage.removeItem(draftKey.value) } catch { /* ignore */ }
  restoredTip.value = false
}
function closeEditor() {
  resetFromDetail({ restoreDraft: false })
  mode.value = 'view'
}
function resetReason() {
  if (mode.value === 'confirmNoChange') reason.value = ''
}
function switchToConfirm() {
  resetReason()
  startConfirm()
}

defineExpose({ clearDraft, closeEditor, startAdjust, startConfirm })

// template helpers
function showExact(value) { return hasHiddenPrecision(value) }
function fmtTime(value) { return value ? formatDateTime(value) : '' }
</script>

<template>
  <aside class="ai-panel" aria-label="教师复核">
    <header class="ai-panel-head">
      <div>
        <h2>教师复核</h2>
        <span class="ai-panel-status">{{ panelStatus }}</span>
      </div>
      <span v-if="expectedRevision != null" class="ai-panel-rev">修订 r{{ expectedRevision }}</span>
    </header>

    <div v-if="props.blockedReason" class="ta-alert is-warning ai-panel-alert" role="status">{{ props.blockedReason }}</div>
    <div v-else-if="oracleMissing && manualScore == null" class="ta-alert is-warning ai-panel-alert" role="status">
      当前详情未返回结果修订号（result_revision）：复核仍可提交，但可能无法防止并发覆盖；建议刷新详情后再操作。
    </div>

    <template v-if="manualScore != null">
      <div class="ta-alert is-info ai-panel-alert" role="status">
        当前正式成绩以作业提交中的人工评分为准（{{ exactText(manualScore) }}）。AI 记录仅作依据保留。
      </div>
      <button type="button" class="ta-btn ta-btn-ghost manual-score-link" @click="emit('open-manual')">前往作业提交调整</button>
    </template>

    <template v-else>
      <section class="ai-panel-section" aria-label="需复核原因与影响">
        <h3>需复核原因</h3>
        <p class="ai-reason">{{ reviewReason(detail) }}</p>
        <h3>影响范围</h3>
        <p class="ai-impact">{{ reviewImpact(detail) }}</p>
      </section>

      <section class="ai-panel-section" aria-label="评分分项">
        <h3>评分分项</h3>
        <ul class="ai-dims-list">
          <li v-for="dim in dimensions" :key="dim.key" class="ai-dim-row">
            <span class="ai-dim-name"><span class="ai-letter">{{ dim.letter }}</span>{{ dim.name }}<small>{{ dim.fullName }}</small></span>
            <span class="ai-dim-score">
              <strong>{{ dim.display }}</strong> / {{ dim.max }}
              <details v-if="showExact(dim.score)" class="ai-exact"><summary>精确值</summary><span class="ai-exact-value">{{ dim.exact }}</span></details>
            </span>
          </li>
        </ul>
        <div class="ai-original-row">
          <span>原始分</span>
          <span class="ai-original-value" data-testid="ai-raw-score">
            {{ exactText(origRaw) }}
            <small v-if="scoreCap != null" class="ai-score-cap">（上限 {{ exactText(scoreCap) }}）</small>
          </span>
        </div>
        <div v-if="origFinal != null && origRaw != null && origFinal !== origRaw" class="ai-original-row ai-final-row">
          <span>当前最终分</span>
          <span class="ai-original-value">{{ exactText(origFinal) }}</span>
        </div>
      </section>

      <template v-if="!props.blockedReason">
        <template v-if="mode === 'view'">
          <div class="ai-panel-actions">
            <button v-if="isReview" type="button" class="ta-btn ta-btn-ghost ai-nochange-open" :disabled="props.submitting" @click="startConfirm">核对无误（不改分）</button>
            <button type="button" class="ta-btn ta-btn-primary review-edit-btn" :disabled="props.submitting" @click="startAdjust">调整评分</button>
          </div>
          <p class="ta-help">核对无误会记录独立确认事件，不修改任何分数；调整评分只提交实际改动的分项。</p>
        </template>

        <form v-else-if="mode === 'adjust'" class="ai-form" @submit.prevent="requestOverride">
          <div class="ai-form-head">
            <h3>调整评分</h3>
            <button v-if="isReview" type="button" class="ta-link ai-switch-mode" @click="switchToConfirm">核对无误（不改分）</button>
          </div>
          <div class="ai-form-grid">
            <label class="ai-field" for="ov-a">
              <span>算法关键步骤 / {{ 20 }}</span>
              <input id="ov-a" v-model="a" class="ta-input" type="number" min="0" max="20" step="0.01" :disabled="useFinal || props.submitting" />
              <small>当前 {{ exactText(origA) }} 分，范围 0–20</small>
            </label>
            <label class="ai-field" for="ov-q">
              <span>代码质量 / {{ 10 }}</span>
              <input id="ov-q" v-model="q" class="ta-input" type="number" min="0" max="10" step="0.01" :disabled="useFinal || props.submitting" />
              <small>当前 {{ exactText(origQ) }} 分，范围 0–10</small>
            </label>
          </div>

          <details class="ai-more-dims">
            <summary>调整功能 / 稳健性分项（通常无需展开）</summary>
            <div class="ai-form-grid">
              <label class="ai-field" for="ov-f">
                <span>功能 / 60</span>
                <input id="ov-f" v-model="f" class="ta-input" type="number" min="0" max="60" step="0.01" :disabled="useFinal || props.submitting" />
                <small>当前 {{ exactText(origF) }} 分</small>
              </label>
              <label class="ai-field" for="ov-r">
                <span>稳健性 / 10</span>
                <input id="ov-r" v-model="r" class="ta-input" type="number" min="0" max="10" step="0.01" :disabled="useFinal || props.submitting" />
                <small>当前 {{ exactText(origR) }} 分</small>
              </label>
            </div>
          </details>

          <label class="ai-check">
            <input v-model="useFinal" type="checkbox" :disabled="props.submitting" />
            <span>直接调整总分</span>
          </label>
          <label v-if="useFinal" class="ai-field" for="ov-final">
            <span>调整后总分</span>
            <input id="ov-final" v-model="final" class="ta-input" type="number" min="0" max="100" step="0.01" :disabled="props.submitting" />
            <small>范围 0–100；将按手动总分提交，不再叠加分项。</small>
          </label>

          <div class="ai-preview">
            <span>预计总分</span>
            <strong class="ai-preview-value">{{ previewText }}</strong>
            <p>分项按原始精度计算，以服务端结果为准；分数展示只四舍五入到两位，原值不会丢失。{{ useFinal ? '当前为直接调整总分。' : '' }}</p>
          </div>

          <label class="ai-field" for="ov-reason">
            <span>调整理由 <em>*</em></span>
            <textarea id="ov-reason" v-model="reason" class="ta-textarea" rows="3" placeholder="人工复核计算步骤，补计分支说明。" :disabled="props.submitting"></textarea>
            <small>必填，将记录在评分历史与审计中，不会展示为学生反馈。</small>
          </label>
          <p v-if="scoreError" class="ta-error" role="alert">{{ scoreError }}</p>
          <p v-else-if="reasonError" class="ta-error" role="alert">{{ reasonError }}</p>
          <p v-if="restoredTip" class="draft-tip" role="status">已恢复本机未提交的调整内容。</p>
          <p v-if="props.error" class="ta-error ai-form-server-error" role="alert">{{ props.error }}</p>
          <div class="ai-form-actions">
            <button type="button" class="ta-btn ta-btn-ghost" :disabled="props.submitting" @click="cancelEdit">取消修改</button>
            <button type="button" class="ta-btn ta-btn-primary review-submit" :disabled="!validAdjust || props.submitting" @click="requestOverride">{{ props.submitting ? '提交中…' : '核对本次调整' }}</button>
          </div>
        </form>

        <form v-else class="ai-form" @submit.prevent="requestConfirm">
          <div class="ai-form-head"><h3>核对无误（不改分）</h3></div>
          <p class="ta-help">确认分项、代码证据与最终成绩均无误。此操作不修改任何分数，只记录独立确认事件与理由，并完成本次复核。</p>
          <label class="ai-field" for="ov-confirm-reason">
            <span>核对理由 <em>*</em></span>
            <textarea id="ov-confirm-reason" v-model="reason" class="ta-textarea" rows="3" placeholder="说明已核对的分项与证据，例如：已逐项核对代码与分项依据，无需改分。" :disabled="props.submitting"></textarea>
            <small>必填，将作为独立确认事件记录，不会生成改分记录。</small>
          </label>
          <p v-if="reasonError" class="ta-error" role="alert">{{ reasonError }}</p>
          <p v-if="restoredTip" class="draft-tip" role="status">已恢复本机未提交的核对内容。</p>
          <p v-if="props.error" class="ta-error ai-form-server-error" role="alert">{{ props.error }}</p>
          <div class="ai-form-actions">
            <button type="button" class="ta-btn ta-btn-ghost" :disabled="props.submitting" @click="cancelEdit">取消</button>
            <button type="button" class="ta-btn ta-btn-ghost ai-switch-mode" :disabled="props.submitting" @click="startAdjust">改为调整评分</button>
            <button type="button" class="ta-btn ta-btn-primary review-confirm-submit" :disabled="!validConfirm || props.submitting" @click="requestConfirm">{{ props.submitting ? '提交中…' : '核对无误' }}</button>
          </div>
        </form>
      </template>
    </template>

    <section v-if="historyRows.length" class="ai-panel-section ai-panel-history" aria-label="修改历史">
      <h3>修改历史</h3>
      <ol class="ai-history-list">
        <li v-for="row in historyRows" :key="row.key" class="ai-history-item">
          <div class="ai-history-head">
            <strong>{{ row.title }}</strong>
            <span>{{ fmtTime(row.createdAt) }}</span>
          </div>
          <p v-if="row.diff.length" class="ai-history-diff">{{ row.diff.join('；') }}</p>
          <p v-if="row.reason" class="ai-history-reason">{{ row.reason }}</p>
        </li>
      </ol>
    </section>
  </aside>
</template>

<style scoped>
.ai-panel { display: flex; flex-direction: column; gap: 16px; min-width: 0; padding-left: 30px; border-left: 1px solid var(--ta-line, #e1e4df); color: var(--ta-ink, #222a29); }
.ai-panel-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.ai-panel-head h2 { margin: 0; font: 600 22px/1.3 var(--ta-title-font, Georgia, "Noto Serif SC", SimSun, serif); color: #202827; }
.ai-panel-status { display: block; margin-top: 3px; color: var(--ta-muted, #66706c); font-size: 12px; }
.ai-panel-rev { color: var(--ta-muted, #66706c); font-family: var(--ta-mono, Consolas, monospace); font-size: 12px; white-space: nowrap; }
.ai-panel-alert { margin: 0; }
.ai-panel-section { display: flex; flex-direction: column; gap: 8px; }
.ai-panel-section h3 { margin: 0; color: #2e3835; font-size: 13px; font-weight: 600; }
.ai-reason { margin: 0; padding: 11px 13px; border-left: 3px solid #b67b25; background: var(--ta-warm, #fff6df); color: #694817; font-size: 13px; line-height: 1.65; white-space: pre-wrap; overflow-wrap: anywhere; }
.ai-impact { margin: 0; color: var(--ta-muted, #66706c); font-size: 12.5px; line-height: 1.7; }
.ai-dims-list { display: grid; gap: 0; margin: 0; padding: 0; list-style: none; border-top: 1px solid var(--ta-line, #e1e4df); }
.ai-dim-row { display: flex; align-items: baseline; justify-content: space-between; gap: 10px; padding: 8px 0; border-bottom: 1px solid #eef0ec; font-size: 13px; }
.ai-dim-name { display: inline-flex; align-items: baseline; flex-wrap: wrap; gap: 6px; color: #2e3835; }
.ai-dim-name small { color: #78827e; font-size: 11px; }
.ai-letter { display: inline-grid; place-items: center; width: 20px; height: 20px; border-radius: 3px; background: #eef4ef; color: var(--ta-green, #136548); font-family: var(--ta-mono, Consolas, monospace); font-size: 11px; font-weight: 700; }
.ai-dim-score { color: #3f4d48; font-family: var(--ta-mono, Consolas, monospace); font-size: 12px; text-align: right; }
.ai-dim-score strong { color: #202827; font-weight: 600; }
.ai-exact { display: inline-block; margin-left: 4px; font-family: var(--ta-body-font, "Noto Sans SC", sans-serif); font-size: 11px; color: var(--ta-muted, #66706c); }
.ai-exact summary { cursor: pointer; display: inline; color: var(--ta-green, #136548); }
.ai-exact-value { display: block; margin-top: 2px; color: #3f4d48; font-family: var(--ta-mono, Consolas, monospace); }
.ai-original-row { display: flex; justify-content: space-between; gap: 10px; padding-top: 9px; font-size: 13px; color: #2e3835; }
.ai-original-row.ai-final-row { padding-top: 5px; color: var(--ta-muted, #66706c); font-size: 12.5px; }
.ai-original-value { font-family: var(--ta-mono, Consolas, monospace); font-weight: 600; color: #202827; }
.ai-score-cap { font-weight: 400; color: var(--ta-muted, #66706c); font-size: 11.5px; }
.ai-panel-actions { display: flex; flex-wrap: wrap; gap: 10px; }
.ai-panel-actions .ta-btn { flex: 1; min-width: 130px; }
.ai-form { display: flex; flex-direction: column; gap: 11px; }
.ai-form-head { display: flex; align-items: baseline; justify-content: space-between; gap: 10px; }
.ai-form-head h3 { margin: 0; color: #202827; font-size: 15px; font-weight: 600; }
.ai-switch-mode { font-size: 12px; }
.ai-form-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.ai-field { display: flex; flex-direction: column; gap: 5px; min-width: 0; color: #2e3835; font-size: 12.5px; font-weight: 500; }
.ai-field > span em { color: #a23e33; font-style: normal; }
.ai-field input, .ai-field textarea { font-weight: 400; }
.ai-field input:disabled, .ai-field textarea:disabled { background: #f5f6f3; color: #78827e; }
.ai-field small { color: var(--ta-muted, #66706c); font-size: 11px; font-weight: 400; line-height: 1.5; }
.ai-more-dims { border: 1px solid var(--ta-line, #e1e4df); border-radius: 4px; padding: 7px 10px; background: #fafaf7; }
.ai-more-dims summary { cursor: pointer; color: #4d5a55; font-size: 12px; }
.ai-more-dims[open] summary { margin-bottom: 9px; }
.ai-check { display: inline-flex; align-items: center; align-self: flex-start; gap: 7px; min-height: 30px; color: #2e3835; font-size: 13px; cursor: pointer; }
.ai-check input { width: 15px; height: 15px; accent-color: var(--ta-green, #136548); }
.ai-preview { display: flex; flex-direction: column; gap: 4px; padding: 10px 12px; border-radius: 4px; background: #f5f7f4; }
.ai-preview > span { color: var(--ta-muted, #66706c); font-size: 12px; }
.ai-preview-value { color: #202827; font-family: var(--ta-mono, Consolas, monospace); font-size: 20px; font-weight: 600; line-height: 1.25; }
.ai-preview p { margin: 2px 0 0; color: var(--ta-muted, #66706c); font-size: 11px; line-height: 1.6; }
.ai-form-actions { display: flex; flex-wrap: wrap; justify-content: flex-end; align-items: center; gap: 8px; }
.ai-form-actions .review-submit, .ai-form-actions .review-confirm-submit { flex: 1; min-width: 120px; }
.draft-tip { margin: 0; color: #8a5417; font-size: 12px; }
.ai-form-server-error { white-space: pre-wrap; }
.ai-panel-history { padding-top: 2px; border-top: 1px solid var(--ta-line, #e1e4df); }
.ai-history-list { display: grid; gap: 8px; margin: 0; padding: 0; list-style: none; }
.ai-history-item { padding: 9px 11px; border: 1px solid var(--ta-line, #e1e4df); border-radius: 4px; background: #fafaf7; }
.ai-history-head { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 4px 10px; color: var(--ta-muted, #66706c); font-size: 11.5px; }
.ai-history-head strong { color: #26322e; }
.ai-history-diff, .ai-history-reason { margin: 5px 0 0; color: #3f4d48; font-size: 12px; line-height: 1.6; white-space: pre-wrap; overflow-wrap: anywhere; }
@media (max-width: 1024px) {
  .ai-panel { padding-left: 0; border-left: 0; border-top: 1px solid var(--ta-line, #e1e4df); padding-top: 20px; }
}
@media (max-width: 520px) {
  .ai-form-grid { grid-template-columns: 1fr; }
  .ai-form-actions .ta-btn { min-height: 44px; }
}
</style>
