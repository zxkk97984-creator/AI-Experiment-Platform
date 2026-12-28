<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import { fetchDirectory } from '../../utils/pagination.js'
import TeacherPagination from '../../components/teacher/TeacherPagination.vue'
import TeacherDialog from '../../components/teacher/ui/TeacherDialog.vue'
import CredentialExportPanel from '../../components/admin/CredentialExportPanel.vue'
import { administrativeAPI } from '../../api/administrative.js'
import { offeringsAPI } from '../../api/offerings.js'
import { usersAPI } from '../../api/users.js'
import { createLatestRequestGuard } from '../../utils/latestRequest.js'
import { useAppStore } from '../../stores/app.js'
import { useTeacherContext } from '../../stores/teacherContext.js'

const app = useAppStore()
const route = useRoute()
const router = useRouter()
const teacherContext = useTeacherContext()
const targetStudentId = ref(null)
const targetUnavailable = ref(false)
const classes = ref([])
const selectedClassId = ref(null)
const contextInherited = ref(false)
const userManuallySelected = ref(false)
const roster = ref([])
const classPage = ref(1)
const studentPage = ref(1)
const loading = ref(true)
const rosterLoading = ref(false)
const classesFailed = ref(false)
const rosterFailed = ref(false)
const rosterRequest = createLatestRequestGuard()
const query = ref('')
const statusFilter = ref('')
const pageSize = 20
const createOpen = ref(false)
const createBusy = ref(false)
const createError = ref('')
const createForm = ref({ student_no: '', real_name: '', department: '', administrative_class_id: '', reason: '' })
const createTouched = ref({ student_no: false, real_name: false, administrative_class_id: false, reason: false })
const createSubmitAttempted = ref(false)
const administrativeClasses = ref([])
const classesLoading = ref(false)
const classesError = ref('')
const majorsError = ref('')
const classDialogOpen = ref(false)
const classDialogBusy = ref(false)
const classDialogError = ref('')
const classForm = ref({ major_id: '', entry_year: '', code: '', name: '', reason: '' })
const majors = ref([])
const majorsLoading = ref(false)
const resetTarget = ref(null)
const resetBusy = ref(false)
const resetError = ref('')
const resetForm = ref({ current_password: '', reason: '' })
const resetAcknowledged = ref(false)
const credentialStudent = ref(null)

const selectedClass = computed(() => classes.value.find(item => String(item.id) === String(selectedClassId.value)) || null)
const classPageCount = computed(() => Math.max(1, Math.ceil(classes.value.length / pageSize)))
const visibleClasses = computed(() => classes.value.slice((classPage.value - 1) * pageSize, classPage.value * pageSize))
const filteredStudents = computed(() => {
  if (targetStudentId.value) return roster.value.filter(student => String(student.id) === targetStudentId.value)
  const text = query.value.trim().toLocaleLowerCase()
  return roster.value.filter(student => {
    if (statusFilter.value && student.status !== statusFilter.value) return false
    return !text || [student.real_name, student.student_no, student.username]
      .some(value => String(value || '').toLocaleLowerCase().includes(text))
  })
})
const studentPageCount = computed(() => Math.max(1, Math.ceil(filteredStudents.value.length / pageSize)))
const visibleStudents = computed(() => filteredStudents.value.slice((studentPage.value - 1) * pageSize, studentPage.value * pageSize))
const activeStudents = computed(() => roster.value.filter(student => student.status === 'active').length)
// 只读教学班（学期关闭或档案只读）不开放建号与重置；下载既有凭据不受影响。
const writable = computed(() => selectedClass.value?.status === 'active' && !selectedClass.value?.read_only)
const CREATE_REQUIRED_FIELDS = [
  { key: 'student_no', label: '学号', message: '请填写学号' },
  { key: 'real_name', label: '姓名', message: '请填写姓名' },
  { key: 'administrative_class_id', label: '行政班', message: '请选择行政班' },
  { key: 'reason', label: '操作原因', message: '请填写操作原因' },
]
const createFieldErrors = computed(() => {
  const errors = {}
  for (const field of CREATE_REQUIRED_FIELDS) {
    if (!String(createForm.value[field.key] ?? '').trim()) errors[field.key] = field.message
  }
  return errors
})
const missingCreateFields = computed(() => CREATE_REQUIRED_FIELDS
  .filter(field => Boolean(createFieldErrors.value[field.key]))
  .map(field => field.label))
const canCreateStudent = computed(() => missingCreateFields.value.length === 0)
const createSubmitDisabledReason = computed(() => {
  if (!writable.value) return '当前教学班只读或未处于教学中，无法补录学生'
  if (missingCreateFields.value.length) return `请先填写必填项：${missingCreateFields.value.join('、')}`
  return ''
})
function showCreateFieldError(key) {
  return (createTouched.value[key] || createSubmitAttempted.value) ? (createFieldErrors.value[key] || '') : ''
}
function touchCreateField(key) {
  createTouched.value = { ...createTouched.value, [key]: true }
}
const classDialogReady = computed(() => [classForm.value.major_id, classForm.value.entry_year, classForm.value.code, classForm.value.name, classForm.value.reason].every(value => String(value ?? '').trim()))
const resetReady = computed(() => Boolean(resetForm.value.reason.trim()) && Boolean(resetForm.value.current_password) && resetAcknowledged.value)

