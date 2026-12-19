<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import PracticePageHeader from '../../components/practice/PracticePageHeader.vue'
import PracticeNavigation from '../../components/practice/PracticeNavigation.vue'
import DashboardAsyncState from '../../components/dashboard/DashboardAsyncState.vue'
import DsSelect from '../../components/ui/DsSelect.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import PracticeNotice from '../../components/practice/PracticeNotice.vue'
import WsPagination from '../../components/workspace/WsPagination.vue'
import { listErrorVisible, usePracticeLoad } from '../../components/practice/usePracticeLoad.js'
import {
  COMPLETION_OPTIONS, DIFFICULTY_OPTIONS, difficultyMeta, listOf, queuePositionText,
} from '../../components/practice/practiceHelpers.js'
import { extractApiQuotaResetAt, practiceCatalogQuery } from '../../components/practice/practiceNavigation.js'
import { practiceAPI } from '../../api/practice.js'
import { useAuthStore } from '../../stores/auth.js'
import { formatDateTime } from '../../utils/format.js'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()

const pageSize = ref(20)
const problems = ref([])
const total = ref(0)
const page = ref(1)
const tags = ref([])
const meta = ref({})
const filters = ref({ search: '', difficulty: '', tag: '', completion: 'all' })
const quotaResetAt = ref(null)
let searchTimer
let composing = false

const { loading, error, forbidden, quotaExhausted, load, invalidate } = usePracticeLoad(async ({ isCurrent }) => {
  const res = await practiceAPI.listProblems({
    search: filters.value.search || undefined,
    difficulty: filters.value.difficulty || undefined,
    tag: filters.value.tag || undefined,
    completion: filters.value.completion === 'all' ? undefined : filters.value.completion,
    page: page.value,
    page_size: pageSize.value,
  })
  if (!isCurrent()) return res
  problems.value = listOf(res.data)
  total.value = Number(res.data?.total ?? problems.value.length)
  meta.value = res.data?.meta || {}
  quotaResetAt.value = extractApiQuotaResetAt(meta.value, res.data)
  tags.value = meta.value.available_tags || [...new Set(problems.value.flatMap(item => item.tags || []))].sort()
  return res
})

// Handle both object payloads (mock/detail) and numeric submission IDs (backend /practice/problems).
const activeSubmissions = computed(() => {
  const raw = meta.value.active_submissions || []
  return raw
    .map((item) => {
      if (typeof item === 'number' || typeof item === 'string') {
        const id = Number(item)
        if (!Number.isSafeInteger(id) || id <= 0) return null
        return { id, problem_title: '', grading_status: 'queued', queue_position: null, compact: true }
      }
      if (item && typeof item === 'object' && item.id != null) {
        return { ...item, compact: false }
      }
      return null
    })
    .filter(Boolean)
})

const quotaSummary = computed(() => {
  const limit = Number(meta.value.quota?.limit)
  const used = Number(meta.value.quota?.used)
  if (!Number.isFinite(limit) || limit <= 0) return ''
  return `今日已提交 ${Number.isFinite(used) ? used : 0} / ${limit} 次`
})

const queueSummary = computed(() => {
  const queued = Number(meta.value.queue?.queued)
  const running = Number(meta.value.queue?.running)
  if (!Number.isFinite(queued) && !Number.isFinite(running)) return ''
  if ((queued || 0) <= 0 && (running || 0) <= 0) return ''
  return `练习独立队列：排队 ${Number.isFinite(queued) ? queued : 0} / 判题中 ${Number.isFinite(running) ? running : 0}`
})

const hasFilters = computed(() => Boolean(
  filters.value.search || filters.value.difficulty || filters.value.tag || filters.value.completion !== 'all',
))
const emptyTitle = computed(() => (hasFilters.value ? '没有符合条件的题目' : '题库暂时没有已发布的题目'))
const emptyBody = computed(() => (hasFilters.value ? '尝试放宽筛选条件或清空搜索关键词。' : '管理员发布练习题后会显示在这里。'))

function statusText(item) {
  if (item.my_status === 'solved') return '已通过'
  if (item.my_status === 'attempted') return '做过未通过'
  return '未尝试'
}

