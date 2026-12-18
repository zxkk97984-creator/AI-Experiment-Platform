<script setup>
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { formatDateTime, fromDateTimeLocal, parseApiDateTime, toDateTimeLocal } from '../../utils/format.js'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import LabAssessmentPanel from '../../components/labs/LabAssessmentPanel.vue'
import StageClassProgressPanel from '../../components/labs/StageClassProgressPanel.vue'
import GradebookBindingField from '../../components/gradebook/GradebookBindingField.vue'
import PagedCandidateDialog from '../../components/common/PagedCandidateDialog.vue'
import OfferingMemberDialogs from '../../components/teacher/offering/OfferingMemberDialogs.vue'
import { useAuthStore } from '../../stores/auth.js'
import { offeringsAPI } from '../../api/offerings.js'
import client from '../../api/client.js'
import { vDialogFocus } from '../../directives/dialogFocus.js'
import { administrativeAPI } from '../../api/administrative.js'
import { createLatestRequestGuard } from '../../utils/latestRequest.js'

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()
const loading = ref(true), busy = ref(false), error = ref(''), notice = ref('')
const selected = ref(null), offeringOptions = ref([])
const members = ref([]), membersReady = ref(false), memberQuery = ref('')
const templates = ref({ tasks: [], experiments: [] })
const historyReview = ref({ items: [], tasks: [], total: 0 }), historyPage = ref(1)
const activeSection = ref('roster')
const choices = ref({}), chosenStudents = ref([]), chosenClasses = ref([]), picker = ref(null)
const memberIds = ref([]), rosterPreview = ref(null), transferTarget = ref('')
const assignmentTeacher = ref(''), ownerId = ref(''), reason = ref('')
const removal = ref(null), removalReason = ref('')
const transferDialog = ref(null)
const rosterAcknowledged = ref(false), memberDetail = ref(null), memberStatusFilter = ref('')
const rosterAddRef = ref(null), copyTaskRef = ref(null)
const taskKey = ref(''), experimentKey = ref(''), opensAt = ref(''), deadline = ref(''), assessmentId = ref('')
const assessmentEditor = ref('')
const experimentBinding = ref({ enabled: true, category_key: 'labs' })
const delivery = ref(null)
const deliveryLoading = ref(false), deliveryError = ref(false)
const bindingReady = ref(false), bindingSaving = ref(false)
const deliveryGuard = createLatestRequestGuard()
const selectionGuard = createLatestRequestGuard(), rosterGuard = createLatestRequestGuard()

const prefix = computed(() => `/${auth.role}`)
const rosterWritable = computed(() => selected.value?.status === 'active' && !selected.value?.read_only)
const releaseLocked = computed(() => !rosterWritable.value || busy.value || !experimentKey.value
  || deliveryLoading.value || deliveryError.value || !bindingReady.value || bindingSaving.value)
const canRelease = computed(() => !releaseLocked.value
  && (!experimentBinding.value.enabled || !!experimentBinding.value.category_key))
const otherClasses = computed(() => offeringOptions.value.filter(row => selected.value && row.id !== selected.value.id && row.course_id === selected.value.course_id && row.academic_term_id === selected.value.academic_term_id && row.status === 'active' && !row.read_only))
const filteredMembers = computed(() => {
  const query = memberQuery.value.trim().toLowerCase()
  return members.value.filter(member => {
    if (memberStatusFilter.value && member.status !== memberStatusFilter.value) return false
    if (!query) return true
    return [member.student_no, member.real_name, member.username].some(value => String(value || '').toLowerCase().includes(query))
  })
})
const activeMemberCount = computed(() => members.value.filter(member => member.status === 'active').length)
const releaseTemplate = computed(() => templates.value.experiments.find(entry => `${entry.kind}:${entry.id}` === experimentKey.value))
const sharedDeadline = computed(() => releaseTemplate.value?.due_at)
const assessmentOptions = computed(() => releaseTemplate.value?.assessments || [])
const selectedExperiment = computed(() => templates.value.experiments.find(entry => `${entry.kind}:${entry.id}` === assessmentEditor.value))
const saveSharedTemplate = async () => true

