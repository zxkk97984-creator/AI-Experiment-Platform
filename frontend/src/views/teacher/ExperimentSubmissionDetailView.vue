<script setup>
// F03/F04 普通实验评分工作台（教师 A01 全宽双栏）。
// - 学生代码 / 输出 / 任务要求 / 历史在左，教师评分面板在右；默认不遮挡证据。
// - 发布携带 expected_revision + operation_id；服务端确认成功后才进入下一份。
// - 409 REVIEW_CONFLICT 保留本地草稿，展示打开时 / 当前生效 / 本页草稿，
//   只在明确重审确认后基于最新 revision 再次提交。
// - LabSubmission 继续使用原专用复核组件，绝不走普通评分 PATCH。
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { marked } from 'marked'
import { experimentsAPI } from '../../api/experiments.js'
import { submissionsAPI } from '../../api/submissions.js'
import { useAppStore } from '../../stores/app.js'
import { useAuthStore } from '../../stores/auth.js'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import SafeHtml from '../../components/common/SafeHtml.vue'
import SubmissionSnapshotCell from '../../components/teacher/SubmissionSnapshotCell.vue'
import ExperimentGradingPanel from '../../components/submission/ExperimentGradingPanel.vue'
import ReviewConflictDialog from '../../components/submission/ReviewConflictDialog.vue'
import LabReviewPanel from '../../components/labs/LabReviewPanel.vue'
import StageClassProgressPanel from '../../components/labs/StageClassProgressPanel.vue'
import { formatDateTime } from '../../utils/format.js'
import { createLatestRequestGuard } from '../../utils/latestRequest.js'
import { sanitizeHtml } from '../../utils/sanitize.js'
import {
  buildExperimentDraftKey, fetchExperimentReviewHistory, newOperationId, normalizeReviewHistory, parseApiError, parseReviewConflict, removeExperimentDraft, reviewSnapshot,
} from '../../components/submission/experimentReview.js'
import {
  positiveInt, readString, rolePrefix, safeReturnTo,
} from '../../components/submission/queryState.js'
import { useSubmissionContext } from '../../components/submission/useSubmissionContext.js'

const route = useRoute()
const router = useRouter()
const app = useAppStore()
const auth = useAuthStore()
const context = useSubmissionContext()

const id = computed(() => positiveInt(route.params?.id) || route.params?.id)
const area = computed(() => (String(route.path || '').startsWith('/admin') || auth.isAdmin ? 'admin' : 'teacher'))
const isAdmin = computed(() => area.value === 'admin')
const prefix = computed(() => rolePrefix(area.value))
const defaultReturn = computed(() => `${prefix.value}/submissions/unified`)
const returnTo = computed(() => {
  const candidate = safeReturnTo(readString(route.query?.return_to, ''))
  return candidate && (candidate === prefix.value || candidate.startsWith(`${prefix.value}/`) || candidate.startsWith(`${prefix.value}?`))
    ? candidate
    : defaultReturn.value
})
const returnSource = computed(() => (returnTo.value.includes('/submissions/unified') ? 'unified' : 'experiment-queue'))
const teacherId = computed(() => auth.user?.id ?? auth.user?.username ?? 'anon')

const submission = ref(null)
const effectiveSubmission = ref(null)
const loading = ref(true)
const loadError = ref(false)
const forbidden = ref(false)
const notFound = ref(false)
const saving = ref(false)
const serverError = ref('')
const accessLost = ref(false)
const finishedBatch = ref(false)
const showEmptyCells = ref(false)
const labEnabled = ref(false)
const payloadReadonly = ref(false)
const activeTab = ref('submission')
const panelRef = ref(null)

const history = ref([])
const historyLoading = ref(false)
const historyError = ref('')
const historyLoaded = ref(false)

const queueItems = ref([])
const queueError = ref(false)

const conflict = reactive({
  open: false,
  submissionId: null,
  baseline: {},
  current: null,
  currentRevision: null,
  loadingCurrent: false,
  permissionLost: false,
  loadError: '',
  submitting: false,
  submitError: '',
})
const draftForDialog = ref({ scoreText: '未填写', feedback: '' })
let pendingPublish = null
let reconfirmOperation = null

const detailGuard = createLatestRequestGuard()
const historyGuard = createLatestRequestGuard()
const queueGuard = createLatestRequestGuard()
const saveGuard = createLatestRequestGuard()
const conflictGuard = createLatestRequestGuard()
let disposed = false

function normalizeId(value) {
  return value == null || value === '' ? '' : String(value)
}

function resolvedSubmissionId() {
  const routeId = normalizeId(id.value)
  const loadedId = normalizeId(submission.value?.id)
  if (!routeId || !loadedId || routeId !== loadedId) return ''
  return loadedId
}

function clearStoredDraftFor(targetId, { teacher = teacherId.value, source = returnSource.value } = {}) {
  if (!targetId) return
  removeExperimentDraft(buildExperimentDraftKey({ teacherId: teacher, submissionId: targetId, source }))
}

function queueIndexFor(targetId) {
  const key = normalizeId(targetId)
  if (!key) return -1
  return queueItems.value.findIndex((item) => String(item.id) === key)
}

function prevItemFor(targetId) {
  const index = queueIndexFor(targetId)
  return index > 0 ? queueItems.value[index - 1] : null
}

function nextItemFor(targetId) {
  const index = queueIndexFor(targetId)
  return index >= 0 ? queueItems.value[index + 1] || null : null
}

function resetConflictState() {
  conflictGuard.invalidate()
  conflict.open = false
  conflict.submissionId = null
  conflict.baseline = {}
  conflict.current = null
  conflict.currentRevision = null
  conflict.loadingCurrent = false
  conflict.permissionLost = false
  conflict.loadError = ''
  conflict.submitting = false
  conflict.submitError = ''
  draftForDialog.value = { scoreText: '未填写', feedback: '' }
  pendingPublish = null
  reconfirmOperation = null
}

function normalizeSnapshotOutputs(raw) {
  if (!raw) return null
  if (Array.isArray(raw)) {
    return {
      outputs: raw.map((item) => (
        item && typeof item === 'object' && !item.msg_type && !item.output_type && item.type
          ? { ...item, msg_type: item.type }
          : item
      )),
    }
  }
  return raw
}

