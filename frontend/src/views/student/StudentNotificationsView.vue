<script setup>
// 学生通知中心（S44）与我的成绩异议（S45）：
// 标记已读失败时回滚红点与项状态，并通过 emitStudentUnreadCount 同步顶栏徽标。
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import DashboardAsyncState from '../../components/dashboard/DashboardAsyncState.vue'
import WsDialog from '../../components/workspace/WsDialog.vue'
import WsDrawer from '../../components/workspace/WsDrawer.vue'
import WsSelect from '../../components/workspace/WsSelect.vue'
import { emitStudentUnreadCount } from '../../components/student/layout/studentNavigation.js'
import { isSafeStudentRoute } from '../../components/practice/practiceNavigation.js'
import { useNotificationCenter } from '../../composables/useNotificationCenter.js'
import { appealsAPI } from '../../api/appeals.js'
import { useAppStore } from '../../stores/app.js'
import { useAuthStore } from '../../stores/auth.js'
import { formatDateTime, parseApiDateTime } from '../../utils/format.js'

const route = useRoute()
const router = useRouter()
const app = useAppStore()
const auth = useAuthStore()

const {
  items, unreadCount, unreadOnly, loading, failed, marking, load, markRead, markAllRead,
} = useNotificationCenter()

const tab = ref(route.query?.tab === 'appeals' ? 'appeals' : 'notifications')
const appeals = ref([])
const appealsLoading = ref(false)
const appealsFailed = ref(false)
const expandedAppeals = ref({})

const replyTarget = ref(null)
const replyText = ref('')
const replyBusy = ref(false)

const withdrawTarget = ref(null)
const withdrawBusy = ref(false)

const applyDrawerOpen = ref(false)
const applying = ref(false)
const applyError = ref('')
const applyForm = reactive({ target_kind: 'submission', target_id: '', reason: '' })

let appealsSeq = 0
let loadedOnce = false

const appealStatusMeta = {
  pending: { label: '待处理', tone: 'warning' },
  regrading: { label: '重评中', tone: 'info' },
  adjusted: { label: '已调整', tone: 'primary' },
  upheld: { label: '维持原分', tone: 'neutral' },
  rejected: { label: '已驳回', tone: 'danger' },
  withdrawn: { label: '已撤回', tone: 'neutral' },
}

// Never include overall course final grade in appealable targets.
const appealKindOptions = [
  { value: 'submission', label: '作业提交' },
  { value: 'exam_answer', label: '考试编程题' },
  { value: 'lab_submission', label: '实验提交' },
  { value: 'practice_submission', label: '练习提交' },
]

const appealKindLabels = {
  submission: '作业提交',
  exam_answer: '考试编程题',
  lab_submission: '实验提交',
  practice_submission: '练习提交',
}

const appealTarget = computed(() => {
  const { target_kind: kind, target_id: id } = route.query
  if (typeof kind !== 'string' || !Object.hasOwn(appealKindLabels, kind) ||
      typeof id !== 'string' || !/^[1-9]\d*$/.test(id)) return null
  return { kind, id }
})

const visibleAppeals = computed(() => {
  const target = appealTarget.value
  if (!target) return appeals.value
  return appeals.value.filter(row => row.target_kind === target.kind && String(row.target_id) === target.id)
})

function showAllAppeals() {
  const query = { ...route.query }
  delete query.target_kind
  delete query.target_id
  return router.replace({ path: route.path, query })
}

const typeLabels = {
  grading: '评分',
  appeal: '成绩异议',
  work: '待办',
  announcement: '公告',
}

// Filter out expired announcements/notifications strictly per backend validity timestamps.
const visibleItems = computed(() => {
  const now = Date.now()
  return items.value.filter((item) => {
    const expiry = item?.expires_at ?? item?.valid_until
    if (!expiry) return true
    const parsed = parseApiDateTime(expiry).getTime()
    return Number.isNaN(parsed) || parsed > now
  })
})

const applyReasonLength = computed(() => applyForm.reason.trim().length)

function appealKindLabel(kind) {
  return appealKindLabels[kind] || kind
}

function statusInfo(status) {
  return appealStatusMeta[status] || { label: status || '处理中', tone: 'neutral' }
}

