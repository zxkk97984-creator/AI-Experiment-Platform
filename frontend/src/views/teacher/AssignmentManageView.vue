<script setup>
// C01 作业管理（教师端 A01 外壳下）
// - 服务端搜索 / 筛选 / 排序 / 分页，参数与 URL 双向恢复
// - 列表直接显示 已交齐 / 应交 真实进度（progress 或兼容 submitted_count/student_count）
// - 0、未分配学生、待安排、草稿未发布、加载失败均有不同文案；加载失败可重试
// - 点击进度或「看名单」打开 C06 右侧抽屉（约 520px），关闭还原原页滚动
// - 创建走 C02（独立组件）；发布不提供一键直发，统一进入编辑页的预检 → C07 确认流程
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import TeacherDialog from '../../components/teacher/ui/TeacherDialog.vue'
import TeacherDateTimeField from '../../components/teacher/ui/TeacherDateTimeField.vue'
import TeacherActionMenu from '../../components/teacher/ui/TeacherActionMenu.vue'
import AssignmentCreateDialog from '../../components/grading/AssignmentCreateDialog.vue'
import AssignmentRosterDrawer from '../../components/grading/AssignmentRosterDrawer.vue'
import { assignmentsAPI } from '../../api/assignments.js'
import { coursesAPI } from '../../api/courses.js'
import { offeringClassLabel } from '../../utils/offeringLabel.js'
import { offeringsAPI } from '../../api/offerings.js'
import { fetchAllPages } from '../../utils/pagination.js'
import { useAppStore } from '../../stores/app.js'
import { parseApiDateTime } from '../../utils/format.js'
import { formatTeachingDateTime, zonedParts } from '../../utils/teacherTime.js'
import { progressDisplay, pendingSummary } from '../../components/grading/assignmentProgress.js'

const route = useRoute()
const router = useRouter()
const app = useAppStore()

const TABS = [
  { key: 'all', label: '全部作业' },
  { key: 'in_progress', label: '进行中' },
  { key: 'ended', label: '已截止' },
  { key: 'draft', label: '草稿' },
]
const PAGE_SIZES = [10, 20, 50]

const assignments = ref([])
const total = ref(0)
const loading = ref(true)
const loadedOnce = ref(false)
const loadError = ref('')
const retryingId = ref(null)

const queryInput = ref('')
const appliedQuery = ref('')
const activeTab = ref('all')
const courseFilter = ref('all')
const sortOrder = ref('updated')
const offeringFilter = ref('')
const page = ref(1)
const pageSize = ref(10)

const courses = ref([])
const offerings = ref([])

const createOpen = ref(false)
const createInitialOffering = ref(null)

const rosterOpen = ref(false)
const rosterAssignment = ref(null)
const rosterInitialGroup = ref('not_started')
let rosterScrollY = 0
let deepLinkHandled = false
let deepLinkRequest = null

let listTicket = 0
let searchTimer = null
let lastBuiltQuery = ''
let disposed = false

// 路由切换时，旧页的查询监听可能先于卸载触发。只同步本页的筛选参数。
function isAssignmentPage() {
  return !disposed && route.path === '/teacher/assignments'
}

// ── URL 状态 ────────────────────────────────────────────────────────────
function firstQueryValue(value) {
  if (Array.isArray(value)) return value[0] ?? ''
  return value == null ? '' : String(value)
}
function positiveInt(value, fallback) {
  const n = Number(firstQueryValue(value))
  return Number.isSafeInteger(n) && n > 0 ? n : fallback
}
function normalizeStateFromQuery(q = {}) {
  const rawTab = firstQueryValue(q.tab)
  let tab = ['all', 'in_progress', 'ended', 'draft'].includes(rawTab) ? rawTab : 'all'
  // 兼容旧链接：?status=draft|published&deadline=open|ended
  if (!rawTab) {
    const legacyStatus = firstQueryValue(q.status)
    const legacyDeadline = firstQueryValue(q.deadline)
    if (legacyStatus === 'draft') tab = 'draft'
    else if (legacyStatus === 'published' && legacyDeadline === 'ended') tab = 'ended'
    else if ((legacyStatus === 'published' && legacyDeadline === 'open') || legacyDeadline === 'open') tab = 'in_progress'
  }
  const rawSort = firstQueryValue(q.sort)
  const rawSize = positiveInt(q.page_size, 10)
  return {
    q: firstQueryValue(q.q),
    tab,
    course_id: firstQueryValue(q.course_id) || 'all',
    sort: ['updated', 'title', 'due'].includes(rawSort) ? rawSort : 'updated',
    page: positiveInt(q.page, 1),
    page_size: PAGE_SIZES.includes(rawSize) ? rawSize : 10,
    offering_id: firstQueryValue(q.offering_id),
  }
}

function buildUrlQuery() {
  const next = {}
  const q = appliedQuery.value.trim()
  if (q) next.q = q
  if (activeTab.value !== 'all') next.tab = activeTab.value
  if (courseFilter.value !== 'all') next.course_id = String(courseFilter.value)
  if (sortOrder.value !== 'updated') next.sort = sortOrder.value
  if (page.value > 1) next.page = String(page.value)
  if (pageSize.value !== 10) next.page_size = String(pageSize.value)
  if (offeringFilter.value) next.offering_id = offeringFilter.value
  if (rosterOpen.value && rosterAssignment.value?.id) {
    next.view = 'roster'
    next.task = String(rosterAssignment.value.id)
    if (rosterInitialGroup.value && rosterInitialGroup.value !== 'all') next.roster_group = rosterInitialGroup.value
  }
  const preserved = firstQueryValue(route.query?.from)
  if (preserved) next.from = preserved
  return next
}

function stableQuery(query = {}) {
  return JSON.stringify(Object.entries(query || {})
    .map(([key, value]) => [key, Array.isArray(value) ? value[0] : value])
    .filter(([, value]) => value !== undefined && value !== null && String(value) !== '')
    .map(([key, value]) => [key, String(value)])
    .sort(([a], [b]) => a.localeCompare(b)))
}
function syncUrl() {
  if (!isAssignmentPage()) return
  const next = buildUrlQuery()
  lastBuiltQuery = stableQuery(next)
  try {
    const result = router.replace?.({ path: '/teacher/assignments', query: next })
    if (result && typeof result.catch === 'function') result.catch(() => {})
  } catch { /* URL 同步失败不影响页面数据 */ }
}

function applyStateFromQuery(q) {
  const s = normalizeStateFromQuery(q)
  queryInput.value = s.q
  appliedQuery.value = s.q
  activeTab.value = s.tab
  courseFilter.value = s.course_id
  sortOrder.value = s.sort
  page.value = s.page
  pageSize.value = s.page_size
  offeringFilter.value = s.offering_id
  return s
}

