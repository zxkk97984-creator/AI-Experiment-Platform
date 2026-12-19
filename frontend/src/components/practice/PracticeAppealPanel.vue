<script setup>
// 学生「我有异议」面板：复用单次成绩异议接口（target_kind='practice_submission'）。
// 只在 AI 评分已完成、后端给出 can_appeal=true 时允许发起；排队中/未完成评分不提供入口。
import { computed, onBeforeUnmount, ref } from 'vue'
import { appealsAPI } from '../../api/appeals.js'
import { useAppStore } from '../../stores/app.js'
import { practiceErrorMessage } from './practiceHelpers.js'

const props = defineProps({
  submission: { type: Object, required: true },
})

const emit = defineEmits(['changed'])

const app = useAppStore()
const reason = ref('')
const replyText = ref('')
const busy = ref(false)
const error = ref('')
let alive = true

onBeforeUnmount(() => {
  alive = false
})

const appeal = computed(() => props.submission.appeal || null)
const canAppeal = computed(() => (
  props.submission.can_appeal === true && (!appeal.value || appeal.value.status === 'withdrawn')
))
const canWithdraw = computed(() => {
  if (!appeal.value) return false
  if (typeof appeal.value.can_withdraw === 'boolean') return appeal.value.can_withdraw
  return appeal.value.status === 'pending' || appeal.value.status === 'regrading'
})
const canReply = computed(() => {
  if (!appeal.value) return false
  if (typeof appeal.value.can_reply === 'boolean') return appeal.value.can_reply
  return appeal.value.status === 'pending' || appeal.value.status === 'regrading'
})
const trimmedReason = computed(() => reason.value.trim())
const reasonLength = computed(() => trimmedReason.value.length)
const reasonInvalid = computed(() => reasonLength.value > 0 && (reasonLength.value < 20 || reasonLength.value > 2000))

const statusMeta = {
  pending: { label: '待处理', tone: 'warning' },
  withdrawn: { label: '已撤回', tone: 'neutral' },
  upheld: { label: '维持原分', tone: 'neutral' },
  adjusted: { label: '已调整', tone: 'primary' },
  regrading: { label: '重评中', tone: 'info' },
  rejected: { label: '已驳回', tone: 'danger' },
}
const appealStatus = computed(() => statusMeta[appeal.value?.status] || statusMeta.pending)

async function submit() {
  const text = trimmedReason.value
  if (busy.value) return
  if (text.length < 20 || text.length > 2000) {
    error.value = '异议说明需 20–2000 字。'
    return
  }
  const targetId = props.submission.id
  busy.value = true
  error.value = ''
  try {
    await appealsAPI.create({ target_kind: 'practice_submission', target_id: targetId, reason: text })
    if (!alive || props.submission.id !== targetId) return
    reason.value = ''
    app.showToast('已提交异议，管理员处理后可在此查看结果', 'success')
    emit('changed')
  } catch (e) {
    if (!alive || props.submission.id !== targetId) return
    error.value = practiceErrorMessage(e, '异议提交失败，请稍后重试')
  } finally {
    if (alive && props.submission.id === targetId) busy.value = false
  }
}

async function withdraw() {
  if (busy.value || !appeal.value || !canWithdraw.value) return
  const targetId = props.submission.id
  const appealId = appeal.value.id
  busy.value = true
  error.value = ''
  try {
    await appealsAPI.withdraw(appealId)
    if (!alive || props.submission.id !== targetId) return
    app.showToast('已撤回异议', 'success')
    emit('changed')
  } catch (e) {
    if (!alive || props.submission.id !== targetId) return
    error.value = practiceErrorMessage(e, '撤回失败，请稍后重试')
  } finally {
    if (alive && props.submission.id === targetId) busy.value = false
  }
}

async function reply() {
  const text = replyText.value.trim()
  if (busy.value || !text || !appeal.value || !canReply.value) return
  const targetId = props.submission.id
  const appealId = appeal.value.id
  busy.value = true
  error.value = ''
  try {
    await appealsAPI.reply(appealId, text)
    if (!alive || props.submission.id !== targetId) return
    replyText.value = ''
    app.showToast('已补充说明', 'success')
    emit('changed')
  } catch (e) {
    if (!alive || props.submission.id !== targetId) return
    error.value = practiceErrorMessage(e, '补充说明失败，请稍后重试')
  } finally {
    if (alive && props.submission.id === targetId) busy.value = false
  }
}
</script>

