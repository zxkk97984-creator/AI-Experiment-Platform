<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { labsAPI } from '../../../api/labs.js'
import { experimentsAPI } from '../../../api/experiments.js'
import { environmentsAPI } from '../../../api/environments.js'
import { useAppStore } from '../../../stores/app.js'
import { useAuthStore } from '../../../stores/auth.js'
import { areaPathForRole } from '../../../router/roleHome.js'
import ConfirmDialog from '../../ui/ConfirmDialog.vue'
import TeacherDialog from '../ui/TeacherDialog.vue'
import LabDatasetPicker from '../../labs/LabDatasetPicker.vue'
import NotebookDatasetPanel from '../../labs/NotebookDatasetPanel.vue'
import LabCellCheckEditor from '../../labs/LabCellCheckEditor.vue'
import StageProgressionEditor from '../../labs/StageProgressionEditor.vue'
import LabRunCard from '../../labs/LabRunCard.vue'
import ExperimentRubricEditor from './ExperimentRubricEditor.vue'
import { builtinCriteria, clone, defaultConfig, errorMessage, isActive, statusLabel, taskLabels } from '../../labs/labHelpers.js'
import { normalizeProgression } from '../../labs/labProgressionHelpers.js'
import {
  configSignature, formatFullClock, needsAssessmentSave, normalizeConfig, stageIssueGroups, stageRows,
  studentStagePreview, validateResources, validateRubric,
} from './experimentHelpers.js'
import './experimentA01.css'

const props = defineProps({
  title: { type: String, default: '' },
  wizard: { type: Boolean, default: true },
  policy: { type: String, default: 'unrestricted' },
  allowed: { type: Array, default: () => [] },
  kind: { type: String, required: true },
  entryId: { type: [Number, String], required: true },
  offeringId: { type: [Number, String], default: null },
  environmentId: { type: Number, default: null },
  cells: { type: Array, default: () => [] },
  saveTemplate: { type: Function, required: true },
  templateDirty: { type: Boolean, default: false },
  templateSignature: { type: String, default: '' },
  draftRevision: { type: [Number, String], default: null },
  focusPublishing: { type: Number, default: 0 },
  focusProgression: { type: Number, default: 0 },
  initialStep: { type: Number, default: null },
})
const emit = defineEmits([
  'finished', 'preview-env', 'pending', 'close', 'manual', 'restore', 'dirty', 'import-starter',
  'configured', 'environment', 'apply-cell-source', 'convert-report-cell', 'locate-cell', 'published', 'navigate',
])
const app = useAppStore()
const auth = useAuthStore()
const entryArgs = () => (props.offeringId ? [props.kind, props.entryId, props.offeringId] : [props.kind, props.entryId])

const loading = ref(true)
const loaded = ref(false)
const error = ref('')
const disabledLab = ref(false)
const loadingError = ref('')
const sideOpen = ref(false)
const actionBusy = ref(false)
const stageBusy = ref(false)
const readingReference = ref(false)
const referenceError = ref('')
const busy = computed(() => actionBusy.value || stageBusy.value || readingReference.value || Boolean(referenceError.value))

const assessment = ref(null)
const published = ref(null)
const lastPublished = ref(null)
const config = ref(normalizeConfig(null, props.environmentId))
const mode = ref('auto')
const step = ref(0)
const base = ref(0)
const auto = computed(() => mode.value === 'auto')
const steps = computed(() => auto.value ? ['实验任务', '运行环境', '评分标准', '分关设置', '确认与试跑'] : ['实验任务', '运行环境', '确认发布'])

const savedConfig = ref('')
const savedTemplateSignature = ref('')
const savedAt = ref(null)
const dirty = computed(() => savedConfig.value !== configSignature(config.value))

// ── wizard progress draft (real edits only; browsing steps never writes) ──
const wizardRevision = ref(0)
const previousSnapshot = ref('')
const wizardSaving = ref(null)
const wizardConflict = ref(null)
const wizardConflictStatus = ref('')
const wizardPending = ref(false)
const restoringWizard = ref(false)
let wizardTimer = null
let disposed = false
let loadGeneration = 0
function serialize(value) {
  return JSON.stringify(value, (_, item) => {
    if (!item || typeof item !== 'object' || Array.isArray(item)) return item
    return Object.fromEntries(Object.keys(item).sort().map((key) => [key, item[key]]))
  })
}
function snapshotString() {
  return serialize({ mode: mode.value, config: config.value, policy: props.policy, allowed: props.allowed, base: base.value })
}
const wizardDirty = computed(() => loaded.value && snapshotString() !== previousSnapshot.value)
function buildWizardState() {
  return JSON.parse(JSON.stringify({
    step: step.value, mode: mode.value, config: config.value, policy: props.policy, allowed: props.allowed, base: base.value,
  }))
}
function scheduleWizardSave() {
  clearTimeout(wizardTimer)
  emit('pending', true)
  wizardTimer = setTimeout(() => { wizardTimer = null; void flushWizard() }, 700)
}
async function flushWizard(clear = false) {
  clearTimeout(wizardTimer)
  wizardTimer = null
  if (!loaded.value || restoringWizard.value) return true
  if (wizardConflict.value) return false
  if (wizardSaving.value) {
    await wizardSaving.value
    return wizardConflict.value ? false : flushWizard(clear)
  }
  const raw = snapshotString()
  if (!clear && raw === previousSnapshot.value) { emit('pending', snapshotString() !== previousSnapshot.value); return true }
  const state = clear ? {} : buildWizardState()
  wizardPending.value = true
  const request = labsAPI.saveWizard(props.kind, props.entryId, { revision: wizardRevision.value, state })
    .then((res) => {
      wizardRevision.value = res.data?.revision ?? wizardRevision.value
      if (clear) {
        previousSnapshot.value = snapshotString()
        wizardPending.value = false
      } else {
        previousSnapshot.value = raw
        if (snapshotString() === previousSnapshot.value) wizardPending.value = false
      }
      wizardConflictStatus.value = ''
      return true
    })
    .catch(async (cause) => {
      if (disposed) return false
      if (cause?.response?.status === 409) {
        wizardConflictStatus.value = '其他设备已更新向导草稿，请核对后选择要保留的版本'
        try { wizardConflict.value = (await labsAPI.wizard(props.kind, props.entryId)).data } catch { wizardConflictStatus.value = '读取服务器草稿失败，请重试' }
      } else {
        wizardConflictStatus.value = errorMessage(cause, '向导草稿保存失败，输入仍保留在本页')
      }
      return false
    })
    .finally(() => { wizardSaving.value = null })
  wizardSaving.value = request
  return request
}
async function resolveWizardConflict(useRemote) {
  const remote = wizardConflict.value
  if (!remote) return
  wizardConflict.value = null
  if (useRemote) {
    restoringWizard.value = true
    try {
      wizardRevision.value = remote.revision ?? 0
      base.value = remote.current ?? base.value
      restoreState(remote)
      previousSnapshot.value = snapshotString()
      wizardPending.value = false
      wizardConflictStatus.value = '已载入服务器草稿'
    } finally { restoringWizard.value = false }
  } else {
    wizardRevision.value = remote.revision ?? wizardRevision.value
    base.value = remote.current ?? base.value
    previousSnapshot.value = ''
    wizardPending.value = true
    await flushWizard()
  }
}
watch(snapshotString, () => {
  if (!loaded.value || restoringWizard.value) return
  if (wizardConflict.value) return
  if (snapshotString() !== previousSnapshot.value) scheduleWizardSave()
})
watch([wizardDirty, dirty], ([pending, local]) => { if (loaded.value) emit('pending', Boolean(pending || local)) }, { immediate: true })

// ── environments ───────────────────────────────────────────────
const envOptions = ref([])
const envLoading = ref(true)
const envLoaded = ref(false)
const envLoadError = ref(false)
const selectedEnvId = computed(() => config.value.environment_version_id ?? null)
const selectedEnv = computed(() => envOptions.value.find((env) => Number(env.environment_version_id) === Number(selectedEnvId.value)) || null)
function envLabel(env) {
  if (!env) return ''
  const name = env.missing ? env.display_name : `${env.display_name || '运行环境'} v${env.version_number ?? '?'}`
  const python = env.python_version ? `Python ${env.python_version}` : ''
  const memory = env.minimum_memory_mb ? `最低内存 ${env.minimum_memory_mb} MB` : ''
  const history = env.historical ? '历史绑定，仅供现有绑定' : ''
  const unavailable = env.missing ? '信息不可用' : ((env.availability && env.availability !== 'available') || env.installed === false) ? '未安装，不可用' : ''
  return [name, python, memory, history, unavailable].filter(Boolean).join(' · ')
}
async function appendHistoricalEnvironment(id) {
  if (id == null) return
  if (envOptions.value.some((env) => Number(env.environment_version_id) === Number(id))) return
  if (typeof environmentsAPI.getVersionSummary !== 'function') {
    envOptions.value = [...envOptions.value, { environment_version_id: Number(id), display_name: `环境 #${id}`, version_number: '?', historical: true, missing: true }]
    return
  }
  try {
    const res = await environmentsAPI.getVersionSummary(id)
    if (res?.data?.environment_version_id && !envOptions.value.some((env) => Number(env.environment_version_id) === Number(id))) {
      envOptions.value = [...envOptions.value, { ...res.data, historical: true }]
    } else if (!envOptions.value.some((env) => Number(env.environment_version_id) === Number(id))) {
      envOptions.value = [...envOptions.value, { environment_version_id: Number(id), display_name: `环境 #${id}`, version_number: '?', historical: true, missing: true }]
    }
  } catch {
    envOptions.value = [...envOptions.value, { environment_version_id: Number(id), display_name: `历史环境 #${id}`, version_number: '?', historical: true, missing: true }]
  }
}
async function fetchEnvOptions() {
  envLoading.value = true
  envLoadError.value = false
  try {
    const res = await environmentsAPI.listAvailable()
    envOptions.value = Array.isArray(res.data) ? [...res.data] : []
  } catch {
    envLoadError.value = true
    envOptions.value = []
  } finally {
    envLoading.value = false
    envLoaded.value = true
  }
  await appendHistoricalEnvironment(config.value.environment_version_id)
  await appendHistoricalEnvironment(config.value.gpu_environment_version_id)
}
watch(() => [config.value.environment_version_id, config.value.gpu_environment_version_id, envLoaded.value], () => {
  if (envLoaded.value) void appendHistoricalEnvironment(config.value.environment_version_id)
})
function onEnvironmentChange() {
  emit('preview-env', config.value.environment_version_id)
}
function applyEnvironment() {
  emit('environment', config.value.environment_version_id)
}
function envDisplay(versionId = config.value.environment_version_id) {
  const env = envOptions.value.find((item) => Number(item.environment_version_id) === Number(versionId))
  if (!env) return versionId ? `环境 #${versionId}` : '未选择环境'
  return `${env.display_name || '运行环境'} v${env.version_number ?? '?'}`
}
const envPackageLines = computed(() => {
  const env = selectedEnv.value
  if (!env) return []
  return (env.packages || []).map((pkg) => `${pkg.pip_name}${pkg.locked_version ? ` ${pkg.locked_version}` : ''}`)
})
const envDependenciesNote = computed(() => {
  const env = selectedEnv.value
  if (!env) return ''
  if (env.missing) return '依赖信息不可用：未能读取该历史环境摘要。'
  if (env.packages_status === 'none') return '该环境未预装额外依赖，仅使用标准库。'
  if (env.packages_status === 'unknown' || env.packages === undefined) return '依赖信息缺失；请联系管理员核对环境预置包。'
  return ''
})