// TeacherDialog 只在自身渲染时刷新插槽；用不可见字符计数驱动标题，保证表单与按钮即时更新。
let createRenderSeq = 0
const classTick = ref(0), resetTick = ref(0)
watch([classForm, classDialogError, classDialogBusy, () => majors.value.length, majorsLoading, majorsError], () => { classTick.value += 1 }, { deep: true })
watch([resetForm, resetAcknowledged, resetError, resetBusy], () => { resetTick.value += 1 }, { deep: true })
const createTitle = computed(() => {
  void createForm.value.student_no
  void createForm.value.real_name
  void createForm.value.department
  void createForm.value.administrative_class_id
  void createForm.value.reason
  void createTouched.value
  void createSubmitAttempted.value
  void createError.value
  void createBusy.value
  void administrativeClasses.value.length
  void classesLoading.value
  void classesError.value
  createRenderSeq = (createRenderSeq + 1) % 10
  return `补录学生并加入本班${'\u200B'.repeat(createRenderSeq + 1)}`
})
const classTitleText = computed(() => `新建行政班${'\u200B'.repeat(classTick.value % 10 + 1)}`)
const resetTitle = computed(() => `重置学生密码${'\u200B'.repeat(resetTick.value % 10 + 1)}`)

function classTitle(item) {
  return [item.course_title, item.class_name || item.name].filter(Boolean).join(' · ')
}
function classSubtitle(item) {
  const state = item.read_only ? '只读' : item.status === 'active' ? '教学中' : item.status === 'archived' ? '已归档' : '待确认'
  return [item.term_name, item.code, `${item.student_count ?? 0} 人`, state].filter(Boolean).join(' · ')
}
function administrativeClassLabel(item) {
  if (!item) return ''
  const base = [item.major?.name, item.entry_year ? `${item.entry_year}级` : '', item.name].filter(Boolean).join(' · ')
  return item.code ? `${base}（${item.code}）` : base
}
function studentStatusLabel(status) {
  return status === 'active' ? '在班' : status === 'removed' ? '已移出' : '已转出'
}
async function loadRoster(id) {
  const request = rosterRequest.begin()
  rosterFailed.value = false
  rosterLoading.value = true
  roster.value = []
  studentPage.value = 1
  try {
    const response = await offeringsAPI.students(Number(id))
    if (!rosterRequest.isLatest(request)) return
    const members = response.data.items
    roster.value = Array.isArray(members) ? members : []
    // The directory predates roster changes. Count all active members, not
    // just the focused learner or the search results, after a complete read.
    if (Array.isArray(members)) {
      classes.value = classes.value.map(item => String(item.id) === String(id)
        ? { ...item, student_count: activeStudents.value }
        : item)
    }
  } catch {
    if (rosterRequest.isLatest(request)) rosterFailed.value = true
  } finally {
    if (rosterRequest.isLatest(request)) rosterLoading.value = false
  }
}
function clearTarget() {
  targetStudentId.value = null
  targetUnavailable.value = false
  if (route.query.offering_id === undefined && route.query.student_id === undefined) return
  const next = { ...route.query }
  delete next.offering_id
  delete next.student_id
  router.replace({ query: next })
}
async function selectClass(item, studentId = null, { manual = true, keepQuery = false, inherited = false } = {}) {
  if (manual) userManuallySelected.value = true
  contextInherited.value = inherited
  if (item && !studentId && !keepQuery) clearTarget()
  targetStudentId.value = studentId
  targetUnavailable.value = !item
  selectedClassId.value = item ? String(item.id) : null
  if (item && manual && teacherContext.state?.ownerKey && typeof teacherContext.setOffering === 'function') {
    try { teacherContext.setOffering(Number(item.id)) } catch { /* context sync optional */ }
  }
  query.value = ''
  statusFilter.value = ''
  createOpen.value = false
  classDialogOpen.value = false
  resetTarget.value = null
  credentialStudent.value = null
  if (item) return loadRoster(item.id)
  rosterRequest.invalidate()
  roster.value = []
  rosterLoading.value = false
}
function firstQueryText(value) {
  if (Array.isArray(value)) return value[0]
  return value
}
function positiveOfferingId(value) {
  if (value == null || value === '') return null
  const text = String(value).trim()
  if (!/^[1-9]\d*$/.test(text)) return null
  const num = Number(text)
  return Number.isSafeInteger(num) && num > 0 ? num : null
}
function openSearchTarget() {
  const offeringId = firstQueryText(route.query.offering_id)
  const studentId = firstQueryText(route.query.student_id)
  if (offeringId === undefined && studentId === undefined) return false
  // Resolve only against the teacher's loaded offerings. Never fall back to the
  // first roster for a stale link, or fetch a class directly by the URL ID.
  const index = classes.value.findIndex(item => String(item.id) === String(offeringId))
  if (studentId !== undefined) {
    if (index < 0 || typeof studentId !== 'string' || !/^[1-9]\d*$/.test(studentId)) {
      selectClass(null, null, { manual: false })
      return true
    }
    classPage.value = Math.floor(index / pageSize) + 1
    selectClass(classes.value[index], studentId, { manual: false, keepQuery: true })
    return true
  }
  // 仅带 offering_id 的上下文跳转（例如从工作台或教学班跳转）
  if (index < 0) {
    selectClass(null, null, { manual: false })
    return true
  }
  classPage.value = Math.floor(index / pageSize) + 1
  if (teacherContext.state?.ownerKey && typeof teacherContext.setOffering === 'function') {
    try { teacherContext.setOffering(Number(classes.value[index].id)) } catch { /* optional */ }
  }
  selectClass(classes.value[index], null, { manual: false, keepQuery: true, inherited: true })
  return true
}
function pickDefaultClass() {
  if (!classes.value.length) return { item: null, index: -1, inherited: false }
  const contextOfferingId = positiveOfferingId(
    teacherContext.state?.offeringId ?? teacherContext.currentOffering?.value?.id,
  )
  if (contextOfferingId != null) {
    const idx = classes.value.findIndex(item => Number(item.id) === contextOfferingId)
    if (idx >= 0) return { item: classes.value[idx], index: idx, inherited: true }
  }
  // 无工作台上下文时，优先当前可写/进行中学期的教学班，避免默认落到下学期 0 人计划班。
  const preferredActiveIdx = classes.value.findIndex(
    item => item.status === 'active' && !item.read_only && item.term_status !== 'planned',
  )
  if (preferredActiveIdx >= 0) {
    return { item: classes.value[preferredActiveIdx], index: preferredActiveIdx, inherited: false }
  }
  const activeTermIdx = classes.value.findIndex(item => item.term_status === 'active')
  if (activeTermIdx >= 0) {
    return { item: classes.value[activeTermIdx], index: activeTermIdx, inherited: false }
  }
  return { item: classes.value[0], index: 0, inherited: false }
}
async function load() {
  classesFailed.value = false
  loading.value = true
  try {
    const first = await offeringsAPI.list({ page: 1, page_size: 100 })
    const items = [...(first.data.items || [])]
    const total = first.data.total ?? items.length
    for (let page = 2; items.length < total; page++) {
      const next = await offeringsAPI.list({ page, page_size: 100 })
      const batch = next.data.items || []
      if (!batch.length) break
      items.push(...batch)
    }
    classes.value = items
    if (openSearchTarget()) return
    if (!selectedClassId.value && classes.value.length) {
      const picked = pickDefaultClass()
      if (picked.item) {
        classPage.value = Math.floor(picked.index / pageSize) + 1
        selectedClassId.value = String(picked.item.id)
        contextInherited.value = picked.inherited
      }
    }
    if (selectedClassId.value) loadRoster(selectedClassId.value)
  } catch {
    classes.value = []
    roster.value = []
    classesFailed.value = true
  } finally {
    loading.value = false
  }
}
async function changeClassPage(nextPage) {
  classPage.value = nextPage
  if (visibleClasses.value.length) await selectClass(visibleClasses.value[0])
}
function searchStudents() { clearTarget(); studentPage.value = 1 }
function clearSearch() { query.value = ''; studentPage.value = 1 }