function canWithdraw(appeal) {
  if (!appeal) return false
  if (typeof appeal.can_withdraw === 'boolean') return appeal.can_withdraw
  return appeal.status === 'pending' || appeal.status === 'regrading'
}

function canReply(appeal) {
  if (!appeal) return false
  if (typeof appeal.can_reply === 'boolean') return appeal.can_reply
  return canWithdraw(appeal)
}

function isExpanded(id) {
  return Boolean(expandedAppeals.value[id])
}

function toggleExpanded(id) {
  expandedAppeals.value = { ...expandedAppeals.value, [id]: !expandedAppeals.value[id] }
}

function notificationMeta(item) {
  const parts = []
  if (item.author_name) parts.push(item.author_name)
  else if (item.course_title) parts.push(item.course_title)
  else if (item.type && typeLabels[item.type]) parts.push(typeLabels[item.type])
  if (item.created_at) parts.push(formatDateTime(item.created_at))
  return parts.join(' / ')
}

function routeActionLabel(item) {
  if (item.type === 'grading') return '查看批改'
  if (item.type === 'appeal') return '查看详情'
  return '查看详情'
}

async function handleMarkRead(item) {
  if (marking.value || item.is_read) return true
  const prevUnread = unreadCount.value
  const prevRead = item.is_read
  const prevSnapshot = items.value.map(row => ({ ...row }))
  await markRead(item)
  if (!item.is_read) {
    // Roll back item state, unread count, and topbar unread badge on failure.
    item.is_read = prevRead
    unreadCount.value = prevUnread
    items.value = prevSnapshot
    emitStudentUnreadCount(prevUnread)
    return false
  }
  emitStudentUnreadCount(unreadCount.value)
  return true
}

async function handleMarkAllRead() {
  if (marking.value || loading.value || failed.value || unreadCount.value === 0) return
  const prevUnread = unreadCount.value
  const prevSnapshot = items.value.map(row => ({ ...row }))
  await markAllRead()
  if (unreadCount.value !== 0) {
    items.value = prevSnapshot
    unreadCount.value = prevUnread
    emitStudentUnreadCount(prevUnread)
    return
  }
  emitStudentUnreadCount(0)
}

async function openItem(item) {
  if (marking.value) return
  if (!item.is_read) {
    const ok = await handleMarkRead(item)
    if (!ok) return
  }
  if (item.route && isSafeStudentRoute(item.route)) {
    router.push(item.route)
  }
}

function setUnreadFilter(next) {
  if (marking.value || unreadOnly.value === next) return
  unreadOnly.value = next
  load()
}

async function loadAppeals() {
  const req = ++appealsSeq
  appealsLoading.value = true
  appealsFailed.value = false
  try {
    const res = await appealsAPI.mine()
    if (req !== appealsSeq) return
    appeals.value = res.data?.items || []
  } catch {
    if (req === appealsSeq) appealsFailed.value = true
  } finally {
    if (req === appealsSeq) appealsLoading.value = false
  }
}

function switchTab(next) {
  if (tab.value === next) return
  tab.value = next
  const query = next === 'appeals' ? { tab: 'appeals' } : {}
  if (typeof router.replace === 'function') {
    router.replace({ path: '/student/notifications', query }).catch(() => {})
  }
  if (next === 'appeals' && appeals.value.length === 0 && !appealsLoading.value) {
    loadAppeals()
  }
}

function startReply(appeal) {
  if (!canReply(appeal)) return
  replyTarget.value = appeal
  replyText.value = appeal.student_reply || ''
}

function closeReply() {
  if (replyBusy.value) return
  replyTarget.value = null
  replyText.value = ''
}

async function submitReply() {
  if (replyBusy.value || !replyTarget.value || !replyText.value.trim()) return
  const target = replyTarget.value
  const text = replyText.value.trim()
  replyBusy.value = true
  try {
    await appealsAPI.reply(target.id, text)
    app.showToast('补充说明已提交', 'success')
    replyTarget.value = null
    replyText.value = ''
    await loadAppeals()
  } catch (e) {
    app.showToast(e?.response?.data?.detail?.message || '补充说明提交失败，请稍后重试', 'error')
  } finally {
    replyBusy.value = false
  }
}

function askWithdraw(appeal) {
  if (!canWithdraw(appeal)) return
  withdrawTarget.value = appeal
}

