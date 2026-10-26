<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import ConfirmDialog from '../components/ui/ConfirmDialog.vue'
import AppIcon from '../components/ui/AppIcon.vue'
import { useAuthStore } from '../stores/auth.js'
import { gradebookAPI } from '../api/gradebook.js'
import { downloadBlob, errorMessage } from '../api/accountManagement.js'
import { formatDateTime } from '../utils/format.js'

const route = useRoute()
const props = defineProps({ courseId: { type: [String, Number], default: null } })
const auth = useAuthStore()
const isStudent = computed(() => auth.user?.role === 'student')
const offerings = ref([])
const offeringId = ref('')
const data = ref(null)
const config = ref([])
const history = ref([])
const viewing = ref(null)
const busy = ref(false)
const loading = ref(false)
const draftLoading = ref(false)
const error = ref('')
const message = ref('')
const reason = ref('')
const selectedStudent = ref(null)
const entryForm = ref([])
const adjustmentStudent = ref('')
const adjustmentScore = ref('')
const adjustmentReason = ref('')
let requestVersion = 0
let pageActive = true
let snapshotRequestVersion = 0
let requestedSnapshotId = null
let configOfferingId = null
const configOpen = ref(false)
const chosenOffering = computed(() => offerings.value.find(item => String(item.id) === String(offeringId.value)))
const readOnly = computed(() => isStudent.value || chosenOffering.value?.read_only || data.value?.read_only)
const currentSnapshot = computed(() => viewing.value || data.value?.snapshot)
const shownConfig = computed(() => viewing.value ? viewing.value.payload.config : isStudent.value ? currentSnapshot.value?.payload.config || [] : data.value?.config || [])
const columns = computed(() => shownConfig.value.flatMap(group => group.columns))
const rows = computed(() => viewing.value || isStudent.value ? currentSnapshot.value?.payload.rows || [] : data.value?.draft?.rows || [])
const rosterCount = computed(() => data.value?.roster_count ?? (data.value?.draft ? rows.value.length : null))
const draftReady = computed(() => isStudent.value || Boolean(viewing.value) || readOnly.value || Boolean(data.value?.draft))
const weightTotal = computed(() => config.value.reduce((sum, item) => sum + Number(item.weight || 0), 0))
const blockers = computed(() => data.value?.draft?.blockers || [])
// 自定义比例栏目里新自动关联的分项：未分配比例，暂不参与总评，也不能发布。
const pendingColumns = computed(() => (isStudent.value || viewing.value ? [] : config.value
  .flatMap(category => category.columns).filter(column => column.allocation_status === 'pending')))
const restoreReason = ref('')
const restoreConfirm = ref(false)
const sourceKinds = { manual: '人工录入', assignment: '作业', exam: '考试', experiment: '实验' }
const states = { scored: '已评分', pending: '待评分', missing: '确认缺交', missing_pending: '缺交待确认', exempt: '免修', auto: '来源成绩' }
const createKey = (prefix) => `${prefix}-${crypto.randomUUID()}`

