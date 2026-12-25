<script setup>
// 学生实验目录（S18）：独立模块实验（/student/experiments/:id）与课时实验
// （/student/courses/:id/notebook/:lid）保持各自原入口；保留班级/学期、状态、
// 开放截止窗口、提交历史入口与继续记录。

import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import ExperimentCatalog from '../../components/student/ExperimentCatalog.vue'
import { experimentsAPI } from '../../api/experiments.js'
import { useStudentContext } from '../../stores/studentContext.js'
import { createLatestRequestGuard } from '../../utils/latestRequest.js'
import { positiveRouteId } from '../../utils/taskEditorNavigation.js'

const route = useRoute()
const router = useRouter()
const studentContext = useStudentContext()

const items = ref([])
const emptySummary = { total: 0, not_started: 0, started: 0, submitted: 0, graded: 0 }
const summary = ref(emptySummary)
const loading = ref(true)
const failed = ref(false)
const searchInput = ref('')
const query = ref('')
const activeStatus = ref('')
const sortBy = ref('default')
const selectedKind = ref('')
const page = ref(1)
const pageSize = 10
const total = ref(0)
let searchTimer = null
const requestGuard = createLatestRequestGuard()

const routeCourseId = computed(() => positiveRouteId(route?.query?.course_id) || '')
const routeOfferingId = computed(() => positiveRouteId(route?.query?.offering_id) || '')

// Scope the server query before it computes status counts, totals and pages.
const selectedCourse = computed(() => routeOfferingId.value
  ? 'offering:' + routeOfferingId.value
  : routeCourseId.value ? 'course:' + routeCourseId.value : '')
const courseOptions = computed(() => {
  const entries = studentContext.visibleCourses.value
  const options = [{ value: '', label: '全部课程' }]
  for (const entry of entries) {
    const value = entry.offeringId ? 'offering:' + entry.offeringId : 'course:' + entry.courseId
    options.push({
      value, entry,
      label: [entry.title, entry.className, entry.code].filter(Boolean).join(' · '),
    })
  }
  if (selectedCourse.value && !options.some(option => option.value === selectedCourse.value)) {
    const title = entries.find(entry => String(entry.courseId) === routeCourseId.value)?.title
    options.push({ value: selectedCourse.value, label: routeOfferingId.value
      ? '教学班 #' + routeOfferingId.value : title || '课程 #' + routeCourseId.value })
  }
  return options
})

function changeCourse(value) {
  const entry = courseOptions.value.find(option => option.value === value)?.entry
  const nextQuery = { ...route.query }
  delete nextQuery.course_id
  delete nextQuery.offering_id
  if (entry) {
    nextQuery.course_id = String(entry.courseId)
    if (entry.offeringId) nextQuery.offering_id = String(entry.offeringId)
  } else {
    studentContext.clearCourseSelection()
  }
  router.replace({ path: route.path, query: nextQuery })
}

const hasLessonItems = computed(() => items.value.some((item) => item.entry_kind === 'lesson' || item.lesson_id != null))

const visibleItems = computed(() => {
  let list = items.value
  if (selectedKind.value === 'module') {
    list = list.filter((item) => item.entry_kind !== 'lesson' && item.lesson_id == null)
  } else if (selectedKind.value === 'lesson') {
    list = list.filter((item) => item.entry_kind === 'lesson' || item.lesson_id != null)
  }
  return list
})

const scopeTermLabel = computed(() => studentContext.currentTerm.value?.name || '本学期')
const scopeCourseLabel = computed(() => courseOptions.value.find(o => o.value === selectedCourse.value)?.label)

const pageCount = computed(() => Math.max(1, Math.ceil(total.value / pageSize)))

