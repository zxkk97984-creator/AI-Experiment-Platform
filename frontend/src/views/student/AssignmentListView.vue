<script setup>
// 学生作业列表（S13）：只展示作业，不与考试、实验混合。
// 作业与课程来自既有 API；课程加载失败时仍保留作业列表。
// 仅当全部题目均有正式提交时才视为已完成；自测不计为提交；无截止与已截止明确区分。

import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import AppLayout from '../../components/layout/AppLayout.vue'
import DashboardAsyncState from '../../components/dashboard/DashboardAsyncState.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import StudentPagination from '../../components/student/StudentPagination.vue'
import { assignmentsAPI } from '../../api/assignments.js'
import { coursesAPI } from '../../api/courses.js'
import { useStudentContext } from '../../stores/studentContext.js'
import { fetchAllPages } from '../../utils/pagination.js'
import { normalizeAssignmentTask, taskStatus } from '../../utils/studentUi.js'
import { positiveRouteId } from '../../utils/taskEditorNavigation.js'
import { createLatestRequestGuard } from '../../utils/latestRequest.js'

const route = useRoute()
const router = useRouter()
const studentContext = useStudentContext()
const requests = createLatestRequestGuard()

const DAY = 86400000
const tasks = ref([])
const courseMap = ref({})
const loading = ref(true)
const error = ref(false)
const page = ref(1)
const pageSize = 10

const filters = reactive({
  status: 'all',
  courseId: positiveRouteId(route?.query?.course_id) || '',
  offeringId: positiveRouteId(route?.query?.offering_id) || '',
  query: '',
  time: 'all',
  sort: 'due',
})

const timeFmt = new Intl.DateTimeFormat('zh-CN', {
  month: 'numeric',
  day: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  hour12: false,
})

// 状态计数、表格与时间筛选使用同一时刻，跨截止点或从后台返回时一起更新。
const now = ref(Date.now())
let clock
function refreshTime() { now.value = Date.now() }

function toNonNegativeInt(value) {
  if (value == null) return null
  const num = Number(value)
  return Number.isInteger(num) && num >= 0 ? num : null
}

function enrichAssignmentTask(item, map, t) {
  const base = normalizeAssignmentTask(item, map, t)
  const questionCount = toNonNegativeInt(item?.question_count)
  const submittedCount = toNonNegativeInt(item?.submitted_count)
  // 若后端提供题目总数与正式提交题数，仅在全部题目均已正式提交时视为已完成。
  const allSubmitted = questionCount != null
    ? (questionCount > 0 && submittedCount != null && submittedCount >= questionCount)
    : base.submitted
  const course = map?.[base.courseId]
  return {
    ...base,
    submitted: allSubmitted,
    questionCount,
    submittedCount,
    graded: Boolean(item?.is_graded || item?.status_label === 'graded'),
    offeringId: item?.offering_id ?? null,
    className: item?.class_name || item?.offering_name || '',
    courseTitle: base.courseTitle || item?.course_title || course?.title || '',
  }
}

async function loadAssignments() {
  const sequence = requests.begin()
  const termId = studentContext.listTermId.value
  loading.value = true
  error.value = false
  if (termId === null) return
  const [aRes, cRes] = await Promise.allSettled([
    fetchAllPages((params) => assignmentsAPI.list({ ...params, academic_term_id: termId })),
    fetchAllPages((params) => coursesAPI.list(params)),
  ])
  if (!requests.isLatest(sequence)) return
  const courses = cRes.status === 'fulfilled' ? cRes.value : []
  courseMap.value = Object.fromEntries(courses.map((c) => [c.id, c]))

  refreshTime()
  const flat = []
  const t = now.value
  if (aRes.status === 'fulfilled') {
    for (const item of aRes.value) {
      flat.push(enrichAssignmentTask(item, courseMap.value, t))
    }
  }
  // 无法生成合法路由的作业直接丢弃，不渲染死链接
  tasks.value = flat.filter((task) => task.route)
  error.value = aRes.status !== 'fulfilled'
  loading.value = false
}

const scopedTasks = computed(() => tasks.value.filter(task => (
  (!filters.courseId || String(task.courseId) === filters.courseId)
  && (!filters.offeringId || String(task.offeringId) === filters.offeringId)
)))

