<script setup>
import { randomUuid } from '../utils/randomUuid.js'
import { pickDefaultOffering } from '../utils/courseOffering.js'
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'
import AppIcon from '../components/ui/AppIcon.vue'
import TeacherActionMenu from '../components/teacher/ui/TeacherActionMenu.vue'
import TeacherDialog from '../components/teacher/ui/TeacherDialog.vue'
import TeacherSelect from '../components/teacher/ui/TeacherSelect.vue'
import GradebookEntryDrawer from '../components/teacher/gradebook/GradebookEntryDrawer.vue'
import GradebookImpactDialog from '../components/teacher/gradebook/GradebookImpactDialog.vue'
import { preflightFromError, requestGradebookPreflight } from '../components/teacher/gradebook/preflight.js'
import { isNavigationApproved, registerDraftSource } from '../composables/useTeacherLeaveGuard.js'
import { useAuthStore } from '../stores/auth.js'
import { gradebookAPI } from '../api/gradebook.js'
import { downloadBlob, errorMessage } from '../api/accountManagement.js'
import { formatDateTime } from '../utils/format.js'
import {
  BLOCKER_LABELS, NON_BLOCKING_STATUS_CODES, PENDING_ISSUES, SOURCE_KIND_LABELS, STUDENT_BLOCKER_CODES,
  cellBlockerCode, cellHint, cellIssue, cellLabel, cellStatusKey, cellTone, formatWeight, gradeChoiceDisplay,
  gradebookDraftKey, sourceLabel, summarizeBlockers, summarizeStatuses,
} from '../utils/gradebook.js'

const route = useRoute()
const router = useRouter()
const props = defineProps({ courseId: { type: [String, Number], default: null } })
const auth = useAuthStore()
const isStudent = computed(() => auth.user?.role === 'student')
const isAdmin = computed(() => auth.user?.role === 'admin' || auth.role === 'admin' || auth.isAdmin === true || String(route.path || '').startsWith('/admin'))
const teacherKey = computed(() => String(auth.user?.id ?? auth.user?.username ?? 'anonymous'))
const teacherName = computed(() => auth.user?.real_name || auth.user?.nickname || auth.user?.username || '')

const offerings = ref([])
const offeringId = ref('')
const data = ref(null)
const config = ref([])
const history = ref([])
const viewing = ref(null)
const selectedStudent = ref(null)
let entryReturnFocus = null
const entryFocusKey = ref('')
const entryDirty = ref(false)
const entryDrafts = reactive(new Map())
const adjustmentOpen = ref(false)
const adjustmentStudent = ref('')
const adjustmentScore = ref('')
const adjustmentReason = ref('')
const adjustError = ref('')
const busy = ref(false)
const loading = ref(false)
const offeringsLoading = ref(true)
const draftLoading = ref(false)
const error = ref('')
const message = ref('')
const publishReason = ref('')
const archiveReason = ref('')
const restoreReason = ref('')
const switchConfirm = ref(false)
const pendingOffering = ref('')
const refreshConfirm = ref(false)
const view = ref('sheet')
const search = ref('')
const issueFilter = ref('')
const statusFilter = ref('')
const columnFilter = ref('')
const expandedCategories = ref({})
const exportingSnapshot = ref('')
const diffOpen = ref(false)
const publishDialogOpen = ref(false)
const impactDialog = ref(null)
const leaveDialogOpen = ref(false)

let requestVersion = 0
let pageActive = true
let snapshotRequestVersion = 0
let exportRequestVersion = 0
let requestedSnapshotId = null
let configOfferingId = null
let pendingLeaveNext = null
let leaveApprovedByShell = false
let restoringOfferingQuery = false

const hasAnyEntryDrafts = computed(() => entryDrafts.size > 0)
const dirtyStudentNames = computed(() => {
  if (!entryDrafts.size) return []
  const names = []
  const byId = new Map((rows.value || []).map(row => [String(row.student_id), row.student_name]))
  for (const key of entryDrafts.keys()) {
    const sid = String(key).split(':').at(-1)
    const name = byId.get(sid)
    if (name) names.push(name)
  }
  return names
})
const unregisterDraft = registerDraftSource(`gradebook:${randomUuid()}`, {
  label: '成绩簿未保存的计分设置或分项草稿',
  handlesRouteGuard: true,
  isDirty: () => configDirty.value || hasAnyEntryDrafts.value,
})

const chosenOffering = computed(() => offerings.value.find(item => String(item.id) === String(offeringId.value)))
const readOnly = computed(() => isStudent.value || chosenOffering.value?.read_only || data.value?.read_only)
const currentSnapshot = computed(() => viewing.value || data.value?.snapshot || null)
const sheetSnapshot = computed(() => viewing.value
  || (isStudent.value ? currentSnapshot.value : null)
  || (readOnly.value && !data.value?.draft ? data.value?.snapshot : null))
const shownConfig = computed(() => {
  if (viewing.value) return viewing.value.payload?.config || []
  if (isStudent.value) return currentSnapshot.value?.payload?.config || []
  if (readOnly.value && sheetSnapshot.value) return sheetSnapshot.value.payload?.config || []
  return data.value?.config || []
})
const columns = computed(() => shownConfig.value.flatMap(group => group.columns || []))
const draftColumns = computed(() => (data.value?.config || []).flatMap(group => group.columns || []))
const rows = computed(() => {
  if (viewing.value || isStudent.value) return currentSnapshot.value?.payload?.rows || []
  if (data.value?.draft) return data.value.draft.rows || []
  if (readOnly.value && data.value?.snapshot) return data.value.snapshot.payload?.rows || []
  return []
})
const draftRows = computed(() => data.value?.draft?.rows || [])
const rowByStudent = computed(() => new Map((draftRows.value || []).map(row => [String(row.student_id), row])))
const rosterCount = computed(() => data.value?.roster_count ?? (data.value?.draft ? rows.value.length : null))
const draftReady = computed(() => isStudent.value || Boolean(viewing.value) || readOnly.value || Boolean(data.value?.draft))
const weightTotalRaw = computed(() => config.value.reduce((sum, item) => sum + Number(item.weight || 0), 0))
const weightTotal = computed(() => formatWeight(weightTotalRaw.value))
const blockers = computed(() => data.value?.draft?.blockers || [])
const canEditSheet = computed(() => !isStudent.value && !readOnly.value && !viewing.value && Boolean(data.value?.draft))
const savedConfig = computed(() => normalizeLoadedConfig(data.value?.config))
const configSaved = computed(() => Boolean(data.value && (data.value.config_saved ?? Number(data.value.revision || 0) > 0)))
const configDirty = computed(() => !isStudent.value && data.value
  && JSON.stringify(canonicalConfig(config.value)) !== JSON.stringify(canonicalConfig(savedConfig.value)))
const configReady = computed(() => configSaved.value && !configDirty.value)
const pendingColumns = computed(() => (isStudent.value || viewing.value ? [] : config.value
  .flatMap(category => (category.columns || [])
    .filter(column => category.weight_mode === 'custom'
      && (column.weight === '' || column.weight === null || column.weight === undefined))
    .map(column => ({ ...column, categoryTitle: category.title })))))
const duplicateSourceTitles = computed(() => {
  const counts = new Map()
  for (const source of data.value?.sources || []) counts.set(source.title, (counts.get(source.title) || 0) + 1)
  return new Set([...counts.entries()].filter(([, count]) => count > 1).map(([title]) => title))
})

const rowMeta = computed(() => {
  const result = {}
  const globalBlockers = []
  const blockersByStudent = new Map()
  // 历史快照不能混入当前草稿的阻塞原因。
  for (const blocker of sheetSnapshot.value ? [] : blockers.value) {
    if (blocker.student_id == null) globalBlockers.push(blocker)
    else {
      const key = String(blocker.student_id)
      if (!blockersByStudent.has(key)) blockersByStudent.set(key, [])
      blockersByStudent.get(key).push(blocker)
    }
  }
  for (const student of rows.value) {
    let pending = 0
    const issues = []
    for (const column of columns.value) {
      if (PENDING_ISSUES.includes(cellIssue(student.cells?.[column.key], column))) {
        pending += 1
        issues.push(`${column.title}：${cellHint(student.cells?.[column.key], column) || '待处理'}`)
      }
    }
    const rowBlockers = [...globalBlockers, ...(blockersByStudent.get(String(student.student_id)) || [])]
    const ready = pending === 0 && rowBlockers.length === 0 && student.final_score !== null && student.final_score !== undefined
    result[student.student_id] = { pending, ready, tooltip: [...issues, ...rowBlockers.map(item => item.message).filter(Boolean)].join('；') }
  }
  return result
})
const readyStudentCount = computed(() => Object.values(rowMeta.value).filter(item => item.ready).length)

const blockerSummary = computed(() => summarizeBlockers(data.value?.draft || null, draftRows.value, draftColumns.value))
const statusSummary = computed(() => summarizeStatuses(data.value?.draft || null, draftRows.value, draftColumns.value))
const blockingGroups = computed(() => blockerSummary.value.groups)
const otherStatusGroups = computed(() => statusSummary.value.groups.filter(group => NON_BLOCKING_STATUS_CODES.includes(group.code)))

const blockerItems = computed(() => (data.value?.draft?.blockers || []).map((blocker, index) => {
  const columnKey = String(blocker.column || blocker.column_key || '')
  const column = draftColumns.value.find(item => item.key === columnKey)
  const categoryKey = String(blocker.category || blocker.category_key || '')
  const category = (data.value?.config || []).find(item => item.key === categoryKey)
    || (data.value?.config || []).find(item => (item.columns || []).some(child => child.key === columnKey))
  const student = blocker.student_id != null ? rowByStudent.value.get(String(blocker.student_id)) : null
  const code = blockerInfoCode(blocker, column, student)
  const label = blocker.label || BLOCKER_LABELS[code] || code || '发布阻塞'
  const detailParts = []
  if (student) detailParts.push(student.student_name || '学生')
  if (column) detailParts.push(column.title)
  if (!column && category) detailParts.push(category.title)
  if (blocker.message) detailParts.push(blocker.message)
  return {
    key: `${index}-${blocker.student_id ?? 'global'}-${columnKey || categoryKey || code}`,
    raw: blocker,
    code,
    label,
    summary: detailParts.join(' · ') || '需要处理',
    studentId: blocker.student_id ?? null,
    columnKey,
    categoryKey: category?.key || categoryKey,
  }
}))

const scopedColumns = computed(() => columnFilter.value ? draftColumns.value.filter(column => column.key === columnFilter.value) : draftColumns.value)
const issueFilterOptions = computed(() => {
  const options = [{ value: '', label: '全部问题', description: '仅统计发布阻塞原因' }]
  for (const group of blockingGroups.value) {
    const selectable = STUDENT_BLOCKER_CODES.includes(group.code)
    options.push({
      value: group.code,
      label: `${group.label}（${group.count}）`,
      description: selectable ? (group.studentCount ? `涉及 ${group.studentCount} 人` : '') : '请到「发布与历史」核对或处理',
      disabled: !selectable,
    })
  }
  return options
})
const columnFilterOptions = computed(() => {
  const options = [{ value: '', label: '全部分项', description: `${draftColumns.value.length} 个二级分项` }]
  for (const category of data.value?.config || []) {
    for (const column of category.columns || []) {
      options.push({ value: column.key, label: column.title, description: category.title })
    }
  }
  return options
})
function rowHasBlockerCode(student, code) {
  return scopedColumns.value.some(column => cellBlockerCode(student.cells?.[column.key], column) === code)
}
function rowHasStatus(student, code) {
  return scopedColumns.value.some(column => cellStatusKey(student.cells?.[column.key], column) === code)
}
const filteredRows = computed(() => {
  const keyword = search.value.trim().toLocaleLowerCase()
  return rows.value.filter(student => {
    if (keyword) {
      const haystack = `${student.student_no || ''} ${student.student_name || ''}`.toLocaleLowerCase()
      if (!haystack.includes(keyword)) return false
    }
    if (issueFilter.value && !rowHasBlockerCode(student, issueFilter.value)) return false
    if (statusFilter.value && !rowHasStatus(student, statusFilter.value)) return false
    return true
  })
})
const hasFilters = computed(() => Boolean(search.value.trim() || issueFilter.value || statusFilter.value || columnFilter.value))

function blockerInfoCode(blocker, column, student) {
  if (blocker.code) return String(blocker.code)
  const text = String(blocker.message || '')
  if (blocker.student_id != null) {
    const cell = column ? student?.cells?.[column.key] : null
    if (cell && column) {
      const fromCell = cellBlockerCode(cell, column)
      if (fromCell) return fromCell
    }
    if (/待分配|比例|权重/.test(text)) return 'UNALLOCATED_WEIGHTS'
    if (/免修/.test(text)) return 'CATEGORY_ALL_EXEMPT'
    if (/来源|公开|尚未就绪|评分中/.test(text)) return 'SOURCE_NOT_READY'
    if (/未安排/.test(text)) return 'CATEGORY_ALL_NOT_ASSIGNED'
    return 'MANUAL_PENDING'
  }
  if (blocker.column || blocker.column_key) {
    if (/比例|权重|分配/.test(text)) return 'UNALLOCATED_WEIGHTS'
    return 'COLUMN_BLOCKER'
  }
  if (blocker.category || blocker.category_key) {
    if (/待分配/.test(text)) return 'UNALLOCATED_WEIGHTS'
    if (/免修/.test(text)) return 'CATEGORY_ALL_EXEMPT'
    if (/未安排/.test(text)) return 'CATEGORY_ALL_NOT_ASSIGNED'
    if (/可计分|全部/.test(text)) return 'CATEGORY_NO_SCORABLE_ITEMS'
    return 'CATEGORY_BLOCKER'
  }
  return 'OTHER'
}

const BLOCKER_DESCRIPTIONS = {
  MISSING_CONFIRMATION_PENDING: '请核对未交部分；确认后未提交部分记 0 分，未确认前不能发布。',
  SOURCE_NOT_READY: '查看原始提交状态；来源就绪后自动计入，当前不写成 0 分。',
  MANUAL_PENDING: '人工录入百分制成绩，或明确标记暂缓、缺交、免修。',
  UNALLOCATED_WEIGHTS: '自动关联分项尚未分配栏目内比例，请到计分设置确认。',
  CATEGORY_WEIGHTS_INCOMPLETE: '二级分项比例合计必须为 100%。',
  CATEGORY_UNALLOCATED: '栏目内比例尚未分配完整。',
  CATEGORY_ALL_EXEMPT: '整个一级栏目全部免修，无可计分项；请调整处理方式或栏目配置。',
  CATEGORY_ALL_NOT_ASSIGNED: '整个一级栏目均未安排，请核对任务名单或栏目配置。',
  CATEGORY_NO_SCORABLE_ITEMS: '整个一级栏目没有可计分分项，请调整栏目配置。',
  CATEGORY_BLOCKER: '栏目内比例或可计分分项需要调整。',
  COLUMN_BLOCKER: '分项的计分设置需要核对。',
}
function blockerDescription(code) {
  return BLOCKER_DESCRIPTIONS[code] || '请根据具体阻塞项核对后处理。'
}
function blockerActionLabel(code) {
  if (code === 'MISSING_CONFIRMATION_PENDING') return '逐项核对'
  if (code === 'SOURCE_NOT_READY') return '查看来源'
  if (STUDENT_BLOCKER_CODES.includes(code)) return '去录入'
  return '去调整计分设置'
}
function statusGroupLabel(code) {
  return statusSummary.value.groups.find(group => group.code === code)?.label || code
}

const configIssues = computed(() => {
  const issues = []
  if (!config.value.length) issues.push('至少保留一个一级栏目')
  if (Math.abs(weightTotalRaw.value - 100) > 0.0001) {
    issues.push(`一级栏目占比合计 ${weightTotal.value}%，必须调整为 100%`)
  }
  const sources = new Map()
  for (const category of config.value) {
    if (!String(category.title || '').trim()) issues.push('一级栏目名称不能为空')
    if (!category.columns?.length) issues.push(`「${category.title || '未命名栏目'}」至少保留一个二级分项`)
    if (category.weight_mode === 'custom') {
      const assigned = (category.columns || []).filter(column => column.weight !== '' && column.weight !== null && column.weight !== undefined)
      const sum = assigned.reduce((total, column) => total + Number(column.weight || 0), 0)
      if (assigned.length === (category.columns || []).length && Math.abs(sum - 100) > 0.0001) {
        issues.push(`「${category.title || '未命名栏目'}」栏目内占比合计 ${formatWeight(sum)}%，必须为 100%`)
      } else if (assigned.length < (category.columns || []).length && sum > 100.0001) {
        issues.push(`「${category.title || '未命名栏目'}」已分配占比不能超过 100%`)
      }
    }
    for (const column of category.columns || []) {
      if (!String(column.title || '').trim()) issues.push('二级分项名称不能为空')
      if (column.source_kind !== 'manual' && !column.source_id) {
        issues.push(`「${column.title || '未命名分项'}」尚未选择成绩来源`)
      }
      if (column.source_kind !== 'manual' && column.source_id) {
        const key = `${column.source_kind}:${column.source_id}`
        if (sources.has(key)) issues.push(`「${column.title}」与「${sources.get(key)}」使用了同一个成绩来源`)
        else sources.set(key, column.title)
      }
    }
  }
  return issues
})
const weightBalanced = computed(() => Math.abs(weightTotalRaw.value - 100) < 0.0001)

const sheetTitle = computed(() => {
  if (viewing.value) return `历史版本 ${viewing.value.revision}`
  if (isStudent.value) return '我的已发布成绩'
  if (sheetSnapshot.value) return `官方成绩 · 版本 ${sheetSnapshot.value.revision}`
  if (data.value?.draft) return '当前成绩草稿'
  return '成绩明细'
})
const pageTitle = computed(() => isStudent.value ? '我的已发布成绩' : '课程成绩簿')
const courseTitle = computed(() => chosenOffering.value?.course_title || data.value?.course_title || '')
const pageSubParts = computed(() => {
  const offeringTeacher = chosenOffering.value?.teacher_name || data.value?.teacher_name || ''
  const rolePart = isAdmin.value
    ? (offeringTeacher ? `任课教师：${offeringTeacher} · 管理员视图` : '管理员视图')
    : (teacherName.value ? `任课教师：${teacherName.value}` : '')
  return [
    courseTitle.value,
    chosenOffering.value ? offeringLabel(chosenOffering.value) : '',
    rolePart,
  ].filter(Boolean)
})
const canPublish = computed(() => !readOnly.value && !viewing.value && configReady.value
  && Boolean(data.value?.draft?.preview_hash) && rows.value.length > 0 && blockerSummary.value.total === 0)
