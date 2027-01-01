<script setup>
// F07 AI 分项与人工复核 + F08 单层生效确认。
// - 默认先展示学生代码与评分依据；点击证据行号定位代码行。
// - 右栏按需复核原因/影响、功能/算法/稳健性/质量分项，再选择“核对无误”或
//   “调整评分”。不改分不强迫改数值；已有进行中的异议走专属流程并锁定入口。
// - 生效只用一个 TeacherDialog（标题“让本次复核生效？”）；提交中防重入，
//   失败保留草稿在当前学生，成功后清理草稿、刷新历史/剩余并前往下一份。
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import AiEvidenceCode from '../../components/ai-grading/AiEvidenceCode.vue'
import AiReviewPanel from '../../components/ai-grading/AiReviewPanel.vue'
import AiReviewConfirmDialog from '../../components/ai-grading/AiReviewConfirmDialog.vue'
import { aiGradingAPI } from '../../api/aiGrading.js'
import client from '../../api/client.js'
import { useAuthStore } from '../../stores/auth.js'
import { useAppStore } from '../../stores/app.js'
import { formatDateTime } from '../../utils/format.js'
import {
  aiResultState, collectedEvidenceLines, exactText, hasHiddenPrecision, openAppeal,
  resultRevision, reviewDimensions, reviewHistoryRows, statusText, modeText,
} from '../../components/ai-grading/aiReview.js'
import { aggregateNormalizedGroups, validTestCounts } from '../../utils/testGroupNormalize.js'
import { createLatestRequestGuard } from '../../utils/latestRequest.js'
import { parseApiError } from '../../components/submission/experimentReview.js'
import { readString, rememberFocusHint, safeReturnTo } from '../../components/submission/queryState.js'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const app = useAppStore()

const isAdmin = computed(() => Boolean(auth.isAdmin || auth.role === 'admin' || String(route.path || '').startsWith('/admin')))
const area = computed(() => (isAdmin.value ? 'admin' : 'teacher'))
const prefix = computed(() => `/${area.value}`)
const basePath = computed(() => `${prefix.value}/ai-grading`)
const gradeId = computed(() => route.params?.id)

const detail = ref(null)
const loading = ref(true)
const error = ref('')
const forbidden = ref(false)
const notFound = ref(false)
const activeTab = ref('code')
const activeLine = ref(null)
const codeViewerRef = ref(null)
const panelRef = ref(null)
const showAllEvidence = ref(false)

const submitting = ref(false)
const confirmOpen = ref(false)
const confirmError = ref('')
const panelError = ref('')
const accessLost = ref(false)
const pendingReview = ref(null)
const successNotice = ref('')
const remainingCount = ref(null)
const queueItems = ref([])
const queueError = ref(false)

const detailGuard = createLatestRequestGuard()
const queueGuard = createLatestRequestGuard()
const remainingGuard = createLatestRequestGuard()
const submitGuard = createLatestRequestGuard()
let disposed = false

function normalizeId(value) {
  return value == null || value === '' ? '' : String(value)
}

function currentTeacherDraftScope() {
  return auth.user?.id ?? auth.user?.username ?? 'anon'
}

function clearStoredDraftFor(targetId, teacherKey = currentTeacherDraftScope()) {
  if (!targetId) return
  try {
    if (typeof localStorage !== 'undefined' && typeof localStorage.removeItem === 'function') {
      localStorage.removeItem(`ai_grade_draft_v1_${teacherKey}_${targetId}`)
    }
  } catch { /* storage is optional */ }
}

function resolvedDetailId() {
  const routeId = normalizeId(gradeId.value)
  const loadedId = normalizeId(detail.value?.id)
  if (!routeId || !loadedId || routeId !== loadedId) return ''
  return loadedId
}

function queueIndexFor(targetId) {
  const id = normalizeId(targetId)
  if (!id) return -1
  return queueItems.value.findIndex((item) => String(item.id) === id)
}

function prevItemFor(targetId) {
  const index = queueIndexFor(targetId)
  return index > 0 ? queueItems.value[index - 1] : null
}

function nextItemFor(targetId) {
  const index = queueIndexFor(targetId)
  return index >= 0 ? queueItems.value[index + 1] || null : null
}

const CONTEXT_KEYS = ['kind', 'status', 'course_id', 'offering_id', 'entry_id', 'question_id', 'student', 'page']

const rawReturnTo = computed(() => readString(route.query?.return_to, ''))
const validatedReturnTo = computed(() => {
  const candidate = safeReturnTo(rawReturnTo.value)
  return candidate && (candidate === prefix.value || candidate.startsWith(`${prefix.value}/`) || candidate.startsWith(`${prefix.value}?`))
    ? candidate
    : ''
})
const preservedContextQuery = computed(() => {
  const query = {}
  for (const key of CONTEXT_KEYS) {
    const value = route.query?.[key]
    if (typeof value === 'string' && value.trim()) query[key] = value
  }
  return query
})
const backLinkLabel = computed(() => {
  if (rawReturnTo.value || route.query?.status === 'review_required' || !route.query?.status) return '返回复核列表'
  return '返回评分列表'
})