function statusClass(item) {
  if (item.my_status === 'solved') return 'is-solved'
  if (item.my_status === 'attempted') return 'is-attempted'
  return ''
}

function difficultyClass(value) {
  if (value === 'easy') return 'is-easy'
  if (value === 'medium') return 'is-medium'
  if (value === 'hard') return 'is-hard'
  return ''
}

function actionLabel(problem) {
  if (problem.my_status === 'solved') return '再做一次'
  if (problem.my_status === 'attempted') return '继续练习'
  return '开始练习'
}

function activeNoticeTitle(item) {
  if (item.compact) return `提交 #${item.id} 正在练习独立队列判题中`
  const title = item.problem_title ? `《${item.problem_title}》` : `提交 #${item.id} `
  return `${title}${item.grading_status === 'queued' ? (queuePositionText(item) || '排队中') : '判题中'}`
}

function applyFilters(replace = false) {
  clearTimeout(searchTimer)
  const query = practiceCatalogQuery({ ...filters.value, page: page.value })
  if (JSON.stringify(query) === JSON.stringify(practiceCatalogQuery(route.query))) return load()
  return router[replace ? 'replace' : 'push']({ path: '/student/practice', query })
}

function onSearchInput() {
  if (composing) return
  invalidate()
  clearTimeout(searchTimer)
  page.value = 1
  searchTimer = setTimeout(() => applyFilters(true), 250)
}

function onCompositionStart() {
  composing = true
}

function onCompositionEnd() {
  composing = false
  onSearchInput()
}

function setFilter(key, value) {
  filters.value[key] = value
  page.value = 1
  applyFilters()
}

function clearFilters() {
  filters.value = { search: '', difficulty: '', tag: '', completion: 'all' }
  page.value = 1
  applyFilters()
}

function changePage(next) {
  page.value = next
  applyFilters()
}

function changePageSize(next) {
  pageSize.value = next
  page.value = 1
  applyFilters(true)
}

function openProblem(problem) {
  router.push({ path: `/student/practice/problems/${problem.id}`, query: practiceCatalogQuery(route.query) })
}

watch(() => route.fullPath, () => {
  clearTimeout(searchTimer)
  const query = practiceCatalogQuery(route.query)
  filters.value = { search: '', difficulty: '', tag: '', completion: 'all', ...query }
  page.value = Number(query.page || 1)
  load()
}, { immediate: true })

watch(() => [auth.user?.id ?? null, auth.role], ([nextId, nextRole], [prevId, prevRole]) => {
  if (nextId !== prevId || nextRole !== prevRole) {
    clearTimeout(searchTimer)
    problems.value = []
    total.value = 0
    tags.value = []
    meta.value = {}
    quotaResetAt.value = null
    if (nextId != null) load()
  }
})

onBeforeUnmount(() => clearTimeout(searchTimer))
</script>

