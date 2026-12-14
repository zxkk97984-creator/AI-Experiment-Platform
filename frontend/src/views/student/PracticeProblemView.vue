<script setup>
// 学生练习作答页：编辑代码 → 提交（202）→ 排队/判题 → 测试结果与 AI 反馈 → 异议。
// 六态：加载 / 空数据（题目不存在或已归档）/ 失败 / 排队 / 额度耗尽 / 权限不足。
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import DashboardAsyncState from '../../components/dashboard/DashboardAsyncState.vue'
import ConfirmDialog from '../../components/ui/ConfirmDialog.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import UiStatusPill from '../../components/ui/UiStatusPill.vue'
import PracticeNotice from '../../components/practice/PracticeNotice.vue'
import PracticeCodeEditor from '../../components/practice/PracticeCodeEditor.vue'
import PracticeSubmissionFeedback from '../../components/practice/PracticeSubmissionFeedback.vue'
import { usePracticeLoad } from '../../components/practice/usePracticeLoad.js'
import {
  difficultyMeta, gradingModeMeta, isActiveStatus, newClientRequestId,
  isQuotaError, nextPracticeReset, practiceErrorMessage, practiceResetTime,
} from '../../components/practice/practiceHelpers.js'
import { practiceAPI } from '../../api/practice.js'
import { useAppStore } from '../../stores/app.js'

import { practiceReturnLocation } from '../../components/practice/practiceNavigation.js'
const mobilePane = ref('code')
const baseline = ref('')
const confirmation = ref(null)
let resolveConfirmation
function askConfirmation(kind) {
  resolveConfirmation?.(false)
  confirmation.value = kind
  return new Promise(resolve => { resolveConfirmation = resolve })
}
function finishConfirmation(accepted) {
  confirmation.value = null
  resolveConfirmation?.(accepted)
  resolveConfirmation = null
}
let generation = 0
const route = useRoute()
const router = useRouter()
const app = useAppStore()

const problemId = computed(() => route.params.id)
const problem = ref(null)
const submission = ref(null)
const feedbackError = ref('')
const feedbackId = ref(null)
const code = ref('')
const submitting = ref(false)
const submitError = ref('')
const quotaUntil = ref(null)
let quotaTimer
function clearQuotaBlock() {
  window.clearTimeout(quotaTimer)
  quotaUntil.value = null
}
function blockUntilReset(response) {
  clearQuotaBlock()
  const serverTime = Date.parse(response.headers?.date)
  const now = Number.isFinite(serverTime) ? serverTime : Date.now()
  quotaUntil.value = nextPracticeReset(now)
  quotaTimer = window.setTimeout(clearQuotaBlock, quotaUntil.value - now)
}
const lastPayload = ref(null)
let pollTimer = null
let pollCount = 0
let submissionSequence = 0
const POLL_MS = 3000
const MAX_POLLS = 200

const { loading, error, notFound: missing, forbidden, quotaExhausted, load: loadProblem } = usePracticeLoad(async ({ isCurrent }) => {
  const res = await practiceAPI.getProblem(problemId.value)
  if (!isCurrent()) return res
  problem.value = res.data
  if (!code.value) code.value = res.data?.starter_code || ''
  baseline.value = code.value
  if (res.data?.latest_submission_id && !submission.value) await loadSubmission(res.data.latest_submission_id)
  return res
}, { fallbackMessage: '题目加载失败，请稍后重试' })

const difficulty = computed(() => difficultyMeta(problem.value?.difficulty))
const mode = computed(() => gradingModeMeta(problem.value?.grading_mode))
const archived = computed(() => problem.value?.status === 'archived')
const canSubmit = computed(() =>
  Boolean(problem.value) && !archived.value && !submitting.value && !forbidden.value && !quotaUntil.value && code.value.trim().length > 0)

function stopPolling() {
  if (pollTimer) { window.clearTimeout(pollTimer); pollTimer = null }
}