async function confirmWithdraw() {
  if (withdrawBusy.value || !withdrawTarget.value) return
  const target = withdrawTarget.value
  withdrawBusy.value = true
  try {
    await appealsAPI.withdraw(target.id)
    app.showToast('已撤回异议，可重新申请', 'success')
    withdrawTarget.value = null
    await loadAppeals()
  } catch (e) {
    app.showToast(e?.response?.data?.detail?.message || '撤回失败，请稍后重试', 'error')
  } finally {
    withdrawBusy.value = false
  }
}

function openApplyDrawer() {
  applyError.value = ''
  applyDrawerOpen.value = true
}

function closeApplyDrawer() {
  if (applying.value) return
  applyDrawerOpen.value = false
  applyError.value = ''
}

async function submitApply() {
  if (applying.value) return
  const targetId = Number(applyForm.target_id)
  const reason = applyForm.reason.trim()
  if (!Number.isSafeInteger(targetId) || targetId <= 0) {
    applyError.value = '请填写有效的正整数成绩记录 ID。'
    app.showToast('请填写成绩记录 ID', 'error')
    return
  }
  if (reason.length < 20 || reason.length > 2000) {
    applyError.value = '异议说明需 20–2000 字。'
    app.showToast('异议说明需 20-2000 字', 'error')
    return
  }
  if (!appealKindLabels[applyForm.target_kind]) {
    applyError.value = '请选择有效的成绩类型。'
    return
  }
  applying.value = true
  applyError.value = ''
  try {
    await appealsAPI.create({
      target_kind: applyForm.target_kind,
      target_id: targetId,
      reason,
    })
    app.showToast('异议已提交，处理结果会在这里更新', 'success')
    applyForm.target_id = ''
    applyForm.reason = ''
    applyDrawerOpen.value = false
    await loadAppeals()
  } catch (e) {
    const detail = e?.response?.data?.detail
    applyError.value = detail?.message || '提交失败，请稍后重试'
    app.showToast(applyError.value, 'error')
  } finally {
    applying.value = false
  }
}

watch(() => [loading.value, unreadCount.value], ([isLoading, count]) => {
  if (!isLoading) {
    loadedOnce = true
    emitStudentUnreadCount(count)
  } else if (loadedOnce) {
    emitStudentUnreadCount(count)
  }
})

watch(() => route.query?.tab, (value) => {
  const next = value === 'appeals' ? 'appeals' : 'notifications'
  if (tab.value !== next) {
    tab.value = next
    if (next === 'appeals' && appeals.value.length === 0 && !appealsLoading.value) {
      loadAppeals()
    }
  }
})

watch(() => [auth.user?.id ?? null, auth.role], ([nextId, nextRole], [prevId, prevRole]) => {
  if (nextId !== prevId || nextRole !== prevRole) {
    appealsSeq += 1
    appeals.value = []
    expandedAppeals.value = {}
    replyTarget.value = null
    replyText.value = ''
    withdrawTarget.value = null
    applyDrawerOpen.value = false
    applyForm.target_id = ''
    applyForm.reason = ''
    applyError.value = ''
    if (nextId != null) {
      load()
      loadAppeals()
    }
  }
})

onMounted(loadAppeals)
onBeforeUnmount(() => { appealsSeq += 1 })
</script>