<template>
  <AppLayout content-mode="list">
    <template #sidebar="{ dismiss }">
      <PracticeNavigation
        mode="sidebar"
        :tags="tags"
        :active-tag="filters.tag"
        @select-tag="tag => { setFilter('tag', tag === filters.tag ? '' : tag); dismiss() }"
        @navigate="dismiss"
      />
    </template>

    <section class="ws-page practice-center">
      <PracticePageHeader title="练习题库">
        <template #description>
          <span>全平台公共题库</span>
          <span class="sub-sep" aria-hidden="true">/</span>
          <span>练习不计入课程总评</span>
        </template>
        <RouterLink to="/student/practice/mine" class="ws-btn">
          我的记录
          <AppIcon name="chevron-right" :size="15" aria-hidden="true" />
        </RouterLink>
      </PracticePageHeader>

      <PracticeNotice v-if="forbidden" tone="danger" title="权限不足" assertive>
        仅学生账号可以使用自主练习，请联系管理员确认账号角色。
      </PracticeNotice>

      <PracticeNotice v-else-if="quotaExhausted" tone="warning" title="今日额度已用完" assertive>
        今日提交额度或 AI 预算已用尽<template v-if="quotaResetAt">，下次重置时间 {{ formatDateTime(quotaResetAt) }}</template>；你仍可浏览题目与历史反馈。
      </PracticeNotice>

      <PracticeNotice
        v-for="item in activeSubmissions"
        :key="item.id"
        :tone="item.grading_status === 'queued' ? 'warning' : 'info'"
        :title="activeNoticeTitle(item)"
      >
        <RouterLink
          class="ws-link"
          :to="{ path: `/student/practice/submissions/${item.id}`, query: { ...practiceCatalogQuery(route.query), from: 'catalog' } }"
        >
          查看进度
        </RouterLink>
      </PracticeNotice>

      <template v-if="!forbidden">
        <div class="catalog-tabs-row">
          <nav class="ws-tabs" role="tablist" aria-label="按完成状态筛选">
            <button
              v-for="option in COMPLETION_OPTIONS"
              :key="option.value"
              type="button"
              class="ws-tab"
              :class="{ 'is-active': filters.completion === option.value }"
              role="tab"
              :aria-selected="filters.completion === option.value"
              @click="setFilter('completion', option.value)"
            >
              {{ option.label }}
            </button>
          </nav>
          <p v-if="quotaSummary || queueSummary" class="catalog-runtime-meta">
            <span v-if="quotaSummary">{{ quotaSummary }}</span>
            <span v-if="quotaSummary && queueSummary" class="sub-sep" aria-hidden="true">·</span>
            <span v-if="queueSummary">{{ queueSummary }}</span>
          </p>
        </div>

        <form class="ws-toolbar catalog-filters" role="search" @submit.prevent="page = 1; applyFilters()">
          <DsSelect
            :model-value="filters.difficulty"
            aria-label="按难度筛选"
            host-class="catalog-select"
            @update:model-value="setFilter('difficulty', $event)"
          >
            <option v-for="item in DIFFICULTY_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
          </DsSelect>

          <DsSelect
            :model-value="filters.tag"
            aria-label="按标签筛选"
            host-class="catalog-select"
            @update:model-value="setFilter('tag', $event)"
          >
            <option value="">全部知识点</option>
            <option v-for="tag in tags" :key="tag" :value="tag">{{ tag }}</option>
          </DsSelect>

          <button v-if="hasFilters" type="button" class="ws-btn ws-btn-text ws-btn-sm" @click="clearFilters">
            清空筛选
          </button>

          <label class="ws-toolbar-end catalog-search">
            <AppIcon name="search" :size="16" class="catalog-search-icon" aria-hidden="true" />
            <input
              v-model="filters.search"
              type="search"
              maxlength="100"
              class="ws-input catalog-search-input"
              placeholder="题目或关键词"
              aria-label="搜索练习题"
              @input="onSearchInput"
              @compositionstart="onCompositionStart"
              @compositionend="onCompositionEnd"
            />
          </label>
        </form>

        <DashboardAsyncState
          :loading="loading"
          :error="listErrorVisible(error, forbidden)"
          :empty="!problems.length"
          :empty-title="emptyTitle"
          :empty-body="emptyBody"
          @retry="load"
        >
          <div v-if="problems.length" class="ws-table-wrap">
            <table class="ws-table is-stackable problem-table">
              <caption class="ws-sr-only">练习题目列表</caption>
              <thead>
                <tr>
                  <th scope="col" class="col-identity">题目与知识点</th>
                  <th scope="col" class="col-difficulty">难度</th>
                  <th scope="col" class="col-status">我的状态</th>
                  <th scope="col" class="col-score">最高分</th>
                  <th scope="col" class="col-solvers">通过人数</th>
                  <th scope="col" class="col-action">操作</th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="problem in problems"
                  :key="problem.id"
                  class="problem-row"
                  :class="{ 'is-solved': problem.my_status === 'solved' }"
                >
                  <td class="problem-identity" data-label="题目">
                    <button type="button" class="problem-title" @click="openProblem(problem)">
                      {{ problem.title }}
                    </button>
                    <p v-if="(problem.tags || []).length" class="problem-tags">
                      {{ problem.tags.join(' · ') }}
                    </p>
                  </td>
                  <td data-label="难度">
                    <span class="problem-difficulty" :class="difficultyClass(problem.difficulty)">
                      {{ difficultyMeta(problem.difficulty).label }}
                    </span>
                  </td>
                  <td data-label="我的状态">
                    <span class="problem-status" :class="statusClass(problem)">
                      {{ statusText(problem) }}
                    </span>
                  </td>
                  <td class="is-numeric" data-label="最高分">
                    {{ problem.my_best_score ?? '—' }}
                  </td>
                  <td class="is-numeric" data-label="通过人数">
                    {{ problem.distinct_solvers ?? 0 }} 人
                  </td>
                  <td class="problem-action is-actions" data-label="操作">
                    <button type="button" class="ws-link" @click="openProblem(problem)">
                      {{ actionLabel(problem) }}
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </DashboardAsyncState>

        <WsPagination
          v-if="!loading && problems.length"
          :page="page"
          :page-size="pageSize"
          :total="total"
          :page-size-options="[10, 20, 50]"
          total-suffix="道题"
          aria-label="练习题库分页"
          @change="changePage"
          @size-change="changePageSize"
        />

        <p class="catalog-note">
          练习成绩与排名独立于课程总评，判题使用独立队列，不与课程作业或考试混用。
        </p>
      </template>
    </section>
  </AppLayout>