// ── validation ─────────────────────────────────────────────────
const rubricResult = computed(() => validateRubric({ ...config.value, __cells: props.cells }))
const resourceErrors = computed(() => validateResources(config.value, {
  mode: mode.value, environments: envLoaded.value ? envOptions.value : null, envLoadError: envLoadError.value,
}))
const progressionIssues = computed(() => stageIssueGroups(config.value.progression, props.cells))
const baselineStages = computed(() => baseline.value?.result?.stages || [])
const validated = computed(() => assessment.value?.status === 'draft' && assessment.value?.validated === true && !dirty.value && !props.templateDirty && props.templateSignature === savedTemplateSignature.value)
const assessmentNeedsSave = computed(() => needsAssessmentSave({
  assessment: assessment.value, configDirty: dirty.value, templateSignature: props.templateSignature,
  savedTemplateSignature: savedTemplateSignature.value, templateDirty: props.templateDirty,
}))
const canPublish = computed(() => auto.value && assessment.value?.status === 'draft' && !busy.value && validated.value && config.value.confirmed && progressionIssues.value.errors.length === 0)
const publishBlockers = computed(() => {
  const blockers = []
  if (busy.value) blockers.push('正在处理其他操作，请稍候')
  if (!assessment.value) blockers.push('请先保存实验配置草稿')
  else if (assessment.value.status !== 'draft') blockers.push('请先修改或保存草稿并完成参考试跑')
  if (!validated.value) {
    if (dirty.value || props.templateDirty || props.templateSignature !== savedTemplateSignature.value) blockers.push('配置或模板有修改，保存后需要重新参考试跑')
    else if (assessment.value && !assessment.value.validated) blockers.push('当前草稿尚未通过参考试跑')
  }
  if (!config.value.confirmed) blockers.push('请先勾选确认评分要求、等级和分值')
  if (rubricResult.value.errors.length) blockers.push(`评分标准有 ${rubricResult.value.errors.length} 项需要修复`)
  if (resourceErrors.value.length) blockers.push(`运行环境或资源设置有 ${resourceErrors.value.length} 项需要修复`)
  if (progressionIssues.value.errors.length) blockers.push(`分关配置有 ${progressionIssues.value.errors.length} 项需要修复，修复前不能试跑或发布`)
  if (referenceError.value) blockers.push('参考实现尚未同步，请重新读取参考实现')
  return blockers
})
const canRunBaseline = computed(() => auto.value && !busy.value && config.value.confirmed && rubricResult.value.errors.length === 0
  && resourceErrors.value.length === 0 && progressionIssues.value.errors.length === 0 && !referenceError.value
  && !(config.value.reference_artifact_id && referenceRun.value && referenceRun.value.status !== 'succeeded')
  && !isActive(baseline.value?.status))
const runBaselineLabel = computed(() => (assessmentNeedsSave.value || !validated.value ? '保存并参考试跑' : '重新试跑'))

// ── assessment helpers ─────────────────────────────────────────
function restoreState(progress) {
  const state = progress?.state || {}
  const currentPublished = published.value && (progress?.current == null || published.value.template_version_id === progress.current)
  const defaultMode = currentPublished ? 'auto' : (published.value ? 'manual' : 'auto')
  if (state.config) {
    config.value = normalizeConfig(state.config, props.environmentId)
    mode.value = ['manual', 'auto'].includes(state.mode) ? state.mode : defaultMode
    step.value = Number.isInteger(state.step) ? Math.max(0, Math.min(state.step, (mode.value === 'auto' ? 4 : 2))) : 0
    emit('restore', { ...state, config: config.value, mode: mode.value, base: progress?.current ?? 0 })
  } else {
    config.value = normalizeConfig(assessment.value?.config, props.environmentId)
    mode.value = defaultMode
    step.value = 0
  }
}
watch(mode, () => {
  if (step.value >= steps.value.length) step.value = steps.value.length - 1
})
watch(step, () => { /* navigation only: never persisted by browsing */ })

function applyTaskChange() {
  if (config.value.task_type !== 'notebook') config.value.progression = null
  config.value.criteria = builtinCriteria(config.value.task_type)
  config.value.dataset_id = null
  config.value.reference_artifact_id = null
  config.value.reference_cells = []
  config.value.metric = config.value.task_type === 'tabular_regression' ? 'rmse' : 'macro_f1'
  config.value.zero_baseline = config.value.task_type === 'tabular_regression' ? 1 : 0
  config.value.full_target = config.value.task_type === 'tabular_regression' ? 0 : 1
  config.value.confirmed = false
}

// ── offerings / class versions ────────────────────────────────
const offerings = ref([])
const offeringsLoaded = ref(false)
const offeringsLoading = ref(false)
const offeringsError = ref(false)
async function loadOfferings() {
  if (props.kind !== 'module' || typeof experimentsAPI.getModule !== 'function') return
  offeringsLoading.value = true
  offeringsError.value = false
  try {
    const res = await experimentsAPI.getModule(props.entryId)
    if (res?.data) {
      offerings.value = Array.isArray(res.data.offerings) ? res.data.offerings : []
      offeringsLoaded.value = true
    }
  } catch {
    offeringsError.value = true
  } finally {
    offeringsLoading.value = false
  }
}
function offeringLabel(offering) {
  return [offering.course_title, offering.class_name || offering.offering_name, offering.term_name].filter(Boolean).join(' · ')
    || offering.class_name || offering.offering_name || `教学班 #${offering.offering_id}`
}
function offeringRoute(offering) {
  if (!offering?.course_id) return null
  return areaPathForRole(auth.role, `/courses/${offering.course_id}/manage?offering_id=${offering.offering_id}`)
}
function offeringVersionText(offering) {
  if (offering.assessment_id == null) return '未启用自动评测'
  if (published.value?.id != null && offering.assessment_id === published.value.id) return `第 ${published.value.version} 版`
  if (lastPublished.value?.id != null && offering.assessment_id === lastPublished.value.id) return `历史第 ${lastPublished.value.version} 版`
  return `已绑定评测 #${offering.assessment_id}`
}
const nextVersionNumber = computed(() => {
  if (publishResult.value?.version != null && assessment.value?.status === 'published' && assessment.value?.id === publishResult.value.id) return publishResult.value.version
  if (assessment.value?.status === 'draft' && assessment.value.version != null) return assessment.value.version
  return Number(lastPublished.value?.version || published.value?.version || 0) + 1
})
const publishResult = ref(null)
const publishImpact = computed(() => {
  const result = publishResult.value
  if (!result) return ''
  if (props.kind !== 'module' || typeof experimentsAPI.getModule !== 'function') return '班级使用版本请在所属课程的教学任务中核对。'
  if (offeringsError.value) return '已发布成功，但班级使用情况读取失败，请稍后返回班级核对；本次没有重复发布。'
  if (!offeringsLoaded.value) return ''
  const version = result.version ?? result.first?.version ?? '新'
  if (!offerings.value.length) return '尚未安排到教学班；安排后可在教学班启用该版本。'
  const active = offerings.value.filter((offering) => offering.assessment_id === result.id).length
  if (active > 0) return `已有 ${active} 个班正在使用第 ${version} 版；其他班级保持各自绑定，不会自动重评。`
  return '新评测版本已发布，但不会自动影响已有班级或重评成绩；请到对应教学班的实验评分配置中另行绑定/发起整班重评。'
})

// ── baseline run ──────────────────────────────────────────────
const baseline = ref(null)
const baselineError = ref('')
const baselinePolling = ref(false)
const baselineExpanded = ref(false)
const referenceRun = ref(null)
let baselineTimer = null
let referenceTimer = null
let baselinePolls = 0
let referencePolls = 0
const baselineLogs = computed(() => {
  const value = baseline.value?.logs
  return Array.isArray(value) ? value.join('\n') : (value || '')
})
const baselineLogLines = computed(() => baselineLogs.value.split(/\r?\n/))
const baselineLogPreview = computed(() => {
  if (baselineExpanded.value) return baselineLogs.value
  const lines = baselineLogLines.value.filter((line) => line.trim() !== '')
  return lines.slice(-8).join('\n')
})
const baselineStatusText = computed(() => {
  if (!baseline.value) return ''
  const labels = { queued: '排队中', pending: '等待处理', running: '运行中', validating: '校验中', recovering: '正在恢复任务', succeeded: '已完成', completed: '已完成', failed: '失败', timed_out: '已超时', cancelled: '已取消', cancel_requested: '正在取消' }
  return labels[baseline.value.status] || statusLabel(baseline.value.status)
})
const baselineTone = computed(() => {
  const status = baseline.value?.status
  if (['succeeded', 'completed', 'ready'].includes(status)) return 'is-ok'
  if (['failed', 'timed_out', 'cancelled'].includes(status)) return 'is-danger'
  return 'is-warn'
})
const baselineElapsed = computed(() => {
  const result = baseline.value?.result || {}
  if (result.elapsed_seconds != null) return `${Math.round(result.elapsed_seconds)} 秒`
  if (baseline.value?.created_at && baseline.value?.finished_at) {
    const diff = new Date(baseline.value.finished_at).getTime() - new Date(baseline.value.created_at).getTime()
    if (Number.isFinite(diff) && diff >= 0) return `${Math.max(1, Math.round(diff / 1000))} 秒`
  }
  return ''
})
function clearBaselineTimer() { clearTimeout(baselineTimer); baselineTimer = null }
function scheduleBaselinePoll(delay = 5000) {
  clearBaselineTimer()
  if (disposed) return
  baselineTimer = setTimeout(() => { baselineTimer = null; void pollBaseline() }, delay)
}
async function refreshAssessmentState() {
  try {
    const { data } = await labsAPI.getAssessment(props.kind, props.entryId)
    if (disposed) return
    lastPublished.value = data.published || null
    const current = base.value
    const pub = data.published && (current == null || data.published.template_version_id === current) ? data.published : null
    published.value = pub
    assessment.value = data.draft || pub || null
    emit('configured', Boolean(assessment.value))
  } catch { /* status refresh failure is shown by caller */ }
}
async function pollBaseline() {
  if (disposed || baselinePolling.value || !baseline.value) return
  const id = baseline.value.id
  baselinePolling.value = true
  try {
    const { data } = await labsAPI.getRun(id)
    if (disposed || baseline.value?.id !== id) return
    baseline.value = data
    baselineError.value = ''
    if (isActive(data.status)) {
      baselinePolls += 1
      if (baselinePolls < 2880) scheduleBaselinePoll()
    } else {
      clearBaselineTimer()
      await refreshAssessmentState()
    }
  } catch (cause) {
    baselineError.value = errorMessage(cause, '参考试跑状态加载失败，请重试查询')
  } finally {
    baselinePolling.value = false
  }
}
async function loadBaseline() {
  const id = assessment.value?.validation_run_id
  baseline.value = null
  baselineError.value = ''
  if (!id) return
  try {
    const { data } = await labsAPI.getRun(id)
    if (disposed) return
    baseline.value = data
    if (isActive(data.status)) { baselinePolls = 0; scheduleBaselinePoll() }
  } catch (cause) {
    baselineError.value = errorMessage(cause, '参考试跑状态加载失败，请重试查询')
  }
}
function onVisibilityChange() {
  if (!document.hidden && baseline.value && isActive(baseline.value.status)) void pollBaseline()
}
async function runBaseline() {
  if (!canRunBaseline.value) return
  await action(async () => {
    await save()
    const { data } = await labsAPI.baseline(...entryArgs())
    baseline.value = data
    baselineError.value = ''
    baselinePolls = 0
    baselineExpanded.value = false
    if (isActive(data.status)) scheduleBaselinePoll()
    app.showToast('参考试跑已加入队列', 'success')
  })
}