function statusLabel(status) {
  return status === 'active' ? '教学中' : status === 'archived' ? '已归档' : '待确认'
}
function statusClass(status) {
  return status === 'active' ? 'badge-success' : status === 'archived' ? 'badge-neutral' : 'badge-warning'
}
function readonlyText(row) {
  if (!row) return ''
  if (['closed', 'archived', 'ended'].includes(String(row.term_status || '').toLowerCase())) return '学期已关闭 · 只读'
  return row.read_only ? '只读' : ''
}
function memberStatusLabel(status) {
  return status === 'active' ? '在班' : status === 'removed' ? '已移出' : '已转出'
}
function errorMessage(errorValue) {
  return errorValue.response?.data?.detail?.message || errorValue.message || '操作失败，请重试'
}
async function run(action) {
  busy.value = true; error.value = ''; notice.value = ''
  try { await action() } catch (errorValue) { error.value = errorMessage(errorValue) }
  finally { busy.value = false }
}
async function load() {
  const ticket = selectionGuard.begin()
  rosterGuard.invalidate()
  loading.value = true; busy.value = true; error.value = ''; notice.value = ''
  selected.value = null; activeSection.value = 'roster'; memberQuery.value = ''
  removal.value = null; picker.value = null; chosenClasses.value = []; chosenStudents.value = []
  removalReason.value = ''
  transferDialog.value = null
  rosterAcknowledged.value = false; memberDetail.value = null; memberStatusFilter.value = ''
  rosterPreview.value = null; memberIds.value = []; membersReady.value = false; transferTarget.value = ''
  reason.value = ''; ownerId.value = ''; taskKey.value = ''; experimentKey.value = ''; assessmentEditor.value = ''
  members.value = []; templates.value = { tasks: [], experiments: [] }; historyReview.value = { items: [], tasks: [], total: 0 }
  try {
    const id = Number(route.params.id)
    const [{ data }, options] = await Promise.all([
      offeringsAPI.get(id),
      auth.isStudent ? Promise.resolve(null) : offeringsAPI.options(),
    ])
    if (!selectionGuard.isLatest(ticket)) return
    selected.value = data
    if (options) offeringOptions.value = options.data.items || []
    assignmentTeacher.value = data.teacher_id || ''
    choices.value.assigned = data.teacher_id ? { id: data.teacher_id, real_name: data.teacher_name || `教师 #${data.teacher_id}` } : null
    choices.value.owner = null
    const result = await offeringsAPI.students(id)
    if (!selectionGuard.isLatest(ticket)) return
    members.value = result.data.items; membersReady.value = true
    historyPage.value = 1
    if (auth.isAdmin) await loadHistory()
    if (!auth.isStudent) templates.value = (await offeringsAPI.templates(data.course_id)).data
  } catch (errorValue) {
    if (selectionGuard.isLatest(ticket)) error.value = errorMessage(errorValue)
  } finally {
    if (selectionGuard.isLatest(ticket)) { loading.value = false; busy.value = false }
  }
}
async function loadHistory(page = historyPage.value) {
  const response = await offeringsAPI.reviewHistory(selected.value.id, { page, page_size: 20 })
  historyReview.value = response.data
  historyPage.value = page
}
async function changeHistoryPage(offset) {
  await run(() => loadHistory(historyPage.value + offset))
}
async function confirmHistory(item, kind = 'record') {
  await run(async () => {
    const payload = { reason: reason.value }
    if (kind === 'record') {
      if (item.source_offering_id) await offeringsAPI.transferRecord(selected.value.id, item.id, { ...payload, source_offering_id: item.source_offering_id })
      else await offeringsAPI.confirmRecord(selected.value.id, item.id, payload)
    } else await offeringsAPI.confirmTask(selected.value.id, item.kind, item.id, payload)
    await loadHistory(); notice.value = '历史归属已确认，原提交和评分版本保留；已发布成绩档案保持原版本'
  })
}
const teacherLabel = row => `${row.real_name}${row.username ? ` · ${row.username}` : ''}`
const studentLabel = row => `${row.student_no || row.username || row.id} · ${row.real_name}`
function choiceText(field, fallback = '请选择') {
  const row = choices.value[field]
  return row ? teacherLabel(row) : fallback
}
function openPicker(field) {
  if (busy.value || (field === 'students' && !membersReady.value)) return
  const teacher = { title: '选择教师', label: teacherLabel, searchPlaceholder: '输入完整姓名或账号精确搜索',
    fetchPage: params => client.get('/users', { params: { ...params, role: 'teacher', status_filter: 'active' } }) }
  const definitions = {
    assigned: teacher,
    owner: teacher,
    administrative: { title: '从行政班选择学生', multiple: true, label: row => `${row.major?.name || ''} · ${row.entry_year}级 · ${row.name} · ${row.code}`, fetchPage: params => administrativeAPI.listClasses({ ...params, status: 'active' }) },
    students: { title: '选择补充学生', label: studentLabel, multiple: true, searchPlaceholder: '搜索姓名、学号或账号', fetchPage: params => client.get('/users/students', { params: { ...params, scope: 'directory' } }), disabledReason: row => members.value.some(member => Number(member.id) === Number(row.id) && member.status === 'active') ? '已在本班' : '' },
  }
  picker.value = { ...definitions[field], field, selected: field === 'administrative' ? chosenClasses.value : field === 'students' ? chosenStudents.value : choices.value[field] ? [choices.value[field]] : [] }
}
function confirmPicker(items) {
  const field = picker.value.field
  if (field === 'administrative') {
    chosenClasses.value = items
    rosterPreview.value = null
    rosterAcknowledged.value = false
  } else if (field === 'students') {
    rosterPreview.value = null
    rosterAcknowledged.value = false
    chosenStudents.value = items
    memberIds.value = items.map(row => Number(row.id))
  } else {
    choices.value[field] = items[0]
    const id = items[0]?.id || ''
    if (field === 'assigned') assignmentTeacher.value = id
    if (field === 'owner') ownerId.value = id
  }
  picker.value = null
}
async function update(status) {
  await run(async () => {
    const payload = { reason: reason.value, ...(status ? { status } : { teacher_id: Number(assignmentTeacher.value) }) }
    await offeringsAPI.update(selected.value.id, payload)
    selected.value = (await offeringsAPI.get(selected.value.id)).data
    notice.value = '授课安排已更新'
  })
}
async function changeOwner() {
  await run(async () => { await offeringsAPI.owner(selected.value.course_id, { teacher_id: Number(ownerId.value), reason: reason.value }); notice.value = '共享课程负责人已设置' })
}
async function previewMembers() {
  if (busy.value || !membersReady.value || !rosterWritable.value) return
  const id = selected.value.id
  const ticket = rosterGuard.begin()
  rosterPreview.value = null
  rosterAcknowledged.value = false
  await run(async () => {
    const { data } = await offeringsAPI.previewStudents(id, {
      administrative_class_ids: chosenClasses.value.map(row => Number(row.id)),
      student_ids: memberIds.value.map(Number),
    })
    if (rosterGuard.isLatest(ticket) && selected.value?.id === id) rosterPreview.value = data
  })
}
async function addMembers() {
  if (busy.value || !rosterWritable.value || !rosterPreview.value || rosterPreview.value.summary.conflicts || !reason.value.trim()) return
  if (auth.isTeacher && !rosterAcknowledged.value) return
  await run(async () => {
    await offeringsAPI.addStudents(selected.value.id, { preview_id: rosterPreview.value.preview_id, reason: reason.value.trim() })
    rosterPreview.value = null
    rosterAcknowledged.value = false
    members.value = (await offeringsAPI.students(selected.value.id)).data.items
    memberIds.value = []; chosenStudents.value = []; chosenClasses.value = []
    notice.value = '课程名单已加入；后续行政班变更不会自动调整本课程名单'
  })
}
function askRemove(student) {
  if (busy.value || !rosterWritable.value) return
  removal.value = student
  removalReason.value = ''
  error.value = ''
}
async function removeMember(reasonOverride) {
  const text = (typeof reasonOverride === 'string' ? reasonOverride : removalReason.value).trim()
  if (busy.value || !rosterWritable.value || !removal.value || !text) return
  const id = selected.value.id
  await run(async () => {
    await offeringsAPI.removeStudent(id, removal.value.id, text)
    removal.value = null; removalReason.value = ''; rosterPreview.value = null
    members.value = (await offeringsAPI.students(id)).data.items
    notice.value = '已移出课程名单，历史提交和成绩保留，行政班归属不变'
  })
}
async function transfer(student) {
  if (busy.value || !rosterWritable.value) return
  await run(async () => { await offeringsAPI.transfer(selected.value.id, student.id, { destination_offering_id: Number(transferTarget.value), reason: reason.value }); members.value = (await offeringsAPI.students(selected.value.id)).data.items; notice.value = '转班完成，历史成绩保留原归属' })
}
function transferDisabled(member) {
  if (busy.value || !rosterWritable.value || member.status !== 'active') return true
  if (auth.isTeacher) return false
  return !reason.value || !transferTarget.value
}
function askTransfer(student) {
  if (transferDisabled(student)) return
  transferDialog.value = student
  error.value = ''
}
function closeTransfer() {
  if (busy.value) return
  transferDialog.value = null
  error.value = ''
}
function cancelRemove() {
  if (busy.value) return
  removal.value = null
  removalReason.value = ''
  error.value = ''
}
async function confirmTransfer(payload = {}) {
  const targetId = Number(payload.destination_offering_id ?? transferTarget.value)
  const text = String(payload.reason ?? '').trim()
  if (busy.value || !rosterWritable.value || !transferDialog.value || !targetId || !text) return
  const student = transferDialog.value
  await run(async () => {
    await offeringsAPI.transfer(selected.value.id, student.id, { destination_offering_id: targetId, reason: text })
    members.value = (await offeringsAPI.students(selected.value.id)).data.items
    transferDialog.value = null
    notice.value = '转班完成，历史成绩保留原归属'
  })
}
function openMemberDetail(member) {
  memberDetail.value = member
}
function focusRosterAdd() {
  rosterAddRef.value?.scrollIntoView?.({ block: 'start' })
  nextTick(() => rosterAddRef.value?.querySelector('button:not(:disabled)')?.focus?.())
}
function focusCopyTask() {
  copyTaskRef.value?.scrollIntoView?.({ block: 'start' })
  nextTick(() => copyTaskRef.value?.querySelector('select:not(:disabled), button:not(:disabled)')?.focus?.())
}
async function copyTask() {
  await run(async () => { const [kind, id] = taskKey.value.split(':'); const result = await offeringsAPI.copyTask(selected.value.id, { kind, source_id: Number(id) }); notice.value = '班级任务已生成草稿，可继续设置并发布'; router.push(`${prefix.value}/${kind === 'exam' ? 'exams' : 'assignments'}/${result.data.id}/edit`) })
}
async function loadDelivery() {
  const ticket = deliveryGuard.begin()
  const key = experimentKey.value
  delivery.value = null
  deliveryError.value = false
  bindingReady.value = false
  experimentBinding.value = { enabled: true, category_key: null }
  assessmentId.value = ''
  opensAt.value = ''
  deadline.value = ''
  deliveryLoading.value = !!key
  if (!key) return
  try {
    const { data } = await offeringsAPI.experiments(selected.value.id)
    if (!deliveryGuard.isLatest(ticket)) return
    const previous = data.items.find(row => `${row.entry_kind}:${row.entry_id}` === key)
    delivery.value = previous || null
    assessmentId.value = previous?.assessment_id || ''
    opensAt.value = toDateTimeLocal(previous?.opens_at)
    deadline.value = toDateTimeLocal(previous?.deadline)
  } catch {
    if (deliveryGuard.isLatest(ticket)) deliveryError.value = true
  } finally {
    if (deliveryGuard.isLatest(ticket)) deliveryLoading.value = false
  }
}
watch(experimentKey, loadDelivery)

// datetime-local 只编辑到分钟，未修改时保留原来的秒数。
function releaseTime(local, original) {
  if (original && local === toDateTimeLocal(original)) return parseApiDateTime(original).toISOString()
  return fromDateTimeLocal(local)
}

async function release() {
  if (!canRelease.value) return
  const key = experimentKey.value
  const offering = selected.value.id
  const [entry_kind, id] = key.split(':')
  await run(async () => {
    await offeringsAPI.release(offering, {
      entry_kind, entry_id: Number(id),
      assessment_id: assessmentId.value ? Number(assessmentId.value) : null,
      opens_at: releaseTime(opensAt.value, delivery.value?.opens_at),
      deadline: releaseTime(deadline.value, delivery.value?.deadline),
      gradebook_binding: experimentBinding.value,
    })
    if (selected.value?.id !== offering || key !== experimentKey.value) return
    notice.value = '实验已按所选模板与评测版本向本班发布'
    assessmentEditor.value = key
    await loadDelivery()
  })
}
function goBack() {
  router.push(`${prefix.value}/offerings`)
}

watch(() => route.params.id, load, { immediate: true })
onBeforeUnmount(() => { selectionGuard.invalidate(); rosterGuard.invalidate(); deliveryGuard.invalidate() })
</script>

