<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import TeacherPagination from '../../components/teacher/TeacherPagination.vue'
import TeacherDialog from '../../components/teacher/ui/TeacherDialog.vue'
import WsSelect from '../../components/workspace/WsSelect.vue'
import WsDialog from '../../components/workspace/WsDialog.vue'
import WsPagination from '../../components/workspace/WsPagination.vue'
import CredentialExportPanel from '../../components/admin/CredentialExportPanel.vue'
import { administrativeAPI } from '../../api/administrative.js'
import { fetchDirectory } from '../../utils/pagination.js'
import { offeringsAPI } from '../../api/offerings.js'
import { usersAPI } from '../../api/users.js'
import { accountAPI, batchKinds, batchStatuses, downloadBlob, errorMessage } from '../../api/accountManagement.js'
import { areaPathForRole } from '../../router/roleHome.js'
import { useAuthStore } from '../../stores/auth.js'
import { formatBytes, formatDateTime, parseApiDateTime } from '../../utils/format.js'

const MAX_FILE_BYTES = 5 * 1024 * 1024

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()
const role = computed(() => auth.role || auth.user?.role || '')
const isTeacher = computed(() => role.value === 'teacher')
const area = (suffix) => areaPathForRole(role.value, suffix)
const batchPath = (id) => area(`/batches/${id}`)
const kind = ref(route.query.administrative_class_id ? 'administrative_class_students' : 'administrative_students')
const classId = ref(route.query.administrative_class_id || '')
const classes = ref([])
const activeClasses = ref([])
const file = ref(null)
const batches = ref([])
const page = ref(1)
const total = ref(0)
const offeringId = ref('')
const offerings = ref([])
const auditEvents = ref([])
const auditPage = ref(1)
const auditTotal = ref(0)
const studentForm = ref({ student_no: '', real_name: '', department: '', administrative_class_id: '', offering_id: '', reason: '' })
const studentBusy = ref(false)
const studentError = ref('')
const studentNotice = ref('')
const classDialogOpen = ref(false)
const classDialogBusy = ref(false)
const classDialogError = ref('')
const classForm = ref({ major_id: '', entry_year: '', code: '', name: '', reason: '' })
const majors = ref([])
const majorsLoading = ref(false)
const busy = ref(false)
const error = ref('')
const resetScope = ref('class')
const resetQuery = ref('')
const resetMode = ref('file')
const resetFile = ref(null)
const resetClassId = ref(route.query.administrative_class_id || '')
const resetReady = computed(() => resetScope.value === 'class' ? !!resetClassId.value : resetMode.value === 'file' ? !!resetFile.value : true)
const teacherTabs = [
  { key: 'create', label: '新建账号' },
  { key: 'import', label: '批量导入' },
  { key: 'reset', label: '批量重置' },
  { key: 'batches', label: '批次记录' },
]
const adminTabs = [
  { key: 'import', label: '名单导入' },
  { key: 'reset', label: '批量重置' },
  { key: 'batches', label: '批次记录' },
  { key: 'create', label: '新建学生' },
]
function resolveInitialTab() {
  const q = route?.query?.tab
  if (teacherTabs.some(tab => tab.key === q)) return q
  return isTeacher.value ? 'create' : 'import'
}
const activeTab = ref(resolveInitialTab())
const policy = ref(null)
const keyNotReady = computed(() => !isTeacher.value && policy.value?.encryption_ready === false)
const lastCreatedStudentId = ref(null)
const adminImportInput = ref(null)
const adminResetInput = ref(null)
const teacherImportInput = ref(null)
const teacherResetInput = ref(null)
const batchesRefreshing = ref(false)
const batchKindFilter = ref('')
const batchStatusFilter = ref('')
const batchSearch = ref('')
const batchSearchApplied = ref('')
let batchComposing = false
let batchPollTimer = null
let disposed = false
let credReqSeq = 0

// AD10 credential download dialog
const credDialogOpen = ref(false)
const credLoading = ref(false)
const credError = ref('')
const credBatch = ref(null)

const adminImportKindOptions = [
  { value: 'administrative_students', label: '学生账号及行政归属' },
  { value: 'administrative_class_students', label: '某行政班学生名单' },
  { value: 'administrative_classes', label: '行政班档案' },
]
const adminResetScopeOptions = [
  { value: 'class', label: '整个行政班' },
  { value: 'filter', label: '全部匹配学生' },
]
const batchKindFilterOptions = [
  { value: '', label: '全部类型' },
  { value: 'administrative_students', label: '学生及行政归属导入' },
  { value: 'administrative_class_students', label: '行政班学生导入' },
  { value: 'administrative_classes', label: '行政班档案导入' },
  { value: 'password_reset', label: '学生密码重置' },
]
const batchStatusFilterOptions = [
  { value: '', label: '全部状态' },
  { value: 'preview', label: '待确认' },
  { value: 'preview_error', label: '预检有误' },
  { value: 'processing', label: '处理中' },
  { value: 'succeeded', label: '已完成' },
  { value: 'partially_succeeded', label: '部分完成' },
  { value: 'failed', label: '执行失败' },
  { value: 'conflict', label: '预检已变化' },
  { value: 'expired', label: '已过期' },
]
const activeClassOptions = computed(() => [
  { value: '', label: activeTab.value === 'create' ? '暂不分班' : '请选择行政班' },
  ...activeClasses.value.map(c => ({ value: String(c.id), label: classLabel(c) })),
])
const allClassOptions = computed(() => [
  { value: '', label: '请选择行政班' },
  ...classes.value.map(c => ({ value: String(c.id), label: adminResetClassLabel(c) })),
])
const majorOptions = computed(() => [
  { value: '', label: majorsLoading.value ? '正在加载专业…' : '请选择专业' },
  ...majors.value.map(m => ({ value: String(m.id), label: m.name })),
])
const selectedResetClass = computed(() => classes.value.find(c => String(c.id) === String(resetClassId.value)) || null)
const adminImportNotice = computed(() => {
  if (kind.value === 'administrative_class_students') return '仅向所选行政班追加学生，不移除原有成员。已有账号的密码不会改变。'
  if (kind.value === 'administrative_classes') return '按专业编码与入学年份批量建档行政班。专业须先在教务管理中建档。'
  return '按表格中的行政班编码核对归属。专业和行政班须先建档，数字编码请使用文本格式。'
})
const adminPreflightHint = computed(() => {
  if (kind.value === 'administrative_classes') return '下一步将逐行检查专业编码、入学年份与行政班编码，暂不创建行政班。'
  return '下一步将逐行检查学号、姓名与行政班信息，暂不创建账号。'
})
const adminTemplateFields = computed(() => {
  if (kind.value === 'administrative_class_students') {
    return [
      { title: '学生信息（3 列）', text: '学号、姓名、院系' },
      { title: '目标归属', text: '绑定至左侧所选的目标行政班' },
      { title: '导入提示', text: '数字编码请使用文本格式。已有账号的密码不会因导入而改变。' },
    ]
  }
  if (kind.value === 'administrative_classes') {
    return [
      { title: '专业与年级（前 2 列）', text: '专业编码、入学年份' },
      { title: '行政班信息（后 2 列）', text: '行政班编码、行政班名称' },
      { title: '导入提示', text: '行政班跨学期延续，不关联课程。行政班编码须全校唯一。' },
    ]
  }
  return [
    { title: '学生信息', text: '学号、姓名、院系' },
    { title: '行政班信息', text: '行政班编码、行政班名称' },
    { title: '专业与年级', text: '专业编码、入学年份' },
    { title: '导入提示', text: '数字编码请使用文本格式。已有账号的密码不会因导入而改变。' },
  ]
})
const adminImportBlocked = computed(() => keyNotReady.value && kind.value !== 'administrative_classes')
const adminPageHeading = computed(() => {
  if (activeTab.value === 'create') return { title: '新建学生', sub: '账号与名单  /  管理员入口' }
  if (activeTab.value === 'reset') return { title: '名单与批次', sub: '学生账号安全操作' }
  if (activeTab.value === 'batches') return { title: '名单与批次', sub: '全校历史操作记录' }
  return { title: '名单与批次', sub: '处理全校学生名单，导入只会追加学生。' }
})
const hasBatchFilters = computed(() => Boolean(batchKindFilter.value || batchStatusFilter.value || batchSearchApplied.value.trim()))
const filteredBatches = computed(() => {
  const kw = batchSearchApplied.value.trim().toLowerCase()
  return batches.value.filter(b => {
    if (batchKindFilter.value && b.kind !== batchKindFilter.value) return false
    if (batchStatusFilter.value) {
      const isErrPreview = b.status === 'preview' && Number(b.summary?.errors) > 0
      if (batchStatusFilter.value === 'preview_error') {
        if (!isErrPreview) return false
      } else if (batchStatusFilter.value === 'preview') {
        if (b.status !== 'preview' || isErrPreview) return false
      } else if (batchStatusFilter.value === 'processing') {
        if (!['queued', 'preparing', 'applying'].includes(b.status)) return false
      } else if (b.status !== batchStatusFilter.value) {
        return false
      }
    }
    if (kw) {
      const hay = `${b.id} ${batchKinds[b.kind] || ''} ${batchScopeText(b)} ${b.reason || ''}`.toLowerCase()
      if (!hay.includes(kw)) return false
    }
    return true
  })
})
const earliestCredExpiry = computed(() => {
  const list = (credBatch.value?.credentials || []).filter(item => item.available && item.export_expires_at)
  if (!list.length) return ''
  return list.map(item => item.export_expires_at).sort()[0]
})
// 教师只能把新账号加入自己的教学班：仅 active 且非只读的教学班可选。
const offeringChoices = computed(() => offerings.value.filter(item => item.status === 'active' && !item.read_only))
const canCreateStudent = computed(() => [studentForm.value.student_no, studentForm.value.real_name, studentForm.value.reason,
  ...(isTeacher.value ? [studentForm.value.administrative_class_id] : [])].every(value => String(value ?? '').trim()))
