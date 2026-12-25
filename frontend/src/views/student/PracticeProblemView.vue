<script setup>
// 学生练习作答页：全宽分栏（题面 + 代码编辑器 >=50%）→ 提交（202）→ 排队/判题 → 反馈。
// 六态：加载 / 空数据（题目不存在或已归档）/ 失败 / 排队 / 额度耗尽 / 权限不足。
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import DashboardAsyncState from '../../components/dashboard/DashboardAsyncState.vue'
import WsDialog from '../../components/workspace/WsDialog.vue'
import CodeBlock from '../../components/common/CodeBlock.vue'
import SafeHtml from '../../components/common/SafeHtml.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import PracticeNotice from '../../components/practice/PracticeNotice.vue'
import PracticeCodeEditor from '../../components/practice/PracticeCodeEditor.vue'
import PracticeSubmissionFeedback from '../../components/practice/PracticeSubmissionFeedback.vue'
import { usePracticeLoad } from '../../components/practice/usePracticeLoad.js'
import {
  difficultyMeta, gradingModeMeta, isActiveStatus, newClientRequestId,
  isQuotaError, nextPracticeReset, practiceErrorMessage, practiceResetTime,
} from '../../components/practice/practiceHelpers.js'
import { formatSampleInput, formatSampleOutput } from '../../components/practice/practiceSampleFormat.js'
import { extractApiQuotaResetAt, practiceReturnLocation } from '../../components/practice/practiceNavigation.js'
import { useLeaveGuard } from '../../composables/useLeaveGuard.js'
import { practiceAPI } from '../../api/practice.js'
import { useAppStore } from '../../stores/app.js'
import { useAuthStore } from '../../stores/auth.js'
import { formatDateTime } from '../../utils/format.js'
import { renderMarkdown } from '../../utils/markdown.js'

const route = useRoute()
const router = useRouter()
const app = useAppStore()
const auth = useAuthStore()
const leaveGuard = useLeaveGuard()

const editorRef = ref(null)
const mobilePane = ref('code')
const baseline = ref('')
const confirmation = ref(null)
let resolveConfirmation
let savedSelection = null
let guardJustClosed = false
let guardCloseTimer = null

const problemId = computed(() => route.params.id)
const problem = ref(null)
const submission = ref(null)
const feedbackError = ref('')
const feedbackId = ref(null)
const pollingPaused = ref(false)
const refreshingFeedback = ref(false)
const activeSubmittedCode = ref(null)
const code = ref('')
const submitting = ref(false)
const submitError = ref('')
const quotaUntil = ref(null)
const quotaBlocked = ref(false)
const quotaResetFromHeader = ref(false)
let quotaTimer
const lastPayload = ref(null)
let generation = 0
let pollTimer = null
let pollCount = 0
let submissionSequence = 0
const POLL_MS = 3000
const MAX_POLLS = 200

const isDirty = computed(() => code.value !== baseline.value)

function captureEditorSelection() {
  savedSelection = editorRef.value?.captureSelection?.() || null
}

function restoreEditorFocus() {
  const selection = savedSelection
  savedSelection = null
  // Run after WsDialog's own nextTick focus restoration so the editor wins focus & cursor.
  nextTick(() => {
    nextTick(() => {
      if (editorRef.value?.restoreFocus) {
        editorRef.value.restoreFocus(selection)
      } else if (editorRef.value?.focusEditor) {
        editorRef.value.focusEditor()
      } else {
        document.querySelector('.answer-form textarea, .answer-form .cm-content')?.focus?.()
      }
    })
  })
}

function askConfirmation(kind) {
  resolveConfirmation?.(false)
  captureEditorSelection()
  confirmation.value = kind
  return new Promise((resolve) => {
    resolveConfirmation = resolve
  })
}

function finishConfirmation(accepted) {
  const wasOpen = confirmation.value
  confirmation.value = null
  resolveConfirmation?.(accepted)
  resolveConfirmation = null
  if (wasOpen && !accepted) {
    restoreEditorFocus()
  }
}