const publishBlockedReason = computed(() => {
  if (isStudent.value) return ''
  if (readOnly.value) return '该授课班级或学期已归档，成绩只读，不能发布。'
  if (viewing.value) return '正在查看历史版本，请先返回当前草稿后再发布。'
  if (!configSaved.value) return '当前仍为默认计分模板，请先在「计分设置」保存栏目与比例以生成成绩汇总。'
  if (configDirty.value) return '计分设置尚未保存，请先保存或放弃修改后再发布。'
  if (draftLoading.value) return '正在汇总成绩，请稍候。'
  if (!data.value?.draft?.preview_hash) return '成绩预览尚未就绪，暂时不能发布。'
  if (!rows.value.length) return '班级暂无学生，不能发布。'
  if (blockerSummary.value.total > 0) return `草稿 r${data.value.revision} 仍有 ${blockerSummary.value.total} 项待处理，暂不能发布。`
  return ''
})
const previewSummary = computed(() => ({
  course: courseTitle.value || '当前课程',
  className: chosenOffering.value ? offeringLabel(chosenOffering.value) : '当前班级',
  roster: rosterCount.value ?? rows.value.length,
  ready: readyStudentCount.value,
  adjusted: draftRows.value.filter(row => row.adjustment).length,
  draftRevision: data.value?.revision ?? '—',
  officialRevision: data.value?.snapshot?.revision ?? null,
  reason: publishReason.value,
}))
const archiveReady = computed(() => Boolean(data.value?.snapshot
  && data.value.snapshot.payload?.book_revision === data.value.revision))
const alreadyArchived = computed(() => Boolean(data.value?.snapshot
  && history.value.some(snapshot => snapshot.kind === 'archive'
    && snapshot.source_snapshot_id === data.value.snapshot.id
    && snapshot.revision === data.value.revision)))
const archiveBlockedReason = computed(() => {
  if (viewing.value) return '正在查看历史版本，请先返回当前草稿后再归档。'
  if (configDirty.value) return '计分设置尚未保存，请先保存或放弃修改后再归档。'
  if (!data.value?.snapshot) return '请先发布一个完整成绩版本，再进行归档。'
  if (alreadyArchived.value) return '当前官方版本已经归档，无需重复归档。'
  if (!archiveReady.value) return '当前有未发布修改，请先发布新版本后再归档；归档不会代替发布。'
  return ''
})
const canArchive = computed(() => archiveReady.value && !alreadyArchived.value && !configDirty.value && !viewing.value)
const selectedAdjustment = computed(() => {
  const student = rows.value.find(item => String(item.student_id) === String(adjustmentStudent.value))
  return student?.adjustment || null
})
const exportItems = computed(() => [
  { key: 'xlsx', label: 'Excel 工作簿（.xlsx）', hint: `官方 v${currentSnapshot.value?.revision ?? '—'} 冻结快照` },
  { key: 'csv', label: 'CSV 表格（.csv）', hint: 'UTF-8 编码，可直接在表格软件打开' },
])
const exportDisabledReason = computed(() => loading.value ? '正在加载成绩簿，请稍候。' : '尚未发布官方版本，暂不能导出官方成绩；请先在「发布与历史」中发布，学生才能看到并导出官方快照。')

const diffRows = computed(() => {
  const draftList = data.value?.draft?.rows || []
  const officialList = data.value?.snapshot?.payload?.rows || []
  const officialConfig = data.value?.snapshot?.payload?.config || []
  const draftConfig = data.value?.config || []
  const allColumns = new Map()
  for (const category of [...draftConfig, ...officialConfig]) {
    for (const column of category.columns || []) if (!allColumns.has(column.key)) allColumns.set(column.key, { ...column, categoryTitle: category.title })
  }
  const officialById = new Map(officialList.map(row => [String(row.student_id), row]))
  const draftById = new Map(draftList.map(row => [String(row.student_id), row]))
  const ids = [...new Set([...draftList.map(r => String(r.student_id)), ...officialList.map(r => String(r.student_id))])]
  const changes = []
  for (const id of ids) {
    const before = officialById.get(id)
    const after = draftById.get(id)
    const name = after?.student_name || before?.student_name || '学生'
    const no = after?.student_no || before?.student_no || ''
    const items = []
    const beforeFinal = before?.final_score ?? '待完成'
    const afterFinal = after?.final_score ?? '待完成'
    if (String(beforeFinal) !== String(afterFinal)) items.push({ title: '总评', from: String(beforeFinal), to: String(afterFinal) })
    for (const column of allColumns.values()) {
      const from = diffCellText(before?.cells?.[column.key], column)
      const to = diffCellText(after?.cells?.[column.key], column)
      if (from !== to) items.push({ title: column.title, from, to })
    }
    if (items.length) changes.push({ studentId: id, name, no, items })
  }
  return changes
})

function diffCellText(cell, column) {
  if (!cell) return '—'
  const issue = cellIssue(cell, column)
  if (issue === 'exempt') return '免修'
  if (issue === 'missing') return '已记缺交（0 分）'
  if (issue === 'not_assigned') return '未安排'
  if (issue === 'missing_pending') return '缺交待确认'
  if (issue === 'source_pending') return cell.message || '来源未就绪'
  if (issue === 'manual' || issue === 'pending') return cell.message || '待处理'
  if (issue === 'override') return `人工覆盖 ${cell.score ?? cell.entry_score ?? '—'}`
  if (issue === 'auto_scored') return `自动 ${cell.score ?? '—'}`
  return cell.state === 'scored' ? String(cell.score ?? '—') : cellLabel(cell)
}

function offeringLabel(offering) {
  const term = offering.term_name || ''
  const name = offering.class_name || '课程教学班'
  return term && !name.includes(term) ? `${name} · ${term}` : name
}
const offeringOptions = computed(() => offerings.value.map(item => ({
  value: String(item.id),
  label: offeringLabel(item),
  description: [item.course_title, item.status === 'archived' ? '已归档' : '', item.read_only ? '只读' : ''].filter(Boolean).join(' · '),
})))

function isCurrentBook(version, selectedOffering) {
  return pageActive && version === requestVersion && selectedOffering === offeringId.value
}
function createKey(prefix) {
  return `${prefix}-${randomUuid()}`
}
function normalizeLoadedConfig(categories) {
  return (categories || []).map(category => ({
    ...category,
    weight: category.weight === null || category.weight === undefined ? '' : formatWeight(category.weight),
    columns: (category.columns || []).map(column => ({
      ...column,
      weight: column.weight === null || column.weight === undefined ? null : formatWeight(column.weight),
    })),
  }))
}
function canonicalConfig(categories) {
  // 输入框可能把 "20" 变成 20；按数值和有效字段比较，避免仅类型变化就误报未保存。
  return (categories || []).map(category => ({
    key: category.key,
    title: category.title,
    weight: Number(category.weight || 0),
    weight_mode: category.weight_mode || 'equal',
    columns: (category.columns || []).map(column => ({
      key: column.key,
      title: column.title,
      weight: column.weight === '' || column.weight === null || column.weight === undefined ? null : Number(column.weight),
      source_kind: column.source_kind || 'manual',
      source_id: column.source_id === null || column.source_id === undefined || column.source_id === '' ? null : Number(column.source_id),
      selection: column.selection || 'highest',
    })),
  }))
}
function sourceOptionLabel(source) {
  return sourceLabel(source, duplicateSourceTitles.value)
}
function sourceOptions(kind) {
  return (data.value?.sources || []).filter(source => source.kind === kind)
}
function isCustomMode(category) {
  return category.weight_mode === 'custom'
}
function categoryHasColumnPending(category) {
  return category.weight_mode === 'custom'
    && (category.columns || []).some(column => column.weight === '' || column.weight === null || column.weight === undefined)
}
function columnWeight(category) {
  return formatWeight((category.columns || []).reduce((sum, column) => sum + Number(column.weight || 0), 0))
}
function columnCountWeight(category) {
  const count = (category.columns || []).length || 1
  return formatWeight(100 / count)
}
function cellTooltip(cell) {
  return [cell?.message, cell?.source?.reason, cell?.source?.missing_confirmation_reason]
    .filter(Boolean).join('；')
}
function categoryDisplay(student, category) {
  return gradeChoiceDisplay(student, { key: `category:${category.key}`, category, columns: category.columns || [], title: category.title })
}
function overallPending(student) {
  if (sheetSnapshot.value) return student.final_score === null || student.final_score === undefined
  return Boolean(rowMeta.value[student.student_id]?.pending) || student.final_score === null || student.final_score === undefined
}
function overallText(student) {
  if (!sheetSnapshot.value && rowMeta.value[student.student_id]?.pending) return `${rowMeta.value[student.student_id].pending} 项待处理`
  return student.final_score ?? '待完成'
}
function rowStatus(student) {
  if (sheetSnapshot.value) return sheetSnapshot.value.kind === 'archive' ? '已归档' : '已发布'
  const meta = rowMeta.value[student.student_id]
  return meta?.pending ? `待处理 · ${meta.pending} 项` : meta?.ready ? '已就绪' : '需处理'
}

function resetEntryState() {
  selectedStudent.value = null
  entryFocusKey.value = ''
  entryDirty.value = false
  adjustmentOpen.value = false
}
function returnToDraft() {
  snapshotRequestVersion++
  requestedSnapshotId = null
  viewing.value = null
  resetEntryState()
  error.value = ''
}
function syncOfferingQuery(value) {
  if (!route?.path || typeof router?.replace !== 'function') return Promise.resolve()
  if (String(route.query?.offering_id || '') === String(value || '')) return Promise.resolve()
  const query = { ...(route.query || {}) }
  if (value) query.offering_id = String(value)
  else delete query.offering_id
  return Promise.resolve(router.replace({ path: route.path, query })).catch(() => {})
}
function clearFilters() {
  search.value = ''
  issueFilter.value = ''
  statusFilter.value = ''
  columnFilter.value = ''
}
function switchView(next) {
  if (!['sheet', 'config', 'publish'].includes(next)) return
  if (next === 'config' && (readOnly.value || viewing.value)) return
  view.value = next
}
function goToConfig() {
  view.value = 'config'
  nextTick(() => document.querySelector('.gb-config')?.scrollIntoView?.({ block: 'start', behavior: 'smooth' }))
}
function goToPublish() {
  view.value = 'publish'
  nextTick(() => document.querySelector('.gb-publish')?.scrollIntoView?.({ block: 'start', behavior: 'smooth' }))
}

async function load({ includeDraft = false } = {}) {
  if (!pageActive) return false
  const current = ++requestVersion
  const selectedOffering = offeringId.value
  // A slow export for the previous book must not block actions in this book.
  exportRequestVersion++
  exportingSnapshot.value = ''
  returnToDraft()
  data.value = null; history.value = []; config.value = []
  busy.value = false; message.value = ''; loading.value = Boolean(selectedOffering); draftLoading.value = false
  if (!selectedOffering) { configOfferingId = null; view.value = 'sheet'; return true }
  let loadPreview = false
  try {
    const [result, snapshots] = await Promise.all([
      gradebookAPI.read(selectedOffering, { include_draft: includeDraft }),
      gradebookAPI.snapshots(selectedOffering),
    ])
    if (!isCurrentBook(current, selectedOffering)) return false
    data.value = result.data
    config.value = normalizeLoadedConfig(result.data.config)
    history.value = snapshots.data.items || []
    // 首次进入或切换班级时按修订决定展开；同一班级保存后保留用户的展开状态。
    if (configOfferingId !== String(selectedOffering)) {
      configOfferingId = String(selectedOffering)
      expandedCategories.value = {}
      clearFilters()
      view.value = result.data.revision === 0 && !readOnly.value ? 'config' : 'sheet'
    }
    loadPreview = !includeDraft && !isStudent.value && !readOnly.value
      && result.data.revision > 0 && !result.data.draft
    return true
  } catch (e) {
    if (isCurrentBook(current, selectedOffering)) error.value = errorMessage(e)
    return false
  } finally {
    if (isCurrentBook(current, selectedOffering)) {
      loading.value = false
      if (loadPreview) void loadDraft()
    }
  }
}
async function loadDraft() {
  if (!pageActive || isStudent.value || viewing.value || readOnly.value) return false
  if (!data.value || data.value.draft) return Boolean(data.value?.draft)
  if (draftLoading.value) return false
  const current = requestVersion
  const selectedOffering = offeringId.value
  const baseRevision = data.value.revision
  draftLoading.value = true
  error.value = ''
  try {
    const result = await gradebookAPI.read(selectedOffering, { include_draft: true })
    if (!isCurrentBook(current, selectedOffering)) return false
    // 栏目表单可以在后台汇总时编辑；不要用迟到响应覆盖用户尚未保存的输入。
    if (busy.value) return false
    if (data.value?.revision !== baseRevision || result.data.revision !== baseRevision) {
      error.value = '成绩册已发生变化，请刷新成绩状态并重新核对栏目。'
      return false
    }
    data.value = result.data
    return true
  } catch (e) {
    if (isCurrentBook(current, selectedOffering)) error.value = errorMessage(e)
    return false
  } finally {
    if (isCurrentBook(current, selectedOffering)) draftLoading.value = false
  }
}
function clearEntryDrafts() {
  entryDrafts.clear()
  entryDirty.value = false
}
function refresh() {
  if (configDirty.value || hasAnyEntryDrafts.value) { refreshConfirm.value = true; return }
  clearEntryDrafts()
  return load({ includeDraft: Boolean(data.value?.draft) })
}
function confirmRefresh() {
  refreshConfirm.value = false
  clearEntryDrafts()
  return load({ includeDraft: Boolean(data.value?.draft) })
}
function requestOfferingChange(value) {
  const next = String(value || '')
  if (next === offeringId.value) return
  if (configDirty.value || hasAnyEntryDrafts.value) {
    pendingOffering.value = next
    switchConfirm.value = true
    return
  }
  void applyOffering(next)
}
function applyOffering(value) {
  // 只在切班已确认时清空；取消切换、同班刷新或重试应保留输入。
  publishReason.value = ''
  archiveReason.value = ''
  restoreReason.value = ''
  impactDialog.value = null
  publishDialogOpen.value = false
  diffOpen.value = false
  offeringId.value = String(value || '')
  view.value = 'sheet'
  syncOfferingQuery(offeringId.value)
  return load()
}
function confirmSwitchOffering() {
  const next = pendingOffering.value
  switchConfirm.value = false
  pendingOffering.value = ''
  config.value = normalizeLoadedConfig(data.value?.config)
  clearEntryDrafts()
  void applyOffering(next)
}
function cancelSwitchOffering() {
  switchConfirm.value = false
  pendingOffering.value = ''
  if (route?.path && String(route.query?.offering_id || '') !== String(offeringId.value)) {
    restoringOfferingQuery = true
    syncOfferingQuery(offeringId.value).finally(() => { restoringOfferingQuery = false })
  }
}

async function loadOfferings() {
  error.value = ''
  offeringsLoading.value = true
  try {
    const result = await gradebookAPI.offerings()
    if (!pageActive) return
    offerings.value = (result.data.items || []).filter(item => props.courseId == null || String(item.course_id) === String(props.courseId))
    const requested = route.params?.offeringId || route.query?.offering_id
    const selected = offerings.value.find(item => String(item.id) === String(requested))
    if (requested && !selected) {
      error.value = '该授课班级不属于当前课程或无权访问，请选择当前课程的班级。'
      return
    }
    const fallback = pickDefaultOffering(offerings.value)
    offeringId.value = String(selected?.id || fallback?.id || '')
    syncOfferingQuery(offeringId.value)
    await load()
  } catch (e) { if (pageActive) error.value = errorMessage(e) }
  finally { if (pageActive) offeringsLoading.value = false }
}
onMounted(() => {
  window.addEventListener('beforeunload', onBeforeUnload)
  void loadOfferings()
})
onBeforeUnmount(() => {
  pageActive = false
  requestVersion++
  snapshotRequestVersion++
  window.removeEventListener('beforeunload', onBeforeUnload)
  unregisterDraft()
})
function onBeforeUnload(event) {
  if (!configDirty.value && !hasAnyEntryDrafts.value) return
  event.preventDefault()
  event.returnValue = ''
}
function guardNavigation(next) {
  if (restoringOfferingQuery || leaveApprovedByShell || isNavigationApproved() || (!configDirty.value && !hasAnyEntryDrafts.value)) { next(); return }
  pendingLeaveNext = next
  leaveDialogOpen.value = true
}
onBeforeRouteLeave((to, from, next) => guardNavigation(next))
// 同一路由内切换 query（例如课程页从「成绩管理」切回「课程内容」）会卸载本视图而不触发 leave，
// 因此同时拦截路由更新，避免未保存的计分设置/分项草稿被静默丢弃。
onBeforeRouteUpdate((to, from, next) => guardNavigation(next))
function cancelLeave() {
  leaveDialogOpen.value = false
  const next = pendingLeaveNext
  pendingLeaveNext = null
  next?.(false)
}
function discardAndLeavePage() {
  leaveDialogOpen.value = false
  const next = pendingLeaveNext
  pendingLeaveNext = null
  config.value = normalizeLoadedConfig(data.value?.config)
  clearEntryDrafts()
  leaveApprovedByShell = true
  next?.()
  setTimeout(() => { leaveApprovedByShell = false }, 300)
}
watch(() => route.query?.offering_id, value => {
  const requested = String(value || '')
  if (!requested || requested === offeringId.value) return
  const selected = offerings.value.find(item => String(item.id) === requested)
  if (!selected) return
  if (configDirty.value || hasAnyEntryDrafts.value) { pendingOffering.value = requested; switchConfirm.value = true; return }
  void applyOffering(requested)
})
watch(issueFilter, value => { if (value) statusFilter.value = '' })
watch(statusFilter, value => { if (value) issueFilter.value = '' })
watch(blockingGroups, groups => {
  if (issueFilter.value && !groups.some(group => group.code === issueFilter.value && STUDENT_BLOCKER_CODES.includes(group.code))) issueFilter.value = ''
})
watch(teacherKey, () => {
  entryDrafts.clear()
  if (selectedStudent.value) closeEntry()
})
watch(selectedStudent, () => { adjustError.value = '' })