<template>
  <AppLayout content-mode="list">
    <section class="ws-page notification-center">
      <header class="ws-page-head notice-hero">
        <div class="ph-title">
          <h1 class="ws-page-title">{{ tab === 'appeals' ? '我的成绩异议' : '通知中心' }}</h1>
          <p v-if="tab === 'notifications'" class="ws-page-sub unread-summary" aria-live="polite">
            <span class="ws-mono">{{ unreadCount }}</span> 条未读通知
          </p>
          <p v-else class="ws-page-sub">查询已提交的异议与处理进度。</p>
        </div>
        <div class="ws-page-actions">
          <button
            v-if="tab === 'notifications'"
            type="button"
            class="ws-btn"
            :disabled="marking || loading || failed || unreadCount === 0"
            @click="handleMarkAllRead"
          >
            全部已读
          </button>
          <button
            v-else
            type="button"
            class="ws-btn ws-btn-primary"
            @click="openApplyDrawer"
          >
            <AppIcon name="plus" :size="15" aria-hidden="true" />
            申请成绩异议
          </button>
        </div>
      </header>

      <div class="center-toolbar">
        <nav class="ws-tabs primary-tabs" role="tablist" aria-label="通知视图切换">
          <button
            type="button"
            class="ws-tab tab"
            :class="{ 'is-active': tab === 'notifications', active: tab === 'notifications' }"
            role="tab"
            :aria-selected="tab === 'notifications'"
            @click="switchTab('notifications')"
          >
            通知列表
            <span class="count ws-mono">{{ visibleItems.length }}</span>
          </button>
          <button
            type="button"
            class="ws-tab tab"
            :class="{ 'is-active': tab === 'appeals', active: tab === 'appeals' }"
            role="tab"
            :aria-selected="tab === 'appeals'"
            @click="switchTab('appeals')"
          >
            我的成绩异议
            <span class="count ws-mono">{{ appeals.length }}</span>
          </button>
        </nav>

        <div v-if="tab === 'notifications'" class="filter-segment" role="group" aria-label="通知筛选">
          <button
            type="button"
            class="seg-btn"
            :class="{ active: !unreadOnly }"
            :disabled="marking"
            :aria-pressed="!unreadOnly"
            @click="setUnreadFilter(false)"
          >
            全部通知
          </button>
          <button
            type="button"
            class="seg-btn"
            :class="{ active: unreadOnly }"
            :disabled="marking"
            :aria-pressed="unreadOnly"
            @click="setUnreadFilter(true)"
          >
            仅未读
          </button>
        </div>
      </div>

      <template v-if="tab === 'notifications'">
        <section aria-label="通知列表">
          <DashboardAsyncState
            :loading="loading"
            :error="failed"
            :empty="!visibleItems.length"
            :empty-title="unreadOnly ? '没有未读通知' : '暂无通知'"
            :empty-body="unreadOnly ? '切换「全部通知」可以查看历史消息。' : '评分或异议处理产生结果后会显示在这里。'"
            @retry="load"
          >
            <div class="notice-list">
              <article
                v-for="item in visibleItems"
                :key="item.id"
                class="notice-card"
                :class="{ unread: !item.is_read }"
                :data-type="item.type"
              >
                <div class="notice-body">
                  <div class="notice-title-row">
                    <span v-if="!item.is_read" class="unread-dot" aria-label="未读"></span>
                    <h2 class="notice-title">{{ item.title }}</h2>
                  </div>
                  <p v-if="item.content" class="notice-content">{{ item.content }}</p>
                  <p class="notice-meta">{{ notificationMeta(item) }}</p>
                </div>
                <div class="notice-actions">
                  <button
                    v-if="item.route"
                    type="button"
                    class="ws-link text-btn notice-link"
                    :disabled="marking"
                    @click="openItem(item)"
                  >
                    {{ routeActionLabel(item) }}
                  </button>
                  <button
                    v-if="!item.is_read"
                    type="button"
                    class="ws-link text-btn"
                    :class="{ 'notice-link': !item.route }"
                    :disabled="marking"
                    @click="handleMarkRead(item)"
                  >
                    标记已读
                  </button>
                </div>
              </article>
            </div>
          </DashboardAsyncState>
        </section>
      </template>

      <template v-else>
        <section aria-label="我的成绩异议" class="appeals-section">
          <p v-if="appealTarget" class="ws-page-sub">
            当前查看：{{ appealKindLabel(appealTarget.kind) }} #{{ appealTarget.id }}。
            <button type="button" class="ws-link" @click="showAllAppeals">查看全部异议</button>
          </p>
          <DashboardAsyncState
            :loading="appealsLoading"
            :error="appealsFailed"
            :empty="visibleAppeals.length === 0"
            :empty-title="appealTarget ? '最近的记录中未找到本次提交的异议' : '还没有提交过成绩异议'"
            :empty-body="appealTarget ? '' : '点击右上角「申请成绩异议」或在可申诉的提交详情页发起复核。'"
            @retry="loadAppeals"
          >
            <div class="appeal-list">
              <article
                v-for="appeal in visibleAppeals"
                :key="appeal.id"
                class="appeal-card"
                :data-status="appeal.status"
              >
                <div class="appeal-head">
                  <div class="appeal-head-main">
                    <h2 class="appeal-title">
                      {{ appeal.title || '成绩记录' }}
                    </h2>
                    <p class="appeal-meta">
                      <span>{{ appealKindLabel(appeal.target_kind) }} <span class="ws-mono">#{{ appeal.target_id }}</span></span>
                      <template v-if="appeal.created_at">
                        <span class="sub-sep" aria-hidden="true">/</span>
                        <span class="ws-mono">{{ formatDateTime(appeal.created_at) }}</span>
                      </template>
                      <template v-if="appeal.score_after != null">
                        <span class="sub-sep" aria-hidden="true">/</span>
                        <span class="ws-mono score-shift">
                          {{ appeal.score_before ?? '—' }} → {{ appeal.score_after }}
                        </span>
                      </template>
                    </p>
                  </div>
                  <div class="appeal-head-right">
                    <span class="appeal-status" :class="`is-${statusInfo(appeal.status).tone}`">
                      {{ statusInfo(appeal.status).label }}
                    </span>
                    <button
                      v-if="!canWithdraw(appeal) && !canReply(appeal) && (appeal.handler_comment || appeal.reason)"
                      type="button"
                      class="ws-link"
                      :aria-expanded="isExpanded(appeal.id)"
                      @click="toggleExpanded(appeal.id)"
                    >
                      {{ isExpanded(appeal.id) ? '收起处理说明' : '查看处理说明' }}
                    </button>
                  </div>
                </div>

                <template v-if="canWithdraw(appeal) || canReply(appeal) || isExpanded(appeal.id)">
                  <div class="appeal-quote">
                    <span class="appeal-quote-label">申请说明</span>
                    <p class="appeal-reason">{{ appeal.reason }}</p>
                  </div>

                  <div v-if="appeal.student_reply" class="appeal-quote is-student">
                    <span class="appeal-quote-label">补充说明</span>
                    <p class="appeal-reason">{{ appeal.student_reply }}</p>
                  </div>

                  <div v-if="appeal.handler_comment" class="appeal-quote is-handler">
                    <span class="appeal-quote-label">处理说明</span>
                    <p class="appeal-reason">{{ appeal.handler_comment }}</p>
                  </div>
                </template>

                <footer v-if="canReply(appeal) || canWithdraw(appeal)" class="notice-foot">
                  <button
                    v-if="canReply(appeal)"
                    type="button"
                    class="ws-link text-btn"
                    @click="startReply(appeal)"
                  >
                    补充说明
                  </button>
                  <button
                    v-if="canWithdraw(appeal)"
                    type="button"
                    class="ws-link text-btn text-btn-danger"
                    @click="askWithdraw(appeal)"
                  >
                    撤回申请
                  </button>
                </footer>
              </article>
            </div>
          </DashboardAsyncState>

          <footer class="appeal-scope-note">
            <h3>申请范围</h3>
            <p>仅对实际参与计分的 AI 评分结果申请复核。成绩公布后 7 天内可提交，课程总评不在申请范围内。</p>
          </footer>
        </section>
      </template>
    </section>

    <WsDialog
      :model-value="Boolean(replyTarget)"
      :title="replyTarget ? `补充说明（异议 #${replyTarget.id}）` : '补充说明'"
      size="confirm"
      :busy="replyBusy"
      :close-on-backdrop="false"
      @update:model-value="val => { if (!val) closeReply() }"
    >
      <div class="handle-card">
        <label class="ws-field">
          <span>补充内容</span>
          <textarea
            v-model="replyText"
            class="ws-textarea"
            rows="4"
            data-autofocus
            :disabled="replyBusy"
            placeholder="请补充希望核对的依据或说明"
          ></textarea>
        </label>
      </div>
      <template #footer>
        <div class="handle-actions">
          <button type="button" class="ws-btn" :disabled="replyBusy" @click="closeReply">取消</button>
          <button
            type="button"
            class="ws-btn ws-btn-primary btn-primary"
            :disabled="replyBusy || !replyText.trim()"
            @click="submitReply"
          >
            {{ replyBusy ? '提交中…' : '提交' }}
          </button>
        </div>
      </template>
    </WsDialog>

    <WsDialog
      :model-value="Boolean(withdrawTarget)"
      title="撤回成绩异议？"
      size="confirm"
      :danger="true"
      :busy="withdrawBusy"
      :close-on-backdrop="false"
      @update:model-value="val => { if (!val && !withdrawBusy) withdrawTarget = null }"
    >
      <p style="margin:0;line-height:1.6">
        确定撤回「{{ withdrawTarget?.title || `异议 #${withdrawTarget?.id}` }}」的申请吗？撤回后可在有效期内重新提交。
      </p>
      <template #footer>
        <button type="button" class="ws-btn" data-cancel :disabled="withdrawBusy" @click="withdrawTarget = null">取消</button>
        <button type="button" class="ws-btn ws-btn-danger" :disabled="withdrawBusy" @click="confirmWithdraw">
          {{ withdrawBusy ? '撤回中…' : '确认撤回' }}
        </button>
      </template>
    </WsDialog>

    <WsDrawer
      :model-value="applyDrawerOpen"
      title="申请成绩异议"
      :width="500"
      :busy="applying"
      :close-on-backdrop="applyReasonLength === 0 && !applyForm.target_id"
      @update:model-value="val => { if (!val) closeApplyDrawer() }"
    >
      <form id="manual-appeal-form" class="drawer-form" novalidate @submit.prevent="submitApply">
        <div class="ws-field">
          <label for="manual-appeal-kind">成绩类型</label>
          <WsSelect
            id="manual-appeal-kind"
            v-model="applyForm.target_kind"
            :options="appealKindOptions"
            :disabled="applying"
            aria-label="成绩类型"
          />
        </div>

        <div class="ws-field">
          <label for="manual-appeal-id">成绩记录 ID <span class="required-mark" aria-hidden="true">*</span></label>
          <input
            id="manual-appeal-id"
            v-model="applyForm.target_id"
            class="ws-input ws-mono"
            type="number"
            min="1"
            step="1"
            :disabled="applying"
            placeholder="填写对应提交的记录 ID（非题目 ID）"
          />
          <p class="ws-help">请填写具体提交记录 ID；建议直接从提交详情页发起以自动带入。</p>
        </div>

        <div class="ws-field">
          <label for="manual-appeal-reason">异议说明 <span class="required-mark" aria-hidden="true">*</span></label>
          <textarea
            id="manual-appeal-reason"
            v-model="applyForm.reason"
            class="ws-textarea"
            rows="5"
            :disabled="applying"
            :aria-invalid="applyReasonLength > 2000 || Boolean(applyError) || undefined"
            placeholder="说明你认为评分有误的具体理由，例如：某组测试的边界条件与预期一致。"
          ></textarea>
          <p class="ws-help" :class="{ 'ws-error': applyReasonLength > 2000 }">
            20–2000 字。请写明希望核对的评分项和依据（已输入 {{ applyReasonLength }} / 2000）。
          </p>
        </div>

        <p v-if="applyError" class="ws-alert is-danger" role="alert">{{ applyError }}</p>

        <div class="ws-alert is-warning">
          只有实际参与计分的 AI 评分结果可在公布后 7 天内申请。
        </div>
      </form>

      <template #footer>
        <button type="button" class="ws-btn" :disabled="applying" @click="closeApplyDrawer">取消</button>
        <button
          type="submit"
          form="manual-appeal-form"
          class="ws-btn ws-btn-primary"
          :disabled="applying"
        >
          {{ applying ? '提交中…' : '提交异议' }}
        </button>
      </template>
    </WsDrawer>
  </AppLayout>