const state = computed(() => aiResultState(detail.value))
const dimensions = computed(() => reviewDimensions(detail.value))
const evidenceLines = computed(() => collectedEvidenceLines(detail.value))
const historyRows = computed(() => reviewHistoryRows(detail.value))
const appealOpen = computed(() => openAppeal(detail.value))
const blockedReason = computed(() => {
  if (accessLost.value) return '你已无权继续复核该评分；草稿仍保留在本机。'
  if (appealOpen.value) return '该评分已有成绩异议正在处理或重评中，请前往“成绩异议”专属流程处理；不能在这里核对无误或调整评分来顺带关闭。'
  if (detail.value?.read_only || detail.value?.readonly || detail.value?.is_readonly) return '当前成绩为只读，不能调整评分。'
  return ''
})
const codeLanguageLabel = computed(() => {
  const d = detail.value || {}
  return d.runtime_label || (d.python_version ? `Python ${d.python_version}` : 'Python')
})
const codeRole = computed(() => `第 ${detail.value?.attempt_number || 1} 次提交`)
const pageTitle = computed(() => {
  const d = detail.value || {}
  // Question text can contain the entire prompt; show it in the task tab, not in the title.
  const base = [d.task_title, d.entry_title, d.question_title]
    .find(title => typeof title === 'string' && title.trim() && [...title.trim()].length <= 60)
  if (base) return `${base.trim()} · 评分复核`
  if (d.submission_id != null) return `作业提交 #${d.submission_id} · 评分详情`
  if (d.exam_answer_id != null) return `考试答案 #${d.exam_answer_id} · 评分详情`
  return '评分详情'
})
const submittedLabel = computed(() => (detail.value?.submitted_at ? formatDateTime(detail.value.submitted_at) : ''))
const feedbackBlocks = computed(() => {
  const feedback = detail.value?.ai_result?.student_feedback || {}
  return [
    { key: 'strengths', title: '做得较好的部分', items: feedback.strengths || [], emptyText: '本次提交没有特别突出的亮点。' },
    { key: 'issues', title: '需要改进', items: feedback.issues || [], emptyText: '本次提交未发现需要修改的核心问题。' },
    { key: 'suggestions', title: '后续建议', items: feedback.suggestions || [], emptyText: '可以保持当前的实现方式，无需额外调整。' },
  ]
})
const summaryLine = computed(() => {
  const d = detail.value
  if (!d) return ''
  const parts = []
  const snapshot = validTestCounts(d.tests_passed, d.tests_total)
  const groups = aggregateNormalizedGroups(d.deterministic_details?.groups)
  const counts = snapshot || (groups.hasCounts ? groups : null)
  const source = snapshot ? d.evidence_source : 'deterministic_details'
  if (counts) {
    parts.push(`测试通过 ${counts.passed} / ${counts.total}`)
    const sourceLabels = {
      submission: '提交快照', exam_answer: '考试答卷', practice_submission: '练习提交',
      deterministic_details: '测试分组',
    }
    if (sourceLabels[source]) parts.push(`来源：${sourceLabels[source]}`)
    if (snapshot && groups.hasCounts && (snapshot.passed !== groups.passed || snapshot.total !== groups.total)) {
      const repeated = d.deterministic_details.groups.flatMap(group =>
        Array.isArray(group.cases) ? group.cases.map(c => c?.id) : []).filter(Boolean)
      const unique = new Set(repeated).size
      const note = repeated.length === groups.total && unique === snapshot.total && unique < groups.total
        ? '同一用例用于多个维度' : '请核对两处记录'
      parts.push(`各维度合计 ${groups.passed} / ${groups.total}（${note}）`)
    }
  } else {
    parts.push('测试通过 未知（分组明细缺失）')
  }
  if (d.execution_time_ms != null) parts.push(`运行时间 ${d.execution_time_ms} ms`)
  if (d.grading_version_id != null) parts.push(`评分版本 #${d.grading_version_id}`)
  if (Number.isInteger(d.result_revision)) parts.push(`结果修订 r${d.result_revision}`)
  if (d.evidence_snapshot_changed) parts.push('提交已更新，此处仅展示原评分证据')
  return parts.join(' · ')
})
const currentIndex = computed(() => queueIndexFor(gradeId.value))
const prevItem = computed(() => prevItemFor(gradeId.value))
const nextItem = computed(() => nextItemFor(gradeId.value))
const positionText = computed(() => (currentIndex.value >= 0 ? `${currentIndex.value + 1} / ${queueItems.value.length}` : ''))
function parseReturnContext() {
  if (validatedReturnTo.value) {
    try {
      const url = new URL(validatedReturnTo.value, 'http://dai.internal')
      if (url.pathname.endsWith('/ai-grading')) return { pathname: url.pathname, search: new URLSearchParams(url.search) }
    } catch { /* fall through */ }
  }
  const query = preservedContextQuery.value
  const hasContext = Object.keys(query).length > 0
  if (!hasContext) return { pathname: basePath.value, search: new URLSearchParams({ status: 'review_required' }) }
  return { pathname: basePath.value, search: new URLSearchParams(query) }
}

// Remember which record the reviewer last saw in this exact filtered list.
// Returning after a successful review (auto-advanced to the adjacent record)
// lets the list restore keyboard focus to that row instead of dropping it on body.
const focusHintListPath = computed(() => {
  const ctx = parseReturnContext()
  const query = ctx?.search?.toString?.() || ''
  return `${ctx?.pathname || basePath.value}${query ? `?${query}` : ''}`
})
watch([gradeId, focusHintListPath], ([id, listPath]) => {
  if (id != null && listPath) rememberFocusHint(listPath, id)
}, { immediate: true })

function contextQueryForLink() {
  if (validatedReturnTo.value) return { return_to: validatedReturnTo.value }
  return { ...preservedContextQuery.value }
}

function detailRouteFor(item) {
  return { path: `${basePath.value}/${item.id}`, query: contextQueryForLink() }
}

function goBack() {
  if (validatedReturnTo.value) {
    router.push(validatedReturnTo.value)
    return
  }
  router.push({ path: basePath.value, query: preservedContextQuery.value })
}

function goSibling(item) {
  if (!item || submitting.value) return
  router.push(detailRouteFor(item))
}

function openManualScore() {
  if (!detail.value?.submission_id) return
  router.push(`/${area.value}/judge-submissions/${detail.value.submission_id}`)
}

function focusLine(line) {
  const number = Number(line)
  if (!Number.isInteger(number) || number < 1) return
  activeLine.value = number
  codeViewerRef.value?.focusLine?.(number)
}