const classDialogReady = computed(() => [classForm.value.major_id, classForm.value.entry_year, classForm.value.code, classForm.value.name, classForm.value.reason].every(value => String(value ?? '').trim()))
const actorRoles = { admin: '管理员', teacher: '教师', student: '学生' }
// 审计动作用中文展示，原始 action 保留在 title 中便于追溯。
const actionLabels = {
  'user.create': '创建学生账号',
  'user.update': '更新用户资料',
  'user.status_update': '变更账号状态',
  'user.department_fill': '补全院系',
  'offering.create': '创建课程教学班',
  'administrative_class.create': '创建行政班',
  'administrative_class.assign': '分配行政班',
  'offering.students.add': '加入课程名单',
  'offering.student.remove': '移出课程名单',
  'offering.student.transfer': '课程转班',
  'password.reset': '重置账号密码',
  'password.cli_reset': '重置账号密码',
  'credential.export': '导出临时凭据',
  'batch.confirm': '确认批次',
  'batch.complete': '批次完成',
  'account_policy.update': '更新账号策略',
  'gradebook.bind': '绑定成绩册',
  'gradebook.configure': '保存计分设置',
  'gradebook.publish': '发布成绩簿',
  'gradebook.archive': '归档成绩簿',
  'offering.task.copy': '复制教学任务',
  'offering.experiment.release': '发布本班实验',
  'offering.update': '更新授课安排',
  'class.members_change': '调整班级成员',
  'roster_import.confirm': '学生及行政归属导入',
  'practice.settings_updated': '更新练习设置',
  'practice.bank_imported': '导入练习题库',
  'practice.problem_created': '新建练习题',
  'practice.problem_updated': '更新练习题',
  'practice.problem_published': '发布练习题',
  'practice.problem_archived': '归档练习题',
  'practice.problem_deleted': '删除练习题',
  'ops.notification_channel.create': '创建通知渠道',
  'ops.notification_channel.update': '更新通知渠道',
  'ops.notification_channel.disable': '停用通知渠道',
  'ops.notification_channel.enable': '启用通知渠道',
  'ops.alert.acknowledge': '确认告警',
  'ops.alert.resolve': '解决告警',
  'ops.alert.silence_create': '创建告警静默',
  'ops.alert.silence_cancel': '取消告警静默',
  'ops.alert_rule.update': '更新告警规则',
  'ops.task_recovery.execute': '执行任务恢复',
  'term.create': '创建学期',
  'term.update': '更新学期设置',
  'term.close': '关闭学期',
  'term.reopen': '重新开放学期',
  'ai.pricing.create': '创建 AI 价格配置',
  'ai.budget.upsert': '更新 AI 预算',
  'ai.bill.reconcile': '核销 AI 账单',
}
function actionLabel(action) {
  return actionLabels[action] || (action ? `其他管理操作（${action}）` : '管理操作')
}
function classLabel(item) {
  if (!item) return ''
  const base = [item.major?.name, item.entry_year ? `${item.entry_year}级` : '', item.name].filter(Boolean).join(' · ')
  return item.code ? `${base}（${item.code}）` : base
}
function adminResetClassLabel(item) {
  if (!item) return ''
  const base = [item.major?.name, item.entry_year ? `${item.entry_year} 级` : '', item.name].filter(Boolean).join(' / ')
  return item.code ? `${base}（${item.code}）` : base
}
function formatShortTime(value) {
  if (!value) return '—'
  const date = parseApiDateTime(value)
  if (Number.isNaN(date.getTime())) return '—'
  const hh = String(date.getHours()).padStart(2, '0')
  const mm = String(date.getMinutes()).padStart(2, '0')
  return `${date.getMonth() + 1} 月 ${date.getDate()} 日 ${hh}:${mm}`
}
function batchScopeText(b) {
  if (!b) return '—'
  const scope = b.scope || {}
  if (scope.administrative_class_id) {
    const klass = classes.value.find(c => String(c.id) === String(scope.administrative_class_id))
    return klass ? klass.name : `行政班 #${scope.administrative_class_id}`
  }
  if (scope.offering_id) return `教学班 #${scope.offering_id}`
  if (scope.all_matching) return scope.q ? `匹配「${scope.q}」` : '全部匹配学生'
  if (scope.selection === 'excel') return 'Excel 名单'
  if (Array.isArray(scope.student_ids) && scope.student_ids.length) return `已选 ${scope.student_ids.length} 人`
  if (b.kind === 'administrative_classes') return '全校行政班'
  return '全校范围'
}
function batchProgressText(b) {
  const s = b?.summary || {}
  const totalRows = s.selected ?? ((Number(s.new_accounts || 0) + Number(s.reused_accounts || 0) + Number(s.new_classes || 0) + Number(s.unchanged || 0) + Number(s.errors || 0)) || null)
  if (b.status === 'preview' && Number(s.errors) > 0) return `0 / ${totalRows ?? s.errors}`
  if (b.status === 'succeeded') {
    const done = s.succeeded ?? (Number(s.new_accounts || 0) + Number(s.reused_accounts || 0) + Number(s.new_classes || 0) + Number(s.unchanged || 0))
    return totalRows ? `${done || totalRows} / ${totalRows}` : '已完成'
  }
  if (['queued', 'preparing', 'applying'].includes(b.status)) {
    return totalRows ? `处理中 / ${totalRows}` : '处理中'
  }
  if (totalRows) return `${s.eligible ?? s.succeeded ?? 0} / ${totalRows}`
  return '—'
}
function batchStatusDisplay(b) {
  if (b.status === 'preview' && Number(b.summary?.errors) > 0) return { label: '预检有误', tone: 'warn' }
  if (b.status === 'succeeded') return { label: batchStatuses.succeeded, tone: 'ok' }
  if (['failed', 'conflict', 'expired'].includes(b.status)) return { label: batchStatuses[b.status] || b.status, tone: 'danger' }
  if (['queued', 'preparing', 'applying', 'partially_succeeded'].includes(b.status)) return { label: batchStatuses[b.status] || b.status, tone: 'neutral' }
  return { label: batchStatuses[b.status] || b.status, tone: 'neutral' }
}
function batchActionLabel(b) {
  if (b.status === 'preview' && Number(b.summary?.errors) > 0) return '查看错误'
  if (b.status === 'preview') return '继续确认'
  if (['queued', 'preparing', 'applying'].includes(b.status)) return '查看进度'
  return '查看结果'
}
function batchActorText(b) {
  if (b.actor_id && String(b.actor_id) === String(auth.user?.id)) return auth.user?.real_name || auth.user?.username || '当前管理员'
  return b.actor_id ? `账号 #${b.actor_id}` : '—'
}
function canOpenCredentials(b) {
  return ['succeeded', 'partially_succeeded'].includes(b.status) && !['classes', 'administrative_classes'].includes(b.kind)
}
function offeringLabel(item) {
  if (!item) return ''
  return `${item.class_name || item.name || item.code}${item.code ? `（${item.code}）` : ''}${item.term_name ? ` · ${item.term_name}` : ''}`
}
const contextOffering = computed(() => {
  const id = activeTab.value === 'import' ? offeringId.value : activeTab.value === 'create' ? studentForm.value.offering_id : ''
  return offerings.value.find(item => String(item.id) === String(id)) || null
})
const teacherContextText = computed(() => {
  if (!isTeacher.value) return ''
  const offering = contextOffering.value
  if (offering) return `当前范围：${offering.course_title ? `${offering.course_title} / ` : ''}${offeringLabel(offering)}`
  if (activeTab.value === 'reset' && resetScope.value === 'class' && resetClassId.value) {
    const klass = classes.value.find(item => String(item.id) === String(resetClassId.value))
    if (klass) return `当前范围：${classLabel(klass)}`
  }
  return '当前范围：未指定教学班；可在下方选择本人教学班或行政班。'
})
const teacherSideItems = computed(() => {
  if (activeTab.value === 'create') {
    const offering = offerings.value.find(item => String(item.id) === String(studentForm.value.offering_id))
    return [
      { title: '新建登录账号', text: '学号即登录名，首次登录需要修改密码。' },
      { title: '加入教学班', text: offering ? offeringLabel(offering) : '未选择教学班，可稍后在「班级与学员」或教学班名单中添加。' },
      { title: '已有账号', text: '如果学生已有账号，请直接从教学班名单添加，避免重复建号。' },
    ]
  }
  if (activeTab.value === 'import') {
    return [
      { title: '批量导入', text: '学号即登录名，首次登录需要修改密码；已有账号的密码不会被覆盖。' },
      { title: '目标教学班', text: offeringId.value ? offeringLabel(offerings.value.find(item => String(item.id) === String(offeringId.value))) : '暂不绑定教学班。' },
      { title: '预检后确认', text: '上传后先生成预检，有错误行整批不可执行；修正重传后零错才可确认。' },
    ]
  }
  if (activeTab.value === 'reset') {
    return [
      { title: '批量重置', text: '每人生成独立随机临时密码；禁用或正在考试的学生会跳过。' },
      { title: '本次范围', text: resetScope.value === 'class' ? (classes.value.find(item => String(item.id) === String(resetClassId.value)) ? classLabel(classes.value.find(item => String(item.id) === String(resetClassId.value))) : '尚未选择行政班') : '全部匹配学生' },
      { title: '确认与审计', text: '预检页会锁定范围与摘要，需填写原因并复核当前密码；执行后旧登录失效。' },
    ]
  }
  return [
    { title: '批次记录', text: '上传并预检后生成批次，可在此查看状态、逐行结果与下载结果。' },
    { title: '操作记录', text: '仅显示本人的账号操作，用于核对班级建号、重置与凭据签发。' },
  ]
})
// TeacherDialog 插槽在自身渲染时刷新；用不可见字符计数驱动标题，保证输入变化时按钮与错误即时更新。
const classTick = ref(0)
watch([classForm, classDialogError, classDialogBusy, () => majors.value.length, majorsLoading], () => { classTick.value += 1 }, { deep: true })
const classDialogTitle = computed(() => `新建行政班${'\u200B'.repeat(classTick.value % 10 + 1)}`)
function switchTab(key) {
  activeTab.value = key
  if (!isTeacher.value && typeof router?.replace === 'function') {
    const next = { ...(route?.query || {}), tab: key }
    router.replace({ query: next }).catch(() => {})
  }
  if (!isTeacher.value && key === 'batches') scheduleBatchPoll()
  else clearTimeout(batchPollTimer)
}
function scheduleBatchPoll() {
  clearTimeout(batchPollTimer)
  if (disposed || isTeacher.value || activeTab.value !== 'batches') return
  if (batches.value.some(b => ['queued', 'preparing', 'applying'].includes(b.status))) {
    batchPollTimer = setTimeout(() => loadBatches({ silent: true }), 5000)
  }
}
async function loadBatches({ silent = false } = {}) {
  clearTimeout(batchPollTimer)
  if (!silent) batchesRefreshing.value = true
  try {
    const { data } = await accountAPI.batches({ page: page.value })
    if (disposed) return
    batches.value = data.items || []
    total.value = data.total || 0
    scheduleBatchPoll()
  }
  catch (e) { if (!disposed) error.value = errorMessage(e) }
  finally { if (!disposed && !silent) batchesRefreshing.value = false }
}
async function loadPolicy() {
  if (isTeacher.value || typeof accountAPI.policy !== 'function') return
  try {
    const res = await accountAPI.policy()
    if (!disposed) policy.value = res?.data || null
  } catch { /* non-blocking; server still enforces encryption_ready */ }
}
async function openCredentialDialog(b) {
  const seq = ++credReqSeq
  credDialogOpen.value = true
  credLoading.value = true
  credError.value = ''
  credBatch.value = b
  if (typeof accountAPI.batch !== 'function') {
    credLoading.value = false
    return
  }
  try {
    const { data } = await accountAPI.batch(b.id, { page: 1, page_size: 1 })
    if (!disposed && seq === credReqSeq) credBatch.value = data
  } catch (e) {
    if (!disposed && seq === credReqSeq) credError.value = errorMessage(e)
  } finally {
    if (!disposed && seq === credReqSeq) credLoading.value = false
  }
}
function closeCredentialDialog() {
  credReqSeq += 1
  credDialogOpen.value = false
  credLoading.value = false
  credError.value = ''
  credBatch.value = null
}
function onAdminImportFile(event) {
  const picked = event?.target?.files?.[0] || null
  error.value = ''
  if (picked && picked.size > MAX_FILE_BYTES) {
    file.value = null
    if (event?.target) event.target.value = ''
    error.value = '名单文件最大 5 MiB，请检查文件大小后重试'
    return
  }
  file.value = picked
}
function onAdminResetFile(event) {
  const picked = event?.target?.files?.[0] || null
  error.value = ''
  if (picked && picked.size > MAX_FILE_BYTES) {
    resetFile.value = null
    if (event?.target) event.target.value = ''
    error.value = '重置名单最大 5 MiB，请检查文件大小后重试'
    return
  }
  resetFile.value = picked
}
function onBatchSearchInput() {
  if (!batchComposing) batchSearchApplied.value = batchSearch.value
}
function onBatchCompositionEnd() {
  batchComposing = false
  batchSearchApplied.value = batchSearch.value
}
function applyAdminQueryPrefill() {
  if (isTeacher.value) return
  const q = route?.query || {}
  if (teacherTabs.some(t => t.key === q.tab)) activeTab.value = q.tab
  if (q.kind && adminImportKindOptions.some(o => o.value === q.kind)) kind.value = q.kind
  if (q.administrative_class_id) {
    classId.value = String(q.administrative_class_id)
    resetClassId.value = String(q.administrative_class_id)
  }
  if (q.scope === 'class' || q.scope === 'filter') resetScope.value = q.scope
  if (q.mode === 'file' || q.mode === 'query') resetMode.value = q.mode
  if (typeof q.q === 'string' && q.scope === 'filter') {
    resetMode.value = 'query'
    resetQuery.value = q.q
  }
}
// 切换导入类型时清空失效的文件与预检错误，防止误传旧模板。
watch(kind, (next, prev) => {
  if (next === prev) return
  file.value = null
  if (adminImportInput.value) adminImportInput.value.value = ''
  if (teacherImportInput.value) teacherImportInput.value.value = ''
  if (next !== 'administrative_class_students') classId.value = ''
  error.value = ''
})
watch([resetScope, resetMode], () => {
  resetFile.value = null
  if (adminResetInput.value) adminResetInput.value.value = ''
  if (teacherResetInput.value) teacherResetInput.value.value = ''
  error.value = ''
})
watch(() => route?.query?.tab, nextTab => {
  if (teacherTabs.some(t => t.key === nextTab) && activeTab.value !== nextTab) {
    activeTab.value = nextTab
    if (!isTeacher.value && nextTab === 'batches') scheduleBatchPoll()
    else clearTimeout(batchPollTimer)
  }
})
watch(isTeacher, val => {
  if (!route?.query?.tab) activeTab.value = val ? 'create' : 'import'
})
async function loadAudit() {
  try { const { data } = await accountAPI.audit({ page: auditPage.value }); auditEvents.value = data.items || []; auditTotal.value = data.total || 0 }
  catch (e) { error.value = errorMessage(e) }
}
function applyInheritedContext() {
  if (!isTeacher.value) return
  const query = route?.query || {}
  const offering = offeringChoices.value.find(item => String(item.id) === String(query.offering_id))
  if (offering) {
    offeringId.value = offering.id
    studentForm.value.offering_id = offering.id
  }
  const klass = activeClasses.value.find(item => String(item.id) === String(query.administrative_class_id))
  if (klass) {
    studentForm.value.administrative_class_id = klass.id
    classId.value = klass.id
    resetClassId.value = klass.id
  }
}
async function loadAll() {
  applyAdminQueryPrefill()
  // 教师账号操作记录只需要本人教学班；管理员仍使用行政班与学生筛选。
  const tasks = [loadBatches(), loadAudit(), fetchDirectory(administrativeAPI.listClasses).then(rows => { classes.value = rows }),
    fetchDirectory(administrativeAPI.listClasses, { status: 'active' }).then(rows => { activeClasses.value = rows })]
  if (isTeacher.value) tasks.push(offeringsAPI.options().then(({ data }) => { offerings.value = data.items || [] }))
  else tasks.push(loadPolicy())
  try { await Promise.all(tasks) } catch (e) { error.value = errorMessage(e) }
  applyInheritedContext()
}
onMounted(loadAll)
onBeforeUnmount(() => { disposed = true; clearTimeout(batchPollTimer); credReqSeq += 1 })
async function loadMajors() {
  if (majors.value.length || majorsLoading.value) return
  majorsLoading.value = true; classDialogError.value = ''
  try { majors.value = await fetchDirectory(administrativeAPI.listMajors, { status: 'active' }) }
  catch (e) { classDialogError.value = e.response?.data?.detail?.message || '专业列表加载失败，请重试' }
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
    classes.value = [data, ...classes.value]
    activeClasses.value = [data, ...activeClasses.value]
    studentForm.value.administrative_class_id = data.id
    classDialogOpen.value = false
    studentNotice.value = `行政班已创建并选中：${classLabel(data)}。${form.reason.trim() ? `原因：${form.reason.trim()}` : ''}`
  } catch (e) {
    classDialogError.value = e.response?.data?.detail?.message || '创建行政班失败，请检查编码后重试'
  } finally { classDialogBusy.value = false }
}
async function createStudent() {
  if (studentBusy.value || !canCreateStudent.value) return
  const form = studentForm.value
  const realName = form.real_name.trim()
  studentBusy.value = true; studentError.value = ''; studentNotice.value = ''
  try {
    const payload = {
      student_no: form.student_no.trim(), real_name: realName, role: 'student', reason: form.reason.trim(),
    }
    // 教师必须带行政班；管理员可留空（未分班例外）。
    if (form.administrative_class_id) payload.administrative_class_id = Number(form.administrative_class_id)
    if (form.department.trim()) payload.department = form.department.trim()
    if (isTeacher.value && form.offering_id) payload.offering_id = Number(form.offering_id)
    const created = await usersAPI.create(payload)
    lastCreatedStudentId.value = created?.data?.id ?? null
    studentForm.value = { student_no: '', real_name: '', department: '', administrative_class_id: '', offering_id: '', reason: '' }
    studentNotice.value = payload.offering_id
      ? `${realName} 的账号已创建并加入本人教学班，可在「班级与学员」下载临时凭据。`
      : payload.administrative_class_id
        ? `${realName} 的账号已创建并加入所选行政班，首次登录须修改密码。`
        : `${realName} 的账号已创建（未分班，管理员例外），首次登录须修改密码。`
    await loadAudit()
  } catch (e) {
    studentError.value = e.response?.data?.detail?.message || '创建学生失败，请检查学号后重试'
  } finally { studentBusy.value = false }
}
async function template() {
  try { downloadBlob((await accountAPI.template(kind.value)).data, `${kind.value}.xlsx`) }
  catch (e) { error.value = errorMessage(e) }
}
async function preview() {
  if (busy.value || adminImportBlocked.value) return
  if (!file.value) { error.value = '请选择名单文件'; return }
  if (file.value.size > MAX_FILE_BYTES) { error.value = '名单文件最大 5 MiB，请检查文件大小后重试'; return }
  busy.value = true; error.value = ''
  try {
    const data = new FormData(); data.append('kind', kind.value); data.append('file', file.value)
    if (kind.value === 'administrative_class_students' && classId.value) data.append('administrative_class_id', classId.value)
    if (isTeacher.value && offeringId.value) data.append('offering_id', String(offeringId.value))
    const result = await accountAPI.preview(data)
    await router.push(batchPath(result.data.id))
  } catch (e) { error.value = e.response?.status === 413 ? '名单文件最大 5 MiB，请检查文件大小或代理限制' : errorMessage(e) }
  finally { busy.value = false }
}
async function resetTemplate() {
  try { downloadBlob((await accountAPI.resetTemplate()).data, '学生密码重置名单.xlsx') }
  catch (e) { error.value = errorMessage(e) }
}
async function previewReset() {
  if (busy.value || keyNotReady.value) return
  if (!resetReady.value) { error.value = resetScope.value === 'class' ? '请选择行政班' : '请选择重置名单文件'; return }
  if (resetScope.value === 'filter' && resetMode.value === 'file' && resetFile.value?.size > MAX_FILE_BYTES) {
    error.value = '重置名单最大 5 MiB，请检查文件大小后重试'
    return
  }
  busy.value = true; error.value = ''
  try {
    let result
    if (resetScope.value === 'filter' && resetMode.value === 'file') {
      const form = new FormData(); form.append('file', resetFile.value)
      result = await accountAPI.previewResetFile(form)
    } else {
      const selection = resetScope.value === 'class' ? { administrative_class_id: Number(resetClassId.value) } : { all_matching: true, q: resetQuery.value.trim() || null }
      result = await accountAPI.previewReset(selection)
    }
    const { data } = result
    await router.push(batchPath(data.id))
  } catch (e) { error.value = e.response?.status === 413 ? '重置名单最大 5 MiB，请检查文件大小或代理限制' : errorMessage(e) }
  finally { busy.value = false }
}
</script>