async function loadSubmission(id, expected = generation) {
  const request = ++submissionSequence
  feedbackId.value = id
  stopPolling()
  try {
    const res = await practiceAPI.getSubmission(id)
    if (expected !== generation || request !== submissionSequence) return
    feedbackError.value = ''
    submission.value = res.data
    if (isActiveStatus(res.data?.grading_status)) {
      if (pollCount < MAX_POLLS) {
        pollCount++
        pollTimer = window.setTimeout(() => loadSubmission(id, expected), POLL_MS)
      } else feedbackError.value = '判题仍在进行，自动刷新已暂停。请手动刷新结果。'
    }
  } catch (e) {
    if (expected !== generation || request !== submissionSequence) return
    feedbackError.value = practiceErrorMessage(e, '反馈加载失败，请刷新结果')
  }
}

async function refreshSubmission() {
  if (!feedbackId.value) return
  pollCount = 0
  await loadSubmission(feedbackId.value)
}

/** 同一份作答连点只发一次：client_request_id 在成功前保持不变，成功后换新的 */
function payloadFor() {
  if (!lastPayload.value || lastPayload.value.code !== code.value) {
    lastPayload.value = { code: code.value, client_request_id: newClientRequestId() }
  }
  return lastPayload.value
}

async function submit() {
  if (!canSubmit.value) return
  // 仅在新作答受理后由 loadSubmission 接管轮询，提交失败不应打断上一次判题。
  submitting.value = true
  submitError.value = ''
  const payload = payloadFor()
  const expected = generation
  try {
    const res = await practiceAPI.submit(problemId.value, payload.code, payload.client_request_id)
    if (expected !== generation) return
    baseline.value = payload.code
    mobilePane.value = 'results'
    lastPayload.value = null
    submission.value = res.data
    feedbackError.value = ''
    pollCount = 0
    app.showToast('已提交，正在排队判题', 'success')
    await loadSubmission(res.data.id)
  } catch (e) {
    if (expected !== generation) return
    if (isQuotaError(e)) {
      blockUntilReset(e.response)
      app.showToast('今日额度已用完', 'error')
    } else {
      submitError.value = practiceErrorMessage(e, '提交失败，请稍后重试')
      app.showToast(submitError.value, 'error')
    }
  } finally {
    if (expected === generation) submitting.value = false
  }
}

async function resetCode() {
  if (code.value !== (problem.value?.starter_code || '') && !(await askConfirmation('reset'))) return
  code.value = problem.value?.starter_code || ''
}

function confirmLeave() {
  return code.value === baseline.value || askConfirmation('leave')
}
onBeforeRouteLeave(confirmLeave)
onBeforeRouteUpdate((to, from) => to.params.id === from.params.id || confirmLeave())
function beforeUnload(event) { if (code.value !== baseline.value) { event.preventDefault(); event.returnValue = '' } }
window.addEventListener('beforeunload', beforeUnload)
watch(problemId, async () => {
  generation++; stopPolling(); pollCount = 0
  feedbackId.value = null; feedbackError.value = ''; mobilePane.value = 'code'
  problem.value = null; submission.value = null; code.value = ''; baseline.value = ''
  submitError.value = ''; clearQuotaBlock(); submitting.value = false; lastPayload.value = null
  await loadProblem()
}, { immediate: true })
onBeforeUnmount(() => { finishConfirmation(false); generation++; stopPolling(); clearQuotaBlock(); window.removeEventListener('beforeunload', beforeUnload) })
</script>