async function fetchDetail({ silent = false, expectedId = gradeId.value } = {}) {
  const requestedId = normalizeId(expectedId)
  const token = detailGuard.begin()
  if (!silent) loading.value = true
  error.value = ''
  forbidden.value = false
  notFound.value = false
  try {
    const res = await aiGradingAPI.getGrade(requestedId)
    if (disposed || !detailGuard.isLatest(token) || normalizeId(gradeId.value) !== requestedId) return null
    const loaded = res.data
    if (loaded?.id != null && normalizeId(loaded.id) !== requestedId) {
      if (silent) return null
      detail.value = null
      error.value = '返回的评分详情与当前记录编号不一致，请刷新重试。'
      return null
    }
    detail.value = loaded
    return loaded
  } catch (e) {
    if (disposed || !detailGuard.isLatest(token) || normalizeId(gradeId.value) !== requestedId) return null
    const parsed = parseApiError(e)
    if (silent) throw e
    if (parsed.status === 403 || parsed.code === 'FORBIDDEN') forbidden.value = true
    else if (parsed.status === 404 || parsed.code === 'NOT_FOUND') notFound.value = true
    else error.value = parsed.message || '加载失败'
    return null
  } finally {
    if (!silent && !disposed && detailGuard.isLatest(token)) loading.value = false
  }
}

async function loadQueue() {
  const token = queueGuard.begin()
  const requestedId = normalizeId(gradeId.value)
  queueItems.value = []
  queueError.value = false
  if (typeof aiGradingAPI.listGrades !== 'function') return
  const ctx = parseReturnContext()
  if (!ctx) return
  const params = { ...queueScope(ctx.search), page: 1, page_size: 100 }
  const status = ctx.search.get('status')
  if (!status || status === 'review_required') params.status = 'review_required'
  else if (status !== 'all' && status !== '') params.status = status
  try {
    const res = await aiGradingAPI.listGrades(params)
    if (disposed || !queueGuard.isLatest(token) || normalizeId(gradeId.value) !== requestedId) return
    const rows = Array.isArray(res.data?.items) ? res.data.items : []
    queueItems.value = rows.map((item) => ({
      id: item.id, studentName: item.student_name, taskTitle: item.task_title || item.question_title || item.entry_title,
      status: item.status,
    }))
  } catch {
    if (disposed || !queueGuard.isLatest(token) || normalizeId(gradeId.value) !== requestedId) return
    queueError.value = true
    queueItems.value = []
  }
}

function queueScope(search) {
  const params = {}
  if (!search) return params
  if (search.get('kind')) params.kind = search.get('kind')
  for (const key of ['course_id', 'offering_id', 'entry_id', 'question_id']) {
    if (search.get(key)) params[key] = Number(search.get(key))
  }
  const student = (search.get('student') || '').trim()
  if (student) params.student_name = student
  return params
}

async function refreshRemaining(expectedId = gradeId.value) {
  if (typeof aiGradingAPI.listGrades !== 'function') return null
  const token = remainingGuard.begin()
  const requestedId = normalizeId(expectedId)
  try {
    const res = await aiGradingAPI.listGrades({ ...queueScope(parseReturnContext()?.search), page: 1, page_size: 1, status: 'review_required' })
    if (disposed || !remainingGuard.isLatest(token) || normalizeId(gradeId.value) !== requestedId) return null
    const total = Number(res.data?.total)
    if (Number.isFinite(total)) remainingCount.value = total
    return remainingCount.value
  } catch {
    if (disposed || !remainingGuard.isLatest(token) || normalizeId(gradeId.value) !== requestedId) return null
    return remainingCount.value
  }
}

async function confirmNoChange(targetId, payload) {
  if (typeof aiGradingAPI.confirmGrade === 'function') return aiGradingAPI.confirmGrade(targetId, payload)
  // The shared API file is owned by another workstream; use the existing axios
  // client so the new endpoint can be exercised as soon as the backend lands.
  return client.post(`/ai-grading/grades/${targetId}/confirm`, payload)
}

function closeConfirmDialog() {
  confirmOpen.value = false
  confirmError.value = ''
  pendingReview.value = null
}

function onReviewSubmit(submission) {
  if (submitting.value || confirmOpen.value || blockedReason.value) return
  const targetId = resolvedDetailId()
  if (!targetId) {
    panelError.value = '当前评分详情与页面记录不一致，请刷新后再提交。'
    return
  }
  confirmError.value = ''
  panelError.value = ''
  pendingReview.value = {
    ...submission,
    gradeId: targetId,
    resultRevision: resultRevision(detail.value),
  }
  confirmOpen.value = true
}

function onConfirmModelValue(value) {
  if (!value) {
    if (submitting.value) return
    closeConfirmDialog()
  }
}

function onDialogCancel() {
  if (submitting.value) return
  confirmError.value = ''
  panelError.value = ''
}

