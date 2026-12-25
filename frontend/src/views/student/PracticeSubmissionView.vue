<script setup>
// 学生练习提交反馈页（S40 / S46）：代码 + 评测反馈 + 右侧摘要栏 + 成绩异议抽屉。
// 六态：加载 / 空数据（提交不存在）/ 失败 / 排队 / 额度耗尽 / 权限不足。
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import DashboardAsyncState from '../../components/dashboard/DashboardAsyncState.vue'
import CodeBlock from '../../components/common/CodeBlock.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import WsDrawer from '../../components/workspace/WsDrawer.vue'
import WsSelect from '../../components/workspace/WsSelect.vue'
import PracticeSubmissionFeedback from '../../components/practice/PracticeSubmissionFeedback.vue'
import PracticeNotice from '../../components/practice/PracticeNotice.vue'
import { usePracticeLoad } from '../../components/practice/usePracticeLoad.js'
import {
  computeClockOffsetMs, formatDurationSeconds, gradingModeMeta, gradingStatusMeta,
  isActiveStatus, practiceErrorMessage, scoreText, submissionElapsedSeconds,
} from '../../components/practice/practiceHelpers.js'
import { extractApiQuotaResetAt, practiceReturnLocation } from '../../components/practice/practiceNavigation.js'
import { practiceAPI } from '../../api/practice.js'
import { appealsAPI } from '../../api/appeals.js'
import { useAppStore } from '../../stores/app.js'
import { useAuthStore } from '../../stores/auth.js'
import { formatDateTime } from '../../utils/format.js'

const route = useRoute()
const router = useRouter()
const app = useAppStore()
const auth = useAuthStore()

const submission = ref(null)
const quotaResetAt = ref(null)
const appealDrawerOpen = ref(false)
const appealReason = ref('')
const appealError = ref('')
const appealBusy = ref(false)
const appealTargetKind = ref('practice_submission')

const APPEAL_KIND_OPTIONS = [
  { value: 'practice_submission', label: '练习提交' },
  { value: 'submission', label: '作业提交' },
  { value: 'exam_answer', label: '考试编程题' },
  { value: 'lab_submission', label: '实验提交' },
]

const APPEAL_STATUS_TEXT = {
  pending: '待处理',
  regrading: '重评中',
  adjusted: '已调整',
  upheld: '维持原分',
  rejected: '已驳回',
  withdrawn: '已撤回',
}

let pollTimer = null
let pollCount = 0
let pollFailureCount = 0
let alive = true
let elapsedTimer = null
const POLL_MS = 3000
const POLL_MAX_BACKOFF_MS = 15000
const MAX_POLLS = 200
const pollError = ref('')
const pollingPaused = ref(false)
const refreshing = ref(false)
const nowTick = ref(Date.now())
const clockOffsetMs = ref(0)

const { loading, error, notFound: missing, forbidden, quotaExhausted, load, invalidate } = usePracticeLoad(async ({ isCurrent }) => {
  const res = await practiceAPI.getSubmission(route.params.id)
  if (!isCurrent()) return res
  stopPolling()
  pollFailureCount = 0
  pollError.value = ''
  submission.value = res.data
  const localNow = Date.now()
  clockOffsetMs.value = computeClockOffsetMs(res.data?.server_time, localNow)
  nowTick.value = localNow
  quotaResetAt.value = extractApiQuotaResetAt(res.data?.meta, res.data)
  if (isActiveStatus(res.data?.grading_status)) {
    if (pollCount < MAX_POLLS) {
      pollingPaused.value = false
      pollCount += 1
      schedule()
    } else {
      pollingPaused.value = true
      pollError.value = '判题等待时间较长，自动刷新已暂停。请点击「立即刷新」查看最新状态。'
    }
  } else {
    pollingPaused.value = false
  }
  return res
}, { fallbackMessage: '提交详情加载失败，请稍后重试' })

const problemId = computed(() => submission.value?.problem?.id)
const active = computed(() => isActiveStatus(submission.value?.grading_status))
const failed = computed(() => submission.value?.grading_status === 'failed')
const quota = computed(() => submission.value?.grading_status === 'quota_exhausted')
const status = computed(() => gradingStatusMeta(submission.value?.grading_status))
const mode = computed(() => gradingModeMeta(submission.value?.grading_mode))
const railElapsedSeconds = computed(() => (
  active.value ? submissionElapsedSeconds(submission.value, nowTick.value, clockOffsetMs.value) : null
))
const railElapsedLabel = computed(() => (
  railElapsedSeconds.value !== null ? formatDurationSeconds(railElapsedSeconds.value) : ''
))
const failureReason = computed(() => String(submission.value?.failure_reason || submission.value?.last_error || '').trim())

