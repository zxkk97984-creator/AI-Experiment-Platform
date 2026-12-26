<script setup>
// C03–C05 作业题目编辑 / 正式判题规则 / 发布前检查与确认（教师端）
//
// 本页保留原有全部能力：题目导航与增删改、学生代码模板、公开样例与私有测试
// （可视化 / pytest 高级模式 / 批量导入 / 运行）、AI 评分配置与参考解、
// 作业环境与导入规则、发布范围（含 CSV 导入）、计分归属、截止时间与发布。
// 与旧版的差异：
// - 统一用 TeacherDialog 取代原三处 window.confirm，并登记到教师离开守卫
// - 所有未存变更（当前题 / 截止 / 范围 / 环境 / 计分归属）实时汇总并逐项说明
// - 发布按钮先保存（必要时 C05 保存确认）→ 权威预检（含全作业检查项）→ 全部通过才进入 C07
// - 版本序号统一使用业务序号「第 N 版」（由 GradingVersionPanel 负责）
import { ref, computed, watch, onMounted, onBeforeUnmount, nextTick } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import AIQuestionConfig from '../../components/ai/AIQuestionConfig.vue'
import AISetupDialog from '../../components/ai/AISetupDialog.vue'
import AiConfigForm from '../../components/ai/AiConfigForm.vue'
import GradebookBindingField from '../../components/gradebook/GradebookBindingField.vue'
import EnvironmentProfilePicker from '../../components/common/EnvironmentProfilePicker.vue'
import TeacherDialog from '../../components/teacher/ui/TeacherDialog.vue'
import TeacherDateTimeField from '../../components/teacher/ui/TeacherDateTimeField.vue'
import { useTaskAudienceImport } from '../../composables/useTaskAudienceImport.js'
import { registerDraftSource, useTeacherLeaveGuard } from '../../composables/useTeacherLeaveGuard.js'
import TaskAudiencePicker from '../../components/teacher/TaskAudiencePicker.vue'
import QeMarkdownEditor from '../../components/teacher/question-editor/QeMarkdownEditor.vue'
import QeCodeEditor from '../../components/teacher/question-editor/QeCodeEditor.vue'
import QeTestCases from '../../components/teacher/question-editor/QeTestCases.vue'
import QuestionPreviewDialog from '../../components/question-editor/QuestionPreviewDialog.vue'
import GradingVersionPanel from '../../components/grading/GradingVersionPanel.vue'
import { assignmentsAPI } from '../../api/assignments.js'
import { environmentsAPI } from '../../api/environments.js'
import { judgeAPI } from '../../api/judge.js'
import { aiGradingAPI } from '../../api/aiGrading.js'
import { gradingVersionsAPI } from '../../api/gradingVersions.js'
import { gradebookAPI } from '../../api/gradebook.js'
import { offeringsAPI } from '../../api/offerings.js'
import { coursesAPI } from '../../api/courses.js'
import { useAppStore } from '../../stores/app.js'
import { useAuthStore } from '../../stores/auth.js'
import { parseApiDateTime } from '../../utils/format.js'
import { formatTeachingDateTime } from '../../utils/teacherTime.js'
import { taskEditorReturn } from '../../utils/taskEditorNavigation.js'
import { fetchAllPages } from '../../utils/pagination.js'
import { toCount } from '../../components/grading/assignmentProgress.js'
import { assignmentWorkflowApi, isNotFound } from '../../components/grading/assignmentWorkflowApi.js'

const route = useRoute()
const router = useRouter()
const app = useAppStore()
const auth = useAuthStore()
const leaveGuard = useTeacherLeaveGuard()

const assignment = ref(null)
const questions = ref([])
const loading = ref(true)
const loadError = ref(false)
const activeId = ref(null)
const editingId = ref(null)
const formKey = ref(0)
const lastSavedAt = ref(null)
const saving = ref(false)
const publishing = ref(false)
const publishFlowBusy = ref(false)
const gradebookBinding = ref({ enabled: true, category_key: 'regular' })
const bindingBaseline = ref({ enabled: true, category_key: 'regular' })
const gradebookCategories = ref([
  { key: 'regular', title: '平时成绩' }, { key: 'labs', title: '实验成绩' },
  { key: 'midterm', title: '期中成绩' }, { key: 'final', title: '期末成绩' },
])
const questionSwitchBusy = ref(false)
const privateTestsMissing = ref(false)
const pendingConfigId = ref(null)
const runResult = ref(null)
const fullscreenCode = ref(false)
const dueDraft = ref(null)
const fieldErrors = ref({})
const saveNotice = ref('')
const savedAtTimer = ref(null)

const assignmentDraft = computed(() => assignment.value?.status === 'draft')
const assignmentPublished = computed(() => assignment.value?.status === 'published')
const assignmentStatusText = computed(() => {
  if (!assignment.value) return '加载中…'
  return assignmentDraft.value ? '草稿' : '已发布'
})
const questionBusy = computed(() => saving.value || publishing.value || publishFlowBusy.value
  || scheduleSaving.value || audienceSaving.value || envSaving.value || questionSwitchBusy.value)

const isAdmin = computed(() => route.meta?.role === 'admin' || String(route.path || '').startsWith('/admin'))
const effectiveRole = computed(() => (isAdmin.value ? 'admin' : route.meta?.role))
// ── 页面返回（作业列表 / 管理员来源 / 工作台看名单来源）──────────────────
const returnNavigation = computed(() => {
  if (route.query?.from === 'dashboard') {
    if (isAdmin.value) return { destination: '/admin', label: '返回管理概览' }
    const offering = positiveId(firstQuery(route.query.offering_id))
    return { destination: offering ? { path: '/teacher', query: { offering_id: offering } } : '/teacher', label: '返回工作台' }
  }
  return taskEditorReturn({ role: effectiveRole.value, kind: 'assignment', task: assignment.value, query: route.query })
})
function positiveId(value) {
  const text = firstQuery(value)
  return /^\d+$/.test(text) && Number(text) > 0 ? text : ''
}
function firstQuery(value) {
  if (Array.isArray(value)) return value[0] ?? ''
  return value == null ? '' : String(value)
}

// ── 编辑状态 ─────────────────────────────────────────────────────────────
const activeQuestion = computed(() => questions.value.find((q) => q.id === editingId.value) || null)
const editingSetupConstraintsText = computed(() => String(activeQuestion.value?.teacher_constraints?.requirements_text || ''))
const editingSetupReferenceSolution = computed(() => String(activeQuestion.value?.reference_solution || ''))
const editingSetupGradingMode = computed(() => activeQuestion.value?.grading_mode || 'active')
const editingIndex = computed(() => questions.value.findIndex((q) => q.id === editingId.value))
const currentQuestionNumber = computed(() => editingIndex.value >= 0 ? editingIndex.value + 1 : questions.value.length + 1)
const questionDirtyLabel = computed(() => activeId.value === 'new'
  ? `新题目草稿（第 ${questions.value.length + 1} 题）`
  : `第 ${currentQuestionNumber.value} 题「${form.value.title || activeQuestion.value?.title || '未命名'}」`)

const form = ref({
  title: '', description: '', function_name: '', signature: '',
  starter_code: '', public_cases: '[]', hidden_tests: '',
  time_limit_ms: 10000, memory_limit_mb: 256,
})
const cleanSnapshot = ref('')
function formSnapshot() {
  return JSON.stringify({ form: form.value, aiDraft: activeId.value === 'new' ? aiDraft.value : null })
}
function markFormClean() { cleanSnapshot.value = formSnapshot() }
const questionDirty = computed(() => assignmentDraft.value && (Boolean(pendingConfigId.value)
  || (activeId.value !== null && formSnapshot() !== cleanSnapshot.value)))

// ── 编辑器内导航 ─────────────────────────────────────────────────────────
const mainPanel = ref('question')
const previewOpen = ref(false)
const previewQuestion = computed(() => ({
  title: form.value.title,
  description: form.value.description,
  function_name: form.value.function_name,
  signature: form.value.signature,
  starter_code: form.value.starter_code,
  public_cases: parsePublicCasesSafe(),
}))
function parsePublicCasesSafe() {
  try { const arr = JSON.parse(form.value.public_cases); return Array.isArray(arr) ? arr : [] } catch { return [] }
}

// ── 作业默认环境与导入规则 ───────────────────────────────────────────────
const envOptions = ref([])
const assignmentEnvId = ref(null)
const historicalEnvLoads = new Map()
const assignmentPolicy = ref('unrestricted')
const assignmentAllowedImports = ref([])
const envTouched = ref(false)
const envSaving = ref(false)
const savedEnvSnapshot = ref({ environmentVersionId: null, importPolicyMode: 'unrestricted', allowedImports: [] })
const audienceMode = ref('all_enrolled')
const audienceClassIds = ref([])
const audienceWhitelistIds = ref([])
const audienceExcludedIds = ref([])
const csv = useTaskAudienceImport(assignment, assignmentsAPI, audienceWhitelistIds, audienceExcludedIds)
const audienceSaving = ref(false)
const aiEnabled = ref(false)
const aiReady = ref(false)
const aiDisabledNotice = computed(() => {
  if (aiEnabled.value) return ''
  return 'AI 智能评分当前未启用（未完成数据治理审批）——题目仍可使用人工评分流程，AI 相关功能暂时不可用。'
})
const aiKeyMissingNotice = computed(() => {
  if (!aiEnabled.value || aiReady.value) return ''
  return 'AI 智能评分已启用但未配置 API Key——AI 相关功能暂时不可用，请联系管理员配置 DAI_AI_API_KEY。'
})
const envById = (id) => envOptions.value.find((o) => Number(o.environment_version_id) === Number(id)) || null
function envImportCandidates(envId) {
  const env = envById(envId)
  if (!env) return []
  const seen = new Set()
  const names = []
  for (const p of env.packages || []) {
    for (const name of p.import_names || []) {
      if (!seen.has(name)) { seen.add(name); names.push(name) }
    }
  }
  return names
}
const effectiveEnvId = computed(() => assignmentEnvId.value)
const effectiveEnv = computed(() => envById(effectiveEnvId.value))
const memoryWarning = computed(() => {
  if (!effectiveEnv.value) return ''
  if (form.value.memory_limit_mb < effectiveEnv.value.minimum_memory_mb) {
    return `内存上限 ${form.value.memory_limit_mb} MB 低于环境最低内存 ${effectiveEnv.value.minimum_memory_mb} MB，发布将被阻止`
  }
  return ''
})
const assignmentPolicyLabel = computed(() => {
  if (assignmentPolicy.value !== 'restricted') return '不限制'
  if (!assignmentAllowedImports.value.length) return '限定白名单（空）'
  return `限定白名单：${assignmentAllowedImports.value.join('、')}`
})
const assignmentMismatch = computed(() => {
  if (assignmentPolicy.value !== 'restricted' || assignmentAllowedImports.value.length === 0) return ''
  const installed = new Set(envImportCandidates(assignmentEnvId.value))
  const missing = assignmentAllowedImports.value.filter((name) => !installed.has(name))
  return missing.length ? `注意：${missing.join('、')} 未在作业环境安装` : ''
})
function envLabel(id) {
  const env = envById(id)
  if (env) return `${env.display_name} v${env.version_number}`
  return id ? '已选择环境' : '未选择环境'
}
function envStateKey(state) {
  return JSON.stringify({
    id: state.environmentVersionId == null ? null : Number(state.environmentVersionId),
    policy: state.importPolicyMode || 'unrestricted',
    allowed: [...(state.allowedImports || [])].sort(),
  })
}
const envDirty = computed(() => Boolean(assignment.value) && envTouched.value && envStateKey({
  environmentVersionId: assignmentEnvId.value,
  importPolicyMode: assignmentPolicy.value,
  allowedImports: assignmentAllowedImports.value,
}) !== envStateKey(savedEnvSnapshot.value))
// ── 发布范围、截止、计分归属的脏状态 ─────────────────────────────────────
function numIds(value) {
  return [...(value || [])].map(Number).filter(Number.isFinite).sort((a, b) => a - b)
}
function audienceStateKey(mode, classes, whitelist, excluded) {
  return JSON.stringify({
    mode: mode || 'all_enrolled', classes: numIds(classes), whitelist: numIds(whitelist), excluded: numIds(excluded),
  })
}
const audienceDirty = computed(() => Boolean(assignment.value) && audienceStateKey(
  audienceMode.value, audienceClassIds.value, audienceWhitelistIds.value, audienceExcludedIds.value,
) !== audienceStateKey(
  assignment.value.audience_mode, assignment.value.audience_class_ids,
  assignment.value.whitelist_student_ids, assignment.value.excluded_student_ids,
))
function isoKey(value) {
  if (!value) return null
  const date = parseApiDateTime(value)
  return Number.isNaN(date.getTime()) ? String(value) : date.toISOString()
}
const dueDirty = computed(() => Boolean(assignment.value) && isoKey(dueDraft.value) !== isoKey(assignment.value.due_at))
function audienceSummary(mode, classes, whitelist, excluded) {
  const modeLabel = mode === 'whitelist_only' ? '仅白名单学生' : mode === 'selected_classes' ? '指定教学班' : '全部在册学生'
  const parts = []
  if (mode === 'selected_classes' && (classes || []).length) parts.push(`${classes.length} 个教学班`)
  if ((whitelist || []).length) parts.push(`白名单 ${whitelist.length} 人`)
  if ((excluded || []).length) parts.push(`排除 ${excluded.length} 人`)
  return parts.length ? `${modeLabel}（${parts.join('，')}）` : modeLabel
}
function categoryTitle(key) {
  return gradebookCategories.value.find((item) => item.key === key)?.title || key || '平时成绩'
}
function normalizedBinding(value) {
  return { enabled: value?.enabled !== false, category_key: value?.enabled === false ? null : (value?.category_key || null) }
}
function bindingSummary(value) {
  const b = normalizedBinding(value)
  return b.enabled ? `计入课程总评 · ${categoryTitle(b.category_key)}` : '不计入课程总评'
}
const bindingDirty = computed(() => Boolean(assignment.value?.offering_id) && assignmentDraft.value
  && JSON.stringify(normalizedBinding(gradebookBinding.value)) !== JSON.stringify(normalizedBinding(bindingBaseline.value)))

const dirtyItems = computed(() => {
  const items = []
  if (!assignment.value) return items
  if (questionDirty.value) {
    items.push({
      key: 'question', target: 'question', label: pendingConfigId.value ? 'AI 配置与当前题' : questionDirtyLabel.value,
      detail: pendingConfigId.value
        ? `题目记录 ${pendingConfigId.value} 已创建，但 AI 配置尚未保存`
        : '标题、说明、代码模板或测试用例等尚未保存',
    })
  }
  if (dueDirty.value) {
    const saved = formatTeachingDateTime(assignment.value.due_at) || '长期开放'
    const proposed = formatTeachingDateTime(dueDraft.value) || '长期开放'
    items.push({ key: 'due', target: 'due', label: '截止时间', detail: `已保存 ${saved} → 本次修改 ${proposed}，尚未生效` })
  }
  if (audienceDirty.value) {
    items.push({
      key: 'audience', target: 'schedule', label: '发布范围',
      detail: `已保存「${audienceSummary(assignment.value.audience_mode, assignment.value.audience_class_ids, assignment.value.whitelist_student_ids, assignment.value.excluded_student_ids)}」→ 拟提交「${audienceSummary(audienceMode.value, audienceClassIds.value, audienceWhitelistIds.value, audienceExcludedIds.value)}」，尚未生效`,
    })
  }
  if (envDirty.value) {
    items.push({
      key: 'env', target: 'env', label: '运行环境与导入规则',
      detail: `已保存「${envLabel(savedEnvSnapshot.value.environmentVersionId)} · ${assignmentPolicyLabelFor(savedEnvSnapshot.value)}」→ 拟提交「${envLabel(assignmentEnvId.value)} · ${assignmentPolicyLabel.value}」，尚未生效`,
    })
  }
  if (bindingDirty.value) {
    items.push({
      key: 'binding', target: 'settings', label: '计分归属（随发布提交）',
      detail: `原为「${bindingSummary(bindingBaseline.value)}」→ 拟改为「${bindingSummary(gradebookBinding.value)}」，发布确认时才生效`,
    })
  }
  return items
})
const isDirty = computed(() => dirtyItems.value.length > 0)
const dirtyCount = computed(() => dirtyItems.value.length)
function assignmentPolicyLabelFor(snapshot) {
  if ((snapshot?.importPolicyMode || 'unrestricted') !== 'restricted') return '导入不限制'
  const allowed = snapshot?.allowedImports || []
  return allowed.length ? `限定白名单：${allowed.join('、')}` : '限定白名单（空）'
}

// ── 离开保护（本页统一弹窗 + 教师全局守卫登记）──────────────────────────
let pendingLeaveNext = null
const leaveDialogOpen = ref(false)
const leaveBusy = ref(false)
const leaveError = ref('')
let externalLeaveApproved = false
const stopLeaveWatch = watch(() => leaveGuard.state.open, (open, previous) => {
  if (previous === true && open === false && !leaveGuard.state.busy) {
    externalLeaveApproved = true
    setTimeout(() => { externalLeaveApproved = false }, 0)
  }
})
function onBeforeLeaveGuard(_to, _from, next) {
  if (!isDirty.value || externalLeaveApproved) {
    externalLeaveApproved = false
    next()
    return
  }
  pendingLeaveNext = next
  leaveError.value = ''
  leaveDialogOpen.value = true
}
onBeforeRouteLeave(onBeforeLeaveGuard)
onBeforeRouteUpdate((to, from, next) => {
  if (to.path === from.path) next()
  else onBeforeLeaveGuard(to, from, next)
})
function handleBeforeUnload(event) {
  if (!isDirty.value) return
  event.preventDefault()
  event.returnValue = ''
}
function cancelLeave() {
  if (leaveBusy.value) return
  const next = pendingLeaveNext
  pendingLeaveNext = null
  leaveDialogOpen.value = false
  leaveError.value = ''
  next?.(false)
}
async function discardAndLeave() {
  if (leaveBusy.value) return
  const next = pendingLeaveNext
  pendingLeaveNext = null
  leaveDialogOpen.value = false
  leaveError.value = ''
  externalLeaveApproved = true
  next?.()
  setTimeout(() => { externalLeaveApproved = false }, 0)
}
async function saveAndLeave() {
  if (leaveBusy.value) return
  leaveBusy.value = true
  leaveError.value = ''
  try {
    const ok = await saveAllDirty({ fromLeave: true })
    if (!ok) {
      leaveError.value = lastSaveError.value || '保存失败，请先处理标出的字段；未离开当前页面。'
      return
    }
    if (bindingDirty.value) {
      leaveError.value = '计分归属仅在发布确认时生效，无法单独保存。请继续编辑并发布，或放弃后离开。'
      return
    }
    const next = pendingLeaveNext
    pendingLeaveNext = null
    leaveDialogOpen.value = false
    externalLeaveApproved = true
    next?.()
    setTimeout(() => { externalLeaveApproved = false }, 0)
  } catch (e) {
    leaveError.value = e?.message || '保存失败，未离开当前页面。'
  } finally {
    leaveBusy.value = false
  }
}
const unregisterDraft = registerDraftSource(`assignment-editor-${route.params.id}`, {
  label: '作业编辑（题目、截止时间、范围、环境、计分归属）',
  isDirty: () => isDirty.value,
  save: async () => {
    if (!isDirty.value) return
    const ok = await saveAllDirty({ fromLeave: true })
    if (!ok) throw new Error(lastSaveError.value || '保存失败，请返回页面修正标出的字段。')
    if (bindingDirty.value) throw new Error('计分归属仅在发布确认时生效，无法自动保存；请继续编辑或放弃后离开。')
  },
})