</template>

<style scoped>
.notification-center {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.notice-hero {
  margin-bottom: 0;
  align-items: center;
}

.center-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px 20px;
  border-bottom: 1px solid var(--ws-border);
}

.primary-tabs {
  border-bottom: 0;
  flex: 1;
  min-width: 0;
}

.primary-tabs .count {
  color: var(--ws-muted);
  font-size: 12px;
  font-weight: 400;
}

.primary-tabs .ws-tab.is-active .count {
  color: var(--ws-primary);
}

.filter-segment {
  display: inline-flex;
  align-items: center;
  gap: 14px;
  flex-shrink: 0;
}

.seg-btn {
  padding: 6px 0;
  border: 0;
  background: transparent;
  color: var(--ws-muted);
  font-size: 13px;
  font-weight: 400;
  white-space: nowrap;
}

.seg-btn:hover:not(:disabled) {
  color: var(--ws-primary);
}

.seg-btn.active {
  color: var(--ws-ink);
  font-weight: 600;
}

.notice-list {
  display: flex;
  flex-direction: column;
}

.notice-card {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px 24px;
  padding: 18px 0;
  border-bottom: 1px solid var(--ws-border);
}

.notice-body {
  min-width: 0;
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.notice-title-row {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.unread-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--ws-primary);
  flex-shrink: 0;
}

