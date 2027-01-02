<script setup>
// E01 / E02 / E10 考试管理列表：A01 版式 + 服务端筛选/分页 + URL 恢复 + 创建考试短窗口提醒。
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import ExamCreateDialog from '../../components/teacher/exam/ExamCreateDialog.vue'
import ExamPagination from '../../components/teacher/exam/ExamPagination.vue'
import TeacherActionMenu from '../../components/teacher/ui/TeacherActionMenu.vue'
import { examsAPI } from '../../api/exams.js'
import { offeringsAPI } from '../../api/offerings.js'
import { coursesAPI } from '../../api/courses.js'
import { useAppStore } from '../../stores/app.js'
import { useAuthStore } from '../../stores/auth.js'
import { useTeacherContext } from '../../stores/teacherContext.js'
import { areaPathForRole } from '../../router/roleHome.js'
import { createLatestRequestGuard } from '../../utils/latestRequest.js'
import { fetchAllPages } from '../../utils/pagination.js'
import { buildExamListReturnQuery } from '../../utils/taskEditorNavigation.js'
import { DEFAULT_TEACHING_TIMEZONE } from '../../utils/teacherTime.js'
import { useExamSearch } from '../../components/teacher/exam/useExamSearch.js'
import {
  EXAM_KIND_OPTIONS, examDisplayPhase, examKindLabel, examPhaseLabel, formatExamDateTime,
  normalizeExamCounts, teachingTimeZoneOffsetLabel, timingShortLabel,
} from '../../components/teacher/exam/examMeta.js'
import '../../components/teacher/exam/examA01.css'

const route = useRoute()
const router = useRouter()
const app = useAppStore()
const auth = useAuthStore()
const teacherContext = useTeacherContext()

const isAdmin = computed(() => String(route.path || '').startsWith('/admin') || auth.role === 'admin' || auth.isAdmin === true)
const area = suffix => areaPathForRole(isAdmin.value ? 'admin' : 'teacher', suffix)

const TABS = [
  { key: 'all', label: '全部考试' },
  { key: 'active', label: '进行中' },
  { key: 'upcoming', label: '未开始' },
  { key: 'ended', label: '已结束' },
  { key: 'draft', label: '草稿' },
]
const TAB_KEYS = new Set(TABS.map(tab => tab.key))
const KIND_KEYS = new Set(EXAM_KIND_OPTIONS.map(option => option.value))
const SORT_OPTIONS = [
  { value: 'updated_desc', label: '按最近更新' },
  { value: 'title_asc', label: '按考试名称' },
]
const SORT_KEYS = new Set(SORT_OPTIONS.map(option => option.value))
const PAGE_SIZES = [10, 20, 50]

const initialQuery = route.query || {}
function restoreTab(query) {
  if (TAB_KEYS.has(query.tab)) return query.tab
  if (query.status === 'draft') return 'draft'
  if (query.status === 'ended') return 'ended'
  return 'all'
}
const tab = ref(restoreTab(initialQuery))
const kind = ref(KIND_KEYS.has(initialQuery.kind) ? initialQuery.kind : (KIND_KEYS.has(initialQuery.exam_kind) ? initialQuery.exam_kind : 'all'))
const sort = ref(SORT_KEYS.has(initialQuery.sort) ? initialQuery.sort : 'updated_desc')
const initialPage = Math.max(1, Number.parseInt(initialQuery.page, 10) || 1)
const initialSize = Number.parseInt(initialQuery.size ?? initialQuery.page_size, 10)
const page = ref(initialPage)
const pageSize = ref(PAGE_SIZES.includes(initialSize) ? initialSize : 10)

const exams = ref([])
const courses = ref([])
const creationCourses = computed(() => courses.value.map(course => ({
  ...course,
  can_write_template: isAdmin.value || (auth.user?.id != null && Number(course.teacher_id) === Number(auth.user.id)),
})))
const offerings = ref([])
const loading = ref(true)
const loadError = ref(false)
const total = ref(0)
const examRequests = createLatestRequestGuard()
let disposed = false