function renderTaskMarkdown(source) {
  const raw = String(source || '')
  if (!raw.trim()) return ''
  try {
    const html = marked.parse(raw, { async: false })
    return sanitizeHtml(typeof html === 'string' ? html : '')
  } catch {
    return sanitizeHtml(raw)
  }
}

const cells = computed(() => {
  const detail = submission.value
  if (!detail?.cells_snapshot) return []
  const cellMap = detail.cell_metadata || {}
  const outputs = detail.outputs_snapshot || {}
  return Object.entries(detail.cells_snapshot).map(([cellId, source], index) => {
    const meta = cellMap[cellId] || {}
    return {
      id: cellId,
      // Historical data may nest {"cells": {...}}; never crash on non-string source.
      source: typeof source === 'string' ? source : '',
      type: meta.type || 'code',
      order: meta.order ?? index,
      outputs: normalizeSnapshotOutputs(outputs[cellId]),
    }
  }).sort((a, b) => a.order - b.order)
})
const nonEmptyCells = computed(() => cells.value.filter((cell) => cell.source.trim() || cell.outputs?.outputs?.length))
const visibleCells = computed(() => (showEmptyCells.value ? cells.value : nonEmptyCells.value))
const emptyCellCount = computed(() => cells.value.length - nonEmptyCells.value.length)
const hasAnyOutput = computed(() => cells.value.some((cell) => {
  const out = cell.outputs
  return Boolean(out) && ((Array.isArray(out.outputs) && out.outputs.length > 0) || out.execution_count != null)
}))
const taskRequirement = computed(() => {
  const detail = submission.value || {}
  for (const key of ['task_requirement', 'entry_description', 'task_description', 'description', 'requirements', 'requirement', 'prompt']) {
    const value = detail[key]
    if (typeof value === 'string' && value.trim()) return value.trim()
  }
  return ''
})
const taskRequirementHtml = computed(() => renderTaskMarkdown(taskRequirement.value))
const taskRequirementSourceLabel = computed(() => {
  const source = submission.value?.task_requirement_source
  if (source === 'lesson') return '来自课时实验说明'
  if (source === 'module') return '来自实验模块说明'
  if (source === 'assessment') return '来自自动评测任务要求'
  if (source === 'template') return '来自冻结 Notebook 模板讲解'
  return ''
})
const extraAssessmentRequirements = computed(() => {
  const raw = String(submission.value?.assessment_requirements || '').trim()
  if (!raw || raw === taskRequirement.value) return ''
  return raw
})
const extraAssessmentHtml = computed(() => renderTaskMarkdown(extraAssessmentRequirements.value))
const templatePromptCells = computed(() => {
  const detail = submission.value || {}
  const list = Array.isArray(detail.task_prompt_cells) ? detail.task_prompt_cells : []
  // When primary task_requirement already came from the template prompt cells, avoid duplicating them.
  if (detail.task_requirement_source === 'template') return []
  return list
    .filter((cell) => cell && typeof cell.source === 'string' && cell.source.trim())
    .map((cell, idx) => ({
      id: cell.id || `prompt-${idx}`,
      order: cell.order ?? idx,
      source: cell.source.trim(),
      html: renderTaskMarkdown(cell.source.trim()),
    }))
})
const currentGradingReturnPath = computed(() => {
  if (route.fullPath && route.fullPath.startsWith(prefix.value)) return route.fullPath
  const basePath = `${prefix.value}/submissions/${submission.value?.id ?? id.value}`
  return returnTo.value && returnTo.value !== defaultReturn.value
    ? `${basePath}?return_to=${encodeURIComponent(returnTo.value)}`
    : basePath
})
const sourceExperimentLink = computed(() => {
  const detail = submission.value
  if (!detail) return null
  const status = detail.source_experiment_status
  const target = detail.source_experiment_target
  const returnQuery = { return_to: currentGradingReturnPath.value }
  if (status === 'available' || (!status && (detail.template_id || detail.course_id))) {
    if (target === 'module_studio' || (!target && detail.entry_type === 'module' && detail.entry_id && detail.template_id)) {
      if (detail.entry_id && detail.template_id) {
        return {
          label: '查看原实验模板',
          to: { path: `${prefix.value}/experiments/${detail.entry_id}/studio/${detail.template_id}`, query: returnQuery },
        }
      }
    }
    if (target === 'studio' || (!target && detail.entry_type === 'lesson' && detail.course_id && detail.template_id)) {
      if (detail.course_id && detail.template_id) {
        return {
          label: '查看原实验模板',
          to: { path: `${prefix.value}/courses/${detail.course_id}/studio/${detail.template_id}`, query: returnQuery },
        }
      }
    }
    if (target === 'course_manage' && detail.course_id) {
      const query = { ...returnQuery }
      if (detail.offering_id) query.offering_id = String(detail.offering_id)
      if (detail.entry_id) query.lesson_id = String(detail.entry_id)
      return {
        label: '查看所属课程实验',
        to: { path: `${prefix.value}/courses/${detail.course_id}/manage`, query },
      }
    }
  }
  return null
})
const sourceExperimentNotice = computed(() => {
  const detail = submission.value
  if (!detail) return ''
  if (sourceExperimentLink.value) return ''
  if (detail.source_experiment_unavailable_reason) return detail.source_experiment_unavailable_reason
  const status = detail.source_experiment_status
  if (status === 'deleted') return '原实验已删除，无法跳转查看原页面；下方展示提交时冻结的原始任务说明（若有）。'
  if (status === 'unauthorized') return '当前账号无权打开原实验编辑页，可直接在下方核对原始任务要求。'
  if (status === 'missing') return '该提交未关联可打开的原实验模板。'
  return ''
})
const taskEmptyReason = computed(() => {
  const status = submission.value?.source_experiment_status
  if (status === 'deleted') return '原实验已被删除，且冻结模板中未包含只读任务说明单元格。'
  if (status === 'unauthorized') return '原实验未配置公开任务要求，且当前账号无权编辑原实验模板。'
  if (sourceExperimentLink.value) return '该实验暂未填写任务要求说明，可点击右上角前往原实验补充或核对实验正文。'
  return '原实验未配置任务要求或只读任务说明单元格。'
})
function openSourceExperiment() {
  if (!sourceExperimentLink.value) return
  router.push(sourceExperimentLink.value.to)
}
const isReadonly = computed(() => payloadReadonly.value)
const blockedReason = computed(() => {
  if (accessLost.value) return '你已无权查看或修改这份提交的最新评分；本页草稿仅保留在本机，不会自动上传。'
  if (isReadonly.value) return '当前学期已关闭或教学班只读，不能修改评分。'
  return ''
})
const headingContext = computed(() => {
  const detail = submission.value || {}
  const fromContext = isAdmin.value ? null : context.currentOffering.value
  const course = detail.course_name || fromContext?.course_title || fromContext?.course_name || ''
  const className = detail.class_name || detail.offering_name || fromContext?.class_name || fromContext?.name || ''
  const code = detail.offering_code || fromContext?.offering_code || fromContext?.code || ''
  const term = detail.term_name || fromContext?.term_name || ''
  const isolated = !className && !detail.offering_id && detail.entry_type === 'module'
  return {
    course,
    className: className || (isolated ? '独立实验' : ''),
    code,
    term,
  }
})

