<script setup>
// 管理员练习题库列表：筛选、发布 / 归档 / 删除草稿、从已有作业复制题目。
// 六态：加载 / 空数据 / 失败 / 排队（判题队列积压）/ 额度耗尽 / 权限不足。
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { RouterLink, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import DashboardAsyncState from '../../components/dashboard/DashboardAsyncState.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import PracticeNotice from '../../components/practice/PracticeNotice.vue'
import WsActionMenu from '../../components/workspace/WsActionMenu.vue'
import WsDialog from '../../components/workspace/WsDialog.vue'
import WsPagination from '../../components/workspace/WsPagination.vue'
import WsSelect from '../../components/workspace/WsSelect.vue'
import { listErrorVisible, usePracticeLoad } from '../../components/practice/usePracticeLoad.js'
import {
  DIFFICULTY_OPTIONS,
  difficultyMeta,
  gradingModeMeta,
  listOf,
  missingRequirementsText,
  practiceErrorMessage,
  problemStatusMeta,
} from '../../components/practice/practiceHelpers.js'
import { adminPracticeAPI } from '../../api/practice.js'
import { assignmentsAPI } from '../../api/assignments.js'
import { createLatestRequestGuard } from '../../utils/latestRequest.js'
import { useAppStore } from '../../stores/app.js'

const router = useRouter()
const app = useAppStore()

const PAGE_SIZE = 10
const problems = ref([])
const total = ref(0)
const summary = ref({})
const page = ref(1)
const filters = ref({ search: '', status: '', difficulty: '' })
const meta = ref({})
const busyId = ref(null)
const pendingAction = ref(null)
const preflightProblems = ref([])
const preflightQueue = ref({})
const preflightReady = ref(false)
let composing = false

const STATUS_TABS = [
  { key: '', label: '全部题目' },
  { key: 'published', label: '已发布' },
  { key: 'draft', label: '草稿' },
  { key: 'archived', label: '已归档' },
]

const STATUS_OPTIONS = [
  { value: '', label: '全部状态' },
  { value: 'draft', label: '草稿' },
  { value: 'published', label: '已发布' },
  { value: 'archived', label: '已归档' },
]

const { loading, error, forbidden, quotaExhausted, load } = usePracticeLoad(async ({ isCurrent }) => {
  const fetchPage = () => adminPracticeAPI.listProblems({
    search: filters.value.search.trim() || undefined,
    status: filters.value.status || undefined,
    difficulty: filters.value.difficulty || undefined,
    page: page.value,
    page_size: PAGE_SIZE,
  })
  let res = await fetchPage()
  if (!isCurrent()) return
  // 发布、归档、删除都可能使筛选后的最后一页消失。
  const lastPage = Math.max(1, Math.ceil((res.data?.total ?? 0) / PAGE_SIZE))
  if (page.value > lastPage && !listOf(res.data).length) {
    page.value = lastPage
    res = await fetchPage()
    if (!isCurrent()) return
  }
  problems.value = listOf(res.data)
  total.value = Number(res.data?.total ?? problems.value.length)
  summary.value = res.data?.summary || {}
  meta.value = res.data?.meta || {}
  return res
}, { fallbackMessage: '题库加载失败，请稍后重试' })

const preflightGuard = createLatestRequestGuard()
async function loadPreflightSummary() {
  if (typeof adminPracticeAPI.getAiPreflight !== 'function') {
    preflightReady.value = true
    return
  }
  const request = preflightGuard.begin()
  try {
    const res = await Promise.resolve(adminPracticeAPI.getAiPreflight())
    if (!preflightGuard.isLatest(request)) return
    preflightProblems.value = Array.isArray(res?.data?.problems) ? res.data.problems : []
    preflightQueue.value = res?.data?.queue && typeof res.data.queue === 'object' ? res.data.queue : {}
  } catch {
    if (preflightGuard.isLatest(request)) {
      preflightProblems.value = []
      preflightQueue.value = {}
    }
  } finally {
    if (preflightGuard.isLatest(request)) preflightReady.value = true
  }
}

const listBusy = computed(() => loading.value || (!preflightReady.value && !forbidden.value && !error.value))

const unreadyMap = computed(() => {
  const map = new Map()
  for (const item of preflightProblems.value) {
    if (item?.id != null) map.set(item.id, item)
  }
  return map
})

const totalAll = computed(() => {
  const s = summary.value || {}
  if (s.draft != null || s.published != null || s.archived != null) {
    return Number(s.draft || 0) + Number(s.published || 0) + Number(s.archived || 0)
  }
  return s.total ?? total.value
})

function tabCount(key) {
  const s = summary.value || {}
  if (!key) return s.draft != null || s.published != null || s.archived != null ? totalAll.value : null
  return s[key] != null ? Number(s[key]) : null
}

// 列表接口的 meta.queue 缺失时（旧后端/降级）回退读取同一来源的预检队列。
const queue = computed(() => meta.value.queue || preflightQueue.value || {})
const hasFilters = computed(() => Boolean(filters.value.search.trim() || filters.value.status || filters.value.difficulty))

function statusToneClass(status) {
  if (status === 'published') return 'is-published'
  if (status === 'draft') return 'is-draft'
  return 'is-muted'
}

function setFilter(key, value) {
  filters.value[key] = value ?? ''
  page.value = 1
  load()
}

function clearFilters() {
  filters.value = { search: '', status: '', difficulty: '' }
  page.value = 1
  load()
}

function submitSearch() {
  if (composing) return
  page.value = 1
  load()
}

function changePage(next) {
  page.value = next
  load()
}

function rowMenuItems(problem) {
  const isBusy = busyId.value === problem.id
  const items = []
  if (problem.status === 'draft') {
    items.push({ key: 'publish', label: '发布', disabled: isBusy })
  }
  if (problem.status === 'published') {
    items.push({ key: 'archive', label: '归档', hint: '保留历史成绩', disabled: isBusy })
  }
  if (problem.status === 'draft') {
    items.push({ key: 'delete', label: '删除草稿', dividerBefore: items.length > 0, danger: true, disabled: isBusy })
  }
  return items
}

function onRowMenuSelect(problem, item) {
  if (item.key === 'publish') pendingAction.value = { kind: 'publish', problem }
  else if (item.key === 'archive') pendingAction.value = { kind: 'archive', problem }
  else if (item.key === 'delete') pendingAction.value = { kind: 'delete', problem }
}

const pendingTitle = computed(() => {
  const action = pendingAction.value
  if (!action) return ''
  return { publish: '发布练习题', archive: '归档练习题', delete: '删除草稿题' }[action.kind]
})

const pendingMessage = computed(() => {
  const action = pendingAction.value
  if (!action) return ''
  if (action.kind === 'publish') return `发布后学生即可在练习中心看到《${action.problem.title}》。`
  if (action.kind === 'archive') return `归档后学生不再看到《${action.problem.title}》，历史提交与成绩仍然保留。`
  return `将删除草稿题《${action.problem.title}》，仅草稿且无人提交的题目可以删除；其他情况请使用归档。`
})

async function confirmPending() {
  const action = pendingAction.value
  if (!action || busyId.value) return
  busyId.value = action.problem.id
  try {
    if (action.kind === 'publish') await adminPracticeAPI.publishProblem(action.problem.id)
    else if (action.kind === 'archive') await adminPracticeAPI.archiveProblem(action.problem.id)
    else await adminPracticeAPI.deleteProblem(action.problem.id)
    app.showToast({ publish: '已发布', archive: '已归档，历史成绩已保留', delete: '已删除' }[action.kind], 'success')
    pendingAction.value = null
    await Promise.all([load(), loadPreflightSummary()])
  } catch (e) {
    app.showToast(practiceErrorMessage(e, '操作失败，请稍后重试'), 'error')
  } finally {
    busyId.value = null
  }
}

/* ── 从已有作业复制题目 (AD52) ──────────────────────────────────────── */
const copyRequest = createLatestRequestGuard()
const assignmentPage = ref(0)
const hasMoreAssignments = ref(false)
const copyOpen = ref(false)
const copyAssignments = ref([])
const copyQuestions = ref([])
const copyLoading = ref(false)
const copySaving = ref(false)
const copyError = ref('')
const copyForm = ref({ assignment_id: '', question_id: '', title: '' })

const assignmentOptions = computed(() => copyAssignments.value.map((item) => ({
  value: item.id,
  label: item.title || `作业 #${item.id}`,
  hint: item.course_title || '',
})))

const questionOptions = computed(() => copyQuestions.value.map((item, idx) => ({
  value: item.id,
  label: `第 ${idx + 1} 题  ${item.title || `题目 #${item.id}`}`,
})))

function openCopy() {
  copyOpen.value = true
  copyForm.value = { assignment_id: '', question_id: '', title: '' }
  copyAssignments.value = []
  copyQuestions.value = []
  assignmentPage.value = 0
  hasMoreAssignments.value = false
  copyError.value = ''
  loadAssignments()
}

function closeCopy() {
  if (copySaving.value) return
  copyRequest.invalidate()
  copyOpen.value = false
}

async function loadAssignments() {
  const request = copyRequest.begin()
  const next = assignmentPage.value + 1
  copyLoading.value = true
  copyError.value = ''
  try {
    const res = await assignmentsAPI.list({ page: next, page_size: 50 })
    if (!copyRequest.isLatest(request)) return
    const rows = listOf(res.data)
    copyAssignments.value.push(...rows)
    assignmentPage.value = next
    hasMoreAssignments.value = rows.length > 0 && copyAssignments.value.length < Number(res.data?.total ?? 0)
  } catch (e) {
    if (copyRequest.isLatest(request)) copyError.value = practiceErrorMessage(e, '作业列表加载失败')
  } finally {
    if (copyRequest.isLatest(request)) copyLoading.value = false
  }
}

async function onCopyAssignmentChange(value) {
  const request = copyRequest.begin()
  // 切换作业时立即清空之前已选中的题目，避免跨作业错选。
  copyForm.value.assignment_id = Number(value) || ''
  copyForm.value.question_id = ''
  copyQuestions.value = []
  copyError.value = ''
  copyLoading.value = Boolean(copyForm.value.assignment_id)
  if (!copyLoading.value) return
  try {
    const res = await assignmentsAPI.getQuestions(copyForm.value.assignment_id)
    if (copyRequest.isLatest(request)) copyQuestions.value = listOf(res.data)
  } catch (e) {
    if (copyRequest.isLatest(request)) copyError.value = practiceErrorMessage(e, '作业题目加载失败')
  } finally {
    if (copyRequest.isLatest(request)) copyLoading.value = false
  }
}

function onCopyQuestionChange(value) {
  // 题目名称只保存用户的显式改名；留空由后端采用最终选中的原题名。
  copyForm.value.question_id = Number(value) || ''
}

async function submitCopy() {
  if (copySaving.value || copyLoading.value || !copyForm.value.assignment_id || !copyForm.value.question_id) return
  copySaving.value = true
  copyError.value = ''
  try {
    const res = await adminPracticeAPI.copyFromAssignment({
      assignment_id: copyForm.value.assignment_id,
      question_id: copyForm.value.question_id,
      title: copyForm.value.title.trim() || undefined,
    })
    app.showToast('已复制为草稿题，请确认内容后发布', 'success')
    copyOpen.value = false
    const id = res.data?.id
    if (id) {
      // 先等弹窗卸载完成（释放焦点陷阱与滚动锁），再切换路由，避免同一 tick 竞争。
      await nextTick()
      await router.push(`/admin/practice/problems/${id}/edit`)
    } else {
      await nextTick()
      await load()
    }
  } catch (e) {
    copyError.value = practiceErrorMessage(e, '复制失败，请稍后重试')
  } finally {
    copySaving.value = false
  }
}

onMounted(() => {
  load()
  loadPreflightSummary()
})

onBeforeUnmount(() => {
  copyRequest.invalidate()
  preflightGuard.invalidate()
})
</script>

<template>
  <AppLayout content-mode="list" mobile-title="练习题库">
    <section class="ws-page admin-problems">
      <header class="ws-page-head">
        <div>
          <h1 class="ws-page-title">练习题库</h1>
          <p class="ws-page-sub">
            全平台
            <template v-if="!forbidden && !loading">
              <span aria-hidden="true">/</span>
              <span class="ws-mono">{{ totalAll }}</span> 道题目
            </template>
          </p>
        </div>
        <div v-if="!forbidden" class="ws-page-actions">
          <RouterLink to="/admin/practice/settings" class="ws-btn ws-btn-ghost">全量预检</RouterLink>
          <button type="button" class="ws-btn" @click="openCopy">从作业复制</button>
          <button type="button" class="ws-btn ws-btn-primary" @click="router.push('/admin/practice/problems/new')">
            <AppIcon name="plus" :size="15" aria-hidden="true" />新建题目
          </button>
        </div>
      </header>

      <PracticeNotice v-if="forbidden" tone="danger" title="权限不足" assertive>
        练习题库仅管理员可维护；教师只能查看只读排行榜。
      </PracticeNotice>

      <template v-else>
        <PracticeNotice v-if="quotaExhausted" tone="danger" title="今日额度已用完" assertive>
          AI 预算或提交额度已用尽，题目仍可编辑与发布，新的 AI 生成任务需要等额度恢复。
        </PracticeNotice>

        <PracticeNotice v-if="queue.available === false" tone="warning" title="练习判题队列状态暂不可用">
          请稍后刷新查看排队情况。
        </PracticeNotice>
        <PracticeNotice
          v-else-if="Number(queue.queued) > 0"
          tone="warning"
          :title="`判题队列积压 ${queue.queued} 项`"
        >
          练习使用独立队列，不会挤占正式作业与考试的判题容量；学生端会看到「排队中（第 N 位）」。
        </PracticeNotice>

        <div v-if="preflightReady && !listBusy && preflightProblems.length" class="ws-alert is-warning preflight-bar" role="status">
          <span>
            当前有 <strong class="ws-mono">{{ preflightProblems.length }}</strong> 道已发布题目缺少 AI 评分规则，切换为 AI 综合判题前需补齐。
          </span>
          <RouterLink to="/admin/practice/settings" class="ws-link">查看预检清单</RouterLink>
        </div>

        <nav class="ws-tabs" role="tablist" aria-label="按题目状态筛选">
          <button
            v-for="tab in STATUS_TABS"
            :key="tab.key || 'all'"
            type="button"
            role="tab"
            class="ws-tab"
            :class="{ 'is-active': filters.status === tab.key }"
            :aria-selected="filters.status === tab.key ? 'true' : 'false'"
            @click="setFilter('status', tab.key)"
          >
            {{ tab.label }}
            <span v-if="tabCount(tab.key) !== null" class="tab-count ws-mono">{{ tabCount(tab.key) }}</span>
          </button>
        </nav>

        <form class="ws-toolbar prob-toolbar" role="search" @submit.prevent="submitSearch">
          <div class="prob-select">
            <WsSelect
              :model-value="filters.difficulty"
              :options="DIFFICULTY_OPTIONS"
              :min-width="148"
              aria-label="按难度筛选"
              @change="setFilter('difficulty', $event)"
            />
          </div>
          <div class="prob-select">
            <WsSelect
              :model-value="filters.status"
              :options="STATUS_OPTIONS"
              :min-width="148"
              aria-label="按状态筛选"
              @change="setFilter('status', $event)"
            />
          </div>
          <button v-if="hasFilters" type="button" class="ws-btn ws-btn-ghost ws-btn-sm" @click="clearFilters">清空筛选</button>
          <div class="ws-toolbar-end prob-search">
            <AppIcon name="search" :size="15" class="prob-search-icon" aria-hidden="true" />
            <input
              v-model="filters.search"
              class="ws-input prob-search-input"
              type="search"
              placeholder="按题目名称搜索"
              aria-label="搜索练习题"
              maxlength="100"
              @compositionstart="composing = true"
              @compositionend="composing = false"
            />
          </div>
          <button type="submit" class="ws-btn ws-btn-sm">搜索</button>
        </form>

        <DashboardAsyncState
          :loading="listBusy"
          :error="listErrorVisible(error, forbidden)"
          :empty="!problems.length"
          :empty-title="hasFilters ? '没有符合条件的题目' : '题库还没有题目'"
          :empty-body="hasFilters ? '尝试放宽筛选条件。' : '点击「新建题目」或「从作业复制」录入第一道题。'"
          @retry="load"
        >
          <div v-if="problems.length" class="ws-table-wrap" tabindex="0" role="region" aria-label="练习题库列表">
            <table class="ws-table is-stackable prob-table">
              <caption class="ws-sr-only">练习题库列表</caption>
              <thead>
                <tr>
                  <th scope="col" class="col-title">题目与标签</th>
                  <th scope="col" class="col-diff">难度</th>
                  <th scope="col" class="col-status">状态</th>
                  <th scope="col" class="col-mode">判题方式</th>
                  <th scope="col" class="col-stat">通过 / 尝试</th>
                  <th scope="col" class="col-actions is-actions">操作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="problem in problems" :key="problem.id">
                  <td data-label="题目与标签" class="title-cell">
                    <strong>{{ problem.title }}</strong>
                    <span v-if="(problem.tags || []).length" class="tag-line">{{ (problem.tags || []).join(' · ') }}</span>
                    <RouterLink
                      v-if="problem.status === 'published' && unreadyMap.has(problem.id)"
                      :to="`/admin/practice/problems/${problem.id}/edit`"
                      class="missing-link"
                    >
                      待补规则：{{ missingRequirementsText(unreadyMap.get(problem.id).missing) || '评分标准或版本' }}
                    </RouterLink>
                  </td>
                  <td data-label="难度">{{ difficultyMeta(problem.difficulty).label }}</td>
                  <td data-label="状态">
                    <span class="prob-status" :class="statusToneClass(problem.status)">
                      {{ problemStatusMeta(problem.status).label }}
                    </span>
                  </td>
                  <td data-label="判题方式">{{ gradingModeMeta(problem.grading_mode).label }}</td>
                  <td data-label="通过 / 尝试" class="is-numeric">
                    <template v-if="problem.total_attempts || problem.distinct_solvers">
                      {{ problem.distinct_solvers ?? 0 }} / {{ problem.total_attempts ?? 0 }}
                    </template>
                    <span v-else class="ws-muted">—</span>
                  </td>
                  <td data-label="操作" class="is-actions">
                    <div class="actions-inner">
                      <button
                        type="button"
                        class="ws-link"
                        @click="router.push(`/admin/practice/problems/${problem.id}/edit`)"
                      >
                        {{ problem.status === 'archived' ? '查看' : '编辑' }}
                      </button>
                      <WsActionMenu
                        v-if="rowMenuItems(problem).length"
                        :items="rowMenuItems(problem)"
                        :label="`更多操作：${problem.title}`"
                        :disabled="busyId === problem.id"
                        trigger-class="ws-icon-btn row-more-btn"
                        @select="onRowMenuSelect(problem, $event)"
                      />
                    </div>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </DashboardAsyncState>

        <WsPagination
          v-if="!listBusy && problems.length"
          :page="page"
          :page-size="PAGE_SIZE"
          :total="total"
          :show-page-size="false"
          aria-label="题库分页"
          total-suffix="道题"
          @change="changePage"
        />
      </template>

      <WsDialog
        :model-value="Boolean(pendingAction)"
        :title="pendingTitle"
        size="confirm"
        :danger="pendingAction?.kind === 'delete' || pendingAction?.kind === 'archive'"
        :busy="Boolean(pendingAction && busyId === pendingAction.problem.id)"
        :close-on-backdrop="false"
        @update:model-value="(val) => !val && !busyId && (pendingAction = null)"
      >
        <p class="confirm-msg">{{ pendingMessage }}</p>
        <template #footer>
          <button
            type="button"
            class="ws-btn"
            data-cancel
            :disabled="Boolean(busyId)"
            @click="pendingAction = null"
          >
            取消
          </button>
          <button
            type="button"
            class="ws-btn"
            :class="pendingAction?.kind === 'delete' ? 'ws-btn-danger' : 'ws-btn-primary'"
            :disabled="Boolean(busyId)"
            @click="confirmPending"
          >
            {{ busyId ? '处理中…' : (pendingAction?.kind === 'delete' ? '删除' : '确认') }}
          </button>
        </template>
      </WsDialog>

      <WsDialog
        :model-value="copyOpen"
        title="从已有作业复制题目"
        size="form"
        :busy="copySaving"
        :close-on-backdrop="false"
        @update:model-value="(val) => !val && closeCopy()"
      >
        <div class="copy-form">
          <div class="ws-field">
            <label for="copy-assignment">选择作业</label>
            <WsSelect
              id="copy-assignment"
              :model-value="copyForm.assignment_id"
              :options="assignmentOptions"
              placeholder="请选择作业"
              aria-label="选择作业"
              :disabled="copySaving"
              empty-text="暂无可用作业"
              @change="onCopyAssignmentChange"
            />
            <button
              v-if="hasMoreAssignments || (!assignmentPage && copyError)"
              type="button"
              class="ws-link load-more-btn"
              :disabled="copyLoading || copySaving"
              @click="loadAssignments"
            >
              {{ assignmentPage ? '加载更多作业' : '重新加载作业' }}
            </button>
          </div>

          <div class="ws-field">
            <label for="copy-question">选择题目</label>
            <WsSelect
              id="copy-question"
              :model-value="copyForm.question_id"
              :options="questionOptions"
              :placeholder="copyForm.assignment_id ? '请选择题目' : '请先选择作业'"
              aria-label="选择题目"
              :disabled="copyLoading || copySaving || !copyForm.assignment_id"
              empty-text="该作业暂无可复制的编程题"
              @change="onCopyQuestionChange"
            />
          </div>

          <div class="ws-field">
            <label for="copy-title">新题名称</label>
            <input
              id="copy-title"
              v-model="copyForm.title"
              :disabled="copySaving"
              maxlength="200"
              class="ws-input"
              type="text"
              placeholder="留空则使用原题目标题"
            />
          </div>

          <p class="ws-alert copy-note">
            创建独立练习草稿，原作业与历史提交不受影响，不会自动发布。请重新核对用例与评分规则后再决定是否发布。
          </p>

          <p v-if="copyLoading" class="ws-help" role="status">正在加载…</p>
          <p v-if="copyError" class="ws-alert is-danger" role="alert">{{ copyError }}</p>
        </div>

        <template #footer>
          <button type="button" class="ws-btn" data-cancel :disabled="copySaving" @click="closeCopy">取消</button>
          <button
            type="button"
            class="ws-btn ws-btn-primary"
            :disabled="copyLoading || copySaving || !copyForm.assignment_id || !copyForm.question_id"
            @click="submitCopy"
          >
            {{ copySaving ? '复制中…' : '复制为草稿' }}
          </button>
        </template>
      </WsDialog>
    </section>
  </AppLayout>
</template>

<style scoped>
.admin-problems { display: flex; flex-direction: column; gap: 18px; }
.preflight-bar { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.tab-count { font-size: 12px; color: var(--ws-muted); }
.ws-tab.is-active .tab-count { color: var(--ws-primary); }

.prob-toolbar { margin-top: 2px; }
.prob-select { width: 152px; flex: none; }
.prob-search { position: relative; width: 250px; max-width: 100%; }
.prob-search-icon {
  position: absolute;
  left: 12px;
  top: 50%;
  transform: translateY(-50%);
  color: var(--ws-muted);
  pointer-events: none;
}
.prob-search-input { padding-left: 34px; }

.prob-table .col-title { width: 38%; }
.prob-table .col-diff { width: 96px; }
.prob-table .col-status { width: 108px; }
.prob-table .col-mode { width: 132px; }
.prob-table .col-stat { width: 124px; }
.prob-table .col-actions { width: 112px; }

.title-cell { white-space: normal; }
.title-cell strong { display: block; font-weight: 600; color: var(--ws-ink); overflow-wrap: anywhere; }
.tag-line { display: block; margin-top: 3px; color: var(--ws-muted); font-size: 12px; }
.missing-link {
  display: inline-block;
  margin-top: 4px;
  color: var(--ws-warning);
  font-size: 12px;
  text-decoration: underline;
  text-underline-offset: 2px;
}
.missing-link:hover { color: var(--ws-danger); }

.prob-status { font-weight: 500; white-space: nowrap; }
.prob-status.is-published { color: var(--ws-primary); }
.prob-status.is-draft { color: var(--ws-warning); }
.prob-status.is-muted { color: var(--ws-muted); }

.actions-inner { display: inline-flex; align-items: center; justify-content: flex-end; gap: 10px; }
:deep(.row-more-btn) { width: 32px; height: 32px; min-width: 32px; min-height: 32px; }

.confirm-msg { margin: 0; color: var(--ws-ink); line-height: 1.65; }
.copy-form { display: flex; flex-direction: column; gap: 16px; }
.load-more-btn { align-self: flex-start; font-size: var(--ws-secondary-size); margin-top: 2px; }
.copy-note {
  margin: 0;
  border-left-color: var(--ws-muted);
  background: var(--ws-surface-subtle);
  color: var(--ws-ink);
}

@media (max-width: 720px) {
  .prob-select { width: calc(50% - 5px); }
  .prob-search { width: 100%; margin-left: 0; }
}
</style>