function onDialogUpdate(open) {
  if (!open && confirmation.value) finishConfirmation(false)
}

// Register with shared leave guard so StudentLayout topbar/sidebar links & beforeunload respect unsaved code.
const unregisterDraft = leaveGuard.registerDraftSource('practice-problem', {
  label: '练习作答代码',
  isDirty: () => isDirty.value,
})

// Coordinate with StudentLayout's leave dialog to avoid double confirmation and restore editor focus on cancel.
watch(() => leaveGuard.state.open, (open, wasOpen) => {
  if (open && !wasOpen) {
    captureEditorSelection()
  } else if (!open && wasOpen) {
    guardJustClosed = true
    window.clearTimeout(guardCloseTimer)
    guardCloseTimer = window.setTimeout(() => {
      if (guardJustClosed) {
        guardJustClosed = false
        restoreEditorFocus()
      }
    }, 0)
  }
}, { flush: 'sync' })

function clearQuotaBlock() {
  window.clearTimeout(quotaTimer)
  quotaUntil.value = null
  quotaBlocked.value = false
  quotaResetFromHeader.value = false
}

function blockUntilReset(response) {
  clearQuotaBlock()
  quotaBlocked.value = true
  const explicit = extractApiQuotaResetAt(response?.data, response?.data?.detail)
  const serverTime = Date.parse(response?.headers?.date)
  if (explicit) {
    const target = Date.parse(explicit)
    quotaUntil.value = explicit
    const now = Number.isFinite(serverTime) ? serverTime : Date.now()
    if (Number.isFinite(target) && target > now) {
      quotaTimer = window.setTimeout(clearQuotaBlock, target - now)
    }
    return
  }
  if (Number.isFinite(serverTime)) {
    const resetMs = nextPracticeReset(serverTime)
    quotaUntil.value = resetMs
    quotaResetFromHeader.value = true
    quotaTimer = window.setTimeout(clearQuotaBlock, Math.max(0, resetMs - serverTime))
  }
}

const { loading, error, notFound: missing, forbidden, quotaExhausted, load: loadProblem } = usePracticeLoad(async ({ isCurrent }) => {
  const res = await practiceAPI.getProblem(problemId.value)
  if (!isCurrent()) return res
  problem.value = res.data
  if (!code.value) code.value = res.data?.starter_code || ''
  baseline.value = code.value
  const explicitReset = extractApiQuotaResetAt(res.data?.meta, res.data)
  if (explicitReset) quotaUntil.value = explicitReset
  if (res.data?.latest_submission_id && !submission.value) await loadSubmission(res.data.latest_submission_id)
  return res
}, { fallbackMessage: '题目加载失败，请稍后重试' })

const difficulty = computed(() => difficultyMeta(problem.value?.difficulty))
const mode = computed(() => gradingModeMeta(problem.value?.effective_grading_mode || problem.value?.grading_mode))
const modeSwitched = computed(() => Boolean(
  problem.value?.effective_grading_mode
  && problem.value?.grading_mode
  && problem.value.effective_grading_mode !== problem.value.grading_mode,
))
const archived = computed(() => problem.value?.status === 'archived')
const isQuotaBlocked = computed(() => Boolean(quotaExhausted.value || quotaBlocked.value || quotaUntil.value))
const hasActiveSubmission = computed(() => isActiveStatus(submission.value?.grading_status))
const isDuplicateActiveCode = computed(() => {
  if (!hasActiveSubmission.value) return false
  if (activeSubmittedCode.value !== null) return code.value === activeSubmittedCode.value
  return typeof submission.value?.code === 'string' && submission.value.code === code.value
})
const canSubmit = computed(() => (
  Boolean(problem.value)
  && !archived.value
  && !submitting.value
  && !forbidden.value
  && !quotaBlocked.value
  && !quotaUntil.value
  && !isDuplicateActiveCode.value
  && code.value.trim().length > 0
))
const canRetryFeedback = computed(() => (
  Boolean(problem.value)
  && !archived.value
  && !submitting.value
  && !forbidden.value
  && !isQuotaBlocked.value
  && !hasActiveSubmission.value
  && code.value.trim().length > 0
))
const renderedPrompt = computed(() => renderMarkdown(problem.value?.prompt || ''))
const submitButtonLabel = computed(() => {
  if (submitting.value) return '提交中…'
  if (isDuplicateActiveCode.value) {
    return submission.value?.grading_status === 'running' ? '判题中…' : '排队中，无需重复提交'
  }
  return '提交作答'
})

