<script setup>
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import AppIcon from '../../ui/AppIcon.vue'
import TeacherDrawer from '../ui/TeacherDrawer.vue'
import TeacherSelect from '../ui/TeacherSelect.vue'
import {
  CELL_STATE_LABELS, PENDING_ISSUES, SOURCE_KIND_LABELS, cellEntryState, cellIssue, cellReason,
  entryConversion, entrySignature,
} from '../../../utils/gradebook.js'

const props = defineProps({
  student: { type: Object, required: true },
  columns: { type: Array, required: true },
  categories: { type: Array, default: () => [] },
  sources: { type: Array, default: () => [] },
  roster: { type: Array, default: () => [] },
  busy: { type: Boolean, default: false },
  focusKey: { type: String, default: '' },
  error: { type: String, default: '' },
  draftKey: { type: String, default: '' },
  initialDraft: { type: Object, default: null },
  draftRevision: { type: [String, Number], default: 0 },
  officialRevision: { type: [String, Number], default: null },
  contextLabel: { type: String, default: '' },
})
const emit = defineEmits(['close', 'save', 'draft-change', 'switch-student'])

const root = ref(null)
const showDiscard = ref(false)
const showSwitchConfirm = ref(false)
const pendingSwitchId = ref('')
const rows = ref([])
const tab = ref('pending')

function normalizeScore(value) {
  if (value === '' || value === null || value === undefined) return null
  const number = Number(value)
  return Number.isFinite(number) ? number : null
}

function payload(row) {
  if (row.state === 'scored') {
    return { state: 'scored', score: normalizeScore(row.score), reason: String(row.reason || '').trim() || null }
  }
  if (row.state === 'missing' || row.state === 'exempt') {
    return { state: row.state, score: null, reason: String(row.reason || '').trim() || null }
  }
  return { state: row.state, score: null, reason: null }
}

function buildRows() {
  const initial = props.initialDraft?.rows && typeof props.initialDraft.rows === 'object' ? props.initialDraft.rows : null
  rows.value = props.columns.map(column => {
    const cell = props.student?.cells?.[column.key]
    const state = cellEntryState(cell, column)
    const score = state === 'scored' ? (cell?.entry_score ?? cell?.score ?? '') : ''
    const row = {
      column_key: column.key,
      title: column.title,
      source_kind: column.source_kind || 'manual',
      source_id: column.source_id ?? null,
      selection: column.selection || 'highest',
      automatic: (column.source_kind || 'manual') !== 'manual',
      issue: cellIssue(cell, column),
      auto_state: cell?.state || '',
      auto_score: cell?.score ?? null,
      auto_message: cell?.message || '',
      entry_score: cell?.entry_score ?? null,
      state,
      score,
      reason: cellReason(cell, state),
    }
    row.original_signature = entrySignature(row)
    const saved = initial?.[column.key]
    if (saved && ['auto', 'scored', 'pending', 'missing', 'exempt'].includes(saved.state)) {
      row.state = saved.state
      row.score = ['scored'].includes(saved.state) ? (saved.score ?? '') : ''
      row.reason = ['scored', 'missing', 'exempt'].includes(saved.state) ? String(saved.reason || '') : ''
    }
    return row
  })
}

function changeState(row, state) {
  row.state = state
  if (state === 'scored' && normalizeScore(row.score) === null && row.auto_score !== null && row.auto_score !== undefined) {
    row.score = Number(row.auto_score)
  }
  if (!['missing', 'exempt'].includes(state) && state !== 'scored') row.reason = ''
  if (row.automatic && state === 'auto') {
    row.score = ''
    row.reason = ''
  }
  if (state !== 'scored') row.score = ''
}

