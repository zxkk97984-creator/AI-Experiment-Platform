<script setup>
// C04 正式判题规则（作业题评分版本面板）
// - 业务版本序号统一显示为「第 N 版」；数据库记录 ID 只出现在审计详情中
// - 保留 转换预检 → 生成草稿 → 确认并冻结 → 启用 的独立步骤
// - 每次确认 / 启用前展示内容指纹与影响预览；启用前核查阻塞项
// - 全部确认交互使用统一 TeacherDialog
import { computed, onMounted, ref, watch } from 'vue'
import { gradingVersionsAPI } from '../../api/gradingVersions.js'
import TeacherDialog from '../teacher/ui/TeacherDialog.vue'
import { activateGradingVersion } from './gradingVersionGateway.js'

const props = defineProps({
  questionId: { type: Number, required: true },
  // assignment（作业题）| exam（考试题）：端点前缀与权限范围不同
  kind: { type: String, default: 'assignment' },
})
const emit = defineEmits(['state'])

const versions = ref([])
const currentVersionId = ref(null)
const loading = ref(false)
const busy = ref(false)
const stage = ref('')
const error = ref('')
const notice = ref('')
const previewSummary = ref(null)
const preflight = ref(null)
const expandedId = ref(null)
const caseRows = ref([])
const pendingAction = ref(null)

const STATUS_LABELS = { draft: '待确认', confirmed: '已冻结 · 待启用', active: '启用中', retired: '已退役' }
const SOURCE_LABELS = { manual: '手工编写', converted_from_pytest: 'pytest 转换', ai_draft: 'AI 草稿' }

function statusLabel(status) {
  return STATUS_LABELS[status] || status
}
function sourceLabel(source) {
  return SOURCE_LABELS[source] || source || '-'
}
function shortDigest(digest) {
  return String(digest || '').slice(0, 12)
}
function versionLabel(version) {
  return version && version.version != null ? `第${version.version}版` : '版本'
}

const formOpen = ref(false)
const formEntry = ref('')
const formError = ref('')
const formRows = ref([])

function addCaseRow() {
  const index = formRows.value.length + 1
  formRows.value.push({
    id: `F1-${index}`, group: 'F1', dimension: 'F', maxScore: 60,
    input: '', expected: '', compare: 'literal', absTol: '1e-9', exceptionType: 'ValueError',
  })
}

/**
 * 业务文案清洗：后端在阻塞/警告/错误消息中会附带「（记录 ID 9104）」等内部主键，
 * 界面列表、详情与确认弹窗只展示业务版本序号；记录 ID 仅保留在折叠的审计详情中。
 */
