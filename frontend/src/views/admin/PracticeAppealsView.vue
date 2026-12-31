<script setup>
// 管理员练习复核页：处理自主练习的 AI 成绩异议（维持 / 改分 / 重评 / 驳回）。
// 六态：加载 / 空数据（没有待处理异议）/ 失败 / 排队（重评在判题队列中）/ 额度耗尽 / 权限不足。
import { computed, onMounted, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import DashboardAsyncState from '../../components/dashboard/DashboardAsyncState.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import PracticeNotice from '../../components/practice/PracticeNotice.vue'
import WsDrawer from '../../components/workspace/WsDrawer.vue'
import WsPagination from '../../components/workspace/WsPagination.vue'
import WsSelect from '../../components/workspace/WsSelect.vue'
import { listErrorVisible, usePracticeLoad } from '../../components/practice/usePracticeLoad.js'
import { formatScore, listOf, practiceErrorMessage } from '../../components/practice/practiceHelpers.js'
import { adminPracticeAPI } from '../../api/practice.js'
import { useAppStore } from '../../stores/app.js'
import { formatDateTime } from '../../utils/format.js'

const app = useAppStore()

const appeals = ref([])
const total = ref(0)
const page = ref(1)
const pageSize = 50
const statusFilter = ref('pending')
const meta = ref({})
const active = ref(null)
const busy = ref(false)
const handleError = ref('')
const form = ref({ action: 'uphold', comment: '', score: '' })

const STATUS_TABS = [
  { key: 'pending', label: '待处理' },
  { key: 'regrading', label: '重评中' },
  { key: 'adjusted', label: '已改分' },
  { key: 'upheld', label: '维持原分' },
  { key: 'rejected', label: '已驳回' },
  { key: 'withdrawn', label: '已撤回' },
  { key: '', label: '全部' },
]

const APPEAL_STATUS = {
  pending: { label: '待处理', cls: 'is-warning' },
  withdrawn: { label: '学生已撤回', cls: 'is-muted' },
  upheld: { label: '维持当前成绩', cls: 'is-muted' },
  adjusted: { label: '已改分', cls: 'is-primary' },
  regrading: { label: '重评中', cls: 'is-info' },
  rejected: { label: '已驳回', cls: 'is-danger' },
}

const ACTIONS = [
  {
    value: 'uphold',
    label: '维持当前成绩',
    consequence: '确认后将维持原分数不变，异议状态更新为「维持当前成绩」，并通知申请人。',
    tone: 'is-info',
  },
  {
    value: 'adjust',
    label: '人工改分',
    consequence: '确认后将更新本次练习成绩，异议状态更新为「已改分」，并通知申请人。',
    tone: 'is-warning',
  },
  {
    value: 'regrade',
    label: '发起重评',
    consequence: '提交后将重新投入练习评测队列；在任务返回实际结果前，异议保持「重评中」，不会提前关闭。',
    tone: 'is-info',
  },
  {
    value: 'reject',
    label: '驳回申请',
    consequence: '确认后将驳回本次异议，原成绩保持不变，异议状态更新为「已驳回」，并通知申请人。',
    tone: 'is-danger',
  },
]

const { loading, error, forbidden, quotaExhausted, load } = usePracticeLoad(async ({ isCurrent }) => {
  const params = { status: statusFilter.value || undefined, page_size: pageSize }
  const fetchPage = () => adminPracticeAPI.listAppeals({ ...params, page: page.value })
  let res = await fetchPage()
  if (!isCurrent()) return
  const lastPage = Math.max(1, Math.ceil((res.data?.total ?? 0) / pageSize))
  if (page.value > lastPage && !listOf(res.data).length) {
    page.value = lastPage
    res = await fetchPage()
    if (!isCurrent()) return
  }
  appeals.value = listOf(res.data)
  total.value = Number(res.data?.total ?? appeals.value.length)
  meta.value = res.data?.meta || {}
  return res
}, { fallbackMessage: '练习异议加载失败，请稍后重试' })

function selectStatus(next) {
  if (statusFilter.value === next) return
  statusFilter.value = next
  page.value = 1
  load()
}

function changePage(next) {
  page.value = next
  load()
}

const queue = computed(() => meta.value.queue || {})
const activeActionMeta = computed(() => ACTIONS.find((a) => a.value === form.value.action) || ACTIONS[0])

const scoreError = computed(() => {
  if (form.value.action !== 'adjust') return ''
  const raw = form.value.score
  if (raw == null || !String(raw).trim()) return ''
  const num = Number(raw)
  if (!Number.isFinite(num) || num < 0 || num > 100) return '调整后总分须在 0–100 之间'
  return ''
})

// 额度耗尽不阻止维持、人工改分或驳回。
const formValid = computed(() => {
  if (!form.value.comment.trim()) return false
  if (form.value.action !== 'adjust') return true
  if (form.value.score == null || !String(form.value.score).trim()) return false
  const score = Number(form.value.score)
  return Number.isFinite(score) && score >= 0 && score <= 100
})

function statusMeta(value) {
  return APPEAL_STATUS[value] || APPEAL_STATUS.pending
}

function resetForm() {
  handleError.value = ''
  form.value = { action: 'uphold', comment: '', score: '' }
}

function openHandle(appeal) {
  if (busy.value) return
  resetForm()
  active.value = appeal
}

function closeHandle() {
  if (busy.value) return
  active.value = null
  resetForm()
}

// 切换处理记录时清空表单，避免上一位学生的处理意见或分数泄漏。
watch(() => active.value?.id, (nextId, prevId) => {
  if (nextId !== prevId) resetForm()
})

async function submitHandle() {
  if (!active.value || busy.value || !formValid.value) return
  const targetId = active.value.id
  busy.value = true
  handleError.value = ''
  try {
    const payload = { action: form.value.action, comment: form.value.comment.trim() }
    if (form.value.action === 'adjust') {
      payload.score = Number(form.value.score)
      if (active.value.result_revision_snapshot != null) {
        payload.expected_result_revision = Number(active.value.result_revision_snapshot)
      }
    }
    await adminPracticeAPI.handleAppeal(targetId, payload)
    // 重评在任务完成前不提前关闭；仅在服务端确认后关闭抽屉并刷新。
    app.showToast(
      payload.action === 'regrade'
        ? '已发起重评，异议将保持「重评中」直至任务返回结果'
        : '异议已处理并通知学生',
      'success',
    )
    active.value = null
    resetForm()
    await load()
  } catch (e) {
    // 失败时停留在当前记录并保留表单输入，方便修正后重试。
    handleError.value = practiceErrorMessage(e, '处理失败，请稍后重试')
  } finally {
    busy.value = false
  }
}

onMounted(load)
</script>

<template>
  <AppLayout content-mode="list" mobile-title="练习复核">
    <section class="ws-page practice-appeals">
      <header class="ws-page-head">
        <div>
          <h1 class="ws-page-title">练习复核</h1>
          <p class="ws-page-sub">
            仅处理自主练习的 AI 成绩异议；正式课程成绩异议请前往
            <RouterLink to="/admin/ai-grading?appeal=1" class="ws-link">成绩异议复核</RouterLink>。
          </p>
        </div>
        <div v-if="!forbidden" class="ws-page-actions">
          <button type="button" class="ws-btn" :disabled="loading" @click="load">
            <AppIcon name="refresh" :size="15" aria-hidden="true" />刷新
          </button>
        </div>
      </header>

      <PracticeNotice v-if="forbidden" tone="danger" title="权限不足" assertive>
        练习异议仅管理员可处理；教师账号只能查看只读排行榜。
      </PracticeNotice>

      <template v-else>
        <PracticeNotice v-if="quotaExhausted" tone="danger" title="今日额度已用完" assertive>
          AI 预算已用尽，「发起重评」需要等额度恢复后才能执行；维持当前成绩、人工改分与驳回不受影响。
        </PracticeNotice>

        <PracticeNotice v-if="queue.available === false" tone="warning" title="练习判题队列状态暂不可用">
          请稍后刷新查看排队情况。
        </PracticeNotice>
        <PracticeNotice
          v-else-if="Number(queue.queued) > 0"
          tone="warning"
          :title="`练习判题队列排队 ${queue.queued} 项`"
        >
          重评请求会进入练习队列，处理完成前异议保持「重评中」。
        </PracticeNotice>

        <nav class="ws-tabs" role="tablist" aria-label="按状态筛选练习异议">
          <button
            v-for="tab in STATUS_TABS"
            :key="tab.key || 'all'"
            type="button"
            role="tab"
            class="ws-tab"
            :class="{ 'is-active': statusFilter === tab.key }"
            :aria-selected="statusFilter === tab.key ? 'true' : 'false'"
            @click="selectStatus(tab.key)"
          >
            {{ tab.label }}
            <span v-if="statusFilter === tab.key && !loading && total > 0" class="tab-count ws-mono">{{ total }}</span>
          </button>
        </nav>

        <DashboardAsyncState
          :loading="loading"
          :error="listErrorVisible(error, forbidden)"
          :empty="!appeals.length"
          :empty-title="statusFilter === 'pending' ? '没有待处理的练习异议' : '暂无练习异议记录'"
          empty-body="学生提交自主练习成绩异议后会出现在这里。"
          @retry="load"
        >
          <div v-if="appeals.length" class="ws-table-wrap" tabindex="0" role="region" aria-label="练习异议列表">
            <table class="ws-table is-stackable appeal-table">
              <caption class="ws-sr-only">练习异议列表</caption>
              <thead>
                <tr>
                  <th scope="col" class="col-problem">题目</th>
                  <th scope="col" class="col-student">学生</th>
                  <th scope="col">申请理由</th>
                  <th scope="col" class="col-score">分数</th>
                  <th v-if="statusFilter !== 'pending'" scope="col" class="col-status">状态</th>
                  <th scope="col" class="col-time">申请时间</th>
                  <th scope="col" class="col-actions is-actions">操作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="appeal in appeals" :key="appeal.id">
                  <td data-label="题目" class="title-cell">
                    {{ appeal.problem_title || `题目 #${appeal.target_id}` }}
                  </td>
                  <td data-label="学生">
                    <span class="student-name">{{ appeal.student_name || `学生 #${appeal.student_id}` }}</span>
                    <small v-if="appeal.student_no" class="student-no ws-mono">{{ appeal.student_no }}</small>
                  </td>
                  <td data-label="申请理由" class="reason-cell">
                    <p class="reason-text" :title="appeal.reason">{{ appeal.reason }}</p>
                    <p v-if="appeal.handler_comment" class="handler-note">处理说明：{{ appeal.handler_comment }}</p>
                  </td>
                  <td data-label="分数" class="is-numeric">
                    {{ formatScore(appeal.score_before) }}
                    <template v-if="appeal.score_after !== null && appeal.score_after !== undefined">
                      → {{ formatScore(appeal.score_after) }}
                    </template>
                  </td>
                  <td v-if="statusFilter !== 'pending'" data-label="状态">
                    <span class="appeal-status" :class="statusMeta(appeal.status).cls">
                      {{ statusMeta(appeal.status).label }}
                    </span>
                  </td>
                  <td data-label="申请时间" class="ws-muted is-numeric col-time">
                    {{ appeal.created_at ? formatDateTime(appeal.created_at) : '—' }}
                  </td>
                  <td data-label="操作" class="is-actions">
                    <button
                      v-if="appeal.status === 'pending'"
                      type="button"
                      class="ws-link"
                      @click="openHandle(appeal)"
                    >
                      处理
                    </button>
                    <span v-else class="ws-muted">{{ statusMeta(appeal.status).label }}</span>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </DashboardAsyncState>

        <WsPagination
          v-if="!loading && !error && appeals.length"
          :page="page"
          :page-size="pageSize"
          :total="total"
          :show-page-size="false"
          aria-label="练习异议分页"
          @change="changePage"
        />

        <section class="appeal-guide" aria-label="处理说明">
          <h2>处理说明</h2>
          <p>提交重评后，异议会保持「重评中」，直至任务返回实际结果，不会提前关闭。维持、人工改分与驳回在额度耗尽时仍可正常执行。</p>
        </section>
      </template>

      <WsDrawer
        :model-value="Boolean(active)"
        title="处理练习成绩异议"
        :width="520"
        :busy="busy"
        :close-on-backdrop="false"
        @update:model-value="(val) => !val && closeHandle()"
      >
        <div v-if="active" class="drawer-body">
          <div class="target-head">
            <h3>{{ active.problem_title || `题目 #${active.target_id}` }}</h3>
            <p class="ws-help">
              {{ active.student_name || `学生 #${active.student_id}` }}
              <template v-if="active.student_no">（{{ active.student_no }}）</template>
              <span aria-hidden="true"> / </span>
              <span class="ws-mono">练习提交 #{{ active.target_id }}</span>
            </p>
          </div>

          <dl class="target-kv">
            <div>
              <dt>申请时分数</dt>
              <dd class="ws-mono">{{ formatScore(active.score_before) }} / 100</dd>
            </div>
          </dl>

          <section class="reason-block">
            <h4>申请理由</h4>
            <p class="reason-quote">{{ active.reason }}</p>
            <p v-if="active.student_reply" class="reason-reply">
              <strong>学生补充：</strong>{{ active.student_reply }}
            </p>
          </section>

          <div class="ws-field">
            <label for="appeal-action">处理方式</label>
            <WsSelect
              id="appeal-action"
              v-model="form.action"
              :options="ACTIONS.map(({ value, label }) => ({ value, label }))"
              aria-label="处理方式"
              :disabled="busy"
            />
          </div>

          <label v-if="form.action === 'adjust'" class="ws-field">
            <span>调整后总分 *</span>
            <input
              v-model="form.score"
              required
              :disabled="busy"
              class="ws-input ws-mono"
              type="number"
              min="0"
              max="100"
              step="0.1"
              placeholder="请输入 0–100 的分数"
              :aria-invalid="Boolean(scoreError)"
            />
            <span v-if="scoreError" class="ws-error" role="alert">{{ scoreError }}</span>
            <span v-else class="ws-help">范围 0–100，明确输入 0 可改为零分。</span>
          </label>

          <label class="ws-field">
            <span class="comment-label">
              处理说明 * <span class="ws-muted">学生可见</span>
            </span>
            <textarea
              v-model="form.comment"
              required
              :disabled="busy"
              class="ws-textarea"
              rows="4"
              maxlength="2000"
              placeholder="说明维持原因、改分依据、重评理由或驳回依据"
            ></textarea>
            <span class="ws-help">{{ form.comment.length }} / 2000</span>
          </label>

          <p class="ws-alert" :class="activeActionMeta.tone" role="status">
            {{ activeActionMeta.consequence }}
          </p>

          <p v-if="quotaExhausted && form.action === 'regrade'" class="ws-alert is-warning" role="status">
            当前 AI 预算已用尽，重评请求可能无法立即执行；如需尽快结案，可改用维持当前成绩、人工改分或驳回申请。
          </p>

          <p v-if="handleError" class="ws-alert is-danger" role="alert">{{ handleError }}</p>
        </div>

        <template #footer>
          <button type="button" class="ws-btn" :disabled="busy" @click="closeHandle">取消</button>
          <button
            type="button"
            class="ws-btn ws-btn-primary"
            :disabled="busy || !formValid"
            @click="submitHandle"
          >
            {{ busy ? '处理中…' : '确认处理' }}
          </button>
        </template>
      </WsDrawer>
    </section>
  </AppLayout>
</template>

<style scoped>
.practice-appeals { display: flex; flex-direction: column; gap: 18px; }
.tab-count { font-size: 12px; color: var(--ws-muted); }
.ws-tab.is-active .tab-count { color: var(--ws-primary); }

.appeal-table .col-problem { width: 22%; }
.appeal-table .col-student { width: 130px; }
.appeal-table .col-score { width: 112px; }
.appeal-table .col-status { width: 116px; }
.appeal-table .col-time { width: 156px; white-space: nowrap; }
.appeal-table .col-actions { width: 96px; }

.title-cell { font-weight: 500; overflow-wrap: anywhere; }
.student-name { display: block; color: var(--ws-ink); }
.student-no { display: block; color: var(--ws-muted); font-size: 11px; }
.reason-cell { min-width: 0; }
.reason-text { margin: 0; color: var(--ws-muted); overflow-wrap: anywhere; line-height: 1.5; }
.handler-note { margin: 4px 0 0; color: var(--ws-faint); font-size: 12px; overflow-wrap: anywhere; }

.appeal-status { font-weight: 500; white-space: nowrap; }
.appeal-status.is-warning { color: var(--ws-warning); }
.appeal-status.is-primary { color: var(--ws-primary); }
.appeal-status.is-info { color: var(--ws-info); }
.appeal-status.is-danger { color: var(--ws-danger); }
.appeal-status.is-muted { color: var(--ws-muted); }

.appeal-guide {
  margin-top: 8px;
  padding-top: 18px;
  border-top: 1px solid var(--ws-border);
}
.appeal-guide h2 { margin: 0 0 6px; font-size: 14px; font-weight: 600; color: var(--ws-ink); }
.appeal-guide p { margin: 0; color: var(--ws-muted); font-size: var(--ws-secondary-size); line-height: 1.65; }

.drawer-body { display: flex; flex-direction: column; gap: 18px; }
.target-head h3 { margin: 0; font: 600 18px/1.35 var(--ws-font-title); color: var(--ws-ink); overflow-wrap: anywhere; }
.target-kv { margin: 0; }
.target-kv > div {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 0;
  border-top: 1px solid var(--ws-border);
  border-bottom: 1px solid var(--ws-border);
}
.target-kv dt { color: var(--ws-muted); font-size: var(--ws-body-size); }
.target-kv dd { margin: 0; font-weight: 600; color: var(--ws-ink); }

.reason-block h4 { margin: 0 0 6px; font-size: var(--ws-secondary-size); font-weight: 600; color: var(--ws-ink); }
.reason-quote { margin: 0; color: var(--ws-ink); line-height: 1.65; white-space: pre-wrap; overflow-wrap: anywhere; }
.reason-reply { margin: 8px 0 0; padding: 8px 12px; background: var(--ws-surface-subtle); border-left: 3px solid var(--ws-border-strong); font-size: var(--ws-secondary-size); }

.comment-label { display: inline-flex; align-items: baseline; gap: 8px; }
</style>
