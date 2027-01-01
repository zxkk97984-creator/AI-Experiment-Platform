<script setup>
// 我的课程（S02 / S51）：
// 区分已加入、可加入、待安排教学班、不可访问；未知进度绝不当成 0%。
// 保留往期课程成绩入口、原教学班身份（平行班不合并）与 ?notice=invalid-course-context 提示。
// 选课状态以后端 is_enrolled / can_enroll 为准，仅对已选课程抓取章节与进度。

import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import AppLayout from '../../components/layout/AppLayout.vue'
import CourseIdentity from '../../components/student/CourseIdentity.vue'
import DashboardAsyncState from '../../components/dashboard/DashboardAsyncState.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import UiProgress from '../../components/ui/UiProgress.vue'
import WsActionMenu from '../../components/workspace/WsActionMenu.vue'
import WsSelect from '../../components/workspace/WsSelect.vue'
import { gradebookAPI } from '../../api/gradebook.js'
import { coursesAPI } from '../../api/courses.js'
import { progressAPI } from '../../api/progress.js'
import { useAuthStore } from '../../stores/auth.js'
import { useStudentContext } from '../../stores/studentContext.js'
import { getCourseCoverUrl } from '../../utils/courseCover.js'
import { courseOfferingLabel } from '../../utils/courseOffering.js'
import { parseApiDateTime } from '../../utils/format.js'
import { createLatestRequestGuard } from '../../utils/latestRequest.js'
import { fetchAllPages } from '../../utils/pagination.js'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const context = useStudentContext()

const courses = ref([])
const rows = ref([])
const loading = ref(true)
const error = ref(false)
const activeScope = ref('all') // all | enrollable | history
const activeTab = ref('all') // all | active | done
const sortBy = ref('recent') // recent | title | progress
const selectedTermId = ref('all') // 'all' | number

const query = ref(typeof route.query?.q === 'string' ? route.query.q : '')
const appliedQuery = ref(query.value)
const composing = ref(false)

const termMenuOpen = ref(false)
const termBtnRef = ref(null)
const termMenuRef = ref(null)
const historySectionRef = ref(null)

const gradeOfferings = ref([])
const gradesError = ref(false)
const gradesLoading = ref(false)

const coursesGuard = createLatestRequestGuard()
let gradeGeneration = 0

const sortOptions = [
  { value: 'recent', label: '最近学习优先' },
  { value: 'title', label: '按课程名称' },
  { value: 'progress', label: '按学习进度' },
]

const statusTabs = [
  { key: 'all', label: '全部课程' },
  { key: 'active', label: '进行中' },
  { key: 'done', label: '已完成' },
]

const termOptions = computed(() => context.state.terms || [])
const selectedTerm = computed(() => (
  selectedTermId.value === 'all'
    ? null
    : termOptions.value.find(item => item.id === selectedTermId.value) || null
))
const termSwitcherLabel = computed(() => (
  selectedTerm.value?.name
  || (context.state.loading && !termOptions.value.length ? '正在加载学期…' : '全部学期')
))

const duplicateTitles = computed(() => {
  const counts = new Map()
  for (const row of rows.value) {
    const title = row.course?.title || ''
    counts.set(title, (counts.get(title) || 0) + 1)
  }
  return counts
})

const continueLearning = computed(() => {
  const item = context.continueLearning.value
  return item && isStudentRoute(item.route) ? item : null
})
const activeOtherExams = computed(() => context.activeOtherCourseExams.value || [])

function isStudentRoute(value) {
  return typeof value === 'string' && (value === '/student' || value.startsWith('/student/'))
}

function rowAccessState(row) {
  const c = row.course || {}
  if (c.accessible === false || c.is_accessible === false || (c.status === 'archived' && !row.enrolled)) {
    return 'inaccessible'
  }
  if (row.enrolled) return 'enrolled'
  if (c.can_enroll === true) return 'enrollable'
  return 'pending_assignment'
}

function rowStatusMeta(row) {
  const access = rowAccessState(row)
  if (access === 'inaccessible') return { label: '不可访问', tone: 'danger' }
  if (access === 'enrollable') return { label: '可加入', tone: 'info' }
  if (access === 'pending_assignment') return { label: '待安排教学班', tone: 'muted' }
  if (row.done) return { label: '已完成', tone: 'primary' }
  if (row.started) return { label: '进行中', tone: 'primary' }
  return { label: '已加入', tone: 'muted' }
}