async function mutate(action, success, allowReadOnly = false, { refreshDraft = false, closeEntry = false } = {}) {
  if (busy.value || (readOnly.value && !allowReadOnly)) return false
  const selectedOffering = offeringId.value
  const keepDraft = Boolean(data.value?.draft) || refreshDraft
  let current = requestVersion
  const isCurrent = () => isCurrentBook(current, selectedOffering)
  busy.value = true; error.value = ''; message.value = ''
  try {
    await action()
    if (!isCurrent()) return false
    if (closeEntry) resetEntryState()
    current = requestVersion + 1 // load below owns the next book request.
    const refreshed = await load({ includeDraft: keepDraft })
    if (!refreshed || !isCurrent()) return false
    message.value = success
    return true
  } catch (e) { if (isCurrent()) error.value = errorMessage(e); return false }
  finally { if (isCurrent()) busy.value = false }
}

function afterConfigSaved() {
  clearEntryDrafts()
  clearFilters()
  view.value = 'sheet'
  expandedCategories.value = {}
}
function commitConfigDirect(payload) {
  return mutate(() => gradebookAPI.configure(offeringId.value, payload),
    '栏目与比例已保存。成绩仍需审核后发布。', false, { refreshDraft: true }).then(saved => {
    if (saved) afterConfigSaved()
    return saved
  })
}
function commitRestoreDirect(payload) {
  return mutate(() => gradebookAPI.restoreDefault(offeringId.value, payload),
    '已按课程默认模板重建本班栏目与比例，请重新核对分项。', false, { refreshDraft: true }).then(saved => {
    if (saved) { clearEntryDrafts(); restoreReason.value = ''; clearFilters() }
    return saved
  })
}
function addCategory() {
  const key = createKey('category')
  config.value.push({ key, title: '新栏目', weight: '0', weight_mode: 'equal', columns: [{ key: createKey('column'), title: '新分项', weight: null, source_kind: 'manual', source_id: null, selection: 'highest' }] })
  expandedCategories.value[key] = true
}
function addColumn(category) {
  category.columns.push({ key: createKey('column'), title: '新分项', weight: null, source_kind: 'manual', source_id: null, selection: 'highest' })
  expandedCategories.value = { ...expandedCategories.value, [category.key]: true }
}
function removeCategory(index) {
  if (config.value.length === 1) return
  config.value.splice(index, 1)
}
function removeColumn(category, index) {
  if (category.columns.length === 1) return
  category.columns.splice(index, 1)
}
function revealInvalidColumn(event) {
  const details = event.target.closest('.column-details')
  if (!details || details.open) return
  // 原生表单校验发生在 Vue 下一次渲染之前，要同步展开才能聚焦无效输入。
  details.open = true
  expandedCategories.value[details.dataset.categoryKey] = true
}
function changeMode(category, mode) {
  category.weight_mode = mode
  // 等权栏目由分项数量决定比例：清掉旧的显式比例，避免切换后仍按旧比例计算。
  if (mode !== 'custom') for (const column of category.columns) column.weight = null
}
function discardConfig() {
  config.value = normalizeLoadedConfig(data.value?.config)
  expandedCategories.value = {}
  message.value = '已放弃未保存的计分设置修改。'
  error.value = ''
}

function configDestructiveSpecs(categories) {
  const nextMap = new Map()
  for (const category of categories || []) {
    for (const column of category.columns || []) nextMap.set(column.key, { ...column, categoryTitle: category.title })
  }
  const specs = []
  for (const category of savedConfig.value || []) {
    for (const column of category.columns || []) {
      const next = nextMap.get(column.key)
      const changedSource = !next
        || String(next.source_kind || 'manual') !== String(column.source_kind || 'manual')
        || String(next.source_id ?? '') !== String(column.source_id ?? '')
      if (changedSource) specs.push({ key: column.key, title: column.title, categoryTitle: category.title, action: next ? 'reassign' : 'delete', column })
    }
  }
  return specs
}
function restoreSpecs() {
  const specs = []
  for (const category of savedConfig.value || []) {
    for (const column of category.columns || []) specs.push({ key: column.key, title: column.title, categoryTitle: category.title, action: 'delete', column })
  }
  return specs
}
/** 未发布的人工录入/覆盖：草稿中尚未发布的教师决定（不把自动取分算作人工录入）。 */
function unpublishedEntryState(cell, column) {
  if (!cell) return ''
  let state = cell.entry_state ?? null
  // 旧读模型没有 entry_state：只有确实来自教师录入/覆盖（source.kind=manual）的记录才算未发布录入；
  // 未填写的人工分项（state=pending 且 source 为空）不是已保存记录，不能计入受影响草稿。
  if (!state && column?.source_kind === 'manual' && cell.source?.kind === 'manual'
    && ['scored', 'missing', 'exempt'].includes(cell.state)) state = cell.state
  if (!state || state === 'auto') return ''
  if (!['scored', 'missing', 'exempt', 'pending'].includes(state)) return ''
  if (state === 'scored' && column?.source_kind !== 'manual') {
    const hasEntry = (cell.entry_score !== null && cell.entry_score !== undefined) || (cell.source?.kind === 'manual' && cell.source?.entry_id)
    if (!hasEntry) return ''
  }
  return state
}
function localHistoryBoundary() {
  const snapshot = data.value?.snapshot || null
  const archive = (history.value || []).find(item => item.kind === 'archive')
  return {
    draft_revision: data.value?.revision ?? 0,
    published_snapshot_id: snapshot?.id || null,
    published_revision: snapshot?.revision ?? null,
    published_at: snapshot?.created_at || null,
    latest_snapshot_kind: archive ? 'archive' : (snapshot ? 'published' : null),
    latest_snapshot_revision: archive?.revision ?? snapshot?.revision ?? null,
    history_count: history.value?.length || 0,
    preserved: true,
    frozen: true,
  }
}
function buildLocalImpact(specs) {
  const affectedEntries = []
  const counts = new Map()
  for (const row of draftRows.value || []) {
    for (const spec of specs) {
      const cell = row.cells?.[spec.key]
      if (!cell) continue
      const state = unpublishedEntryState(cell, spec.column)
      if (!state) continue
      counts.set(spec.key, (counts.get(spec.key) || 0) + 1)
      affectedEntries.push({
        studentId: row.student_id, studentNo: row.student_no || '', studentName: row.student_name || '',
        columnTitle: spec.title, categoryTitle: spec.categoryTitle || '', state,
        score: cell.entry_score ?? cell.score ?? '', reason: cell.entry_reason ?? cell.source?.reason ?? '',
        action: spec.action === 'reassign' ? 'reset' : 'delete', unpublished: true,
      })
    }
  }
  return {
    destructive: true,
    affectedColumns: specs.map(spec => ({
      key: spec.key, title: spec.title, categoryTitle: spec.categoryTitle || '',
      sourceKind: spec.column?.source_kind || 'manual', sourceId: spec.column?.source_id ?? null,
      action: spec.action, entryCount: counts.get(spec.key) || 0,
    })),
    affectedEntries,
    affectedEntriesTotal: affectedEntries.length,
    affectedStudentCount: new Set(affectedEntries.map(item => item.studentId)).size,
    historyBoundary: localHistoryBoundary(),
  }
}
function mergeServerImpact(server, fallback) {
  if (!server) return fallback
  const hasServerDetail = server.affectedColumns.length || server.affectedEntries.length || server.affectedEntriesTotal || server.historyBoundary
  if (!hasServerDetail) return fallback
  const fallbackByKey = new Map((fallback.affectedColumns || []).map(item => [item.key, item]))
  return {
    destructive: server.destructive !== false,
    affectedColumns: server.affectedColumns.length
      ? server.affectedColumns.map(item => ({
        ...item,
        // 服务端预检只返回 category_key；用同一份草稿的前端影响映射补齐栏目中文名。
        categoryTitle: item.categoryTitle || fallbackByKey.get(item.key)?.categoryTitle || item.categoryKey || '',
      }))
      : fallback.affectedColumns,
    affectedEntries: server.affectedEntries.length ? server.affectedEntries : fallback.affectedEntries,
    affectedEntriesTotal: server.affectedEntries.length || server.affectedEntriesTotal ? server.affectedEntriesTotal : fallback.affectedEntriesTotal,
    affectedStudentCount: server.affectedStudentCount || fallback.affectedStudentCount,
    historyBoundary: server.historyBoundary || fallback.historyBoundary,
  }
}

async function startImpactFlow(kind, payload) {
  if (busy.value) return false
  const localImpact = kind === 'restore' ? buildLocalImpact(restoreSpecs()) : buildLocalImpact(configDestructiveSpecs(payload.categories))
  const selectedOffering = offeringId.value
  const bookRequest = requestVersion
  const isCurrent = () => isCurrentBook(bookRequest, selectedOffering)
  busy.value = true
  error.value = ''
  let preflight
  try {
    preflight = await requestGradebookPreflight(kind, selectedOffering, payload)
  } catch (e) {
    if (isCurrent()) error.value = errorMessage(e)
    busy.value = false
    return false
  }
  if (!isCurrent()) { busy.value = false; return false }
  busy.value = false
  if (preflight && !preflight.requiresConfirmation) {
    // 服务端认为本次修改不涉及清理；直接保存，不额外增加确认层。
    return kind === 'restore' ? commitRestoreDirect(payload) : commitConfigDirect(payload)
  }
  const base = {
    kind,
    payload,
    title: kind === 'restore' ? '恢复为课程默认？' : '保存计分设置并清理受影响草稿？',
    confirmText: kind === 'restore' ? '确认恢复' : '确认保存',
    busy: false,
    error: '',
  }
  if (preflight && preflight.confirmation) {
    impactDialog.value = {
      ...base,
      stage: 'server',
      confirmation: preflight.confirmation,
      expiresAt: preflight.expiresAt || '',
      impact: mergeServerImpact(preflight, localImpact),
    }
  } else {
    impactDialog.value = {
      ...base,
      stage: 'local',
      confirmation: '',
      expiresAt: '',
      impact: localImpact,
    }
  }
  return false
}

async function confirmImpact() {
  const dialog = impactDialog.value
  if (!dialog || busy.value) return false
  const kind = dialog.kind
  const payload = dialog.payload
  const confirmation = dialog.confirmation || ''
  const selectedOffering = offeringId.value
  let current = requestVersion
  const isCurrent = () => isCurrentBook(current, selectedOffering)
  busy.value = true
  dialog.busy = true
  dialog.error = ''
  try {
    const body = confirmation ? { ...payload, confirmation } : payload
    if (kind === 'config') await gradebookAPI.configure(selectedOffering, body)
    else await gradebookAPI.restoreDefault(selectedOffering, body)
    if (!isCurrent()) { impactDialog.value = null; return false }
    current = requestVersion + 1
    const refreshed = await load({ includeDraft: true })
    if (!isCurrent() || !refreshed) { impactDialog.value = null; return false }
    if (kind === 'config') {
      message.value = '栏目与比例已保存。成绩仍需审核后发布。'
      afterConfigSaved()
    } else {
      message.value = '已按课程默认模板重建本班栏目与比例，请重新核对分项。'
      clearEntryDrafts()
      restoreReason.value = ''
      clearFilters()
      expandedCategories.value = {}
    }
    impactDialog.value = null
    return true
  } catch (e) {
    const server = preflightFromError(e)
    if (server && server.confirmation && impactDialog.value === dialog) {
      const wasServer = dialog.stage === 'server'
      dialog.stage = 'server'
      dialog.confirmation = server.confirmation
      dialog.expiresAt = server.expiresAt || ''
      dialog.impact = mergeServerImpact(server, dialog.impact)
      dialog.error = wasServer
        ? '预检令牌可能已过期或本次修改与预检时不一致，服务端尚未保存。已更新服务端预检结果，请重新核对后确认。'
        : '服务端要求再次确认清理范围，已获取服务端预检结果，请重新核对后确认。'
      dialog.busy = false
      return false
    }
    if (isCurrent()) error.value = errorMessage(e)
    impactDialog.value = null
    return false
  } finally {
    if (impactDialog.value === dialog) dialog.busy = false
    busy.value = false
  }
}
function cancelImpact() {
  if (busy.value || impactDialog.value?.busy) return
  impactDialog.value = null
}

function saveConfig() {
  if (configIssues.value.length) {
    error.value = `计分设置还有 ${configIssues.value.length} 项需要修正：${configIssues.value[0]}`
    nextTick(() => document.querySelector('.gb-config .gb-callout--warning')?.scrollIntoView?.({ block: 'center', behavior: 'smooth' }))
    return Promise.resolve(false)
  }
  if (busy.value) return Promise.resolve(false)
  // 输入框清空得到 ''，与「未分配」null 同义；统一按 null 提交，避免 422。
  const categories = config.value.map(category => ({
    ...category,
    columns: category.columns.map(column => (column.weight === '' ? { ...column, weight: null } : column)),
  }))
  const payload = { expected_revision: data.value.revision, categories }
  if (configDestructiveSpecs(categories).length) return startImpactFlow('config', payload)
  return commitConfigDirect(payload)
}
function beginRestore() {
  if (busy.value || !restoreReason.value.trim()) return Promise.resolve(false)
  return startImpactFlow('restore', { expected_revision: data.value.revision, reason: restoreReason.value })
}

function firstIssueColumn(student) {
  return columns.value.find(column => ['manual', 'pending', 'missing_pending', 'source_pending', 'empty']
    .includes(cellIssue(student.cells?.[column.key], column)))?.key || ''
}
const entryDraftKey = computed(() => selectedStudent.value
  ? gradebookDraftKey(teacherKey.value, offeringId.value, selectedStudent.value.student_id)
  : '')
const selectedDraft = computed(() => (entryDraftKey.value ? entryDrafts.get(entryDraftKey.value) || null : null))
const drawerRoster = computed(() => rows.value.map(student => ({ student_id: student.student_id, student_no: student.student_no, student_name: student.student_name })))
const drawerContextLabel = computed(() => [chosenOffering.value ? offeringLabel(chosenOffering.value) : '', courseTitle.value].filter(Boolean).join(' · '))
const drawerOfficialRevision = computed(() => data.value?.snapshot?.revision ?? null)
function openEntry(student, columnKey = '') {
  if (!canEditSheet.value) return
  if (configDirty.value) {
    view.value = 'config'
    error.value = '计分设置尚未保存，请先保存或放弃修改后再录入分项成绩。'
    return
  }
  error.value = ''
  if (!selectedStudent.value) {
    entryReturnFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
  }
  entryFocusKey.value = columnKey || firstIssueColumn(student)
  selectedStudent.value = student
  entryDirty.value = entryDrafts.has(gradebookDraftKey(teacherKey.value, offeringId.value, student.student_id))
}
function closeEntry() {
  const key = entryDraftKey.value
  const returnFocus = entryReturnFocus
  entryReturnFocus = null
  if (key) entryDrafts.delete(key)
  selectedStudent.value = null
  entryFocusKey.value = ''
  entryDirty.value = false
  if (returnFocus) nextTick(() => { if (returnFocus.isConnected) returnFocus.focus() })
}
function onEntryDraftChange(payload) {
  if (!payload?.key) return
  if (payload.dirty) entryDrafts.set(payload.key, payload.draft)
  else entryDrafts.delete(payload.key)
  if (payload.key === entryDraftKey.value) entryDirty.value = Boolean(payload.dirty)
}
function switchEntryStudent(studentId) {
  if (!canEditSheet.value) return
  const target = rows.value.find(student => String(student.student_id) === String(studentId))
  if (!target) return
  error.value = ''
  entryFocusKey.value = firstIssueColumn(target)
  selectedStudent.value = target
  entryDirty.value = entryDrafts.has(gradebookDraftKey(teacherKey.value, offeringId.value, target.student_id))
}
function saveEntries(entries, next = false) {
  const student = selectedStudent.value
  if (!student || !entries.length) return Promise.resolve(false)
  const name = student.student_name
  const savedKey = entryDraftKey.value
  return mutate(() => gradebookAPI.entries(offeringId.value, { expected_revision: data.value.revision, entries }),
    `${name}：已保存 ${entries.length} 项分项草稿；官方成绩版本保持不变。`, false, { closeEntry: true }).then(saved => {
    if (!saved) return saved
    if (savedKey) entryDrafts.delete(savedKey)
    entryDirty.value = false
    if (!next) return saved
    const list = rows.value
    const index = list.findIndex(item => item.student_id === student.student_id)
    const ordered = [...list.slice(index + 1), ...list.slice(0, Math.max(0, index))]
    const target = ordered.find(item => rowMeta.value[item.student_id]?.pending)
    if (target && canEditSheet.value) openEntry(target)
    return saved
  })
}

function openAdjustment(student = null) {
  if (!canEditSheet.value) return
  if (configDirty.value) {
    view.value = 'config'
    error.value = '计分设置尚未保存，请先保存或放弃修改后再调整总成绩。'
    return
  }
  error.value = ''
  adjustError.value = ''
  adjustmentStudent.value = student ? String(student.student_id) : ''
  const prefill = student?.adjustment?.score ?? student?.final_score
  adjustmentScore.value = prefill !== null && prefill !== undefined && Number.isFinite(Number(prefill)) ? prefill : ''
  adjustmentReason.value = ''
  adjustmentOpen.value = true
}
function changeAdjustmentStudent(id) {
  if (id === adjustmentStudent.value) return
  // 切换对象时按新学生重新预填，不沿用上一人的分数或调分依据。
  openAdjustment(rows.value.find(student => String(student.student_id) === id))
}
function closeAdjustment() {
  if (busy.value) return
  adjustmentOpen.value = false
  adjustError.value = ''
}
async function adjust(clear = false) {
  if (busy.value) return false
  if (!adjustmentStudent.value) { adjustError.value = '请选择需要调分的学生。'; return false }
  if (!adjustmentReason.value.trim()) { adjustError.value = '请填写调分原因。'; return false }
  if (!clear) {
    const score = Number(adjustmentScore.value)
    if (adjustmentScore.value === '' || !Number.isFinite(score) || score < 0 || score > 100) {
      adjustError.value = '请输入 0 至 100 的最终百分制分数。'
      return false
    }
  }
  const student = rows.value.find(item => String(item.student_id) === String(adjustmentStudent.value))
  const saved = await mutate(() => gradebookAPI.adjustment(offeringId.value, {
    expected_revision: data.value.revision,
    student_id: Number(adjustmentStudent.value),
    score: clear ? null : Number(adjustmentScore.value),
    reason: adjustmentReason.value,
  }), clear ? `已撤销${student?.student_name || '该学生'}的总成绩调分。` : `${student?.student_name || '该学生'}：总成绩调分已保存到草稿，发布后学生可见。`)
  if (saved) closeAdjustment()
  else if (error.value) adjustError.value = error.value
  return saved
}