<template>
  <AppLayout content-mode="list">
    <!-- 教师端 H07 账号与名单：四项分开，进入时展示继承的教学班/学期上下文。 -->
    <div v-if="isTeacher" class="account-page account-page--teacher ta-page">
      <header class="ta-page-head">
        <div>
          <h1 class="ta-page-title">账号与名单</h1>
          <p class="ta-page-sub">学生登录与教学班选课</p>
        </div>
        <div class="ta-page-actions">
          <button type="button" class="ta-btn ta-btn-ghost" @click="openClassDialog"><AppIcon name="plus" :size="15" />新建行政班</button>
        </div>
      </header>
      <p v-if="route.query.class_id" class="ta-alert is-warning">旧班级链接不能直接作为行政班使用，请重新选择目标行政班。</p>
      <p v-if="error" role="alert" class="ta-alert is-danger account-error">{{ error }}</p>
      <div class="teacher-account-context">
        <AppIcon name="course" :size="15" />
        <span>{{ teacherContextText }}</span>
      </div>
      <nav class="ta-tabs teacher-account-tabs" aria-label="账号与名单操作">
        <button
          v-for="tab in teacherTabs"
          :key="tab.key"
          type="button"
          class="ta-tab"
          :class="{ 'is-active': activeTab === tab.key }"
          :aria-pressed="activeTab === tab.key"
          @click="switchTab(tab.key)"
        >{{ tab.label }}</button>
      </nav>

      <div class="teacher-account-layout">
        <div class="teacher-account-main">
          <section v-show="activeTab === 'create'" class="account-panel account-panel--student teacher-account-panel">
            <header class="operation-heading">
              <h2>学生信息</h2>
              <p class="account-muted">学号即登录账号，必须选择已建档的行政班；可同时加入本人教学班。学生首次登录须修改密码。</p>
            </header>
            <form class="account-form student-form" @submit.prevent="createStudent">
              <div class="student-form-grid">
                <label>学号 *<input v-model="studentForm.student_no" class="ta-input" required maxlength="40" placeholder="须全校唯一" :disabled="studentBusy" /></label>
                <label>姓名 *<input v-model="studentForm.real_name" class="ta-input" required maxlength="80" :disabled="studentBusy" /></label>
                <label class="student-form-wide">院系（选填）<input v-model="studentForm.department" class="ta-input" maxlength="120" :disabled="studentBusy" /></label>
                <label class="student-form-wide">行政班 *<DsSelect v-model="studentForm.administrative_class_id" required :disabled="studentBusy"><option value="">请选择行政班</option><option v-for="c in activeClasses" :key="c.id" :value="c.id">{{ classLabel(c) }}</option></DsSelect></label>
                <label class="student-form-wide">同时加入教学班（选填）<DsSelect v-model="studentForm.offering_id" :disabled="studentBusy"><option value="">暂不加入教学班</option><option v-for="o in offeringChoices" :key="o.id" :value="o.id">{{ offeringLabel(o) }}</option></DsSelect></label>
                <label class="student-form-wide">操作原因 *<input v-model="studentForm.reason" class="ta-input" required maxlength="500" placeholder="如：本学期补录学生" :disabled="studentBusy" /></label>
              </div>
              <div class="student-form-actions">
                <button type="button" class="ta-btn ta-btn-ghost" :disabled="studentBusy" @click="openClassDialog">新建行政班</button>
                <button type="submit" class="ta-btn ta-btn-primary btn-primary" :disabled="studentBusy || !canCreateStudent">{{ studentBusy ? '正在创建…' : '创建学生账号' }}</button>
              </div>
              <p v-if="studentError" role="alert" class="ta-error">{{ studentError }}</p>
              <p v-if="studentNotice" role="status" class="ta-alert teacher-account-notice">{{ studentNotice }}</p>
            </form>
          </section>

          <section v-show="activeTab === 'import'" class="account-panel account-panel--operation teacher-account-panel">
            <header class="operation-heading">
              <h2>Excel 名单导入</h2>
              <p class="account-muted">批量创建学生账号或把已有学生加入本人教学班。已有账号的密码不会被覆盖。</p>
            </header>
            <form class="account-form" @submit.prevent="preview">
              <label>导入类型<DsSelect v-model="kind"><option value="administrative_students">学生账号及行政归属</option><option value="administrative_class_students">某行政班学生名单</option></DsSelect></label>
              <label v-if="kind === 'administrative_class_students'">目标行政班<DsSelect v-model="classId" required><option value="">请选择</option><option v-for="c in activeClasses" :key="c.id" :value="c.id">{{ classLabel(c) }}</option></DsSelect></label>
              <label>目标教学班（可选）<DsSelect v-model="offeringId" :disabled="busy"><option value="">暂不绑定教学班</option><option v-for="o in offeringChoices" :key="o.id" :value="o.id">{{ offeringLabel(o) }}</option></DsSelect></label>
              <p class="account-muted">模板共 7 列：学号、姓名、院系、行政班编码、行政班名称、专业编码、入学年份。教师导入时行政班编码每行必填；编码不存在但专业编码、入学年份和行政班名称齐全时，预览会提示将自动建班，请在确认页核对。</p>
              <button type="button" class="ta-btn ta-btn-ghost" @click="template">下载 Excel 模板</button>
              <label>名单文件<input ref="teacherImportInput" type="file" accept=".xlsx" required @change="file = $event.target.files[0] || null" /></label>
              <small class="account-muted">单表，最多 5000 行 / 5 MiB。学号、专业编码和行政班编码请使用文本格式。</small>
              <button type="submit" class="ta-btn ta-btn-primary operation-submit" :disabled="busy">{{ busy ? '正在预检…' : '上传并预检' }}</button>
            </form>
          </section>

          <section v-show="activeTab === 'reset'" class="account-panel account-panel--operation teacher-account-panel">
            <header class="operation-heading">
              <h2>批量重置学生密码</h2>
              <p class="account-muted">每人生成独立随机临时密码。禁用或正在考试的学生会跳过；执行后旧登录失效，请下载凭据发放。</p>
            </header>
            <form class="account-form" @submit.prevent="previewReset">
              <label>选择范围<DsSelect v-model="resetScope" :disabled="busy"><option value="class">整个行政班</option><option value="filter">全部匹配学生</option></DsSelect></label>
              <label v-if="resetScope === 'class'">行政班<DsSelect v-model="resetClassId" required :disabled="busy"><option value="">请选择</option><option v-for="c in classes" :key="c.id" :value="c.id">{{ classLabel(c) }}</option></DsSelect></label>
              <template v-else>
                <fieldset class="reset-method"><legend>匹配方式</legend><div class="reset-method-options">
                  <label><input v-model="resetMode" type="radio" value="file" :disabled="busy" /> Excel 名单匹配</label>
                  <label><input v-model="resetMode" type="radio" value="query" :disabled="busy" /> 条件筛选</label>
                </div></fieldset>
                <template v-if="resetMode === 'file'">
                  <button type="button" class="ta-btn ta-btn-ghost reset-template" :disabled="busy" @click="resetTemplate">下载重置名单模板</button>
                  <label>重置名单文件<input ref="teacherResetInput" type="file" accept=".xlsx" required :disabled="busy" @change="resetFile = $event.target.files[0] || null" /></label>
                  <small class="account-muted">按学号匹配现有学生；姓名可选，填写后会核对。单表，最多 5000 行 / 5 MiB，学号须为文本格式。</small>
                </template>
                <template v-else>
                  <label>精确匹配姓名、账号或学号<input v-model="resetQuery" :disabled="busy" placeholder="输入完整姓名、账号或学号" /></label>
                  <p class="account-notice reset-scope-note">留空将选择全部学生，请在下一步仔细核对人数。</p>
                </template>
              </template>
              <button type="submit" class="ta-btn ta-btn-primary operation-submit" :disabled="busy || !resetReady">{{ busy ? '正在预览…' : '预览重置名单' }}</button>
            </form>
          </section>

          <section v-show="activeTab === 'batches'" class="account-panel teacher-account-panel">
            <div class="account-actions"><h2>操作批次</h2><button type="button" class="ta-btn ta-btn-ghost ta-btn-sm" @click="loadBatches">刷新</button></div>
            <p v-if="!batches.length" class="account-muted">还没有批次。上传文件预检后，会在这里留下记录。</p>
            <div v-else class="ta-table-wrap">
              <table class="ta-table account-data"><thead><tr><th>操作</th><th>状态</th><th>创建时间</th><th>详情</th></tr></thead><tbody><tr v-for="b in batches" :key="b.id"><td>{{ batchKinds[b.kind] }}</td><td><span class="ta-badge" :class="b.status === 'succeeded' ? 'is-green' : b.status === 'failed' || b.status === 'conflict' ? 'is-danger' : ''">{{ batchStatuses[b.status] }}</span></td><td>{{ formatDateTime(b.created_at) }}</td><td><RouterLink class="ta-link" :to="batchPath(b.id)">查看批次</RouterLink></td></tr></tbody></table>
            </div>
            <TeacherPagination :current-page="page" :page-count="Math.max(1, Math.ceil(total / 20))" :total="total" :page-size="20" @change="page = $event; loadBatches()" />
          </section>

          <section v-show="activeTab === 'batches'" class="account-panel teacher-account-panel teacher-account-audit">
            <div class="account-actions"><h2>我的账号操作记录</h2><button type="button" class="ta-btn ta-btn-ghost ta-btn-sm" @click="loadAudit">刷新</button></div>
            <p class="account-muted">仅显示本人的账号操作，用于核对班级建号、重置与凭据签发。</p>
            <p v-if="!auditEvents.length" class="account-muted">暂无账号操作记录。</p>
            <div v-else class="ta-table-wrap">
              <table class="ta-table account-data"><thead><tr><th>时间</th><th>动作</th><th>目标</th><th>原因</th></tr></thead><tbody><tr v-for="event in auditEvents" :key="event.id"><td>{{ formatDateTime(event.created_at) }}</td><td><span :title="event.action">{{ actionLabel(event.action) }}</span><p v-if="event.changes?.actor_role">{{ actorRoles[event.changes.actor_role] || event.changes.actor_role }}</p></td><td>{{ event.target_label || `${event.target_type} #${event.target_id}` }}</td><td>{{ event.reason || '—' }} <RouterLink v-if="event.batch_id" class="ta-link" :to="batchPath(event.batch_id)">查看批次</RouterLink></td></tr></tbody></table>
            </div>
            <TeacherPagination :current-page="auditPage" :page-count="Math.max(1, Math.ceil(auditTotal / 20))" :total="auditTotal" :page-size="20" @change="auditPage = $event; loadAudit()" />
          </section>
        </div>

        <aside class="teacher-account-side" aria-label="本次操作说明">
          <h2>本次操作</h2>
          <dl>
            <div v-for="item in teacherSideItems" :key="item.title">
              <dt>{{ item.title }}</dt>
              <dd>{{ item.text }}</dd>
            </div>
          </dl>
          <p class="ta-help">敏感操作需填写原因并核对本人当前密码；凭据仅在下载时生成，不保存在浏览器缓存中。</p>
        </aside>
      </div>

      <TeacherDialog :model-value="classDialogOpen" :title="classDialogTitle" size="form" :busy="classDialogBusy" :close-on-backdrop="!classDialogBusy" @update:model-value="value => { if (!value && !classDialogBusy) classDialogOpen = false }">
        <div class="class-dialog">
          <p class="account-muted class-dialog-lead">行政班跨学期延续；专业须已建档并启用，编码全校唯一。</p>
          <form id="teacher-class-form" class="account-form class-dialog-form" @submit.prevent="createAdministrativeClass">
            <label>专业<DsSelect v-model="classForm.major_id" required :disabled="classDialogBusy || majorsLoading"><option value="">{{ majorsLoading ? '正在加载专业…' : '请选择专业' }}</option><option v-for="m in majors" :key="m.id" :value="m.id">{{ m.name }}</option></DsSelect></label>
            <div class="class-dialog-grid">
              <label>入学年份<input v-model.number="classForm.entry_year" class="ta-input" type="number" min="1900" max="9999" required placeholder="如 2026" :disabled="classDialogBusy" /></label>
              <label>行政班编码<input v-model="classForm.code" class="ta-input" required maxlength="80" placeholder="如 24621601" :disabled="classDialogBusy" /></label>
            </div>
            <label>行政班名称<input v-model="classForm.name" class="ta-input" required maxlength="160" placeholder="如 2026级1班" :disabled="classDialogBusy" /></label>
            <label>原因<input v-model="classForm.reason" class="ta-input" required maxlength="500" placeholder="如：新生分班" :disabled="classDialogBusy" /></label>
            <p v-if="classDialogError" role="alert" class="ta-error">{{ classDialogError }}</p>
          </form>
        </div>
        <template #footer>
          <button type="button" class="ta-btn ta-btn-ghost" :disabled="classDialogBusy" @click="classDialogOpen = false">取消</button>
          <button type="submit" form="teacher-class-form" class="ta-btn ta-btn-primary" :disabled="classDialogBusy || !classDialogReady">{{ classDialogBusy ? '正在创建…' : '创建行政班' }}</button>
        </template>
      </TeacherDialog>
    </div>

    <!-- 管理员 AD06/AD09/AD10/AD11/AD71/AD72 名单与批次 -->
    <div v-else class="ws-page account-page--admin ao-page">
      <header class="ws-page-head ao-head">
        <div>
          <h1 class="ws-page-title">{{ adminPageHeading.title }}</h1>
          <p class="ws-page-sub">{{ adminPageHeading.sub }}</p>
        </div>
        <div class="ws-page-actions">
          <button v-if="activeTab === 'import'" type="button" class="ws-btn" :disabled="busy" @click="template">下载 Excel 模板</button>
          <button v-else-if="activeTab === 'batches'" type="button" class="ws-btn" :disabled="batchesRefreshing" @click="loadBatches()">
            <AppIcon name="refresh" :size="15" aria-hidden="true" />
            {{ batchesRefreshing ? '刷新中…' : '刷新状态' }}
          </button>
          <RouterLink v-else-if="activeTab === 'reset'" class="ws-btn" to="/admin/users">前往用户目录勾选</RouterLink>
          <button v-else-if="activeTab === 'create'" type="button" class="ws-btn" :disabled="studentBusy" @click="openClassDialog">新建行政班</button>
        </div>
      </header>

      <nav class="ws-tabs ao-tabs" aria-label="名单与批次操作">
        <button
          v-for="tab in adminTabs"
          :key="tab.key"
          type="button"
          class="ws-tab"
          :class="{ 'is-active': activeTab === tab.key }"
          :aria-pressed="activeTab === tab.key"
          @click="switchTab(tab.key)"
        >
          {{ tab.label }}
        </button>
      </nav>

      <p v-if="route.query.class_id" class="ws-alert is-warning">旧班级链接不能直接作为行政班使用，请重新选择目标行政班。</p>
      <div v-if="keyNotReady" class="ws-alert is-warning ao-key-alert" role="alert">
        <span>独立加密密钥尚未配置。需要生成临时凭据的建号、学生导入与批量重置操作已禁用；行政班档案导入与历史查看不受影响。</span>
        <RouterLink class="ws-link" to="/admin/account-security">前往账号安全与审计</RouterLink>
      </div>
      <p v-if="error" role="alert" class="ws-alert is-danger">{{ error }}</p>

      <!-- AD06 & AD72: 名单导入 -->
      <div v-show="activeTab === 'import'" class="ao-two-col">
        <section class="account-panel--operation ao-main" aria-labelledby="ao-import-title">
          <h2 id="ao-import-title" class="ws-section-title ao-section-title">上传名单</h2>
          <form class="ao-form" @submit.prevent="preview">
            <div class="ws-field">
              <label for="ao-import-kind">导入类型</label>
              <WsSelect
                id="ao-import-kind"
                v-model="kind"
                :options="adminImportKindOptions"
                aria-label="导入类型"
                :disabled="busy"
              />
            </div>

            <div v-if="kind === 'administrative_class_students'" class="ws-field">
              <label for="ao-import-class">目标行政班 *</label>
              <WsSelect
                id="ao-import-class"
                v-model="classId"
                :options="activeClassOptions"
                aria-label="目标行政班"
                :disabled="busy"
              />
            </div>

            <p class="ws-alert ao-note">{{ adminImportNotice }}</p>

            <div class="ws-field">
              <label for="ao-import-file">名单文件</label>
              <input
                id="ao-import-file"
                ref="adminImportInput"
                class="ws-sr-only"
                type="file"
                accept=".xlsx"
                aria-label="名单文件"
                :disabled="busy"
                @change="onAdminImportFile"
              />
              <div class="ao-file-box">
                <div v-if="file" class="ao-file-meta">
                  <span class="ao-file-name">{{ file.name }}</span>
                  <span class="ws-muted ws-mono">{{ formatBytes(file.size) }}</span>
                </div>
                <span v-else class="ws-muted">请选择 .xlsx 格式的名单文件</span>
                <button type="button" class="ws-link" :disabled="busy" @click="adminImportInput?.click?.()">
                  {{ file ? '更换文件' : '选择文件' }}
                </button>
              </div>
              <p class="ws-help">Excel 单表，最多 5000 行 / 5 MiB。学号、专业编码和行政班编码请使用文本格式。</p>
            </div>

            <p class="ws-alert ao-note">{{ adminPreflightHint }}</p>

            <div class="ao-form-actions">
              <button type="submit" class="ws-btn ws-btn-primary operation-submit" :disabled="busy || adminImportBlocked">
                {{ busy ? '正在预检…' : '上传并预检' }}
              </button>
            </div>
          </form>
        </section>

        <aside class="ao-rail" aria-label="模板字段说明">
          <h2 class="ws-section-title ao-section-title">模板字段</h2>
          <dl class="ao-rail-list">
            <div v-for="item in adminTemplateFields" :key="item.title">
              <dt>{{ item.title }}</dt>
              <dd>{{ item.text }}</dd>
            </div>
          </dl>
        </aside>
      </div>

      <!-- AD11: 批量重置 -->
      <div v-show="activeTab === 'reset'" class="ao-two-col">
        <section class="account-panel--operation ao-main" aria-labelledby="ao-reset-title">
          <h2 id="ao-reset-title" class="ws-section-title ao-section-title">选择重置范围</h2>
          <form class="ao-form" @submit.prevent="previewReset">
            <div class="ws-field">
              <label for="ao-reset-scope">选择方式</label>
              <WsSelect
                id="ao-reset-scope"
                v-model="resetScope"
                :options="adminResetScopeOptions"
                aria-label="选择重置方式"
                :disabled="busy"
              />
            </div>

            <template v-if="resetScope === 'class'">
              <div class="ws-field">
                <label for="ao-reset-class">行政班 *</label>
                <WsSelect
                  id="ao-reset-class"
                  v-model="resetClassId"
                  :options="allClassOptions"
                  aria-label="重置目标行政班"
                  :disabled="busy"
                />
                <p v-if="selectedResetClass && Number.isFinite(selectedResetClass.student_count)" class="ws-help">
                  当前在籍 <span class="ws-mono">{{ selectedResetClass.student_count }}</span> 名学生；禁用或正在考试的账号将在预检中排除。
                </p>
              </div>
            </template>

            <template v-else>
              <fieldset class="reset-method ao-fieldset">
                <legend>匹配方式</legend>
                <div class="reset-method-options">
                  <label class="ao-radio">
                    <input v-model="resetMode" type="radio" value="file" :disabled="busy" />
                    <span>Excel 名单匹配</span>
                  </label>
                  <label class="ao-radio">
                    <input v-model="resetMode" type="radio" value="query" :disabled="busy" />
                    <span>条件筛选</span>
                  </label>
                </div>
              </fieldset>

              <template v-if="resetMode === 'file'">
                <div>
                  <button type="button" class="ws-btn reset-template" :disabled="busy" @click="resetTemplate">下载重置名单模板</button>
                </div>
                <div class="ws-field">
                  <label for="ao-reset-file">重置名单文件</label>
                  <input
                    id="ao-reset-file"
                    ref="adminResetInput"
                    class="ws-sr-only"
                    type="file"
                    accept=".xlsx"
                    aria-label="重置名单文件"
                    :disabled="busy"
                    @change="onAdminResetFile"
                  />
                  <div class="ao-file-box">
                    <div v-if="resetFile" class="ao-file-meta">
                      <span class="ao-file-name">{{ resetFile.name }}</span>
                      <span class="ws-muted ws-mono">{{ formatBytes(resetFile.size) }}</span>
                    </div>
                    <span v-else class="ws-muted">请选择 .xlsx 格式的重置名单文件</span>
                    <button type="button" class="ws-link" :disabled="busy" @click="adminResetInput?.click?.()">
                      {{ resetFile ? '更换文件' : '选择文件' }}
                    </button>
                  </div>
                  <p class="ws-help">按学号匹配现有学生；姓名可选，填写后会核对。单表，最多 5000 行 / 5 MiB，学号须为文本格式。</p>
                </div>
              </template>

              <template v-else>
                <div class="ws-field">
                  <label for="ao-reset-query">精确匹配姓名、账号或学号</label>
                  <input
                    id="ao-reset-query"
                    v-model="resetQuery"
                    class="ws-input"
                    :disabled="busy"
                    placeholder="输入完整姓名、账号或学号"
                  />
                </div>
                <p class="ws-alert is-warning">留空将选择全部学生，请在下一步预检页仔细核对命中与跳过人数。</p>
              </template>
            </template>

            <p class="ws-alert is-warning">将为所选范围内的学生生成独立随机临时密码。禁用或正在考试的学生会跳过，请在下一步逐人核对。</p>

            <div class="ao-form-actions">
              <button type="submit" class="ws-btn operation-submit" :disabled="busy || !resetReady || keyNotReady">
                {{ busy ? '正在预览…' : '预览重置名单' }}
              </button>
              <RouterLink class="ws-link ao-inline-link" to="/admin/users">
                按已选学生重置请前往用户目录
              </RouterLink>
            </div>
          </form>
        </section>

        <aside class="ao-rail" aria-label="发放流程说明">
          <h2 class="ws-section-title ao-section-title">发放流程</h2>
          <dl class="ao-rail-list">
            <div>
              <dt><span class="ws-mono">01</span> 预览名单</dt>
              <dd>核对账号、命中人数、跳过人数与操作范围</dd>
            </div>
            <div>
              <dt><span class="ws-mono">02</span> 确认重置</dt>
              <dd>说明原因并验证管理员当前密码</dd>
            </div>
            <div>
              <dt><span class="ws-mono">03</span> 领取凭据</dt>
              <dd>由本次操作人下载后单独发放，页面不展示明文密码</dd>
            </div>
          </dl>
        </aside>
      </div>

      <!-- AD71: 新建学生 -->
      <div v-show="activeTab === 'create'" class="ao-two-col">
        <section class="account-panel--student ao-main" aria-labelledby="ao-create-title">
          <h2 id="ao-create-title" class="ws-section-title ao-section-title">学生信息</h2>
          <form class="student-form ao-form" @submit.prevent="createStudent">
            <div class="ao-form-row">
              <div class="ws-field">
                <label for="ao-stu-no">学号 *</label>
                <input
                  id="ao-stu-no"
                  v-model="studentForm.student_no"
                  class="ws-input ws-mono"
                  required
                  maxlength="40"
                  placeholder="须全校唯一"
                  :disabled="studentBusy"
                />
              </div>
              <div class="ws-field">
                <label for="ao-stu-name">姓名 *</label>
                <input
                  id="ao-stu-name"
                  v-model="studentForm.real_name"
                  class="ws-input"
                  required
                  maxlength="80"
                  :disabled="studentBusy"
                />
              </div>
            </div>

            <div class="ws-field">
              <label for="ao-stu-dept">院系（选填）</label>
              <input
                id="ao-stu-dept"
                v-model="studentForm.department"
                class="ws-input"
                maxlength="120"
                :disabled="studentBusy"
              />
            </div>

            <div class="ws-field">
              <label for="ao-stu-class">行政班（可选）</label>
              <WsSelect
                id="ao-stu-class"
                v-model="studentForm.administrative_class_id"
                :options="activeClassOptions"
                aria-label="行政班"
                :disabled="studentBusy"
              />
            </div>

            <div class="ws-field">
              <label for="ao-stu-reason">操作原因 *</label>
              <textarea
                id="ao-stu-reason"
                v-model="studentForm.reason"
                class="ws-textarea"
                rows="3"
                required
                maxlength="500"
                placeholder="如：本学期补录学生"
                :disabled="studentBusy"
              />
            </div>

            <div class="ao-form-actions">
              <button type="submit" class="ws-btn ws-btn-primary btn-primary" :disabled="studentBusy || !canCreateStudent || keyNotReady">
                {{ studentBusy ? '正在创建…' : '创建学生账号' }}
              </button>
              <button type="button" class="ws-btn" :disabled="studentBusy" @click="openClassDialog">新建行政班</button>
            </div>

            <p v-if="studentError" role="alert" class="ws-alert is-danger">{{ studentError }}</p>
            <div v-if="studentNotice" role="status" class="ws-alert ao-notice-row">
              <span>{{ studentNotice }}</span>
              <RouterLink v-if="lastCreatedStudentId" class="ws-link" :to="`/admin/users/${lastCreatedStudentId}/edit`">
                前往下载临时凭据
              </RouterLink>
            </div>
          </form>
        </section>

        <aside class="ao-rail" aria-label="账号发放说明">
          <h2 class="ws-section-title ao-section-title">账号发放</h2>
          <dl class="ao-rail-list">
            <div>
              <dt>登录账号</dt>
              <dd>使用学号登录，首次登录须修改密码。凭据下载与创建过程分离。</dd>
            </div>
            <div>
              <dt>暂未分班</dt>
              <dd>管理员可留空行政班（管理员例外），不自动关联行政班或教学班。后续可在教务管理中补全归属。</dd>
            </div>
          </dl>
        </aside>
      </div>

      <!-- AD09: 批次记录 -->
      <div v-show="activeTab === 'batches'" class="ao-batches-wrap">
        <div class="ws-toolbar ao-batch-toolbar">
          <div class="ao-batch-filters">
            <div class="ao-filter-item">
              <WsSelect v-model="batchKindFilter" :options="batchKindFilterOptions" aria-label="按批次类型筛选" :min-width="148" />
            </div>
            <div class="ao-filter-item">
              <WsSelect v-model="batchStatusFilter" :options="batchStatusFilterOptions" aria-label="按批次状态筛选" :min-width="136" />
            </div>
          </div>
          <label class="ao-searchbox">
            <AppIcon name="search" :size="15" class="ao-search-icon" aria-hidden="true" />
            <input
              v-model="batchSearch"
              type="search"
              class="ws-input ao-search-input"
              placeholder="搜索批次"
              aria-label="搜索批次"
              @input="onBatchSearchInput"
              @compositionstart="batchComposing = true"
              @compositionend="onBatchCompositionEnd"
            />
          </label>
        </div>

        <p v-if="hasBatchFilters && total > batches.length" class="ws-help">
          当前仅筛选本页已加载的 <span class="ws-mono">{{ batches.length }}</span> 条批次（共 <span class="ws-mono">{{ total }}</span> 条）。
        </p>

        <div v-if="!batches.length" class="ws-empty">
          <strong>还没有操作批次</strong>
          <p>上传名单文件预检或发起批量重置后，会在这里留下记录。</p>
        </div>
        <div v-else-if="!filteredBatches.length" class="ws-empty">
          <strong>当前页没有匹配的批次</strong>
          <button type="button" class="ws-btn" @click="batchKindFilter = ''; batchStatusFilter = ''; batchSearch = ''; batchSearchApplied = ''">清空筛选</button>
        </div>
        <div v-else class="ws-table-wrap">
          <table class="ws-table is-stackable">
            <thead>
              <tr>
                <th scope="col">批次 / 时间</th>
                <th scope="col">操作人</th>
                <th scope="col">范围</th>
                <th scope="col">完成进度</th>
                <th scope="col">状态</th>
                <th scope="col" class="is-actions">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="b in filteredBatches" :key="b.id">
                <td data-label="批次 / 时间">
                  <strong class="ao-batch-kind">{{ batchKinds[b.kind] || b.kind }}</strong>
                  <span class="ao-batch-time">{{ formatShortTime(b.created_at) }}</span>
                </td>
                <td data-label="操作人">{{ batchActorText(b) }}</td>
                <td data-label="范围">{{ batchScopeText(b) }}</td>
                <td data-label="完成进度" class="is-numeric">{{ batchProgressText(b) }}</td>
                <td data-label="状态">
                  <span class="ao-status-text" :class="`is-${batchStatusDisplay(b).tone}`">
                    {{ batchStatusDisplay(b).label }}
                  </span>
                </td>
                <td data-label="操作" class="is-actions ao-batch-actions">
                  <RouterLink class="ws-link" :to="batchPath(b.id)">{{ batchActionLabel(b) }}</RouterLink>
                  <button
                    v-if="canOpenCredentials(b)"
                    type="button"
                    class="ws-link ao-cred-btn"
                    @click="openCredentialDialog(b)"
                  >
                    下载凭据
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <WsPagination
          v-if="total > 0"
          :page="page"
          :page-size="20"
          :show-page-size="false"
          :total="total"
          aria-label="批次列表分页"
          @change="next => { page = next; loadBatches() }"
        />

        <section class="ao-cred-note" aria-label="凭据发放说明">
          <h3>凭据发放</h3>
          <p>临时凭据由本次操作人再次验证身份后下载，与结果清单文件分离。超过有效窗口后，请按现有流程重新处理。</p>
        </section>

        <section class="ao-audit-section" aria-labelledby="ao-audit-title">
          <div class="ao-audit-head">
            <h2 id="ao-audit-title" class="ws-section-title">账号操作记录</h2>
            <div class="ao-audit-tools">
              <button type="button" class="ws-btn ws-btn-sm" @click="loadAudit">刷新</button>
              <RouterLink class="ws-link" to="/admin/account-security">完整审计记录</RouterLink>
            </div>
          </div>
          <p v-if="!auditEvents.length" class="ws-help">暂无账号操作记录。</p>
          <div v-else class="ws-table-wrap">
            <table class="ws-table is-stackable">
              <thead>
                <tr>
                  <th scope="col">时间</th>
                  <th scope="col">动作</th>
                  <th scope="col">目标</th>
                  <th scope="col">原因</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="event in auditEvents" :key="event.id">
                  <td data-label="时间" class="ws-mono">{{ formatShortTime(event.created_at) }}</td>
                  <td data-label="动作">
                    <span :title="event.action">{{ actionLabel(event.action) }}</span>
                    <span v-if="event.changes?.actor_role" class="ao-batch-time">{{ actorRoles[event.changes.actor_role] || event.changes.actor_role }}</span>
                  </td>
                  <td data-label="目标">{{ event.target_label || `${event.target_type} #${event.target_id}` }}</td>
                  <td data-label="原因">
                    {{ event.reason || '—' }}
                    <RouterLink v-if="event.batch_id" class="ws-link ao-cred-btn" :to="batchPath(event.batch_id)">查看批次</RouterLink>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <WsPagination
            v-if="auditTotal > 0"
            :page="auditPage"
            :page-size="20"
            :show-page-size="false"
            :total="auditTotal"
            aria-label="操作记录分页"
            @change="next => { auditPage = next; loadAudit() }"
          />
        </section>
      </div>

      <!-- AD10: 凭据发放验证弹窗 -->
      <WsDialog
        :model-value="credDialogOpen"
        title="下载本批次的临时凭据"
        size="confirm"
        :close-on-backdrop="false"
        @update:model-value="value => { if (!value) closeCredentialDialog() }"
      >
        <div v-if="credBatch" class="ao-cred-dialog">
          <dl class="ao-kv">
            <div>
              <dt>批次</dt>
              <dd>{{ batchKinds[credBatch.kind] || credBatch.kind }} · {{ formatShortTime(credBatch.created_at) }}</dd>
            </div>
            <div>
              <dt>范围</dt>
              <dd>{{ batchScopeText(credBatch) }}</dd>
            </div>
            <div v-if="earliestCredExpiry">
              <dt>下载截止</dt>
              <dd class="ws-mono">{{ formatDateTime(earliestCredExpiry) }}</dd>
            </div>
          </dl>

          <p class="ws-alert is-warning">
            下载文件含临时密码。请核对接收人并单独发放，切勿共享整份文件。页面不展示、不复制明文密码。
          </p>

          <p v-if="credBatch.actor_id && String(credBatch.actor_id) !== String(auth.user?.id)" class="ws-alert is-danger">
            此批次由账号 #{{ credBatch.actor_id }} 发起，仅原操作人可再次验证身份并下载临时凭据。
          </p>

          <p v-if="credLoading" class="ws-muted" role="status">正在读取凭据交付状态…</p>
          <p v-else-if="credError" role="alert" class="ws-alert is-danger">{{ credError }}</p>
          <div v-else class="adm-cred-embed">
            <CredentialExportPanel :batch-id="credBatch.id" :deliveries="credBatch.credentials || []" />
          </div>
        </div>
        <template #footer>
          <button type="button" class="ws-btn" data-cancel @click="closeCredentialDialog">关闭</button>
        </template>
      </WsDialog>

      <!-- 管理员新建行政班弹窗 -->
      <WsDialog
        :model-value="classDialogOpen"
        title="新建行政班"
        size="form"
        :busy="classDialogBusy"
        :close-on-backdrop="!classDialogBusy"
        @update:model-value="value => { if (!value && !classDialogBusy) classDialogOpen = false }"
      >
        <div class="class-dialog ao-class-dialog">
          <p class="ws-help ao-class-lead">行政班跨学期延续；专业须已建档并启用，编码全校唯一。</p>
          <form id="admin-class-form" class="ao-form class-dialog-form" @submit.prevent="createAdministrativeClass">
            <div class="ws-field">
              <label for="ao-cls-major">专业 *</label>
              <WsSelect
                id="ao-cls-major"
                v-model="classForm.major_id"
                :options="majorOptions"
                aria-label="专业"
                :disabled="classDialogBusy || majorsLoading"
              />
            </div>
            <div class="class-dialog-grid">
              <div class="ws-field">
                <label for="ao-cls-year">入学年份 *</label>
                <input id="ao-cls-year" v-model.number="classForm.entry_year" class="ws-input" type="number" min="1900" max="9999" required placeholder="如 2026" :disabled="classDialogBusy" />
              </div>
              <div class="ws-field">
                <label for="ao-cls-code">行政班编码 *</label>
                <input id="ao-cls-code" v-model="classForm.code" class="ws-input ws-mono" required maxlength="80" placeholder="如 24621601" :disabled="classDialogBusy" />
              </div>
            </div>
            <div class="ws-field">
              <label for="ao-cls-name">行政班名称 *</label>
              <input id="ao-cls-name" v-model="classForm.name" class="ws-input" required maxlength="160" placeholder="如 2026级1班" :disabled="classDialogBusy" />
            </div>
            <div class="ws-field">
              <label for="ao-cls-reason">原因 *</label>
              <input id="ao-cls-reason" v-model="classForm.reason" class="ws-input" required maxlength="500" placeholder="如：新生分班" :disabled="classDialogBusy" />
            </div>
            <p v-if="classDialogError" role="alert" class="ws-alert is-danger">{{ classDialogError }}</p>
          </form>
        </div>
        <template #footer>
          <button type="button" class="ws-btn" data-cancel :disabled="classDialogBusy" @click="classDialogOpen = false">取消</button>
          <button type="submit" form="admin-class-form" class="ws-btn ws-btn-primary" :disabled="classDialogBusy || !classDialogReady">
            {{ classDialogBusy ? '正在创建…' : '创建行政班' }}
          </button>
        </template>
      </WsDialog>
    </div>
  </AppLayout>