const createOpen = ref(false)
const createSaving = ref(false)
const createError = ref('')
const defaultOfferingId = (() => {
  const value = Number(initialQuery.offering_id)
  return Number.isSafeInteger(value) && value > 0 ? value : null
})()
const scopeAll = ref(initialQuery.scope === 'all')
// Dashboard/deep links carry offering_id; keep the sidebar context in sync with it.
if (!isAdmin.value && defaultOfferingId && typeof teacherContext.setOffering === 'function') {
  try { teacherContext.setOffering(defaultOfferingId) } catch { /* context is optional */ }
}
const contextReady = computed(() => Boolean(teacherContext.state?.ready))
const contextOfferingId = computed(() => {
  const value = teacherContext.state?.offeringId
  return Number.isSafeInteger(value) && value > 0 ? value : null
})
const contextTermId = computed(() => {
  const value = teacherContext.state?.termId
  return Number.isSafeInteger(value) && value > 0 ? value : null
})
const effectiveOfferingId = computed(() => {
  if (isAdmin.value) return defaultOfferingId
  if (contextOfferingId.value) return contextOfferingId.value
  if (!contextReady.value && !contextTermId.value) return defaultOfferingId
  return null
})
const scopeOfferingId = computed(() => {
  if (isAdmin.value || scopeAll.value) return null
  return contextOfferingId.value
})
const scopeTermId = computed(() => {
  if (isAdmin.value || scopeAll.value || scopeOfferingId.value) return null
  return contextTermId.value
})
const currentOffering = computed(() => teacherContext.currentOffering?.value || null)
const currentTerm = computed(() => teacherContext.currentTerm?.value || null)
const contextTitle = computed(() => {
  const offering = currentOffering.value
  if (offering) return offering.title || offering.course_title || '当前教学班'
  if (effectiveOfferingId.value) return `当前教学班 #${effectiveOfferingId.value}`
  return ''
})
const scopeTermLabel = computed(() => {
  if (isAdmin.value || contextTitle.value) return ''
  if (currentTerm.value?.name) return currentTerm.value.name
  if (contextTermId.value) return `学期 #${contextTermId.value}`
  return ''
})
const contextLabel = computed(() => {
  const offering = currentOffering.value
  if (!offering) return ''
  return [offering.class_name || offering.students_class_name, offering.code || offering.offering_code].filter(Boolean).join(' · ')
})

const pageCount = computed(() => Math.max(1, Math.ceil(total.value / pageSize.value)))
const hasFilter = computed(() => tab.value !== 'all' || kind.value !== 'all' || Boolean(search.applied.value))
const timeZoneOffset = teachingTimeZoneOffsetLabel(DEFAULT_TEACHING_TIMEZONE)
const timeZoneSummary = `${timeZoneOffset} · ${DEFAULT_TEACHING_TIMEZONE}`

function examContextParts(exam) {
  const offering = exam.offering_id != null
    ? offerings.value.find(item => Number(item.id) === Number(exam.offering_id))
    : null
  const course = exam.course_id != null
    ? courses.value.find(item => Number(item.id) === Number(exam.course_id))
    : null
  const courseTitle = exam.course_title || offering?.course_title || course?.title || ''
  const offeringCode = exam.offering_code || offering?.code || offering?.offering_code || ''
  const rawClassName = exam.class_name || exam.offering_name || offering?.class_name || offering?.name || ''
  const className = courseTitle && rawClassName.startsWith(`${courseTitle} · `)
    ? rawClassName.slice(courseTitle.length + 3)
    : rawClassName
  const termName = exam.term_name || offering?.term_name || ''
  const parts = []
  if (courseTitle) parts.push(courseTitle)
  if (offeringCode) parts.push(offeringCode)
  if (className && className !== courseTitle) parts.push(className)
  if (termName) parts.push(termName)
  return parts
}
function examContextText(exam) {
  return examContextParts(exam).join(' · ')
}
function examListReturnQuery() {
  return buildExamListReturnQuery(buildUrlQuery())
}

function linkQuery(extra = {}) {
  const query = {}
  const offeringId = effectiveOfferingId.value
  if (offeringId) query.offering_id = String(offeringId)
  if (route.query?.from) query.from = route.query.from
  if (route.query?.scope === 'all') query.scope = 'all'
  return { ...query, ...extra }
}
function navigate(path, extra = {}) {
  const query = linkQuery(extra)
  return router.push(Object.keys(query).length ? { path, query } : path)
}