async function loadAdministrativeClasses() {
  if (administrativeClasses.value.length || classesLoading.value) return
  classesLoading.value = true
  classesError.value = ''
  try {
    administrativeClasses.value = await fetchDirectory(administrativeAPI.listClasses, { status: 'active' })
  } catch (e) {
    classesError.value = e.response?.data?.detail?.message || '行政班列表加载失败，请重试'
  } finally { classesLoading.value = false }
}
async function loadMajors() {
  if (majors.value.length || majorsLoading.value) return
  majorsLoading.value = true
  majorsError.value = ''
  try { majors.value = await fetchDirectory(administrativeAPI.listMajors, { status: 'active' }) }
  catch (e) { majorsError.value = e.response?.data?.detail?.message || '专业列表加载失败，请重试' }
  finally { majorsLoading.value = false }
}
function openClassDialog() {
  classForm.value = { major_id: '', entry_year: '', code: '', name: '', reason: '' }
  classDialogError.value = ''
  classDialogOpen.value = true
  loadMajors()
}
async function createAdministrativeClass() {
  if (classDialogBusy.value || !classDialogReady.value) return
  const form = classForm.value
  classDialogBusy.value = true; classDialogError.value = ''
  try {
    const { data } = await administrativeAPI.createClass({
      code: form.code.trim(), name: form.name.trim(), entry_year: Number(form.entry_year), major_id: Number(form.major_id),
      reason: form.reason.trim(),
    })
    administrativeClasses.value = [data, ...administrativeClasses.value]
    createForm.value.administrative_class_id = data.id
    classDialogOpen.value = false
    app.showToast(`行政班已创建并选中：${administrativeClassLabel(data)}`)
  } catch (e) {
    classDialogError.value = e.response?.data?.detail?.message || '创建行政班失败，请检查编码后重试'
  } finally { classDialogBusy.value = false }
}
async function openCreate() {
  if (!writable.value) return
  createForm.value = { student_no: '', real_name: '', department: '', administrative_class_id: '', reason: '' }
  createTouched.value = { student_no: false, real_name: false, administrative_class_id: false, reason: false }
  createSubmitAttempted.value = false
  createError.value = ''
  createOpen.value = true
  await loadAdministrativeClasses()
}
async function submitCreate() {
  createSubmitAttempted.value = true
  if (createBusy.value || !writable.value || !selectedClass.value || !canCreateStudent.value) return
  const form = createForm.value
  createBusy.value = true
  createError.value = ''
  try {
    const payload = {
      student_no: form.student_no.trim(),
      real_name: form.real_name.trim(),
      role: 'student',
      administrative_class_id: Number(form.administrative_class_id),
      offering_id: Number(selectedClass.value.id),
      reason: form.reason.trim(),
    }
    if (form.department.trim()) payload.department = form.department.trim()
    const { data } = await usersAPI.create(payload)
    createOpen.value = false
    classDialogOpen.value = false
    await loadRoster(selectedClass.value.id)
    credentialStudent.value = data
    app.showToast('学生已创建并加入行政班与本班，可下载临时凭据')
  } catch (e) {
    createError.value = e.response?.data?.detail?.message || '创建学生失败，请检查学号后重试'
  } finally {
    createBusy.value = false
  }
}