// ── 通用确认弹窗（替代原三处 window.confirm）───────────────────────────
const confirmState = ref(null)
function askConfirm(options) {
  return new Promise((resolve) => { confirmState.value = { ...options, resolve } })
}
function answerConfirm(value) {
  const current = confirmState.value
  confirmState.value = null
  current?.resolve?.(value)
}

// ── 环境加载与历史版本回填 ───────────────────────────────────────────────
async function appendHistoricalEnvironment(versionId) {
  if (!versionId || envOptions.value.some((option) => Number(option.environment_version_id) === Number(versionId))) return
  if (typeof environmentsAPI.getVersionSummary !== 'function') return
  if (!historicalEnvLoads.has(versionId)) {
    historicalEnvLoads.set(versionId, environmentsAPI.getVersionSummary(versionId).then((res) => {
      if (res.data?.environment_version_id && !envOptions.value.some((option) => Number(option.environment_version_id) === Number(versionId))) {
        envOptions.value = [...envOptions.value, { ...res.data, historical: true }]
      }
    }).catch(() => {}).finally(() => historicalEnvLoads.delete(versionId)))
  }
  await historicalEnvLoads.get(versionId)
}
async function fetchEnv() {
  try {
    const res = await environmentsAPI.listAvailable()
    envOptions.value = res.data || []
    await appendHistoricalEnvironment(assignmentEnvId.value)
  } catch { /* 环境加载失败不阻塞题目编辑 */ }
}
watch(
  () => [assignmentEnvId.value, envOptions.value.length],
  () => {
    if (assignmentEnvId.value && envOptions.value.length) void appendHistoricalEnvironment(assignmentEnvId.value)
  },
)

// ── 教学班展示信息 ───────────────────────────────────────────────────────
const offeringOptions = ref([])
const offeringLabel = computed(() => {
  const a = assignment.value || {}
  if (!a.offering_id) return '共享课程模板'
  const offering = offeringOptions.value.find((o) => Number(o.id) === Number(a.offering_id))
  if (offering) return [offering.class_name || offering.title, offering.code].filter(Boolean).join(' · ') || '教学班'
  return a.offering_label || a.class_name || (a.offering_code ? `教学班 ${a.offering_code}` : '教学班')
})
const resolvedCourseName = ref('')
const courseLabel = computed(() => {
  const a = assignment.value || {}
  const direct = a.course_title || a.course?.title || a.course?.name
  if (direct) return direct
  if (resolvedCourseName.value) return resolvedCourseName.value
  return a.course_id != null ? `课程 #${a.course_id}` : '未关联课程'
})
const assignmentScopeLabel = computed(() => [courseLabel.value, offeringLabel.value].filter(Boolean).join(' / '))
/**
 * 教师单作业详情不带 course_title/course；按 course_id 解析真实课程名：
 * 先取课程详情，无权限/失败时回退可见课程列表，均失败时由 courseLabel 显示「课程 #id」。
 */
async function resolveCourseName(data) {
  if (!data) return ''
  const direct = data.course_title || data.course?.title || data.course?.name
  if (direct) return direct
  const id = data.course_id
  if (id == null) return ''
  try {
    const res = await coursesAPI.get(id)
    const title = res?.data?.title || res?.data?.name || res?.data?.course_title
    if (title) return title
  } catch { /* 教师可能没有课程详情权限，继续回退可见列表 */ }
  try {
    const items = await fetchAllPages((params) => coursesAPI.list(params))
    const found = (items || []).find((course) => String(course?.id) === String(id))
    if (found?.title || found?.name) return found.title || found.name
  } catch { /* 无法解析时由编号兜底，不显示错误或缺失的课程名 */ }
  return ''
}
async function fetchOfferingOptions() {
  try { offeringOptions.value = (await offeringsAPI.options())?.data?.items || [] } catch { offeringOptions.value = [] }
}

// ── 计分归属基线与分类 ───────────────────────────────────────────────────
async function loadBindingBaseline() {
  bindingBaseline.value = { enabled: true, category_key: 'regular' }
  gradebookBinding.value = { enabled: true, category_key: 'regular' }
  if (!assignment.value?.offering_id) return
  try {
    const res = await gradebookAPI.bindingOptions(assignment.value.offering_id)
    const data = res?.data || {}
    const categories = Array.isArray(data.categories) && data.categories.length ? data.categories : gradebookCategories.value
    gradebookCategories.value = categories
    const bound = (data.bindings || []).find((b) => b.kind === 'assignment' && (
      Number(b.id) === Number(assignment.value.id)
      || Number(b.assignment_id) === Number(assignment.value.id)
      || Number(b.source_id) === Number(assignment.value.id)
      || Number(b.source) === Number(assignment.value.id)
    ))
    let baseline
    if (bound) baseline = { enabled: bound.enabled !== false, category_key: bound.category_key || null }
    else {
      const preferred = categories.some((c) => c.key === 'regular') ? 'regular' : (categories[0]?.key || null)
      baseline = { enabled: true, category_key: preferred }
    }
    bindingBaseline.value = baseline
    gradebookBinding.value = { ...baseline }
  } catch { /* 保留默认口径，不计为脏 */ }
}

// ── 规则状态（用于全作业检查与发布前检查栏）──────────────────────────────
const ruleStateByQuestion = ref({})
async function loadRuleState(questionId) {
  ruleStateByQuestion.value = { ...ruleStateByQuestion.value, [questionId]: { ...(ruleStateByQuestion.value[questionId] || {}), loading: true } }
  try {
    const res = await gradingVersionsAPI.list(questionId, 'assignment')
    const data = res?.data || {}
    const items = data.items || []
    let active = items.find((item) => item.status === 'active') || null
    if (!active && data.current_grading_version_id != null) active = items.find((item) => item.id === data.current_grading_version_id) || null
    ruleStateByQuestion.value = {
      ...ruleStateByQuestion.value,
      [questionId]: { loading: false, error: '', hasActive: Boolean(active), activeVersion: active ? { id: active.id, version: active.version } : null, versions: items.map((i) => ({ id: i.id, version: i.version, status: i.status })) },
    }
  } catch (e) {
    ruleStateByQuestion.value = {
      ...ruleStateByQuestion.value,
      [questionId]: { loading: false, error: e?.response?.data?.detail?.message || e?.message || '规则状态加载失败', hasActive: false, activeVersion: null, versions: [] },
    }
  }
}
async function loadAllRuleStates() {
  await Promise.all(questions.value.map((q) => loadRuleState(q.id)))
}
function onRuleState(state) {
  if (!state?.questionId) return
  ruleStateByQuestion.value = {
    ...ruleStateByQuestion.value,
    [state.questionId]: {
      loading: Boolean(state.loading),
      error: state.error || '',
      hasActive: Boolean(state.hasActive),
      activeVersion: state.activeVersion || null,
      versions: state.versions || [],
    },
  }
}

// ── 预检（权威服务端优先，接口未落地时本地完整性检查）──────────────────
const preflight = ref(null)
const preflightLoading = ref(false)
const preflightError = ref('')
const publishNotice = ref('')
let preflightTicket = 0
const validTargets = new Set(['question', 'rules', 'schedule', 'env', 'settings', 'due', 'public'])
const validPanels = new Set(['question', 'rules', 'schedule', 'env', 'settings'])

function currentTargetFallback() {
  const a = assignment.value || {}
  return toCount(a.progress?.eligible ?? a.progress?.total ?? a.student_count ?? a.target_count ?? a.eligible_count ?? a.audience?.eligible)
}
const publishedRuleLabels = computed(() => {
  const labels = new Set()
  let activeCount = 0
  for (const q of questions.value) {
    const state = ruleStateByQuestion.value[q.id]
    if (state?.hasActive) {
      activeCount += 1
      if (state.activeVersion?.version != null) labels.add(`第${state.activeVersion.version}版`)
    }
  }
  return { activeCount, labels: [...labels] }
})
const ruleSummaryText = computed(() => {
  if (!questions.value.length) return '尚无题目'
  const { activeCount, labels } = publishedRuleLabels.value
  if (activeCount === questions.value.length) return `已启用${labels.length ? labels.join('、') : ''}`
  if (activeCount === 0) return '未启用'
  return `部分启用（${activeCount}/${questions.value.length} 题）`
})

function buildLocalPreflight() {
  const items = []
  if (!questions.value.length) {
    items.push({ key: 'no-questions', status: 'block', title: '作业题目', message: '至少添加一道题目', target: 'question', actionLabel: '添加题目' })
  }
  questions.value.forEach((q, index) => {
    const qTitle = `第 ${index + 1} 题${q.title ? ` · ${q.title}` : ''}`
    if (!q.title || !q.function_name) {
      items.push({ key: `q-meta-${q.id}`, status: 'block', title: qTitle, message: '补全题目标题与函数签名', target: 'question', questionId: q.id, actionLabel: '去编辑题目' })
    }
    const state = ruleStateByQuestion.value[q.id]
    if (!state || state.loading) {
      items.push({ key: `q-rule-loading-${q.id}`, status: 'block', title: qTitle, message: '正在核对正式判题规则，请稍候', target: 'rules', questionId: q.id, pending: true })
    } else if (state.error) {
      items.push({ key: `q-rule-error-${q.id}`, status: 'block', title: qTitle, message: `无法确认正式判题规则状态：${state.error}`, target: 'rules', questionId: q.id, actionLabel: '刷新规则' })
    } else if (!state.hasActive) {
      items.push({ key: `q-rule-${q.id}`, status: 'block', title: qTitle, message: '核对并启用正式判题规则', target: 'rules', questionId: q.id, actionLabel: '去核对规则' })
    }
    if (!(q.public_cases || []).length) {
      items.push({ key: `q-public-${q.id}`, status: 'warn', title: qTitle, message: '尚未添加公开样例（建议补充，不阻塞发布）', target: 'public', questionId: q.id, actionLabel: '去添加样例' })
    }
  })
  if (!assignment.value?.environment_version_id) {
    items.push({ key: 'env-missing', status: 'block', title: '运行环境', message: '尚未选择运行环境', target: 'env', actionLabel: '去选择环境' })
  }
  if (assignment.value?.due_at && parseApiDateTime(assignment.value.due_at).getTime() <= Date.now()) {
    items.push({ key: 'due-past', status: 'warn', title: '截止时间', message: '截止时间早于当前时间，发布后学生将无法提交', target: 'due', actionLabel: '调整截止' })
  }
  const blockers = items.filter((item) => item.status === 'block')
  return {
    source: 'local', ready: blockers.length === 0, items, blockers,
    warnings: items.filter((item) => item.status === 'warn'),
    draftRevision: null, token: null, targetCount: currentTargetFallback(), excludedCount: 0,
    totalQuestions: questions.value.length,
    gradingSummary: questions.value.length ? `${questions.value.length} 题，${ruleSummaryText.value}` : '尚无题目',
    fetchedAt: Date.now(),
  }
}

const BLOCKER_MESSAGES = {
  GRADING_VERSION_REQUIRED: '核对并启用正式判题规则',
  ASSIGNMENT_HAS_NO_QUESTIONS: '至少添加一道题目',
  GRADING_VERSION_MISSING: '尚未保存判题规则草稿 → 核对并启用正式判题规则',
  GRADING_VERSION_DRAFT_NOT_CONFIRMED: '判题规则草稿待确认并冻结 → 核对并启用正式判题规则',
  GRADING_VERSION_NOT_CONFIRMED: '判题规则尚未确认并冻结 → 核对并启用正式判题规则',
  GRADING_VERSION_NOT_ACTIVE: '判题规则已冻结但尚未启用 → 核对并启用正式判题规则',
  GRADING_VERSION_NOT_ACTIVATED: '判题规则尚未启用 → 核对并启用正式判题规则',
  GRADING_VERSION_ISOLATION_NOT_CONFIRMED: '需确认逐例独立执行的新规则 → 核对并启用正式判题规则',
  GRADING_VERSION_RUBRIC_REQUIRED: '该评分模式需先生成并锁定评分标准（Rubric）→ 核对并启用正式判题规则',
  GRADING_VERSION_INVALID_WEIGHTS: '评分权重合计不合法 → 核对并启用正式判题规则',
  GRADING_VERSION_LEGACY_FORMAT: '旧版评分规则需重新生成草稿 → 核对并启用正式判题规则',
  GRADING_VERSION_NOT_BOUND: '评分版本尚未绑定到题目 → 核对并启用正式判题规则',
  GRADING_RULE_NOT_ACTIVE: '核对并启用正式判题规则',
  NO_ACTIVE_GRADING_VERSION: '核对并启用正式判题规则',
  RUBRIC_NOT_LOCKED: '生成并锁定评分标准（Rubric）',
  RUBRIC_REQUIRED: '生成并锁定评分标准（Rubric）',
  NO_QUESTIONS: '至少添加一道题目',
  EMPTY_QUESTIONS: '至少添加一道题目',
  ASSIGNMENT_NO_QUESTIONS: '至少添加一道题目',
  ENVIRONMENT_REQUIRED: '选择运行环境',
  ASSIGNMENT_ENVIRONMENT_REQUIRED: '选择运行环境',
}
function translateQuestionIds(message) {
  let text = String(message || '')
  for (let i = 0; i < questions.value.length; i += 1) {
    const id = String(questions.value[i].id)
    const re = new RegExp(`题目\\s*#?\\s*${id}(?!\\d)`, 'g')
    text = text.replace(re, `第 ${i + 1} 题`)
    if (questions.value.length <= 8) {
      const bare = new RegExp(`(^|[^\\d])${id}(?=$|[^\\d])`, 'g')
      text = text.replace(bare, (_m, prefix) => `${prefix}第 ${i + 1} 题`)
    }
  }
  return text
}
function guessTarget(code, message) {
  const raw = `${code || ''} ${message || ''}`
  if (/grading|rubric|version|rule|规则|版本|判题/i.test(raw)) return 'rules'
  if (/environment|环境/i.test(raw)) return 'env'
  if (/audience|scope|whitelist|target|范围|名单|学生/i.test(raw)) return 'schedule'
  if (/due|deadline|截止|时间/i.test(raw)) return 'due'
  if (/question|题目|函数签名|题面/i.test(raw)) return 'question'
  return 'settings'
}
function normalizeStatus(value) {
  const text = String(value ?? '').toLowerCase()
  if (['pass', 'passed', 'ok', 'success', 'ready', 'done'].includes(text)) return 'pass'
  if (['warn', 'warning', 'risk'].includes(text)) return 'warn'
  if (['block', 'blocked', 'fail', 'failed', 'error', 'missing', 'required', 'blocking'].includes(text)) return 'block'
  return ''
}
function mapServerCheck(rawItem, index, defaultStatus) {
  let raw = rawItem
  if (typeof raw === 'string') raw = { message: raw }
  if (!raw || typeof raw !== 'object') return null
  const code = raw.code || raw.key || raw.type || ''
  let status = normalizeStatus(raw.status ?? raw.level ?? raw.result ?? raw.state)
  if (!status) {
    if (raw.ok === false || raw.passed === false || raw.valid === false || raw.blocking === true) status = 'block'
    else if (raw.ok === true || raw.passed === true || raw.valid === true) status = 'pass'
    else status = defaultStatus
  }
  const qid = raw.question_id ?? raw.questionId ?? raw.judge_question_id ?? null
  let questionIndex = -1
  if (qid != null) questionIndex = questions.value.findIndex((q) => Number(q.id) === Number(qid))
  if (questionIndex < 0) {
    // 后端（作业发布预检 / 评分版本预检）的 question_index 为 1-based；兼容 0-based 的旧数据
    const rawIndex = toCount(raw.question_index)
    const rawNo = toCount(raw.question_no ?? raw.question_number)
    if (rawNo != null && rawNo >= 1 && rawNo <= questions.value.length) questionIndex = rawNo - 1
    else if (rawIndex != null && rawIndex >= 1 && rawIndex <= questions.value.length) questionIndex = rawIndex - 1
    else if (rawIndex === 0 && questions.value.length) questionIndex = 0
  }
  const q = questionIndex >= 0 ? questions.value[questionIndex] : null
  const explicitTarget = String(raw.target || raw.panel || raw.jump_to || '').toLowerCase()
  const stepTargets = {
    questions: 'question', schedule: 'due', audience: 'schedule', environment: 'env',
    grading_version: 'rules', ai_rubric: 'rules', gradebook: 'settings',
  }
  let target = validTargets.has(explicitTarget) ? explicitTarget : (stepTargets[raw.step] || null)
  if (!target && raw.field) {
    const field = String(raw.field).toLowerCase()
    if (/due|deadline/.test(field)) target = 'due'
    else if (/audience|whitelist|exclude|class|scope/.test(field)) target = 'schedule'
    else if (/environment/.test(field)) target = 'env'
    else if (/title|function|signature|public|hidden|test|code/.test(field)) target = 'question'
  }
  const mapped = BLOCKER_MESSAGES[raw.reason_code] || BLOCKER_MESSAGES[code]
  let message = mapped || raw.message || raw.detail || raw.reason || raw.label || raw.title || ''
  if (!mapped && q && typeof message === 'string') {
    // 后端题级提示常带「第 N 题（title）：」前缀，标题已单独展示，消息中去除重复前缀
    message = message.replace(/^第\s*\d+\s*题[^：:]{0,80}[：:]\s*/, '')
  }
  if (mapped && raw.message && !/[：:]/.test(String(raw.message))) {
    // 已知错误码使用面向教师的人话，不保留原始技术 ID 列表
    message = mapped
  }
  message = translateQuestionIds(message || '请核对并处理该项')
  if (!target) {
    if (q && status === 'block' && !raw.field) target = guessTarget(code, raw.message || code)
    if (!target) target = guessTarget(code, raw.message || raw.label || '')
  }
  if (target === 'question' && /grading|rubric|规则|判题/i.test(`${code} ${raw.message || ''}`)) target = 'rules'
  let title = raw.title || raw.label || ''
  if (q) title = `第 ${questionIndex + 1} 题${q.title ? ` · ${q.title}` : ''}`
  else if (!title) title = target === 'rules' ? '正式判题规则' : target === 'env' ? '运行环境' : target === 'schedule' || target === 'due' ? '发布范围与截止' : target === 'question' ? '作业题目' : '发布前检查'
  return {
    key: `srv-${index}-${code || title}`,
    code,
    status,
    title,
    message: String(message),
    target: target || 'settings',
    questionId: q ? q.id : (qid != null ? qid : null),
    actionLabel: status === 'block' ? '去处理' : '',
    field: raw.field || '',
  }
}
function normalizeServerPreflight(data) {
  const raw = data && typeof data === 'object' ? data : {}
  const checksRaw = Array.isArray(raw.checks) ? raw.checks : (Array.isArray(raw.items) ? raw.items : [])
  const blockingRaw = [
    ...(Array.isArray(raw.blocking_items) ? raw.blocking_items : []),
    ...(Array.isArray(raw.blockers) ? raw.blockers : []),
    ...(Array.isArray(raw.blocking) ? raw.blocking : []),
    ...(Array.isArray(raw.issues) ? raw.issues : []),
    ...(Array.isArray(raw.errors) ? raw.errors : []),
  ]
  const warningsRaw = [
    ...(Array.isArray(raw.warnings) ? raw.warnings : []),
    ...(Array.isArray(raw.warning_items) ? raw.warning_items : []),
    ...(Array.isArray(raw.warnings_detail) ? raw.warnings_detail : []),
  ]
  const items = []
  const seen = new Set()
  const push = (rawItem, index, defaultStatus) => {
    const mapped = mapServerCheck(rawItem, index, defaultStatus)
    if (!mapped) return
    const signature = `${mapped.status}|${mapped.title}|${mapped.message}|${mapped.questionId ?? ''}`
    if (seen.has(signature)) return
    seen.add(signature)
    items.push(mapped)
  }
  checksRaw.forEach((item, index) => push(item, index, 'pass'))
  blockingRaw.forEach((item, index) => push(item, checksRaw.length + index, 'block'))
  warningsRaw.forEach((item, index) => push(item, checksRaw.length + blockingRaw.length + index, 'warn'))
  let readyFlag
  if (typeof raw.ready === 'boolean') readyFlag = raw.ready
  else if (typeof raw.passed === 'boolean') readyFlag = raw.passed
  else if (typeof raw.ok === 'boolean') readyFlag = raw.ok
  else readyFlag = !items.some((item) => item.status === 'block')
  if (!readyFlag && !items.some((item) => item.status === 'block')) {
    const message = translateQuestionIds(raw.message || raw.reason || raw.detail || '服务端预检未通过，请处理后再发布')
    items.push({ key: 'srv-not-ready', code: raw.code || 'NOT_READY', status: 'block', title: '发布前检查', message, target: guessTarget(raw.code, message), questionId: null, actionLabel: '去处理', field: '' })
  }
  const blockers = items.filter((item) => item.status === 'block')
  const warnings = items.filter((item) => item.status === 'warn')
  const draftRevision = raw.draft_revision ?? raw.assignment_revision ?? raw.expected_revision ?? raw.revision ?? raw.draft_version ?? raw.row_version ?? null
  const token = raw.preflight_token ?? raw.token ?? raw.confirm_token ?? null
  const gradingRules = Array.isArray(raw.grading_rules) ? raw.grading_rules : []
  let gradingSummary = raw.grading_version ?? raw.grading ?? raw.rules ?? raw.rule_summary ?? null
  if (gradingSummary && typeof gradingSummary === 'object') {
    gradingSummary = gradingSummary.summary || gradingSummary.label || gradingSummary.text
      || (Array.isArray(gradingSummary.active_versions) ? gradingSummary.active_versions.map((v) => typeof v === 'object' ? `第${v.version}版` : v).join('、') : null)
  }
  if (!gradingSummary && gradingRules.length) {
    const readyRules = gradingRules.filter((rule) => rule.ready)
    if (readyRules.length === gradingRules.length) {
      const labels = new Set()
      for (const rule of readyRules) {
        const versionNumber = rule.active_version?.version_number ?? rule.executable_version?.version_number
        if (versionNumber != null) labels.add(`第${versionNumber}版`)
      }
      gradingSummary = `${gradingRules.length} 题，已启用${labels.size ? [...labels].join('、') : '正式判题规则'}`
    } else {
      gradingSummary = `${gradingRules.length} 题，${readyRules.length} 题规则已就绪`
    }
  }
  return {
    source: 'server',
    ready: blockers.length ? false : readyFlag,
    items,
    blockers,
    warnings,
    draftRevision,
    digest: raw.digest ?? raw.expected_digest ?? null,
    token,
    targetCount: toCount(raw.target_count ?? raw.target ?? raw.eligible ?? raw.eligible_count ?? raw.target_students ?? raw.student_count ?? raw.audience?.eligible ?? raw.range?.eligible),
    excludedCount: toCount(raw.excluded_count ?? raw.excluded ?? raw.excluded_students ?? raw.audience?.excluded) ?? 0,
    totalQuestions: toCount(raw.total_questions ?? raw.question_count ?? raw.questions_total ?? (Array.isArray(raw.questions) ? raw.questions.length : null)),
    gradingSummary: gradingSummary ? String(gradingSummary) : null,
    gradingRules,
    rulesReady: typeof raw.rules_ready === 'boolean' ? raw.rules_ready : null,
    environment: raw.environment || null,
    environmentReady: typeof raw.environment_ready === 'boolean' ? raw.environment_ready : null,
    audience: raw.audience || null,
    schedule: raw.schedule || null,
    gradebook: raw.gradebook || null,
    steps: Array.isArray(raw.steps) ? raw.steps : [],
    fetchedAt: Date.now(),
    raw,
  }
}