function onRouteQueryChange() {
  if (!isAssignmentPage()) return
  const rawQuery = route.query || {}
  const current = stableQuery(rawQuery)
  if (current === lastBuiltQuery) return
  const wantsCreate = ['1', 'true'].includes(firstQueryValue(rawQuery.create))
  applyStateFromQuery(rawQuery)
  if (firstQueryValue(rawQuery.view) === 'roster') {
    deepLinkRequest = {
      task: firstQueryValue(rawQuery.task) || firstQueryValue(rawQuery.assignment_id),
      group: firstQueryValue(rawQuery.roster_group) || 'all',
    }
    deepLinkHandled = false
  } else if (rosterOpen.value) {
    rosterOpen.value = false
  }
  syncUrl()
  if (wantsCreate) openCreateModal()
  void fetchAssignments().then(() => {
    if (deepLinkRequest && !deepLinkHandled) return maybeOpenDeepLinkRoster()
  })
}

// ── 基础数据 ────────────────────────────────────────────────────────────
async function fetchCourses() {
  try {
    courses.value = await fetchAllPages((params) => coursesAPI.list(params))
  } catch { /* 课程筛选加载失败不影响作业列表 */ }
}
async function fetchOfferings() {
  try {
    offerings.value = (await offeringsAPI.options())?.data?.items || []
  } catch { offerings.value = [] }
}

// ── 服务端筛选 / 兜底 ───────────────────────────────────────────────────
function deadlineState(assignment) {
  if (!assignment.due_at) return 'none'
  const due = parseApiDateTime(assignment.due_at).getTime()
  if (Number.isNaN(due)) return 'none'
  return due <= Date.now() ? 'ended' : 'open'
}
function matchesState(assignment) {
  const status = assignment.status || 'draft'
  if (activeTab.value === 'draft' && status !== 'draft') return false
  if (activeTab.value === 'in_progress' && !(status === 'published' && deadlineState(assignment) !== 'ended')) return false
  if (activeTab.value === 'ended' && !(status === 'published' && deadlineState(assignment) === 'ended')) return false
  if (courseFilter.value !== 'all' && String(assignment.course_id) !== String(courseFilter.value)) return false
  if (offeringFilter.value && String(assignment.offering_id || '') !== offeringFilter.value) return false
  if (appliedQuery.value) {
    const keyword = appliedQuery.value.toLowerCase()
    const courseTitle = assignment.course_title || courses.value.find((c) => String(c.id) === String(assignment.course_id))?.title || ''
    if (!`${assignment.title || ''} ${courseTitle}`.toLowerCase().includes(keyword)) return false
  }
  return true
}
function sortLocal(items) {
  const sorted = [...items]
  if (sortOrder.value === 'title') {
    sorted.sort((a, b) => String(a.title || '').localeCompare(String(b.title || ''), 'zh-CN'))
  } else if (sortOrder.value === 'due') {
    sorted.sort((a, b) => {
      const ta = a.due_at ? parseApiDateTime(a.due_at).getTime() : Infinity
      const tb = b.due_at ? parseApiDateTime(b.due_at).getTime() : Infinity
      return ta - tb
    })
  } else {
    sorted.sort((a, b) => parseApiDateTime(b.updated_at || b.created_at || 0).getTime() - parseApiDateTime(a.updated_at || a.created_at || 0).getTime())
  }
  return sorted
}
function hasActiveListFilter() {
  return activeTab.value !== 'all' || courseFilter.value !== 'all' || Boolean(appliedQuery.value) || Boolean(offeringFilter.value)
}
function buildListParams() {
  const params = { page: page.value, page_size: pageSize.value }
  if (appliedQuery.value) params.q = appliedQuery.value
  if (activeTab.value === 'draft') params.status = 'draft'
  else if (activeTab.value === 'in_progress') { params.status = 'published'; params.deadline = 'open' }
  else if (activeTab.value === 'ended') { params.status = 'published'; params.deadline = 'ended' }
  if (courseFilter.value !== 'all') params.course_id = Number(courseFilter.value)
  if (offeringFilter.value) params.offering_id = Number(offeringFilter.value)
  params.sort = sortOrder.value
  return params
}

async function fetchAssignments({ retryOnEmpty = true } = {}) {
  const ticket = ++listTicket
  loading.value = true
  loadError.value = ''
  retryingId.value = null
  try {
    const params = buildListParams()
    const res = await assignmentsAPI.list(params)
    if (ticket !== listTicket) return
    const data = res?.data ?? {}
    let items = Array.isArray(data) ? data : (Array.isArray(data.items) ? data.items : [])
    let serverTotal = Number(data.total ?? items.length)
    // 兼容旧后端：若筛选参数被忽略（返回了不符合条件的行），回退到全量拉取 + 本地筛选/排序/分页
    const ignoredServerFilters = hasActiveListFilter() && items.some((item) => !matchesState(item))
    if (ignoredServerFilters) {
      const all = await fetchAllPages((p) => assignmentsAPI.list({ page: p.page, page_size: p.page_size }), { pageSize: 100 })
      if (ticket !== listTicket) return
      const filtered = sortLocal(all.filter((item) => matchesState(item)))
      serverTotal = filtered.length
      items = filtered.slice((page.value - 1) * pageSize.value, page.value * pageSize.value)
    }
    // 删除/筛选后当前页被删空：回退到最后一页
    const lastPage = Math.max(1, Math.ceil(serverTotal / pageSize.value))
    if (items.length === 0 && page.value > 1 && serverTotal > 0 && retryOnEmpty) {
      page.value = Math.min(page.value - 1, lastPage)
      syncUrl()
      loading.value = false
      return fetchAssignments({ retryOnEmpty: false })
    }
    assignments.value = items
    total.value = serverTotal
    loadedOnce.value = true
    // 抽屉打开时同步最新行数据（保持 _scopeLabel）
    if (rosterOpen.value && rosterAssignment.value) {
      const fresh = items.find((item) => String(item.id) === String(rosterAssignment.value.id))
      if (fresh) rosterAssignment.value = decorateRosterTarget(fresh)
    }
  } catch (e) {
    if (ticket !== listTicket) return
    loadError.value = e?.response?.data?.detail?.message || e?.message || '加载失败，请稍后重试'
  } finally {
    if (ticket === listTicket) loading.value = false
  }
  if (!deepLinkHandled) maybeOpenDeepLinkRoster(normalizeStateFromQuery(route.query || {}))
}