</template>

<style scoped>
.account-panel--student .account-form { max-width: none; }
.student-form-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 220px), 1fr)); gap: 16px; }
.student-form-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 12px; }
.class-dialog-backdrop { position: fixed; inset: 0; z-index: 1100; display: grid; place-items: center; padding: var(--space-4); background: color-mix(in oklch, var(--fg) 35%, transparent); }
.class-dialog { width: min(100%, 560px); max-height: 90vh; overflow: auto; padding: var(--space-5); border: 1px solid var(--border); border-radius: var(--radius-lg); background: var(--surface); box-shadow: var(--shadow-lg); }
.class-dialog-head { display: flex; align-items: flex-start; justify-content: space-between; gap: var(--space-3); margin-bottom: var(--space-4); }
.class-dialog-head h2 { margin: 0; font-size: var(--text-xl); }
.class-dialog-head p { margin: var(--space-1) 0 0; color: var(--muted); font-size: var(--text-sm); }
.class-dialog-close { display: inline-flex; flex: none; align-items: center; justify-content: center; width: 30px; height: 30px; padding: 0; border: 0; border-radius: var(--radius-md); background: transparent; color: var(--muted); }
.class-dialog-close:hover { background: var(--surface-sunken); color: var(--fg); }
.class-dialog-form { max-width: none; }
.class-dialog-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; }
.class-dialog-actions { display: flex; justify-content: flex-end; gap: var(--space-2); }
@media (max-width: 600px) { .class-dialog-grid { grid-template-columns: 1fr; } }

