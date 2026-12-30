<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import { useAuthStore } from '../../stores/auth.js'
import { offeringsAPI } from '../../api/offerings.js'
import { coursesAPI } from '../../api/courses.js'
import client from '../../api/client.js'
import PagedCandidateDialog from '../../components/common/PagedCandidateDialog.vue'
import TeacherPagination from '../../components/teacher/TeacherPagination.vue'
import TeacherDialog from '../../components/teacher/ui/TeacherDialog.vue'
import TeacherActionMenu from '../../components/teacher/ui/TeacherActionMenu.vue'
import WsDialog from '../../components/workspace/WsDialog.vue'
import WsActionMenu from '../../components/workspace/WsActionMenu.vue'
import WsPagination from '../../components/workspace/WsPagination.vue'
import { areaPathForRole } from '../../router/roleHome.js'
import { createLatestRequestGuard } from '../../utils/latestRequest.js'

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()
const rows = ref([]), terms = ref([]), offeringOptions = ref([])
const page = ref(1), pageSize = ref(20), total = ref(0)
const pageCount = computed(() => Math.max(1, Math.ceil(total.value / pageSize.value)))
const termsLoading = ref(false), termsError = ref('')
const choices = ref({}), picker = ref(null)
const termGuard = createLatestRequestGuard()
const directoryGuard = createLatestRequestGuard()
const creating = ref(false), loading = ref(false)
const busy = computed(() => creating.value || loading.value)
const error = ref(''), notice = ref('')
const createOpen = ref(false)
const filters = ref({ q: '', status: auth.isTeacher ? 'active' : '' })
const adminFilters = ref({ term_id: '', teacher_name: '' })
const createForm = ref({ course_id: '', academic_term_id: '', teacher_id: '', code: '', name: '' })
const createErrors = ref({ course: '', term: '', teacher: '', code: '', name: '', general: '' })
const createdOffering = ref(null)
let adminSearchTimer = null
let adminComposing = false
const teacherTabs = [
  { value: 'active', label: '教学中' },
  { value: 'pending_assignment', label: '待确认' },
  { value: 'archived', label: '历史学期' },
]
const adminTabs = [
  { value: '', label: '全部教学班' },
  { value: 'active', label: '教学中' },
  { value: 'pending_assignment', label: '待确认' },
  { value: 'archived', label: '已归档' },
]
// 教师只能为本人负责的课程开班：无需选择授课教师，提交时固定为当前用户。
const canCreate = computed(() => {
  const form = createForm.value
  const base = [form.course_id, form.academic_term_id, form.code, form.name].every(value => String(value).trim())
  return auth.isTeacher ? base && Boolean(auth.user?.id) : base && String(form.teacher_id).trim()
})
// TeacherDialog 只在自身渲染时刷新插槽；用不可见字符生成标题信号，保证输入/错误变化即时更新。
const createSignature = computed(() => [createForm.value.course_id, createForm.value.academic_term_id, createForm.value.code, createForm.value.name, canCreate.value, createErrors.value.course, createErrors.value.term, createErrors.value.code, createErrors.value.name, createErrors.value.general, creating.value].join('|'))
const createTick = ref(0)
watch(createSignature, () => { createTick.value += 1 })
const createTitle = computed(() => `新建教学班${'\u200B'.repeat(createTick.value % 10 + 1)}`)
const areaPath = path => {
  const normalized = path.startsWith('/') ? path : `/${path}`
  if (auth.isStudent) return `/student${normalized}`
  return areaPathForRole(auth.isAdmin ? 'admin' : 'teacher', normalized)
}
const activeTerm = computed(() => terms.value.find(term => term.status === 'active') || terms.value[0] || null)
const adminTeacherOptions = computed(() => {
  const names = new Set()
  let hasUnassigned = false
  for (const row of offeringOptions.value) {
    if (row.teacher_name) names.add(row.teacher_name)
    else hasUnassigned = true
  }
  const sorted = [...names].sort((a, b) => a.localeCompare(b, 'zh-CN'))
  return { sorted, hasUnassigned }
})
const useAdminOptionFilter = computed(() => auth.isAdmin && Boolean(adminFilters.value.term_id || adminFilters.value.teacher_name))
const adminFilteredOptions = computed(() => {
  if (!useAdminOptionFilter.value) return []
  const q = filters.value.q.trim().toLowerCase()
  const status = filters.value.status
  const termId = adminFilters.value.term_id
  const teacher = adminFilters.value.teacher_name
  return offeringOptions.value.filter(row => {
    if (status && row.status !== status) return false
    if (termId && String(row.academic_term_id) !== String(termId)) return false
    if (teacher === '__unassigned__' && row.teacher_name) return false
    if (teacher && teacher !== '__unassigned__' && row.teacher_name !== teacher) return false
    if (q) {
      const hay = [row.code, row.name, row.class_name, row.course_title, row.course_code, row.term_name, row.teacher_name]
        .filter(Boolean)
        .join(' ')
        .toLowerCase()
      if (!hay.includes(q)) return false
    }
    return true
  })
})
const adminDisplayRows = computed(() => (
  useAdminOptionFilter.value
    ? adminFilteredOptions.value.slice((page.value - 1) * pageSize.value, page.value * pageSize.value)
    : rows.value
))
const adminDisplayTotal = computed(() => (useAdminOptionFilter.value ? adminFilteredOptions.value.length : total.value))
const adminHasFilters = computed(() => Boolean(
  filters.value.q.trim() || filters.value.status || adminFilters.value.term_id || adminFilters.value.teacher_name,
))
const adminDuplicateCodeWarning = computed(() => {
  if (!auth.isAdmin) return ''
  const code = createForm.value.code.trim().toLowerCase()
  const courseId = Number(createForm.value.course_id)
  const termId = Number(createForm.value.academic_term_id)
  if (!code || !courseId || !termId) return ''
  const clash = offeringOptions.value.find(row => (
    Number(row.course_id) === courseId
    && Number(row.academic_term_id) === termId
    && String(row.code || '').trim().toLowerCase() === code
  ))
  return clash ? `当前列表中已存在同课程、同学期的编码「${clash.code}」（${clash.class_name || clash.name}），提交时将由服务端校验唯一性。` : ''
})