const currentIndex = computed(() => queueIndexFor(submission.value?.id))
const prevItem = computed(() => prevItemFor(submission.value?.id))
const nextItem = computed(() => nextItemFor(submission.value?.id))
const positionText = computed(() => (currentIndex.value >= 0 ? `${currentIndex.value + 1} / ${queueItems.value.length}` : ''))

const backLabel = computed(() => (returnSource.value === 'unified' ? '返回提交与评分' : '返回批改队列'))

function showToast(message, type = 'info') {
  try { app.showToast(message, type) } catch { /* toast is optional in isolation */ }
}

function mergeSavedResponse(saved, payload, baseline) {
  const source = saved && typeof saved === 'object' ? saved : {}
  const next = { ...(baseline || {}), ...source }
  if (!('score' in source) && payload && 'score' in payload) next.score = payload.score
  if (!('feedback' in source) && payload && 'feedback' in payload) next.feedback = payload.feedback
  if (!Number.isInteger(source.review_revision) && Number.isInteger(baseline?.review_revision)) {
    next.review_revision = baseline.review_revision + 1
  }
  return next
}

async function loadDetail({ silent = false, keepPanel = false, expectedId = id.value } = {}) {
  const requestedId = normalizeId(expectedId)
  const token = detailGuard.begin()
  if (!silent) loading.value = true
  loadError.value = false
  forbidden.value = false
  notFound.value = false
  try {
    const res = await experimentsAPI.getSubmission(expectedId)
    if (disposed || !detailGuard.isLatest(token) || normalizeId(id.value) !== requestedId) return null
    const data = res.data
    if (data?.id != null && normalizeId(data.id) !== requestedId) {
      if (silent) return null
      submission.value = null
      effectiveSubmission.value = null
      loadError.value = true
      return null
    }
    submission.value = data
    effectiveSubmission.value = { ...data }
    labEnabled.value = Boolean(data?.lab_enabled)
    payloadReadonly.value = Boolean(data?.read_only ?? data?.readonly ?? false)
    if (!keepPanel) serverError.value = ''
    return data
  } catch (error) {
    if (disposed || !detailGuard.isLatest(token) || normalizeId(id.value) !== requestedId) return null
    const parsed = parseApiError(error)
    if (silent) throw error
    if (parsed.status === 403 || ['FORBIDDEN', 'OFFERING_NOT_FOUND'].includes(parsed.code)) forbidden.value = true
    else if (parsed.status === 404 || ['SUBMISSION_NOT_FOUND', 'RECORD_NOT_FOUND', 'RECORD_SCOPE_CHANGED'].includes(parsed.code)) notFound.value = true
    else loadError.value = true
    return null
  } finally {
    if (!silent && !disposed && detailGuard.isLatest(token)) loading.value = false
  }
}

async function loadHistory({ force = false, expectedId = id.value } = {}) {
  if (!force && (historyLoading.value || historyLoaded.value)) return
  const requestedId = normalizeId(expectedId)
  const token = historyGuard.begin()
  historyLoading.value = true
  historyError.value = ''
  try {
    const res = await fetchExperimentReviewHistory(expectedId)
    if (disposed || !historyGuard.isLatest(token) || normalizeId(id.value) !== requestedId) return
    history.value = normalizeReviewHistory(res?.data)
    historyLoaded.value = true
  } catch {
    if (disposed || !historyGuard.isLatest(token) || normalizeId(id.value) !== requestedId) return
    history.value = []
    historyError.value = '评分历史暂时无法读取；不影响查看本次提交与评分。'
  } finally {
    if (!disposed && historyGuard.isLatest(token)) historyLoading.value = false
  }
}

function openHistory() {
  activeTab.value = 'history'
  loadHistory()
}

function queueParamsFromReturn() {
  let parsed
  try { parsed = new URL(returnTo.value, 'http://dai.internal') } catch { return null }
  return { pathname: parsed.pathname, search: new URLSearchParams(parsed.search) }
}

async function loadQueue() {
  const token = queueGuard.begin()
  const expectedReturn = returnTo.value
  queueError.value = false
  queueItems.value = []
  const target = queueParamsFromReturn()
  if (!target) return
  try {
    if (target.pathname.endsWith('/submissions/unified') && typeof submissionsAPI.unified === 'function') {
      const params = { page: 1, page_size: 100 }
      for (const key of ['q', 'course_id', 'offering_id', 'kind', 'status', 'entry_id', 'entry_type', 'sort']) {
        if (searchValue(target.search, key)) params[key] = searchValue(target.search, key)
      }
      for (const key of ['course_id', 'offering_id', 'entry_id']) if (params[key]) params[key] = Number(params[key])
      if (!params.kind) params.kind = 'experiment'
      if (!params.status) params.status = 'pending'
      const res = await submissionsAPI.unified(params)
      if (disposed || !queueGuard.isLatest(token) || returnTo.value !== expectedReturn) return
      const rows = Array.isArray(res.data?.items) ? res.data.items : []
      queueItems.value = rows.filter((row) => row.kind === 'experiment').map((row) => ({
        id: row.id, title: row.entry_title, studentName: row.student_name, score: row.score,
      }))
    } else if (target.pathname.endsWith('/submissions') && typeof experimentsAPI.listSubmissions === 'function') {
      const params = { page: 1, page_size: 100 }
      for (const key of ['q', 'course_id', 'entry_id', 'entry_type', 'review_status', 'sort']) {
        const value = searchValue(target.search, key)
        if (value) params[key] = value
      }
      for (const key of ['course_id', 'entry_id']) if (params[key]) params[key] = Number(params[key])
      if (!params.sort) params.sort = 'submitted_desc'
      if (params.review_status === 'all') delete params.review_status
      else if (!params.review_status) params.review_status = 'pending'
      const res = await experimentsAPI.listSubmissions(params)
      if (disposed || !queueGuard.isLatest(token) || returnTo.value !== expectedReturn) return
      const rows = Array.isArray(res.data?.items) ? res.data.items : []
      queueItems.value = rows.map((row) => ({
        id: row.id, title: row.entry_name, studentName: row.student_name, score: row.score,
      }))
    } else {
      queueItems.value = []
    }
  } catch {
    if (disposed || !queueGuard.isLatest(token) || returnTo.value !== expectedReturn) return
    queueError.value = true
    queueItems.value = []
  }
}
function searchValue(search, key) {
  return search instanceof URLSearchParams ? search.get(key) : ''
}

