<script setup>
import { computed, ref, watch } from 'vue'
import { labProgressionAPI } from '../../api/labProgression.js'
import { useAppStore } from '../../stores/app.js'
import ConfirmDialog from '../ui/ConfirmDialog.vue'
import StageCheckEditor from './StageCheckEditor.vue'
import { statusLabel } from './labHelpers.js'
import {
  checkSummary,
  defaultProgression,
  defaultStage,
  defaultStageCheck,
  newProgressionId,
  normalizeStageCheck,
  orderedCells,
  previewStudentStages,
  progressionErrorMessage,
  stageStateLabel,
  stageStateTone,
  stageViews,
  totalBonusScore,
  validateProgression,
} from './labProgressionHelpers.js'

const progression = defineModel('progression', { type: Object, default: null })
const props = defineProps({
  cells: { type: Array, default: () => [] },
  kind: { type: String, default: 'module' },
  entryId: { type: [Number, String], default: null },
  offeringId: { type: [Number, String], default: null },
  baselineStages: { type: Array, default: () => [] },
  requirements: { type: String, default: '' },
  saveConfig: { type: Function, default: null },
  syncReference: { type: Function, default: null },
  disabled: Boolean,
})
const emit = defineEmits(['issues', 'reference-cells', 'reload', 'convert-report-cell', 'working'])
const app = useAppStore()

const busyAction = ref('')
const error = ref('')
const notice = ref('')
const enableChecked = computed(() => Boolean(progression.value))
const showDisableConfirm = ref(false)
const editingCheckId = ref(null)
const rangeStart = ref(0)
const rangeEnd = ref(0)
const draftKind = ref({})
const draftCell = ref({})
const splitPosition = ref({})
const previewPosition = ref(0)
const previewActiveState = ref('not_passed')

const visibleCells = computed(() => orderedCells(props.cells).filter((cell) => !cell.source_hidden))
const stages = computed(() => progression.value?.stages || [])
const views = computed(() => stageViews(progression.value, props.cells))
const viewMap = computed(() => new Map(views.value.map((view) => [view.id, view])))
const issues = computed(() => validateProgression(progression.value, props.cells))
const errors = computed(() => issues.value.filter((issue) => issue.level === 'error'))
const warnings = computed(() => issues.value.filter((issue) => issue.level === 'warning'))
watch(errors, (value) => emit('issues', value), { immediate: true, deep: true })

const rangeCellIds = computed(() => {
  if (rangeStart.value > rangeEnd.value) return []
  return visibleCells.value.slice(rangeStart.value, rangeEnd.value + 1).map((cell) => cell.id)
})
const rangeOverlap = computed(() => {
  const assigned = new Set(stages.value.flatMap((stage) => stage.cell_ids || []))
  return rangeCellIds.value.filter((id) => assigned.has(id))
})
const canCreateRange = computed(() => rangeCellIds.value.length > 0 && !rangeOverlap.value.length && !props.disabled)

const referenceStatus = computed(() => progression.value?.reference?.status || 'pending')
const referenceStatusLabel = computed(() => ({ pending: '未导入参考 Notebook', matched: '参考配对完整', needs_review: '待确认参考配对' }[referenceStatus.value] || '待确认参考配对'))
const referenceCandidates = computed(() => progression.value?.reference?.candidates || [])
const referenceMappedCount = computed(() => new Map((progression.value?.reference?.cell_map || []).map((entry) => [entry.stage_id, entry.reference_cell_ids.length])))
// 候选与关卡的归属是教师端 UI 状态：schema 的 candidates 只有 cell_id/title/similarity。
const candidateHints = ref({})
const candidateStageSelection = ref({})

const previewStages = computed(() => {
  const passedStageIds = stages.value.slice(0, Math.min(previewPosition.value, stages.value.length)).map((stage) => stage.id)
  const activeStage = stages.value[previewPosition.value] || null
  return previewStudentStages(stages.value, {
    passedStageIds,
    activeStageId: activeStage?.id || null,
    activeState: previewActiveState.value,
  })
})

function stageView(stage) {
  return viewMap.value.get(stage.id) || { ...stage, cells: [], code_cells: [], report_cells: [], check_trigger_cell_id: null }
}
function cellOrderIndex(cellId) {
  return visibleCells.value.findIndex((cell) => cell.id === cellId)
}
function cellLabel(cell) {
  const index = cellOrderIndex(cell.id)
  const type = cell.type === 'code' ? '代码' : 'Markdown'
  const preview = String(cell.source || '').replace(/\s+/g, ' ').slice(0, 18)
  return `${index >= 0 ? index + 1 : '?'} · ${type} · ${cell.id}${preview ? ` · ${preview}` : ''}`
}
function checksOf(stage) {
  return (progression.value?.checks || []).filter((check) => check.stage_id === stage.id)
}
function findStage(stageId) {
  return stages.value.find((stage) => stage.id === stageId) || null
}

// ── 启用 / 停用 ──────────────────────────────────────────────
function onToggleEnabled(event) {
  const enabled = event.target.checked
  if (enabled) {
    progression.value = defaultProgression()
    notice.value = '已启用分关学习：请圈选连续内容建立关卡，并为每个必做关配置必过程序检查。'
    error.value = ''
  } else if (stages.value.length) {
    event.target.checked = true
    showDisableConfirm.value = true
  } else {
    progression.value = null
  }
}
function confirmDisable() {
  progression.value = null
  showDisableConfirm.value = false
  editingCheckId.value = null
}