function statusLabel(status) {
  return status === 'active' ? '教学中' : status === 'archived' ? '已归档' : '待确认'
}
function statusTone(status) {
  return status === 'active' ? 'is-active' : status === 'archived' ? 'is-muted' : 'is-warn'
}
function closedTerm(row) {
  return ['closed', 'archived', 'ended'].includes(String(row.term_status || '').toLowerCase())
}
function readonlyText(row) {
  if (closedTerm(row)) return '学期已关闭 · 只读'
  if (row.status === 'pending_assignment') return '待确认 · 未激活'
  if (row.status === 'archived') return '已归档 · 只读'
  if (row.read_only || row.readonly) return '只读'
  return ''
}
function buildListQuery() {
  const query = {}
  if (filters.value.q.trim()) query.q = filters.value.q.trim()
  if (auth.isTeacher) {
    if (filters.value.status && filters.value.status !== 'active') query.status = filters.value.status
  } else {
    if (filters.value.status) query.status = filters.value.status
    if (adminFilters.value.term_id) query.term_id = String(adminFilters.value.term_id)
    if (adminFilters.value.teacher_name) query.teacher_name = adminFilters.value.teacher_name
    // 只在新建弹窗仍打开时保留 create=1：关闭或创建成功后的同步会一次性移除该参数，
    // 避免异步 router.replace 之前按旧 route.query 把它写回地址栏。
    if (route?.query?.create === '1' && createOpen.value) query.create = '1'
  }
  if (page.value > 1) query.page = String(page.value)
  return query
}
function currentListReturnPath() {
  const base = areaPath('/offerings')
  const params = new URLSearchParams()
  const query = buildListQuery()
  for (const [k, v] of Object.entries(query)) {
    if (k !== 'create' && v) params.set(k, String(v))
  }
  const qs = params.toString()
  return qs ? `${base}?${qs}` : base
}
function syncUrl() {
  if ((!auth.isTeacher && !auth.isAdmin) || typeof router.replace !== 'function') return
  router.replace({ query: buildListQuery() })
}
function restoreFromQuery() {
  const query = route?.query || {}
  if (typeof query.q === 'string') filters.value.q = query.q.slice(0, 100)
  if (auth.isTeacher) {
    if (teacherTabs.some(tab => tab.value === query.status)) filters.value.status = query.status
  } else if (auth.isAdmin) {
    if (adminTabs.some(tab => tab.value === query.status)) filters.value.status = query.status
    if (typeof query.term_id === 'string') adminFilters.value.term_id = query.term_id
    if (typeof query.teacher_name === 'string') adminFilters.value.teacher_name = query.teacher_name
  }
  const restoredPage = Number(query.page)
  if (Number.isInteger(restoredPage) && restoredPage > 1) page.value = restoredPage
}
async function load({ keepNotice = false } = {}) {
  const ticket = directoryGuard.begin()
  const params = { page: page.value, page_size: pageSize.value }
  if (filters.value.q.trim()) params.q = filters.value.q.trim()
  if (filters.value.status) params.status = filters.value.status
  loading.value = true
  error.value = ''
  if (!keepNotice) notice.value = ''
  rows.value = []
  total.value = 0
  try {
    const [{ data }, options] = await Promise.all([
      offeringsAPI.list(params),
      auth.isAdmin ? offeringsAPI.options() : Promise.resolve(null),
    ])
    if (!directoryGuard.isLatest(ticket)) return
    rows.value = data.items || []
    total.value = data.total || 0
    if (options) offeringOptions.value = options.data.items || []
    if (!rows.value.length && page.value > pageCount.value) {
      page.value = pageCount.value
      syncUrl()
      return load({ keepNotice })
    }
  } catch (e) {
    if (directoryGuard.isLatest(ticket)) error.value = e.response?.data?.detail?.message || e.message || '加载教学班失败，请重试'
  } finally {
    if (directoryGuard.isLatest(ticket)) loading.value = false
  }
}
async function changePage(next) {
  if (creating.value) return
  page.value = next
  syncUrl()
  if (useAdminOptionFilter.value) return
  await load()
}
async function applyFilters() {
  clearTimeout(adminSearchTimer)
  page.value = 1
  syncUrl()
  if (useAdminOptionFilter.value) return
  await load()
}
async function resetFilters() {
  if (creating.value) return
  clearTimeout(adminSearchTimer)
  filters.value = { q: '', status: auth.isTeacher ? 'active' : '' }
  adminFilters.value = { term_id: '', teacher_name: '' }
  page.value = 1
  syncUrl()
  await load()
}
function onAdminOptionFilterChange() {
  page.value = 1
  syncUrl()
  if (!useAdminOptionFilter.value) load()
}
function onAdminSearchInput() {
  if (adminComposing) return
  clearTimeout(adminSearchTimer)
  adminSearchTimer = setTimeout(() => {
    page.value = 1
    syncUrl()
    if (!useAdminOptionFilter.value) load()
  }, 250)
}
function onAdminCompositionStart() {
  adminComposing = true
  clearTimeout(adminSearchTimer)
}
function onAdminCompositionEnd() {
  adminComposing = false
  onAdminSearchInput()
}
async function setTeacherTab(status) {
  if (creating.value || filters.value.status === status) return
  filters.value.status = status
  await applyFilters()
}
async function loadTerms() {
  const ticket = termGuard.begin()
  termsLoading.value = true; termsError.value = ''
  try {
    const found = new Map()
    let page = 1
    while (true) {
      const { data } = await client.get('/academic-terms', { params: { page, page_size: 100 } })
      if (!termGuard.isLatest(ticket)) return
      const items = data.items || []
      const previousCount = found.size
      for (const term of items) found.set(Number(term.id), term)
      if (found.size >= Number(data.total ?? found.size)) break
      if (found.size === previousCount) throw new Error('学期列表未完整加载，请重试')
      page += 1
    }
    terms.value = [...found.values()]
  } catch (e) {
    if (termGuard.isLatest(ticket)) termsError.value = e.response?.data?.detail?.message || e.message || '学期加载失败，请重试'
  } finally {
    if (termGuard.isLatest(ticket)) termsLoading.value = false
  }
}
const courseLabel = row => row.title || row.name || '未命名课程'
const teacherLabel = row => `${row.real_name}${row.username ? ` · ${row.username}` : ''}`
function courseRoleLabel(row) {
  if (row.can_manage === true) return '负责人'
  if (row.teacher_id != null && auth.user?.id != null && Number(row.teacher_id) === Number(auth.user.id)) return '负责人'
  if (row.read_only) return '只读'
  if (row.can_write === false) return '任课教师（只读）'
  return '任课教师'
}
function courseMeta(row) {
  const code = row.code || row.course_code
  return [
    code ? `课程编号 ${code}` : '课程编号未提供',
    row.teacher_name || row.course_owner_name ? `负责人 ${row.teacher_name || row.course_owner_name}` : '负责人未提供',
    courseRoleLabel(row),
  ]
}
function adminCourseMeta(row) {
  const code = row.code || row.course_code
  const owner = row.teacher_name || row.course_owner_name
  return [code ? `课程编号 ${code}` : '', owner ? `负责人 ${owner}` : ''].filter(Boolean)
}
function adminTeacherMeta(row) {
  return row.department ? [row.department] : []
}
function choiceText(field, fallback = '请选择') {
  const row = choices.value[field]
  if (!row) return fallback
  if (field === 'course') return [courseLabel(row), row.code || row.course_code].filter(Boolean).join(' · ')
  return teacherLabel(row)
}
function openPicker(field) {
  if (auth.isTeacher ? busy.value : creating.value) return
  const definitions = {
    course: auth.isTeacher
      ? { title: '选择授课课程', label: courseLabel, meta: courseMeta, searchPlaceholder: '搜索课程名称或编号', fetchPage: params => coursesAPI.list({ ...params, sort_by: 'title' }) }
      : {
        title: '选择课程',
        label: courseLabel,
        meta: adminCourseMeta,
        hideKicker: true,
        footerNote: '仅选择本教学班关联的共享课程，确认后才会带回表单。',
        searchPlaceholder: '搜索课程名称或编码',
        fetchPage: params => client.get('/courses', { params: { ...params, sort_by: 'title' } }),
      },
    teacher: {
      title: '选择授课教师',
      label: teacherLabel,
      meta: adminTeacherMeta,
      hideKicker: true,
      footerNote: '仅指定当前教学班的授课教师。课程共享内容负责人不变。',
      searchPlaceholder: '输入完整姓名或账号精确搜索',
      fetchPage: params => client.get('/users', { params: { ...params, role: 'teacher', status_filter: 'active' } }),
    },
  }
  picker.value = { ...definitions[field], field, selected: choices.value[field] ? [choices.value[field]] : [] }
}
function confirmPicker(items) {
  const field = picker.value.field
  choices.value[field] = items[0]
  const id = items[0]?.id || ''
  if (field === 'course') { createForm.value.course_id = id; createErrors.value.course = ''; createErrors.value.general = '' }
  if (field === 'teacher') { createForm.value.teacher_id = id; createErrors.value.teacher = ''; createErrors.value.general = '' }
  picker.value = null
}
function resetCreateErrors() {
  createErrors.value = { course: '', term: '', teacher: '', code: '', name: '', general: '' }
}
function applyCreateError(errorValue) {
  const detail = errorValue.response?.data?.detail
  const message = (typeof detail === 'string' ? detail : detail?.message) || errorValue.message || '创建教学班失败，请重试'
  const code = typeof detail === 'object' ? detail?.code : ''
  const next = { course: '', term: '', teacher: '', code: '', name: '', general: '' }
  if (code === 'OFFERING_CONFLICT' || /编码.*(唯一|重复)|(唯一|重复).*编码/.test(message)) {
    next.code = '同一课程、同一学期内教学班编码须唯一，请更换编码后重试。'
  } else if (code === 'OFFERING_READ_ONLY' || /学期已关闭/.test(message)) {
    next.term = '该学期已关闭，不能创建教学班，请选择未关闭学期。'
  } else if (code === 'INVALID_TEACHER') {
    next.teacher = message
  } else if (code === 'FORBIDDEN' && /课程/.test(message)) {
    next.course = message
  } else if (code === 'OFFERING_CONTEXT_INVALID') {
    next.course = message
    next.term = message
  } else if (/编码/.test(message)) {
    next.code = message
  } else if (/学期/.test(message)) {
    next.term = message
  } else {
    next.general = message
  }
  createErrors.value = next
}
function openCreateDialog() {
  if (auth.isTeacher ? busy.value : creating.value) return
  error.value = ''
  resetCreateErrors()
  createOpen.value = true
}
function clearCreateQuery() {
  if (!auth.isAdmin || route?.query?.create !== '1' || typeof router.replace !== 'function') return
  const next = { ...(route.query || {}) }
  delete next.create
  router.replace({ query: next })
}
function closeCreateDialog() {
  if (creating.value) return
  createOpen.value = false
  resetCreateErrors()
  clearCreateQuery()
}
async function create() {
  if ((auth.isTeacher ? busy.value : creating.value) || !canCreate.value) return
  creating.value = true
  error.value = ''
  notice.value = ''
  resetCreateErrors()
  try {
    const form = createForm.value
    const payload = {
      course_id: Number(form.course_id), academic_term_id: Number(form.academic_term_id),
      teacher_id: auth.isTeacher ? Number(auth.user?.id) : Number(form.teacher_id),
      code: form.code.trim(), name: form.name.trim(),
    }
    // 教师开班固定为进行中；管理员保持原有行为（可由服务端分配教师与状态）。
    if (auth.isTeacher) payload.status = 'active'
    const response = await offeringsAPI.create(payload)
    const data = response?.data || {}
    if (auth.isTeacher) {
      const course = choices.value.course
      const term = terms.value.find(entry => String(entry.id) === String(form.academic_term_id))
      const actual = {
        id: data.id ?? null,
        name: data.class_name || data.name || form.name.trim(),
        code: data.code || data.offering_code || form.code.trim(),
        course_title: data.course_title || courseLabel(course || {}),
        course_code: data.course_code || course?.code || '',
        term_name: data.term_name || term?.name || '',
        student_count: data.student_count,
      }
      createdOffering.value = actual
      notice.value = `教学班已创建：${actual.name}${actual.code ? `（${actual.code}）` : ''}${actual.course_title ? ` · ${actual.course_title}` : ''}${actual.term_name ? ` · ${actual.term_name}` : ''}`
      createForm.value = { course_id: '', academic_term_id: '', teacher_id: '', code: '', name: '' }
      choices.value = {}
    } else {
      notice.value = '课程教学班已创建，请进入教学班维护学生名单'
      createForm.value = { course_id: '', academic_term_id: '', teacher_id: '', code: '', name: '' }
      choices.value = {}
    }
    createOpen.value = false
    page.value = 1
    // 创建成功后 createOpen 已为 false，此处一次同步即移除 create 参数，无需额外的 clearCreateQuery。
    syncUrl()
    await load({ keepNotice: true })
  } catch (e) {
    applyCreateError(e)
  } finally {
    creating.value = false
  }
}
function openOffering(row) {
  const returnTo = currentListReturnPath()
  const base = areaPath(`/offerings/${row.id}`)
  if (returnTo !== areaPath('/offerings')) {
    router.push({ path: base, query: { return_to: returnTo } })
  } else {
    router.push(base)
  }
}
function openGrades(row) {
  router.push(areaPath(`/courses/${row.course_id}/manage?tab=grades&offering_id=${row.id}`))
}
function openMaterials(row) {
  if (auth.isAdmin) {
    router.push(areaPath(`/courses/${row.course_id}/manage?tab=materials&offering_id=${row.id}`))
  } else {
    router.push(areaPath(`/materials?course_id=${row.course_id}&offering_id=${row.id}`))
  }
}
function openRoster(row) {
  openOffering(row)
}
function rowActions() {
  return [
    { key: 'detail', label: '查看教学班' },
    { key: 'grades', label: '成绩管理' },
    { key: 'roster', label: '名单维护' },
    { key: 'materials', label: '课程资料' },
  ]
}
function onRowAction(item, row) {
  if (item.key === 'detail' || item.key === 'roster') openRoster(row)
  else if (item.key === 'grades') openGrades(row)
  else if (item.key === 'materials') openMaterials(row)
}
watch(() => route?.query?.create, value => {
  if (!auth.isAdmin) return
  if (value === '1') {
    openCreateDialog()
  } else if (createOpen.value && !creating.value) {
    // 浏览器后退等导航移除了 create 参数时同步关闭弹窗并清理错误提示。
    closeCreateDialog()
  }
})
watch(() => createForm.value.academic_term_id, () => { createErrors.value.term = '' })
watch(() => createForm.value.code, () => { createErrors.value.code = '' })
watch(() => createForm.value.name, () => { createErrors.value.name = '' })

