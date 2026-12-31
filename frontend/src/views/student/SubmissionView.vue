<script setup>
// 学生提交结果（S17）：页头 + 状态提示 + 代码与诊断 + 成绩汇总 + AI 明细 + 合规异议入口。
// 严格区分真实判题来源（绝不把所有 graded 标为 AI）；绝不泄露隐藏测试、内部协议或宿主路径。
// 串行轮询，永久错误停止，短暂故障有限退避；卸载、切路由或切账号/角色时立即停止并清空。

import { computed, reactive, ref, watch, onMounted, onUnmounted } from 'vue'
import { getActivePinia } from 'pinia'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import StudentAIGradingResult from '../../components/ai/StudentAIGradingResult.vue'
import WsDialog from '../../components/workspace/WsDialog.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import { judgeAPI } from '../../api/judge.js'
import { appealsAPI } from '../../api/appeals.js'
import { useAuthStore } from '../../stores/auth.js'
import { useAppStore } from '../../stores/app.js'
import {
  gradingSourceLabel as resolveGradingSourceLabel, hasHistoricalAIGradingBreakdown,
  hasPublishedScore, isSubmissionComplete, resultStatus, reviewHistoryText,
  showGradingBreakdown,
} from '../../utils/submissionResult.js'
import { statusBadge, JUDGE_STATUS_MAP } from '../../utils/status.js'
import { formatDateTime } from '../../utils/format.js'

const route = useRoute()
const router = useRouter()
const activePinia = getActivePinia()
const auth = activePinia ? useAuthStore(activePinia) : null
const app = activePinia ? useAppStore(activePinia) : null

const submission = ref(null)
const polling = ref(true)
const error = ref('')
const copied = ref(false)
let timer = null
let active = true
let generation = 0
let inFlight = false
let refreshPending = false
let failures = 0

const appealOpen = ref(false)
const appealBusy = ref(false)
const appealError = ref('')
const appealSubmitted = ref(false)
const appealForm = reactive({ reason: '' })

function showToast(message, type = 'info') {
  app?.showToast?.(message, type)
}

function navigateTo(target) {
  if (typeof router?.push === 'function') {
    router.push(target)
  }
}