function isCurrentBook(version, selectedOffering) {
  return pageActive && version === requestVersion && selectedOffering === offeringId.value
}
function returnToDraft() {
  snapshotRequestVersion++
  requestedSnapshotId = null
  viewing.value = null
  selectedStudent.value = null
  error.value = ''
}
async function load({ includeDraft = false } = {}) {
  if (!pageActive) return false
  const current = ++requestVersion
  const selectedOffering = offeringId.value
  returnToDraft()
  data.value = null; history.value = []; config.value = []
  busy.value = false; message.value = ''; loading.value = Boolean(selectedOffering); draftLoading.value = false
  if (!selectedOffering) { configOfferingId = null; configOpen.value = false; return true }
  try {
    const [result, snapshots] = await Promise.all([
      gradebookAPI.read(selectedOffering, { include_draft: includeDraft }),
      gradebookAPI.snapshots(selectedOffering),
    ])
    if (!isCurrentBook(current, selectedOffering)) return false
    data.value = result.data
    config.value = JSON.parse(JSON.stringify(result.data.config || []))
    history.value = snapshots.data.items || []
    // 首次进入或切换班级时按修订决定展开；同一班级保存后保留用户的展开状态。
    if (configOfferingId !== String(selectedOffering)) {
      configOpen.value = result.data.revision === 0
      configOfferingId = String(selectedOffering)
    }
    return true
  } catch (e) {
    if (isCurrentBook(current, selectedOffering)) error.value = errorMessage(e)
    return false
  } finally { if (isCurrentBook(current, selectedOffering)) loading.value = false }
}
async function loadDraft() {
  if (!pageActive || isStudent.value || viewing.value || readOnly.value) return false
  if (!data.value || data.value.draft) return Boolean(data.value?.draft)
  if (draftLoading.value) return false
  const current = requestVersion
  const selectedOffering = offeringId.value
  draftLoading.value = true
  error.value = ''
  try {
    const result = await gradebookAPI.read(selectedOffering, { include_draft: true })
    if (!isCurrentBook(current, selectedOffering)) return false
    data.value = result.data
    config.value = JSON.parse(JSON.stringify(result.data.config || []))
    return true
  } catch (e) {
    if (isCurrentBook(current, selectedOffering)) error.value = errorMessage(e)
    return false
  } finally {
    if (isCurrentBook(current, selectedOffering)) draftLoading.value = false
  }
}
function refresh() {
  return load({ includeDraft: Boolean(data.value?.draft) })
}
onMounted(async () => {
  try {
    const result = await gradebookAPI.offerings()
    if (!pageActive) return
    offerings.value = (result.data.items || []).filter(item => props.courseId == null || String(item.course_id) === String(props.courseId))
    const requested = route.params.offeringId || route.query.offering_id
    const selected = offerings.value.find(item => String(item.id) === String(requested))
    if (requested && !selected) {
      error.value = '该授课班级不属于当前课程或无权访问，请选择当前课程的班级。'
      return
    }
    offeringId.value = String(selected?.id || offerings.value[0]?.id || '')
    await load()
  } catch (e) { if (pageActive) error.value = errorMessage(e) }
})
onUnmounted(() => {
  pageActive = false
  requestVersion++
  snapshotRequestVersion++
})
async function mutate(action, success, allowReadOnly = false, { refreshDraft = false } = {}) {
  if (busy.value || (readOnly.value && !allowReadOnly)) return false
  const selectedOffering = offeringId.value
  const keepDraft = Boolean(data.value?.draft) || refreshDraft
  let current = requestVersion
  const isCurrent = () => isCurrentBook(current, selectedOffering)
  busy.value = true; error.value = ''; message.value = ''
  try {
    await action()
    if (!isCurrent()) return false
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
  config.value.push({ key, title: '新栏目', weight: '0', columns: [{ key: createKey('column'), title: '新分项', weight: '100', source_kind: 'manual', source_id: null, selection: 'highest' }] })
}
function addColumn(category) { category.columns.push({ key: createKey('column'), title: '新分项', weight: '0', source_kind: 'manual', source_id: null, selection: 'highest' }) }
function isCustomMode(category) { return category.weight_mode === 'custom' }
function changeMode(category, mode) {
  category.weight_mode = mode
  // 等权栏目由分项数量决定比例：清掉旧的显式比例，避免切换后仍按旧比例计算。
  if (mode !== 'custom') for (const column of category.columns) column.weight = null
}
function saveConfig() {
  // 输入框清空得到 ''，与「未分配」null 同义；统一按 null 提交，避免 422。
  const categories = config.value.map(category => ({
    ...category,
    columns: category.columns.map(column => column.weight === '' ? { ...column, weight: null } : column),
  }))
  return mutate(() => gradebookAPI.configure(offeringId.value, { expected_revision: data.value.revision, categories }), '栏目与比例已保存。成绩仍需审核后发布。', false, { refreshDraft: true })
}
function restoreDefault() {
  return mutate(() => gradebookAPI.restoreDefault(offeringId.value,
    { expected_revision: data.value.revision, reason: restoreReason.value }),
  '已按课程默认模板重建本班栏目与比例，请重新核对分项。', false, { refreshDraft: true }).then(saved => {
    restoreConfirm.value = false
    if (saved) restoreReason.value = ''
    return saved
  })
}
function editStudent(student) {
  selectedStudent.value = student
  entryForm.value = columns.value.map(column => {
    const cell = student.cells[column.key]
    let state = cell?.state === 'missing_pending' ? 'auto' : cell?.state || 'pending'
    if (column.source_kind !== 'manual' && state === 'scored' && cell?.source?.kind !== 'manual') state = 'auto'
    if (cell?.source?.missing_confirmation_reason) state = 'missing'
    return { column_key: column.key, title: column.title, source_kind: column.source_kind, state,
      score: state === 'scored' ? cell?.score || '' : '', reason: cell?.source?.reason || cell?.source?.missing_confirmation_reason || '' }
  })
}
function saveEntries() {
  const entries = entryForm.value.map(entry => ({ student_id: selectedStudent.value.student_id, column_key: entry.column_key,
    state: entry.state, score: entry.state === 'scored' ? entry.score : null, reason: entry.reason || null }))
  return mutate(() => gradebookAPI.entries(offeringId.value, { expected_revision: data.value.revision, entries }), '分项草稿已保存，官方成绩版本保持不变。')
}
function adjust(clear = false) {
  return mutate(() => gradebookAPI.adjustment(offeringId.value, { expected_revision: data.value.revision,
    student_id: Number(adjustmentStudent.value), score: clear ? null : adjustmentScore.value, reason: adjustmentReason.value }), '总分调整已保存到草稿，发布后学生可见。')
}
async function publish(archive = false) {
  const selectedOffering = offeringId.value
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
    viewing.value = result.data; selectedStudent.value = null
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
function columnWeight(category) { return category.columns.reduce((sum, col) => sum + Number(col.weight || 0), 0) }
function cellLabel(cell) { return cell?.score ?? states[cell?.state] ?? '—' }
function cellTone(cell) {
  if (!cell) return 'empty'
  if (cell.state === 'scored') return 'scored'
  if (cell.state === 'auto' && cell.score !== null && cell.score !== undefined) return 'scored'
  if (cell.state === 'missing') return 'missing'
  if (cell.state === 'exempt') return 'exempt'
  return 'pending'
}
function cellHint(cell) {
  if (!cell) return ''
  if (cell.state === 'pending' || cell.state === 'missing_pending') return cell.message || states[cell.state] || ''
  if (cell.state === 'missing') return '确认缺交'
  if (cell.state === 'exempt') return '免修'
  if (cell.state === 'auto') return sourceKinds[cell.source?.kind] || '来源成绩'
  return ''
}
</script>

<template>
    <div class="gradebook-page">
      <section v-if="offerings.length" class="panel gb-context" aria-label="成绩簿上下文">
        <div class="gb-context-main">
          <span class="gb-context-mark" aria-hidden="true"><AppIcon name="course" :size="18" /></span>
          <label class="offering-picker">
            <span class="gb-field-label">当前课程的班级 / 学期</span>
            <DsSelect v-model="offeringId" aria-label="选择成绩所属授课班级" @change="load()">
              <option value="">请选择授课班级</option>
              <option v-for="offering in offerings" :key="offering.id" :value="String(offering.id)">{{ offering.class_name }} · {{ offering.term_name }}</option>
            </DsSelect>
          </label>
        </div>
        <div class="gb-context-side">
          <div class="gb-context-status">
            <template v-if="!isStudent && data">
              <span class="badge" :class="data.snapshot ? 'badge-success' : 'badge-neutral'">
                <span class="dot" aria-hidden="true"></span>
                {{ data.snapshot ? `官方版本 ${data.snapshot.revision}` : '尚未发布' }}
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
      </section>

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

        <section v-if="!isStudent" class="metric-strip" aria-label="成绩簿概览">
          <div class="metric">
            <span class="m-value">{{ rosterCount ?? '—' }}</span>
            <span class="m-label">学生</span>
            <span class="m-sub">当前班级名单</span>
          </div>
          <div class="metric">
            <span class="m-value">{{ data.revision }}</span>
            <span class="m-label">当前修订</span>
            <span class="m-sub">保存草稿后递增</span>
          </div>
          <div class="metric em">
            <span class="m-value">{{ data.snapshot?.revision ?? '—' }}</span>
            <span class="m-label">官方版本</span>
            <span class="m-sub">学生可见的已发布版本</span>
          </div>
          <div class="metric" :class="{ warn: blockers.length && !viewing }">
            <span class="m-value">{{ viewing ? '—' : blockers.length }}</span>
            <span class="m-label">待处理项</span>
            <span class="m-sub">发布前需清零</span>
          </div>
        </section>

        <details v-if="!isStudent && !readOnly && !viewing" class="account-panel gb-config" :open="configOpen" @toggle="configOpen = $event.target.open">
          <summary class="gb-config-summary">
            <span class="gb-summary-mark" aria-hidden="true"><AppIcon name="settings" :size="16" /></span>
            <span class="gb-summary-main">
              <span class="gb-summary-title">栏目与比例</span>
              <span class="gb-summary-sub">{{ config.length }} 个一级栏目 · 当前修订 {{ data.revision }}</span>
            </span>
            <span class="gb-summary-tags">
              <span class="badge" :class="weightTotal === 100 ? 'badge-success' : 'badge-warning'">一级合计 {{ weightTotal }}%</span>
              <span v-if="pendingColumns.length" class="badge badge-warning">{{ pendingColumns.length }} 个待分配</span>
              <span class="gb-chevron" aria-hidden="true"><AppIcon name="chevron-down" :size="16" /></span>
            </span>
          </summary>
          <div class="gb-config-body">
            <p class="gb-hint">一级栏目比例合计 100%；各栏目内二级分项比例也合计 100%。分项统一按百分制计算。同一来源只能计入一次。</p>
            <form class="gb-config-form" @submit.prevent="saveConfig">
              <div class="gb-category-list">
                <section v-for="(category, index) in config" :key="category.key" class="category-editor">
                  <div class="category-heading">
                    <span class="category-index" aria-hidden="true">{{ String(index + 1).padStart(2, '0') }}</span>
                    <label>一级栏目名称<input v-model="category.title" class="input" required maxlength="120" /></label>
                    <label>总成绩占比 %<input v-model="category.weight" class="input" type="number" min="0" max="100" step="0.0001" required /></label>
                    <label>同类任务计分<DsSelect :model-value="category.weight_mode || 'equal'" aria-label="同类任务计分方式" @update:model-value="changeMode(category, $event)"><option value="equal">默认等权（按分项数均分）</option><option value="custom">自定义比例</option></DsSelect></label>
                    <button type="button" class="btn btn-ghost btn-sm" :disabled="config.length === 1" @click="config.splice(index, 1)">删除栏目</button>
                  </div>
                  <div class="column-list">
                    <div v-for="(col, colIndex) in category.columns" :key="col.key" class="column-editor">
                      <label>二级分项<input v-model="col.title" class="input" required maxlength="120" /></label>
                      <label v-if="isCustomMode(category)">栏目内占比 %<input v-model="col.weight" class="input" type="number" min="0" max="100" step="0.0001" :required="col.allocation_status !== 'pending'" :placeholder="col.allocation_status === 'pending' ? '待分配' : ''" /></label>
                      <span v-else class="equal-field">
                        <span class="equal-label">栏目内占比 %</span>
                        <span class="equal-note" :title="`${col.title} 与该栏目其它分项等权`">等权分项</span>
                      </span>
                      <label>成绩来源<DsSelect v-model="col.source_kind" @change="col.source_id = null"><option v-for="(label, kind) in sourceKinds" :key="kind" :value="kind">{{ label }}</option></DsSelect></label>
                      <label v-if="col.source_kind !== 'manual'">本班教学活动<DsSelect v-model.number="col.source_id" required><option :value="null">请选择来源</option><option v-for="source in data.sources.filter(source => source.kind === col.source_kind)" :key="`${source.kind}-${source.id}`" :value="source.id">{{ source.title }}</option></DsSelect></label>
                      <label v-if="['assignment', 'experiment'].includes(col.source_kind)">取分规则<DsSelect v-model="col.selection"><option value="highest">最高已发布分</option><option value="latest">最新已发布分</option></DsSelect></label>
                      <button type="button" class="btn btn-ghost btn-sm" :disabled="category.columns.length === 1" @click="category.columns.splice(colIndex, 1)">删除分项</button>
                      <small v-if="col.allocation_status === 'pending'" class="pending-note">待分配：该自动关联分项暂不计入总评，发布正式总评前必须为它确认栏目内比例。</small>
                      <small v-if="col.source_kind === 'experiment'" class="gb-hint">实验平台已有选定成绩时，始终使用平台选定的已发布版本。</small>
                    </div>
                  </div>
                  <div class="category-foot">
                    <span v-if="isCustomMode(category)" class="gb-subtotal">二级比例合计 {{ columnWeight(category) }}%</span>
                    <span v-else class="gb-hint">该栏目按分项数量等权计分</span>
                    <button type="button" class="btn btn-ghost btn-sm" @click="addColumn(category)">
                      <AppIcon name="plus" :size="14" /><span>添加二级分项</span>
                    </button>
                  </div>
                </section>
              </div>
              <p class="gb-hint">改变分项的成绩来源或删除分项，会清理该分项的未发布录入；已有官方版本保留。</p>
              <div v-if="pendingColumns.length" class="gb-callout gb-callout--warning" role="status">
                <AppIcon name="warning" :size="16" />
                <span>有 {{ pendingColumns.length }} 个自动关联分项尚未分配栏目内比例（{{ pendingColumns.map(column => column.title).join('、') }}），确认分配前不能发布正式总评。</span>
              </div>
              <div class="gb-config-footer">
                <div class="gb-total">
                  <span class="gb-total-label" :class="{ 'is-warn': weightTotal !== 100 }">一级比例合计 {{ weightTotal }}%</span>
                  <span class="gb-hint" :class="{ 'gb-hint--warn': weightTotal !== 100 }">{{ weightTotal === 100 ? '比例已平衡' : '需调整至 100%' }}</span>
                </div>
                <div class="gb-config-actions">
                  <button type="button" class="btn btn-secondary" @click="addCategory"><AppIcon name="plus" :size="14" /><span>添加一级栏目</span></button>
                  <button class="btn btn-primary" :disabled="busy"><AppIcon name="save" :size="14" /><span>保存栏目与比例</span></button>
                </div>
              </div>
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
            </form>
          </div>
        </details>

        <section v-if="!isStudent && !viewing && !draftReady" class="panel gb-card gb-sheet" :aria-busy="draftLoading ? 'true' : 'false'" aria-label="成绩草稿">
          <header class="gb-card-head">
            <div class="gb-card-title">
              <p class="eyebrow">草稿预览</p>
              <h2>{{ draftLoading ? '正在加载当前成绩草稿' : '成绩草稿按需加载' }}</h2>
            </div>
          </header>
          <div class="gb-card-body">
            <template v-if="draftLoading">
              <div v-for="line in 4" :key="line" class="gb-skeleton-row" aria-hidden="true"></div>
            </template>
            <template v-else>
              <p class="gb-hint">加载后会汇总最新来源成绩、计算总分并检查发布门禁；不加载不会触发整册重算，也不影响栏目设置和官方版本查看。</p>
              <div class="gb-form-actions">
                <button type="button" class="btn btn-primary" :disabled="busy" @click="loadDraft">
                  <AppIcon name="refresh" :size="14" /><span>加载当前成绩草稿</span>
                </button>
              </div>
            </template>
          </div>
        </section>

        <section v-if="rows.length || (!isStudent && data.draft)" class="panel gb-card gb-sheet" aria-labelledby="gb-sheet-title">
          <header class="gb-card-head">
            <div class="gb-card-title">
              <p class="eyebrow">{{ viewing ? '只读快照' : isStudent ? '已发布成绩' : '草稿预览' }}</p>
              <h2 id="gb-sheet-title">{{ viewing ? `历史版本 ${viewing.revision}` : isStudent ? '我的已发布成绩' : '当前成绩草稿' }}</h2>
            </div>
            <div class="gb-card-meta">
              <span v-if="!isStudent" class="badge badge-neutral">{{ rows.length }} 名学生</span>
              <span v-if="viewing" class="badge badge-info">版本 {{ viewing.revision }}</span>
              <button v-if="viewing && !isStudent" type="button" class="btn btn-secondary btn-sm" @click="returnToDraft"><AppIcon name="back" :size="14" /><span>返回当前草稿</span></button>
            </div>
          </header>
          <div class="gb-sheet-notes">
            <div v-if="isStudent && rows[0]" class="student-total">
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
            <div v-if="!isStudent && blockers.length && !viewing" class="gb-callout gb-callout--warning" role="status">
              <AppIcon name="warning" :size="16" />
              <span>{{ blockers.length }} 项尚待处理：待评分、缺交未确认或整个一级栏目免修时，不能发布。确认缺交会将未提交部分记 0 分；免修只在同一一级栏目内重新分配比例。</span>
            </div>
            <p class="gb-hint gb-scroll-hint">分项较多时，可在表格内横向滑动查看。</p>
          </div>
          <div class="grade-table-scroll">
            <table class="gb-table">
              <caption class="sr-only">课程成绩明细</caption>
              <thead>
                <tr>
                  <th class="gb-student-cell" scope="col">学号 / 姓名</th>
                  <th v-for="col in columns" :key="col.key" class="gb-col-score" scope="col" :title="col.title">
                    <span class="gb-col-title">{{ col.title }}</span>
                    <span class="gb-col-source">{{ sourceKinds[col.source_kind] || '人工录入' }}</span>
                  </th>
                  <th class="gb-total-cell" scope="col">计算总分</th>
                  <th class="gb-total-cell is-final" scope="col">最终总分</th>
                  <th v-if="!isStudent && !viewing && !readOnly" class="gb-action-cell" scope="col">操作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="student in rows" :key="student.student_id">
                  <td class="gb-student-cell">
                    <span class="gb-student-no">{{ student.student_no || '—' }}</span>
                    <span class="gb-student-name">{{ student.student_name }}</span>
                  </td>
                  <td v-for="col in columns" :key="col.key" class="gb-score-cell" :title="student.cells[col.key]?.message || ''">
                    <span class="gb-score" :class="`is-${cellTone(student.cells[col.key])}`">{{ cellLabel(student.cells[col.key]) }}</span>
                    <small v-if="cellHint(student.cells[col.key])" class="gb-cell-hint">{{ cellHint(student.cells[col.key]) }}</small>
                  </td>
                  <td class="gb-total-cell">{{ student.calculated_score ?? '待完成' }}</td>
                  <td class="gb-total-cell is-final">
                    {{ student.final_score ?? '待完成' }}
                    <small v-if="student.adjustment" class="adjustment-reason">调分：{{ student.adjustment.reason }}</small>
                  </td>
                  <td v-if="!isStudent && !viewing && !readOnly" class="gb-action-cell">
                    <button type="button" class="btn btn-secondary btn-sm" :aria-label="`编辑${student.student_name}的分项成绩`" @click="editStudent(student)"><AppIcon name="edit" :size="14" /><span>录入 / 确认</span></button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>

        <section v-if="selectedStudent && !readOnly" class="panel gb-card gb-entry">
          <header class="gb-card-head">
            <div class="gb-card-title">
              <p class="eyebrow">分项录入</p>
              <h2>{{ selectedStudent.student_name }} · 分项录入</h2>
              <p class="gb-hint">学号 {{ selectedStudent.student_no || '—' }} · 修改仅保存为草稿，不影响已发布的官方版本。</p>
            </div>
            <span class="badge badge-warning">草稿</span>
          </header>
          <form class="gb-entry-form" @submit.prevent="saveEntries">
            <div v-for="(entry, index) in entryForm" :key="entry.column_key" class="entry-editor">
              <div class="entry-title">
                <span class="entry-index" aria-hidden="true">{{ String(index + 1).padStart(2, '0') }}</span>
                <div>
                  <strong>{{ entry.title }}</strong>
                  <small>{{ sourceKinds[entry.source_kind] || '人工录入' }}</small>
                </div>
              </div>
              <div class="entry-fields">
                <label>状态<DsSelect v-model="entry.state"><option v-if="entry.source_kind !== 'manual'" value="auto">使用已发布来源成绩</option><option value="scored">{{ entry.source_kind === 'manual' ? '人工已评分' : '人工调分' }}</option><option value="pending">待评分</option><option value="missing">确认缺交（未提交部分记0）</option><option value="exempt">免修</option></DsSelect></label>
                <label v-if="entry.state === 'scored'">百分制分数<input v-model="entry.score" class="input" type="number" min="0" max="100" step="0.01" required /></label>
                <label class="entry-reason">原因<input v-model="entry.reason" class="input" maxlength="500" :required="['missing', 'exempt'].includes(entry.state) || (entry.state === 'scored' && entry.source_kind !== 'manual')" placeholder="缺交、免修或人工调分必须填写" /></label>
              </div>
            </div>
            <div class="gb-form-actions">
              <button class="btn btn-primary" :disabled="busy"><AppIcon name="save" :size="14" /><span>保存分项草稿</span></button>
              <button type="button" class="btn btn-ghost" @click="selectedStudent = null">取消</button>
            </div>
          </form>
        </section>

        <div v-if="!isStudent && !viewing && data.revision > 0 && (!readOnly || data.snapshot)" class="gb-workbench">
          <section v-if="!readOnly && draftReady" class="panel gb-card">
            <header class="gb-card-head">
              <div class="gb-card-title">
                <p class="eyebrow">手动调整</p>
                <h2>总成绩调分</h2>
              </div>
              <span class="badge badge-neutral">写入草稿</span>
            </header>
            <div class="gb-card-body">
              <p class="gb-hint gb-body-lead">调整会记录原分、修改分和原因。待评分仍须处理，调整后需重新发布学生才能看到。</p>
              <form class="adjustment-form gb-form" @submit.prevent="adjust()">
                <div class="gb-form-grid">
                  <label class="is-wide">学生<DsSelect v-model="adjustmentStudent" required><option value="">请选择</option><option v-for="student in data.draft?.rows || []" :key="student.student_id" :value="String(student.student_id)">{{ student.student_no }} · {{ student.student_name }}</option></DsSelect></label>
                  <label>最终百分制分数<input v-model="adjustmentScore" class="input" type="number" min="0" max="100" step="0.01" required /></label>
                  <label>调分原因<input v-model="adjustmentReason" class="input" required maxlength="500" /></label>
                </div>
                <div class="gb-form-actions">
                  <button class="btn btn-primary" :disabled="busy"><AppIcon name="save" :size="14" /><span>保存调分</span></button>
                  <button type="button" class="btn btn-ghost" :disabled="busy || !adjustmentStudent || !adjustmentReason.trim()" @click="adjust(true)">撤销该学生调分</button>
                </div>
              </form>
            </div>
          </section>
          <section v-if="!readOnly || data.snapshot" class="panel gb-card">
            <header class="gb-card-head">
              <div class="gb-card-title">
                <p class="eyebrow">发布门禁</p>
                <h2>审核、发布与归档</h2>
              </div>
              <span v-if="readOnly" class="badge badge-neutral">只读</span>
              <span v-else-if="!draftReady" class="badge badge-neutral">草稿未加载</span>
              <span v-else class="badge" :class="blockers.length ? 'badge-warning' : 'badge-success'">{{ blockers.length ? `${blockers.length} 项待处理` : '可以发布' }}</span>
            </header>
            <div class="gb-card-body">
              <p class="gb-hint gb-body-lead">官方版本 {{ data.snapshot?.revision || '尚未发布' }}。来源后来重新评分会出现在草稿中，已有官方分数保持不变。归档保存最近已发布的完整版本。</p>
              <div v-if="!draftReady" class="gb-form-actions">
                <button type="button" class="btn btn-secondary" :disabled="busy || draftLoading" @click="loadDraft">
                  <AppIcon name="refresh" :size="14" /><span>{{ draftLoading ? '正在加载草稿…' : '加载草稿并检查门禁' }}</span>
                </button>
              </div>
              <form class="gb-form" @submit.prevent="!readOnly && draftReady && publish()">
                <div class="gb-form-grid">
                  <label class="is-wide">发布 / 归档原因<input v-model="reason" class="input" required maxlength="500" /></label>
                </div>
                <div class="gb-form-actions">
                  <button v-if="!readOnly" class="btn btn-primary" :disabled="busy || !draftReady || blockers.length > 0"><AppIcon name="send" :size="14" /><span>发布新成绩版本</span></button>
                  <button type="button" class="btn btn-secondary" :disabled="busy || !data.snapshot || !reason.trim()" @click="publish(true)"><AppIcon name="download" :size="14" /><span>归档官方版本</span></button>
                </div>
              </form>
            </div>
          </section>
        </div>

        <section v-if="currentSnapshot || history.length" class="panel gb-card gb-versions">
          <header class="gb-card-head">
            <div class="gb-card-title">
              <p class="eyebrow">版本历史</p>
              <h2>成绩版本与导出</h2>
            </div>
            <div v-if="currentSnapshot" class="gb-card-meta">
              <button type="button" class="btn btn-secondary btn-sm" @click="exportGrades('xlsx')"><AppIcon name="download" :size="14" /><span>下载 Excel</span></button>
              <button type="button" class="btn btn-secondary btn-sm" @click="exportGrades('csv')"><AppIcon name="download" :size="14" /><span>下载 CSV</span></button>
            </div>
          </header>
          <div class="gb-versions-body">
            <p v-if="isStudent" class="gb-hint">仅显示和导出你的成绩。</p>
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

      <ConfirmDialog v-if="restoreConfirm" title="恢复为课程默认？"
        message="将用课程模板重建本班栏目与比例：本班自动关联的任务分项会被移除，未发布的人工分项草稿一并清除。已发布的官方版本与归档不受影响。"
        confirm-text="确认恢复" cancel-text="取消" :danger="true" :busy="busy"
        @confirm="restoreDefault()" @cancel="restoreConfirm = false" />
    </div>
</template>

<style scoped>
.gradebook-page { display: grid; gap: var(--space-4); min-width: 0; }

/* ── 班级上下文 ─────────────────────────────────────────────────────── */
.gb-context { display: flex; align-items: flex-end; justify-content: space-between; gap: var(--space-4); padding: var(--space-4); flex-wrap: wrap; }
.gb-context-main { display: flex; align-items: center; gap: var(--space-3); flex: 1 1 460px; min-width: 0; }
.gb-context-mark { width: 36px; height: 36px; flex: none; display: grid; place-items: center; border-radius: var(--radius-md); background: var(--accent-soft); color: var(--accent); }
.offering-picker { display: grid; gap: 4px; flex: 1; min-width: 0; max-width: 720px; }
.gb-field-label { font-size: var(--text-sm); font-weight: 500; color: var(--muted); }
.gb-context-side { display: flex; align-items: center; justify-content: flex-end; gap: var(--space-3); flex-wrap: wrap; margin-left: auto; }
.gb-context-status { display: flex; align-items: center; justify-content: flex-end; gap: var(--space-2); flex-wrap: wrap; }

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

.gb-state { display: flex; align-items: flex-start; gap: 12px; padding: 20px 18px; }
.gb-state > .app-icon { color: var(--accent); flex: none; margin-top: 2px; }
.gb-state strong { display: block; font-size: var(--text-md); }
.gb-state .gb-hint { margin-top: 3px; }
.gb-spinner .app-icon { animation: gb-spin 1s linear infinite; }
@keyframes gb-spin { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .gb-spinner .app-icon { animation: none; } }

.gb-callout { display: flex; align-items: flex-start; gap: 10px; padding: 10px 12px; border: 1px solid color-mix(in oklch, var(--warning) 34%, var(--border)); border-radius: var(--radius-md); background: var(--warning-bg); color: var(--fg); font-size: var(--text-sm); line-height: var(--lh-body); }
.gb-callout .app-icon { flex: none; color: var(--warning); margin-top: 1px; }
.gb-callout span { min-width: 0; overflow-wrap: anywhere; }

.gb-hint { margin: 0; color: var(--muted); font-size: var(--text-sm); line-height: var(--lh-body); overflow-wrap: anywhere; }

/* ── 卡片骨架 ───────────────────────────────────────────────────────── */
.gb-card { min-width: 0; }
.gb-card-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; padding: 14px 18px; border-bottom: 1px solid var(--border); flex-wrap: wrap; }
.gb-card-title { display: grid; gap: 3px; min-width: 0; }
.gb-card-title h2 { font-size: var(--text-xl); }
.gb-card-meta { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.gb-card-body { display: grid; gap: 14px; padding: 16px 18px 18px; }
.gb-body-lead { margin: 0; }

/* ── 栏目与比例 ─────────────────────────────────────────────────────── */
.gb-config { padding: 0; overflow: hidden; }
.gb-config-summary { display: flex; align-items: center; gap: 12px; padding: 14px 18px; cursor: pointer; list-style: none; user-select: none; }
.gb-config-summary::-webkit-details-marker { display: none; }
.gb-config-summary:hover { background: var(--surface-sunken); }
.gb-config[open] .gb-config-summary { border-bottom: 1px solid var(--border); }
.gb-summary-mark { width: 30px; height: 30px; flex: none; display: grid; place-items: center; border-radius: var(--radius-md); background: var(--accent-soft); color: var(--accent); }
.gb-summary-main { display: grid; gap: 2px; flex: 1; min-width: 0; }
.gb-summary-title { font-size: var(--text-md); font-weight: 600; }
.gb-summary-sub { font-size: var(--text-sm); color: var(--muted); overflow-wrap: anywhere; }
.gb-summary-tags { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; justify-content: flex-end; }
.gb-chevron { display: inline-flex; color: var(--faint); transition: transform 0.15s ease; }
.gb-config[open] .gb-chevron { transform: rotate(180deg); }
.gb-config-body { display: grid; gap: 16px; padding: 16px 18px 18px; background: var(--surface); }
.gb-config-form { display: grid; gap: 16px; }
.gb-category-list { display: grid; gap: 14px; }

.gradebook-page label { display: grid; gap: 6px; min-width: 0; font-size: var(--text-sm); font-weight: 500; color: var(--muted); }
.gradebook-page .input { width: 100%; min-width: 0; }

.category-editor { border: 1px solid var(--border); border-radius: var(--radius-md); background: var(--surface); overflow: hidden; }
.category-heading { display: flex; flex-wrap: wrap; align-items: flex-end; gap: 12px; padding: 12px 14px; background: var(--surface-subtle); border-bottom: 1px solid var(--border); }
.category-heading label { flex: 1 1 150px; }
.category-heading label:first-of-type { flex: 2 1 220px; }
.category-index { align-self: flex-end; margin-bottom: 9px; padding: 2px 6px; border-radius: var(--radius-sm); background: var(--accent-soft); color: var(--accent); font-family: var(--font-mono); font-size: var(--text-xs); }
.category-heading .btn { flex: none; }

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

.gb-restore { display: grid; gap: 12px; padding: 14px; border: 1px dashed var(--border-strong); border-radius: var(--radius-md); background: var(--surface-sunken); }
.gb-restore h3 { font-size: var(--text-md); }
.gb-restore-controls { display: flex; align-items: flex-end; gap: 10px; flex-wrap: wrap; }
.gb-restore-controls label { flex: 1 1 280px; max-width: 520px; }
.gb-restore-controls .btn { flex: none; }

/* ── 成绩表格 ───────────────────────────────────────────────────────── */
.gb-sheet-notes { display: grid; gap: 10px; padding: 12px 18px; border-bottom: 1px solid var(--border); }
.gb-scroll-hint { text-align: right; font-size: var(--text-xs); }
.student-total { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.student-total > div { display: grid; gap: 4px; padding: 14px 16px; border: 1px solid var(--border); border-radius: var(--radius-md); background: var(--surface-sunken); }
.student-total > div.is-primary { border-color: color-mix(in oklch, var(--accent) 26%, var(--border)); background: var(--accent-faint); }
.student-total span { font-size: var(--text-sm); color: var(--muted); }
.student-total strong { font-family: var(--font-mono); font-size: var(--text-3xl); line-height: 1.1; font-variant-numeric: tabular-nums; color: var(--fg); }
.student-total .is-primary strong { color: var(--accent); }
.student-total small { color: var(--faint); font-size: var(--text-xs); }

.grade-table-scroll { max-width: 100%; max-height: min(70vh, 760px); overflow: auto; overscroll-behavior: contain; }
.gb-table { width: 100%; min-width: 680px; border-collapse: collapse; font-size: var(--text-base); }
.gb-table th, .gb-table td { padding: 10px 14px; text-align: left; vertical-align: middle; white-space: nowrap; border-bottom: 1px solid var(--border); }
.gb-table thead th { position: sticky; top: 0; z-index: 2; background: var(--surface-subtle); border-bottom: 1px solid var(--border-strong); color: var(--muted); font-size: var(--text-sm); font-weight: 600; vertical-align: bottom; }
.gb-table tbody tr:last-child td { border-bottom: 0; }
.gb-table tbody tr:hover td { background: var(--surface-sunken); }
.gb-student-cell { position: sticky; left: 0; z-index: 1; min-width: 150px; background: var(--surface); box-shadow: 1px 0 0 var(--border); }
.gb-table thead th.gb-student-cell { z-index: 3; background: var(--surface-subtle); }
.gb-table tbody tr:hover td.gb-student-cell { background: var(--surface-sunken); }
.gb-student-no { display: block; font-family: var(--font-mono); font-size: var(--text-xs); color: var(--faint); }
.gb-student-name { display: block; margin-top: 2px; font-weight: 600; color: var(--fg); }
.gb-col-score, .gb-score-cell, .gb-total-cell, .gb-action-cell { text-align: right !important; }
.gb-col-title { display: block; max-width: 150px; overflow: hidden; text-overflow: ellipsis; }
.gb-col-source { display: block; margin-top: 2px; font-size: 10px; font-weight: 400; color: var(--faint); }
.gb-score { display: inline-block; font-family: var(--font-mono); font-size: var(--text-md); font-weight: 600; font-variant-numeric: tabular-nums; color: var(--fg); }
.gb-score.is-pending, .gb-score.is-missing, .gb-score.is-exempt { display: inline-flex; align-items: center; padding: 2px 7px; border-radius: var(--radius-sm); font-family: var(--font-body); font-size: var(--text-sm); font-weight: 500; }
.gb-score.is-pending { color: var(--warning); background: var(--warning-bg); }
.gb-score.is-missing { color: var(--danger); background: var(--danger-bg); }
.gb-score.is-exempt { color: var(--info); background: var(--info-bg); }
.gb-score.is-empty { color: var(--faint); }
.gb-skeleton-row { height: 42px; margin: 10px 0; border-radius: var(--radius-sm); background: linear-gradient(90deg, var(--surface-sunken), var(--surface-subtle), var(--surface-sunken)); background-size: 200% 100%; animation: gb-skeleton 1.2s ease-in-out infinite; }
@keyframes gb-skeleton { 0% { background-position: 200% 0; } 100% { background-position: -200% 0; } }
.gb-cell-hint { display: block; max-width: 150px; margin: 3px 0 0 auto; overflow: hidden; text-overflow: ellipsis; color: var(--faint); font-size: var(--text-xs); }
.gb-total-cell { font-family: var(--font-mono); font-variant-numeric: tabular-nums; color: var(--muted); }
.gb-total-cell.is-final { color: var(--accent); font-weight: 700; }
.gb-total-cell.is-final small { display: block; max-width: 170px; margin: 2px 0 0 auto; color: var(--muted); font-family: var(--font-body); font-size: var(--text-xs); font-weight: 400; line-height: 1.45; white-space: normal; }
.gb-action-cell { position: sticky; right: 0; background: var(--surface); box-shadow: -1px 0 0 var(--border); }
.gb-table thead th.gb-action-cell { z-index: 3; background: var(--surface-subtle); }
.gb-table tbody tr:hover td.gb-action-cell { background: var(--surface-sunken); }

/* ── 分项录入 ───────────────────────────────────────────────────────── */
.gb-entry-form { display: grid; gap: 12px; padding: 16px 18px 18px; }
.entry-editor { display: grid; grid-template-columns: minmax(150px, 210px) minmax(0, 1fr); gap: 14px; align-items: start; padding: 14px; border: 1px solid var(--border); border-radius: var(--radius-md); background: var(--surface-sunken); }
.entry-title { display: flex; align-items: flex-start; gap: 10px; min-width: 0; padding-top: 2px; }
.entry-index { width: 22px; height: 22px; flex: none; display: grid; place-items: center; border-radius: var(--radius-sm); background: var(--accent-soft); color: var(--accent); font-family: var(--font-mono); font-size: 10px; }
.entry-title strong { display: block; font-size: var(--text-md); line-height: 1.4; overflow-wrap: anywhere; }
.entry-title small { display: block; margin-top: 2px; color: var(--muted); font-size: var(--text-xs); }
.entry-fields { display: flex; flex-wrap: wrap; align-items: flex-end; gap: 12px; }
.entry-fields label { flex: 1 1 150px; }
.entry-fields .entry-reason { flex-basis: 100%; }

/* ── 调分 / 发布 / 版本 ────────────────────────────────────────────── */
.gb-workbench { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.08fr); gap: 16px; align-items: start; }
.gb-form { display: grid; gap: 14px; }
.gb-form-grid { display: flex; flex-wrap: wrap; align-items: flex-end; gap: 12px; }
.gb-form-grid label { flex: 1 1 160px; }
.gb-form-grid .is-wide { flex-basis: 100%; }
.gb-form-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }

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

/* ── 响应式 ─────────────────────────────────────────────────────────── */
@media (max-width: 1024px) {
  .gb-workbench { grid-template-columns: 1fr; }
}
@media (max-width: 900px) {
  .gb-context-side { width: 100%; justify-content: space-between; margin-left: 0; }
  .gb-context-status { justify-content: flex-start; }
  .gb-card-head { padding: 12px 14px; }
  .gb-card-body, .gb-entry-form { padding: 14px; }
  .gb-sheet-notes { padding: 10px 14px; }
  .student-total { grid-template-columns: 1fr; }
  .entry-editor { grid-template-columns: 1fr; }
}
@media (max-width: 700px) {
  .gb-context { padding: 12px 14px; }
  .gb-context-mark { display: none; }
  .gb-config-summary { padding: 12px 14px; }
  .gb-summary-mark { display: none; }
  .gb-summary-tags { justify-content: flex-start; }
  .gb-config-body { padding: 14px; }
  .category-heading, .column-editor, .gb-restore-controls { align-items: stretch; }
  .category-heading label, .column-editor label, .gb-restore-controls label { flex-basis: 100%; max-width: none; }
  .category-heading .btn, .column-editor .btn, .gb-restore-controls .btn { width: 100%; justify-content: center; }
  .category-index { margin-bottom: 0; }
  .category-foot { align-items: stretch; }
  .category-foot .btn { margin-left: 0; width: 100%; }
  .gb-config-footer { align-items: stretch; }
  .gb-total { margin-right: 0; }
  .gb-config-actions { width: 100%; }
  .gb-config-actions .btn { flex: 1; }
  .gb-scroll-hint { text-align: left; }
  .gb-form-actions .btn { flex: 1; }
  .snapshot-list li { align-items: flex-start; }
  .gb-versions-body { padding: 10px 14px 14px; }
}
</style>