async function publish(archive = false) {
  if (archive ? !canArchive.value : !canPublish.value) return false
  const selectedOffering = offeringId.value
  const reason = archive ? archiveReason : publishReason
  const submittedReason = reason.value
  const saved = await mutate(() => gradebookAPI[archive ? 'archive' : 'publish'](offeringId.value,
    { expected_revision: data.value.revision, expected_preview_hash: archive ? undefined : data.value.draft?.preview_hash,
      reason: reason.value }), archive ? '当前官方成绩已生成独立归档。' : '成绩已发布，学生现在可查看本人版本。', archive)
  if (saved && pageActive && offeringId.value === selectedOffering) {
    if (!archive) clearEntryDrafts()
    if (reason.value === submittedReason) reason.value = ''
  }
  return saved
}
function openPublishPreview() {
  if (busy.value || !canPublish.value) return
  publishDialogOpen.value = true
}
function closePublishDialog() {
  if (busy.value) return
  publishDialogOpen.value = false
}
async function confirmPublish() {
  if (busy.value || !canPublish.value) return
  const selectedOffering = offeringId.value
  const saved = await publish(false)
  if (offeringId.value === selectedOffering) publishDialogOpen.value = false
  return saved
}
async function viewSnapshot(id) {
  const selectedOffering = offeringId.value
  const bookRequest = requestVersion
  const request = ++snapshotRequestVersion
  requestedSnapshotId = id
  const isCurrent = () => isCurrentBook(bookRequest, selectedOffering)
    && request === snapshotRequestVersion && requestedSnapshotId === id
  error.value = ''
  try {
    const result = await gradebookAPI.snapshot(id)
    if (!isCurrent()) return
    viewing.value = result.data; selectedStudent.value = null; adjustmentOpen.value = false; entryDirty.value = false
    clearFilters()
    view.value = 'sheet'
  } catch (e) { if (isCurrent()) error.value = errorMessage(e) }
}
async function exportGrades(format) {
  const snapshot = currentSnapshot.value
  if (!snapshot || !offeringId.value || loading.value || exportingSnapshot.value) return
  const { id, revision } = snapshot
  const selectedOffering = offeringId.value
  const bookRequest = requestVersion
  const snapshotRequest = snapshotRequestVersion
  const operation = ++exportRequestVersion
  const isCurrent = () => operation === exportRequestVersion && isCurrentBook(bookRequest, selectedOffering)
    && snapshotRequest === snapshotRequestVersion && currentSnapshot.value?.id === id
  error.value = ''
  exportingSnapshot.value = id
  try {
    const result = await gradebookAPI.export(id, format)
    if (isCurrent()) downloadBlob(result.data, `课程成绩-版本${revision}.${format}`)
  } catch (e) { if (isCurrent()) error.value = errorMessage(e) }
  finally { if (operation === exportRequestVersion) exportingSnapshot.value = '' }
}
function onExportMenuSelect(item) {
  if (item?.key) void exportGrades(item.key)
}
async function exportVersion(snapshot, format = 'xlsx') {
  if (!snapshot || exportingSnapshot.value) return
  const bookRequest = requestVersion
  const selectedOffering = offeringId.value
  const operation = ++exportRequestVersion
  const isCurrent = () => operation === exportRequestVersion && isCurrentBook(bookRequest, selectedOffering)
  exportingSnapshot.value = snapshot.id
  error.value = ''
  try {
    const result = await gradebookAPI.export(snapshot.id, format)
    if (isCurrent()) {
      downloadBlob(result.data, `课程成绩-版本${snapshot.revision}.${format}`)
    }
  } catch (e) {
    if (isCurrent()) error.value = errorMessage(e)
  } finally {
    if (operation === exportRequestVersion) exportingSnapshot.value = ''
  }
}

function startWork() {
  const target = draftRows.value.find(student => rowMeta.value[student.student_id]?.pending)
  if (target && canEditSheet.value) { openEntry(target); return }
  goToPublish()
}
function goToPending() {
  view.value = 'sheet'
  startWork()
}
async function jumpToBlocker(group) {
  if (viewing.value) returnToDraft()
  if (STUDENT_BLOCKER_CODES.includes(group.code)) {
    view.value = 'sheet'
    clearFilters()
    issueFilter.value = group.code
    await nextTick()
    document.querySelector('.gb-sheet')?.scrollIntoView?.({ block: 'start', behavior: 'smooth' })
    return
  }
  view.value = 'config'
  await nextTick()
  document.querySelector('.gb-config')?.scrollIntoView?.({ block: 'start', behavior: 'smooth' })
}
async function locateBlocker(item) {
  const blocker = item.raw || {}
  if (viewing.value) returnToDraft()
  if (blocker.student_id != null) {
    const student = rowByStudent.value.get(String(blocker.student_id))
    if (student) {
      if (item.columnKey && canEditSheet.value) { view.value = 'sheet'; openEntry(student, item.columnKey); return }
      view.value = 'sheet'
      clearFilters()
      search.value = student.student_no || student.student_name || ''
      await nextTick()
      document.querySelector('.gb-sheet')?.scrollIntoView?.({ block: 'start', behavior: 'smooth' })
      return
    }
  }
  view.value = 'config'
  const categoryKey = item.categoryKey || (data.value?.config || []).find(category => (category.columns || []).some(column => column.key === item.columnKey))?.key
  if (categoryKey) expandedCategories.value = { ...expandedCategories.value, [categoryKey]: true }
  await nextTick()
  document.querySelector('.gb-config')?.scrollIntoView?.({ block: 'start', behavior: 'smooth' })
}
</script>

