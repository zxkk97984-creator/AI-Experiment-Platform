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
import WsDialog from '../../components/workspace/WsDialog.vue'
import WsPagination from '../../components/workspace/WsPagination.vue'
import { useAuthStore } from '../../stores/auth.js'
import { areaPathForRole } from '../../router/roleHome.js'
import { offeringsAPI } from '../../api/offerings.js'
import client from '../../api/client.js'
import { administrativeAPI } from '../../api/administrative.js'
import { createLatestRequestGuard } from '../../utils/latestRequest.js'
import { safeInternalPath } from '../../components/submission/queryState.js'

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
const adminTransferTarget = ref(''), adminTransferReason = ref('')
const archiveConfirmOpen = ref(false), ownerConfirmOpen = ref(false)
const adminDeliveries = ref([]), adminDeliveriesLoaded = ref(false)
const adminAssessmentPanelRef = ref(null)
const memberSearchDraft = ref(''), memberPage = ref(1), memberPageSize = ref(10)
let memberComposing = false
const rosterAcknowledged = ref(false), memberDetail = ref(null), memberStatusFilter = ref('')
const rosterAddRef = ref(null), copyTaskRef = ref(null)
const taskKey = ref(''), experimentKey = ref(''), opensAt = ref(''), deadline = ref(''), assessmentId = ref('')
const assessmentEditor = ref('')
const experimentBinding = ref({ enabled: true, category_key: 'labs' })
const delivery = ref(null)
const deliveryLoading = ref(false), deliveryError = ref(false)
const bindingReady = ref(false), bindingSaving = ref(false)
const deliveryGuard = createLatestRequestGuard(), deliveriesGuard = createLatestRequestGuard()
const selectionGuard = createLatestRequestGuard(), rosterGuard = createLatestRequestGuard()

const areaPath = path => {
  const normalized = path.startsWith('/') ? path : `/${path}`
  if (auth.isStudent) return `/student${normalized}`
  return areaPathForRole(auth.isAdmin ? 'admin' : 'teacher', normalized)
}
const selectedTermClosed = computed(() => isClosedTerm(selected.value))
const rosterWritable = computed(() => selected.value?.status === 'active' && !selected.value?.read_only && !selectedTermClosed.value)
const canChangeOfferingTeacher = computed(() => !selectedTermClosed.value && selected.value?.status !== 'archived' && !selected.value?.read_only)
const canChangeOfferingStatus = computed(() => !selectedTermClosed.value)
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
const hasAdminClassColumn = computed(() => members.value.some(m => Boolean(m.administrative_class_name || m.administrative_class?.name)))
const pagedAdminMembers = computed(() => {
  const start = (memberPage.value - 1) * memberPageSize.value
  return filteredMembers.value.slice(start, start + memberPageSize.value)
})
const hasPendingTeacherChange = computed(() => (
  Boolean(assignmentTeacher.value) && Number(assignmentTeacher.value) !== Number(selected.value?.teacher_id || 0)
))
const hasPendingOwnerChange = computed(() => (
  Boolean(ownerId.value) && Number(ownerId.value) !== Number(selected.value?.course_owner_id || 0)
))
const ownerDisplayText = computed(() => {
  if (choices.value.owner) return teacherLabel(choices.value.owner)
  if (selected.value?.course_owner_name) return selected.value.course_owner_name
  return '请选择课程负责人'
})
const unmatchedHistoryCount = computed(() => (
  (historyReview.value.items || []).filter(item => !item.can_confirm).length
  + (historyReview.value.tasks || []).filter(item => !item.can_confirm).length
))
const adminTransferReady = computed(() => (
  !busy.value && rosterWritable.value && Boolean(transferDialog.value)
  && Boolean(adminTransferTarget.value) && Boolean(adminTransferReason.value.trim())
))
const adminDeliveryMap = computed(() => {
  const map = new Map()
  for (const row of adminDeliveries.value) map.set(`${row.entry_kind}:${row.entry_id}`, row)
  return map
})
const releaseTemplate = computed(() => templates.value.experiments.find(entry => `${entry.kind}:${entry.id}` === experimentKey.value))
const sharedDeadline = computed(() => releaseTemplate.value?.due_at)
const assessmentOptions = computed(() => releaseTemplate.value?.assessments || [])
const selectedExperiment = computed(() => templates.value.experiments.find(entry => `${entry.kind}:${entry.id}` === assessmentEditor.value))
const saveSharedTemplate = async () => true

