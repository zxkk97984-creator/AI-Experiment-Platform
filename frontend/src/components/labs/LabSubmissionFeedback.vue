<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { labsAPI } from '../../api/labs.js'
import { useAppStore } from '../../stores/app.js'
import LabRunCard from './LabRunCard.vue'
import LabGradeResult from './LabGradeResult.vue'
import { errorMessage, isActive } from './labHelpers.js'
import './labs.css'

const props = defineProps({
  submissionId: { type: [Number, String], required: true },
  readOnly: Boolean,
  selectedScore: { type: Number, default: null },
  artifactLabel: { type: String, default: '' },
  remainingAttempts: { type: Number, default: null },
  canCompare: { type: Boolean, default: false },
})
const emit = defineEmits(['compare'])

const app = useAppStore()
const detail = ref(null)
const reason = ref('')
const error = ref('')
const busy = ref(false)
let timer
let disposed = false
let polls = 0
let generation = 0

const hasSummary = computed(() => (
  props.selectedScore != null || Boolean(props.artifactLabel) || props.remainingAttempts != null || props.canCompare
))

const isReadOnly = computed(() => Boolean(props.readOnly || detail.value?.read_only === true))

const appealAllowed = computed(() => {
  if (!detail.value?.enabled || !detail.value?.grade) return false
  if (isReadOnly.value || detail.value.review_requested) return false
  if (detail.value.can_appeal === false || detail.value.appeal_allowed === false) return false
  return true
})

async function load() {
  if (disposed) return
  const request = ++generation
  clearTimeout(timer)
  try {
    const { data } = await labsAPI.getSubmission(props.submissionId)
    if (disposed || request !== generation) return
    detail.value = data
    error.value = ''
    if (data.enabled && isActive(data.run?.status) && polls++ < 1440) {
      timer = setTimeout(load, 5000)
    }
  } catch (e) {
    if (!disposed && request === generation) {
      error.value = errorMessage(e, '评测反馈加载失败')
    }
  }
}

async function appeal() {
  if (busy.value || !appealAllowed.value || !reason.value.trim()) return
  busy.value = true
  error.value = ''
  try {
    await labsAPI.appeal(props.submissionId, reason.value.trim())
    reason.value = ''
    await load()
    app.showToast('已提交复核请求', 'success')
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    busy.value = false
  }
}

defineExpose({ reload: load })
onMounted(load)
onBeforeUnmount(() => { disposed = true; clearTimeout(timer) })
</script>

<template>
  <section v-if="detail?.enabled || error" class="lab-panel feedback-panel" aria-label="实验评测反馈">
    <div v-if="error" class="ws-alert is-danger feedback-error" role="alert">
      <span>{{ error }}</span>
      <button type="button" class="ws-btn ws-btn-sm ws-btn-ghost" @click="load">重试</button>
    </div>

    <template v-if="detail?.enabled">
      <div class="feedback-layout" :class="{ 'has-summary': hasSummary && detail.grade }">
        <div class="feedback-main">
          <div v-if="detail.run && !detail.grade" class="feedback-pending">
            <LabRunCard :run="detail.run" />
          </div>

          <div v-else-if="!detail.grade" class="ws-help" role="status">
            成绩尚未发布，教师完成评分并发布后将在此展示公开的评分项与反馈。
          </div>

          <!-- 仅展示后端白名单返回的已发布成绩与公开评分项，不渲染任何私有测试脚本或参考答案 -->
          <div v-if="detail.grade" class="grade-wrap">
            <LabGradeResult :grade="detail.grade" />
          </div>

          <p v-if="detail.review_requested" class="ws-alert is-info review-note" role="status">
            已申请教师复核：{{ detail.review_reason }}
          </p>
          <p v-else-if="isReadOnly && detail.grade" class="ws-help review-readonly">
            当前教学班只读，可查看已发布的成绩和反馈。
          </p>
          <form v-else-if="appealAllowed" class="appeal-form" @submit.prevent="appeal">
            <label class="ws-field">
              <span>申请复核的原因</span>
              <textarea
                v-model="reason"
                class="ws-textarea"
                rows="3"
                maxlength="2000"
                :disabled="busy"
                placeholder="说明存在疑问的评分项及依据"
                required
              />
            </label>
            <div class="appeal-actions">
              <span class="ws-help ws-mono">{{ reason.trim().length }} / 2000</span>
              <button type="submit" class="ws-btn ws-btn-sm" :disabled="busy || !reason.trim()">
                {{ busy ? '正在提交…' : '申请教师复核' }}
              </button>
            </div>
          </form>

          <details v-if="detail.history?.length" class="history-details">
            <summary>此前评分记录（{{ detail.history.length }}）</summary>
            <div v-for="grade in detail.history" :key="grade.id" class="history-item">
              <LabGradeResult :grade="grade" />
            </div>
          </details>
        </div>

        <aside v-if="hasSummary && detail.grade" class="feedback-aside" aria-label="本次得分汇总">
          <h3 class="ws-section-title aside-title">本次得分</h3>
          <p class="aside-score ws-mono">{{ detail.grade.total }} / 100</p>
          <dl class="aside-dl">
            <div v-if="selectedScore != null" class="aside-row">
              <dt>计入成绩</dt>
              <dd class="ws-mono">{{ selectedScore }} 分</dd>
            </div>
            <div v-if="artifactLabel" class="aside-row">
              <dt>关联成果</dt>
              <dd>{{ artifactLabel }}</dd>
            </div>
            <div v-if="remainingAttempts != null" class="aside-row">
              <dt>剩余提交</dt>
              <dd class="ws-mono">{{ remainingAttempts }} 次</dd>
            </div>
          </dl>
          <button
            v-if="canCompare"
            type="button"
            class="ws-btn compare-btn"
            @click="emit('compare')"
          >
            对比两次结果
          </button>
        </aside>
      </div>
    </template>
  </section>