<template>
  <AppLayout content-mode="workspace">
    <div class="offering-detail-page" :class="{ 'offering-detail-page--teacher ta-page': auth.isTeacher }">
      <header v-if="auth.isTeacher" class="ta-page-head offering-detail-head">
        <div>
          <button type="button" class="ta-link teacher-back-link" @click="goBack"><AppIcon name="back" :size="14" />教学班</button>
          <h1 class="ta-page-title">{{ selected?.class_name || '教学班管理' }}</h1>
          <p v-if="selected" class="ta-page-sub">
            <span>{{ selected.course_title }}</span><span class="ta-sep">/</span>
            <span>{{ selected.class_name || selected.name }}</span>
            <template v-if="selected.code"><span class="ta-sep">·</span><span class="ta-mono">{{ selected.code }}</span></template>
            <template v-if="selected.term_name"><span class="ta-sep">/</span><span>{{ selected.term_name }}</span></template>
            <span v-if="readonlyText(selected)" class="ta-badge is-warn">{{ readonlyText(selected) }}</span>
          </p>
          <p v-else class="ta-page-sub">统一维护学生名单、教学任务与课程资料。</p>
        </div>
        <div v-if="selected" class="ta-page-actions">
          <button v-if="activeSection === 'roster'" type="button" class="ta-btn ta-btn-primary" :disabled="!rosterWritable || !membersReady" @click="focusRosterAdd"><AppIcon name="plus" :size="15" />添加学生</button>
          <button v-else-if="activeSection === 'tasks' && !auth.isStudent" type="button" class="ta-btn ta-btn-primary" :disabled="busy" @click="focusCopyTask">复制共享任务</button>
        </div>
      </header>
      <header v-else class="page-head offering-detail-head">
        <div class="ph-title">
          <button type="button" class="back-link" @click="goBack"><AppIcon name="back" :size="15" />返回教学班列表</button>
          <p class="eyebrow">教务管理 · 教学班工作区</p>
          <h1>{{ selected?.class_name || '教学班管理' }}</h1>
          <p v-if="selected" class="lead">{{ selected.course_title }} · {{ selected.term_name }}<span v-if="selected.code" class="mono detail-code">{{ selected.code }}</span></p>
          <p v-else class="lead">统一维护学生名单、教学任务、授课设置与历史归属。</p>
        </div>
        <div v-if="selected" class="ph-actions"><span class="badge" :class="statusClass(selected.status)"><span class="dot"></span>{{ statusLabel(selected.status) }}</span><span v-if="selected.read_only" class="readonly-label"><AppIcon name="lock" :size="12" />只读</span></div>
      </header>

      <div v-if="loading" class="panel detail-loading" aria-label="正在加载教学班"><span></span><span></span><span></span></div>
      <section v-else-if="error && !selected" class="panel detail-error" role="alert"><div><h2>教学班加载失败</h2><p>{{ error }}</p></div><button type="button" class="btn btn-secondary" @click="load">重新加载</button></section>

      <template v-else-if="selected">
        <div v-if="error" role="alert" class="feedback feedback-error"><AppIcon name="warning" :size="17" /><span>{{ error }}</span></div>
        <div v-if="notice" role="status" class="feedback feedback-notice"><AppIcon name="check" :size="17" /><span>{{ notice }}</span></div>

        <section :class="auth.isTeacher ? 'ta-panel teacher-workspace-panel' : 'panel workspace-panel detail-workspace'" aria-label="教学班管理工作区">
          <div v-if="auth.isTeacher" class="teacher-workspace-top">
            <nav class="ta-tabs teacher-workspace-tabs" :aria-label="`${selected.class_name || selected.name || '教学班'}管理分区`">
              <button type="button" class="ta-tab" :class="{ 'is-active': activeSection === 'roster' }" @click="activeSection = 'roster'">学生名单<span class="count">{{ activeMemberCount }}</span></button>
              <button v-if="!auth.isStudent" type="button" class="ta-tab" :class="{ 'is-active': activeSection === 'tasks' }" @click="activeSection = 'tasks'">教学任务</button>
            </nav>
            <div class="workspace-links teacher-workspace-links">
              <RouterLink class="ta-link" :to="`${prefix}/materials?course_id=${selected.course_id}&offering_id=${selected.id}`">课程资料</RouterLink>
              <RouterLink class="ta-link" :to="`${prefix}/courses/${selected.course_id}/manage?tab=grades&offering_id=${selected.id}`">成绩管理</RouterLink>
              <span class="workspace-teacher"><AppIcon name="user" :size="14" />{{ selected.teacher_name || '待分配教师' }}</span>
            </div>
          </div>
          <div v-if="!rosterWritable" :class="auth.isTeacher ? 'ta-alert is-warning readonly-banner' : 'readonly-banner'" role="status"><AppIcon name="lock" :size="16" /><div><strong>本教学班当前只读</strong><p>学期已关闭或教学班未处于教学中，历史数据仍可查看。</p></div></div>
          <label v-if="auth.isTeacher && !auth.isStudent" class="ta-field teacher-audit-reason"><span>操作与变更原因</span><input v-model="reason" class="ta-input" placeholder="授权、转班或负责人变更原因" maxlength="500" :disabled="busy || !rosterWritable" /><small class="ta-help">名单加入、移出或转班需填写原因，作为审计依据。</small></label>
          <div v-if="!auth.isTeacher" class="workspace-links">
            <RouterLink class="btn btn-secondary btn-sm" :to="`${prefix}/materials?course_id=${selected.course_id}&offering_id=${selected.id}`"><AppIcon name="book" :size="14" />课程资料</RouterLink>
            <RouterLink class="btn btn-secondary btn-sm" :to="`${prefix}/courses/${selected.course_id}/manage?tab=grades&offering_id=${selected.id}`"><AppIcon name="chart" :size="14" />成绩管理</RouterLink>
            <RouterLink v-if="auth.isStudent" class="btn btn-primary btn-sm" :to="`/student/courses/${selected.course_id}?offering_id=${selected.id}`">进入课程<AppIcon name="arrow-right" :size="14" /></RouterLink>
            <span class="workspace-teacher"><AppIcon name="user" :size="14" />{{ selected.teacher_name || '待分配教师' }}</span>
          </div>
          <div v-if="!auth.isTeacher && !rosterWritable" class="readonly-banner" role="status"><AppIcon name="lock" :size="16" /><div><strong>本教学班当前只读</strong><p>学期已关闭或教学班未处于教学中，历史数据仍可查看。</p></div></div>
          <label v-if="!auth.isTeacher && !auth.isStudent" class="audit-reason"><span><AppIcon name="clipboard" :size="15" />操作与变更原因</span><input v-model="reason" class="input" placeholder="授权、转班或负责人变更原因" maxlength="500" /><small>涉及名单、转班、授权或历史归属的操作需要填写，作为审计依据。</small></label>

          <nav v-if="!auth.isTeacher" class="tabs workspace-tabs" :aria-label="`${selected.class_name}管理分区`">
            <button type="button" class="tab" :class="{ active: activeSection === 'roster' }" @click="activeSection = 'roster'"><AppIcon name="user" :size="14" />学生名单<span class="count">{{ activeMemberCount }}</span></button>
            <button v-if="!auth.isStudent" type="button" class="tab" :class="{ active: activeSection === 'tasks' }" @click="activeSection = 'tasks'"><AppIcon name="assignment" :size="14" />教学任务</button>
            <button v-if="auth.isAdmin" type="button" class="tab" :class="{ active: activeSection === 'settings' }" @click="activeSection = 'settings'"><AppIcon name="settings" :size="14" />授课设置</button>
            <button v-if="auth.isAdmin" type="button" class="tab" :class="{ active: activeSection === 'history' }" @click="activeSection = 'history'"><AppIcon name="clock" :size="14" />历史核对<span v-if="historyReview.items.length + historyReview.tasks.length" class="count">{{ historyReview.items.length + historyReview.tasks.length }}</span></button>
          </nav>

          <div v-show="activeSection === 'roster'" class="workspace-section">
            <section v-if="!auth.isStudent" ref="rosterAddRef" class="management-block roster-add-block" aria-labelledby="roster-add-title">
              <header class="block-head"><div><h3 id="roster-add-title">添加学生</h3><p>可组合选择行政班与个别学生，确认预览后才会写入名单。</p></div><span class="badge badge-accent">预览后生效</span></header>
              <div class="roster-picker-grid">
                <div class="candidate-field"><span>从行政班导入</span><button type="button" class="picker-button" aria-label="从行政班选择学生" :disabled="busy || !membersReady || !rosterWritable" @click="openPicker('administrative')"><span>{{ chosenClasses.length ? `已选 ${chosenClasses.length} 个行政班` : '选择行政班' }}</span><AppIcon name="chevron-right" :size="14" /></button><div class="selection-tags"><span v-for="c in chosenClasses" :key="c.id">{{ c.name }} · {{ c.code }}</span></div><small>适合按入学班级批量建立课程名单</small></div>
                <div class="candidate-field"><span>补充个别学生</span><button type="button" class="picker-button" aria-label="选择补充学生" :disabled="busy || !membersReady || !rosterWritable" @click="openPicker('students')"><span>{{ memberIds.length ? `已选 ${memberIds.length} 位学生，点击修改` : '搜索并选择学生' }}</span><AppIcon name="chevron-right" :size="14" /></button><ul v-if="chosenStudents.length" class="chosen-students"><li v-for="s in chosenStudents" :key="s.id">{{ studentLabel(s) }}</li></ul><small>用于跨行政班选课或个别补录</small></div>
              </div>
              <div class="block-footer"><p><AppIcon name="info" :size="14" />行政班仅用于本次选人；加入后课程名单独立维护，行政转班不影响课程归属。</p><button type="button" class="btn btn-secondary" :disabled="busy || !membersReady || (!memberIds.length && !chosenClasses.length) || !rosterWritable" @click="previewMembers">预览课程名单</button></div>
              <section v-if="rosterPreview" class="roster-preview">
                <div class="preview-head"><div><h3>确认本次名单变更</h3><p>请核对学生及冲突，确认后立即加入课程名单。</p></div><button type="button" class="btn btn-ghost btn-icon" aria-label="关闭名单预览" @click="rosterPreview = null"><AppIcon name="close" :size="15" /></button></div>
                <div class="preview-stats"><span>选择 <strong>{{ rosterPreview.summary.selected }}</strong></span><span class="success-text">新增 <strong>{{ rosterPreview.summary.add }}</strong></span><span>已在班 <strong>{{ rosterPreview.summary.already_present }}</strong></span><span :class="{ 'danger-text': rosterPreview.summary.conflicts }">冲突 <strong>{{ rosterPreview.summary.conflicts }}</strong></span></div>
                <ul><li v-for="item in rosterPreview.items" :key="item.student_id"><span class="mono">{{ item.student_no }}</span><strong>{{ item.real_name }}</strong><span>{{ item.message || (item.action === 'add' ? '将加入' : '已在班') }}</span></li></ul>
                <div class="preview-actions">
                  <span v-if="!reason.trim()" class="danger-text">请先在上方填写变更原因</span>
                  <label v-if="auth.isTeacher" class="teacher-ack"><input v-model="rosterAcknowledged" type="checkbox" :disabled="busy" /> 我已核对以上名单、冲突与变更原因</label>
                  <button type="button" class="btn btn-primary" :disabled="busy || !reason.trim() || rosterPreview.summary.conflicts > 0 || (auth.isTeacher && !rosterAcknowledged)" @click="addMembers">确认加入课程名单</button>
                </div>
              </section>
            </section>

            <section class="members-block" aria-labelledby="members-title">
              <header class="members-head"><div><h3 id="members-title">{{ auth.isStudent ? '我的归属' : '课程名单' }}</h3><p>共 {{ members.length }} 条记录，其中 {{ activeMemberCount }} 人在班</p></div><div class="member-tools"><label v-if="auth.isTeacher" class="teacher-member-filter"><span class="sr-only">名单状态</span><select v-model="memberStatusFilter" class="ta-select" aria-label="名单状态筛选"><option value="">全部状态</option><option value="active">在班</option><option value="removed">已移出</option><option value="transferred">已转出</option></select></label><label v-if="!auth.isStudent && !auth.isTeacher" class="transfer-field"><span>转入教学班</span><select v-model="transferTarget" :disabled="!rosterWritable"><option value="">选择同课程同学期班级</option><option v-for="o in otherClasses" :key="o.id" :value="o.id">{{ o.class_name }}</option></select></label><label class="searchbox member-search" :class="{ 'has-value': memberQuery }"><AppIcon name="search" :size="14" /><input v-model="memberQuery" class="input" type="search" placeholder="搜索学号或姓名" aria-label="搜索课程名单" /><button v-if="memberQuery" type="button" class="clear" aria-label="清空名单搜索" @click="memberQuery = ''"><AppIcon name="close" :size="12" /></button></label></div></header>
              <div class="table-scroll member-table-wrap">
                <table class="ds-table member-table" :class="{ 'ta-table': auth.isTeacher }"><thead><tr><th>学号</th><th>姓名</th><th>名单状态</th><th v-if="!auth.isStudent" class="member-actions-head">操作</th></tr></thead><tbody><tr v-for="m in filteredMembers" :key="m.id"><td class="mono">{{ m.student_no || '—' }}</td><td><span class="member-name"><span class="teacher-avatar" aria-hidden="true">{{ m.real_name.slice(0, 1) }}</span><strong>{{ m.real_name }}</strong></span></td><td><span class="badge" :class="m.status === 'active' ? 'badge-success' : 'badge-neutral'">{{ memberStatusLabel(m.status) }}</span></td><td v-if="!auth.isStudent" class="member-actions"><button v-if="auth.isTeacher" type="button" class="btn btn-ghost btn-sm" :disabled="busy" @click="openMemberDetail(m)">查看</button><button type="button" class="btn btn-ghost btn-sm" :disabled="transferDisabled(m)" @click="auth.isTeacher ? askTransfer(m) : transfer(m)">转班</button><button type="button" class="btn btn-ghost btn-sm danger-action" :disabled="busy || !rosterWritable || m.status !== 'active'" @click="askRemove(m)">移出课程</button></td></tr><tr v-if="!filteredMembers.length"><td :colspan="!auth.isStudent ? 4 : 3" class="empty-cell">{{ memberQuery || memberStatusFilter ? '没有匹配的学生' : '当前还没有课程名单记录' }}</td></tr></tbody></table>
              </div>
              <p v-if="!auth.isStudent" class="member-help"><AppIcon name="info" :size="13" />转班前请选择目标教学班并填写原因；移出学生不会删除历史提交与成绩。</p>
            </section>
          </div>

          <div v-if="!auth.isStudent && rosterWritable" v-show="activeSection === 'tasks'" class="workspace-section task-section">
            <section ref="copyTaskRef" class="management-block">
              <header class="block-head"><div><h3>复制共享任务</h3><p>从课程共享模板生成属于本班的作业或考试草稿。</p></div><span class="block-icon"><AppIcon name="copy" :size="17" /></span></header>
              <div class="inline-form"><label class="grow">共享任务模板<select v-model="taskKey"><option value="">请选择作业或考试模板</option><option v-for="t in templates.tasks" :key="`${t.kind}:${t.id}`" :value="`${t.kind}:${t.id}`">{{ t.kind === 'exam' ? '考试' : '作业' }} · {{ t.title }}</option></select></label><button type="button" class="btn btn-secondary" :disabled="busy || !taskKey" @click="copyTask">复制为本班任务</button></div>
            </section>
            <section class="management-block">
              <header class="block-head"><div><h3>发布本班实验</h3><p>选择实验模板、评测版本与开放时间，发布后可继续配置评分。</p></div><span class="block-icon"><AppIcon name="experiment" :size="17" /></span></header>
              <div class="task-form-grid">
                <label class="task-template">实验模板<select v-model="experimentKey" :disabled="busy || bindingSaving"><option value="">请选择实验模板</option><option v-for="e in templates.experiments" :key="`${e.kind}:${e.id}`" :value="`${e.kind}:${e.id}`">{{ e.title }}</option></select></label>
                <label>评测版本
                  <select v-model="assessmentId" :disabled="releaseLocked">
                    <option value="">人工评分</option>
                    <option v-if="assessmentId && !assessmentOptions.some(a => a.id === assessmentId)" :value="assessmentId" disabled>原评测版本（已不可选）</option>
                    <option v-for="a in assessmentOptions" :key="a.id" :value="a.id">评测 v{{ a.version }}</option>
                  </select>
                </label>
                <label>开放时间<input v-model="opensAt" class="input" type="datetime-local" :disabled="releaseLocked"></label>
                <label>截止时间<input v-model="deadline" class="input" type="datetime-local" :disabled="releaseLocked"></label>
                <p v-if="deliveryError" role="alert" class="task-binding">
                  读取本班实验设置失败，请重新加载后再发布。
                  <button type="button" class="btn btn-secondary btn-sm" @click="loadDelivery">重试</button>
                </p>
                <p v-else-if="deliveryLoading" role="status">正在读取本班实验设置…</p>
                <template v-else-if="experimentKey">
                  <small>提交截止 {{ deadline ? formatDateTime(new Date(deadline).toISOString()) + '（本班设置）' : sharedDeadline ? formatDateTime(sharedDeadline) + '（共享实验设置）' : '未设置' }}</small>
                  <p v-if="!bindingReady" role="status">正在读取本班计分归属…</p>
                  <div v-show="bindingReady" :key="experimentKey" class="task-binding">
                    <GradebookBindingField kind="experiment" :source="experimentKey" v-model="experimentBinding"
                      :offering-id="selected.id" default-key="labs" :published="delivery?.status === 'published'"
                      :disabled="busy || !bindingReady" @ready="bindingReady = true" @load-error="deliveryError = true" @saving="bindingSaving = $event" />
                  </div>
                </template>
                <div class="task-submit"><button type="button" class="btn btn-primary" :disabled="!canRelease" @click="release"><AppIcon name="send" :size="14" />发布本班实验</button></div>
              </div>
            </section>
            <section class="management-block">
              <header class="block-head"><div><h3>实验评分配置</h3><p>调整已发布实验的评分细则与评测环境。</p></div></header>
              <label>本班实验<select v-model="assessmentEditor"><option value="">请选择已向本班发布的实验</option><option v-for="e in templates.experiments" :key="`${e.kind}:${e.id}`" :value="`${e.kind}:${e.id}`">{{ e.title }}</option></select></label>
            </section>
            <LabAssessmentPanel v-if="selectedExperiment" :key="`${selected.id}:${assessmentEditor}`" :offering-id="selected.id" :kind="selectedExperiment.kind" :entry-id="selectedExperiment.id" :cells="selectedExperiment.cells" :environment-id="selectedExperiment.environment_version_id" :save-template="saveSharedTemplate" :template-signature="String(selectedExperiment.template_version_id)" />
            <StageClassProgressPanel v-if="selectedExperiment" :key="'progress:' + selected.id + ':' + assessmentEditor" :offering-id="selected.id" :kind="selectedExperiment.kind" :entry-id="selectedExperiment.id" />
          </div>

          <div v-if="auth.isAdmin" v-show="activeSection === 'settings'" class="workspace-section settings-grid">
            <section class="management-block">
              <header class="block-head"><div><h3>授课安排</h3><p>移交本班授课责任，或调整教学班生命周期。</p></div><span class="block-icon"><AppIcon name="user" :size="17" /></span></header>
              <div class="settings-form"><div class="candidate-field"><span>负责教师</span><button type="button" class="picker-button" aria-label="选择负责教师" :disabled="busy" @click="openPicker('assigned')"><span>{{ choiceText('assigned') }}</span><AppIcon name="chevron-right" :size="14" /></button></div><button type="button" class="btn btn-secondary" :disabled="busy || !reason" @click="update()">移交授课</button></div>
              <div class="setting-action-row"><div><strong>{{ selected.status === 'active' ? '归档教学班' : '确认并激活教学班' }}</strong><p>{{ selected.status === 'active' ? '归档后保留全部历史数据，班级进入只读状态。' : '激活后教师可继续安排任务与维护学生名单。' }}</p></div><button type="button" class="btn" :class="selected.status === 'active' ? 'btn-danger' : 'btn-primary'" :disabled="busy || !reason" @click="update(selected.status === 'active' ? 'archived' : 'active')">{{ selected.status === 'active' ? '归档班级授课' : '确认并激活' }}</button></div>
            </section>
            <section class="management-block">
              <header class="block-head"><div><h3>共享内容负责人</h3><p>设置课程级共享内容负责人，不影响本班授课教师。</p></div><span class="block-icon"><AppIcon name="book" :size="17" /></span></header>
              <div class="settings-form"><div class="candidate-field"><span>课程负责人</span><button type="button" class="picker-button" aria-label="选择共享内容负责人" :disabled="busy" @click="openPicker('owner')"><span>{{ choiceText('owner') }}</span><AppIcon name="chevron-right" :size="14" /></button></div><button type="button" class="btn btn-secondary" :disabled="busy || !ownerId || !reason" @click="changeOwner">设置课程负责人</button></div>
              <p class="settings-note"><AppIcon name="info" :size="14" />该设置作用于整门共享课程，请确认授权范围后再提交。</p>
            </section>
          </div>

          <section v-if="auth.isAdmin" v-show="activeSection === 'history'" class="workspace-section history-review">
            <header class="block-head"><div><h3>历史归属核对</h3><p>确认转班学生的历史实验与任务归属，原提交和评分版本保持不变。</p></div><span class="badge badge-neutral">审计操作</span></header>
            <div class="history-note"><AppIcon name="info" :size="16" /><p>成绩转入要求两班实验模板和评测版本一致。跨班历史任务保留原记录，可在成绩簿人工核对录分并记录来源。</p></div>
            <ul><li v-for="item in historyReview.items" :key="`record-${item.id}`"><span class="history-type"><AppIcon name="experiment" :size="15" /></span><div class="history-copy"><strong>{{ item.title }}</strong><span>{{ item.student_no }} · {{ item.student_name }} · 模板 v{{ item.template_version_id }}</span><small v-if="!item.can_confirm">需先确认学生名单归属</small></div><button type="button" class="btn btn-secondary btn-sm" :disabled="busy || !reason.trim() || !item.can_confirm || !rosterWritable" @click="confirmHistory(item)">{{ item.source_offering_id ? '明确转入历史实验成绩' : '确认实验归属' }}</button></li></ul>
            <ul><li v-for="item in historyReview.tasks" :key="`${item.kind}-${item.id}`"><span class="history-type"><AppIcon :name="item.kind === 'exam' ? 'exam' : 'assignment'" :size="15" /></span><div class="history-copy"><strong>{{ item.kind === 'exam' ? '考试' : '作业' }} · {{ item.title }}</strong><span>{{ item.participants }} 位历史参与者</span><small v-if="!item.can_confirm">{{ item.unmatched }} 位参与者未归属本班，不可整项转入</small></div><button type="button" class="btn btn-secondary btn-sm" :disabled="busy || !reason.trim() || !item.can_confirm || !rosterWritable" @click="confirmHistory(item, 'task')">确认整项任务归属</button></li></ul>
            <div v-if="!historyReview.items.length && !historyReview.tasks.length" class="history-empty"><AppIcon name="check" :size="19" /><strong>当前页没有待核对的历史数据</strong><p>新的转班或历史归属记录会显示在这里。</p></div>
            <div class="history-pagination"><button type="button" class="btn btn-ghost btn-sm" :disabled="busy || historyPage <= 1" @click="changeHistoryPage(-1)"><AppIcon name="back" :size="13" />上一页</button><span>第 {{ historyPage }} 页</span><button type="button" class="btn btn-ghost btn-sm" :disabled="busy || (historyPage * 20 >= Math.max(historyReview.total || 0, ...Object.values(historyReview.task_totals || {})))" @click="changeHistoryPage(1)">下一页<AppIcon name="chevron-right" :size="13" /></button></div>
          </section>
        </section>
      </template>
    </div>

    <Teleport v-if="!auth.isTeacher" to="body"><div v-if="removal" class="roster-dialog-backdrop"><section v-dialog-focus role="dialog" aria-modal="true" aria-labelledby="roster-remove-title" class="roster-dialog" @keydown.esc="!busy && (removal = null)"><header class="dialog-head"><span class="dialog-icon"><AppIcon name="warning" :size="19" /></span><div><h2 id="roster-remove-title">确认移出课程名单</h2><p>{{ removal.real_name }} · {{ removal.student_no || '无学号' }}</p></div></header><div class="dialog-body"><p>仅移出当前课程教学班。行政班归属、历史提交和成绩保留；进行中的考试会阻止移出。</p><form id="remove-member-form" @submit.prevent="removeMember"><label>移出原因<input v-model="removalReason" class="input" required maxlength="500" :disabled="busy" placeholder="请说明移出原因"></label></form><p v-if="error" role="alert" class="error">{{ error }}</p></div><footer class="dialog-actions"><button type="button" class="btn btn-secondary" :disabled="busy" @click="removal = null">取消</button><button type="submit" form="remove-member-form" class="btn btn-danger-solid" :disabled="busy || !removalReason.trim()">确认移出</button></footer></section></div></Teleport>

    <OfferingMemberDialogs
      v-if="auth.isTeacher"
      :remove-student="removal"
      :transfer-student="transferDialog"
      :detail-student="memberDetail"
      :other-classes="otherClasses"
      :offering="selected"
      :busy="busy"
      :error="error"
      @cancel-remove="cancelRemove"
      @confirm-remove="payload => removeMember(payload.reason)"
      @cancel-transfer="closeTransfer"
      @confirm-transfer="confirmTransfer"
      @close-detail="memberDetail = null"
    />
    <PagedCandidateDialog v-if="picker" :key="picker.field" :title="picker.title" :fetch-page="picker.fetchPage" :selected="picker.selected" :multiple="picker.multiple" :label="picker.label" :disabled-reason="picker.disabledReason" :search-placeholder="picker.searchPlaceholder" @confirm="confirmPicker" @close="picker = null" />
  </AppLayout>