const search = useExamSearch({
  initial: typeof initialQuery.q === 'string' ? initialQuery.q : '',
  delay: 250,
  onSearch() { applySearch() },
})
function applySearch() {
  page.value = 1
  syncUrl()
  fetchExams()
}

function buildUrlQuery() {
  const base = { ...(route.query || {}) }
  for (const key of ['tab', 'kind', 'exam_kind', 'status', 'phase', 'sort', 'q', 'page', 'size', 'page_size', 'offering_id', 'scope', 'create']) delete base[key]
  const query = { ...base }
  const activeOfferingId = effectiveOfferingId.value
  if (activeOfferingId) query.offering_id = String(activeOfferingId)
  if (scopeAll.value && (activeOfferingId || (!isAdmin.value && contextTermId.value))) query.scope = 'all'
  if (tab.value !== 'all') query.tab = tab.value
  if (kind.value !== 'all') query.kind = kind.value
  if (sort.value !== 'updated_desc') query.sort = sort.value
  if (search.applied.value) query.q = search.applied.value
  if (page.value > 1) query.page = String(page.value)
  if (pageSize.value !== 10) query.size = String(pageSize.value)
  return query
}
function syncUrl() {
  if (typeof router.replace !== 'function') return
  try {
    const result = router.replace({ path: route.path || area('/exams'), query: buildUrlQuery() })
    if (result?.catch) result.catch(() => {})
  } catch { /* URL restoration still works on next load via API state */ }
}

function fetchParams() {
  const params = { page: page.value, page_size: pageSize.value, sort: sort.value }
  if (tab.value === 'active' || tab.value === 'upcoming') {
    params.status = 'published'
    params.phase = tab.value
  } else if (tab.value === 'ended') {
    params.status = 'ended'
  } else if (tab.value === 'draft') {
    params.status = 'draft'
  }
  if (kind.value !== 'all') params.exam_kind = kind.value
  if (search.applied.value) params.q = search.applied.value
  if (scopeOfferingId.value) params.offering_id = scopeOfferingId.value
  else if (scopeTermId.value) params.academic_term_id = scopeTermId.value
  return params
}

// 侧栏在子组件挂载时开始加载教学班。在首次范围确定前，不渲染会被
// 下一次请求卸载的全校列表，筛选和页码则保留到首次查询。
let waitingForInitialScope = false
async function fetchExams() {
  if (disposed || waitingForInitialScope) return
  const token = examRequests.begin()
  loadError.value = false
  loading.value = true
  try {
    const res = await examsAPI.list(fetchParams())
    if (!examRequests.isLatest(token) || disposed) return
    const items = res.data.items || (Array.isArray(res.data) ? res.data : [])
    exams.value = items
    total.value = Number(res.data.total ?? items.length)
    // Server pagination: if deletion/filtering emptied the tail page, fall back one page.
    if (!items.length && page.value > 1 && total.value > 0) {
      const lastPage = Math.max(1, Math.ceil(total.value / pageSize.value))
      if (page.value > lastPage) {
        page.value = lastPage
        syncUrl()
        await fetchExams()
      }
    }
  } catch {
    if (!examRequests.isLatest(token) || disposed) return
    exams.value = []
    total.value = 0
    loadError.value = true
  } finally {
    if (examRequests.isLatest(token)) loading.value = false
  }
}
async function fetchCourses() {
  try { courses.value = await fetchAllPages(params => coursesAPI.list(params)) } catch { courses.value = [] }
}
async function fetchOfferings() {
  try { offerings.value = (await offeringsAPI.options()).data.items || [] } catch {
    offerings.value = []
    app.showToast('授课班级加载失败，请刷新后选择班级', 'error')
  }
}