const starterSignature = computed(() => {
  const raw = problem.value?.starter_code || ''
  const defLine = raw.split('\n').find(line => line.trim().startsWith('def '))
  return defLine ? defLine.trimEnd() : ''
})

const publicCases = computed(() => {
  const raw = problem.value?.public_cases
  if (!Array.isArray(raw)) return []
  return raw.map((item, index) => ({
    key: item?.id ?? index,
    input: item?.input ?? item?.args ?? '',
    output: item?.expected_output ?? item?.output ?? item?.expected ?? '',
  }))
})

const quotaResetLabel = computed(() => {
  if (!quotaUntil.value) return ''
  return quotaResetFromHeader.value
    ? `配额在本地时间 ${practiceResetTime(quotaUntil.value)} 重置后可重试`
    : `下次重置时间 ${formatDateTime(quotaUntil.value)}`
})

const dialogTitle = computed(() => (confirmation.value === 'reset' ? '重置代码？' : '离开当前练习？'))
const dialogMessage = computed(() => (
  confirmation.value === 'reset'
    ? '当前代码将被初始模板替换，不会影响已提交的历史记录。'
    : '当前代码尚未提交，离开后修改不会保存。'
))
const draftStatusText = computed(() => (
  confirmation.value === 'reset'
    ? '已修改初始模板，重置后无法撤销'
    : (submission.value ? '有新修改，尚未正式提交' : '已编辑代码，未正式提交')
))

function formatCaseInput(value) {
  return formatSampleInput(value)
}

function formatCaseOutput(value) {
  return formatSampleOutput(value)
}

function stopPolling() {
  if (pollTimer) {
    window.clearTimeout(pollTimer)
    pollTimer = null
  }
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
        pollingPaused.value = false
        pollCount += 1
        pollTimer = window.setTimeout(() => loadSubmission(id, expected), POLL_MS)
      } else {
        pollingPaused.value = true
        feedbackError.value = '判题仍在进行，自动刷新已暂停。请手动刷新结果。'
      }
    } else {
      pollingPaused.value = false
      activeSubmittedCode.value = null
    }
  } catch (e) {
    if (expected !== generation || request !== submissionSequence) return
    feedbackError.value = practiceErrorMessage(e, '反馈加载失败，请刷新结果')
  }
}

async function refreshSubmission() {
  if (!feedbackId.value || refreshingFeedback.value) return
  refreshingFeedback.value = true
  pollingPaused.value = false
  pollCount = 0
  try {
    await loadSubmission(feedbackId.value)
  } finally {
    refreshingFeedback.value = false
  }
}

async function retrySubmission() {
  if (!canRetryFeedback.value) return
  lastPayload.value = null
  await submit()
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
    activeSubmittedCode.value = isActiveStatus(res.data?.grading_status) ? payload.code : null
    pollingPaused.value = false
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
  if (submitting.value || archived.value) return
  const starter = problem.value?.starter_code || ''
  if (code.value !== starter && !(await askConfirmation('reset'))) return
  code.value = starter
}

function confirmLeave() {
  if (guardJustClosed) {
    guardJustClosed = false
    window.clearTimeout(guardCloseTimer)
    return true
  }
  if (leaveGuard.state.open) return false
  return !isDirty.value || askConfirmation('leave')
}