function openReset(student) {
  if (!writable.value || student.status !== 'active') return
  resetTarget.value = student
  resetForm.value = { current_password: '', reason: '' }
  resetAcknowledged.value = false
  resetError.value = ''
}
function closeReset() {
  if (resetBusy.value) return
  resetTarget.value = null
  resetForm.value = { current_password: '', reason: '' }
  resetAcknowledged.value = false
  resetError.value = ''
}
async function submitReset() {
  if (resetBusy.value || !writable.value || !resetTarget.value) return
  const form = resetForm.value
  if (!form.current_password || !form.reason.trim()) {
    resetError.value = '请填写当前密码和重置原因'
    return
  }
  if (!resetAcknowledged.value) return
  resetBusy.value = true
  resetError.value = ''
  const target = resetTarget.value
  try {
    await usersAPI.resetPassword(target.id, { current_password: form.current_password, reason: form.reason.trim() })
    resetTarget.value = null
    resetAcknowledged.value = false
    resetForm.value = { current_password: '', reason: '' }
    app.showToast('学生密码已重置，可在「下载凭据」中导出临时凭据')
  } catch (e) {
    resetError.value = e.response?.data?.detail?.message || '重置密码失败，请核对当前密码后重试'
  } finally {
    // 敏感值仅在内存短暂存在：无论成功失败都立即清除。
    resetForm.value.current_password = ''
    resetBusy.value = false
  }
}

function openCredentials(student) {
  credentialStudent.value = student
}

watch(() => [route.query.offering_id, route.query.student_id], () => {
  if (loading.value || classesFailed.value) return
  if (!openSearchTarget()) {
    targetStudentId.value = null
    targetUnavailable.value = false
  }
})
watch(() => teacherContext.state?.offeringId, (nextOfferingId) => {
  if (loading.value || classesFailed.value || userManuallySelected.value) return
  if (route.query.offering_id !== undefined || route.query.student_id !== undefined) return
  const targetId = positiveOfferingId(nextOfferingId)
  if (targetId == null || String(targetId) === String(selectedClassId.value)) return
  const index = classes.value.findIndex(item => Number(item.id) === targetId)
  if (index < 0) return
  classPage.value = Math.floor(index / pageSize) + 1
  selectClass(classes.value[index], null, { manual: false, keepQuery: true, inherited: true })
})
onMounted(load)
onBeforeUnmount(() => rosterRequest.invalidate())
</script>