.notice-title {
  margin: 0;
  font-size: 15px;
  font-weight: 500;
  color: var(--ws-ink);
  line-height: 1.45;
  overflow-wrap: anywhere;
}

.notice-card.unread .notice-title {
  font-weight: 600;
}

.notice-content {
  margin: 0;
  color: var(--ws-muted);
  font-size: 13px;
  line-height: 1.55;
  overflow-wrap: anywhere;
}

.notice-meta {
  margin: 2px 0 0;
  color: var(--ws-muted);
  font-size: 12px;
}

.notice-actions {
  display: inline-flex;
  align-items: center;
  gap: 16px;
  flex-shrink: 0;
  font-size: 13px;
  white-space: nowrap;
}

.appeals-section {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.appeal-list {
  display: flex;
  flex-direction: column;
}

.appeal-card {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 20px 0;
  border-bottom: 1px solid var(--ws-border);
}

.appeal-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}

.appeal-head-main {
  min-width: 0;
}

.appeal-title {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  color: var(--ws-ink);
  overflow-wrap: anywhere;
}

.appeal-meta {
  margin: 6px 0 0;
  color: var(--ws-muted);
  font-size: 13px;
}

.sub-sep {
  color: var(--ws-border-strong);
  margin-inline: 6px;
}

.score-shift {
  color: var(--ws-primary);
  font-weight: 600;
}