const statusCounts = computed(() => {
  const counts = { all: scopedTasks.value.length, pending: 0, overdue: 0, submitted: 0 }
  const t = now.value
  for (const task of scopedTasks.value) {
    const s = taskStatus(task, t)
    if (s === 'overdue') counts.overdue++
    else if (s === 'submitted') counts.submitted++
    else counts.pending++
  }
  return counts
})

// 优先显示最近将截止的待办；只剩逾期时，标明最近错过的截止时间。
const nearestDeadline = computed(() => {
  const t = now.value
  let next = null
  let missed = null
  for (const task of scopedTasks.value) {
    if (task.submitted || task.dueAt == null) continue
    if (task.dueAt >= t) next = Math.min(next ?? Infinity, task.dueAt)
    else missed = Math.max(missed ?? -Infinity, task.dueAt)
  }
  return next ?? missed
})

const filteredTasks = computed(() => {
  let list = scopedTasks.value
  const t = now.value
  if (filters.status !== 'all') list = list.filter((task) => taskStatus(task, t) === filters.status)
  const query = filters.query.trim().toLowerCase()
  if (query) list = list.filter((task) => task.title.toLowerCase().includes(query))
  if (filters.time === 'today') {
    const start = new Date(t)
    start.setHours(0, 0, 0, 0)
    const end = new Date(start)
    end.setDate(start.getDate() + 1)
    list = list.filter((task) => task.dueAt != null && task.dueAt >= start.getTime() && task.dueAt < end.getTime())
  } else if (filters.time === 'week') {
    list = list.filter((task) => task.dueAt != null && task.dueAt >= t && task.dueAt < t + 7 * DAY)
  } else if (filters.time === 'ended') {
    list = list.filter((task) => task.dueAt != null && task.dueAt < t)
  } else if (filters.time === 'none') {
    list = list.filter((task) => task.dueAt == null)
  }
  if (filters.sort === 'due') {
    list = [...list].sort((a, b) => (a.dueAt ?? Infinity) - (b.dueAt ?? Infinity))
  } else if (filters.sort === 'course') {
    list = [...list].sort((a, b) => (a.courseTitle || '').localeCompare(b.courseTitle || ''))
  } else if (filters.sort === 'title') {
    list = [...list].sort((a, b) => a.title.localeCompare(b.title))
  }
  return list
})

const pageCount = computed(() => Math.max(1, Math.ceil(filteredTasks.value.length / pageSize)))
const paginatedTasks = computed(() => {
  const start = (page.value - 1) * pageSize
  return filteredTasks.value.slice(start, start + pageSize)
})

const courseOptions = computed(() => {
  const seen = new Map()
  for (const task of tasks.value) {
    if (task.courseId != null) {
      const label = task.courseTitle || `课程 #${task.courseId}`
      seen.set(String(task.courseId), label)
    }
  }
  return [...seen.entries()].map(([id, title]) => ({ id, title }))
})

const scopeTermLabel = computed(() => studentContext.currentTerm.value?.name || '本学期')
const scopeCourseLabel = computed(() => {
  if (!filters.courseId) return '全部课程'
  return courseOptions.value.find((c) => c.id === filters.courseId)?.title
    || studentContext.currentCourse.value?.title
    || `课程 #${filters.courseId}`
})

const activeTabLabel = computed(() => {
  if (filters.status === 'pending') return '待办作业'
  if (filters.status === 'overdue') return '逾期作业'
  if (filters.status === 'submitted') return '已完成作业'
  return '全部作业'
})

const hasActiveFilters = computed(() => Boolean(
  filters.status !== 'all' || filters.courseId || filters.offeringId || filters.query.trim() || filters.time !== 'all' || filters.sort !== 'due',
))

function isPartial(task) {
  return task.questionCount != null && task.questionCount > 0
    && task.submittedCount != null && task.submittedCount > 0
    && task.submittedCount < task.questionCount
}

function progressText(task) {
  const s = taskStatus(task, now.value)
  if (isPartial(task)) {
    const ratio = `已提交 ${task.submittedCount} / ${task.questionCount} 题`
    return s === 'overdue' ? `${ratio} · 已截止` : ratio
  }
  if (s === 'submitted') {
    if (task.questionCount != null && task.questionCount > 0 && task.submittedCount != null) {
      return `已提交 ${task.submittedCount} / ${task.questionCount} 题`
    }
    return task.graded ? '已评分' : '已提交'
  }
  if (s === 'overdue') return '已逾期 · 已截止'
  if (task.questionCount != null && task.questionCount > 0 && task.submittedCount === 0) return '未开始'
  return '待办'
}