// ── 列表展示辅助 ────────────────────────────────────────────────────────
const pageCount = computed(() => Math.max(1, Math.ceil(total.value / pageSize.value)))
const pageNumbers = computed(() => {
  const count = pageCount.value
  const current = page.value
  if (count <= 5) return Array.from({ length: count }, (_, i) => i + 1)
  const set = new Set([1, count, current - 1, current, current + 1])
  return [...set].filter((n) => n >= 1 && n <= count).sort((a, b) => a - b)
})
const hasActiveFilters = computed(() => Boolean(appliedQuery.value) || activeTab.value !== 'all' || courseFilter.value !== 'all' || sortOrder.value !== 'updated' || Boolean(offeringFilter.value))

function courseTermStatusTag(status) {
  if (status === 'closed') return '已结课'
  if (status === 'planned') return '下学期/待开课'
  return ''
}

function courseFilterOptionLabel(course) {
  const courseOffs = offerings.value.filter((o) => String(o.course_id) === String(course.id))
  const termName = course.term_name || courseOffs.find((o) => o.term_name)?.term_name || ''
  const statusTag = courseTermStatusTag(course.term_status || courseOffs.find((o) => o.term_status)?.term_status || '')
  const code = course.code || courseOffs.find((o) => o.course_code)?.course_code || ''
  let offeringPart = ''
  if (courseOffs.length === 1) {
    offeringPart = courseOffs[0].code || offeringClassLabel(courseOffs[0]) || ''
  } else if (courseOffs.length > 1) {
    offeringPart = `${courseOffs.length} 个班`
  }
  let headcount = null
  if (courseOffs.some((o) => o.student_count != null && Number.isFinite(Number(o.student_count)))) {
    headcount = courseOffs.reduce((sum, o) => sum + (Number.isFinite(Number(o.student_count)) ? Number(o.student_count) : 0), 0)
  } else if (course.student_count != null && Number.isFinite(Number(course.student_count))) {
    headcount = Number(course.student_count)
  }
  return [
    course.title,
    termName ? `${termName}${statusTag ? `（${statusTag}）` : ''}` : statusTag,
    code || `课程 ${course.id}`,
    offeringPart,
    headcount != null ? `${headcount} 人` : '',
    code ? `ID ${course.id}` : '',
  ].filter(Boolean).join(' · ')
}

const courseTitleFor = (assignment) => assignment.course_title
  || courses.value.find((c) => String(c.id) === String(assignment.course_id))?.title || '未关联课程'
const scopeLabelFor = (assignment) => {
  if (!assignment.offering_id) {
    const course = courses.value.find((c) => String(c.id) === String(assignment.course_id))
    const term = course?.term_name || ''
    const code = course?.code || ''
    return [term, code, '共享课程模板'].filter(Boolean).join(' · ')
  }
  const offering = offerings.value.find((o) => String(o.id) === String(assignment.offering_id))
  if (!offering) return assignment.offering_label || assignment.class_name || '教学班'
  const classCode = [offeringClassLabel(offering) || offering.title, offering.code].filter(Boolean).join(' · ')
  const headcount = offering.student_count != null && Number.isFinite(Number(offering.student_count))
    ? `${Number(offering.student_count)} 人`
    : ''
  return [offering.term_name, classCode, headcount].filter(Boolean).join(' · ') || '教学班'
}
const rowSubline = (assignment) => `${courseTitleFor(assignment)} · ${scopeLabelFor(assignment)}`
const decorateRosterTarget = (assignment) => ({ ...assignment, _scopeLabel: `${courseTitleFor(assignment)} · ${scopeLabelFor(assignment)}` })

const headerContext = computed(() => {
  if (offeringFilter.value) {
    const offering = offerings.value.find((o) => String(o.id) === offeringFilter.value)
    if (offering) {
      return {
        course: offering.course_title || courses.value.find((c) => String(c.id) === String(offering.course_id))?.title || '课程',
        scope: [offeringClassLabel(offering) || offering.title, offering.code].filter(Boolean).join(' · ') || '教学班',
      }
    }
  }
  if (courseFilter.value !== 'all' && !offeringFilter.value) {
    return { course: courses.value.find((c) => String(c.id) === courseFilter.value)?.title || '课程', scope: '本课程范围内的作业' }
  }
  const rows = assignments.value.filter((row) => row.status === 'published' && row.offering_id)
  if (rows.length && !appliedQuery.value && activeTab.value === 'all' && rows.length === assignments.value.length
    && rows.every((row) => String(row.offering_id) === String(rows[0].offering_id))) {
    const offering = offerings.value.find((o) => String(o.id) === String(rows[0].offering_id))
    if (offering) {
      return {
        course: offering.course_title || courseTitleFor(rows[0]),
        scope: [offeringClassLabel(offering) || offering.title, offering.code].filter(Boolean).join(' · ') || '教学班',
      }
    }
  }
  return { course: '全部课程', scope: '全部教学班 · 含共享课程模板' }
})

const assignmentStatus = (assignment) => assignment.status || 'draft'
function rowStatus(assignment) {
  if (assignmentStatus(assignment) === 'draft') return { key: 'draft', label: '草稿' }
  if (deadlineState(assignment) === 'ended') return { key: 'ended', label: '已截止' }
  return { key: 'active', label: '进行中' }
}
function displayFor(assignment) { return progressDisplay(assignment) }
function pendingFor(assignment) { return pendingSummary(assignment) }
function primaryAction(assignment) {
  if (assignmentStatus(assignment) === 'draft') return { key: 'edit', label: '继续编辑' }
  return { key: 'roster', label: '看名单' }
}
function rowMenuItems(assignment) {
  const items = [
    { key: 'edit', label: assignmentStatus(assignment) === 'draft' ? '继续编辑' : '编辑题目' },
    { key: 'audience', label: '公开范围与发布设置' },
    { key: 'schedule', label: '调整截止' },
    { key: 'preview', label: '预览题目' },
  ]
  if (assignmentStatus(assignment) === 'draft') {
    items.push({ key: 'publish', label: '预检并发布…', hint: '先核对检查项，再确认发布' })
    items.push({ key: 'delete', label: '删除作业', danger: true, dividerBefore: true })
  } else {
    items.push({ key: 'unpublish', label: '取消发布', danger: true, dividerBefore: true })
  }
  return items
}

function formatDue(value) {
  if (!value) return '长期开放'
  const date = parseApiDateTime(value)
  const parts = zonedParts(date)
  if (!parts) return '—'
  const now = zonedParts(new Date())
  const pad = (n) => String(n).padStart(2, '0')
  const year = now && parts.year !== now.year ? `${parts.year}年` : ''
  return `${year}${parts.month}月${parts.day}日 ${pad(parts.hour)}:${pad(parts.minute)}`
}