</template>

<style scoped>
.offering-detail-page {
  --offering-control-height: 36px;
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: var(--space-5);
  color: var(--fg);
}
.offering-detail-head { margin-bottom: 0; }
.offering-detail-head h1 { font-size: var(--text-4xl); overflow-wrap: anywhere; }
.offering-detail-head .lead { margin-top: var(--space-2); }
.offering-detail-head .ph-actions { display: flex; align-items: center; gap: var(--space-2); }
.back-link { display: inline-flex; align-items: center; gap: 6px; margin-bottom: var(--space-4); padding: 0; border: 0; background: transparent; color: var(--accent); font-size: var(--text-sm); }
.back-link:hover { color: var(--accent-hover); }
.detail-code { margin-left: var(--space-3); color: var(--faint); font-size: var(--text-xs); }
.section-kicker { margin: 0 0 var(--space-1); color: var(--faint); font-family: var(--font-mono); font-size: var(--text-xs); letter-spacing: .06em; }
.feedback { display: flex; align-items: flex-start; gap: var(--space-2); padding: 11px 14px; border: 1px solid; border-radius: var(--radius-md); font-size: var(--text-base); }
.feedback svg { flex: none; margin-top: 2px; }
.feedback-error { color: var(--danger); border-color: var(--danger); background: var(--danger-bg); }
.feedback-notice { color: var(--success); border-color: var(--success); background: var(--success-bg); }
.error { color: var(--danger); }
.danger-text { color: var(--danger); }
.success-text { color: var(--success); }
.detail-loading { display: grid; gap: var(--space-4); min-height: 300px; padding: var(--space-6); }
.detail-loading span { display: block; height: 64px; border-radius: var(--radius-md); background: linear-gradient(90deg, var(--surface) 20%, var(--surface-sunken) 45%, var(--surface) 70%); background-size: 240% 100%; animation: offering-skeleton 1.4s ease infinite; }
.detail-error { display: flex; align-items: center; justify-content: space-between; gap: var(--space-4); padding: var(--space-6); }
.detail-error h2 { color: var(--fg); font-size: var(--text-xl); }
.detail-error p { margin: var(--space-1) 0 0; color: var(--danger); }