<template>
  <AppLayout content-mode="list">
    <section class="roster-page ta-page">
      <header class="ta-page-head">
        <div>
          <h1 class="ta-page-title">班级与学员</h1>
          <p v-if="selectedClass" class="ta-page-sub" data-testid="roster-class-context">
            <span>{{ selectedClass.course_title }}</span><span class="ta-sep">/</span>
            <span>{{ selectedClass.class_name || selectedClass.name }}</span>
            <template v-if="selectedClass.code"><span class="ta-sep">·</span><span class="ta-mono">{{ selectedClass.code }}</span></template>
            <template v-if="selectedClass.term_name"><span class="ta-sep">/</span><span>{{ selectedClass.term_name }}</span></template>
            <span v-if="contextInherited" class="ta-badge is-green roster-context-badge">当前工作台班级</span>
          </p>
          <p v-else class="ta-page-sub">按课程教学班查看授课名单，补录学生、重置密码并下载有效临时凭据。</p>
        </div>
        <div v-if="selectedClass" class="ta-page-actions roster-head-actions">
          <RouterLink class="ta-btn ta-btn-ghost" :to="`/teacher/offerings/${selectedClass.id}`">管理课程名单</RouterLink>
          <button type="button" class="ta-btn ta-btn-primary" :disabled="!writable" @click="openCreate"><AppIcon name="plus" :size="15" />补录学生</button>
        </div>
      </header>

      <div class="roster-layout">
        <aside class="roster-classes" aria-label="我的教学班">
          <div class="roster-classes-head">
            <h2>我的教学班</h2>
            <span v-if="!loading && !classesFailed" class="ta-muted">{{ classes.length }} 个</span>
          </div>
          <div v-if="loading" class="loading-text" role="status">正在加载教学班…</div>
          <div v-else-if="classesFailed" role="alert" class="roster-empty">
            <p>课程教学班加载失败。</p>
            <button type="button" class="ta-btn ta-btn-ghost ta-btn-sm" @click="load">重新加载教学班</button>
          </div>
          <div v-else-if="classes.length === 0" class="roster-empty">
            <h3>暂无课程教学班</h3>
            <p>请联系管理员在「授课安排」中分配课程、学期和独立教学班。</p>
          </div>
          <div v-else class="class-list">
            <button
              v-for="item in visibleClasses"
              :key="item.id"
              type="button"
              class="class-row"
              :class="{ active: selectedClassId === String(item.id), 'is-readonly': item.read_only }"
              :aria-current="selectedClassId === String(item.id) ? 'true' : undefined"
              @click="selectClass(item)"
            >
              <span class="class-title">{{ classTitle(item) }}</span>
              <span class="class-meta">{{ classSubtitle(item) }}</span>
            </button>
          </div>
          <TeacherPagination v-if="classes.length > pageSize" :current-page="classPage" :page-count="classPageCount" :total="classes.length" :page-size="pageSize" aria-label="课程教学班列表分页" @change="changeClassPage" />
        </aside>

        <section class="roster-main" aria-label="授课名单">
          <div v-if="selectedClass" class="roster-main-head">
            <div>
              <h2>学生名单</h2>
              <p class="roster-summary">共 {{ selectedClass?.student_count ?? activeStudents }} 名在册学员<span v-if="query || statusFilter"> · 筛选结果 {{ filteredStudents.length }}</span></p>
            </div>
          </div>
          <div class="roster-toolbar">
            <label class="roster-filter">
              <span class="sr-only">名单状态</span>
              <select v-model="statusFilter" class="ta-select" aria-label="名单状态筛选" @change="searchStudents">
                <option value="">全部在册学员</option>
                <option value="active">在班</option>
                <option value="removed">已移出</option>
                <option value="transferred">已转出</option>
              </select>
            </label>
            <label class="roster-search">
              <AppIcon name="search" :size="16" />
              <input v-model="query" type="search" placeholder="搜索姓名、学号或账号" aria-label="搜索学员" @input="searchStudents" @keyup.enter="searchStudents" />
              <button v-if="query" type="button" class="roster-clear" aria-label="清空搜索" @click="clearSearch"><AppIcon name="close" :size="13" /></button>
            </label>
            <RouterLink v-if="selectedClass" class="ta-link roster-accounts-link" :to="{ path: '/teacher/accounts', query: { tab: 'import', offering_id: selectedClass.id } }">批量导入名单</RouterLink>
          </div>
          <p v-if="selectedClass && !writable" class="roster-readonly" role="status">
            <AppIcon name="lock" :size="14" />
            当前教学班只读或未处于教学中，不能新建学生或重置密码；既有名单与凭据仍可查看。
          </p>
          <p v-if="targetStudentId" class="roster-readonly" role="status">
            当前只显示全局搜索命中的学员。
            <button type="button" class="ta-link" @click="clearTarget">显示全班</button>
          </p>
          <div v-if="loading || rosterLoading" class="loading-text" role="status">正在加载授课名单…</div>
          <div v-else-if="targetUnavailable" role="alert" class="roster-empty">未找到对应的教学班，请重新搜索或手动选班。</div>
          <div v-else-if="classesFailed" role="alert" class="roster-empty">教学班列表加载失败，请先重新加载教学班。</div>
          <div v-else-if="!selectedClass" class="roster-empty">请先选择课程教学班。</div>
          <div v-else-if="rosterFailed" role="alert" class="roster-empty">
            <p>授课名单加载失败。</p>
            <button type="button" class="ta-btn ta-btn-ghost ta-btn-sm" @click="loadRoster(selectedClass.id)">重新加载名单</button>
          </div>
          <div v-else-if="targetStudentId && !filteredStudents.length" role="alert" class="roster-empty">在本班未找到该学员，请重新搜索或显示全班。</div>
          <div v-else-if="filteredStudents.length === 0" class="roster-empty">
            <h3>{{ roster.length ? '没有匹配学员' : '暂无学员' }}</h3>
            <p>{{ roster.length ? '调整搜索条件后重试。' : '可点击「补录学生」加入单个学生，或到「管理课程名单」按行政班批量加入。' }}</p>
          </div>
          <div v-else class="ta-table-wrap roster-table-wrap">
            <table class="ta-table roster-table">
              <thead><tr><th scope="col">姓名</th><th scope="col">学号</th><th scope="col">状态</th><th scope="col" class="is-actions">操作</th></tr></thead>
              <tbody>
                <tr v-for="student in visibleStudents" :key="student.id">
                  <td><span class="roster-name"><span class="roster-avatar" aria-hidden="true">{{ (student.real_name || '?').slice(0, 1) }}</span><strong>{{ student.real_name }}</strong></span></td>
                  <td class="ta-mono">{{ student.student_no || '—' }}</td>
                  <td><span class="ta-badge" :class="student.status === 'active' ? 'is-green' : ''">{{ studentStatusLabel(student.status) }}</span></td>
                  <td class="is-actions">
                    <div class="roster-actions">
                      <button type="button" class="ta-link" :disabled="!writable || student.status !== 'active'" @click="openReset(student)">重置密码</button>
                      <button type="button" class="ta-link" @click="openCredentials(student)">下载凭据</button>
                    </div>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <TeacherPagination v-if="!loading && !rosterLoading && !rosterFailed && filteredStudents.length > pageSize" :current-page="studentPage" :page-count="studentPageCount" :total="filteredStudents.length" :page-size="pageSize" aria-label="授课名单分页" @change="studentPage = $event" />
        </section>
      </div>
    </section>

    <TeacherDialog :model-value="createOpen" :title="createTitle" size="form" :busy="createBusy" :close-on-backdrop="!createBusy" @update:model-value="value => { if (!value && !createBusy) createOpen = false }">
      <div class="roster-dialog--create">
        <p v-if="selectedClass" class="roster-dialog-lead">{{ classTitle(selectedClass) }} · 学生账号立即生效，首次登录须修改密码。带 <span class="req-mark" aria-hidden="true">*</span> 为必填项。</p>
        <form id="roster-create-form" class="roster-form" novalidate @submit.prevent="submitCreate">
          <div class="roster-field">
            <label><span>学号 <span class="req-mark" aria-hidden="true">*</span></span><input v-model="createForm.student_no" required maxlength="40" placeholder="学生登录账号，须全校唯一" :aria-invalid="showCreateFieldError('student_no') ? 'true' : undefined" :class="{ 'is-invalid': Boolean(showCreateFieldError('student_no')) }" :disabled="createBusy" @blur="touchCreateField('student_no')" /></label>
            <p v-if="showCreateFieldError('student_no')" role="alert" class="ta-error" data-testid="create-error-student_no">{{ showCreateFieldError('student_no') }}</p>
          </div>
          <div class="roster-field">
            <label><span>姓名 <span class="req-mark" aria-hidden="true">*</span></span><input v-model="createForm.real_name" required maxlength="80" :aria-invalid="showCreateFieldError('real_name') ? 'true' : undefined" :class="{ 'is-invalid': Boolean(showCreateFieldError('real_name')) }" :disabled="createBusy" @blur="touchCreateField('real_name')" /></label>
            <p v-if="showCreateFieldError('real_name')" role="alert" class="ta-error" data-testid="create-error-real_name">{{ showCreateFieldError('real_name') }}</p>
          </div>
          <div class="roster-field">
            <label><span>院系（可选）</span><input v-model="createForm.department" maxlength="120" :disabled="createBusy" /></label>
          </div>
          <div class="roster-field">
            <div class="roster-class-field">
              <label><span>行政班 <span class="req-mark" aria-hidden="true">*</span></span><DsSelect v-model="createForm.administrative_class_id" required :host-class="{ 'is-invalid': Boolean(showCreateFieldError('administrative_class_id')) }" :aria-invalid="showCreateFieldError('administrative_class_id') ? 'true' : undefined" :disabled="createBusy || classesLoading || !!classesError" @change="touchCreateField('administrative_class_id')" @focusout="touchCreateField('administrative_class_id')"><option value="">{{ classesLoading ? '正在加载行政班…' : '请选择行政班' }}</option><option v-for="c in administrativeClasses" :key="c.id" :value="c.id">{{ administrativeClassLabel(c) }}</option></DsSelect></label>
              <button type="button" class="ta-btn ta-btn-ghost" :disabled="createBusy || classesLoading || !!classesError" @click="openClassDialog">新建行政班</button>
            </div>
            <p v-if="showCreateFieldError('administrative_class_id')" role="alert" class="ta-error" data-testid="create-error-administrative_class_id">{{ showCreateFieldError('administrative_class_id') }}</p>
            <p v-if="classesError" role="alert" class="ta-error">{{ classesError }} <button type="button" class="ta-link" @click="loadAdministrativeClasses">重试加载行政班</button></p>
          </div>
          <div class="roster-field">
            <label><span>操作原因 <span class="req-mark" aria-hidden="true">*</span></span><input v-model="createForm.reason" required maxlength="500" placeholder="如：本学期补录学生" :aria-invalid="showCreateFieldError('reason') ? 'true' : undefined" :class="{ 'is-invalid': Boolean(showCreateFieldError('reason')) }" :disabled="createBusy" @blur="touchCreateField('reason')" /></label>
            <p v-if="showCreateFieldError('reason')" role="alert" class="ta-error" data-testid="create-error-reason">{{ showCreateFieldError('reason') }}</p>
          </div>
          <p v-if="createSubmitDisabledReason && !createBusy" class="roster-required-hint" data-testid="create-missing-hint" role="status">{{ createSubmitDisabledReason }}</p>
          <p v-if="createError" role="alert" class="ta-error">{{ createError }}</p>
        </form>
      </div>
      <template #footer>
        <button type="button" class="ta-btn ta-btn-ghost" :disabled="createBusy" @click="createOpen = false">取消</button>
        <button type="submit" form="roster-create-form" class="ta-btn ta-btn-primary" :title="createSubmitDisabledReason || undefined" :disabled="createBusy || !writable || !canCreateStudent">{{ createBusy ? '正在创建…' : '创建并加入本班' }}</button>
      </template>
    </TeacherDialog>

    <TeacherDialog :model-value="classDialogOpen" :title="classTitleText" size="form" :busy="classDialogBusy" :close-on-backdrop="!classDialogBusy" @update:model-value="value => { if (!value && !classDialogBusy) classDialogOpen = false }">
      <div class="roster-dialog--class">
        <p class="roster-dialog-lead">行政班跨学期延续；专业须已建档并启用，编码全校唯一。带 <span class="req-mark" aria-hidden="true">*</span> 为必填项。</p>
        <form id="roster-class-form" class="roster-form" @submit.prevent="createAdministrativeClass">
          <label><span>专业 <span class="req-mark" aria-hidden="true">*</span></span><DsSelect v-model="classForm.major_id" required :disabled="classDialogBusy || majorsLoading || !!majorsError"><option value="">{{ majorsLoading ? '正在加载专业…' : '请选择专业' }}</option><option v-for="m in majors" :key="m.id" :value="m.id">{{ m.name }}</option></DsSelect></label>
          <p v-if="majorsError" role="alert" class="ta-error">{{ majorsError }} <button type="button" class="ta-link" @click="loadMajors">重试加载专业</button></p>
          <div class="roster-class-grid">
            <label><span>入学年份 <span class="req-mark" aria-hidden="true">*</span></span><input v-model.number="classForm.entry_year" type="number" min="1900" max="9999" required placeholder="如 2026" :disabled="classDialogBusy" /></label>
            <label><span>行政班编码 <span class="req-mark" aria-hidden="true">*</span></span><input v-model="classForm.code" required maxlength="80" placeholder="如 24621601" :disabled="classDialogBusy" /></label>
          </div>
          <label><span>行政班名称 <span class="req-mark" aria-hidden="true">*</span></span><input v-model="classForm.name" required maxlength="160" placeholder="如 2026级1班" :disabled="classDialogBusy" /></label>
          <label><span>原因 <span class="req-mark" aria-hidden="true">*</span></span><input v-model="classForm.reason" required maxlength="500" placeholder="如：新生分班" :disabled="classDialogBusy" /></label>
          <p v-if="classDialogError" role="alert" class="ta-error">{{ classDialogError }}</p>
        </form>
      </div>
      <template #footer>
        <button type="button" class="ta-btn ta-btn-ghost" :disabled="classDialogBusy" @click="classDialogOpen = false">取消</button>
        <button type="submit" form="roster-class-form" class="ta-btn ta-btn-primary" :disabled="classDialogBusy || !classDialogReady">{{ classDialogBusy ? '正在创建…' : '创建行政班' }}</button>
      </template>
    </TeacherDialog>

    <TeacherDialog :model-value="!!resetTarget" :title="resetTitle" size="confirm" :busy="resetBusy" :close-on-backdrop="!resetBusy" @update:model-value="value => { if (!value) closeReset() }">
      <template v-if="resetTarget">
        <div class="roster-confirm-id">
          <span class="roster-confirm-label">学员</span>
          <strong>{{ resetTarget.real_name }}</strong>
          <span class="ta-mono">{{ resetTarget.student_no || resetTarget.username }}</span>
        </div>
        <p class="roster-confirm-impact">生成独立临时密码，旧登录立即失效。请核对学员身份与影响范围。</p>
        <form id="roster-reset-form" class="roster-form roster-reset-form" @submit.prevent="submitReset">
          <label>重置原因<input v-model="resetForm.reason" required maxlength="500" placeholder="如：学生忘记密码" :disabled="resetBusy" /></label>
          <label>当前密码<input v-model="resetForm.current_password" type="password" autocomplete="current-password" required placeholder="复核本人身份" :disabled="resetBusy" /></label>
        </form>
        <label class="roster-ack"><input v-model="resetAcknowledged" type="checkbox" :disabled="resetBusy" /> 我已核对学员身份与重置影响，确认后旧密码立即失效</label>
        <p v-if="resetError" role="alert" class="ta-error">{{ resetError }}</p>
      </template>
      <template #footer>
        <button type="button" class="ta-btn ta-btn-ghost" data-cancel :disabled="resetBusy" @click="closeReset">取消</button>
        <button type="submit" form="roster-reset-form" class="ta-btn ta-btn-primary" :disabled="resetBusy || !writable || !resetReady">{{ resetBusy ? '正在重置…' : '确认重置' }}</button>
      </template>
    </TeacherDialog>

    <TeacherDialog :model-value="!!credentialStudent" title="学生临时凭据" size="form" @update:model-value="value => { if (!value) credentialStudent = null }">
      <template v-if="credentialStudent">
        <div class="roster-dialog--credential">
          <p class="roster-dialog-lead">{{ credentialStudent.real_name }} · {{ credentialStudent.student_no || credentialStudent.username }}</p>
          <CredentialExportPanel :user-id="credentialStudent.id" />
        </div>
      </template>
      <template #footer>
        <button type="button" class="ta-btn ta-btn-ghost" @click="credentialStudent = null">关闭</button>
      </template>
    </TeacherDialog>
  </AppLayout>