function setTab(key) {
  if (key === tab.value) return
  tab.value = key
  page.value = 1
  syncUrl()
  fetchExams()
}
function applyFilters() {
  page.value = 1
  syncUrl()
  fetchExams()
}
function clearFilters() {
  tab.value = 'all'
  kind.value = 'all'
  search.reset('')
  page.value = 1
  syncUrl()
  fetchExams()
}
function changePage(nextPage) {
  if (nextPage < 1 || nextPage > pageCount.value || nextPage === page.value) return
  page.value = nextPage
  syncUrl()
  fetchExams()
}
function changePageSize(nextSize) {
  if (!PAGE_SIZES.includes(nextSize) || nextSize === pageSize.value) return
  pageSize.value = nextSize
  page.value = 1
  syncUrl()
  fetchExams()
}
function toggleScope() {
  scopeAll.value = !scopeAll.value
  page.value = 1
  syncUrl()
}
function clearSearch() {
  // The search hook publishes the cleared value once through onSearch.
  search.clear()
}

function displayPhase(exam) {
  return examDisplayPhase(exam, { now: Date.now() })
}
function examCounts(exam) {
  return normalizeExamCounts(exam)
}
function goEdit(exam) {
  navigate(area(`/exams/${exam.id}/edit`), examListReturnQuery())
}
function goGrades(exam, status) {
  navigate(area(`/exams/${exam.id}/grades`), status ? { status } : {})
}
function goProctor(exam) {
  if (isAdmin.value) return goGrades(exam)
  navigate(`/teacher/exams/${exam.id}/proctor`)
}
function primaryAction(exam) {
  const phase = displayPhase(exam)
  if (phase === 'active') {
    return isAdmin.value
      ? { key: 'grades', label: '查看成绩', handler: () => goGrades(exam) }
      : { key: 'proctor', label: '进入监考', handler: () => goProctor(exam) }
  }
  if (phase === 'ended') return { key: 'grades', label: '成绩分析', handler: () => goGrades(exam) }
  if (phase === 'upcoming') return { key: 'edit', label: '查看设置', handler: () => goEdit(exam) }
  return { key: 'edit', label: '编辑试卷', handler: () => goEdit(exam) }
}
function rowMenu(exam) {
  const phase = displayPhase(exam)
  const primary = primaryAction(exam).key
  const items = []
  if (primary !== 'edit') items.push({ key: 'edit', label: phase === 'upcoming' ? '查看设置' : '编辑试卷' })
  if (primary !== 'grades') items.push({ key: 'grades', label: phase === 'draft' ? '查看成绩' : '查看成绩' })
  if (!isAdmin.value && primary !== 'proctor') items.push({ key: 'proctor', label: '进入监考', disabled: phase === 'draft' })
  if (phase === 'draft') items.push({ key: 'publish-check', label: '发布检查', dividerBefore: true })
  return items
}
function onMenuSelect(item, exam) {
  if (item.key === 'edit') goEdit(exam)
  else if (item.key === 'grades') goGrades(exam)
  else if (item.key === 'proctor') goProctor(exam)
  else if (item.key === 'publish-check') goEdit(exam)
}
function openCount(exam, status) {
  if (displayPhase(exam) === 'draft') return
  goGrades(exam, status)
}
function countText(value, exam) {
  if (displayPhase(exam) === 'draft') return '—'
  return value == null ? '—' : String(value)
}

function openCreateModal() {
  createError.value = ''
  createOpen.value = true
}
function closeCreateModal() {
  if (createSaving.value) return
  createOpen.value = false
  createError.value = ''
}
async function handleSave(payload) {
  if (createSaving.value) return
  createSaving.value = true
  createError.value = ''
  try {
    const res = await examsAPI.create(payload)
    app.showToast('考试草稿已创建，请继续编辑试卷', 'success')
    createOpen.value = false
    await fetchExams()
    if (res?.data?.id) navigate(area(`/exams/${res.data.id}/edit`), examListReturnQuery())
  } catch (error) {
    createError.value = error?.response?.data?.detail?.message || error?.message || '创建失败，请检查网络后重试。表单内容已保留。'
  } finally {
    createSaving.value = false
  }
}