const scoreVisible = computed(() => {
  if (!submission.value || active.value || failed.value || quota.value) return false
  return submission.value.score !== null && submission.value.score !== undefined
})

const canOpenAppealDrawer = computed(() => Boolean(
  submission.value
  && !active.value
  && !failed.value
  && !quota.value
  && submission.value.grading_mode === 'ai'
  && submission.value.can_appeal === true
  && (!submission.value.appeal || submission.value.appeal.status === 'withdrawn'),
))

const trimmedReasonLength = computed(() => appealReason.value.trim().length)
const backLabel = computed(() => (
  route.query.from === 'catalog' ? '练习题库' : '我的练习记录'
))

function statusToneClass() {
  const tone = status.value.tone
  if (tone === 'success') return 'is-primary'
  if (tone === 'warning') return 'is-warning'
  if (tone === 'danger') return 'is-danger'
  if (tone === 'info') return 'is-info'
  return ''
}

function schedule(delayMs = POLL_MS) {
  stopPolling()
  if (!alive) return
  pollTimer = window.setTimeout(async () => {
    pollTimer = null
    if (!alive) return
    let hadTransientError = false
    await load({
      silent: true,
      preserveOnError: Boolean(submission.value),
      onError: (_err, msg) => {
        if (!alive || !submission.value) return
        if (forbidden.value || missing.value || quotaExhausted.value) return
        hadTransientError = true
        pollFailureCount += 1
        pollError.value = `${msg || '状态刷新暂时失败'}，正在自动重试…`
      },
    })
    if (hadTransientError && alive && isActiveStatus(submission.value?.grading_status) && pollCount < MAX_POLLS) {
      pollCount += 1
      const backoff = Math.min(POLL_MS * (2 ** Math.min(pollFailureCount, 3)), POLL_MAX_BACKOFF_MS)
      schedule(backoff)
    }
  }, delayMs)
}

function stopPolling() {
  if (pollTimer) {
    window.clearTimeout(pollTimer)
    pollTimer = null
  }
}

function stopElapsedTimer() {
  if (elapsedTimer !== null) {
    window.clearInterval(elapsedTimer)
    elapsedTimer = null
  }
}

watch(active, (isActive) => {
  stopElapsedTimer()
  if (isActive) {
    nowTick.value = Date.now()
    elapsedTimer = window.setInterval(() => {
      nowTick.value = Date.now()
    }, 1000)
  }
}, { immediate: true })

async function refresh() {
  if (refreshing.value) return
  refreshing.value = true
  pollingPaused.value = false
  pollCount = 0
  pollFailureCount = 0
  pollError.value = ''
  try {
    await load()
  } finally {
    if (alive) refreshing.value = false
  }
}

function openAppealDrawer() {
  if (!canOpenAppealDrawer.value) return
  appealTargetKind.value = 'practice_submission'
  appealError.value = ''
  appealDrawerOpen.value = true
}

function closeAppealDrawer() {
  if (appealBusy.value) return
  appealDrawerOpen.value = false
  appealError.value = ''
}

async function submitAppeal() {
  if (appealBusy.value || !submission.value) return
  const text = appealReason.value.trim()
  if (text.length < 20 || text.length > 2000) {
    appealError.value = '异议说明需 20–2000 字，请写明希望核对的评分项和依据。'
    return
  }
  const targetId = submission.value.id
  appealBusy.value = true
  appealError.value = ''
  try {
    // Strictly pass submission.id (never problem.id) as target_id.
    await appealsAPI.create({
      target_kind: 'practice_submission',
      target_id: targetId,
      reason: text,
    })
    if (!alive || submission.value?.id !== targetId) return
    appealReason.value = ''
    appealDrawerOpen.value = false
    app.showToast('已提交成绩异议，处理进度可在「我的成绩异议」中查看', 'success')
    refresh()
  } catch (e) {
    if (!alive || submission.value?.id !== targetId) return
    appealError.value = practiceErrorMessage(e, '异议提交失败，请稍后重试')
  } finally {
    if (alive) appealBusy.value = false
  }
}

function retryProblem() {
  if (!problemId.value) return
  router.push({
    path: `/student/practice/problems/${problemId.value}`,
    query: { ...route.query, from: route.query.from || 'records' },
  })
}