function statusLabel(status) {
  return status === 'active' ? '教学中' : status === 'archived' ? '已归档' : '待确认'
}
function statusTone(status) {
  return status === 'active' ? 'is-active' : status === 'archived' ? 'is-muted' : 'is-warn'
}
function termStatusLabel(status) {
  const key = String(status || '').toLowerCase()
  if (key === 'planned') return '计划中'
  if (key === 'active') return '进行中'
  if (['closed', 'archived', 'ended'].includes(key)) return '已关闭'
  return ''
}
function isClosedTerm(row) {
  return ['closed', 'archived', 'ended'].includes(String(row?.term_status || '').toLowerCase())
}
function readonlyText(row) {
  if (!row) return ''
  if (isClosedTerm(row)) return '学期已关闭 · 只读'
  if (row.status === 'pending_assignment') return '待确认 · 未激活'
  if (row.status === 'archived') return '已归档 · 只读'
  return row.read_only ? '只读' : ''
}
const readonlyDescriptor = computed(() => {
  const row = selected.value
  if (!row || rosterWritable.value) return null
  const termClosed = isClosedTerm(row)
  const termNote = termStatusLabel(row.term_status)
  if (termClosed) {
    return {
      title: '本教学班当前只读',
      banner: '所属学期已关闭，当前教学班不可变更名单或任务，历史数据仍可查看。',
      tasksTitle: '所属学期已关闭',
      tasksBody: '所属学期已关闭，不可复制共享任务或发布本班实验。',
      canActivate: false,
    }
  }
  if (row.status === 'pending_assignment') {
    const termSuffix = termNote ? `（当前学期状态：${termNote}）` : ''
    return {
      title: '教学班待确认，暂未激活',
      banner: `当前教学班处于「待确认」状态${termSuffix}，激活后才能维护学生名单、复制共享任务或发布本班实验。`,
      tasksTitle: '教学班尚未激活',
      tasksBody: `当前教学班状态为「待确认」${termSuffix}，需先确认并激活教学班，再复制共享任务或发布本班实验。`,
      canActivate: auth.isAdmin,
    }
  }
  if (row.status === 'archived') {
    return {
      title: '本教学班已归档',
      banner: '教学班已归档，当前处于只读状态，历史名单、提交与成绩仍可查看。',
      tasksTitle: '当前教学班已归档',
      tasksBody: '教学班已归档，不可复制共享任务或发布本班实验。',
      canActivate: false,
    }
  }
  return {
    title: '本教学班当前只读',
    banner: '当前教学班暂不可编辑，历史数据仍可查看。',
    tasksTitle: '当前教学班处于只读状态',
    tasksBody: '当前教学班暂不可复制共享任务或发布本班实验。',
    canActivate: false,
  }
})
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
  deliveryGuard.invalidate()
  deliveriesGuard.invalidate()
  loading.value = true; busy.value = true; error.value = ''; notice.value = ''
  selected.value = null; activeSection.value = 'roster'
  memberQuery.value = ''; memberSearchDraft.value = ''; memberPage.value = 1
  removal.value = null; picker.value = null; chosenClasses.value = []; chosenStudents.value = []
  removalReason.value = ''
  transferDialog.value = null; adminTransferTarget.value = ''; adminTransferReason.value = ''
  archiveConfirmOpen.value = false; ownerConfirmOpen.value = false
  adminDeliveries.value = []; adminDeliveriesLoaded.value = false
  choices.value = {}; assignmentTeacher.value = ''; ownerId.value = ''
  rosterAcknowledged.value = false; memberDetail.value = null; memberStatusFilter.value = ''
  rosterPreview.value = null; memberIds.value = []; membersReady.value = false; transferTarget.value = ''
  reason.value = ''; taskKey.value = ''; experimentKey.value = ''; assessmentEditor.value = ''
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
const teacherMeta = row => (row.department ? [row.department] : [])
const studentLabel = row => `${row.student_no || row.username || row.id} · ${row.real_name}`
function choiceText(field, fallback = '请选择') {
  const row = choices.value[field]
  return row ? teacherLabel(row) : fallback
}
function sourceOfferingLabel(sourceId) {
  if (!sourceId) return ''
  const match = offeringOptions.value.find(row => Number(row.id) === Number(sourceId))
  return match ? `${match.class_name || match.name}${match.code ? ` · ${match.code}` : ''}` : `教学班 #${sourceId}`
}
function onAdminMemberSearchInput(event) {
  memberSearchDraft.value = event.target.value
  if (!memberComposing) {
    memberQuery.value = memberSearchDraft.value
    memberPage.value = 1
  }
}
function onAdminMemberCompositionStart() {
  memberComposing = true
}
function onAdminMemberCompositionEnd(event) {
  memberComposing = false
  memberSearchDraft.value = event.target.value
  memberQuery.value = memberSearchDraft.value
  memberPage.value = 1
}
function clearAdminMemberSearch() {
  memberSearchDraft.value = ''
  memberQuery.value = ''
  memberPage.value = 1
}
async function loadAdminDeliveries() {
  if (!auth.isAdmin || !selected.value || typeof offeringsAPI.experiments !== 'function') return
  const ticket = deliveriesGuard.begin()
  const offeringId = selected.value.id
  try {
    const res = await offeringsAPI.experiments(offeringId)
    if (!deliveriesGuard.isLatest(ticket) || selected.value?.id !== offeringId) return
    adminDeliveries.value = res?.data?.items || []
    adminDeliveriesLoaded.value = true
  } catch {
    if (deliveriesGuard.isLatest(ticket)) adminDeliveriesLoaded.value = true
  }
}
function adminExperimentStatus(entry) {
  const key = `${entry.kind}:${entry.id}`
  const del = adminDeliveryMap.value.get(key)
  if (!del) return '未发布至本班'
  if (del.assessment_id) {
    const matched = (entry.assessments || []).find(a => Number(a.id) === Number(del.assessment_id))
    return matched ? `评测 v${matched.version} · 自动评测` : '已绑定自动评测'
  }
  return '人工评分'
}
function openAdminAssessment(entry) {
  assessmentEditor.value = `${entry.kind}:${entry.id}`
  nextTick(() => adminAssessmentPanelRef.value?.scrollIntoView?.({ block: 'start' }))
}
function openPicker(field) {
  if (busy.value || (field === 'students' && !membersReady.value)) return
  // Separate fetch callbacks per picker so assigned teacher and course owner requests stay independent.
  const definitions = {
    assigned: {
      title: '选择本班授课教师',
      label: teacherLabel,
      meta: teacherMeta,
      hideKicker: !auth.isTeacher,
      footerNote: '仅更改当前教学班的负责教师。共享内容负责人不变。',
      searchPlaceholder: '输入完整姓名或账号精确搜索',
      fetchPage: params => client.get('/users', { params: { ...params, role: 'teacher', status_filter: 'active' } }),
    },
    owner: {
      title: '选择共享内容负责人',
      label: teacherLabel,
      meta: teacherMeta,
      hideKicker: !auth.isTeacher,
      footerNote: '仅更改整门共享课程的共享内容负责人。本班授课教师不变。',
      searchPlaceholder: '输入完整姓名或账号精确搜索',
      fetchPage: params => client.get('/users', { params: { ...params, role: 'teacher', status_filter: 'active' } }),
    },
    administrative: {
      title: '从行政班选择学生',
      multiple: true,
      label: row => `${row.major?.name || ''} · ${row.entry_year}级 · ${row.name} · ${row.code}`,
      fetchPage: params => administrativeAPI.listClasses({ ...params, status: 'active' }),
    },
    students: {
      title: '选择补充学生',
      label: studentLabel,
      multiple: true,
      searchPlaceholder: '搜索姓名、学号或账号',
      fetchPage: params => client.get('/users/students', { params: { ...params, scope: 'directory' } }),
      disabledReason: row => members.value.some(member => Number(member.id) === Number(row.id) && member.status === 'active') ? '已在本班' : '',
    },
  }
  const initialSelected = (() => {
    if (field === 'administrative') return chosenClasses.value
    if (field === 'students') return chosenStudents.value
    if (choices.value[field]) return [choices.value[field]]
    if (field === 'owner' && selected.value?.course_owner_id) {
      return [{ id: selected.value.course_owner_id, real_name: selected.value.course_owner_name || `教师 #${selected.value.course_owner_id}` }]
    }
    return []
  })()
  picker.value = { ...definitions[field], field, selected: initialSelected }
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
  if (busy.value || !reason.value.trim()) return
  await run(async () => {
    const payload = { reason: reason.value.trim(), ...(status ? { status } : { teacher_id: Number(assignmentTeacher.value) }) }
    await offeringsAPI.update(selected.value.id, payload)
    const refreshed = (await offeringsAPI.get(selected.value.id)).data
    selected.value = refreshed
    assignmentTeacher.value = refreshed.teacher_id || ''
    choices.value.assigned = refreshed.teacher_id
      ? { id: refreshed.teacher_id, real_name: refreshed.teacher_name || `教师 #${refreshed.teacher_id}` }
      : null
    archiveConfirmOpen.value = false
    notice.value = status === 'archived' ? '教学班已归档，历史数据保留并进入只读状态' : status === 'active' ? '教学班已激活' : '本班授课教师已更新，共享内容负责人不变'
  })
}
async function changeOwner() {
  if (busy.value || !ownerId.value || !reason.value.trim()) return
  await run(async () => {
    await offeringsAPI.owner(selected.value.course_id, { teacher_id: Number(ownerId.value), reason: reason.value.trim() })
    const refreshed = (await offeringsAPI.get(selected.value.id)).data
    selected.value = refreshed
    ownerId.value = ''
    choices.value.owner = null
    ownerConfirmOpen.value = false
    notice.value = '共享课程负责人已更新，本班授课教师不变'
  })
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
function transferDisabled(member) {
  return busy.value || !rosterWritable.value || member.status !== 'active'
}
function askTransfer(student) {
  if (transferDisabled(student)) return
  transferDialog.value = student
  adminTransferTarget.value = ''
  adminTransferReason.value = ''
  error.value = ''
}
function closeTransfer() {
  if (busy.value) return
  transferDialog.value = null
  adminTransferTarget.value = ''
  adminTransferReason.value = ''
  error.value = ''
}
function cancelRemove() {
  if (busy.value) return
  removal.value = null
  removalReason.value = ''
  error.value = ''
}
async function confirmTransfer(payload = {}) {
  const targetId = Number(payload.destination_offering_id ?? adminTransferTarget.value ?? transferTarget.value)
  const text = String(payload.reason ?? adminTransferReason.value ?? '').trim()
  if (busy.value || !rosterWritable.value || !transferDialog.value || !targetId || !text) return
  const student = transferDialog.value
  await run(async () => {
    await offeringsAPI.transfer(selected.value.id, student.id, { destination_offering_id: targetId, reason: text })
    members.value = (await offeringsAPI.students(selected.value.id)).data.items
    transferDialog.value = null
    adminTransferTarget.value = ''
    adminTransferReason.value = ''
    notice.value = '转班完成，原提交和已发布成绩保留原归属；如需调整历史任务归属请前往历史核对'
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
  await run(async () => {
    const [kind, id] = taskKey.value.split(':')
    const result = await offeringsAPI.copyTask(selected.value.id, { kind, source_id: Number(id) })
    notice.value = '班级任务已生成草稿，可继续设置并发布'
    router.push(areaPath(`/${kind === 'exam' ? 'exams' : 'assignments'}/${result.data.id}/edit`))
  })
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
    if (auth.isAdmin) loadAdminDeliveries()
  })
}
const backLocation = computed(() => {
  const base = areaPath('/offerings')
  const candidate = safeInternalPath(route.query?.return_to)
  if (candidate && (candidate === base || candidate.startsWith(`${base}?`))) {
    return candidate
  }
  return base
})
function goBack() {
  router.push(backLocation.value)
}

watch(activeSection, section => {
  if (auth.isAdmin && section === 'tasks' && !adminDeliveriesLoaded.value && selected.value) {
    loadAdminDeliveries()
  }
})
watch(() => route.params.id, load, { immediate: true })
onBeforeUnmount(() => {
  selectionGuard.invalidate()
  rosterGuard.invalidate()
  deliveryGuard.invalidate()
  deliveriesGuard.invalidate()
})
</script>

<template>
  <AppLayout content-mode="workspace">
    <div class="offering-detail-page" :class="auth.isTeacher ? 'offering-detail-page--teacher ta-page' : 'offering-detail-page--admin ws-page'">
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
          <button v-else-if="activeSection === 'tasks' && !auth.isStudent" type="button" class="ta-btn ta-btn-primary" :disabled="!rosterWritable || busy" @click="focusCopyTask">复制共享任务</button>
        </div>
      </header>
      <header v-else class="ws-page-head offering-detail-head admin-detail-head">
        <div>
          <button v-if="auth.isAdmin" type="button" class="ws-link admin-back-link" @click="goBack">
            <AppIcon name="back" :size="14" aria-hidden="true" />返回教学班列表
          </button>
          <h1 class="ws-page-title">{{ selected?.class_name || '教学班管理' }}</h1>
          <p v-if="selected" class="ws-page-sub">
            <span>{{ selected.course_title }}</span>
            <span class="ws-muted" aria-hidden="true">/</span>
            <span>{{ selected.class_name || selected.name }}</span>
            <template v-if="selected.code">
              <span class="ws-muted" aria-hidden="true">·</span>
              <span class="ws-mono">{{ selected.code }}</span>
            </template>
            <template v-if="selected.term_name">
              <span class="ws-muted" aria-hidden="true">/</span>
              <span>{{ selected.term_name }}</span>
            </template>
            <span v-if="readonlyText(selected)" class="ws-badge is-warning">{{ readonlyText(selected) }}</span>
          </p>
          <p v-else class="ws-page-sub">统一维护学生名单、教学任务、授课设置与历史归属。</p>
        </div>
        <div v-if="selected" class="ws-page-actions">
          <RouterLink
            class="ws-btn"
            :to="areaPath(`/courses/${selected.course_id}/manage?tab=materials&offering_id=${selected.id}`)"
          >
            课程资料
          </RouterLink>
          <RouterLink
            class="ws-btn"
            :to="areaPath(`/courses/${selected.course_id}/manage?tab=grades&offering_id=${selected.id}`)"
          >
            成绩管理
          </RouterLink>
          <RouterLink
            v-if="auth.isStudent"
            class="ws-btn ws-btn-primary"
            :to="areaPath(`/courses/${selected.course_id}?offering_id=${selected.id}`)"
          >
            进入课程
          </RouterLink>
        </div>
      </header>

      <div v-if="loading" class="panel detail-loading" aria-label="正在加载教学班"><span></span><span></span><span></span></div>
      <section v-else-if="error && !selected" class="panel detail-error" role="alert"><div><h2>教学班加载失败</h2><p>{{ error }}</p></div><button type="button" class="btn btn-secondary" @click="load">重新加载</button></section>

      <template v-else-if="selected">
        <div v-if="error && !removal && !transferDialog && !archiveConfirmOpen && !ownerConfirmOpen" role="alert" class="feedback feedback-error"><AppIcon name="warning" :size="17" /><span>{{ error }}</span></div>
        <div v-if="notice" role="status" class="feedback feedback-notice"><AppIcon name="check" :size="17" /><span>{{ notice }}</span></div>

        <!-- 教师端工作区：保持原有结构、类名与事件完全不变。 -->
        <section v-if="auth.isTeacher" class="ta-panel teacher-workspace-panel" aria-label="教学班管理工作区">
          <div class="teacher-workspace-top">
            <nav class="ta-tabs teacher-workspace-tabs" :aria-label="`${selected.class_name || selected.name || '教学班'}管理分区`">
              <button type="button" class="ta-tab" :class="{ 'is-active': activeSection === 'roster' }" @click="activeSection = 'roster'">学生名单<span class="count">{{ activeMemberCount }}</span></button>
              <button v-if="!auth.isStudent" type="button" class="ta-tab" :class="{ 'is-active': activeSection === 'tasks' }" @click="activeSection = 'tasks'">教学任务</button>
            </nav>
            <div class="workspace-links teacher-workspace-links">
              <RouterLink class="ta-link" :to="areaPath(`/materials?course_id=${selected.course_id}&offering_id=${selected.id}`)">课程资料</RouterLink>
              <RouterLink class="ta-link" :to="areaPath(`/courses/${selected.course_id}/manage?tab=grades&offering_id=${selected.id}`)">成绩管理</RouterLink>
              <span class="workspace-teacher"><AppIcon name="user" :size="14" />{{ selected.teacher_name || '待分配教师' }}</span>
            </div>
          </div>
          <div v-if="readonlyDescriptor" class="ta-alert is-warning readonly-banner" role="status"><AppIcon name="lock" :size="16" /><div><strong>{{ readonlyDescriptor.title }}</strong><p>{{ readonlyDescriptor.banner }}</p></div></div>
          <label v-if="!auth.isStudent" class="ta-field teacher-audit-reason"><span>操作与变更原因</span><input v-model="reason" class="ta-input" placeholder="授权、转班或负责人变更原因" maxlength="500" :disabled="busy || !rosterWritable" /><small class="ta-help">名单加入、移出或转班需填写原因，作为审计依据。</small></label>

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
                <table class="ds-table member-table" :class="{ 'ta-table': auth.isTeacher }"><thead><tr><th>学号</th><th>姓名</th><th>名单状态</th><th v-if="!auth.isStudent" class="member-actions-head">操作</th></tr></thead><tbody><tr v-for="m in filteredMembers" :key="m.id"><td class="mono">{{ m.student_no || '—' }}</td><td><span class="member-name"><span class="teacher-avatar" aria-hidden="true">{{ m.real_name.slice(0, 1) }}</span><strong>{{ m.real_name }}</strong></span></td><td><span class="badge" :class="m.status === 'active' ? 'badge-success' : 'badge-neutral'">{{ memberStatusLabel(m.status) }}</span></td><td v-if="!auth.isStudent" class="member-actions"><button v-if="auth.isTeacher" type="button" class="btn btn-ghost btn-sm" :disabled="busy" @click="openMemberDetail(m)">查看</button><button type="button" class="btn btn-ghost btn-sm" :disabled="transferDisabled(m)" @click="askTransfer(m)">转班</button><button type="button" class="btn btn-ghost btn-sm danger-action" :disabled="busy || !rosterWritable || m.status !== 'active'" @click="askRemove(m)">移出课程</button></td></tr><tr v-if="!filteredMembers.length"><td :colspan="!auth.isStudent ? 4 : 3" class="empty-cell">{{ memberQuery || memberStatusFilter ? '没有匹配的学生' : '当前还没有课程名单记录' }}</td></tr></tbody></table>
              </div>
              <p v-if="!auth.isStudent" class="member-help"><AppIcon name="info" :size="13" />转班前请选择目标教学班并填写原因；移出学生不会删除历史提交与成绩。</p>
            </section>
          </div>

          <div v-if="!auth.isStudent" v-show="activeSection === 'tasks'" class="workspace-section task-section">
            <div v-if="!rosterWritable" class="ta-empty readonly-tasks-empty">
              <strong>{{ readonlyDescriptor?.tasksTitle || '当前教学班处于只读状态' }}</strong>
              <p>{{ readonlyDescriptor?.tasksBody || '当前暂不可复制共享任务或发布本班实验。' }}</p>
            </div>
            <template v-else>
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
            </template>
          </div>

        </section>

        <!-- 管理员端 AD22–AD26 编排工作区（及学生只读回退）。 -->
        <section v-else class="admin-detail-workspace" aria-label="教学班管理工作区">
          <nav class="ws-tabs admin-detail-tabs" :aria-label="`${selected.class_name || selected.name || '教学班'}管理分区`">
            <button type="button" class="ws-tab" :class="{ 'is-active': activeSection === 'roster' }" @click="activeSection = 'roster'">
              学生名单<span class="admin-tab-count">{{ activeMemberCount }}</span>
            </button>
            <button v-if="!auth.isStudent" type="button" class="ws-tab" :class="{ 'is-active': activeSection === 'tasks' }" @click="activeSection = 'tasks'">
              教学任务
            </button>
            <button v-if="auth.isAdmin" type="button" class="ws-tab" :class="{ 'is-active': activeSection === 'settings' }" @click="activeSection = 'settings'">
              授课设置
            </button>
            <button v-if="auth.isAdmin" type="button" class="ws-tab" :class="{ 'is-active': activeSection === 'history' }" @click="activeSection = 'history'">
              历史核对<span v-if="historyReview.items.length + historyReview.tasks.length" class="admin-tab-count">{{ historyReview.items.length + historyReview.tasks.length }}</span>
            </button>
          </nav>

          <div v-if="readonlyDescriptor" class="ws-alert is-warning admin-readonly-alert" role="status">
            <strong>{{ readonlyDescriptor.title }}</strong>：{{ readonlyDescriptor.banner }}
            <button
              v-if="readonlyDescriptor.canActivate && activeSection !== 'settings'"
              type="button"
              class="ws-link admin-activate-jump"
              @click="activeSection = 'settings'"
            >
              前往授课设置激活
            </button>
          </div>

          <!-- AD22: 学生名单 -->
          <div v-show="activeSection === 'roster'" class="admin-section">
            <div class="ws-toolbar admin-roster-bar">
              <template v-if="auth.isAdmin">
                <button
                  type="button"
                  class="ws-btn"
                  aria-label="从行政班选择学生"
                  :disabled="busy || !membersReady || !rosterWritable"
                  @click="openPicker('administrative')"
                >
                  {{ chosenClasses.length ? `已选 ${chosenClasses.length} 个行政班` : '选择行政班' }}
                </button>
                <button
                  type="button"
                  class="ws-btn"
                  aria-label="选择补充学生"
                  :disabled="busy || !membersReady || !rosterWritable"
                  @click="openPicker('students')"
                >
                  {{ memberIds.length ? `已选 ${memberIds.length} 位学生` : '选择学生' }}
                </button>
                <button
                  type="button"
                  class="ws-btn ws-btn-primary"
                  :disabled="busy || !membersReady || (!memberIds.length && !chosenClasses.length) || !rosterWritable"
                  @click="previewMembers"
                >
                  预览课程名单
                </button>
              </template>

              <label class="admin-searchbox ws-toolbar-end">
                <AppIcon name="search" :size="16" aria-hidden="true" />
                <input
                  :value="memberSearchDraft"
                  type="search"
                  placeholder="按学号或姓名查找"
                  aria-label="搜索课程名单"
                  @input="onAdminMemberSearchInput"
                  @compositionstart="onAdminMemberCompositionStart"
                  @compositionend="onAdminMemberCompositionEnd"
                />
                <button
                  v-if="memberSearchDraft"
                  type="button"
                  class="admin-search-clear"
                  aria-label="清空名单搜索"
                  @click="clearAdminMemberSearch"
                >
                  <AppIcon name="close" :size="13" aria-hidden="true" />
                </button>
              </label>
            </div>

            <div v-if="auth.isAdmin && (chosenClasses.length || chosenStudents.length)" class="admin-pending-picks">
              <div v-if="chosenClasses.length" class="selection-tags">
                <span v-for="c in chosenClasses" :key="c.id">{{ c.name }} · {{ c.code }}</span>
              </div>
              <ul v-if="chosenStudents.length" class="chosen-students">
                <li v-for="s in chosenStudents" :key="s.id">{{ studentLabel(s) }}</li>
              </ul>
            </div>

            <section v-if="auth.isAdmin && rosterPreview" class="roster-preview admin-roster-preview" aria-label="名单变更预览">
              <div class="preview-head">
                <div>
                  <h3>确认本次名单变更</h3>
                  <p>请核对学生及冲突，确认后立即加入课程名单。</p>
                </div>
                <button type="button" class="ws-icon-btn" aria-label="关闭名单预览" @click="rosterPreview = null">
                  <AppIcon name="close" :size="16" aria-hidden="true" />
                </button>
              </div>
              <div class="preview-stats">
                <span>选择 <strong class="ws-mono">{{ rosterPreview.summary.selected }}</strong></span>
                <span class="is-active-tone">新增 <strong class="ws-mono">{{ rosterPreview.summary.add }}</strong></span>
                <span>已在班 <strong class="ws-mono">{{ rosterPreview.summary.already_present }}</strong></span>
                <span :class="{ 'is-danger-tone': rosterPreview.summary.conflicts }">冲突 <strong class="ws-mono">{{ rosterPreview.summary.conflicts }}</strong></span>
              </div>
              <ul>
                <li v-for="item in rosterPreview.items" :key="item.student_id">
                  <span class="ws-mono">{{ item.student_no }}</span>
                  <strong>{{ item.real_name }}</strong>
                  <span>{{ item.message || (item.action === 'add' ? '将加入' : '已在班') }}</span>
                </li>
              </ul>
              <div class="admin-preview-confirm">
                <div class="ws-field admin-preview-reason">
                  <label for="admin-roster-reason">操作与变更原因 <span class="req-mark" aria-hidden="true">*</span></label>
                  <input
                    id="admin-roster-reason"
                    v-model="reason"
                    class="ws-input"
                    placeholder="授权、转班或负责人变更原因"
                    maxlength="500"
                    :disabled="busy"
                  />
                </div>
                <button
                  type="button"
                  class="ws-btn ws-btn-primary"
                  :disabled="busy || !reason.trim() || rosterPreview.summary.conflicts > 0"
                  @click="addMembers"
                >
                  确认加入课程名单
                </button>
              </div>
            </section>

            <div class="ws-table-wrap">
              <table class="ws-table is-stackable">
                <thead>
                  <tr>
                    <th scope="col">学生</th>
                    <th v-if="hasAdminClassColumn" scope="col">行政班</th>
                    <th scope="col">状态</th>
                    <th v-if="auth.isAdmin" scope="col" class="is-actions">操作</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="m in pagedAdminMembers" :key="m.id">
                    <td data-label="学生">
                      <div class="admin-student-cell">
                        <strong>{{ m.real_name }}</strong>
                        <small class="ws-mono">{{ m.student_no || '—' }}</small>
                      </div>
                    </td>
                    <td v-if="hasAdminClassColumn" data-label="行政班">
                      {{ m.administrative_class_name || m.administrative_class?.name || '—' }}
                    </td>
                    <td data-label="状态">
                      <span class="admin-status-text" :class="m.status === 'active' ? 'is-active' : 'is-muted'">
                        {{ memberStatusLabel(m.status) }}
                      </span>
                    </td>
                    <td v-if="auth.isAdmin" data-label="操作" class="is-actions">
                      <div class="admin-row-actions">
                        <button
                          type="button"
                          class="ws-link"
                          :disabled="transferDisabled(m)"
                          @click="askTransfer(m)"
                        >
                          转班
                        </button>
                        <button
                          type="button"
                          class="ws-link is-danger"
                          :disabled="busy || !rosterWritable || m.status !== 'active'"
                          @click="askRemove(m)"
                        >
                          移出课程
                        </button>
                      </div>
                    </td>
                  </tr>
                  <tr v-if="!pagedAdminMembers.length">
                    <td :colspan="2 + (hasAdminClassColumn ? 1 : 0) + (auth.isAdmin ? 1 : 0)" class="empty-cell">
                      {{ memberQuery ? '没有匹配的学生' : '当前还没有课程名单记录' }}
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>

            <WsPagination
              v-if="filteredMembers.length > 0"
              v-model:page="memberPage"
              v-model:page-size="memberPageSize"
              :total="filteredMembers.length"
              :page-size-options="[10, 20, 50, 100]"
              aria-label="学生名单分页"
            />

            <p v-if="auth.isAdmin" class="ws-help admin-roster-note">
              行政班仅用于选人；加入后课程名单独立维护，行政转班不影响课程归属。移出或转班均不会删除历史提交与成绩。
            </p>
          </div>

          <!-- AD24: 教学任务与本班实验 -->
          <div v-if="!auth.isStudent" v-show="activeSection === 'tasks'" class="admin-section">
            <div v-if="!rosterWritable" class="ws-empty">
              <strong>{{ readonlyDescriptor?.tasksTitle || '当前教学班处于只读状态' }}</strong>
              <p>{{ readonlyDescriptor?.tasksBody || '当前暂不可复制共享任务或发布本班实验。' }}</p>
              <button
                v-if="readonlyDescriptor?.canActivate"
                type="button"
                class="ws-btn ws-btn-primary ws-btn-sm"
                @click="activeSection = 'settings'"
              >
                前往授课设置确认并激活
              </button>
            </div>
            <div v-else class="admin-two-col admin-tasks-split">
              <div class="admin-col-main">
                <section class="admin-block">
                  <h2 class="ws-section-title">复制共享任务</h2>
                  <div class="ws-field admin-task-field">
                    <label for="admin-task-template">任务模板</label>
                    <select id="admin-task-template" v-model="taskKey" class="admin-select">
                      <option value="">请选择作业或考试模板</option>
                      <option v-for="t in templates.tasks" :key="`${t.kind}:${t.id}`" :value="`${t.kind}:${t.id}`">
                        {{ t.kind === 'exam' ? '考试' : '作业' }} / {{ t.title }}
                      </option>
                    </select>
                  </div>
                  <div>
                    <button type="button" class="ws-btn" :disabled="busy || !taskKey" @click="copyTask">
                      复制成班级草稿
                    </button>
                  </div>
                </section>

                <hr class="ws-divider" />

                <section class="admin-block">
                  <h2 class="ws-section-title">发布本班实验</h2>
                  <div class="task-form-grid admin-task-grid">
                    <div class="ws-field task-template">
                      <label for="admin-exp-template">实验模板</label>
                      <select id="admin-exp-template" v-model="experimentKey" class="admin-select" :disabled="busy || bindingSaving">
                        <option value="">请选择实验模板</option>
                        <option v-for="e in templates.experiments" :key="`${e.kind}:${e.id}`" :value="`${e.kind}:${e.id}`">
                          {{ e.title }}
                        </option>
                      </select>
                    </div>
                    <div class="ws-field">
                      <label for="admin-exp-assessment">评测版本</label>
                      <select id="admin-exp-assessment" v-model="assessmentId" class="admin-select" :disabled="releaseLocked">
                        <option value="">人工评分</option>
                        <option v-if="assessmentId && !assessmentOptions.some(a => a.id === assessmentId)" :value="assessmentId" disabled>
                          原评测版本（已不可选）
                        </option>
                        <option v-for="a in assessmentOptions" :key="a.id" :value="a.id">
                          第 {{ a.version }} 版 · 自动评测
                        </option>
                      </select>
                    </div>
                    <div class="ws-field">
                      <label for="admin-exp-opens">开放时间</label>
                      <input id="admin-exp-opens" v-model="opensAt" class="ws-input" type="datetime-local" :disabled="releaseLocked" />
                    </div>
                    <div class="ws-field">
                      <label for="admin-exp-deadline">截止时间</label>
                      <input id="admin-exp-deadline" v-model="deadline" class="ws-input" type="datetime-local" :disabled="releaseLocked" />
                    </div>
                    <p v-if="deliveryError" role="alert" class="ws-alert is-danger task-binding">
                      读取本班实验设置失败，请重新加载后再发布。
                      <button type="button" class="ws-link" style="margin-left:8px" @click="loadDelivery">重试</button>
                    </p>
                    <p v-else-if="deliveryLoading" role="status" class="ws-help task-binding">正在读取本班实验设置…</p>
                    <template v-else-if="experimentKey">
                      <p class="ws-help task-binding">
                        提交截止 {{ deadline ? formatDateTime(new Date(deadline).toISOString()) + '（本班设置）' : sharedDeadline ? formatDateTime(sharedDeadline) + '（共享实验设置）' : '未设置' }}
                      </p>
                      <p v-if="!bindingReady" role="status" class="ws-help task-binding">正在读取本班计分归属…</p>
                      <div v-show="bindingReady" :key="experimentKey" class="task-binding">
                        <GradebookBindingField
                          v-model="experimentBinding"
                          kind="experiment"
                          :source="experimentKey"
                          :offering-id="selected.id"
                          default-key="labs"
                          :published="delivery?.status === 'published'"
                          :disabled="busy || !bindingReady"
                          @ready="bindingReady = true"
                          @load-error="deliveryError = true"
                          @saving="bindingSaving = $event"
                        />
                      </div>
                    </template>
                    <div class="task-submit admin-task-submit">
                      <button type="button" class="ws-btn ws-btn-primary" :disabled="!canRelease" @click="release">
                        发布本班实验
                      </button>
                    </div>
                  </div>
                </section>

                <div v-if="selectedExperiment" ref="adminAssessmentPanelRef" class="admin-assessment-panels">
                  <hr class="ws-divider" />
                  <h3 class="admin-sub-heading">{{ selectedExperiment.title }} · 评分配置与按版本检查</h3>
                  <LabAssessmentPanel
                    :key="`${selected.id}:${assessmentEditor}`"
                    :offering-id="selected.id"
                    :kind="selectedExperiment.kind"
                    :entry-id="selectedExperiment.id"
                    :cells="selectedExperiment.cells"
                    :environment-id="selectedExperiment.environment_version_id"
                    :save-template="saveSharedTemplate"
                    :template-signature="String(selectedExperiment.template_version_id)"
                  />
                  <StageClassProgressPanel
                    :key="'progress:' + selected.id + ':' + assessmentEditor"
                    :offering-id="selected.id"
                    :kind="selectedExperiment.kind"
                    :entry-id="selectedExperiment.id"
                  />
                </div>
              </div>

              <aside class="admin-col-side">
                <h2 class="ws-section-title">本班实验评分</h2>
                <ul v-if="templates.experiments.length" class="admin-exp-list">
                  <li
                    v-for="entry in templates.experiments"
                    :key="`${entry.kind}:${entry.id}`"
                    :class="{ 'is-selected': assessmentEditor === `${entry.kind}:${entry.id}` }"
                  >
                    <div class="admin-exp-copy">
                      <strong>{{ entry.title }}</strong>
                      <span>{{ adminExperimentStatus(entry) }}</span>
                    </div>
                    <button type="button" class="ws-link" @click="openAdminAssessment(entry)">查看配置</button>
                  </li>
                </ul>
                <p v-else class="ws-help" style="margin-top:12px">当前课程暂无可用实验模板。</p>

                <div class="admin-regrade-note">
                  <h3>重评范围</h3>
                  <p>调整评分标准后，需单独确认版本与重评范围，默认不影响已有历史提交。</p>
                </div>
              </aside>
            </div>
          </div>

          <!-- AD25 & AD73: 授课设置与授权 -->
          <div v-if="auth.isAdmin" v-show="activeSection === 'settings'" class="admin-section admin-settings-section">
            <div v-if="selectedTermClosed" class="ws-alert is-warning" role="status">
              当前学期已关闭，教学班处于只读状态，不能变更授课教师、归档或激活。
            </div>
            <div class="ws-field">
              <label for="admin-settings-reason">操作原因 <span class="req-mark" aria-hidden="true">*</span></label>
              <textarea
                id="admin-settings-reason"
                v-model="reason"
                class="ws-textarea"
                rows="3"
                maxlength="500"
                :disabled="busy"
                placeholder="例如：本学期授课教师调整。"
              ></textarea>
            </div>

            <div class="admin-two-col admin-settings-split">
              <div class="admin-col-main">
                <section class="admin-block">
                  <h2 class="ws-section-title">本班授课教师</h2>
                  <div class="ws-field">
                    <label>负责教师</label>
                    <button
                      type="button"
                      class="ws-select-trigger admin-picker-btn"
                      aria-label="选择负责教师"
                      :disabled="busy || !canChangeOfferingTeacher"
                      @click="openPicker('assigned')"
                    >
                      <span>{{ choiceText('assigned') }}</span>
                      <AppIcon name="chevron-down" :size="16" aria-hidden="true" />
                    </button>
                    <p v-if="hasPendingTeacherChange" class="ws-help">
                      已选择新授课教师，点击下方“变更授课教师”后生效，仅影响本教学班。
                    </p>
                  </div>
                  <div>
                    <button
                      type="button"
                      class="ws-btn"
                      :disabled="busy || !canChangeOfferingTeacher || !reason.trim() || !assignmentTeacher"
                      @click="update()"
                    >
                      变更授课教师
                    </button>
                  </div>
                </section>

                <hr class="ws-divider" />

                <section class="admin-block">
                  <div class="admin-status-head">
                    <h3>教学班状态</h3>
                    <span class="admin-status-text" :class="statusTone(selected.status)">{{ statusLabel(selected.status) }}</span>
                  </div>
                  <p class="ws-help">
                    {{ selected.status === 'active' ? '归档后保留历史数据，教学班进入只读状态。' : '激活后教师可继续安排任务与维护学生名单。' }}
                  </p>
                  <div>
                    <button
                      v-if="selected.status === 'active'"
                      type="button"
                      class="ws-btn"
                      :disabled="busy || !canChangeOfferingStatus || selected.read_only || !reason.trim()"
                      @click="error = ''; archiveConfirmOpen = true"
                    >
                      归档教学班
                    </button>
                    <button
                      v-else
                      type="button"
                      class="ws-btn ws-btn-primary"
                      :disabled="busy || !canChangeOfferingStatus || !reason.trim()"
                      @click="update('active')"
                    >
                      确认并激活
                    </button>
                  </div>
                </section>
              </div>

              <aside class="admin-col-side">
                <section class="admin-block">
                  <h2 class="ws-section-title">共享内容负责人</h2>
                  <div class="ws-field">
                    <label>课程负责人</label>
                    <button
                      type="button"
                      class="ws-select-trigger admin-picker-btn"
                      aria-label="选择共享内容负责人"
                      :disabled="busy"
                      @click="openPicker('owner')"
                    >
                      <span>{{ ownerDisplayText }}</span>
                      <AppIcon name="chevron-down" :size="16" aria-hidden="true" />
                    </button>
                    <p v-if="hasPendingOwnerChange" class="ws-help">
                      已选择新课程负责人，需核对授权范围并确认后才写入。
                    </p>
                  </div>

                  <div class="ws-alert is-warning">
                    负责人变更作用于整门共享课程，不会同时变更本班授课教师。
                  </div>

                  <div>
                    <button
                      type="button"
                      class="ws-btn"
                      :disabled="busy || !hasPendingOwnerChange || !reason.trim()"
                      @click="error = ''; ownerConfirmOpen = true"
                    >
                      核对课程授权
                    </button>
                  </div>
                </section>
              </aside>
            </div>
          </div>

          <!-- AD26: 转班后的历史核对 -->
          <div v-if="auth.isAdmin" v-show="activeSection === 'history'" class="admin-section history-review">
            <div class="ws-alert" :class="unmatchedHistoryCount > 0 ? 'is-warning' : 'is-info'" role="status">
              <template v-if="unmatchedHistoryCount > 0">
                还有 {{ unmatchedHistoryCount }} 条记录需先核对名单。历史提交与评分版本将保留。
              </template>
              <template v-else>
                本页用于核对转班后的教学历史归属与成绩转入（与旧行政班学籍映射相互独立）。原提交和评分版本保留。
              </template>
            </div>

            <div v-if="historyReview.items.length || historyReview.tasks.length" class="ws-table-wrap">
              <table class="ws-table is-stackable">
                <thead>
                  <tr>
                    <th scope="col">记录</th>
                    <th scope="col">学生 / 参与人数</th>
                    <th scope="col">核对条件</th>
                    <th scope="col" class="is-actions">操作</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="item in historyReview.items" :key="`record-${item.id}`">
                    <td data-label="记录">
                      <div class="admin-student-cell">
                        <strong>实验 · {{ item.title }}</strong>
                        <small class="ws-muted">
                          模板 v{{ item.template_version_id }}
                          <template v-if="item.source_offering_id"> · 来自 {{ sourceOfferingLabel(item.source_offering_id) }}</template>
                        </small>
                      </div>
                    </td>
                    <td data-label="学生 / 参与人数">
                      <div class="admin-student-cell">
                        <span>{{ item.student_name }}</span>
                        <small class="ws-mono">{{ item.student_no }}</small>
                      </div>
                    </td>
                    <td data-label="核对条件">
                      <span class="admin-status-text" :class="item.can_confirm ? 'is-active' : 'is-warn'">
                        {{ item.can_confirm ? '名单已核对' : '先核对名单' }}
                      </span>
                    </td>
                    <td data-label="操作" class="is-actions">
                      <div class="admin-row-actions">
                        <button v-if="!item.can_confirm" type="button" class="ws-link" @click="activeSection = 'roster'">
                          查看名单
                        </button>
                        <button
                          type="button"
                          class="ws-link"
                          :disabled="busy || !reason.trim() || !item.can_confirm || !rosterWritable"
                          @click="confirmHistory(item)"
                        >
                          {{ item.source_offering_id ? '明确转入历史实验成绩' : '确认实验归属' }}
                        </button>
                      </div>
                    </td>
                  </tr>
                  <tr v-for="item in historyReview.tasks" :key="`${item.kind}-${item.id}`">
                    <td data-label="记录">
                      <strong>{{ item.kind === 'exam' ? '考试' : '作业' }} · {{ item.title }}</strong>
                    </td>
                    <td data-label="学生 / 参与人数" class="is-numeric">{{ item.participants }} 人</td>
                    <td data-label="核对条件">
                      <span class="admin-status-text" :class="item.can_confirm ? 'is-active' : 'is-warn'">
                        {{ item.can_confirm ? '名单已核对' : `${item.unmatched} 人未归属本班` }}
                      </span>
                    </td>
                    <td data-label="操作" class="is-actions">
                      <div class="admin-row-actions">
                        <button v-if="!item.can_confirm" type="button" class="ws-link" @click="activeSection = 'roster'">
                          查看名单
                        </button>
                        <button
                          type="button"
                          class="ws-link"
                          :disabled="busy || !reason.trim() || !item.can_confirm || !rosterWritable"
                          @click="confirmHistory(item, 'task')"
                        >
                          确认整项任务归属
                        </button>
                      </div>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
            <div v-else class="ws-empty history-empty">
              <AppIcon name="check" :size="20" aria-hidden="true" />
              <strong>当前页没有待核对的历史数据</strong>
              <p>新的转班或历史归属记录会显示在这里。</p>
            </div>

            <div class="history-pagination">
              <button type="button" class="ws-btn ws-btn-sm" :disabled="busy || historyPage <= 1" @click="changeHistoryPage(-1)">
                上一页
              </button>
              <span class="ws-muted">第 {{ historyPage }} 页</span>
              <button
                type="button"
                class="ws-btn ws-btn-sm"
                :disabled="busy || (historyPage * 20 >= Math.max(historyReview.total || 0, ...Object.values(historyReview.task_totals || {})))"
                @click="changeHistoryPage(1)"
              >
                下一页
              </button>
            </div>

            <div class="ws-field">
              <label for="admin-history-reason">操作原因 <span class="req-mark" aria-hidden="true">*</span></label>
              <textarea
                id="admin-history-reason"
                v-model="reason"
                class="ws-textarea"
                rows="3"
                maxlength="500"
                :disabled="busy"
                placeholder="例如：本学期转班记录核对。"
              ></textarea>
            </div>

            <p class="ws-help">
              确认前请核对实验模板与评测版本；若两班模板或评测版本不匹配，系统将阻止直接转分，原有官方成绩快照不会被自动改写。如需核对旧行政班学籍映射，请前往
              <RouterLink :to="{ path: areaPath('/academics'), query: { tab: 'migration' } }" class="ws-link">旧数据归属核对</RouterLink>。
            </p>
          </div>
        </section>
      </template>
    </div>

    <!-- 管理员：移出课程确认 -->
    <WsDialog
      v-if="!auth.isTeacher"
      :model-value="!!removal"
      title="确认移出课程名单"
      size="confirm"
      danger
      :busy="busy"
      :close-on-backdrop="!busy"
      @update:model-value="val => { if (!val) cancelRemove() }"
    >
      <div v-if="removal" class="roster-dialog admin-dialog-inner">
        <div class="admin-dialog-identity">
          <strong>{{ removal.real_name }}</strong>
          <span class="ws-mono">{{ removal.student_no || '无学号' }}</span>
        </div>
        <p class="ws-help">仅移出当前课程教学班。行政班归属、历史提交和成绩保留；进行中的考试会阻止移出。</p>
        <form id="remove-member-form" class="admin-dialog-form" @submit.prevent="removeMember">
          <div class="ws-field">
            <label for="admin-remove-reason">移出原因 <span class="req-mark" aria-hidden="true">*</span></label>
            <input
              id="admin-remove-reason"
              v-model="removalReason"
              class="ws-input"
              required
              maxlength="500"
              :disabled="busy"
              placeholder="请说明移出原因"
            />
          </div>
        </form>
        <p v-if="error" role="alert" class="ws-alert is-danger">{{ error }}</p>
      </div>
      <template #footer>
        <button type="button" class="ws-btn" data-cancel :disabled="busy" @click="cancelRemove">取消</button>
        <button type="submit" form="remove-member-form" class="ws-btn ws-btn-danger" :disabled="busy || !removalReason.trim()">
          {{ busy ? '处理中…' : '确认移出' }}
        </button>
      </template>
    </WsDialog>

    <!-- AD23: 管理员转移教学班确认 -->
    <WsDialog
      v-if="!auth.isTeacher"
      :model-value="!!transferDialog"
      title="转移教学班"
      size="confirm"
      :busy="busy"
      :close-on-backdrop="!busy"
      @update:model-value="val => { if (!val) closeTransfer() }"
    >
      <div v-if="transferDialog" class="admin-transfer-dialog admin-dialog-inner">
        <div class="admin-dialog-identity">
          <strong>{{ transferDialog.real_name }}</strong>
          <span class="ws-mono">{{ transferDialog.student_no || '无学号' }}</span>
        </div>
        <div class="admin-dialog-meta-row">
          <span class="ws-muted">当前教学班</span>
          <span>{{ selected?.class_name || selected?.name }}<template v-if="selected?.code"> · <span class="ws-mono">{{ selected.code }}</span></template></span>
        </div>
        <form id="admin-transfer-member-form" class="admin-dialog-form" @submit.prevent="confirmTransfer()">
          <div class="ws-field">
            <label for="admin-transfer-target">目标教学班 <span class="req-mark" aria-hidden="true">*</span></label>
            <select
              id="admin-transfer-target"
              v-model="adminTransferTarget"
              class="admin-select"
              required
              :disabled="busy || !otherClasses.length"
            >
              <option value="">选择同课程同学期班级</option>
              <option v-for="o in otherClasses" :key="o.id" :value="o.id">
                {{ o.class_name || o.name || o.code }}<template v-if="o.code"> · {{ o.code }}</template>
              </option>
            </select>
            <p v-if="!otherClasses.length" class="ws-help">当前课程与学期没有其他可转入的在用教学班。</p>
          </div>
          <div class="ws-field">
            <label for="admin-transfer-reason">操作原因 <span class="req-mark" aria-hidden="true">*</span></label>
            <textarea
              id="admin-transfer-reason"
              v-model="adminTransferReason"
              class="ws-textarea"
              rows="3"
              required
              maxlength="500"
              :disabled="busy"
              placeholder="例如：按本学期课表调整授课班级。"
            ></textarea>
          </div>
        </form>
        <div class="ws-alert is-warning">
          原提交和已发布成绩保留。转班后请核对历史任务归属，不会自动合并成绩。
        </div>
        <p v-if="error" role="alert" class="ws-alert is-danger">{{ error }}</p>
      </div>
      <template #footer>
        <button type="button" class="ws-btn" data-cancel :disabled="busy" @click="closeTransfer">返回名单</button>
        <button type="submit" form="admin-transfer-member-form" class="ws-btn ws-btn-primary" :disabled="!adminTransferReady">
          {{ busy ? '转班中…' : '确认转班' }}
        </button>
      </template>
    </WsDialog>

    <!-- AD25: 归档教学班危险确认 -->
    <WsDialog
      v-if="auth.isAdmin"
      :model-value="archiveConfirmOpen"
      title="归档教学班"
      size="confirm"
      danger
      :busy="busy"
      :close-on-backdrop="!busy"
      @update:model-value="val => { if (!val && !busy) archiveConfirmOpen = false }"
    >
      <div class="admin-dialog-inner">
        <div class="admin-dialog-identity">
          <strong>{{ selected?.class_name || selected?.name }}</strong>
          <span v-if="selected?.code" class="ws-mono">{{ selected.code }}</span>
        </div>
        <div class="ws-alert is-danger">
          归档后将保留全部历史数据，教学班进入只读状态，不可再维护名单或发布任务。若仍有考试未收卷，系统将阻止归档。
        </div>
        <div class="admin-dialog-meta-row">
          <span class="ws-muted">操作原因</span>
          <span>{{ reason.trim() }}</span>
        </div>
        <p v-if="error" role="alert" class="ws-alert is-danger">{{ error }}</p>
      </div>
      <template #footer>
        <button type="button" class="ws-btn" data-cancel :disabled="busy" @click="archiveConfirmOpen = false">取消</button>
        <button type="button" class="ws-btn ws-btn-danger" :disabled="busy || !reason.trim()" @click="update('archived')">
          {{ busy ? '归档中…' : '确认归档' }}
        </button>
      </template>
    </WsDialog>

    <!-- AD25: 共享内容负责人授权核对 -->
    <WsDialog
      v-if="auth.isAdmin"
      :model-value="ownerConfirmOpen"
      title="核对课程授权"
      size="confirm"
      :busy="busy"
      :close-on-backdrop="!busy"
      @update:model-value="val => { if (!val && !busy) ownerConfirmOpen = false }"
    >
      <div class="admin-dialog-inner">
        <div class="admin-dialog-meta-row">
          <span class="ws-muted">共享课程</span>
          <span>{{ selected?.course_title }}<template v-if="selected?.course_code"> · <span class="ws-mono">{{ selected.course_code }}</span></template></span>
        </div>
        <div class="admin-dialog-meta-row">
          <span class="ws-muted">原负责人</span>
          <span>{{ selected?.course_owner_name || '未记录' }}</span>
        </div>
        <div class="admin-dialog-meta-row">
          <span class="ws-muted">新负责人</span>
          <strong>{{ choices.owner ? teacherLabel(choices.owner) : '' }}</strong>
        </div>
        <div class="admin-dialog-meta-row">
          <span class="ws-muted">操作原因</span>
          <span>{{ reason.trim() }}</span>
        </div>
        <div class="ws-alert is-warning">
          此变更作用于<strong>整门共享课程</strong>的共享内容与模板，不会同时变更当前教学班的授课教师（{{ selected?.teacher_name || '待分配' }}）。
        </div>
        <p v-if="error" role="alert" class="ws-alert is-danger">{{ error }}</p>
      </div>
      <template #footer>
        <button type="button" class="ws-btn" data-cancel :disabled="busy" @click="ownerConfirmOpen = false">取消</button>
        <button type="button" class="ws-btn ws-btn-primary" :disabled="busy || !hasPendingOwnerChange || !reason.trim()" @click="changeOwner">
          {{ busy ? '保存中…' : '确认变更负责人' }}
        </button>
      </template>
    </WsDialog>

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

/* 管理员端 AD22–AD26 编排样式（仅 .offering-detail-page--admin 及管理员弹窗生效）。 */
.offering-detail-page--admin { gap: 18px; }
.offering-detail-page--admin .ws-page-head { margin-bottom: 0; }
.offering-detail-page--admin .feedback { border: 0; border-left: 3px solid; border-radius: var(--ws-radius, 4px); }
.offering-detail-page--admin .feedback-error { border-left-color: var(--ws-danger, #a23e33); background: var(--ws-danger-bg, #faeae6); color: #7a3028; }
.offering-detail-page--admin .feedback-notice { border-left-color: var(--ws-primary, #136548); background: #eef4ef; color: #28483c; }
.admin-detail-workspace { display: grid; gap: 20px; min-width: 0; }
.admin-tab-count { display: inline-grid; place-items: center; min-width: 20px; height: 18px; margin-left: 4px; padding: 0 5px; border-radius: 10px; background: #eef0ec; color: var(--ws-muted, #596862); font-size: 11.5px; font-weight: 500; }
.admin-readonly-alert { margin: 0; }
.admin-section { display: grid; gap: 18px; min-width: 0; }
.admin-roster-bar { gap: 10px; }
.admin-searchbox { display: flex; align-items: center; gap: 8px; width: 256px; max-width: 100%; height: var(--ws-input-h, 40px); padding: 0 10px; border: 1px solid var(--ws-border-strong, #cfd5cf); border-radius: var(--ws-radius, 4px); background: var(--ws-canvas, #fff); color: var(--ws-muted, #596862); }
.admin-searchbox:focus-within { border-color: var(--ws-primary, #136548); box-shadow: 0 0 0 3px rgb(19 101 72 / 12%); }
.admin-searchbox input { flex: 1; min-width: 0; height: 36px; border: 0; outline: 0; padding: 0; background: transparent; color: var(--ws-ink, #222a29); font-size: 14px; }
.admin-search-clear { display: inline-grid; place-items: center; width: 24px; height: 24px; padding: 0; border: 0; border-radius: 4px; background: transparent; color: var(--ws-muted, #596862); }
.admin-pending-picks { display: grid; gap: 8px; }
.admin-roster-preview { margin-top: 0; border: 1px solid var(--ws-border-strong, #cfd5cf); border-left: 3px solid var(--ws-primary, #136548); border-radius: var(--ws-radius, 4px); background: #f4f8f4; }
.admin-roster-preview h3 { margin: 0; font-size: 16px; font-weight: 600; color: var(--ws-ink, #222a29); }
.admin-preview-confirm { display: flex; align-items: flex-end; gap: 12px; flex-wrap: wrap; }
.admin-preview-reason { flex: 1 1 260px; }
.is-active-tone { color: var(--ws-primary, #136548); }
.is-danger-tone { color: var(--ws-danger, #a23e33); }
.admin-student-cell { display: grid; gap: 2px; min-width: 0; }
.admin-student-cell strong { color: var(--ws-ink, #222a29); font-size: 14.5px; font-weight: 600; }
.admin-student-cell small { color: var(--ws-muted, #596862); font-size: 12px; }
.admin-status-text.is-active { color: var(--ws-primary, #136548); font-weight: 500; }
.admin-status-text.is-warn { color: var(--ws-warning, #9a5a16); font-weight: 500; }
.admin-status-text.is-muted { color: var(--ws-muted, #596862); }
.admin-row-actions { display: inline-flex; align-items: center; justify-content: flex-end; gap: 14px; }
.admin-row-actions .ws-link.is-danger { color: var(--ws-danger, #a23e33); }
.admin-row-actions .ws-link:disabled { opacity: 0.45; cursor: not-allowed; text-decoration: none; }
.admin-roster-note { margin: 0; }
.admin-select { width: 100%; height: var(--ws-input-h, 40px); padding: 0 28px 0 12px; border: 1px solid var(--ws-border-strong, #cfd5cf); border-radius: var(--ws-radius, 4px); background: var(--ws-canvas, #fff); color: var(--ws-ink, #222a29); font-size: 14px; outline: none; }
.admin-select:hover:not(:disabled) { border-color: #93a19b; }
.admin-select:focus-visible { border-color: var(--ws-primary, #136548); box-shadow: 0 0 0 3px rgb(19 101 72 / 12%); }
.admin-select:disabled { background: var(--ws-surface-subtle, #f6f6f2); color: var(--ws-muted, #596862); cursor: not-allowed; }
.admin-two-col { display: grid; grid-template-columns: minmax(0, 1.5fr) minmax(280px, 340px); gap: 32px; align-items: start; }
.admin-col-main { display: grid; gap: 18px; min-width: 0; }
.admin-col-side { display: grid; gap: 16px; min-width: 0; padding-left: 28px; border-left: 1px solid var(--ws-border, #e1e4df); }
.admin-block { display: grid; gap: 14px; min-width: 0; }
.admin-task-grid { gap: 16px; }
.admin-task-submit { justify-content: flex-start; padding-top: 4px; }
.admin-sub-heading { margin: 0; font-size: 16px; font-weight: 600; color: var(--ws-ink, #222a29); }
.admin-assessment-panels { display: grid; gap: 16px; }
.admin-exp-list { display: grid; margin: 0; padding: 0; list-style: none; border-top: 1px solid var(--ws-border, #e1e4df); }
.admin-exp-list li { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 12px 0; border-bottom: 1px solid var(--ws-border, #e1e4df); }
.admin-exp-list li.is-selected strong { color: var(--ws-primary, #136548); }
.admin-exp-copy { display: grid; gap: 2px; min-width: 0; }
.admin-exp-copy strong { font-size: 14px; font-weight: 600; color: var(--ws-ink, #222a29); }
.admin-exp-copy span { font-size: 12.5px; color: var(--ws-muted, #596862); }
.admin-regrade-note { display: grid; gap: 6px; padding-top: 8px; }
.admin-regrade-note h3 { margin: 0; font-size: 14px; font-weight: 600; color: var(--ws-ink, #222a29); }
.admin-regrade-note p { margin: 0; color: var(--ws-muted, #596862); font-size: 13px; line-height: 1.6; }
.admin-settings-split { margin-top: 4px; }
.admin-status-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.admin-status-head h3 { margin: 0; font-size: 15px; font-weight: 600; color: var(--ws-ink, #222a29); }
.admin-picker-btn { display: flex; align-items: center; justify-content: space-between; gap: 10px; text-align: left; }
.admin-picker-btn > span { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.admin-picker-btn svg { flex: none; color: var(--ws-muted, #596862); }
.admin-dialog-inner { display: grid; gap: 14px; width: 100%; max-height: none; overflow: visible; border: 0; border-radius: 0; background: transparent; box-shadow: none; }
.admin-dialog-identity { display: grid; gap: 2px; padding-bottom: 12px; border-bottom: 1px solid var(--ws-border, #e1e4df); }
.admin-dialog-identity strong { font-size: 16px; font-weight: 600; color: var(--ws-ink, #222a29); }
.admin-dialog-identity span { color: var(--ws-muted, #596862); font-size: 13px; }
.admin-dialog-meta-row { display: flex; align-items: baseline; justify-content: space-between; gap: 16px; font-size: 13.5px; padding: 4px 0; }
.admin-dialog-form { display: grid; gap: 14px; }
.req-mark { color: var(--ws-danger, #a23e33); }
@media (max-width: 960px) {
  .admin-two-col { grid-template-columns: minmax(0, 1fr); gap: 24px; }
  .admin-col-side { padding-left: 0; padding-top: 20px; border-left: 0; border-top: 1px solid var(--ws-border, #e1e4df); }
}
@media (max-width: 720px) {
  .admin-roster-bar .admin-searchbox { width: 100%; margin-left: 0; }
}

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
.teacher-workspace-panel .member-actions .btn + .btn { margin-left: 4px; }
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

.admin-back-link { display: inline-flex; align-items: center; gap: 6px; margin-bottom: 8px; padding: 0; font-size: 13px; }
.admin-activate-jump { margin-left: 10px; }
.readonly-tasks-empty { display: grid; gap: 8px; justify-items: start; padding: 28px 24px; }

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