.workspace-panel { overflow: hidden; border-color: var(--border-strong); animation: offering-reveal 200ms var(--ease-out); }
.detail-workspace .workspace-links { padding-top: var(--space-5); }
.workspace-links { display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-2); padding: 0 var(--space-5) var(--space-4); }
.workspace-teacher { display: inline-flex; align-items: center; gap: 6px; margin-left: auto; color: var(--muted); font-size: var(--text-sm); }
.readonly-label { display: inline-flex; align-items: center; gap: 3px; color: var(--faint); font-size: var(--text-xs); }
.readonly-banner { display: flex; align-items: flex-start; gap: var(--space-3); margin: 0 var(--space-5) var(--space-4); padding: 12px 14px; border: 1px solid var(--border); border-radius: var(--radius-md); background: var(--surface-subtle); color: var(--muted); }
.readonly-banner svg { flex: none; margin-top: 2px; }
.readonly-banner strong { color: var(--fg); font-size: var(--text-base); }
.readonly-banner p { margin: 2px 0 0; font-size: var(--text-sm); }
.audit-reason { display: grid; grid-template-columns: 180px minmax(240px, 1fr); align-items: center; gap: 6px var(--space-4); margin: 0 var(--space-5) var(--space-4); padding: 12px 14px; border: 1px solid var(--border); border-radius: var(--radius-md); background: var(--surface-sunken); }
.audit-reason > span { display: inline-flex; align-items: center; gap: var(--space-2); color: var(--fg); font-size: var(--text-base); font-weight: 500; }
.audit-reason > span svg { color: var(--accent); }
.audit-reason small { grid-column: 2; color: var(--faint); font-size: var(--text-xs); }
.workspace-tabs { padding-inline: var(--space-3); background: var(--surface-sunken); }
.workspace-section { padding: var(--space-5); }
.candidate-field, .task-form-grid > label, .management-block > label, .inline-form > label { display: flex; min-width: 0; flex-direction: column; gap: 7px; color: var(--fg); font-size: var(--text-base); font-weight: 500; }
.candidate-field small { color: var(--faint); font-size: var(--text-xs); font-weight: 400; }
.picker-button { display: flex; width: 100%; min-width: 0; height: var(--offering-control-height); align-items: center; justify-content: space-between; gap: var(--space-2); padding: 0 11px; border: 1px solid var(--border-strong); background: var(--surface); color: var(--fg); font-size: var(--text-md); font-weight: 400; text-align: left; }
.picker-button > span { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.picker-button svg { flex: none; color: var(--faint); }
.picker-button:hover:not(:disabled) { border-color: var(--fg); }
.management-block { padding: var(--space-5); border: 1px solid var(--border); border-radius: var(--radius-lg); background: var(--surface); }
.management-block + .management-block, .management-block + .members-block, .task-section > :last-child:not(.management-block) { margin-top: var(--space-4); }
.block-head { display: flex; align-items: flex-start; justify-content: space-between; gap: var(--space-4); margin-bottom: var(--space-4); }
.block-head h3, .members-head h3 { font-size: var(--text-lg); }
.block-head p, .members-head p { margin: var(--space-1) 0 0; color: var(--muted); font-size: var(--text-sm); }
.block-icon { display: grid; width: 30px; height: 30px; flex: none; place-items: center; border-radius: var(--radius-md); background: var(--surface-subtle); color: var(--muted); }
.roster-picker-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--space-4); }
.selection-tags { display: flex; flex-wrap: wrap; gap: var(--space-1); }
.selection-tags:empty { display: none; }
.selection-tags span, .chosen-students li { padding: 2px 7px; border: 1px solid var(--border); border-radius: var(--radius-sm); background: var(--surface-subtle); color: var(--muted); font-size: var(--text-xs); }
.chosen-students { display: flex; max-height: 84px; flex-wrap: wrap; gap: var(--space-1); margin: 0; padding: 0; overflow: auto; list-style: none; }
.block-footer { display: flex; align-items: center; justify-content: space-between; gap: var(--space-4); margin-top: var(--space-4); padding-top: var(--space-4); border-top: 1px solid var(--border); }
.block-footer p { display: flex; max-width: 75ch; align-items: flex-start; gap: 6px; margin: 0; color: var(--faint); font-size: var(--text-xs); }
.block-footer p svg { flex: none; margin-top: 1px; }
.roster-preview { margin-top: var(--space-4); padding: var(--space-4); border: 1px solid var(--accent); border-radius: var(--radius-md); background: var(--accent-faint); }
.preview-head, .preview-actions { display: flex; align-items: center; justify-content: space-between; gap: var(--space-3); }
.preview-head p { margin: 3px 0 0; color: var(--muted); font-size: var(--text-sm); }
.preview-stats { display: flex; flex-wrap: wrap; gap: var(--space-5); margin-block: var(--space-4); font-size: var(--text-base); }
.preview-stats strong { margin-left: var(--space-1); font-family: var(--font-mono); }
.roster-preview ul { max-height: 260px; margin: 0 0 var(--space-4); padding: 0; overflow: auto; border: 1px solid var(--border); border-radius: var(--radius-md); background: var(--surface); list-style: none; }
.roster-preview li { display: grid; grid-template-columns: 110px minmax(100px, 1fr) 2fr; gap: var(--space-3); padding: 9px 12px; border-bottom: 1px solid var(--border); font-size: var(--text-base); }
.roster-preview li:last-child { border-bottom: 0; }
.roster-preview li > span:last-child { color: var(--muted); }
.preview-actions > span { font-size: var(--text-sm); }
.members-head { display: flex; align-items: flex-end; justify-content: space-between; gap: var(--space-4); margin-bottom: var(--space-4); }
.member-tools { display: flex; align-items: flex-end; gap: var(--space-2); }
.member-search { width: 210px; }
.member-search .input { width: 100%; }
.transfer-field { display: flex; flex-direction: column; gap: 5px; color: var(--muted); font-size: var(--text-xs); }
.transfer-field select { width: 220px; }
.member-table-wrap { overflow: hidden; border: 1px solid var(--border); border-radius: var(--radius-md); }
.member-table { min-width: 620px; margin: 0; }
.member-table th, .member-table td { height: 48px; }
.member-table th { height: 36px; }
.teacher-avatar { display: grid; width: 26px; height: 26px; flex: none; place-items: center; border: 1px solid var(--border); border-radius: 50%; background: var(--surface-subtle); color: var(--muted); font-size: var(--text-xs); }
.member-name { display: inline-flex; align-items: center; gap: var(--space-2); }
.member-name strong { font-size: var(--text-md); font-weight: 500; }
.member-actions-head { width: 180px; text-align: right !important; }
.member-actions { text-align: right !important; white-space: nowrap; }
.danger-action { color: var(--danger); }
.empty-cell { height: 100px !important; color: var(--muted); text-align: center !important; }
.member-help { display: flex; align-items: center; gap: 6px; margin: var(--space-3) 0 0; color: var(--faint); font-size: var(--text-xs); }
.inline-form { display: flex; align-items: flex-end; gap: var(--space-3); }
.inline-form select { height: var(--offering-control-height); }
.task-form-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--space-4); }
.task-form-grid select, .task-form-grid input, .management-block > label select { height: var(--offering-control-height); }
.task-binding, .task-submit { grid-column: 1 / -1; }
.task-submit { display: flex; justify-content: flex-end; padding-top: var(--space-1); }
.settings-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--space-4); align-items: start; }
.settings-grid .management-block + .management-block { margin-top: 0; }
.settings-form { display: flex; align-items: flex-end; gap: var(--space-3); }
.settings-form .candidate-field { flex: 1; }
.setting-action-row { display: flex; align-items: center; justify-content: space-between; gap: var(--space-4); margin-top: var(--space-5); padding-top: var(--space-4); border-top: 1px solid var(--border); }
.setting-action-row strong { font-size: var(--text-base); }
.setting-action-row p { margin: 3px 0 0; color: var(--muted); font-size: var(--text-xs); }
.settings-note { display: flex; align-items: flex-start; gap: 6px; margin: var(--space-5) 0 0; color: var(--faint); font-size: var(--text-xs); }
.settings-note svg { flex: none; }
.history-note { display: flex; align-items: flex-start; gap: var(--space-2); margin-bottom: var(--space-4); padding: 12px 14px; border-radius: var(--radius-md); background: var(--info-bg); color: var(--info); }
.history-note svg { flex: none; margin-top: 2px; }
.history-note p { margin: 0; font-size: var(--text-sm); }
.history-review ul { margin: 0; padding: 0; border: 1px solid var(--border); border-radius: var(--radius-md); list-style: none; }
.history-review ul + ul { margin-top: var(--space-3); }
.history-review li { display: flex; align-items: center; gap: var(--space-3); padding: 12px 14px; border-bottom: 1px solid var(--border); }
.history-review li:last-child { border-bottom: 0; }
.history-type { display: grid; width: 30px; height: 30px; flex: none; place-items: center; border-radius: var(--radius-md); background: var(--surface-subtle); color: var(--muted); }
.history-copy { display: flex; min-width: 0; flex: 1; flex-direction: column; gap: 3px; }
.history-copy strong { font-size: var(--text-base); }
.history-copy span, .history-copy small { color: var(--muted); font-size: var(--text-xs); }
.history-empty { display: flex; min-height: 190px; flex-direction: column; align-items: center; justify-content: center; gap: var(--space-2); color: var(--success); text-align: center; }
.history-empty strong { color: var(--fg); font-size: var(--text-base); }
.history-empty p { margin: 0; color: var(--muted); font-size: var(--text-sm); }
.history-pagination { display: flex; align-items: center; justify-content: flex-end; gap: var(--space-3); margin-top: var(--space-4); color: var(--muted); font-size: var(--text-sm); }