watch(() => route.params.id, () => {
  stopPolling()
  pollCount = 0
  pollFailureCount = 0
  pollError.value = ''
  submission.value = null
  quotaResetAt.value = null
  appealDrawerOpen.value = false
  appealReason.value = ''
  appealError.value = ''
  load()
}, { immediate: true })

watch(() => [auth.user?.id ?? null, auth.role], ([nextId, nextRole], [prevId, prevRole]) => {
  if (nextId !== prevId || nextRole !== prevRole) {
    stopPolling()
    invalidate()
    pollCount = 0
    pollFailureCount = 0
    pollError.value = ''
    submission.value = null
    appealDrawerOpen.value = false
    appealReason.value = ''
    appealError.value = ''
    if (nextId != null) load()
  }
})

onBeforeUnmount(() => {
  alive = false
  stopPolling()
  stopElapsedTimer()
})
</script>

<template>
  <AppLayout content-mode="list">
    <section class="ws-page practice-submission">
      <header class="ws-page-head sub-head">
        <div class="sub-head-main">
          <h1 class="ws-page-title">{{ submission?.problem?.title || '练习提交' }}</h1>
          <nav class="ws-page-sub" aria-label="面包屑">
            <button
              type="button"
              class="ws-link"
              @click="router.push(practiceReturnLocation(route.query, 'records'))"
            >
              <AppIcon name="back" :size="14" aria-hidden="true" />
              {{ backLabel }}
            </button>
            <span v-if="submission" class="ws-mono">练习提交 #{{ submission.id }}</span>
          </nav>
        </div>
        <div v-if="problemId || active" class="ws-page-actions">
          <button
            v-if="active"
            type="button"
            class="ws-btn"
            :disabled="refreshing"
            @click="refresh"
          >
            {{ refreshing ? '刷新中…' : '刷新状态' }}
          </button>
          <button v-if="problemId" type="button" class="ws-btn ws-btn-primary" @click="retryProblem">
            再做一次
          </button>
        </div>
      </header>

      <PracticeNotice v-if="forbidden" tone="danger" title="权限不足" assertive>
        只能查看自己的练习提交，其他同学的提交与源码不可见。
      </PracticeNotice>

      <PracticeNotice v-else-if="quotaExhausted" tone="warning" title="今日额度已用完" assertive>
        今日提交额度或 AI 预算已用尽<template v-if="quotaResetAt">，下次重置时间 {{ formatDateTime(quotaResetAt) }}</template>；你仍可查看本次历史提交。
      </PracticeNotice>

      <PracticeNotice v-if="pollError && submission" tone="warning" title="自动刷新暂时受阻">
        {{ pollError }}
        <button type="button" class="ws-link" style="margin-left:8px" @click="refresh">立即刷新</button>
      </PracticeNotice>

      <DashboardAsyncState
        :loading="loading"
        :error="Boolean(error) && !forbidden && !missing"
        :empty="missing"
        empty-title="提交记录不存在"
        empty-body="该提交可能已被删除，返回「我的记录」查看其它记录。"
        @retry="refresh"
      >
        <div v-if="submission" class="sub-layout">
          <div class="sub-main">
            <section class="sub-section" aria-label="提交代码">
              <h2 class="ws-section-title">提交代码</h2>
              <div class="sub-code">
                <CodeBlock :code="submission.code || ''" language="python" filename="" />
              </div>
            </section>

            <section class="sub-section" aria-label="评测反馈">
              <h2 class="ws-section-title">评测反馈</h2>
              <PracticeSubmissionFeedback
                :submission="submission"
                heading-tag="h2"
                hide-header
                hide-score
                :show-code-tab="false"
                :polling-paused="pollingPaused"
                :refreshing="refreshing"
                :show-refresh="true"
                @changed="refresh"
                @refresh="refresh"
              />
            </section>
          </div>

          <aside class="sub-rail" aria-label="提交摘要">
            <h2 class="ws-section-title rail-title">
              {{ submission.attempt_number ? `第 ${submission.attempt_number} 次提交` : `提交 #${submission.id}` }}
            </h2>

            <p v-if="scoreVisible" class="score-value ws-mono">{{ scoreText(submission) }}</p>
            <p v-else-if="active" class="score-pending">判题完成后给出分数</p>
            <p v-else class="score-pending">本次暂不计分</p>

            <dl class="rail-meta">
              <div class="rail-row">
                <dt>判题方式</dt>
                <dd>{{ submission.grading_mode === 'ai' ? 'AI 综合' : mode.label }}</dd>
              </div>
              <div v-if="submission.grading_version_id != null" class="rail-row">
                <dt>评分版本</dt>
                <dd class="ws-mono">
                  #{{ submission.grading_version_id }}
                  <span v-if="submission.grading_version_stale" class="rail-tag">已更新</span>
                </dd>
              </div>
              <div class="rail-row">
                <dt>评分状态</dt>
                <dd :class="statusToneClass()">{{ status.label }}</dd>
              </div>
              <div v-if="active && railElapsedLabel" class="rail-row">
                <dt>{{ submission.grading_status === 'running' ? '已判题时长' : '已等待时长' }}</dt>
                <dd class="ws-mono">{{ railElapsedLabel }}</dd>
              </div>
              <div v-if="(failed || submission.grading_status === 'review_required') && failureReason" class="rail-row">
                <dt>状态说明</dt>
                <dd>{{ failureReason }}</dd>
              </div>
              <div v-if="submission.created_at" class="rail-row">
                <dt>提交时间</dt>
                <dd class="ws-mono">{{ formatDateTime(submission.created_at) }}</dd>
              </div>
              <div class="rail-row">
                <dt>可见范围</dt>
                <dd>仅本人可见</dd>
              </div>
              <div v-if="submission.appeal" class="rail-row">
                <dt>异议状态</dt>
                <dd>{{ APPEAL_STATUS_TEXT[submission.appeal.status] || submission.appeal.status }}</dd>
              </div>
            </dl>

            <div v-if="canOpenAppealDrawer" class="rail-action">
              <button
                type="button"
                class="ws-link appeal-drawer-trigger"
                @click="openAppealDrawer"
              >
                对本次成绩提出异议
                <AppIcon name="chevron-right" :size="15" aria-hidden="true" />
              </button>
            </div>
            <div v-else-if="submission.appeal" class="rail-action">
              <RouterLink to="/student/notifications?tab=appeals" class="ws-link">
                查看我的成绩异议
                <AppIcon name="chevron-right" :size="15" aria-hidden="true" />
              </RouterLink>
            </div>

            <div class="rail-note">
              <h3>练习成绩</h3>
              <p>练习提交只影响自主练习记录，不计入课程总评。</p>
            </div>
          </aside>
        </div>
      </DashboardAsyncState>
    </section>

    <WsDrawer
      :model-value="appealDrawerOpen"
      title="申请成绩异议"
      :width="500"
      :busy="appealBusy"
      :close-on-backdrop="trimmedReasonLength === 0"
      @update:model-value="val => { if (!val) closeAppealDrawer() }"
    >
      <form id="practice-appeal-drawer-form" class="drawer-form" novalidate @submit.prevent="submitAppeal">
        <div class="ws-field">
          <label for="appeal-kind-select">成绩类型</label>
          <WsSelect
            id="appeal-kind-select"
            v-model="appealTargetKind"
            :options="APPEAL_KIND_OPTIONS"
            disabled
            aria-label="成绩类型"
          />
        </div>

        <div class="ws-field">
          <label for="appeal-target-id">成绩记录 ID</label>
          <input
            id="appeal-target-id"
            class="ws-input ws-mono"
            type="text"
            :value="submission?.id ?? ''"
            readonly
            aria-readonly="true"
          />
          <p class="ws-help">已从提交记录带入，请核对下方题目。</p>
        </div>

        <div v-if="submission" class="drawer-target-card">
          <div class="drawer-target-copy">
            <strong>{{ submission.problem?.title || `练习提交 #${submission.id}` }}</strong>
            <span v-if="submission.created_at" class="ws-mono">{{ formatDateTime(submission.created_at) }}</span>
          </div>
          <span v-if="scoreVisible" class="drawer-target-score ws-mono">{{ submission.score }} 分</span>
        </div>

        <div class="ws-field">
          <label for="appeal-reason-input">异议说明 <span class="required-mark" aria-hidden="true">*</span></label>
          <textarea
            id="appeal-reason-input"
            v-model="appealReason"
            class="ws-textarea"
            rows="5"
            data-autofocus
            :disabled="appealBusy"
            :aria-invalid="Boolean(appealError) || trimmedReasonLength > 2000 || undefined"
            placeholder="请写明希望核对的评分项与依据（20–2000 字）"
          ></textarea>
          <p class="ws-help" :class="{ 'ws-error': trimmedReasonLength > 2000 }">
            20–2000 字。请写明希望核对的评分项和依据（已输入 {{ trimmedReasonLength }} / 2000）。
          </p>
        </div>

        <p v-if="appealError" class="ws-alert is-danger" role="alert">{{ appealError }}</p>

        <div class="ws-alert is-warning">
          只有实际参与计分的 AI 评分结果可在公布后 7 天内申请。
        </div>
      </form>

      <template #footer>
        <button type="button" class="ws-btn" :disabled="appealBusy" @click="closeAppealDrawer">取消</button>
        <button
          type="submit"
          form="practice-appeal-drawer-form"
          class="ws-btn ws-btn-primary"
          :disabled="appealBusy"
        >
          {{ appealBusy ? '提交中…' : '提交异议' }}
        </button>
      </template>
    </WsDrawer>
  </AppLayout>