// 新会话直接打开 /teacher/exams?page=2：teacherContext 稍后才会自动选中第一个教学班。
// 这次“自动补全上下文”只追加 offering_id，不能把深链里的 page/filter 重置回第一页。
let awaitingAutoOffering = !isAdmin.value && !scopeAll.value && !contextOfferingId.value && !contextTermId.value
watch([scopeOfferingId, scopeTermId], ([nextOffering, nextTerm], [prevOffering, prevTerm]) => {
  if (nextOffering === prevOffering && nextTerm === prevTerm) return
  const autoAddedOffering = awaitingAutoOffering && prevOffering == null && prevTerm == null && (nextOffering != null || nextTerm != null)
  awaitingAutoOffering = false
  if (!autoAddedOffering) page.value = 1
  syncUrl()
  fetchExams()
})

onMounted(async () => {
  if (initialQuery.create === '1' || initialQuery.create === 1 || initialQuery.create === true) createOpen.value = true
  fetchCourses()
  fetchOfferings()
  if (!isAdmin.value && !scopeAll.value && teacherContext.state?.loading) {
    waitingForInitialScope = true
    await teacherContext.load()
    waitingForInitialScope = false
  }
  await fetchExams()
})
onBeforeUnmount(() => {
  disposed = true
  examRequests.invalidate()
  search.cancel()
})
</script>