<template>
  <div class="gradebook-page ta-page gb-page">
    <header class="ta-page-head gb-page-head">
      <div class="gb-page-heading">
        <h1 class="ta-page-title">{{ pageTitle }}</h1>
        <p v-if="pageSubParts.length" class="ta-page-sub gb-page-sub">
          <template v-for="(part, index) in pageSubParts" :key="part">
            <span v-if="index" class="ta-sep" aria-hidden="true">/</span>
            <span>{{ part }}</span>
          </template>
        </p>
      </div>
      <div v-if="offerings.length" class="ta-page-actions gb-head-actions">
        <template v-if="!isStudent">
          <div class="offering-picker gb-offering-picker">
            <TeacherSelect clearable :model-value="offeringId" :options="offeringOptions" aria-label="选择成绩所属授课班级" placeholder="切换班级" :disabled="loading" @update:model-value="requestOfferingChange" />
          </div>
          <span v-if="chosenOffering?.status === 'archived'" class="ta-badge">已归档班级</span>
        </template>
        <TeacherActionMenu v-if="currentSnapshot" :items="exportItems" :trigger-text="`导出官方 v${currentSnapshot.revision}`" trigger-class="ta-btn ta-btn-primary gb-export-btn" icon="download" :label="`导出官方 v${currentSnapshot.revision}`" :disabled="Boolean(exportingSnapshot) || loading" @select="onExportMenuSelect" />
        <button v-else-if="!isStudent" type="button" class="ta-btn ta-btn-primary gb-export-btn" disabled :title="exportDisabledReason">导出官方成绩</button>
      </div>
    </header>

    <div v-if="error" role="alert" class="gb-banner gb-banner--error ta-alert is-danger">
      <AppIcon name="warning" :size="16" />
      <span>{{ error }}</span>
      <button v-if="!data && offeringId && !loading" type="button" class="ta-link gb-retry-load" @click="refresh">刷新成绩状态</button>
    </div>
    <div v-if="message" role="status" class="gb-banner gb-banner--success ta-alert">
      <AppIcon name="check" :size="16" />
      <span>{{ message }}</span>
    </div>

    <section v-if="loading || offeringsLoading" class="ta-panel gb-state" role="status">
      <span class="gb-spinner" aria-hidden="true"><AppIcon name="refresh" :size="18" /></span>
      <div>
        <strong>正在加载成绩簿…</strong>
        <p class="gb-hint">正在同步班级名单、栏目草稿与官方版本。</p>
      </div>
    </section>
    <section v-else-if="error && !offerings.length" class="ta-panel gb-state">
      <button class="ta-btn" type="button" @click="loadOfferings">重新加载授课班级</button>
    </section>
    <section v-else-if="!offerings.length" class="ta-panel gb-state">
      <AppIcon name="info" :size="18" />
      <div>
        <strong>当前课程暂无可访问的授课班级。</strong>
        <p class="gb-hint">{{ isAdmin ? '请先在授课安排中为该课程创建教学班。' : '请联系管理员确认你的授课安排或班级归属。' }}</p>
      </div>
    </section>
    <section v-else-if="!offeringId" class="ta-panel gb-state">
      <AppIcon name="info" :size="18" />
      <div>
        <strong>请选择授课班级</strong>
        <p class="gb-hint">选择班级后加载该班名单与成绩草稿。</p>
      </div>
    </section>

    <template v-else-if="data">
      <div v-if="readOnly && !isStudent" class="gb-banner gb-banner--neutral ta-alert">
        <AppIcon name="lock" :size="16" />
        <span>该授课班级或学期已归档，成绩只读。</span>
      </div>
      <div v-if="isStudent && !currentSnapshot" class="gb-banner gb-banner--info ta-alert is-info">
        <AppIcon name="info" :size="16" />
        <span>教师尚未发布本班成绩。发布后将在这里显示你的分项与总成绩。</span>
      </div>

      <!-- 版本栏：草稿与官方并列，草稿变化不修改旧官方 -->
      <section v-if="!isStudent" class="gb-versionbar" aria-label="成绩版本状态">
        <div class="gb-versionbar-main">
          <div class="gb-version-pills">
            <span class="gb-version-pill is-draft" data-version="draft">草稿 r{{ data.revision }} · {{ isAdmin ? '仅教师与管理员可见' : '教师可见' }}</span>
            <span class="gb-version-pill is-official" :class="{ 'is-empty': !data.snapshot }" data-version="official">{{ data.snapshot ? `官方 v${data.snapshot.revision} · 学生可见` : '官方 尚未发布 · 学生不可见' }}</span>
            <span v-if="viewing" class="ta-badge is-info">正在查看历史 v{{ viewing.revision }} · 只读</span>
          </div>
          <p class="gb-version-note">
            <template v-if="viewing">正在查看历史版本 v{{ viewing.revision }}（只读）。当前草稿 r{{ data.revision }}，官方最新 v{{ data.snapshot?.revision ?? '—' }}；草稿变化不会修改任何历史快照。</template>
            <template v-else-if="data.snapshot">当前编辑草稿 r{{ data.revision }}，学生看到的仍是官方 v{{ data.snapshot.revision }}。草稿变化不会修改旧官方版本。</template>
            <template v-else>当前编辑草稿 r{{ data.revision }}，尚未发布官方版本；学生暂时看不到成绩。草稿变化不会修改旧官方版本，发布后才能导出官方快照。</template>
          </p>
        </div>
        <div class="gb-versionbar-actions">
          <button v-if="viewing" type="button" class="ta-btn ta-btn-sm" @click="returnToDraft"><AppIcon name="back" :size="14" /><span>{{ isStudent ? '返回最新版本' : '返回当前草稿' }}</span></button>
          <button v-else-if="data.draft && data.snapshot" type="button" class="ta-link gb-diff-link" @click="diffOpen = true">查看版本差异</button>
          <button v-else-if="data.draft && !data.snapshot && !readOnly" type="button" class="ta-link" @click="goToPublish">前往发布</button>
        </div>
      </section>

      <div v-if="!isStudent" class="gb-viewbar">
        <div class="ta-tabs gb-tabs" role="tablist" aria-label="成绩管理视图">
          <button id="gb-tab-sheet" type="button" role="tab" aria-controls="gb-tabpanel-sheet" class="ta-tab gb-tab"
                  :aria-selected="view === 'sheet'" :class="{ 'is-active': view === 'sheet' }" @click="switchView('sheet')">
            成绩明细
            <span v-if="blockerSummary.total" class="gb-tab-count">{{ blockerSummary.total }}</span>
          </button>
          <button v-if="!readOnly && !viewing" id="gb-tab-config" type="button" role="tab" aria-controls="gb-tabpanel-config" class="ta-tab gb-tab"
                  :aria-selected="view === 'config'" :class="{ 'is-active': view === 'config' }" @click="switchView('config')">
            计分设置
            <span v-if="configDirty" class="gb-tab-dot" aria-label="有未保存修改"></span>
          </button>
          <button id="gb-tab-publish" type="button" role="tab" aria-controls="gb-tabpanel-publish" class="ta-tab gb-tab"
                  :aria-selected="view === 'publish'" :class="{ 'is-active': view === 'publish' }" @click="switchView('publish')">
            发布与历史
          </button>
        </div>
        <button type="button" class="ta-link gb-refresh" :disabled="busy || loading || !offeringId" @click="refresh">
          <AppIcon name="refresh" :size="15" /><span>刷新成绩状态</span>
        </button>
      </div>

      <div v-if="configDirty && view !== 'config'" class="gb-banner gb-banner--warning ta-alert is-warning">
        <AppIcon name="warning" :size="16" />
        <span>计分设置尚未保存，当前成绩表仍按已保存的栏目计算。</span>
        <button type="button" class="ta-link" @click="goToConfig">去保存</button>
        <button type="button" class="ta-link" @click="discardConfig">放弃修改</button>
      </div>

      <!-- ── 成绩明细 ───────────────────────────────────────────────── -->
      <section v-show="view === 'sheet' || isStudent" class="gb-card gb-sheet" aria-labelledby="gb-sheet-title"
               :role="isStudent ? undefined : 'tabpanel'" :id="isStudent ? undefined : 'gb-tabpanel-sheet'">
        <header class="gb-card-head">
          <div class="gb-card-title">
            <h2 id="gb-sheet-title">{{ sheetTitle }}</h2>
            <p v-if="!isStudent" class="gb-hint">
              {{ sheetSnapshot ? '官方版本已冻结；之后重新评分只会更新草稿。' : '修改分项只写入草稿；官方版本保持不变。' }}
            </p>
          </div>
          <div class="gb-card-meta">
            <span v-if="!isStudent && sheetSnapshot" class="ta-badge is-green">{{ viewing ? `历史版本 v${viewing.revision} · 只读快照` : '官方版本 · 已冻结' }}</span>
            <span v-else-if="!isStudent && data.draft" class="ta-badge is-warn">草稿预览 · 教师可见</span>
          </div>
        </header>

        <div v-if="isStudent && rows[0]" class="gb-sheet-notes">
          <div class="student-total">
            <div class="is-primary">
              <span>最终成绩</span>
              <strong>{{ rows[0].final_score ?? '待完成' }}</strong>
              <small>以教师发布的官方版本为准</small>
            </div>
            <div>
              <span>计算总分</span>
              <strong>{{ rows[0].calculated_score ?? '待完成' }}</strong>
              <small>按栏目比例自动计算</small>
            </div>
          </div>
        </div>

        <div v-if="!isStudent && !sheetSnapshot && data.draft" class="gb-workqueue" :class="{ 'is-empty': !blockerSummary.total }">
          <template v-if="blockerSummary.total">
            <div class="gb-workqueue-title">
              <strong>{{ blockerSummary.total }}</strong> <span>项待处理</span>
              <span class="gb-workqueue-sep" aria-hidden="true">·</span>
              <span>涉及 {{ blockerSummary.studentCount }} 人</span>
            </div>
            <p class="gb-hint">待处理项按发布阻塞原因统计，互斥状态不重复相加。确认缺交会将未提交部分记 0 分；免修、未安排与已记缺交不计入发布阻塞。</p>
            <button type="button" class="ta-btn ta-btn-primary ta-btn-sm gb-workqueue-go" @click="startWork"><span>开始处理</span></button>
          </template>
          <template v-else>
            <div class="gb-workqueue-title"><AppIcon name="check" :size="16" /><strong>0</strong> <span>项待处理</span></div>
            <p class="gb-hint">成绩已就绪，可在「发布与历史」中核对预览摘要并发布新的官方版本。</p>
            <button type="button" class="ta-btn ta-btn-sm gb-workqueue-go" @click="goToPublish">前往发布</button>
          </template>
        </div>

        <div v-if="!isStudent && rows.length" class="gb-sheet-tools">
          <template v-if="!sheetSnapshot && data.draft">
            <div class="gb-filter-select gb-filter-issue">
              <TeacherSelect v-model="issueFilter" :options="issueFilterOptions" aria-label="按待处理问题筛选" />
            </div>
            <div class="gb-filter-select gb-filter-column">
              <TeacherSelect v-model="columnFilter" :options="columnFilterOptions" aria-label="按分项筛选" />
            </div>
          </template>
          <div class="searchbox gb-sheet-search" :class="{ 'has-value': search }">
            <AppIcon name="search" :size="15" />
            <input v-model="search" class="ta-input" type="search" placeholder="姓名或学号" aria-label="搜索学生" />
            <button v-if="search" type="button" class="clear" aria-label="清空搜索" @click="search = ''"><AppIcon name="close" :size="13" /></button>
          </div>
          <button v-if="hasFilters" type="button" class="ta-link gb-clear-filters" @click="clearFilters">清除筛选</button>
          <span class="gb-sheet-count">显示 {{ filteredRows.length }} / {{ rows.length }} 人</span>
        </div>

        <div v-if="!isStudent && !sheetSnapshot && data.draft && otherStatusGroups.length" class="gb-status-strip" aria-label="其他分项状态">
          <span class="gb-status-label">其他分项状态 <small>（不计入发布阻塞）</small></span>
          <button v-for="group in otherStatusGroups" :key="group.code" type="button" class="filter-chip gb-status-chip"
                  :class="{ active: statusFilter === group.code }" :aria-pressed="statusFilter === group.code" @click="statusFilter = statusFilter === group.code ? '' : group.code">
            {{ group.label }} <span class="gb-chip-count">{{ group.count }}</span>
          </button>
          <span v-if="statusFilter" class="gb-status-note">正在查看「{{ statusGroupLabel(statusFilter) }}」；与待处理问题筛选互斥。</span>
        </div>

        <div v-if="!isStudent && rows.length && draftReady && !blockers.length && data.draft && !sheetSnapshot && !draftLoading" class="gb-sheet-notes">
          <p class="gb-callout gb-callout--ok"><AppIcon name="check" :size="16" /><span>成绩已就绪，可在「发布与历史」中核对预览摘要并发布新的官方版本。</span></p>
        </div>

        <div v-if="isStudent && !rows.length" class="gb-sheet-empty">
          <AppIcon name="clock" :size="20" />
          <div>
            <strong>成绩尚未发布</strong>
            <p class="gb-hint">教师发布课程总评后，这里会显示你的分项成绩与最终成绩。</p>
          </div>
        </div>
        <div v-else-if="!isStudent && draftLoading && !rows.length" class="gb-sheet-empty" role="status">
          <strong>正在汇总当前成绩</strong>
          <div v-for="line in 4" :key="line" class="gb-skeleton-row" aria-hidden="true"></div>
        </div>
        <div v-else-if="!isStudent && !rows.length && data.revision === 0" class="gb-sheet-empty">
          <AppIcon name="settings" :size="20" />
          <div>
            <strong>先设置成绩栏目</strong>
            <p class="gb-hint">保存计分设置后，这里会自动汇总本班成绩。</p>
            <button type="button" class="ta-btn ta-btn-sm" @click="goToConfig">去设置计分</button>
          </div>
        </div>
        <div v-else-if="!isStudent && !rows.length && data.draft" class="gb-sheet-empty">
          <AppIcon name="user" :size="20" />
          <div>
            <strong>班级暂无学生</strong>
            <p class="gb-hint">请先在授课安排中维护班级名单，再回到这里汇总成绩。</p>
          </div>
        </div>
        <div v-else-if="!isStudent && !rows.length" class="gb-sheet-empty">
          <AppIcon name="warning" :size="20" />
          <div>
            <strong>成绩预览暂未就绪</strong>
            <p class="gb-hint">暂时无法汇总成绩，请重试；栏目设置和已发布版本仍可查看。</p>
            <button type="button" class="ta-btn ta-btn-primary ta-btn-sm" :disabled="busy" @click="loadDraft">
              <AppIcon name="refresh" :size="14" /><span>重试成绩预览</span>
            </button>
          </div>
        </div>
        <div v-else-if="!isStudent && !filteredRows.length" class="gb-sheet-empty">
          <AppIcon name="search" :size="20" />
          <div>
            <strong>没有符合筛选条件的学生</strong>
            <p class="gb-hint">清除关键词或问题筛选后再试。</p>
            <button type="button" class="ta-btn ta-btn-sm" @click="clearFilters">清除筛选</button>
          </div>
        </div>

        <div v-else class="grade-table-scroll" :class="{ 'gb-student-grade-scroll': isStudent }">
          <table class="gb-table" :class="{ 'gb-student-grade-table': isStudent }">
            <caption class="sr-only">课程成绩明细</caption>
            <thead>
              <tr v-if="isStudent">
                <th class="gb-student-cell" scope="col">学生</th>
                <th class="gb-total-cell gb-overall-head" scope="col">总评</th>
                <th v-for="column in columns" :key="column.key" class="gb-col-score" scope="col" :title="column.title">
                  <span class="gb-col-title">{{ column.title }}</span>
                  <span class="gb-col-source">{{ SOURCE_KIND_LABELS[column.source_kind] || '人工录入' }}</span>
                </th>
              </tr>
              <tr v-else>
                <th class="gb-student-cell gb-student-head" scope="col">学生</th>
                <th v-for="category in shownConfig" :key="category.key" class="gb-col-score gb-category-head" scope="col" :title="category.title">
                  <span class="gb-col-title">{{ category.title }}</span>
                  <span class="gb-col-source">占总评 {{ formatWeight(category.weight || 0) }}% · {{ category.weight_mode === 'custom' ? '自定义' : '等权' }}</span>
                </th>
                <th class="gb-total-cell gb-overall-head" scope="col">{{ sheetSnapshot ? (viewing ? `历史总评 v${viewing.revision}` : '官方总评') : '总评草稿' }}</th>
                <th class="gb-action-cell" scope="col">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="student in filteredRows" :key="student.student_id">
                <template v-if="isStudent">
                  <td class="gb-student-cell">
                    <span class="gb-student-name" :title="student.student_name">{{ student.student_name }}</span>
                    <span class="gb-student-no" :title="student.student_no || ''">{{ student.student_no || '—' }}</span>
                  </td>
                  <td class="gb-total-cell gb-overall-cell" data-label="总评"
                      :title="student.adjustment ? `计算总分 ${student.calculated_score ?? '待完成'}；调分原因：${student.adjustment.reason}` : ''">
                    <span class="gb-final-score" :class="{ 'is-pending': student.final_score === null || student.final_score === undefined }">{{ student.final_score ?? '待完成' }}</span>
                    <small v-if="student.adjustment" class="adjustment-reason">已调分 · {{ student.adjustment.reason }}</small>
                  </td>
                  <td v-for="column in columns" :key="column.key" class="gb-score-cell" :data-label="column.title" :title="cellTooltip(student.cells?.[column.key])">
                    <span class="gb-score" :class="`is-${cellTone(student.cells?.[column.key], column)}`">
                      {{ cellLabel(student.cells?.[column.key]) }}
                    </span>
                    <small v-if="cellHint(student.cells?.[column.key], column)" class="gb-cell-hint">
                      {{ cellHint(student.cells?.[column.key], column) }}
                    </small>
                  </td>
                </template>
                <template v-else>
                  <td class="gb-student-cell gb-name-cell" data-label="学生">
                    <span class="gb-student-name" :title="student.student_name">{{ student.student_name }}</span>
                    <span class="gb-student-no" :title="student.student_no || ''">{{ student.student_no || '—' }}</span>
                  </td>
                  <td v-for="category in shownConfig" :key="category.key" class="gb-score-cell gb-category-cell" :data-label="category.title"
                      :title="categoryDisplay(student, category).tooltip">
                    <button v-if="canEditSheet && categoryDisplay(student, category).focusKey" type="button" class="gb-score-button"
                            :aria-label="`录入${student.student_name}的${category.title}成绩`" @click="openEntry(student, categoryDisplay(student, category).focusKey)">
                      <span class="gb-score" :class="`is-${categoryDisplay(student, category).tone}`">{{ categoryDisplay(student, category).label }}</span>
                      <small v-if="categoryDisplay(student, category).hint" class="gb-cell-hint">{{ categoryDisplay(student, category).hint }}</small>
                    </button>
                    <template v-else>
                      <span class="gb-score" :class="`is-${categoryDisplay(student, category).tone}`">{{ categoryDisplay(student, category).label }}</span>
                      <small v-if="categoryDisplay(student, category).hint" class="gb-cell-hint">{{ categoryDisplay(student, category).hint }}</small>
                    </template>
                  </td>
                  <td class="gb-total-cell gb-overall-cell" :data-label="sheetSnapshot ? (viewing ? `历史总评 v${viewing.revision}` : '官方总评') : '总评草稿'" :title="rowMeta[student.student_id]?.tooltip">
                    <span class="gb-final-score" :class="{ 'is-pending': overallPending(student) }">{{ overallText(student) }}</span>
                    <span class="gb-row-state gb-state-cell" :class="rowMeta[student.student_id]?.ready || sheetSnapshot ? 'is-ready' : 'is-pending'">{{ rowStatus(student) }}</span>
                    <span class="gb-time-cell" :title="formatDateTime(student.last_updated_at, { seconds: true })">{{ formatDateTime(student.last_updated_at) }}</span>
                  </td>
                  <td class="gb-action-cell" data-label="操作">
                    <div v-if="canEditSheet" class="gb-row-actions">
                      <button type="button" class="ta-link gb-row-action" :aria-label="`编辑${student.student_name}的分项成绩`" @click="openEntry(student)">{{ rowMeta[student.student_id]?.pending ? '录入' : '修改' }}</button>
                      <button type="button" class="ta-link gb-row-action" :aria-label="`调整${student.student_name}的总成绩`" @click="openAdjustment(student)">调分</button>
                    </div>
                    <span v-else class="ta-muted">—</span>
                  </td>
                </template>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-if="!isStudent && rows.length && filteredRows.length" class="gb-table-footer">
          <span class="gb-total-count">共 {{ sheetSnapshot ? rows.length : (rosterCount ?? rows.length) }} 人<template v-if="hasFilters"> · 当前筛选显示 {{ filteredRows.length }} 人</template></span>
          <span class="gb-table-note">点击栏目中待处理分数可录入分项；总评草稿与官方版本分开保存。</span>
        </div>
      </section>

      <!-- ── 计分设置 ───────────────────────────────────────────────── -->
      <section v-if="!isStudent && !readOnly && !viewing" v-show="view === 'config'" id="gb-tabpanel-config" role="tabpanel"
               class="gb-card gb-config" aria-labelledby="gb-config-title">
        <header class="gb-card-head">
          <div class="gb-card-title">
            <h2 id="gb-config-title">计分设置</h2>
            <p class="gb-hint">一级栏目权重合计 100%；每个栏目内的二级分项也按 100% 计算，分项统一使用百分制。同一来源只能计入一次；绑定与拆分规则沿用原设置。</p>
          </div>
          <div class="gb-card-meta">
            <span class="ta-badge" :class="weightBalanced ? 'is-green' : 'is-warn'">一级栏目合计 {{ weightTotal }}%</span>
            <span v-if="pendingColumns.length" class="ta-badge is-warn">{{ pendingColumns.length }} 个待分配</span>
            <span v-if="configDirty" class="ta-badge is-info">未保存</span>
          </div>
        </header>

        <form class="gb-config-form" @submit.prevent="saveConfig" @invalid.capture="revealInvalidColumn">
          <div class="gb-config-toolbar">
            <div class="gb-total">
              <span class="gb-total-label" :class="{ 'is-warn': !weightBalanced }">一级栏目 合计 {{ weightTotal }}%</span>
              <span class="gb-hint" :class="{ 'gb-hint--warn': !weightBalanced }">{{ weightBalanced ? '一级权重已平衡' : '一级权重必须调整为 100%' }}</span>
            </div>
            <button type="button" class="ta-btn ta-btn-sm gb-add-category" @click="addCategory"><AppIcon name="plus" :size="14" /><span>添加栏目</span></button>
          </div>

          <div v-if="configIssues.length" class="gb-callout gb-callout--warning" role="status">
            <AppIcon name="warning" :size="16" />
            <div>
              <strong>计分设置还有 {{ configIssues.length }} 项需要修正</strong>
              <ul>
                <li v-for="issue in configIssues.slice(0, 6)" :key="issue">{{ issue }}</li>
                <li v-if="configIssues.length > 6">…另有 {{ configIssues.length - 6 }} 项</li>
              </ul>
            </div>
          </div>

          <div class="gb-category-list">
            <section v-for="(category, index) in config" :key="category.key" class="category-editor">
              <details class="column-details" :data-category-key="category.key" :open="Boolean(expandedCategories[category.key])" @toggle="expandedCategories[category.key] = $event.target.open">
                <summary class="column-summary">
                  <span class="category-index" aria-hidden="true">{{ String(index + 1).padStart(2, '0') }}</span>
                  <span class="category-summary-title">{{ category.title || '未命名栏目' }}</span>
                  <span class="category-summary-weight">{{ formatWeight(category.weight || 0) }}%</span>
                  <span class="category-summary-count">{{ category.columns.length }} 项 · {{ isCustomMode(category) ? `自定义（二级合计 ${columnWeight(category)}%）` : '等权' }}</span>
                  <span v-if="categoryHasColumnPending(category)" class="ta-badge is-warn">有待分配分项</span>
                  <span class="column-summary-toggle">
                    {{ expandedCategories[category.key] ? '收起' : '展开' }}
                    <span class="column-chevron" aria-hidden="true"><AppIcon name="chevron-down" :size="16" /></span>
                  </span>
                </summary>
                <div class="category-body">
                  <div class="category-heading">
                    <label>一级栏目名称<input v-model="category.title" class="ta-input" required maxlength="120" /></label>
                    <label>总评占比 %<input v-model="category.weight" class="ta-input" type="number" min="0" max="100" step="0.0001" required /></label>
                    <label>栏目内计分方式
                      <select class="ta-select gb-native-select gb-mode-select" :value="category.weight_mode || 'equal'" aria-label="栏目内计分方式" @change="changeMode(category, $event.target.value)">
                        <option value="equal">等权（按分项数均分）</option>
                        <option value="custom">自定义比例</option>
                      </select>
                    </label>
                    <button type="button" class="ta-btn ta-btn-ghost ta-btn-sm category-remove" :disabled="config.length === 1" @click="removeCategory(index)">删除栏目</button>
                  </div>
                  <div class="column-list">
                    <div class="column-list-head" aria-hidden="true"><span>二级分项</span><span>成绩来源 / 绑定</span><span>在本栏目占比</span><span>操作</span></div>
                    <div v-for="(column, colIndex) in category.columns" :key="column.key" class="column-editor">
                      <label class="column-title-field">二级分项名称<input v-model="column.title" class="ta-input" required maxlength="120" /></label>
                      <label v-if="isCustomMode(category)" class="column-weight-field">
                        栏目内占比 %
                        <input v-model="column.weight" class="ta-input" type="number" min="0" max="100" step="0.0001"
                               :placeholder="categoryHasColumnPending(category) ? '待分配' : ''" />
                      </label>
                      <span v-else class="equal-field">
                        <span class="equal-label">栏目内占比 %</span>
                        <span class="equal-note">等权分项 · {{ columnCountWeight(category) }}%</span>
                      </span>
                      <label class="column-source-field">成绩来源
                        <select v-model="column.source_kind" class="ta-select gb-native-select" @change="column.source_id = null">
                          <option v-for="(label, kind) in SOURCE_KIND_LABELS" :key="kind" :value="kind">{{ label }}</option>
                        </select>
                      </label>
                      <label v-if="column.source_kind !== 'manual'" class="column-binding-field">本班教学活动
                        <select v-model.number="column.source_id" class="ta-select gb-native-select" required>
                          <option :value="null">请选择来源</option>
                          <option v-for="source in sourceOptions(column.source_kind)" :key="`${source.kind}-${source.id}`" :value="source.id">{{ sourceOptionLabel(source) }}</option>
                        </select>
                      </label>
                      <label v-if="['assignment', 'experiment'].includes(column.source_kind)" class="column-selection-field">取分规则
                        <select v-model="column.selection" class="ta-select gb-native-select">
                          <option value="highest">最高已发布分</option>
                          <option value="latest">最新已发布分</option>
                        </select>
                      </label>
                      <button type="button" class="ta-link column-remove" :disabled="category.columns.length === 1" @click="removeColumn(category, colIndex)">移除分项</button>
                      <small v-if="isCustomMode(category) && (column.weight === '' || column.weight === null || column.weight === undefined)" class="pending-note">
                        待分配：该分项暂不参与总评，发布正式总评前必须确认栏目内比例。
                      </small>
                      <small v-if="column.source_kind === 'experiment'" class="gb-hint column-note">实验平台已有选定成绩时，始终使用平台选定的已发布版本。</small>
                    </div>
                  </div>
                  <div class="category-foot">
                    <span v-if="isCustomMode(category)" class="gb-subtotal" :class="{ 'gb-hint--warn': columnWeight(category) !== '100' }">二级比例合计 {{ columnWeight(category) }}%{{ columnWeight(category) === '100' ? ' · 已平衡' : ' · 必须为 100%' }}</span>
                    <span v-else class="gb-hint">该栏目按分项数量等权计分</span>
                    <button type="button" class="ta-btn ta-btn-ghost ta-btn-sm" @click="addColumn(category)">
                      <AppIcon name="plus" :size="14" /><span>添加二级分项</span>
                    </button>
                  </div>
                </div>
              </details>
            </section>
          </div>

          <p class="gb-hint">改换来源或移除分项会清理该分项未发布的录入，已发布成绩不变。点击「保存栏目与比例」时，若涉及删除或改换来源，会先列出受影响的未发布分项与历史边界。</p>
          <div v-if="pendingColumns.length" class="gb-callout gb-callout--warning" role="status">
            <AppIcon name="warning" :size="16" />
            <span>有 {{ pendingColumns.length }} 个自动关联分项尚未分配栏目内比例（{{ pendingColumns.map(column => column.title).join('、') }}），确认分配前不能发布正式总评。</span>
          </div>

          <div class="gb-config-footer">
            <div class="gb-total">
              <span class="gb-total-label" :class="{ 'is-warn': !weightBalanced }">一级栏目 合计 {{ weightTotal }}%</span>
              <span class="gb-hint" :class="{ 'gb-hint--warn': !weightBalanced }">{{ weightBalanced ? '比例已平衡' : '需调整至 100%' }}</span>
            </div>
            <div class="gb-config-actions">
              <span v-if="data.revision > 0 && !configDirty" class="gb-hint">没有需要保存的修改</span>
              <button v-if="configDirty" type="button" class="ta-btn ta-btn-ghost" :disabled="busy" @click="discardConfig">放弃修改</button>
              <button type="submit" class="ta-btn ta-btn-primary gb-save-config" :disabled="busy || configReady">
                <AppIcon name="save" :size="14" /><span>保存栏目与比例</span>
              </button>
            </div>
          </div>
        </form>

        <details class="gb-restore">
          <summary class="ta-link">恢复课程默认模板</summary>
          <div class="gb-restore-body">
            <div>
              <h3>恢复为课程默认</h3>
              <p class="gb-hint">用课程模板重建本班栏目与比例，适合本学期改用课程统一标准的场景。</p>
            </div>
            <div class="gb-restore-controls">
              <label>恢复为课程默认的原因<input v-model="restoreReason" class="ta-input" maxlength="500" placeholder="说明为什么改用课程模板覆盖本班栏目" /></label>
              <button type="button" class="ta-btn ta-btn-danger" :disabled="busy || !restoreReason.trim()" @click="beginRestore"><AppIcon name="refresh" :size="14" /><span>恢复为课程默认</span></button>
            </div>
            <p class="gb-hint">恢复为课程默认会用课程模板重建本班栏目与比例：本班自动关联的任务分项会被移除，未发布的人工分项草稿一并清除。已发布的官方版本与归档不受影响。</p>
          </div>
        </details>
      </section>

      <!-- ── 发布与历史 ─────────────────────────────────────────────── -->
      <div v-if="!isStudent" v-show="view === 'publish'" id="gb-tabpanel-publish" role="tabpanel"
           aria-labelledby="gb-publish-title" class="gb-publish-stack">
        <section class="panel gb-card gb-publish" aria-labelledby="gb-publish-title">
          <header class="gb-card-head">
            <div class="gb-card-title">
              <p class="eyebrow">课程总评</p>
              <h2 id="gb-publish-title">发布课程总评</h2>
              <p class="gb-hint">发布后，学生可查看本人的课程总评。之后重新评分只会更新草稿，已发布成绩不会自动改变。</p>
            </div>
            <span v-if="readOnly" class="ta-badge">只读</span>
            <span v-else-if="draftLoading" class="ta-badge">正在汇总成绩</span>
            <span v-else-if="!configSaved" class="ta-badge is-warn">计分设置未保存</span>
            <span v-else-if="configDirty" class="ta-badge is-warn">计分设置未保存</span>
            <span v-else-if="!data.draft?.preview_hash" class="ta-badge is-warn">成绩预览未就绪</span>
            <span v-else-if="!rows.length" class="ta-badge is-warn">班级暂无学生</span>
            <span v-else class="ta-badge" :class="blockerSummary.total ? 'is-warn' : 'is-green'">{{ blockerSummary.total ? `${blockerSummary.total} 项待处理` : '成绩已就绪' }}</span>
          </header>
          <div class="gb-card-body">
            <div v-if="viewing" class="ta-alert is-warning gb-publish-history-note">
              <AppIcon name="eye" :size="16" />
              <span>正在查看历史版本 {{ viewing.revision }}。发布与归档只针对当前草稿，请先返回当前草稿。</span>
              <button type="button" class="ta-link" @click="returnToDraft">返回当前草稿</button>
            </div>

            <template v-if="!readOnly">
              <p v-if="publishBlockedReason" class="ta-alert is-warning gb-publish-blocked" role="status">{{ publishBlockedReason }}</p>
              <p v-else class="ta-alert">成绩已就绪：计分设置已保存、汇总预览已生成，且没有发布阻塞项。</p>

              <div v-if="!viewing && !draftLoading && blockingGroups.length" class="gb-blocker-groups" aria-label="发布阻塞项">
                <div v-for="group in blockingGroups" :key="group.code" class="gb-blocker-group">
                  <div class="gb-blocker-copy">
                    <strong>{{ group.label }} <span class="ta-mono">{{ group.count }} 项</span></strong>
                    <p class="gb-hint">{{ blockerDescription(group.code) }}<template v-if="group.studentCount"> 涉及 {{ group.studentCount }} 人。</template></p>
                  </div>
                  <button type="button" class="ta-link gb-blocker-jump" :aria-label="`${blockerActionLabel(group.code)}：${group.label}`" @click="jumpToBlocker(group)">{{ blockerActionLabel(group.code) }}</button>
                </div>
              </div>

              <details v-if="!viewing && blockerItems.length" class="gb-blocker-list">
                <summary>查看具体阻塞项（列出前 {{ Math.min(blockerItems.length, 8) }} 条<template v-if="blockerItems.length > 8">，已加载 {{ blockerItems.length }} 条</template>）</summary>
                <ul>
                  <li v-for="item in blockerItems.slice(0, 8)" :key="item.key">
                    <span class="gb-blocker-item-text"><strong>{{ item.label }}</strong> · {{ item.summary }}</span>
                    <button type="button" class="ta-link" @click="locateBlocker(item)">定位</button>
                  </li>
                </ul>
                <p v-if="blockerSummary.total > 8" class="ta-help">发布阻塞合计 {{ blockerSummary.total }} 项，当前响应含 {{ blockerItems.length }} 条明细；未列出的项请用上方分组跳转或「开始处理」逐项核对。</p>
              </details>

              <ul class="gb-checklist">
                <li :class="{ ok: configReady }">
                  <AppIcon :name="configReady ? 'check' : 'warning'" :size="15" />
                  <span>{{ !configSaved ? '计分设置尚未保存（当前为默认模板）' : configDirty ? '计分设置有未保存修改' : '计分设置已保存' }}</span>
                  <button v-if="!configReady" type="button" class="ta-link" @click="goToConfig">去设置计分</button>
                </li>
                <li :class="{ ok: Boolean(data.draft?.preview_hash) }">
                  <AppIcon :name="data.draft?.preview_hash ? 'check' : 'warning'" :size="15" />
                  <span>{{ draftLoading ? '正在汇总成绩' : data.draft?.preview_hash ? '成绩汇总已就绪' : !configSaved ? '保存计分设置后将自动生成成绩汇总' : '成绩汇总尚未完成' }}</span>
                </li>
                <li :class="{ ok: Boolean(data.draft) && blockerSummary.total === 0 }">
                  <AppIcon :name="data.draft && blockerSummary.total === 0 ? 'check' : 'warning'" :size="15" />
                  <span>待处理项 {{ data.draft ? blockerSummary.total : '—' }} 项</span>
                </li>
                <li :class="{ ok: (rosterCount ?? rows.length) > 0 }">
                  <AppIcon :name="(rosterCount ?? rows.length) > 0 ? 'check' : 'warning'" :size="15" />
                  <span>班级名单 {{ rosterCount ?? rows.length }} 人</span>
                </li>
              </ul>

              <p v-if="!readOnly && configDirty" class="gb-hint gb-hint--warn">栏目与比例有未保存的修改，请先保存后再发布成绩。</p>
              <p v-if="!readOnly && data.draft && blockerSummary.total" class="gb-hint gb-hint--warn">
                请先在成绩明细中处理待评分、缺交待确认或来源未就绪的分项，再发布成绩。
                <button type="button" class="ta-link" @click="goToPending">去处理待处理项</button>
              </p>
              <p v-for="(warning, index) in data.draft?.warnings || []" :key="warning.kind || warning.code || index" class="ta-hint gb-hint">{{ warning.message || warning }}</p>

              <form v-if="!readOnly" class="gb-form gb-publish-form" @submit.prevent="openPublishPreview">
                <label>发布原因<textarea v-model="publishReason" class="ta-textarea" required maxlength="500" placeholder="例如：学期总评审核完成"></textarea></label>
                <button type="submit" class="ta-btn ta-btn-primary gb-publish-submit" :disabled="busy || !canPublish">
                  <AppIcon name="send" :size="14" /><span>{{ busy ? '发布中…' : '发布新版本' }}</span>
                </button>
                <p v-if="!canPublish && publishBlockedReason" class="ta-help gb-publish-disabled-reason">{{ publishBlockedReason }}</p>
              </form>
            </template>
            <div v-else class="ta-alert">该授课班级或学期已归档，成绩只读；仍可核对、导出官方版本或归档当前官方快照。</div>

            <details class="gb-archive">
              <summary>归档已发布成绩</summary>
              <p class="gb-hint">归档会保存当前已发布版本的独立副本，不会发布草稿或改变学生看到的成绩。{{ archiveBlockedReason }}</p>
              <form class="gb-form gb-publish-form gb-archive-form" @submit.prevent="canArchive && publish(true)">
                <label>归档原因<input v-model="archiveReason" class="ta-input" required maxlength="500" placeholder="例如：保存学期原始成绩" /></label>
                <button type="submit" class="ta-btn ta-btn-sm gb-archive-submit" :disabled="busy || !canArchive || !archiveReason.trim()">
                  <AppIcon name="download" :size="14" /><span>{{ alreadyArchived ? '当前版本已归档' : '归档官方版本' }}</span>
                </button>
              </form>
            </details>
          </div>
        </section>

        <section class="gb-versions-aside" aria-labelledby="gb-versions-title">
          <div class="gb-aside-heading">
            <h2 id="gb-versions-title">官方版本</h2>
            <p class="gb-hint">官方版本冻结学生可见成绩；每个版本都可以独立查看与导出，草稿变化不会修改历史快照。</p>
          </div>
          <div class="gb-versions-body">
            <ul v-if="history.length" class="snapshot-list">
              <li v-for="snapshot in history" :key="snapshot.id" :class="{ 'is-current': currentSnapshot?.id === snapshot.id }">
                <div class="snapshot-head">
                  <button type="button" class="snapshot-button" @click="viewSnapshot(snapshot.id)">
                    <span class="snapshot-main">版本 {{ snapshot.revision }} · {{ snapshot.kind === 'archive' ? '归档' : '已发布' }}</span>
                    <span class="snapshot-time">{{ formatDateTime(snapshot.created_at) }}</span>
                  </button>
                  <span v-if="snapshot.kind !== 'archive' && data.snapshot?.id === snapshot.id" class="ta-badge is-green">学生可见</span>
                  <span v-if="snapshot.kind === 'archive'" class="ta-badge">归档</span>
                  <span v-if="currentSnapshot?.id === snapshot.id" class="ta-badge is-info">当前查看</span>
                </div>
                <p class="snapshot-reason">{{ snapshot.reason || '未填写原因' }}</p>
                <div class="snapshot-actions">
                  <button type="button" class="ta-link snapshot-export" :disabled="exportingSnapshot === snapshot.id" :aria-label="`导出成绩版本 ${snapshot.revision} Excel`" @click="exportVersion(snapshot, 'xlsx')">Excel</button>
                  <button type="button" class="ta-link snapshot-export" :disabled="exportingSnapshot === snapshot.id" :aria-label="`导出成绩版本 ${snapshot.revision} CSV`" @click="exportVersion(snapshot, 'csv')">CSV</button>
                </div>
              </li>
            </ul>
            <p v-else class="gb-hint">暂无历史版本。发布后会在这里列出官方版本与归档，并支持独立导出。</p>
            <div class="gb-archive-note">
              <h3>归档已发布成绩</h3>
              <p class="gb-hint">归档版本继续保留以便查询和导出，与官方版本分开保存；草稿变化不会修改历史归档。</p>
            </div>
          </div>
        </section>
      </div>

      <!-- 学生端版本历史（保持原能力） -->
      <section v-if="isStudent" class="panel gb-card gb-versions" aria-labelledby="gb-student-versions-title">
        <header class="gb-card-head">
          <div class="gb-card-title">
            <p class="eyebrow">版本历史</p>
            <h2 id="gb-student-versions-title">成绩版本与导出</h2>
          </div>
          <div v-if="currentSnapshot" class="gb-card-meta">
            <button type="button" class="ta-btn ta-btn-sm" @click="exportGrades('xlsx')"><AppIcon name="download" :size="14" /><span>下载 Excel</span></button>
            <button type="button" class="ta-btn ta-btn-sm" @click="exportGrades('csv')"><AppIcon name="download" :size="14" /><span>下载 CSV</span></button>
          </div>
        </header>
        <div class="gb-versions-body">
          <p class="gb-hint">仅显示和导出你的成绩。</p>
          <ul class="snapshot-list">
            <li v-for="snapshot in history" :key="snapshot.id" :class="{ 'is-current': currentSnapshot?.id === snapshot.id }">
              <button type="button" class="snapshot-button" @click="viewSnapshot(snapshot.id)">
                <span class="snapshot-main">版本 {{ snapshot.revision }} · {{ snapshot.kind === 'archive' ? '归档' : '已发布' }}</span>
                <span class="snapshot-time">{{ formatDateTime(snapshot.created_at) }}</span>
              </button>
              <span class="snapshot-reason">{{ snapshot.reason }}</span>
              <span v-if="currentSnapshot?.id === snapshot.id" class="ta-badge is-info">当前查看</span>
            </li>
          </ul>
          <p v-if="!history.length" class="gb-hint">暂无历史版本。</p>
        </div>
      </section>
    </template>

    <!-- ── 分项录入抽屉（学生姓名与保存范围固定在两端） ───────────────── -->
    <GradebookEntryDrawer v-if="selectedStudent && !readOnly"
      :key="entryDraftKey"
      :student="selectedStudent" :columns="columns" :categories="data?.config || []" :sources="data?.sources || []"
      :roster="drawerRoster" :busy="busy" :focus-key="entryFocusKey" :error="error"
      :draft-key="entryDraftKey" :initial-draft="selectedDraft"
      :draft-revision="data?.revision ?? 0" :official-revision="drawerOfficialRevision" :context-label="drawerContextLabel"
      @close="closeEntry" @save="saveEntries" @draft-change="onEntryDraftChange" @switch-student="switchEntryStudent" />

    <!-- ── 总成绩调分弹窗 ───────────────────────────────────────────── -->
    <TeacherDialog :model-value="adjustmentOpen && !readOnly" title="总成绩调分" size="form" :busy="busy" :close-on-backdrop="!busy" @close="closeAdjustment">
      <div class="gb-adjust">
        <p class="ta-help">调整会记录原分、修改分和原因；待评分仍须处理，调整后需重新发布学生才能看到。降为 0 分请填写 0，留空不会保存为 0。</p>
        <form id="gb-adjust-form" class="gb-adjust-form" @submit.prevent="adjust(false)">
          <div class="gb-adjust-grid">
            <label>学生
              <select class="ta-select gb-native-select gb-adjust-student" :value="adjustmentStudent" required aria-label="调分学生" @change="changeAdjustmentStudent($event.target.value)">
                <option value="">请选择</option>
                <option v-for="student in rows" :key="student.student_id" :value="String(student.student_id)">{{ student.student_no }} · {{ student.student_name }}</option>
              </select>
            </label>
            <label>最终百分制分数<input v-model="adjustmentScore" class="ta-input" type="number" min="0" max="100" step="0.01" required /></label>
            <label class="is-wide">调分原因<input v-model="adjustmentReason" class="ta-input" required maxlength="500" placeholder="说明调分依据，发布后学生可见" /></label>
          </div>
          <p v-if="selectedAdjustment" class="ta-help">当前调分：{{ selectedAdjustment.score }} 分 · {{ selectedAdjustment.reason }}</p>
          <p v-if="adjustError" class="ta-alert is-danger" role="alert">{{ adjustError }}</p>
        </form>
      </div>
      <template #footer>
        <button type="button" class="ta-btn ta-btn-ghost" :disabled="busy" @click="closeAdjustment">取消</button>
        <button v-if="selectedAdjustment" type="button" class="ta-btn ta-btn-danger gb-adjust-revoke" :disabled="busy || !adjustmentReason.trim()" @click="adjust(true)">撤销该学生调分</button>
        <button type="submit" form="gb-adjust-form" class="ta-btn ta-btn-primary gb-adjust-save" :disabled="busy || !adjustmentStudent || !adjustmentReason.trim()">
          <AppIcon name="save" :size="14" /><span>{{ busy ? '保存中…' : '保存调分' }}</span>
        </button>
      </template>
    </TeacherDialog>

    <!-- ── 计分设置破坏性变更影响确认（单层） ─────────────────────────── -->
    <GradebookImpactDialog :model-value="Boolean(impactDialog)" :state="impactDialog || {}" @confirm="confirmImpact" @cancel="cancelImpact" />

    <!-- ── 发布预览摘要确认（单层） ───────────────────────────────────── -->
    <TeacherDialog :model-value="publishDialogOpen" title="发布新的官方成绩版本？" size="confirm" :busy="busy" :close-on-backdrop="!busy" @close="closePublishDialog">
      <div class="gb-preview">
        <dl class="gb-preview-facts">
          <div><dt>发布对象</dt><dd>{{ previewSummary.course }} / {{ previewSummary.className }}（{{ previewSummary.roster }} 人）</dd></div>
          <div><dt>版本变化</dt><dd>草稿 r{{ previewSummary.draftRevision }} 将冻结为新的官方版本<template v-if="previewSummary.officialRevision !== null">；旧官方 v{{ previewSummary.officialRevision }} 与历史归档继续保留</template>。</dd></div>
          <div><dt>学生可见</dt><dd>发布后学生可查看本人官方成绩；未发布修改不会提前展示。</dd></div>
          <div><dt>总评摘要</dt><dd>名单 {{ previewSummary.roster }} 人，已完整计算 {{ previewSummary.ready }} 人，含调分 {{ previewSummary.adjusted }} 人；没有发布阻塞项。</dd></div>
          <div><dt>发布原因</dt><dd>{{ previewSummary.reason || '未填写' }}</dd></div>
        </dl>
        <p class="ta-help">确认后将生成新的官方版本；官方版本冻结后不会随之后的草稿修改变化。</p>
      </div>
      <template #footer>
        <button type="button" class="ta-btn ta-btn-ghost" data-cancel :disabled="busy" @click="closePublishDialog">继续编辑</button>
        <button type="button" class="ta-btn ta-btn-primary gb-confirm-publish" :disabled="busy || !canPublish" @click="confirmPublish">{{ busy ? '发布中…' : '确认发布' }}</button>
      </template>
    </TeacherDialog>

    <!-- ── 草稿与官方版本差异 ─────────────────────────────────────────── -->
    <TeacherDialog :model-value="diffOpen" title="草稿与官方版本差异" size="form" @close="diffOpen = false">
      <div class="gb-diff">
        <p class="ta-help">草稿 r{{ data?.revision ?? '—' }} 只在教师端生效；学生当前看到的仍是官方 v{{ data?.snapshot?.revision ?? '—' }}。历史版本与归档不受草稿修改影响。</p>
        <p v-if="!diffRows.length" class="ta-alert">当前草稿与官方版本一致，没有分项或总评差异。</p>
        <template v-else>
          <p class="ta-alert is-info">共有 {{ diffRows.length }} 名学生的草稿与官方版本不同（最多列出前 20 名）。</p>
          <ul class="gb-diff-list">
            <li v-for="row in diffRows.slice(0, 20)" :key="row.studentId">
              <strong>{{ row.name }}<small v-if="row.no"> · {{ row.no }}</small></strong>
              <ul>
                <li v-for="item in row.items" :key="item.title"><span>{{ item.title }}</span>：官方 {{ item.from }} → 草稿 {{ item.to }}</li>
              </ul>
            </li>
          </ul>
          <p v-if="diffRows.length > 20" class="ta-help">另有 {{ diffRows.length - 20 }} 名学生未展示。</p>
        </template>
      </div>
      <template #footer>
        <button type="button" class="ta-btn ta-btn-primary" @click="diffOpen = false">关闭</button>
      </template>
    </TeacherDialog>

    <!-- ── 刷新 / 切班 / 离开确认（单层） ─────────────────────────────── -->
    <TeacherDialog :model-value="refreshConfirm" title="放弃未保存的计分设置？" size="confirm" :busy="busy" :close-on-backdrop="false" @close="refreshConfirm = false">
      <p>刷新成绩状态会重新读取服务端数据，尚未保存的栏目、比例和来源修改将丢失。</p>
      <template #footer>
        <button type="button" class="ta-btn ta-btn-ghost" data-cancel :disabled="busy" @click="refreshConfirm = false">继续编辑</button>
        <button type="button" class="ta-btn ta-btn-danger" :disabled="busy" @click="confirmRefresh">刷新并放弃</button>
      </template>
    </TeacherDialog>
    <TeacherDialog :model-value="switchConfirm" :title="configDirty ? '切换班级前保存计分设置？' : '切换班级前保存分项草稿？'" size="confirm" :busy="busy" :close-on-backdrop="false" @close="cancelSwitchOffering">
      <p>当前班级有未保存的{{ configDirty && hasAnyEntryDrafts ? '计分设置和分项录入草稿' : configDirty ? '计分设置' : '分项录入草稿' }}。切换班级会丢弃这些未保存的修改；已保存的草稿与已发布成绩不受影响。</p>
      <template #footer>
        <button type="button" class="ta-btn ta-btn-ghost" data-cancel :disabled="busy" @click="cancelSwitchOffering">留在本班</button>
        <button type="button" class="ta-btn ta-btn-danger" :disabled="busy" @click="confirmSwitchOffering">放弃并切换</button>
      </template>
    </TeacherDialog>
    <TeacherDialog :model-value="leaveDialogOpen" title="离开成绩簿？" size="confirm" :close-on-backdrop="false" @close="cancelLeave">
      <p>以下未保存内容尚未写入服务端：</p>
      <ul class="gb-leave-list">
        <li v-if="configDirty">计分设置中尚未保存的栏目、比例和来源修改</li>
        <li v-if="hasAnyEntryDrafts">分项录入抽屉中尚未保存的分项草稿（共 {{ entryDrafts.size }} 名学生{{ dirtyStudentNames.length ? `：${dirtyStudentNames.join('、')}` : '' }}）</li>
      </ul>
      <p class="ta-help">离开后这些修改将丢失；已保存的草稿、官方版本与历史归档不受影响。如需保留，请继续编辑并先保存。</p>
      <template #footer>
        <button type="button" class="ta-btn ta-btn-ghost" data-cancel @click="cancelLeave">继续编辑</button>
        <button type="button" class="ta-btn ta-btn-danger gb-leave-confirm" @click="discardAndLeavePage">放弃并离开</button>
      </template>
    </TeacherDialog>
  </div>