function progressTone(task) {
  const s = taskStatus(task, now.value)
  if (s === 'submitted') return 'is-primary'
  if (s === 'overdue') return 'is-warning'
  if (isPartial(task)) return 'is-ink'
  return 'is-muted'
}

function actionLabel(task) {
  const s = taskStatus(task, now.value)
  if (s === 'submitted') return task.graded ? '查看结果' : '查看提交'
  if (s === 'overdue') return '查看题目'
  if (isPartial(task)) return '继续作答'
  return '开始作答'
}

function syncCourseToRoute() {
  if (typeof router.replace !== 'function' || !route?.path) return
  const nextQuery = { ...(route.query || {}) }
  if (filters.courseId) nextQuery.course_id = filters.courseId
  else delete nextQuery.course_id
  if (filters.offeringId) nextQuery.offering_id = filters.offeringId
  else delete nextQuery.offering_id
  if (
    String(nextQuery.course_id || '') === String(route.query?.course_id || '')
    && String(nextQuery.offering_id || '') === String(route.query?.offering_id || '')
  ) return
  router.replace({ path: route.path, query: nextQuery }).catch?.(() => {})
}

function onCourseFilterChange(value) {
  filters.courseId = value || ''
  filters.offeringId = ''
  if (filters.courseId) {
    studentContext.selectCourse(Number(filters.courseId), null, { fetchScope: false })
  } else {
    studentContext.clearCourseSelection()
  }
  syncCourseToRoute()
}

function resetFilters() {
  filters.status = 'all'
  filters.courseId = ''
  filters.offeringId = ''
  filters.query = ''
  filters.time = 'all'
  filters.sort = 'due'
  studentContext.clearCourseSelection()
  syncCourseToRoute()
}

function goToPage(value) { page.value = Math.min(Math.max(value, 1), pageCount.value) }

function go(targetRoute) {
  if (targetRoute === '/student' || targetRoute.startsWith('/student/')) {
    router.push(targetRoute)
  }
}

function formatTime(value) {
  if (value == null) return ''
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '' : timeFmt.format(date)
}

function isPastDue(task) {
  return task.dueAt != null && task.dueAt < now.value
}

watch(
  () => [route?.query?.course_id, route?.query?.offering_id],
  ([nextCourse, nextOffering]) => {
    const cid = positiveRouteId(nextCourse) || ''
    const oid = positiveRouteId(nextOffering) || ''
    if (cid !== filters.courseId) filters.courseId = cid
    if (oid !== filters.offeringId) filters.offeringId = oid
  },
)

watch(filters, () => {
  page.value = 1
})

watch(pageCount, (count) => {
  if (page.value > count) page.value = count
})

onMounted(() => {
  watch(studentContext.listTermId, () => {
    page.value = 1
    tasks.value = []
    loadAssignments()
  }, { immediate: true })
  clock = window.setInterval(refreshTime, 30_000)
  window.addEventListener('focus', refreshTime)
})
onBeforeUnmount(() => {
  requests.invalidate()
  window.clearInterval(clock)
  window.removeEventListener('focus', refreshTime)
})
</script>