async function submitConfirmedReview() {
  if (submitting.value || !pendingReview.value || !confirmOpen.value) return
  const pending = pendingReview.value
  const targetId = resolvedDetailId()
  if (!targetId || pending.gradeId !== targetId) {
    closeConfirmDialog()
    panelError.value = '当前评分记录已变化，已取消旧确认框提交，请核对最新记录后再操作。'
    return
  }
  const submitToken = submitGuard.begin()
  const teacherKey = currentTeacherDraftScope()
  const isSameSubmitContext = () => (
    !disposed
    && submitGuard.isLatest(submitToken)
    && normalizeId(gradeId.value) === targetId
    && normalizeId(detail.value?.id) === targetId
  )
  submitting.value = true
  confirmError.value = ''
  panelError.value = ''
  try {
    if (pending.kind === 'confirm') {
      await confirmNoChange(targetId, pending.payload)
    } else {
      await aiGradingAPI.overrideGrade(targetId, pending.payload)
    }
    if (!isSameSubmitContext()) {
      clearStoredDraftFor(targetId, teacherKey)
      return
    }
    panelRef.value?.clearDraft()
    panelRef.value?.closeEditor()
    closeConfirmDialog()
    accessLost.value = false
    const remaining = await refreshRemaining(targetId)
    if (!isSameSubmitContext()) return
    const next = nextItemFor(targetId)
    if (next && String(next.id) !== targetId) {
      try { app.showToast(`复核已生效，剩余待复核 ${remaining ?? '—'} 份，正在进入下一份`, 'success') } catch { /* optional */ }
      router.push(detailRouteFor(next))
      return
    }
    // The reviewed row leaves a pending-only list. At the end of the queue, focus
    // its immediate predecessor on return rather than the first unrelated row.
    const prev = prevItemFor(targetId)
    if ((parseReturnContext()?.search.get('status') || 'review_required') === 'review_required' && prev) {
      rememberFocusHint(focusHintListPath.value, prev.id)
    }
    successNotice.value = remaining != null
      ? `复核已生效，已记录历史。剩余待复核 ${remaining} 份，本批已处理到最后一份。`
      : '复核已生效，已记录历史。本批已处理到最后一份。'
    try { app.showToast('复核已生效，已记录历史', 'success') } catch { /* optional */ }
    try {
      await fetchDetail({ silent: true, expectedId: targetId })
      if (isSameSubmitContext()) activeTab.value = 'history'
    } catch { /* detail refresh is optional; draft was already cleared on server success */ }
  } catch (e) {
    if (!isSameSubmitContext()) return
    const parsed = parseApiError(e)
    let message = parsed.message || '生效失败，草稿已保留在当前学生，可核对后重试。'
    if (pending.kind === 'confirm' && [404, 405, 501].includes(parsed.status)) {
      message = '当前评分服务尚未提供“核对无误（不改分）”确认接口（/ai-grading/grades/{id}/confirm）。你的核对理由与草稿已保留；不会用同分覆盖来伪造成功，请等待服务更新或改用“调整评分”。'
    } else if (parsed.status === 409 && (parsed.code === 'RESULT_REVISION_CONFLICT' || parsed.code === 'REVIEW_CONFLICT')) {
      message = '评分结果已被其他人更新，请返回核对最新依据后再提交；你的草稿已保留。系统不会静默覆盖。'
    } else if (parsed.status === 409 && ['AI_GRADING_IN_PROGRESS', 'GRADING_IN_PROGRESS'].includes(parsed.code)) {
      message = '评分仍在进行，请稍后重试；你的草稿已保留。'
    } else if (parsed.status === 409 && parsed.code === 'REVIEW_NOT_PENDING') {
      message = '该评分已不再处于待复核状态，请刷新详情查看最新记录；你的草稿已保留。'
    } else if (parsed.status === 409 && parsed.code === 'GRADE_SCORE_MISSING') {
      message = '该记录没有可确认的正式分数，不能执行“核对无误”；请先复核或调整评分。'
    } else if (parsed.status === 403 || parsed.code === 'FORBIDDEN') {
      accessLost.value = true
      message = '你已无权复核该评分；草稿仍保留在本机，不会上传。'
    }
    confirmError.value = message
    panelError.value = message
  } finally {
    if (!disposed && submitGuard.isLatest(submitToken)) submitting.value = false
  }
}

function resetForRoute() {
  detailGuard.invalidate()
  queueGuard.invalidate()
  remainingGuard.invalidate()
  submitGuard.invalidate()
  submitting.value = false
  detail.value = null
  error.value = ''
  forbidden.value = false
  notFound.value = false
  activeTab.value = 'code'
  activeLine.value = null
  showAllEvidence.value = false
  closeConfirmDialog()
  panelError.value = ''
  accessLost.value = false
  successNotice.value = ''
  remainingCount.value = null
  queueItems.value = []
}

watch(
  [gradeId, () => detail.value?.id, () => resultRevision(detail.value)],
  ([nextRouteId, nextDetailId, nextRevision]) => {
    if (!pendingReview.value) return
    const sameId = normalizeId(nextRouteId) === pendingReview.value.gradeId
      && normalizeId(nextDetailId) === pendingReview.value.gradeId
    const sameRevision = submitting.value || nextRevision === pendingReview.value.resultRevision
    if (!sameId || !sameRevision) {
      closeConfirmDialog()
    }
  },
)

watch(() => route.params?.id, (next, previous) => {
  if (next == null || String(next) === String(previous)) return
  resetForRoute()
  fetchDetail()
  loadQueue()
})
watch(() => route.query?.return_to, (next, previous) => {
  if (next === previous) return
  loadQueue()
})

onMounted(() => {
  fetchDetail()
  loadQueue()
})
onBeforeUnmount(() => {
  disposed = true
  detailGuard.invalidate()
  queueGuard.invalidate()
  remainingGuard.invalidate()
  submitGuard.invalidate()
})
</script>