onMounted(() => {
  restoreFromQuery()
  if (auth.isAdmin && route?.query?.create === '1') createOpen.value = true
  load()
  if (auth.isAdmin || auth.isTeacher) loadTerms()
})
onBeforeUnmount(() => {
  clearTimeout(adminSearchTimer)
  termGuard.invalidate()
  directoryGuard.invalidate()
})
</script>

<template>
  <AppLayout content-mode="list">
    <!-- 教师端 A01 教务管理样式：仅教师角色启用；管理员保留原页面结构。 -->
    <div v-if="auth.isTeacher" class="offering-page offering-page--teacher ta-page">
      <header class="ta-page-head">
        <div>
          <h1 class="ta-page-title">教学班</h1>
          <p class="ta-page-sub">
            <span>{{ activeTerm?.name || '全部学期' }}</span><span class="ta-sep">/</span><span>我的授课安排</span>
          </p>
        </div>
        <div class="ta-page-actions">
          <button type="button" class="ta-btn ta-btn-primary" :aria-expanded="createOpen" aria-controls="teacher-create-offering" @click="openCreateDialog">
            <AppIcon name="plus" :size="15" />新建教学班
          </button>
        </div>
      </header>

      <div v-if="error && !createOpen" role="alert" class="ta-alert is-danger offering-feedback">
        <span>{{ error }}</span>
        <button type="button" class="ta-link" :disabled="busy" @click="load()">重新加载</button>
      </div>
      <div v-if="notice" role="status" class="ta-alert offering-feedback">{{ notice }}</div>

      <section v-if="createdOffering" class="created-offering" aria-label="已创建教学班">
        <div>
          <p class="created-kicker">已创建教学班</p>
          <strong>{{ createdOffering.name }}</strong>
          <p>
            <span v-if="createdOffering.code" class="ta-mono">{{ createdOffering.code }}</span>
            <span v-if="createdOffering.course_title">{{ createdOffering.course_title }}</span>
            <span v-if="createdOffering.term_name">{{ createdOffering.term_name }}</span>
          </p>
        </div>
        <div class="created-actions">
          <button v-if="createdOffering.id" type="button" class="ta-btn ta-btn-primary ta-btn-sm" @click="openOffering(createdOffering)">进入教学班</button>
          <button type="button" class="ta-btn ta-btn-ghost ta-btn-sm" @click="createdOffering = null">关闭</button>
        </div>
      </section>

      <div class="teacher-directory">
        <div class="teacher-directory-bar">
          <nav class="ta-tabs teacher-directory-tabs" aria-label="教学班状态筛选">
            <button
              v-for="tab in teacherTabs"
              :key="tab.value"
              type="button"
              class="ta-tab"
              :class="{ 'is-active': filters.status === tab.value }"
              :aria-pressed="filters.status === tab.value"
              :disabled="creating"
              @click="setTeacherTab(tab.value)"
            >{{ tab.label }}</button>
          </nav>
          <form class="teacher-directory-search" role="search" @submit.prevent="applyFilters">
            <label class="offering-search">
              <AppIcon name="search" :size="16" />
              <input v-model="filters.q" class="ta-input" type="text" maxlength="100" placeholder="搜索班级名称或编码" aria-label="搜索教学班" :disabled="creating" />
            </label>
            <button type="submit" class="ta-btn ta-btn-ghost ta-btn-sm" :disabled="busy">查询</button>
            <button v-if="filters.q" type="button" class="ta-btn ta-btn-text ta-btn-sm" :disabled="busy" @click="resetFilters">重置</button>
          </form>
        </div>

        <div v-if="loading" class="ta-loading" aria-label="正在加载教学班">
          <span v-for="i in 5" :key="i"></span>
        </div>
        <div v-else-if="error" class="ta-empty teacher-directory-state" role="alert">
          <strong>教学班加载失败</strong>
          <p>{{ error }}</p>
          <button type="button" class="ta-btn ta-btn-primary" :disabled="busy" @click="load()">重新加载</button>
        </div>
        <div v-else-if="!rows.length" class="ta-empty teacher-directory-state">
          <AppIcon name="course" :size="24" />
          <strong>{{ filters.q ? '没有匹配的教学班' : '还没有授课安排' }}</strong>
          <p v-if="filters.q">请调整关键词后重新查询。</p>
          <p v-else>点击右上角“新建教学班”为你负责的课程开班。</p>
          <button v-if="filters.q" type="button" class="ta-btn ta-btn-ghost" @click="resetFilters">清除搜索</button>
        </div>
        <div v-else class="ta-table-wrap">
          <table class="ta-table offering-table offering-table--teacher">
            <thead>
              <tr>
                <th scope="col">教学班 / 编码</th>
                <th scope="col">所属课程</th>
                <th scope="col">学期</th>
                <th scope="col" class="is-numeric">学生</th>
                <th scope="col" class="is-actions">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in rows" :key="row.id">
                <td>
                  <button type="button" class="class-card class-card--teacher" :disabled="busy" @click="openOffering(row)">
                    <strong>{{ row.class_name || row.name || '未命名教学班' }}</strong>
                    <small v-if="row.code" class="mono">{{ row.code }}</small>
                  </button>
                </td>
                <td>
                  <div class="course-cell">
                    <strong>{{ row.course_title || '课程未记录' }}</strong>
                    <small v-if="row.course_code">课程编号 {{ row.course_code }}</small>
                    <small v-if="row.course_owner_name">负责人 {{ row.course_owner_name }}</small>
                  </div>
                </td>
                <td>
                  <div class="term-cell">
                    <span>{{ row.term_name || '学期未记录' }}</span>
                    <small v-if="readonlyText(row)" class="readonly-label"><AppIcon name="lock" :size="11" />{{ readonlyText(row) }}</small>
                    <small v-else-if="row.status !== 'active'" class="status-note">{{ statusLabel(row.status) }}</small>
                  </div>
                </td>
                <td class="is-numeric">
                  <template v-if="row.student_count != null">{{ row.student_count }} 人</template>
                  <template v-else>—</template>
                </td>
                <td class="is-actions">
                  <div class="teacher-row-actions">
                    <button type="button" class="ta-link" :disabled="busy" @click="openOffering(row)">管理</button>
                    <button type="button" class="ta-link" :disabled="busy" @click="openGrades(row)">成绩</button>
                    <TeacherActionMenu :items="rowActions()" label="更多教学班操作" @select="onRowAction($event, row)" />
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <TeacherPagination
          v-if="!loading && !error && total > 0"
          :current-page="page"
          :page-count="pageCount"
          :total="total"
          :page-size="pageSize"
          total-suffix="个教学班"
          aria-label="教学班列表分页"
          @change="changePage"
        />
      </div>

      <section class="teacher-directory-note">
        <h2>创建与授课</h2>
        <p>可以在本人负责的课程下新建教学班。行政班仅用于组织学籍，新建教学班后需另外维护授课名单。</p>
      </section>

      <TeacherDialog
        :model-value="createOpen"
        :title="createTitle"
        size="form"
        :busy="creating"
        @update:model-value="value => { if (!value && !creating) createOpen = false }"
      >
        <form id="teacher-create-offering" class="offering-create teacher-create-form" @submit.prevent="create">
          <p v-if="createErrors.general" role="alert" class="ta-alert is-danger">{{ createErrors.general }}</p>
          <div class="ta-field">
            <label>所属课程 *</label>
            <button
              type="button"
              class="create-picker ta-input"
              :class="{ 'is-placeholder': !choices.course }"
              aria-label="选择课程"
              :aria-invalid="!!createErrors.course"
              :disabled="busy"
              @click="openPicker('course')"
            >
              <span :class="{ placeholder: !choices.course }">{{ choiceText('course', '请选择本人负责的课程') }}</span>
              <AppIcon name="chevron-down" :size="16" />
            </button>
            <p v-if="createErrors.course" class="ta-error field-error" role="alert">{{ createErrors.course }}</p>
            <p v-else class="ta-help">仅显示本人负责的课程；同名课程请核对课程编号与负责人。</p>
          </div>
          <div class="ta-field">
            <label for="teacher-term-select">授课学期 *</label>
            <select id="teacher-term-select" v-model="createForm.academic_term_id" class="ta-select" required :disabled="busy || termsLoading" :aria-invalid="!!createErrors.term">
              <option value="">{{ termsLoading ? '正在加载学期…' : '请选择未关闭学期' }}</option>
              <option v-for="t in terms" :key="t.id" :value="t.id" :disabled="t.status === 'closed'">{{ t.name }}{{ t.status === 'closed' ? '（已关闭 · 不可创建）' : '' }}</option>
            </select>
            <p v-if="termsError" class="ta-error" role="alert">{{ termsError }} <button type="button" class="ta-link" @click="loadTerms">重试学期加载</button></p>
            <p v-else-if="createErrors.term" class="ta-error field-error" role="alert">{{ createErrors.term }}</p>
            <p v-else class="ta-help">已关闭学期不可创建教学班。</p>
          </div>
          <div class="teacher-create-grid">
            <div class="ta-field">
              <label for="teacher-offering-code">教学班编码 *</label>
              <input id="teacher-offering-code" v-model="createForm.code" class="ta-input" aria-label="教学班编码" required maxlength="80" :disabled="busy" placeholder="如 PY-L2" :aria-invalid="!!createErrors.code" />
              <p v-if="createErrors.code" class="ta-error field-error" role="alert">{{ createErrors.code }}</p>
              <p v-else class="ta-help">同一课程、同一学期内唯一。</p>
            </div>
            <div class="ta-field">
              <label for="teacher-offering-name">教学班名称 *</label>
              <input id="teacher-offering-name" v-model="createForm.name" class="ta-input" aria-label="教学班名称" required maxlength="160" :disabled="busy" placeholder="如 24级练习二班" :aria-invalid="!!createErrors.name" />
              <p v-if="createErrors.name" class="ta-error field-error" role="alert">{{ createErrors.name }}</p>
              <p v-else class="ta-help">用于名单与成绩中识别本班。</p>
            </div>
          </div>
          <p class="ta-alert teacher-create-note">同一课程、同一学期内编码须唯一。创建后可从行政班选择学生。</p>
        </form>
        <template #footer>
          <button type="button" class="ta-btn ta-btn-ghost" :disabled="creating" @click="createOpen = false">取消</button>
          <button type="submit" form="teacher-create-offering" class="ta-btn ta-btn-primary" :disabled="busy || !canCreate">{{ creating ? '正在创建…' : '创建教学班' }}</button>
        </template>
      </TeacherDialog>
    </div>

    <!-- 管理员（AD20–AD21）/ 学生：使用 .ws-page 编排风格，保持教师分支完全独立。 -->
    <div v-else class="ws-page offering-page offering-page--admin">
      <header class="ws-page-head">
        <div>
          <h1 class="ws-page-title">{{ auth.isAdmin ? '授课安排' : '课程教学班' }}</h1>
          <p class="ws-page-sub">教学班学生名单与行政班分开维护。</p>
        </div>
        <div v-if="auth.isAdmin" class="ws-page-actions">
          <button
            type="button"
            class="ws-btn ws-btn-primary"
            :aria-expanded="createOpen"
            aria-controls="admin-create-offering"
            :disabled="creating"
            @click="openCreateDialog"
          >
            <AppIcon name="plus" :size="15" aria-hidden="true" />
            新建教学班
          </button>
        </div>
      </header>

      <div v-if="error && !createOpen" role="alert" class="ws-alert is-danger feedback feedback-error">
        <span>{{ error }}</span>
        <button type="button" class="ws-link" :disabled="busy" @click="load()">重试</button>
      </div>
      <div v-if="notice" role="status" class="ws-alert feedback feedback-notice">{{ notice }}</div>

      <nav class="ws-tabs admin-directory-tabs" aria-label="教学班状态筛选">
        <button
          v-for="tab in adminTabs"
          :key="tab.value || 'all'"
          type="button"
          class="ws-tab"
          :class="{ 'is-active': filters.status === tab.value }"
          :aria-pressed="filters.status === tab.value"
          :disabled="creating"
          @click="setTeacherTab(tab.value)"
        >
          {{ tab.label }}
        </button>
      </nav>

      <form class="ws-toolbar directory-filters admin-directory-filters" role="search" @submit.prevent="applyFilters">
        <select
          v-if="auth.isAdmin"
          v-model="adminFilters.term_id"
          class="admin-select"
          aria-label="按学期筛选"
          :disabled="creating"
          @change="onAdminOptionFilterChange"
        >
          <option value="">全部学期</option>
          <option v-for="t in terms" :key="t.id" :value="String(t.id)">
            {{ t.name }}{{ t.status === 'closed' ? '（已关闭）' : '' }}
          </option>
        </select>

        <select
          v-if="auth.isAdmin"
          v-model="adminFilters.teacher_name"
          class="admin-select"
          aria-label="按教师筛选"
          :disabled="creating"
          @change="onAdminOptionFilterChange"
        >
          <option value="">全部教师</option>
          <option v-for="name in adminTeacherOptions.sorted" :key="name" :value="name">{{ name }}</option>
          <option v-if="adminTeacherOptions.hasUnassigned" value="__unassigned__">待分配教师</option>
        </select>

        <div class="admin-search-group ws-toolbar-end">
          <label class="admin-searchbox">
            <AppIcon name="search" :size="16" aria-hidden="true" />
            <input
              v-model="filters.q"
              type="text"
              maxlength="100"
              placeholder="搜索班级或编码"
              aria-label="搜索教学班"
              :disabled="creating"
              @input="onAdminSearchInput"
              @compositionstart="onAdminCompositionStart"
              @compositionend="onAdminCompositionEnd"
            />
            <button
              v-if="filters.q"
              type="button"
              class="admin-search-clear"
              :disabled="creating"
              aria-label="清空搜索"
              @click="filters.q = ''; applyFilters()"
            >
              <AppIcon name="close" :size="13" aria-hidden="true" />
            </button>
          </label>
          <button type="submit" class="ws-btn ws-btn-sm" :disabled="busy">查询</button>
          <button v-if="adminHasFilters" type="button" class="ws-btn ws-btn-text ws-btn-sm" :disabled="busy" @click="resetFilters">重置</button>
        </div>
      </form>

      <div v-if="loading" class="directory-loading" role="status" aria-label="正在加载教学班">
        <span v-for="i in 5" :key="i"></span>
      </div>
      <div v-else-if="!adminDisplayRows.length && !error" class="ws-empty directory-empty">
        <AppIcon name="course" :size="22" aria-hidden="true" />
        <strong>{{ adminHasFilters ? '没有匹配的教学班' : '还没有授课安排' }}</strong>
        <p>{{ adminHasFilters ? '请调整筛选条件或关键词后重试。' : auth.isAdmin ? '点击右上角“新建教学班”开始安排授课。' : '暂无授课安排，请联系管理员分配。' }}</p>
        <button v-if="adminHasFilters" type="button" class="ws-btn ws-btn-sm" @click="resetFilters">清除筛选</button>
      </div>
      <div v-else-if="adminDisplayRows.length" class="ws-table-wrap">
        <table class="ws-table is-stackable offering-table--admin">
          <thead>
            <tr>
              <th scope="col">教学班 / 编码</th>
              <th scope="col">课程</th>
              <th scope="col">学期</th>
              <th scope="col">授课教师</th>
              <th scope="col">在班人数</th>
              <th scope="col">状态</th>
              <th scope="col" class="is-actions">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in adminDisplayRows" :key="row.id">
              <td data-label="教学班 / 编码">
                <button type="button" class="class-card class-card--admin" :disabled="busy" @click="openOffering(row)">
                  <strong>{{ row.class_name || row.name || '未命名教学班' }}</strong>
                  <small v-if="row.code" class="ws-mono">{{ row.code }}</small>
                </button>
              </td>
              <td data-label="课程">
                <div class="admin-course-cell">
                  <span>{{ row.course_title || '课程未记录' }}</span>
                  <small v-if="row.course_code" class="ws-muted">{{ row.course_code }}</small>
                </div>
              </td>
              <td data-label="学期">
                <div class="admin-term-cell">
                  <span>{{ row.term_name || '—' }}</span>
                  <small v-if="readonlyText(row)" class="admin-readonly-note">
                    <AppIcon name="lock" :size="11" aria-hidden="true" />
                    {{ readonlyText(row) }}
                  </small>
                </div>
              </td>
              <td data-label="授课教师">{{ row.teacher_name || '待分配教师' }}</td>
              <td data-label="在班人数" class="is-numeric">
                {{ row.student_count != null ? `${row.student_count} 人` : '—' }}
              </td>
              <td data-label="状态">
                <span class="admin-status-text" :class="statusTone(row.status)">{{ statusLabel(row.status) }}</span>
              </td>
              <td data-label="操作" class="is-actions">
                <div class="admin-row-actions">
                  <button type="button" class="ws-link" :disabled="busy" @click="openOffering(row)">管理</button>
                  <WsActionMenu
                    v-if="auth.isAdmin"
                    :items="rowActions()"
                    :label="`更多 ${row.class_name || row.name || '教学班'} 操作`"
                    :disabled="busy"
                    @select="onRowAction($event, row)"
                  />
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <div v-if="!loading && !error && adminDisplayTotal > 0" class="admin-directory-foot">
        <span class="directory-total ws-muted">共 <strong class="ws-mono">{{ adminDisplayTotal }}</strong> 条</span>
        <WsPagination
          v-if="adminDisplayTotal > pageSize && !creating"
          :page="page"
          :page-size="pageSize"
          :total="adminDisplayTotal"
          :show-page-size="false"
          aria-label="教学班列表分页"
          @change="changePage"
        />
      </div>

      <!-- AD21: 新建教学班弹窗 -->
      <WsDialog
        v-if="auth.isAdmin"
        :model-value="createOpen"
        title="新建教学班"
        size="form"
        :busy="creating"
        :close-on-backdrop="!creating"
        @update:model-value="val => { if (!val) closeCreateDialog() }"
      >
        <form id="admin-create-offering" class="admin-create-form" @submit.prevent="create">
          <div v-if="createErrors.general" role="alert" class="ws-alert is-danger">{{ createErrors.general }}</div>

          <div class="ws-field">
            <label>课程 <span class="req-mark" aria-hidden="true">*</span></label>
            <button
              type="button"
              class="ws-select-trigger admin-picker-btn"
              aria-label="选择课程"
              :aria-invalid="Boolean(createErrors.course)"
              :disabled="creating"
              @click="openPicker('course')"
            >
              <span :class="{ 'ws-muted': !choices.course }">{{ choiceText('course', '请选择共享课程') }}</span>
              <AppIcon name="chevron-down" :size="16" aria-hidden="true" />
            </button>
            <p v-if="createErrors.course" class="ws-error field-error" role="alert">{{ createErrors.course }}</p>
            <p v-else class="ws-help">同名课程请核对课程编号与负责人。</p>
          </div>

          <div class="admin-create-grid">
            <div class="ws-field">
              <label for="admin-term-select">授课学期 <span class="req-mark" aria-hidden="true">*</span></label>
              <select
                id="admin-term-select"
                v-model="createForm.academic_term_id"
                class="admin-select"
                required
                :disabled="creating || termsLoading"
                :aria-invalid="Boolean(createErrors.term)"
              >
                <option value="">{{ termsLoading ? '正在加载学期…' : '请选择学期' }}</option>
                <option v-for="t in terms" :key="t.id" :value="t.id" :disabled="t.status === 'closed'">
                  {{ t.name }}{{ t.status === 'closed' ? '（已关闭）' : '' }}
                </option>
              </select>
              <p v-if="termsError" class="ws-error" role="alert">
                {{ termsError }}
                <button type="button" class="ws-link" @click="loadTerms">重试学期加载</button>
              </p>
              <p v-else-if="createErrors.term" class="ws-error field-error" role="alert">{{ createErrors.term }}</p>
            </div>

            <div class="ws-field">
              <label>授课教师 <span class="req-mark" aria-hidden="true">*</span></label>
              <button
                type="button"
                class="ws-select-trigger admin-picker-btn"
                aria-label="选择授课教师"
                :aria-invalid="Boolean(createErrors.teacher)"
                :disabled="creating"
                @click="openPicker('teacher')"
              >
                <span :class="{ 'ws-muted': !choices.teacher }">{{ choiceText('teacher', '请选择授课教师') }}</span>
                <AppIcon name="chevron-down" :size="16" aria-hidden="true" />
              </button>
              <p v-if="createErrors.teacher" class="ws-error field-error" role="alert">{{ createErrors.teacher }}</p>
            </div>
          </div>

          <div class="admin-create-grid">
            <div class="ws-field">
              <label for="admin-offering-name">教学班名称 <span class="req-mark" aria-hidden="true">*</span></label>
              <input
                id="admin-offering-name"
                v-model="createForm.name"
                class="ws-input"
                aria-label="教学班名称"
                required
                maxlength="160"
                :disabled="creating"
                placeholder="例如：大数据平行班 C"
                :aria-invalid="Boolean(createErrors.name)"
              />
              <p v-if="createErrors.name" class="ws-error field-error" role="alert">{{ createErrors.name }}</p>
            </div>

            <div class="ws-field">
              <label for="admin-offering-code">班级编码 <span class="req-mark" aria-hidden="true">*</span></label>
              <input
                id="admin-offering-code"
                v-model="createForm.code"
                class="ws-input"
                aria-label="教学班编码"
                required
                maxlength="80"
                :disabled="creating"
                placeholder="例如：DEMO-C"
                :aria-invalid="Boolean(createErrors.code)"
              />
              <p v-if="createErrors.code" class="ws-error field-error" role="alert">{{ createErrors.code }}</p>
              <p v-else-if="adminDuplicateCodeWarning" class="ws-help admin-warn-help">{{ adminDuplicateCodeWarning }}</p>
              <p v-else class="ws-help">同一课程、同一学期内唯一。</p>
            </div>
          </div>

          <p class="admin-create-note">开班后可按行政班或单个学生补充名单。课程共享内容负责人不随本次安排改变。</p>
        </form>
        <template #footer>
          <button type="button" class="ws-btn" data-cancel :disabled="creating" @click="closeCreateDialog">取消</button>
          <button
            type="submit"
            form="admin-create-offering"
            class="ws-btn ws-btn-primary"
            :disabled="creating || !canCreate"
          >
            {{ creating ? '正在创建…' : '创建教学班' }}
          </button>
        </template>
      </WsDialog>
    </div>

    <PagedCandidateDialog
      v-if="picker"
      :key="picker.field"
      :title="picker.title"
      :fetch-page="picker.fetchPage"
      :selected="picker.selected"
      :multiple="picker.multiple"
      :label="picker.label"
      :meta="picker.meta"
      :disabled-reason="picker.disabledReason"
      :search-placeholder="picker.searchPlaceholder"
      :footer-note="picker.footerNote || ''"
      :hide-kicker="Boolean(picker.hideKicker)"
      @confirm="confirmPicker"
      @close="picker = null"
    />
  </AppLayout>