</template>

<style scoped>
.practice-center {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.practice-center :deep(.practice-notice) {
  border: 0;
  border-left: 3px solid var(--ws-border-strong);
  border-radius: var(--ws-radius);
  padding: 12px 16px;
  background: var(--ws-surface-subtle);
}

.practice-center :deep(.practice-notice.is-warning) {
  border-left-color: #b67b25;
  background: var(--ws-warning-bg);
}

.practice-center :deep(.practice-notice.is-danger) {
  border-left-color: var(--ws-danger);
  background: var(--ws-danger-bg);
}

.practice-center :deep(.practice-notice.is-info) {
  border-left-color: var(--ws-info);
  background: var(--ws-info-bg);
}

.sub-sep {
  color: var(--ws-border-strong);
}

.catalog-tabs-row {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.catalog-runtime-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 8px;
  margin: 0;
  color: var(--ws-muted);
  font-size: 13px;
  font-variant-numeric: tabular-nums;
}

.catalog-filters {
  gap: 12px;
}

.catalog-select {
  width: 152px;
  flex: 0 0 auto;
}

.catalog-search {
  position: relative;
  display: flex;
  align-items: center;
  width: 248px;
  max-width: 100%;
}

.catalog-search-icon {
  position: absolute;
  left: 12px;
  color: var(--ws-muted);
  pointer-events: none;
}

.catalog-search-input {
  padding-left: 36px;
}

.col-identity { width: 42%; }
.col-difficulty { width: 11%; }
.col-status { width: 13%; }
.col-score { width: 11%; }
.col-solvers { width: 12%; }
.col-action { width: 11%; text-align: right; }

.problem-table thead th.col-action {
  text-align: right;
}

.problem-table tbody td {
  height: 64px;
}

.problem-title {
  display: inline;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--ws-ink);
  font-size: 14px;
  font-weight: 600;
  line-height: 1.5;
  text-align: left;
  overflow-wrap: anywhere;
}

.problem-title:hover {
  color: var(--ws-primary);
}

.problem-tags {
  margin: 3px 0 0;
  color: var(--ws-muted);
  font-size: 12px;
  line-height: 1.45;
  overflow-wrap: anywhere;
}

.problem-difficulty {
  color: var(--ws-ink);
  font-size: 13px;
}

.problem-difficulty.is-hard {
  color: var(--ws-danger);
}

.problem-status {
  color: var(--ws-muted);
  font-size: 13px;
}

.problem-status.is-solved {
  color: var(--ws-primary);
  font-weight: 500;
}

.problem-status.is-attempted {
  color: var(--ws-warning);
  font-weight: 500;
}

.catalog-note {
  margin: 0;
  color: var(--ws-muted);
  font-size: 12px;
  line-height: 1.6;
}

@media (max-width: 720px) {
  .catalog-select {
    flex: 1 1 140px;
    width: auto;
  }
  .catalog-search {
    width: 100%;
    margin-left: 0;
  }
}
</style>