function detailRouteFor(targetId) {
  return { path: `${prefix.value}/submissions/${targetId}`, query: { return_to: returnTo.value } }
}
function goSibling(item) {
  if (!item || saving.value) return
  router.push(detailRouteFor(item.id))
}
function goBack() {
  router.push(returnTo.value)
}

async function reloadAfterSave(expectedId = id.value) {
  const targetId = normalizeId(expectedId)
  try {
    const data = await loadDetail({ silent: true, keepPanel: true, expectedId })
    if (disposed || normalizeId(id.value) !== targetId) return
    if (data) {
      submission.value = data
      effectiveSubmission.value = { ...data }
      labEnabled.value = Boolean(data.lab_enabled)
    }
  } catch {
    // The save already succeeded; keep the server response as the visible baseline.
  }
  if (disposed || normalizeId(id.value) !== targetId) return
  await loadHistory({ force: true, expectedId })
}

async function performSave(payload, intent, { targetId: explicitTargetId } = {}) {
  const currentId = resolvedSubmissionId()
  const targetId = explicitTargetId != null ? normalizeId(explicitTargetId) : currentId
  if (!targetId || !currentId || targetId !== currentId) {
    serverError.value = '当前提交记录与页面编号不一致，已取消保存，请刷新后再试。'
    return { ok: false, conflict: false, stale: true, message: serverError.value }
  }
  const apiTargetId = submission.value.id
  const saveToken = saveGuard.begin()
  const teacherKey = teacherId.value
  const sourceKey = returnSource.value
  const isSameSaveContext = () => (
    !disposed
    && saveGuard.isLatest(saveToken)
    && normalizeId(id.value) === targetId
    && normalizeId(submission.value?.id) === targetId
  )
  saving.value = true
  serverError.value = ''
  try {
    const res = await experimentsAPI.updateReview(apiTargetId, payload)
    // 服务端确认成功后若页面已切换或卸载，只清理原记录本地草稿，不触碰当前页状态或触发自动跳转。
    if (!isSameSaveContext()) {
      clearStoredDraftFor(targetId, { teacher: teacherKey, source: sourceKey })
      return { ok: true, navigated: false, stale: true }
    }
    const baseline = effectiveSubmission.value || submission.value
    const saved = mergeSavedResponse(res?.data, payload, baseline)
    effectiveSubmission.value = saved
    submission.value = { ...submission.value, ...saved }
    panelRef.value?.markPublished(saved)
    resetConflictState()
    accessLost.value = false
    finishedBatch.value = false
    await loadHistory({ force: true, expectedId: apiTargetId })
    if (!isSameSaveContext()) return { ok: true, navigated: false, stale: true }
    const next = nextItemFor(targetId)
    if (intent === 'next' && next && String(next.id) !== targetId) {
      showToast('评分已发布，正在进入下一份', 'success')
      router.push(detailRouteFor(next.id))
      return { ok: true, navigated: true }
    }
    await reloadAfterSave(apiTargetId)
    if (!isSameSaveContext()) return { ok: true, navigated: false, stale: true }
    if (intent === 'next' && !nextItemFor(targetId)) {
      finishedBatch.value = true
      showToast('评分已发布，本批已处理到最后一份', 'success')
    } else {
      showToast('评分已发布', 'success')
    }
    return { ok: true, navigated: false }
  } catch (error) {
    if (!isSameSaveContext()) return { ok: false, conflict: false, stale: true }
    const parsed = parseApiError(error)
    const isConflict = parsed.status === 409 && (parsed.code === 'REVIEW_CONFLICT' || parsed.fields?.current || parsed.fields?.current_revision != null)
    if (isConflict) {
      await openConflict(error, apiTargetId)
      return { ok: false, conflict: true, error: parsed }
    }
    let message = parsed.message || '评分保存失败，草稿已保留，请稍后重试。'
    if (parsed.code === 'OFFERING_READ_ONLY') message = parsed.message || '当前学期或教学班只读，不能保存评分。'
    if (parsed.code === 'LAB_REVIEW_REQUIRED') message = parsed.message || '该提交需使用实验评测复核入口并填写改分原因。'
    if (parsed.code === 'REASON_REQUIRED') message = parsed.message || '已有分数再次改分时必须填写改分原因。'
    if (parsed.code === 'INVALID_SCORE') message = parsed.message || '分数不符合规则（0–100，新改分需 0.5 步长）。'
    if (parsed.status === 403 || parsed.code === 'FORBIDDEN') {
      accessLost.value = true
      message = '你已无权修改这份提交的评分；本页草稿仍保留在本机。'
    }
    serverError.value = message
    return { ok: false, conflict: false, message }
  } finally {
    if (!disposed && saveGuard.isLatest(saveToken)) saving.value = false
  }
}

