<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import PracticePageHeader from '../../components/practice/PracticePageHeader.vue'
import DashboardAsyncState from '../../components/dashboard/DashboardAsyncState.vue'
import DsSelect from '../../components/ui/DsSelect.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import UiStatusPill from '../../components/ui/UiStatusPill.vue'
import StudentPagination from '../../components/student/StudentPagination.vue'
import PracticeNotice from '../../components/practice/PracticeNotice.vue'
import { listErrorVisible, usePracticeLoad } from '../../components/practice/usePracticeLoad.js'
import { COMPLETION_OPTIONS, DIFFICULTY_OPTIONS, difficultyMeta, listOf, queuePositionText, practiceResetTime } from '../../components/practice/practiceHelpers.js'
import { practiceCatalogQuery } from '../../components/practice/practiceNavigation.js'
import { practiceAPI } from '../../api/practice.js'

const route = useRoute(), router = useRouter()
const PAGE_SIZE = 20
const problems = ref([]), total = ref(0), page = ref(1), tags = ref([]), meta = ref({})
const filters = ref({ search: '', difficulty: '', tag: '', completion: 'all' })
let searchTimer
const { loading, error, forbidden, quotaExhausted, load, invalidate } = usePracticeLoad(async ({ isCurrent }) => {
  const res = await practiceAPI.listProblems({
    search: filters.value.search || undefined, difficulty: filters.value.difficulty || undefined,
    tag: filters.value.tag || undefined, completion: filters.value.completion === 'all' ? undefined : filters.value.completion,
    page: page.value, page_size: PAGE_SIZE,
  })
  if (!isCurrent()) return res
  problems.value = listOf(res.data); total.value = Number(res.data?.total ?? problems.value.length)
  meta.value = res.data?.meta || {}
  tags.value = meta.value.available_tags || [...new Set(problems.value.flatMap(item => item.tags || []))].sort()
  return res
})
const pageCount = computed(() => Math.max(1, Math.ceil(total.value / PAGE_SIZE)))
const activeSubmissions = computed(() => meta.value.active_submissions || [])
const hasFilters = computed(() => Boolean(filters.value.search || filters.value.difficulty || filters.value.tag || filters.value.completion !== 'all'))
const emptyTitle = computed(() => hasFilters.value ? '没有符合条件的题目' : '题库暂时没有已发布的题目')
const emptyBody = computed(() => hasFilters.value ? '尝试放宽筛选条件或清空搜索关键词。' : '管理员发布练习题后会显示在这里。')
const statusText = item => ({ solved: '已通过', attempted: '做过未通过' })[item.my_status] || '未开始'

function applyFilters(replace = false) {
  clearTimeout(searchTimer)
  const query = practiceCatalogQuery({ ...filters.value, page: page.value })
  if (JSON.stringify(query) === JSON.stringify(practiceCatalogQuery(route.query))) return load()
  return router[replace ? 'replace' : 'push']({ path: '/student/practice', query })
}
function onSearchInput() {
  invalidate(); clearTimeout(searchTimer); page.value = 1
  searchTimer = setTimeout(() => applyFilters(true), 300)
}
function setFilter(key, value) { filters.value[key] = value; page.value = 1; applyFilters() }
function clearFilters() { filters.value = { search: '', difficulty: '', tag: '', completion: 'all' }; page.value = 1; applyFilters() }
function changePage(next) { page.value = next; applyFilters() }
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
onBeforeUnmount(() => clearTimeout(searchTimer))
</script>

