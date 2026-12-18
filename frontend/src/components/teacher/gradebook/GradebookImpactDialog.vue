<script setup>
import { computed } from 'vue'
import TeacherDialog from '../ui/TeacherDialog.vue'
import { formatDateTime } from '../../../utils/format.js'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  state: { type: Object, default: () => ({}) },
})
const emit = defineEmits(['update:modelValue', 'confirm', 'cancel'])

const impact = computed(() => props.state?.impact || {})
const stage = computed(() => props.state?.stage || 'local')
const entries = computed(() => impact.value.affectedEntries || [])
const shownEntries = computed(() => entries.value.slice(0, 8))
const totalEntries = computed(() => Number(impact.value.affectedEntriesTotal ?? entries.value.length))
const columns = computed(() => impact.value.affectedColumns || [])

const STATE_LABELS = { scored: '已保存分数', missing: '已确认缺交', exempt: '已设免修', pending: '已标记暂缓评分', auto: '跟随来源' }

function columnActionLabel(action) {
  if (action === 'reassign') return '改换来源后重置'
  if (action === 'disable' || action === 'deactivate') return '取消计入后停用分项'
  if (action === 'reactivate') return '重新启用分项'
  if (action === 'move_category') return '移入所选分类并重算'
  if (String(action || '').includes('move') || String(action || '').includes('reactivate')) return '调整归属并重新启用'
  return '删除分项后清理'
}
function entryText(entry) {
  const who = [entry.studentName, entry.studentNo ? `（${entry.studentNo}）` : ''].join('')
  const column = entry.columnTitle || '分项'
  const state = STATE_LABELS[entry.state] || entry.state || '未发布录入'
  const score = entry.state === 'scored' && entry.score !== null && entry.score !== undefined && entry.score !== ''
    ? ` ${entry.score} 分` : ''
  const reason = entry.reason ? `（备注：${entry.reason}）` : ''
  return `${who || '学生'} · ${column}：${state}${score}${reason}`
}

const boundaryText = computed(() => {
  if (props.state?.boundaryText) return props.state.boundaryText
  const boundary = impact.value.historyBoundary
  if (boundary?.message) return boundary.message
  if (boundary) {
    const parts = []
    if (boundary.published_revision !== null && boundary.published_revision !== undefined) {
      parts.push(`官方版本 v${boundary.published_revision}（${formatDateTime(boundary.published_at)}）保持冻结不变`)
    } else {
      parts.push('尚无已发布官方版本，学生端不会看到草稿修改')
    }
    if (boundary.latest_snapshot_revision !== null && boundary.latest_snapshot_revision !== undefined) {
      const kind = boundary.latest_snapshot_kind === 'archive' ? '归档' : '官方'
      parts.push(`最新${kind}版本 v${boundary.latest_snapshot_revision} 保留`)
    }
    if (boundary.history_count !== undefined) parts.push(`历史版本共 ${boundary.history_count} 个`)
    return `${parts.join('；')}。草稿修订 r${boundary.draft_revision ?? '—'} 的未发布内容按本次修改处理。`
  }
  return '已发布的官方版本与历史归档保持冻结不变，不受草稿修改影响。'
})

const stageNote = computed(() => stage.value === 'server'
  ? '以下影响范围来自服务端预检结果；确认后将携带预检令牌保存。令牌绑定当前修订与本次修改，修改方案或令牌过期后需要重新核对。'
  : '服务端预检接口当前不可用，以下影响范围由前端按已加载的草稿估算。保存时服务端仍会校验修订，但本次确认不代表已获得服务端预检令牌。')
const expiresText = computed(() => props.state?.expiresAt ? `（本次预检令牌有效至 ${formatDateTime(props.state.expiresAt)}）` : '')
const warningText = computed(() => props.state?.warningText || '确认保存后，上述未发布的录入与人工覆盖将被清理且不可恢复；官方版本、归档与历史导出不受影响。')
</script>

<template>
  <TeacherDialog :model-value="modelValue" :title="state.title || '确认保存计分设置'" size="confirm" :busy="Boolean(state.busy)" @close="emit('cancel')">
    <div class="gb-impact">
      <p class="ta-alert" :class="stage === 'server' ? 'is-info' : 'is-warning'">{{ stageNote }}<template v-if="stage === 'server' && expiresText">{{ expiresText }}</template></p>

      <section class="gb-impact-section" aria-label="受影响的未发布分项">
        <h3>受影响的未发布分项</h3>
        <ul v-if="columns.length" class="gb-impact-columns">
          <li v-for="column in columns" :key="`${column.action}-${column.key}`">
            <strong>{{ column.title }}</strong>
            <span v-if="column.categoryTitle" class="ta-muted">（{{ column.categoryTitle }}）</span>
            <span class="gb-impact-action">{{ columnActionLabel(column.action) }}</span>
            <small v-if="column.entryCount">含未发布录入 {{ column.entryCount }} 项</small>
          </li>
        </ul>
        <p v-else class="ta-help">没有分项会被删除或改换来源。</p>
      </section>

      <section class="gb-impact-section" aria-label="受影响的未发布录入">
        <h3>受影响的未发布录入 <span class="ta-mono">共 {{ totalEntries }} 项</span></h3>
        <ul v-if="shownEntries.length" class="gb-impact-entries">
          <li v-for="(entry, index) in shownEntries" :key="`${entry.studentId}-${entry.columnTitle}-${index}`">{{ entryText(entry) }}</li>
        </ul>
        <p v-else class="ta-help">没有未发布的人工录入会被清理。</p>
        <p v-if="totalEntries > shownEntries.length" class="ta-help">仅列出前 {{ shownEntries.length }} 项，另有 {{ totalEntries - shownEntries.length }} 项未逐条展示。</p>
      </section>

      <section class="gb-impact-section" aria-label="历史边界">
        <h3>历史边界</h3>
        <p class="ta-help">{{ boundaryText }}</p>
      </section>

      <p class="gb-impact-warning">{{ warningText }}</p>
      <p v-if="state.error" class="ta-alert is-danger" role="alert">{{ state.error }}</p>
    </div>
    <template #footer>
      <button type="button" class="ta-btn ta-btn-ghost" data-cancel :disabled="Boolean(state.busy)" @click="emit('cancel')">取消</button>
      <button type="button" class="ta-btn ta-btn-primary" :disabled="Boolean(state.busy)" @click="emit('confirm')">
        {{ state.busy ? '正在保存…' : (state.confirmText || '确认保存') }}
      </button>
    </template>
  </TeacherDialog>
</template>

<style scoped>
.gb-impact { display: grid; gap: 14px; color: var(--ta-ink, #222a29); }
.gb-impact p { margin: 0; }
.gb-impact-section { display: grid; gap: 6px; }
.gb-impact-section h3 { margin: 0; font-size: 14px; font-weight: 600; color: var(--ta-ink, #222a29); }
.gb-impact-section h3 .ta-mono { margin-left: 6px; font-weight: 500; color: var(--ta-muted, #66706c); }
.gb-impact-columns, .gb-impact-entries { display: grid; gap: 5px; margin: 0; padding-left: 18px; font-size: 13px; line-height: 1.6; }
.gb-impact-columns li { padding-left: 2px; }
.gb-impact-action { margin-left: 6px; color: var(--ta-warn, #9a5a16); }
.gb-impact-columns small { display: block; color: var(--ta-muted, #66706c); font-size: 12px; }
.gb-impact-warning { padding: 10px 12px; border-radius: 4px; background: var(--ta-danger-bg, #faeae6); color: #7a3028; font-size: 13px; line-height: 1.6; }
</style>