<template>
  <AppLayout content-mode="list">
    <section class="exam-a01 exam-manage">
      <header class="ta-page-head">
        <div class="exam-head-copy">
          <h1>考试管理</h1>
          <div class="exam-crumbs">
            <template v-if="isAdmin">
              <span>管理员视图</span><span class="exam-crumb-sep">/</span><span>全部课程与教学班</span>
            </template>
            <template v-else-if="contextTitle">
              <span>{{ contextTitle }}</span>
              <template v-if="contextLabel"><span class="exam-crumb-sep">/</span><span>{{ contextLabel }}</span></template>
              <span class="exam-crumb-sep">/</span>
              <button type="button" class="ta-link" @click="toggleScope">{{ scopeAll ? '仅看当前班' : '查看全部教学班' }}</button>
            </template>
            <template v-else-if="scopeTermLabel">
              <span>{{ scopeTermLabel }}</span>
              <span class="exam-crumb-sep">/</span>
              <span class="ta-muted">{{ scopeAll ? '全部教学班' : '当前学期暂无教学班' }}</span>
              <span class="exam-crumb-sep">/</span>
              <button type="button" class="ta-link" @click="toggleScope">{{ scopeAll ? '仅看当前学期' : '查看全部教学班' }}</button>
            </template>
            <template v-else>
              <span>全部教学班</span>
              <template v-if="!isAdmin"><span class="exam-crumb-sep">/</span><span class="ta-muted">从左侧选择教学班可限定范围</span></template>
            </template>
          </div>
        </div>
        <div class="ta-page-actions">
          <button type="button" class="ta-btn ta-btn-primary create-button" @click="openCreateModal">
            <AppIcon name="plus" :size="17" />创建考试
          </button>
        </div>
      </header>

      <div class="exam-tabs" role="tablist" aria-label="考试状态">
        <button
          v-for="item in TABS"
          :key="item.key"
          type="button"
          role="tab"
          class="exam-tab"
          :class="{ 'is-active': tab === item.key }"
          :aria-selected="tab === item.key"
          @click="setTab(item.key)"
        >{{ item.label }}</button>
      </div>

      <div class="list-toolbar">
        <select v-model="kind" class="exam-filter-select kind-filter" aria-label="考试类型筛选" @change="applyFilters">
          <option value="all">全部类型</option>
          <option v-for="option in EXAM_KIND_OPTIONS" :key="option.value" :value="option.value">{{ option.label }}</option>
        </select>
        <select v-model="sort" class="exam-filter-select sort-filter" aria-label="排序" @change="applyFilters">
          <option v-for="option in SORT_OPTIONS" :key="option.value" :value="option.value">{{ option.label }}</option>
        </select>
        <label class="exam-search list-search">
          <AppIcon name="search" :size="17" />
          <input
            :value="search.text.value"
            type="search"
            placeholder="搜索考试名称或课程"
            aria-label="搜索考试名称或课程"
            autocomplete="off"
            @input="search.onInput"
            @compositionstart="search.onCompositionStart"
            @compositionend="search.onCompositionEnd"
            @keydown="search.onKeydown"
          />
          <button v-if="search.text.value" type="button" class="exam-search-clear" aria-label="清空搜索" @click="clearSearch"><AppIcon name="close" :size="14" /></button>
        </label>
      </div>

      <div class="exam-panel exam-list-panel">
        <div v-if="loading" class="exam-skeleton" aria-label="正在加载考试"><span v-for="i in 5" :key="i"></span></div>
        <div v-else-if="loadError" class="exam-empty" role="alert">
          <AppIcon name="warning" :size="28" />
          <strong>考试加载失败</strong>
          <p>当前筛选条件未生效，请重试。</p>
          <button type="button" class="ta-btn" @click="fetchExams">重试</button>
        </div>
        <div v-else-if="!exams.length" class="exam-empty">
          <AppIcon name="exam" :size="30" />
          <strong>暂无符合条件的考试</strong>
          <p>{{ hasFilter ? '调整筛选条件，或清空筛选查看全部考试。' : '还没有考试记录，创建第一场考试开始编题。' }}</p>
          <button v-if="hasFilter" type="button" class="ta-btn" @click="clearFilters">清空筛选</button>
          <button v-else type="button" class="ta-btn ta-btn-primary" @click="openCreateModal">创建考试</button>
        </div>
        <div v-else class="exam-table-scroll">
          <table class="exam-table exam-manage-table">
            <thead>
              <tr>
                <th>考试名称</th>
                <th>状态</th>
                <th :title="`教学时区：${timeZoneSummary}`">开考时间（{{ timeZoneOffset }}）</th>
                <th class="count-col">未入场</th>
                <th class="count-col">作答中</th>
                <th class="count-col">累计已交</th>
                <th class="count-col">应考</th>
                <th class="is-actions">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="exam in exams" :key="exam.id" :data-exam-id="exam.id">
                <td>
                  <strong class="exam-cell-title">{{ exam.title }}</strong>
                  <span v-if="examContextText(exam)" class="exam-cell-context">{{ examContextText(exam) }}</span>
                  <span class="exam-cell-sub">
                    {{ exam.makeup_for_id ? '补考' : examKindLabel(exam.exam_kind) }} · {{ timingShortLabel(exam.timing_mode) }}
                    <template v-if="exam.makeup_for_id"> · 关联正考 #{{ exam.makeup_for_id }}</template>
                  </span>
                </td>
                <td>
                  <span class="exam-state" :class="`is-${displayPhase(exam)}`">
                    <span class="state-mark" aria-hidden="true"></span>{{ examPhaseLabel(displayPhase(exam)) }}
                  </span>
                </td>
                <td class="start-cell" :title="exam.start_at ? `${formatExamDateTime(exam.start_at)} (${DEFAULT_TEACHING_TIMEZONE})` : ''">
                  <template v-if="exam.start_at">
                    <span class="ta-mono start-datetime">{{ formatExamDateTime(exam.start_at, { showZone: false }) }}</span>
                    <span class="exam-cell-sub ta-mono start-tz">{{ timeZoneSummary }}</span>
                  </template>
                  <span v-else class="ta-muted">未设置</span>
                </td>
                <td class="is-numeric count-cell">
                  <button
                    v-if="displayPhase(exam) !== 'draft' && examCounts(exam).notEntered != null"
                    type="button"
                    class="exam-count-link"
                    :aria-label="`${exam.title}：未入场 ${examCounts(exam).notEntered} 人，查看未入场名单`"
                    @click="openCount(exam, 'not_entered')"
                  >{{ countText(examCounts(exam).notEntered, exam) }}</button>
                  <span v-else>{{ countText(examCounts(exam).notEntered, exam) }}</span>
                </td>
                <td class="is-numeric count-cell">
                  <button
                    v-if="displayPhase(exam) !== 'draft' && examCounts(exam).inProgress != null"
                    type="button"
                    class="exam-count-link"
                    :aria-label="`${exam.title}：作答中 ${examCounts(exam).inProgress} 人，查看作答中名单`"
                    @click="openCount(exam, 'in_progress')"
                  >{{ countText(examCounts(exam).inProgress, exam) }}</button>
                  <span v-else>{{ countText(examCounts(exam).inProgress, exam) }}</span>
                </td>
                <td class="is-numeric count-cell">
                  <button
                    v-if="displayPhase(exam) !== 'draft' && examCounts(exam).submittedTotal != null"
                    type="button"
                    class="exam-count-link"
                    :aria-label="`${exam.title}：累计已交 ${examCounts(exam).submittedTotal} 人，查看已交卷名单`"
                    @click="openCount(exam, 'submitted_total')"
                  >{{ countText(examCounts(exam).submittedTotal, exam) }}</button>
                  <span v-else>{{ countText(examCounts(exam).submittedTotal, exam) }}</span>
                  <span v-if="displayPhase(exam) !== 'draft' && examCounts(exam).graded != null" class="exam-cell-sub count-sub">已评分 {{ examCounts(exam).graded }}</span>
                </td>
                <td class="is-numeric count-cell">
                  <span v-if="displayPhase(exam) === 'draft'" class="ta-muted">未发布</span>
                  <span v-else>{{ examCounts(exam).expected }}</span>
                </td>
                <td class="is-actions">
                  <span class="exam-row-actions">
                    <button type="button" class="exam-row-action" @click="primaryAction(exam).handler()">{{ primaryAction(exam).label }}</button>
                    <TeacherActionMenu
                      :items="rowMenu(exam)"
                      :label="`${exam.title} 更多操作`"
                      @select="item => onMenuSelect(item, exam)"
                    />
                  </span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-if="!loading && !loadError && exams.length" class="list-foot">
          <ExamPagination
            :page="page"
            :page-count="pageCount"
            :total="total"
            :page-size="pageSize"
            unit-suffix="场考试"
            aria-label="考试列表分页"
            @change="changePage"
            @update:page-size="changePageSize"
          />
        </div>
      </div>
    </section>

    <ExamCreateDialog
      :open="createOpen"
      :courses="creationCourses"
      :offerings="offerings"
      :saving="createSaving"
      :error="createError"
      @save="handleSave"
      @close="closeCreateModal"
    />
  </AppLayout>