.roster-dialog-backdrop { position: fixed; inset: 0; z-index: 1000; display: grid; place-items: center; padding: var(--space-4); background: color-mix(in oklch, var(--fg) 35%, transparent); }
.roster-dialog { width: min(100%, 520px); max-height: 90vh; overflow: auto; border: 1px solid var(--border); border-radius: var(--radius-lg); background: var(--surface); box-shadow: var(--shadow-lg); }
.dialog-head { display: flex; align-items: flex-start; gap: var(--space-3); padding: var(--space-5); border-bottom: 1px solid var(--border); }
.dialog-head h2 { font-size: var(--text-xl); }
.dialog-head p { margin: var(--space-1) 0 0; color: var(--muted); font-size: var(--text-sm); }
.dialog-icon { display: grid; width: 34px; height: 34px; flex: none; place-items: center; border-radius: var(--radius-md); background: var(--danger-bg); color: var(--danger); }
.dialog-body { padding: var(--space-5); }
.dialog-body > p:first-child { margin: 0 0 var(--space-4); color: var(--muted); font-size: var(--text-base); }
.dialog-body label { display: flex; flex-direction: column; gap: 7px; font-size: var(--text-base); font-weight: 500; }
.dialog-actions { display: flex; justify-content: flex-end; gap: var(--space-2); padding: 14px var(--space-5); border-top: 1px solid var(--border); }