</template>

<style scoped>
.practice-submission {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.practice-submission :deep(.practice-notice) {
  border: 0;
  border-left: 3px solid var(--ws-border-strong);
  border-radius: var(--ws-radius);
  padding: 12px 16px;
  background: var(--ws-surface-subtle);
}

.practice-submission :deep(.practice-notice.is-warning) {
  border-left-color: #b67b25;
  background: var(--ws-warning-bg);
}

.practice-submission :deep(.practice-notice.is-danger) {
  border-left-color: var(--ws-danger);
  background: var(--ws-danger-bg);
}

.sub-head {
  margin-bottom: 0;
  align-items: center;
}

.sub-head-main {
  min-width: 0;
}

.sub-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 310px;
  gap: 36px;
  align-items: start;
}

.sub-main {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 28px;
}

.sub-section {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
}

.sub-code :deep(.code-block) {
  margin: 0;
  border-left: 1px solid var(--ws-border);
  border-radius: var(--ws-radius);
  box-shadow: none;
}

.sub-code :deep(.cb-gutter) {
  border-right: 0;
  background: var(--ws-surface-subtle);
}

.sub-code :deep(.cb-code) {
  background: var(--ws-canvas);
}

.sub-rail {
  min-width: 0;
  padding-left: 28px;
  border-left: 1px solid var(--ws-border);
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.rail-title {
  font-size: 20px;
}

.score-value {
  margin: 0;
  font-size: 28px;
  font-weight: 700;
  line-height: 1.15;
  color: var(--ws-ink);
}

.score-pending {
  margin: 0;
  color: var(--ws-muted);
  font-size: 14px;
}

.rail-meta {
  margin: 4px 0 0;
  border-top: 1px solid var(--ws-border);
}

.rail-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  min-height: 44px;
  padding: 10px 0;
  border-bottom: 1px solid var(--ws-border);
  font-size: 13px;
}