<template>
  <AppLayout content-mode="list">
    <section class="student-practice practice-center">
      <PracticePageHeader title="练习题库" description="从一道题开始，在练习中掌握 Python。">
        <span class="catalog-count">共 <strong>{{ total }}</strong> 道题</span>
      </PracticePageHeader>
      <PracticeNotice v-if="forbidden" tone="danger" title="权限不足" assertive>仅学生账号可以使用自主练习，请联系管理员确认账号角色。</PracticeNotice>
      <PracticeNotice v-else-if="quotaExhausted" tone="warning" title="今日额度已用完" assertive>今日提交额度或 AI 预算已用尽，配额在本地时间 {{ practiceResetTime() }} 重置后可重试；你仍可浏览题目与历史反馈。</PracticeNotice>
      <PracticeNotice v-for="item in activeSubmissions" :key="item.id" :tone="item.grading_status === 'queued' ? 'warning' : 'info'"
        :title="`《${item.problem_title}》${item.grading_status === 'queued' ? queuePositionText(item) : '判题中'}`">
        <RouterLink :to="{ path: `/student/practice/submissions/${item.id}`, query: { ...practiceCatalogQuery(route.query), from: 'catalog' } }">查看进度</RouterLink>
      </PracticeNotice>
      <div v-if="!forbidden" class="practice-surface catalog-panel">
        <form class="catalog-filters" role="search" @submit.prevent="page = 1; applyFilters()">
          <label class="searchbox catalog-search"><AppIcon name="search" :size="16" /><input v-model="filters.search" type="search" maxlength="100" class="input" placeholder="搜索题目或关键词" aria-label="搜索练习题" @input="onSearchInput" /></label>
          <DsSelect :model-value="filters.difficulty" aria-label="按难度筛选" host-class="catalog-select" @update:model-value="setFilter('difficulty', $event)"><option v-for="item in DIFFICULTY_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option></DsSelect>
          <DsSelect :model-value="filters.completion" aria-label="按完成状态筛选" host-class="catalog-select" @update:model-value="setFilter('completion', $event)"><option v-for="item in COMPLETION_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option></DsSelect>
          <DsSelect :model-value="filters.tag" aria-label="按标签筛选" host-class="catalog-select" @update:model-value="setFilter('tag', $event)"><option value="">全部知识点</option><option v-for="tag in tags" :key="tag" :value="tag">{{ tag }}</option></DsSelect>
          <button v-if="hasFilters" type="button" class="btn-ghost" @click="clearFilters">清空筛选</button>
        </form>
        <DashboardAsyncState :loading="loading" :error="listErrorVisible(error, forbidden)" :empty="!problems.length" :empty-title="emptyTitle" :empty-body="emptyBody" @retry="load">
          <table v-if="problems.length" class="problem-table">
            <caption class="sr-only">练习题目列表</caption>
            <thead><tr><th scope="col">题目 / 知识点</th><th scope="col">难度</th><th scope="col">我的状态</th><th scope="col">最高分</th><th scope="col">通过人数</th><th scope="col"><span class="sr-only">操作</span></th></tr></thead>
            <tbody><tr v-for="problem in problems" :key="problem.id" class="problem-row" :class="{ 'is-solved': problem.my_status === 'solved' }">
              <td class="problem-identity"><button type="button" class="problem-title" @click="openProblem(problem)"><span class="problem-number">{{ problem.id }}.</span>{{ problem.title }}</button><div class="problem-tags"><span v-for="tag in problem.tags || []" :key="tag" class="practice-tag">{{ tag }}</span></div></td>
              <td class="problem-difficulty"><UiStatusPill :tone="difficultyMeta(problem.difficulty).tone" :label="difficultyMeta(problem.difficulty).label" /></td>
              <td class="problem-status"><span :class="{ 'status-solved': problem.my_status === 'solved' }">{{ statusText(problem) }}</span></td>
              <td class="problem-score mono"><span class="mobile-label">最高分 </span>{{ problem.my_best_score ?? '—' }}</td>
              <td class="problem-solvers mono"><span class="mobile-label">通过 </span>{{ problem.distinct_solvers ?? 0 }}<span class="mobile-label"> 人</span></td>
              <td class="problem-action"><button type="button" class="btn-outline" @click="openProblem(problem)">{{ problem.my_status === 'solved' ? '再次练习' : problem.my_status === 'attempted' ? '继续练习' : '开始作答' }}<AppIcon name="arrow-right" :size="14" /></button></td>
            </tr></tbody>
          </table>
        </DashboardAsyncState>
        <div v-if="!loading && problems.length" class="catalog-footer"><span class="practice-muted">每页 {{ PAGE_SIZE }} 题 · 共 {{ total }} 题</span><StudentPagination v-if="pageCount > 1" :current-page="page" :page-count="pageCount" :total="total" :page-size="PAGE_SIZE" @change="changePage" /></div>
      </div>
      <p class="practice-muted catalog-note">练习成绩与排名仅用于自主训练，不计入课程总评。</p>
    </section>
  </AppLayout>
</template>

<style scoped>
.catalog-count { font-size: var(--text-sm); color: var(--muted); }
.catalog-count strong { color: var(--fg); font-size: var(--text-xl); margin-inline: var(--space-1); }
.catalog-filters { display: flex; gap: var(--space-3); flex-wrap: wrap; padding: var(--space-4); border-bottom: 1px solid var(--border); align-items: center; }
.catalog-search { flex: 1 1 260px; min-width: 0; }
.catalog-select { flex: 0 1 140px; min-width: 120px; }
.problem-table { width: 100%; border-collapse: collapse; font-size: var(--text-sm); }
.problem-table th { padding: var(--space-3) var(--space-4); color: var(--muted); font-size: var(--text-xs); font-weight: 500; text-align: left; background: var(--surface-sunken); }
.problem-table td { padding: var(--space-4); border-top: 1px solid var(--border); vertical-align: middle; }
.problem-row:hover { background: var(--accent-faint); }
.problem-identity { width: 42%; }
.problem-title { padding: 0; display: inline; border: 0; background: transparent; text-align: left; font-weight: 600; color: var(--fg); line-height: 1.7; overflow-wrap: anywhere; cursor: pointer; }
.problem-title:hover { color: var(--accent); }
.problem-number { font-weight: 400; color: var(--faint); margin-right: var(--space-2); }
.problem-tags { display: flex; gap: var(--space-1); flex-wrap: wrap; margin-top: var(--space-2); }
.problem-status { color: var(--muted); }
.status-solved { color: var(--accent); font-weight: 600; }
.problem-action { text-align: right; white-space: nowrap; }
.problem-action button { gap: var(--space-2); }
.mobile-label { display: none; }
.catalog-footer { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: var(--space-3); padding: var(--space-4); border-top: 1px solid var(--border); }
.catalog-note { margin: 0; }
@media (max-width: 640px) {
  .catalog-filters { gap: var(--space-2); padding: var(--space-3); }
  .catalog-search { flex-basis: 100%; }
  .catalog-select { flex: 1 1 130px; }
  .problem-table thead { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
  .problem-table tbody { display: block; }
  .problem-row { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); padding: var(--space-4); gap: var(--space-3); border-bottom: 1px solid var(--border); }
  .problem-table td { display: block; padding: 0; border: 0; min-width: 0; }
  .problem-table .problem-identity { grid-column: 1 / -1; width: auto; }
  .problem-status { text-align: right; }
  .problem-action { grid-column: 1 / -1; text-align: left; }
  .mobile-label { display: inline; color: var(--muted); }
}
</style>