// ── 圈选建立关卡 ────────────────────────────────────────────
function addStageFromRange() {
  if (!canCreateRange.value) return
  const stage = defaultStage({
    title: `第 ${stages.value.length + 1} 关`,
    cell_ids: [...rangeCellIds.value],
    required: true,
  })
  progression.value.stages.push(stage)
  rangeStart.value = 0
  rangeEnd.value = Math.max(0, visibleCells.value.length - 1)
  notice.value = `已建立关卡「${stage.title}」，请补充名称、检查规则与报告格。`
  error.value = ''
}
function moveStage(index, delta) {
  const next = index + delta
  if (next < 0 || next >= stages.value.length) return
  const list = progression.value.stages
  const [stage] = list.splice(index, 1)
  list.splice(next, 0, stage)
}
function removeStage(stage) {
  if (!progression.value) return
  const stageId = stage.id
  const removedCheckIds = new Set(checksOf(stage).map((check) => check.id))
  progression.value.checks = progression.value.checks.filter((check) => !removedCheckIds.has(check.id))
  const reference = progression.value.reference
  if (reference) reference.cell_map = reference.cell_map.filter(entry => entry.stage_id !== stageId)
  progression.value.stages = progression.value.stages.filter((item) => item.id !== stageId)
  if (removedCheckIds.has(editingCheckId.value)) editingCheckId.value = null
}
function mergeWithNext(index) {
  const list = progression.value.stages
  const current = list[index]
  const next = list[index + 1]
  if (!current || !next) return
  const nextChecks = checksOf(next)
  current.cell_ids = [...(current.cell_ids || []), ...(next.cell_ids || [])]
  current.check_ids = [...(current.check_ids || []), ...(next.check_ids || [])]
  current.report_cell_ids = [...(current.report_cell_ids || []), ...(next.report_cell_ids || [])]
  current.required = current.required !== false || next.required !== false
  current.title = current.title?.trim() ? current.title : next.title
  for (const check of nextChecks) check.stage_id = current.id
  const nextMap = progression.value.reference?.cell_map.find((entry) => entry.stage_id === next.id)
  if (nextMap) {
    const currentMap = progression.value.reference.cell_map.find((entry) => entry.stage_id === current.id)
    if (currentMap) currentMap.reference_cell_ids = [...new Set([...currentMap.reference_cell_ids, ...nextMap.reference_cell_ids])]
    else progression.value.reference.cell_map.push({ stage_id: current.id, reference_cell_ids: [...nextMap.reference_cell_ids] })
    progression.value.reference.cell_map = progression.value.reference.cell_map.filter((entry) => entry.stage_id !== next.id)
  }
  if (editingCheckId.value && nextChecks.some((check) => check.id === editingCheckId.value)) editingCheckId.value = null
  list.splice(index + 1, 1)
}
const splitOptions = (stage) => {
  const cells = stage.cell_ids || []
  const options = []
  for (let index = 1; index < cells.length; index += 1) {
    const left = cells.slice(0, index)
    const right = cells.slice(index)
    const hasCode = (ids) => ids.some((id) => {
      const cell = props.cells.find((candidate) => candidate.id === id)
      return cell && cell.type === 'code' && !cell.source_hidden
    })
    if (hasCode(left) && hasCode(right)) options.push({ index, label: `在第 ${index} / ${cells.length} 个单元格后拆分` })
  }
  return options
}
function splitStage(stage) {
  const position = Number(splitPosition.value[stage.id])
  const options = splitOptions(stage)
  if (!options.some((option) => option.index === position)) return
  const index = stages.value.indexOf(stage)
  const newStage = defaultStage({
    title: `${stage.title}（续）`,
    required: stage.required !== false,
    timeout_seconds: stage.timeout_seconds ?? null,
    cell_ids: (stage.cell_ids || []).slice(position),
    report_cell_ids: (stage.report_cell_ids || []).filter((id) => (stage.cell_ids || []).slice(position).includes(id)),
  })
  stage.cell_ids = (stage.cell_ids || []).slice(0, position)
  stage.report_cell_ids = (stage.report_cell_ids || []).filter((id) => stage.cell_ids.includes(id))
  for (const check of checksOf(stage)) {
    if (newStage.cell_ids.includes(check.cell_id)) {
      check.stage_id = newStage.id
      newStage.check_ids.push(check.id)
      stage.check_ids = stage.check_ids.filter((id) => id !== check.id)
    }
  }
  stage.check_ids = (stage.check_ids || []).filter((id) => progression.value.checks.some((check) => check.id === id))
  progression.value.stages.splice(index + 1, 0, newStage)
  splitPosition.value = { ...splitPosition.value, [stage.id]: null }
}

// ── 检查规则 ────────────────────────────────────────────────
function addCheck(stage) {
  const kind = draftKind.value[stage.id] || 'numeric_range'
  const codeCells = stageView(stage).code_cells
  const cellId = draftCell.value[stage.id] || codeCells.at(-1)?.id || ''
  const check = defaultStageCheck(kind, {
    stage_id: stage.id,
    cell_id: cellId,
    message_pass: '检查通过',
    message_fail: '请根据失败提示检查实现',
    student_hint: '',
  })
  progression.value.checks.push(check)
  if (!stage.check_ids.includes(check.id)) stage.check_ids.push(check.id)
  editingCheckId.value = check.id
}
function replaceCheck(checkId, next) {
  const index = progression.value.checks.findIndex((check) => check.id === checkId)
  if (index < 0) return
  if (next.stage_id !== progression.value.checks[index].stage_id) {
    const previous = findStage(progression.value.checks[index].stage_id)
    if (previous) previous.check_ids = previous.check_ids.filter((id) => id !== checkId)
    const target = findStage(next.stage_id)
    if (target && !target.check_ids.includes(checkId)) target.check_ids.push(checkId)
  }
  progression.value.checks.splice(index, 1, next)
}
function removeCheck(check) {
  const stage = findStage(check.stage_id)
  if (stage) stage.check_ids = stage.check_ids.filter((id) => id !== check.id)
  progression.value.checks = progression.value.checks.filter((item) => item.id !== check.id)
  if (editingCheckId.value === check.id) editingCheckId.value = null
}
function toggleCheckRequired(check) {
  check.required = check.required === false
}