<template>
  <AppLayout content-mode="workspace">
    <div class="ta-page ai-detail">
      <div v-if="loading" class="ai-detail-skeleton" aria-label="正在加载评分详情" aria-busy="true">
        <div class="sk-title"></div>
        <div class="sk-sub"></div>
        <div class="sk-grid"><div class="sk-block"></div><div class="sk-block"></div></div>
      </div>

      <template v-else-if="forbidden">
        <div class="ai-state" role="alert">
          <AppIcon name="warning" :size="26" />
          <h2>无权查看这份评分记录</h2>
          <p>你已不在此课程或教学班的权限范围内，无法查看评分依据与学生代码。</p>
          <button type="button" class="ta-btn ta-btn-ghost" @click="goBack">{{ backLinkLabel }}</button>
        </div>
      </template>

      <template v-else-if="notFound">
        <div class="ai-state">
          <AppIcon name="assignment" :size="26" />
          <h2>评分记录不存在或已不可见</h2>
          <p>该评分记录可能已被删除，或不在当前账号可见的范围内。</p>
          <button type="button" class="ta-btn ta-btn-ghost" @click="goBack">{{ backLinkLabel }}</button>
        </div>
      </template>

      <template v-else-if="error">
        <div class="ai-state" role="alert">
          <AppIcon name="warning" :size="26" />
          <h2>评分详情加载失败</h2>
          <p>{{ error }}</p>
          <div class="ai-state-actions">
            <button type="button" class="ta-btn ta-btn-ghost" @click="fetchDetail()">重试</button>
            <button type="button" class="ta-btn ta-btn-ghost" @click="goBack">{{ backLinkLabel }}</button>
          </div>
        </div>
      </template>

      <template v-else-if="detail">
        <header class="ai-detail-head">
          <div class="ph-title">
            <p class="eyebrow">评分记录 #{{ detail.id ?? gradeId }}<template v-if="submittedLabel"> · 提交时间 {{ submittedLabel }}</template></p>
            <h1>{{ pageTitle }}</h1>
            <div class="grading-context ai-detail-context">
              <span class="ta-badge" :class="state.tone === 'warning' ? 'is-warn' : state.tone === 'danger' ? 'is-danger' : state.tone === 'neutral' ? '' : 'is-green'">{{ state.label }}</span>
              <span v-if="detail.student_name" class="ai-context-item">{{ detail.student_name }}</span>
              <span v-if="detail.student_username" class="ai-context-item">{{ detail.student_username }}</span>
              <span v-if="detail.course_title" class="ai-context-item">{{ detail.course_title }}</span>
            </div>
          </div>
          <div class="ai-detail-nav-wrap">
            <div class="ai-detail-nav">
              <button type="button" class="ta-btn ta-btn-ghost" :disabled="submitting || !prevItem" @click="goSibling(prevItem)">上一份</button>
              <span class="ai-position" aria-live="polite">{{ positionText }}</span>
              <button type="button" class="ta-btn ta-btn-ghost" :disabled="submitting || !nextItem" @click="goSibling(nextItem)">下一份</button>
            </div>
            <button type="button" class="ta-link ai-back-link" @click="goBack">← {{ backLinkLabel }}</button>
          </div>
        </header>

        <div v-if="successNotice" class="ta-alert ai-success-banner" role="status">
          <span>{{ successNotice }}</span>
          <button type="button" class="ta-link" @click="goBack">{{ backLinkLabel }}</button>
        </div>
        <div v-if="appealOpen" class="ta-alert is-warning ai-appeal-banner" role="status">
          <span>该评分已有进行中的成绩异议，请走专属异议流程；本页不会顺带关闭异议。</span>
          <button type="button" class="ta-link" @click="router.push({ path: basePath, query: { appeal: '1' } })">前往成绩异议</button>
        </div>
        <div v-if="accessLost" class="ta-alert is-danger" role="alert">你已无权继续复核该评分，草稿仍保留在本机。</div>

        <div class="ai-detail-grid">
          <section class="ai-left">
            <nav class="ta-tabs ai-detail-tabs" role="tablist" aria-label="评分复核依据">
              <button type="button" role="tab" class="ta-tab" :class="{ 'is-active': activeTab === 'code' }" :aria-selected="activeTab === 'code'" @click="activeTab = 'code'">学生代码</button>
              <button type="button" role="tab" class="ta-tab" :class="{ 'is-active': activeTab === 'task' }" :aria-selected="activeTab === 'task'" @click="activeTab = 'task'">题目与评分标准</button>
              <button type="button" role="tab" class="ta-tab" :class="{ 'is-active': activeTab === 'history' }" :aria-selected="activeTab === 'history'" @click="activeTab = 'history'">修改历史</button>
            </nav>

            <template v-if="activeTab === 'code'">
              <AiEvidenceCode
                ref="codeViewerRef"
                :code="detail.student_code || ''"
                :language-label="codeLanguageLabel"
                :role="codeRole"
                :highlight-lines="evidenceLines"
                :active-line="activeLine"
              />
              <section class="ai-evidence" aria-label="评分依据">
                <div class="ai-evidence-head">
                  <h2>评分依据</h2>
                  <button type="button" class="ta-link ai-evidence-toggle" :aria-expanded="showAllEvidence" @click="showAllEvidence = !showAllEvidence">
                    {{ showAllEvidence ? '收起分项明细' : '查看全部证据' }}
                  </button>
                </div>
                <div class="ta-table-wrap">
                  <table class="ta-table ai-evidence-table">
                    <thead>
                      <tr>
                        <th scope="col">分项</th>
                        <th scope="col">当前分值</th>
                        <th scope="col">说明</th>
                        <th scope="col">位置</th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr v-for="dim in dimensions" :key="dim.key" :data-dimension="dim.key">
                        <td>
                          <span class="ai-dim-cell"><span class="ai-letter">{{ dim.letter }}</span><span>{{ dim.name }}<small>{{ dim.fullName }}</small></span></span>
                        </td>
                        <td class="ai-evidence-score">
                          <span>{{ dim.display }} / {{ dim.max }}</span>
                          <details v-if="hasHiddenPrecision(dim.score)" class="ai-exact"><summary>精确值</summary><span class="ai-exact-value">{{ dim.exact }}</span></details>
                        </td>
                        <td>{{ dim.explanation }}</td>
                        <td>
                          <span v-if="dim.key === 'functional' || dim.key === 'robustness'" class="ai-loc-text">测试组</span>
                          <template v-else>
                            <template v-for="item in dim.items" :key="item.criterion">
                              <button
                                v-for="line in item.lines"
                                :key="`${item.criterion}-${line}`"
                                type="button"
                                class="ai-line-chip ev-chip line-chip"
                                @click="focusLine(line)"
                              >第 {{ line }} 行</button>
                            </template>
                            <span v-if="!dim.items.some((item) => item.lines.length)" class="ai-loc-text">{{ dim.locations[0] || '—' }}</span>
                          </template>
                        </td>
                      </tr>
                    </tbody>
                  </table>
                </div>

                <div v-if="showAllEvidence" class="ai-evidence-all" aria-label="全部分项证据">
                  <div v-for="dim in dimensions" :key="`all-${dim.key}`" class="ai-evidence-dim">
                    <h3><span class="ai-letter">{{ dim.letter }}</span>{{ dim.fullName }} <small>{{ dim.display }} / {{ dim.max }}</small></h3>
                    <ul v-if="dim.items.length" class="ai-evidence-items">
                      <li v-for="item in dim.items" :key="item.criterion" class="ai-evidence-item">
                        <div class="ai-evidence-item-head">
                          <span>{{ item.criterion }}</span>
                          <span class="ai-mono">{{ exactText(item.score) }} / {{ exactText(item.max) }}</span>
                        </div>
                        <p v-if="item.evidence" class="ai-evidence-item-text">{{ item.evidence }}</p>
                        <div v-if="item.lines.length" class="ai-evidence-item-lines">
                          <button v-for="line in item.lines" :key="line" type="button" class="ai-line-chip ev-chip" @click="focusLine(line)">第 {{ line }} 行</button>
                        </div>
                      </li>
                    </ul>
                    <p v-else class="ta-help">该维度暂无更细的分项证据。</p>
                  </div>
                </div>
              </section>
            </template>

            <template v-else-if="activeTab === 'task'">
              <div class="ai-prose-card">
                <h2>题目与评分标准</h2>
                <p v-if="detail.question_title" class="ai-prose">{{ detail.question_title }}</p>
                <p v-else class="ta-help">本次评分详情未返回题目文本。</p>
                <dl class="ai-task-facts">
                  <div><dt>评分模式</dt><dd>{{ modeText(detail.mode) }}（{{ detail.mode || '—' }}）</dd></div>
                  <div><dt>评分状态</dt><dd>{{ statusText(detail.status) }}</dd></div>
                  <div v-if="detail.ai_result?.rubric_version != null"><dt>评分规则版本</dt><dd>v{{ detail.ai_result.rubric_version }}</dd></div>
                  <div v-if="summaryLine"><dt>测试摘要</dt><dd>{{ summaryLine }}</dd></div>
                </dl>
                <h3>分项标准</h3>
                <ul class="ai-rubric-list">
                  <li v-for="dim in dimensions" :key="`rubric-${dim.key}`">
                    <strong>{{ dim.letter }} · {{ dim.fullName }}</strong>
                    <span>{{ dim.display }} / {{ dim.max }}</span>
                    <p v-if="dim.explanation">{{ dim.explanation }}</p>
                  </li>
                </ul>
                <h3>给学生的反馈</h3>
                <div class="ai-feedback-blocks">
                  <div v-for="block in feedbackBlocks" :key="block.key" class="ai-feedback-block">
                    <h4>{{ block.title }}</h4>
                    <ul v-if="block.items.length"><li v-for="(item, index) in block.items" :key="index">{{ item }}</li></ul>
                    <p v-else class="ta-help">{{ block.emptyText }}</p>
                  </div>
                </div>
              </div>
            </template>

            <template v-else>
              <div class="ai-prose-card" aria-label="修改历史">
                <h2>修改历史</h2>
                <ol v-if="historyRows.length" class="ai-history-list">
                  <li v-for="row in historyRows" :key="row.key" class="ai-history-item">
                    <div class="ai-history-line">
                      <strong>{{ row.title }}</strong>
                      <span>{{ row.reviewer || '教师' }}<template v-if="row.createdAt"> · {{ formatDateTime(row.createdAt) }}</template></span>
                    </div>
                    <p v-if="row.diff.length" class="ai-history-diff">{{ row.diff.join('；') }}</p>
                    <p v-if="row.reason" class="ai-history-reason">理由：{{ row.reason }}</p>
                  </li>
                </ol>
                <p v-else class="ta-help">暂无修改记录。调整评分与“核对无误”会分别记录在这里，原始结果与精度始终保留。</p>
              </div>
            </template>
          </section>

          <div class="ai-right">
            <AiReviewPanel
              ref="panelRef"
              :key="'ai-panel-' + (detail.id ?? gradeId)"
              :detail="detail"
              :teacher-id="auth.user?.id ?? auth.user?.username ?? 'anon'"
              :submitting="submitting"
              :error="panelError"
              :blocked-reason="blockedReason"
              @submit="onReviewSubmit"
              @open-manual="openManualScore"
            />
          </div>
        </div>

        <details class="advanced-info ai-advanced-info">
          <summary>高级信息（开发与审计）</summary>
          <div class="ai-advanced-body">
            <dl class="ai-advanced-grid">
              <div><dt>评分模式</dt><dd>{{ modeText(detail.mode) }}（{{ detail.mode }}）</dd></div>
              <div><dt>评分状态</dt><dd>{{ statusText(detail.status) }}（{{ detail.status }}）</dd></div>
              <div><dt>结果修订号</dt><dd>{{ resultRevision(detail) ?? '未提供' }}</dd></div>
              <div><dt>评分尝试</dt><dd>{{ detail.attempt_count ?? '—' }} 次</dd></div>
              <div v-if="detail.ai_result?.rubric_version != null"><dt>评分规则版本</dt><dd>评分规则版本 {{ detail.ai_result.rubric_version }}</dd></div>
              <div v-if="detail.rubric_id"><dt>Rubric ID</dt><dd>{{ detail.rubric_id }}</dd></div>
              <div v-if="detail.last_error"><dt>最近错误</dt><dd class="ai-danger-text">{{ detail.last_error }}</dd></div>
            </dl>
            <div v-if="detail.static_analysis?.metrics" class="ai-static-summary">
              <h4>静态分析</h4>
              <p v-if="detail.static_analysis.parse_error" class="ai-danger-text">语法错误：{{ detail.static_analysis.parse_error }}</p>
              <p v-else>{{ detail.static_analysis.metrics.lines }} 行 · 函数 {{ detail.static_analysis.metrics.functions }} 个 · 圈复杂度 {{ detail.static_analysis.metrics.complexity }}</p>
              <ul v-if="detail.static_analysis.diagnostics?.length" class="ai-diag-list">
                <li v-for="(diag, index) in detail.static_analysis.diagnostics.slice(0, 20)" :key="index">{{ diag }}</li>
              </ul>
            </div>
            <div v-if="detail.raw_response" class="ai-raw-json">
              <div class="ai-raw-head"><span>AI 原始响应（仅供授权教师与审计核对）</span></div>
              <pre class="ai-raw-body"><code>{{ detail.raw_response }}</code></pre>
            </div>
          </div>
        </details>

        <AiReviewConfirmDialog
          :key="'ai-confirm-' + (pendingReview?.gradeId || detail.id || gradeId)"
          :model-value="confirmOpen"
          :summary="pendingReview?.summary || {}"
          :submitting="submitting"
          :error="confirmError"
          @update:model-value="onConfirmModelValue"
          @confirm="submitConfirmedReview"
          @close="onDialogCancel"
        />
      </template>
    </div>
  </AppLayout>
