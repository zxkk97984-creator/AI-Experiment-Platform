<script setup>
// F08: the ONLY confirmation layer for AI review. It sits on top of the
// evidence page; the inline panel never opens its own dialog, so there is no
// "confirm the confirmation" nesting. One explicit click on 确认生效 submits.
import { computed, ref, watch } from 'vue'
import TeacherDialog from '../teacher/ui/TeacherDialog.vue'
import { exactText } from './aiReview.js'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  summary: { type: Object, default: () => ({}) },
  submitting: { type: Boolean, default: false },
  error: { type: String, default: '' },
})
const emit = defineEmits(['update:modelValue', 'confirm'])
const emitLocked = ref(false)
watch(() => props.submitting, (value) => { if (!value) emitLocked.value = false })
watch(() => props.modelValue, (open) => { if (!open) emitLocked.value = false })

const summary = computed(() => props.summary || {})
const isConfirmNoChange = computed(() => summary.value.kind === 'confirm')
const changes = computed(() => (Array.isArray(summary.value.changes) ? summary.value.changes : []))
const scoreBefore = computed(() => exactText(summary.value.scoreBefore))
const scoreAfter = computed(() => exactText(summary.value.scoreAfter))
const impactNote = computed(() => {
  if (summary.value.mode === 'shadow') return '影子评分：本次复核只更新 AI 记录，不影响正式成绩或课程总评。'
  return '将形成新的评分结果修订；已发布的课程总评快照仍保留原版本，不会自动改写。'
})

function requestClose() {
  if (props.submitting) return
  emit('update:modelValue', false)
}
function onModelValue(value) {
  if (!value) requestClose()
  else emit('update:modelValue', true)
}
function confirm() {
  if (props.submitting || emitLocked.value) return
  emitLocked.value = true
  emit('confirm')
}
</script>

<template>
  <TeacherDialog
    :model-value="props.modelValue"
    title="让本次复核生效？"
    size="form"
    :busy="props.submitting"
    :close-on-backdrop="!props.submitting"
    @update:model-value="onModelValue"
  >
    <div class="ac confirm-dialog" data-testid="ai-review-confirm">
      <p class="ac-meta">
        <span>{{ summary.studentName || '未命名学生' }}</span>
        <span class="ac-slash" aria-hidden="true">/</span>
        <span>{{ summary.taskTitle || '评分复核' }}</span>
      </p>

      <section class="ac-section" aria-label="生效变化">
        <div v-if="isConfirmNoChange" class="ac-nochange">
          <span>核对无误 · 不改分</span>
          <strong>最终成绩保持 {{ scoreAfter }} 分</strong>
        </div>
        <template v-else>
          <div v-for="change in changes" :key="change.label" class="ac-row">
            <span>{{ change.label }}</span>
            <span class="ac-values">{{ change.before }} <span aria-hidden="true">→</span> {{ change.after }}</span>
          </div>
          <div class="ac-row ac-row-final">
            <span>最终成绩</span>
            <span class="ac-values">{{ scoreBefore }} <span aria-hidden="true">→</span> {{ scoreAfter }}</span>
          </div>
        </template>
      </section>

      <section class="ac-section" aria-label="影响版本">
        <h3>影响版本</h3>
        <p class="ac-impact-version">{{ summary.impactVersion || '结果修订将 +1' }}</p>
        <p class="ac-note">{{ impactNote }}</p>
      </section>

      <section class="ac-section" aria-label="给学生的反馈">
        <h3>学生反馈（当前）</h3>
        <p class="ac-feedback">{{ summary.feedbackText || '本次评分未返回学生反馈文案。' }}</p>
      </section>

      <section class="ac-section" aria-label="内部理由">
        <h3>内部理由</h3>
        <p class="ac-reason">{{ summary.reason || '—' }}</p>
        <p class="ac-note">内部理由仅写入教师评分历史与审计，不展示给学生。</p>
      </section>

      <div v-if="isConfirmNoChange" class="ac-info">
        本次操作不修改任何分数，不生成改分记录；只记录独立确认理由并完成复核。
      </div>
      <div v-if="props.error" class="ta-alert is-danger ac-error" role="alert">{{ props.error }}</div>
    </div>

    <template #footer>
      <button type="button" class="ta-btn ta-btn-ghost" data-cancel :disabled="props.submitting" @click="requestClose">返回修改</button>
      <button type="button" class="ta-btn ta-btn-primary ac-confirm-submit" :disabled="props.submitting" @click="confirm">
        {{ props.submitting ? '正在生效…' : '确认生效' }}
      </button>
    </template>
  </TeacherDialog>
</template>

<style scoped>
.ac { display: flex; flex-direction: column; gap: 15px; }
.ac-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; margin: 0; color: #37433f; font-size: 14px; font-weight: 500; }
.ac-slash { color: #9aa49f; font-weight: 400; }
.ac-section { display: flex; flex-direction: column; gap: 5px; }
.ac-section h3 { margin: 0; color: #202827; font-size: 13px; font-weight: 600; }
.ac-row { display: flex; align-items: baseline; justify-content: space-between; gap: 16px; padding: 7px 0; border-bottom: 1px solid #eef0ec; color: #2e3835; font-size: 13px; }
.ac-row:first-child { border-top: 1px solid var(--ta-line, #e1e4df); }
.ac-row-final { font-weight: 600; color: #202827; border-bottom-color: var(--ta-line, #e1e4df); }
.ac-values { font-family: var(--ta-mono, Consolas, monospace); font-variant-numeric: tabular-nums; white-space: nowrap; color: #26322e; }
.ac-nochange { display: flex; flex-direction: column; gap: 4px; padding: 11px 13px; border: 1px solid #b9cdbf; border-radius: 4px; background: #f3f8f4; color: #2d4b3e; font-size: 12.5px; }
.ac-nochange strong { font-size: 15px; color: #1d4434; }
.ac-impact-version { margin: 0; color: #202827; font-size: 13px; font-weight: 600; }
.ac-note { margin: 0; color: var(--ta-muted, #66706c); font-size: 12px; line-height: 1.65; }
.ac-feedback, .ac-reason { margin: 0; padding: 10px 12px; border-radius: 4px; background: #f7f8f5; color: #2e3835; font-size: 13px; line-height: 1.7; white-space: pre-wrap; overflow-wrap: anywhere; max-height: 150px; overflow-y: auto; }
.ac-reason { border-left: 3px solid var(--ta-green, #136548); background: #f1f6f2; }
.ac-info { padding: 10px 13px; border-left: 3px solid var(--ta-green, #136548); background: #eef4ef; color: #28483c; font-size: 12.5px; line-height: 1.65; }
.ac-error { margin: 0; white-space: pre-wrap; }
</style>