async function runPreflight() {
  const ticket = ++preflightTicket
  preflightLoading.value = true
  preflightError.value = ''
  try {
    let result = null
    let serverError = null
    try {
      const bindingEnabled = gradebookBinding.value.enabled !== false
      const categoryKey = bindingEnabled ? (gradebookBinding.value.category_key || undefined) : undefined
      const res = await assignmentWorkflowApi.publishPreflight(route.params.id, {
        gradebook_enabled: bindingEnabled,
        ...(categoryKey ? { gradebook_category_key: categoryKey } : {}),
      })
      if (ticket !== preflightTicket) return null
      if (res?.data) result = normalizeServerPreflight(res.data)
    } catch (e) {
      if (ticket !== preflightTicket) return null
      if (isNotFound(e)) serverError = null
      else serverError = e
    }
    if (!result) {
      if (serverError) {
        preflightError.value = serverError?.response?.data?.detail?.message || serverError?.message || '发布预检暂不可用，请稍后重试'
        preflight.value = null
        return null
      }
      await loadAllRuleStates()
      if (ticket !== preflightTicket) return null
      result = buildLocalPreflight()
    }
    preflight.value = result
    return result
  } finally {
    if (ticket === preflightTicket) preflightLoading.value = false
  }
}
const wholeChecks = computed(() => preflight.value?.items || [])
const wholeCheckBlockers = computed(() => (preflight.value?.items || []).filter((item) => item.status === 'block'))
const targetCount = computed(() => preflight.value?.targetCount ?? currentTargetFallback())
const excludedCount = computed(() => preflight.value?.excludedCount ?? 0)
const publicCasesArr = computed({
  get: () => {
    try { return JSON.parse(form.value.public_cases) } catch { return [] }
  },
  set: (arr) => { form.value.public_cases = JSON.stringify(arr) },
})

// 试跑仅是当前标签页的编辑辅助。缓存摘要和计数，避免持久化教师代码、输入与输出。
const sampleInputs = computed(() => JSON.stringify([
  route.params.id, editingId.value, form.value.function_name, form.value.starter_code,
  publicCasesArr.value, form.value.time_limit_ms, form.value.memory_limit_mb,
  activeQuestion.value?.environment_version_id, assignmentEnvId.value,
  assignmentPolicy.value, assignmentAllowedImports.value, activeQuestion.value?.import_policy_mode,
  activeQuestion.value?.allowed_imports,
]))
const sampleCacheKey = computed(() => auth.user?.id && editingId.value
  ? `dai.sampleCheck.${auth.user.id}.${route.params.id}.${editingId.value}` : '')
let sampleRequest = 0
const sampleSuccess = (status) => ['accepted', 'passed', 'pass', 'success'].includes(String(status || '').toLowerCase())

async function sampleDigest(inputs) {
  const bytes = new TextEncoder().encode(inputs)
  const digest = await crypto.subtle.digest('SHA-256', bytes)
  return Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, '0')).join('')
}
async function restoreSampleResult(request) {
  const key = sampleCacheKey.value
  if (!key || !globalThis.crypto?.subtle) return
  try {
    const saved = JSON.parse(sessionStorage.getItem(key))
    if (!sampleSuccess(saved?.status) || saved.digest !== await sampleDigest(sampleInputs.value)) return
    if (request === sampleRequest) runResult.value = { ...saved, restored: true }
  } catch { /* 浏览器禁用存储时仍可正常试跑 */ }
}
watch(sampleInputs, () => {
  ++sampleRequest
  runResult.value = null
}, { flush: 'sync' })

async function storeSampleResult(request, result) {
  const key = sampleCacheKey.value
  if (!key || !globalThis.crypto?.subtle || !sampleSuccess(result.status)) return
  try {
    const digest = await sampleDigest(sampleInputs.value)
    if (request !== sampleRequest) return
    const { status, tests_passed, tests_total } = result
    sessionStorage.setItem(key, JSON.stringify({ digest, status, tests_passed, tests_total }))
  } catch { /* 存储不可用不影响当前试跑结果 */ }
}

const publicSampleCheck = computed(() => {
  const count = publicCasesArr.value.length
  if (!count) return { tone: 'warn', text: '待添加' }
  const status = String(runResult.value?.status || '').toLowerCase()
  if (['accepted', 'passed', 'pass', 'success'].includes(status)) {
    const total = toCount(
      runResult.value?.tests_total ?? runResult.value?.total ?? runResult.value?.total_count ?? runResult.value?.cases_total,
    ) ?? count
    const passed = toCount(
      runResult.value?.tests_passed ?? runResult.value?.passed ?? runResult.value?.passed_count ?? runResult.value?.passed_cases,
    ) ?? total
    if (total !== count || passed !== total) return { tone: 'warn', text: '样例结果不一致，请重新运行' }
    return { tone: 'pass', text: `通过 ${passed} / ${total}${runResult.value.restored ? '（本次会话）' : ''}` }
  }
  if (status === 'running') return { tone: 'warn', text: '正在运行样例…' }
  if ([
    'error', 'failed', 'fail', 'wrong_answer', 'runtime_error', 'compile_error',
    'empty_code', 'time_limit_exceeded', 'import_not_allowed', 'import_not_installed', 'system_error',
  ].includes(status)) {
    return { tone: 'danger', text: '未通过，请检查' }
  }
  return { tone: 'warn', text: `已添加 ${count} 项，待运行` }
})
const serverGradingRules = computed(() => (Array.isArray(preflight.value?.gradingRules) ? preflight.value.gradingRules : []))
const railRuleText = computed(() => {
  const rules = serverGradingRules.value
  if (rules.length) {
    const ready = rules.filter((rule) => rule.ready)
    if (ready.length === rules.length) {
      const labels = new Set()
      for (const rule of ready) {
        const versionNumber = rule.active_version?.version_number ?? rule.executable_version?.version_number
        if (versionNumber != null) labels.add(`第${versionNumber}版`)
      }
      return `已启用${labels.size ? [...labels].join('、') : '正式判题规则'}`
    }
    return `待启用（${ready.length}/${rules.length} 题已就绪）`
  }
  if (!questions.value.length) return '尚无题目'
  const { activeCount, labels } = publishedRuleLabels.value
  if (activeCount === questions.value.length) return `已启用${labels.length ? labels.join('、') : ''}`
  return activeCount === 0 ? '未启用' : `待启用（${activeCount}/${questions.value.length} 题已启用）`
})
const railRuleTone = computed(() => {
  const rules = serverGradingRules.value
  if (rules.length) return rules.every((rule) => rule.ready) ? 'pass' : 'warn'
  return questions.value.length > 0 && publishedRuleLabels.value.activeCount === questions.value.length ? 'pass' : 'warn'
})
const serverEnvTone = computed(() => {
  if (preflight.value?.source !== 'server') return null
  if (preflight.value.environmentReady === false) return 'warn'
  if (preflight.value.environment && preflight.value.environment.ready === false) return 'warn'
  return 'plain'
})
const railChecks = computed(() => [
  { key: 'scope', label: '教学班', value: `${offeringLabel.value}${targetCount.value != null ? ` · ${targetCount.value} 人` : ''}`, tone: targetCount.value === 0 ? 'warn' : 'plain', target: 'schedule' },
  { key: 'env', label: '运行环境', value: effectiveEnv.value ? `${effectiveEnv.value.display_name} v${effectiveEnv.value.version_number}` : (envLabel(assignmentEnvId.value)), tone: serverEnvTone.value || (effectiveEnv.value ? 'plain' : 'warn'), target: 'env' },
  { key: 'public', label: '公开样例', value: publicSampleCheck.value.text, tone: publicSampleCheck.value.tone, target: 'public' },
  { key: 'rule', label: '正式判题规则', value: railRuleText.value, tone: railRuleTone.value, target: 'rules' },
])
const publishButtonText = computed(() => {
  if (!assignment.value) return '加载中…'
  if (!assignmentDraft.value) return '已发布'
  if (preflightLoading.value) return '正在预检…'
  if (targetCount.value != null) return `确认并发布给 ${targetCount.value} 人`
  return '确认并发布'
})
const publishButtonHelp = computed(() => {
  if (!assignment.value) return '正在读取作业信息…'
  if (!assignmentDraft.value) return '作业已发布，学生可在发布范围内查看与提交。'
  if (dirtyItems.value.length) return '存在未保存的变更：点击发布将先保存、重新预检，全部通过后才进入发布确认。'
  return '完成所有检查后即可发布；发布前不会直接提交。'
})
const gradingRuleSummaryForConfirm = computed(() => {
  if (preflight.value?.gradingSummary) return preflight.value.gradingSummary
  if (!questions.value.length) return '尚无题目'
  const { activeCount, labels } = publishedRuleLabels.value
  if (activeCount === questions.value.length) return `${questions.value.length} 题，已启用${labels.length ? labels.join('、') : ''}`
  return `${questions.value.length} 题，${railRuleText.value}`
})
const dueTextForConfirm = computed(() => formatTeachingDateTime(dueDraft.value || assignment.value?.due_at) || '长期开放（未设置截止）')
const scopeTextForConfirm = computed(() => {
  const count = targetCount.value
  const excluded = excludedCount.value
  if (count == null) return '范围由服务端预检确认'
  return `本班 ${count} 人${excluded > 0 ? `，排除 ${excluded} 人` : '，无排除'}`
})

// ── 数据加载 ─────────────────────────────────────────────────────────────
function resetQuestionForm() {
  form.value = {
    title: '', description: '', function_name: '', signature: '',
    starter_code: '', public_cases: '[]', hidden_tests: '',
    time_limit_ms: 10000, memory_limit_mb: 256,
  }
  editingId.value = null
}
function applyQuestion(q) {
  privateTestsMissing.value = typeof q.hidden_tests !== 'string'
  discardAiDraftIfDirty()
  resetAiDraft()
  editingId.value = q.id
  activeId.value = q.id
  form.value = {
    title: q.title || '', description: q.description || '', function_name: q.function_name || '',
    signature: q.signature || '', starter_code: q.starter_code || '',
    public_cases: JSON.stringify(q.public_cases || [], null, 2), hidden_tests: q.hidden_tests || '',
    time_limit_ms: q.time_limit_ms ?? 10000, memory_limit_mb: q.memory_limit_mb ?? 256,
  }
  formKey.value += 1
  runResult.value = null
  void restoreSampleResult(++sampleRequest)
  fieldErrors.value = {}
  markFormClean()
}
function resetToNextQuestion() {
  privateTestsMissing.value = false
  discardAiDraftIfDirty()
  resetAiDraft()
  resetQuestionForm()
  activeId.value = 'new'
  formKey.value += 1
  runResult.value = null
  fieldErrors.value = {}
  markFormClean()
  window.scrollTo?.({ top: 0, behavior: 'smooth' })
}
function selectInitialQuestion({ focusFirst = false, requestedQuestion = '' } = {}) {
  const wanted = positiveId(requestedQuestion)
  let target = wanted ? questions.value.find((q) => String(q.id) === wanted) : null
  if (!target && questions.value.length) target = questions.value[0]
  if (target) applyQuestion(target)
  else {
    resetToNextQuestion()
    nextTick(() => document.getElementById('qe-title-input')?.focus?.())
  }
  if (focusFirst) nextTick(() => document.getElementById('qe-title-input')?.focus?.())
}
async function fetch({ resyncActive = false } = {}) {
  loading.value = true
  loadError.value = false
  try {
    const [aRes, qRes] = await Promise.all([
      assignmentsAPI.get(route.params.id),
      assignmentsAPI.getQuestions(route.params.id),
    ])
    // 课程名解析完成后再挂载作业，避免真实课程名到达前闪现「课程 #id」兜底。
    const resolvedCourse = await resolveCourseName(aRes.data)
    assignment.value = aRes.data
    resolvedCourseName.value = resolvedCourse
    questions.value = qRes.data.items || qRes.data
    dueDraft.value = isoKey(aRes.data.due_at)
    assignmentEnvId.value = aRes.data.environment_version_id ?? null
    if (!assignmentEnvId.value && envOptions.value.length && !aRes.data.status) {
      assignmentEnvId.value = envOptions.value[0].environment_version_id
    }
    await appendHistoricalEnvironment(assignmentEnvId.value)
    assignmentPolicy.value = aRes.data.import_policy_mode || 'unrestricted'
    assignmentAllowedImports.value = [...(aRes.data.allowed_imports || [])]
    savedEnvSnapshot.value = { environmentVersionId: aRes.data.environment_version_id ?? assignmentEnvId.value, importPolicyMode: aRes.data.import_policy_mode || 'unrestricted', allowedImports: [...(aRes.data.allowed_imports || [])] }
    envTouched.value = false
    audienceMode.value = aRes.data.audience_mode || 'all_enrolled'
    audienceClassIds.value = [...(aRes.data.audience_class_ids || [])]
    audienceWhitelistIds.value = [...(aRes.data.whitelist_student_ids || [])]
    audienceExcludedIds.value = [...(aRes.data.excluded_student_ids || [])]
    fieldErrors.value = {}
    await loadBindingBaseline()
    if (resyncActive && activeId.value !== null) {
      const current = activeId.value === 'new' ? null : questions.value.find((q) => q.id === activeId.value)
      if (current) applyQuestion(current)
      else if (questions.value.length) applyQuestion(questions.value[0])
      else resetToNextQuestion()
    } else if (activeId.value === null) {
      selectInitialQuestion({
        focusFirst: firstQuery(route.query.focus) === 'first',
        requestedQuestion: firstQuery(route.query.question),
      })
    }
    const panel = firstQuery(route.query.panel)
    if (['question', 'rules', 'schedule', 'env', 'settings'].includes(panel)) mainPanel.value = panel
    if (firstQuery(route.query.preview) === '1') previewOpen.value = true
    void loadAllRuleStates()
  } catch {
    if (!assignment.value) loadError.value = true
    app.showToast('加载失败', 'error')
  } finally {
    loading.value = false
    if (!loadError.value && activeId.value === null && questions.value.length === 0 && assignmentDraft.value) {
      resetToNextQuestion()
      nextTick(() => document.getElementById('qe-title-input')?.focus?.())
    }
  }
}