function sanitizeDiagnosticText(raw) {
  if (!raw || typeof raw !== 'string') return ''
  const cleaned = raw
    .split('\n')
    .filter((line) => !/^\s*Traceback \(most recent call last\):/i.test(line))
    .filter((line) => !/__(?:DAI|JUDGE|RESULT|HIDDEN)[A-Z0-9_]*__|<<<(?:DAI|JUDGE)[^>]*>>>/i.test(line))
    .map((line) => line
      .replace(/File\s+"(?:[A-Za-z]:\\|\/)[^"]*"/g, 'File "<submission>"')
      .replace(/(?:\/(?:app|opt|var|tmp|home|usr|srv|etc|root|Users|workspace|sandbox)\/[^\s:'",)]+)/g, '<path>')
      .replace(/[A-Za-z]:\\[^\s:'",)]+/g, '<path>')
      .replace(/__(?:DAI|JUDGE|RESULT|HIDDEN)[A-Z0-9_]*__|<<<(?:DAI|JUDGE)[^>]*>>>/gi, ''))
    .map((line) => line.trimEnd())
    .filter((line) => line.trim().length > 0)
    .join('\n')
    .trim()
  return cleaned
}

const currentStatus = computed(() => resultStatus(submission.value))

const badge = computed(() => {
  const result = submission.value
  const status = currentStatus.value
  if (!status) return { label: '读取中', color: 'neutral' }
  if (status === 'manual' || result?.grading_source === 'manual') {
    return { label: resolveGradingSourceLabel(result) || '教师已人工评定', color: 'success' }
  }
  if (result?.diagnostic?.code === 'SYNTAX_ERROR') {
    return { label: '语法 / 编译错误', color: 'danger' }
  }
  if (status === 'review_required') return { label: '待教师复核', color: 'warning' }
  if (status === 'system_error') return { label: '系统错误', color: 'danger' }
  if (status === 'graded') {
    const source = result?.grading_source
    if (source === 'ai') return { label: 'AI 评分完成', color: 'success' }
    if (source === 'auto') return { label: '自动判题完成', color: 'success' }
    if (source === 'manual') return { label: '教师已定分', color: 'success' }
    return { label: '评分完成', color: 'success' }
  }
  return statusBadge(JUDGE_STATUS_MAP, status)
})

const gradingSourceLabel = computed(() => {
  const result = submission.value
  if (!result) return '—'
  const status = currentStatus.value
  if (status === 'manual' || result.grading_source === 'manual') {
    return resolveGradingSourceLabel(result) || '教师已人工评定'
  }
  if (status === 'review_required') return '等待人工复核'
  if (status === 'system_error') return '系统异常'
  if (status === 'queued') return '排队等待判题'
  if (status === 'running') return '判题进行中'
  if (result.grading_source === 'ai') return 'AI 评分'
  if (result.grading_source === 'auto') return '自动判题'
  if (['accepted', 'wrong_answer', 'runtime_error', 'time_limit_exceeded'].includes(status)) return '自动判题'
  return '已完成评分'
})

const reviewHistory = computed(() => (
  Array.isArray(submission.value?.review_history) ? submission.value.review_history : []
))
const originalAiReference = computed(() => (
  submission.value?.grading_source === 'manual' && submission.value?.original_ai_score != null
    ? submission.value.original_ai_score : null
))

const alertToneClass = computed(() => {
  const status = currentStatus.value
  const isManual = status === 'manual' || submission.value?.grading_source === 'manual'
  if (!isManual && submission.value?.diagnostic?.code === 'SYNTAX_ERROR') return 'is-danger'
  if (['accepted', 'graded', 'manual'].includes(status)) return ''
  if (status === 'queued') return 'is-info'
  if (['running', 'review_required', 'time_limit_exceeded'].includes(status)) return 'is-warning'
  if (['wrong_answer', 'runtime_error', 'system_error'].includes(status)) return 'is-danger'
  return 'is-info'
})

/** 真实状态的可读说明（区分排队、运行、复核、人工定分、AI、自动判题与失败）。 */
function gradingStateText(result) {
  if (!result) return ''
  const status = resultStatus(result)
  if (status === 'manual' || result.grading_source === 'manual') {
    if (result.teacher_review_action === 'confirmed') return '教师已复核并确认原评分有效；最终成绩以教师复核为准，无需继续等待 AI 评分。'
    if (result.teacher_review_action === 'adjusted') return '教师已调整评分并给出最终成绩；原始 AI 评分仅作为历史参考。'
    return '教师已人工评定最终分，无需等待自动判题。'
  }
  if (result.diagnostic?.code === 'SYNTAX_ERROR') {
    return '代码存在语法或编译错误，未通过语法解析；请根据下方脱敏定位修正后重新提交。'
  }
  if (status === 'review_required') {
    return '已进入人工复核，教师处理后会更新结果，本页无需继续等待。'
  }
  if (status === 'system_error') return '本次判题出现系统异常，未计为有效成绩，请联系教师或稍后重新查看。'
  if (status === 'queued') return '提交已收到，正在排队等待判题资源，请稍候。'
  if (status === 'running') return '判题正在进行中，页面会自动刷新最新状态。'
  if (status === 'accepted') return '本题判题完成，正式测试已通过。'
  if (status === 'graded') {
    if (result.grading_source === 'ai' && hasPublishedScore(result)) return 'AI 评分已完成。'
    if (result.grading_source === 'auto') return '自动判题已完成。'
    return '本题评分已完成。'
  }
  if (status === 'wrong_answer') return '正式判题已完成，部分或全部测试用例结果与预期不符。'
  if (status === 'runtime_error') return '代码在运行过程中发生异常，请结合下方安全诊断排查。'
  if (status === 'time_limit_exceeded') return '代码执行超出时间限制，请优化算法复杂度后重试。'
  return ''
}

const scoreExplanation = computed(() => {
  const result = submission.value
  if (!result) return ''
  const status = currentStatus.value
  if (status === 'manual') {
    const reason = sanitizeDiagnosticText(result.manual_review?.reason || '')
    return reason ? `教师复核说明：${reason}` : '本题最终得分由教师人工评定，替代此前的自动或 AI 评分。'
  }
  if (result?.grading_source === 'manual') {
    const reason = sanitizeDiagnosticText(result.manual_review?.reason || '')
    if (reason) return `教师复核说明：${reason}`
    return result.teacher_review_action === 'confirmed'
      ? '教师已核对评分依据并确认原分，当前最终成绩以教师复核结果为准。'
      : '教师已人工复核并给出最终成绩，原始 AI 参考仅作历史参考。'
  }
  if (status === 'review_required') return '本次结果已转入教师人工复核，在教师确认前不展示最终分数。'
  if (status === 'system_error') return '判题系统异常，请联系授课教师核查，无需重复刷屏提交。'
  if (result.grading_source === 'ai') return '本次成绩按提交时绑定的评分版本由 AI 评分生成。如对 AI 评分有异议，可在规定期限内提交复核申请。'
  return '自动判题根据正式测试结果计分。本次代码与提交时的评分版本一同保留。'
})

const safeDiagnosticMessage = computed(() => {
  if (currentStatus.value === 'manual' || submission.value?.grading_source === 'manual') return ''
  const raw = submission.value?.diagnostic?.message
  if (!raw) return ''
  return sanitizeDiagnosticText(raw) || '运行时发生异常，请检查语法、导入规则与边界输入。'
})
const historicalDiagnosticMessage = computed(() => {
  if (currentStatus.value !== 'manual' && submission.value?.grading_source !== 'manual') return ''
  const raw = submission.value?.diagnostic?.message
  if (!raw) return ''
  return sanitizeDiagnosticText(raw) || '运行时发生异常，请检查语法、导入规则与边界输入。'
})

const codeLines = computed(() => {
  const src = typeof submission.value?.code === 'string' ? submission.value.code : ''
  return src.split('\n')
})

const hasTestsCount = computed(() => (
  submission.value?.tests_passed != null && submission.value?.tests_total != null
))

const testSummaryText = computed(() => {
  const result = submission.value
  if (!result) return ''
  const status = currentStatus.value
  if (status === 'queued') return '排队等待执行正式测试。'
  if (status === 'running') return '正在执行正式测试…'
  if (status === 'system_error') return '因系统异常，未能产出完整测试结果。'
  if (status === 'review_required') return '等待教师完成复核后公布最终判定。'
  if (hasTestsCount.value) {
    return `正式判题通过 ${result.tests_passed} / ${result.tests_total} 项测试。`
  }
  if (status === 'accepted') return '正式判题已通过。'
  if (status === 'graded' || status === 'manual') return '正式评分已完成。'
  if (status === 'wrong_answer') return '正式判题未通过，为保护隐藏测试用例不展示私有输入与期望输出。'
  if (status === 'runtime_error') return '运行异常中断，请检查边界条件与代码逻辑。'
  if (status === 'time_limit_exceeded') return '执行超时，请检查是否存在死循环或过高复杂度。'
  return '暂无可展示的测试明细。'
})

// 后端成绩异议契约：仅允许对实际参与计分的 active AI 评分结果（且非教师人工终判）发起。
const canAppeal = computed(() => {
  const result = submission.value
  if (!result || result.id == null) return false
  if (result.appeal_eligible === false) return false
  return hasPublishedScore(result)
    && result.grading_source === 'ai'
    && currentStatus.value !== 'manual'
    && !result.manual_review
})

const appealTrimmedLength = computed(() => appealForm.reason.trim().length)

watch(() => appealForm.reason, () => {
  if (!appealError.value) return
  const len = appealForm.reason.trim().length
  if (len >= 20 && len <= 2000) appealError.value = ''
})

async function copyCode() {
  const text = submission.value?.code
  if (typeof text !== 'string') return
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text)
    } else {
      const area = document.createElement('textarea')
      area.value = text
      document.body.appendChild(area)
      area.select()
      document.execCommand?.('copy')
      area.remove()
    }
    copied.value = true
    showToast('代码已复制', 'success')
    window.setTimeout(() => { copied.value = false }, 2000)
  } catch {
    showToast('复制失败，请手动选择复制', 'warning')
  }
}

function openAppealDialog() {
  appealError.value = ''
  appealForm.reason = ''
  appealOpen.value = true
}

function closeAppealDialog() {
  if (appealBusy.value) return
  appealOpen.value = false
  appealError.value = ''
}

async function submitAppeal() {
  if (appealBusy.value || !submission.value?.id) return
  const reason = appealForm.reason.trim()
  if (reason.length < 20 || reason.length > 2000) {
    appealError.value = '异议说明需填写 20 至 2000 字。'
    return
  }
  appealBusy.value = true
  appealError.value = ''
  try {
    await appealsAPI.create({
      target_kind: 'submission',
      target_id: Number(submission.value.id),
      reason,
    })
    appealSubmitted.value = true
    appealOpen.value = false
    appealForm.reason = ''
    showToast('成绩异议已提交，处理结果将在通知中心更新', 'success')
  } catch (e) {
    const detail = e?.response?.data?.detail
    appealError.value = detail?.message || (typeof detail === 'string' ? detail : '提交异议失败，请稍后重试。')
  } finally {
    appealBusy.value = false
  }
}

function stopTimer() {
  if (timer !== null) clearTimeout(timer)
  timer = null
}
function visible() { return document.visibilityState !== 'hidden' }

async function fetchResult() {
  if (!active || !polling.value || !visible() || inFlight) return
  stopTimer()
  inFlight = true
  const current = generation
  let delay = 1500
  try {
    const res = await judgeAPI.getResult(route.params.id)
    if (!active || current !== generation) return
    submission.value = res.data
    failures = 0
    error.value = ''
    polling.value = !isSubmissionComplete(res.data)
  } catch (e) {
    if (!active || current !== generation) return
    const status = e.response?.status
    const permanent = status >= 400 && status < 500 && ![408, 429].includes(status)
    failures++
    polling.value = !permanent && failures < 5
    if (permanent) submission.value = null
    error.value = status === 404 ? '提交不存在或已不可访问'
      : status === 403 ? '无权查看该提交'
        : permanent ? '无法读取提交，请检查登录状态或链接'
          : polling.value ? '结果服务暂不可用，正在重试…' : '暂时无法读取提交结果，请稍后重试'
    delay = Math.min(1500 * 2 ** (failures - 1), 24000)
  } finally {
    inFlight = false
    if (active && refreshPending) {
      refreshPending = false
      fetchResult()
    } else if (active && current === generation && polling.value && visible()) {
      timer = setTimeout(fetchResult, delay)
    }
  }
}

function retry() {
  generation++
  stopTimer()
  submission.value = null
  error.value = ''
  appealOpen.value = false
  appealSubmitted.value = false
  failures = 0
  polling.value = true
  if (inFlight) refreshPending = true
  else fetchResult()
}

function resetOnIdentityChange() {
  generation++
  stopTimer()
  polling.value = false
  refreshPending = false
  submission.value = null
  error.value = ''
  appealOpen.value = false
  appealSubmitted.value = false
}

function visibilityChanged() {
  if (visible()) fetchResult()
  else stopTimer()
}

watch(() => route.params.id, retry)
if (auth) {
  watch(
    () => [auth.user?.id ?? null, auth.role ?? null],
    ([nextId, nextRole], [prevId, prevRole]) => {
      if (nextId !== prevId || nextRole !== prevRole) {
        resetOnIdentityChange()
      }
    },
  )
}

onMounted(() => {
  document.addEventListener('visibilitychange', visibilityChanged)
  fetchResult()
})
onUnmounted(() => {
  active = false
  generation++
  stopTimer()
  document.removeEventListener('visibilitychange', visibilityChanged)
})
</script>

<template>
  <AppLayout content-mode="list" mobile-title="提交结果">
    <div class="ws-page submission-page">
      <header class="ws-page-head">
        <div class="head-copy">
          <h1 class="ws-page-title">
            <template v-if="submission?.question_title">{{ submission.question_title }} · 提交结果</template>
            <template v-else-if="submission">提交 #{{ submission.id }} · 提交结果</template>
            <template v-else>判题结果</template>
          </h1>
          <p class="ws-page-sub">
            <button type="button" class="ws-link" @click="navigateTo('/student/feedback')">
              <AppIcon name="back" :size="14" aria-hidden="true" />
              学习反馈
            </button>
            <template v-if="submission?.assignment_title">
              <span class="sub-sep" aria-hidden="true">/</span>
              <span>{{ submission.assignment_title }}</span>
            </template>
          </p>
        </div>
        <div class="ws-page-actions">
          <button
            v-if="submission?.assignment_id"
            type="button"
            class="ws-btn"
            @click="navigateTo(`/student/assignments/${submission.assignment_id}`)"
          >
            返回作业
          </button>
          <button
            v-else
            type="button"
            class="ws-btn"
            @click="navigateTo('/student/assignments')"
          >
            返回作业
          </button>
        </div>
      </header>

      <div v-if="error" class="ws-alert is-danger error-banner" role="alert">
        <span>{{ error }}</span>
        <button type="button" class="ws-btn ws-btn-sm ws-btn-ghost" @click="retry">重试</button>
      </div>

      <div v-if="!submission && !error" class="ws-empty" role="status">
        <strong>正在读取提交结果</strong>
        <p>正在向服务器获取本次提交的最新判题状态…</p>
      </div>

      <template v-if="submission">
        <div class="ws-alert state-banner" :class="alertToneClass" role="status" data-testid="grading-state">
          <span class="state-text">{{ gradingStateText(submission) || `当前状态：${badge.label}` }}</span>
          <span class="ws-badge badge" :class="[
            `badge-${badge.color}`,
            {
              'is-primary': badge.color === 'success',
              'is-warning': badge.color === 'warning',
              'is-danger': badge.color === 'danger',
              'is-info': badge.color === 'info',
            },
          ]">
            {{ badge.label }}
          </span>
        </div>

        <div
          v-if="submission.grading_source === 'manual' && (originalAiReference != null || reviewHistory.length)"
          class="teacher-review-evidence ws-alert is-info"
          data-testid="teacher-review-evidence"
        >
          <p v-if="originalAiReference != null" class="review-original">
            <strong>原始 AI 参考：</strong>{{ originalAiReference }} 分
            <template v-if="submission.score != null"> · <strong>教师最终评定：</strong>{{ submission.score }} 分</template>
          </p>
          <details v-if="reviewHistory.length">
            <summary>教师复核记录（{{ reviewHistory.length }} 次）</summary>
            <ol class="review-history-list">
              <li v-for="(entry, index) in reviewHistory" :key="index">
                {{ reviewHistoryText(entry) }}
              </li>
            </ol>
          </details>
        </div>

        <div v-if="polling" class="polling-hint" role="status">
          <span class="poll-dot" aria-hidden="true"></span>
          <span>判题进行中，自动刷新中…</span>
        </div>

        <div class="submission-grid">
          <div class="submission-main">
            <section v-if="typeof submission.code === 'string'" class="sub-block" aria-label="我的提交代码">
              <h2 class="ws-section-title">我的提交</h2>
              <div class="code-box">
                <div class="code-box-head">
                  <span>本次代码</span>
                  <button type="button" class="ws-link copy-btn" @click="copyCode">
                    <AppIcon name="copy" :size="14" aria-hidden="true" />
                    {{ copied ? '已复制' : '复制' }}
                  </button>
                </div>
                <div class="code-box-body">
                  <pre class="code-pre"><code><span v-for="(line, idx) in codeLines" :key="idx" class="code-line"><span class="line-no" aria-hidden="true">{{ idx + 1 }}</span><span class="line-text">{{ line || ' ' }}</span></span></code></pre>
                </div>
              </div>
            </section>

            <section class="sub-block" aria-label="运行输出">
              <h3 class="block-heading">运行输出</h3>
              <p class="block-muted">为保护隐藏测试用例，正式判题不展示原始终端输出。</p>
            </section>

            <section class="sub-block" aria-label="测试结果">
              <h3 class="block-heading">测试结果</h3>
              <p class="block-copy">{{ testSummaryText }}</p>
              <div v-if="safeDiagnosticMessage" class="ws-alert diagnostic-card" :class="submission?.diagnostic?.code === 'SYNTAX_ERROR' ? 'is-danger' : 'is-warning'" role="status">
                <strong class="diag-title">{{ submission?.diagnostic?.code === 'SYNTAX_ERROR' ? '语法 / 编译错误（脱敏定位）' : '运行诊断' }}</strong>
                <pre class="diag-body">{{ safeDiagnosticMessage }}</pre>
              </div>
              <details v-if="historicalDiagnosticMessage" class="diagnostic-history">
                <summary>历史运行诊断（教师评定前）</summary>
                <pre class="diag-body">{{ historicalDiagnosticMessage }}</pre>
              </details>
            </section>

            <StudentAIGradingResult
              v-if="showGradingBreakdown(submission)"
              :breakdown="submission.grading_breakdown"
            />
            <details
              v-if="hasHistoricalAIGradingBreakdown(submission)"
              class="ai-history-details"
            >
              <summary>原始 AI 评分详情（历史参考）</summary>
              <p class="ws-help">以下为教师复核前的 AI 建议与依据，不作为当前最终成绩。</p>
              <StudentAIGradingResult
                :breakdown="submission.grading_breakdown"
                heading="原始 AI 评分详情"
                score-label="原始 AI 参考"
              />
            </details>
          </div>

          <aside class="submission-aside" aria-label="本题成绩汇总">
            <h2 class="ws-section-title">本题成绩</h2>
            <dl class="meta-list">
              <div class="meta-row">
                <dt>评分方式</dt>
                <dd>{{ gradingSourceLabel }}</dd>
              </div>
              <div class="meta-row">
                <dt>判题状态</dt>
                <dd>{{ badge.label }}</dd>
              </div>
              <div v-if="hasPublishedScore(submission) && submission.score != null" class="meta-row">
                <dt>本次得分</dt>
                <dd class="ws-mono score-cell">得分：{{ submission.score }}</dd>
              </div>
              <div v-if="submission.execution_time_ms != null" class="meta-row">
                <dt>执行时间</dt>
                <dd class="ws-mono">{{ submission.execution_time_ms }} ms</dd>
              </div>
              <div v-if="submission.created_at" class="meta-row">
                <dt>提交时间</dt>
                <dd class="ws-mono">{{ formatDateTime(submission.created_at) }}</dd>
              </div>
            </dl>

            <div class="aside-note">
              <h3>成绩说明</h3>
              <p>{{ scoreExplanation }}</p>
            </div>

            <div v-if="canAppeal || hasHistoricalAIGradingBreakdown(submission)" class="aside-appeal">
              <p v-if="appealSubmitted" class="ws-alert is-info">已提交成绩异议。</p>
              <button
                v-else-if="canAppeal"
                type="button"
                class="ws-btn appeal-trigger"
                @click="openAppealDialog"
              >
                申请成绩异议
              </button>
              <button
                type="button"
                class="ws-link"
                @click="navigateTo({ path: '/student/notifications', query: { tab: 'appeals', target_kind: 'submission', target_id: String(submission.id) } })"
              >
                {{ appealSubmitted ? '查看进度' : '查看本次异议记录' }}
              </button>
            </div>
          </aside>
        </div>
      </template>
    </div>

    <WsDialog
      :model-value="appealOpen"
      title="申请成绩异议"
      size="confirm"
      :busy="appealBusy"
      :close-on-backdrop="false"
      @update:model-value="closeAppealDialog"
    >
      <p class="dialog-intro">
        仅针对本次 AI 评分提交（提交 #{{ submission?.id }}）发起复核申请。请说明具体存在疑问的评分项及理由。
      </p>
      <div class="ws-field">
        <label for="submission-appeal-reason">异议说明（20–2000 字）</label>
        <textarea
          id="submission-appeal-reason"
          v-model="appealForm.reason"
          class="ws-textarea"
          rows="4"
          maxlength="2000"
          :disabled="appealBusy"
          :aria-invalid="Boolean(appealError)"
          placeholder="请客观描述与评分标准相关的代码逻辑与依据…"
        ></textarea>
        <p class="ws-help ws-mono">{{ appealTrimmedLength }} / 2000 字</p>
        <p v-if="appealError" class="ws-error" role="alert">{{ appealError }}</p>
      </div>
      <template #footer>
        <button type="button" class="ws-btn ws-btn-ghost" data-cancel :disabled="appealBusy" @click="closeAppealDialog">取消</button>
        <button
          type="button"
          class="ws-btn ws-btn-primary"
          :disabled="appealBusy || appealTrimmedLength < 20"
          @click="submitAppeal"
        >
          {{ appealBusy ? '正在提交…' : '提交异议' }}
        </button>
      </template>
    </WsDialog>
  </AppLayout>
</template>

<style scoped>
.submission-page {
  display: flex;
  flex-direction: column;
  gap: 18px;
  min-width: 0;
}

.head-copy {
  min-width: 0;
}

.sub-sep {
  color: var(--ws-border-strong);
}

.error-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.state-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.state-text {
  font-size: 14px;
}

.polling-hint {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  color: var(--ws-muted);
  font-size: 13px;
}

.poll-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--ws-primary);
  animation: poll-pulse 1.1s ease-in-out infinite;
}