// ── reference artifact (non-notebook) ─────────────────────────
async function pollReference() {
  clearTimeout(referenceTimer)
  if (disposed || !referenceRun.value) return
  try {
    referenceRun.value = (await labsAPI.getRun(referenceRun.value.id)).data
    if (!disposed && isActive(referenceRun.value.status) && referencePolls++ < 360) referenceTimer = setTimeout(pollReference, 5000)
  } catch (cause) { error.value = errorMessage(cause, '参考成果校验状态加载失败') }
}
async function uploadReference(event) {
  const file = event.target.files?.[0]
  if (!file) return
  await action(async () => {
    await save()
    const { data } = await labsAPI.uploadReference(props.kind, props.entryId, file)
    config.value.reference_artifact_id = data.id
    if (data.validation_run_id) {
      referenceRun.value = { id: data.validation_run_id, kind: 'artifact_validate', status: 'queued' }
      referencePolls = 0
      await pollReference()
    }
    app.showToast('参考成果已上传，校验通过后可试跑', 'success')
  })
  event.target.value = ''
}

// ── load / save / publish ─────────────────────────────────────
function resetState() {
  loading.value = true
  loaded.value = false
  error.value = ''
  disabledLab.value = false
  assessment.value = null
  published.value = null
  lastPublished.value = null
  baseline.value = null
  baselineError.value = ''
  publishResult.value = null
  clearBaselineTimer()
  baselinePolls = 0
  wizardConflict.value = null
  wizardConflictStatus.value = ''
  wizardPending.value = false
  step.value = 0
}
async function load() {
  const generation = ++loadGeneration
  resetState()
  restoringWizard.value = true
  try {
    await fetchEnvOptions()
    if (generation !== loadGeneration) return
    let data
    try {
      data = (await labsAPI.getAssessment(...entryArgs())).data
    } catch (cause) {
      if (props.wizard && cause?.response?.status === 503 && JSON.stringify(cause.response.data).includes('LAB_DISABLED')) {
        disabledLab.value = true
        data = {}
      } else {
        throw cause
      }
    }
    if (generation !== loadGeneration) return
    let progress = null
    if (props.wizard) {
      progress = (await labsAPI.wizard(props.kind, props.entryId)).data
      if (generation !== loadGeneration) return
    }
    lastPublished.value = data.published || null
    const current = progress?.current ?? null
    const matchesCurrent = data.published && (current == null || data.published.template_version_id === current)
    published.value = data.published && matchesCurrent ? data.published : null
    assessment.value = data.draft || published.value
    emit('configured', Boolean(assessment.value))
    base.value = current ?? 0
    if (props.wizard && progress) {
      wizardRevision.value = progress.revision ?? 0
      restoreState(progress)
      if (disabledLab.value) mode.value = 'manual'
    } else {
      config.value = normalizeConfig(assessment.value?.config, props.environmentId)
      mode.value = published.value ? 'auto' : 'auto'
    }
    await appendHistoricalEnvironment(config.value.environment_version_id)
    savedConfig.value = configSignature(config.value)
    savedTemplateSignature.value = props.templateSignature
    previousSnapshot.value = snapshotString()
    savedAt.value = new Date()
    loaded.value = true
    if (props.focusPublishing) step.value = steps.value.length - 1
    else if (Number.isInteger(props.initialStep) && props.initialStep != null) step.value = Math.min(Math.max(0, props.initialStep), steps.value.length - 1)
    if (props.kind === 'module') void loadOfferings()
    if (assessment.value?.validation_run_id) await loadBaseline()
  } catch (cause) {
    if (generation === loadGeneration) loadingError.value = errorMessage(cause, '实验评测设置加载失败')
    if (generation === loadGeneration) error.value = errorMessage(cause, '实验评测设置加载失败')
  } finally {
    if (generation === loadGeneration) {
      restoringWizard.value = false
      loading.value = false
    }
  }
}
function applyRubric(source) {
  replaceRubric.value = null
  if (source === 'ai') return generate()
  config.value.criteria = builtinCriteria(config.value.task_type)
  config.value.confirmed = false
}
const replaceRubric = ref(null)
function changeRubric(source) {
  if (config.value.criteria.length) replaceRubric.value = source
  else applyRubric(source)
}
async function generate() {
  await action(async () => {
    const { data } = await labsAPI.generateRubric(props.kind, props.entryId, { ...config.value, criteria: [] })
    config.value.criteria = data.criteria
    config.value.confirmed = false
    app.showToast('量表已生成，请逐项检查并编辑判据', 'success')
  })
}
const showImport = ref(false)
async function importStarter() {
  await action(async () => {
    const { data } = await labsAPI.starter(config.value.task_type)
    const environment = config.value.environment_version_id
    config.value = normalizeConfig({ ...defaultConfig(config.value.task_type), ...data.config, environment_version_id: environment }, environment)
    emit('import-starter', data.cells)
    showImport.value = false
    app.showToast('教学模板已载入，请完善任务标准并保存', 'success')
  })
}
const showDatasetPanel = ref(false)
const notebookDataOpened = ref(false)
function toggleDatasetPanel() {
  showDatasetPanel.value = !showDatasetPanel.value
  if (showDatasetPanel.value) notebookDataOpened.value = true
}
const reportCells = computed(() => props.cells.filter((cell) => cell.type === 'markdown' && cell.student_editable === true))
const firstMarkdownCell = computed(() => props.cells.find((cell) => cell.type === 'markdown' && cell.student_editable !== true) || null)

async function action(fn) {
  if (actionBusy.value) return
  actionBusy.value = true
  error.value = ''
  try { await fn() } catch (cause) {
    error.value = errorMessage(cause)
    app.showToast(error.value, 'error')
  } finally { actionBusy.value = false }
}
async function saveFromStageEditor() {
  await save()
  return true
}
async function save() {
  if (rubricResult.value.errors.length) {
    const first = rubricResult.value.errors[0]
    await locateRubricError(first)
    throw new Error(first.message)
  }
  if (resourceErrors.value.length) {
    if (!auto.value) {
      // Manual scoring does not use automatic resource budgets; only a selected unavailable environment is blocking.
    } else {
      const first = resourceErrors.value[0]
      if (String(first.scope).startsWith('environment')) step.value = 1
      throw new Error(first.message)
    }
  }
  if (!await flushWizard()) throw new Error(wizardConflictStatus.value || '请先解决向导草稿保存问题')
  applyEnvironment()
  await nextTick()
  if (props.templateDirty) {
    const ok = await props.saveTemplate()
    if (ok === false) throw new Error('请先解决 Notebook 保存冲突')
    await nextTick()
  }
  const needsSave = needsAssessmentSave({
    assessment: assessment.value, configDirty: dirty.value, templateSignature: props.templateSignature,
    savedTemplateSignature: savedTemplateSignature.value, templateDirty: props.templateDirty,
  })
  if (!needsSave) return
  const sentSignature = configSignature(config.value)
  const sentTemplateSignature = props.templateSignature
  const { data } = await labsAPI.saveAssessment(props.kind, props.entryId, config.value, ...(props.offeringId ? [props.offeringId] : []))
  assessment.value = data
  emit('configured', true)
  if (configSignature(config.value) === sentSignature) {
    config.value = normalizeConfig(data.config, props.environmentId)
  }
  savedConfig.value = configSignature(data.config || config.value)
  savedTemplateSignature.value = sentTemplateSignature
  previousSnapshot.value = snapshotString()
  savedAt.value = new Date()
}
async function saveDraftClicked() {
  await action(async () => {
    if (!auto.value) {
      if (!await flushWizard()) throw new Error(wizardConflictStatus.value || '请先解决向导草稿保存问题')
      applyEnvironment()
      app.showToast('向导草稿已保存', 'success')
      return
    }
    await save()
    app.showToast('实验配置草稿已保存', 'success')
  })
}
function copyLogs() {
  const text = baselineLogs.value || ''
  if (!text) return
  try {
    Promise.resolve(navigator.clipboard?.writeText(text)).catch(() => {})
  } catch { /* clipboard may be unavailable in an insecure context */ }
  app.showToast('日志已复制', 'success')
}
// ── stage editor helpers ──────────────────────────────────────
const showStageEditor = ref(false)
const previewPassedCount = ref(0)
const studentPreview = computed(() => studentStagePreview(config.value.progression, previewPassedCount.value))
const stageSummary = computed(() => stageRows(config.value.progression, props.cells))
const mappedReferenceStages = computed(() => {
  const stages = config.value.progression?.stages || []
  const mapped = new Set((config.value.progression?.reference?.cell_map || []).filter((entry) => (entry.reference_cell_ids || []).length).map((entry) => entry.stage_id))
  return stages.filter((stage) => mapped.has(stage.id)).length
})
const referenceStatusLabel = computed(() => {
  const status = config.value.progression?.reference?.status
  return ({ pending: '待生成参考配对', needs_review: '参考配对待教师确认', matched: '参考配对已确认', failed: '参考配对失败' })[status] || '未生成参考配对'
})
function locateStageEditor() {
  showStageEditor.value = true
  nextTick(() => document.getElementById('stage-editor-anchor')?.scrollIntoView?.({ block: 'start', behavior: 'smooth' }))
}
function onOpenStageFromRow() {
  locateStageEditor()
  nextTick(() => document.getElementById('stage-editor-anchor')?.querySelector('summary, button, select, input')?.focus?.())
}
async function syncImportedReference() {
  if (readingReference.value) return
  readingReference.value = true
  referenceError.value = ''
  try {
    const { data } = await labsAPI.getAssessment(...entryArgs())
    if (disposed) return
    const draft = data.draft
    const reference = normalizeProgression(draft?.config?.progression)?.reference
    if (!draft || draft.id !== assessment.value?.id || !draft.config.reference_cells?.length || !reference) {
      throw new Error('评测草稿已变化，请核对参考实现。')
    }
    assessment.value = draft
    config.value.reference_cells = clone(draft.config.reference_cells)
    config.value.progression.reference = reference
    clearTimeout(baselineTimer)
    baseline.value = null
    savedConfig.value = configSignature(config.value)
    previousSnapshot.value = snapshotString()
    if (props.wizard && !await flushWizard()) return
    return reference
  } catch (cause) {
    if (!disposed) referenceError.value = errorMessage(cause, '参考实现读取失败')
  } finally {
    readingReference.value = false
  }
}