function sanitizeBusinessText(value) {
  return String(value ?? '')
    // 括号内的记录 ID：第 1 版（记录 ID 9104）/ (记录ID: 9104)
    .replace(/[（(]\s*(?:版本)?(?:记录\s*ID|记录\s*主键|数据库\s*ID|record\s*id)\s*[:：#]?\s*\d+\s*[）)]/gi, '')
    // 无括号的「记录 ID 9104」片段（含可选前置分隔符）
    .replace(/\s*[,，;；]?\s*(?:版本)?(?:记录\s*ID|记录\s*主键|数据库\s*ID|record\s*id)\s*[:：#]?\s*\d+/gi, '')
    // 清理删除后遗留的空括号与多余空白，不改变其余业务文案
    .replace(/[（(]\s*[）)]/g, '')
    .replace(/[ \t]{2,}/g, ' ')
    .replace(/\s+([，。；：、])/g, '$1')
    .trim()
}

function blockersOf(data) {
  if (!data || typeof data !== 'object') return []
  const raw = data.blocking_items ?? data.blockers ?? data.blocking ?? data.issues ?? []
  const list = Array.isArray(raw) ? raw : (raw ? [raw] : [])
  return list.map((item) => {
    const text = typeof item === 'string'
      ? item
      : (item?.message || item?.detail || item?.reason || item?.label || item?.code || String(item))
    return sanitizeBusinessText(text)
  }).filter(Boolean)
}
function warningsOf(data) {
  if (!data || typeof data !== 'object') return []
  const raw = data.warning_items ?? data.warnings ?? []
  const list = Array.isArray(raw) ? raw : (raw ? [raw] : [])
  return list.map((item) => sanitizeBusinessText(typeof item === 'string' ? item : (item?.message || item?.detail || item?.code || ''))).filter(Boolean)
}
function isReady(data) {
  if (!data) return true
  if (typeof data.ready === 'boolean') return data.ready
  return blockersOf(data).length === 0
}
const preflightBlocking = computed(() => blockersOf(preflight.value))
const preflightWarnings = computed(() => warningsOf(preflight.value))
const preflightReady = computed(() => isReady(preflight.value))
const rawBlockers = computed(() => {
  const raw = preflight.value?.blockers
  return Array.isArray(raw) ? raw : []
})
// 激活确认时，候选版本「尚未启用」与「有在途任务（可显式确认）」属于预期/可确认的门禁；
// 其余阻塞项（Rubric 未绑定、权重非法、摘要不一致等）必须先在服务端处理，不能绕过。
function isActivationExpectedBlocker(item) {
  if (typeof item === 'string') return /在途|排队或判题中/.test(item)
  return item?.code === 'IN_FLIGHT_GRADING' || item?.code === 'GRADING_VERSION_NOT_ACTIVE'
    || item?.reason === 'in_flight_grading' || item?.reason === 'status_confirmed_not_active'
    || /在途|排队或判题中/.test(String(item?.message || ''))
}
function isInFlightBlocker(item) {
  if (typeof item === 'string') return /在途|排队或判题中/.test(item)
  return item?.code === 'IN_FLIGHT_GRADING' || item?.reason === 'in_flight_grading'
    || /在途|排队或判题中/.test(String(item?.message || ''))
}
const impact = computed(() => {
  const p = preflight.value || {}
  return {
    inFlight: Number(p.in_flight ?? p.inflight ?? 0),
    unboundLegacy: Number(p.unbound_legacy ?? p.unbound ?? 0),
    startedExams: Number(p.started_exams ?? p.startedExamCount ?? 0),
  }
})
const preflightSteps = computed(() => {
  const raw = Array.isArray(preflight.value?.steps) ? preflight.value.steps : []
  const labels = { done: '已完成', pending: '待处理', blocked: '待处理', ok: '已完成', warning: '提示', pass: '已完成' }
  return raw.map((step) => ({
    key: step.key || step.label,
    label: step.label || step.key || '步骤',
    status: ['blocked', 'fail', 'failed', 'error'].includes(step.status) ? 'blocked' : (step.done === true || ['done', 'ok', 'passed', 'active'].includes(step.status) ? 'done' : 'pending'),
    statusText: labels[step.status] || (step.done ? '已完成' : '待处理'),
  }))
})
const candidateVersion = computed(() => preflight.value?.candidate_version || null)

const currentVersion = computed(() => versions.value.find((item) => item.id === currentVersionId.value)
  || versions.value.find((item) => item.status === 'active') || null)
const currentVersionLabel = computed(() => currentVersion.value ? versionLabel(currentVersion.value) : '')
const expandedVersion = computed(() => versions.value.find((item) => item.id === expandedId.value) || null)
const expandedVersionLabel = computed(() => expandedVersion.value ? versionLabel(expandedVersion.value) : '')

const unconfirmedDraft = computed(() => {
  const drafts = versions.value.filter((item) => item.status === 'draft')
  if (!drafts.length) return null
  const activeVersion = versions.value.find((item) => item.status === 'active')
  const newest = drafts[0]
  if (!activeVersion) return newest
  return newest.version > activeVersion.version ? newest : null
})

function emitState() {
  const active = versions.value.find((item) => item.status === 'active') || null
  emit('state', {
    questionId: props.questionId,
    loading: loading.value,
    error: error.value,
    currentVersionId: currentVersionId.value,
    activeVersion: active ? { id: active.id, version: active.version, status: active.status, spec_digest: active.spec_digest } : null,
    latestDraft: unconfirmedDraft.value ? { id: unconfirmedDraft.value.id, version: unconfirmedDraft.value.version, status: unconfirmedDraft.value.status } : null,
    hasActive: Boolean(active),
    versions: versions.value.map((item) => ({ id: item.id, version: item.version, status: item.status, spec_digest: item.spec_digest })),
    preflightReady: preflight.value ? preflightReady.value : null,
    preflightBlocked: preflightBlocking.value,
  })
}

async function saveForm() {
  formError.value = ''
  if (!formEntry.value.trim()) {
    formError.value = '请填写入口函数'
    return
  }
  if (!formRows.value.length) {
    formError.value = '至少需要一个用例'
    return
  }
  busy.value = true
  stage.value = 'form'
  try {
    const groups = new Map()
    for (const row of formRows.value) {
      if (!row.id || !row.group || !row.input || !row.expected) {
        throw new Error('每行都必须填写用例 ID、组、输入与期望值')
      }
      if (!groups.has(row.group)) {
        groups.set(row.group, {
          id: row.group, name: row.group, dimension: row.dimension,
          max_score: Number(row.maxScore) || 0, cases: [],
        })
      }
      const input = await gradingVersionsAPI.encodeLiteral(row.input)
      const expected = await gradingVersionsAPI.encodeLiteral(row.expected)
      let compare = { kind: row.compare }
      if (row.compare === 'float') compare = { kind: 'float', abs_tol: Number(row.absTol) || 0, rel_tol: 0 }
      if (row.compare === 'exception') compare = { kind: 'exception', types: [row.exceptionType] }
      groups.get(row.group).cases.push({
        id: row.id, input: input.data.value, expected: expected.data.value, compare,
      })
    }
    const payload = {
      schema_version: 1, entry_function: formEntry.value.trim(), execution_model: 'data_v1',
      binary_cases: [], groups: [...groups.values()],
    }
    const created = await gradingVersionsAPI.createDraft(
      props.questionId, { payload, entry_function: formEntry.value.trim() }, props.kind)
    notice.value = `已生成草稿${versionLabel(created.data)}，请确认并冻结后启用`
    formRows.value = []
    formOpen.value = false
    await load()
  } catch (err) {
    formError.value = messageOf(err)
  } finally {
    busy.value = false
    stage.value = ''
  }
}

async function toggleCases(version) {
  if (expandedId.value === version.id) {
    expandedId.value = null
    caseRows.value = []
    return
  }
  busy.value = true
  error.value = ''
  try {
    const { data } = await gradingVersionsAPI.detail(version.id, props.kind)
    expandedId.value = version.id
    caseRows.value = flattenCases(data.payload)
  } catch (err) {
    error.value = messageOf(err)
  } finally {
    busy.value = false
  }
}

function flattenCases(payload) {
  const rows = []
  for (const item of payload?.binary_cases || []) {
    rows.push({
      id: item.id,
      group: '可信二元用例',
      dimension: 'binary',
      compare: item.compare?.kind || 'literal',
      expectedType: item.expected?.t || '-',
    })
  }
  for (const group of payload?.groups || []) {
    for (const item of group.cases || []) {
      rows.push({
        id: item.id,
        group: group.id,
        dimension: group.dimension,
        compare: item.compare?.kind || 'literal',
        expectedType: item.expected?.t || '-',
      })
    }
  }
  return rows
}

function messageOf(err) {
  return sanitizeBusinessText(err?.response?.data?.detail?.message || err?.message || '操作失败')
}

// 迟到响应防护：切题后旧请求的结果一律丢弃（A05）
let loadGeneration = 0

/** 清空全部本地状态：切题/换 kind 时必须调用，避免残留上一题的版本与对话框。 */
function resetState() {
  versions.value = []
  currentVersionId.value = null
  previewSummary.value = null
  preflight.value = null
  caseRows.value = []
  expandedId.value = null
  pendingAction.value = null
  notice.value = ''
  error.value = ''
  formError.value = ''
  formRows.value = []
}

async function load() {
  const generation = ++loadGeneration
  loading.value = true
  error.value = ''
  try {
    const { data } = await gradingVersionsAPI.list(props.questionId, props.kind)
    if (generation !== loadGeneration) return
    versions.value = data.items || []
    currentVersionId.value = data.current_grading_version_id || null
    // 兼容仅返回状态、未带 current id 的旧响应：以 active 行作为当前启用
    if (!currentVersionId.value) {
      const active = versions.value.find((item) => item.status === 'active')
      if (active) currentVersionId.value = active.id
    }
    await loadPreflight()
  } catch (err) {
    if (generation !== loadGeneration) return
    error.value = messageOf(err)
  } finally {
    if (generation === loadGeneration) {
      loading.value = false
      emitState()
    }
  }
}

// 题目或类型变化：立即清空并重新加载；在途请求的结果因 generation 不匹配被丢弃
watch(() => [props.questionId, props.kind], () => {
  resetState()
  load()
})

async function loadPreflight() {
  const generation = loadGeneration
  try {
    const { data } = await gradingVersionsAPI.preflight(props.questionId, props.kind)
    if (generation !== loadGeneration) return
    preflight.value = data
  } catch {
    // 预检失败不阻断版本列表（后端仍会在启用时强制门禁）
    if (generation === loadGeneration) preflight.value = null
  }
}

async function preview() {
  busy.value = true
  stage.value = 'preview'
  error.value = ''
  notice.value = ''
  try {
    const { data } = await gradingVersionsAPI.convertPreview(props.questionId, {}, props.kind)
    previewSummary.value = data.summary ? {
      ...data.summary,
      reasons: (data.summary.reasons || []).map(sanitizeBusinessText),
      notes: (data.summary.notes || []).map(sanitizeBusinessText),
    } : data.summary
    notice.value = data.summary.convertible_count
      ? `预检完成：可转换 ${data.summary.convertible_count} 条（尚未写入任何版本）`
      : '预检完成：没有可自动转换的用例，请人工改写'
  } catch (err) {
    error.value = messageOf(err)
  } finally {
    busy.value = false
    stage.value = ''
  }
}

async function aiGenerate() {
  busy.value = true
  stage.value = 'ai'
  error.value = ''
  notice.value = ''
  try {
    const { data } = await gradingVersionsAPI.aiGenerate(props.questionId, {
      entry_function: formEntry.value.trim() || undefined,
    })
    notice.value = `AI 已生成草稿${versionLabel(data.version)}（${data.summary.convertible_count} 条用例，需确认并冻结后启用）`
    await load()
  } catch (err) {
    error.value = messageOf(err)
  } finally {
    busy.value = false
    stage.value = ''
  }
}

function apply() {
  pendingAction.value = {
    title: '按逐例隔离规则生成新版本？',
    message: '每个测试用例会在独立容器中运行，模块状态不会跨用例共享。依赖共享状态的旧测试不能作为等价迁移，请先转人工处理或明确接受新规则。',
    confirmText: '确认新规则并生成草稿',
    run: runConversionApply,
  }
}

async function runConversionApply() {
  busy.value = true
  stage.value = 'apply'
  error.value = ''
  try {
    const { data } = await gradingVersionsAPI.convertApply(
      props.questionId, { confirm_isolated_case_v2: true }, props.kind)
    notice.value = `已生成草稿${versionLabel(data.version)}，请确认并冻结后启用`
    previewSummary.value = data.summary ? {
      ...data.summary,
      reasons: (data.summary.reasons || []).map(sanitizeBusinessText),
      notes: (data.summary.notes || []).map(sanitizeBusinessText),
    } : data.summary
    await load()
  } catch (err) {
    error.value = messageOf(err)
  } finally {
    busy.value = false
    stage.value = ''
  }
}

function confirm(version) {
  pendingAction.value = {
    title: `确认并冻结${versionLabel(version)}？`,
    message: '确认后本次规则内容与内容指纹将被冻结。该版本采用逐例独立容器语义：依赖跨用例共享状态的旧测试需转人工处理或作为新规则重新创建。',
    confirmText: '确认并冻结',
    fingerprint: version.spec_digest,
    impact: { ...impact.value },
    run: () => gradingVersionsAPI.confirm(version.id, version.spec_digest, props.kind, true),
    success: `${versionLabel(version)}已确认并冻结，可继续启用`,
  }
}

async function activate(version) {
  await loadPreflight()
  emitState()
  const blocked = Boolean(preflight.value) && !preflightReady.value
  const raw = rawBlockers.value
  const onlyExpected = !blocked || (raw.length
    ? raw.every(isActivationExpectedBlocker)
    : impact.value.inFlight > 0)
  if (blocked && !onlyExpected) {
    error.value = `暂不能启用${versionLabel(version)}：${preflightBlocking.value.join('；') || '仍有阻塞项未处理'}`
    return
  }
  const needsAck = blocked && (impact.value.inFlight > 0 || raw.some(isInFlightBlocker))
  const reasons = needsAck ? preflightBlocking.value.join('；') : ''
  const body = {
    expected_version_id: version.id,
    ...(version.spec_digest ? { expected_spec_digest: version.spec_digest } : {}),
  }
  if (preflight.value && Object.prototype.hasOwnProperty.call(preflight.value, 'expected_active_version_id')) {
    body.expected_active_version_id = preflight.value.expected_active_version_id ?? null
  }
  if (needsAck) body.acknowledge_in_flight = true
  pendingAction.value = {
    title: `启用${versionLabel(version)}？`,
    message: needsAck
      ? `影响面核查未通过：${reasons || '存在在途任务'}。确认继续将显式确认忽略在途任务的影响。`
      : '启用后新提交绑定该版本；同题旧的启用版本将自动退役（历史绑定与已开始考试不受影响）。',
    confirmText: needsAck ? '仍然启用' : '启用',
    danger: needsAck,
    fingerprint: version.spec_digest,
    impact: { ...impact.value },
    run: () => activateGradingVersion(version.id, body, { kind: props.kind, acknowledgeInFlight: needsAck }),
    success: `${versionLabel(version)}已启用`,
  }
}

function retire(version) {
  pendingAction.value = {
    title: `退役${versionLabel(version)}？`,
    message: '退役只禁止新绑定；已开始的考试与历史提交仍按原版本判题。',
    confirmText: '退役',
    danger: true,
    fingerprint: version.spec_digest,
    impact: { ...impact.value },
    run: () => gradingVersionsAPI.retire(version.id, props.kind),
    success: `${versionLabel(version)}已退役`,
  }
}

async function runPendingAction() {
  const action = pendingAction.value
  if (!action) return
  pendingAction.value = null
  busy.value = true
  error.value = ''
  try {
    await action.run()
    // Some actions (conversion/AI generation) already write their own notice
    // and refresh the list; avoid overwriting that result or issuing a duplicate load.
    if (action.success) {
      notice.value = action.success
      await load()
    }
  } catch (err) {
    error.value = messageOf(err)
  } finally {
    busy.value = false
  }
}

function cancelPendingAction() {
  if (busy.value) return
  pendingAction.value = null
}

onMounted(load)

defineExpose({ load, preview, apply, toggleCases, addCaseRow, saveForm, aiGenerate, blockersOf, sanitizeBusinessText })
</script>

<template>
  <div class="gv-panel">
    <div class="gv-head">
      <h4>可信数据判题（评分版本）</h4>
      <span v-if="currentVersion" class="gv-current" data-testid="gv-current">
        当前启用：{{ currentVersionLabel }}
      </span>
      <span v-else-if="currentVersionId" class="gv-current" data-testid="gv-current">当前启用：启用中</span>
      <span v-else class="gv-current gv-current--none" data-testid="gv-current-none">未启用</span>
    </div>

    <p class="gv-hint">
      数据用例在平台侧比较，容器只回传实际值。转换与 AI 结果都只是草稿，
      必须依次「确认并冻结」→「启用」后才会生效。新版本每个用例都会启动独立容器；依赖跨用例共享状态的旧测试需转人工，
      或按这条新规则重新确认。启用只影响新提交，已开始的考试与历史提交不受影响。
    </p>

    <div v-if="unconfirmedDraft" class="gv-draft-hint" data-testid="gv-draft-hint" role="status">
      存在未确认草稿 <strong>{{ versionLabel(unconfirmedDraft) }}</strong>：
      需先「确认并冻结」再「启用」，否则不会影响任何提交。
    </div>

    <div v-if="preflight" class="gv-preflight" data-testid="gv-preflight">
      <p class="gv-impact-title"><strong>启用前影响预览</strong></p>
      <p class="gv-impact-counts">
        在途任务 <strong>{{ impact.inFlight }}</strong> ·
        无基线历史 <strong>{{ impact.unboundLegacy }}</strong> ·
        进行中考试 <strong>{{ impact.startedExams }}</strong>
      </p>
      <p v-if="impact.inFlight > 0" class="gv-block">有在途任务：启用前需明确确认影响范围。</p>
      <p v-if="candidateVersion" class="gv-candidate" data-testid="gv-candidate">
        当前核对：{{ candidateVersion.version_number != null ? `第${candidateVersion.version_number}版` : '评分版本' }}
        <template v-if="candidateVersion.spec_digest"> · 内容指纹 <code>{{ shortDigest(candidateVersion.spec_digest) }}</code></template>
      </p>
      <ol v-if="preflightSteps.length" class="gv-steps" data-testid="gv-steps">
        <li v-for="step in preflightSteps" :key="step.key" :class="`is-${step.status}`">
          <span>{{ step.label }}</span><em>{{ step.statusText }}</em>
        </li>
      </ol>
      <ul v-if="preflightBlocking.length" class="gv-blocking" data-testid="gv-blocking">
        <li v-for="(item, index) in preflightBlocking" :key="'blk' + index">{{ item }}</li>
      </ul>
      <ul v-if="preflightWarnings.length" class="gv-warnings" data-testid="gv-warnings">
        <li v-for="(item, index) in preflightWarnings" :key="'warn' + index">{{ item }}</li>
      </ul>
      <p v-if="preflightReady && !impact.inFlight" class="gv-ok">影响面核查通过，可按步骤确认并启用。</p>
    </div>

    <div v-if="error" class="gv-error" role="alert" data-testid="gv-error">{{ error }}</div>
    <div v-if="notice" class="gv-notice" role="status" data-testid="gv-notice">{{ notice }}</div>

    <div class="gv-actions">
      <button class="ta-btn ta-btn-sm gv-btn" :disabled="busy" data-testid="gv-preview" @click="preview">
        {{ busy && stage === 'preview' ? '预检中…' : '转换预检（pytest → 数据用例）' }}
      </button>
      <button
        class="ta-btn ta-btn-sm gv-btn"
        :disabled="busy || !previewSummary || previewSummary.convertible_count === 0"
        data-testid="gv-apply"
        @click="apply"
      >
        {{ busy && stage === 'apply' ? '生成中…' : '生成草稿版本' }}
      </button>
      <button class="ta-btn ta-btn-sm gv-btn" :disabled="busy" data-testid="gv-refresh" @click="load">刷新</button>
      <button
        v-if="kind === 'assignment'"
        class="ta-btn ta-btn-sm gv-btn"
        :disabled="busy"
        data-testid="gv-ai-generate"
        @click="aiGenerate"
      >
        {{ busy && stage === 'ai' ? 'AI 生成中…' : 'AI 生成草稿' }}
      </button>
    </div>

    <!-- 预检结果：只报告，不写库 -->
    <div v-if="previewSummary" class="gv-preview" data-testid="gv-preview-result">
      <p>
        可转换 <strong>{{ previewSummary.convertible_count }}</strong> 条 ·
        需人工处理 <strong>{{ previewSummary.unsupported_count }}</strong> 条
        <span v-if="previewSummary.fully_convertible" class="gv-ok">（全部可转换）</span>
      </p>
      <ul v-if="previewSummary.reasons?.length" class="gv-reasons">
        <li v-for="(reason, index) in previewSummary.reasons" :key="index">{{ reason }}</li>
      </ul>
      <p v-for="(note, index) in previewSummary.notes || []" :key="'n' + index" class="gv-note">
        {{ note }}
      </p>
    </div>

    <!-- 逐例表单：手工维护数据用例（保存即生成新草稿） -->
    <section class="gv-form">
      <button class="ta-btn ta-btn-sm gv-btn" :disabled="busy" data-testid="gv-form-toggle" @click="formOpen = !formOpen">
        {{ formOpen ? '收起用例表单' : '新建草稿（逐例表单）' }}
      </button>
      <div v-if="formOpen" class="gv-form-body" data-testid="gv-form">
        <div class="gv-form-row">
          <label>入口函数
            <input v-model="formEntry" class="ta-input gv-input" data-testid="gv-form-entry" placeholder="double_first" />
          </label>
          <button class="ta-btn ta-btn-sm gv-btn" :disabled="busy" data-testid="gv-form-add" @click="addCaseRow">添加用例</button>
        </div>
        <div class="gv-form-table-wrap">
          <table class="gv-table gv-form-table">
            <thead>
              <tr>
                <th>用例 ID</th><th>组</th><th>维度</th><th>组满分</th>
                <th>输入（位置参数元组，如 (1, 2)）</th><th>期望值字面量</th><th>比较规则</th><th></th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(row, index) in formRows" :key="index" :data-testid="`gv-form-row-${index}`">
                <td><input v-model="row.id" class="ta-input gv-input gv-input--sm" /></td>
                <td><input v-model="row.group" class="ta-input gv-input gv-input--sm" /></td>
                <td>
                  <select v-model="row.dimension" class="ta-select gv-input gv-input--sm">
                    <option value="F">F 功能</option><option value="R">R 边界</option>
                  </select>
                </td>
                <td><input v-model.number="row.maxScore" type="number" min="1" class="ta-input gv-input gv-input--sm" /></td>
                <td><input v-model="row.input" class="ta-input gv-input" placeholder="(1, 2)" /></td>
                <td><input v-model="row.expected" class="ta-input gv-input" placeholder="3" /></td>
                <td>
                  <select v-model="row.compare" class="ta-select gv-input gv-input--sm">
                    <option value="literal">字面量相等</option>
                    <option value="identity">is None/True/False</option>
                    <option value="float">浮点容差</option>
                    <option value="exception">期望异常</option>
                  </select>
                  <input
                    v-if="row.compare === 'float'"
                    v-model="row.absTol"
                    class="ta-input gv-input gv-input--sm"
                    :data-testid="`gv-form-tol-${index}`"
                    placeholder="abs_tol 1e-9"
                  />
                  <input
                    v-if="row.compare === 'exception'"
                    v-model="row.exceptionType"
                    class="ta-input gv-input gv-input--sm"
                    placeholder="ValueError"
                  />
                </td>
                <td><button class="ta-btn ta-btn-sm gv-btn" @click="formRows.splice(index, 1)">删除</button></td>
              </tr>
            </tbody>
          </table>
        </div>
        <p v-if="formError" class="gv-form-error" data-testid="gv-form-error">{{ formError }}</p>
        <button class="ta-btn ta-btn-sm gv-btn" :disabled="busy || !formRows.length" data-testid="gv-form-save" @click="saveForm">
          {{ busy && stage === 'form' ? '保存中…' : '保存为新草稿' }}
        </button>
      </div>
    </section>

    <div v-if="loading" class="gv-loading">加载中…</div>
    <div v-else-if="versions.length" class="gv-table-wrap">
      <table class="gv-table">
        <thead>
          <tr><th>版本</th><th>状态</th><th>来源</th><th>用例</th><th>内容指纹</th><th>操作</th></tr>
        </thead>
        <tbody>
          <tr v-for="version in versions" :key="version.id" :data-testid="`gv-row-${version.id}`">
            <td class="gv-version-cell"><strong>{{ versionLabel(version) }}</strong></td>
            <td>
              <span :class="['gv-status', `gv-status--${version.status}`]">{{ statusLabel(version.status) }}</span>
            </td>
            <td>{{ sourceLabel(version.source_kind) }}</td>
            <td>{{ version.case_count }}</td>
            <td class="gv-digest" :title="`完整内容指纹：${version.spec_digest || '—'}`">{{ shortDigest(version.spec_digest) || '—' }}</td>
            <td>
              <div class="gv-row-actions">
                <button
                  class="ta-btn ta-btn-sm gv-btn"
                  :disabled="busy"
                  :data-testid="`gv-cases-${version.id}`"
                  @click="toggleCases(version)"
                >{{ expandedId === version.id ? '收起用例' : '查看用例' }}</button>
                <button
                  v-if="version.status === 'draft'"
                  class="ta-btn ta-btn-sm ta-btn-primary gv-btn"
                  :disabled="busy"
                  :data-testid="`gv-confirm-${version.id}`"
                  @click="confirm(version)"
                >确认并冻结</button>
                <button
                  v-if="version.status === 'confirmed'"
                  class="ta-btn ta-btn-sm ta-btn-primary gv-btn"
                  :disabled="busy"
                  :data-testid="`gv-activate-${version.id}`"
                  @click="activate(version)"
                >启用</button>
                <button
                  v-if="version.status === 'active'"
                  class="ta-btn ta-btn-sm gv-btn"
                  :disabled="busy"
                  :data-testid="`gv-retire-${version.id}`"
                  @click="retire(version)"
                >退役</button>
                <span v-if="version.status === 'retired'" class="gv-muted">历史版本可读</span>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <div v-if="caseRows.length" class="gv-cases" data-testid="gv-cases">
      <p class="gv-cases-title">用例明细（{{ expandedVersionLabel }}）</p>
      <div class="gv-table-wrap">
        <table class="gv-table">
          <thead><tr><th>用例</th><th>组</th><th>维度</th><th>比较规则</th><th>期望值类型</th></tr></thead>
          <tbody>
            <tr v-for="row in caseRows" :key="row.id" :data-testid="`gv-case-${row.id}`">
              <td>{{ row.id }}</td><td>{{ row.group }}</td><td>{{ row.dimension }}</td>
              <td>{{ row.compare }}</td><td>{{ row.expectedType }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
    <p v-else-if="!versions.length && !loading" class="gv-empty" data-testid="gv-empty">暂无评分版本</p>

    <details v-if="versions.length" class="gv-audit" data-testid="gv-audit-details">
      <summary>审计详情（技术信息）</summary>
      <p>界面与接口中的版本序号均为业务版本序号；以下记录 ID 仅用于审计与接口定位：</p>
      <ul>
        <li v-for="version in versions" :key="'audit-' + version.id">{{ versionLabel(version) }} → 记录 ID {{ version.id }} · 指纹 {{ version.spec_digest || '—' }}</li>
      </ul>
    </details>

    <TeacherDialog
      :model-value="Boolean(pendingAction)"
      :title="pendingAction?.title || '操作确认'"
      size="confirm"
      :busy="busy"
      :close-on-backdrop="!busy"
      @update:model-value="(value) => { if (!value) cancelPendingAction() }"
    >
      <div v-if="pendingAction" class="gv-confirm" data-testid="gv-confirm">
        <p class="gv-confirm-message">{{ pendingAction.message }}</p>
        <dl v-if="pendingAction.fingerprint || pendingAction.impact" class="gv-confirm-meta">
          <div v-if="pendingAction.fingerprint">
            <dt>内容指纹</dt>
            <dd><code>{{ shortDigest(pendingAction.fingerprint) }}</code><small>完整值随确认提交，用于核对版本未被替换</small></dd>
          </div>
          <template v-if="pendingAction.impact">
            <div>
              <dt>影响预览</dt>
              <dd>在途任务 {{ pendingAction.impact.inFlight }} · 无基线历史 {{ pendingAction.impact.unboundLegacy }} · 进行中考试 {{ pendingAction.impact.startedExams }}</dd>
            </div>
          </template>
        </dl>
      </div>
      <template #footer>
        <button type="button" class="ta-btn" data-cancel :disabled="busy" data-testid="gv-confirm-cancel" @click="cancelPendingAction">取消</button>
        <button
          type="button"
          class="ta-btn"
          :class="pendingAction?.danger ? 'ta-btn-danger' : 'ta-btn-primary'"
          :disabled="busy"
          data-testid="gv-confirm-primary"
          @click="runPendingAction"
        >{{ busy ? '处理中…' : (pendingAction?.confirmText || '确认') }}</button>
      </template>
    </TeacherDialog>
  </div>
</template>

<style scoped>
.gv-panel { padding: 0; color: var(--ta-ink, #222a29); }
.gv-head { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.gv-head h4 { margin: 0; font: 600 18px/1.35 var(--ta-title-font, Georgia, "Songti SC", serif); }
.gv-current { display: inline-flex; align-items: center; min-height: 24px; padding: 2px 9px; border-radius: 4px; background: var(--ta-selected, #e1ebe3); color: var(--ta-green, #136548); font-size: 12px; font-weight: 600; }
.gv-current--none { background: #eef0ec; color: #5c6864; font-weight: 500; }
.gv-hint { margin: 8px 0 12px; color: #5c6864; font-size: 13px; line-height: 1.7; }
.gv-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 12px; }
.gv-btn { min-height: 32px; padding-inline: 10px; font-size: 13px; }
.gv-draft-hint { padding: 10px 12px; margin-bottom: 10px; border-left: 3px solid #b67b25; background: var(--ta-warm, #fff6df); color: #694817; font-size: 13px; }
.gv-form { margin: 12px 0; }
.gv-form-body { margin-top: 10px; padding: 12px; border: 1px solid #e1e4df; border-radius: 4px; background: #fafaf7; }
.gv-form-row { display: flex; align-items: center; gap: 10px; margin-bottom: 10px; font-size: 13px; flex-wrap: wrap; }
.gv-form-row label { display: inline-flex; align-items: center; gap: 8px; }
.gv-input { width: 100%; min-height: 32px; height: 32px; padding: 4px 7px; font-size: 13px; }
.gv-input--sm { max-width: 104px; }
.gv-form-table-wrap { overflow-x: auto; }
.gv-form-table { min-width: 760px; }
.gv-form-error { color: var(--ta-danger, #a23e33); font-size: 13px; }
.gv-cases { margin-top: 14px; }
.gv-cases-title { margin: 0 0 6px; font-size: 13px; font-weight: 600; color: #2c3835; }
.gv-preflight { padding: 12px 14px; margin-bottom: 12px; border: 1px solid #dfe4dc; border-radius: 4px; background: #fafaf7; font-size: 13px; }
.gv-preflight p { margin: 0 0 4px; }
.gv-impact-title { color: #26322f; }
.gv-impact-counts { color: #3d4a46; }
.gv-blocking, .gv-warnings { margin: 6px 0 0; padding-left: 18px; color: #7a3028; }
.gv-candidate { margin-top: 6px !important; color: #3d4a46; }
.gv-candidate code { font-family: var(--ta-mono, Consolas, monospace); font-size: 12px; color: #202827; }
.gv-steps { list-style: none; margin: 8px 0 0; padding: 0; display: flex; flex-wrap: wrap; gap: 6px; counter-reset: gv-step; }
.gv-steps li { display: inline-flex; align-items: center; gap: 6px; padding: 3px 8px; border-radius: 4px; background: #eef0ec; color: #46534f; font-size: 12px; }
.gv-steps li::before { counter-increment: gv-step; content: counter(gv-step) "."; color: #6b7772; }
.gv-steps li.is-done { background: var(--ta-selected, #e1ebe3); color: var(--ta-green, #136548); }
.gv-steps li.is-blocked { background: #faeae6; color: #8d352b; }
.gv-steps li em { font-style: normal; font-size: 11px; opacity: .85; }
.gv-warnings { color: #8a5417; }
.gv-block { color: var(--ta-danger, #a23e33); }
.gv-error { padding: 9px 12px; margin-bottom: 10px; border-left: 3px solid var(--ta-danger, #a23e33); background: var(--ta-danger-bg, #faeae6); color: #7a3028; font-size: 13px; }
.gv-notice { padding: 9px 12px; margin-bottom: 10px; border-left: 3px solid var(--ta-green, #136548); background: #eef4ef; color: #28483c; font-size: 13px; }
.gv-preview { padding: 10px 12px; margin-bottom: 12px; border: 1px solid #e1e4df; border-radius: 4px; background: #fafaf7; font-size: 13px; }
.gv-preview p { margin: 0 0 4px; }
.gv-reasons { margin: 6px 0 0 18px; color: #5c6864; }
.gv-note { margin: 6px 0 0; color: #5c6864; }
.gv-ok { color: var(--ta-green, #136548); }
.gv-table-wrap { width: 100%; overflow-x: auto; }
.gv-table { width: 100%; border-collapse: collapse; font-size: 13px; }
.gv-table th { height: 38px; padding: 8px 10px; border-bottom: 1px solid #cfd5cf; background: #f6f6f2; text-align: left; font-weight: 500; color: #37433f; white-space: nowrap; }
.gv-table td { padding: 9px 10px; border-bottom: 1px solid #e1e4df; text-align: left; vertical-align: middle; }
.gv-version-cell strong { font-weight: 600; color: #202827; white-space: nowrap; }
.gv-status { display: inline-flex; align-items: center; padding: 2px 8px; border-radius: 4px; font-size: 12px; white-space: nowrap; }
.gv-status--draft { background: #fcf1df; color: #8a5417; }
.gv-status--confirmed { background: var(--ta-info-bg, #edf3f8); color: #2e5f8f; }
.gv-status--active { background: var(--ta-selected, #e1ebe3); color: var(--ta-green, #136548); }
.gv-status--retired { background: #eef0ec; color: #5c6864; }
.gv-digest { font-family: var(--ta-mono, Consolas, monospace); color: #5c6864; white-space: nowrap; }
.gv-row-actions { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
.gv-muted { color: #5c6864; font-size: 12px; }
.gv-loading, .gv-empty { color: #5c6864; font-size: 13px; padding: 10px 0; }
.gv-audit { margin-top: 14px; color: #5c6864; font-size: 12px; }
.gv-audit summary { cursor: pointer; color: #3d4a46; }
.gv-audit p { margin: 8px 0 4px; }
.gv-audit ul { margin: 0; padding-left: 18px; line-height: 1.8; overflow-wrap: anywhere; }
.gv-confirm-message { margin: 0; color: #2c3835; font-size: 15px; line-height: 1.75; }
.gv-confirm-meta { margin: 16px 0 0; border-top: 1px solid #eef0ec; padding-top: 10px; display: grid; gap: 10px; }
.gv-confirm-meta div { display: grid; grid-template-columns: 76px minmax(0, 1fr); gap: 10px; align-items: start; }
.gv-confirm-meta dt { color: #6b7772; font-size: 12px; padding-top: 2px; }
.gv-confirm-meta dd { margin: 0; color: #2c3835; font-size: 13px; line-height: 1.6; }
.gv-confirm-meta dd small { display: block; color: #6b7772; font-size: 12px; }
.gv-confirm-meta code { font-family: var(--ta-mono, Consolas, monospace); font-size: 13px; color: #202827; }
@media (max-width: 640px) {
  .gv-confirm-meta div { grid-template-columns: 1fr; gap: 2px; }
}
</style>