function autoSummary(row) {
  if (!row.automatic) return ''
  if (row.state === 'auto') {
    if (row.auto_state === 'not_assigned') return row.auto_message || '未安排，不计入本栏权重'
    if (row.auto_state === 'scored') return `自动取分 ${row.auto_score ?? '—'} 分`
    return row.auto_message || CELL_STATE_LABELS[row.auto_state] || '来源尚未就绪'
  }
  // 来源任务被撤回或未就绪时，人工覆盖只是保存下来，尚未进入当前有效成绩。
  const unavailable = row.auto_state === 'pending' && Boolean(row.auto_message)
    && !row.auto_message.includes('教师标记')
  if (row.state === 'scored') {
    const savedScore = row.entry_score ?? (row.auto_state === 'scored' ? row.auto_score : null)
    if (savedScore === null || savedScore === undefined) return '人工调分待保存'
    return unavailable ? `人工覆盖已保存：${savedScore} 分；来源恢复后生效` : `人工覆盖生效：${savedScore} 分`
  }
  if (row.state === 'missing') return unavailable ? '缺交确认已保存；来源恢复后按 0 分计入' : '确认缺交，未提交部分记 0 分'
  if (row.state === 'exempt') return '已标记免修，栏目内按剩余分项重新分配比例'
  if (row.state === 'pending') return '已人工暂缓评分，来源更新不会自动覆盖；空值不记 0 分'
  return row.auto_message || '自动取分已被人工覆盖'
}

function collapsedSummary(row) {
  if (row.automatic && row.state === 'auto') return autoSummary(row)
  if (row.state === 'scored') {
    const value = normalizeScore(row.score)
    return value === null ? '待录入分数（空值）' : `${row.automatic ? '人工覆盖' : '人工录入'} ${value} 分`
  }
  return autoSummary(row) || '未录入'
}

function modeText(row) {
  if (row.state === 'scored') return row.automatic ? '人工调分（覆盖自动成绩）' : '人工录入百分制成绩'
  if (row.state === 'pending') return '暂缓评分（空值，不记 0）'
  if (row.state === 'missing') return '确认缺交（未提交部分记 0 分）'
  if (row.state === 'exempt') return '免修（不计入，栏目内重新分配比例）'
  return '自动取分（跟随来源）'
}

function sourceText(row) {
  if (row.source_kind === 'manual') return '人工录入（教师直接填写百分制成绩）'
  const source = (props.sources || []).find(item => item.kind === row.source_kind && String(item.id) === String(row.source_id))
  const kind = SOURCE_KIND_LABELS[row.source_kind] || '自动来源'
  const title = source?.title ? `「${source.title}」` : (row.source_id ? ` #${row.source_id}` : '')
  const rule = row.source_kind === 'experiment' ? '平台选定已发布版本' : (row.selection === 'latest' ? '最新已发布分' : '最高已发布分')
  return `${kind}${title} · ${rule}`
}

function categoryFor(row) {
  return (props.categories || []).find(category => (category.columns || []).some(column => column.key === row.column_key)) || null
}
function columnFor(row) {
  const category = categoryFor(row)
  return (category?.columns || []).find(column => column.key === row.column_key) || null
}
function facts(row) {
  const category = categoryFor(row)
  const column = columnFor(row)
  if (!category || !column) {
    return { weightText: '当前计分设置未提供该分项的折算信息', impactText: '请先在计分设置中保存栏目比例。' }
  }
  const score = row.state === 'scored' ? row.score : (row.state === 'auto' ? row.auto_score : null)
  return entryConversion(category, column, props.student, row.state, score)
}

function scoreHint(row) {
  if (row.state !== 'scored') return ''
  const official = props.officialRevision !== null && props.officialRevision !== undefined ? `官方 v${props.officialRevision}` : '官方版本'
  const previous = row.entry_score ?? row.auto_score
  const previousText = previous !== null && previous !== undefined && previous !== '' ? `原分数 ${previous}。` : '此前未录入分数。'
  if (row.automatic) return `${previousText}${official}保持不变；人工调分仅写入草稿。`
  return `${previousText}${official}保持不变。填 0 表示实得 0 分；留空不会保存为 0。`
}