// ── scoring error locator / jumps ─────────────────────────────
const rubricEditor = ref(null)
const rubricTotalEl = ref(null)
const checkScriptEl = ref(null)
async function locateRubricError(err) {
  if (!err) return
  if (auto.value && step.value !== 2) step.value = 2
  await nextTick()
  if (err.index >= 0) {
    await rubricEditor.value?.focusItem(err.index)
  } else if (err.field === 'check_script') {
    step.value = steps.value.length - 1
    await nextTick()
    checkScriptEl.value?.scrollIntoView?.({ block: 'center', behavior: 'smooth' })
    checkScriptEl.value?.focus?.()
  } else {
    rubricTotalEl.value?.scrollIntoView?.({ block: 'center', behavior: 'smooth' })
    rubricTotalEl.value?.focus?.()
  }
}
function locateResourceError(err) {
  if (auto.value) step.value = 1
  nextTick(() => {
    const field = document.getElementById(`env-field-${err.scope}-${err.field}`) || document.getElementById('env-select')
    field?.scrollIntoView?.({ block: 'center', behavior: 'smooth' })
    field?.focus?.()
  })
}
async function goStep(index) {
  step.value = index
  await nextTick()
}

// ── publish flow ──────────────────────────────────────────────
const showPublishConfirm = ref(false)
const publishBusy = ref(false)
function openPublishConfirm() {
  if (!canPublish.value) return
  showPublishConfirm.value = true
}
async function publishNow() {
  if (publishBusy.value) return
  publishBusy.value = true
  error.value = ''
  try {
    if (dirty.value) await save()
    if (!auto.value) return
    const params = { expected_base: base.value, expected_hash: assessment.value?.config_hash }
    const res = props.wizard
      ? await labsAPI.publish(props.kind, props.entryId, props.offeringId || null, params)
      : await labsAPI.publish(...entryArgs())
    const raw = res.data
    const result = Array.isArray(raw) ? raw[0] : (raw && Array.isArray(raw.items) ? raw.items[0] : raw)
    if (!result || result.id == null) throw new Error('发布响应缺少评测版本记录，请刷新核对发布状态后再决定是否重试')
    published.value = result
    lastPublished.value = result
    assessment.value = result
    if (result.template_version_id != null) base.value = result.template_version_id
    savedConfig.value = configSignature(config.value)
    savedTemplateSignature.value = props.templateSignature
    emit('configured', true)
    showPublishConfirm.value = false
    publishResult.value = result
    savedAt.value = new Date()
    clearTimeout(wizardTimer)
    await flushWizard(true)
    if (props.kind === 'module') await loadOfferings()
    emit('published', result)
    app.showToast(`实验评测第 ${result.version ?? result.first?.version ?? ''} 版已发布`, 'success')
  } catch (cause) {
    const detail = cause?.response?.data?.detail
    const code = detail?.code
    error.value = errorMessage(cause)
    showPublishConfirm.value = false
    if (['LAB_VERSION_CHANGED', 'LAB_TEMPLATE_CHANGED', 'LAB_BASELINE_REQUIRED'].includes(code)) {
      await refreshAssessmentState()
      try { savedConfig.value = configSignature(config.value) } catch { /* keep */ }
      error.value = `${detail?.message || error.value}（请核对当前草稿后重试）`
    }
    app.showToast(error.value, 'error')
  } finally {
    publishBusy.value = false
  }
}

// ── close / guard ─────────────────────────────────────────────
const showDiscard = ref(false)
let discarded = false
function discard() {
  discarded = true
  clearTimeout(wizardTimer)
  clearBaselineTimer()
  emit('pending', false)
}
async function close() {
  if (busy.value) return false
  if (!loaded.value || discarded) return true
  if (wizardConflict.value) { showDiscard.value = true; return false }
  if (!await flushWizard()) {
    if (!wizardConflict.value) { showDiscard.value = true; return false }
    return false
  }
  applyEnvironment()
  emit('pending', false)
  return true
}
async function manual() {
  if (await close()) emit('manual', base.value, flushWizard)
}
function confirmDiscard() {
  showDiscard.value = false
  discard()
  emit('finished')
}

watch(() => [props.focusPublishing, loading.value], async ([signal, isLoading]) => {
  if (!signal || isLoading || !loaded.value) return
  await nextTick()
  step.value = steps.value.length - 1
})

onMounted(() => {
  document.addEventListener('visibilitychange', onVisibilityChange)
  void load()
})
onBeforeUnmount(() => {
  clearTimeout(wizardTimer)
  clearBaselineTimer()
  clearTimeout(referenceTimer)
  document.removeEventListener('visibilitychange', onVisibilityChange)
  if (loaded.value && !discarded && !wizardConflict.value && snapshotString() !== previousSnapshot.value) {
    void flushWizard()
  }
  disposed = true
  emit('pending', false)
})
defineExpose({ close, flushWizard, load })
</script>