.rail-row dt {
  color: var(--ws-ink);
  font-weight: 500;
  flex-shrink: 0;
}

.rail-row dd {
  margin: 0;
  color: var(--ws-muted);
  text-align: right;
  overflow-wrap: anywhere;
}

.rail-row dd.is-primary { color: var(--ws-primary); font-weight: 500; }
.rail-row dd.is-warning { color: var(--ws-warning); font-weight: 500; }
.rail-row dd.is-danger { color: var(--ws-danger); font-weight: 500; }
.rail-row dd.is-info { color: var(--ws-info); font-weight: 500; }

.rail-tag {
  margin-left: 6px;
  color: var(--ws-warning);
  font-family: var(--ws-font-body);
  font-size: 12px;
}

.rail-action {
  padding: 6px 0 12px;
  border-bottom: 1px solid var(--ws-border);
  font-size: 13px;
}

.rail-note h3 {
  margin: 0 0 6px;
  font-size: 14px;
  font-weight: 600;
  color: var(--ws-ink);
}

.rail-note p {
  margin: 0;
  color: var(--ws-muted);
  font-size: 13px;
  line-height: 1.6;
}

.drawer-form {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.required-mark {
  color: var(--ws-danger);
}

.drawer-target-card {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  padding: 14px 0;
  border-top: 1px solid var(--ws-border);
  border-bottom: 1px solid var(--ws-border);
}

.drawer-target-copy {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.drawer-target-copy strong {
  color: var(--ws-ink);
  font-size: 14px;
  font-weight: 600;
  overflow-wrap: anywhere;
}

.drawer-target-copy span {
  color: var(--ws-muted);
  font-size: 12px;
}

.drawer-target-score {
  flex: none;
  color: var(--ws-ink);
  font-size: 14px;
  font-weight: 600;
}

@media (max-width: 1024px) {
  .sub-layout {
    grid-template-columns: minmax(0, 1fr);
    gap: 24px;
  }
  .sub-rail {
    padding-left: 0;
    padding-top: 20px;
    border-left: 0;
    border-top: 1px solid var(--ws-border);
  }
}
</style>