const changes = computed(() => rows.value
  .map(row => ({ row, payload: payload(row), signature: entrySignature(row) }))
  .filter(item => item.signature !== item.row.original_signature))

const validationErrors = computed(() => {
  const errors = []
  for (const row of rows.value) {
    // 默认展示的分数输入框还没被填写时不算错误；只校验教师实际改动的分项。
    if (entrySignature(row) === row.original_signature) continue
    if (row.state === 'scored') {
      const score = normalizeScore(row.score)
      if (score === null || score < 0 || score > 100) errors.push(`「${row.title}」需要填写 0–100 的分数（记 0 分请填 0）`)
      if (row.automatic && !String(row.reason || '').trim()) errors.push(`「${row.title}」人工调分需要填写原因`)
    } else if ((row.state === 'missing' || row.state === 'exempt') && !String(row.reason || '').trim()) {
      errors.push(`「${row.title}」${row.state === 'missing' ? '确认缺交' : '免修'}需要填写原因`)
    }
  }
  return errors
})

const canSave = computed(() => changes.value.length > 0 && validationErrors.value.length === 0 && !props.busy)
const dirtyCount = computed(() => changes.value.length)
const problemRows = computed(() => rows.value.filter(row => PENDING_ISSUES.includes(row.issue)))
const visibleRows = computed(() => tab.value === 'pending' ? problemRows.value : rows.value)
const rosterOptions = computed(() => (props.roster || []).map(item => ({
  value: String(item.student_id),
  label: item.student_name || '未命名学生',
  description: item.student_no || '',
})))
const autofocusKey = computed(() => {
  if (props.focusKey && rows.value.some(row => row.column_key === props.focusKey)) return props.focusKey
  return problemRows.value[0]?.column_key || rows.value[0]?.column_key || ''
})

const expanded = ref({})
function isExpanded(row) {
  if (Object.prototype.hasOwnProperty.call(expanded.value, row.column_key)) return Boolean(expanded.value[row.column_key])
  return PENDING_ISSUES.includes(row.issue)
}
function toggle(row) {
  expanded.value = { ...expanded.value, [row.column_key]: !isExpanded(row) }
}
function pad(index) {
  return String(index + 1).padStart(2, '0')
}
function rowNumber(row) {
  const index = rows.value.findIndex(item => item.column_key === row.column_key)
  return pad(Math.max(0, index))
}

function visibleError() {
  return props.error || validationErrors.value[0] || ''
}

function requestClose() {
  if (props.busy) return
  if (dirtyCount.value > 0) { showDiscard.value = true; return }
  emit('close')
}
function confirmDiscard() {
  showDiscard.value = false
  emit('close')
}
function cancelDiscard() { showDiscard.value = false }

function requestSwitchStudent(value) {
  const next = String(value || '')
  if (!next || next === String(props.student.student_id)) return
  pendingSwitchId.value = next
  if (dirtyCount.value > 0) { showSwitchConfirm.value = true; return }
  emit('switch-student', next)
}
function confirmSwitchStudent() {
  const next = pendingSwitchId.value
  showSwitchConfirm.value = false
  pendingSwitchId.value = ''
  if (next) emit('switch-student', next)
}
function cancelSwitchStudent() {
  showSwitchConfirm.value = false
  pendingSwitchId.value = ''
}

function currentEntries() {
  return changes.value.map(item => ({
    student_id: props.student.student_id,
    column_key: item.row.column_key,
    ...item.payload,
  }))
}
function save() {
  if (!canSave.value) return
  emit('save', currentEntries(), false)
}
function saveAndNext() {
  if (!canSave.value) return
  emit('save', currentEntries(), true)
}

watch(rows, () => {
  const draftRows = {}
  for (const row of rows.value) {
    draftRows[row.column_key] = { state: row.state, score: row.state === 'scored' ? row.score : '', reason: ['scored', 'missing', 'exempt'].includes(row.state) ? String(row.reason || '') : '' }
  }
  emit('draft-change', { key: props.draftKey, draft: { rows: draftRows }, dirty: dirtyCount.value > 0 })
}, { deep: true, immediate: true })