</template>

<style scoped>
.feedback-panel {
  padding: 16px 0 0;
  border: 0;
  margin-bottom: 0;
  background: transparent;
  border-radius: 0;
}

.feedback-error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
}

.feedback-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 28px;
  align-items: start;
}

.feedback-layout.has-summary {
  grid-template-columns: minmax(0, 1fr) 268px;
}

.feedback-main {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

/* 通过 :deep() 将共享的 LabGradeResult 对齐 S24 浅色细线风格 */
.grade-wrap :deep(.lab-heading) {
  padding: 10px 0;
  border-bottom: 1px solid var(--ws-border, var(--border));
}

.grade-wrap :deep(.lab-heading strong) {
  font-family: var(--ws-font-mono, var(--font-mono));
  font-variant-numeric: tabular-nums;
  color: var(--ws-ink, var(--fg));
}

.grade-wrap :deep(.lab-record) {
  padding: 12px 0;
  border-top: 1px solid var(--ws-border, var(--border));
}

.grade-wrap :deep(.lab-record details) {
  border: 0;
  padding: 0;
  margin: 8px 0 0;
}

.grade-wrap :deep(.lab-metrics dd) {
  font-family: var(--ws-font-mono, var(--font-mono));
  font-variant-numeric: tabular-nums;
}

.review-note {
  margin: 0;
}

.review-readonly {
  margin: 0;
}

.appeal-form {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding-top: 14px;
  border-top: 1px solid var(--ws-border, var(--border));
}

.appeal-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.history-details {
  border: 0;
  border-top: 1px solid var(--ws-border, var(--border));
  border-radius: 0;
  padding: 10px 0 0;
  margin: 0;
}

.history-details summary {
  font-size: 13px;
  font-weight: 600;
  color: var(--ws-ink, var(--fg));
}

.history-item {
  padding-top: 12px;
  margin-top: 12px;
  border-top: 1px solid var(--ws-border-soft, var(--border));
}

.feedback-aside {
  padding-left: 24px;
  border-left: 1px solid var(--ws-border, var(--border));
  min-width: 0;
}

.aside-title {
  font-size: 18px;
}

.aside-score {
  margin: 12px 0 8px;
  font-size: 28px;
  font-weight: 600;
  line-height: 1.2;
  color: var(--ws-ink, var(--fg));
}

.aside-dl {
  margin: 0;
  padding: 0;
}

.aside-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  padding: 11px 0;
  border-bottom: 1px solid var(--ws-border, var(--border));
  font-size: 13px;
}

.aside-row dt {
  color: var(--ws-muted, var(--muted));
}

.aside-row dd {
  margin: 0;
  color: var(--ws-ink, var(--fg));
  text-align: right;
  overflow-wrap: anywhere;
}

.compare-btn {
  margin-top: 16px;
}

@media (max-width: 860px) {
  .feedback-layout.has-summary {
    grid-template-columns: minmax(0, 1fr);
    gap: 20px;
  }
  .feedback-aside {
    padding-left: 0;
    padding-top: 16px;
    border-left: 0;
    border-top: 1px solid var(--ws-border, var(--border));
  }
}
</style>