<template>
  <AppLayout content-mode="list">
    <div class="ws-page assignment-list-page">
      <header class="ws-page-head">
        <div>
          <h1 class="ws-page-title">我的作业</h1>
          <p class="ws-page-sub lead">
            <span>{{ scopeTermLabel }}</span>
            <span class="sep" aria-hidden="true">/</span>
            <span>{{ scopeCourseLabel }}</span>
            <span class="sep" aria-hidden="true">·</span>
            <span>共 <span class="assignment-count ws-mono">{{ statusCounts.all }}</span> 项</span>
            <template v-if="nearestDeadline != null">
              <span class="sep" aria-hidden="true">·</span>
              <span>
                {{ nearestDeadline < now ? '最近逾期' : '最近截止' }}
                <span class="nearest-deadline ws-mono">{{ formatTime(nearestDeadline) }}</span>
              </span>
            </template>
          </p>
        </div>
        <div class="ws-page-actions">
          <button type="button" class="ws-btn reset-btn" :disabled="!hasActiveFilters && !filters.query" @click="resetFilters">
            重置筛选
          </button>
        </div>
      </header>

      <div class="ws-tabs assignment-tabs" role="tablist" aria-label="作业状态">
        <button
          v-for="tab in [
            { key: 'all', label: '全部作业' },
            { key: 'pending', label: '待办' },
            { key: 'overdue', label: '逾期' },
            { key: 'submitted', label: '已完成' },
          ]"
          :key="tab.key"
          type="button"
          class="ws-tab status-tab"
          :class="{ active: filters.status === tab.key, 'is-active': filters.status === tab.key }"
          role="tab"
          :aria-selected="filters.status === tab.key"
          @click="filters.status = tab.key"
        >
          <span>{{ tab.label }}</span>
          <span class="tab-count ws-mono">{{ statusCounts[tab.key] }}</span>
        </button>
      </div>

      <section class="assignment-section" aria-label="作业列表">
        <div class="ws-toolbar assignment-toolbar">
          <div class="filter-select filter-select--course">
            <DsSelect
              :model-value="filters.courseId"
              class="filter-course"
              aria-label="按课程筛选"
              @update:model-value="onCourseFilterChange"
            >
              <option value="">全部课程</option>
              <option v-for="c in courseOptions" :key="c.id" :value="c.id">{{ c.title }}</option>
            </DsSelect>
          </div>
          <div class="filter-select">
            <DsSelect v-model="filters.time" class="filter-time" aria-label="按时间筛选">
              <option value="all">全部时间</option>
              <option value="today">今天截止</option>
              <option value="week">未来 7 天</option>
              <option value="ended">已截止</option>
              <option value="none">无截止时间</option>
            </DsSelect>
          </div>
          <div class="filter-select">
            <DsSelect v-model="filters.sort" class="filter-sort" aria-label="排序方式">
              <option value="due">按截止时间</option>
              <option value="course">按课程</option>
              <option value="title">按标题</option>
            </DsSelect>
          </div>
          <label class="search-field ws-toolbar-end assignment-search" :class="{ 'has-value': filters.query }">
            <AppIcon name="search" :size="15" class="search-icon" aria-hidden="true" />
            <input
              v-model="filters.query"
              type="search"
              class="ws-input assignment-search-input"
              placeholder="搜索作业名称"
              aria-label="搜索作业名称"
            />
            <button
              v-if="filters.query"
              type="button"
              class="ws-icon-btn search-clear"
              aria-label="清空作业搜索"
              @click="filters.query = ''"
            >
              <AppIcon name="close" :size="13" aria-hidden="true" />
            </button>
          </label>
        </div>

        <DashboardAsyncState
          :loading="loading"
          :error="error"
          :empty="filteredTasks.length === 0"
          empty-title="暂无作业"
          :empty-body="hasActiveFilters ? '没有符合筛选条件的作业，可重置筛选查看全部。' : '当前暂无已发布的作业。'"
          @retry="loadAssignments"
        >
          <div class="ws-table-wrap" tabindex="0" role="region" aria-label="作业列表表格">
            <table class="ws-table is-stackable task-table">
              <thead>
                <tr>
                  <th style="width: 32%">作业名称</th>
                  <th style="width: 24%">所属课程</th>
                  <th style="width: 18%">截止时间</th>
                  <th style="width: 15%">进度</th>
                  <th class="is-actions" style="width: 11%">操作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="task in paginatedTasks" :key="task.kind + '-' + task.id">
                  <td data-label="作业名称">
                    <span class="task-name" :title="task.title">{{ task.title }}</span>
                  </td>
                  <td data-label="所属课程" class="task-course">
                    <span class="course-title">{{ task.courseTitle || '—' }}</span>
                    <span v-if="task.className" class="course-class">{{ task.className }}</span>
                  </td>
                  <td
                    data-label="截止时间"
                    class="task-due ws-mono"
                    :class="{ 'is-none': task.dueAt == null, 'is-ended': isPastDue(task) && !task.submitted }"
                  >{{ task.dueAt != null ? formatTime(task.dueAt) : '无截止时间' }}</td>
                  <td data-label="进度">
                    <span class="progress-label" :class="progressTone(task)">{{ progressText(task) }}</span>
                  </td>
                  <td data-label="操作" class="is-actions">
                    <button type="button" class="ws-link task-action" @click="go(task.route)">
                      {{ actionLabel(task) }}
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>

          <div class="task-pagination">
            <StudentPagination
              :current-page="page"
              :page-count="pageCount"
              :total="filteredTasks.length"
              :page-size="pageSize"
              aria-label="作业分页"
              @change="goToPage"
            />
          </div>
        </DashboardAsyncState>

        <div class="task-catalog-heading">
          <span>{{ activeTabLabel }}</span>
          <span>共 {{ filteredTasks.length }} 条</span>
          <span v-if="hasActiveFilters && filteredTasks.length === 0">
            · <button type="button" class="ws-link" @click="resetFilters">清空筛选</button>
          </span>
        </div>
      </section>
    </div>
  </AppLayout>