</template>

<style scoped>
.offering-page {
  --offering-control-height: 36px;
  display: flex;
  flex-direction: column;
  gap: var(--space-5);
  min-width: 0;
  color: var(--fg);
}
.offering-head { margin-bottom: 0; }
.offering-head .eyebrow { margin-bottom: var(--space-2); }
.offering-head h1 { font-size: var(--text-4xl); }
.offering-head .lead { margin-top: var(--space-2); }
.section-kicker { margin: 0 0 var(--space-1); color: var(--faint); font-family: var(--font-mono); font-size: var(--text-xs); letter-spacing: .06em; }
.feedback { display: flex; align-items: flex-start; gap: var(--space-2); padding: 11px 14px; border: 1px solid; border-radius: var(--radius-md); font-size: var(--text-base); }
.feedback svg { flex: none; margin-top: 2px; }
.feedback-error { color: var(--danger); border-color: var(--danger); background: var(--danger-bg); }
.feedback-notice { color: var(--success); border-color: var(--success); background: var(--success-bg); }
.error { color: var(--danger); }
.offering-metrics { grid-template-columns: repeat(4, minmax(0, 1fr)); }
.offering-metrics .metric { position: relative; gap: var(--space-2); padding: var(--space-4) var(--space-5); }
.offering-metrics .metric::before { content: ''; position: absolute; top: var(--space-4); bottom: var(--space-4); left: 0; width: 2px; background: transparent; }
.offering-metrics .metric.em::before { background: var(--accent); }
.offering-metrics .metric.warn::before { background: var(--warning); }
.offering-metrics .m-value { font-size: 26px; }
.offering-metrics .m-sub { margin-top: -3px; }
.create-panel { animation: offering-reveal 180ms var(--ease-out); }
.offering-create { display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); gap: var(--space-5); align-items: start; padding: var(--space-6); border-color: var(--accent); overflow: visible; }
.wide { grid-column: 1 / -1; }
.create-heading { display: flex; align-items: flex-start; gap: var(--space-3); padding-bottom: var(--space-1); }
.create-heading h2 { font-size: var(--text-2xl); }
.create-heading p:not(.section-kicker) { margin: var(--space-1) 0 0; color: var(--muted); font-size: var(--text-base); }
.create-mark { display: grid; place-items: center; flex: 0 0 38px; height: 38px; border-radius: var(--radius-md); background: var(--accent-soft); color: var(--accent); }
.candidate-field, .create-field { display: flex; min-width: 0; flex-direction: column; gap: 7px; color: var(--fg); font-size: var(--text-base); font-weight: 500; }
.offering-create > .candidate-field, .offering-create > .create-field { grid-column: span 2; }
.offering-create > .create-name { grid-column: span 4; }
.offering-create small, .candidate-field small { color: var(--faint); font-size: var(--text-xs); font-weight: 400; }
.offering-create input, .offering-create select, .create-picker { height: var(--offering-control-height); }
.create-picker { display: flex; width: 100%; min-width: 0; align-items: center; justify-content: space-between; gap: var(--space-2); padding: 0 11px; border: 1px solid var(--border-strong); background: var(--surface); color: var(--fg); font-size: var(--text-md); font-weight: 400; text-align: left; }
.create-picker > span { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.create-picker svg { flex: none; color: var(--faint); }
.create-picker:hover:not(:disabled) { border-color: var(--fg); }
.create-picker .placeholder { color: var(--faint); }
.create-footer { display: flex; align-items: center; justify-content: space-between; gap: var(--space-4); padding-top: var(--space-5); border-top: 1px solid var(--border); }
.create-footer > span { display: inline-flex; align-items: center; gap: 6px; color: var(--muted); font-size: var(--text-sm); }
.create-submit { min-width: 150px; }
.directory-panel { overflow: hidden; }
.directory-head { display: flex; align-items: center; justify-content: space-between; gap: var(--space-4); padding: var(--space-4) var(--space-5); }
.directory-head h2 { font-size: var(--text-xl); }
.directory-total { color: var(--muted); font-size: var(--text-sm); }
.directory-total strong { margin-right: var(--space-1); color: var(--fg); font-size: var(--text-md); }
.directory-filters { display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-2); padding: 12px var(--space-5); border-block: 1px solid var(--border); background: var(--surface-sunken); }
.directory-search { width: min(320px, 100%); }
.directory-search .input { width: 100%; background: var(--surface); }
.filter-select { width: 128px; }
.filter-select select { width: 100%; background: var(--surface); }
.filter-note { margin-left: auto; color: var(--faint); font-size: var(--text-xs); }
.offering-table { min-width: 920px; margin: 0; }
.offering-table th, .offering-table td { height: 64px; padding-inline: var(--space-4); }
.offering-table th:first-child, .offering-table td:first-child { padding-left: var(--space-5); }
.offering-table th:last-child, .offering-table td:last-child { padding-right: var(--space-5); }
.offering-table th { height: 38px; }
.offering-table .cell-num { min-width: 90px; }
.offering-table .cell-num strong { font-family: var(--font-mono); font-size: var(--text-md); font-variant-numeric: tabular-nums; }
.count-unit { margin-left: var(--space-1); color: var(--faint); font-size: var(--text-xs); }
.class-card { display: flex; width: 100%; min-height: 0; max-width: 360px; flex-direction: column; align-items: flex-start; gap: 3px; padding: 0; border: 0; border-radius: 0; background: transparent; text-align: left; }
.class-card:hover:not(:disabled) { border: 0; }
.class-card strong { max-width: 100%; overflow: hidden; color: var(--fg); font-size: var(--text-md); font-weight: 600; text-overflow: ellipsis; white-space: nowrap; }
.class-card span { max-width: 100%; overflow: hidden; color: var(--muted); font-size: var(--text-base); text-overflow: ellipsis; white-space: nowrap; }
.class-card small { color: var(--faint); font-size: 10px; }
.class-card:hover strong { color: var(--accent); }
.term-cell { max-width: 230px; }
.term-cell span { display: block; overflow: hidden; color: var(--muted); text-overflow: ellipsis; white-space: nowrap; }
.teacher-cell { display: inline-flex; align-items: center; gap: var(--space-2); }
.teacher-avatar { display: grid; width: 26px; height: 26px; flex: none; place-items: center; border: 1px solid var(--border); border-radius: 50%; background: var(--surface-subtle); color: var(--muted); font-size: var(--text-xs); }
.readonly-label { display: inline-flex; align-items: center; gap: 3px; margin-left: var(--space-2); color: var(--faint); font-size: var(--text-xs); }
.manage-button { color: var(--accent); }
.directory-panel :deep(.pagination-bar) { border-top: 1px solid var(--border); }
.directory-loading { display: grid; gap: 1px; background: var(--border); }
.directory-loading span { display: block; height: 64px; background: linear-gradient(90deg, var(--surface) 20%, var(--surface-sunken) 45%, var(--surface) 70%); background-size: 240% 100%; animation: offering-skeleton 1.4s ease infinite; }
.directory-empty { min-height: 260px; }
.directory-empty h3 { font-size: var(--text-lg); }
.directory-empty p { max-width: 46ch; margin: 0; color: var(--muted); }

