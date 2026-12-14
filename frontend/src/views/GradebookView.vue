<script setup>
import { randomUuid } from '../utils/randomUuid.js'
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { vDialogFocus } from '../directives/dialogFocus.js'
import ConfirmDialog from '../components/ui/ConfirmDialog.vue'
import AppIcon from '../components/ui/AppIcon.vue'
import GradebookEntryDrawer from '../components/teacher/gradebook/GradebookEntryDrawer.vue'
import { useAuthStore } from '../stores/auth.js'
import { gradebookAPI } from '../api/gradebook.js'
import { downloadBlob, errorMessage } from '../api/accountManagement.js'
import { formatDateTime } from '../utils/format.js'
import {
  PENDING_ISSUES, SOURCE_KIND_LABELS, cellHint, cellIssue, cellLabel, cellTone, formatWeight,
  gradeChoices, gradeChoiceDisplay, sourceLabel,
} from '../utils/gradebook.js'

const route = useRoute()
const router = useRouter()
const props = defineProps({ courseId: { type: [String, Number], default: null } })
const auth = useAuthStore()
const isStudent = computed(() => auth.user?.role === 'student')

const offerings = ref([])
const offeringId = ref('')
const data = ref(null)
const config = ref([])
const history = ref([])
const viewing = ref(null)
const selectedStudent = ref(null)
const entryFocusKey = ref('')
const adjustmentOpen = ref(false)
const adjustmentStudent = ref('')
const adjustmentScore = ref('')
const adjustmentReason = ref('')
const busy = ref(false)
const loading = ref(false)
const draftLoading = ref(false)
const error = ref('')
const message = ref('')
const publishReason = ref('')
const archiveReason = ref('')
const restoreReason = ref('')
const restoreConfirm = ref(false)
const refreshConfirm = ref(false)
const switchConfirm = ref(false)
const pendingOffering = ref('')
const view = ref('sheet')
const search = ref('')
const issueFilter = ref('')
const choiceFilter = ref('')
const onlyPending = ref(false)
const expandedCategories = ref({})
const exportingSnapshot = ref('')

let requestVersion = 0
let pageActive = true
let snapshotRequestVersion = 0
let requestedSnapshotId = null
let configOfferingId = null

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
const choices = computed(() => gradeChoices(shownConfig.value))
const selectedChoiceKey = computed({
  get: () => choices.value.find(choice => choice.key === choiceFilter.value)?.key
    || choices.value.find(choice => choice.category.title === '平时成绩')?.key
    || choices.value.find(choice => choice.category.key === 'regular')?.key
    || choices.value[0]?.key || '',
  set: value => { choiceFilter.value = value },
})
const activeChoice = computed(() => choices.value.find(choice => choice.key === selectedChoiceKey.value) || null)
const visibleColumns = computed(() => isStudent.value ? columns.value : (activeChoice.value?.columns || []))
const rows = computed(() => {
  if (viewing.value || isStudent.value) return currentSnapshot.value?.payload?.rows || []
  if (data.value?.draft) return data.value.draft.rows || []
  if (readOnly.value && data.value?.snapshot) return data.value.snapshot.payload?.rows || []
  return []
})
const rosterCount = computed(() => data.value?.roster_count ?? (data.value?.draft ? rows.value.length : null))
const draftReady = computed(() => isStudent.value || Boolean(viewing.value) || readOnly.value || Boolean(data.value?.draft))
const weightTotalRaw = computed(() => config.value.reduce((sum, item) => sum + Number(item.weight || 0), 0))
const weightTotal = computed(() => formatWeight(weightTotalRaw.value))
const blockers = computed(() => data.value?.draft?.blockers || [])
const canEditSheet = computed(() => !isStudent.value && !readOnly.value && !viewing.value && Boolean(data.value?.draft))
const savedConfig = computed(() => normalizeLoadedConfig(data.value?.config))
const configDirty = computed(() => !isStudent.value && data.value
  && JSON.stringify(canonicalConfig(config.value)) !== JSON.stringify(canonicalConfig(savedConfig.value)))
const canPublish = computed(() => !readOnly.value && !viewing.value && Boolean(data.value?.draft?.preview_hash)
  && rows.value.length > 0 && blockers.value.length === 0 && !configDirty.value)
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
const pendingCellCount = computed(() => Object.values(rowMeta.value).reduce((sum, item) => sum + item.pending, 0))
const visiblePendingCount = computed(() => rows.value.reduce((total, student) => total
  + visibleColumns.value.filter(column => PENDING_ISSUES.includes(cellIssue(student.cells?.[column.key], column))).length, 0))
const pendingStudentCount = computed(() => Object.values(rowMeta.value).filter(item => item.pending > 0).length)
const readyStudentCount = computed(() => Object.values(rowMeta.value).filter(item => item.ready).length)
const pendingMetric = computed(() => (data.value?.draft ? pendingCellCount.value : '—'))

const ISSUE_ORDER = [
  ['manual', '人工待录入'],
  ['not_assigned', '未安排'],
  ['missing_pending', '缺交待确认'],
  ['source_pending', '来源未就绪'],
  ['pending', '待评分'],
  ['missing', '已记缺交'],
  ['exempt', '免修'],
]
const issueOptions = computed(() => {
  const counts = {}
  for (const student of rows.value) {
    for (const column of visibleColumns.value) {
      const issue = cellIssue(student.cells?.[column.key], column)
      counts[issue] = (counts[issue] || 0) + 1
    }
  }
  return ISSUE_ORDER
    .map(([key, label]) => ({ key, label, count: counts[key] || 0 }))
    .filter(item => item.count > 0)
})

const filteredRows = computed(() => {
  const keyword = search.value.trim().toLocaleLowerCase()
  return rows.value.filter(student => {
    if (keyword) {
      const haystack = `${student.student_no || ''} ${student.student_name || ''}`.toLocaleLowerCase()
      if (!haystack.includes(keyword)) return false
    }
    if (onlyPending.value && !visibleColumns.value.some(column => PENDING_ISSUES.includes(cellIssue(student.cells?.[column.key], column)))) return false
    if (issueFilter.value && !visibleColumns.value.some(column => cellIssue(student.cells?.[column.key], column) === issueFilter.value)) return false
    return true
  })
})
const hasFilters = computed(() => Boolean(search.value.trim() || issueFilter.value || onlyPending.value))
const choiceDisplays = computed(() => Object.fromEntries(rows.value.map(student => [student.student_id, gradeChoiceDisplay(student, activeChoice.value)])))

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
const sheetTitle = computed(() => {
  if (viewing.value) return `历史版本 ${viewing.value.revision}`
  if (isStudent.value) return '我的已发布成绩'
  if (sheetSnapshot.value) return `官方成绩 · 版本 ${sheetSnapshot.value.revision}`
  if (data.value?.draft) return '当前成绩草稿'
  return '成绩明细'
})
const officialMetric = computed(() => viewing.value?.revision ?? data.value?.snapshot?.revision ?? sheetSnapshot.value?.revision ?? '—')
const weightBalanced = computed(() => Math.abs(weightTotalRaw.value - 100) < 0.0001)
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

function offeringLabel(offering) {
  const term = offering.term_name || ''
  const name = offering.class_name || '课程教学班'
  return term && !name.includes(term) ? `${name} · ${term}` : name
}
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
function cellTooltip(cell) {
  return [cell?.message, cell?.source?.reason, cell?.source?.missing_confirmation_reason]
    .filter(Boolean).join('；')
}
function choiceTooltip(choice) {
  if (!choice) return ''
  return `${choice.category.title}占总分 ${formatWeight(choice.category.weight || 0)}%；显示栏目百分制汇总`
}
function rowStatus(student) {
  if (sheetSnapshot.value) return sheetSnapshot.value.kind === 'archive' ? '已归档' : '已发布'
  const meta = rowMeta.value[student.student_id]
  return meta?.pending ? `待处理 · ${meta.pending} 项` : meta?.ready ? '已就绪' : '需处理'
}

function resetEntryState() {
  selectedStudent.value = null
  entryFocusKey.value = ''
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
  if (!route?.path || typeof router?.replace !== 'function') return
  if (String(route.query?.offering_id || '') === String(value || '')) return
  const query = { ...(route.query || {}) }
  if (value) query.offering_id = String(value)
  else delete query.offering_id
  router.replace({ path: route.path, query })?.catch?.(() => {})
}
function clearFilters() {
  search.value = ''
  issueFilter.value = ''
  choiceFilter.value = ''
  onlyPending.value = false
}