</template>

<style scoped>
.ai-detail { display: flex; flex-direction: column; gap: 15px; min-width: 0; }
.ai-detail-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 20px; }
.ph-title { min-width: 0; }
.ai-detail-head .eyebrow { margin: 0 0 6px; color: var(--ta-muted, #66706c); font-size: 12px; }
.ai-detail-head h1 { margin: 0; font: 600 31px/1.22 var(--ta-title-font, Georgia, "Noto Serif SC", SimSun, serif); letter-spacing: -.01em; color: #202827; overflow-wrap: anywhere; }
.grading-context { display: flex; flex-wrap: wrap; align-items: center; gap: 7px 14px; margin-top: 10px; font-size: 13px; color: var(--ta-muted, #66706c); }
.ai-context-item { overflow-wrap: anywhere; }
.ai-detail-nav-wrap { display: flex; flex-direction: column; align-items: flex-end; gap: 8px; flex: none; }
.ai-detail-nav { display: flex; align-items: center; gap: 10px; }
.ai-detail-nav .ta-btn { min-width: 74px; }
.ai-position { min-width: 42px; text-align: center; font-size: 13px; color: #2e3835; font-variant-numeric: tabular-nums; white-space: nowrap; }
.ai-back-link { font-size: 13px; }
.ai-success-banner, .ai-appeal-banner { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.ai-detail-grid { display: grid; grid-template-columns: minmax(0, 1fr) minmax(310px, 350px); gap: 34px; align-items: start; }
.ai-left { min-width: 0; display: flex; flex-direction: column; gap: 16px; }
.ai-right { min-width: 0; }
.ai-detail-tabs { margin-bottom: -1px; }
.ai-evidence { display: flex; flex-direction: column; gap: 10px; min-width: 0; }
.ai-evidence-head { display: flex; align-items: baseline; justify-content: space-between; gap: 14px; }
.ai-evidence-head h2 { margin: 8px 0 0; font: 600 20px/1.35 var(--ta-title-font, Georgia, "Noto Serif SC", SimSun, serif); color: #202827; }
.ai-evidence-toggle { font-size: 13px; }
.ai-evidence-table { min-width: 620px; border-top: 1px solid var(--ta-line, #e1e4df); }
.ai-evidence-table th { height: 42px; padding: 0 13px; }
.ai-evidence-table td { height: 56px; padding: 10px 13px; vertical-align: middle; }
.ai-dim-cell { display: inline-flex; align-items: center; gap: 8px; color: #22302b; font-weight: 500; }
.ai-dim-cell small { display: block; margin-top: 1px; color: var(--ta-muted, #66706c); font-size: 11px; font-weight: 400; }
.ai-letter { display: inline-grid; place-items: center; width: 21px; height: 21px; border-radius: 3px; background: #eef4ef; color: var(--ta-green, #136548); font-family: var(--ta-mono, Consolas, monospace); font-size: 11px; font-weight: 700; flex: none; }
.ai-evidence-score { white-space: nowrap; font-family: var(--ta-mono, Consolas, monospace); font-variant-numeric: tabular-nums; color: #22302b; }
.ai-exact { display: inline-block; margin-left: 5px; font-family: var(--ta-body-font, "Noto Sans SC", sans-serif); font-size: 11px; color: var(--ta-muted, #66706c); }
.ai-exact summary { cursor: pointer; color: var(--ta-green, #136548); }
.ai-exact-value { display: block; margin-top: 2px; color: #3f4d48; font-family: var(--ta-mono, Consolas, monospace); }
.ai-loc-text { color: #3e5a4d; font-size: 12px; }
.ai-line-chip { display: inline-flex; align-items: center; min-height: 26px; padding: 0 8px; margin: 2px 4px 2px 0; border: 1px solid #cbd9d0; border-radius: 4px; background: #f4f8f5; color: var(--ta-green, #136548); font-size: 12px; font-weight: 500; white-space: nowrap; }
.ai-line-chip:hover, .ai-line-chip:focus-visible { background: #e1ebe3; border-color: #8fb09e; }
.ai-evidence-all { display: grid; gap: 12px; margin-top: 4px; padding: 14px 16px; border: 1px solid var(--ta-line, #e1e4df); border-radius: 4px; background: #fafaf7; }
.ai-evidence-dim h3 { display: flex; align-items: center; gap: 8px; margin: 0 0 6px; font-size: 13px; font-weight: 600; color: #22302b; }
.ai-evidence-dim h3 small { margin-left: auto; color: var(--ta-muted, #66706c); font-family: var(--ta-mono, Consolas, monospace); font-weight: 400; }
.ai-evidence-items { display: grid; gap: 7px; margin: 0; padding: 0; list-style: none; }
.ai-evidence-item { padding: 9px 11px; border: 1px solid var(--ta-line, #e1e4df); border-radius: 4px; background: #fff; }
.ai-evidence-item-head { display: flex; justify-content: space-between; gap: 12px; color: #22302b; font-size: 12.5px; font-weight: 500; }
.ai-mono { font-family: var(--ta-mono, Consolas, monospace); font-weight: 400; }
.ai-evidence-item-text { margin: 5px 0 0; color: #4d5a55; font-size: 12.5px; line-height: 1.65; white-space: pre-wrap; overflow-wrap: anywhere; }
.ai-evidence-item-lines { margin-top: 6px; }
.ai-prose-card { display: flex; flex-direction: column; gap: 11px; padding: 20px 22px; border: 1px solid var(--ta-line, #e1e4df); border-radius: 4px; background: #fff; }
.ai-prose-card h2 { margin: 0; font: 600 20px/1.35 var(--ta-title-font, Georgia, "Noto Serif SC", SimSun, serif); color: #202827; }
.ai-prose-card h3 { margin: 8px 0 0; color: #22302b; font-size: 14px; font-weight: 600; }
.ai-prose { margin: 0; color: #2e3835; font-size: 14px; line-height: 1.85; white-space: pre-wrap; overflow-wrap: anywhere; }
.ai-task-facts { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px 20px; margin: 2px 0 0; padding: 11px 0; border-top: 1px solid var(--ta-line, #e1e4df); border-bottom: 1px solid var(--ta-line, #e1e4df); }
.ai-task-facts > div { display: flex; gap: 8px; font-size: 12.5px; }
.ai-task-facts dt { color: var(--ta-muted, #66706c); white-space: nowrap; }
.ai-task-facts dd { margin: 0; color: #26322e; }
.ai-rubric-list { display: grid; gap: 8px; margin: 0; padding: 0; list-style: none; }
.ai-rubric-list li { padding: 10px 12px; border: 1px solid var(--ta-line, #e1e4df); border-radius: 4px; background: #fafaf7; font-size: 13px; }
.ai-rubric-list li > span { float: right; font-family: var(--ta-mono, Consolas, monospace); color: #2e3835; }
.ai-rubric-list p { margin: 5px 0 0; color: var(--ta-muted, #66706c); font-size: 12.5px; line-height: 1.6; }
.ai-feedback-blocks { display: grid; gap: 8px; }
.ai-feedback-block { padding: 10px 12px; border: 1px solid var(--ta-line, #e1e4df); border-radius: 4px; background: #fafaf7; }
.ai-feedback-block h4 { margin: 0 0 4px; color: #26322e; font-size: 12.5px; font-weight: 600; }
.ai-feedback-block ul { margin: 0; padding-left: 18px; color: #3f4d48; font-size: 13px; line-height: 1.75; }
.ai-history-list { display: grid; gap: 9px; margin: 0; padding: 0; list-style: none; }
.ai-history-item { padding: 11px 13px; border: 1px solid var(--ta-line, #e1e4df); border-radius: 4px; background: #fafaf7; }
.ai-history-line { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 4px 12px; color: var(--ta-muted, #66706c); font-size: 12px; }
.ai-history-line strong { color: #22302b; font-size: 13px; }
.ai-history-diff, .ai-history-reason { margin: 6px 0 0; color: #3f4d48; font-size: 12.5px; line-height: 1.65; white-space: pre-wrap; overflow-wrap: anywhere; }
.ai-advanced-info { margin-top: 6px; border: 1px solid var(--ta-line, #e1e4df); border-radius: 4px; background: #fafaf7; }
.ai-advanced-info summary { min-height: 44px; padding: 12px 16px; cursor: pointer; color: var(--ta-muted, #66706c); font-size: 13px; font-weight: 500; list-style: none; }
.ai-advanced-info summary::after { content: '展开'; float: right; color: #78827e; font-weight: 400; }
.ai-advanced-info[open] summary::after { content: '收起'; }
.ai-advanced-body { display: flex; flex-direction: column; gap: 14px; padding: 0 16px 16px; min-width: 0; }
.ai-advanced-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px 22px; margin: 0; }
.ai-advanced-grid > div { display: flex; gap: 10px; font-size: 12.5px; line-height: 1.6; }
.ai-advanced-grid dt { min-width: 86px; color: var(--ta-muted, #66706c); }
.ai-advanced-grid dd { margin: 0; color: #3f4d48; overflow-wrap: anywhere; }
.ai-danger-text { color: #a23e33; }
.ai-static-summary h4 { margin: 0 0 4px; color: #3f4d48; font-size: 12.5px; }
.ai-static-summary p { margin: 0; color: var(--ta-muted, #66706c); font-size: 12.5px; }
.ai-diag-list { margin: 6px 0 0; padding-left: 18px; color: var(--ta-muted, #66706c); font-size: 12px; line-height: 1.65; }
.ai-raw-json { overflow: hidden; border: 1px solid #d9ded8; border-radius: 4px; background: #fff; }
.ai-raw-head { padding: 8px 13px; border-bottom: 1px solid var(--ta-line, #e1e4df); color: #3f4d48; font-size: 12px; font-weight: 500; }
.ai-raw-body { margin: 0; max-height: 320px; overflow: auto; padding: 12px 14px; color: #2e3835; font-family: var(--ta-mono, Consolas, monospace); font-size: 12px; line-height: 1.65; white-space: pre-wrap; word-break: break-word; }
.ai-state { display: grid; place-items: center; gap: 9px; min-height: 420px; padding: 38px 20px; color: var(--ta-muted, #66706c); text-align: center; }
.ai-state h2 { margin: 4px 0 0; color: #202827; font: 600 23px/1.4 var(--ta-title-font, Georgia, "Noto Serif SC", SimSun, serif); }
.ai-state p { margin: 0; max-width: 560px; font-size: 13px; line-height: 1.75; }
.ai-state-actions { display: flex; flex-wrap: wrap; justify-content: center; gap: 10px; margin-top: 6px; }
.ai-detail-skeleton { display: flex; flex-direction: column; gap: 16px; }
.ai-detail-skeleton .sk-title { width: 360px; max-width: 85%; height: 34px; border-radius: 4px; background: #eef0eb; }
.ai-detail-skeleton .sk-sub { width: 460px; max-width: 92%; height: 16px; border-radius: 4px; background: #f0f2ed; }
.ai-detail-skeleton .sk-grid { display: grid; grid-template-columns: minmax(0, 1fr) 350px; gap: 34px; }
.ai-detail-skeleton .sk-block { height: 380px; border-radius: 4px; background: linear-gradient(90deg, #eef0eb, #f6f7f4, #eef0eb); background-size: 200% 100%; animation: ai-shimmer 1.4s linear infinite; }
@keyframes ai-shimmer { to { background-position: -200% 0; } }
@media (max-width: 1400px) {
  .ai-detail { gap: 12px; }
  .ai-detail-head h1 { font-size: 27px; }
  .ai-detail-grid { grid-template-columns: minmax(0, 1fr) minmax(300px, 336px); gap: 24px; }
  .ai-evidence-table { min-width: 520px; }
}
@media (max-height: 800px) {
  .ai-right { padding-bottom: 24px; }
}
@media (max-width: 1100px) {
  .ai-detail-grid { grid-template-columns: minmax(0, 1fr) 310px; gap: 24px; }
}
@media (max-width: 1024px) {
  .ai-detail-grid { grid-template-columns: 1fr; }
  .ai-detail-skeleton .sk-grid { grid-template-columns: 1fr; }
}
@media (max-width: 720px) {
  .ai-detail-head { flex-direction: column; gap: 12px; }
  .ai-detail-head h1 { font-size: 25px; }
  .ai-detail-nav-wrap { width: 100%; flex-direction: row; align-items: center; justify-content: space-between; }
  .ai-task-facts { grid-template-columns: 1fr; }
  .ai-advanced-grid { grid-template-columns: 1fr; }
}
@media (prefers-reduced-motion: reduce) {
  .ai-detail-skeleton .sk-block { animation: none; }
}
</style>
