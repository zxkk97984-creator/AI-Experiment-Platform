<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import ExperimentCatalog from '../../components/student/ExperimentCatalog.vue'
import { experimentsAPI } from '../../api/experiments.js'
import { createLatestRequestGuard } from '../../utils/latestRequest.js'

const router = useRouter()

const items = ref([])
const summary = ref({ total: 0, not_started: 0, started: 0, submitted: 0, graded: 0 })
const loading = ref(true)
const failed = ref(false)
const searchInput = ref('')
const query = ref('')
const activeStatus = ref('')
const sortBy = ref('default')
const page = ref(1)
const pageSize = 10
const total = ref(0)
let searchTimer = null
const requestGuard = createLatestRequestGuard()

const summaryItems = computed(() => [
  { key: 'started', label: '进行中', value: summary.value.started },
  { key: 'not_started', label: '未开始', value: summary.value.not_started },
  { key: 'submitted', label: '已提交', value: summary.value.submitted },
  { key: 'graded', label: '已评分', value: summary.value.graded },
  { key: 'total', label: '实验总数', value: summary.value.total },
])

const pageCount = computed(() => Math.max(1, Math.ceil(total.value / pageSize)))

async function loadCatalog() {
  const sequence = requestGuard.begin()
  loading.value = true
  failed.value = false
  try {
    const response = await experimentsAPI.listStudentCatalog({
      q: query.value || undefined,
      status: activeStatus.value || undefined,
      sort: sortBy.value,
      page: page.value,
      page_size: pageSize,
    })
    if (!requestGuard.isLatest(sequence)) return
    const data = response.data
    items.value = data.items || []
    summary.value = data.summary || summary.value
    total.value = data.total || 0
    if (page.value > Math.max(1, Math.ceil(total.value / pageSize))) {
      page.value = Math.max(1, Math.ceil(total.value / pageSize))
    }
  } catch {
    if (!requestGuard.isLatest(sequence)) return
    items.value = []
    failed.value = true
  } finally {
    if (requestGuard.isLatest(sequence)) loading.value = false
  }
}

function selectStatus(value) {
  if (activeStatus.value === value) return
  activeStatus.value = value
  page.value = 1
}

function goToPage(value) {
  const nextPage = Math.min(Math.max(value, 1), pageCount.value)
  if (nextPage !== page.value) page.value = nextPage
}

function enterExperiment(module) {
  router.push(`/student/experiments/${module.id}${module.offering_id ? `?offering_id=${module.offering_id}` : ''}`)
}

watch(searchInput, (value) => {
  clearTimeout(searchTimer)
  searchTimer = setTimeout(() => {
    const nextQuery = value.trim()
    if (query.value === nextQuery) return
    query.value = nextQuery
    page.value = 1
    loadCatalog()
  }, 350)
})

watch([activeStatus, sortBy, page], loadCatalog)

onMounted(loadCatalog)
onBeforeUnmount(() => { clearTimeout(searchTimer); requestGuard.invalidate() })
</script>

<template>
  <AppLayout content-mode="list">
    <div class="experiment-page">
      <header class="page-head">
        <div>
          <h1>实验模块</h1>
          <p>进入在线实验环境，动手实践编程与数据分析</p>
        </div>
      </header>

      <section class="summary-panel" aria-label="实验状态汇总">
        <div
          v-for="stat in summaryItems"
          :key="stat.key"
          class="summary-item"
          :class="`summary-item--${stat.key}`"
        >
          <span class="summary-copy">
            <span class="summary-label">{{ stat.label }}</span>
            <span class="summary-value"><strong>{{ stat.value }}</strong><small>个模块</small></span>
          </span>
        </div>
      </section>

      <ExperimentCatalog
        :items="items"
        :loading="loading"
        :failed="failed"
        :total="total"
        :page="page"
        :page-count="pageCount"
        :active-status="activeStatus"
        :query="searchInput"
        :sort-by="sortBy"
        :summary="summary"
        @retry="loadCatalog"
        @page="goToPage"
        @open="enterExperiment"
        @update:query="searchInput = $event"
        @update:sort-by="sortBy = $event"
        @select-status="selectStatus"
      />
    </div>
  </AppLayout>
</template>

<style scoped>
.experiment-page { display: flex; flex-direction: column; gap: var(--space-5); color: var(--fg); }
.page-head h1 { margin: 0 0 6px; font-family: var(--font-display); font-size: var(--text-3xl); font-weight: 600; line-height: var(--lh-tight); letter-spacing: -0.01em; }
.page-head p { margin: 0; color: var(--muted); font-size: var(--text-md); }
.summary-panel { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); padding: var(--space-5) 0; background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius-lg); }
.summary-item { min-width: 0; padding: 4px 24px; }
.summary-item + .summary-item { border-left: 1px solid var(--border); }
.summary-copy { display: flex; min-width: 0; flex-direction: column; gap: 12px; }
.summary-label { color: var(--muted); font-size: var(--text-base); }
.summary-value { display: flex; align-items: baseline; flex-wrap: wrap; gap: 8px; }
.summary-value strong { font-family: var(--font-mono); font-size: var(--text-3xl); font-weight: 600; line-height: 1.2; font-variant-numeric: tabular-nums; }
.summary-value small { color: var(--muted); font-size: var(--text-xs); font-weight: 400; }
.summary-item--started .summary-label, .summary-item--started strong { color: var(--accent); }

@media (max-width: 1024px) {
  .summary-item { padding-inline: 16px; }
}
@media (max-width: 560px) {
  .experiment-page { gap: var(--space-4); }
  .summary-panel { grid-template-columns: repeat(2, minmax(0, 1fr)); padding: 0; }
  .summary-item { padding: 16px; }
  .summary-item:nth-child(odd) { border-left: 0; }
  .summary-item:nth-child(n + 3) { border-top: 1px solid var(--border); }
  .summary-item:last-child { grid-column: 1 / -1; }
}
</style>