buildRows()
const initialProblems = problemRows.value
tab.value = props.focusKey && !initialProblems.some(row => row.column_key === props.focusKey) ? 'all' : (initialProblems.length ? 'pending' : 'all')
const initialFocusKey = autofocusKey.value
if (initialFocusKey) expanded.value = { [initialFocusKey]: true }

onMounted(async () => {
  await nextTick()
  const key = props.focusKey || autofocusKey.value
  const container = key ? root.value?.querySelector(`[data-entry-key="${key}"]`) : null
  container?.scrollIntoView?.({ block: 'center' })
  const target = container?.querySelector('[data-autofocus]')
    || container?.querySelector('.gb-entry-panel input:not(:disabled), .gb-entry-panel select:not(:disabled)')
  if (target) target.focus?.({ preventScroll: true })
})

const stateOptions = row => row.automatic
  ? [
      { value: 'auto', label: '使用自动成绩（跟随来源）' },
      { value: 'scored', label: '人工调分（覆盖自动成绩）' },
      { value: 'pending', label: '暂缓评分（空值，不记 0）' },
      { value: 'missing', label: '确认缺交（未提交部分记 0）' },
      { value: 'exempt', label: '免修（栏目内重新分配比例）' },
    ]
  : [
      { value: 'scored', label: '人工录入百分制成绩' },
      { value: 'pending', label: '暂不录入（待评分，空值）' },
      { value: 'missing', label: '确认缺交（未提交部分记 0 分）' },
      { value: 'exempt', label: '免修（不计入，栏目内重新分配）' },
    ]
</script>

