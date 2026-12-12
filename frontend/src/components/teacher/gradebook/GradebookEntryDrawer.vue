<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { vDialogFocus } from '../../../directives/dialogFocus.js'
import AppIcon from '../../ui/AppIcon.vue'
import DsSelect from '../../ui/DsSelect.vue'
import { CELL_STATE_LABELS, SOURCE_KIND_LABELS, cellEntryState, cellIssue, cellReason } from '../../../utils/gradebook.js'

const props = defineProps({
  student: { type: Object, required: true },
  columns: { type: Array, required: true },
  busy: { type: Boolean, default: false },
  focusKey: { type: String, default: '' },
  error: { type: String, default: '' },
})
const emit = defineEmits(['close', 'save'])

const root = ref(null)
const showDiscard = ref(false)
const rows = ref([])

function normalizeScore(value) {
  if (value === '' || value === null || value === undefined) return null
  const number = Number(value)
  return Number.isFinite(number) ? number : null
}

function payload(row) {
  if (row.state === 'scored') {
    return { state: 'scored', score: normalizeScore(row.score), reason: row.reason.trim() || null }
  }
  if (row.state === 'missing' || row.state === 'exempt') {
    return { state: row.state, score: null, reason: row.reason.trim() || null }
  }
  return { state: row.state, score: null, reason: null }
}

function signature(row) {
  const value = payload(row)
  return JSON.stringify([value.state, value.score === null ? '' : String(value.score), value.reason || ''])
}