function offeringMeta(row) {
  if (!row.offering) {
    const term = row.course?.term_name || row.course?.academic_term?.name || ''
    const fallback = '课程教学班待管理员安排'
    return term ? `${term} · ${fallback}` : fallback
  }
  const base = courseOfferingLabel(row.offering)
  const code = String(row.offering.code || '').trim()
  const isDup = (duplicateTitles.value.get(row.course?.title || '') || 0) > 1
  if (code && !base.includes(code) && (isDup || (row.course?.course_offerings?.length || 0) > 1)) {
    return `${base} · ${code}`
  }
  return base || '课程教学班待管理员安排'
}

function matchesSelectedTerm(row) {
  const term = selectedTerm.value
  if (!term) return true
  const oid = row.offering?.academic_term_id ?? row.offering?.term_id
  if (oid != null) return Number(oid) === Number(term.id)
  const cid = row.course?.academic_term_id ?? row.course?.academic_term?.id
  if (cid != null) return Number(cid) === Number(term.id)
  const name = String(row.offering?.term_name || row.course?.term_name || row.course?.academic_term?.name || '').trim()
  return !name || name === String(term.name || '').trim()
}

const enrollableCount = computed(() => rows.value.filter(r => rowAccessState(r) === 'enrollable').length)

const filteredRows = computed(() => {
  let list = rows.value.filter(matchesSelectedTerm)

  if (activeScope.value === 'enrollable') {
    list = list.filter(r => rowAccessState(r) === 'enrollable')
  }

  const q = appliedQuery.value.trim().toLowerCase()
  if (q) {
    list = list.filter((r) => [
      r.course.title,
      r.course.code || '',
      r.course.description || '',
      courseOfferingLabel(r.offering),
      r.offering?.code || '',
    ].join(' ').toLowerCase().includes(q))
  }

  if (activeScope.value !== 'enrollable') {
    if (activeTab.value === 'active') list = list.filter((r) => r.started && !r.done)
    if (activeTab.value === 'done') list = list.filter((r) => r.done)
  }

  if (sortBy.value === 'title') {
    return [...list].sort((a, b) => String(a.course.title || '').localeCompare(String(b.course.title || ''), 'zh-CN'))
  }
  if (sortBy.value === 'progress') {
    return [...list].sort((a, b) => {
      const pa = a.progress?.percent ?? -1
      const pb = b.progress?.percent ?? -1
      if (pb !== pa) return pb - pa
      return String(a.course.title || '').localeCompare(String(b.course.title || ''), 'zh-CN')
    })
  }
  return [...list].sort((a, b) => {
    const ta = a.lastAccessedAt ? parseApiDateTime(a.lastAccessedAt).getTime() : 0
    const tb = b.lastAccessedAt ? parseApiDateTime(b.lastAccessedAt).getTime() : 0
    if (tb !== ta) return tb - ta
    return 0
  })
})

const historicalCourses = computed(() => {
  const grouped = new Map()
  for (const offering of gradeOfferings.value) {
    if (!offering.course_id) continue
    const current = courses.value.find(course => String(course.id) === String(offering.course_id))
    if (!offering.read_only && current?.is_enrolled) continue
    if (!grouped.has(offering.course_id)) {
      grouped.set(offering.course_id, { id: offering.course_id, title: offering.course_title, offerings: [] })
    }
    grouped.get(offering.course_id).offerings.push(offering)
  }
  const search = appliedQuery.value.trim().toLowerCase()
  return [...grouped.values()].filter(course => !search || String(course.title || '').toLowerCase().includes(search))
})

const hasActiveFilters = computed(() => (
  Boolean(appliedQuery.value.trim()) || activeTab.value !== 'all' || selectedTermId.value !== 'all'
))

function clearFilters() {
  query.value = ''
  appliedQuery.value = ''
  activeTab.value = 'all'
  selectedTermId.value = 'all'
}

function onSearchInput(event) {
  query.value = event.target.value
  if (!composing.value) appliedQuery.value = query.value
}

function onCompositionStart() {
  composing.value = true
}

function onCompositionEnd(event) {
  composing.value = false
  query.value = event.target.value
  appliedQuery.value = query.value
}

function clearSearch() {
  query.value = ''
  appliedQuery.value = ''
}

function rowMenuItems(row) {
  const items = [{ key: 'detail', label: '课程详情' }]
  if (row.enrolled) {
    items.push(
      { key: 'materials', label: '课程资料' },
      { key: 'grades', label: '我的成绩' },
      { key: 'announcements', label: '课程公告' },
    )
  }
  return items
}