<template>
  <TeacherDrawer :model-value="true" :title="student.student_name" :busy="busy" :width="520" @close="requestClose">
    <template #meta>
      <p class="ta-drawer-meta gb-entry-meta">
        <span class="gb-entry-no">学号 {{ student.student_no || '—' }}</span>
        <span v-if="contextLabel" class="gb-entry-context">{{ contextLabel }}</span>
        <span class="gb-entry-draft">仅修改草稿 r{{ draftRevision }}</span>
        <span v-if="officialRevision !== null && officialRevision !== undefined" class="gb-entry-official">官方 v{{ officialRevision }} 保持不变</span>
      </p>
      <div class="gb-entry-switcher">
        <span class="ta-label">切换学生</span>
        <TeacherSelect :model-value="String(student.student_id)" :options="rosterOptions" aria-label="切换录入学生" placeholder="选择学生" :disabled="busy" @update:model-value="requestSwitchStudent" />
      </div>
      <div v-if="showSwitchConfirm" class="gb-entry-switch-confirm" role="alertdialog" aria-label="切换学生确认">
        <p>当前有 {{ dirtyCount }} 项修改尚未保存。切换学生后本页修改会保留为该学生的本地草稿（按学生、教学任务与教师隔离），不会写入其他学生。</p>
        <div class="gb-entry-inline-actions">
          <button type="button" class="ta-btn ta-btn-sm" @click="cancelSwitchStudent">继续编辑</button>
          <button type="button" class="ta-btn ta-btn-ghost ta-btn-sm" @click="confirmSwitchStudent">保留草稿并切换</button>
        </div>
      </div>
      <div class="gb-entry-tabs" role="tablist" aria-label="分项范围">
        <button type="button" role="tab" class="ta-tab gb-entry-tab" :class="{ 'is-active': tab === 'pending' }" :aria-selected="tab === 'pending'" @click="tab = 'pending'">
          待处理 <span class="gb-entry-tab-count">{{ problemRows.length }}</span>
        </button>
        <button type="button" role="tab" class="ta-tab gb-entry-tab" :class="{ 'is-active': tab === 'all' }" :aria-selected="tab === 'all'" @click="tab = 'all'">
          全部 <span class="gb-entry-tab-count">{{ rows.length }}</span>
        </button>
      </div>
    </template>

    <div ref="root" class="gb-entry" :data-draft-key="draftKey">
      <div v-if="showSwitchConfirm" class="gb-entry-anchor" aria-hidden="true"></div>
      <p v-if="visibleError()" class="ta-alert is-danger gb-entry-error" role="alert">
        <AppIcon name="warning" :size="16" /><span>{{ visibleError() }}</span>
      </p>
      <p v-if="!rows.length" class="ta-help">当前计分设置没有可分项。</p>
      <div v-else-if="tab === 'pending' && !problemRows.length" class="gb-entry-empty">
        <AppIcon name="check" :size="18" />
        <div>
          <strong>当前学生没有待处理分项</strong>
          <p class="ta-help">已记录的自动成绩、确认缺交与免修保持原样；可在「全部」中复核或调整。</p>
          <button type="button" class="ta-link" @click="tab = 'all'">查看全部 {{ rows.length }} 项</button>
        </div>
      </div>

      <ol v-if="visibleRows.length" class="gb-entry-list">
        <li v-for="row in visibleRows" :key="row.column_key" class="gb-entry-row"
            :class="{ 'is-overridden': row.automatic && row.state !== 'auto', 'has-change': entrySignature(row) !== row.original_signature, 'is-problem': PENDING_ISSUES.includes(row.issue) }"
            :data-entry-key="row.column_key">
          <button type="button" class="gb-entry-row-head" :aria-expanded="isExpanded(row)" :aria-controls="`gb-entry-panel-${row.column_key}`" @click="toggle(row)">
            <span class="gb-entry-index" aria-hidden="true">{{ rowNumber(row) }}</span>
            <span class="gb-entry-title">
              <strong>{{ row.title }}</strong>
              <small>{{ collapsedSummary(row) }}</small>
            </span>
            <span class="gb-entry-badges">
              <span v-if="row.automatic && row.state !== 'auto'" class="ta-badge is-warn">人工覆盖</span>
              <span v-else-if="row.automatic && row.state === 'auto'" class="ta-badge">跟随来源</span>
              <span v-if="entrySignature(row) !== row.original_signature" class="ta-badge is-info">待保存</span>
              <span v-if="row.issue === 'missing_pending'" class="ta-badge is-warn">缺交待确认</span>
              <span v-else-if="row.issue === 'source_pending'" class="ta-badge is-info">来源未就绪</span>
              <span v-else-if="row.issue === 'not_assigned'" class="ta-badge">未安排</span>
            </span>
            <AppIcon :name="isExpanded(row) ? 'chevron-up' : 'chevron-down'" :size="16" />
          </button>

          <div v-if="isExpanded(row)" :id="`gb-entry-panel-${row.column_key}`" class="gb-entry-panel">
            <dl class="gb-entry-facts">
              <div><dt>来源</dt><dd>{{ sourceText(row) }}</dd></div>
              <div><dt>折算依据</dt><dd>{{ facts(row).weightText }}</dd></div>
              <div><dt>当前模式</dt><dd>{{ modeText(row) }}</dd></div>
              <div><dt>对总评影响</dt><dd>{{ facts(row).impactText }}</dd></div>
            </dl>

            <p v-if="row.automatic" class="gb-entry-auto" :class="{ 'is-ready': row.state === 'auto' ? row.auto_state === 'scored' : row.state === 'scored' }">
              <AppIcon :name="row.state === 'auto' && row.auto_state === 'scored' ? 'check' : 'info'" :size="14" />
              <span>{{ autoSummary(row) }}</span>
            </p>
            <p v-if="row.automatic" class="ta-help gb-entry-override-hint">
              {{ row.state === 'auto'
                ? '当前跟随自动来源。改为人工调分、缺交或免修会覆盖自动成绩（仅写入草稿）；官方版本保持不变。'
                : '当前为人工覆盖。恢复「使用自动成绩」会失去本项人工覆盖的分数或处理决定，改按来源重新计算；官方版本保持不变。' }}
            </p>

            <p v-if="row.issue === 'not_assigned'" class="gb-entry-unassigned">
              <AppIcon name="info" :size="14" />
              <span>未安排：{{ row.auto_message || '该生不在本任务范围内' }}。不计入本栏权重，也不阻塞发布。</span>
            </p>

            <div v-else class="gb-entry-fields">
              <label class="gb-entry-state-field">
                处理方式
                <select class="ta-select gb-entry-state gb-native-select" :value="row.state" :aria-label="`${row.title}的处理方式`"
                        :data-autofocus="autofocusKey === row.column_key && row.state !== 'scored' ? 'true' : undefined"
                        @change="changeState(row, $event.target.value)">
                  <option v-for="option in stateOptions(row)" :key="option.value" :value="option.value">{{ option.label }}</option>
                </select>
              </label>
              <label v-if="row.state === 'scored'">
                百分制分数
                <input v-model="row.score" class="ta-input gb-entry-score" type="number" min="0" max="100" step="0.01" inputmode="decimal"
                       :aria-label="`${row.title}的分数`" :data-autofocus="autofocusKey === row.column_key ? 'true' : undefined" />
              </label>
              <p v-if="row.state === 'scored'" class="gb-entry-score-hint ta-help">{{ scoreHint(row) }}</p>
              <label v-if="row.state === 'scored' || row.state === 'missing' || row.state === 'exempt'" class="gb-entry-reason">
                {{ row.state === 'scored' ? (row.automatic ? '调分原因（必填）' : '备注（可选）') : '原因（必填）' }}
                <input v-model="row.reason" class="ta-input" maxlength="500"
                       :placeholder="row.state === 'scored' && !row.automatic ? '可填写备注，例如补交说明' : '说明缺交、免修或人工调分的原因'" />
                <small v-if="row.state === 'exempt'" class="ta-help">免修表示该项不计入本栏目，栏目内其余分项会重新分配比例；与记 0 分不同，不能互相替代。</small>
                <small v-else-if="row.state === 'missing'" class="ta-help">确认缺交后未提交部分按 0 分计入栏目；与人工录入 0 分的依据不同，请核对后再保存。</small>
                <small v-else-if="row.state === 'pending'" class="ta-help">暂缓评分保存为空值，不记 0 分；该项会继续阻塞发布。</small>
              </label>
              <p v-if="row.state === 'pending' || row.state === 'auto'" class="ta-help gb-entry-null-hint">当前不保存分数：{{ row.state === 'auto' ? '跟随自动来源取分' : '空值（待评分），不会写成 0 分' }}。</p>
            </div>
          </div>
        </li>
      </ol>
    </div>

    <template #footer>
      <div v-if="showDiscard" class="gb-entry-discard" role="alertdialog" aria-label="放弃未保存修改">
        <p>有 {{ dirtyCount }} 项修改尚未保存，确定放弃并关闭？</p>
        <div class="gb-entry-inline-actions">
          <button type="button" class="ta-btn ta-btn-sm" @click="cancelDiscard">继续编辑</button>
          <button type="button" class="ta-btn ta-btn-danger ta-btn-sm" @click="confirmDiscard">放弃修改</button>
        </div>
      </div>
      <template v-else>
        <div class="gb-entry-foot-status">
          <span v-if="dirtyCount">将保存 {{ dirtyCount }} 项修改</span>
          <span v-else>修改分项后即可保存</span>
          <small v-if="dirtyCount && validationErrors.length" class="gb-entry-invalid">{{ validationErrors.length }} 项需要补充</small>
        </div>
        <div class="gb-entry-actions">
          <button type="button" class="ta-btn ta-btn-ghost" :disabled="busy" @click="requestClose">取消</button>
          <button type="button" class="ta-btn" :disabled="!canSave" @click="saveAndNext">保存并下一位</button>
          <button type="submit" class="ta-btn ta-btn-primary" :disabled="!canSave" @click.prevent="save">
            <AppIcon name="save" :size="14" />{{ busy ? '保存中…' : '保存分项草稿' }}
          </button>
        </div>
      </template>
    </template>
  </TeacherDrawer>
