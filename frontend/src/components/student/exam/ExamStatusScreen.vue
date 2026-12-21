<script setup>
import { computed } from 'vue'
import AppIcon from '../../ui/AppIcon.vue'
import { SUBMISSION_REASON_LABELS, formatBeijingDisplay, formatBeijingFull, formatBeijingTime } from './examFormat.js'

const props = defineProps({
  // 'superseded' | 'secondary-tab' | 'receipt-uncertain' | 'completed' | 'missed' | 'error'
  mode: { type: String, required: true },
  exam: { type: Object, default: null },
  submission: { type: Object, default: null },
  visibility: { type: Object, default: () => ({}) },
  scoreVisible: { type: Boolean, default: false },
  resultTitle: { type: String, default: '' },
  resultMessage: { type: String, default: '' },
  contextMeta: { type: String, default: '' },
  lastSyncedAt: { type: String, default: '' },
  pendingLabels: { type: Array, default: () => [] },
  localBackupUnavailable: { type: Boolean, default: false },
  expiredOffline: { type: Boolean, default: false },
  checkingReceipt: { type: Boolean, default: false },
  autoSubmitting: { type: Boolean, default: false },
  errorMessage: { type: String, default: '' },
})

const emit = defineEmits(['back', 'takeover', 'verify-receipt', 'manual-submit', 'retry'])

const serverNow = computed(() => props.exam?.server_now || null)
const lastSyncClock = computed(() => formatBeijingTime(props.lastSyncedAt, { seconds: true }) || '尚无同步记录')
const submissionReasonLabel = computed(() => (
  SUBMISSION_REASON_LABELS[props.submission?.submission_reason] || '主动交卷'
))

const scoreStatusLabel = computed(() => {
  if (props.scoreVisible) return `${props.submission.score} / ${props.exam?.max_score ?? '—'} 分`
  if (props.submission?.status === 'review_required') return '待教师复核（不会按 0 分计入）'
  if (props.submission?.status === 'grading') return '评分中'
  if (props.submission?.status === 'submitted') return '等待评分'
  return '暂未公开'
})

const reviewStatusLabel = computed(() => {
  if (props.visibility?.review_released) {
    return props.visibility?.questions ? '已发布' : '暂未开放逐题内容'
  }
  return '尚未发布'
})

const pendingSummary = computed(() => (
  props.pendingLabels.length ? props.pendingLabels.join('、') : '无'
))
</script>