function onRowMenuSelect(row, item) {
  if (!item) return
  if (item.key === 'detail') {
    openCourse(row)
    return
  }
  const q = { tab: item.key, ...(row.offering?.id ? { offering_id: String(row.offering.id) } : {}) }
  router.push({ path: `/student/courses/${row.course.id}`, query: q })
}

async function fetchGradeOfferings() {
  const request = ++gradeGeneration
  gradesLoading.value = true
  gradesError.value = false
  try {
    const { data } = await gradebookAPI.offerings()
    if (request === gradeGeneration) gradeOfferings.value = data?.items || []
  } catch {
    if (request === gradeGeneration) gradesError.value = true
  } finally {
    if (request === gradeGeneration) gradesLoading.value = false
  }
}

function goGrades(id) {
  router.push({ path: `/student/courses/${id}`, query: { tab: 'grades' } })
}

async function fetchCourses() {
  const token = coursesGuard.begin()
  loading.value = true
  error.value = false
  try {
    const list = await fetchAllPages(params => coursesAPI.list(params))
    if (!coursesGuard.isLatest(token)) return
    courses.value = list
  } catch {
    if (!coursesGuard.isLatest(token)) return
    error.value = true
    courses.value = []
    rows.value = []
    loading.value = false
    return
  }
  await loadRows(token)
  if (coursesGuard.isLatest(token)) loading.value = false
}

function latestAccessedFromProgress(progress, course) {
  let latest = course?.last_activity_at || null
  let latestTs = latest ? parseApiDateTime(latest).getTime() : 0
  if (Number.isNaN(latestTs)) latestTs = 0
  for (const item of progress?.items || []) {
    if (!item?.last_accessed_at) continue
    const ts = parseApiDateTime(item.last_accessed_at).getTime()
    if (!Number.isNaN(ts) && ts > latestTs) {
      latestTs = ts
      latest = item.last_accessed_at
    }
  }
  return latest
}

async function loadRows(token) {
  // 章节属于课程，只加载一次；进度属于教学班，同课不同班必须分别查。
  const groups = await Promise.all(courses.value.map(async course => {
    if (!course.is_enrolled) return [{ course, enrolled: false, offering: null, progress: null, nextId: null, nextTitle: null, done: false, lastAccessedAt: null }]
    const offerings = course.course_offerings?.length ? course.course_offerings : [null]
    const [chaptersResult, ...progressResults] = await Promise.allSettled([
      coursesAPI.getChapters(course.id),
      ...offerings.map(item => progressAPI.getCourse(course.id, item?.id)),
    ])
    const chapterData = chaptersResult.status === 'fulfilled' ? chaptersResult.value?.data : null
    const chapterItems = Array.isArray(chapterData) ? chapterData : chapterData?.items || []
    const lessons = chapterItems.flatMap(chapter => chapter?.lessons || [])
    return offerings.map((offering, index) => {
      const progress = progressResults[index].status === 'fulfilled' ? progressResults[index].value?.data || null : null
      const nextId = progress?.next_lesson_id ?? null
      // 下一课可能在章节列表的下一页；章节请求失败也不应吞掉已知的课时 ID。
      const nextTitle = nextId == null ? null : (lessons.find(lesson => lesson.id === nextId)?.title || null)
      const done = Boolean(progress && progress.total > 0 && progress.completed === progress.total && nextId == null)
      // Every published lesson is projected as in_progress until completed.
      // Only a real visit in this offering (not course-wide activity) proves it was started.
      const started = progress?.completed > 0 || Boolean(progress?.items?.some(item => item?.last_accessed_at))
      const lastAccessedAt = latestAccessedFromProgress(progress, course)
      return { course, enrolled: true, offering, progress, nextId, nextTitle, done, started, lastAccessedAt }
    })
  }))
  if (!coursesGuard.isLatest(token)) return
  rows.value = groups.flat()
}

function openCourse(row, lessonId) {
  if (rowAccessState(row) === 'inaccessible') return
  const path = `/student/courses/${row.course.id}` + (lessonId == null ? '' : `/lessons/${lessonId}`)
  router.push(row.offering?.id ? { path, query: { offering_id: String(row.offering.id) } } : path)
}