onBeforeRouteLeave(confirmLeave)
onBeforeRouteUpdate((to, from) => to.params.id === from.params.id || confirmLeave())

function beforeUnload(event) {
  if (isDirty.value) {
    event.preventDefault()
    event.returnValue = ''
  }
}
window.addEventListener('beforeunload', beforeUnload)

function resetViewState() {
  generation += 1
  stopPolling()
  pollCount = 0
  feedbackId.value = null
  feedbackError.value = ''
  pollingPaused.value = false
  refreshingFeedback.value = false
  activeSubmittedCode.value = null
  mobilePane.value = 'code'
  problem.value = null
  submission.value = null
  code.value = ''
  baseline.value = ''
  submitError.value = ''
  clearQuotaBlock()
  submitting.value = false
  lastPayload.value = null
}

watch(problemId, async () => {
  resetViewState()
  await loadProblem()
}, { immediate: true })

watch(() => [auth.user?.id ?? null, auth.role], ([nextId, nextRole], [prevId, prevRole]) => {
  if (nextId !== prevId || nextRole !== prevRole) {
    finishConfirmation(false)
    resetViewState()
    if (nextId != null) loadProblem()
  }
})

onBeforeUnmount(() => {
  finishConfirmation(false)
  unregisterDraft()
  window.clearTimeout(guardCloseTimer)
  generation += 1
  stopPolling()
  clearQuotaBlock()
  window.removeEventListener('beforeunload', beforeUnload)
})
</script>