<template>
  <section class="ex-status-page" :class="`is-${mode}`">
    <header v-if="exam" class="ex-status-head">
      <h1 class="ws-page-title">{{ exam.title }}</h1>
      <p v-if="contextMeta" class="ws-page-sub">{{ contextMeta }}</p>
    </header>
    <header v-else class="ex-status-head">
      <h1 class="ws-page-title">考试</h1>
    </header>

    <!-- S53: Another device took over -->
    <div v-if="mode === 'superseded'" class="ex-status-body integrity-banner" role="alert">
      <h2 class="ws-section-title">本设备已切换为只读</h2>
      <div class="ws-alert is-warning">
        <strong>本设备已失去答题写入权限。</strong>
        这场考试已在另一台设备接管。请在新设备继续作答，本页已停止自动保存、监考记录上报与自动交卷，不会再保存或提交答案。
      </div>
      <dl class="ex-kv">
        <div>
          <dt>答题状态</dt>
          <dd>已在其他设备继续</dd>
        </div>
        <div>
          <dt>上次成功同步</dt>
          <dd class="ws-mono">{{ lastSyncClock }}</dd>
        </div>
      </dl>
      <footer class="ex-status-foot">
        <button type="button" class="ws-link" @click="emit('back')">返回考试中心</button>
        <button type="button" class="ws-btn" @click="emit('takeover')">在本设备重新验证</button>
      </footer>
    </div>

    <!-- S35b: Same-browser secondary tab -->
    <div v-else-if="mode === 'secondary-tab'" class="ex-status-body tab-warning" role="alert">
      <h2 class="ws-section-title">此页面已切换为只读</h2>
      <div class="ws-alert is-warning">
        检测到同一场考试已在当前浏览器的另一个标签页打开。请回到原标签页继续作答，避免答案互相覆盖；本页已停止自动保存与交卷。
      </div>
      <dl class="ex-kv">
        <div>
          <dt>当前原因</dt>
          <dd>同浏览器多标签页打开</dd>
        </div>
        <div>
          <dt>上次成功同步</dt>
          <dd class="ws-mono">{{ lastSyncClock }}</dd>
        </div>
      </dl>
      <footer class="ex-status-foot">
        <button type="button" class="ws-link" @click="emit('back')">返回考试中心</button>
        <button type="button" class="ws-btn" @click="emit('retry')">重新检查状态</button>
      </footer>
    </div>

    <!-- S35a: Expired offline / submit timeout awaiting receipt -->
    <div v-else-if="mode === 'receipt-uncertain'" class="ex-status-body" role="status" aria-live="polite">
      <h2 class="ws-section-title">
        {{ expiredOffline ? '答题时间已到，正在核对交卷结果' : '未收到交卷回执，正在核对结果' }}
      </h2>
      <div class="ws-alert" :class="localBackupUnavailable ? 'is-danger' : 'is-warning'">
        <template v-if="localBackupUnavailable">
          网络中断时无法确认服务器状态。答题区已锁定，且本机无法备份未同步的答案，请勿关闭页面并尽快联网核对服务器状态。
        </template>
        <template v-else>
          网络中断时没有收到交卷回执。答题区已锁定，答案草稿已保留在本机，系统不会依据本地时间自动交卷；请保留本页，联网后先核对服务器状态。
        </template>
      </div>
      <dl class="ex-kv">
        <div>
          <dt>最近一次成功同步</dt>
          <dd class="ws-mono">{{ lastSyncClock }}</dd>
        </div>
        <div>
          <dt>待确认草稿</dt>
          <dd>{{ pendingSummary }}</dd>
        </div>
        <div>
          <dt>本机备份</dt>
          <dd :class="{ 'is-danger-text': localBackupUnavailable }">
            {{ localBackupUnavailable ? '本机无法备份' : pendingLabels.length ? '仅本地暂存' : '无待同步草稿' }}
          </dd>
        </div>
        <div>
          <dt>交卷状态</dt>
          <dd class="is-warn-text">未确认</dd>
        </div>
      </dl>
      <footer class="ex-status-foot">
        <span class="ws-muted ex-foot-hint">如已交卷，将直接显示服务器记录。</span>
        <div class="ex-foot-actions">
          <button
            type="button"
            class="ws-btn"
            :disabled="autoSubmitting || checkingReceipt"
            @click="emit('manual-submit')"
          >
            {{ autoSubmitting ? '正在交卷…' : '立即尝试交卷' }}
          </button>
          <button
            type="button"
            class="ws-btn ws-btn-primary"
            :disabled="checkingReceipt || autoSubmitting"
            data-testid="verify-receipt"
            @click="emit('verify-receipt')"
          >
            {{ checkingReceipt ? '正在查询…' : '重新查询交卷状态' }}
          </button>
        </div>
      </footer>
    </div>

    <!-- S33: Post-submit, unpublished or waiting grading/review -->
    <div v-else-if="mode === 'completed'" class="ex-status-body result-panel">
      <h2 class="ws-section-title">{{ resultTitle }}</h2>
      <div
        class="ws-alert"
        :class="submission?.status === 'review_required' ? 'is-warning' : ''"
      >
        <span class="ex-alert-inline">
          <AppIcon
            :name="submission?.status === 'review_required' ? 'warning' : 'check'"
            :size="16"
            aria-hidden="true"
          />
          <span>
            <template v-if="submission?.status !== 'review_required'">服务器已收到本次答卷，无需重复提交。</template>
            {{ resultMessage }}
          </span>
        </span>
      </div>
      <dl class="ex-kv">
        <div>
          <dt>交卷时间</dt>
          <dd class="ws-mono" :title="formatBeijingFull(submission?.submitted_at, { seconds: true })">
            {{ formatBeijingDisplay(submission?.submitted_at, { serverNow, seconds: true }) }}
          </dd>
        </div>
        <div>
          <dt>交卷方式</dt>
          <dd>{{ submissionReasonLabel }}</dd>
        </div>
        <div>
          <dt>考试成绩</dt>
          <dd :class="{ 'ws-mono ex-score-val': scoreVisible, 'is-warn-text': submission?.status === 'review_required' }">
            {{ scoreStatusLabel }}
          </dd>
        </div>
        <div>
          <dt>题目讲评</dt>
          <dd>{{ reviewStatusLabel }}</dd>
        </div>
      </dl>
      <footer class="ex-status-foot">
        <span class="ws-muted ex-foot-hint">请留意教师的成绩发布通知。</span>
        <button type="button" class="ws-btn ws-btn-primary" @click="emit('back')">返回考试中心</button>
      </footer>
    </div>

    <!-- Missed exam -->
    <div v-else-if="mode === 'missed'" class="ex-status-body start-panel missed">
      <h2 class="ws-section-title">已错过最晚进入时间</h2>
      <div class="ws-alert is-danger">
        你尚未开始本场考试，系统已将状态标记为缺考。如有特殊情况，请联系任课教师。
      </div>
      <footer class="ex-status-foot">
        <span class="ws-muted ex-foot-hint">开放窗口与状态以服务器时间为准。</span>
        <button type="button" class="ws-btn ws-btn-primary" @click="emit('back')">返回考试中心</button>
      </footer>
    </div>

    <!-- Load error / forbidden -->
    <div v-else class="ex-status-body" role="alert">
      <h2 class="ws-section-title">无法加载考试信息</h2>
      <div class="ws-alert is-danger">
        {{ errorMessage || '考试信息加载失败，请检查网络或权限后重试。' }}
      </div>
      <footer class="ex-status-foot">
        <button type="button" class="ws-link" @click="emit('back')">返回考试中心</button>
        <button type="button" class="ws-btn ws-btn-primary" @click="emit('retry')">重新加载</button>
      </footer>
    </div>
  </section>