</template>

<style scoped>
.roster-page { display: flex; flex-direction: column; gap: 22px; }
.roster-layout { display: grid; grid-template-columns: minmax(240px, 300px) minmax(0, 1fr); gap: 0; border-top: 1px solid #cfd5cf; }
.roster-classes { min-width: 0; padding: 18px 20px 18px 0; border-right: 1px solid #e1e4df; }
.roster-classes-head { display: flex; align-items: baseline; justify-content: space-between; gap: 10px; margin-bottom: 10px; }
.roster-classes-head h2 { margin: 0; color: #222a29; font: 600 17px/1.4 Georgia, "Noto Serif SC", "SimSun", serif; }
.roster-classes-head .ta-muted { font-size: 12px; }
.class-list { display: grid; gap: 6px; }
.class-row { display: grid; gap: 4px; width: 100%; padding: 11px 12px 12px 14px; color: #222a29; text-align: left; border: 0; border-left: 3px solid transparent; border-radius: 4px; background: transparent; cursor: pointer; }
.class-row:hover { background: #f1f3ee; }
.class-row.active { border-left-color: #136548; background: #e1ebe3; color: #136548; }
.class-title { font-size: 14.5px; font-weight: 500; overflow-wrap: anywhere; }
.class-meta { color: #66706c; font-size: 12.5px; line-height: 1.45; }
.class-row.active .class-meta { color: #405b51; }
.class-row.is-readonly .class-meta { color: #9a5a16; }
.roster-main { min-width: 0; padding: 18px 0 0 28px; }
.roster-main-head { display: flex; align-items: flex-end; justify-content: space-between; gap: 16px; margin-bottom: 10px; }
.roster-main-head h2 { margin: 0; color: #222a29; font: 600 20px/1.35 Georgia, "Noto Serif SC", "SimSun", serif; }
.roster-summary { margin: 4px 0 0; color: #66706c; font-size: 13px; }
.roster-toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; margin-bottom: 14px; }
.roster-filter { width: 168px; }
.roster-filter .ta-select { min-height: 40px; }
.roster-search { display: flex; flex: 1; align-items: center; gap: 8px; min-width: 220px; height: 40px; margin-left: auto; padding: 0 10px; border: 1px solid #cfd5cf; border-radius: 4px; background: #fff; color: #66706c; }
.roster-search:focus-within { border-color: #136548; box-shadow: 0 0 0 3px rgb(19 101 72 / 10%); }
.roster-search input { flex: 1; min-width: 0; height: 36px; border: 0; outline: 0; background: transparent; color: #222a29; font: inherit; font-size: 14px; }
.roster-clear { display: inline-grid; place-items: center; width: 26px; height: 26px; padding: 0; border: 0; border-radius: 4px; background: transparent; color: #66706c; cursor: pointer; }
.roster-clear:hover { background: #f1f3ee; }
.roster-readonly { display: flex; align-items: flex-start; gap: 7px; margin: 0 0 12px; padding: 11px 13px; border-left: 3px solid #b67b25; background: #fff6df; color: #694817; font-size: 13px; line-height: 1.6; }
.roster-readonly svg { flex: none; margin-top: 2px; }
.roster-table-wrap { border-top: 1px solid #cfd5cf; }
.roster-table { width: 100%; min-width: 560px; border-collapse: collapse; }
.roster-table th { height: 42px; padding: 0 12px; background: #f6f6f2; color: #37433f; font-size: 13px; font-weight: 500; }
.roster-table th:first-child, .roster-table td:first-child { padding-left: 14px; }
.roster-table td { height: 56px; padding: 8px 12px; border-bottom: 1px solid #e1e4df; color: #222a29; font-size: 14px; }
.roster-table tbody tr:hover { background: #fafaf7; }
.roster-name { display: inline-flex; align-items: center; gap: 10px; }
.roster-name strong { font-weight: 500; }
.roster-avatar { display: grid; place-items: center; width: 28px; height: 28px; flex: none; border-radius: 50%; background: #eef0ec; color: #495a54; font-size: 12px; }
.roster-actions { display: flex; align-items: center; justify-content: flex-end; gap: 16px; white-space: nowrap; }
.roster-actions .ta-link { min-height: 32px; padding: 0; border: 0; background: transparent; font-size: 13.5px; cursor: pointer; }
.roster-actions .ta-link:disabled { color: #8a938f; cursor: not-allowed; text-decoration: none; }
.roster-accounts-link { flex: none; align-self: center; padding: 0; border: 0; background: transparent; font-size: 13px; white-space: nowrap; }
.roster-table .ta-badge { min-height: 22px; font-size: 12px; }
.roster-empty { display: grid; justify-items: center; gap: 8px; min-height: 220px; padding: 32px 18px; color: #66706c; text-align: center; }
.roster-empty h3 { margin: 0; color: #222a29; font-size: 16px; }
.roster-empty p { max-width: 460px; margin: 0; font-size: 13.5px; line-height: 1.7; }
.loading-text { padding: 26px 12px; color: #66706c; font-size: 13.5px; }
.roster-head-actions { display: flex; align-items: center; gap: 10px; }
.roster-dialog-lead { margin: 0 0 16px; color: #66706c; font-size: 13px; line-height: 1.65; }
.roster-form { display: grid; gap: 15px; }
.roster-field { display: grid; gap: 6px; min-width: 0; }
.roster-form label { display: grid; gap: 7px; color: #222a29; font-size: 13px; font-weight: 500; }
.roster-form input { width: 100%; min-width: 0; min-height: 40px; padding: 8px 11px; border: 1px solid #cfd5cf; border-radius: 4px; background: #fff; color: #222a29; font: inherit; font-size: 14px; font-weight: 400; }
.roster-form input:focus { border-color: #136548; outline: 0; box-shadow: 0 0 0 3px rgb(19 101 72 / 10%); }
.roster-form input.is-invalid,
.roster-form input[aria-invalid="true"] { border-color: #a23e33; }
.roster-form :deep(.ds-select.is-invalid .ds-select-trigger) { border-color: #a23e33; }
.req-mark { color: #a23e33; font-weight: 600; }
.roster-required-hint { margin: 0; padding: 9px 12px; border-left: 3px solid #b67b25; background: #fff6df; color: #694817; font-size: 12.5px; line-height: 1.55; }
.roster-context-badge { margin-left: 4px; }
.roster-form .ta-error { margin: 0; font-size: 12.5px; }
.roster-class-field { display: flex; align-items: flex-end; gap: 8px; }
.roster-class-field label { flex: 1; min-width: 0; }
.roster-class-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
.roster-reset-form { margin-top: 16px; }
.roster-confirm-id { display: flex; align-items: center; gap: 10px; padding: 12px 14px; border: 1px solid #e1e4df; background: #f7f7f3; }
.roster-confirm-label { color: #66706c; font-size: 12px; }
.roster-confirm-id strong { color: #222a29; font-size: 15px; }
.roster-confirm-impact { margin: 14px 0 0; color: #37433f; font-size: 13.5px; line-height: 1.7; }
.roster-ack { display: inline-flex; align-items: flex-start; gap: 8px; margin-top: 14px; color: #37433f; font-size: 13px; line-height: 1.5; cursor: pointer; }
.roster-ack input { flex: none; width: 16px; height: 16px; margin: 2px 0 0; accent-color: #136548; }
.roster-dialog--credential :deep(.account-panel) { border: 0; padding: 0; }
@media (max-width: 900px) {
  .roster-layout { grid-template-columns: 1fr; }
  .roster-classes { padding-right: 0; border-right: 0; border-bottom: 1px solid #e1e4df; }
  .roster-main { padding-left: 0; }
  .roster-head-actions { width: 100%; flex-wrap: wrap; }
}
@media (max-width: 720px) {
  .roster-toolbar { align-items: stretch; flex-direction: column; }
  .roster-filter { width: 100%; }
  .roster-search { margin-left: 0; }
  .roster-class-grid { grid-template-columns: 1fr; }
  .roster-class-field { align-items: stretch; flex-direction: column; }
  .roster-head-actions .ta-btn { flex: 1; min-height: 44px; }
}
</style>