// ── 报告格 ─────────────────────────────────────────────────
function reportCellOptions(stage) {
  return stageView(stage).report_cells.filter((cell) => cell.student_editable === true)
}
function toggleReportCell(stage, cellId) {
  const list = stage.report_cell_ids || []
  stage.report_cell_ids = list.includes(cellId) ? list.filter((id) => id !== cellId) : [...list, cellId]
}

// ── 参考配对（§4.2）─────────────────────────────────────────
function referenceCellIds(stageId) {
  const entry = (progression.value?.reference?.cell_map || []).find((item) => item.stage_id === stageId)
  return entry ? entry.reference_cell_ids.join(', ') : ''
}
function setReferenceCellIds(stageId, text) {
  const ids = String(text || '').split(/[,，\s]+/).map((value) => value.trim()).filter(Boolean)
  progression.value.reference ??= defaultProgression().reference
  const map = progression.value.reference.cell_map
  const index = map.findIndex((entry) => entry.stage_id === stageId)
  if (!ids.length) {
    if (index >= 0) map.splice(index, 1)
  } else if (index >= 0) {
    map.splice(index, 1, { stage_id: stageId, reference_cell_ids: ids })
  } else {
    map.push({ stage_id: stageId, reference_cell_ids: ids })
  }
  syncReferenceStatus()
}
function confirmCandidate(candidate) {
  const stageId = candidateStageSelection.value[candidate.cell_id] || candidateHints.value[candidate.cell_id]
  if (!stageId || !findStage(stageId)) {
    app.showToast('请先选择候选对应的关卡', 'warning')
    return
  }
  const current = referenceCellIds(stageId).split(/,\s*/).filter(Boolean)
  const ids = [...new Set([...current, candidate.cell_id])]
  setReferenceCellIds(stageId, ids.join(', '))
  candidateStageSelection.value = { ...candidateStageSelection.value, [candidate.cell_id]: stageId }
}
function syncReferenceStatus() {
  if (!progression.value.reference) return
  const mapped = new Set(progression.value.reference.cell_map.map((entry) => entry.stage_id))
  progression.value.reference.status = stages.value.length && stages.value.every((stage) => mapped.has(stage.id)) ? 'matched' : 'needs_review'
}
async function runTeacherRequest(action, label) {
  if (busyAction.value) return
  busyAction.value = action
  emit('working', true)
  error.value = ''
  notice.value = ''
  try {
    if (typeof props.saveConfig === 'function') {
      const saved = await props.saveConfig()
      if (saved === false) throw new Error('请先解决 Notebook 保存冲突，再同步分关配置')
    }
    await label()
  } catch (cause) {
    error.value = progressionErrorMessage(cause, '操作失败，请稍后重试')
    app.showToast(error.value, 'error')
  } finally {
    busyAction.value = ''
    emit('working', false)
  }
}
async function importReference(event) {
  const file = event.target.files?.[0]
  if (!file) return
  await runTeacherRequest('reference', async () => {
    const response = await labProgressionAPI.importReferenceNotebook(props.kind, props.entryId, file, props.offeringId)
    const data = response.data || {}
    const cleanCandidate = (candidate) => ({
      cell_id: candidate.cell_id,
      title: candidate.title || '',
      similarity: Number(candidate.similarity) || 0,
    })
    const stageIds = new Set(stages.value.map((stage) => stage.id))
    // 后端契约（lab_progression.py）：返回 {saved, matched_*, reference}，
    // reference 为 LabStageReference；参考 cells 已由服务端写入 config.reference_cells。
    const reference = props.syncReference ? await props.syncReference() : data.reference || {}
    if (!reference) return
    const candidates = []
    for (const candidate of reference.candidates || []) {
      if (!candidate?.cell_id || candidates.some((item) => item.cell_id === candidate.cell_id)) continue
      candidates.push(cleanCandidate(candidate))
    }
    const cellMap = (reference.cell_map || [])
      .map((entry) => ({ stage_id: entry.stage_id, reference_cell_ids: [...new Set(entry.reference_cell_ids || [])] }))
      .filter((entry) => entry.stage_id && stageIds.has(entry.stage_id))
    const hints = {}
    for (const entry of cellMap) for (const cellId of entry.reference_cell_ids) hints[cellId] = entry.stage_id
    if (!props.syncReference) progression.value.reference = {
      status: reference.status || (candidates.length ? 'needs_review' : 'matched'),
      cell_map: cellMap,
      candidates,
    }
    candidateHints.value = hints
    // 未自动匹配的候选默认选中第一个关卡，教师确认前仍可改成其他关卡。
    const selection = { ...hints }
    for (const candidate of candidates) if (!selection[candidate.cell_id] && stages.value.length) selection[candidate.cell_id] = stages.value[0].id
    candidateStageSelection.value = selection
    const matchedStages = data.matched_stage_count ?? cellMap.length
    const matchedCells = data.matched_cell_count ?? cellMap.reduce((total, entry) => total + entry.reference_cell_ids.length, 0)
    notice.value = candidates.length
      ? `参考 Notebook 已导入：自动配对 ${matchedStages} 个关卡 / ${matchedCells} 个单元格，请为 ${candidates.length} 条候选选择关卡并确认配对。`
      : `参考 Notebook 已导入：自动配对 ${matchedStages} 个关卡 / ${matchedCells} 个单元格。`
    if (!props.syncReference) emit('reload')
    app.showToast(notice.value, 'success')
  })
  event.target.value = ''
}
async function generateChecks() {
  await runTeacherRequest('generate', async () => {
    const response = await labProgressionAPI.generateStageChecks(props.kind, props.entryId, {
      stage_ids: progression.value.stages.map((stage) => stage.id),
      requirements: props.requirements || '',
    }, props.offeringId)
    const data = response.data || {}
    const added = mergeGeneratedChecks(data.checks || [])
    const messages = (data.warnings || []).map(w => typeof w === 'string' ? w : w?.message || w?.code).filter(Boolean)
    if (messages.length) notice.value = messages.join('；')
    else notice.value = added
      ? `已生成 ${added} 条待确认检查规则，请逐项检查判据与学生提示后保存。`
      : '没有生成新的检查规则，请先圈选关卡并确保代码格可执行。'
    if (!added && data.warnings?.length) app.showToast('AI 未生成新规则，请查看提示后手工配置', 'warning')
  })
}
function mergeGeneratedChecks(rawChecks) {
  const existing = new Set((progression.value.checks || []).map((check) => check.id))
  let added = 0
  for (const raw of rawChecks) {
    if (!raw || existing.has(raw.id)) continue
    const stage = findStage(raw.stage_id) || stages.value.find((item) => (item.cell_ids || []).includes(raw.cell_id))
    if (!stage) continue
    const check = normalizeStageCheck({
      ...raw,
      id: raw.id || newProgressionId('check'),
      stage_id: stage.id,
      required: raw.required !== false,
    })
    progression.value.checks.push(check)
    if (!stage.check_ids.includes(check.id)) stage.check_ids.push(check.id)
    existing.add(check.id)
    added += 1
  }
  return added
}