async function loadCatalog() {
  const sequence = requestGuard.begin()
  loading.value = true
  failed.value = false
  if (studentContext.listTermId.value === null) return
  try {
    const response = await experimentsAPI.listStudentCatalog({
      academic_term_id: studentContext.listTermId.value,
      course_id: routeCourseId.value || undefined,
      offering_id: routeOfferingId.value || undefined,
      q: query.value || undefined,
      status: activeStatus.value || undefined,
      sort: sortBy.value,
      page: page.value,
      page_size: pageSize,
    })
    if (!requestGuard.isLatest(sequence)) return
    const data = response.data
    items.value = data.items || []
    summary.value = data.summary || emptySummary
    total.value = data.total || 0
    if (page.value > Math.max(1, Math.ceil(total.value / pageSize))) {
      page.value = Math.max(1, Math.ceil(total.value / pageSize))
    }
  } catch {
    if (!requestGuard.isLatest(sequence)) return
    items.value = []
    summary.value = emptySummary
    total.value = 0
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

function enterExperiment(entry) {
  if (entry?.can_enter === false) return
  const offeringSuffix = entry.offering_id ? `?offering_id=${entry.offering_id}` : ''
  if ((entry.entry_kind === 'lesson' || entry.lesson_id != null) && entry.course_id != null) {
    const lid = entry.lesson_id ?? entry.id
    router.push(`/student/courses/${entry.course_id}/notebook/${lid}${offeringSuffix}`)
    return
  }
  router.push(`/student/experiments/${entry.id}${offeringSuffix}`)
}

function openSubmissionHistory() {
  const feedbackQuery = { type: 'experiment', from: 'experiments' }
  if (routeCourseId.value) feedbackQuery.course_id = String(routeCourseId.value)
  if (routeOfferingId.value) feedbackQuery.offering_id = String(routeOfferingId.value)
  router.push({ path: '/student/feedback', query: feedbackQuery })
}

function clearLocalFilters() {
  selectedKind.value = ''
  changeCourse('')
}

watch(searchInput, (value) => {
  clearTimeout(searchTimer)
  searchTimer = setTimeout(() => {
    const nextQuery = value.trim()
    if (query.value === nextQuery) return
    query.value = nextQuery
    page.value = 1
  }, 350)
})

watch(sortBy, () => { page.value = 1 })
onMounted(() => {
  // The sidebar restores a saved term while mounting. Start both watchers
  // together afterwards so that restoration cannot cancel the first page.
  const scope = [routeCourseId, routeOfferingId, studentContext.listTermId]
  watch(scope, () => {
    items.value = []
    total.value = 0
    summary.value = emptySummary
    selectedKind.value = ''
    page.value = 1
    requestGuard.invalidate()
  })
  watch([activeStatus, sortBy, page, query, ...scope], loadCatalog, { immediate: true, flush: 'post' })
})
onBeforeUnmount(() => { clearTimeout(searchTimer); requestGuard.invalidate() })
</script>

<template>
  <AppLayout content-mode="list">
    <div class="ws-page experiment-page">
      <header class="ws-page-head">
        <div>
          <h1 class="ws-page-title">我的实验</h1>
          <p class="ws-page-sub">
            <span>{{ scopeTermLabel }}</span>
            <span class="sep" aria-hidden="true">/</span>
            <span>{{ scopeCourseLabel }}</span>
            <span class="sep" aria-hidden="true">·</span>
            <span>实验模块</span>
            <button
              v-if="selectedCourse || selectedKind || routeCourseId || routeOfferingId"
              type="button"
              class="ws-link clear-scope"
              @click="clearLocalFilters"
            >
              查看全部
            </button>
          </p>
        </div>
        <div class="ws-page-actions">
          <button type="button" class="ws-btn" @click="router.push('/student/courses')">
            课时实验目录
          </button>
          <button type="button" class="ws-btn" @click="openSubmissionHistory">
            提交记录
          </button>
        </div>
      </header>

      <ExperimentCatalog
        :items="visibleItems"
        :loading="loading"
        :failed="failed"
        :total="total"
        :page="page"
        :page-count="pageCount"
        :active-status="activeStatus"
        :query="searchInput"
        :sort-by="sortBy"
        :summary="summary"
        :course-options="courseOptions"
        :selected-course="selectedCourse"
        :selected-kind="selectedKind"
        :show-kind-filter="hasLessonItems"
        @retry="loadCatalog"
        @page="goToPage"
        @open="enterExperiment"
        @update:query="searchInput = $event"
        @update:sort-by="sortBy = $event"
        @update:selected-course="changeCourse"
        @update:selected-kind="selectedKind = $event"
        @select-status="selectStatus"
      />
    </div>
  </AppLayout>
</template>

<style scoped>
.experiment-page {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.sep {
  color: var(--ws-border-strong);
}

.clear-scope {
  margin-left: 4px;
  font-size: 13px;
}
</style>