</template>

<style scoped>
.assignment-list-page {
  display: flex;
  flex-direction: column;
  gap: 0;
  min-width: 0;
}

.sep {
  color: var(--ws-border-strong);
}

.assignment-tabs {
  margin-bottom: 18px;
}

.tab-count {
  margin-left: 2px;
  color: var(--ws-faint);
  font-size: 12px;
  font-weight: 400;
}

.ws-tab.is-active .tab-count {
  color: var(--ws-primary);
}

.assignment-section {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.assignment-toolbar {
  margin-bottom: 18px;
  gap: 10px 12px;
}

.filter-select {
  width: 148px;
  flex: 0 0 auto;
}

.filter-select--course {
  width: 168px;
}

.filter-select :deep(.ds-select) {
  height: var(--ws-input-h);
  border-radius: var(--ws-radius);
}

.filter-select :deep(.ds-select-trigger) {
  padding: 0 10px 0 12px;
  border-color: var(--ws-border-strong);
  border-radius: var(--ws-radius);
  background: var(--ws-canvas);
  font-size: var(--ws-body-size);
}

.search-field {
  position: relative;
  display: flex;
  align-items: center;
  flex: 0 1 268px;
  min-width: 200px;
}

.search-icon {
  position: absolute;
  left: 12px;
  color: var(--ws-muted);
  pointer-events: none;
}

.assignment-search-input {
  padding-left: 34px;
  padding-right: 32px;
}

.search-clear {
  position: absolute;
  right: 4px;
  width: 28px;
  height: 28px;
  min-width: 28px;
  min-height: 28px;
}

.task-name {
  display: block;
  font-weight: 600;
  color: var(--ws-ink);
  line-height: 1.45;
  overflow-wrap: anywhere;
}

.task-course {
  color: var(--ws-ink);
}

.course-title {
  display: block;
  line-height: 1.45;
}

.course-class {
  display: block;
  margin-top: 2px;
  color: var(--ws-muted);
  font-size: 12px;
}

.task-due {
  font-size: var(--ws-body-size);
  color: var(--ws-ink);
  white-space: nowrap;
}

.task-due.is-none {
  font-family: var(--ws-font-body);
  color: var(--ws-muted);
}

.task-due.is-ended {
  color: var(--ws-warning);
}

.progress-label {
  display: inline-flex;
  align-items: center;
  font-size: var(--ws-body-size);
  font-weight: 500;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.progress-label.is-primary { color: var(--ws-primary); }
.progress-label.is-warning { color: var(--ws-warning); }
.progress-label.is-ink { color: var(--ws-ink); }
.progress-label.is-muted { color: var(--ws-muted); }

.task-action {
  font-size: var(--ws-body-size);
  white-space: nowrap;
}

.task-pagination :deep(.student-pagination) {
  border-top: 0;
  padding: 12px 0 4px;
  min-height: 48px;
  background: transparent;
}

.task-pagination :deep(.student-pagination button) {
  border-radius: var(--ws-radius);
}

.task-pagination :deep(.student-pagination button.active) {
  border-color: transparent;
  background: var(--ws-selected);
  color: var(--ws-primary);
  font-weight: 600;
}

.task-catalog-heading {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin-top: 6px;
  color: var(--ws-muted);
  font-size: var(--ws-secondary-size);
}

@media (max-width: 900px) {
  .search-field {
    flex: 1 1 220px;
    margin-left: 0;
  }
}

@media (max-width: 720px) {
  .filter-select,
  .filter-select--course,
  .search-field {
    width: 100%;
    flex: 1 1 100%;
    min-width: 0;
  }
  .filter-select :deep(.ds-select) {
    height: var(--ws-touch-h);
  }
}
</style>