async function openConflict(error, expectedTargetId = submission.value?.id) {
  const targetId = normalizeId(expectedTargetId)
  if (!targetId || targetId !== resolvedSubmissionId()) return
  const token = conflictGuard.begin()
  const parsed = parseReviewConflict(error)
  conflict.submissionId = targetId
  conflict.baseline = reviewSnapshot(effectiveSubmission.value || submission.value)
  conflict.current = parsed.current
  conflict.currentRevision = parsed.currentRevision
  conflict.permissionLost = parsed.permissionLost
  conflict.loadError = ''
  conflict.submitError = ''
  conflict.submitting = false
  draftForDialog.value = panelRef.value?.getDraft() || { scoreText: '未填写', feedback: '' }
  conflict.open = true
  if (conflict.permissionLost) accessLost.value = true
  if (conflict.current || conflict.permissionLost) return
  // The 409 response only includes `current` when the teacher may still view it.
  // With an older backend / omitted payload, refresh the safe read-only detail.
  conflict.loadingCurrent = true
  try {
    const res = await experimentsAPI.getSubmission(expectedTargetId)
    if (disposed || !conflictGuard.isLatest(token) || resolvedSubmissionId() !== targetId) return
    if (res.data?.id != null && normalizeId(res.data.id) !== targetId) {
      conflict.loadError = '返回的最新评分与当前提交不一致，请刷新详情后重试。'
      return
    }
    conflict.current = res.data
    if (Number.isInteger(res.data?.review_revision)) conflict.currentRevision = res.data.review_revision
  } catch (readError) {
    if (disposed || !conflictGuard.isLatest(token) || resolvedSubmissionId() !== targetId) return
    const parsedRead = parseApiError(readError)
    if ([403, 404].includes(parsedRead.status) || ['FORBIDDEN', 'SUBMISSION_NOT_FOUND', 'RECORD_NOT_FOUND', 'OFFERING_NOT_FOUND'].includes(parsedRead.code)) {
      conflict.permissionLost = true
      accessLost.value = true
    } else {
      conflict.loadError = '无法读取当前生效版本，请检查网络后重试。'
    }
  } finally {
    if (!disposed && conflictGuard.isLatest(token)) conflict.loadingCurrent = false
  }
}

async function onPublish({ payload, intent }) {
  if (saving.value) return
  const targetId = resolvedSubmissionId()
  if (!targetId) {
    serverError.value = '当前提交记录与页面编号不一致，已取消保存，请刷新后再试。'
    return
  }
  pendingPublish = { submissionId: targetId, payload, intent }
  await performSave(payload, intent, { targetId })
}

function adoptConflictCurrent() {
  if (!conflict.current || conflict.loadingCurrent || conflict.permissionLost || saving.value) return
  const targetId = resolvedSubmissionId()
  if (!targetId || conflict.submissionId !== targetId || (conflict.current?.id != null && normalizeId(conflict.current.id) !== targetId)) {
    resetConflictState()
    return
  }
  const current = conflict.current
  const currentRevision = Number.isInteger(conflict.currentRevision)
    ? conflict.currentRevision
    : Number.isInteger(current.review_revision) ? current.review_revision : effectiveSubmission.value?.review_revision
  const merged = { ...(effectiveSubmission.value || {}), ...current, review_revision: currentRevision }
  panelRef.value?.adoptCurrent(current)
  effectiveSubmission.value = merged
  submission.value = { ...(submission.value || {}), ...current, review_revision: currentRevision }
  resetConflictState()
  serverError.value = ''
  accessLost.value = false
  showToast('已采用当前生效版本，可在此基础修改', 'info')
}

async function reconfirmConflict(options = {}) {
  if (!pendingPublish || conflict.submitting || saving.value) return
  const targetId = resolvedSubmissionId()
  if (!targetId || pendingPublish.submissionId !== targetId || conflict.submissionId !== targetId) {
    resetConflictState()
    serverError.value = '当前提交记录已变化，已取消旧冲突弹窗提交，请核对最新记录后再操作。'
    return
  }
  const revision = Number.isInteger(conflict.currentRevision) ? conflict.currentRevision : conflict.current?.review_revision
  if (!Number.isInteger(revision)) {
    conflict.submitError = '当前版本缺少修订号，请刷新详情后再试；本页草稿已保留。'
    return
  }
  const extraReason = typeof options?.reason === 'string' ? options.reason.trim() : ''
  const currentScore = conflict.current?.score
  const nextScore = 'score' in pendingPublish.payload ? pendingPublish.payload.score : null
  const reasonNeeded = currentScore != null && nextScore != null && Number(nextScore) !== Number(currentScore)
  const mergedReason = extraReason || String(pendingPublish.payload.reason || '').trim()
  if (reasonNeeded && !mergedReason) {
    conflict.submitError = '已有分数再次改分时必须填写改分原因。'
    return
  }
  conflict.submitting = true
  conflict.submitError = ''
  const basePayload = { ...pendingPublish.payload, expected_revision: revision }
  if (mergedReason) basePayload.reason = mergedReason
  delete basePayload.operation_id
  const signature = JSON.stringify(basePayload)
  if (!reconfirmOperation || reconfirmOperation.signature !== signature) {
    reconfirmOperation = { signature, id: newOperationId() }
  }
  const payload = { ...basePayload, operation_id: reconfirmOperation.id }
  const result = await performSave(payload, pendingPublish.intent, { targetId })
  if (!result.ok && !result.stale && !disposed && resolvedSubmissionId() === targetId && conflict.submissionId === targetId) {
    conflict.submitting = false
    if (result.conflict) conflict.submitError = '评分在此期间又被其他页面更新，请重新核对当前生效版本后再次明确确认。'
    else conflict.submitError = result.message || '重新提交失败，本页草稿已保留。'
  }
}

function onDialogModelValue(value) {
  if (value) return
  if (conflict.submitting || saving.value) return
  conflict.open = false
  conflict.submitError = ''
  if (pendingPublish && pendingPublish.submissionId === resolvedSubmissionId()) {
    serverError.value = '这份提交已在其他页面更新：本页草稿已保留，请先核对当前生效版本后再决定是否重新提交。'
  }
}

function onLabReviewed() {
  reloadAfterSave(submission.value?.id ?? id.value)
}

function resetForRoute() {
  detailGuard.invalidate()
  historyGuard.invalidate()
  saveGuard.invalidate()
  saving.value = false
  resetConflictState()
  serverError.value = ''
  accessLost.value = false
  finishedBatch.value = false
  showEmptyCells.value = false
  activeTab.value = 'submission'
  history.value = []
  historyLoading.value = false
  historyLoaded.value = false
  historyError.value = ''
  labEnabled.value = false
  payloadReadonly.value = false
  submission.value = null
  effectiveSubmission.value = null
}

watch(
  [id, () => submission.value?.id],
  () => {
    if (conflict.open && conflict.submissionId !== resolvedSubmissionId()) {
      resetConflictState()
    }
  },
)

watch(() => route.params?.id, (next, previous) => {
  if (next == null || String(next) === String(previous)) return
  resetForRoute()
  loadDetail()
})

watch(() => route.query?.return_to, (next, previous) => {
  if (next === previous) return
  loadQueue()
})