// ── 筛选 / 搜索 / 分页 交互 ──────────────────────────────────────────────
function scheduleSearch() {
  if (searchTimer) clearTimeout(searchTimer)
  searchTimer = setTimeout(applySearchNow, 250)
}
function applySearchNow() {
  if (searchTimer) clearTimeout(searchTimer)
  searchTimer = null
  const next = queryInput.value.trim()
  if (next === appliedQuery.value && page.value === 1) return
  appliedQuery.value = next
  page.value = 1
  syncUrl()
  fetchAssignments()
}
function clearSearch() {
  queryInput.value = ''
  applySearchNow()
}
function selectTab(tab) {
  if (activeTab.value === tab) return
  activeTab.value = tab
  page.value = 1
  syncUrl()
  fetchAssignments()
}
function onCourseFilterChange() {
  page.value = 1
  syncUrl()
  fetchAssignments()
}
function onSortChange() {
  page.value = 1
  syncUrl()
  fetchAssignments()
}
function clearFilters() {
  appliedQuery.value = ''
  queryInput.value = ''
  activeTab.value = 'all'
  courseFilter.value = 'all'
  offeringFilter.value = ''
  sortOrder.value = 'updated'
  page.value = 1
  syncUrl()
  fetchAssignments()
}
function changePageSize(value) {
  const next = Number(value)
  pageSize.value = PAGE_SIZES.includes(next) ? next : 10
  page.value = 1
  syncUrl()
  fetchAssignments()
}
function goToPage(next) {
  const target = Math.max(1, Math.min(pageCount.value, next))
  if (target === page.value) return
  page.value = target
  syncUrl()
  fetchAssignments()
}
async function retryRowProgress(assignment) {
  if (retryingId.value) return
  retryingId.value = assignment.id
  await fetchAssignments()
  if (retryingId.value === assignment.id) retryingId.value = null
}

// ── 行操作 ──────────────────────────────────────────────────────────────
function editPath(assignment, extra = {}) {
  const q = { ...extra }
  const from = firstQueryValue(route.query?.from)
  if (from) q.from = from
  if (offeringFilter.value) q.offering_id = offeringFilter.value
  return { path: `/teacher/assignments/${assignment.id}/edit`, query: q }
}
function handleRowAction(key, assignment) {
  if (key === 'edit') router.push(`/teacher/assignments/${assignment.id}/edit`)
  else if (key === 'roster') openRoster(assignment, 'not_started')
  else if (key === 'publish') router.push(editPath(assignment, { action: 'publish' }))
  else if (key === 'audience') router.push(editPath(assignment, { panel: 'schedule' }))
  else if (key === 'preview') router.push(editPath(assignment, { panel: 'question', preview: '1' }))
  else if (key === 'schedule') openSchedule(assignment)
  else if (key === 'delete') askDelete(assignment)
  else if (key === 'unpublish') askUnpublish(assignment)
}
function onPrimaryAction(assignment) {
  const action = primaryAction(assignment)
  if (action.key === 'edit') handleRowAction('edit', assignment)
  else openRoster(assignment, 'not_started')
}

// ── C02 创建 ────────────────────────────────────────────────────────────
function openCreateModal() {
  createInitialOffering.value = offeringFilter.value || null
  createOpen.value = true
}
function onCreated(created) {
  createOpen.value = false
  const id = created?.id
  if (!id) { fetchAssignments(); return }
  const q = { focus: 'first' }
  const from = firstQueryValue(route.query?.from)
  if (from) q.from = from
  if (offeringFilter.value) q.offering_id = offeringFilter.value
  router.push({ path: `/teacher/assignments/${id}/edit`, query: q })
}

// ── C06 抽屉与滚动还原 ──────────────────────────────────────────────────
function currentScrollY() {
  return window.scrollY || window.pageYOffset || document.documentElement?.scrollTop || document.body?.scrollTop || 0
}
function openRoster(assignment, group = 'not_started') {
  if (!assignment || assignmentStatus(assignment) !== 'published') return
  rosterScrollY = currentScrollY()
  rosterAssignment.value = decorateRosterTarget(assignment)
  rosterInitialGroup.value = group || 'all'
  rosterOpen.value = true
  syncUrl()
}
function closeRoster() {
  if (!rosterOpen.value) return
  const restoreY = rosterScrollY
  rosterOpen.value = false
  syncUrl()
  nextTick(() => {
    window.scrollTo?.({ top: restoreY, left: window.scrollX || 0, behavior: 'auto' })
  })
}
function onRosterModel(value) {
  if (!value) closeRoster()
}
async function maybeOpenDeepLinkRoster(state) {
  if (deepLinkHandled || !isAssignmentPage()) return
  const request = deepLinkRequest || state
  const taskId = request?.task || firstQueryValue(route.query?.task) || firstQueryValue(route.query?.assignment_id)
  if (!taskId) return
  deepLinkHandled = true
  let target = assignments.value.find((row) => String(row.id) === String(taskId))
  if (!target) {
    try {
      const res = await assignmentsAPI.get(taskId)
      target = res?.data
    } catch { target = null }
  }
  if (!target || !isAssignmentPage()) return
  rosterOpen.value = false
  const group = request?.group || firstQueryValue(route.query?.roster_group) || 'all'
  openRoster(target, group)
}

// ── 调整截止 ────────────────────────────────────────────────────────────
const scheduleTarget = ref(null)
const scheduleDue = ref(null)
const scheduleSaving = ref(false)
const scheduleConfirmOpen = ref(false)
const pendingScheduleDue = ref(null)