</template>

<style scoped>
.gradebook-page { display: grid; grid-template-columns: minmax(0, 1fr); gap: 16px; min-width: 0; color: var(--ta-ink, #222a29); container: gb / inline-size; }
.gradebook-page button { cursor: pointer; }
.gradebook-page button:disabled { cursor: not-allowed; }
.gb-page-head { margin-bottom: 2px; align-items: flex-start; }
.gb-page-heading { min-width: 0; }
.gb-page-title { font: 600 32px/1.22 var(--ta-title-font, Georgia, "Noto Serif SC", serif); color: #202827; margin: 0; }
.gb-page-sub { margin-top: 10px; color: var(--ta-muted, #66706c); font-size: 14px; }
.gb-page-sub .ta-sep { color: #a2aaa6; }
.gb-head-actions { align-items: center; gap: 10px; }
.gb-offering-picker { width: 170px; min-width: 0; }
.gb-offering-picker :deep(.ta-input) { min-height: 37px; padding: 6px 11px; font-size: 14px; }
.gb-export-btn { min-height: 37px; }
.gb-head-actions :deep(.ta-action-menu-anchor) { display: inline-flex; }
.gb-export-btn:disabled { opacity: .55; }

/* 提示条 */
.gb-banner { display: flex; align-items: flex-start; gap: 8px; padding: 10px 14px; border-radius: 4px; font-size: 13px; line-height: 1.6; flex-wrap: wrap; }
.gb-banner .app-icon { flex: none; margin-top: 2px; }
.gb-banner > span { min-width: 0; overflow-wrap: anywhere; }
.gb-banner--error { border-left: 3px solid var(--ta-danger, #a23e33); background: var(--ta-danger-bg, #faeae6); color: #7a3028; }
.gb-banner--success { border-left: 3px solid var(--ta-green, #136548); background: #eef4ef; color: #28483c; }
.gb-banner--success .app-icon { color: var(--ta-green, #136548); }
.gb-banner--warning { border-left: 3px solid #b67b25; background: var(--ta-warm, #fff6df); color: #694817; }
.gb-banner--info { border-left: 3px solid var(--ta-info, #3e6a9a); background: var(--ta-info-bg, #edf3f8); color: #274a70; }
.gb-banner--neutral { border-left: 3px solid #8a938f; background: #f4f5f1; color: #46534f; }

/* 加载与空态 */
.gb-state { display: flex; align-items: flex-start; gap: 12px; padding: 22px 18px; border: 1px solid var(--ta-line, #e1e4df); background: #fff; border-radius: 0; }
.gb-state > .app-icon { color: var(--ta-green, #136548); flex: none; margin-top: 2px; }
.gb-state strong { display: block; font-size: 15px; }
.gb-hint { margin: 0; color: var(--ta-muted, #66706c); font-size: 13px; line-height: 1.6; overflow-wrap: anywhere; }
.gb-hint--warn { color: var(--ta-warn, #9a5a16); }
.gb-spinner .app-icon { animation: gb-spin 1s linear infinite; }
@keyframes gb-spin { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .gb-spinner .app-icon { animation: none; } }

/* 版本栏 */
.gb-versionbar { display: flex; align-items: center; justify-content: space-between; gap: 12px 18px; flex-wrap: wrap; padding: 13px 16px; border-left: 3px solid var(--ta-green, #136548); background: #eef4ef; color: #28483c; }
.gb-versionbar-main { display: grid; gap: 7px; min-width: 0; flex: 1 1 480px; }
.gb-version-pills { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.gb-version-pill { display: inline-flex; align-items: center; min-height: 28px; padding: 3px 10px; border-radius: 4px; font-size: 13px; font-weight: 600; white-space: nowrap; }
.gb-version-pill.is-draft { background: #fff; border: 1px dashed #8fa596; color: #33423e; }
.gb-version-pill.is-official { background: var(--ta-green, #136548); color: #fff; }
.gb-version-pill.is-official.is-empty { background: #fff; border: 1px dashed #b7a17a; color: var(--ta-warn, #9a5a16); }
.gb-version-note { margin: 0; font-size: 13px; line-height: 1.6; color: #2b4a3e; overflow-wrap: anywhere; }
.gb-versionbar-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.gb-versionbar-actions .ta-btn { background: #fff; }

/* 页签栏 */
.gb-viewbar { display: flex; align-items: center; justify-content: space-between; gap: 12px 18px; flex-wrap: wrap; margin-top: 2px; border-bottom: 1px solid var(--ta-line-strong, #cfd5cf); }
.gb-tabs { border-bottom: 0; gap: 30px; flex: 1 1 auto; min-width: 0; }
.gb-tab { min-height: 42px; font-size: 15px; flex: none; }
.gb-tab .ta-tab-arrow { display: none; }
.gb-tab.is-active { font-weight: 600; }
.gb-tab-count { display: inline-flex; align-items: center; justify-content: center; min-width: 20px; height: 18px; padding: 0 5px; border-radius: 9px; background: var(--ta-warm, #fff6df); color: var(--ta-warn, #9a5a16); font-family: var(--ta-mono, Consolas, monospace); font-size: 11px; font-weight: 600; }
.gb-tab-dot { width: 6px; height: 6px; border-radius: 50%; background: #b67b25; }
.gb-refresh { white-space: nowrap; min-height: 36px; font-size: 14px; }
.gb-refresh:disabled { opacity: .5; cursor: not-allowed; }

/* 卡片骨架 */
.gb-card { min-width: 0; background: #fff; }
.gb-sheet { border: 0; border-radius: 0; }
.gb-sheet .gb-card-head { padding: 10px 0 0; min-height: 0; border-bottom: 0; align-items: flex-end; }
.gb-sheet .gb-card-title h2 { font: 600 20px/1.35 var(--ta-title-font, Georgia, "Noto Serif SC", serif); margin: 0; }
.gb-sheet .gb-card-head .gb-hint { margin-top: 3px; }
.gb-card-head { display: flex; align-items: center; justify-content: space-between; gap: 16px; min-height: 60px; padding: 0 0 12px; border-bottom: 1px solid var(--ta-line, #e1e4df); flex-wrap: wrap; }
.gb-card-title { display: grid; gap: 4px; min-width: 0; }
.gb-card-title h2 { font: 600 22px/1.3 var(--ta-title-font, Georgia, "Noto Serif SC", serif); margin: 0; color: #202827; }
.gb-card-meta { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.gb-card-body { display: grid; gap: 14px; padding: 16px 0 0; }

/* 待处理条 */
.gb-workqueue { display: flex; align-items: center; gap: 8px 14px; flex-wrap: wrap; padding: 14px 0 10px; }
.gb-workqueue-title { display: flex; align-items: baseline; gap: 6px; flex-wrap: wrap; font-size: 16px; font-weight: 600; color: #202827; }
.gb-workqueue-title strong { font-family: var(--ta-mono, Consolas, monospace); font-size: 19px; font-variant-numeric: tabular-nums; color: #202827; }
.gb-workqueue-title .app-icon { align-self: center; color: var(--ta-green, #136548); }
.gb-workqueue-sep { color: #a2aaa6; font-weight: 400; }
.gb-workqueue > .gb-hint { flex: 1 1 360px; min-width: 200px; }
.gb-workqueue-go { margin-left: auto; flex: none; }
.gb-workqueue.is-empty { border-bottom: 1px solid var(--ta-line, #e1e4df); padding-bottom: 12px; }

/* 工具行 */
.gb-sheet-tools { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; padding: 2px 0 10px; }
.gb-filter-select { width: 210px; max-width: 100%; }
.gb-filter-select.gb-filter-column { width: 190px; }
.gb-filter-select :deep(.ta-input) { min-height: 38px; padding: 7px 11px; font-size: 13px; }
.gb-sheet-search { position: relative; display: flex; align-items: center; margin-left: auto; flex: 0 1 250px; min-width: 170px; }
.gb-sheet-search > .app-icon { position: absolute; left: 11px; color: var(--ta-muted, #66706c); pointer-events: none; }
.gb-sheet-search .ta-input { min-height: 38px; padding: 7px 32px 7px 33px; font-size: 13px; }
.gb-sheet-search .clear { position: absolute; right: 4px; display: grid; place-items: center; width: 28px; height: 28px; border: 0; border-radius: 4px; background: transparent; color: var(--ta-muted, #66706c); }
.gb-sheet-search .clear:hover { background: #f0f2ed; }
.gb-clear-filters { flex: none; font-size: 13px; }
.gb-sheet-count { color: var(--ta-muted, #66706c); font-family: var(--ta-mono, Consolas, monospace); font-size: 12px; white-space: nowrap; }
.gb-status-strip { display: flex; align-items: center; gap: 6px 8px; flex-wrap: wrap; padding: 0 0 12px; border-bottom: 1px solid var(--ta-line, #e1e4df); }
.gb-status-label { color: var(--ta-muted, #66706c); font-size: 12px; margin-right: 2px; }
.gb-status-label small { font-size: 11px; color: #8a938f; }
.gb-status-chip { display: inline-flex; align-items: center; gap: 5px; min-height: 28px; padding: 2px 9px; border: 1px solid var(--ta-line, #e1e4df); border-radius: 14px; background: #fff; color: #46534f; font-size: 12px; }
.gb-status-chip:hover { border-color: #8f9e96; color: var(--ta-green, #136548); }
.gb-status-chip.active { border-color: var(--ta-green, #136548); background: var(--ta-selected, #e1ebe3); color: var(--ta-green, #136548); font-weight: 500; }
.gb-chip-count { padding: 0 4px; border-radius: 3px; background: #f0f2ed; color: var(--ta-muted, #66706c); font-family: var(--ta-mono, Consolas, monospace); font-size: 11px; }
.gb-status-chip.active .gb-chip-count { background: #fff; color: var(--ta-green, #136548); }
.gb-status-note { color: var(--ta-muted, #66706c); font-size: 12px; }

/* 成绩表 */
.gb-sheet-notes { display: grid; gap: 8px; padding: 10px 0 0; }
.gb-callout { display: flex; align-items: flex-start; gap: 8px; margin: 0; padding: 10px 12px; border: 1px solid #e9d8b4; border-radius: 4px; background: var(--ta-warm, #fff6df); color: #694817; font-size: 13px; line-height: 1.6; }
.gb-callout .app-icon { flex: none; margin-top: 2px; color: var(--ta-warn, #9a5a16); }
.gb-callout span, .gb-callout div { min-width: 0; overflow-wrap: anywhere; }
.gb-callout ul { margin: 5px 0 0; padding-left: 18px; }
.gb-callout--ok { border-color: #b9d4c2; background: #eef4ef; color: #28483c; }
.gb-callout--ok .app-icon { color: var(--ta-green, #136548); }
.gb-sheet-empty { display: flex; align-items: flex-start; gap: 12px; padding: 30px 6px 34px; }
.gb-sheet-empty > .app-icon { flex: none; margin-top: 1px; color: #8a938f; }
.gb-sheet-empty div { display: grid; gap: 6px; justify-items: start; }
.gb-sheet-empty strong { font-size: 15px; }
.student-total { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.student-total > div { display: grid; gap: 4px; padding: 14px 16px; border: 1px solid var(--ta-line, #e1e4df); border-radius: 4px; background: #f7f7f3; }
.student-total > div.is-primary { border-color: #b9d4c2; background: #eef4ef; }
.student-total span { font-size: 13px; color: var(--ta-muted, #66706c); }
.student-total strong { font-family: var(--ta-mono, Consolas, monospace); font-size: 26px; line-height: 1.1; color: var(--ta-ink, #222a29); }
.student-total .is-primary strong { color: var(--ta-green, #136548); }
.student-total small { color: var(--ta-muted, #66706c); font-size: 12px; }

.grade-table-scroll { max-width: 100%; max-height: min(64vh, 720px); overflow-x: auto; overflow-y: auto; overscroll-behavior: contain; scrollbar-gutter: stable; border-top: 1px solid var(--ta-line-strong, #cfd5cf); }
.gb-table { width: 100%; min-width: 640px; table-layout: auto; border-collapse: separate; border-spacing: 0; font-size: 14px; }
.gb-table th, .gb-table td { min-width: 0; padding: 10px 12px; text-align: left; vertical-align: middle; white-space: nowrap; border-bottom: 1px solid var(--ta-line, #e1e4df); }
.gb-table thead th { position: sticky; top: 0; z-index: 2; height: 42px; padding: 0 12px; background: #f6f6f2; border-bottom: 1px solid var(--ta-line-strong, #cfd5cf); color: #37433f; font-size: 13px; font-weight: 500; }
.gb-table tbody tr:hover td { background: #fafaf7; }
.gb-table tbody tr:last-child td { border-bottom: 0; }
.gb-table th.gb-student-cell { width: 20%; min-width: 150px; }
.gb-student-cell { background: #fff; }
.gb-student-name { display: block; width: 100%; min-width: 0; overflow: hidden; text-overflow: ellipsis; font-size: 15px; font-weight: 600; color: #202827; }
.gb-student-no { display: block; margin-top: 2px; width: 100%; min-width: 0; overflow: hidden; text-overflow: ellipsis; font-family: var(--ta-mono, Consolas, monospace); font-size: 12px; color: var(--ta-muted, #66706c); }
.gb-col-score, .gb-score-cell, .gb-total-cell { text-align: right !important; }
.gb-col-title { display: block; width: 100%; overflow: hidden; text-overflow: ellipsis; color: #202827; font-weight: 500; }
.gb-col-source { display: block; margin-top: 2px; overflow: hidden; text-overflow: ellipsis; font-size: 11px; font-weight: 400; color: var(--ta-muted, #66706c); }
.gb-category-cell { font-variant-numeric: tabular-nums; }
.gb-score { display: inline-block; font-family: var(--ta-mono, Consolas, monospace); font-size: 14px; font-weight: 600; font-variant-numeric: tabular-nums; color: var(--ta-ink, #222a29); }
.gb-score.is-pending, .gb-score.is-missing, .gb-score.is-exempt, .gb-score.is-source-pending, .gb-score.is-override, .gb-score.is-not-assigned { display: inline-flex; align-items: center; padding: 2px 7px; border-radius: 4px; font-family: var(--ta-body-font, "Microsoft YaHei", sans-serif); font-size: 12.5px; font-weight: 500; }
.gb-score.is-pending { color: var(--ta-warn, #9a5a16); background: var(--ta-warm, #fff6df); }
.gb-score.is-missing { color: var(--ta-danger, #a23e33); background: var(--ta-danger-bg, #faeae6); }
.gb-score.is-exempt { color: #2e5f8f; background: var(--ta-info-bg, #edf3f8); }
.gb-score.is-source-pending { color: #2e5f8f; background: var(--ta-info-bg, #edf3f8); }
.gb-score.is-not-assigned { color: #46534f; background: #eef0ec; }
.gb-score.is-override { color: var(--ta-green, #136548); background: var(--ta-selected, #e1ebe3); }
.gb-score.is-empty { color: #8a938f; }
.gb-score-cell.is-clickable { cursor: default; }
.gb-score-button { display: inline-flex; flex-direction: column; align-items: flex-end; gap: 2px; padding: 0; border: 0; border-radius: 4px; background: transparent; color: inherit; font: inherit; text-align: right; }
.gb-score-button:hover .gb-score { color: var(--ta-green, #136548); text-decoration: underline; }
.gb-cell-hint { display: block; max-width: 100%; margin: 2px 0 0 auto; overflow: hidden; text-overflow: ellipsis; color: var(--ta-muted, #66706c); font-size: 11px; }
.gb-total-cell { font-family: var(--ta-mono, Consolas, monospace); font-variant-numeric: tabular-nums; }
.gb-overall-head, .gb-overall-cell { width: 156px; min-width: 136px; }
.gb-overall-cell .gb-final-score { display: block; font-size: 15px; font-weight: 700; color: #202827; }
.gb-overall-cell .gb-final-score.is-pending { color: var(--ta-warn, #9a5a16); font-family: var(--ta-body-font, "Microsoft YaHei", sans-serif); font-size: 13px; font-weight: 500; white-space: normal; }
.gb-row-state { display: inline-flex; align-items: center; margin-top: 3px; padding: 1px 6px; border-radius: 3px; font-family: var(--ta-body-font, "Microsoft YaHei", sans-serif); font-size: 11px; font-weight: 500; white-space: nowrap; }
.gb-row-state.is-ready { color: var(--ta-green, #136548); background: var(--ta-selected, #e1ebe3); }
.gb-row-state.is-pending { color: var(--ta-warn, #9a5a16); background: var(--ta-warm, #fff6df); }
.gb-overall-cell .gb-time-cell { display: block; margin-top: 3px; font-family: var(--ta-mono, Consolas, monospace); font-size: 11px; color: #596862; }
.gb-overall-cell .adjustment-reason { display: block; max-width: 100%; margin-top: 2px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--ta-muted, #66706c); font-family: var(--ta-body-font, "Microsoft YaHei", sans-serif); font-size: 11px; font-weight: 400; }
.gb-action-cell { width: 126px; white-space: nowrap; }
.gb-row-actions { display: flex; align-items: center; justify-content: flex-end; gap: 12px; }
.gb-row-action { font-size: 13px; white-space: nowrap; }
.gb-table-footer { display: flex; align-items: center; justify-content: space-between; gap: 8px 16px; flex-wrap: wrap; padding: 12px 0 0; border-top: 1px solid var(--ta-line, #e1e4df); color: var(--ta-muted, #66706c); font-size: 12px; }
.gb-total-count { color: #37433f; font-size: 13px; }
.gb-skeleton-row { height: 40px; margin: 8px 0; border-radius: 4px; background: linear-gradient(90deg, #f0f2ed, #f7f8f5, #f0f2ed); background-size: 200% 100%; animation: gb-skeleton 1.2s ease-in-out infinite; }
@keyframes gb-skeleton { 0% { background-position: 200% 0; } 100% { background-position: -200% 0; } }

/* 计分设置 */
.gb-config { padding: 0; }
.gb-config-form { display: grid; gap: 14px; padding: 16px 0 0; }
.gb-config-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 10px 16px; flex-wrap: wrap; }
.gb-total { display: flex; align-items: baseline; gap: 8px; flex-wrap: wrap; margin-right: auto; }
.gb-total-label { font-size: 16px; font-weight: 600; color: #202827; }
.gb-total-label.is-warn { color: var(--ta-warn, #9a5a16); }
.gb-category-list { display: grid; border-top: 1px solid var(--ta-line-strong, #cfd5cf); }
.category-editor { background: #fff; border-bottom: 1px solid var(--ta-line, #e1e4df); }
.gradebook-page label { display: grid; gap: 5px; min-width: 0; font-size: 13px; font-weight: 500; color: var(--ta-ink, #222a29); }
.gradebook-page .ta-input, .gradebook-page .ta-select, .gradebook-page .ta-textarea { width: 100%; min-width: 0; font-weight: 400; }
.column-summary { display: flex; align-items: center; gap: 12px 18px; min-height: 52px; padding: 10px 6px; cursor: pointer; list-style: none; font-size: 14px; }
.column-summary::-webkit-details-marker { display: none; }
.column-summary:hover { background: #fafaf7; }
.column-summary:focus-visible { outline: 2px solid var(--ta-green, #136548); outline-offset: -2px; }
.category-index { flex: none; min-width: 28px; color: var(--ta-muted, #66706c); font-family: var(--ta-mono, Consolas, monospace); font-size: 12px; }
.category-summary-title { flex: 1 1 160px; min-width: 0; font-weight: 600; color: #202827; overflow-wrap: anywhere; }
.category-summary-weight { flex: 0 0 70px; font-family: var(--ta-mono, Consolas, monospace); font-size: 14px; font-weight: 600; color: #202827; }
.category-summary-count { flex: 1 1 150px; min-width: 0; color: var(--ta-muted, #66706c); font-size: 13px; }
.column-summary-toggle { display: inline-flex; align-items: center; gap: 4px; flex: none; margin-left: auto; color: var(--ta-green, #136548); font-size: 13px; font-weight: 500; }
.column-chevron { display: inline-flex; transition: transform .15s; }
.column-details[open] .column-chevron { transform: rotate(180deg); }
.category-body { display: grid; gap: 12px; padding: 4px 6px 16px; }
.category-heading { display: grid; grid-template-columns: minmax(180px, 2fr) minmax(110px, .7fr) minmax(190px, 1.1fr) auto; align-items: end; gap: 12px; padding: 12px; border: 1px solid var(--ta-line, #e1e4df); border-radius: 4px; background: #fbfbf9; }
.category-heading .category-remove { align-self: end; }
.column-list { display: grid; border: 1px solid var(--ta-line, #e1e4df); border-radius: 4px; overflow: hidden; }
.column-list-head { display: none; }
.column-editor { display: flex; flex-wrap: wrap; align-items: flex-end; gap: 10px 12px; padding: 12px; background: #fff; }
.column-editor + .column-editor { border-top: 1px solid var(--ta-line, #e1e4df); }
.column-editor label { flex: 1 1 150px; }
.column-editor .column-title-field { flex: 1.4 1 170px; }
.column-editor .column-source-field { flex: 1 1 140px; }
.column-editor .btn, .column-editor .column-remove { flex: none; align-self: flex-end; padding-bottom: 9px; }
.column-editor .column-remove:disabled { opacity: .45; cursor: not-allowed; }
.column-editor small { flex-basis: 100%; font-size: 12px; line-height: 1.55; }
.equal-field { display: grid; gap: 5px; flex: 1 1 150px; min-width: 0; }
.equal-label { font-size: 13px; font-weight: 500; color: var(--ta-ink, #222a29); }
.equal-note { display: inline-flex; align-items: center; min-height: 40px; padding: 0 10px; border: 1px dashed var(--ta-line-strong, #cfd5cf); border-radius: 4px; background: #fbfbf9; color: var(--ta-muted, #66706c); font-size: 13px; }
.pending-note { color: var(--ta-warn, #9a5a16); }
.category-foot { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; padding: 4px 2px 0; }
.category-foot .ta-btn { margin-left: auto; }
.gb-subtotal { font-family: var(--ta-mono, Consolas, monospace); font-size: 13px; font-weight: 600; color: var(--ta-ink, #222a29); }
.gb-subtotal.gb-hint--warn { color: var(--ta-warn, #9a5a16); }
.gb-config-footer { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; padding-top: 14px; border-top: 1px solid var(--ta-line, #e1e4df); }
.gb-config-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.gb-restore { margin: 0 0 6px; padding: 0; border: 0; }
.gb-restore > summary { list-style: none; cursor: pointer; display: inline-flex; min-height: 36px; align-items: center; }
.gb-restore > summary::-webkit-details-marker { display: none; }
.gb-restore-body { display: grid; gap: 12px; margin-top: 8px; padding: 14px; border: 1px dashed var(--ta-line-strong, #cfd5cf); border-radius: 4px; background: #f7f7f3; }
.gb-restore h3 { margin: 0; font-size: 15px; }
.gb-restore-controls { display: flex; align-items: flex-end; gap: 10px; flex-wrap: wrap; }
.gb-restore-controls label { flex: 1 1 280px; max-width: 520px; }
.gb-restore-controls .ta-btn { flex: none; }

/* 发布与历史 */
.gb-publish-stack { display: grid; grid-template-columns: minmax(0, 1.45fr) minmax(280px, .85fr); gap: 34px; align-items: start; min-width: 0; padding-top: 6px; }
.gb-publish { border: 0; background: #fff; }
.gb-publish .gb-card-head { padding-top: 10px; border-bottom: 0; align-items: flex-start; }
.gb-publish .gb-card-title { gap: 6px; }
.gb-publish .gb-card-body { padding-top: 4px; }
.eyebrow { margin: 0; color: var(--ta-muted, #66706c); font-size: 12px; letter-spacing: .04em; }
.gb-publish-blocked { display: block; }
.gb-publish-history-note { display: flex; align-items: flex-start; gap: 8px; flex-wrap: wrap; }
.gb-publish-history-note .app-icon { flex: none; margin-top: 2px; }
.gb-blocker-groups { display: grid; border-top: 1px solid var(--ta-line, #e1e4df); border-bottom: 1px solid var(--ta-line, #e1e4df); }
.gb-blocker-group { display: flex; align-items: center; justify-content: space-between; gap: 14px; padding: 12px 0; }
.gb-blocker-group + .gb-blocker-group { border-top: 1px solid var(--ta-line, #e1e4df); }
.gb-blocker-copy { display: grid; gap: 3px; min-width: 0; }
.gb-blocker-copy strong { font-size: 15px; font-weight: 600; color: #202827; }
.gb-blocker-copy strong .ta-mono { margin-left: 6px; font-weight: 500; color: var(--ta-muted, #66706c); font-size: 13px; }
.gb-blocker-jump { flex: none; white-space: nowrap; font-size: 14px; }
.gb-blocker-list { margin: 0; font-size: 13px; }
.gb-blocker-list summary { cursor: pointer; color: var(--ta-green, #136548); font-weight: 500; min-height: 32px; display: inline-flex; align-items: center; }
.gb-blocker-list ul { display: grid; gap: 6px; margin: 6px 0 8px; padding: 0; list-style: none; }
.gb-blocker-list li { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; padding: 7px 10px; border: 1px solid var(--ta-line, #e1e4df); border-radius: 4px; background: #fbfbf9; }
.gb-blocker-item-text { min-width: 0; overflow-wrap: anywhere; line-height: 1.55; }
.gb-blocker-list li .ta-link { flex: none; font-size: 13px; }
.gb-checklist { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 6px 16px; margin: 0; padding: 0; list-style: none; }
.gb-checklist li { display: flex; align-items: center; gap: 8px; min-width: 0; padding: 7px 0; border-bottom: 1px solid var(--ta-line, #e1e4df); color: var(--ta-muted, #66706c); font-size: 13px; }
.gb-checklist li .app-icon { color: #b67b25; flex: none; }
.gb-checklist li .ta-link { flex: none; white-space: nowrap; }
.gb-checklist li.ok { color: #202827; }
.gb-checklist li.ok .app-icon { color: var(--ta-green, #136548); }
.gb-form { display: grid; gap: 10px; }
.gb-publish-form { display: grid; gap: 10px; }
.gb-publish-form label { display: grid; gap: 6px; font-size: 13px; font-weight: 500; color: var(--ta-ink, #222a29); }
.gb-publish-submit { justify-self: start; min-width: 132px; }
.gb-publish-disabled-reason { margin-top: 0; }
.gb-archive { margin-top: 6px; padding-top: 12px; border-top: 1px solid var(--ta-line, #e1e4df); }
.gb-archive summary { color: #202827; font-weight: 600; cursor: pointer; min-height: 32px; display: inline-flex; align-items: center; }
.gb-archive .gb-hint { margin: 4px 0 10px; }
.gb-archive-submit { justify-self: start; }
.gb-archive-form { display: flex; flex-wrap: wrap; align-items: flex-end; gap: 10px; }
.gb-archive-form label { flex: 1 1 240px; }
.gb-archive-form .ta-btn { flex: none; }
.gb-versions-aside { display: grid; gap: 14px; min-width: 0; padding-left: 30px; border-left: 1px solid var(--ta-line, #e1e4df); }
.gb-aside-heading h2 { margin: 8px 0 6px; font: 600 20px/1.35 var(--ta-title-font, Georgia, "Noto Serif SC", serif); color: #202827; }
.gb-versions-body { display: grid; gap: 10px; }
.snapshot-list { display: grid; gap: 0; margin: 0; padding: 0; list-style: none; }
.snapshot-list li { display: grid; gap: 5px; padding: 12px 0; border-bottom: 1px solid var(--ta-line, #e1e4df); }
.snapshot-list li.is-current { background: #f7faf7; margin-inline: -8px; padding-inline: 8px; }
.snapshot-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.snapshot-button { display: inline-flex; align-items: baseline; gap: 8px; flex-wrap: wrap; padding: 2px 0; border: 0; background: transparent; color: inherit; text-align: left; }
.snapshot-button:hover .snapshot-main { color: var(--ta-green, #136548); text-decoration: underline; }
.snapshot-main { font-size: 15px; font-weight: 600; color: #202827; }
.snapshot-time { color: var(--ta-muted, #66706c); font-family: var(--ta-mono, Consolas, monospace); font-size: 11px; }
.snapshot-reason { margin: 0; color: var(--ta-muted, #66706c); font-size: 13px; line-height: 1.55; overflow-wrap: anywhere; }
.snapshot-actions { display: flex; align-items: center; gap: 14px; }
.snapshot-export { font-size: 13px; }
.snapshot-export:disabled { opacity: .45; cursor: not-allowed; }
.gb-archive-note { display: grid; gap: 4px; padding-top: 10px; border-top: 1px solid var(--ta-line, #e1e4df); }
.gb-archive-note h3 { margin: 0; font-size: 14px; font-weight: 600; color: #202827; }
.gb-versions { border: 0; }
.gb-versions .gb-card-head { border-bottom: 0; }

/* 调分 / 预览 / 差异弹窗 */
.gb-adjust { display: grid; gap: 12px; }
.gb-adjust-form { display: grid; gap: 12px; }
.gb-adjust-grid { display: flex; flex-wrap: wrap; align-items: flex-end; gap: 12px; }
.gb-adjust-grid label { flex: 1 1 180px; }
.gb-adjust-grid .is-wide { flex-basis: 100%; }
.gb-preview { display: grid; gap: 12px; }
.gb-preview-facts { display: grid; gap: 8px; margin: 0; }
.gb-preview-facts > div { display: grid; grid-template-columns: 74px minmax(0, 1fr); gap: 10px; font-size: 13px; line-height: 1.65; }
.gb-preview-facts dt { color: var(--ta-muted, #66706c); }
.gb-preview-facts dd { margin: 0; color: #202827; overflow-wrap: anywhere; }
.gb-diff { display: grid; gap: 10px; }
.gb-diff-list { display: grid; gap: 8px; margin: 0; padding: 0; list-style: none; }
.gb-diff-list > li { display: grid; gap: 4px; padding: 9px 10px; border: 1px solid var(--ta-line, #e1e4df); border-radius: 4px; background: #fbfbf9; }
.gb-diff-list strong { font-size: 13px; }
.gb-diff-list strong small { color: var(--ta-muted, #66706c); font-family: var(--ta-mono, Consolas, monospace); font-weight: 400; }
.gb-diff-list ul { margin: 0; padding-left: 18px; font-size: 12.5px; line-height: 1.6; color: #37433f; }
.gb-leave-list { margin: 0; padding-left: 20px; font-size: 13px; line-height: 1.8; }

/* 响应式：窄屏表格转分组卡片，末列不遮挡 */
@container gb (max-width: 880px) {
  .gb-table:not(.gb-student-grade-table), .gb-table:not(.gb-student-grade-table) tbody { display: block; width: 100%; min-width: 0; }
  .gb-table:not(.gb-student-grade-table) thead { display: none; }
  .gb-table:not(.gb-student-grade-table) tbody tr { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px 16px; padding: 14px 4px; border-bottom: 1px solid var(--ta-line, #e1e4df); }
  .gb-table:not(.gb-student-grade-table) tbody tr:last-child { border-bottom: 0; }
  .gb-table:not(.gb-student-grade-table) td { display: block; width: auto; min-width: 0; height: auto; min-height: 42px; padding: 0; border: 0; white-space: normal; text-align: left !important; }
  .gb-table:not(.gb-student-grade-table) .gb-student-cell { grid-column: 1 / -1; }
  .gb-table:not(.gb-student-grade-table) .gb-col-source { display: none; }
  .gb-table:not(.gb-student-grade-table) td::before { content: attr(data-label); display: block; margin-bottom: 4px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--ta-muted, #66706c); font-family: var(--ta-body-font, "Microsoft YaHei", sans-serif); font-size: 12px; font-weight: 500; }
  .gb-table:not(.gb-student-grade-table) .gb-student-cell::before { display: none; }
  .gb-table:not(.gb-student-grade-table) .gb-score-button { align-items: flex-start; text-align: left; }
  .gb-table:not(.gb-student-grade-table) .gb-cell-hint { margin-left: 0; }
  .gb-table:not(.gb-student-grade-table) .gb-overall-cell, .gb-table:not(.gb-student-grade-table) .gb-action-cell { grid-column: 1 / -1; }
  .gb-table:not(.gb-student-grade-table) .gb-row-actions { justify-content: flex-start; gap: 20px; }
  .grade-table-scroll { max-height: none; overflow: visible; border-top: 0; }
  .gb-student-grade-scroll { overflow-x: auto; }
}
@container gb (max-width: 720px) {
  /* Keep actions on their own row when the gradebook itself is narrow, even on tablets. */
  .gb-page-head { flex-direction: column; align-items: stretch; }
  .gb-tabs { flex-wrap: wrap; gap: 0 14px; }
  .gb-page-title { font-size: 27px; }
  .gb-head-actions { justify-content: flex-start; width: 100%; }
  .gb-offering-picker { flex: 1 1 150px; }
  .gb-publish-stack { grid-template-columns: minmax(0, 1fr); gap: 22px; }
  .gb-versions-aside { padding-left: 0; border-left: 0; padding-top: 16px; border-top: 1px solid var(--ta-line, #e1e4df); }
  .gb-sheet-search { margin-left: 0; flex: 1 1 100%; }
  .gb-filter-select, .gb-filter-select.gb-filter-column { width: auto; flex: 1 1 140px; }
  .gb-workqueue-go { width: 100%; margin-left: 0; justify-content: center; }
  .category-heading { grid-template-columns: minmax(0, 1fr); align-items: stretch; }
  .category-summary-count { flex-basis: 100%; order: 5; }
  .column-summary { flex-wrap: wrap; gap: 4px 12px; }
  .column-summary-toggle { margin-left: auto; }
  .column-editor label, .column-editor .column-title-field, .column-editor .column-source-field { flex-basis: 100%; }
  .column-editor .column-remove { padding-bottom: 0; }
  .gb-restore-controls { align-items: stretch; }
  .gb-restore-controls label { flex-basis: 100%; max-width: none; }
  .gb-restore-controls .ta-btn { width: 100%; justify-content: center; }
  .gb-config-footer { align-items: stretch; }
  .gb-config-actions { width: 100%; }
  .gb-config-actions .ta-btn { flex: 1; }
  .gb-checklist { grid-template-columns: minmax(0, 1fr); }
  .student-total { grid-template-columns: 1fr; }
  .gb-table-footer { align-items: flex-start; flex-direction: column; gap: 2px; }
}
@media (max-width: 720px) {
  .gb-publish-stack { grid-template-columns: minmax(0, 1fr); gap: 22px; }
  .gb-versions-aside { padding-left: 0; border-left: 0; padding-top: 16px; border-top: 1px solid var(--ta-line, #e1e4df); }
  .gb-page-sub { font-size: 13px; }
}
</style>
