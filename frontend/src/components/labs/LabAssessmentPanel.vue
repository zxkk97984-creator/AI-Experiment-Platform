<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { labsAPI } from '../../api/labs.js'
import { useAppStore } from '../../stores/app.js'
import EnvironmentProfilePicker from '../common/EnvironmentProfilePicker.vue'
import ConfirmDialog from '../ui/ConfirmDialog.vue'
import LabDatasetPicker from './LabDatasetPicker.vue'
import LabRubricEditor from './LabRubricEditor.vue'
import LabCellCheckEditor from './LabCellCheckEditor.vue'
import LabRunCard from './LabRunCard.vue'
import NotebookDatasetPanel from './NotebookDatasetPanel.vue'
import StageProgressionEditor from './StageProgressionEditor.vue'
import { normalizeProgression } from './labProgressionHelpers.js'
import LabRegradeBatch from './LabRegradeBatch.vue'
import { builtinCriteria, clone, defaultConfig, errorMessage, isActive, rubricErrors, taskLabels } from './labHelpers.js'
import './labs.css'
import { useWizard } from './useWizard.js'
const props = defineProps({
  title: { type: String, default: '' }, wizard: Boolean,
  policy: { type: String, default: 'unrestricted' }, allowed: { type: Array, default: () => [] },
  kind: { type: String, required: true }, entryId: { type: [Number, String], required: true },
  offeringId: { type: [Number, String], default: null },
  environmentId: { type: Number, default: null }, cells: { type: Array, default: () => [] },
  saveTemplate: { type: Function, required: true }, templateDirty: Boolean,
  templateSignature: { type: String, default: '' }, focusPublishing: { type: Number, default: 0 },
  focusProgression: { type: Number, default: 0 },
})
const entryArgs = () => props.offeringId ? [props.kind, props.entryId, props.offeringId] : [props.kind, props.entryId]
const emit = defineEmits(['finished','preview-env','pending','close','manual','restore','dirty', 'import-starter', 'configured', 'environment', 'apply-cell-source', 'convert-report-cell'])
const app = useAppStore()
const config = ref(defaultConfig())
const { step, mode, auto, steps, status, conflict, discard, flush, restore, resolveConflict, base } = useWizard(props, config, emit)
const visible = i => !props.wizard || step.value === i
const content = ref(null)
watch(step, () => { if (content.value) content.value.scrollTop = 0 })
function applyEnvironment() {
  if (props.wizard) emit('environment', config.value.environment_version_id)
}
async function close() {
  if (showDiscard.value || showImport.value || replaceRubric.value) {
    showDiscard.value = false
    showImport.value = false
    replaceRubric.value = null
    return false
  }
  if (referenceError.value && !readingReference.value) {
    showDiscard.value = true
    return false
  }
  if (busy.value) return false
  if (!loaded.value) return true
  if (conflict.value || status.value.includes('失败')) {
    showDiscard.value = true
    return false
  }
  if (!await flush()) return false
  applyEnvironment()
  return true
}
async function manual() {
  if (await close()) emit('manual', base.value, flush)
}
defineExpose({ close })
const assessment = ref(null)
const published = ref(null)
// Publishing a class standard and switching existing records to it are separate events.
const bindingState = ref('legacy')
let bindingRequest = 0
function readBinding(data) {
  if (!props.offeringId) return
  bindingRequest++
  if (data.pending_assessment_id === undefined) {
    bindingState.value = 'legacy' // Older servers do not expose class bindings.
  } else if (data.pending_assessment_id != null) {
    bindingState.value = data.pending_assessment_id === published.value?.id ? 'pending' : 'mismatch'
  } else {
    bindingState.value = data.assessment_id === published.value?.id ? 'active' : 'mismatch'
  }
}

async function refreshBinding() {
  if (!props.offeringId || !published.value) return
  const request = ++bindingRequest
  bindingState.value = 'loading'
  try {
    const { data } = await labsAPI.getAssessment(...entryArgs())
    if (disposed || request !== bindingRequest) return
    // Refresh the binding only: the teacher may already be editing a new draft.
    readBinding(data)
  } catch {
    if (!disposed && request === bindingRequest) bindingState.value = 'unknown'
  }
}