async function load({ includeDraft = false } = {}) {
  if (!pageActive) return false
  const current = ++requestVersion
  const selectedOffering = offeringId.value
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
function refresh() {
  if (configDirty.value) { refreshConfirm.value = true; return }
  return load({ includeDraft: Boolean(data.value?.draft) })
}
function confirmRefresh() {
  refreshConfirm.value = false
  return load({ includeDraft: Boolean(data.value?.draft) })
}
function requestOfferingChange(value) {
  const next = String(value || '')
  if (next === offeringId.value) return
  if (configDirty.value) {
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
  offeringId.value = String(value || '')
  view.value = 'sheet'
  syncOfferingQuery(offeringId.value)
  return load()
}
function confirmSwitchOffering() {
  const next = pendingOffering.value
  switchConfirm.value = false
  pendingOffering.value = ''
  void applyOffering(next)
}
function cancelSwitchOffering() {
  switchConfirm.value = false
  pendingOffering.value = ''
}

onMounted(async () => {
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
    offeringId.value = String(selected?.id || offerings.value[0]?.id || '')
    syncOfferingQuery(offeringId.value)
    await load()
  } catch (e) { if (pageActive) error.value = errorMessage(e) }
})
onUnmounted(() => {
  pageActive = false
  requestVersion++
  snapshotRequestVersion++
  document.body.style.overflow = ''
})
watch(adjustmentOpen, open => { document.body.style.overflow = open ? 'hidden' : '' })
watch(() => route.query?.offering_id, value => {
  const requested = String(value || '')
  if (!requested || requested === offeringId.value) return
  const selected = offerings.value.find(item => String(item.id) === requested)
  if (!selected || configDirty.value) return
  void applyOffering(requested)
})
watch(selectedChoiceKey, () => { issueFilter.value = '' })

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

function addCategory() {
  const key = createKey('category')
  config.value.push({ key, title: '新栏目', weight: '0', weight_mode: 'equal', columns: [{ key: createKey('column'), title: '新分项', weight: null, source_kind: 'manual', source_id: null, selection: 'highest' }] })
  expandedCategories.value[key] = true
}
function addColumn(category) {
  category.columns.push({ key: createKey('column'), title: '新分项', weight: null, source_kind: 'manual', source_id: null, selection: 'highest' })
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
function saveConfig() {
  if (configIssues.value.length) {
    error.value = `计分设置还有 ${configIssues.value.length} 项需要修正：${configIssues.value[0]}`
    nextTick(() => document.querySelector('.gb-config .gb-callout--warning')?.scrollIntoView?.({ block: 'center', behavior: 'smooth' }))
    return false
  }
  // 输入框清空得到 ''，与「未分配」null 同义；统一按 null 提交，避免 422。
  const categories = config.value.map(category => ({
    ...category,
    columns: category.columns.map(column => (column.weight === '' ? { ...column, weight: null } : column)),
  }))
  return mutate(() => gradebookAPI.configure(offeringId.value, { expected_revision: data.value.revision, categories }),
    '栏目与比例已保存。成绩仍需审核后发布。', false, { refreshDraft: true }).then(saved => {
    if (saved) {
      choiceFilter.value = ''
      issueFilter.value = ''
      view.value = 'sheet'
    }
    return saved
  })
}
function restoreDefault() {
  return mutate(() => gradebookAPI.restoreDefault(offeringId.value,
    { expected_revision: data.value.revision, reason: restoreReason.value }),
  '已按课程默认模板重建本班栏目与比例，请重新核对分项。', false, { refreshDraft: true }).then(saved => {
    restoreConfirm.value = false
    if (saved) {
      restoreReason.value = ''
      choiceFilter.value = ''
      issueFilter.value = ''
    }
    return saved
  })
}

function firstIssueColumn(student) {
  return columns.value.find(column => ['manual', 'pending', 'missing_pending', 'source_pending', 'empty']
    .includes(cellIssue(student.cells?.[column.key], column)))?.key || ''
}
function openEntry(student, columnKey = '') {
  if (!canEditSheet.value) return
  if (configDirty.value) {
    view.value = 'config'
    error.value = '计分设置尚未保存，请先保存或放弃修改后再录入分项成绩。'
    return
  }
  error.value = ''
  entryFocusKey.value = columnKey || firstIssueColumn(student)
  selectedStudent.value = student
}
function closeEntry() {
  selectedStudent.value = null
  entryFocusKey.value = ''
}
function saveEntries(entries, next = false) {
  const student = selectedStudent.value
  if (!student || !entries.length) return
  const name = student.student_name
  return mutate(() => gradebookAPI.entries(offeringId.value, { expected_revision: data.value.revision, entries }),
    `${name}：已保存 ${entries.length} 项分项草稿；官方成绩版本保持不变。`, false, { closeEntry: true }).then(saved => {
    if (!saved || !next) return saved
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
  adjustmentOpen.value = false
}
function adjust(clear = false) {
  if (!adjustmentStudent.value) { error.value = '请选择需要调分的学生。'; return false }
  if (!adjustmentReason.value.trim()) { error.value = '请填写调分原因。'; return false }
  if (!clear) {
    const score = Number(adjustmentScore.value)
    if (adjustmentScore.value === '' || !Number.isFinite(score) || score < 0 || score > 100) {
      error.value = '请输入 0 至 100 的最终百分制分数。'
      return false
    }
  }
  const student = rows.value.find(item => String(item.student_id) === String(adjustmentStudent.value))
  return mutate(() => gradebookAPI.adjustment(offeringId.value, {
    expected_revision: data.value.revision,
    student_id: Number(adjustmentStudent.value),
    score: clear ? null : Number(adjustmentScore.value),
    reason: adjustmentReason.value,
  }), clear ? `已撤销${student?.student_name || '该学生'}的总成绩调分。` : `${student?.student_name || '该学生'}：总成绩调分已保存到草稿，发布后学生可见。`).then(saved => {
    if (saved) closeAdjustment()
    return saved
  })
}

async function publish(archive = false) {
  if (archive ? !canArchive.value : !canPublish.value) return
  const selectedOffering = offeringId.value
  const reason = archive ? archiveReason : publishReason
  const submittedReason = reason.value
  const saved = await mutate(() => gradebookAPI[archive ? 'archive' : 'publish'](offeringId.value,
    { expected_revision: data.value.revision, expected_preview_hash: archive ? undefined : data.value.draft?.preview_hash,
      reason: reason.value }), archive ? '当前官方成绩已生成独立归档。' : '成绩已发布，学生现在可查看本人版本。', archive)
  if (saved && pageActive && offeringId.value === selectedOffering && reason.value === submittedReason) reason.value = ''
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
    viewing.value = result.data; selectedStudent.value = null; adjustmentOpen.value = false
    clearFilters()
    view.value = 'sheet'
  } catch (e) { if (isCurrent()) error.value = errorMessage(e) }
}
async function exportGrades(format) {
  const snapshot = currentSnapshot.value
  if (!snapshot || !offeringId.value || loading.value) return
  const { id, revision } = snapshot
  const selectedOffering = offeringId.value
  const bookRequest = requestVersion
  const snapshotRequest = snapshotRequestVersion
  const isCurrent = () => isCurrentBook(bookRequest, selectedOffering)
    && snapshotRequest === snapshotRequestVersion && currentSnapshot.value?.id === id
  error.value = ''
  try {
    const result = await gradebookAPI.export(id, format)
    if (isCurrent()) downloadBlob(result.data, `课程成绩-版本${revision}.${format}`)
  } catch (e) { if (isCurrent()) error.value = errorMessage(e) }
}
async function exportVersion(snapshot, format = 'xlsx') {
  if (!snapshot || exportingSnapshot.value) return
  const bookRequest = requestVersion
  const selectedOffering = offeringId.value
  exportingSnapshot.value = snapshot.id
  error.value = ''
  try {
    const result = await gradebookAPI.export(snapshot.id, format)
    if (pageActive && bookRequest === requestVersion && selectedOffering === offeringId.value) {
      downloadBlob(result.data, `课程成绩-版本${snapshot.revision}.${format}`)
    }
  } catch (e) {
    if (pageActive && bookRequest === requestVersion) error.value = errorMessage(e)
  } finally {
    if (exportingSnapshot.value === snapshot.id) exportingSnapshot.value = ''
  }
}

function startWork() {
  onlyPending.value = true
  issueFilter.value = ''
  const target = rows.value.find(student => rowMeta.value[student.student_id]?.pending)
  if (target) openEntry(target)
}
function goToConfig() {
  view.value = 'config'
  nextTick(() => document.querySelector('.gb-config')?.scrollIntoView?.({ block: 'start', behavior: 'smooth' }))
}
function goToPending() {
  view.value = 'sheet'
  startWork()
}
</script>

<template>
  <div class="gradebook-page">
    <section v-if="offerings.length" class="panel gb-context" aria-label="成绩簿上下文">
      <div class="gb-context-bar">
        <div class="gb-context-main">
          <span class="gb-context-mark" aria-hidden="true"><AppIcon name="course" :size="18" /></span>
          <label class="offering-picker">
            <span class="gb-field-label">授课班级 / 学期</span>
            <DsSelect :model-value="offeringId" aria-label="选择成绩所属授课班级" @update:model-value="requestOfferingChange">
              <option value="">请选择授课班级</option>
              <option v-for="offering in offerings" :key="offering.id" :value="String(offering.id)">{{ offeringLabel(offering) }}</option>
            </DsSelect>
          </label>
          <div class="gb-context-meta">
            <span v-if="data">修订 {{ data.revision }}</span>
            <span v-if="chosenOffering?.status === 'archived'" class="badge badge-neutral">已归档班级</span>
          </div>
        </div>
        <div class="gb-context-side">
          <div class="gb-context-status">
            <template v-if="!isStudent && data">
              <span class="badge" :class="data.snapshot ? 'badge-success' : 'badge-neutral'">
                <span class="dot" aria-hidden="true"></span>
                {{ data.snapshot ? '已发布' : '尚未发布' }}
              </span>
              <span v-if="readOnly" class="badge badge-neutral"><AppIcon name="lock" :size="12" />只读</span>
            </template>
            <span v-else-if="isStudent && currentSnapshot" class="badge badge-success">
              <span class="dot" aria-hidden="true"></span>已发布 · 版本 {{ currentSnapshot.revision }}
            </span>
          </div>
          <button type="button" class="btn btn-secondary" :disabled="busy || loading || !offeringId" @click="refresh">
            <AppIcon name="refresh" :size="15" /><span>刷新成绩状态</span>
          </button>
        </div>
      </div>
      <section v-if="!isStudent && data" class="metric-strip gb-metrics" aria-label="成绩簿概览">
        <div class="metric">
          <span class="m-value">{{ rosterCount ?? '—' }}</span>
          <div class="m-copy"><span class="m-label">学生</span><span class="m-sub">当前班级名单</span></div>
        </div>
        <div class="metric" :class="{ warn: pendingCellCount > 0 }">
          <span class="m-value">{{ pendingMetric }}</span>
          <div class="m-copy"><span class="m-label">待处理项</span><span class="m-sub">{{ data?.draft ? `涉及 ${pendingStudentCount} 人` : '汇总后显示' }}</span></div>
        </div>
        <div class="metric">
          <span class="m-value">{{ data?.draft ? readyStudentCount : '—' }}</span>
          <div class="m-copy"><span class="m-label">已就绪学生</span><span class="m-sub">分项成绩完整</span></div>
        </div>
        <div class="metric em">
          <span class="m-value">{{ officialMetric }}</span>
          <div class="m-copy"><span class="m-label">官方版本</span><span class="m-sub">学生当前可见</span></div>
        </div>
      </section>
    </section>

    <div v-if="configDirty && view !== 'config'" class="gb-banner gb-banner--warning">
      <AppIcon name="warning" :size="16" />
      <span>计分设置尚未保存，当前成绩表仍按已保存的栏目计算。</span>
      <button type="button" class="text-action" @click="goToConfig">去保存</button>
      <button type="button" class="text-action" @click="discardConfig">放弃修改</button>
    </div>

    <div v-if="error" role="alert" class="gb-banner gb-banner--error">
      <AppIcon name="warning" :size="16" />
      <span>{{ error }}</span>
    </div>
    <div v-if="message" role="status" class="gb-banner gb-banner--success">
      <AppIcon name="check" :size="16" />
      <span>{{ message }}</span>
    </div>

    <section v-if="loading" class="panel gb-state" role="status">
      <span class="gb-spinner" aria-hidden="true"><AppIcon name="refresh" :size="18" /></span>
      <div>
        <strong>正在加载成绩簿…</strong>
        <p class="gb-hint">正在同步班级名单、栏目草稿与官方版本。</p>
      </div>
    </section>
    <section v-else-if="!offerings.length" class="panel gb-state">
      <AppIcon name="info" :size="18" />
      <div>
        <strong>当前课程暂无可访问的授课班级。</strong>
        <p class="gb-hint">请联系管理员确认你的授课安排或班级归属。</p>
      </div>
    </section>
    <section v-else-if="!offeringId" class="panel gb-state">
      <AppIcon name="info" :size="18" />
      <div>
        <strong>请选择授课班级</strong>
        <p class="gb-hint">选择班级后加载该班名单与成绩草稿。</p>
      </div>
    </section>

    <template v-else-if="data">
      <div v-if="readOnly && !isStudent" class="gb-banner gb-banner--neutral">
        <AppIcon name="lock" :size="16" />
        <span>该授课班级或学期已归档，成绩只读。</span>
      </div>
      <div v-if="viewing && !isStudent" class="gb-banner gb-banner--info">
        <AppIcon name="eye" :size="16" />
        <span>正在查看历史版本，该版本只读。返回当前草稿后才能修改和发布新成绩。</span>
      </div>
      <div v-if="isStudent && !currentSnapshot" class="gb-banner gb-banner--info">
        <AppIcon name="info" :size="16" />
        <span>教师尚未发布本班成绩。发布后将在这里显示你的分项与总成绩。</span>
      </div>

      <div v-if="!isStudent" class="gb-viewbar">
        <div class="segmented" role="tablist" aria-label="成绩管理视图">
          <button id="gb-tab-sheet" type="button" role="tab" aria-controls="gb-tabpanel-sheet"
                  :aria-selected="view === 'sheet'" :class="{ active: view === 'sheet' }" @click="view = 'sheet'">
            <AppIcon name="chart" :size="15" />成绩明细
            <span v-if="pendingCellCount" class="gb-tab-count">{{ pendingCellCount }}</span>
          </button>
          <button v-if="!readOnly && !viewing" id="gb-tab-config" type="button" role="tab" aria-controls="gb-tabpanel-config"
                  :aria-selected="view === 'config'" :class="{ active: view === 'config' }" @click="view = 'config'">
            <AppIcon name="settings" :size="15" />计分设置
            <span v-if="configDirty" class="gb-tab-dot" aria-label="有未保存修改"></span>
          </button>
          <button id="gb-tab-publish" type="button" role="tab" aria-controls="gb-tabpanel-publish"
                  :aria-selected="view === 'publish'" :class="{ active: view === 'publish' }" @click="view = 'publish'">
            <AppIcon name="send" :size="15" />发布与历史
          </button>
        </div>
        <div class="gb-viewbar-actions">
          <button v-if="currentSnapshot" type="button" class="btn btn-secondary btn-sm" :disabled="Boolean(exportingSnapshot)"
                  :title="`导出官方版本 ${currentSnapshot.revision}`" @click="exportGrades('xlsx')">
            <AppIcon name="download" :size="14" /><span>下载 Excel</span>
          </button>
          <button v-if="currentSnapshot" type="button" class="btn btn-secondary btn-sm" :disabled="Boolean(exportingSnapshot)"
                  :title="`导出官方版本 ${currentSnapshot.revision}`" @click="exportGrades('csv')">
            <AppIcon name="download" :size="14" /><span>下载 CSV</span>
          </button>
        </div>
      </div>

      <!-- ── 成绩明细 ───────────────────────────────────────────────── -->
      <section v-show="view === 'sheet' || isStudent" class="panel gb-card gb-sheet" aria-labelledby="gb-sheet-title"
               :role="isStudent ? undefined : 'tabpanel'" :id="isStudent ? undefined : 'gb-tabpanel-sheet'">
        <header class="gb-card-head">
          <div class="gb-card-title">
            <div class="gb-title-line">
              <h2 id="gb-sheet-title">{{ sheetTitle }}</h2>
              <span class="badge" :class="viewing ? 'badge-info' : sheetSnapshot || isStudent ? 'badge-success' : 'badge-neutral'">
                {{ viewing ? '只读快照' : isStudent ? '已发布' : sheetSnapshot ? '官方版本' : '草稿' }}
              </span>
            </div>
            <p v-if="!isStudent" class="gb-hint">
              {{ sheetSnapshot ? `官方版本已冻结；之后重新评分只会更新草稿。` : '修改分项只写入草稿；官方版本保持不变。' }}
            </p>
          </div>
          <div class="gb-card-meta">
            <span v-if="viewing" class="badge badge-info">版本 {{ viewing.revision }}</span>
            <button v-if="viewing && !isStudent" type="button" class="btn btn-secondary btn-sm" @click="returnToDraft">
              <AppIcon name="back" :size="14" /><span>返回当前草稿</span>
            </button>
            <button v-else-if="viewing && isStudent" type="button" class="btn btn-secondary btn-sm" @click="returnToDraft">
              <AppIcon name="back" :size="14" /><span>返回最新版本</span>
            </button>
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

        <div v-if="!isStudent && !sheetSnapshot && data.draft && (pendingCellCount || blockers.length)" class="gb-workqueue">
          <span class="gb-workqueue-mark" aria-hidden="true"><AppIcon name="warning" :size="17" /></span>
          <div class="gb-workqueue-copy">
            <div class="gb-workqueue-title">
              <strong>{{ pendingCellCount }}</strong><span>项待处理</span>
              <span class="gb-workqueue-divider" aria-hidden="true">·</span>
              <span>涉及 {{ pendingStudentCount }} 名学生</span>
            </div>
            <p class="gb-hint">处理待评分、来源异常与缺交确认后才能发布；确认缺交会将未提交部分记 0 分。</p>
          </div>
          <button type="button" class="btn btn-primary btn-sm" @click="startWork">
            <AppIcon name="edit" :size="14" /><span>开始处理</span>
          </button>
        </div>

        <div v-if="!isStudent && rows.length" class="gb-sheet-tools">
          <div class="searchbox gb-sheet-search" :class="{ 'has-value': search }">
            <AppIcon name="search" :size="15" />
            <input v-model="search" class="input" type="search" placeholder="搜索学号或姓名" aria-label="搜索学生" />
            <button v-if="search" type="button" class="clear" aria-label="清空搜索" @click="search = ''"><AppIcon name="close" :size="13" /></button>
          </div>
          <label class="gb-compact-field gb-mobile-picker">
            查看成绩
            <DsSelect v-model="selectedChoiceKey" aria-label="切换显示成绩（窄屏）">
              <option v-for="choice in choices" :key="choice.key" :value="choice.key">{{ choice.title }}</option>
            </DsSelect>
          </label>
          <label v-if="!sheetSnapshot && data.draft" class="gb-check">
            <input v-model="onlyPending" type="checkbox" />
            <span>仅看未完成</span>
          </label>
          <button v-if="hasFilters" type="button" class="btn btn-ghost btn-sm" @click="clearFilters">清除筛选</button>
          <span class="gb-sheet-count">显示 {{ filteredRows.length }} / {{ rows.length }} 人</span>
        </div>

        <div v-if="!isStudent && !sheetSnapshot && data.draft" class="gb-issue-chips" aria-label="按问题筛选">
          <button type="button" class="filter-chip" :class="{ active: !issueFilter }" @click="issueFilter = ''">
            全部问题 <span class="gb-chip-count">{{ visiblePendingCount }}</span>
          </button>
          <button v-for="item in issueOptions" :key="item.key" type="button" class="filter-chip"
                  :class="{ active: issueFilter === item.key }" @click="issueFilter = issueFilter === item.key ? '' : item.key">
            {{ item.label }} <span class="gb-chip-count">{{ item.count }}</span>
          </button>
        </div>

        <div v-if="!isStudent && ((blockers.length && !viewing && !pendingCellCount) || (!viewing && data.draft && rows.length && draftReady && !blockers.length))" class="gb-sheet-notes">
          <div v-if="blockers.length && !viewing && !pendingCellCount" class="gb-callout gb-callout--warning" role="status">
            <AppIcon name="warning" :size="16" />
            <span>{{ blockers.length }} 项尚待处理：待评分、缺交未确认或整个一级栏目免修时，不能发布。确认缺交会将未提交部分记 0 分；免修只在同一一级栏目内重新分配比例。</span>
          </div>
          <p v-else-if="!viewing && data.draft && rows.length && draftReady && !blockers.length" class="gb-callout gb-callout--ok">
            <AppIcon name="check" :size="16" /><span>成绩已就绪，可在「发布与历史」中发布新的官方版本。</span>
          </p>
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
            <button type="button" class="btn btn-secondary btn-sm" @click="goToConfig">去设置计分</button>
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
            <button type="button" class="btn btn-primary btn-sm" :disabled="busy" @click="loadDraft">
              <AppIcon name="refresh" :size="14" /><span>重试成绩预览</span>
            </button>
          </div>
        </div>
        <div v-else-if="!isStudent && !filteredRows.length" class="gb-sheet-empty">
          <AppIcon name="search" :size="20" />
          <div>
            <strong>没有符合筛选条件的学生</strong>
            <p class="gb-hint">清除关键词或问题筛选后再试。</p>
            <button type="button" class="btn btn-secondary btn-sm" @click="clearFilters">清除筛选</button>
          </div>
        </div>

        <div v-else class="grade-table-scroll" :class="{ 'gb-student-grade-scroll': isStudent }">
          <table class="gb-table" :class="{ 'gb-student-grade-table': isStudent }">
            <caption class="sr-only">课程成绩明细</caption>
            <thead>
              <tr>
                <template v-if="isStudent">
                  <th class="gb-student-cell" scope="col">学生</th>
                  <th class="gb-total-cell gb-overall-head" scope="col">总评</th>
                  <th v-for="column in columns" :key="column.key" class="gb-col-score" scope="col" :title="column.title">
                    <span class="gb-col-title">{{ column.title }}</span>
                    <span class="gb-col-source">{{ SOURCE_KIND_LABELS[column.source_kind] || '人工录入' }}</span>
                  </th>
                </template>
                <template v-else>
                  <th class="gb-index-cell" scope="col">序号</th>
                  <th class="gb-name-cell" scope="col">姓名</th>
                  <th class="gb-number-cell" scope="col">学号</th>
                  <th class="gb-total-cell gb-overall-head" scope="col">总分</th>
                  <th class="gb-col-score gb-choice-head" scope="col" :title="choiceTooltip(activeChoice)">
                    <DsSelect v-model="selectedChoiceKey" aria-label="切换显示成绩">
                      <option v-for="choice in choices" :key="choice.key" :value="choice.key">{{ choice.title }}</option>
                    </DsSelect>
                  </th>
                  <th class="gb-state-cell" scope="col">状态</th>
                  <th class="gb-time-cell" scope="col">最后更新时间</th>
                  <th class="gb-action-cell" scope="col">操作</th>
                </template>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(student, index) in filteredRows" :key="student.student_id">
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
                  <td class="gb-index-cell" data-label="序号">{{ index + 1 }}</td>
                  <td class="gb-name-cell" data-label="姓名"><span class="gb-student-name" :title="student.student_name">{{ student.student_name }}</span></td>
                  <td class="gb-number-cell" data-label="学号"><span class="gb-student-no" :title="student.student_no || ''">{{ student.student_no || '—' }}</span></td>
                  <td class="gb-total-cell gb-overall-cell" data-label="总分"
                      :title="student.adjustment ? `计算总分 ${student.calculated_score ?? '待完成'}；调分原因：${student.adjustment.reason}` : ''">
                    <span class="gb-final-score" :class="{ 'is-pending': student.final_score === null || student.final_score === undefined }">{{ student.final_score ?? '待完成' }}</span>
                    <small v-if="student.adjustment" class="adjustment-reason">已调分</small>
                  </td>
                  <td class="gb-score-cell" :data-label="activeChoice?.title || '成绩'"
                      :class="{ 'is-clickable': canEditSheet && choiceDisplays[student.student_id]?.focusKey }"
                      :title="choiceDisplays[student.student_id]?.tooltip">
                    <button v-if="canEditSheet && choiceDisplays[student.student_id]?.focusKey" type="button" class="gb-score-button"
                            :aria-label="`录入${student.student_name}的${activeChoice?.title || '分项'}成绩`"
                            @click="openEntry(student, choiceDisplays[student.student_id].focusKey)">
                      <span class="gb-score" :class="`is-${choiceDisplays[student.student_id].tone}`">{{ choiceDisplays[student.student_id].label }}</span>
                    </button>
                    <span v-else class="gb-score" :class="`is-${choiceDisplays[student.student_id]?.tone || 'empty'}`">{{ choiceDisplays[student.student_id]?.label || '—' }}</span>
                    <small v-if="choiceDisplays[student.student_id]?.hint" class="gb-cell-hint">{{ choiceDisplays[student.student_id].hint }}</small>
                  </td>
                  <td class="gb-state-cell" data-label="状态" :title="rowMeta[student.student_id]?.tooltip">
                    <span class="gb-row-state" :class="rowMeta[student.student_id]?.ready || sheetSnapshot ? 'is-ready' : 'is-pending'">{{ rowStatus(student) }}</span>
                  </td>
                  <td class="gb-time-cell" data-label="最后更新时间" :title="formatDateTime(student.last_updated_at, { seconds: true })">{{ formatDateTime(student.last_updated_at) }}</td>
                  <td class="gb-action-cell" data-label="操作">
                    <div v-if="canEditSheet" class="gb-row-actions">
                      <button type="button" class="btn btn-secondary btn-sm" :aria-label="`编辑${student.student_name}的分项成绩`" @click="openEntry(student)">
                        <AppIcon name="edit" :size="14" /><span>{{ rowMeta[student.student_id]?.pending ? '录入' : '修改' }}</span>
                      </button>
                      <button type="button" class="btn btn-ghost btn-sm" :aria-label="`调整${student.student_name}的总成绩`" @click="openAdjustment(student)">调分</button>
                    </div>
                    <span v-else>—</span>
                  </td>
                </template>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-if="!isStudent && rows.length && filteredRows.length" class="gb-table-footer">
          <span>通过成绩列切换查看一级栏目；点击待处理成绩可录入分项。</span>
        </div>
      </section>

      <!-- ── 计分设置 ───────────────────────────────────────────────── -->
      <section v-if="!isStudent && !readOnly && !viewing" v-show="view === 'config'" id="gb-tabpanel-config" role="tabpanel"
               class="panel gb-card gb-config" aria-labelledby="gb-config-title">
        <header class="gb-card-head">
          <div class="gb-card-title">
            <p class="eyebrow">成绩结构</p>
            <h2 id="gb-config-title">计分设置</h2>
            <p class="gb-hint">一级栏目比例合计 100%；每个栏目内的二级分项也按 100% 计算，分项统一使用百分制。同一来源只能计入一次。</p>
          </div>
          <div class="gb-card-meta">
            <span class="badge" :class="weightBalanced ? 'badge-success' : 'badge-warning'">一级合计 {{ weightTotal }}%</span>
            <span v-if="pendingColumns.length" class="badge badge-warning">{{ pendingColumns.length }} 个待分配</span>
            <span v-if="configDirty" class="badge badge-info">未保存</span>
          </div>
        </header>

        <form class="gb-config-form" @submit.prevent="saveConfig" @invalid.capture="revealInvalidColumn">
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
              <div class="category-heading">
                <span class="category-index" aria-hidden="true">{{ String(index + 1).padStart(2, '0') }}</span>
                <label>一级栏目名称<input v-model="category.title" class="input" required maxlength="120" /></label>
                <label>总评占比 %<input v-model="category.weight" class="input" type="number" min="0" max="100" step="0.0001" required /></label>
                <label>栏目内计分方式
                  <DsSelect :model-value="category.weight_mode || 'equal'" aria-label="栏目内计分方式" @update:model-value="changeMode(category, $event)">
                    <option value="equal">等权（按分项数均分）</option>
                    <option value="custom">自定义比例</option>
                  </DsSelect>
                </label>
                <button type="button" class="btn btn-ghost btn-sm" :disabled="config.length === 1" @click="removeCategory(index)">删除栏目</button>
              </div>
              <details class="column-details" :data-category-key="category.key" :open="Boolean(expandedCategories[category.key])" @toggle="expandedCategories[category.key] = $event.target.open">
                <summary class="column-summary">
                  <span class="column-summary-count">{{ category.columns.length }} 个二级分项</span>
                  <span v-if="isCustomMode(category)" class="column-summary-note">栏目内合计 {{ columnWeight(category) }}%</span>
                  <span v-else class="column-summary-note">按分项数量等权计分</span>
                  <span v-if="categoryHasColumnPending(category)" class="badge badge-warning">有待分配分项</span>
                  <span class="column-summary-toggle">
                    {{ expandedCategories[category.key] ? '收起' : '展开' }}
                    <span class="column-chevron" aria-hidden="true"><AppIcon name="chevron-down" :size="16" /></span>
                  </span>
                </summary>
                <div class="column-list">
                  <div v-for="(column, colIndex) in category.columns" :key="column.key" class="column-editor">
                    <label>二级分项名称<input v-model="column.title" class="input" required maxlength="120" /></label>
                    <label v-if="isCustomMode(category)">
                      栏目内占比 %
                      <input v-model="column.weight" class="input" type="number" min="0" max="100" step="0.0001"
                             :placeholder="categoryHasColumnPending(category) ? '待分配' : ''" />
                    </label>
                    <span v-else class="equal-field">
                      <span class="equal-label">栏目内占比 %</span>
                      <span class="equal-note">等权分项</span>
                    </span>
                    <label>成绩来源
                      <DsSelect v-model="column.source_kind" @change="column.source_id = null">
                        <option v-for="(label, kind) in SOURCE_KIND_LABELS" :key="kind" :value="kind">{{ label }}</option>
                      </DsSelect>
                    </label>
                    <label v-if="column.source_kind !== 'manual'">本班教学活动
                      <DsSelect v-model.number="column.source_id" required>
                        <option :value="null">请选择来源</option>
                        <option v-for="source in sourceOptions(column.source_kind)" :key="`${source.kind}-${source.id}`" :value="source.id">{{ sourceOptionLabel(source) }}</option>
                      </DsSelect>
                    </label>
                    <label v-if="['assignment', 'experiment'].includes(column.source_kind)">取分规则
                      <DsSelect v-model="column.selection">
                        <option value="highest">最高已发布分</option>
                        <option value="latest">最新已发布分</option>
                      </DsSelect>
                    </label>
                    <button type="button" class="btn btn-ghost btn-sm" :disabled="category.columns.length === 1" @click="removeColumn(category, colIndex)">删除分项</button>
                    <small v-if="isCustomMode(category) && (column.weight === '' || column.weight === null || column.weight === undefined)" class="pending-note">
                      待分配：该分项暂不参与总评，发布正式总评前必须确认栏目内比例。
                    </small>
                    <small v-if="column.source_kind === 'experiment'" class="gb-hint">实验平台已有选定成绩时，始终使用平台选定的已发布版本。</small>
                  </div>
                </div>
                <div class="category-foot">
                  <span v-if="isCustomMode(category)" class="gb-subtotal">二级比例合计 {{ columnWeight(category) }}%</span>
                  <span v-else class="gb-hint">该栏目按分项数量等权计分</span>
                  <button type="button" class="btn btn-ghost btn-sm" @click="addColumn(category)">
                    <AppIcon name="plus" :size="14" /><span>添加二级分项</span>
                  </button>
                </div>
              </details>
            </section>
          </div>

          <p class="gb-hint">改变分项的成绩来源或删除分项，会清理该分项的未发布录入；已有官方版本保留。</p>
          <div v-if="pendingColumns.length" class="gb-callout gb-callout--warning" role="status">
            <AppIcon name="warning" :size="16" />
            <span>有 {{ pendingColumns.length }} 个自动关联分项尚未分配栏目内比例（{{ pendingColumns.map(column => column.title).join('、') }}），确认分配前不能发布正式总评。</span>
          </div>

          <div class="gb-config-footer">
            <div class="gb-total">
              <span class="gb-total-label" :class="{ 'is-warn': !weightBalanced }">一级比例合计 {{ weightTotal }}%</span>
              <span class="gb-hint" :class="{ 'gb-hint--warn': !weightBalanced }">{{ weightBalanced ? '比例已平衡' : '需调整至 100%' }}</span>
            </div>
            <div class="gb-config-actions">
              <span v-if="data.revision > 0 && !configDirty" class="gb-hint">没有需要保存的修改</span>
              <button type="button" class="btn btn-secondary" @click="addCategory"><AppIcon name="plus" :size="14" /><span>添加一级栏目</span></button>
              <button v-if="configDirty" type="button" class="btn btn-ghost" :disabled="busy" @click="discardConfig">放弃修改</button>
              <button type="submit" class="btn btn-primary" :disabled="busy || (data.revision > 0 && !configDirty)">
                <AppIcon name="save" :size="14" /><span>保存栏目与比例</span>
              </button>
            </div>
          </div>

        </form>

        <div class="gb-restore">
          <div>
            <h3>恢复课程默认模板</h3>
            <p class="gb-hint">用课程模板重建本班栏目与比例，适合本学期改用课程统一标准的场景。</p>
          </div>
          <div class="gb-restore-controls">
            <label>恢复为课程默认的原因<input v-model="restoreReason" class="input" maxlength="500" placeholder="说明为什么改用课程模板覆盖本班栏目" /></label>
            <button type="button" class="btn btn-danger" :disabled="busy || !restoreReason.trim()" @click="restoreConfirm = true"><AppIcon name="refresh" :size="14" /><span>恢复为课程默认</span></button>
          </div>
          <p class="gb-hint">恢复为课程默认会用课程模板重建本班栏目与比例：本班自动关联的任务分项会被移除，未发布的人工分项草稿一并清除。已发布的官方版本与归档不受影响。</p>
        </div>
      </section>

      <!-- ── 发布与历史 ─────────────────────────────────────────────── -->
      <div v-if="!isStudent" v-show="view === 'publish'" id="gb-tabpanel-publish" role="tabpanel"
           aria-labelledby="gb-publish-title" class="gb-publish-stack">
        <section class="panel gb-card gb-publish" aria-labelledby="gb-publish-title">
          <header class="gb-card-head">
            <div class="gb-card-title">
              <p class="eyebrow">课程总评</p>
              <h2 id="gb-publish-title">发布课程成绩</h2>
              <p class="gb-hint">发布后，学生可查看本人的课程总评。之后重新评分只会更新草稿，已发布成绩不会自动改变。</p>
            </div>
            <span v-if="readOnly" class="badge badge-neutral">只读</span>
            <span v-else-if="draftLoading" class="badge badge-neutral">正在汇总成绩</span>
            <span v-else-if="!data.draft?.preview_hash" class="badge badge-warning">成绩预览未就绪</span>
            <span v-else-if="configDirty" class="badge badge-warning">计分设置未保存</span>
            <span v-else-if="!rows.length" class="badge badge-warning">班级暂无学生</span>
            <span v-else class="badge" :class="blockers.length ? 'badge-warning' : 'badge-success'">{{ blockers.length ? `${blockers.length} 项待处理` : '成绩已就绪' }}</span>
          </header>
          <div class="gb-card-body">
            <div v-if="viewing" class="gb-callout gb-callout--warning">
              <AppIcon name="eye" :size="16" />
              <span>正在查看历史版本 {{ viewing.revision }}。发布与归档只针对当前草稿，请先返回当前草稿。</span>
            </div>
            <ul class="gb-checklist">
              <li :class="{ ok: !configDirty }"><AppIcon :name="configDirty ? 'warning' : 'check'" :size="15" />计分设置{{ configDirty ? '有未保存修改' : '已保存' }}</li>
              <li :class="{ ok: Boolean(data.draft?.preview_hash) }"><AppIcon :name="data.draft?.preview_hash ? 'check' : 'warning'" :size="15" />{{ draftLoading ? '正在汇总成绩' : data.draft?.preview_hash ? '成绩汇总已就绪' : '成绩汇总尚未完成' }}</li>
              <li :class="{ ok: !blockers.length }"><AppIcon :name="blockers.length ? 'warning' : 'check'" :size="15" />待处理项 {{ data.draft ? pendingCellCount : '—' }} 项</li>
              <li :class="{ ok: rows.length > 0 }"><AppIcon :name="rows.length ? 'check' : 'warning'" :size="15" />班级名单 {{ rows.length }} 人</li>
            </ul>

            <p v-if="!readOnly && configDirty" class="gb-hint gb-hint--warn">栏目与比例有未保存的修改，请先保存后再发布成绩。</p>
            <p v-if="!readOnly && data.draft && blockers.length" class="gb-hint gb-hint--warn">
              请先在成绩明细中处理待评分或待确认的分项，再发布成绩。
              <button type="button" class="text-action" @click="goToPending">去处理待处理项</button>
            </p>
            <p v-for="warning in data.draft?.warnings || []" :key="warning.kind" class="gb-hint">{{ warning.message }}</p>

            <form v-if="!readOnly" class="gb-form gb-publish-form" @submit.prevent="canPublish && publish()">
              <label>发布原因<input v-model="publishReason" class="input" required maxlength="500" placeholder="例如：学期总评审核完成" /></label>
              <button class="btn btn-primary" :disabled="busy || !canPublish">
                <AppIcon name="send" :size="14" /><span>{{ busy ? '发布中…' : '发布新成绩版本' }}</span>
              </button>
            </form>

            <details class="gb-archive">
              <summary>归档已发布成绩</summary>
              <p class="gb-hint">归档会保存当前已发布版本的副本，不会发布草稿或改变学生看到的成绩。{{ archiveBlockedReason }}</p>
              <form class="gb-form gb-publish-form" @submit.prevent="canArchive && publish(true)">
                <label>归档原因<input v-model="archiveReason" class="input" required maxlength="500" placeholder="例如：保存学期原始成绩" /></label>
                <button type="submit" class="btn btn-secondary" :disabled="busy || !canArchive || !archiveReason.trim()">
                  <AppIcon name="download" :size="14" /><span>{{ alreadyArchived ? '当前版本已归档' : '归档官方版本' }}</span>
                </button>
              </form>
            </details>
          </div>
        </section>

        <section class="panel gb-card gb-versions" aria-labelledby="gb-versions-title">
          <header class="gb-card-head">
            <div class="gb-card-title">
              <p class="eyebrow">版本历史</p>
              <h2 id="gb-versions-title">成绩版本与导出</h2>
              <p class="gb-hint">官方版本冻结学生可见成绩；归档版本用于长期留存，两者都可以查看和导出。</p>
            </div>
            <div v-if="currentSnapshot" class="gb-card-meta">
              <button type="button" class="btn btn-secondary btn-sm" :disabled="Boolean(exportingSnapshot)" @click="exportGrades('xlsx')"><AppIcon name="download" :size="14" /><span>下载 Excel</span></button>
              <button type="button" class="btn btn-secondary btn-sm" :disabled="Boolean(exportingSnapshot)" @click="exportGrades('csv')"><AppIcon name="download" :size="14" /><span>下载 CSV</span></button>
            </div>
          </header>
          <div class="gb-versions-body">
            <ul class="snapshot-list">
              <li v-for="snapshot in history" :key="snapshot.id" :class="{ 'is-current': currentSnapshot?.id === snapshot.id }">
                <button type="button" class="snapshot-button" @click="viewSnapshot(snapshot.id)">
                  <span class="snapshot-main">版本 {{ snapshot.revision }} · {{ snapshot.kind === 'archive' ? '归档' : '已发布' }}</span>
                  <span class="snapshot-time">{{ formatDateTime(snapshot.created_at) }}</span>
                </button>
                <span class="snapshot-reason">{{ snapshot.reason }}</span>
                <span v-if="currentSnapshot?.id === snapshot.id" class="badge badge-accent">当前查看</span>
                <button type="button" class="btn btn-ghost btn-sm" :disabled="Boolean(exportingSnapshot)" :aria-label="`导出成绩版本 ${snapshot.revision}`" @click="exportVersion(snapshot)">
                  <AppIcon name="download" :size="14" /><span>导出</span>
                </button>
              </li>
            </ul>
            <p v-if="!history.length" class="gb-hint">暂无历史版本。</p>
          </div>
        </section>
      </div>

      <section v-if="isStudent" class="panel gb-card gb-versions" aria-labelledby="gb-student-versions-title">
        <header class="gb-card-head">
          <div class="gb-card-title">
            <p class="eyebrow">版本历史</p>
            <h2 id="gb-student-versions-title">成绩版本与导出</h2>
          </div>
          <div v-if="currentSnapshot" class="gb-card-meta">
            <button type="button" class="btn btn-secondary btn-sm" @click="exportGrades('xlsx')"><AppIcon name="download" :size="14" /><span>下载 Excel</span></button>
            <button type="button" class="btn btn-secondary btn-sm" @click="exportGrades('csv')"><AppIcon name="download" :size="14" /><span>下载 CSV</span></button>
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
              <span v-if="currentSnapshot?.id === snapshot.id" class="badge badge-accent">当前查看</span>
            </li>
          </ul>
          <p v-if="!history.length" class="gb-hint">暂无历史版本。</p>
        </div>
      </section>
    </template>

    <GradebookEntryDrawer v-if="selectedStudent && !readOnly"
      :student="selectedStudent" :columns="columns" :busy="busy" :focus-key="entryFocusKey" :error="error"
      @close="closeEntry" @save="saveEntries" />

    <div v-if="adjustmentOpen && !readOnly" class="modal-backdrop" @click.self="closeAdjustment">
      <section v-dialog-focus class="modal gb-adjust-dialog" role="dialog" aria-modal="true" aria-labelledby="gb-adjust-title" @keydown.esc="closeAdjustment">
        <header class="modal-head">
          <div class="gb-card-title">
            <p class="eyebrow">特殊情况</p>
            <h2 id="gb-adjust-title">总成绩调分</h2>
            <p class="gb-hint">调整会记录原分、修改分和原因；待评分仍须处理，调整后需重新发布学生才能看到。</p>
          </div>
          <button type="button" class="btn btn-ghost btn-sm" aria-label="关闭调分" @click="closeAdjustment"><AppIcon name="close" :size="16" /></button>
        </header>
        <form class="modal-body gb-adjust-form" @submit.prevent="adjust(false)">
          <div class="gb-adjust-grid">
            <label>学生
              <DsSelect :model-value="adjustmentStudent" required @update:model-value="changeAdjustmentStudent">
                <option value="">请选择</option>
                <option v-for="student in rows" :key="student.student_id" :value="String(student.student_id)">{{ student.student_no }} · {{ student.student_name }}</option>
              </DsSelect>
            </label>
            <label>最终百分制分数<input v-model="adjustmentScore" class="input" type="number" min="0" max="100" step="0.01" required /></label>
            <label class="is-wide">调分原因<input v-model="adjustmentReason" class="input" required maxlength="500" placeholder="说明调分依据，发布后学生可见" /></label>
          </div>
          <p v-if="selectedAdjustment" class="gb-hint">当前调分：{{ selectedAdjustment.score }} 分 · {{ selectedAdjustment.reason }}</p>
          <footer class="modal-foot gb-adjust-actions">
            <button type="button" class="btn btn-ghost" :disabled="busy" @click="closeAdjustment">取消</button>
            <button v-if="selectedAdjustment" type="button" class="btn btn-danger" :disabled="busy || !adjustmentReason.trim()" @click="adjust(true)">撤销该学生调分</button>
            <button type="submit" class="btn btn-primary" :disabled="busy || !adjustmentStudent || !adjustmentReason.trim()">
              <AppIcon name="save" :size="14" /><span>{{ busy ? '保存中…' : '保存调分' }}</span>
            </button>
          </footer>
        </form>
      </section>
    </div>

    <ConfirmDialog v-if="restoreConfirm" title="恢复为课程默认？"
      message="将用课程模板重建本班栏目与比例：本班自动关联的任务分项会被移除，未发布的人工分项草稿一并清除。已发布的官方版本与归档不受影响。"
      confirm-text="确认恢复" cancel-text="取消" :danger="true" :busy="busy"
      @confirm="restoreDefault()" @cancel="restoreConfirm = false" />
    <ConfirmDialog v-if="refreshConfirm" title="放弃未保存的计分设置？"
      message="刷新成绩状态会重新读取服务端数据，尚未保存的栏目、比例和来源修改将丢失。"
      confirm-text="刷新并放弃" cancel-text="继续编辑" :danger="true" :busy="busy"
      @confirm="confirmRefresh()" @cancel="refreshConfirm = false" />
    <ConfirmDialog v-if="switchConfirm" title="切换班级前保存计分设置？"
      message="当前班级的计分设置尚未保存。切换班级会丢弃这些修改；已发布成绩和分项草稿不受影响。"
      confirm-text="放弃并切换" cancel-text="留在本班" :danger="true" :busy="busy"
      @confirm="confirmSwitchOffering()" @cancel="cancelSwitchOffering()" />
  </div>
</template>

<style scoped>
.gradebook-page { display: grid; gap: var(--space-3); min-width: 0; container-type: inline-size; }

/* ── 班级上下文 ─────────────────────────────────────────────────────── */
.gb-context { min-width: 0; }
.gb-context-bar { display: flex; align-items: flex-end; justify-content: space-between; gap: var(--space-4); padding: var(--space-3) var(--space-4); flex-wrap: wrap; }
.gb-context-main { display: flex; align-items: flex-end; gap: var(--space-3); flex: 1 1 560px; min-width: 0; flex-wrap: wrap; }
.gb-context-mark { width: 34px; height: 34px; flex: none; display: grid; place-items: center; border-radius: var(--radius-md); background: var(--accent-soft); color: var(--accent); }
.offering-picker { display: grid; gap: 4px; flex: 1 1 340px; min-width: 0; max-width: 480px; }
.gb-field-label { font-size: var(--text-xs); font-weight: 500; color: var(--muted); }
.gb-context-meta { display: flex; align-items: center; gap: var(--space-2); flex-wrap: wrap; padding-bottom: 7px; color: var(--faint); font-family: var(--font-mono); font-size: var(--text-xs); }
.gb-context-side { display: flex; align-items: center; justify-content: flex-end; gap: var(--space-3); flex-wrap: wrap; margin-left: auto; }
.gb-context-status { display: flex; align-items: center; justify-content: flex-end; gap: var(--space-2); flex-wrap: wrap; }
.gradebook-page .gb-metrics { grid-template-columns: repeat(4, minmax(0, 1fr)); border: 0; border-top: 1px solid var(--border); border-radius: 0; }
.gradebook-page .gb-metrics .metric { min-height: 58px; padding: 10px 16px; flex-direction: row; align-items: center; gap: 12px; }
.gb-metrics .metric .m-value { flex: none; min-width: 2ch; font-size: var(--text-2xl); }
.gb-metrics .m-copy { display: grid; gap: 2px; min-width: 0; }
.gb-metrics .m-label { color: var(--fg); font-weight: 500; }
.gb-metrics .m-sub { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

/* ── 提示 / 状态 ────────────────────────────────────────────────────── */
.gb-banner { display: flex; align-items: flex-start; gap: 10px; padding: 11px 14px; border: 1px solid var(--border); border-radius: var(--radius-md); background: var(--surface); font-size: var(--text-md); line-height: var(--lh-body); }
.gb-banner .app-icon { flex: none; margin-top: 2px; }
.gb-banner > span { min-width: 0; overflow-wrap: anywhere; }
.gb-banner--error { color: var(--danger); background: var(--danger-bg); border-color: color-mix(in oklch, var(--danger) 32%, var(--border)); }
.gb-banner--success { background: var(--success-bg); border-color: color-mix(in oklch, var(--success) 28%, var(--border)); }
.gb-banner--success .app-icon { color: var(--success); }
.gb-banner--success > span { color: var(--fg); }
.gb-banner--info { background: var(--info-bg); border-color: color-mix(in oklch, var(--info) 26%, var(--border)); }
.gb-banner--info .app-icon { color: var(--info); }
.gb-banner--info > span { color: var(--fg); }
.gb-banner--neutral { color: var(--muted); background: var(--surface-sunken); }
.gb-banner--warning { color: var(--fg); background: var(--warning-bg); border-color: color-mix(in oklch, var(--warning) 34%, var(--border)); }
.gb-banner--warning .app-icon { color: var(--warning); }
.text-action { padding: 0; border: 0; background: transparent; color: var(--accent); font: inherit; font-weight: 600; cursor: pointer; }
.text-action:hover { text-decoration: underline; }

.gb-state { display: flex; align-items: flex-start; gap: 12px; padding: 20px 18px; }
.gb-state > .app-icon { color: var(--accent); flex: none; margin-top: 2px; }
.gb-state strong { display: block; font-size: var(--text-md); }
.gb-state .gb-hint { margin-top: 3px; }
.gb-spinner .app-icon { animation: gb-spin 1s linear infinite; }
@keyframes gb-spin { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .gb-spinner .app-icon { animation: none; } }

.gb-callout { display: flex; align-items: flex-start; gap: 10px; padding: 10px 12px; border: 1px solid color-mix(in oklch, var(--warning) 34%, var(--border)); border-radius: var(--radius-md); background: var(--warning-bg); color: var(--fg); font-size: var(--text-sm); line-height: var(--lh-body); margin: 0; }
.gb-callout .app-icon { flex: none; color: var(--warning); margin-top: 1px; }
.gb-callout span, .gb-callout div { min-width: 0; overflow-wrap: anywhere; }
.gb-callout ul { margin: 5px 0 0; padding-left: 18px; }
.gb-callout--ok { border-color: color-mix(in oklch, var(--success) 30%, var(--border)); background: var(--success-bg); }
.gb-callout--ok .app-icon { color: var(--success); }
.gb-hint { margin: 0; color: var(--muted); font-size: var(--text-sm); line-height: var(--lh-body); overflow-wrap: anywhere; }
.gb-hint--warn { color: var(--warning); }

/* ── 视图切换 ───────────────────────────────────────────────────────── */
.gb-viewbar { position: sticky; top: var(--header-height); z-index: 8; display: flex; align-items: center; justify-content: space-between; gap: var(--space-3); flex-wrap: wrap; padding: 4px 0; background: var(--bg); }
.gb-viewbar .segmented { background: var(--surface); }
.gb-viewbar .segmented button { height: 32px; padding: 0 14px; }
.gb-viewbar .segmented button[aria-selected='true'] { background: var(--surface-subtle); }
.gb-tab-count { display: inline-flex; align-items: center; justify-content: center; min-width: 19px; height: 18px; padding: 0 5px; border-radius: 9px; background: var(--warning-bg); color: var(--warning); font-family: var(--font-mono); font-size: 10px; font-weight: 600; }
.gb-tab-dot { width: 6px; height: 6px; border-radius: 50%; background: var(--warning); }
.gb-viewbar-actions { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }

/* ── 卡片骨架 ───────────────────────────────────────────────────────── */
.gb-card { min-width: 0; }
.gb-sheet, .gb-config, .gb-publish { scroll-margin-top: calc(var(--header-height) + 56px); }
.gb-card-head { display: flex; align-items: center; justify-content: space-between; gap: 16px; min-height: 66px; padding: 12px 16px; border-bottom: 1px solid var(--border); flex-wrap: wrap; }
.gb-card-title { display: grid; gap: 4px; min-width: 0; }
.gb-card-title h2 { font-size: var(--text-2xl); }
.gb-title-line { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.gb-title-line .badge { flex: none; }
.gb-card-meta { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.gb-card-body { display: grid; gap: 14px; padding: 16px; }

/* ── 成绩表工具栏 ───────────────────────────────────────────────────── */
.gb-workqueue { display: flex; align-items: center; gap: 12px; padding: 12px 16px; border-bottom: 1px solid color-mix(in oklch, var(--warning) 24%, var(--border)); background: var(--warning-bg); color: var(--fg); }
.gb-workqueue-mark { width: 30px; height: 30px; flex: none; display: grid; place-items: center; border-radius: var(--radius-md); background: color-mix(in oklch, var(--warning) 12%, var(--surface)); color: var(--warning); }
.gb-workqueue-copy { display: grid; gap: 3px; flex: 1 1 360px; min-width: 0; }
.gb-workqueue-title { display: flex; align-items: baseline; gap: 6px; flex-wrap: wrap; font-size: var(--text-md); font-weight: 600; }
.gb-workqueue-title strong { color: var(--warning); font-family: var(--font-mono); font-size: var(--text-xl); font-variant-numeric: tabular-nums; }
.gb-workqueue-divider { color: var(--faint); font-weight: 400; }
.gb-workqueue .btn { flex: none; margin-left: auto; }
.gb-sheet-tools { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; padding: 10px 16px; }
.gb-sheet { container: gb-sheet / inline-size; }
.gb-sheet-search { flex: 1 1 220px; min-width: 180px; max-width: 320px; }
.gradebook-page .gb-compact-field { display: inline-flex; align-items: center; gap: 7px; flex: none; min-height: var(--h-input); color: var(--muted); font-size: var(--text-sm); white-space: nowrap; }
.gradebook-page .gb-compact-field.gb-mobile-picker { display: none; }
.gb-compact-field .ds-select { width: 150px; }
.gb-compact-field.gb-mobile-picker .ds-select { width: 240px; }
.gradebook-page .gb-check { display: inline-flex; align-items: center; gap: 6px; min-height: var(--h-input); font-size: var(--text-sm); color: var(--muted); cursor: pointer; white-space: nowrap; }
.gb-check input { width: 15px; height: 15px; flex: none; margin: 0; accent-color: var(--accent); }
.gb-sheet-count { margin-left: auto; color: var(--faint); font-family: var(--font-mono); font-size: var(--text-xs); }
.gb-issue-chips { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; padding: 0 16px 10px; border-bottom: 1px solid var(--border); }
.gb-issue-chips .filter-chip { display: inline-flex; align-items: center; gap: 6px; height: 28px; }
.gb-chip-count { padding: 1px 5px; border-radius: var(--radius-sm); background: var(--surface-sunken); color: var(--muted); font-family: var(--font-mono); font-size: 10px; }
.gb-issue-chips .filter-chip.active .gb-chip-count { background: var(--surface); color: var(--accent); }

/* ── 成绩表格 ───────────────────────────────────────────────────────── */
.gb-sheet-notes { display: grid; gap: 8px; padding: 10px 16px; border-bottom: 1px solid var(--border); }
.gb-table-footer { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; padding: 8px 16px; border-top: 1px solid var(--border); background: var(--surface-sunken); color: var(--faint); font-size: var(--text-xs); }
.gb-sheet-empty { display: flex; align-items: flex-start; gap: 12px; padding: 30px 20px 34px; }
.gb-sheet-empty > .app-icon { flex: none; margin-top: 1px; color: var(--faint); }
.gb-sheet-empty div { display: grid; gap: 6px; justify-items: start; }
.gb-sheet-empty strong { font-size: var(--text-md); }
.student-total { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.student-total > div { display: grid; gap: 4px; padding: 14px 16px; border: 1px solid var(--border); border-radius: var(--radius-md); background: var(--surface-sunken); }
.student-total > div.is-primary { border-color: color-mix(in oklch, var(--accent) 26%, var(--border)); background: var(--accent-faint); }
.student-total span { font-size: var(--text-sm); color: var(--muted); }
.student-total strong { font-family: var(--font-mono); font-size: var(--text-3xl); line-height: 1.1; font-variant-numeric: tabular-nums; color: var(--fg); }
.student-total .is-primary strong { color: var(--accent); }
.student-total small { color: var(--faint); font-size: var(--text-xs); }

.grade-table-scroll { max-width: 100%; max-height: min(68vh, 760px); overflow-x: hidden; overflow-y: auto; overscroll-behavior: contain; scrollbar-gutter: stable; }
.gb-table { width: 100%; table-layout: fixed; border-collapse: separate; border-spacing: 0; font-size: var(--text-base); }
.gb-table th, .gb-table td { min-width: 0; padding: 10px 14px; text-align: left; vertical-align: middle; white-space: nowrap; border-bottom: 1px solid var(--border); }
.gb-table thead th { position: sticky; top: 0; z-index: 2; background: var(--surface-subtle); border-bottom: 1px solid var(--border-strong); color: var(--muted); font-size: var(--text-sm); font-weight: 600; }
.gb-table tbody tr:last-child td { border-bottom: 0; }
.gb-table tbody tr:hover td { background: var(--surface-sunken); }
.gb-table:not(.gb-student-grade-table) th, .gb-table:not(.gb-student-grade-table) td { padding: 8px 10px; }
.gb-table:not(.gb-student-grade-table) .gb-index-cell { width: 6%; }
.gb-table:not(.gb-student-grade-table) .gb-name-cell { width: 11%; }
.gb-table:not(.gb-student-grade-table) .gb-number-cell { width: 13%; }
.gb-table:not(.gb-student-grade-table) .gb-overall-cell, .gb-table:not(.gb-student-grade-table) .gb-overall-head { width: 9%; }
.gb-table:not(.gb-student-grade-table) .gb-choice-head { width: 18%; }
.gb-table:not(.gb-student-grade-table) .gb-state-cell { width: 13%; }
.gb-table:not(.gb-student-grade-table) .gb-time-cell { width: 16%; }
.gb-table:not(.gb-student-grade-table) .gb-action-cell { width: 14%; }
.gb-index-cell, .gb-time-cell { color: var(--muted); font-family: var(--font-mono); font-variant-numeric: tabular-nums; }
.gb-time-cell { font-size: var(--text-sm); }
.gb-choice-head .ds-select { height: 34px; }
.gb-choice-head :deep(.ds-select-trigger) { background: transparent; font-weight: 600; }
.gb-student-cell { width: 24%; background: var(--surface); }
.gb-table thead th.gb-student-cell { background: var(--surface-subtle); }
.gb-student-no, .gb-student-name { display: block; width: 100%; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.gb-student-no { font-family: var(--font-mono); font-size: var(--text-sm); color: var(--muted); }
.gb-student-grade-table .gb-student-no { margin-top: 2px; font-size: var(--text-xs); }
.gb-student-name { font-size: var(--text-base); font-weight: 600; color: var(--fg); }
.gb-col-score, .gb-score-cell, .gb-total-cell, .gb-action-cell { text-align: right !important; }
.gb-overall-head, .gb-overall-cell { width: 136px; background: var(--surface); }
.gb-table thead th.gb-overall-head { background: var(--surface-subtle); }
.gb-overall-cell .gb-final-score { font-size: var(--text-lg); }
.gb-overall-cell .gb-final-score.is-pending { color: var(--muted); font-family: var(--font-body); font-size: var(--text-sm); font-weight: 500; }
.gb-overall-cell .adjustment-reason { display: block; max-width: 100%; margin-top: 2px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--muted); font-family: var(--font-body); font-size: var(--text-xs); font-weight: 400; }
.gb-row-state { display: inline-flex; max-width: 100%; padding: 3px 7px; border-radius: var(--radius-sm); font-family: var(--font-body); font-size: var(--text-xs); font-weight: 500; white-space: nowrap; }
.gb-row-state.is-ready { color: var(--success); background: var(--success-bg); }
.gb-row-state.is-pending { color: var(--warning); background: var(--warning-bg); }
.gb-col-title { display: block; width: 100%; overflow: hidden; text-overflow: ellipsis; color: var(--fg); }
.gb-col-source { display: block; margin-top: 2px; overflow: hidden; text-overflow: ellipsis; font-size: 10px; font-weight: 400; color: var(--faint); }
.gb-score-cell.is-clickable:hover, .gb-score-cell.is-clickable:focus-within { background: var(--accent-faint) !important; }
.gb-score-button { display: grid; justify-items: end; gap: 2px; width: 100%; padding: 0; border: 0; border-radius: var(--radius-sm); background: transparent; color: inherit; font: inherit; text-align: right; cursor: pointer; }
.gb-table:not(.gb-student-grade-table) .gb-score-button { display: inline-flex; width: auto; }
.gb-score-button .gb-cell-hint { margin: 0; }
.gb-score-button:hover .gb-score { color: var(--accent); }
.gb-score { display: inline-block; font-family: var(--font-mono); font-size: var(--text-md); font-weight: 600; font-variant-numeric: tabular-nums; color: var(--fg); }
.gb-score.is-pending, .gb-score.is-missing, .gb-score.is-exempt, .gb-score.is-source-pending, .gb-score.is-override { display: inline-flex; align-items: center; padding: 2px 7px; border-radius: var(--radius-sm); font-family: var(--font-body); font-size: var(--text-sm); font-weight: 500; }
.gb-score.is-pending { color: var(--warning); background: var(--warning-bg); }
.gb-score.is-missing { color: var(--danger); background: var(--danger-bg); }
.gb-score.is-exempt { color: var(--info); background: var(--info-bg); }
.gb-score.is-source-pending { color: var(--info); background: var(--info-bg); }
.gb-score.is-override { color: var(--accent); background: var(--accent-soft); }
.gb-score.is-empty { color: var(--faint); }
.gb-skeleton-row { height: 40px; margin: 8px 0; border-radius: var(--radius-sm); background: linear-gradient(90deg, var(--surface-sunken), var(--surface-subtle), var(--surface-sunken)); background-size: 200% 100%; animation: gb-skeleton 1.2s ease-in-out infinite; }
@keyframes gb-skeleton { 0% { background-position: 200% 0; } 100% { background-position: -200% 0; } }
.gb-cell-hint { display: block; max-width: 100%; margin: 2px 0 0 auto; overflow: hidden; text-overflow: ellipsis; color: var(--faint); font-size: var(--text-xs); }
.gb-table:not(.gb-student-grade-table) .gb-cell-hint { display: inline; margin-left: 5px; }
.gb-total-cell { font-family: var(--font-mono); font-variant-numeric: tabular-nums; color: var(--accent); font-weight: 700; }
.gb-final-score { display: block; }
.gb-action-cell { width: 158px; background: var(--surface); }
.gb-table thead th.gb-action-cell { background: var(--surface-subtle); }
.gb-row-actions { display: flex; align-items: center; justify-content: flex-end; gap: 2px; }
.gb-student-grade-scroll { overflow-x: auto; }
.gb-student-grade-table { min-width: 860px; table-layout: auto; }
.gb-student-grade-table .gb-student-cell { width: 150px; }
.gb-student-grade-table .gb-overall-head, .gb-student-grade-table .gb-overall-cell { width: 110px; }

@container gb-sheet (max-width: 850px) {
  .gradebook-page .gb-compact-field.gb-mobile-picker { display: inline-flex; }
  .grade-table-scroll:not(.gb-student-grade-scroll) { max-height: none; overflow: visible; scrollbar-gutter: auto; }
  .gb-table:not(.gb-student-grade-table), .gb-table:not(.gb-student-grade-table) tbody { display: block; width: 100%; }
  .gb-table:not(.gb-student-grade-table) thead { display: none; }
  .gb-table:not(.gb-student-grade-table) tbody tr { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px 16px; padding: 14px; border-bottom: 1px solid var(--border); }
  .gb-table:not(.gb-student-grade-table) tbody tr:last-child { border-bottom: 0; }
  .gb-table:not(.gb-student-grade-table) td { display: block; width: auto; min-width: 0; padding: 0; border: 0; white-space: normal; text-align: left !important; }
  .gb-table:not(.gb-student-grade-table) :is(.gb-index-cell, .gb-name-cell, .gb-number-cell, .gb-overall-cell, .gb-score-cell, .gb-state-cell, .gb-time-cell, .gb-action-cell) { width: auto; }
  .gb-table:not(.gb-student-grade-table) td::before { content: attr(data-label); display: block; margin-bottom: 5px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--muted); font-family: var(--font-body); font-size: var(--text-xs); font-weight: 500; }
  .gb-table:not(.gb-student-grade-table) .gb-time-cell, .gb-table:not(.gb-student-grade-table) .gb-action-cell { grid-column: 1 / -1; }
  .gb-table:not(.gb-student-grade-table) .gb-score-button { justify-items: start; text-align: left; }
  .gb-table:not(.gb-student-grade-table) .gb-score-cell .gb-cell-hint { margin-left: 5px; }
  .gb-table:not(.gb-student-grade-table) .gb-row-actions { justify-content: flex-start; gap: 8px; }
}

/* ── 计分设置 ───────────────────────────────────────────────────────── */
.gb-config { padding: 0; overflow: hidden; }
.gb-config-form { display: grid; gap: 12px; padding: 16px; }
.gb-category-list { display: grid; border: 1px solid var(--border); border-radius: var(--radius-md); overflow: hidden; }
.gradebook-page label { display: grid; gap: 6px; min-width: 0; font-size: var(--text-sm); font-weight: 500; color: var(--muted); }
.gradebook-page .input { width: 100%; min-width: 0; }
.category-editor { background: var(--surface); }
.category-editor + .category-editor { border-top: 1px solid var(--border-strong); }
.category-heading { display: grid; grid-template-columns: 30px minmax(180px, 2fr) minmax(100px, .65fr) minmax(170px, 1fr) auto; align-items: end; gap: 12px; padding: 12px 14px; }
.category-index { align-self: flex-end; margin-bottom: 8px; padding: 2px 6px; border-radius: var(--radius-sm); background: var(--accent-soft); color: var(--accent); font-family: var(--font-mono); font-size: var(--text-xs); text-align: center; }
.category-heading .btn { flex: none; }
.column-summary { display: flex; align-items: center; gap: 12px; min-height: 40px; padding: 8px 14px; border-top: 1px solid var(--border); background: var(--surface-subtle); color: var(--fg); cursor: pointer; list-style: none; font-size: var(--text-sm); }
.column-summary::-webkit-details-marker { display: none; }
.column-summary:hover { background: var(--surface-sunken); }
.column-summary:focus-visible { outline: 2px solid var(--accent); outline-offset: -2px; }
.column-summary-count { color: var(--fg); font-weight: 600; }
.column-summary-note { color: var(--muted); }
.column-summary-toggle { display: inline-flex; align-items: center; gap: 4px; flex: none; margin-left: auto; color: var(--muted); font-size: var(--text-xs); }
.column-chevron { display: inline-flex; transition: transform 0.15s; }
.column-details[open] .column-chevron { transform: rotate(180deg); }

.column-list { display: grid; gap: 8px; padding: 12px 14px; }
.column-editor { display: flex; flex-wrap: wrap; align-items: flex-end; gap: 10px 12px; padding: 12px; border: 1px solid var(--border); border-radius: var(--radius-md); background: var(--surface-sunken); }
.column-editor label { flex: 1 1 150px; }
.column-editor .btn { flex: none; }
.column-editor small { flex-basis: 100%; font-size: var(--text-xs); line-height: 1.5; }
.equal-field { display: grid; gap: 6px; flex: 1 1 150px; min-width: 0; }
.equal-label { font-size: var(--text-sm); font-weight: 500; color: var(--muted); }
.equal-note { display: inline-flex; align-items: center; height: var(--h-input); padding: 0 10px; border: 1px dashed var(--border-strong); border-radius: var(--radius-md); background: var(--surface); color: var(--muted); font-size: var(--text-sm); }
.gb-hint--warn { color: var(--warning); }
.pending-note { color: var(--warning); }
.category-foot { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; padding: 10px 14px; border-top: 1px dashed var(--border); background: var(--surface); }
.category-foot .btn { margin-left: auto; }
.gb-subtotal { font-family: var(--font-mono); font-size: var(--text-sm); font-weight: 600; color: var(--fg); }
.gb-config-footer { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; padding-top: 14px; border-top: 1px solid var(--border); }
.gb-total { display: flex; align-items: baseline; gap: 8px; flex-wrap: wrap; margin-right: auto; }
.gb-total-label { font-family: var(--font-mono); font-size: var(--text-md); font-weight: 600; color: var(--accent); }
.gb-total-label.is-warn { color: var(--warning); }
.gb-config-actions { display: flex; gap: 8px; flex-wrap: wrap; }
.gb-restore { display: grid; gap: 12px; margin: 0 18px 18px; padding: 14px; border: 1px dashed var(--border-strong); border-radius: var(--radius-md); background: var(--surface-sunken); }
.gb-restore h3 { font-size: var(--text-md); }
.gb-restore-controls { display: flex; align-items: flex-end; gap: 10px; flex-wrap: wrap; }
.gb-restore-controls label { flex: 1 1 280px; max-width: 520px; }
.gb-restore-controls .btn { flex: none; }

/* ── 发布 / 调分 / 版本 ─────────────────────────────────────────────── */
.gb-publish-stack { display: grid; grid-template-columns: minmax(320px, .85fr) minmax(420px, 1.15fr); align-items: start; gap: var(--space-3); min-width: 0; }
.gb-checklist { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px 12px; margin: 0; padding: 0; list-style: none; }
.gb-checklist li { display: flex; align-items: center; gap: 8px; min-width: 0; padding: 8px 0; border-bottom: 1px solid var(--border); color: var(--muted); font-size: var(--text-sm); }
.gb-checklist li .app-icon { color: var(--warning); flex: none; }
.gb-checklist li.ok { color: var(--fg); }
.gb-checklist li.ok .app-icon { color: var(--success); }
.gb-form { display: grid; gap: 14px; }
.gb-publish-form { display: flex; flex-wrap: wrap; align-items: flex-end; gap: 12px; }
.gb-publish-form label { flex: 1 1 260px; }
.gb-archive { padding-top: 12px; border-top: 1px solid var(--border); }
.gb-archive summary { color: var(--fg); font-weight: 600; cursor: pointer; }
.gb-archive .gb-hint { margin: 8px 0 12px; }
.gb-versions-body { display: grid; gap: 8px; padding: 12px 18px 16px; }
.snapshot-list { display: grid; gap: 2px; margin: 0; padding: 0; list-style: none; }
.snapshot-list li { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; padding: 7px 8px; border-radius: var(--radius-md); }
.snapshot-list li + li { border-top: 1px dashed var(--border); }
.snapshot-list li.is-current { background: var(--accent-faint); }
.snapshot-button { display: inline-flex; align-items: center; gap: 10px; padding: 4px 6px; border: 1px solid transparent; border-radius: var(--radius-sm); background: transparent; color: inherit; text-align: left; }
.snapshot-button:hover { background: var(--surface-sunken); }
.snapshot-main { font-weight: 600; color: var(--fg); }
.snapshot-time { color: var(--faint); font-family: var(--font-mono); font-size: var(--text-xs); }
.snapshot-reason { flex: 1 1 220px; min-width: 0; color: var(--muted); font-size: var(--text-sm); overflow-wrap: anywhere; }

.gb-adjust-dialog { max-width: 580px; }
.gb-adjust-form { display: grid; gap: 14px; }
.gb-adjust-grid { display: flex; flex-wrap: wrap; align-items: flex-end; gap: 12px; }
.gb-adjust-grid label { flex: 1 1 180px; }
.gb-adjust-grid .is-wide { flex-basis: 100%; }
.gb-adjust-actions { margin: 2px -20px -20px; }

/* ── 响应式 ─────────────────────────────────────────────────────────── */
@media (max-width: 1100px) {
  .gb-publish-stack { grid-template-columns: minmax(0, 1fr); }
}
@media (max-width: 900px) {
  .gb-context-side { width: 100%; justify-content: space-between; margin-left: 0; }
  .gb-context-status { justify-content: flex-start; }
  .gradebook-page .gb-metrics { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .gradebook-page .gb-metrics .metric:nth-child(2n) { border-right: 0; }
  .gradebook-page .gb-metrics .metric:nth-child(-n + 2) { border-bottom: 1px solid var(--border); }
  .gb-card-head { padding: 12px 14px; }
  .gb-card-body, .gb-config-form { padding: 14px; }
  .gb-sheet-notes, .gb-sheet-tools, .gb-workqueue, .gb-table-footer { padding-left: 14px; padding-right: 14px; }
  .gb-issue-chips { padding-left: 14px; padding-right: 14px; }
  .student-total { grid-template-columns: 1fr; }
  .gb-adjust-actions { margin: 2px -14px -14px; }
}
@media (max-width: 700px) {
  .gb-context-bar { align-items: stretch; padding: 12px 14px; }
  .gb-context-mark { display: none; }
  .gb-context-main { align-items: stretch; }
  .offering-picker { flex-basis: 100%; max-width: none; }
  .gb-context-meta { padding-bottom: 0; }
  .gb-context-side { align-items: center; }
  .gb-context-side .btn { flex: none; }
  .gb-viewbar { align-items: stretch; }
  .gb-viewbar .segmented { overflow-x: auto; max-width: 100%; }
  .gb-viewbar-actions { justify-content: flex-start; }
  .gb-sheet-tools { align-items: stretch; }
  .gb-sheet-search { flex-basis: 100%; max-width: none; min-width: 0; }
  .gb-compact-field { flex: 1 1 150px; }
  .gb-compact-field .ds-select { flex: 1; width: auto; min-width: 0; }
  .gb-sheet-count { margin-left: 0; }
  .gb-workqueue { align-items: flex-start; flex-wrap: wrap; }
  .gb-workqueue-copy { flex-basis: calc(100% - 44px); }
  .gb-workqueue .btn { width: 100%; justify-content: center; margin-left: 0; }
  .gb-restore { margin: 0 14px 14px; }
  .category-heading { grid-template-columns: 30px minmax(0, 1fr); align-items: stretch; }
  .category-heading label, .category-heading label:nth-of-type(3) { grid-column: 2; max-width: none; }
  .category-heading .btn, .column-editor .btn, .gb-restore-controls .btn { width: 100%; justify-content: center; }
  .category-heading .btn { grid-column: 1 / -1; justify-self: stretch; }
  .category-index { grid-column: 1; grid-row: 1; align-self: end; margin-bottom: 8px; }
  .column-summary { flex-wrap: wrap; gap: 6px 10px; }
  .column-summary-toggle { margin-left: auto; }
  .column-editor, .gb-restore-controls { align-items: stretch; }
  .column-editor label, .gb-restore-controls label { flex-basis: 100%; max-width: none; }
  .category-foot { align-items: stretch; }
  .category-foot .btn { margin-left: 0; width: 100%; }
  .gb-config-footer { align-items: stretch; }
  .gb-total { margin-right: 0; }
  .gb-config-actions { width: 100%; }
  .gb-config-actions .btn { flex: 1; }
  .gb-checklist { grid-template-columns: minmax(0, 1fr); }
  .gb-publish-form .btn, .gb-adjust-actions .btn { flex: 1 1 auto; }
  .snapshot-list li { align-items: flex-start; }
  .snapshot-button { flex-wrap: wrap; }
  .gb-versions-body { padding: 10px 14px 14px; }
  .gb-table-footer { align-items: flex-start; flex-direction: column; gap: 2px; }
}
@media (max-width: 420px) {
  .gradebook-page .gb-metrics .metric { padding: 10px 12px; gap: 8px; }
  .gb-metrics .m-sub { display: none; }
  .gb-context-status .badge { font-size: var(--text-xs); }
  .gb-context-side { align-items: flex-start; flex-direction: column; }
  .gb-context-side .btn { width: 100%; justify-content: center; }
  .gb-viewbar-actions { width: 100%; }
  .gb-viewbar-actions .btn { flex: 1; justify-content: center; }
  .gb-card-head { align-items: flex-start; }
  .gb-title-line { gap: 8px; }
  .gb-config-actions { flex-direction: column; }
}
</style>