/* 管理员端 AD20–AD21 编排样式（仅 .offering-page--admin 生效，教师端保持不变）。 */
.offering-page--admin { gap: 18px; }
.offering-page--admin .ws-page-head { margin-bottom: 0; }
.offering-page--admin .feedback { display: flex; align-items: center; justify-content: space-between; gap: 12px; border: 0; border-left: 3px solid; border-radius: var(--ws-radius, 4px); }
.offering-page--admin .feedback-error { border-left-color: var(--ws-danger, #a23e33); background: var(--ws-danger-bg, #faeae6); color: #7a3028; }
.offering-page--admin .feedback-notice { border-left-color: var(--ws-primary, #136548); background: #eef4ef; color: #28483c; }
.admin-directory-filters { padding: 0; border: 0; background: transparent; gap: 10px; }
.admin-select { min-width: 140px; height: var(--ws-input-h, 40px); padding: 0 28px 0 12px; border: 1px solid var(--ws-border-strong, #cfd5cf); border-radius: var(--ws-radius, 4px); background: var(--ws-canvas, #fff); color: var(--ws-ink, #222a29); font-size: 14px; outline: none; }
.admin-select:hover:not(:disabled) { border-color: #93a19b; }
.admin-select:focus-visible { border-color: var(--ws-primary, #136548); box-shadow: 0 0 0 3px rgb(19 101 72 / 12%); }
.admin-select:disabled { background: var(--ws-surface-subtle, #f6f6f2); color: var(--ws-muted, #596862); cursor: not-allowed; }
.admin-search-group { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.admin-searchbox { display: flex; align-items: center; gap: 8px; width: 256px; max-width: 100%; height: var(--ws-input-h, 40px); padding: 0 10px; border: 1px solid var(--ws-border-strong, #cfd5cf); border-radius: var(--ws-radius, 4px); background: var(--ws-canvas, #fff); color: var(--ws-muted, #596862); }
.admin-searchbox:focus-within { border-color: var(--ws-primary, #136548); box-shadow: 0 0 0 3px rgb(19 101 72 / 12%); }
.admin-searchbox input { flex: 1; min-width: 0; height: 36px; border: 0; outline: 0; padding: 0; background: transparent; color: var(--ws-ink, #222a29); font-size: 14px; }
.admin-search-clear { display: inline-grid; place-items: center; width: 24px; height: 24px; padding: 0; border: 0; border-radius: 4px; background: transparent; color: var(--ws-muted, #596862); }
.offering-table--admin .class-card--admin { gap: 2px; max-width: 300px; }
.offering-table--admin .class-card--admin strong { color: var(--ws-ink, #222a29); font-size: 14.5px; font-weight: 600; }
.offering-table--admin .class-card--admin small { color: var(--ws-muted, #596862); font-size: 12px; }
.offering-table--admin .class-card--admin:hover strong { color: var(--ws-primary, #136548); }
.admin-course-cell, .admin-term-cell { display: grid; gap: 2px; }
.admin-readonly-note { display: inline-flex; align-items: center; gap: 3px; color: var(--ws-warning, #9a5a16); font-size: 12px; }
.offering-table--admin .is-numeric, .admin-status-text { white-space: nowrap; }
.admin-status-text.is-active { color: var(--ws-primary, #136548); font-weight: 500; }
.admin-status-text.is-warn { color: var(--ws-warning, #9a5a16); font-weight: 500; }
.admin-status-text.is-muted { color: var(--ws-muted, #596862); }
.admin-row-actions { display: inline-flex; align-items: center; justify-content: flex-end; gap: 14px; }
.admin-directory-foot { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px; }
.admin-directory-foot .directory-total { font-size: 13px; }
.admin-directory-foot :deep(.ws-pagination > span:first-child) { display: none; }
.admin-create-form { display: grid; gap: 16px; }
.admin-create-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
.admin-create-form .admin-select { width: 100%; }
.admin-picker-btn { display: flex; align-items: center; justify-content: space-between; gap: 10px; text-align: left; }
.admin-picker-btn > span { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.admin-picker-btn svg { flex: none; color: var(--ws-muted, #596862); }
.admin-create-note { margin: 2px 0 0; padding: 12px 14px; border-left: 3px solid var(--ws-border-strong, #cfd5cf); border-radius: var(--ws-radius, 4px); background: var(--ws-surface-subtle, #f6f6f2); color: var(--ws-muted, #596862); font-size: 13px; line-height: 1.55; }
.admin-warn-help { color: var(--ws-warning, #9a5a16); }
.req-mark { color: var(--ws-danger, #a23e33); }
@media (max-width: 720px) {
  .admin-create-grid { grid-template-columns: minmax(0, 1fr); }
  .admin-search-group { width: 100%; margin-left: 0; }
  .admin-searchbox { flex: 1; width: auto; }
}

/* 教师端 A01 教务管理样式（仅 .offering-page--teacher 生效）。 */
.offering-page--teacher { gap: 22px; }
.offering-page--teacher .ta-page-head { margin-bottom: 0; }
.offering-page--teacher .offering-feedback { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.offering-page--teacher .offering-feedback .ta-link { background: transparent; border: 0; padding: 0; cursor: pointer; }
.created-offering { display: flex; align-items: center; justify-content: space-between; gap: 18px; padding: 16px 20px; border: 1px solid #cfd5cf; border-left: 3px solid #136548; background: #f4f8f4; }
.created-kicker { margin: 0 0 3px; color: #136548; font-size: 12px; font-weight: 500; letter-spacing: .04em; }
.created-offering strong { display: block; color: #222a29; font-size: 16px; }
.created-offering p { margin: 4px 0 0; color: #5c6864; font-size: 13px; }
.created-offering p span + span { margin-left: 12px; }
.created-actions { display: flex; flex: none; align-items: center; gap: 8px; }
.teacher-directory { border-top: 1px solid #cfd5cf; }
.teacher-directory-bar { display: flex; align-items: flex-end; justify-content: space-between; gap: 18px; border-bottom: 1px solid #cfd5cf; }
.teacher-directory-tabs { flex: 1; min-width: 0; border-bottom: 0; }
.teacher-directory-tabs .ta-tab { min-height: 48px; font-size: 15px; }
.teacher-directory-search { display: flex; align-items: center; gap: 8px; padding-bottom: 8px; }
.offering-search { display: flex; align-items: center; gap: 8px; width: 264px; height: 37px; padding: 0 10px; color: #66706c; }
.offering-search .ta-input { height: 37px; min-height: 37px; padding: 0; border: 0; box-shadow: none; font-size: 14px; }
.offering-search .ta-input:focus { box-shadow: none; }
.offering-search:focus-within { outline: 2px solid #136548; outline-offset: 2px; }
.teacher-directory .ta-table th { height: 42px; padding: 0 12px; background: #f6f6f2; color: #37433f; font-size: 13px; font-weight: 500; }
.teacher-directory .ta-table th:first-child { padding-left: 20px; }
.teacher-directory .ta-table td { height: 68px; padding: 8px 12px; border-bottom: 1px solid #e1e4df; }
.teacher-directory .ta-table td:first-child { padding-left: 20px; }
.offering-table--teacher { min-width: 760px; }
.offering-table--teacher .is-numeric { white-space: nowrap; }
.offering-table--teacher .class-card--teacher { gap: 3px; }
.offering-table--teacher .class-card--teacher strong { color: #222a29; font-size: 16px; font-weight: 600; }
.offering-table--teacher .class-card--teacher small { color: #5c6864; font-family: "JetBrains Mono", Consolas, monospace; font-size: 12.5px; }
.offering-table--teacher .class-card--teacher:hover strong { color: #136548; }
.course-cell { display: grid; gap: 3px; }
.course-cell strong { color: #222a29; font-size: 14.5px; font-weight: 500; }
.course-cell small { color: #66706c; font-size: 12px; }
.offering-table--teacher .term-cell { display: grid; gap: 3px; }
.offering-table--teacher .term-cell span { color: #222a29; font-size: 14px; }
.offering-table--teacher .term-cell .readonly-label { margin-left: 0; color: #9a5a16; font-size: 12px; }
.status-note { color: #66706c; font-size: 12px; }
.teacher-row-actions { display: flex; align-items: center; justify-content: flex-end; gap: 14px; }
.teacher-row-actions .ta-link { min-height: 32px; padding: 0; border: 0; background: transparent; color: #136548; font-size: 14px; font-weight: 500; cursor: pointer; }
.teacher-row-actions .ta-link:disabled { opacity: .5; cursor: not-allowed; }
.teacher-directory .ta-loading { display: grid; gap: 1px; background: #e1e4df; }
.teacher-directory .ta-loading span { display: block; height: 68px; background: linear-gradient(90deg, #fff 20%, #f4f5f1 45%, #fff 70%); background-size: 240% 100%; animation: offering-skeleton 1.4s ease infinite; }
.teacher-directory-state { min-height: 240px; border-bottom: 1px solid #e1e4df; }
.teacher-directory .teacher-pagination { border-bottom: 1px solid #e1e4df; }
.teacher-directory-note { padding: 8px 0 0; }
.teacher-directory-note h2 { margin: 0 0 8px; font: 600 17px/1.4 Georgia, "Noto Serif SC", "SimSun", serif; color: #222a29; }
.teacher-directory-note p { margin: 0; color: #66706c; font-size: 13.5px; line-height: 1.75; }
.teacher-create-form { display: grid; grid-template-columns: minmax(0, 1fr); gap: 16px; padding: 0; border: 0; background: transparent; }
.teacher-create-form .ta-field > label { font-size: 13px; font-weight: 500; }
.teacher-create-form .ta-input, .teacher-create-form .ta-select { min-height: 40px; }
.teacher-create-form .create-picker { display: flex; align-items: center; justify-content: space-between; gap: 10px; width: 100%; text-align: left; }
.teacher-create-form .create-picker > span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.teacher-create-form .create-picker svg { flex: none; color: #66706c; }
.teacher-create-form .create-picker .placeholder { color: #8a938f; }
.teacher-create-form .create-picker[aria-invalid="true"] { border-color: #a23e33; }
.teacher-create-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; }
.teacher-create-note { margin: 2px 0 0; padding: 12px 14px; border-left: 3px solid #136548; background: #eef4ef; color: #28483c; font-size: 13px; line-height: 1.6; }
.teacher-create-form .ta-help { color: #66706c; font-size: 12px; }
.teacher-create-form .field-error { margin-top: -1px; }

@keyframes offering-reveal { from { opacity: 0; transform: translateY(5px); } to { opacity: 1; transform: translateY(0); } }
@keyframes offering-skeleton { from { background-position: 100% 0; } to { background-position: -100% 0; } }
@media (max-width: 1100px) {
  .offering-create { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .offering-create > .candidate-field, .offering-create > .create-field, .offering-create > .create-name { grid-column: span 1; }
  .filter-note { display: none; }
}
@media (max-width: 900px) {
  .teacher-directory-bar { align-items: stretch; flex-direction: column; gap: 8px; }
  .teacher-directory-search { padding-bottom: 10px; }
  .offering-search { flex: 1; width: auto; }
}
@media (max-width: 720px) {
  .offering-page { gap: var(--space-4); }
  .offering-head h1 { font-size: var(--text-3xl); }
  .offering-metrics { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .offering-metrics .metric:nth-child(2) { border-right: 0; }
  .offering-metrics .metric:nth-child(n + 3) { border-top: 1px solid var(--border); }
  .offering-create { grid-template-columns: 1fr; padding: var(--space-4); }
  .offering-create > .candidate-field, .offering-create > .create-field, .offering-create > .create-name { grid-column: 1; }
  .create-heading .btn { display: none; }
  .create-footer { align-items: stretch; flex-direction: column; }
  .create-submit { width: 100%; }
  .directory-head, .directory-filters { padding-inline: var(--space-4); }
  .directory-search { flex: 1; min-width: 210px; }
  .teacher-create-grid { grid-template-columns: 1fr; }
  .created-offering { align-items: flex-start; flex-direction: column; }
  .teacher-directory-tabs { overflow-x: auto; }
  .teacher-directory-tabs .ta-tab { min-height: 44px; }
}
@media (max-width: 480px) {
  .offering-head { align-items: stretch; }
  .offering-head .ph-actions, .offering-head .ph-actions .btn { width: 100%; }
  .offering-metrics .metric { padding: var(--space-4); }
  .offering-metrics .m-value { font-size: var(--text-3xl); }
  .directory-filters .filter-select { flex: 1; }
  .teacher-directory-search { flex-wrap: wrap; }
}
@media (prefers-reduced-motion: reduce) {
  .create-panel, .directory-loading span, .teacher-directory .ta-loading span { animation: none; }
}
</style>