</template>

<style scoped>
.exam-manage { display: flex; flex-direction: column; }
.exam-head-copy { min-width: 0; }
.list-toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; margin: 18px 0 14px; }
.kind-filter, .sort-filter { min-width: 132px; }
.list-search { margin-left: auto; width: min(320px, 100%); }
.exam-list-panel { min-width: 0; }
.exam-manage-table th.count-col, .exam-manage-table td.count-cell { text-align: left; width: 92px; }
.exam-manage-table th:first-child { min-width: 260px; }
.exam-manage-table th:nth-child(2) { width: 96px; }
.exam-manage-table th:nth-child(3) { width: 192px; }
.exam-manage-table th:last-child { width: 170px; }
.exam-cell-context { display: block; margin-top: 3px; color: #37433f; font-size: 12px; line-height: 1.45; }
.start-datetime { display: block; font-size: 13px; color: var(--ta-ink); }
.start-tz { font-size: 11px; }
.exam-state .state-mark { width: 6px; height: 6px; border-radius: 50%; background: currentColor; opacity: .75; }
.exam-state.is-draft .state-mark { background: transparent; border: 1px solid currentColor; }
.count-sub { color: var(--ta-faint); font-variant-numeric: tabular-nums; }
.list-foot { padding: 4px 16px 14px; border-top: 1px solid var(--ta-line); }
.start-cell { white-space: nowrap; }
@media (max-width: 1000px) {
  .exam-manage-table th:nth-child(3), .exam-manage-table td:nth-child(3) { display: none; }
  .exam-manage-table th.count-col, .exam-manage-table td.count-cell { width: auto; }
}
@media (max-width: 720px) {
  .list-toolbar { align-items: stretch; }
  .kind-filter, .sort-filter { flex: 1 1 140px; }
  .list-search { margin-left: 0; width: 100%; }
  .list-foot { padding-inline: 10px; }
  .exam-panel { border-left: 0; border-right: 0; }
}
</style>