function buildRows() {
  rows.value = props.columns.map(column => {
    const cell = props.student?.cells?.[column.key]
    const state = cellEntryState(cell, column)
    const score = state === 'scored' ? (cell?.entry_score ?? cell?.score ?? '') : ''
    const row = {
      column_key: column.key,
      title: column.title,
      source_kind: column.source_kind,
      automatic: column.source_kind !== 'manual',
      issue: cellIssue(cell, column),
      auto_state: cell?.state || '',
      auto_score: cell?.score ?? null,
      auto_message: cell?.message || '',
      entry_score: cell?.entry_score ?? null,
      state,
      score,
      reason: cellReason(cell, state),
    }
    row.original_signature = signature(row)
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
}

function autoSummary(row) {
  if (!row.automatic) return ''
  if (row.state === 'auto') {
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
  if (row.state === 'pending') return '已人工暂缓评分，来源更新不会自动覆盖'
  return row.auto_message || '自动取分已被人工覆盖'
}

const changes = computed(() => rows.value
  .map(row => ({ row, payload: payload(row), signature: signature(row) }))
  .filter(item => item.signature !== item.row.original_signature))

const validationErrors = computed(() => {
  const errors = []
  for (const row of rows.value) {
    // 默认展示的分数输入框还没被填写时不算错误；只校验教师实际改动的分项。
    if (signature(row) === row.original_signature) continue
    if (row.state === 'scored') {
      const score = normalizeScore(row.score)
      if (score === null || score < 0 || score > 100) errors.push(`「${row.title}」需要填写 0–100 的分数`)
      if (row.automatic && !row.reason.trim()) errors.push(`「${row.title}」人工调分需要填写原因`)
    } else if ((row.state === 'missing' || row.state === 'exempt') && !row.reason.trim()) {
      errors.push(`「${row.title}」${row.state === 'missing' ? '确认缺交' : '免修'}需要填写原因`)
    }
  }
  return errors
})

const canSave = computed(() => changes.value.length > 0 && validationErrors.value.length === 0 && !props.busy)

const dirtyCount = computed(() => changes.value.length)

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

function firstPendingKey() {
  const pending = rows.value.find(row => ['manual', 'pending', 'missing_pending', 'source_pending', 'empty'].includes(row.issue))
  return pending?.column_key || rows.value[0]?.column_key || ''
}

let previousBodyOverflow = ''
onMounted(async () => {
  previousBodyOverflow = document.body.style.overflow
  document.body.style.overflow = 'hidden'
  buildRows()
  await nextTick()
  const key = props.focusKey || firstPendingKey()
  const container = key ? root.value?.querySelector(`[data-entry-key="${key}"]`) : null
  const target = container?.querySelector('input[type="number"]') || container?.querySelector('.ds-select-trigger')
  target?.focus?.({ preventScroll: true })
  container?.scrollIntoView?.({ block: 'center' })
})
onBeforeUnmount(() => {
  document.body.style.overflow = previousBodyOverflow
})

const stateOptions = row => row.automatic
  ? [
      { value: 'auto', label: '使用自动成绩（跟随来源）' },
      { value: 'scored', label: '人工调分（覆盖自动成绩）' },
      { value: 'pending', label: '暂缓评分' },
      { value: 'missing', label: '确认缺交（未提交部分记 0）' },
      { value: 'exempt', label: '免修' },
    ]
  : [
      { value: 'scored', label: '录入百分制分数' },
      { value: 'pending', label: '暂不录入（待评分）' },
      { value: 'missing', label: '确认缺交（记 0 分）' },
      { value: 'exempt', label: '免修' },
    ]
</script>

<template>
  <div class="modal-backdrop gb-entry-backdrop" @click.self="requestClose">
    <section ref="root" v-dialog-focus class="modal gb-entry-drawer" role="dialog" aria-modal="true"
             aria-labelledby="gb-entry-title" @keydown.esc.stop="showDiscard ? (showDiscard = false) : requestClose()">
      <header class="modal-head">
        <div class="gb-entry-heading">
          <p class="eyebrow">分项成绩录入</p>
          <h2 id="gb-entry-title">{{ student.student_name }}</h2>
          <p class="gb-hint">学号 {{ student.student_no || '—' }} · 只保存有改动的分项；已发布版本不受影响。</p>
        </div>
        <button type="button" class="btn btn-ghost btn-sm" :disabled="busy" aria-label="关闭分项录入" @click="requestClose">
          <AppIcon name="close" :size="16" />
        </button>
      </header>

      <form class="gb-entry-form" @submit.prevent="save">
        <div class="modal-body gb-entry-body">
          <div class="gb-entry-summary">
            <span class="badge badge-neutral">{{ columns.length }} 个分项</span>
            <span v-if="dirtyCount" class="badge badge-warning">{{ dirtyCount }} 项待保存</span>
            <span v-else class="badge badge-success">暂无修改</span>
          </div>

          <article v-for="(row, index) in rows" :key="row.column_key" class="gb-entry-row"
                   :class="{ 'is-overridden': row.automatic && row.state !== 'auto', 'has-change': signature(row) !== row.original_signature }"
                   :data-entry-key="row.column_key">
            <header class="gb-entry-row-head">
              <span class="gb-entry-index" aria-hidden="true">{{ String(index + 1).padStart(2, '0') }}</span>
              <div class="gb-entry-title">
                <strong>{{ row.title }}</strong>
                <small>{{ SOURCE_KIND_LABELS[row.source_kind] || '人工录入' }}<template v-if="row.automatic"> · 自动取分</template></small>
              </div>
              <span v-if="row.automatic && row.state !== 'auto'" class="badge badge-warning">人工覆盖</span>
              <span v-else-if="row.automatic" class="badge badge-neutral">跟随来源</span>
            </header>

            <p v-if="row.automatic" class="gb-entry-auto" :class="{ 'is-ready': row.auto_state === 'scored' }">
              <AppIcon :name="row.auto_state === 'scored' ? 'check' : 'info'" :size="14" />
              <span>{{ autoSummary(row) }}</span>
            </p>

            <div v-if="row.issue !== 'not_assigned'" class="gb-entry-fields">
              <label>
                处理方式
                <DsSelect :model-value="row.state" :aria-label="`${row.title}的处理方式`" @update:model-value="changeState(row, $event)">
                  <option v-for="option in stateOptions(row)" :key="option.value" :value="option.value">{{ option.label }}</option>
                </DsSelect>
              </label>
              <label v-if="row.state === 'scored'">
                百分制分数
                <input v-model.number="row.score" class="input" type="number" min="0" max="100" step="0.01" required
                       :aria-label="`${row.title}的分数`" />
              </label>
              <label v-if="row.state === 'scored' || row.state === 'missing' || row.state === 'exempt'" class="gb-entry-reason">
                {{ row.state === 'scored' ? (row.automatic ? '调分原因（必填）' : '备注（可选）') : '原因（必填）' }}
                <input v-model="row.reason" class="input" maxlength="500"
                       :required="row.state !== 'scored' || row.automatic"
                       :placeholder="row.state === 'scored' && !row.automatic ? '可填写备注' : '说明缺交、免修或人工调分的原因'" />
              </label>
            </div>
          </article>

          <p v-if="!rows.length" class="gb-hint">当前计分设置没有可分项。</p>
        </div>

        <div v-if="visibleError()" class="gb-entry-error" role="alert">
          <AppIcon name="warning" :size="16" /><span>{{ visibleError() }}</span>
        </div>

        <div v-if="showDiscard" class="gb-entry-discard" role="alertdialog" aria-label="放弃未保存修改">
          <p>有 {{ dirtyCount }} 项修改尚未保存，确定放弃并关闭？</p>
          <div class="gb-entry-actions">
            <button type="button" class="btn btn-secondary btn-sm" @click="showDiscard = false">继续编辑</button>
            <button type="button" class="btn btn-danger btn-sm" @click="confirmDiscard">放弃修改</button>
          </div>
        </div>

        <footer class="modal-foot gb-entry-foot">
          <div class="gb-entry-foot-status">
            <span v-if="dirtyCount">将保存 {{ dirtyCount }} 项修改</span>
            <span v-else>修改分项后即可保存</span>
            <small v-if="dirtyCount && validationErrors.length" class="gb-entry-invalid">{{ validationErrors.length }} 项需要补充</small>
          </div>
          <div class="gb-entry-actions">
            <button type="button" class="btn btn-ghost" :disabled="busy" @click="requestClose">取消</button>
            <button type="button" class="btn btn-secondary" :disabled="!canSave" @click="saveAndNext">保存并下一位</button>
            <button type="submit" class="btn btn-primary" :disabled="!canSave">
              <AppIcon name="save" :size="14" />{{ busy ? '保存中…' : '保存分项草稿' }}
            </button>
          </div>
        </footer>
      </form>
    </section>
  </div>
</template>

<style scoped>
.gb-entry-backdrop { inset: 0 0 0 var(--modal-left, 0); z-index: 60; overflow-y: auto; }
.gb-entry-drawer { max-width: 760px; max-height: min(860px, calc(100dvh - 48px)); }
.gb-entry-form { display: flex; flex: 1; min-height: 0; flex-direction: column; }
.gb-entry-heading { display: grid; gap: 3px; min-width: 0; }
.gb-entry-heading h2 { font-size: var(--text-2xl); }
.gb-entry-heading .gb-hint { margin: 0; }
.gb-entry-body { display: grid; gap: var(--space-3); }
.gb-entry-summary { display: flex; align-items: center; gap: var(--space-2); flex-wrap: wrap; }
.gb-entry-row { display: grid; gap: 10px; padding: 14px; border: 1px solid var(--border); border-radius: var(--radius-md); background: var(--surface-subtle); }
.gb-entry-row.has-change { border-color: color-mix(in oklch, var(--accent) 42%, var(--border)); background: var(--accent-faint); }
.gb-entry-row-head { display: flex; align-items: flex-start; gap: 10px; min-width: 0; }
.gb-entry-index { width: 24px; height: 24px; flex: none; display: grid; place-items: center; border-radius: var(--radius-sm); background: var(--accent-soft); color: var(--accent); font-family: var(--font-mono); font-size: 10px; }
.gb-entry-title { flex: 1; min-width: 0; }
.gb-entry-title strong { display: block; font-size: var(--text-md); overflow-wrap: anywhere; }
.gb-entry-title small { display: block; margin-top: 2px; color: var(--muted); font-size: var(--text-xs); }
.gb-entry-auto { display: flex; align-items: flex-start; gap: 6px; margin: 0; padding: 7px 9px; border-radius: var(--radius-sm); background: var(--surface); color: var(--muted); font-size: var(--text-sm); line-height: 1.5; }
.gb-entry-auto .app-icon { flex: none; margin-top: 1px; color: var(--faint); }
.gb-entry-auto.is-ready { color: var(--fg); }
.gb-entry-auto.is-ready .app-icon { color: var(--success); }
.gb-entry-fields { display: flex; flex-wrap: wrap; align-items: flex-end; gap: 10px 12px; }
.gb-entry-fields label { flex: 1 1 170px; }
.gb-entry-fields .gb-entry-reason { flex-basis: 100%; }
.gb-entry-foot { align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.gb-entry-foot-status { display: grid; gap: 2px; color: var(--muted); font-size: var(--text-sm); }
.gb-entry-invalid { color: var(--warning); font-size: var(--text-xs); }
.gb-entry-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; justify-content: flex-end; }
.gb-entry-error { display: flex; align-items: flex-start; gap: 8px; padding: 10px 20px; border-top: 1px solid color-mix(in oklch, var(--danger) 30%, var(--border)); background: var(--danger-bg); color: var(--danger); font-size: var(--text-sm); line-height: 1.5; }
.gb-entry-error .app-icon { flex: none; margin-top: 1px; }
.gb-entry-discard { display: grid; gap: 10px; padding: 12px 20px; border-top: 1px solid var(--border); background: var(--warning-bg); }
.gb-entry-discard p { margin: 0; font-size: var(--text-sm); }
@media (max-width: 640px) {
  .gb-entry-backdrop { padding: var(--space-3); }
  .gb-entry-drawer { width: 100%; max-width: 100%; max-height: calc(100dvh - 24px); }
  .gb-entry-fields label { flex-basis: 100%; }
  .gb-entry-foot { align-items: stretch; }
  .gb-entry-actions { width: 100%; }
  .gb-entry-actions .btn { flex: 1; }
}
</style>