onMounted(() => {
  if (!isAdmin.value) context.load()
  loadDetail()
  loadQueue()
})
onBeforeUnmount(() => {
  disposed = true
  detailGuard.invalidate()
  historyGuard.invalidate()
  queueGuard.invalidate()
  saveGuard.invalidate()
  conflictGuard.invalidate()
})
</script>

<template>
  <AppLayout content-mode="workspace">
    <div class="ta-page detail-page">
      <div v-if="loading" class="sm-detail-skeleton" aria-label="正在加载提交详情" aria-busy="true">
        <div class="sk-title"></div>
        <div class="sk-sub"></div>
        <div class="sk-grid"><div class="sk-block"></div><div class="sk-block"></div></div>
      </div>

      <template v-else-if="forbidden">
        <div class="sm-state" role="alert">
          <AppIcon name="warning" :size="26" />
          <h2>无权查看这份提交</h2>
          <p>你已不在此课程或教学班的权限范围内，无法查看学生提交或评分。已有草稿仅保留在本机，不会自动上传。</p>
          <button type="button" class="ta-btn ta-btn-ghost" @click="goBack">{{ backLabel }}</button>
        </div>
      </template>

      <template v-else-if="notFound">
        <div class="sm-state">
          <AppIcon name="assignment" :size="26" />
          <h2>提交记录不存在或已不可见</h2>
          <p>该提交可能已被删除、撤回，或不在当前教学班的可见范围内。</p>
          <button type="button" class="ta-btn ta-btn-ghost" @click="goBack">{{ backLabel }}</button>
        </div>
      </template>

      <template v-else-if="loadError">
        <div class="sm-state" role="alert">
          <AppIcon name="warning" :size="26" />
          <h2>提交详情暂时无法加载</h2>
          <p>请检查网络连接后重试；返回来源与筛选仍保留在地址栏中。</p>
          <div class="sm-state-actions">
            <button type="button" class="ta-btn ta-btn-ghost" @click="loadDetail()">重新加载</button>
            <button type="button" class="ta-btn ta-btn-ghost" @click="goBack">{{ backLabel }}</button>
          </div>
        </div>
      </template>

      <template v-else-if="submission">
        <header class="sm-detail-head">
          <div class="sm-detail-title-wrap">
            <h1 class="sm-detail-title">{{ submission.entry_name || '未命名实验' }} <small>第 {{ submission.attempt_number || 1 }} 次提交</small></h1>
            <div class="sm-detail-sub">
              <button type="button" class="ta-link sm-back-link" @click="goBack">← {{ backLabel }}</button>
              <span class="sm-head-context">
                <template v-if="headingContext.course || headingContext.className">
                  <span>{{ headingContext.course || '当前教学班' }}</span>
                  <span class="sm-slash">/</span>
                  <span>{{ headingContext.className || '实验教学' }}</span>
                  <template v-if="headingContext.term"><span class="sm-slash">·</span><span>{{ headingContext.term }}</span></template>
                </template>
                <span v-else>独立实验</span>
              </span>
            </div>
          </div>
          <div class="sm-detail-nav">
            <button type="button" class="ta-btn ta-btn-ghost" :disabled="saving || !prevItem" @click="goSibling(prevItem)">上一份</button>
            <span class="sm-position" aria-live="polite">{{ positionText }}</span>
            <button type="button" class="ta-btn ta-btn-ghost" :disabled="saving || !nextItem" @click="goSibling(nextItem)">下一份</button>
          </div>
        </header>

        <div v-if="finishedBatch" class="ta-alert sm-success-banner" role="status">
          本批已处理到最后一份，评分已发布并记录历史。
          <button type="button" class="ta-link" @click="goBack">{{ backLabel }}</button>
        </div>
        <div v-if="labEnabled" class="ta-alert is-info" role="status">
          本次提交属于实验评测（LabSubmission）专用复核路径：请使用右侧的专用复核面板，普通评分入口不会绕过评测复核。
        </div>
        <div v-if="accessLost" class="ta-alert is-danger" role="alert">
          你已无权查看或修改这份提交的最新评分。本页草稿仍保留在本机，可复制评语后返回列表。
        </div>

        <div class="sm-workbench">
          <section class="sm-left">
            <div class="sm-tab-row">
              <nav class="ta-tabs sm-detail-tabs" role="tablist" aria-label="实验提交内容">
                <button type="button" role="tab" class="ta-tab" :class="{ 'is-active': activeTab === 'submission' }" :aria-selected="activeTab === 'submission'" @click="activeTab = 'submission'">学生提交</button>
                <button type="button" role="tab" class="ta-tab" :class="{ 'is-active': activeTab === 'task' }" :aria-selected="activeTab === 'task'" @click="activeTab = 'task'">任务要求</button>
                <button type="button" role="tab" class="ta-tab" :class="{ 'is-active': activeTab === 'history' }" :aria-selected="activeTab === 'history'" @click="activeTab = 'history'; loadHistory()">历史记录</button>
              </nav>
              <span class="sm-submitted-meta">{{ formatDateTime(submission.submitted_at) }} 提交</span>
            </div>

            <template v-if="activeTab === 'submission'">
              <div v-if="!hasAnyOutput" class="sm-no-output" role="status">
                学生提交前没有运行代码。当前只读快照中没有输出。
              </div>
              <div v-if="visibleCells.length" class="sm-cell-list">
                <SubmissionSnapshotCell v-for="cell in visibleCells" :key="cell.id" :cell="cell" />
              </div>
              <div v-else class="sm-empty-inline">该提交没有可展示的内容。</div>
              <footer v-if="emptyCellCount" class="sm-snapshot-footer">
                <span>{{ emptyCellCount }} 个空单元格{{ showEmptyCells ? '已展开' : '已收起' }}</span>
                <button type="button" class="ta-link" @click="showEmptyCells = !showEmptyCells">
                  {{ showEmptyCells ? '收起空单元格' : '展开全部' }}
                </button>
              </footer>
            </template>

            <template v-else-if="activeTab === 'task'">
              <div class="sm-prose-card" aria-label="原始实验任务要求">
                <div class="sm-task-head">
                  <div>
                    <h2>任务要求</h2>
                    <span v-if="taskRequirementSourceLabel" class="sm-muted-inline">{{ taskRequirementSourceLabel }}</span>
                  </div>
                  <button
                    v-if="sourceExperimentLink"
                    type="button"
                    class="ta-btn ta-btn-ghost ta-btn-sm sm-source-exp-link"
                    @click="openSourceExperiment"
                  >
                    {{ sourceExperimentLink.label }} →
                  </button>
                </div>

                <div v-if="sourceExperimentNotice" class="ta-alert is-warning" role="status">
                  {{ sourceExperimentNotice }}
                </div>

                <SafeHtml v-if="taskRequirementHtml" class="sm-prose sm-task-markdown" :html="taskRequirementHtml" />
                <p v-else class="sm-empty-inline">{{ taskEmptyReason }}</p>

                <div v-if="extraAssessmentHtml" class="sm-task-section">
                  <h3>自动评测评分要求</h3>
                  <SafeHtml class="sm-prose sm-task-markdown" :html="extraAssessmentHtml" />
                </div>

                <div v-if="templatePromptCells.length" class="sm-task-section" aria-label="原始模板任务说明">
                  <h3>原始 Notebook 任务说明（只读模板）</h3>
                  <div v-for="promptCell in templatePromptCells" :key="promptCell.id" class="sm-prompt-block">
                    <SafeHtml class="sm-prose sm-task-markdown" :html="promptCell.html" />
                  </div>
                </div>

                <p class="ta-help">以上仅展示教师发布的原始实验任务要求与只读模板说明，不含学生填写的单元格；提交快照为只读内容，评分不会改动学生代码或运行结果。</p>
              </div>
            </template>

            <template v-else>
              <div class="sm-prose-card" aria-label="评分历史">
                <div class="sm-history-head">
                  <h2>评分历史</h2>
                  <button type="button" class="ta-btn ta-btn-ghost ta-btn-sm" :disabled="historyLoading" @click="loadHistory({ force: true })">刷新历史</button>
                </div>
                <p v-if="historyLoading" class="sm-empty-inline" role="status">正在加载评分历史…</p>
                <div v-else-if="historyError" class="ta-alert is-warning" role="status">
                  {{ historyError }}
                  <button type="button" class="ta-link" @click="loadHistory({ force: true })">重试</button>
                </div>
                <ol v-else-if="history.length" class="sm-history-list">
                  <li v-for="item in history" :key="item.id ?? item.revision" class="sm-history-item">
                    <div class="sm-history-line">
                      <strong>{{ item.actionLabel }}</strong>
                      <span v-if="item.revision != null" class="sm-muted-inline">修订 {{ item.revision }}</span>
                      <span class="sm-muted-inline">{{ item.actorName }} · {{ formatDateTime(item.createdAt) }}</span>
                    </div>
                    <p class="sm-history-diff">
                      成绩：{{ item.scoreBefore ?? '未评分' }} → {{ item.scoreAfter ?? '未评分' }}
                    </p>
                    <p v-if="item.feedbackBefore !== item.feedbackAfter" class="sm-history-feedback">
                      评语：{{ item.feedbackBefore || '（空）' }} → {{ item.feedbackAfter || '（空）' }}
                    </p>
                    <p v-if="item.reason" class="sm-history-reason">原因：{{ item.reason }}</p>
                  </li>
                </ol>
                <p v-else class="sm-empty-inline">暂无评分历史记录。首次给分、改分与仅改评语会分别记录在这里。</p>
              </div>
            </template>
          </section>

          <div class="sm-right">
            <template v-if="labEnabled">
              <StageClassProgressPanel v-if="submission.record_id" :key="submission.record_id" :record-id="submission.record_id" />
              <LabReviewPanel :key="'lab-' + submission.id" :submission-id="submission.id" :enabled="labEnabled" @enabled="labEnabled = $event" @reviewed="onLabReviewed" />
            </template>
            <ExperimentGradingPanel
              v-else
              ref="panelRef"
              :key="'grade-' + submission.id"
              :submission="effectiveSubmission || submission"
              :saving="saving"
              :read-only="isReadonly || accessLost"
              :blocked-reason="blockedReason"
              :server-error="serverError"
              :teacher-id="teacherId"
              :source-key="returnSource"
              @publish="onPublish"
              @open-history="openHistory"
            />
          </div>
        </div>

        <ReviewConflictDialog
          :key="'conflict-' + (conflict.submissionId || submission.id || id)"
          :model-value="conflict.open"
          :baseline="conflict.baseline"
          :current="conflict.current"
          :current-revision="conflict.currentRevision"
          :draft="draftForDialog"
          :loading-current="conflict.loadingCurrent"
          :permission-lost="conflict.permissionLost"
          :load-error="conflict.loadError"
          :submitting="conflict.submitting || saving"
          :submit-error="conflict.submitError"
          @update:model-value="onDialogModelValue"
          @adopt-current="adoptConflictCurrent"
          @reconfirm="reconfirmConflict"
        />
      </template>
    </div>
  </AppLayout>