// ── 基线逐关结果 ────────────────────────────────────────────
const optionalStages = computed(() => stages.value.filter(stage => stage.required === false))
const bonusTotal = computed(() => totalBonusScore(progression.value?.bonus_criteria)
  .toLocaleString('zh-CN', { maximumFractionDigits: 6 }))

function addBonus() {
  if (!optionalStages.value.length || progression.value.bonus_criteria.length >= 30) return
  progression.value.bonus_criteria.push({ id: newProgressionId('bonus'), stage_id: optionalStages.value[0].id, name: '', description: '', max_score: 1, levels: [] })
}
function addFeedbackCriterion() {
  if (progression.value.feedback.criteria.length >= 30) return
  progression.value.feedback.criteria.push({ id: newProgressionId('feedback'), name: '', description: '' })
}
function codeAnswers(stage) {
  return stageView(stage).code_cells.filter(cell => /^\s*答[：:]/.test(cell.source || ''))
}
function convertAnswer(stage, cell) {
  if (props.disabled || props.offeringId || !codeAnswers(stage).some(item => item.id === cell.id)) return
  emit('convert-report-cell', cell.id)
  stage.report_cell_ids = [...new Set([...(stage.report_cell_ids || []), cell.id])]
}
function baselineCheckPassed(item) { return item.passed === true || item.status === 'passed' }
function baselineFor(stageId) {
  return (props.baselineStages || []).find((stage) => stage.stage_id === stageId) || null
}
function baselineTone(stage) {
  if (!stage) return 'pending'
  if (stage.passed === true || stage.status === 'succeeded' || stage.status === 'passed') return 'passed'
  if (stage.status === 'failed' || stage.passed === false) return 'failed'
  return 'pending'
}
</script>
<template>
  <section class="stage-editor" aria-label="分关学习设置">
    <div class="stage-editor-head">
      <h3>分关学习（Notebook 逐关解锁）</h3>
      <label class="lab-check stage-enable">
        <input type="checkbox" :checked="enableChecked" :disabled="disabled || busyAction !== ''" @change="onToggleEnabled" />
        启用分关学习
      </label>
    </div>
    <p class="lab-muted">教师圈选连续单元格组成关卡；学生按顺序运行每关，最后一格成功后由服务端自动发起程序检查。未启用时保持现有整份 Notebook 实验流程。</p>
    <p v-if="offeringId" class="lab-notice">分关配置属于共享教学版本，请在实验 Studio 的共享版本中编辑；此处仅展示班级评分配置。</p>
    <div v-if="error" role="alert" class="lab-error">{{ error }}</div>
    <div v-if="notice" role="status" class="lab-notice">{{ notice }}</div>

    <template v-if="progression">
      <fieldset :disabled="disabled || busyAction !== ''" class="stage-editor-body">
        <details open class="stage-runtime">
          <summary>运行限制</summary>
          <div class="lab-grid">
            <label class="lab-field">整关最长执行时间（秒）<input v-model.number="progression.runtime.timeout_seconds" type="number" min="10" max="86400" /></label>
            <label class="lab-field">内核空闲回收（秒）<input v-model.number="progression.runtime.idle_reclaim_seconds" type="number" min="300" max="7200" /></label>
            <label class="lab-field">计算设备
              <select v-model="progression.runtime.device">
                <option value="cpu">CPU</option>
                <option value="gpu">GPU（需管理员验证环境）</option>
              </select>
            </label>
          </div>
        </details>

        <details>
          <summary>选做加分项 · 合计 {{ bonusTotal }} / 100</summary>
          <p v-if="errors.some(issue => issue.code === 'BONUS_TOTAL_LIMIT')" class="lab-error" role="alert">选做加分总额不得超过 100 分。</p>
          <p v-if="!optionalStages.length" class="lab-muted">建立选做关后可配置加分项。</p>
          <fieldset v-for="(item, index) in progression.bonus_criteria" :key="item.id" class="lab-record">
            <legend>加分项 {{ index + 1 }}</legend>
            <label class="lab-field">选做关<select v-model="item.stage_id">
              <option v-if="!optionalStages.some(stage => stage.id === item.stage_id)" :value="item.stage_id" disabled>原关卡不再是选做，请重新选择</option>
              <option v-for="stage in optionalStages" :key="stage.id" :value="stage.id">{{ stage.title || stage.id }}</option>
            </select></label>
            <label class="lab-field">加分项名称<input v-model.trim="item.name" maxlength="200" /></label>
            <label class="lab-field">加分说明<textarea v-model.trim="item.description" maxlength="3000" rows="2" /></label>
            <label class="lab-field">最高加分<input v-model.number="item.max_score" type="number" min="0.01" max="100" step="0.01" /></label>
            <button type="button" class="btn btn-ghost btn-sm" @click="progression.bonus_criteria.splice(index, 1)">删除加分项</button>
          </fieldset>
          <button type="button" class="btn btn-secondary btn-sm" :disabled="!optionalStages.length || progression.bonus_criteria.length >= 30" @click="addBonus">添加加分项</button>
        </details>
        <details>
          <summary>关后 AI 学习反馈</summary>
          <label><input v-model="progression.feedback.enabled" type="checkbox" /> 启用 AI 学习反馈</label>
          <fieldset v-for="(item, index) in progression.feedback.criteria" :key="item.id" class="lab-record">
            <legend>反馈维度 {{ index + 1 }}</legend>
            <label class="lab-field">维度名称<input v-model.trim="item.name" maxlength="200" /></label>
            <label class="lab-field">维度说明<textarea v-model.trim="item.description" maxlength="3000" rows="2" /></label>
            <button type="button" class="btn btn-ghost btn-sm" @click="progression.feedback.criteria.splice(index, 1)">删除反馈维度</button>
          </fieldset>
          <button type="button" class="btn btn-secondary btn-sm" :disabled="progression.feedback.criteria.length >= 30" @click="addFeedbackCriterion">添加反馈维度</button>
        </details>

        <div class="stage-create">
          <h4>圈选连续内容建立关卡</h4>
          <p v-if="!visibleCells.length" class="lab-muted">Notebook 还没有可圈选的单元格。</p>
          <div v-else class="lab-grid">
            <label class="lab-field">起始单元格
              <select v-model.number="rangeStart" aria-label="起始单元格">
                <option v-for="(cell, index) in visibleCells" :key="cell.id" :value="index">{{ cellLabel(cell) }}</option>
              </select>
            </label>
            <label class="lab-field">结束单元格
              <select v-model.number="rangeEnd" aria-label="结束单元格">
                <option v-for="(cell, index) in visibleCells" :key="cell.id" :value="index">{{ cellLabel(cell) }}</option>
              </select>
            </label>
          </div>
          <div v-if="visibleCells.length" class="lab-actions">
            <button class="btn btn-secondary btn-sm" type="button" :disabled="!canCreateRange" @click="addStageFromRange">建立关卡（{{ rangeCellIds.length }} 个单元格）</button>
            <span v-if="rangeStart > rangeEnd" class="lab-error-inline">起始单元格不能排在结束单元格之后</span>
            <span v-else-if="rangeOverlap.length" class="lab-error-inline">所选区间与已有 {{ rangeOverlap.length }} 个单元格重叠，请先调整已有环节</span>
          </div>
        </div>

        <h4>关卡目录（{{ stages.length }} / 30）</h4>
        <p v-if="!stages.length" class="lab-muted">尚未建立关卡。至少需要一个必做关才能启用分关学习。</p>
        <div class="stage-catalog">
          <article v-for="(stage, index) in stages" :key="stage.id" class="stage-card" :data-stage-id="stage.id">
            <header class="stage-card-head">
              <span class="stage-index">第 {{ index + 1 }} 关</span>
              <input v-model="stage.title" class="stage-title-input" maxlength="120" placeholder="关卡名称" aria-label="关卡名称" />
              <select v-model="stage.required" class="stage-required-select" aria-label="必做或选做">
                <option :value="true">必做</option>
                <option :value="false">选做</option>
              </select>
              <span class="stage-cell-count">{{ stageView(stage).cells.length }} 格 · {{ stageView(stage).code_cells.length }} 代码</span>
              <div class="stage-card-actions">
                <button class="btn btn-ghost btn-sm" type="button" :disabled="index === 0" @click="moveStage(index, -1)">上移</button>
                <button class="btn btn-ghost btn-sm" type="button" :disabled="index === stages.length - 1" @click="moveStage(index, 1)">下移</button>
                <button class="btn btn-ghost btn-sm" type="button" :disabled="index === stages.length - 1" @click="mergeWithNext(index)">与下一关合并</button>
                <button class="btn btn-ghost btn-sm" type="button" @click="removeStage(stage)">删除关卡</button>
              </div>
            </header>

            <div class="stage-cell-list">
              <span v-for="cell in stageView(stage).cells" :key="cell.id" class="stage-cell-chip" :class="cell.type">{{ cellLabel(cell) }}</span>
              <span v-if="!stageView(stage).cells.length" class="lab-error-inline">引用的单元格已失效，请删除关卡或重新圈选</span>
            </div>
            <p class="stage-trigger-hint">检查触发块：{{ stageView(stage).check_trigger_cell_id || '（缺少可执行代码格）' }}</p>

            <div v-if="!offeringId && codeAnswers(stage).length" class="lab-actions">
              <button v-for="cell in codeAnswers(stage)" :key="cell.id" class="btn btn-secondary btn-sm" type="button" @click="convertAnswer(stage, cell)">
                将 {{ cell.id }} 转为可填写 Markdown 报告格
              </button>
            </div>
            <div v-if="splitOptions(stage).length" class="stage-split">
              <label class="stage-inline-field">拆分关卡
                <select v-model="splitPosition[stage.id]" aria-label="拆分位置">
                  <option :value="null">选择拆分位置</option>
                  <option v-for="option in splitOptions(stage)" :key="option.index" :value="option.index">{{ option.label }}</option>
                </select>
              </label>
              <button class="btn btn-ghost btn-sm" type="button" :disabled="!splitPosition[stage.id]" @click="splitStage(stage)">拆分</button>
            </div>

            <label class="stage-inline-field">单关执行超时（秒，可留空继承运行限制）
              <input :value="stage.timeout_seconds ?? ''" type="number" min="10" max="86400" placeholder="继承" @input="stage.timeout_seconds = $event.target.value === '' ? null : Number($event.target.value)" />
            </label>

            <section class="stage-checks" aria-label="关卡检查规则">
              <h5>程序检查（{{ checksOf(stage).length }}）</h5>
              <p v-if="stage.required !== false && !checksOf(stage).some((check) => check.required !== false)" class="lab-error-inline">必做关至少需要一项“必过”检查</p>
              <div v-for="check in checksOf(stage)" :key="check.id" class="stage-check-row" :data-check-id="check.id">
                <div class="stage-check-summary">
                  <span class="lab-pill">{{ checkSummary(check) }}</span>
                  <button class="btn btn-ghost btn-sm" type="button" @click="toggleCheckRequired(check)">{{ check.required === false ? '设为必过' : '设为非必过' }}</button>
                  <button class="btn btn-ghost btn-sm" type="button" @click="editingCheckId = editingCheckId === check.id ? null : check.id">{{ editingCheckId === check.id ? '收起编辑' : '编辑规则' }}</button>
                  <button class="btn btn-ghost btn-sm" type="button" @click="removeCheck(check)">删除</button>
                </div>
                <StageCheckEditor
                  v-if="editingCheckId === check.id"
                  :model-value="check"
                  :cells="stageView(stage).code_cells"
                  :entry-kind="kind"
                  :entry-id="entryId"
                  :offering-id="offeringId"
                  :disabled="disabled || busyAction !== ''"
                  @update:model-value="replaceCheck(check.id, $event)"
                  @remove="removeCheck(check)"
                />
              </div>
              <div class="lab-actions">
                <select v-model="draftKind[stage.id]" class="stage-check-kind" aria-label="新增检查类型">
                  <option :value="undefined">新增检查类型</option>
                  <option v-for="(label, key) in { numeric_range: '数值范围', numeric_close: '数值近似', shape: '形状', stdout: '输出检查', table: '表格结构', array: '数组/标签', plot: '图表基础', python: '私有 Python' }" :key="key" :value="key">{{ label }}</option>
                </select>
                <select v-model="draftCell[stage.id]" class="stage-check-cell" aria-label="新增检查代码格">
                  <option :value="undefined">默认最后一格</option>
                  <option v-for="cell in stageView(stage).code_cells" :key="cell.id" :value="cell.id">{{ cell.id }}</option>
                </select>
                <button class="btn btn-secondary btn-sm" type="button" :disabled="!stageView(stage).code_cells.length" @click="addCheck(stage)">添加检查规则</button>
              </div>
            </section>

            <section class="stage-report" aria-label="报告格设置">
              <h5>报告格</h5>
              <p v-if="!reportCellOptions(stage).length" class="lab-muted">本关没有“学生填写”的 Markdown，可先在编辑器中将讲解块设为“学生填写”。</p>
              <label v-for="cell in reportCellOptions(stage)" :key="cell.id" class="stage-report-check">
                <input type="checkbox" :checked="(stage.report_cell_ids || []).includes(cell.id)" @change="toggleReportCell(stage, cell.id)" />
                {{ cell.id }}
              </label>
            </section>

            <section class="stage-reference" aria-label="参考解答配对">
              <h5>参考解答配对 <span class="lab-pill">{{ referenceMappedCount.get(stage.id) || 0 }} 格已配对</span></h5>
              <label class="stage-inline-field">参考单元格 ID（逗号分隔）
                <input :value="referenceCellIds(stage.id)" placeholder="例如 ref-c1, ref-c2" @change="setReferenceCellIds(stage.id, $event.target.value)" />
              </label>
            </section>

            <section v-if="baselineFor(stage.id)" class="stage-baseline" aria-label="参考试跑逐关结果">
              <h5>参考试跑</h5>
              <p :class="`stage-baseline-status ${baselineTone(baselineFor(stage.id))}`">
                {{ statusLabel(baselineFor(stage.id).status || (baselineFor(stage.id).passed ? 'succeeded' : 'failed')) }}
                <span v-if="baselineFor(stage.id).elapsed_seconds != null"> · {{ baselineFor(stage.id).elapsed_seconds }} 秒</span>
                <span v-if="baselineFor(stage.id).checks?.length"> · {{ baselineFor(stage.id).checks.filter(baselineCheckPassed).length }}/{{ baselineFor(stage.id).checks.length }} 项通过</span>
              </p>
              <p v-if="baselineFor(stage.id).negative_verified === true" class="lab-notice">反例验证已通过</p>
              <ul v-if="baselineFor(stage.id).checks?.length" class="stage-baseline-checks">
                <li v-for="item in baselineFor(stage.id).checks" :key="item.id">{{ baselineCheckPassed(item) ? '通过' : '未通过' }} · {{ item.id }}<span v-if="item.message">：{{ item.message }}</span></li>
              </ul>
            </section>
          </article>
        </div>

        <div class="stage-issues" aria-label="关卡校验结果">
          <h4>映射与规则检查</h4>
          <p v-if="!issues.length" class="lab-notice">关卡映射与检查规则完整，可保存并参考试跑。</p>
          <div v-else class="stage-issue-groups">
            <div v-if="errors.length" class="lab-error" role="alert">
              <strong>发布前需修复 {{ errors.length }} 项：</strong>
              <ul><li v-for="issue in errors" :key="issue.code + issue.message + (issue.stage_id || '')">{{ issue.message }}</li></ul>
            </div>
            <div v-if="warnings.length" class="lab-notice" role="status">
              <strong>提醒（不阻止保存）{{ warnings.length }} 项：</strong>
              <ul><li v-for="issue in warnings" :key="issue.code + issue.message + (issue.stage_id || '')">{{ issue.message }}</li></ul>
            </div>
          </div>
        </div>

        <div class="stage-reference-import">
          <h4>参考 Notebook 导入与配对</h4>
          <p class="lab-muted">参考导入独立于学生版导入，用于确认参考解答与各关卡的对应关系；状态：{{ referenceStatusLabel }}。</p>
          <div class="lab-actions">
            <label class="btn btn-secondary btn-sm">导入参考 Notebook（.ipynb）<input type="file" accept=".ipynb,application/json" class="hidden-input" :disabled="disabled || busyAction !== ''" @change="importReference" /></label>
            <button class="btn btn-ghost btn-sm" type="button" @click="syncReferenceStatus">刷新配对状态</button>
          </div>
          <div v-if="referenceCandidates.length" class="stage-reference-pool">
            <p class="lab-muted">待确认候选 {{ referenceCandidates.length }} 条：选择对应关卡并确认，配对写入该关参考单元格。</p>
            <div v-for="candidate in referenceCandidates" :key="candidate.cell_id" class="stage-reference-candidate">
              <span>{{ candidate.title || candidate.cell_id }}<span v-if="candidate.similarity"> · 相似度 {{ Number(candidate.similarity).toFixed(2) }}</span></span>
              <select v-model="candidateStageSelection[candidate.cell_id]" aria-label="候选配对关卡">
                <option :value="undefined">选择关卡</option>
                <option v-for="stage in stages" :key="stage.id" :value="stage.id">{{ stage.title || stage.id }}</option>
              </select>
              <button class="btn btn-ghost btn-sm" type="button" @click="confirmCandidate(candidate)">确认配对</button>
            </div>
          </div>
        </div>

        <div class="stage-generate">
          <h4>检查规则草稿</h4>
          <p class="lab-muted">AI 辅助根据关卡与代码格生成检查规则草稿；生成结果进入本稿，需教师逐项确认并参考试跑通过后才能发布。</p>
          <button class="btn btn-secondary btn-sm" type="button" :disabled="!stages.length || disabled || busyAction !== ''" @click="generateChecks">
            {{ busyAction === 'generate' ? '生成中…' : '根据关卡生成检查规则' }}
          </button>
        </div>

        <details class="stage-preview">
          <summary>学生状态预览</summary>
          <p class="lab-muted">模拟学生通过进度，检查学生视角的未解锁、可开始、未通过、程序通过、教师确认与待重新验证状态。</p>
          <div class="lab-grid">
            <label class="lab-field">已通过到第几关
              <select v-model.number="previewPosition" aria-label="已通过到第几关">
                <option :value="0">尚未开始</option>
                <option v-for="(stage, index) in stages" :key="stage.id" :value="index">{{ index + 1 }}. {{ stage.title || stage.id }} 之前</option>
                <option :value="stages.length">全部通过</option>
              </select>
            </label>
            <label class="lab-field">当前关状态
              <select v-model="previewActiveState" aria-label="当前关状态">
                <option value="available">可开始</option>
                <option value="not_passed">未通过</option>
                <option value="program_passed">程序通过</option>
                <option value="teacher_confirmed">教师确认</option>
                <option value="needs_reverify">待重新验证</option>
              </select>
            </label>
          </div>
          <ol class="student-preview-list">
            <li v-for="stage in previewStages" :key="stage.id" class="student-preview-item">
              <span class="stage-index">{{ stage.index + 1 }}</span>
              <span class="student-preview-title">{{ stage.title || stage.id }}</span>
              <span class="lab-pill">{{ stage.required === false ? '选做' : '必做' }}</span>
              <span class="stage-state-badge" :class="stageStateTone(stage.preview_state)">{{ stageStateLabel(stage.preview_state) }}</span>
            </li>
          </ol>
        </details>
      </fieldset>
    </template>

    <ConfirmDialog
      v-if="showDisableConfirm"
      title="停用分关学习"
      message="停用后学生回到整份 Notebook 流程，已配置的关卡与检查不会发布。确定停用？"
      confirm-text="停用"
      danger
      @cancel="showDisableConfirm = false"
      @confirm="confirmDisable"
    />
  </section>