function isoOrNull(value) {
  if (!value) return null
  const date = parseApiDateTime(value)
  return Number.isNaN(date.getTime()) ? String(value) : date.toISOString()
}
function openSchedule(assignment) {
  scheduleTarget.value = assignment
  scheduleDue.value = isoOrNull(assignment.due_at)
  scheduleConfirmOpen.value = false
  pendingScheduleDue.value = null
}
function closeSchedule() {
  if (scheduleSaving.value) return
  scheduleTarget.value = null
  scheduleConfirmOpen.value = false
  pendingScheduleDue.value = null
}
function scheduleNeedsConfirmation(nextDue) {
  if (scheduleTarget.value?.status !== 'published') return false
  const currentDue = scheduleTarget.value?.due_at
  if (nextDue === null) return currentDue != null
  const nextTime = parseApiDateTime(nextDue).getTime()
  const currentTime = currentDue ? parseApiDateTime(currentDue).getTime() : null
  return nextTime <= Date.now()
    || (currentTime != null && !Number.isNaN(currentTime) && nextTime < currentTime)
}
const scheduleConfirmMessage = computed(() => {
  if (pendingScheduleDue.value === null) {
    return '清空截止时间后，学生将可以长期运行和提交这份作业。确定继续吗？'
  }
  if (parseApiDateTime(pendingScheduleDue.value).getTime() <= Date.now()) {
    return '新的截止时间已经过去，保存后学生将立即无法运行或提交。确定继续吗？'
  }
  return '新的截止时间早于当前设置，可能缩短学生作答时间。确定继续吗？'
})
async function requestScheduleSave() {
  if (scheduleSaving.value || !scheduleTarget.value) return
  const nextDue = isoOrNull(scheduleDue.value)
  if (scheduleNeedsConfirmation(nextDue)) {
    pendingScheduleDue.value = nextDue
    scheduleConfirmOpen.value = true
    return
  }
  await saveSchedule(nextDue)
}
async function saveSchedule(nextDue = pendingScheduleDue.value) {
  if (!scheduleTarget.value || scheduleSaving.value) return
  scheduleSaving.value = true
  try {
    await assignmentsAPI.update(scheduleTarget.value.id, { due_at: nextDue })
    app.showToast('截止时间已更新', 'success')
    scheduleConfirmOpen.value = false
    scheduleTarget.value = null
    pendingScheduleDue.value = null
    await fetchAssignments()
  } catch (e) {
    app.showToast(e?.response?.data?.detail?.message || '截止时间更新失败', 'error')
  } finally {
    scheduleSaving.value = false
  }
}

// ── 删除 / 取消发布（危险动作统一弹窗） ─────────────────────────────────
const deleteTarget = ref(null)
const deleting = ref(false)
function askDelete(assignment) { deleteTarget.value = assignment }
async function confirmDelete() {
  if (deleting.value || !deleteTarget.value) return
  deleting.value = true
  try {
    const id = deleteTarget.value.id
    await assignmentsAPI.deleteAssignment(id)
    deleteTarget.value = null
    app.showToast('作业已删除', 'success')
    await fetchAssignments()
    if (rosterOpen.value && String(rosterAssignment.value?.id) === String(id)) closeRoster()
  } catch (e) {
    app.showToast(e?.response?.data?.detail?.message || '删除失败', 'error')
  } finally {
    deleting.value = false
  }
}

const unpublishTarget = ref(null)
const unpublishing = ref(false)
function askUnpublish(assignment) { unpublishTarget.value = assignment }
async function confirmUnpublish() {
  if (unpublishing.value || !unpublishTarget.value) return
  unpublishing.value = true
  try {
    await assignmentsAPI.unpublishAssignment(unpublishTarget.value.id)
    unpublishTarget.value = null
    app.showToast('已取消发布', 'success')
    await fetchAssignments()
  } catch (e) {
    app.showToast(e?.response?.data?.detail?.message || '取消发布失败', 'error')
  } finally {
    unpublishing.value = false
  }
}

let stopQueryWatch = null
onMounted(async () => {
  const rawQuery = route.query || {}
  const wantsCreate = ['1', 'true'].includes(firstQueryValue(rawQuery.create))
  const initial = applyStateFromQuery(rawQuery)
  if (firstQueryValue(rawQuery.view) === 'roster') {
    deepLinkRequest = {
      task: firstQueryValue(rawQuery.task) || firstQueryValue(rawQuery.assignment_id),
      group: firstQueryValue(rawQuery.roster_group) || 'all',
    }
  }
  syncUrl()
  if (wantsCreate) openCreateModal()
  await Promise.all([fetchCourses(), fetchOfferings()])
  if (!isAssignmentPage()) return
  // 课程列表到达后，若筛选无效则恢复为全部
  if (courseFilter.value !== 'all' && courses.value.length && !courses.value.some((c) => String(c.id) === String(courseFilter.value))) {
    courseFilter.value = 'all'
    syncUrl()
  }
  await fetchAssignments()
  if (deepLinkRequest) await maybeOpenDeepLinkRoster(initial)
  if (!isAssignmentPage()) return
  stopQueryWatch = watch(() => JSON.stringify(route.query || {}), onRouteQueryChange)
})

onBeforeUnmount(() => {
  disposed = true
  listTicket += 1
  if (searchTimer) clearTimeout(searchTimer)
  stopQueryWatch?.()
})

defineExpose({ fetchAssignments, applySearchNow, openRoster, closeRoster, selectTab, goToPage, changePageSize })
</script>