.appeal-head-right {
  display: inline-flex;
  align-items: center;
  gap: 14px;
  flex-shrink: 0;
  font-size: 13px;
  white-space: nowrap;
}

.appeal-status {
  font-weight: 500;
  color: var(--ws-muted);
}

.appeal-status.is-warning { color: var(--ws-warning); }
.appeal-status.is-info { color: var(--ws-info); }
.appeal-status.is-primary { color: var(--ws-primary); }
.appeal-status.is-danger { color: var(--ws-danger); }

.appeal-quote {
  display: flex;
  gap: 10px;
  padding: 12px 16px;
  border-left: 3px solid var(--ws-ink);
  border-radius: var(--ws-radius);
  background: var(--ws-surface-subtle);
}

.appeal-quote.is-student {
  border-left-color: var(--ws-border-strong);
}

.appeal-quote.is-handler {
  border-left-color: var(--ws-primary);
  background: #f3f7f4;
}

.appeal-quote-label {
  flex: none;
  color: var(--ws-muted);
  font-size: 13px;
}

.appeal-reason {
  margin: 0;
  color: var(--ws-ink);
  font-size: 13px;
  line-height: 1.65;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}

.notice-foot {
  display: flex;
  align-items: center;
  gap: 18px;
  font-size: 13px;
}

.text-btn-danger {
  color: var(--ws-primary);
}

.text-btn-danger:hover {
  color: var(--ws-danger);
}

.appeal-scope-note {
  margin-top: 8px;
}

.appeal-scope-note h3 {
  margin: 0 0 6px;
  font-size: 14px;
  font-weight: 600;
  color: var(--ws-ink);
}

.appeal-scope-note p {
  margin: 0;
  color: var(--ws-muted);
  font-size: 13px;
  line-height: 1.6;
}

.handle-actions {
  display: inline-flex;
  align-items: center;
  gap: 10px;
}

.drawer-form {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.required-mark {
  color: var(--ws-danger);
}

@media (max-width: 720px) {
  .center-toolbar {
    flex-direction: column;
    align-items: stretch;
    gap: 8px;
  }
  .filter-segment {
    padding-bottom: 6px;
  }
  .notice-card,
  .appeal-head {
    flex-direction: column;
    align-items: flex-start;
    gap: 10px;
  }
}
</style>