<template>
  <section class="appeal-panel" aria-label="成绩异议">
    <p v-if="error" class="ws-alert is-danger appeal-error" role="alert">{{ error }}</p>

    <div v-if="appeal" class="appeal-current">
      <header class="appeal-head">
        <h3>我的异议</h3>
        <span class="appeal-state" :class="`is-${appealStatus.tone}`">{{ appealStatus.label }}</span>
      </header>
      <div class="appeal-quote">
        <span class="appeal-quote-label">申请说明</span>
        <p class="appeal-reason">{{ appeal.reason }}</p>
      </div>
      <p v-if="appeal.score_before !== null && appeal.score_before !== undefined" class="appeal-score ws-mono">
        申请时分数 {{ appeal.score_before }}<template v-if="appeal.score_after !== null && appeal.score_after !== undefined"> → 复核后 {{ appeal.score_after }}</template>
      </p>
      <div v-if="appeal.handler_comment" class="appeal-quote is-reply">
        <span class="appeal-quote-label">处理说明</span>
        <p class="appeal-comment">{{ appeal.handler_comment }}</p>
      </div>
      <form v-if="canReply || canWithdraw" class="appeal-reply" @submit.prevent="reply">
        <label v-if="canReply" class="ws-field">
          <span>补充说明</span>
          <textarea v-model="replyText" class="ws-textarea" rows="2" placeholder="补充你的依据或说明"></textarea>
        </label>
        <div class="appeal-actions">
          <button v-if="canReply" type="submit" class="ws-btn ws-btn-sm" :disabled="busy || !replyText.trim()">补充说明</button>
          <button v-if="canWithdraw" type="button" class="ws-btn ws-btn-text ws-btn-sm" :disabled="busy" @click="withdraw">撤回异议</button>
        </div>
      </form>
    </div>

    <form v-if="canAppeal" class="appeal-form" novalidate @submit.prevent="submit">
      <h3 class="appeal-form-title">申请成绩异议</h3>
      <label class="ws-field">
        <span>异议说明（20–2000 字）</span>
        <textarea
          v-model="reason"
          class="ws-textarea"
          rows="3"
          :aria-invalid="reasonInvalid || undefined"
          placeholder="请说明存在疑问的评分项与依据（20–2000 字）"
        ></textarea>
      </label>
      <p class="ws-help" :class="{ 'ws-error': reasonLength > 2000 }">
        已输入 {{ reasonLength }} / 2000 字，至少 20 字。
      </p>
      <div class="ws-alert is-warning">
        只有实际参与计分的 AI 评分结果可在公布后 7 天内申请。
      </div>
      <div class="appeal-actions">
        <button
          type="submit"
          class="ws-btn"
          :disabled="busy || reasonLength < 20 || reasonLength > 2000"
        >
          {{ busy ? '提交中…' : '我有异议' }}
        </button>
      </div>
    </form>

    <p v-else-if="submission.grading_mode === 'ai' && !appeal" class="appeal-unavailable">
      只有实际参与计分的 AI 评分结果可在公布后 7 天内申请，同一评分版本只允许一条有效异议。
    </p>
  </section>
</template>

<style scoped>
.appeal-panel {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding-top: 16px;
  border-top: 1px solid var(--ws-border, var(--border));
  font-size: 14px;
}

.appeal-error {
  margin: 0;
}

.appeal-current,
.appeal-form {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.appeal-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.appeal-head h3,
.appeal-form-title {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  color: var(--ws-ink, var(--fg));
}

.appeal-state {
  font-size: 13px;
  font-weight: 500;
}

.appeal-state.is-warning { color: var(--ws-warning, #9a5a16); }
.appeal-state.is-primary { color: var(--ws-primary, #136548); }
.appeal-state.is-danger { color: var(--ws-danger, #a23e33); }
.appeal-state.is-info { color: var(--ws-info, #3e6a9a); }
.appeal-state.is-neutral { color: var(--ws-muted, #596862); }

.appeal-quote {
  display: flex;
  gap: 10px;
  padding: 10px 14px;
  border-left: 3px solid var(--ws-ink, #222a29);
  border-radius: var(--ws-radius, 4px);
  background: var(--ws-surface-subtle, #f6f6f2);
}

.appeal-quote.is-reply {
  border-left-color: var(--ws-primary, #136548);
}

.appeal-quote-label {
  flex: none;
  color: var(--ws-muted, var(--muted));
  font-size: 13px;
}

.appeal-reason,
.appeal-comment {
  margin: 0;
  color: var(--ws-ink, var(--fg));
  font-size: 13px;
  line-height: 1.65;
  overflow-wrap: anywhere;
}

.appeal-score {
  margin: 0;
  color: var(--ws-muted, var(--muted));
  font-size: 13px;
}

.appeal-reply {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.appeal-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.appeal-unavailable {
  margin: 0;
  color: var(--ws-muted, var(--muted));
  font-size: 13px;
  line-height: 1.6;
}
</style>