<template>
  <AppLayout content-mode="list">
    <div class="ta-page assignments-page">
      <header class="ta-page-head">
        <div>
          <h1>作业管理</h1>
          <p class="ta-page-sub">
            <span>{{ headerContext.course }}</span>
            <span class="ta-sep">/</span>
            <span>{{ headerContext.scope }}</span>
          </p>
        </div>
        <div class="ta-page-actions">
          <button type="button" class="ta-btn ta-btn-primary" data-testid="create-assignment" @click="openCreateModal">
            <AppIcon name="plus" :size="17" />
            布置作业
          </button>
        </div>
      </header>

      <div class="assignments-tabs" role="tablist" aria-label="作业范围">
        <button
          v-for="tab in TABS"
          :key="tab.key"
          type="button"
          role="tab"
          class="assignments-tab"
          :class="{ 'is-active': activeTab === tab.key }"
          :aria-selected="activeTab === tab.key"
          :data-tab="tab.key"
          @click="selectTab(tab.key)"
        >{{ tab.label }}</button>
      </div>

      <div class="assignments-toolbar">
        <div class="assignments-filter">
          <label class="sr-only" for="assignment-course-filter">课程筛选</label>
          <select
            id="assignment-course-filter"
            v-model="courseFilter"
            class="ta-select filter-select filter-course"
            aria-label="课程筛选"
            @change="onCourseFilterChange"
          >
            <option value="all">全部课程</option>
            <option v-for="course in courses" :key="course.id" :value="String(course.id)">{{ courseFilterOptionLabel(course) }}</option>
          </select>
          <label class="sr-only" for="assignment-sort">排序</label>
          <select
            id="assignment-sort"
            v-model="sortOrder"
            class="ta-select filter-select filter-sort"
            aria-label="排序"
            @change="onSortChange"
          >
            <option value="updated">最近更新</option>
            <option value="due">截止时间</option>
            <option value="title">作业名称</option>
          </select>
        </div>
        <label class="assignments-search">
          <AppIcon name="search" :size="17" />
          <input
            v-model="queryInput"
            type="search"
            class="ta-input"
            placeholder="搜索作业名称"
            aria-label="搜索作业名称"
            @input="scheduleSearch"
            @keydown.enter.prevent="applySearchNow"
            @keydown.esc.prevent="clearSearch"
          />
          <button v-if="queryInput" type="button" class="assignments-search-clear" aria-label="清空搜索" @click="clearSearch">
            <AppIcon name="close" :size="14" />
          </button>
        </label>
      </div>

      <p v-if="offeringFilter" class="assignments-scope-note">
        当前仅显示所选教学班（ID: {{ offeringFilter }}）范围内的作业。
        <button type="button" class="ta-link" @click="offeringFilter = ''; page = 1; syncUrl(); fetchAssignments()">查看全部范围</button>
      </p>

      <div v-if="loadError && assignments.length" class="ta-alert is-danger assignments-error-inline" role="alert">
        <span>列表刷新失败：{{ loadError }}</span>
        <button type="button" class="ta-link" @click="fetchAssignments()">重试</button>
      </div>

      <section class="assignments-board" aria-label="作业列表">
        <div v-if="loading && !loadedOnce" class="assignments-skeleton" aria-label="正在加载作业列表">
          <span v-for="i in 6" :key="i"></span>
        </div>
        <div v-else-if="loadError && !assignments.length" class="ta-empty assignments-empty" role="alert">
          <strong>作业列表加载失败</strong>
          <p>{{ loadError }}</p>
          <button type="button" class="ta-btn ta-btn-sm" @click="fetchAssignments()">重新加载</button>
        </div>
        <div v-else-if="!assignments.length" class="ta-empty assignments-empty">
          <strong>{{ hasActiveFilters ? '暂无符合条件的作业' : '还没有布置作业' }}</strong>
          <p v-if="hasActiveFilters">可调整搜索词、范围或排序，或清空筛选查看全部作业。</p>
          <p v-else>点击右上角「布置作业」，选择教学班或共享模板创建第一份作业。</p>
          <button v-if="hasActiveFilters" type="button" class="ta-btn ta-btn-sm" @click="clearFilters">清空筛选</button>
        </div>
        <div v-else class="ta-table-wrap assignments-table-wrap" :class="{ 'is-refreshing': loading }">
          <table class="ta-table assignments-table">
            <thead>
              <tr>
                <th scope="col" class="col-title">作业名称</th>
                <th scope="col" class="col-status">状态</th>
                <th scope="col" class="col-due">截止时间</th>
                <th scope="col" class="col-progress">已交齐 / 应交</th>
                <th scope="col" class="col-pending">待处理</th>
                <th scope="col" class="col-actions"><span class="sr-only">操作</span></th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="assignment in assignments" :key="assignment.id" :data-assignment-id="assignment.id">
                <td class="cell-title">
                  <button type="button" class="assignment-title-link" :title="assignment.description || assignment.title" @click="handleRowAction('edit', assignment)">
                    {{ assignment.title }}
                  </button>
                  <small class="assignment-subline">{{ rowSubline(assignment) }}</small>
                </td>
                <td class="cell-status">
                  <span class="assignment-status" :class="`is-${rowStatus(assignment).key}`">{{ rowStatus(assignment).label }}</span>
                </td>
                <td class="cell-due">
                  <time :datetime="assignment.due_at || undefined">{{ formatDue(assignment.due_at) }}</time>
                </td>
                <td class="cell-progress">
                  <template v-for="display in [displayFor(assignment)]" :key="`progress-${assignment.id}-${display.kind}`">
                    <button
                      v-if="display.clickable && display.kind !== 'error'"
                      type="button"
                      class="progress-link"
                      :class="`is-${display.kind}`"
                      :aria-label="`${assignment.title}：${display.text}，查看名单`"
                      @click="openRoster(assignment, display.kind === 'loaded' && display.progress.notStarted > 0 ? 'not_started' : 'all')"
                    >
                      {{ display.text }}
                    </button>
                    <button
                      v-else-if="display.kind === 'error'"
                      type="button"
                      class="progress-link is-error"
                      :disabled="retryingId === assignment.id"
                      :title="display.message"
                      @click="retryRowProgress(assignment)"
                    >{{ retryingId === assignment.id ? '正在重试…' : '加载失败，重试' }}</button>
                    <span v-else class="progress-plain" :class="`is-${display.kind}`">{{ display.text }}</span>
                    <span v-if="display.kind === 'loaded' && display.progress.eligible > 0" class="ta-progress progress-bar" aria-hidden="true">
                      <span :style="{ width: `${display.percent}%` }"></span>
                    </span>
                    <small v-if="display.kind === 'loaded' && display.progress.partial > 0" class="progress-partial">
                      其中 {{ display.progress.partial }} 人部分提交
                    </small>
                  </template>
                </td>
                <td class="cell-pending">{{ pendingFor(assignment) }}</td>
                <td class="cell-actions">
                  <div class="row-actions">
                    <button type="button" class="ta-link row-primary" @click="onPrimaryAction(assignment)">{{ primaryAction(assignment).label }}</button>
                    <TeacherActionMenu
                      :items="rowMenuItems(assignment)"
                      :label="`更多操作：${assignment.title}`"
                      trigger-class="ta-icon-button row-more-btn"
                      @select="(item) => handleRowAction(item.key, assignment)"
                    />
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <footer v-if="total > 0 && !loadError" class="assignments-pagination">
          <span class="assignments-total">共 {{ total }} 项作业</span>
          <label class="assignments-size">
            <span>每页</span>
            <select class="ta-select assignments-size-select" aria-label="每页显示数量" :value="pageSize" @change="changePageSize($event.target.value)">
              <option v-for="size in PAGE_SIZES" :key="size" :value="size">{{ size }} 条</option>
            </select>
          </label>
          <nav class="assignments-pager" aria-label="作业列表分页">
            <button type="button" class="pager-btn" :disabled="page <= 1 || loading" aria-label="上一页" @click="goToPage(page - 1)">
              <AppIcon name="chevron-right" :size="16" style="transform: rotate(180deg)" />
            </button>
            <button
              v-for="n in pageNumbers"
              :key="n"
              type="button"
              class="pager-btn"
              :class="{ 'is-current': n === page }"
              :aria-current="n === page ? 'page' : undefined"
              :aria-label="`第 ${n} 页`"
              :disabled="loading"
              @click="goToPage(n)"
            >{{ n }}</button>
            <button type="button" class="pager-btn" :disabled="page >= pageCount || loading" aria-label="下一页" @click="goToPage(page + 1)">
              <AppIcon name="chevron-right" :size="16" />
            </button>
          </nav>
        </footer>
      </section>
    </div>

    <AssignmentCreateDialog
      v-model="createOpen"
      :initial-offering-id="createInitialOffering"
      @created="onCreated"
    />

    <AssignmentRosterDrawer
      :model-value="rosterOpen"
      :assignment="rosterAssignment"
      :initial-group="rosterInitialGroup"
      @update:model-value="onRosterModel"
    />

    <!-- 调整截止时间 -->
    <TeacherDialog
      :model-value="Boolean(scheduleTarget)"
      title="发布与截止"
      size="form"
      :busy="scheduleSaving"
      @update:model-value="(value) => { if (!value) closeSchedule() }"
    >
      <div v-if="scheduleTarget" class="schedule-modal" data-testid="schedule-dialog">
        <p class="schedule-target-title">{{ scheduleTarget.title }}</p>
        <dl class="schedule-summary">
          <div><dt>发布状态</dt><dd>{{ scheduleTarget.status === 'published' ? '已发布' : '草稿' }}</dd></div>
          <div><dt>首次发布时间</dt><dd>{{ scheduleTarget.published_at ? formatTeachingDateTime(scheduleTarget.published_at) : '尚未发布' }}</dd></div>
        </dl>
        <div class="ta-field">
          <label for="schedule-due-at">截止时间</label>
          <TeacherDateTimeField
            id="schedule-due-at"
            v-model="scheduleDue"
            :invalid="false"
            placeholder="例如 2026-12-18 23:59（留空为长期开放）"
            aria-label="截止时间"
          />
          <p class="ta-help">清空表示长期开放；作业截止后学生仍可查看，但不能自测或提交。时间按教学时区生效。</p>
        </div>
      </div>
      <template #footer>
        <button type="button" class="ta-btn" :disabled="scheduleSaving" @click="closeSchedule">取消</button>
        <button type="button" class="ta-btn ta-btn-primary" :disabled="scheduleSaving" @click="requestScheduleSave">
          {{ scheduleSaving ? '保存中…' : '保存时间设置' }}
        </button>
      </template>
    </TeacherDialog>

    <!-- 提前/清空截止时间的影响确认 -->
    <TeacherDialog
      :model-value="scheduleConfirmOpen"
      title="确认调整截止时间"
      size="confirm"
      :busy="scheduleSaving"
      @update:model-value="(value) => { if (!value && !scheduleSaving) scheduleConfirmOpen = false }"
    >
      <p class="dialog-copy">{{ scheduleConfirmMessage }}</p>
      <template #footer>
        <button type="button" class="ta-btn" data-cancel :disabled="scheduleSaving" @click="scheduleConfirmOpen = false">取消</button>
        <button type="button" class="ta-btn ta-btn-danger" :disabled="scheduleSaving" @click="saveSchedule()">
          {{ scheduleSaving ? '保存中…' : '确认保存' }}
        </button>
      </template>
    </TeacherDialog>

    <!-- 删除草稿作业确认 -->
    <TeacherDialog
      :model-value="Boolean(deleteTarget)"
      title="删除作业"
      size="confirm"
      :busy="deleting"
      :close-on-backdrop="!deleting"
      @update:model-value="(value) => { if (!value && !deleting) deleteTarget = null }"
    >
      <p v-if="deleteTarget" class="dialog-copy">
        确定删除作业「{{ deleteTarget.title }}」？将同时删除其全部题目，此操作不可恢复。
      </p>
      <template #footer>
        <button type="button" class="ta-btn" data-cancel :disabled="deleting" @click="deleteTarget = null">取消</button>
        <button type="button" class="ta-btn ta-btn-danger" :disabled="deleting" @click="confirmDelete">
          {{ deleting ? '删除中…' : '确认删除' }}
        </button>
      </template>
    </TeacherDialog>

    <!-- 取消发布确认 -->
    <TeacherDialog
      :model-value="Boolean(unpublishTarget)"
      title="取消发布"
      size="confirm"
      :busy="unpublishing"
      :close-on-backdrop="!unpublishing"
      @update:model-value="(value) => { if (!value && !unpublishing) unpublishTarget = null }"
    >
      <p v-if="unpublishTarget" class="dialog-copy">
        取消发布后学生将立即无法查看作业「{{ unpublishTarget.title }}」，作业将回到草稿状态。确定取消发布？
      </p>
      <template #footer>
        <button type="button" class="ta-btn" data-cancel :disabled="unpublishing" @click="unpublishTarget = null">取消</button>
        <button type="button" class="ta-btn ta-btn-danger" :disabled="unpublishing" @click="confirmUnpublish">
          {{ unpublishing ? '处理中…' : '确认取消发布' }}
        </button>
      </template>
    </TeacherDialog>
  </AppLayout>