@keyframes poll-pulse {
  0%, 100% { opacity: 0.35; }
  50% { opacity: 1; }
}

.submission-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 320px;
  gap: 36px;
  align-items: start;
  margin-top: 6px;
}

.submission-main {
  display: flex;
  flex-direction: column;
  gap: 24px;
  min-width: 0;
}

.sub-block {
  min-width: 0;
}

.sub-block + .sub-block {
  padding-top: 20px;
  border-top: 1px solid var(--ws-border);
}

.block-heading {
  margin: 0 0 8px;
  font-size: 15px;
  font-weight: 600;
  color: var(--ws-ink);
}

.block-muted {
  margin: 0;
  color: var(--ws-muted);
  font-size: 14px;
}

.block-copy {
  margin: 0;
  color: var(--ws-ink);
  font-size: 14px;
  line-height: 1.65;
}

.code-box {
  margin-top: 14px;
  border: 1px solid var(--ws-border);
  border-radius: var(--ws-radius);
  background: var(--ws-canvas);
  overflow: hidden;
}

.code-box-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 9px 14px;
  border-bottom: 1px solid var(--ws-border);
  background: var(--ws-sidebar);
  color: var(--ws-muted);
  font-size: 13px;
}

.copy-btn {
  font-size: 13px;
}

.code-box-body {
  overflow-x: auto;
  max-height: 460px;
  background: var(--ws-canvas);
}