/* 教师端 H07：仅 .account-page--teacher 生效，管理员旧样式不变。 */
.account-page--teacher { gap: 18px; }
.account-page--teacher .ta-page-head { margin-bottom: 0; }
.teacher-account-context { display: flex; align-items: center; gap: 8px; padding: 10px 14px; border: 1px solid #e1e4df; background: #f7f7f3; color: #37433f; font-size: 13px; }
.teacher-account-context svg { flex: none; color: #136548; }
.teacher-account-tabs { margin-top: 2px; }
.teacher-account-tabs .ta-tab { min-height: 46px; font-size: 15px; }
.teacher-account-layout { display: grid; grid-template-columns: minmax(0, 1fr) 280px; gap: 36px; align-items: start; }
.teacher-account-main { min-width: 0; display: grid; gap: 18px; }
.account-page--teacher .account-panel { padding: 0; border: 0; border-radius: 0; background: transparent; }
.teacher-account-panel { display: flex; flex-direction: column; gap: 18px; }
.teacher-account-panel .operation-heading { min-height: 0; gap: 6px; }
.account-page--teacher .operation-heading h2 { margin: 0; color: #222a29; font: 600 21px/1.35 Georgia, "Noto Serif SC", "SimSun", serif; }
.account-page--teacher .operation-heading p { margin: 0; color: #66706c; font-size: 13px; line-height: 1.7; }
.account-page--teacher .account-form { display: grid; gap: 16px; max-width: none; }
.account-page--teacher .account-form label { display: grid; gap: 7px; color: #222a29; font-size: 13px; font-weight: 500; }
.account-page--teacher .account-form input:not([type="file"]):not([type="checkbox"]):not([type="radio"]),
.account-page--teacher .account-form select,
.account-page--teacher .account-form textarea { width: 100%; min-width: 0; min-height: 40px; padding: 8px 11px; border: 1px solid #cfd5cf; border-radius: 4px; background: #fff; color: #222a29; font: inherit; font-size: 14px; font-weight: 400; }
.account-page--teacher .account-form input:focus,
.account-page--teacher .account-form select:focus,
.account-page--teacher .account-form textarea:focus { border-color: #136548; outline: 0; box-shadow: 0 0 0 3px rgb(19 101 72 / 10%); }
.account-page--teacher .account-form input[type="file"] { padding: 12px; border: 1px dashed #cfd5cf; border-radius: 4px; background: #f7f7f3; font-weight: 400; }
.account-page--teacher .student-form-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px 18px; }
.account-page--teacher .student-form-wide { grid-column: 1 / -1; }
.account-page--teacher .student-form-actions { gap: 10px; margin-top: 2px; }
.account-page--teacher .ta-btn { display: inline-flex; align-items: center; justify-content: center; gap: 6px; min-height: 37px; padding: 0 16px; border: 1px solid #cfd5cf; border-radius: 4px; background: #fff; color: #222a29; font-size: 14px; font-weight: 500; line-height: 1.2; white-space: nowrap; cursor: pointer; }
.account-page--teacher .ta-btn:hover:not(:disabled) { border-color: #8f9e96; background: #f8f9f6; }
.account-page--teacher .ta-btn:disabled { opacity: .48; cursor: not-allowed; }
.account-page--teacher .ta-btn-primary { border-color: #136548; background: #136548; color: #fff; }
.account-page--teacher .ta-btn-primary:hover:not(:disabled) { border-color: #0e5239; background: #0e5239; }
.account-page--teacher .ta-btn-ghost { background: #fff; }
.account-page--teacher .ta-btn-sm { min-height: 32px; padding-inline: 10px; font-size: 13px; }
.account-page--teacher .operation-submit { align-self: flex-start; min-height: 40px; padding-inline: 20px; }
.account-page--teacher .teacher-account-notice { margin: 0; padding: 12px 14px; border-left: 3px solid #136548; border-radius: 0; background: #eef4ef; color: #28483c; font-size: 13px; line-height: 1.65; }
.account-page--teacher .account-error.ta-alert { margin: 0; }
.teacher-account-side { position: sticky; top: 92px; padding-left: 28px; border-left: 1px solid #e1e4df; }
.teacher-account-side h2 { margin: 0 0 18px; color: #222a29; font: 600 20px/1.35 Georgia, "Noto Serif SC", "SimSun", serif; }
.teacher-account-side dl { display: grid; gap: 0; margin: 0; }
.teacher-account-side dl > div { padding: 13px 0; border-bottom: 1px solid #e1e4df; }
.teacher-account-side dt { color: #222a29; font-size: 14px; font-weight: 600; }
.teacher-account-side dd { margin: 5px 0 0; color: #66706c; font-size: 12.5px; line-height: 1.7; overflow-wrap: anywhere; }
.teacher-account-side .ta-help { margin-top: 16px; color: #66706c; font-size: 12px; line-height: 1.7; }
.account-page--teacher .account-actions { justify-content: space-between; margin-bottom: 10px; }
.account-page--teacher .account-actions h2 { margin: 0; font: 600 19px/1.35 Georgia, "Noto Serif SC", "SimSun", serif; }
.account-page--teacher .account-data { width: 100%; border-collapse: collapse; table-layout: auto; font-size: 13.5px; }
.account-page--teacher .account-data th { height: 40px; padding: 0 10px; border-bottom: 1px solid #cfd5cf; background: #f6f6f2; color: #37433f; font-size: 12.5px; font-weight: 500; text-align: left; }
.account-page--teacher .account-data td { padding: 10px; border-bottom: 1px solid #e1e4df; color: #222a29; overflow-wrap: anywhere; text-align: left; vertical-align: top; }
.account-page--teacher .account-data td p { margin: 3px 0 0; color: #66706c; font-size: 12px; }
.account-page--teacher .ta-table-wrap { overflow-x: auto; }
.account-page--teacher .teacher-account-audit { margin-top: 4px; }
.account-page--teacher .ta-error { margin: 0; font-size: 12.5px; }
.class-dialog-lead { margin: 0 0 16px; color: #66706c; font-size: 13px; line-height: 1.65; }
.account-page--teacher .class-dialog { width: auto; max-height: none; padding: 0; border: 0; border-radius: 0; background: transparent; box-shadow: none; }
.account-page--teacher .class-dialog-form { max-width: none; }
.account-page--teacher .class-dialog-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
@media (max-width: 1080px) {
  .teacher-account-layout { grid-template-columns: 1fr; gap: 22px; }
  .teacher-account-side { position: static; padding: 16px 0 0; border-left: 0; border-top: 1px solid #e1e4df; }
  .teacher-account-side dl { grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 0 20px; }
}
@media (max-width: 720px) {
  .account-page--teacher .student-form-grid { grid-template-columns: 1fr; }
  .teacher-account-tabs { overflow-x: auto; }
  .teacher-account-tabs .ta-tab { min-height: 44px; }
  .account-page--teacher .student-form-actions { align-items: stretch; flex-direction: column; }
  .account-page--teacher .student-form-actions .ta-btn { width: 100%; min-height: 44px; }
  .account-page--teacher .ta-btn { min-height: 44px; }
  .account-page--teacher .class-dialog-grid { grid-template-columns: 1fr; }
}

/* ── 管理员 AD06/AD09/AD10/AD11/AD71/AD72 样式（仅 .ao-* 生效） ──────── */
.ao-page { gap: 18px; }
.ao-head { margin-bottom: 0; }
.ao-tabs { margin-top: 2px; }
.ao-key-alert { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px; }
.ao-two-col { display: grid; grid-template-columns: minmax(0, 1fr) 310px; gap: 40px; align-items: start; padding-top: 6px; }
.ao-main { min-width: 0; max-width: 740px; }
.ao-section-title { margin-bottom: 18px; }
.ao-form { display: grid; gap: 18px; }
.ao-form-row { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px 20px; }
.ao-note { margin: 0; border-left-color: var(--ws-muted); background: var(--ws-surface-subtle); color: var(--ws-ink); }
.ao-file-box { display: flex; align-items: center; justify-content: space-between; gap: 12px; min-height: 44px; padding: 8px 14px; border: 1px solid var(--ws-border-strong); border-radius: var(--ws-radius); background: var(--ws-canvas); }
.ao-file-meta { display: flex; flex-wrap: wrap; align-items: baseline; gap: 6px 14px; min-width: 0; }
.ao-file-name { color: var(--ws-ink); font-size: var(--ws-body-size); overflow-wrap: anywhere; }
.ao-form-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 12px 18px; padding-top: 2px; }
.ao-inline-link { font-size: var(--ws-secondary-size); }
.ao-fieldset legend { font-size: var(--ws-secondary-size); font-weight: 500; color: var(--ws-ink); }
.ao-radio { display: inline-flex; align-items: center; gap: 6px; font-size: var(--ws-body-size); cursor: pointer; }
.ao-notice-row { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px; margin: 0; }
.ao-rail { min-width: 0; padding-left: 32px; border-left: 1px solid var(--ws-border); }
.ao-rail-list { margin: 0; }
.ao-rail-list > div { padding: 14px 0; border-bottom: 1px solid var(--ws-border); }
.ao-rail-list > div:first-child { padding-top: 0; }
.ao-rail-list > div:last-child { border-bottom: 0; }
.ao-rail-list dt { color: var(--ws-ink); font-size: var(--ws-body-size); font-weight: 600; }
.ao-rail-list dd { margin: 6px 0 0; color: var(--ws-muted); font-size: var(--ws-secondary-size); line-height: 1.65; }
.ao-batches-wrap { display: flex; flex-direction: column; gap: 16px; padding-top: 4px; }
.ao-batch-toolbar { justify-content: space-between; gap: 12px; }
.ao-batch-filters { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.ao-filter-item { min-width: 140px; }
.ao-searchbox { position: relative; display: flex; align-items: center; width: 240px; max-width: 100%; }
.ao-search-icon { position: absolute; left: 12px; color: var(--ws-muted); pointer-events: none; }
.ao-search-input { padding-left: 34px; }
.ao-batch-kind { display: block; color: var(--ws-ink); font-weight: 600; }
.ao-batch-time { display: block; margin-top: 2px; color: var(--ws-muted); font-size: 12px; }
.ao-status-text.is-ok { color: var(--ws-primary); }
.ao-status-text.is-warn { color: var(--ws-warning); }
.ao-status-text.is-danger { color: var(--ws-danger); }
.ao-status-text.is-neutral { color: var(--ws-ink); }
.ao-batch-actions { white-space: nowrap; }
.ao-cred-btn { margin-left: 12px; }
.ao-cred-note { padding-top: 8px; }
.ao-cred-note h3 { margin: 0 0 6px; font-size: var(--ws-body-size); font-weight: 600; color: var(--ws-ink); }
.ao-cred-note p { margin: 0; color: var(--ws-muted); font-size: var(--ws-secondary-size); }
.ao-audit-section { margin-top: 12px; padding-top: 24px; border-top: 1px solid var(--ws-border); display: flex; flex-direction: column; gap: 12px; }
.ao-audit-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px; }
.ao-audit-tools { display: flex; align-items: center; gap: 14px; font-size: var(--ws-secondary-size); }
.ao-cred-dialog { display: grid; gap: 16px; }
.ao-cred-dialog .ws-alert { margin: 0; }
.ao-kv { margin: 0; border-top: 1px solid var(--ws-border); }
.ao-kv > div { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; padding: 11px 0; border-bottom: 1px solid var(--ws-border); font-size: var(--ws-secondary-size); }
.ao-kv dt { color: var(--ws-muted); }
.ao-kv dd { margin: 0; color: var(--ws-ink); text-align: right; overflow-wrap: anywhere; }
.ao-class-dialog { width: auto; max-height: none; padding: 0; border: 0; border-radius: 0; background: transparent; box-shadow: none; }
.ao-class-lead { margin: 0 0 14px; }
@media (max-width: 980px) {
  .ao-two-col { grid-template-columns: 1fr; gap: 26px; }
  .ao-main { max-width: none; }
  .ao-rail { padding-left: 0; padding-top: 22px; border-left: 0; border-top: 1px solid var(--ws-border); }
}
@media (max-width: 640px) {
  .ao-form-row { grid-template-columns: 1fr; }
  .ao-searchbox { width: 100%; }
}
</style>