// ── AI 评分配置（教师参考解）────────────────────────────────────────────
const aiDraft = ref({ grading_mode: 'legacy', teacher_constraints: {}, reference_solution: '', test_groups: [], score_cap_rules: [] })
const aiDraftDirty = ref(false)
const aiFormKey = ref(0)
const aiDraftMsg = ref('')
function resetAiDraft() {
  aiDraft.value = { grading_mode: 'legacy', teacher_constraints: {}, reference_solution: '', test_groups: [], score_cap_rules: [] }
  aiDraftDirty.value = false
  aiFormKey.value += 1
  aiDraftMsg.value = ''
}
function onAiDraftChange(v) { aiDraft.value = v; aiDraftDirty.value = true }
function onDraftGenerateTestGroups() { aiDraftMsg.value = '请先保存题目后再生成测试组' }
function discardAiDraftIfDirty() {
  if (activeId.value === 'new' && aiDraftDirty.value) {
    app.showToast('当前新题的 AI 配置草稿未保存，已丢弃', 'error')
    resetAiDraft()
  }
}
const currentGradingMode = computed(() => {
  if (!editingId.value) return aiDraft.value.grading_mode
  return activeQuestion.value?.grading_mode || 'legacy'
})
const aiGateNotice = computed(() => {
  if (currentGradingMode.value === 'legacy') return ''
  return `当前题目为 ${currentGradingMode.value} 模式，若 Rubric 未生成并锁定，发布将被拒绝。`
})