.code-pre {
  margin: 0;
  padding: 12px 0;
  font-family: var(--ws-font-mono);
  font-size: 13px;
  line-height: 1.7;
  color: var(--ws-ink);
}

.code-line {
  display: flex;
  padding: 0 16px 0 0;
  white-space: pre;
}

.line-no {
  flex: none;
  width: 44px;
  padding-right: 14px;
  color: var(--ws-faint);
  text-align: right;
  user-select: none;
  font-variant-numeric: tabular-nums;
}

.line-text {
  min-width: 0;
}

.diagnostic-card {
  margin-top: 12px;
}

.diag-title {
  display: block;
  margin-bottom: 4px;
  font-size: 13px;
}

.diag-body {
  margin: 0;
  font-family: var(--ws-font-mono);
  font-size: 13px;
  line-height: 1.6;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  overflow-x: auto;
}

.submission-aside {
  min-width: 0;
  padding-left: 28px;
  border-left: 1px solid var(--ws-border);
}

.meta-list {
  margin: 14px 0 0;
  padding: 0;
}

.meta-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 0;
  border-bottom: 1px solid var(--ws-border);
  font-size: 14px;
}

.meta-row dt {
  color: var(--ws-muted);
  flex-shrink: 0;
}

.meta-row dd {
  margin: 0;
  color: var(--ws-ink);
  text-align: right;
  overflow-wrap: anywhere;
}

.score-cell {
  font-weight: 600;
}

.aside-note {
  margin-top: 22px;
}

.aside-note h3 {
  margin: 0 0 8px;
  font-size: 14px;
  font-weight: 600;
  color: var(--ws-ink);
}

.aside-note p {
  margin: 0;
  color: var(--ws-muted);
  font-size: 13px;
  line-height: 1.65;
}

.aside-appeal {
  display: grid;
  gap: 8px;
  justify-items: start;
  margin-top: 18px;
}

.appeal-trigger {
  width: 100%;
}

.dialog-intro {
  margin: 0 0 14px;
  color: var(--ws-muted);
  font-size: 13px;
  line-height: 1.6;
}

@media (max-width: 960px) {
  .submission-grid {
    grid-template-columns: minmax(0, 1fr);
    gap: 24px;
  }
  .submission-aside {
    padding-left: 0;
    padding-top: 20px;
    border-left: 0;
    border-top: 1px solid var(--ws-border);
  }
}
</style>