</template>

<style scoped>
.assignments-page { display: flex; flex-direction: column; min-width: 0; }
.assignments-tabs { display: flex; align-items: center; gap: 30px; margin-top: 2px; border-bottom: 1px solid var(--ta-line-strong, #cfd5cf); overflow-x: auto; }
.assignments-tab {
  position: relative; display: inline-flex; align-items: center; min-height: 44px; padding: 0 1px;
  border: 0; background: transparent; color: #34413e; font-size: 15px; white-space: nowrap;
}
.assignments-tab:hover { color: var(--ta-green, #136548); }
.assignments-tab.is-active { color: var(--ta-green, #136548); font-weight: 600; }
.assignments-tab.is-active::after { content: ''; position: absolute; left: 0; right: 0; bottom: -1px; height: 3px; background: var(--ta-green, #136548); }

.assignments-toolbar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px; margin-top: 22px; }
.assignments-filter { display: flex; flex-wrap: wrap; gap: 10px; }
.filter-select { width: auto; min-width: 146px; height: 40px; min-height: 40px; padding-top: 6px; padding-bottom: 6px; color: #26322f; font-size: 14px; }
.filter-sort { min-width: 132px; }
.assignments-search { position: relative; display: flex; align-items: center; width: min(320px, 100%); }
.assignments-search > :deep(svg) { position: absolute; left: 12px; color: #5f6c67; pointer-events: none; }
.assignments-search input { width: 100%; padding-left: 36px; padding-right: 32px; }
.assignments-search-clear { position: absolute; right: 6px; display: grid; place-items: center; width: 28px; height: 28px; border: 0; border-radius: 4px; background: transparent; color: #5f6c67; }
.assignments-search-clear :deep(svg) { width: 14px; height: 14px; max-width: none; }
.assignments-search-clear:hover { background: #eef0ec; }
.assignments-scope-note { margin: 12px 0 0; padding: 9px 12px; border-left: 3px solid var(--ta-info, #3e6a9a); background: var(--ta-info-bg, #edf3f8); color: #274a70; font-size: 13px; }
.assignments-error-inline { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-top: 14px; }

.assignments-board { margin-top: 18px; min-width: 0; }
.assignments-skeleton { display: grid; gap: 12px; padding: 12px 0; }
.assignments-skeleton span { height: 48px; border-radius: 4px; background: #eff1ec; }
.assignments-empty { min-height: 260px; }
.assignments-table-wrap { overflow-x: auto; }
.assignments-table-wrap.is-refreshing { opacity: .62; transition: opacity .15s ease; }
.assignments-table { min-width: 760px; border-collapse: collapse; }
.assignments-table th { height: 42px; background: #f6f6f2; border-bottom: 1px solid var(--ta-line-strong, #cfd5cf); color: #37433f; font-weight: 500; font-size: 13px; padding: 0 14px; text-align: left; white-space: nowrap; }
.assignments-table td { height: 62px; padding: 10px 14px; border-bottom: 1px solid var(--ta-line, #e1e4df); vertical-align: middle; font-size: 14px; }
.assignments-table tbody tr:hover { background: #fafaf7; }
.col-title { width: 34%; }
.col-status { width: 9%; }
.col-due { width: 15%; }
.col-progress { width: 17%; }
.col-pending { width: 15%; }
.col-actions { width: 10%; text-align: right !important; }
.cell-title { min-width: 210px; }
.assignment-title-link { display: block; max-width: 100%; padding: 0; border: 0; background: transparent; color: #202827; font-weight: 600; font-size: 15px; line-height: 1.45; text-align: left; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.assignment-title-link:hover { color: var(--ta-green, #136548); text-decoration: underline; }
.assignment-subline { display: block; margin-top: 2px; color: #6b7772; font-size: 12px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 100%; }
.assignment-status { display: inline-flex; align-items: center; font-size: 13px; white-space: nowrap; }
.assignment-status.is-draft { color: var(--ta-warn, #9a5a16); }
.assignment-status.is-active { color: var(--ta-green, #136548); font-weight: 500; }
.assignment-status.is-ended { color: #5c6864; }
.cell-due time { white-space: nowrap; font-variant-numeric: tabular-nums; color: #26322f; }
.cell-progress { min-width: 150px; }
.progress-link { display: inline-flex; align-items: center; padding: 0; border: 0; background: transparent; color: var(--ta-green, #136548); font-weight: 500; font-variant-numeric: tabular-nums; white-space: nowrap; font-size: 14px; }
.progress-link:hover { text-decoration: underline; }
.progress-link.is-no_scope { color: #5c6864; font-weight: 400; }
.progress-link.is-error { color: var(--ta-danger, #a23e33); font-weight: 500; }
.progress-plain { color: #6b7772; font-size: 13px; white-space: nowrap; }
.progress-bar { display: block; width: 96px; max-width: 100%; height: 3px; margin-top: 7px; border-radius: 2px; background: #e8ece6; overflow: hidden; }
.progress-bar > span { display: block; height: 100%; border-radius: 2px; background: var(--ta-green, #136548); }
.progress-partial { display: block; margin-top: 4px; color: #8a5417; font-size: 11px; line-height: 1.3; }
.cell-pending { color: #3f4b47; font-size: 13px; white-space: nowrap; }
.cell-actions { text-align: right; white-space: nowrap; }
.row-actions { display: inline-flex; align-items: center; justify-content: flex-end; gap: 4px; }
.row-primary { font-size: 14px; padding: 6px 4px; white-space: nowrap; }
.row-more-btn { width: 34px; height: 34px; color: #36433f; }
.row-more-btn:hover { background: #eef1ec; color: var(--ta-green, #136548); }

.assignments-pagination { display: flex; align-items: center; gap: 18px; min-height: 58px; padding-top: 12px; color: #5c6864; font-size: 13px; }
.assignments-total { margin-right: auto; }
.assignments-size { display: inline-flex; align-items: center; gap: 7px; white-space: nowrap; }
.assignments-size-select { width: auto; min-height: 34px; height: 34px; padding: 2px 6px; border-color: transparent; background: transparent; font-size: 13px; color: #36433f; }
.assignments-pager { display: inline-flex; align-items: center; gap: 2px; }
.pager-btn { display: inline-grid; place-items: center; min-width: 32px; height: 32px; padding: 0 6px; border: 0; border-radius: 4px; background: transparent; color: #36433f; font-size: 13px; }
.pager-btn:hover:not(:disabled) { background: #eef2ed; }
.pager-btn.is-current { color: var(--ta-green, #136548); font-weight: 700; }
.pager-btn:disabled { opacity: .38; }

.dialog-copy { margin: 0; color: #2c3835; font-size: 15px; line-height: 1.75; }
.schedule-target-title { margin: 0 0 14px; font-size: 16px; font-weight: 600; color: #202827; overflow-wrap: anywhere; }
.schedule-summary { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; margin: 0 0 18px; }
.schedule-summary div { padding: 12px; border: 1px solid #e1e4df; border-radius: 4px; background: #fafaf7; }
.schedule-summary dt { color: #6b7772; font-size: 12px; }
.schedule-summary dd { margin: 5px 0 0; color: #202827; font-size: 14px; font-weight: 600; }

@media (max-width: 900px) {
  .assignments-page .ta-page-head { flex-wrap: wrap; }
  .assignments-toolbar { align-items: stretch; }
  .assignments-search { width: 100%; }
}
@media (max-width: 720px) {
  .assignments-tabs { gap: 22px; }
  .assignments-filter { width: 100%; }
  .filter-select { flex: 1; min-width: 0; }
  .assignments-table { min-width: 0; }
  .assignments-table thead { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0, 0, 0, 0); }
  .assignments-table, .assignments-table tbody { display: block; width: 100%; }
  .assignments-table tr { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 4px 12px; padding: 14px; margin-bottom: 12px; border: 1px solid var(--ta-line, #e1e4df); border-radius: 5px; background: #fff; }
  .assignments-table td { display: flex; flex-direction: column; align-items: flex-start; gap: 4px; height: auto; min-width: 0; padding: 4px 0; border: 0; white-space: normal; }
  .assignments-table td::before { color: #6b7772; font-size: 11px; font-weight: 500; }
  .assignments-table .cell-title { grid-column: 1 / -1; }
  .assignments-table .cell-title::before { content: '作业名称'; }
  .assignments-table .cell-status::before { content: '状态'; }
  .assignments-table .cell-due::before { content: '截止时间'; }
  .assignments-table .cell-progress::before { content: '已交齐 / 应交'; }
  .assignments-table .cell-pending::before { content: '待处理'; }
  .assignments-table .cell-actions { grid-column: 1 / -1; flex-direction: row; align-items: center; justify-content: flex-end; }
  .assignments-table .cell-actions::before { content: '操作'; margin-right: auto; }
  .assignments-pagination { flex-wrap: wrap; gap: 8px 12px; }
  .assignments-total { width: 100%; }
  .assignments-pager { margin-left: auto; }
}
</style>
