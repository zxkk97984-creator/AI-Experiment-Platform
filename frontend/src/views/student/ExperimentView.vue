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
const summary = ref({ total: 0, not_started: 0, started: 0, submitted: 0, graded: 0 })
const loading = ref(true)
const failed = ref(false)
const searchInput = ref('')
const query = ref('')
const activeStatus = ref('')
const sortBy = ref('default')
const selectedCourse = ref('')
const selectedKind = ref('')
const page = ref(1)
const pageSize = 10
const total = ref(0)
let searchTimer = null
const requestGuard = createLatestRequestGuard()

const routeCourseId = computed(() => positiveRouteId(route?.query?.course_id) || '')
const routeOfferingId = computed(() => positiveRouteId(route?.query?.offering_id) || '')

const courseOptions = computed(() => {
  const seen = new Map()
  for (const item of items.value) {
    if (item.course_title) {
      seen.set(item.course_title, item.course_title)
    }
  }
  for (const entry of studentContext.visibleCourses.value || []) {
    if (entry.title) seen.set(entry.title, entry.title)
  }
  return [
    { value: '', label: '全部课程' },
    ...[...seen.keys()].map((title) => ({ value: title, label: title })),
  ]
})

const hasLessonItems = computed(() => items.value.some((item) => item.entry_kind === 'lesson' || item.lesson_id != null))

const visibleItems = computed(() => {
  let list = items.value
  if (routeOfferingId.value) {
    list = list.filter((item) => item.offering_id != null && String(item.offering_id) === routeOfferingId.value)
  } else if (routeCourseId.value) {
    const matchedEntry = (studentContext.visibleCourses.value || []).find(
      (entry) => String(entry.courseId) === routeCourseId.value,
    )
    list = list.filter((item) => {
      if (item.course_id != null) return String(item.course_id) === routeCourseId.value
      if (matchedEntry?.title) return item.course_title === matchedEntry.title
      return true
    })
  }
  if (selectedCourse.value) {
    list = list.filter((item) => item.course_title === selectedCourse.value)
  }
  if (selectedKind.value === 'module') {
    list = list.filter((item) => item.entry_kind !== 'lesson' && item.lesson_id == null)
  } else if (selectedKind.value === 'lesson') {
    list = list.filter((item) => item.entry_kind === 'lesson' || item.lesson_id != null)
  }
  return list
})

const scopeTermLabel = computed(() => studentContext.currentTerm.value?.name || '本学期')
const scopeCourseLabel = computed(() => {
  if (selectedCourse.value) return selectedCourse.value
  if (routeOfferingId.value) {
    const match = (studentContext.visibleCourses.value || []).find(
      (entry) => String(entry.offeringId) === routeOfferingId.value,
    )
    if (match) return [match.title, match.className].filter(Boolean).join(' · ')
  }
  if (routeCourseId.value) {
    const match = (studentContext.visibleCourses.value || []).find(
      (entry) => String(entry.courseId) === routeCourseId.value,
    )
    if (match) return match.title
  }
  return '全部课程'
})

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

function enterExperiment(entry) {
  const offeringSuffix = entry.offering_id ? `?offering_id=${entry.offering_id}` : ''
  if ((entry.entry_kind === 'lesson' || entry.lesson_id != null) && entry.course_id != null) {
    const lid = entry.lesson_id ?? entry.id
    router.push(`/student/courses/${entry.course_id}/notebook/${lid}${offeringSuffix}`)
    return
  }
  router.push(`/student/experiments/${entry.id}${offeringSuffix}`)
}

function clearLocalFilters() {
  selectedCourse.value = ''
  selectedKind.value = ''
  if (typeof router.replace === 'function' && route?.path && (route.query?.course_id || route.query?.offering_id)) {
    const nextQuery = { ...route.query }
    delete nextQuery.course_id
    delete nextQuery.offering_id
    router.replace({ path: route.path, query: nextQuery }).catch?.(() => {})
  }
  studentContext.clearCourseSelection()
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
          <button type="button" class="ws-btn" @click="router.push('/student/feedback')">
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
        @update:selected-course="selectedCourse = $event"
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