</template>

<style scoped>
.ex-status-page {
  width: min(860px, 100%);
  margin: 0 auto;
}

.ex-status-head {
  padding-bottom: 18px;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
}

.ex-status-body {
  padding-top: 26px;
  display: grid;
  gap: 20px;
}

.ex-alert-inline {
  display: inline-flex;
  align-items: flex-start;
  gap: 8px;
}

.ex-alert-inline :deep(svg) {
  flex-shrink: 0;
  margin-top: 2px;
}

.ex-kv {
  margin: 0;
}

.ex-kv > div {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  gap: 20px;
  min-height: 52px;
  padding: 14px 0;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
  font-size: 14px;
}

.ex-kv dt {
  color: var(--ws-ink, #222a29);
  font-weight: 500;
  flex-shrink: 0;
}

.ex-kv dd {
  margin: 0;
  color: var(--ws-muted, #596862);
  text-align: right;
  word-break: break-word;
}

.ex-score-val {
  color: var(--ws-ink, #222a29);
  font-size: 16px;
  font-weight: 700;
}

.is-warn-text {
  color: var(--ws-warning, #9a5a16);
  font-weight: 500;
}

.is-danger-text {
  color: var(--ws-danger, #a23e33);
  font-weight: 500;
}

.ex-status-foot {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  padding-top: 8px;
}

.ex-foot-hint {
  font-size: 13px;
}

.ex-foot-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}
</style>