</template>
<style scoped>
.stage-editor { margin-block: var(--space-4); border-top: 1px solid var(--border); padding-top: var(--space-3); min-width: 0; }
.stage-editor-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: var(--space-2); }
.stage-editor-head h3 { margin: 0; }
.stage-enable { margin: 0; }
.stage-editor-body { border: 0; padding: 0; margin: var(--space-3) 0 0; min-width: 0; }
.stage-create, .stage-reference-import, .stage-generate, .stage-preview, .stage-issues { margin-block: var(--space-4); }
.stage-create h4, .stage-reference-import h4, .stage-generate h4, .stage-issues h4, .stage-catalog + .stage-issues h4 { margin: 0 0 var(--space-2); font-size: var(--text-base); }
.stage-runtime { border: 1px solid var(--border); border-radius: var(--radius-sm); padding: var(--space-3); }
.stage-catalog { display: flex; flex-direction: column; gap: var(--space-3); }
.stage-card { border: 1px solid var(--border); border-radius: var(--radius-md); padding: var(--space-3); background: var(--surface); min-width: 0; }
.stage-card-head { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2); }
.stage-index { font-weight: 600; white-space: nowrap; }
.stage-title-input { flex: 1 1 180px; min-width: 120px; padding: var(--space-1) var(--space-2); border: 1px solid var(--border-strong); border-radius: var(--radius-sm); background: var(--surface); color: var(--fg); font: inherit; }
.stage-required-select, .stage-check-kind, .stage-check-cell { padding: var(--space-1) var(--space-2); border: 1px solid var(--border-strong); border-radius: var(--radius-sm); background: var(--surface); color: var(--fg); font: inherit; }
.stage-cell-count { color: var(--muted); font-size: var(--text-xs); }
.stage-card-actions { display: flex; flex-wrap: wrap; gap: 4px; margin-left: auto; }
.stage-cell-list { display: flex; flex-wrap: wrap; gap: var(--space-1); margin-block: var(--space-2); }
.stage-cell-chip { border-radius: var(--radius-sm); padding: 1px 6px; font-size: var(--text-xs); background: var(--surface-subtle); color: var(--muted); overflow-wrap: anywhere; }
.stage-cell-chip.code { color: var(--accent); }
.stage-trigger-hint { margin: 0 0 var(--space-2); color: var(--muted); font-size: var(--text-xs); }
.stage-split, .stage-inline-field { display: inline-flex; flex-wrap: wrap; align-items: center; gap: var(--space-2); margin: 0 var(--space-3) var(--space-2) 0; font-size: var(--text-xs); color: var(--muted); }
.stage-inline-field input { min-width: 180px; padding: var(--space-1) var(--space-2); border: 1px solid var(--border-strong); border-radius: var(--radius-sm); background: var(--surface); color: var(--fg); font: inherit; }
.stage-checks, .stage-report, .stage-reference, .stage-baseline { margin-block: var(--space-3); border-top: 1px dashed var(--border); padding-top: var(--space-2); }
.stage-checks h5, .stage-report h5, .stage-reference h5, .stage-baseline h5 { margin: 0 0 var(--space-2); font-size: var(--text-sm); }
.stage-check-row { margin-block: var(--space-2); }
.stage-check-summary { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2); }
.stage-report-check { display: inline-flex; align-items: center; gap: var(--space-1); margin-right: var(--space-3); font-size: var(--text-xs); }
.stage-reference-candidates { margin-bottom: var(--space-2); }
.stage-reference-candidate { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: var(--space-2); padding: var(--space-1) 0; border-bottom: 1px dashed var(--border); font-size: var(--text-xs); }
.stage-baseline-checks { margin: var(--space-1) 0 0; padding-left: var(--space-4); font-size: var(--text-xs); color: var(--muted); }
.stage-baseline-status { font-size: var(--text-xs); color: var(--muted); margin: 0; }
.stage-baseline-status.passed { color: var(--success); }
.stage-baseline-status.failed { color: var(--danger); }
.stage-issue-groups ul { margin: var(--space-1) 0 0; padding-left: var(--space-4); }
.lab-error-inline { color: var(--danger); font-size: var(--text-xs); }
.student-preview-list { list-style: none; padding: 0; margin: var(--space-2) 0 0; display: flex; flex-direction: column; gap: var(--space-1); }
.student-preview-item { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2); font-size: var(--text-sm); }
.student-preview-title { flex: 1 1 160px; overflow-wrap: anywhere; }
.stage-state-badge { border-radius: var(--radius-full); padding: 1px 8px; font-size: var(--text-xs); background: var(--surface-subtle); color: var(--muted); }
.stage-state-badge.passed { background: var(--success-bg, var(--accent-soft)); color: var(--success, var(--accent)); }
.stage-state-badge.failed { background: var(--danger-bg); color: var(--danger); }
.stage-state-badge.available { background: var(--accent-soft); color: var(--accent); }
.stage-state-badge.stale { background: var(--warning-bg, var(--accent-soft)); color: var(--warning, var(--accent)); }
.stage-state-badge.locked { opacity: 0.8; }
.hidden-input { position: absolute; width: 1px; height: 1px; opacity: 0; }
</style>