function nextText(row) {
  const access = rowAccessState(row)
  if (access === 'inaccessible') return '当前账号无权访问'
  if (access === 'enrollable') return '可查看简介并加入'
  if (!row.enrolled) return '加入课程后开始学习'
  if (!row.progress) return '进入课程查看学习安排'
  if (row.nextId != null) return row.nextTitle ? `下一步：${row.nextTitle}` : '继续下一课时'
  if (row.done) return '本课程已全部完成'
  return row.progress.total === 0 ? '暂无已发布课时' : '进入课程查看学习安排'
}

function primaryActionLabel(row) {
  if (row.nextId == null) return '查看课程'
  if (row.started) return '继续学习'
  return '开始学习'
}

function formatShortDate(value) {
  if (!value) return ''
  const date = parseApiDateTime(value)
  if (Number.isNaN(date.getTime())) return ''
  return new Intl.DateTimeFormat('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false }).format(date)
}

function selectScope(scope, dismiss) {
  activeScope.value = scope
  if (scope === 'history') {
    nextTick(() => historySectionRef.value?.scrollIntoView?.({ behavior: 'smooth', block: 'start' }))
  }
  dismiss?.()
}

function goToHistory() {
  activeScope.value = 'history'
  nextTick(() => historySectionRef.value?.scrollIntoView?.({ behavior: 'smooth', block: 'start' }))
}

function toggleTermMenu() {
  termMenuOpen.value = !termMenuOpen.value
  if (termMenuOpen.value) {
    nextTick(() => {
      const target = termMenuRef.value?.querySelector('[aria-selected="true"]')
        || termMenuRef.value?.querySelector('button')
      target?.focus?.()
    })
  }
}

function closeTermMenu({ restore = false } = {}) {
  if (!termMenuOpen.value) return
  termMenuOpen.value = false
  if (restore) nextTick(() => termBtnRef.value?.focus?.())
}

function chooseTerm(id) {
  selectedTermId.value = id
  if (id !== 'all') context.setTerm(id)
  closeTermMenu({ restore: true })
}

function onTermKeydown(event) {
  const items = [...(termMenuRef.value?.querySelectorAll('button:not(:disabled)') || [])]
  const index = items.indexOf(document.activeElement)
  if (event.key === 'Escape') {
    event.preventDefault()
    event.stopPropagation()
    closeTermMenu({ restore: true })
  } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault()
    if (!items.length) return
    items[(index + (event.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length]?.focus?.()
  } else if (event.key === 'Home' || event.key === 'End') {
    event.preventDefault()
    items[event.key === 'Home' ? 0 : items.length - 1]?.focus?.()
  } else if (event.key === 'Tab') {
    closeTermMenu({ restore: false })
  }
}

function onDocumentPointerDown(event) {
  if (termMenuOpen.value && !termBtnRef.value?.contains(event.target) && !termMenuRef.value?.contains(event.target)) {
    closeTermMenu({ restore: false })
  }
}

function navigateSafe(path, dismiss) {
  dismiss?.()
  if (isStudentRoute(path)) router.push(path)
}

onMounted(() => {
  if (auth.isStudent && !context.state.ready && !context.state.loading) {
    context.load({ userId: auth.user?.id })
  }
  fetchCourses()
  fetchGradeOfferings()
  document.addEventListener('pointerdown', onDocumentPointerDown, true)
})

onBeforeUnmount(() => {
  coursesGuard.invalidate()
  ++gradeGeneration
  document.removeEventListener('pointerdown', onDocumentPointerDown, true)
})
</script>

<template>
  <AppLayout content-mode="list">
    <template #sidebar="{ dismiss }">
      <div class="ws-side-switcher-wrap">
        <button
          ref="termBtnRef"
          type="button"
          class="ws-side-switcher"
          aria-haspopup="listbox"
          :aria-expanded="termMenuOpen"
          @click="toggleTermMenu"
        >
          <span class="ws-side-switcher-label">{{ termSwitcherLabel }}</span>
          <AppIcon name="chevron-down" :size="16" aria-hidden="true" />
        </button>
        <div
          v-if="termMenuOpen"
          ref="termMenuRef"
          class="ws-menu ws-side-menu-inline"
          role="listbox"
          aria-label="按学期筛选课程"
          @keydown="onTermKeydown"
        >
          <button
            type="button"
            role="option"
            class="ws-menu-item"
            :class="{ 'is-selected': selectedTermId === 'all' }"
            :aria-selected="selectedTermId === 'all'"
            @click="chooseTerm('all')"
          >
            <span>全部学期</span>
            <AppIcon v-if="selectedTermId === 'all'" name="check" :size="15" aria-hidden="true" />
          </button>
          <button
            v-for="term in termOptions"
            :key="term.id"
            type="button"
            role="option"
            class="ws-menu-item"
            :class="{ 'is-selected': selectedTermId === term.id }"
            :aria-selected="selectedTermId === term.id"
            @click="chooseTerm(term.id)"
          >
            <span class="ws-menu-item-copy">
              <span>{{ term.name }}</span>
              <small v-if="term.status === 'closed'">已关闭 · 只读</small>
            </span>
            <AppIcon v-if="selectedTermId === term.id" name="check" :size="15" aria-hidden="true" />
          </button>
        </div>
      </div>

      <div class="ws-side-heading-row"><p class="ws-side-heading">课程范围</p></div>
      <nav class="ws-side-links" aria-label="课程范围">
        <button
          type="button"
          class="ws-side-link"
          :class="{ 'is-active': activeScope === 'all' }"
          :aria-current="activeScope === 'all' ? 'page' : undefined"
          @click="selectScope('all', dismiss)"
        >
          <span>我的课程</span>
          <span class="ws-side-count">{{ courses.length }}</span>
        </button>
        <button
          type="button"
          class="ws-side-link"
          :class="{ 'is-active': activeScope === 'enrollable' }"
          :aria-current="activeScope === 'enrollable' ? 'page' : undefined"
          @click="selectScope('enrollable', dismiss)"
        >
          <span>可加入课程</span>
          <span v-if="enrollableCount" class="ws-side-count">{{ enrollableCount }}</span>
        </button>
        <button
          type="button"
          class="ws-side-link"
          :class="{ 'is-active': activeScope === 'history' }"
          :aria-current="activeScope === 'history' ? 'page' : undefined"
          @click="selectScope('history', dismiss)"
        >
          <span>往期课程成绩</span>
        </button>
      </nav>

      <button
        v-if="activeOtherExams.length && isStudentRoute(activeOtherExams[0].route)"
        type="button"
        class="ws-side-alert side-exam-btn"
        @click="navigateSafe(activeOtherExams[0].route, dismiss)"
      >
        <strong>{{ activeOtherExams[0].in_progress ? '有进行中的考试' : '有临近开始的考试' }}</strong>
        <span>{{ activeOtherExams[0].course_title ? `${activeOtherExams[0].course_title} · ` : '' }}{{ activeOtherExams[0].title }}</span>
      </button>

      <template v-if="continueLearning">
        <div class="ws-side-rule"></div>
        <div class="ws-side-heading-row" style="margin-top:0">
          <p class="ws-side-heading is-strong">最近学习</p>
        </div>
        <button
          type="button"
          class="ws-side-notice"
          @click="navigateSafe(continueLearning.route, dismiss)"
        >
          <span class="ws-link" style="font-size:13px">{{ continueLearning.title }}</span>
          <span v-if="continueLearning.updated_at || continueLearning.subtitle" class="ws-side-notice-meta">
            {{ continueLearning.updated_at ? formatShortDate(continueLearning.updated_at) : continueLearning.subtitle }}
          </span>
        </button>
      </template>
    </template>

    <div class="ws-page courses-page">
      <header class="ws-page-head">
        <div>
          <h1 class="ws-page-title page-title">我的课程</h1>
          <p class="ws-page-sub page-sub">
            <span>{{ selectedTerm?.name || '全部学期' }}</span>
            <span class="sub-sep" aria-hidden="true">/</span>
            <span class="page-count">{{ courses.length }} 门课程</span>
          </p>
        </div>
        <div class="ws-page-actions">
          <button type="button" class="ws-btn" @click="goToHistory">
            往期课程成绩
            <AppIcon name="chevron-right" :size="15" aria-hidden="true" />
          </button>
        </div>
      </header>

      <p v-if="route.query?.notice === 'invalid-course-context'" role="alert" class="ws-alert is-warning account-error">
        旧链接指定的课程或班级不可访问，请从课程列表重新选择。
      </p>

      <nav v-if="activeScope !== 'enrollable'" class="ws-tabs course-tabs" role="tablist" aria-label="课程状态">
        <button
          v-for="tab in statusTabs"
          :key="tab.key"
          type="button"
          class="ws-tab tab-btn"
          :class="{ 'is-active': activeTab === tab.key && activeScope !== 'history', active: activeTab === tab.key }"
          role="tab"
          :aria-selected="activeTab === tab.key"
          @click="activeScope = 'all'; activeTab = tab.key"
        >
          {{ tab.label }}
        </button>
      </nav>

      <div class="ws-toolbar course-toolbar">
        <WsSelect
          v-model="sortBy"
          :options="sortOptions"
          aria-label="课程排序"
          :min-width="160"
          class="sort-select"
        />
        <div class="ws-toolbar-end search-wrap">
          <label class="search-box" :class="{ 'has-value': query }">
            <AppIcon name="search" :size="15" class="search-icon" aria-hidden="true" />
            <input
              :value="query"
              type="search"
              class="ws-input search-input"
              placeholder="搜索课程名称"
              aria-label="搜索课程"
              @input="onSearchInput"
              @compositionstart="onCompositionStart"
              @compositionend="onCompositionEnd"
            />
            <button
              v-if="query"
              type="button"
              class="search-clear"
              aria-label="清空课程搜索"
              @click="clearSearch"
            >
              <AppIcon name="close" :size="14" aria-hidden="true" />
            </button>
          </label>
        </div>
      </div>

      <DashboardAsyncState
        :loading="loading"
        :error="error"
        :empty="filteredRows.length === 0"
        :empty-title="activeScope === 'enrollable' ? '暂无可自主加入的课程' : (hasActiveFilters ? '没有匹配的课程' : '暂无课程')"
        :empty-body="activeScope === 'enrollable'
          ? '课程名单由授课教师或管理员安排教学班后自动开放。'
          : (hasActiveFilters ? '尝试调整搜索词或状态筛选条件。' : '没有符合条件的课程')"
        @retry="fetchCourses"
      >
        <div class="course-table" role="region" aria-label="课程列表">
          <div class="course-table-head" aria-hidden="true">
            <span>课程 / 授课教师</span>
            <span>学习进度</span>
            <span>下一课时</span>
            <span>状态</span>
            <span class="is-right">操作</span>
          </div>

          <div class="course-list">
            <article
              v-for="row in filteredRows"
              :key="[row.course.id, row.offering?.id ?? 'none'].join(':')"
              class="course-row"
              :class="{ 'is-inaccessible': rowAccessState(row) === 'inaccessible' }"
            >
              <div class="course-col-identity">
                <button
                  type="button"
                  class="course-row-link"
                  :disabled="rowAccessState(row) === 'inaccessible'"
                  @click="openCourse(row)"
                >
                  <CourseIdentity
                    compact
                    :title="row.course.title"
                    :meta="offeringMeta(row)"
                    :cover-url="getCourseCoverUrl(row.course)"
                  />
                </button>
              </div>

              <div class="course-row-progress">
                <span v-if="!row.enrolled" class="progress-text is-muted">
                  {{ rowAccessState(row) === 'inaccessible' ? '—' : '尚未加入' }}
                </span>
                <span v-else-if="!row.progress" class="progress-text is-muted">进度暂不可用</span>
                <span v-else-if="!row.done && row.progress.percent === 100" class="progress-text ws-mono">
                  已学 {{ row.progress.completed }} / {{ row.progress.total }} 课时
                </span>
                <template v-else>
                  <span class="progress-text ws-mono">
                    {{ row.progress.completed }} / {{ row.progress.total }} 课时 · {{ row.progress.percent }}%
                  </span>
                  <div class="progress-bar-wrap">
                    <UiProgress :value="row.progress.percent" />
                  </div>
                </template>
              </div>

              <div class="course-col-next">
                <span class="action-next">{{ nextText(row) }}</span>
              </div>

              <div class="course-col-status">
                <span class="status-text" :class="`is-${rowStatusMeta(row).tone}`">
                  {{ rowStatusMeta(row).label }}
                </span>
              </div>

              <div class="course-row-action">
                <div class="action-buttons">
                  <template v-if="rowAccessState(row) === 'enrolled'">
                    <button
                      type="button"
                      class="ws-link continue-btn"
                      @click="openCourse(row, row.nextId)"
                    >
                      {{ primaryActionLabel(row) }}
                    </button>
                    <button
                      type="button"
                      class="ws-link is-muted-link detail-btn"
                      @click="openCourse(row)"
                    >
                      课程详情
                    </button>
                    <WsActionMenu
                      :items="rowMenuItems(row)"
                      :label="`${row.course.title} 更多操作`"
                      icon="more"
                      @select="item => onRowMenuSelect(row, item)"
                    />
                  </template>
                  <template v-else-if="rowAccessState(row) === 'enrollable'">
                    <button
                      type="button"
                      class="ws-link detail-btn"
                      @click="openCourse(row)"
                    >
                      查看并加入
                    </button>
                  </template>
                  <template v-else-if="rowAccessState(row) === 'inaccessible'">
                    <span class="ws-muted inaccessible-note">不可访问</span>
                  </template>
                  <template v-else>
                    <span class="pending-assign-note">等待管理员安排教学班</span>
                    <button
                      type="button"
                      class="ws-link is-muted-link detail-btn"
                      @click="openCourse(row)"
                    >
                      课程详情
                    </button>
                  </template>
                </div>
              </div>
            </article>
          </div>
          <p class="course-total ws-muted">共 {{ filteredRows.length }} 条</p>
        </div>
      </DashboardAsyncState>

      <div v-if="!loading && !error && filteredRows.length === 0 && hasActiveFilters" class="clear-filter-wrap">
        <button type="button" class="ws-btn ws-btn-sm" @click="clearFilters">清空筛选条件</button>
      </div>

      <section id="historical-courses" ref="historySectionRef" class="historical-courses">
        <div class="history-head">
          <div>
            <h2 class="history-title">往期学习记录</h2>
            <p class="ws-muted history-note">
              已结束的课程可从往期成绩和提交记录查看。切换教学班后，原记录仍保留在原班级。
            </p>
          </div>
          <button
            type="button"
            class="ws-link"
            @click="router.push({ path: '/student/feedback', query: { scope: 'history' } })"
          >
            往期提交记录
          </button>
        </div>

        <p v-if="gradesLoading" role="status" class="ws-muted">正在查找往期课程成绩…</p>
        <div v-else-if="gradesError" role="alert" class="ws-alert is-danger history-error">
          <span>往期成绩入口加载失败。</span>
          <button type="button" class="ws-btn ws-btn-sm" @click="fetchGradeOfferings">重试</button>
        </div>
        <div v-else-if="historicalCourses.length" class="history-list">
          <article v-for="course in historicalCourses" :key="course.id" class="historical-course">
            <div class="history-copy">
              <h3>{{ course.title }}</h3>
              <p class="ws-muted">
                {{ course.offerings.map(item => [item.class_name, item.term_name].filter(Boolean).join(' · ')).join('；') }}
              </p>
            </div>
            <button type="button" class="ws-btn ws-btn-sm" @click="goGrades(course.id)">
              查看课程成绩
            </button>
          </article>
        </div>
      </section>
    </div>
  </AppLayout>
</template>

<style scoped>
.courses-page {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.sub-sep {
  color: var(--ws-border-strong, #cfd5cf);
}

.page-count {
  font-variant-numeric: tabular-nums;
}

.course-toolbar {
  gap: 12px 16px;
}

.sort-select {
  min-width: 156px;
}

.search-wrap {
  width: min(280px, 100%);
}

.search-box {
  position: relative;
  display: flex;
  align-items: center;
  width: 100%;
}

.search-icon {
  position: absolute;
  left: 12px;
  color: var(--ws-muted, #596862);
  pointer-events: none;
}

.search-input {
  padding-left: 36px;
  padding-right: 32px;
}

.search-clear {
  position: absolute;
  right: 8px;
  display: inline-grid;
  place-items: center;
  width: 24px;
  height: 24px;
  border: 0;
  border-radius: var(--ws-radius, 4px);
  background: transparent;
  color: var(--ws-muted, #596862);
  cursor: pointer;
}

.search-clear:hover {
  background: var(--ws-surface-hover, #f4f5f1);
  color: var(--ws-ink, #222a29);
}

.course-table {
  display: flex;
  flex-direction: column;
}

.course-table-head {
  display: grid;
  grid-template-columns: minmax(220px, 2fr) minmax(150px, 1.1fr) minmax(150px, 1.15fr) 100px minmax(170px, auto);
  gap: 16px;
  align-items: center;
  height: var(--ws-table-head-h, 42px);
  padding: 0 12px;
  border-top: 1px solid var(--ws-border, #e1e4df);
  border-bottom: 1px solid var(--ws-border, #e1e4df);
  background: var(--ws-surface-subtle, #f6f6f2);
  color: var(--ws-muted, #596862);
  font-size: var(--ws-secondary-size, 13px);
  font-weight: 500;
}

.course-table-head .is-right {
  text-align: right;
}

.course-list {
  display: flex;
  flex-direction: column;
}

.course-row {
  display: grid;
  grid-template-columns: minmax(220px, 2fr) minmax(150px, 1.1fr) minmax(150px, 1.15fr) 100px minmax(170px, auto);
  gap: 16px;
  align-items: center;
  min-height: 70px;
  padding: 14px 12px;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
  background: var(--ws-canvas, #ffffff);
  transition: background var(--ws-duration, 150ms) ease;
}

.course-row:hover {
  background: #fafaf7;
}

.course-row.is-inaccessible {
  opacity: 0.72;
}

.course-col-identity {
  min-width: 0;
}

.course-row-link {
  display: block;
  width: 100%;
  padding: 0;
  border: 0;
  background: transparent;
  text-align: left;
  cursor: pointer;
}

.course-row-link:disabled {
  cursor: default;
}

.course-row-link:hover:not(:disabled) :deep(.course-identity__title) {
  color: var(--ws-primary, #136548);
}

.course-row-progress {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.progress-text {
  font-size: var(--ws-secondary-size, 13px);
  color: var(--ws-ink, #222a29);
}

.progress-text.is-muted {
  color: var(--ws-muted, #596862);
}

.progress-bar-wrap {
  max-width: 148px;
}

.course-col-next {
  min-width: 0;
}

.action-next {
  display: block;
  font-size: var(--ws-secondary-size, 13px);
  color: var(--ws-ink, #222a29);
  line-height: 1.45;
  overflow-wrap: anywhere;
}

.course-col-status {
  min-width: 0;
}

.status-text {
  font-size: var(--ws-secondary-size, 13px);
  font-weight: 500;
  white-space: nowrap;
}

.status-text.is-primary { color: var(--ws-primary, #136548); }
.status-text.is-info { color: var(--ws-info, #3e6a9a); }
.status-text.is-danger { color: var(--ws-danger, #a23e33); }
.status-text.is-muted { color: var(--ws-muted, #596862); }

.course-row-action {
  display: flex;
  justify-content: flex-end;
  min-width: 0;
}

.action-buttons {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 10px 14px;
  font-size: var(--ws-secondary-size, 13px);
}

.is-muted-link {
  color: var(--ws-muted, #596862);
  font-weight: 400;
}

.is-muted-link:hover {
  color: var(--ws-primary, #136548);
}

.pending-assign-note,
.inaccessible-note {
  font-size: 12px;
  color: var(--ws-muted, #596862);
  white-space: nowrap;
}

.course-total {
  margin: 12px 12px 0;
  font-size: var(--ws-secondary-size, 13px);
  font-variant-numeric: tabular-nums;
}

.clear-filter-wrap {
  display: flex;
  justify-content: center;
  margin-top: -12px;
}

.historical-courses {
  display: flex;
  flex-direction: column;
  gap: 14px;
  margin-top: 12px;
  padding-top: 24px;
  border-top: 1px solid var(--ws-border, #e1e4df);
}

.history-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px 20px;
}

.history-title {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  color: var(--ws-ink, #222a29);
}

.history-note {
  margin: 6px 0 0;
  font-size: var(--ws-secondary-size, 13px);
  line-height: 1.55;
}

.history-error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
}

.history-list {
  display: flex;
  flex-direction: column;
  border-top: 1px solid var(--ws-border, #e1e4df);
}

.historical-course {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px 20px;
  padding: 14px 4px;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
  overflow-wrap: anywhere;
}

.history-copy {
  min-width: 0;
  flex: 1;
}

.history-copy h3 {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  color: var(--ws-ink, #222a29);
}

.history-copy p {
  margin: 4px 0 0;
  font-size: var(--ws-secondary-size, 13px);
}

.side-exam-btn {
  width: calc(100% - 20px);
  border: 0;
  border-left: 3px solid var(--ws-warning, #9a5a16);
  text-align: left;
  cursor: pointer;
}

@media (max-width: 980px) {
  .course-table-head {
    display: none;
  }
  .course-row {
    grid-template-columns: minmax(0, 1fr);
    gap: 10px;
    padding: 16px 4px;
  }
  .course-row-action {
    justify-content: flex-start;
  }
  .action-buttons {
    justify-content: flex-start;
  }
  .course-total {
    margin-inline: 4px;
  }
}

@media (max-width: 640px) {
  .course-toolbar {
    flex-direction: column;
    align-items: stretch;
  }
  .search-wrap {
    width: 100%;
    margin-left: 0;
  }
}
</style>