<template>
  <AppLayout content-mode="workspace">
    <section class="ws-page practice-solve">
      <header class="ws-page-head problem-head">
        <div class="ph-title">
          <h1 class="ws-page-title">{{ problem ? problem.title : '练习作答' }}</h1>
          <nav class="ws-page-sub crumb-row" aria-label="题目导航与信息">
            <button
              type="button"
              class="ws-link"
              @click="router.push(practiceReturnLocation(route.query))"
            >
              <AppIcon name="back" :size="14" aria-hidden="true" />
              {{ route.query.from === 'records' ? '我的记录' : '练习题库' }}
            </button>
            <template v-if="problem">
              <span class="meta-item">{{ difficulty.label }}</span>
              <template v-if="(problem.tags || []).length">
                <span class="sub-sep" aria-hidden="true">/</span>
                <span class="meta-item">{{ problem.tags.join(' · ') }}</span>
              </template>
              <span class="sub-sep" aria-hidden="true">/</span>
              <span class="meta-item">{{ mode.label }}</span>
              <span class="sub-sep" aria-hidden="true">/</span>
              <span class="meta-item ws-mono">通过 {{ problem.distinct_solvers ?? 0 }} 人</span>
            </template>
          </nav>
        </div>

        <div v-if="problem" class="ws-page-actions head-actions">
          <div class="head-score">
            <span class="score-label">我的最高分</span>
            <strong class="score-value ws-mono">{{ problem.my_best_score ?? '—' }}</strong>
          </div>
          <RouterLink to="/student/practice/mine" class="ws-btn">我的记录</RouterLink>
        </div>
      </header>

      <hr class="ws-divider solve-divider" />

      <PracticeNotice v-if="forbidden" tone="danger" title="权限不足" assertive>
        仅学生账号可以作答自主练习题目。
      </PracticeNotice>

      <PracticeNotice v-else-if="isQuotaBlocked" tone="warning" title="今日额度已用完" assertive>
        今日提交额度或 AI 预算已用尽<template v-if="quotaResetLabel">，{{ quotaResetLabel }}</template>；已完成的成绩与排名不受影响。
      </PracticeNotice>

      <DashboardAsyncState
        :loading="loading"
        :error="Boolean(error) && !forbidden && !missing"
        :empty="missing"
        empty-title="题目不存在或已下架"
        empty-body="该题可能已归档，历史提交仍可在「我的记录」中查看。"
        @retry="loadProblem"
      >
        <template v-if="problem">
          <PracticeNotice v-if="archived" tone="info" title="该题已归档，不能再提交">
            已有提交记录与成绩保留在「我的记录」中。
          </PracticeNotice>
          <PracticeNotice v-if="problem.grading_standard_updated" tone="warning" title="本题评分标准已更新">
            新提交按当前评分版本计分，旧成绩保留在历史记录里。
          </PracticeNotice>
          <PracticeNotice v-if="modeSwitched" tone="info" title="当前判题方式已调整">
            本次提交将按「{{ mode.label }}」计分，历史成绩保持原提交模式与版本。
          </PracticeNotice>

          <nav class="ws-tabs mobile-panes" aria-label="作答工作区">
            <button
              v-for="pane in [{ id: 'statement', label: '题目' }, { id: 'code', label: '代码' }, { id: 'results', label: '结果' }]"
              :key="pane.id"
              type="button"
              class="ws-tab"
              :class="{ 'is-active': mobilePane === pane.id }"
              :aria-pressed="mobilePane === pane.id"
              @click="mobilePane = pane.id"
            >
              {{ pane.label }}
            </button>
          </nav>

          <!-- Keep all 3 panes mounted via CSS so switching on narrow screens preserves editor state & cursor. -->
          <section class="problem-body" :data-pane="mobilePane">
            <article class="statement">
              <div class="stmt-block">
                <h2 class="ws-section-title stmt-title">题目描述</h2>
                <SafeHtml v-if="renderedPrompt" class="prompt-markdown" :html="renderedPrompt" />
                <p v-else class="prompt-text is-faint">该题暂未填写描述。</p>
              </div>

              <div v-if="starterSignature" class="stmt-block">
                <h3 class="stmt-sub-title">函数签名</h3>
                <div class="sig-code">
                  <CodeBlock :code="starterSignature" language="python" filename="" />
                </div>
              </div>

              <div v-if="publicCases.length" class="stmt-block">
                <h3 class="stmt-sub-title">公开样例</h3>
                <div class="ws-table-wrap">
                  <table class="ws-table sample-table">
                    <thead>
                      <tr>
                        <th scope="col">输入</th>
                        <th scope="col">输出</th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr v-for="sample in publicCases" :key="sample.key">
                        <td class="ws-mono sample-cell">{{ formatCaseInput(sample.input) }}</td>
                        <td class="ws-mono sample-cell">{{ formatCaseOutput(sample.output) }}</td>
                      </tr>
                    </tbody>
                  </table>
                </div>
              </div>

              <dl v-if="problem.time_limit_ms || problem.memory_limit_kb" class="limit-list">
                <div v-if="problem.time_limit_ms" class="limit-row">
                  <dt>运行时限</dt>
                  <dd class="ws-mono">{{ Math.round(problem.time_limit_ms / 1000) }} 秒</dd>
                </div>
                <div v-if="problem.memory_limit_kb" class="limit-row">
                  <dt>内存上限</dt>
                  <dd class="ws-mono">{{ Math.round(problem.memory_limit_kb / 1024) }} MB</dd>
                </div>
              </dl>
            </article>

            <form class="answer-form" @submit.prevent="submit">
              <div class="pane-head">
                <h2 class="ws-section-title pane-title">我的作答</h2>
                <button
                  type="button"
                  class="ws-link"
                  :disabled="submitting || archived"
                  @click="resetCode"
                >
                  重置代码
                </button>
              </div>

              <PracticeCodeEditor
                ref="editorRef"
                v-model="code"
                :starter-code="problem.starter_code || ''"
                :disabled="submitting || archived"
                :show-reset="false"
                filename="练习.py"
                label="我的作答"
                @reset="resetCode"
                @submit="submit"
              />

              <p v-if="submitError" class="ws-alert is-danger submit-error" role="alert">{{ submitError }}</p>

              <div class="answer-actions">
                <span class="answer-hint">
                  <template v-if="isDuplicateActiveCode">
                    当前代码已有在途提交 <span class="ws-mono">#{{ submission?.id }}</span>，请等待判题结果或刷新状态；修改代码后可提交新版本。
                  </template>
                  <template v-else>
                    仅展示本人代码与反馈；使用独立练习判题队列，不计入课程总评。
                  </template>
                </span>
                <div class="answer-action-btns">
                  <button
                    v-if="hasActiveSubmission && feedbackId"
                    type="button"
                    class="ws-btn"
                    :disabled="refreshingFeedback"
                    @click="refreshSubmission"
                  >
                    {{ refreshingFeedback ? '刷新中…' : '刷新状态' }}
                  </button>
                  <button
                    type="submit"
                    class="ws-btn ws-btn-primary"
                    :disabled="!canSubmit"
                  >
                    {{ submitButtonLabel }}
                  </button>
                </div>
              </div>
            </form>

            <section class="feedback-wrap" aria-label="我的提交反馈">
              <div class="pane-head">
                <h2 class="ws-section-title pane-title">运行结果</h2>
                <div class="pane-head-links">
                  <RouterLink v-if="submission?.id" :to="`/student/practice/submissions/${submission.id}`" class="ws-link">
                    查看详情
                  </RouterLink>
                  <RouterLink to="/student/practice/mine" class="ws-link">查看历史</RouterLink>
                </div>
              </div>
              <PracticeNotice v-if="feedbackError" tone="warning" :title="feedbackError">
                <button type="button" class="ws-btn ws-btn-sm" @click="refreshSubmission">刷新结果</button>
              </PracticeNotice>
              <PracticeSubmissionFeedback
                v-if="submission"
                :submission="submission"
                :polling-paused="pollingPaused"
                :refreshing="refreshingFeedback"
                :show-refresh="true"
                :can-retry="canRetryFeedback"
                @changed="refreshSubmission"
                @refresh="refreshSubmission"
                @retry="retrySubmission"
              />
              <p v-else class="answer-hint">提交正式代码后，在这里查看评测进度或反馈。</p>
            </section>
          </section>
        </template>
      </DashboardAsyncState>
    </section>

    <WsDialog
      :model-value="Boolean(confirmation)"
      :title="dialogTitle"
      size="confirm"
      :danger="true"
      :close-on-backdrop="false"
      @update:model-value="onDialogUpdate"
    >
      <p class="confirm-copy">{{ dialogMessage }}</p>
      <dl class="confirm-meta">
        <div class="confirm-meta-row">
          <dt>题目</dt>
          <dd>{{ problem?.title || '当前练习' }}</dd>
        </div>
        <div class="confirm-meta-row">
          <dt>当前状态</dt>
          <dd>{{ draftStatusText }}</dd>
        </div>
      </dl>
      <template #footer>
        <button
          type="button"
          class="ws-btn"
          :class="confirmation === 'reset' ? 'ws-btn-danger' : ''"
          @click="finishConfirmation(true)"
        >
          {{ confirmation === 'reset' ? '确认重置' : '放弃并离开' }}
        </button>
        <button
          type="button"
          class="ws-btn ws-btn-primary"
          data-cancel
          data-autofocus
          @click="finishConfirmation(false)"
        >
          继续编辑
        </button>
      </template>
    </WsDialog>
  </AppLayout>