</template>

<style scoped>
.detail-page { display: flex; flex-direction: column; gap: 16px; min-width: 0; }
.sm-detail-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 20px; }
.sm-detail-title-wrap { min-width: 0; }
.sm-detail-title { margin: 0; font: 600 31px/1.2 var(--ta-title-font, Georgia, "Noto Serif SC", SimSun, serif); letter-spacing: -.01em; color: #202827; overflow-wrap: anywhere; }
.sm-detail-title small { margin-left: 12px; color: var(--ta-muted, #66706c); font: 400 13px/1.5 var(--ta-body-font, "Noto Sans SC", "Microsoft YaHei", sans-serif); white-space: nowrap; }
.sm-detail-sub { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 18px; margin-top: 10px; font-size: 13px; color: var(--ta-muted, #66706c); }
.sm-back-link { font-size: 13px; }
.sm-head-context { display: inline-flex; flex-wrap: wrap; gap: 6px 8px; }
.sm-slash { color: #a0a8a3; }
.sm-detail-nav { display: flex; align-items: center; gap: 10px; flex: none; }
.sm-detail-nav .ta-btn { min-width: 78px; }
.sm-position { min-width: 42px; text-align: center; color: #2e3835; font-size: 14px; font-variant-numeric: tabular-nums; white-space: nowrap; }
.sm-success-banner { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.sm-workbench { display: grid; grid-template-columns: minmax(0, 1fr) minmax(320px, 356px); align-items: start; gap: 36px; }
.sm-left { min-width: 0; }
.sm-right { min-width: 0; display: flex; flex-direction: column; gap: 16px; }
.sm-tab-row { display: flex; align-items: flex-end; justify-content: space-between; gap: 16px; border-bottom: 1px solid var(--ta-line-strong, #cfd5cf); }
.sm-detail-tabs { border-bottom: 0; flex: 1; min-width: 0; }
.sm-submitted-meta { padding-bottom: 10px; color: var(--ta-muted, #66706c); font-size: 13px; white-space: nowrap; }
.sm-no-output { margin: 18px 0 0; padding: 13px 16px; border-left: 3px solid #c59a4a; background: var(--ta-warm, #fff6df); color: #6d4a17; font-size: 13px; line-height: 1.65; }
.sm-cell-list { display: flex; flex-direction: column; gap: 14px; margin-top: 18px; }
.sm-snapshot-footer { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 12px 2px 0; color: var(--ta-muted, #66706c); font-size: 12px; }
.sm-prose-card { display: flex; flex-direction: column; gap: 10px; margin-top: 18px; padding: 20px 22px; border: 1px solid var(--ta-line, #e1e4df); border-radius: 4px; background: #fff; }
.sm-prose-card h2 { margin: 0; font: 600 19px/1.35 var(--ta-title-font, Georgia, "Noto Serif SC", SimSun, serif); color: #202827; }
.sm-prose-card h3 { margin: 0 0 8px; font: 600 15px/1.4 var(--ta-title-font, Georgia, "Noto Serif SC", SimSun, serif); color: #202827; }
.sm-task-head { display: flex; flex-wrap: wrap; align-items: flex-start; justify-content: space-between; gap: 8px 14px; }
.sm-source-exp-link { flex: none; }
.sm-task-section { margin-top: 12px; padding-top: 14px; border-top: 1px solid var(--ta-line, #e1e4df); }
.sm-prompt-block { padding: 12px 14px; border: 1px solid var(--ta-line, #e1e4df); border-radius: 4px; background: #fafaf7; }
.sm-prompt-block + .sm-prompt-block { margin-top: 10px; }
.sm-prose { margin: 0; color: #2e3835; font-size: 14px; line-height: 1.85; white-space: pre-wrap; overflow-wrap: anywhere; }
.sm-task-markdown { white-space: normal; }
.sm-task-markdown :deep(:first-child) { margin-top: 0; }
.sm-task-markdown :deep(:last-child) { margin-bottom: 0; }
.sm-task-markdown :deep(h1) { margin: 0 0 10px; font-size: 19px; line-height: 1.4; }
.sm-task-markdown :deep(h2) { margin: 14px 0 8px; font-size: 16px; line-height: 1.45; }
.sm-task-markdown :deep(h3) { margin: 12px 0 6px; font-size: 15px; line-height: 1.45; }
.sm-task-markdown :deep(p),
.sm-task-markdown :deep(ul),
.sm-task-markdown :deep(ol) { margin: 8px 0; }
.sm-task-markdown :deep(ul),
.sm-task-markdown :deep(ol) { padding-left: 20px; }
.sm-task-markdown :deep(pre) { overflow-x: auto; padding: 10px 12px; border: 1px solid var(--ta-line, #e1e4df); border-radius: 4px; background: #f6f7f4; font-family: var(--ta-mono, Consolas, monospace); font-size: 12.5px; }
.sm-empty-inline { margin: 0; color: var(--ta-muted, #66706c); font-size: 13px; line-height: 1.7; }
.sm-history-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.sm-history-list { display: grid; gap: 10px; margin: 0; padding: 0; list-style: none; }
.sm-history-item { padding: 12px 14px; border: 1px solid var(--ta-line, #e1e4df); border-radius: 4px; background: #fafaf7; }
.sm-history-line { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 10px; }
.sm-history-line strong { color: #222a29; font-size: 13px; }
.sm-muted-inline { color: #78827e; font-size: 12px; }
.sm-history-diff, .sm-history-feedback, .sm-history-reason { margin: 6px 0 0; color: #3f4d48; font-size: 13px; line-height: 1.65; white-space: pre-wrap; overflow-wrap: anywhere; }
.sm-muted-inline { color: #78827e; }
.sm-state { display: grid; place-items: center; gap: 9px; min-height: 420px; padding: 38px 20px; color: var(--ta-muted, #66706c); text-align: center; }
.sm-state h2 { margin: 4px 0 0; color: #202827; font: 600 23px/1.4 var(--ta-title-font, Georgia, "Noto Serif SC", SimSun, serif); }
.sm-state p { margin: 0; max-width: 560px; font-size: 13px; line-height: 1.75; }
.sm-state-actions { display: flex; flex-wrap: wrap; justify-content: center; gap: 10px; margin-top: 6px; }
.sm-detail-skeleton { display: flex; flex-direction: column; gap: 18px; }
.sm-detail-skeleton .sk-title { width: 320px; max-width: 80%; height: 34px; border-radius: 4px; background: #eef0eb; }
.sm-detail-skeleton .sk-sub { width: 420px; max-width: 90%; height: 16px; border-radius: 4px; background: #f0f2ed; }
.sm-detail-skeleton .sk-grid { display: grid; grid-template-columns: minmax(0, 1fr) 340px; gap: 36px; }
.sm-detail-skeleton .sk-block { height: 380px; border-radius: 4px; background: linear-gradient(90deg, #eef0eb, #f6f7f4, #eef0eb); background-size: 200% 100%; animation: sm-shimmer 1.4s linear infinite; }
@keyframes sm-shimmer { to { background-position: -200% 0; } }
@media (max-width: 1100px) {
  .sm-workbench { grid-template-columns: minmax(0, 1fr) 310px; gap: 24px; }
}
@media (max-width: 1024px) {
  .sm-workbench { grid-template-columns: 1fr; }
  .sm-detail-skeleton .sk-grid { grid-template-columns: 1fr; }
}
@media (max-width: 720px) {
  .sm-detail-head { flex-direction: column; gap: 12px; }
  .sm-detail-title { font-size: 26px; }
  .sm-detail-title small { display: block; margin: 6px 0 0; }
  .sm-detail-nav { width: 100%; justify-content: space-between; }
  .sm-tab-row { align-items: center; flex-direction: column; gap: 4px; }
  .sm-detail-tabs { width: 100%; }
  .sm-submitted-meta { padding-bottom: 6px; }
}
@media (prefers-reduced-motion: reduce) {
  .sm-detail-skeleton .sk-block { animation: none; }
}
</style>