// ── 题面函数签名解析 / 公开样例 ─────────────────────────────────────────
const fnParseState = ref('')
watch(() => form.value.signature, (sig) => {
  const m = /^\s*def\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(/.exec(sig || '')
  if (m) {
    form.value.function_name = m[1]
    fnParseState.value = `已识别函数名「${m[1]}」`
  } else if (sig && sig.trim()) {
    fnParseState.value = '未识别到 def 签名，请按 def xxx(...) 格式填写'
  } else {
    fnParseState.value = ''
  }
})
// ── 题目切换与保存 ───────────────────────────────────────────────────────
const lastSaveError = ref('')
function clearError(key) {
  if (!fieldErrors.value[key]) return
  const next = { ...fieldErrors.value }
  delete next[key]
  fieldErrors.value = next
}
function setError(key, message) {
  fieldErrors.value = { ...fieldErrors.value, [key]: message }
  lastSaveError.value = message
}
function focusEditorField(key) {
  nextTick(() => {
    if (key === 'due') document.getElementById('assignment-due-at')?.focus?.()
    else if (key === 'title') { mainPanel.value = 'question'; document.getElementById('qe-title-input')?.focus?.() }
    else if (key === 'signature') { mainPanel.value = 'question'; document.getElementById('qe-signature-input')?.focus?.() }
    else if (key === 'publicCases') { mainPanel.value = 'question'; document.getElementById('qe-testcases-section')?.scrollIntoView?.({ block: 'start', behavior: 'smooth' }) }
    else if (key === 'audience') { mainPanel.value = 'schedule'; document.getElementById('qe-audience-section')?.scrollIntoView?.({ block: 'start' }) }
    else if (key === 'env') { mainPanel.value = 'env'; document.getElementById('qe-env-panel')?.scrollIntoView?.({ block: 'start' }) }
  })
}
async function requestQuestionSwitch(action, { label = '切换题目' } = {}) {
  void label
  if (questionBusy.value || questionSwitchBusy.value) return false
  if (!assignmentDraft.value) return action()
  if (pendingConfigId.value) {
    const ok = await askConfirm({
      key: 'pending-config', title: 'AI 配置尚未保存',
      message: `题目记录 ${pendingConfigId.value} 已创建，但 AI 配置尚未保存。放弃后切换将丢失该配置草稿（题目本身仍保留）。`,
      confirmText: '放弃并切换', cancelText: '继续编辑', danger: true,
    })
    if (!ok) return false
    pendingConfigId.value = null
    return action()
  }
  if (questionDirty.value) {
    const answer = await askConfirm({
      key: 'switch-question', title: '切换题目？',
      message: `当前${questionDirtyLabel.value}有未保存的修改。切换后这些修改将丢失。`,
      confirmText: '放弃并切换', secondaryText: '保存后切换', cancelText: '继续编辑', danger: true,
    })
    if (!answer) return false
    if (answer === 'secondary') {
      questionSwitchBusy.value = true
      try {
        const saved = await submitQuestion({ keepActive: true })
        if (!saved) return false
      } finally { questionSwitchBusy.value = false }
    }
    return action()
  }
  return action()
}
function userOpenEdit(q, { panel = 'question', scrollAi = false } = {}) {
  if (q && String(q.id) === String(activeId.value)) {
    if (validPanels.has(panel)) mainPanel.value = panel
    if (scrollAi) nextTick(() => document.getElementById('ai-config-section')?.scrollIntoView?.({ behavior: 'smooth', block: 'start' }))
    return Promise.resolve(true)
  }
  return requestQuestionSwitch(() => {
    applyQuestion(q)
    mainPanel.value = panel
    if (scrollAi) nextTick(() => document.getElementById('ai-config-section')?.scrollIntoView?.({ behavior: 'smooth', block: 'start' }))
    return true
  })
}
function startNew() {
  if (!assignmentDraft.value) return Promise.resolve(false)
  return requestQuestionSwitch(() => {
    resetToNextQuestion()
    mainPanel.value = 'question'
    return true
  })
}
function scrollToAiConfig() {
  nextTick(() => document.getElementById('ai-config-section')?.scrollIntoView?.({ behavior: 'smooth', block: 'start' }))
}
/** 统一的「编辑」入口：从任意作业级面板返回当前题编辑，并把焦点放到题目标题。 */
function enterQuestionEditor() {
  mainPanel.value = 'question'
  nextTick(() => {
    const title = document.getElementById('qe-title-input')
    title?.scrollIntoView?.({ behavior: 'smooth', block: 'center' })
    title?.focus?.({ preventScroll: true })
  })
}
function selectRulesQuestion(q) {
  if (activeId.value === q.id && mainPanel.value === 'rules') return
  void userOpenEdit(q, { panel: 'rules' })
}

function draftConfig() {
  const draft = aiDraft.value
  return {
    grading_mode: draft.grading_mode,
    teacher_constraints: draft.teacher_constraints || {},
    reference_solution: draft.reference_solution || null,
    test_groups: draft.test_groups,
    score_cap_rules: draft.score_cap_rules,
  }
}
async function refreshQuestions() {
  try {
    const { data } = await assignmentsAPI.getQuestions(route.params.id)
    questions.value = data.items || data
  } catch {
    app.showToast('题目已保存，但列表刷新失败，请稍后重新加载', 'error')
  }
}
async function submitQuestion(options = {}) {
  const opts = typeof options === 'boolean' ? { fromPublish: options } : (options || {})
  const { fromPublish = false, keepActive = true, addNext = false, confirmedReplace = false } = opts
  const stayOnCurrent = keepActive && !addNext
  if (saving.value || (publishing.value && !fromPublish) || !assignmentDraft.value || activeId.value === null) return false
  fieldErrors.value = {}
  lastSaveError.value = ''
  let firstErrorKey = ''
  if (!form.value.title || !form.value.title.trim()) { setError('title', '请填写题目标题'); firstErrorKey ||= 'title' }
  if (!form.value.function_name || !/^[A-Za-z_][A-Za-z0-9_]*$/.test(form.value.function_name)) {
    setError('function_name', '请填写有效的函数签名（如 def add(a, b) -> int），以便自动识别函数名')
    firstErrorKey ||= 'signature'
  }
  if (!form.value.title || !form.value.function_name) {
    app.showToast('请填写标题和函数名', 'error')
    focusEditorField(firstErrorKey || 'title')
    return false
  }
  let publicCases
  try { publicCases = JSON.parse(form.value.public_cases) }
  catch {
    setError('publicCases', '公开样例 JSON 格式错误，请修正后保存')
    app.showToast('公开样例 JSON 格式错误', 'error')
    focusEditorField('publicCases')
    return false
  }
  if (editingId.value && privateTestsMissing.value) {
    if (form.value.hidden_tests.trim() && !confirmedReplace) {
      const ok = await askConfirm({
        key: 'private-tests', title: '替换原有私有测试？',
        message: '原有私有测试未回填到编辑区。当前填写的私有测试将替换服务端原有内容；如果只想修改其他字段，请清空私有测试后保存。',
        confirmText: '确认替换并保存', cancelText: '取消', danger: true,
      })
      if (!ok) return false
      return submitQuestion({ ...opts, confirmedReplace: true })
    }
  }
  saving.value = true
  try {
    const payload = {
      ...form.value,
      public_cases: publicCases,
      environment_version_id: null,
      import_policy_mode: 'inherit',
      allowed_imports: [],
    }
    if (editingId.value && privateTestsMissing.value) {
      if (!payload.hidden_tests.trim()) delete payload.hidden_tests
    }
    const targetId = editingId.value || pendingConfigId.value
    const positionBefore = editingId.value ? Math.max(0, questions.value.findIndex((q) => q.id === editingId.value)) : questions.value.length
    let savedQuestionId = targetId
    if (targetId) {
      await assignmentsAPI.updateQuestion(route.params.id, targetId, payload)
      if (payload.hidden_tests !== undefined) privateTestsMissing.value = false
    } else {
      Object.assign(payload, draftConfig())
      const res = await assignmentsAPI.createQuestion(route.params.id, payload)
      savedQuestionId = res?.data?.id || null
      if (aiDraftDirty.value) {
        if (!savedQuestionId) throw new Error('未收到题目编号，请先核对题目列表')
        pendingConfigId.value = savedQuestionId
      }
    }
    if (pendingConfigId.value) {
      try {
        await aiGradingAPI.updateConfig('assignment', pendingConfigId.value, draftConfig())
      } catch (e) {
        app.showToast(`AI 配置未保存：${e.response?.data?.detail?.message || e.message || '请重试'}`, 'error')
        lastSaveError.value = 'AI 配置未保存，请重试保存（不会重复创建题目）'
        return false
      }
      pendingConfigId.value = null
    }
    lastSavedAt.value = new Date()
    const wasNew = !editingId.value
    await refreshQuestions()
    const savedIndex = savedQuestionId
      ? questions.value.findIndex((q) => q.id === savedQuestionId)
      : positionBefore
    const position = savedIndex >= 0 ? savedIndex : positionBefore
    const savedMessage = addNext ? `第 ${position + 1} 题已保存，已进入下一题` : `第 ${position + 1} 题已保存`
    saveNotice.value = savedMessage
    app.showToast(savedMessage, 'success')
    if (savedQuestionId) void loadRuleState(savedQuestionId)
    if (!stayOnCurrent) {
      aiDraftDirty.value = false
      resetToNextQuestion()
    } else {
      aiDraftDirty.value = false
      const saved = savedQuestionId ? questions.value.find((q) => q.id === savedQuestionId) : null
      if (wasNew && saved) {
        applyQuestion(saved)
      } else if (wasNew && savedQuestionId) {
        editingId.value = savedQuestionId
        activeId.value = savedQuestionId
        markFormClean()
      } else {
        markFormClean()
      }
    }
    return true
  } catch (e) {
    const message = e.response?.data?.detail?.message || e.message || '保存失败'
    setError('question', message)
    app.showToast(message, 'error')
    return false
  } finally {
    saving.value = false
  }
}

// ── 分项保存（截止 / 范围 / 环境）────────────────────────────────────────
const scheduleSaving = ref(false)
function scheduleNeedsConfirmation(nextDue) {
  if (!assignment.value || assignment.value.status !== 'published') return false
  const currentDue = assignment.value.due_at
  if (nextDue === null) return currentDue != null
  const nextTime = parseApiDateTime(nextDue).getTime()
  const currentTime = currentDue ? parseApiDateTime(currentDue).getTime() : null
  return nextTime <= Date.now() || (currentTime != null && !Number.isNaN(currentTime) && nextTime < currentTime)
}
function scheduleConfirmMessageFor(nextDue) {
  if (nextDue === null) return '清空截止时间后，学生将可以长期运行和提交这份作业。确定继续吗？'
  if (parseApiDateTime(nextDue).getTime() <= Date.now()) return '新的截止时间已经过去，保存后学生将立即无法运行或提交。确定继续吗？'
  return '新的截止时间早于当前设置，可能缩短学生作答时间。确定继续吗？'
}
async function saveDueNow(nextDue) {
  if (!assignment.value || scheduleSaving.value) return false
  if (fieldErrors.value.due) { focusEditorField('due'); return false }
  scheduleSaving.value = true
  lastSaveError.value = ''
  try {
    const res = await assignmentsAPI.update(route.params.id, { due_at: nextDue })
    const updated = res?.data && typeof res.data === 'object' ? res.data : { ...assignment.value, due_at: nextDue }
    assignment.value = { ...assignment.value, ...updated }
    if (isoKey(dueDraft.value) === isoKey(nextDue)) dueDraft.value = isoKey(assignment.value.due_at)
    clearError('due')
    app.showToast('截止时间已更新', 'success')
    return true
  } catch (e) {
    const message = e.response?.data?.detail?.message || '截止时间更新失败'
    setError('due', message)
    app.showToast(message, 'error')
    focusEditorField('due')
    return false
  } finally {
    scheduleSaving.value = false
  }
}
/**
 * 保存截止时间。mode:
 *  - ask：缩短/清空/过去时间时弹出统一影响确认（单层）
 *  - allow：调用方（C05 发布前保存弹窗）已说明影响，不再叠第二层确认
 *  - throw：离开守卫的自动保存不可嵌套弹窗，抛出可读错误由父级展示
 */
async function requestSaveDue({ mode = 'ask' } = {}) {
  if (!assignment.value) return false
  if (!dueDirty.value) return true
  if (fieldErrors.value.due) { focusEditorField('due'); return false }
  const nextDue = isoKey(dueDraft.value)
  if (scheduleNeedsConfirmation(nextDue)) {
    if (mode === 'throw') throw new Error('截止时间已缩短至当前时间或更早，需要先返回页面确认保存后再离开。')
    if (mode === 'ask') {
      const ok = await askConfirm({
        key: 'schedule', title: '确认调整截止时间', message: scheduleConfirmMessageFor(nextDue),
        confirmText: '确认保存', cancelText: '取消', danger: true,
      })
      if (!ok) return false
    }
  }
  const saved = await saveDueNow(nextDue)
  if (saved) void runPreflight()
  return saved
}
async function saveAudienceOnly() {
  if (audienceSaving.value) return false
  if (csv.blocked) {
    setError('audience', '名单导入尚未完成或刷新失败，请先重试刷新名单后再保存')
    app.showToast(fieldErrors.value.audience, 'error')
    focusEditorField('audience')
    return false
  }
  audienceSaving.value = true
  lastSaveError.value = ''
  try {
    const payload = {
      audience_mode: audienceMode.value,
      audience_class_ids: [...audienceClassIds.value],
      whitelist_student_ids: [...audienceWhitelistIds.value],
      excluded_student_ids: [...audienceExcludedIds.value],
    }
    const res = await assignmentsAPI.update(route.params.id, payload)
    const updated = res?.data && typeof res.data === 'object' ? res.data : { ...assignment.value, ...payload }
    assignment.value = { ...assignment.value, ...updated }
    clearError('audience')
    app.showToast('发布范围已保存', 'success')
    return true
  } catch (e) {
    const message = e.response?.data?.detail?.message || '发布范围保存失败'
    setError('audience', message)
    app.showToast(message, 'error')
    focusEditorField('audience')
    return false
  } finally {
    audienceSaving.value = false
  }
}
function toggleAssignmentImport(name) {
  const idx = assignmentAllowedImports.value.indexOf(name)
  if (idx >= 0) assignmentAllowedImports.value.splice(idx, 1)
  else assignmentAllowedImports.value.push(name)
  envTouched.value = true
}
async function saveEnvOnly() {
  if (envSaving.value) return false
  if (!assignmentEnvId.value) {
    setError('env', '请选择运行环境')
    app.showToast('请选择运行环境', 'error')
    focusEditorField('env')
    return false
  }
  envSaving.value = true
  lastSaveError.value = ''
  try {
    const payload = {
      environment_version_id: assignmentEnvId.value,
      import_policy_mode: assignmentPolicy.value,
      allowed_imports: assignmentPolicy.value === 'restricted' ? [...assignmentAllowedImports.value] : [],
    }
    const res = await assignmentsAPI.update(route.params.id, payload)
    const updated = res?.data && typeof res.data === 'object' ? res.data : { ...assignment.value, ...payload }
    assignment.value = { ...assignment.value, ...updated }
    savedEnvSnapshot.value = { environmentVersionId: assignmentEnvId.value, importPolicyMode: assignmentPolicy.value, allowedImports: [...assignmentAllowedImports.value] }
    envTouched.value = false
    clearError('env')
    app.showToast('作业环境设置已保存', 'success')
    return true
  } catch (e) {
    const message = e.response?.data?.detail?.message || '保存失败（已发布作业的环境设置不可修改）'
    setError('env', message)
    app.showToast(message, 'error')
    focusEditorField('env')
    return false
  } finally {
    envSaving.value = false
  }
}
async function saveEnvButton() {
  const ok = await saveEnvOnly()
  if (ok) void runPreflight()
}
async function saveAudienceButton() {
  const ok = await saveAudienceOnly()
  if (ok) void runPreflight()
}
function onManualSave() {
  if (!isDirty.value) { app.showToast('当前没有需要保存的修改', 'info'); return }
  void saveAllDirty({})
}

// ── 一键保存全部未存变更 ────────────────────────────────────────────────
async function saveAllDirty({ fromPublish = false, fromLeave = false, dueConfirmed = false } = {}) {
  if (!assignment.value) return false
  if (saving.value || audienceSaving.value || envSaving.value || scheduleSaving.value) return false
  if (publishing.value && !fromPublish) return false
  lastSaveError.value = ''
  saveNotice.value = ''
  // 1) 截止时间（C05 弹窗已确认时 dueConfirmed=true；离开守卫不可嵌套弹窗）
  if (dueDirty.value) {
    const ok = await requestSaveDue({ mode: fromLeave ? 'throw' : (dueConfirmed ? 'allow' : 'ask') })
    if (!ok) return false
  }
  // 2) 发布范围
  if (audienceDirty.value) {
    const ok = await saveAudienceOnly()
    if (!ok) return false
  }
  // 3) 运行环境与导入规则
  if (envDirty.value) {
    const ok = await saveEnvOnly()
    if (!ok) return false
  }
  // 4) 当前题目（及 AI 草稿）
  if (questionDirty.value) {
    const ok = await submitQuestion({ fromPublish, keepActive: true })
    if (!ok) return false
  }
  lastSaveError.value = ''
  if (questionDirty.value || dueDirty.value || audienceDirty.value || envDirty.value) return false
  return true
}

// ── 发布流程：保存 → 预检 → C07 确认 ────────────────────────────────────
const saveBeforePublishOpen = ref(false)
const confirmPublishOpen = ref(false)
const publishDialogError = ref('')
const dueShorteningInPublish = computed(() => Boolean(assignment.value?.status === 'published') && dueDirty.value
  && scheduleNeedsConfirmation(isoKey(dueDraft.value)))
function openPublishFlow() {
  if (!assignmentDraft.value || publishing.value || publishFlowBusy.value || saving.value || preflightLoading.value) return
  if (csv.blocked) { app.showToast('名单导入尚未完成或失败，请先刷新名单后再发布', 'error'); return }
  publishDialogError.value = ''
  publishNotice.value = ''
  // 计分归属随发布确认提交，不需要在 C05 先落库；只有可独立保存的未存变更才要求先保存。
  if (dirtyItems.value.some((item) => item.key !== 'binding')) {
    saveBeforePublishOpen.value = true
    return
  }
  void beginPreflightForPublish()
}
async function beginPreflightForPublish() {
  if (publishFlowBusy.value || publishing.value) return
  publishFlowBusy.value = true
  try {
    const result = await runPreflight()
    if (!result) {
      const message = preflightError.value || '发布预检暂不可用，请稍后重试'
      publishNotice.value = `无法发布：${message}`
      app.showToast(message, 'error')
      return
    }
    if (!result.ready) {
      const first = result.blockers[0]
      publishNotice.value = first
        ? `发布前检查未通过：${first.title} · ${first.message}`
        : '发布前检查未通过，请先处理阻塞项后再发布。'
      app.showToast('发布前检查未通过，请先处理阻塞项', 'error')
      if (first) await jumpToTarget(first.target, first.questionId)
      return
    }
    if (dirtyItems.value.some((item) => item.key !== 'binding')) {
      publishNotice.value = '检测到尚未保存的修改，请先保存变更并重新预检。'
      return
    }
    publishDialogError.value = ''
    confirmPublishOpen.value = true
  } finally {
    publishFlowBusy.value = false
  }
}
async function confirmSaveBeforePublish() {
  if (publishFlowBusy.value || publishing.value) return
  publishFlowBusy.value = true
  publishDialogError.value = ''
  try {
    const saved = await saveAllDirty({ fromPublish: true, dueConfirmed: true })
    if (!saved) {
      saveBeforePublishOpen.value = false
      publishNotice.value = `保存未完成，本次没有发布。${lastSaveError.value ? `请处理：${lastSaveError.value}` : '请修正标出的字段后重试。'}`
      return
    }
    saveBeforePublishOpen.value = false
    publishDialogError.value = ''
  } finally {
    publishFlowBusy.value = false
  }
  await beginPreflightForPublish()
}
function closeConfirmPublish() {
  if (publishing.value) return
  confirmPublishOpen.value = false
  publishDialogError.value = ''
}
function buildPublishPayload() {
  const payload = {
    gradebook_binding: {
      enabled: gradebookBinding.value.enabled !== false,
      category_key: gradebookBinding.value.enabled === false ? null : (gradebookBinding.value.category_key || null),
    },
  }
  const pf = preflight.value
  if (pf?.source === 'server') {
    if (pf.draftRevision != null) payload.expected_revision = pf.draftRevision
    if (pf.digest) payload.expected_digest = pf.digest
    if (pf.token) payload.preflight_token = pf.token
  }
  return payload
}
async function refreshAfterPublishConflict() {
  try {
    await fetch({ resyncActive: true })
    void fetchOfferingOptions()
  } catch { /* fetch 内部已经提示 */ }
  await runPreflight()
}
async function confirmPublishNow() {
  if (publishing.value || !assignmentDraft.value || saveBeforePublishOpen.value) return
  if (dirtyItems.value.some((item) => item.key !== 'binding')) {
    publishDialogError.value = '仍有未保存的修改，请先返回检查并保存后再发布。'
    return
  }
  if (csv.blocked) {
    publishDialogError.value = '名单导入尚未完成或失败，请先刷新名单后再发布。'
    return
  }
  publishing.value = true
  publishDialogError.value = ''
  try {
    await assignmentWorkflowApi.confirmPublish(route.params.id, buildPublishPayload())
    app.showToast('作业已发布', 'success')
    confirmPublishOpen.value = false
    saveBeforePublishOpen.value = false
    publishNotice.value = ''
    await fetch({ resyncActive: true })
  } catch (e) {
    const status = e?.response?.status
    const detail = e?.response?.data?.detail
    const message = detail?.message || (typeof detail === 'string' ? detail : '') || e?.message || '发布失败，请稍后重试'
    const code = detail?.code
    if (status === 409 && code === 'GRADEBOOK_BINDING_CONFIRM') {
      // 成绩册二次确认被取消/失败：事务已回滚，保留确认弹窗与错误信息，不自动重试
      publishDialogError.value = `发布未完成：${message}`
      app.showToast(message, 'error')
    } else if (status === 409 || status === 422) {
      confirmPublishOpen.value = false
      if (status === 409 && code === 'ASSIGNMENT_PUBLISH_STALE') {
        publishNotice.value = `作业或规则已被其他页面修改，已重新预检，请核对后重新发布。${message ? `（${message}）` : ''}`
      } else {
        publishNotice.value = `发布被服务端阻止：${message}。已重新预检，请处理阻塞项后再发布。`
      }
      app.showToast(message, 'error')
      await refreshAfterPublishConflict()
    } else {
      publishDialogError.value = `发布失败：${message}`
      app.showToast(message, 'error')
    }
  } finally {
    publishing.value = false
  }
}
const publishAssignment = openPublishFlow

// ── 跳转到检查项对应的题目 / 面板 ───────────────────────────────────────
async function jumpToTarget(target, questionId = null) {
  if (!assignment.value) return
  if (questionId != null) {
    const q = questions.value.find((item) => String(item.id) === String(questionId))
    if (q && activeId.value !== q.id) {
      const switched = await requestQuestionSwitch(() => {
        applyQuestion(q)
        return true
      })
      if (!switched) return
    }
  }
  const panel = target === 'public' || target === 'question' ? 'question'
    : target === 'rules' ? 'rules'
      : target === 'env' ? 'env'
        : (target === 'schedule' || target === 'audience') ? 'schedule'
          : target === 'due' ? mainPanel.value
            : 'settings'
  if (validPanels.has(panel)) mainPanel.value = panel
  await nextTick()
  if (target === 'due') document.getElementById('assignment-due-at')?.focus?.()
  else if (target === 'public') {
    document.getElementById('qe-testcases-section')?.scrollIntoView?.({ block: 'start', behavior: 'smooth' })
    document.getElementById('qe-testcases-section')?.focus?.()
  } else if (target === 'question' && questionId != null) document.getElementById('qe-title-input')?.focus?.()
  else if (target === 'rules') {
    document.getElementById('qe-rules-panel')?.scrollIntoView?.({ block: 'start' })
    document.getElementById('qe-rules-panel')?.focus?.()
  } else if (target === 'env') document.getElementById('qe-env-panel')?.scrollIntoView?.({ block: 'start' })
  else if (target === 'schedule' || target === 'audience') document.getElementById('qe-audience-section')?.scrollIntoView?.({ block: 'start' })
}
function handleCheckJump(item) {
  if (['NO_QUESTIONS', 'EMPTY_QUESTIONS', 'ASSIGNMENT_NO_QUESTIONS', 'ASSIGNMENT_HAS_NO_QUESTIONS'].includes(item.code)
    || item.key === 'no-questions' || item.key === 'no_questions') {
    mainPanel.value = 'question'
    void startNew()
    return
  }
  void jumpToTarget(item.target || 'settings', item.questionId)
}

// ── 题目操作（删除 / 运行测试 / 预览）──────────────────────────────────
async function askDeleteQuestion(q) {
  if (!assignmentDraft.value || questionBusy.value) return
  const ok = await askConfirm({
    key: 'delete-question', title: '删除题目',
    message: `确定删除题目「${q.title || '未命名题目'}」？该题相关的学生提交与评分记录将一并删除，此操作不可恢复。`,
    confirmText: '确认删除', cancelText: '取消', danger: true,
  })
  if (!ok) return
  await confirmDeleteQuestion(q)
}
const deleting = ref(false)
async function confirmDeleteQuestion(q) {
  if (deleting.value || !q) return
  deleting.value = true
  try {
    await assignmentsAPI.deleteQuestion(route.params.id, q.id)
    if (activeId.value === q.id) {
      activeId.value = null
      editingId.value = null
      resetQuestionForm()
      runResult.value = null
    }
    app.showToast('题目已删除', 'success')
    await refreshQuestions()
    if (activeId.value === null) {
      if (questions.value.length) applyQuestion(questions.value[0])
      else resetToNextQuestion()
    }
  } catch (e) {
    app.showToast(e.response?.data?.detail?.message || '删除失败', 'error')
  } finally {
    deleting.value = false
  }
}
async function runSample() {
  if (questionBusy.value || runResult.value?.status === 'running') return
  if (envDirty.value) {
    runResult.value = { status: 'error', message: '请先保存运行环境与导入规则，再运行公开样例。' }
    return
  }
  if (!publicCasesArr.value.length) {
    runResult.value = { status: 'no_public_cases', error_message: '请先添加至少一条公开样例后再运行测试。' }
    return
  }
  if (!String(form.value.starter_code || '').trim()) {
    runResult.value = { status: 'empty_code', error_message: '代码模板为空，请先填写可运行代码后再试跑公开样例。' }
    return
  }
  let qid = Number(editingId.value)
  // 若当前题目未保存（例如刚在行内暂存了公开样例或修改了代码），先保存整题再运行，避免服务端读取到旧样例报“暂无公开样例”
  if (!qid || questionDirty.value) {
    if (!assignmentDraft.value && !qid) {
      app.showToast('请先保存题目后再运行测试', 'error')
      return
    }
    if (assignmentDraft.value) {
      const saved = await submitQuestion({ keepActive: true })
      if (!saved) {
        runResult.value = { status: 'error', message: '请先完善并保存当前题目，再运行公开样例。' }
        return
      }
      qid = Number(editingId.value)
    }
  }
  if (!qid) { app.showToast('请先保存题目后再运行测试', 'error'); return }
  const request = ++sampleRequest
  if (sampleCacheKey.value) {
    try { sessionStorage.removeItem(sampleCacheKey.value) } catch { /* 存储不可用 */ }
  }
  runResult.value = { status: 'running' }
  try {
    const res = await judgeAPI.sampleRun(qid, { question_id: qid, code: form.value.starter_code })
    if (request !== sampleRequest) return
    runResult.value = res.data || {}
    void storeSampleResult(request, runResult.value)
  } catch (e) {
    if (request !== sampleRequest) return
    runResult.value = {
      status: 'error',
      message: e.response?.data?.detail?.message || e.response?.data?.message || e.message || '运行失败',
    }
  }
}
function applyRecommendedMemory() {
  if (!effectiveEnv.value) return
  form.value.memory_limit_mb = effectiveEnv.value.minimum_memory_mb
}

// ── AI 保存回调 / 状态 ───────────────────────────────────────────────────
async function onAiSetupEnabled() {
  await refreshQuestions()
  if (editingId.value) {
    const fresh = questions.value.find((q) => q.id === editingId.value)
    if (fresh && !questionDirty.value) applyQuestion(fresh)
  }
  app.showToast('AI 判题已启用，题目已切换为正式评分', 'success')
}
async function onQuestionAiSaved() {
  await refreshQuestions()
  resetToNextQuestion()
  app.showToast('AI 配置已保存，已进入下一题', 'success')
}
async function fetchAiStatus() {
  try {
    const res = await aiGradingAPI.getStatus()
    aiEnabled.value = res.data.enabled === true
    aiReady.value = res.data.ready === true
  } catch { /* 忽略——AI 调用由服务端兜底门禁 */ }
}

// ── 生命周期与返回 ───────────────────────────────────────────────────────
function cancel() {
  router.push(returnNavigation.value.destination)
}
function formatSavedAtShort(d) {
  const hh = String(d.getHours()).padStart(2, '0')
  const mm = String(d.getMinutes()).padStart(2, '0')
  return `今天 ${hh}:${mm}`
}
const savedAtText = computed(() => lastSavedAt.value ? `${formatSavedAtShort(lastSavedAt.value)} 已保存` : '')

onMounted(async () => {
  window.addEventListener('beforeunload', handleBeforeUnload)
  fetchEnv()
  fetchAiStatus()
  fetchOfferingOptions()
  await fetch()
  if (firstQuery(route.query.action) === 'publish' && assignmentDraft.value) openPublishFlow()
  else void runPreflight()
})

onBeforeUnmount(() => {
  ++sampleRequest
  window.removeEventListener('beforeunload', handleBeforeUnload)
  stopLeaveWatch?.()
  unregisterDraft?.()
  preflightTicket += 1
  if (savedAtTimer.value) clearTimeout(savedAtTimer.value)
})

defineExpose({
  fetch, submitQuestion, saveAllDirty, runPreflight, openPublishFlow, confirmPublishNow,
  publishAssignment, requestSaveDue, saveDueNow, loadRuleState, jumpToTarget,
  form, activeId, editingId, mainPanel, ruleStateByQuestion, preflight, dirtyItems, isDirty,
})
</script>

<template>
  <AppLayout content-mode="workspace" hide-sidebar>
    <div class="qe-page ta-page">
      <section v-if="loadError" class="ta-panel qe-load-error" role="alert">
        <div>
          <h2 class="qe-load-title">加载失败</h2>
          <p class="ta-help">未能读取作业或题目，请检查网络后重试。</p>
        </div>
        <button type="button" class="ta-btn ta-btn-primary" @click="fetch()">重新加载</button>
      </section>

      <section v-else-if="loading && !assignment" class="ta-panel qe-loading" role="status" aria-label="正在加载作业">
        <strong>正在加载作业信息…</strong>
        <p class="ta-help">正在读取题目列表、草稿状态与发布检查项。</p>
      </section>

      <div v-else class="qe-workspace">
        <!-- 左侧：作业编辑目录（题目列表 + 作业级设置入口） -->
        <aside class="qe-editor-nav" aria-label="作业编辑目录">
          <div class="qe-nav-head">作业编辑</div>
          <p class="qe-nav-label">题目列表</p>
          <ul class="qe-nav-list">
            <li v-for="(q, index) in questions" :key="q.id">
              <button
                type="button"
                class="qe-nav-question"
                :class="{ 'is-active': activeId === q.id && mainPanel === 'question' }"
                :aria-current="activeId === q.id ? 'true' : undefined"
                :data-question-id="q.id"
                @click="userOpenEdit(q)"
              >
                <span class="qe-nav-no">{{ String(index + 1).padStart(2, '0') }}</span>
                <span class="qe-nav-text">
                  <strong>{{ q.title }}</strong>
                  <small>{{ ruleStateByQuestion[q.id]?.hasActive ? '正式规则已启用' : ruleStateByQuestion[q.id]?.error ? '规则状态待刷新' : ['draft', 'confirmed'].includes((ruleStateByQuestion[q.id]?.versions || []).find((v) => v.status !== 'retired' && v.status !== 'active')?.status) || (ruleStateByQuestion[q.id]?.versions || []).some((v) => v.status === 'draft' || v.status === 'confirmed') ? '正式规则待启用' : (q.public_cases || []).length ? '公开样例已添加' : '待配置样例' }}</small>
                </span>
              </button>
            </li>
            <li v-if="activeId === 'new' && assignmentDraft">
              <div class="qe-nav-question is-active qe-nav-new-draft" aria-current="true">
                <span class="qe-nav-no">{{ String(questions.length + 1).padStart(2, '0') }}</span>
                <span class="qe-nav-text"><strong>新题目草稿</strong><small>{{ dirtyCount ? '有未保存修改' : '尚未保存' }}</small></span>
              </div>
            </li>
          </ul>
          <p v-if="!loading && !questions.length && activeId !== 'new'" class="ta-help qe-nav-empty">暂无题目，点击下方添加第一道题。</p>
          <button type="button" class="ta-link qe-nav-add" :disabled="!assignmentDraft || questionBusy" data-testid="add-question" @click="startNew">
            <AppIcon name="plus" :size="16" /> 添加题目
          </button>
          <hr class="qe-nav-rule" />
          <nav class="qe-nav-sections" aria-label="作业级设置">
            <button type="button" :class="{ 'is-active': mainPanel === 'settings' }" @click="mainPanel = 'settings'">作业设置</button>
            <button type="button" :class="{ 'is-active': mainPanel === 'schedule' }" @click="mainPanel = 'schedule'">发布时间与范围</button>
            <button type="button" :class="{ 'is-active': mainPanel === 'env' }" @click="mainPanel = 'env'">运行环境</button>
            <button type="button" :class="{ 'is-active': mainPanel === 'rules' }" @click="mainPanel = 'rules'">计分与发布</button>
          </nav>
          <p class="qe-nav-back">
            <button type="button" class="ta-link" @click="cancel">{{ returnNavigation.label }}</button>
          </p>
        </aside>

        <!-- 中间：当前面板 -->
        <main class="qe-main-col">
          <header class="qe-head">
            <div class="qe-head-copy">
              <h1 class="qe-assignment-title">{{ assignment?.title || '作业编辑' }}</h1>
              <p class="qe-assignment-sub">
                <span>{{ assignmentScopeLabel }}</span>
                <span class="qe-sub-sep">/</span>
                <span class="qe-status-text" :class="{ 'is-draft': assignmentDraft }">{{ assignmentStatusText }}</span>
              </p>
            </div>
            <div class="qe-head-actions">
              <span v-if="lastSavedAt" class="qe-saved" role="status" aria-live="polite" data-testid="save-status">
                <AppIcon name="check" :size="14" /> {{ saveNotice ? `${saveNotice} · ${savedAtText}` : savedAtText }}
              </span>
              <button type="button" class="ta-btn" :disabled="!assignment" @click="previewOpen = true">
                <AppIcon name="eye" :size="16" /> 学生预览
              </button>
              <button
                v-if="assignment && questions.length"
                type="button"
                class="ta-btn qe-edit-entry"
                data-testid="edit-current-question"
                title="编辑当前题目"
                @click="enterQuestionEditor"
              >编辑</button>
              <button type="button" class="ta-btn ta-btn-primary" data-testid="save-all" :disabled="(!assignmentDraft && !dueDirty) || questionBusy || !isDirty" @click="onManualSave">
                {{ saving || audienceSaving || envSaving || scheduleSaving ? '保存中…' : '保存修改' }}
              </button>
            </div>
          </header>

          <p v-if="publishNotice" class="ta-alert is-warning qe-notice" role="status" data-testid="publish-notice">{{ publishNotice }}</p>
          <p v-if="assignmentDraft" class="ta-alert is-warning qe-draft-banner" data-testid="draft-banner">
            当前为草稿：学生暂不可见。只有完成右侧「发布前检查」并通过发布确认后，学生才能看到题目。
          </p>

          <!-- ── 面板：题目编辑（C03） ─────────────────────────────────── -->
          <template v-if="mainPanel === 'question'">
            <div v-if="activeId === null" class="ta-empty qe-empty">
              <strong>请选择或添加题目</strong>
              <p>从左侧题目列表选择一道题，或点击「添加题目」开始编写。</p>
              <button type="button" class="ta-btn ta-btn-sm ta-btn-primary" :disabled="!assignmentDraft || questionBusy" @click="startNew">添加题目</button>
            </div>
            <div v-else class="qe-body" :inert="questionBusy || undefined">
              <div class="qe-question-head-row">
                <h2 class="qe-question-title">第 {{ currentQuestionNumber }} 题 · {{ form.title || '未命名题目' }}</h2>
                <div class="qe-question-head-tools">
                  <button v-if="editingId" type="button" class="ta-link qe-jump-ai" data-testid="jump-ai-config" @click="scrollToAiConfig">AI 配置</button>
                  <span class="qe-question-state">{{ !assignmentDraft ? '已发布（只读）' : questionDirty ? '有未保存的修改' : (editingId ? '已保存' : '新题目') }}</span>
                </div>
              </div>

              <p v-if="pendingConfigId && !saving" role="alert" class="ta-alert is-warning qe-warn-card">
                题目记录 {{ pendingConfigId }} 已创建，AI 配置尚未保存。草稿已保留，再次保存会更新这道题，不会重复创建。
              </p>

              <div class="qe-legend" aria-label="内容可见范围说明">
                <span class="ta-badge is-green">学生代码模板 · 学生可见</span>
                <span class="ta-badge is-info">教师参考解 · 仅教师可见</span>
                <span class="ta-badge is-green">公开样例 · 学生可见</span>
                <span class="ta-badge is-warn">私有测试 · 仅教师与判题可见</span>
              </div>

              <!-- ① 基础信息 -->
              <section class="qe-section">
                <div class="qe-grid-2">
                  <div class="ta-field">
                    <label for="qe-title-input">题目标题 <span class="qe-req">*</span></label>
                    <input id="qe-title-input" v-model="form.title" class="ta-input" :disabled="!assignmentDraft" placeholder="如: 两数之和" :aria-invalid="Boolean(fieldErrors.title) || undefined" @input="clearError('title')" />
                    <p v-if="fieldErrors.title" class="ta-error" role="alert">{{ fieldErrors.title }}</p>
                  </div>
                  <div class="ta-field">
                    <label for="qe-signature-input">
                      函数签名
                      <span class="qe-fn-state" :class="{ 'qe-fn-state--err': fnParseState.includes('未识别') }">{{ fnParseState }}</span>
                    </label>
                    <input id="qe-signature-input" v-model="form.signature" class="ta-input" :disabled="!assignmentDraft" placeholder="def add(a: int, b: int) -> int（自动识别函数名）" :aria-invalid="Boolean(fieldErrors.function_name) || undefined" @input="clearError('function_name')" />
                    <p v-if="fieldErrors.function_name" class="ta-error" role="alert">{{ fieldErrors.function_name }}</p>
                  </div>
                </div>
                <div class="ta-field qe-md-group">
                  <label>题目内容（Markdown）</label>
                  <QeMarkdownEditor v-if="assignmentDraft" v-model="form.description" :height="200" />
                  <textarea
                    v-else
                    id="qe-description-readonly"
                    class="ta-textarea"
                    :value="form.description"
                    rows="8"
                    readonly
                    disabled
                    aria-label="题目内容（只读）"
                  ></textarea>
                </div>
              </section>

              <!-- ② 学生代码模板 -->
              <section class="qe-section">
                <div class="qe-card-head">
                  <h2 class="qe-section-title">学生代码模板 <span class="ta-badge is-green">学生可见</span></h2>
                  <div class="qe-card-actions">
                    <span class="qe-lang-badge">Python</span>
                    <button type="button" class="ta-btn ta-btn-sm" @click="fullscreenCode = !fullscreenCode">
                      <AppIcon name="move" :size="14" /> {{ fullscreenCode ? '退出全屏' : '全屏' }}
                    </button>
                  </div>
                </div>
                <QeCodeEditor
                  :model-value="form.starter_code"
                  :fullscreen="fullscreenCode"
                  :height="380"
                  :readonly="!assignmentDraft"
                  placeholder="def add(a, b):&#10;    # TODO&#10;    pass"
                  @update:model-value="(val) => { if (assignmentDraft) form.starter_code = val }"
                />
                <p class="ta-help"><AppIcon name="drag" :size="14" /> 拖动右下角手柄调整编辑器高度；编辑器内部滚动，长代码不撑高页面。</p>
              </section>

              <!-- ③ 测试用例：公开样例 + 私有测试 -->
              <section id="qe-testcases-section" class="qe-section" tabindex="-1">
                <div class="qe-card-head">
                  <h2 class="qe-section-title">测试用例
                    <span class="ta-badge is-green">公开样例 · 学生可见</span>
                    <span class="ta-badge is-warn">私有测试 · 仅教师可见 🔒</span>
                  </h2>
                </div>
                <p v-if="privateTestsMissing" class="ta-help qe-private-note">
                  列表未回填私有测试。留空保存将保留原有私有测试；填写新内容后需在保存时确认替换。
                </p>
                <QeTestCases
                  :key="'cases-' + formKey"
                  :public-cases="publicCasesArr"
                  :hidden-tests="form.hidden_tests"
                  :function-name="form.function_name"
                  :question-id="editingId ? Number(editingId) : null"
                  :question-dirty="questionDirty"
                  :run-result="runResult"
                  :readonly="!assignmentDraft"
                  @update:public-cases="(val) => { if (assignmentDraft) publicCasesArr = val }"
                  @update:hidden-tests="(val) => { if (assignmentDraft) form.hidden_tests = val }"
                  @run-sample="runSample"
                  @parse-failed="app.showToast('当前 pytest 代码无法解析为可视化用例，请使用 pytest 模式', 'error')"
                />
                <p v-if="fieldErrors.publicCases" class="ta-error" role="alert">{{ fieldErrors.publicCases }}</p>
              </section>

              <!-- ④ 运行参数 -->
              <section class="qe-section qe-run-card">
                <div class="qe-card-head">
                  <h2 class="qe-section-title">运行参数</h2>
                  <span class="ta-help">环境与导入规则统一继承作业设置，无需单题重复配置。</span>
                </div>
                <div class="qe-run-grid">
                  <div class="ta-field">
                    <label>超时 (ms)</label>
                    <input v-model.number="form.time_limit_ms" class="ta-input" type="number" min="100" :disabled="!assignmentDraft" />
                  </div>
                  <div class="ta-field">
                    <label>内存限制 (MB)</label>
                    <input v-model.number="form.memory_limit_mb" class="ta-input" type="number" min="64" :disabled="!assignmentDraft" />
                  </div>
                </div>
                <div v-if="memoryWarning" class="ta-alert is-warning qe-memory-warn" role="alert">
                  <p><AppIcon name="warning" :size="14" /> {{ memoryWarning }}</p>
                  <p class="ta-help">当前内存低于环境最低要求，建议自动调整。</p>
                  <button type="button" class="ta-btn ta-btn-sm" :disabled="!assignmentDraft" @click="applyRecommendedMemory">使用推荐值</button>
                </div>
                <p v-if="effectiveEnv" class="qe-info">
                  本题有效环境：{{ effectiveEnv.display_name }} v{{ effectiveEnv.version_number }} 最低内存 {{ effectiveEnv.minimum_memory_mb }} MB；导入规则：{{ assignmentPolicyLabel }}
                </p>
              </section>

              <!-- ⑤ 教师参考解与 AI 评分 -->
              <section id="ai-config-section" class="qe-section qe-ai-main">
                <div class="qe-card-head">
                  <h2 class="qe-section-title">教师参考解与 AI 评分 <span class="ta-badge is-info">仅教师可见</span></h2>
                  <p class="ta-help">参考解、评分标准与测试组仅教师与判题使用，不会出现在学生端或学生预览中。</p>
                </div>
                <p v-if="aiDisabledNotice || aiKeyMissingNotice" class="qe-ai-notice" role="status">{{ aiDisabledNotice || aiKeyMissingNotice }}</p>
                <div v-if="editingId" class="qe-ai-setup-bar">
                  <div class="qe-ai-setup-text">
                    <h3 class="qe-sub-title">一键 AI 判题</h3>
                    <p class="ta-help">填写参考解法与评分侧重，自动生成评分标准（可选同时生成测试组），可先试判再一次性保存并启用。</p>
                  </div>
                  <AISetupDialog
                    kind="assignment"
                    :question-id="Number(editingId)"
                    :default-reference-solution="editingSetupReferenceSolution"
                    :default-constraints-text="editingSetupConstraintsText"
                    :default-grading-mode="editingSetupGradingMode"
                    @enabled="onAiSetupEnabled"
                  />
                </div>
                <AIQuestionConfig
                  v-if="editingId"
                  :kind="'assignment'"
                  :question-id="Number(editingId)"
                  :expanded="true"
                  :closable="false"
                  @saved="onQuestionAiSaved"
                />
                <div v-else class="qe-ai-draft">
                  <div class="qe-card-head">
                    <div class="qe-side-sec-head">
                      <h3 class="qe-sub-title">AI 评分配置</h3>
                      <span class="qe-ai-qid">新建</span>
                    </div>
                    <p class="ta-help">配置评分模式与测试组，随「保存当前题」一起提交；Rubric 需在保存题目后生成。</p>
                  </div>
                  <div v-if="aiDraft.grading_mode !== 'legacy'" class="ta-alert is-warning qe-warn-card" role="alert">
                    <p>当前为 {{ aiDraft.grading_mode }} 模式，尚无可发布的 Rubric，请先保存题目后生成并锁定。</p>
                  </div>
                  <AiConfigForm
                    :key="'ai-draft-' + aiFormKey"
                    :model-value="aiDraft"
                    @update:model-value="onAiDraftChange"
                    @generate-test-groups="onDraftGenerateTestGroups"
                  />
                  <p v-if="aiDraftMsg" class="ta-help" role="status">{{ aiDraftMsg }}</p>
                  <p class="ta-help">保存题目后可生成 Rubric。</p>
                </div>
              </section>

              <p v-if="fieldErrors.question" class="ta-alert is-danger" role="alert">{{ fieldErrors.question }}</p>

              <div class="qe-question-foot">
                <div class="qe-question-foot-left">
                  <button type="button" class="ta-link qe-save-next" data-testid="save-and-add-next" :disabled="questionBusy || !assignmentDraft" @click="submitQuestion({ keepActive: false, addNext: true })">
                    保存并添加下一题
                  </button>
                  <button
                    v-if="editingId && assignmentDraft"
                    type="button"
                    class="ta-link qe-delete-btn"
                    data-testid="delete-question"
                    :disabled="questionBusy"
                    @click="askDeleteQuestion(activeQuestion)"
                  >删除本题</button>
                </div>
                <button type="button" class="ta-btn ta-btn-primary" data-testid="save-question" :disabled="questionBusy || !assignmentDraft" @click="submitQuestion({ keepActive: true })">
                  {{ saving ? '保存中…' : '保存当前题' }}
                </button>
              </div>
              <div class="qe-question-foot-secondary">
                <label class="ta-help qe-fn-hidden">函数名：<code>{{ form.function_name || '未识别' }}</code></label>
              </div>
            </div>
          </template>

          <!-- ── 面板：正式判题规则（C04） ─────────────────────────────── -->
          <section v-else-if="mainPanel === 'rules'" id="qe-rules-panel" class="qe-panel-section" tabindex="-1">
            <h2 class="qe-panel-title">正式判题规则</h2>
            <div class="qe-rules-layout">
              <div class="qe-rules-question-picker" role="tablist" aria-label="选择题目的正式判题规则">
                <button
                  v-for="(q, index) in questions"
                  :key="q.id"
                  type="button"
                  role="tab"
                  class="qe-rules-question-tab"
                  :class="{ 'is-active': activeId === q.id }"
                  :aria-selected="activeId === q.id"
                  @click="selectRulesQuestion(q)"
                >第 {{ index + 1 }} 题 · {{ q.title }}</button>
              </div>
              <template v-if="questions.length === 0">
                <div class="ta-empty">
                  <strong>还没有可核对的题目</strong>
                  <p>请先添加并保存题目，再回到这里完成「确认并冻结 → 启用」。</p>
                  <button type="button" class="ta-btn ta-btn-primary ta-btn-sm" @click="mainPanel = 'question'; startNew()">添加题目</button>
                </div>
              </template>
              <template v-else-if="activeId === null">
                <div class="ta-empty"><p>请选择一道题目查看并核对正式判题规则。</p></div>
              </template>
              <template v-else>
                <div class="qe-rules-head">
                  <div>
                    <h3 class="qe-rules-question-title">第 {{ currentQuestionNumber }} 题 · {{ (activeQuestion && activeQuestion.title) || form.title || '未命名题目' }}</h3>
                    <div class="qe-rules-flags">
                      <span class="ta-badge" :class="publicCasesArr.length ? 'is-green' : 'is-warn'">公开样例 {{ publicCasesArr.length ? `已添加 ${publicCasesArr.length} 条` : '待添加' }}</span>
                      <span class="ta-badge" :class="form.hidden_tests ? 'is-green' : 'is-warn'">私有测试 {{ form.hidden_tests ? '已添加' : '待添加' }}</span>
                      <span class="ta-badge" :class="ruleStateByQuestion[editingId]?.hasActive ? 'is-green' : 'is-warn'">正式规则 {{ ruleStateByQuestion[editingId]?.hasActive ? '已启用' : '待启用' }}</span>
                    </div>
                  </div>
                  <p class="qe-rules-mode">评分方式：<strong>{{ currentGradingMode === 'legacy' ? '自动判题 · 逐例隔离数据用例' : currentGradingMode === 'shadow' ? '影子判题 · 不改变学生分数' : 'AI 自动判题 + 教师复核' }}</strong></p>
                </div>
                <div class="ta-alert is-warning">
                  公开样例只供练习。正式提交需要启用经教师确认的判题规则；确认与冻结、启用是两个独立步骤，系统不会替教师自动接受规则。
                </div>
                <p v-if="questionDirty" class="ta-alert is-warning">
                  当前题有未保存的修改。请先在题目编辑面板保存后，再核对或重新预检正式规则。
                  <button type="button" class="ta-link" @click="mainPanel = 'question'">前往保存</button>
                </p>
                <GradingVersionPanel
                  v-if="editingId"
                  :key="`gv-assignment-${editingId}`"
                  :question-id="Number(editingId)"
                  kind="assignment"
                  @state="onRuleState"
                />
                <div v-else class="ta-empty">
                  <strong>新题目尚未保存</strong>
                  <p>请先保存题目，再回到这里完成「确认并冻结 → 启用」。</p>
                  <button type="button" class="ta-btn ta-btn-primary ta-btn-sm" @click="mainPanel = 'question'">去保存题目</button>
                </div>
              </template>
            </div>
          </section>

          <!-- ── 面板：发布时间与范围 ───────────────────────────────────── -->
          <section v-else-if="mainPanel === 'schedule'" id="qe-schedule-panel" class="qe-panel-section">
            <h2 class="qe-panel-title">发布时间与范围</h2>
            <section class="qe-section">
              <h3 class="qe-section-title">时间安排</h3>
              <dl class="qe-kv">
                <div><dt>发布状态</dt><dd>{{ !assignment ? '加载中…' : assignmentDraft ? '草稿（尚未发布）' : '已发布' }}</dd></div>
                <div><dt>首次发布时间</dt><dd>{{ assignment?.published_at ? formatTeachingDateTime(assignment.published_at) : '尚未发布' }}</dd></div>
                <div><dt>当前已保存截止</dt><dd>{{ formatTeachingDateTime(assignment?.due_at) || '长期开放' }}</dd></div>
              </dl>
              <p class="ta-help">截止时间在右侧「发布前检查」中修改；修改后请点击「保存时间变更」，或点击「保存修改」统一保存。未保存前不会生效。</p>
            </section>
            <section id="qe-audience-section" class="qe-section">
              <div class="qe-card-head">
                <h3 class="qe-section-title">发布范围</h3>
                <span v-if="!assignmentDraft" class="ta-badge">已有提交后受限</span>
              </div>
              <p class="ta-help">{{ assignment?.offering_id ? '从本授课班名单中选择发布范围。' : '设置共享模板的发布范围，分配班级后再确认在册学生。' }}</p>
              <TaskAudiencePicker
                task-kind="assignment"
                :task-id="route.params.id"
                :course-id="assignment?.course_id"
                :offering-id="assignment?.offering_id"
                :audience-mode="audienceMode"
                :class-ids="audienceClassIds"
                :whitelist-ids="audienceWhitelistIds"
                :excluded-ids="audienceExcludedIds"
                :disabled="!assignmentDraft || publishing || audienceSaving || loading || csv.blocked"
                :csv="csv"
                @update:audience-mode="audienceMode = $event"
                @update:class-ids="audienceClassIds = $event"
                @update:whitelist-ids="audienceWhitelistIds = $event"
                @update:excluded-ids="audienceExcludedIds = $event"
              />
              <p v-if="fieldErrors.audience" class="ta-error" role="alert">{{ fieldErrors.audience }}</p>
              <div v-if="audienceDirty" class="ta-alert is-warning qe-inline-dirty">
                发布范围已修改但尚未生效：
                <strong>{{ audienceSummary(assignment?.audience_mode, assignment?.audience_class_ids, assignment?.whitelist_student_ids, assignment?.excluded_student_ids) }}</strong>
                →
                <strong>{{ audienceSummary(audienceMode, audienceClassIds, audienceWhitelistIds, audienceExcludedIds) }}</strong>
              </div>
              <button v-if="assignmentDraft" type="button" class="ta-btn ta-btn-primary ta-btn-sm" data-testid="save-audience" :disabled="audienceSaving || csv.blocked || !audienceDirty" @click="saveAudienceButton">
                {{ audienceSaving ? '保存中…' : '保存发布范围' }}
              </button>
            </section>
          </section>

          <!-- ── 面板：运行环境 ─────────────────────────────────────────── -->
          <section v-else-if="mainPanel === 'env'" id="qe-env-panel" class="qe-panel-section">
            <h2 class="qe-panel-title">运行环境</h2>
            <section class="qe-section">
              <div class="qe-card-head">
                <h3 class="qe-section-title">作业默认环境</h3>
                <span v-if="!assignmentDraft" class="ta-badge">环境已锁定</span>
              </div>
              <p class="ta-help">所有题目默认在此环境运行；发布后绑定不可变。</p>
              <div class="ta-field">
                <EnvironmentProfilePicker
                  v-model="assignmentEnvId"
                  :disabled="!assignmentDraft"
                  show-memory
                  label="作业环境"
                  @update:model-value="envTouched = true"
                />
                <p v-if="assignmentDraft && assignmentEnvId && envById(assignmentEnvId)" class="ta-help">
                  环境最低内存 {{ envById(assignmentEnvId).minimum_memory_mb }} MB——题目内存不得低于该值。
                </p>
              </div>
              <div class="ta-field">
                <label for="qe-import-policy">作业导入规则</label>
                <select id="qe-import-policy" v-model="assignmentPolicy" class="ta-select import-policy-select" :disabled="!assignmentDraft" @change="envTouched = true">
                  <option value="unrestricted">不限制</option>
                  <option value="restricted">限定白名单</option>
                </select>
              </div>
              <div v-if="assignmentPolicy === 'restricted'" class="ta-field">
                <span class="ta-label">作业允许导入（白名单）</span>
                <div v-if="envImportCandidates(assignmentEnvId).length" class="import-candidates">
                  <label v-for="name in envImportCandidates(assignmentEnvId)" :key="name" class="import-chip">
                    <input type="checkbox" :disabled="!assignmentDraft" :checked="assignmentAllowedImports.includes(name)" @change="toggleAssignmentImport(name)" />
                    {{ name }}
                  </label>
                </div>
                <p v-else class="ta-help">当前环境未提供教学库，可留空白名单（仅允许 Python 标准库）。</p>
                <p v-if="assignmentMismatch" class="ta-help env-warn">{{ assignmentMismatch }}</p>
              </div>
              <p v-if="fieldErrors.env" class="ta-error" role="alert">{{ fieldErrors.env }}</p>
              <div v-if="envDirty" class="ta-alert is-warning qe-inline-dirty">
                运行环境或导入规则已修改但尚未生效：已保存「{{ envLabel(savedEnvSnapshot.environmentVersionId) }} · {{ assignmentPolicyLabelFor(savedEnvSnapshot) }}」→ 拟提交「{{ envLabel(assignmentEnvId) }} · {{ assignmentPolicyLabel }}」。
              </div>
              <button v-if="assignmentDraft" type="button" class="ta-btn ta-btn-primary ta-btn-sm" data-testid="save-env" :disabled="envSaving || !envDirty" @click="saveEnvButton">
                {{ envSaving ? '保存中…' : '保存作业环境设置' }}
              </button>
            </section>
            <section class="qe-section">
              <h3 class="qe-section-title">计分归属（课程总评）</h3>
              <GradebookBindingField
                kind="assignment"
                :source="assignment?.id"
                :published="!assignmentDraft"
                v-model="gradebookBinding"
                :offering-id="assignment?.offering_id"
                default-key="regular"
                :disabled="publishing || saveBeforePublishOpen"
              />
              <p v-if="assignmentDraft && bindingDirty" class="ta-alert is-warning qe-inline-dirty">
                计分归属已修改但尚未生效：原为「{{ bindingSummary(bindingBaseline) }}」→ 拟改为「{{ bindingSummary(gradebookBinding) }}」。该项随发布确认一并提交。
              </p>
              <p v-else-if="assignmentDraft" class="ta-help">草稿作业的计分归属随发布确认一并生效；发布后可在成绩簿中调整栏目与比例。</p>
            </section>
          </section>

          <!-- ── 面板：作业设置（总览） ─────────────────────────────────── -->
          <section v-else class="qe-panel-section" id="qe-settings-panel">
            <h2 class="qe-panel-title">作业设置</h2>
            <div class="qe-settings-grid">
              <article class="qe-setting-card">
                <h3>基本信息</h3>
                <dl class="qe-kv">
                  <div><dt>作业名称</dt><dd>{{ assignment?.title }}</dd></div>
                  <div><dt>所属课程</dt><dd>{{ courseLabel }}</dd></div>
                  <div><dt>任务归属</dt><dd>{{ offeringLabel }}</dd></div>
                  <div><dt>发布状态</dt><dd>{{ assignmentDraft ? '草稿' : '已发布' }}</dd></div>
                  <div><dt>首次发布</dt><dd>{{ assignment?.published_at ? formatTeachingDateTime(assignment.published_at) : '尚未发布' }}</dd></div>
                </dl>
                <p class="ta-help">作业名称、说明与所属范围在创建时确定；题目内容与判分规则在本页维护。</p>
              </article>
              <article class="qe-setting-card">
                <h3>发布与计分</h3>
                <dl class="qe-kv">
                  <div><dt>截止时间</dt><dd>{{ formatTeachingDateTime(assignment?.due_at) || '长期开放' }}</dd></div>
                  <div><dt>运行环境</dt><dd>{{ envLabel(assignment?.environment_version_id) }}</dd></div>
                  <div><dt>导入规则</dt><dd>{{ assignmentPolicyLabelFor({ importPolicyMode: assignment?.import_policy_mode, allowedImports: assignment?.allowed_imports }) }}</dd></div>
                  <div><dt>计分归属</dt><dd>{{ assignmentDraft ? bindingSummary(gradebookBinding) : '以成绩簿当前绑定为准' }}</dd></div>
                  <div><dt>正式判题规则</dt><dd>{{ railRuleText }}</dd></div>
                </dl>
                <div class="qe-setting-actions">
                  <button type="button" class="ta-btn ta-btn-sm" @click="mainPanel = 'schedule'">编辑发布范围</button>
                  <button type="button" class="ta-btn ta-btn-sm" @click="mainPanel = 'env'">编辑环境与计分</button>
                  <button type="button" class="ta-btn ta-btn-sm" @click="mainPanel = 'rules'">核对正式判题规则</button>
                </div>
              </article>
              <article class="qe-setting-card">
                <h3>学生端可见规则</h3>
                <dl class="qe-kv">
                  <div><dt>学生代码模板</dt><dd>学生可见，可在此基础上编写提交</dd></div>
                  <div><dt>公开样例</dt><dd>学生可见，仅用于练习与自测</dd></div>
                  <div><dt>私有测试</dt><dd>仅教师与判题系统可见，学生不可见</dd></div>
                  <div><dt>教师参考解</dt><dd>仅教师可见，不随学生端展示</dd></div>
                </dl>
                <p class="ta-help">只有作业发布后，且在发布范围内的在册学生才能看到题目与公开样例。</p>
              </article>
            </div>
          </section>
        </main>

        <!-- 右侧：发布前检查（C03/C04 固定栏） -->
        <aside class="qe-publish-rail" aria-label="发布前检查">
          <h2 class="qe-rail-title">发布前检查</h2>
          <dl class="qe-rail-list">
            <div v-for="row in railChecks" :key="row.key" class="qe-rail-row">
              <dt>
                <button type="button" class="ta-link qe-rail-label" @click="jumpToTarget(row.target)">{{ row.label }}</button>
              </dt>
              <dd :class="`is-${row.tone}`">{{ row.value }}</dd>
            </div>
          </dl>

          <hr class="qe-rail-rule" />

          <div class="ta-field qe-rail-due">
            <label for="assignment-due-at">截止时间</label>
            <TeacherDateTimeField
              id="assignment-due-at"
              :model-value="dueDraft"
              :invalid="Boolean(fieldErrors.due)"
              placeholder="例如 2026-12-18 18:00（留空为长期开放）"
              aria-label="截止时间"
              @update:model-value="(value) => { dueDraft = value; clearError('due') }"
              @error="(message) => { if (message) setError('due', message); else clearError('due') }"
            />
            <p v-if="fieldErrors.due" class="ta-error" role="alert">{{ fieldErrors.due }}</p>
            <div v-if="dueDirty" class="ta-alert is-warning qe-due-compare" data-testid="due-unsaved-hint" role="status">
              <p><strong>尚未生效：</strong>原时间为 {{ formatTeachingDateTime(assignment?.due_at) || '长期开放' }}，拟提交为 {{ formatTeachingDateTime(dueDraft) || '长期开放' }}，修改尚未保存。</p>
              <button type="button" class="ta-btn ta-btn-sm" data-testid="save-due" :disabled="scheduleSaving || questionBusy" @click="requestSaveDue()">
                {{ scheduleSaving ? '保存中…' : '保存时间变更' }}
              </button>
            </div>
          </div>

          <hr class="qe-rail-rule" />

          <div class="qe-rail-publish">
            <button
              type="button"
              class="ta-btn ta-btn-primary qe-publish-btn"
              data-testid="publish-button"
              :disabled="!assignmentDraft || publishing || preflightLoading || questionBusy"
              @click="openPublishFlow"
            >
              {{ publishButtonText }}
            </button>
            <p class="ta-help qe-publish-help">{{ publishButtonHelp }}</p>
            <p v-if="publishNotice && !publishNotice.includes('发布前检查未通过')" class="ta-error" role="status">{{ publishNotice }}</p>
          </div>

          <div v-if="assignmentDraft" class="qe-whole-checks" data-testid="whole-assignment-checks">
            <h3>全作业检查项</h3>
            <p v-if="preflightLoading" class="ta-help" role="status">正在执行发布前预检…</p>
            <p v-else-if="preflightError" class="ta-error" role="alert">
              预检暂不可用：{{ preflightError }}
              <button type="button" class="ta-link" @click="runPreflight()">重试</button>
            </p>
            <template v-else-if="preflight">
              <p v-if="!preflight.ready" class="qe-checks-summary is-block" role="alert">
                有 {{ wholeCheckBlockers.length }} 项阻塞，处理并通过预检后才能进入发布确认。
              </p>
              <p v-else class="qe-checks-summary is-pass" role="status">预检已通过，可点击上方按钮进入发布确认。</p>
              <ul class="qe-check-list">
                <li v-for="item in wholeChecks" :key="item.key" :class="`is-${item.status}`" :data-check-code="item.code || ''">
                  <div class="qe-check-copy">
                    <strong>{{ item.title }}</strong>
                    <span>{{ item.message }}</span>
                  </div>
                  <button
                    v-if="item.status === 'block' || item.actionLabel"
                    type="button"
                    class="ta-link qe-check-jump"
                    :disabled="item.pending"
                    @click="handleCheckJump(item)"
                  >{{ item.actionLabel || '去处理' }}</button>
                  <span v-else class="qe-check-flag">{{ item.status === 'pass' ? '通过' : '提示' }}</span>
                </li>
              </ul>
              <p v-if="preflight.source === 'local'" class="ta-help">服务端预检接口暂未就绪，当前显示本地完整性检查；点击发布时仍会由服务端重新校验，若被拒绝将留在本页并刷新检查结果。</p>
              <p v-if="preflight.source === 'server'" class="ta-help">检查结果来自服务端预检；确认发布时提交同一修订号，由服务端再次校验。</p>
            </template>
            <p v-else class="ta-help">尚未获得预检结果。</p>
          </div>
        </aside>
      </div>

      <!-- 常驻未保存变更条（C05） -->
      <div v-if="!loadError && assignment && dirtyCount" class="qe-dirty-bar" role="status" aria-live="polite" data-testid="dirty-bar">
        <div class="qe-dirty-bar-head">
          <strong>以下 {{ dirtyCount }} 项变更尚未保存 / 尚未生效</strong>
          <button type="button" class="ta-btn ta-btn-sm" data-testid="dirty-save-all" :disabled="questionBusy" @click="onManualSave">保存全部变更</button>
        </div>
        <ul class="qe-dirty-list">
          <li v-for="item in dirtyItems" :key="item.key">
            <button type="button" class="qe-dirty-item" @click="jumpToTarget(item.target)">
              <span class="qe-dirty-label">{{ item.label }}</span>
              <span class="qe-dirty-detail">{{ item.detail }}</span>
            </button>
          </li>
        </ul>
      </div>

      <!-- C05：发布前先保存未生效的修改 -->
      <TeacherDialog
        :model-value="saveBeforePublishOpen"
        :title="dirtyItems.length === 1 && dirtyItems[0].key === 'due' ? '先保存修改的截止时间' : '先保存未生效的修改'"
        size="form"
        :busy="publishFlowBusy || saving || scheduleSaving || audienceSaving || envSaving"
        :close-on-backdrop="false"
        @update:model-value="(value) => { if (!value && !publishFlowBusy) saveBeforePublishOpen = false }"
      >
        <div class="qe-confirm-body" data-testid="save-before-publish">
          <p class="qe-confirm-lead">以下修改尚未保存，若直接发布将不会生效。本次修改会影响{{ targetCount != null ? ` ${targetCount} ` : '当前范围 ' }}名学生。</p>
          <ul class="qe-dirty-compare">
            <li v-for="item in dirtyItems" :key="item.key">
              <strong>{{ item.label }}</strong>
              <span>{{ item.detail }}</span>
            </li>
          </ul>
          <p v-if="dueShorteningInPublish" class="ta-alert is-warning qe-confirm-note" role="alert">
            新的截止时间早于当前设置或已经过去，继续保存将缩短或关闭学生作答时间，请确认后再继续。
          </p>
          <p class="ta-alert qe-confirm-note">保存后还需要核对正式判题规则，作业会继续保留为草稿；全部预检通过后才会进入发布确认。</p>
          <p v-if="publishDialogError" class="ta-error" role="alert">{{ publishDialogError }}</p>
        </div>
        <template #footer>
          <button type="button" class="ta-btn" data-cancel :disabled="publishFlowBusy" data-testid="save-before-cancel" @click="saveBeforePublishOpen = false">返回编辑</button>
          <button type="button" class="ta-btn ta-btn-primary" :disabled="publishFlowBusy" data-testid="save-before-continue" @click="confirmSaveBeforePublish">
            {{ publishFlowBusy ? '正在保存并预检…' : '保存变更并继续' }}
          </button>
        </template>
      </TeacherDialog>

      <!-- C07：发布确认 -->
      <TeacherDialog
        :model-value="confirmPublishOpen"
        title="确认发布这份作业？"
        size="form"
        :busy="publishing"
        :close-on-backdrop="!publishing"
        @update:model-value="(value) => { if (!value) closeConfirmPublish() }"
      >
        <div class="qe-publish-confirm" data-testid="publish-confirm">
          <h3 class="qe-publish-confirm-title">{{ assignment?.title }}</h3>
          <p class="qe-publish-confirm-scope">{{ assignmentScopeLabel }}</p>
          <dl class="qe-confirm-list">
            <div><dt>发布范围</dt><dd>{{ scopeTextForConfirm }}</dd></div>
            <div><dt>截止时间</dt><dd>{{ dueTextForConfirm }}</dd></div>
            <div><dt>正式判题</dt><dd>{{ gradingRuleSummaryForConfirm }}</dd></div>
            <div><dt>成绩归属</dt><dd>{{ bindingSummary(gradebookBinding) }}</dd></div>
          </dl>
          <p class="ta-alert qe-confirm-note">发布后学生可以查看题目，运行环境和导入规则将锁定；题目与判题规则的后续修改需先取消发布，已有提交不受影响。</p>
          <p v-if="aiGateNotice" class="ta-alert is-warning">{{ aiGateNotice }}</p>
          <p v-if="publishDialogError" class="ta-error" role="alert" data-testid="publish-dialog-error">{{ publishDialogError }}</p>
        </div>
        <template #footer>
          <button type="button" class="ta-btn" data-cancel :disabled="publishing" data-testid="publish-back" @click="closeConfirmPublish">返回检查</button>
          <button type="button" class="ta-btn ta-btn-primary" data-testid="publish-confirm-submit" :disabled="publishing" @click="confirmPublishNow">
            {{ publishing ? '发布中…' : (targetCount != null ? `发布给 ${targetCount} 人` : '确认发布') }}
          </button>
        </template>
      </TeacherDialog>

      <!-- 统一确认弹窗：切换题目 / AI 配置丢弃 / 替换私有测试 / 删除题目 / 缩短截止时间 -->
      <TeacherDialog
        :model-value="Boolean(confirmState)"
        :title="confirmState?.title || '请确认'"
        size="confirm"
        :close-on-backdrop="true"
        @update:model-value="(value) => { if (!value) answerConfirm(false) }"
      >
        <div v-if="confirmState" class="qe-confirm-body" data-testid="qe-confirm" :data-confirm-key="confirmState.key">
          <p class="qe-confirm-lead">{{ confirmState.message }}</p>
        </div>
        <template #footer>
          <button type="button" class="ta-btn" data-cancel data-testid="qe-confirm-cancel" @click="answerConfirm(false)">{{ confirmState?.cancelText || '取消' }}</button>
          <button v-if="confirmState?.secondaryText" type="button" class="ta-btn" data-testid="qe-confirm-secondary" @click="answerConfirm('secondary')">{{ confirmState.secondaryText }}</button>
          <button
            type="button"
            class="ta-btn"
            :class="confirmState?.danger ? 'ta-btn-danger' : 'ta-btn-primary'"
            data-testid="qe-confirm-primary"
            @click="answerConfirm(true)"
          >{{ confirmState?.confirmText || '确认' }}</button>
        </template>
      </TeacherDialog>

      <!-- 离开当前页确认（路由守卫） -->
      <TeacherDialog
        :model-value="leaveDialogOpen"
        title="仍有未保存的内容"
        size="confirm"
        :busy="leaveBusy"
        :close-on-backdrop="false"
        @update:model-value="(value) => { if (!value) cancelLeave() }"
      >
        <div class="qe-confirm-body" data-testid="leave-dialog">
          <p class="qe-confirm-lead">当前作业编辑有 {{ dirtyCount }} 项尚未保存的修改，直接离开将丢失：</p>
          <ul class="qe-dirty-compare">
            <li v-for="item in dirtyItems" :key="item.key"><strong>{{ item.label }}</strong><span>{{ item.detail }}</span></li>
          </ul>
          <p v-if="leaveError" class="ta-error" role="alert">{{ leaveError }}</p>
        </div>
        <template #footer>
          <button type="button" class="ta-btn" data-cancel :disabled="leaveBusy" data-testid="leave-cancel" @click="cancelLeave">继续编辑</button>
          <button type="button" class="ta-btn" :disabled="leaveBusy" data-testid="leave-discard" @click="discardAndLeave">放弃并离开</button>
          <button type="button" class="ta-btn ta-btn-primary" :disabled="leaveBusy" data-testid="leave-save" @click="saveAndLeave">
            {{ leaveBusy ? '正在保存…' : '保存后离开' }}
          </button>
        </template>
      </TeacherDialog>

      <!-- 学生预览（只读，不含私测/参考解） -->
      <QuestionPreviewDialog
        v-model="previewOpen"
        :question="previewQuestion"
        :assignment-title="assignment?.title || ''"
        :published="assignmentPublished"
      />

      <!-- 已发布作业的环境/范围只读提示等由按钮禁用与后端 409 兜底 -->
      <span class="qe-sr-only" aria-live="polite">{{ saveNotice }}</span>
    </div>
  </AppLayout>
</template>

<style scoped>
.qe-page { min-width: 0; color: #222a29; }
.qe-loading { padding: 36px 28px; display: grid; gap: 6px; }
.qe-workspace { display: grid; grid-template-columns: 220px minmax(0, 1fr) 300px; align-items: start; gap: 0; min-width: 0; }
.qe-editor-nav { position: sticky; top: 86px; align-self: start; padding: 6px 18px 20px 0; min-width: 0; }
.qe-nav-head { font: 600 18px/1.4 var(--ta-title-font, Georgia, "Songti SC", serif); color: #202827; margin-bottom: 22px; }
.qe-nav-label { margin: 0 0 10px; color: #5c6864; font-size: 13px; }
.qe-nav-list { list-style: none; margin: 0; padding: 0; display: grid; gap: 4px; }
.qe-nav-question { display: flex; align-items: flex-start; gap: 10px; width: 100%; padding: 10px 10px 10px 12px; border: 0; border-left: 3px solid transparent; border-radius: 0 4px 4px 0; background: transparent; color: #26322f; text-align: left; }
.qe-nav-question:hover { background: #f2f4ef; }
.qe-nav-question.is-active { border-left-color: var(--ta-green, #136548); background: var(--ta-selected, #e1ebe3); color: var(--ta-green, #136548); }
.qe-nav-no { flex: none; min-width: 20px; font-family: var(--ta-mono, Consolas, monospace); font-size: 13px; line-height: 1.5; color: inherit; }
.qe-nav-text { min-width: 0; display: grid; gap: 2px; }
.qe-nav-text strong { font-size: 14px; font-weight: 600; line-height: 1.45; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.qe-nav-text small { font-size: 12px; color: #5c6864; line-height: 1.4; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.qe-nav-question.is-active .qe-nav-text small { color: #2f5e4c; }
.qe-nav-new-draft { cursor: default; }
.qe-nav-add { margin: 12px 0 0 12px; padding: 6px 0; font-size: 14px; }
.qe-nav-add:disabled { opacity: .45; cursor: not-allowed; }
.qe-nav-empty { margin: 8px 0 0 4px; }
.qe-nav-rule { height: 1px; border: 0; background: #e1e4df; margin: 18px 0 14px; }
.qe-nav-sections { display: grid; gap: 2px; }
.qe-nav-sections button { display: block; width: 100%; padding: 10px 12px; border: 0; border-left: 3px solid transparent; border-radius: 0 4px 4px 0; background: transparent; color: #26322f; text-align: left; font-size: 14px; }
.qe-nav-sections button:hover { background: #f2f4ef; }
.qe-nav-sections button.is-active { border-left-color: var(--ta-green, #136548); background: var(--ta-selected, #e1ebe3); color: var(--ta-green, #136548); font-weight: 600; }
.qe-nav-back { margin: 24px 0 0 12px; }
.qe-nav-back .ta-link { font-size: 13px; color: #5c6864; font-weight: 400; }

.qe-main-col { min-width: 0; padding: 0 34px 110px 30px; }
.qe-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 20px; margin-bottom: 16px; }
.qe-head-copy { min-width: 0; }
.qe-assignment-title { margin: 0; font: 600 32px/1.24 var(--ta-title-font, Georgia, "Noto Serif SC", "Songti SC", serif); letter-spacing: -.012em; color: #202827; overflow-wrap: anywhere; }
.qe-assignment-sub { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin: 10px 0 0; color: #5c6864; font-size: 14px; }
.qe-sub-sep { color: #a2aaa6; }
.qe-status-text.is-draft { color: #7a6a4d; }
.qe-head-actions { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 10px; flex: none; padding-top: 6px; }
.qe-saved { display: inline-flex; align-items: center; gap: 5px; color: #136548; font-size: 12px; white-space: nowrap; }
.qe-notice, .qe-draft-banner { margin: 0 0 14px; }
.qe-draft-banner { display: none; }
.qe-load-error { display: flex; align-items: center; justify-content: space-between; gap: 16px; padding: 22px; }
.qe-load-title { margin: 0 0 4px; font: 600 20px/1.4 var(--ta-title-font, Georgia, "Songti SC", serif); }

.qe-section { padding: 4px 0 22px; margin-bottom: 4px; border-bottom: 1px solid #e8ebe6; }
.qe-section:last-of-type { border-bottom: 0; }
.qe-card-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px; margin: 0 0 12px; }
.qe-card-actions { display: flex; align-items: center; gap: 8px; }
.qe-section-title { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin: 0; font: 600 17px/1.4 var(--ta-title-font, Georgia, "Songti SC", serif); color: #202827; }
.qe-sub-title { margin: 0; font-size: 15px; font-weight: 600; color: #202827; }
.qe-legend { display: flex; flex-wrap: wrap; gap: 8px; margin: 4px 0 18px; padding: 10px 12px; border: 1px solid #e1e4df; border-radius: 4px; background: #fafaf7; }
.qe-legend .ta-badge { min-height: 22px; }
.qe-question-head-row { display: flex; flex-wrap: wrap; align-items: baseline; justify-content: space-between; gap: 10px; margin: 0 0 14px; }
.qe-question-title { margin: 0; font: 600 21px/1.4 var(--ta-title-font, Georgia, "Songti SC", serif); color: #202827; overflow-wrap: anywhere; }
.qe-question-head-tools { display: inline-flex; align-items: center; gap: 12px; }
.qe-jump-ai { font-size: 13px; }
.qe-question-state { font-size: 12px; color: #6b7772; white-space: nowrap; }
.qe-ai-notice { margin: 0 0 12px; padding: 9px 12px; border-left: 3px solid #b67b25; background: var(--ta-warm, #fff6df); color: #694817; font-size: 13px; line-height: 1.6; }
.qe-grid-2 { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; margin-bottom: 16px; }
.qe-md-group { gap: 8px; }
.qe-lang-badge { display: inline-flex; align-items: center; min-height: 26px; padding: 2px 8px; border-radius: 4px; background: #eef0ec; color: #46534f; font-size: 12px; font-family: var(--ta-mono, Consolas, monospace); }
.qe-hint, .qe-help { margin: 8px 0 0; font-size: 12px; color: #6b7772; }
.qe-req { color: #a23e33; }
.qe-fn-state { margin-left: 6px; font-weight: 400; font-size: 12px; color: #136548; }
.qe-fn-state--err { color: #a23e33; }
.qe-private-note { margin: 0 0 8px; }
.qe-run-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; max-width: 460px; }
.qe-memory-warn { margin-top: 12px; }
.qe-memory-warn p { margin: 0 0 6px; display: flex; align-items: center; gap: 6px; }
.qe-info { margin: 12px 0 0; color: #3f5a52; font-size: 13px; }
.qe-ai-main { border-bottom: 0; }
.qe-ai-setup-bar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px; padding: 12px 14px; margin-bottom: 12px; border: 1px solid #e1e4df; border-radius: 4px; background: #fafaf7; }
.qe-ai-setup-text { flex: 1 1 280px; min-width: 0; }
.qe-ai-draft { padding: 4px 0; }
.qe-ai-qid { margin-left: 8px; padding: 1px 7px; border-radius: 4px; background: #eef0ec; color: #5c6864; font-size: 12px; }
.qe-warn-card { margin: 8px 0 12px; }
.qe-warn-card p { margin: 0; }
.qe-question-foot { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-top: 18px; padding-top: 14px; border-top: 1px solid #e8ebe6; }
.qe-question-foot-left { display: flex; align-items: center; gap: 18px; }
.qe-save-next { font-size: 14px; }
.qe-save-next:disabled { opacity: .45; }
.qe-delete-btn { border: 0; background: transparent; color: var(--ta-danger, #a23e33) !important; font-size: 13px; }
.qe-delete-btn:hover { text-decoration: underline; }
.qe-question-foot-secondary { display: flex; justify-content: flex-end; margin-top: 8px; }
.qe-fn-hidden { font-size: 11px; color: #8a938f; }
.qe-fn-hidden code { font-family: var(--ta-mono, Consolas, monospace); }

.qe-panel-section { min-width: 0; }
.qe-panel-title { margin: 0 0 16px; font: 600 22px/1.35 var(--ta-title-font, Georgia, "Songti SC", serif); color: #202827; }
.qe-rules-layout { display: grid; gap: 14px; }
.qe-rules-question-picker { display: flex; flex-wrap: wrap; gap: 6px; }
.qe-rules-question-tab { padding: 7px 12px; border: 1px solid #cfd5cf; border-radius: 4px; background: #fff; color: #36433f; font-size: 13px; }
.qe-rules-question-tab.is-active { border-color: var(--ta-green, #136548); background: var(--ta-selected, #e1ebe3); color: var(--ta-green, #136548); font-weight: 600; }
.qe-rules-head { display: flex; flex-wrap: wrap; align-items: flex-start; justify-content: space-between; gap: 12px; }
.qe-rules-question-title { margin: 0 0 8px; font: 600 19px/1.4 var(--ta-title-font, Georgia, "Songti SC", serif); color: #202827; }
.qe-rules-flags { display: flex; flex-wrap: wrap; gap: 6px; }
.qe-rules-mode { margin: 0; color: #3f4b47; font-size: 13px; }
.qe-kv { display: grid; gap: 8px; margin: 10px 0 12px; }
.qe-kv div { display: grid; grid-template-columns: 108px minmax(0, 1fr); gap: 12px; align-items: baseline; }
.qe-kv dt { color: #6b7772; font-size: 13px; }
.qe-kv dd { margin: 0; color: #26322f; font-size: 14px; overflow-wrap: anywhere; }
.qe-inline-dirty { margin: 10px 0; }
.qe-settings-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; }
.qe-setting-card { padding: 16px 18px; border: 1px solid #e1e4df; border-radius: 4px; background: #fff; min-width: 0; }
.qe-setting-card h3 { margin: 0 0 8px; font: 600 16px/1.4 var(--ta-title-font, Georgia, "Songti SC", serif); }
.qe-setting-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }
.qe-setting-card:last-child { grid-column: 1 / -1; }

.qe-publish-rail { position: sticky; top: 86px; align-self: start; padding: 2px 0 20px 26px; border-left: 1px solid #e8ebe6; min-width: 0; }
.qe-rail-title { margin: 0 0 18px; font: 600 22px/1.35 var(--ta-title-font, Georgia, "Songti SC", serif); color: #202827; }
.qe-rail-list { margin: 0; display: grid; gap: 0; }
.qe-rail-row { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; padding: 8px 0; min-height: 40px; }
.qe-rail-row dt { flex: none; }
.qe-rail-label { color: #26322f !important; font-weight: 500 !important; font-size: 14px; text-decoration: none; }
.qe-rail-label:hover { color: var(--ta-green, #136548) !important; text-decoration: underline; }
.qe-rail-row dd { margin: 0; text-align: right; color: #3f4b47; font-size: 13px; overflow-wrap: anywhere; }
.qe-rail-row dd.is-pass { color: var(--ta-green, #136548); font-weight: 500; }
.qe-rail-row dd.is-warn { color: #8a5417; font-weight: 500; }
.qe-rail-row dd.is-danger { color: #a23e33; font-weight: 500; }
.qe-rail-rule { height: 1px; border: 0; background: #e8ebe6; margin: 16px 0; }
.qe-rail-due { gap: 6px; }
.qe-rail-due :deep(.ta-date-control) { gap: 4px; }
.qe-rail-due :deep(.ta-input) { font-size: 13px; padding-left: 9px; }
.qe-due-compare { margin-top: 6px; padding: 10px 12px; display: grid; gap: 8px; }
.qe-due-compare p { margin: 0; font-size: 12px; line-height: 1.65; }
.qe-due-compare .ta-btn { justify-self: start; }
.qe-rail-publish { display: grid; gap: 8px; }
.qe-publish-btn { width: 100%; min-height: 40px; }
.qe-publish-help { margin: 0; }
.qe-whole-checks { margin-top: 20px; padding-top: 16px; border-top: 1px solid #e8ebe6; }
.qe-whole-checks h3 { margin: 0 0 8px; font-size: 14px; font-weight: 600; color: #202827; }
.qe-checks-summary { margin: 0 0 8px; padding: 8px 10px; border-radius: 4px; font-size: 12px; line-height: 1.6; }
.qe-checks-summary.is-block { background: var(--ta-danger-bg, #faeae6); color: #7a3028; }
.qe-checks-summary.is-pass { background: #eef4ef; color: #28483c; }
.qe-check-list { list-style: none; margin: 0; padding: 0; display: grid; gap: 8px; }
.qe-check-list li { display: flex; align-items: flex-start; justify-content: space-between; gap: 8px; padding: 8px 10px; border: 1px solid #e1e4df; border-radius: 4px; background: #fafaf7; font-size: 12px; line-height: 1.55; }
.qe-check-list li.is-block { border-left: 3px solid var(--ta-danger, #a23e33); background: #fdf6f4; }
.qe-check-list li.is-warn { border-left: 3px solid #b67b25; background: #fffaf0; }
.qe-check-list li.is-pass { border-left: 3px solid var(--ta-green, #136548); background: #f5f9f5; }
.qe-check-copy { min-width: 0; display: grid; gap: 2px; }
.qe-check-copy strong { font-size: 12px; font-weight: 600; color: #26322f; overflow-wrap: anywhere; }
.qe-check-copy span { color: #4b5955; overflow-wrap: anywhere; }
.qe-check-jump { flex: none; font-size: 12px; white-space: nowrap; padding-top: 1px; }
.qe-check-flag { flex: none; font-size: 11px; color: #6b7772; white-space: nowrap; }

.qe-dirty-bar { position: fixed; left: 50%; bottom: 16px; z-index: 40; width: min(920px, calc(100vw - 48px)); transform: translateX(-50%); padding: 12px 16px; border: 1px solid #e3c98e; border-radius: 6px; background: #fffaf0; box-shadow: 0 8px 28px rgb(34 42 41 / 16%); color: #4d3a1c; }
.qe-dirty-bar-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 6px; font-size: 13px; }
.qe-dirty-list { list-style: none; margin: 0; padding: 0; display: grid; gap: 3px; max-height: 132px; overflow-y: auto; }
.qe-dirty-item { display: flex; flex-wrap: wrap; gap: 4px 10px; width: 100%; padding: 3px 0; border: 0; background: transparent; text-align: left; font-size: 12px; color: #5d4620; }
.qe-dirty-item:hover .qe-dirty-label { text-decoration: underline; }
.qe-dirty-label { font-weight: 600; white-space: nowrap; color: #6b4d1d; }
.qe-dirty-detail { min-width: 0; overflow-wrap: anywhere; }

.qe-confirm-body { display: grid; gap: 12px; }
.qe-confirm-lead { margin: 0; color: #26322f; font-size: 15px; line-height: 1.75; }
.qe-dirty-compare { list-style: none; margin: 0; padding: 0; display: grid; gap: 8px; }
.qe-dirty-compare li { display: grid; gap: 2px; padding: 10px 12px; border: 1px solid #e1e4df; border-radius: 4px; background: #fafaf7; font-size: 13px; line-height: 1.6; }
.qe-dirty-compare strong { color: #26322f; font-weight: 600; }
.qe-dirty-compare span { color: #4b5955; overflow-wrap: anywhere; }
.qe-confirm-note { margin: 0; }
.qe-publish-confirm { display: grid; gap: 8px; }
.qe-publish-confirm-title { margin: 0; font: 600 22px/1.35 var(--ta-title-font, Georgia, "Songti SC", serif); color: #202827; overflow-wrap: anywhere; }
.qe-publish-confirm-scope { margin: 0 0 6px; color: #66706c; font-size: 13px; }
.qe-confirm-list { margin: 0 0 6px; padding: 0; }
.qe-confirm-list div { display: flex; align-items: baseline; justify-content: space-between; gap: 16px; padding: 11px 0; border-bottom: 1px solid #e8ebe6; }
.qe-confirm-list dt { flex: none; color: #26322f; font-size: 14px; font-weight: 500; }
.qe-confirm-list dd { margin: 0; color: #3f4b47; font-size: 14px; text-align: right; overflow-wrap: anywhere; }
.qe-empty { min-height: 260px; }
.qe-sr-only { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0, 0, 0, 0); white-space: nowrap; }
.import-candidates { display: flex; flex-wrap: wrap; gap: 8px; }
.import-chip { display: inline-flex; align-items: center; gap: 6px; padding: 5px 10px; border: 1px solid #cfd5cf; border-radius: 999px; font-size: 13px; cursor: pointer; }
.import-chip input { margin: 0; }
.env-warn { color: var(--ta-warn, #9a5a16); }
.import-policy-select { max-width: 360px; }

@media (max-width: 1280px) {
  .qe-workspace { grid-template-columns: 190px minmax(0, 1fr) 270px; }
  .qe-main-col { padding-right: 22px; padding-left: 22px; }
  .qe-publish-rail { padding-left: 18px; }
}
@media (max-width: 1080px) {
  .qe-workspace { grid-template-columns: 190px minmax(0, 1fr); }
  .qe-publish-rail { grid-column: 1 / -1; position: static; padding: 20px 0 0; border-left: 0; border-top: 1px solid #e8ebe6; margin-top: 12px; }
  .qe-publish-rail .qe-rail-list { grid-template-columns: repeat(2, minmax(0, 1fr)); column-gap: 24px; }
}
@media (max-width: 820px) {
  .qe-workspace { display: block; }
  .qe-editor-nav { position: static; padding: 0 0 12px; margin-bottom: 14px; border-bottom: 1px solid #e8ebe6; }
  .qe-nav-head { margin-bottom: 8px; }
  .qe-nav-list { display: flex; gap: 6px; overflow-x: auto; padding-bottom: 2px; }
  .qe-nav-list li { flex: none; max-width: 220px; }
  .qe-nav-question { border-left: 0; border-bottom: 3px solid transparent; border-radius: 4px 4px 0 0; background: #fafaf7; }
  .qe-nav-question.is-active { border-left: 0; border-bottom-color: var(--ta-green, #136548); }
  .qe-nav-add { margin-left: 0; }
  .qe-nav-rule { margin: 12px 0 8px; }
  .qe-nav-sections { display: flex; flex-wrap: wrap; gap: 4px; }
  .qe-nav-sections button { width: auto; padding: 7px 10px; border-left: 0; border-bottom: 2px solid transparent; border-radius: 4px; font-size: 13px; }
  .qe-nav-sections button.is-active { border-left: 0; border-bottom-color: var(--ta-green, #136548); }
  .qe-nav-back { margin: 10px 0 0; }
  .qe-main-col { padding: 0 0 150px; }
  .qe-head { flex-direction: column; gap: 12px; }
  .qe-head-actions { justify-content: flex-start; width: 100%; padding-top: 0; }
  .qe-grid-2, .qe-run-grid, .qe-settings-grid { grid-template-columns: 1fr; }
  .qe-setting-card:last-child { grid-column: auto; }
  .qe-dirty-bar { bottom: 8px; width: calc(100vw - 24px); max-height: 36vh; overflow-y: auto; }
  .qe-dirty-bar-head { align-items: flex-start; flex-direction: column; }
  .qe-kv div { grid-template-columns: 92px minmax(0, 1fr); }
  .qe-question-foot { flex-direction: column-reverse; align-items: stretch; }
  .qe-question-foot .ta-btn, .qe-question-foot .ta-link { width: 100%; justify-content: center; }
}
</style>