const baseline = ref(null)
const referenceRun = ref(null)
let referenceTimer
let referencePolls = 0
const loading = ref(true)
const loaded = ref(false)
const disabledLab = ref(false)
const actionBusy = ref(false)
const stageBusy = ref(false)
const readingReference = ref(false)
const referenceError = ref('')
const busy = computed(() => actionBusy.value || stageBusy.value || readingReference.value || Boolean(referenceError.value))
const error = ref('')
// MySQL JSON 可能重排对象键。关卡、评分项等数组仍须按原顺序比较。
function configSignature(value) {
  return JSON.stringify(value, (_, item) => {
    if (!item || typeof item !== 'object' || Array.isArray(item)) return item
    return Object.fromEntries(Object.keys(item).sort().map(key => [key, item[key]]))
  })
}
const savedConfig = ref('')
const savedTemplateSignature = ref('')
const showDiscard = ref(false)
const showImport = ref(false)
const replaceRubric = ref(null)
function changeRubric(source) {
  if (props.wizard && config.value.criteria.length) replaceRubric.value = source
  else applyRubric(source)
}
function applyRubric(source) {
  replaceRubric.value = null
  if (source === 'ai') return generate()
  config.value.criteria = builtinCriteria(config.value.task_type)
  config.value.confirmed = false
}
const publishingSection = ref(null)
const progressionSection = ref(null)
const progressionIssues = ref([])
const notebookDataOpened = ref(false)
watch(() => [props.focusPublishing, loading.value], async ([signal, loading]) => {
  if (!signal || loading) return
  await nextTick()
  if (publishingSection.value) { publishingSection.value.open = true; publishingSection.value.scrollIntoView?.({ block: 'start', behavior: 'smooth' }) }
})
watch(() => [props.focusProgression, loading.value], async ([signal, loading]) => {
  if (!signal || loading) return
  await nextTick()
  if (progressionSection.value) { progressionSection.value.open = true; progressionSection.value.scrollIntoView?.({ block: 'start', behavior: 'smooth' }) }
}, { immediate: true })
const dirty = computed(() => savedConfig.value !== configSignature(config.value))
const errors = computed(() => rubricErrors(config.value))
const validated = computed(() => assessment.value?.status === 'draft' && assessment.value.validated && !dirty.value && !props.templateDirty && props.templateSignature === savedTemplateSignature.value)
// 分关配置的映射/规则错误阻止发布（草稿仍可保存，规格 §4.1）。
const canPublish = computed(() => (!props.wizard || (assessment.value?.status === "draft" && !conflict.value)) && validated.value && config.value.confirmed && progressionIssues.value.length === 0)
const baselineStages = computed(() => baseline.value?.result?.stages || [])
watch(() => config.value.task_type, () => { progressionIssues.value = [] })
let timer
let disposed = false
let polls = 0
watch(dirty, value => emit('dirty', value))
async function load() {
  loading.value = true
  loaded.value = false
  error.value = ''
  try {
    const { data } = await labsAPI.getAssessment(...entryArgs()).catch(e => {
      if (!props.wizard || e.response?.status !== 503 || !JSON.stringify(e.response.data).includes('LAB_DISABLED')) throw e
      disabledLab.value = true
      return { data: {} }
    })
    if (disposed) return
    let progress
    if (props.wizard) {
      progress = (await labsAPI.wizard(...entryArgs())).data
      if (data.published?.template_version_id !== progress.current) data.published = null
    }
    published.value = data.published
    readBinding(data)
    assessment.value = data.draft || data.published
    emit('configured', Boolean(assessment.value))
    config.value = assessment.value ? { ...defaultConfig(), ...clone(assessment.value.config) } : { ...defaultConfig(), environment_version_id: props.environmentId }
    if (config.value.progression) config.value.progression = normalizeProgression(config.value.progression)
    savedConfig.value = configSignature(config.value)
    savedTemplateSignature.value = props.templateSignature
    if (progress) {
      if (!progress.state.config) config.value.environment_version_id = props.environmentId
      restore(progress, data.published)
      if (disabledLab.value) mode.value = 'manual'
      if (props.focusPublishing) step.value = steps.value.length - 1
    }
    loaded.value = true
    if (assessment.value?.validation_run_id) {
      baseline.value = (await labsAPI.getRun(assessment.value.validation_run_id)).data
      if (isActive(baseline.value.status)) { polls = 0; schedulePoll() }
    }
  } catch (e) { error.value = errorMessage(e, '实验评测设置加载失败') }
  finally { loading.value = false }
}
function schedulePoll() {
  clearTimeout(timer)
  if (!disposed && polls++ < 720) timer = setTimeout(pollBaseline, 5000)
}
async function pollBaseline() {
  if (disposed || !baseline.value) return
  try {
    baseline.value = (await labsAPI.getRun(baseline.value.id)).data
    if (disposed) return
    if (isActive(baseline.value.status)) schedulePoll()
    else {
      const { data } = await labsAPI.getAssessment(...entryArgs())
      assessment.value = data.draft || data.published
      published.value = data.published
      readBinding(data)
    }
  } catch (e) { error.value = errorMessage(e, '参考试跑状态加载失败，请手动刷新') }
}
async function action(fn) {
  if (busy.value) return
  actionBusy.value = true
  error.value = ''
  try { await fn() }
  catch (e) { error.value = errorMessage(e); app.showToast(error.value, 'error') }
  finally { actionBusy.value = false }
}
async function save() {
  if (errors.value.length) throw new Error(errors.value[0])
  if (props.wizard && !await flush()) throw new Error('请先保存向导草稿')
  applyEnvironment()
  const ok = await props.saveTemplate()
  if (ok === false) throw new Error('请先解决 Notebook 保存冲突')
  assessment.value = (await labsAPI.saveAssessment(props.kind, props.entryId, config.value, ...(props.offeringId ? [props.offeringId] : []))).data
  config.value = clone(assessment.value.config)
  if (config.value.progression) config.value.progression = normalizeProgression(config.value.progression)
  emit('configured', true)
  savedConfig.value = configSignature(config.value)
  savedTemplateSignature.value = props.templateSignature
}
// 分关编辑器在导入参考 Notebook / 生成规则前先保存草稿与 Notebook 模板。
async function saveFromStageEditor() {
  await save()
  return true
}
// The import endpoint writes the assessment, not the wizard. Restoring the old wizard
// here would erase the newly imported code on the very next save.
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
    clearTimeout(timer)
    baseline.value = null
    savedConfig.value = configSignature(config.value)
    if (props.wizard && !await flush()) return
    return reference
  } catch (cause) {
    if (!disposed) referenceError.value = errorMessage(cause, '参考实现读取失败')
  } finally {
    readingReference.value = false
  }
}
function changeTask() {
  if (config.value.task_type !== 'notebook') config.value.progression = null
  config.value.criteria = builtinCriteria(config.value.task_type)
  config.value.dataset_id = null
  config.value.reference_artifact_id = null
  config.value.reference_cells = []
  config.value.metric = config.value.task_type === 'tabular_regression' ? 'rmse' : 'macro_f1'
  config.value.zero_baseline = config.value.task_type === 'tabular_regression' ? 1 : 0
  config.value.full_target = config.value.task_type === 'tabular_regression' ? 0 : 1
  config.value.confirmed = false
  progressionIssues.value = []
}
async function generate() {
  await action(async () => {
    const { data } = await labsAPI.generateRubric(props.kind, props.entryId, { ...config.value, criteria: [] })
    config.value.criteria = data.criteria
    config.value.confirmed = false
    app.showToast('量表已生成，请逐项检查并编辑判据', 'success')
  })
}
async function runBaseline() {
  await action(async () => {
    await save()
    baseline.value = (await labsAPI.baseline(...entryArgs())).data
    polls = 0
    schedulePoll()
    app.showToast('参考试跑已加入队列', 'success')
  })
}
async function publish() {
  if (!canPublish.value) return
  await action(async () => {
    if (progressionIssues.value.length) throw new Error('分关配置存在需要修复的映射或规则问题，修复前不能发布')
    if (dirty.value) await save()
    if (props.wizard && !await flush()) throw new Error('请先解决草稿保存问题')
    const args = props.wizard ? [props.kind,props.entryId,null,{expected_base:base.value,expected_hash:assessment.value.config_hash}] : entryArgs()
    assessment.value = (await labsAPI.publish(...args)).data
    published.value = assessment.value
    if (props.wizard) {
      base.value = assessment.value.template_version_id
      if (await flush(true)) emit('finished')
    }
    savedConfig.value = configSignature(config.value)
    if (props.offeringId) await refreshBinding()
    const notice = bindingState.value === 'pending' ? '，待重评后生效' : ''
    app.showToast(`实验评测第 ${assessment.value.version} 版已发布${notice}`, 'success')
  })
}
async function pollReference() {
  clearTimeout(referenceTimer)
  if (disposed || !referenceRun.value) return
  try {
    referenceRun.value = (await labsAPI.getRun(referenceRun.value.id)).data
    if (!disposed && isActive(referenceRun.value.status) && referencePolls++ < 360) referenceTimer = setTimeout(pollReference, 5000)
  } catch (e) { error.value = errorMessage(e, '参考成果校验状态加载失败') }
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
async function importStarter() {
  await action(async () => {
    const { data } = await labsAPI.starter(config.value.task_type)
    const environment = config.value.environment_version_id
    config.value = { ...defaultConfig(config.value.task_type), ...data.config, environment_version_id: environment }
    emit('import-starter', data.cells)
    showImport.value = false
    app.showToast('教学模板已载入，请完善任务标准并保存', 'success')
  })
}
watch(() => configSignature(config.value.criteria), () => {
  if (props.wizard && loaded.value && !busy.value && !loading.value) config.value.confirmed = false
}, { flush: 'sync' })
onMounted(load)
onBeforeUnmount(() => { disposed = true; clearTimeout(timer); clearTimeout(referenceTimer) })
</script>
<template>
  <section class="lab-panel" :class="{wizard}" aria-label="实验备课与评测设置">
    <header v-if="wizard">
      <h2>实验设置 <small>{{ title }}</small></h2>
      <span role="status">{{ status }}</span>
      <button type="button" class="btn" aria-label="关闭实验设置" @click="emit('close')">×</button>
    </header>
    <div v-if="conflict" class="lab-error">
      服务器进度 · {{ conflict.state.mode === 'auto' ? '自动测评' : '人工评分' }} · 第 {{ (conflict.state.step || 0)+1 }} 步
      <details><summary>查看服务器内容</summary><pre>{{ conflict.state.config }}</pre></details>
      <button v-if="conflict.state.config && conflict.state.base === (conflict.current || 0)" type="button" class="btn" @click="resolveConflict(true)">载入服务器草稿</button>
      <button type="button" class="btn" @click="resolveConflict(false)">确认以当前输入更新草稿</button>
    </div>
    <div v-if="!wizard" class="lab-heading"><h2>实验备课与评测</h2><span v-if="published" class="lab-pill">已发布第 {{ published.version }} 版</span></div>
    <p v-if="offeringId" class="lab-notice">本班评分配置；Notebook、软件环境及数据沿用已发布的共享版本。调整评分后请试评并发布，历史成绩通过整组重评更新。</p>
    <div v-if="offeringId && published" class="lab-muted" role="status">
      <span v-if="bindingState === 'active'">第 {{ published.version }} 版在本班已生效，无需整班重评。</span>
      <span v-else-if="bindingState === 'pending'">第 {{ published.version }} 版待重评后生效。请在下方重评本班全部正式提交。</span>
      <span v-else-if="bindingState === 'loading'">正在核对本班生效状态…</span>
      <span v-else-if="bindingState === 'unknown'">本班生效状态未确认，请先刷新状态。</span>
      <span v-else-if="bindingState === 'mismatch'">本班绑定与显示版本不一致，请保存草稿后重新加载页面核对。</span>
      <span v-else>当前服务未返回本班生效状态，重评前请确认目标版本。</span>
      <button v-if="['unknown', 'mismatch'].includes(bindingState)" class="btn btn-ghost btn-sm" type="button" :disabled="busy" @click="refreshBinding">刷新生效状态</button>
    </div>
    <p v-if="!wizard" class="lab-muted">准备教学数据与评分标准，参考试跑通过后启用自动评测。未启用的实验继续使用人工评分。</p>
    <p v-if="loading" role="status">正在加载实验设置…</p>
    <div v-if="error" role="alert" class="lab-error">{{ error }} <button v-if="!assessment" class="btn btn-ghost btn-sm" @click="load">重新加载</button></div>
    <div v-if="referenceError" role="alert" class="lab-error">
      参考 Notebook 已导入，但未能同步到当前向导：{{ referenceError }}
      <button type="button" class="btn btn-ghost btn-sm" @click="syncImportedReference">重新读取参考实现</button>
    </div>
    <div v-if="wizard && loaded" class="wizard-nav">
      <button v-for="(label,i) in steps" :key="label" :aria-current="step===i?'step':undefined" :disabled="busy" @click="step=i"><b>{{ i+1 }}</b>{{ label }}</button>
    </div>
    <form ref="content" v-if="!loading && loaded" :novalidate="wizard" @submit.prevent="!wizard && action(async () => { await save(); app.showToast('实验配置已保存', 'success') })">
      <fieldset :disabled="busy" class="lab-form">
        <div v-if="wizard" class="wizard-intro">
          <h2>{{ steps[step] }}</h2>
          <div v-if="step===0" class="lab-grid">
            <label v-for="option in ['manual','auto']" :key="option" :class="{selected:mode===option}">
              <input type="radio" :disabled="disabledLab && option==='auto'" v-model="mode" :value="option" /> {{ option==='manual'?'人工评分':'自动测评' }}
              <small>{{ option==='manual'?'学生提交后由教师批阅':'按评分标准评测，可设置分关' }}</small>
            </label>
          </div>
          <p v-if="!auto && step===0">在 Notebook 正文中编写任务要求，下一步选择运行环境。</p>
          <div v-if="!auto && step===2">
            <p>新版本由教师人工批阅，已有班级保持原评分方式。</p>
            <button type="button" class="btn btn-primary" @click="manual">核对运行参数并发布</button>
          </div>
        </div>
        <details open v-show="visible(0) && auto"><summary>1. 教学任务与数据</summary>
          <div class="lab-grid">
            <label class="lab-field">实验类型<select v-model="config.task_type" :disabled="Boolean(offeringId)" @change="changeTask"><option v-for="(label, key) in taskLabels" :key="key" :value="key">{{ label }}</option></select></label>
            <label class="lab-field">学习方式<select v-model="config.teaching_mode"><option value="guided">引导式：提供待完成代码</option><option value="open">开放式：学生自行设计</option></select></label>
          </div>
          <label class="lab-field">任务与预期结果<textarea v-model="config.requirements" rows="4" maxlength="12000" placeholder="例如：实现 CNN，对比两种学习率，解释训练集与验证集表现的差异。说明允许使用的算法、禁止事项及要回答的问题。" /></label>
          <LabDatasetPicker v-if="!offeringId && config.task_type !== 'notebook'" v-model="config.dataset_id" :task-type="config.task_type" />
          <details v-if="!offeringId && config.task_type === 'notebook'" class="lab-notebook-data" @toggle="notebookDataOpened = notebookDataOpened || $event.target.open">
            <summary>Notebook 教学数据（/course 只读，/work 可写）</summary>
            <NotebookDatasetPanel v-if="notebookDataOpened" v-model="config.dataset_id" :cells="cells" :disabled="busy" @apply-source="emit('apply-cell-source', $event)" />
          </details>
          <button v-if="!offeringId" class="btn btn-secondary btn-sm" type="button" @click="showImport = true">使用内置教学模板</button>
          <p class="lab-muted">在 Notebook 的 Markdown 内容块开启「学生填写」，即可作为实验报告区域。</p>
        </details>
        <details :open="wizard" v-show="visible(2) && auto"><summary>2. 评分标准</summary>
          <div class="lab-actions"><button class="btn btn-secondary btn-sm" type="button" :disabled="Boolean(offeringId) || !config.requirements.trim()" @click="changeRubric('ai')" >AI 生成量表</button><button class="btn btn-ghost btn-sm" type="button" @click="changeRubric('builtin')" >使用内置量表</button></div>
          <div v-if="config.task_type !== 'notebook'" class="lab-grid">
            <label class="lab-field">客观指标<select v-model="config.metric"><template v-if="config.task_type === 'tabular_regression'"><option value="rmse">RMSE</option><option value="mae">MAE</option></template><template v-else><option value="macro_f1">Macro-F1</option><option value="accuracy">准确率</option></template></select></label>
            <label class="lab-field">零分基线<input v-model.number="config.zero_baseline" type="number" step="any" required /></label>
            <label class="lab-field">满分目标<input v-model.number="config.full_target" type="number" step="any" required /></label>
          </div>
          <LabRubricEditor v-model="config.criteria" />
          <hr v-if="wizard" class="section-divider" />
          <LabCellCheckEditor v-model="config" :cells="cells" :kind="kind" :entry-id="entryId" :offering-id="offeringId" />
          <div v-if="config.criteria.some(c => c.source === 'efficiency')" class="lab-record"><h3>程序运行效率</h3><p class="lab-muted">统一 CPU 环境，三次干净重放或整批推理取中位数；排队、容器准备和文件复制不计时。排行榜只展示，名次不参与评分。</p><div class="lab-grid"><label class="lab-field">满分耗时（秒）<input v-model.number="config.efficiency_full_seconds" type="number" min="0.001" step="any" /></label><label class="lab-field">零分耗时（秒）<input v-model.number="config.efficiency_zero_seconds" type="number" min="0.001" step="any" /></label></div></div>
          <ul v-if="errors.length" class="lab-error"><li v-for="message in errors" :key="message">{{ message }}</li></ul>
          <label v-if="!wizard" class="lab-check"><input v-model="config.confirmed" type="checkbox" />我已确认评分要求、等级和分值，可向学生公开</label>
        </details>
        <details :open="wizard" v-show="visible(1)"><summary>3. 环境、资源与提交规则</summary>
          <EnvironmentProfilePicker v-if="!offeringId" v-model="config.environment_version_id" label="Notebook、CPU 训练与评测环境" show-memory @update:model-value="emit(wizard ? 'preview-env' : 'environment', $event)" />
          <slot name="imports" />
          <div v-show="auto">
          <div class="lab-grid">
            <label class="lab-field">正式提交次数<input v-model.number="config.max_submissions" type="number" min="1" max="100" required /></label>
            <label class="lab-field">最终成绩<select v-model="config.grade_selection"><option value="highest">取同一标准下的最高分</option><option value="latest">取最后一次成绩</option></select></label>
          </div>
          <label class="lab-check"><input v-model="config.require_platform_training" type="checkbox" @change="config.require_platform_training && (config.allow_external = false)" />必须在平台完成训练</label>
          <label class="lab-check"><input v-model="config.allow_external" type="checkbox" :disabled="config.require_platform_training" />允许上传外部训练成果</label>
          <details :open="!wizard"><summary>高级设置 · 训练与评测资源</summary>
          <h3>后台训练预算</h3>
          <div class="lab-grid">
            <label class="lab-field">CPU 核数<input v-model.number="config.resources.cpus" type="number" min="0.25" max="64" step="0.25" /></label>
            <label class="lab-field">内存（MiB）<input v-model.number="config.resources.memory_mb" type="number" min="256" max="262144" /></label>
            <label class="lab-field">时间上限（秒）<input v-model.number="config.resources.timeout_seconds" type="number" min="10" max="86400" /></label>
            <label class="lab-field">成果空间（MiB）<input v-model.number="config.resources.disk_mb" type="number" min="64" max="102400" /></label>
          </div>
          <h3>独立评测预算</h3>
          <div class="lab-grid">
            <label class="lab-field">CPU 核数<input v-model.number="config.evaluation_resources.cpus" type="number" min="0.25" max="64" step="0.25" /></label>
            <label class="lab-field">内存（MiB）<input v-model.number="config.evaluation_resources.memory_mb" type="number" min="256" max="262144" /></label>
            <label class="lab-field">时间上限（秒）<input v-model.number="config.evaluation_resources.timeout_seconds" type="number" min="10" max="86400" /></label>
            <label class="lab-field">空间（MiB）<input v-model.number="config.evaluation_resources.disk_mb" type="number" min="64" max="102400" /></label>
          </div>
          </details>
          <details v-if="!offeringId"><summary>GPU 训练（选配）</summary><p class="lab-muted">需管理员启用 GPU 并验证环境；正式评分统一在 CPU 上进行。</p><EnvironmentProfilePicker v-model="config.gpu_environment_version_id" label="GPU 训练环境" show-memory /><button v-if="config.gpu_environment_version_id" class="btn btn-ghost btn-sm" type="button" @click="config.gpu_environment_version_id = null">停用本实验 GPU 训练</button></details>
          </div>
        </details>
        <details ref="publishingSection" :open="wizard" v-show="visible(4) && auto"><summary>4. 参考试跑与发布</summary>
          <div v-if="wizard">
            <p class="lab-notice">自动测评 · 环境版本 #{{ config.environment_version_id || "未选择" }} · {{ config.criteria.length }} 项标准 · {{ config.progression ? '已设置分关' : '未分关' }}。仅新版本生效。</p>
            <button v-for="msg in errors" :key="msg" type="button" class="btn lab-error" @click="step=2">{{ msg }} · 返回检查</button>
            <button v-if="progressionIssues.length" type="button" class="btn" @click="step=3">修复分关问题</button>
          <label class="lab-check"><input v-model="config.confirmed" type="checkbox" />我已确认评分要求、等级和分值，可向学生公开</label>
          </div>
          <p class="lab-muted">提供完整参考实现，在 CPU 上检查数据读取、模型预测与评分。发布后冻结本版教学内容与标准。</p>
          <div class="lab-actions"><button class="btn btn-secondary btn-sm" type="button" @click="config.reference_cells = clone(cells)">以当前 Notebook 作为参考实现</button><span v-if="config.reference_cells.length">已设置 {{ config.reference_cells.length }} 个参考内容块</span></div>
          <label v-if="!offeringId && config.task_type !== 'notebook'" class="lab-field">上传参考成果 ZIP<input type="file" accept=".zip" @change="uploadReference" /></label>
          <div v-if="config.reference_artifact_id"><p class="lab-muted">参考成果 #{{ config.reference_artifact_id }}</p><LabRunCard v-if="referenceRun" :key="referenceRun.id" :run="referenceRun" /><div class="lab-actions"><button v-if="referenceRun" class="btn btn-ghost btn-sm" type="button" @click="referencePolls = 0; pollReference()">刷新成果校验</button><button v-if="!offeringId" class="btn btn-ghost btn-sm" type="button" @click="config.reference_artifact_id = null; referenceRun = null">取消使用上传成果</button></div></div>
          <details><summary>高级：自定义检查脚本</summary><p class="lab-muted">脚本接收 --evidence-dir 和 --output-dir；从证据目录的 evidence.json 读取 cells 与 metrics。在输出目录生成 checks.json，内容为每个检查项编号对应 {"passed": true/false, "message": "检查说明"}，所有检查项必须有结果。</p><label class="lab-field">Python 检查脚本<textarea v-model="config.check_script" rows="8" maxlength="20000" placeholder="仅用于配置检查脚本评分项的教师" /></label></details>
          <div class="lab-actions"><button class="btn btn-secondary" type="button" :disabled="errors.length > 0 || progressionIssues.length > 0 || !config.confirmed || isActive(baseline?.status) || (config.reference_artifact_id && referenceRun && referenceRun.status !== 'succeeded')" @click="runBaseline">保存并参考试跑</button><button class="btn btn-primary" type="button" :disabled="!canPublish" @click="publish">发布实验评测</button></div>
          <p v-if="progressionIssues.length" class="lab-error">分关配置有 {{ progressionIssues.length }} 项需要修复的问题，修复前不能参考试跑或发布；草稿仍可保存。</p>
          <p v-if="!validated && assessment?.validated && (assessment.status === 'draft' || dirty)" class="lab-muted">配置有修改，保存后需要重新试跑。</p>
          <p v-if="validated" class="lab-notice">参考试跑通过，可发布本版标准。</p>
          <LabRunCard v-if="baseline" :key="baseline.id" :run="baseline" />
          <button v-if="baseline" class="btn btn-ghost btn-sm" type="button" @click="pollBaseline">刷新试跑结果</button>
        </details>
        <details ref="progressionSection" :open="wizard" v-show="visible(3) && auto" class="lab-progression-section">
          <summary>5. 分关学习与逐关检查</summary>
          <StageProgressionEditor
            v-if="config.task_type === 'notebook'"
            v-model:progression="config.progression"
            :cells="cells"
            :kind="kind"
            :entry-id="entryId"
            :offering-id="offeringId"
            :baseline-stages="baselineStages"
            :requirements="config.requirements"
            :save-config="saveFromStageEditor"
            :disabled="busy || Boolean(offeringId)"
            @issues="progressionIssues = $event"
            @reference-cells="config.reference_cells = $event"
            @convert-report-cell="emit('convert-report-cell', $event)"
            :sync-reference="syncImportedReference"
            @working="stageBusy = $event"
          />
          <p v-else class="lab-muted">分关学习用于 Notebook 代码实验；其他实验类型继续使用现有评分与提交流程。</p>
        </details>
        <div v-if="!wizard" class="lab-actions"><button class="btn btn-primary" type="submit" :disabled="errors.length > 0">{{ busy ? '处理中…' : '保存实验配置' }}</button><span class="lab-muted">{{ dirty ? '有未保存的修改' : '配置已保存' }}</span></div>
      </fieldset>
      <LabRegradeBatch v-if="wizard && published && step===4" :kind="kind" :entry-id="entryId" :version="published.version" />
    </form>
    <footer v-if="wizard && loaded">
      <button class="btn" :disabled="busy" @click="flush()">保存草稿</button>
      <span>第 {{ step+1 }} 步，共 {{ steps.length }} 步</span>
      <button class="btn btn-secondary" :disabled="busy || !step" @click="step--">上一步</button>
      <button v-if="step<steps.length-1" class="btn btn-primary" :disabled="busy" @click="step++">下一步 →</button>
      <button v-else class="btn btn-secondary" @click="emit('close')">返回正文</button>
    </footer>
    <LabRegradeBatch
      v-if="!wizard && published && (!offeringId || ['legacy', 'pending'].includes(bindingState))"
      :key="published.id" :kind="kind" :entry-id="entryId" :version="published.version"
      :offering-id="offeringId" :expected-assessment-id="bindingState === 'pending' ? published.id : null"
      :refresh-binding="refreshBinding" @applied="refreshBinding"
    />
    <ConfirmDialog v-if="showDiscard" title="仍有未保存的输入" message="关闭会丢失当前设备尚未保存的更改，服务器草稿保持不变。" confirm-text="放弃本页修改" cancel-text="继续编辑" danger @cancel="showDiscard=false" @confirm="discard(); emit('finished')" />
    <ConfirmDialog v-if="replaceRubric" title="替换评分标准" message="现有评分项和等级判据将被替换，是否继续？" confirm-text="替换" @cancel="replaceRubric=null" @confirm="applyRubric(replaceRubric)" />
    <ConfirmDialog v-if="showImport" title="载入教学模板" message="将替换当前 Notebook 内容和评分草稿。已有内容可先导出备份。" confirm-text="载入模板" :busy="busy" @cancel="showImport = false" @confirm="importStarter" />
  </section>
</template>
<style scoped>
.lab-form { border: 0; padding: 0; margin: 0; min-width: 0; }
.lab-form:disabled { opacity: .7; }
</style>