<template>
  <div class="exp-wizard exam-a01" aria-label="实验设置向导">
    <div class="wizard-loading" v-if="loading" role="status">正在加载实验设置…</div>
    <div class="wizard-fatal" v-else-if="error && !loaded" role="alert">
      <div class="wizard-alert is-danger">{{ error }}</div>
      <div class="wizard-banner-actions">
        <button type="button" class="wizard-btn" @click="load">重新加载</button>
        <button type="button" class="wizard-btn" @click="emit('close')">返回正文</button>
      </div>
    </div>
    <div v-else class="wizard-shell" :class="{ 'is-side-open': sideOpen }">
      <button v-if="sideOpen" type="button" class="wizard-side-scrim" aria-label="关闭实验设置目录" @click="sideOpen = false"></button>
      <aside class="wizard-side" aria-label="实验设置步骤">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px">
          <h2 class="wizard-side-title">实验设置</h2>
          <button type="button" class="wizard-side-close" aria-label="收起实验设置目录" @click="sideOpen = false">✕</button>
        </div>
        <nav class="wizard-nav" aria-label="实验设置步骤">
          <button
            v-for="(label, i) in steps" :key="label" type="button" class="wizard-nav-btn"
            :aria-current="step === i ? 'step' : undefined" :disabled="busy" @click="goStep(i); sideOpen = false"
          ><span class="nav-num">{{ i + 1 }}</span><span>{{ label }}</span></button>
        </nav>
        <div class="wizard-draft">
          <strong>当前草稿</strong>
          <p>实验模板{{ draftRevision != null ? ` r${draftRevision}` : '' }}，未影响已开班班级。</p>
          <p v-if="published">已发布自动评测：第 {{ published.version }} 版</p>
          <p v-else-if="lastPublished">历史发布评测：第 {{ lastPublished.version }} 版（当前模板已更新）</p>
        </div>
      </aside>
      <div class="wizard-main">
        <header class="wizard-header">
          <div class="wizard-heading">
            <button type="button" class="wizard-mobile-bar" @click="sideOpen = true">☰ 实验设置目录</button>
            <button type="button" class="wizard-back" @click="emit('close')">← 返回正文</button>
            <h1 class="wizard-title">{{ title || '实验设置' }}</h1>
            <p class="wizard-crumbs"><span>实验设置</span><span>/</span><span>第 {{ step + 1 }} 步，共 {{ steps.length }} 步</span></p>
          </div>
          <div class="wizard-header-actions">
            <button type="button" class="wizard-btn" :disabled="busy" @click="emit('close')">返回正文</button>
            <button type="button" class="wizard-btn" :disabled="busy" @click="saveDraftClicked">保存草稿</button>
          </div>
        </header>
        <div v-if="disabledLab && auto" class="wizard-fatal" role="alert">
          <div class="wizard-alert is-warning">自动评测服务暂不可用，请改用人工评分；已有输入仍保留。</div>
        </div>
        <div v-if="wizardConflictStatus" class="wizard-fatal" role="alert">
          <div class="wizard-alert is-warning">{{ wizardConflictStatus }}</div>
          <div v-if="wizardConflict" class="wizard-banner-actions">
            <button type="button" class="wizard-btn wizard-btn-sm" @click="resolveWizardConflict(true)">载入服务器草稿</button>
            <button type="button" class="wizard-btn wizard-btn-sm" @click="resolveWizardConflict(false)">确认以当前输入更新草稿</button>
          </div>
        </div>
        <div v-if="referenceError" class="wizard-fatal" role="alert">
          <div class="wizard-alert is-danger">参考 Notebook 已导入，但未能同步到当前向导：{{ referenceError }}</div>
          <div class="wizard-banner-actions"><button type="button" class="wizard-btn wizard-btn-sm" :disabled="busy" @click="syncImportedReference">重新读取参考实现</button></div>
        </div>
        <div v-if="error && loaded" class="wizard-fatal" role="alert">
          <div class="wizard-alert is-danger">{{ error }}</div>
        </div>

        <div v-if="loaded" class="wizard-body">
          <div class="wizard-content">
            <!-- ── Step 1 实验任务 ── -->
            <section v-if="step === 0" aria-label="实验任务">
              <h2 class="wizard-section-title">实验任务</h2>
              <div class="wizard-form">
                <div class="wizard-grid">
                  <label class="wizard-field">
                    <span>实验类型</span>
                    <select :value="config.task_type" :disabled="Boolean(offeringId)" aria-label="实验类型" @change="config.task_type = $event.target.value; applyTaskChange()">
                      <option v-for="(label, key) in taskLabels" :key="key" :value="key">{{ label }}</option>
                    </select>
                  </label>
                  <label class="wizard-field">
                    <span>学习方式</span>
                    <select v-model="config.teaching_mode" aria-label="学习方式">
                      <option value="guided">引导式 · 补全代码</option>
                      <option value="open">开放式 · 自主设计</option>
                    </select>
                  </label>
                </div>
                <label class="wizard-field">
                  <span>任务与预期结果</span>
                  <textarea v-model="config.requirements" rows="4" maxlength="12000" aria-label="任务与预期结果" placeholder="例如：实现 CNN，对比两种学习率，解释训练集与验证集表现的差异。说明允许使用的算法、禁止事项及要回答的问题。" />
                </label>
                <p class="wizard-help">这里的任务说明与正文中“学生可填写”的实验报告会展示给学生。</p>
                <div class="wizard-row">
                  <div>
                    <strong>教学数据</strong>
                    <small v-if="config.task_type === 'notebook'">当前使用 Notebook 内置数据{{ config.dataset_id ? ` · 数据集 #${config.dataset_id}` : '' }}</small>
                    <small v-else>模型实验数据集：{{ config.dataset_id ? `数据集 #${config.dataset_id}` : '尚未选择' }}</small>
                  </div>
                  <button type="button" class="wizard-btn-text" :aria-expanded="showDatasetPanel" @click="toggleDatasetPanel">{{ showDatasetPanel ? '收起数据集' : (config.dataset_id ? '更换数据集' : '添加数据集') }}</button>
                </div>
                <div v-if="showDatasetPanel && !offeringId" class="wizard-side-summary">
                  <template v-if="config.task_type === 'notebook'">
                    <p class="wizard-help" style="margin-bottom:10px">Notebook 教学数据（/course 只读，/work 可写）</p>
                    <NotebookDatasetPanel v-if="notebookDataOpened" v-model="config.dataset_id" :cells="cells" :disabled="busy" @apply-source="emit('apply-cell-source', $event)" />
                  </template>
                  <LabDatasetPicker v-else v-model="config.dataset_id" :task-type="config.task_type" />
                </div>
                <div v-if="!offeringId" class="wizard-inline-actions">
                  <button type="button" class="wizard-btn wizard-btn-sm" :disabled="busy" @click="showImport = true">使用内置教学模板</button>
                </div>
                <div class="wizard-side-summary">
                  <strong>学生可见内容</strong>
                  <p style="margin-top:6px"><b>任务说明：</b>{{ config.requirements?.trim() || '尚未填写任务与预期结果；学生将只看到 Notebook 正文。' }}</p>
                  <div v-if="reportCells.length" style="margin-top:10px">
                    <b style="font-size:12px">实验报告</b>
                    <div v-for="cell in reportCells" :key="cell.id" class="wizard-row" style="border-top:0;min-height:0;padding:4px 0">
                      <small>{{ cell.id }}</small>
                      <button type="button" class="wizard-btn-text" @click="emit('locate-cell', cell.id)">定位到正文</button>
                    </div>
                  </div>
                  <p v-else style="margin-top:8px">尚未设置实验报告：请在 Notebook 的 Markdown 内容块开启“学生填写”。</p>
                </div>
              </div>
            </section>

            <!-- ── Step 2 运行环境 ── -->
            <section v-if="step === 1" aria-label="运行环境">
              <h2 class="wizard-section-title">运行环境</h2>
              <p class="wizard-lead">本次参考试跑与正式评测使用相同的 CPU 评测环境；环境档位仅由服务端可用版本提供。</p>
              <div class="wizard-form">
                <div class="wizard-field">
                  <label for="env-select">教学环境</label>
                  <select id="env-select" class="wizard-select" aria-label="教学环境" :value="config.environment_version_id ?? ''" :disabled="envLoading || busy" @change="config.environment_version_id = $event.target.value ? Number($event.target.value) : null; onEnvironmentChange()">
                    <option value="">{{ envLoading ? '正在加载可用环境…' : (envOptions.length ? '请选择运行环境' : '暂无可用环境档位') }}</option>
                    <option v-for="env in envOptions" :key="env.environment_version_id" :value="env.environment_version_id" :disabled="Boolean(env.historical) && Number(env.environment_version_id) !== Number(selectedEnvId)">{{ envLabel(env) }}</option>
                  </select>
                  <p v-if="envLoading" class="wizard-help" role="status">正在加载服务端可用环境档位…</p>
                  <p v-else-if="envLoadError" class="wizard-error" role="alert">运行环境列表加载失败，请重试。<button type="button" class="wizard-btn-text" @click="fetchEnvOptions">重新加载环境</button></p>
                  <p v-else-if="!envOptions.length" class="wizard-error" role="alert">环境缺失：当前没有可用的运行环境档位，请联系管理员发布环境后再配置。</p>
                </div>
                <slot name="imports" />
                <div v-if="auto" class="wizard-grid">
                  <label class="wizard-field">
                    <span>正式提交次数</span>
                    <input v-model.number="config.max_submissions" type="number" min="1" max="100" required aria-label="正式提交次数" />
                  </label>
                  <label class="wizard-field">
                    <span>最终成绩</span>
                    <select v-model="config.grade_selection" aria-label="最终成绩">
                      <option value="highest">取同一标准下的最高分</option>
                      <option value="latest">取最后一次成绩</option>
                    </select>
                  </label>
                </div>
                <div v-if="auto" class="wizard-form" style="gap:8px">
                  <label class="wizard-check"><input v-model="config.require_platform_training" type="checkbox" @change="config.require_platform_training && (config.allow_external = false)" /> <span>必须在平台完成训练</span></label>
                  <label class="wizard-check" :class="{ 'is-disabled': config.require_platform_training }"><input v-model="config.allow_external" type="checkbox" :disabled="config.require_platform_training" /> <span>允许上传外部训练成果（外部训练成果{{ config.allow_external ? '已开启上传' : '未开启上传' }}）</span></label>
                </div>
                <details v-if="auto" class="wizard-details" open>
                  <summary>
                    <span>训练与评测资源<small>CPU 训练、评测时限、内存与 GPU 选项；高级资源规则即时校验</small></span>
                  </summary>
                  <div class="wizard-details-body">
                    <h3 style="margin:0 0 8px;font-size:14px">后台训练预算</h3>
                    <div class="wizard-grid" aria-label="后台训练预算">
                      <label class="wizard-field"><span>CPU 核数</span><input id="env-field-resources-cpus" v-model.number="config.resources.cpus" type="number" min="0.25" max="64" step="0.25" aria-label="训练 CPU 核数" /></label>
                      <label class="wizard-field"><span>内存（MiB）</span><input id="env-field-resources-memory_mb" v-model.number="config.resources.memory_mb" type="number" min="256" max="262144" aria-label="训练内存（MiB）" /></label>
                      <label class="wizard-field"><span>时间上限（秒）</span><input id="env-field-resources-timeout_seconds" v-model.number="config.resources.timeout_seconds" type="number" min="10" max="86400" aria-label="训练时间上限（秒）" /></label>
                      <label class="wizard-field"><span>成果空间（MiB）</span><input id="env-field-resources-disk_mb" v-model.number="config.resources.disk_mb" type="number" min="64" max="102400" aria-label="训练成果空间（MiB）" /></label>
                    </div>
                    <h3 style="margin:16px 0 8px;font-size:14px">独立评测预算</h3>
                    <div class="wizard-grid" aria-label="独立评测预算">
                      <label class="wizard-field"><span>CPU 核数</span><input id="env-field-evaluation_resources-cpus" v-model.number="config.evaluation_resources.cpus" type="number" min="0.25" max="64" step="0.25" aria-label="评测 CPU 核数" /></label>
                      <label class="wizard-field"><span>内存（MiB）</span><input id="env-field-evaluation_resources-memory_mb" v-model.number="config.evaluation_resources.memory_mb" type="number" min="256" max="262144" aria-label="评测内存（MiB）" /></label>
                      <label class="wizard-field"><span>时间上限（秒）</span><input id="env-field-evaluation_resources-timeout_seconds" v-model.number="config.evaluation_resources.timeout_seconds" type="number" min="10" max="86400" aria-label="评测时间上限（秒）" /></label>
                      <label class="wizard-field"><span>空间（MiB）</span><input id="env-field-evaluation_resources-disk_mb" v-model.number="config.evaluation_resources.disk_mb" type="number" min="64" max="102400" aria-label="评测空间（MiB）" /></label>
                    </div>
                    <ul v-if="resourceErrors.filter(e => e.scope !== 'environment').length" class="wizard-error-list" role="alert" style="margin-top:12px">
                      <li v-for="(item, i) in resourceErrors.filter(e => e.scope !== 'environment')" :key="i">
                        <button type="button" class="wizard-error-btn" @click="locateResourceError(item)">{{ item.message }}</button>
                      </li>
                    </ul>
                  </div>
                </details>
                <div v-if="!offeringId" class="wizard-details">
                  <div class="wizard-row" style="border-top:0">
                    <strong>GPU 训练（选配）</strong>
                    <button v-if="config.gpu_environment_version_id" type="button" class="wizard-btn-text" @click="config.gpu_environment_version_id = null">停用本实验 GPU 训练</button>
                  </div>
                  <label class="wizard-field">
                    <span>GPU 训练环境</span>
                    <select v-model="config.gpu_environment_version_id" aria-label="GPU 训练环境">
                      <option :value="null">不启用 GPU 训练</option>
                      <option v-for="env in envOptions" :key="`gpu-${env.environment_version_id}`" :value="env.environment_version_id">{{ envLabel(env) }}</option>
                    </select>
                  </label>
                  <p class="wizard-help">需管理员启用 GPU 并验证环境；正式评分统一在 CPU 上进行。</p>
                </div>
                <ul v-if="auto && resourceErrors.length" class="wizard-error-list" role="alert" aria-label="环境与资源校验">
                  <li v-for="(item, i) in resourceErrors" :key="`res-${i}`"><button type="button" class="wizard-error-btn" @click="locateResourceError(item)">{{ item.message }}</button></li>
                </ul>
                <div v-if="auto && !resourceErrors.length && envLoaded && !envLoading" class="wizard-alert">资源规则校验通过{{ selectedEnv && selectedEnv.minimum_memory_mb ? `：训练与评测内存均不低于环境最低要求 ${selectedEnv.minimum_memory_mb} MiB` : '' }}。</div>
              </div>
            </section>

            <!-- ── Step 3 评分标准 ── -->
            <section v-if="step === 2 && auto" aria-label="评分标准">
              <h2 class="wizard-section-title">评分标准</h2>
              <p class="wizard-lead">评分项名称与分数可对学生公开。检查脚本仅教师可见。</p>
              <div class="wizard-form">
                <div class="wizard-inline-actions">
                  <button type="button" class="wizard-btn wizard-btn-sm" :disabled="busy || Boolean(offeringId) || !config.requirements.trim()" @click="changeRubric('ai')">AI 生成量表</button>
                  <button type="button" class="wizard-btn wizard-btn-sm" :disabled="busy" @click="changeRubric('builtin')">使用内置量表</button>
                </div>
                <div v-if="config.task_type !== 'notebook'" class="wizard-grid is-three">
                  <label class="wizard-field">
                    <span>客观指标</span>
                    <select v-model="config.metric" aria-label="客观指标">
                      <template v-if="config.task_type === 'tabular_regression'"><option value="rmse">RMSE</option><option value="mae">MAE</option></template>
                      <template v-else><option value="macro_f1">Macro-F1</option><option value="accuracy">准确率</option></template>
                    </select>
                  </label>
                  <label class="wizard-field"><span>零分基线</span><input v-model.number="config.zero_baseline" type="number" step="any" aria-label="零分基线" /></label>
                  <label class="wizard-field"><span>满分目标</span><input v-model.number="config.full_target" type="number" step="any" aria-label="满分目标" /></label>
                </div>
                <ExperimentRubricEditor ref="rubricEditor" v-model="config.criteria" :errors="rubricResult.errors" />
                <div id="rubric-total" ref="rubricTotalEl" tabindex="-1" aria-label="评分总分校验" style="outline:none">
                  <ul v-if="rubricResult.errors.length" class="wizard-error-list" role="alert">
                    <li v-for="(item, i) in rubricResult.errors" :key="`rub-${i}`">
                      <button type="button" class="wizard-error-btn" @click="locateRubricError(item)">{{ item.message }}</button>
                    </li>
                  </ul>
                </div>
                <div class="wizard-side-summary" style="padding:16px 2px;border-width:1px 0 0;background:transparent">
                  <p class="wizard-help" style="margin-bottom:10px">从稳定的单元格编号选择检查位置。</p>
                  <LabCellCheckEditor class="wizard-embedded-editor" v-model="config" :cells="cells" :kind="kind" :entry-id="entryId" />
                </div>
                <div v-if="config.criteria.some(c => c.source === 'efficiency')" class="wizard-side-summary">
                  <strong>程序运行效率</strong>
                  <p style="margin:6px 0 10px">统一 CPU 环境，三次干净重放或整批推理取中位数；排队、容器准备和文件复制不计时。排行榜只展示，名次不参与评分。</p>
                  <div class="wizard-grid">
                    <label class="wizard-field"><span>满分耗时（秒）</span><input v-model.number="config.efficiency_full_seconds" type="number" min="0.001" step="any" aria-label="效率满分耗时（秒）" /></label>
                    <label class="wizard-field"><span>零分耗时（秒）</span><input v-model.number="config.efficiency_zero_seconds" type="number" min="0.001" step="any" aria-label="效率零分耗时（秒）" /></label>
                  </div>
                </div>
              </div>
            </section>

            <!-- ── Step 4 分关设置 ── -->
            <section v-if="step === 3 && auto" aria-label="分关设置">
              <h2 class="wizard-section-title">分关设置</h2>
              <p class="wizard-lead">教师圈选连续单元格组成关卡；学生按顺序运行，每关代码格成功后由服务端自动发起程序检查。缺失、重复与循环依赖会在试跑/发布前提示。</p>
              <template v-if="config.task_type === 'notebook'">
                <div class="wizard-inline-actions" style="justify-content:space-between;margin-bottom:8px">
                  <strong style="font-size:14px">按顺序开放关卡</strong>
                  <span class="wizard-pill" :class="config.progression ? 'is-ok' : ''">{{ config.progression ? '已开启' : '未开启' }}</span>
                </div>
                <div v-if="stageSummary.length" class="ta-table-wrap">
                  <table class="stage-table" aria-label="关卡依赖与参考格配对">
                    <thead><tr><th>关卡</th><th>对应代码格</th><th>依赖关系</th><th>参考配对</th><th>操作</th></tr></thead>
                    <tbody>
                      <tr v-for="row in stageSummary" :key="row.id || row.index">
                        <td><span class="stage-title"><span class="stage-index">{{ row.number }}</span>{{ row.title }}</span><small v-if="!row.required" class="wizard-help">选做关</small></td>
                        <td>{{ row.cellText }}</td>
                        <td>{{ row.dependencyText }}</td>
                        <td><span class="wizard-pill" :class="row.referenceMapped ? 'is-ok' : 'is-warn'">{{ row.referenceText }}</span></td>
                        <td><button type="button" class="wizard-btn-text" @click="onOpenStageFromRow">编辑</button></td>
                      </tr>
                    </tbody>
                  </table>
                </div>
                <div v-else class="wizard-side-summary" style="margin-bottom:10px"><p>尚未启用分关学习。可在下方开启并创建关卡；未启用时学生完成整份 Notebook 后统一提交。</p></div>
                <div v-if="progressionIssues.issues.length" class="wizard-alert" :class="progressionIssues.errors.length ? 'is-danger' : 'is-warning'" role="alert" style="margin-bottom:10px">
                  <template v-if="progressionIssues.errors.length">分关配置有 {{ progressionIssues.errors.length }} 项需要修复的问题，修复前不能参考试跑或发布；草稿仍可保存。</template>
                  <template v-else>分关配置有 {{ progressionIssues.warnings.length }} 项提醒，建议核对后再发布。</template>
                  <div v-if="progressionIssues.cycles.length" style="margin-top:6px"><strong>循环引用：</strong>{{ progressionIssues.cycles.join('；') }}</div>
                  <div v-if="progressionIssues.duplicated.length" style="margin-top:6px"><strong>重复引用：</strong>{{ progressionIssues.duplicated.join('；') }}</div>
                  <div v-if="progressionIssues.missing.length" style="margin-top:6px"><strong>缺失映射：</strong>{{ progressionIssues.missing.join('；') }}</div>
                  <ul class="wizard-error-list" style="margin-top:8px">
                    <li v-for="(issue, i) in progressionIssues.errors.slice(0, 8)" :key="`stage-err-${i}`"><span>{{ issue.message }}</span></li>
                  </ul>
                </div>
                <div v-else-if="config.progression" class="wizard-alert" style="margin-bottom:10px">关卡映射与依赖检查通过。</div>
                <div class="wizard-inline-actions" style="margin-bottom:10px">
                  <button type="button" class="wizard-btn-text" @click="locateStageEditor">检查配对 / 学生状态预览</button>
                  <span class="wizard-help">参考配对：{{ referenceStatusLabel }}（已配对 {{ mappedReferenceStages }} / {{ stageSummary.length }} 关）</span>
                </div>
                <div id="stage-editor-anchor" class="wizard-embedded-editor">
                  <StageProgressionEditor
                    v-if="config.task_type === 'notebook'"
                    v-model:progression="config.progression"
                    :cells="cells" :kind="kind" :entry-id="entryId" :offering-id="offeringId"
                    :baseline-stages="baselineStages" :requirements="config.requirements"
                    :save-config="saveFromStageEditor" :sync-reference="syncImportedReference"
                    :disabled="busy"
                    @reference-cells="config.reference_cells = $event"
                    @convert-report-cell="emit('convert-report-cell', $event)"
                    @working="stageBusy = $event"
                  />
                </div>
              </template>
              <div v-else class="wizard-side-summary">
                <p>分关学习用于 Notebook 代码实验；当前实验类型继续使用现有评分与提交流程。</p>
                <p v-if="progressionIssues.errors.length" class="wizard-error">{{ progressionIssues.errors.map(issue => issue.message).join('；') }}</p>
              </div>
            </section>

            <!-- ── Last step: confirm & trial / manual confirm ── -->
            <section v-if="(step === 4 && auto) || (step === 2 && !auto)" :aria-label="auto ? '确认与试跑' : '确认发布'">
              <template v-if="auto">
                <h2 class="wizard-section-title">确认与试跑</h2>
                <div class="wizard-form">
                  <label class="wizard-check">
                    <input v-model="config.confirmed" type="checkbox" aria-label="确认评分要求、等级和分值" />
                    <span><strong>评分要求、等级与分值已核对</strong>：我已确认评分要求、等级和分值，可向学生公开</span>
                  </label>
                  <div v-if="progressionIssues.errors.length" class="wizard-alert is-danger">
                    分关配置有 {{ progressionIssues.errors.length }} 项需要修复的问题，修复前不能参考试跑或发布；草稿仍可保存。
                    <div class="wizard-banner-actions"><button type="button" class="wizard-btn wizard-btn-sm" @click="step = 3">修复分关问题</button></div>
                  </div>
                  <div class="wizard-row">
                    <div>
                      <strong>参考实现</strong>
                      <small v-if="config.reference_cells.length">已设置 {{ config.reference_cells.length }} 个参考代码格</small>
                      <small v-else-if="config.gpu_environment_version_id">GPU 训练环境：{{ envDisplay(config.gpu_environment_version_id) }}</small>
                      <small v-else>尚未设置参考实现</small>
                    </div>
                    <div class="wizard-inline-actions">
                      <button type="button" class="wizard-btn wizard-btn-sm" :disabled="busy || Boolean(offeringId)" @click="config.reference_cells = clone(cells)">以当前 Notebook 作为参考作品</button>
                      <button v-if="config.task_type === 'notebook'" type="button" class="wizard-btn-text" @click="step = 3; locateStageEditor()">检查参考配对</button>
                    </div>
                  </div>
                  <label v-if="!offeringId && config.task_type !== 'notebook'" class="wizard-field">
                    <span>上传参考成果 ZIP</span>
                    <input type="file" accept=".zip" aria-label="上传参考成果 ZIP" @change="uploadReference" />
                  </label>
                  <div v-if="config.reference_artifact_id" class="wizard-side-summary">
                    <p>参考成果 #{{ config.reference_artifact_id }}</p>
                    <LabRunCard v-if="referenceRun" :run="referenceRun" />
                    <div class="wizard-inline-actions">
                      <button v-if="referenceRun" type="button" class="wizard-btn wizard-btn-sm" @click="referencePolls = 0; pollReference()">刷新成果校验</button>
                      <button v-if="!offeringId" type="button" class="wizard-btn wizard-btn-sm" @click="config.reference_artifact_id = null; referenceRun = null">取消使用上传成果</button>
                    </div>
                  </div>
                  <p class="wizard-help">参考试跑与正式评分使用同一 CPU 环境，仅用于验证参考实现、数据读取与评分标准；它不会发布评测，也不会影响学生成绩。</p>
                  <details class="wizard-details">
                    <summary>高级：自定义检查脚本</summary>
                    <div class="wizard-details-body">
                      <p class="wizard-help">脚本接收 --evidence-dir 和 --output-dir；从证据目录的 evidence.json 读取 cells 与 metrics。在输出目录生成 checks.json，内容为每个检查项编号对应 {&quot;passed&quot;: true/false, &quot;message&quot;: &quot;检查说明&quot;}，所有检查项必须有结果。</p>
                      <label class="wizard-field">
                        <span>Python 检查脚本</span>
                        <textarea id="check-script-input" ref="checkScriptEl" v-model="config.check_script" rows="7" maxlength="20000" aria-label="Python 检查脚本" placeholder="仅用于配置检查脚本评分项的教师" />
                      </label>
                    </div>
                  </details>

                  <div class="trial-card">
                    <div style="display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px">
                      <h3 style="margin:0;font:600 19px/1.35 var(--ta-title-font)">{{ baseline ? `参考试跑 #${baseline.id}` : '参考试跑' }}</h3>
                      <div v-if="baseline" class="wizard-inline-actions">
                        <span class="wizard-pill" :class="baselineTone">{{ baselineStatusText }}</span>
                        <span v-if="baselineElapsed" class="wizard-help">{{ baselineElapsed }}</span>
                      </div>
                    </div>
                    <p v-if="baseline" class="trial-meta">
                      <span>{{ formatFullClock(baseline.created_at || baseline.started_at || baseline.finished_at) }}</span>
                      <span>{{ baseline.device === 'gpu' ? 'GPU' : 'CPU' }}</span>
                      <span>{{ envDisplay() }}</span>
                    </p>
                    <p v-if="!baseline" class="wizard-help" style="margin:8px 0 12px">尚未发起参考试跑。发起后可离开页面；返回时会按服务器状态重新查询排队、运行中、失败、超时或成功结果，不会重复提交。</p>
                    <template v-if="baseline">
                      <div class="trial-log" :class="{ 'is-expanded': baselineExpanded }">
                        <div class="trial-log-head">
                          <span>试跑日志</span>
                          <button type="button" class="wizard-btn-text" :disabled="!baselineLogs" @click="copyLogs">复制</button>
                        </div>
                        <pre v-if="baselineLogs">{{ baselineLogPreview }}</pre>
                        <p v-else class="wizard-help" style="padding:10px 14px;margin:0">暂无日志，任务开始后会自动刷新。</p>
                      </div>
                    </template>
                    <div class="trial-actions" style="margin-top:12px">
                      <div v-if="baseline" class="wizard-inline-actions">
                        <button type="button" class="wizard-btn-text" :disabled="!baselineLogs" @click="baselineExpanded = !baselineExpanded">{{ baselineExpanded ? '收起完整日志' : '查看完整日志与曲线' }}</button>
                        <button type="button" class="wizard-btn-text" :disabled="baselinePolling" @click="baselinePolls = 1; pollBaseline()">{{ baselinePolling ? '正在查询…' : '刷新状态' }}</button>
                      </div>
                      <button type="button" class="wizard-btn wizard-btn-primary" :disabled="!canRunBaseline" @click="runBaseline">{{ runBaselineLabel }}</button>
                    </div>
                    <template v-if="baseline">
                      <div v-if="isActive(baseline.status)" class="wizard-alert is-info" role="status" style="margin-top:10px">试跑已加入队列，正在等待或运行；可离开页面稍后返回查看，系统会恢复查询当前状态。</div>
                      <div v-else-if="baseline.status === 'failed'" class="wizard-alert is-danger" role="alert" style="margin-top:10px">参考试跑失败：{{ baseline.error_message || baseline.error_code || '请查看日志后重试' }}</div>
                      <div v-else-if="['timed_out', 'cancelled', 'cancel_requested'].includes(baseline.status)" class="wizard-alert is-warning" style="margin-top:10px">参考试跑{{ baseline.status === 'timed_out' ? '已超时' : '已取消' }}，当前配置未被发布；可查看日志后重新试跑。</div>
                      <div v-else-if="['succeeded', 'completed', 'ready'].includes(baseline.status)" class="wizard-alert" :class="validated ? '' : 'is-warning'" role="status" style="margin-top:10px">
                        {{ validated ? '参考试跑通过，可发布当前评测版本。' : '参考试跑已结束，但当前草稿尚未通过校验；请查看日志，按需修正并重新试跑。' }}
                      </div>
                      <details v-if="baselineExpanded" class="wizard-details" open style="margin-top:10px">
                        <summary>参考试跑任务详情<small>由服务端返回的完整日志与指标</small></summary>
                        <div class="wizard-details-body"><LabRunCard :run="baseline" /></div>
                      </details>
                    </template>
                    <div v-if="baselineError" class="wizard-alert is-danger" role="alert" style="margin-top:10px">
                      {{ baselineError }}
                      <div class="wizard-banner-actions"><button type="button" class="wizard-btn wizard-btn-sm" :disabled="baselinePolling" @click="baselinePolls = 1; pollBaseline()">重试查询状态</button></div>
                    </div>
                  </div>
                  <p v-if="auto && !validated && assessment?.validated && (assessment.status === 'draft' || dirty)" class="wizard-help">配置或模板有修改，保存后需要重新试跑。</p>
                  <p v-if="auto && !config.confirmed" class="wizard-error">请先确认评分要求、等级和分值，才能发起参考试跑或发布。</p>
                  <ul v-if="rubricResult.errors.length || resourceErrors.length" class="wizard-error-list" role="alert">
                    <li v-for="(item, i) in rubricResult.errors" :key="`cf-r-${i}`"><button type="button" class="wizard-error-btn" @click="locateRubricError(item)">{{ item.message }}</button></li>
                    <li v-for="(item, i) in resourceErrors" :key="`cf-env-${i}`"><button type="button" class="wizard-error-btn" @click="locateResourceError(item)">{{ item.message }}</button></li>
                  </ul>
                </div>
              </template>
              <template v-else>
                <h2 class="wizard-section-title">确认发布</h2>
                <p class="wizard-lead">当前为人工评分：学生提交后由教师批阅。此模式不启用自动测评、评分标准、分关与参考试跑，发布的是当前 Notebook 实验模板。</p>
                <div class="wizard-form">
                  <div class="wizard-side-summary">
                    <strong>{{ config.requirements?.trim() ? '已填写任务与预期结果' : '尚未填写任务与预期结果' }}</strong>
                    <p>环境：{{ envDisplay() }}；教材模板草稿{{ draftRevision != null ? ` r${draftRevision}` : '' }}。已有班级保持原评分方式；发布新模板后需到对应教学班调整绑定。</p>
                  </div>
                  <p class="wizard-help">点击下方“核对运行参数并发布模板”后打开模板发布确认，填写单格超时与空闲回收并冻结当前 Notebook。自动测评评测版本与班级整班重评不会随模板发布自动执行。</p>
                </div>
              </template>
            </section>
          </div>

          <aside class="wizard-aside" aria-label="向导说明与摘要">
            <!-- Step 1: scoring mode -->
            <template v-if="step === 0">
              <h2>评分方式</h2>
              <label class="mode-option" :class="{ 'is-selected': auto }">
                <input v-model="mode" type="radio" value="auto" :disabled="disabledLab" aria-label="自动测评" />
                <span><strong>自动测评</strong><small>配置评分项，可选分关学习；参考试跑通过后发布评测版本。</small></span>
              </label>
              <label class="mode-option" :class="{ 'is-selected': !auto }">
                <input v-model="mode" type="radio" value="manual" aria-label="人工评分" />
                <span><strong>人工评分</strong><small>教师查看提交时的内容后给分；自动测评与参考实现步骤不适用。</small></span>
              </label>
              <div class="aside-rule"></div>
              <p v-if="!auto">切换为人工评分只改变发布方式，原自动测评配置草稿仍保留在服务器，可随时切回。</p>
              <p v-else>切换为自动测评后，将依次配置运行环境、评分标准、分关与参考试跑；人工评分草稿不会丢失。</p>
              <div v-if="firstMarkdownCell" class="aside-rule"></div>
              <template v-if="firstMarkdownCell">
                <h3>正文任务说明</h3>
                <p style="white-space:pre-wrap">{{ (firstMarkdownCell.source || '').replace(/^#{1,6}\s*/gm, '').slice(0, 180) || '（空）' }}</p>
              </template>
            </template>

            <!-- Step 2: environment explanation -->
            <template v-else-if="step === 1">
              <h2>环境说明</h2>
              <p>本次参考试跑与正式评测使用相同的 CPU 评测环境。</p>
              <template v-if="selectedEnv">
                <div class="wizard-selected-env">
                  <strong>{{ selectedEnv.display_name }} v{{ selectedEnv.version_number }}</strong>
                  <p>Python 版本：{{ selectedEnv.python_version || '未标注' }}</p>
                  <p>最低内存：{{ selectedEnv.minimum_memory_mb ? `${selectedEnv.minimum_memory_mb} MB` : '未标注' }}</p>
                  <p>状态：{{ selectedEnv.missing ? '历史环境信息不可用' : ((selectedEnv.availability && selectedEnv.availability !== 'available') || selectedEnv.installed === false) ? '不可用（未安装）' : '可用' }}</p>
                </div>
                <div class="wizard-row" style="border-top:0"><strong>查看预置包</strong></div>
                <p v-if="envDependenciesNote">{{ envDependenciesNote }}</p>
                <div v-if="envPackageLines.length" class="wizard-packages">
                  <div v-for="line in envPackageLines" :key="line">{{ line }}</div>
                </div>
                <div v-if="(selectedEnv.system_packages || []).length" class="wizard-help" style="margin-top:8px">系统包：{{ selectedEnv.system_packages.map(p => `${p.name}${p.version ? ` ${p.version}` : ''}`).join('、') }}</div>
              </template>
              <p v-else-if="envLoading">正在读取服务端可用环境…</p>
              <div v-else-if="envLoadError" class="wizard-alert is-warning">环境列表加载失败，请重新加载后再选择；这不代表没有可用环境。</div>
              <div v-else class="wizard-alert is-warning">尚未选择运行环境{{ envOptions.length ? '，请从可用档位中选择。' : '；当前未发现服务端发布的可用档位。' }}</div>
              <div class="aside-rule"></div>
              <h3>版本绑定</h3>
              <p>保存新环境后需要重新试跑。历史提交仍使用当时的环境版本；正式评测与参考试跑均重新校验资源下限。</p>
            </template>

            <!-- Step 3: rubric total -->
            <template v-else-if="step === 2">
              <h2>评分总分</h2>
              <p class="rubric-total">{{ rubricResult.total }} <small>/ 100</small></p>
              <div class="rubric-progress" :class="{ 'is-over': rubricResult.total > 100 }"><span :style="{ width: `${Math.min(100, Math.max(0, rubricResult.total))}%` }"></span></div>
              <div v-if="rubricResult.valid" class="wizard-alert">分值合计正确，可以继续设置分关。</div>
              <div v-else class="wizard-alert is-warning">还有 {{ rubricResult.errors.length }} 项需要核对，点击左侧错误可定位到对应评分项；输入会保留。</div>
              <div class="aside-rule"></div>
              <h3>参考解答</h3>
              <p v-if="config.reference_cells.length">已设置 {{ config.reference_cells.length }} 个参考代码格。修改参考解答也需要重新试跑。</p>
              <p v-else>尚未设置参考解答。可在“确认与试跑”中以当前 Notebook 设为参考实现。</p>
              <button type="button" class="wizard-btn-text" @click="step = 4">前往确认与试跑</button>
            </template>

            <!-- Step 4: student preview -->
            <template v-else-if="step === 3">
              <h2>学生视角</h2>
              <template v-if="studentPreview.length">
                <label class="wizard-field" style="margin-bottom:10px">
                  <span>模拟学生已通过关卡数</span>
                  <select v-model.number="previewPassedCount" aria-label="模拟学生已通过关卡数">
                    <option v-for="n in studentPreview.length + 1" :key="n" :value="n - 1">{{ n - 1 }} 关已通过</option>
                  </select>
                </label>
                <ul class="student-preview-list">
                  <li v-for="item in studentPreview" :key="item.id || item.index">
                    <div><strong>第 {{ item.index + 1 }} 关 · {{ item.title }}</strong><small>{{ item.label }}</small></div>
                    <span class="student-state" :class="`is-${item.state === 'program_passed' || item.state === 'teacher_confirmed' ? 'passed' : item.state}`">{{ item.label }}</span>
                  </li>
                </ul>
                <div class="wizard-alert" :class="progressionIssues.errors.length ? 'is-warning' : ''" style="margin-top:12px">
                  {{ progressionIssues.errors.length ? `还有 ${progressionIssues.errors.length} 项分关映射/规则问题，修复前不能试跑或发布。` : '关卡映射与依赖关系有效，学生将按顺序解锁。' }}
                </div>
              </template>
              <p v-else>尚未设置关卡。开启分关后，学生按顺序逐关运行；未开启时学生完成整份 Notebook 后统一提交。</p>
              <div class="aside-rule"></div>
              <h3>参考 Notebook</h3>
              <p>{{ referenceStatusLabel }}；已配对 {{ mappedReferenceStages }} / {{ stageSummary.length }} 关。</p>
              <button type="button" class="wizard-btn wizard-btn-sm" @click="locateStageEditor">检查配对</button>
              <div class="aside-rule"></div>
              <h3>检查规则草稿</h3>
              <p>教师确认试跑后才能发布；映射失效的草稿仍可保存，但会阻止参考试跑与发布。</p>
            </template>

            <!-- Last step: publication summary -->
            <template v-else>
              <h2>本次发布</h2>
              <ul class="publish-summary-list">
                <li><span>内容</span><span>{{ auto ? `草稿${draftRevision != null ? ` r${draftRevision}` : ''}` : '当前 Notebook 模板' }}</span></li>
                <li v-if="auto"><span>评测</span><span>第 {{ nextVersionNumber }} 版</span></li>
                <li v-if="auto"><span>总分</span><span>{{ rubricResult.total }} 分</span></li>
                <li v-if="auto"><span>参考实现</span><span>{{ config.reference_cells.length ? `${config.reference_cells.length} 个代码格` : (config.reference_artifact_id ? `参考成果 #${config.reference_artifact_id}` : '尚未设置') }}</span></li>
                <li v-if="auto"><span>分关</span><span>{{ config.progression ? (config.progression.stages?.length ? `${config.progression.stages.length} 关` : '已开启未建关') : '未启用' }}</span></li>
                <li v-if="auto"><span>环境</span><span>{{ envDisplay() }}</span></li>
                <li v-if="auto"><span>最后试跑</span><span>{{ baseline ? `${formatFullClock(baseline.finished_at || baseline.created_at)}（${baselineStatusText}）` : '尚未试跑' }}</span></li>
              </ul>
              <div v-if="auto && publishBlockers.length" class="wizard-alert is-warning" style="margin-top:12px">
                <strong>发布前还需处理：</strong>
                <ul style="margin:6px 0 0;padding-left:18px">
                  <li v-for="(blocker, i) in publishBlockers" :key="`blocker-${i}`">{{ blocker }}</li>
                </ul>
              </div>
              <div v-if="publishResult" class="wizard-alert publish-result" role="status">
                <strong>第 {{ publishResult.version ?? publishResult.first?.version ?? '' }} 版实验评测已发布</strong>
                <p v-if="publishImpact" style="margin:6px 0 0">{{ publishImpact }}</p>
              </div>
              <div class="aside-rule"></div>
              <h3>已发布版本</h3>
              <p v-if="published">当前生效的自动评测：第 {{ published.version }} 版（已发布）。</p>
              <p v-else-if="lastPublished">历史发布评测：第 {{ lastPublished.version }} 版；当前模板已更新，需要重新试跑并发布。</p>
              <p v-else>尚未发布自动评测版本。</p>
              <template v-if="kind === 'module'">
                <div class="aside-rule"></div>
                <h3>班级使用版本</h3>
                <p v-if="offeringsLoading" role="status">正在核对班级使用情况…</p>
                <div v-else-if="offeringsError" class="wizard-alert is-warning" role="alert">
                  班级使用情况读取失败。
                  <div class="wizard-banner-actions"><button type="button" class="wizard-btn wizard-btn-sm" @click="loadOfferings">重新读取班级</button></div>
                </div>
                <p v-else-if="offeringsLoaded && !offerings.length">尚未安排到教学班。发布后不会自动影响任何班级；需另行到教学班安排与启用。</p>
                <template v-else-if="offeringsLoaded">
                  <ul class="offering-links">
                    <li v-for="offering in offerings" :key="offering.offering_id">
                      <a v-if="offeringRoute(offering)" :href="offeringRoute(offering)" @click.prevent="emit('navigate', offeringRoute(offering))">{{ offeringLabel(offering) }} · {{ offeringVersionText(offering) }}</a>
                      <span v-else>{{ offeringLabel(offering) }} · {{ offeringVersionText(offering) }}</span>
                    </li>
                  </ul>
                  <p style="margin-top:8px">发布新评测不会自动重评或替换已有班级的版本；整班重评是另行动作，请到对应教学班的“教学任务 → 实验评分配置”单独发起。</p>
                </template>
                <p v-else>班级使用版本将在读取后显示。</p>
              </template>
              <p v-else>班级使用版本请在所属课程的教学任务中核对；发布评测与整班重评分开执行。</p>
            </template>
          </aside>
        </div>

        <footer v-if="loaded" class="wizard-footer">
          <span class="wizard-footer-status" role="status" aria-live="polite">
            <template v-if="actionBusy">正在保存草稿…</template>
            <template v-else-if="wizardPending || wizardDirty">输入正在自动保存到草稿…</template>
            <template v-else-if="dirty">配置有未保存的修改，保存草稿后生效</template>
            <template v-else>已保存到草稿{{ savedAt ? ` · ${formatFullClock(savedAt).split(' ').pop()}` : '' }}</template>
          </span>
          <div class="wizard-footer-actions">
            <button type="button" class="wizard-btn" :disabled="busy || step === 0" @click="step = Math.max(0, step - 1)">上一步</button>
            <button v-if="step < steps.length - 1" type="button" class="wizard-btn wizard-btn-primary" :disabled="busy" @click="step = Math.min(steps.length - 1, step + 1)">下一步</button>
            <template v-else-if="!auto">
              <button type="button" class="wizard-btn wizard-btn-primary" :disabled="busy" @click="manual">核对运行参数并发布模板</button>
            </template>
            <template v-else>
              <button type="button" class="wizard-btn wizard-btn-primary" :disabled="!canPublish" :title="publishBlockers[0] || ''" @click="openPublishConfirm">发布实验评测</button>
            </template>
          </div>
        </footer>
      </div>
      <!-- mobile sidebar is available through this toggle; the drawer stays hidden until opened -->
    </div>

    <ConfirmDialog v-if="showDiscard" title="仍有未保存的输入" message="关闭会丢失当前设备尚未保存的更改，服务器草稿保持不变。" confirm-text="放弃本页修改" cancel-text="继续编辑" danger @cancel="showDiscard = false" @confirm="confirmDiscard" />
    <ConfirmDialog v-if="replaceRubric" title="替换评分标准" message="现有评分项和等级判据将被替换，是否继续？" confirm-text="替换" @cancel="replaceRubric = null" @confirm="applyRubric(replaceRubric)" />
    <ConfirmDialog v-if="showImport" title="载入教学模板" message="将替换当前 Notebook 内容和评分草稿。已有内容可先导出备份。" confirm-text="载入模板" :busy="busy" @cancel="showImport = false" @confirm="importStarter" />
    <TeacherDialog :model-value="showPublishConfirm" title="确认冻结并发布实验评测？" size="form" :busy="publishBusy" @update:model-value="showPublishConfirm = $event">
      <p style="margin-top:0;line-height:1.75">将发布 <strong>第 {{ nextVersionNumber }} 版</strong>实验评测，冻结当前评分标准、参考实现、分关与环境绑定。发布后学生端按本版规则评测，历史提交不会被自动覆盖或重评。</p>
      <ul class="publish-summary-list" style="margin:12px 0">
        <li><span>总分</span><span>{{ rubricResult.total }} 分（{{ config.criteria.length }} 项）</span></li>
        <li><span>参考实现</span><span>{{ config.reference_cells.length ? `${config.reference_cells.length} 个代码格` : (config.reference_artifact_id ? `参考成果 #${config.reference_artifact_id}` : '尚未设置') }}</span></li>
        <li><span>分关</span><span>{{ config.progression ? `${config.progression.stages?.length || 0} 关` : '未启用' }}</span></li>
        <li><span>环境</span><span>{{ envDisplay() }}</span></li>
        <li><span>最后试跑</span><span>{{ baseline ? `${formatFullClock(baseline.finished_at || baseline.created_at)}（${baselineStatusText}）` : '—' }}</span></li>
      </ul>
      <p class="wizard-help">整班重评是另行动作：发布评测不会自动重评已有班级；如需更新旧提交，请到对应教学班另行发起。</p>
      <template #footer>
        <button type="button" class="wizard-btn ta-btn" :disabled="publishBusy" @click="showPublishConfirm = false">取消</button>
        <button type="button" class="wizard-btn wizard-btn-primary ta-btn ta-btn-primary" :disabled="publishBusy" @click="publishNow">{{ publishBusy ? '正在发布…' : '确认冻结并发布' }}</button>
      </template>
    </TeacherDialog>
  </div>
</template>

<style scoped>
.offering-links a { cursor: pointer; }
</style>