<template>
  <AppLayout content-mode="workspace">
    <section class="practice-solve">
      <nav class="crumb-row" aria-label="面包屑">
        <button type="button" class="btn btn-ghost btn-sm" @click="router.push(practiceReturnLocation(route.query))">
          <AppIcon name="back" :size="14" />返回练习列表
        </button>
      </nav>

      <PracticeNotice v-if="forbidden" tone="danger" title="权限不足" assertive>
        仅学生账号可以作答自主练习题目。
      </PracticeNotice>

      <PracticeNotice v-else-if="quotaExhausted || quotaUntil" tone="danger" title="今日额度已用完" assertive>
        今日提交额度或 AI 预算已用尽，配额在本地时间 {{ practiceResetTime(quotaUntil) }} 重置后可重试；已完成的成绩与排名不受影响。
      </PracticeNotice>

      <DashboardAsyncState
        :loading="loading"
        :error="Boolean(error) && !forbidden && !missing"
        :empty="missing"
        empty-title="题目不存在或已下架"
        empty-body="该题可能已归档，历史提交仍可在「练习记录」中查看。"
        @retry="loadProblem"
      >
        <template v-if="problem">
          <header class="problem-head">
            <div class="ph-title">
              <p class="eyebrow">PRACTICE PROBLEM</p>
              <h1>{{ problem.title }}</h1>
              <p class="meta-row">
                <UiStatusPill :tone="difficulty.tone" :label="difficulty.label" />
                <UiStatusPill :tone="mode.tone" :label="mode.label" />
                <span v-if="problem.time_limit_ms" class="meta mono">限时 {{ Math.round(problem.time_limit_ms / 1000) }} 秒</span>
                <span class="meta mono">通过 {{ problem.distinct_solvers ?? 0 }} 人</span>
              </p>
            </div>
            <div class="head-score">
              <span class="score-label">我的最高分</span>
              <strong class="score-value mono">{{ problem.my_best_score ?? '—' }}</strong>
            </div>
          </header>

          <PracticeNotice v-if="archived" tone="info" title="该题已归档，不能再提交">
            已有提交记录与成绩保留在「练习记录」中。
          </PracticeNotice>
          <PracticeNotice v-if="problem.grading_standard_updated" tone="info" title="本题评分标准已更新">
            新提交按当前评分版本计分，旧成绩保留在历史记录里。
          </PracticeNotice>

          <nav class="mobile-panes" aria-label="作答工作区">
            <button v-for="pane in [{id:'statement',label:'题目'},{id:'code',label:'代码'},{id:'results',label:'结果'}]" :key="pane.id" type="button" class="btn" :aria-pressed="mobilePane === pane.id" @click="mobilePane = pane.id">{{ pane.label }}</button>
          </nav>
          <section class="problem-body" :data-pane="mobilePane">
            <article class="statement">
              <h2 class="section-title">题目描述</h2>
              <p v-if="problem.prompt" class="prompt-text">{{ problem.prompt }}</p>
              <p v-else class="prompt-text faint">该题暂未填写描述。</p>
              <div v-if="(problem.tags || []).length" class="tag-row">
                <span v-for="tag in problem.tags" :key="tag" class="tag">#{{ tag }}</span>
              </div>
            </article>

            <form class="answer-form" @submit.prevent="submit">
              <PracticeCodeEditor
                v-model="code"
                :starter-code="problem.starter_code || ''"
                :disabled="submitting || archived"
                label="我的作答"
                @reset="resetCode"
                @submit="submit"
              />
              <p v-if="submitError" class="submit-error" role="alert">{{ submitError }}</p>
              <div class="answer-actions">
                <button
                  type="submit"
                  class="btn btn-primary btn-lg"
                  :disabled="!canSubmit"
                >
                  {{ submitting ? '提交中…' : '提交作答' }}
                </button>
                <span class="answer-hint">
                  排队与判题进度会显示在本页；每题只累计当前评分版本下的历史最高分。
                </span>
              </div>
            </form>
          <section class="feedback-wrap" aria-label="我的提交反馈">
            <PracticeNotice v-if="feedbackError" tone="warning" :title="feedbackError"><button type="button" class="btn btn-secondary btn-sm" @click="refreshSubmission">刷新结果</button></PracticeNotice>
            <PracticeSubmissionFeedback v-if="submission" :submission="submission" @changed="refreshSubmission" />
            <p v-else class="answer-hint">提交代码后，在这里查看测试结果与反馈。</p>
          </section>
          </section>
        </template>
      </DashboardAsyncState>
    </section>
    <Teleport to="body">
      <ConfirmDialog v-if="confirmation" :title="confirmation === 'reset' ? '重置代码？' : '离开作答页？'" :message="confirmation === 'reset' ? '当前代码将被初始模板替换。' : '当前代码尚未提交，离开后修改不会保存。'" :confirm-text="confirmation === 'reset' ? '确认重置' : '放弃并离开'" cancel-text="继续编辑" @confirm="finishConfirmation(true)" @cancel="finishConfirmation(false)" />
    </Teleport>
  </AppLayout>