/* 教师端 A01 教学班工作区（仅 .offering-detail-page--teacher 生效，管理员保持原样式）。 */
.offering-detail-page--teacher { gap: 20px; }
.offering-detail-page--teacher .offering-detail-head { margin-bottom: 0; }
.teacher-back-link { width: fit-content; padding: 0; border: 0; background: transparent; font-size: 13px; cursor: pointer; }
.offering-detail-page--teacher .ta-page-title { margin-top: 4px; }
.teacher-workspace-panel { overflow: hidden; }
.teacher-workspace-top { display: flex; align-items: flex-end; justify-content: space-between; gap: 20px; padding: 18px 28px 0; border-bottom: 1px solid #cfd5cf; }
.teacher-workspace-tabs { flex: 1; min-width: 0; border-bottom: 0; gap: 28px; }
.teacher-workspace-tabs .ta-tab { min-height: 46px; font-size: 15px; }
.teacher-workspace-tabs .count { display: inline-grid; place-items: center; min-width: 22px; height: 20px; margin-left: 4px; padding: 0 5px; border-radius: 10px; background: #eef0ec; color: #495a54; font-size: 12px; font-weight: 500; }
.teacher-workspace-links { display: flex; align-items: center; gap: 18px; padding-bottom: 13px; font-size: 13.5px; white-space: nowrap; }
.teacher-workspace-links .workspace-teacher { margin-left: 0; color: #66706c; font-size: 13px; }
.offering-detail-page--teacher .readonly-banner { margin: 18px 28px 0; }
.offering-detail-page--teacher .readonly-banner strong { font-size: 14px; }
.offering-detail-page--teacher .readonly-banner p { font-size: 13px; }
.teacher-audit-reason { display: grid; grid-template-columns: 140px minmax(0, 1fr) auto; align-items: center; gap: 12px; margin: 16px 28px 0; padding: 12px 14px; border: 1px solid #e1e4df; background: #f7f7f3; }
.teacher-audit-reason > span { color: #222a29; font-size: 13px; font-weight: 500; }
.teacher-audit-reason .ta-help { font-size: 12px; white-space: nowrap; }
.teacher-workspace-panel .workspace-section { padding: 22px 28px 28px; }
.teacher-workspace-panel .management-block { padding: 0 0 22px; border: 0; border-radius: 0; background: transparent; }
.teacher-workspace-panel .management-block + .management-block,
.teacher-workspace-panel .management-block + .members-block,
.teacher-workspace-panel .task-section > :last-child:not(.management-block) { margin-top: 22px; padding-top: 22px; border-top: 1px solid #e1e4df; }
.teacher-workspace-panel .members-block { padding-top: 0; }
.teacher-workspace-panel .block-head { margin-bottom: 14px; }
.teacher-workspace-panel .block-head h3,
.teacher-workspace-panel .members-head h3 { color: #222a29; font: 600 19px/1.35 Georgia, "Noto Serif SC", "SimSun", serif; }
.teacher-workspace-panel .block-head p,
.teacher-workspace-panel .members-head p { color: #66706c; font-size: 13px; }
.teacher-workspace-panel .block-icon { display: none; }
.teacher-workspace-panel .candidate-field > span,
.teacher-workspace-panel .task-form-grid > label,
.teacher-workspace-panel .management-block > label,
.teacher-workspace-panel .inline-form > label { color: #222a29; font-size: 13px; font-weight: 500; }
.teacher-workspace-panel .picker-button,
.teacher-workspace-panel select,
.teacher-workspace-panel input.input,
.teacher-workspace-panel textarea { min-height: 40px; border: 1px solid #cfd5cf; border-radius: 4px; background: #fff; color: #222a29; font-size: 14px; }
.teacher-workspace-panel .picker-button { height: 40px; padding: 0 11px; }
.teacher-workspace-panel .picker-button:hover:not(:disabled) { border-color: #8f9e96; }
.teacher-workspace-panel .searchbox.member-search { display: flex; align-items: center; gap: 8px; width: 236px; height: 40px; padding: 0 10px; border: 1px solid #cfd5cf; border-radius: 4px; background: #fff; color: #66706c; }
.teacher-workspace-panel .searchbox.member-search .input { height: 38px; min-height: 38px; padding: 0; border: 0; box-shadow: none; background: transparent; }
.teacher-workspace-panel .searchbox.member-search:focus-within { border-color: #136548; box-shadow: 0 0 0 3px rgb(19 101 72 / 10%); }
.teacher-member-filter { width: 140px; }
.teacher-member-filter .ta-select { min-height: 40px; }
.teacher-workspace-panel .btn { display: inline-flex; align-items: center; justify-content: center; gap: 6px; min-height: 37px; padding: 0 14px; border: 1px solid #cfd5cf; border-radius: 4px; background: #fff; color: #222a29; font-size: 14px; font-weight: 500; line-height: 1.2; white-space: nowrap; }
.teacher-workspace-panel .btn:hover:not(:disabled) { border-color: #8f9e96; background: #f8f9f6; }
.teacher-workspace-panel .btn:disabled { opacity: .48; cursor: not-allowed; }
.teacher-workspace-panel .btn-primary { border-color: #136548; background: #136548; color: #fff; }
.teacher-workspace-panel .btn-primary:hover:not(:disabled) { border-color: #0e5239; background: #0e5239; }
.teacher-workspace-panel .btn-secondary { background: #fff; }
.teacher-workspace-panel .btn-ghost,
.teacher-workspace-panel .btn-ghost.btn-icon { padding-inline: 8px; border-color: transparent; background: transparent; color: #136548; }
.teacher-workspace-panel .btn-ghost:hover:not(:disabled) { border-color: transparent; background: #f2f5f0; }
.teacher-workspace-panel .btn-sm { min-height: 32px; padding-inline: 9px; font-size: 13px; }
.teacher-workspace-panel .btn-danger { border-color: #a23e33; background: #a23e33; color: #fff; }
.teacher-workspace-panel .danger-action { color: #a23e33; }
.teacher-workspace-panel .roster-picker-grid { gap: 18px; }
.teacher-workspace-panel .selection-tags span,
.teacher-workspace-panel .chosen-students li { border-color: #e1e4df; background: #f7f7f3; color: #495a54; }
.teacher-workspace-panel .block-footer { margin-top: 16px; padding-top: 14px; border-top: 1px solid #eef0ec; }
.teacher-workspace-panel .block-footer p { color: #66706c; font-size: 12px; }
.teacher-workspace-panel .roster-preview { border: 1px solid #cfd5cf; border-left: 3px solid #136548; border-radius: 0; background: #f4f8f4; }
.teacher-workspace-panel .roster-preview ul { border-radius: 4px; }
.teacher-workspace-panel .preview-actions { flex-wrap: wrap; gap: 12px; }
.teacher-ack { display: inline-flex; align-items: flex-start; gap: 8px; color: #37433f; font-size: 13px; line-height: 1.5; cursor: pointer; }
.teacher-ack input { flex: none; width: 16px; height: 16px; margin: 2px 0 0; accent-color: #136548; }
.teacher-workspace-panel .member-table-wrap { border-radius: 0; border: 0; border-top: 1px solid #cfd5cf; overflow-x: auto; }
.teacher-workspace-panel .member-table.ta-table { min-width: 640px; margin: 0; border-collapse: collapse; }
.teacher-workspace-panel .member-table.ta-table th { height: 42px; padding: 0 14px; border-bottom: 1px solid #cfd5cf; background: #f6f6f2; color: #37433f; font-size: 13px; font-weight: 500; }
.teacher-workspace-panel .member-table.ta-table td { height: 54px; padding: 8px 14px; border-bottom: 1px solid #e1e4df; color: #222a29; font-size: 14px; }
.teacher-workspace-panel .member-table.ta-table tbody tr:hover { background: #fafaf7; }
.teacher-workspace-panel .member-table .teacher-avatar { border-color: #e1e4df; background: #f7f7f3; color: #66706c; }
.teacher-workspace-panel .member-actions-head { width: 210px; }
.teacher-workspace-panel .member-actions { display: flex; align-items: center; justify-content: flex-end; gap: 4px; }
.teacher-workspace-panel .member-actions .btn { min-height: 32px; }
.teacher-workspace-panel .member-help { margin-top: 12px; color: #66706c; font-size: 12px; }
.teacher-workspace-panel .task-form-grid { gap: 16px 18px; }
.teacher-workspace-panel .task-form-grid select,
.teacher-workspace-panel .task-form-grid input,
.teacher-workspace-panel .management-block > label select { height: 40px; }
.teacher-workspace-panel .task-submit .btn { min-height: 40px; padding-inline: 20px; }
.teacher-workspace-panel .task-binding { margin: 0; }
.confirm-identity { display: flex; align-items: center; gap: 10px; padding: 12px 14px; border: 1px solid #e1e4df; background: #f7f7f3; }
.confirm-label { color: #66706c; font-size: 12px; }
.confirm-identity strong { color: #222a29; font-size: 15px; }
.confirm-impact { margin: 14px 0 0; color: #37433f; font-size: 14px; line-height: 1.7; }
.confirm-form { display: grid; gap: 14px; margin-top: 16px; }
.confirm-form .ta-field > span { color: #222a29; font-size: 13px; font-weight: 500; }
.confirm-form .ta-input, .confirm-form .ta-select { min-height: 40px; }
.member-detail-list { display: grid; gap: 0; margin: 16px 0 0; }
.member-detail-list > div { display: grid; grid-template-columns: 96px minmax(0, 1fr); gap: 12px; padding: 10px 0; border-bottom: 1px solid #eef0ec; }
.member-detail-list dt { color: #66706c; font-size: 13px; }
.member-detail-list dd { margin: 0; color: #222a29; font-size: 14px; }

@keyframes offering-reveal { from { opacity: 0; transform: translateY(5px); } to { opacity: 1; transform: translateY(0); } }
@keyframes offering-skeleton { from { background-position: 100% 0; } to { background-position: -100% 0; } }
@media (max-width: 1100px) {
  .settings-grid { grid-template-columns: 1fr; }
  .members-head { align-items: flex-start; flex-direction: column; }
  .member-tools { width: 100%; }
  .transfer-field { flex: 1; }
  .transfer-field select { width: 100%; }
}
@media (max-width: 720px) {
  .offering-detail-page { gap: var(--space-4); }
  .offering-detail-head h1 { font-size: var(--text-3xl); }
  .workspace-section { padding: var(--space-4); }
  .workspace-links { padding-inline: var(--space-4); }
  .workspace-teacher { width: 100%; margin: var(--space-1) 0 0; }
  .readonly-banner, .audit-reason { margin-inline: var(--space-4); }
  .audit-reason { grid-template-columns: 1fr; }
  .audit-reason small { grid-column: 1; }
  .workspace-tabs { overflow-x: auto; }
  .workspace-tabs .tab { flex: none; }
  .management-block { padding: var(--space-4); }
  .roster-picker-grid, .task-form-grid { grid-template-columns: 1fr; }
  .task-binding, .task-submit { grid-column: 1; }
  .member-tools { align-items: stretch; flex-direction: column; }
  .member-search { width: 100%; }
  .block-footer, .inline-form, .settings-form, .setting-action-row { align-items: stretch; flex-direction: column; }
  .block-footer .btn { width: 100%; }
  .preview-actions { align-items: flex-end; flex-direction: column; }
  .roster-preview li { grid-template-columns: 90px 1fr; }
  .roster-preview li > span:last-child { grid-column: 1 / -1; }
}
@media (max-width: 480px) {
  .offering-detail-head { align-items: stretch; }
  .detail-code { display: block; margin: var(--space-1) 0 0; }
  .detail-error { align-items: stretch; flex-direction: column; }
  .preview-stats { gap: var(--space-3); }
}
@media (prefers-reduced-motion: reduce) {
  .workspace-panel, .detail-loading span { animation: none; }
}
</style>