</template>

<style scoped>
.gb-entry { display: grid; gap: 4px; min-width: 0; color: var(--ta-ink, #222a29); }
.gb-entry-error { display: flex; align-items: flex-start; gap: 8px; margin: 0 0 6px; padding: 10px 12px; border-left: 3px solid var(--ta-danger, #a23e33); border-radius: 0; background: var(--ta-danger-bg, #faeae6); color: #7a3028; font-size: 13px; line-height: 1.6; }
.gb-entry-error .app-icon { flex: none; margin-top: 2px; }
.gb-entry-meta { display: flex; flex-wrap: wrap; gap: 4px 10px; align-items: center; color: var(--ta-muted, #66706c); font-size: 13px; line-height: 1.55; }
.gb-entry-no { font-family: var(--ta-mono, "JetBrains Mono", Consolas, monospace); }
.gb-entry-context { color: var(--ta-ink, #222a29); }
.gb-entry-context::before { content: "/"; margin-right: 8px; color: #a2aaa6; }
.gb-entry-draft { color: var(--ta-green, #136548); font-weight: 500; }
.gb-entry-official { color: var(--ta-muted, #66706c); }
.gb-entry-switcher { display: flex; align-items: center; gap: 10px; margin-top: 12px; }
.gb-entry-switcher .ta-label { flex: none; font-size: 12px; color: var(--ta-muted, #66706c); }
.gb-entry-switcher :deep(.ta-select-wrap) { flex: 1; min-width: 0; }
.gb-entry-switcher :deep(.ta-input) { min-height: 36px; padding-block: 6px; font-size: 13px; }
.gb-entry-switch-confirm { display: grid; gap: 8px; margin-top: 10px; padding: 10px 12px; border-left: 3px solid var(--ta-warn, #9a5a16); background: var(--ta-warm, #fff6df); font-size: 13px; line-height: 1.6; }
.gb-entry-switch-confirm p { margin: 0; }
.gb-entry-inline-actions { display: flex; gap: 8px; flex-wrap: wrap; }
.gb-entry-tabs { display: flex; gap: 24px; margin-top: 14px; border-bottom: 1px solid var(--ta-line, #e1e4df); }
.gb-entry-tab { min-height: 40px; font-size: 14px; }
.gb-entry-tab-count { font-family: var(--ta-mono, Consolas, monospace); font-size: 12px; color: var(--ta-muted, #66706c); }
.gb-entry-tab.is-active .gb-entry-tab-count { color: var(--ta-green, #136548); }
.gb-entry-empty { display: flex; align-items: flex-start; gap: 10px; padding: 26px 2px; color: var(--ta-muted, #66706c); }
.gb-entry-empty .app-icon { margin-top: 2px; color: var(--ta-green, #136548); flex: none; }
.gb-entry-empty strong { display: block; margin-bottom: 4px; color: var(--ta-ink, #222a29); font-weight: 600; }
.gb-entry-empty .ta-link { margin-top: 6px; }
.gb-entry-list { display: grid; gap: 0; margin: 0; padding: 0; list-style: none; }
.gb-entry-row { border-bottom: 1px solid var(--ta-line, #e1e4df); }
.gb-entry-row-head { display: flex; align-items: flex-start; gap: 10px; width: 100%; min-height: 52px; padding: 13px 0; border: 0; background: transparent; color: inherit; text-align: left; }
.gb-entry-row-head:hover .gb-entry-title strong { color: var(--ta-green, #136548); }
.gb-entry-index { flex: none; width: 24px; padding-top: 2px; color: var(--ta-muted, #66706c); font-family: var(--ta-mono, Consolas, monospace); font-size: 12px; }
.gb-entry-title { flex: 1; min-width: 0; }
.gb-entry-title strong { display: block; font-size: 15px; font-weight: 600; color: var(--ta-ink, #222a29); overflow-wrap: anywhere; }
.gb-entry-title small { display: block; margin-top: 3px; color: var(--ta-muted, #66706c); font-size: 12px; line-height: 1.5; overflow-wrap: anywhere; }
.gb-entry-badges { display: flex; flex-wrap: wrap; gap: 4px; justify-content: flex-end; max-width: 45%; flex: none; padding-top: 1px; }
.gb-entry-row-head > .app-icon { flex: none; margin-top: 4px; color: var(--ta-muted, #66706c); }
.gb-entry-row.has-change > .gb-entry-row-head { background: #f4f8f5; margin-inline: -8px; padding-inline: 8px; width: calc(100% + 16px); }
.gb-entry-row.is-problem > .gb-entry-row-head .gb-entry-title strong { color: #202827; }
.gb-entry-row.is-problem > .gb-entry-row-head .gb-entry-title small { color: var(--ta-warn, #9a5a16); }
.gb-entry-panel { display: grid; gap: 12px; margin: 0 0 16px 34px; padding: 14px; border: 1px solid var(--ta-line, #e1e4df); border-radius: 4px; background: #fbfbf9; }
.gb-entry-facts { display: grid; gap: 7px; margin: 0; padding: 0 0 10px; border-bottom: 1px solid var(--ta-line, #e1e4df); font-size: 12.5px; line-height: 1.6; }
.gb-entry-facts > div { display: grid; grid-template-columns: 76px minmax(0, 1fr); gap: 8px; }
.gb-entry-facts dt { color: var(--ta-muted, #66706c); }
.gb-entry-facts dd { margin: 0; color: var(--ta-ink, #222a29); overflow-wrap: anywhere; }
.gb-entry-auto { display: flex; align-items: flex-start; gap: 6px; margin: 0; padding: 8px 10px; border-radius: 4px; background: #fff; border: 1px solid var(--ta-line, #e1e4df); color: var(--ta-muted, #66706c); font-size: 13px; line-height: 1.55; }
.gb-entry-auto .app-icon { flex: none; margin-top: 2px; color: var(--ta-muted, #66706c); }
.gb-entry-auto.is-ready { color: var(--ta-ink, #222a29); }
.gb-entry-auto.is-ready .app-icon { color: var(--ta-green, #136548); }
.gb-entry-unassigned { display: flex; align-items: flex-start; gap: 6px; margin: 0; padding: 9px 10px; border-radius: 4px; background: var(--ta-info-bg, #edf3f8); color: #274a70; font-size: 13px; line-height: 1.6; }
.gb-entry-unassigned .app-icon { flex: none; margin-top: 2px; }
.gb-entry-fields { display: grid; gap: 12px; }
.gb-entry-fields label { display: grid; gap: 6px; min-width: 0; color: var(--ta-ink, #222a29); font-size: 13px; font-weight: 500; }
.gb-entry-fields .ta-help { font-weight: 400; }
.gb-entry-score-hint { margin-top: -6px; font-weight: 400; }
.gb-entry-null-hint { margin: 0; }
.gb-entry-foot-status { display: grid; gap: 2px; margin-right: auto; color: var(--ta-muted, #66706c); font-size: 13px; text-align: left; }
.gb-entry-invalid { color: var(--ta-warn, #9a5a16); font-size: 12px; }
.gb-entry-actions { display: flex; align-items: center; justify-content: flex-end; gap: 8px; flex-wrap: wrap; }
.gb-entry-discard { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; width: 100%; }
.gb-entry-discard p { margin: 0; font-size: 13px; line-height: 1.5; }
.gb-entry-footer { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; width: 100%; }
@media (max-width: 720px) {
  .gb-entry-panel { margin-left: 0; }
  .gb-entry-badges { max-width: 100%; }
  .gb-entry-row-head { flex-wrap: wrap; }
  .gb-entry-foot-status, .gb-entry-actions { width: 100%; }
  .gb-entry-actions .ta-btn { flex: 1 1 auto; }
}
</style>