</template>

<style scoped>
.practice-solve { display: flex; flex-direction: column; gap: var(--space-4); }
.crumb-row { display: flex; }
.problem-head { display: flex; align-items: flex-start; justify-content: space-between; gap: var(--space-4); flex-wrap: wrap; }
.problem-head h1 { margin: 0; font-family: var(--font-body); font-size: var(--text-2xl); overflow-wrap: anywhere; }
.meta-row { display: flex; align-items: center; gap: var(--space-3); flex-wrap: wrap; margin: var(--space-3) 0 0; }
.meta { color: var(--muted); font-size: var(--text-sm); }
.head-score { display: flex; flex-direction: column; gap: var(--space-1); padding: var(--space-3) var(--space-4); border: 1px solid var(--border); border-radius: var(--radius-lg); background: var(--surface); }
.score-label { color: var(--muted); font-size: var(--text-sm); }
.score-value { font-size: var(--text-2xl); color: var(--accent); }
.problem-body { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.2fr); gap: var(--space-4); align-items: start; }
.statement, .answer-form { min-width: 0; display: flex; flex-direction: column; gap: var(--space-3); padding: var(--space-4); border: 1px solid var(--border); border-radius: var(--radius-lg); background: var(--surface); }
.section-title { margin: 0; font-size: var(--text-md); }
.prompt-text { margin: 0; color: var(--fg); font-size: var(--text-md); line-height: var(--lh-body); white-space: pre-wrap; overflow-wrap: anywhere; }
.prompt-text.faint { color: var(--faint); }
.tag-row { display: flex; flex-wrap: wrap; gap: var(--space-2); }
.tag { font-size: var(--text-sm); color: var(--muted); background: var(--surface-subtle); border-radius: var(--radius-sm); padding: 2px var(--space-2); }
.answer-actions { display: flex; align-items: center; gap: var(--space-3); flex-wrap: wrap; }
.answer-hint { color: var(--faint); font-size: var(--text-sm); }
.submit-error { margin: 0; color: var(--danger); font-size: var(--text-md); }
/* 结果区横跨两列：避免结果只占右列时，左列在题目描述下方留下整块空白。 */
.feedback-wrap { grid-column: 1 / -1; min-width: 0; padding-top: var(--space-2); border-top: 1px solid var(--border); }
.mobile-panes { display: none; }
/* 窄桌面/平板下改为单列，避免两列都很窄，也避免题目卡下方留出空白列。 */
@media (max-width: 1100px) {
  .problem-body { grid-template-columns: minmax(0, 1fr); }
  .feedback-wrap { grid-column: 1; }
}
@media (max-width: 760px) {
  .mobile-panes { display: flex; gap: 8px; }
  .mobile-panes [aria-pressed="true"] { background: var(--accent); color: white; }
  .feedback-wrap { grid-column: 1; }
  .problem-body:not([data-pane="statement"]) .statement, .problem-body:not([data-pane="code"]) .answer-form, .problem-body:not([data-pane="results"]) .feedback-wrap { display: none; }
  .problem-body { grid-template-columns: minmax(0, 1fr); }
  .head-score { flex-direction: row; align-items: center; gap: 12px; padding: 8px 12px; }
  .answer-form { padding: 10px; }
}
</style>