</template>

<style scoped>
.practice-solve {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.practice-solve :deep(.practice-notice) {
  border: 0;
  border-left: 3px solid var(--ws-border-strong);
  border-radius: var(--ws-radius);
  padding: 10px 14px;
  background: var(--ws-surface-subtle);
}

.practice-solve :deep(.practice-notice.is-warning) {
  border-left-color: #b67b25;
  background: var(--ws-warning-bg);
}

.practice-solve :deep(.practice-notice.is-danger) {
  border-left-color: var(--ws-danger);
  background: var(--ws-danger-bg);
}

.practice-solve :deep(.practice-notice.is-info) {
  border-left-color: var(--ws-info);
  background: var(--ws-info-bg);
}

.problem-head {
  margin-bottom: 0;
  align-items: center;
}

.ph-title {
  min-width: 0;
}

.crumb-row {
  gap: 8px 10px;
}

.meta-item {
  color: var(--ws-muted);
  font-size: 13px;
}

.sub-sep {
  color: var(--ws-border-strong);
}

.head-actions {
  gap: 16px;
}

.head-score {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
}

.score-label {
  color: var(--ws-muted);
  font-size: 13px;
}

.score-value {
  color: var(--ws-ink);
  font-size: 16px;
  font-weight: 600;
}

.solve-divider {
  margin: 0;
}

.problem-body {
  display: grid;
  grid-template-columns: minmax(0, 44fr) minmax(0, 56fr);
  grid-template-rows: auto 1fr;
  gap: 24px 36px;
  align-items: start;
}

.statement {
  grid-column: 1;
  grid-row: 1 / span 2;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 22px;
  padding-right: 36px;
  border-right: 1px solid var(--ws-border);
}

.stmt-block {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.stmt-title {
  font-size: 20px;
}

.stmt-sub-title {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  color: var(--ws-ink);
}

.prompt-text {
  margin: 0;
  color: var(--ws-ink);
  font-size: 14px;
  line-height: 1.75;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.prompt-text.is-faint {
  color: var(--ws-muted);
}

.prompt-markdown {
  color: var(--ws-ink);
  font-size: 14px;
  line-height: 1.75;
  overflow-wrap: break-word;
}

.prompt-markdown :deep(> :first-child) {
  margin-top: 0;
}

.prompt-markdown :deep(> :last-child) {
  margin-bottom: 0;
}

.prompt-markdown :deep(h1),
.prompt-markdown :deep(h2),
.prompt-markdown :deep(h3),
.prompt-markdown :deep(h4) {
  margin: 18px 0 8px;
  font-weight: 600;
  color: var(--ws-ink);
  line-height: 1.4;
}

.prompt-markdown :deep(h1) { font-size: 18px; }
.prompt-markdown :deep(h2) { font-size: 16px; }
.prompt-markdown :deep(h3) { font-size: 15px; }
.prompt-markdown :deep(h4) { font-size: 14px; }

.prompt-markdown :deep(p) {
  margin: 0 0 10px;
}

.prompt-markdown :deep(ul),
.prompt-markdown :deep(ol) {
  margin: 8px 0 12px;
  padding-left: 20px;
}

.prompt-markdown :deep(li) {
  margin: 4px 0;
}

.prompt-markdown :deep(code:not(pre code)) {
  font-family: var(--ws-font-mono, monospace);
  font-size: 0.88em;
  padding: 1px 6px;
  border-radius: var(--ws-radius);
  background: var(--ws-surface-subtle);
  color: var(--ws-primary);
}

.prompt-markdown :deep(pre) {
  margin: 10px 0 12px;
  padding: 12px 14px;
  border: 1px solid var(--ws-border);
  border-radius: var(--ws-radius);
  background: var(--ws-surface-subtle);
  overflow-x: auto;
  line-height: 1.6;
}

.prompt-markdown :deep(pre code) {
  font-family: var(--ws-font-mono, monospace);
  font-size: 13px;
  white-space: pre;
  word-break: normal;
  overflow-wrap: normal;
  background: transparent;
  color: var(--ws-ink);
  padding: 0;
}

.prompt-markdown :deep(blockquote) {
  margin: 10px 0;
  padding: 6px 12px;
  border-left: 3px solid var(--ws-border-strong);
  background: var(--ws-surface-subtle);
  color: var(--ws-muted);
}

.prompt-markdown :deep(table) {
  width: 100%;
  border-collapse: collapse;
  margin: 10px 0;
  font-size: 13px;
  display: block;
  overflow-x: auto;
}

.prompt-markdown :deep(th),
.prompt-markdown :deep(td) {
  padding: 6px 10px;
  border: 1px solid var(--ws-border);
  text-align: left;
}

.prompt-markdown :deep(a) {
  color: var(--ws-primary);
}

.answer-action-btns {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.sig-code :deep(.code-block) {
  margin: 0;
  border-left: 1px solid var(--ws-border);
  border-radius: var(--ws-radius);
  box-shadow: none;
}

.sig-code :deep(.cb-gutter) {
  border-right: 0;
  background: var(--ws-surface-subtle);
}

.sig-code :deep(.cb-code) {
  background: var(--ws-surface-subtle);
}

.sample-table tbody td {
  height: auto;
  padding: 12px 14px;
  vertical-align: top;
}

.sample-cell {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  font-size: 13px;
}

.limit-list {
  margin: 0;
  border-top: 1px solid var(--ws-border);
}

.limit-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  min-height: 44px;
  padding: 8px 0;
  border-bottom: 1px solid var(--ws-border);
  font-size: 13px;
}

.limit-row dt {
  color: var(--ws-ink);
  font-weight: 500;
}

.limit-row dd {
  margin: 0;
  color: var(--ws-muted);
}

.answer-form {
  grid-column: 2;
  grid-row: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.pane-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.pane-title {
  font-size: 16px;
  font-family: var(--ws-font-body);
}

.pane-head-links {
  display: inline-flex;
  align-items: center;
  gap: 14px;
  font-size: 13px;
}

.answer-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.answer-hint {
  margin: 0;
  color: var(--ws-muted);
  font-size: 12px;
  line-height: 1.5;
}

.submit-error {
  margin: 0;
}

.feedback-wrap {
  grid-column: 2;
  grid-row: 2;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding-top: 18px;
  border-top: 1px solid var(--ws-border);
}

.mobile-panes {
  display: none;
}

.confirm-copy {
  margin: 0 0 18px;
  color: var(--ws-ink);
  font-size: 14px;
  line-height: 1.6;
}

.confirm-meta {
  margin: 0;
  border-top: 1px solid var(--ws-border);
}

.confirm-meta-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 16px;
  padding: 12px 0;
  border-bottom: 1px solid var(--ws-border);
  font-size: 13px;
}

.confirm-meta-row dt {
  color: var(--ws-muted);
  flex-shrink: 0;
}

.confirm-meta-row dd {
  margin: 0;
  color: var(--ws-ink);
  font-weight: 500;
  text-align: right;
  overflow-wrap: anywhere;
}

@media (max-width: 1024px) {
  .problem-body {
    grid-template-columns: minmax(0, 1fr);
    grid-template-rows: auto;
    gap: 24px;
  }
  .statement {
    grid-column: 1;
    grid-row: auto;
    padding-right: 0;
    padding-bottom: 24px;
    border-right: 0;
    border-bottom: 1px solid var(--ws-border);
  }
  .answer-form,
  .feedback-wrap {
    grid-column: 1;
    grid-row: auto;
  }
}

@media (max-width: 760px) {
  .problem-head {
    align-items: flex-start;
  }
  .mobile-panes {
    display: flex;
  }
  .statement {
    padding-bottom: 0;
    border-bottom: 0;
  }
  .feedback-wrap {
    padding-top: 0;
    border-top: 0;
  }
  .problem-body:not([data-pane="statement"]) .statement,
  .problem-body:not([data-pane="code"]) .answer-form,
  .problem-body:not([data-pane="results"]) .feedback-wrap {
    display: none;
  }
  .answer-actions {
    flex-direction: column-reverse;
    align-items: stretch;
  }
  .answer-actions .ws-btn-primary {
    width: 100%;
  }
}
</style>
