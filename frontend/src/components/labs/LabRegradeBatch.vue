<script setup>
import { computed, ref, watch, onBeforeUnmount } from 'vue'
import { useAuthStore } from '../../stores/auth.js'
import { labsAPI } from '../../api/labs.js'
import { experimentsAPI } from '../../api/experiments.js'
import { useAppStore } from '../../stores/app.js'
import { errorMessage } from './labHelpers.js'
const props = defineProps({
  kind: { type: String, required: true },
  entryId: { type: [Number, String], required: true },
  version: { type: Number, required: true },
  offeringId: { type: [Number, String], default: null },
  expectedAssessmentId: { type: Number, default: null },
  refreshBinding: { type: Function, default: null },
})
const app = useAppStore()
const auth = useAuthStore()
// 有教学班的实验统一走整班重评；未分班历史数据仅管理员可处理。
const canRegrade = computed(() => Boolean(props.offeringId) || auth.isAdmin)
const rows = ref([])
const selected = ref([])
const emit = defineEmits(['applied'])
const query = ref('')
const reason = ref('')
const busy = ref(false)
const loaded = ref(false)
const error = ref('')
const targetChanged = ref(false)
const batch = ref(null)
const running = computed(() => batch.value?.status === 'running')
const polling = ref(false)
let timer
let generation = 0
let polls = 0

function clearSelection() {
  selected.value = []
  rows.value = []
  loaded.value = false
  reason.value = ''
}
function resetScope() {
  generation++
  clearTimeout(timer)
  polling.value = false
  busy.value = false
  batch.value = null
  targetChanged.value = false
  query.value = ''
  error.value = ''
  clearSelection()
}
watch(() => [props.kind, props.entryId, props.offeringId, props.version, props.expectedAssessmentId, auth.role], resetScope)
onBeforeUnmount(resetScope)

const records = computed(() => {
  const grouped = new Map()
  for (const row of rows.value) {
    if (row.entry_type !== props.kind || Number(row.entry_id) !== Number(props.entryId)) continue
    // 列表也包含人工批阅的历史记录。批量重评仅接受 LabSubmission 的完整集合。
    if (row.lab_enabled === false) continue
    // 旧版接口未给出班级归属，保留原接口查询范围并交由服务端复核。
    if (row.offering_id !== undefined && Number(row.offering_id) !== Number(props.offeringId)) continue
    if (!grouped.has(row.record_id)) grouped.set(row.record_id, { id: row.record_id, name: row.student_name || row.student_username || '学生', submissions: [] })
    grouped.get(row.record_id).submissions.push(row)
  }
  return [...grouped.values()]
})
const selectedIds = computed(() => records.value.filter(r => selected.value.includes(r.id)).flatMap(r => r.submissions.map(s => s.id)))
async function load() {
  if (!canRegrade.value || targetChanged.value || busy.value || running.value || polling.value) return
  const scope = generation
  busy.value = true
  error.value = ''
  clearSelection()
  try {
    const items = []
    let page = 1
    let total
    do {
      const { data } = await experimentsAPI.listSubmissions({ entry_id: props.entryId, ...(props.offeringId ? { offering_id: props.offeringId } : {}), q: query.value.trim() || undefined, page, page_size: 100 })
      if (scope !== generation) return
      if (total != null && total !== data.total) throw new Error('提交数量已变化，请重新加载')
      total = data.total
      if (total > 5000) throw new Error('匹配提交超过 5000 条，请输入学生姓名或学号缩小范围后加载')
      items.push(...data.items)
      page++
      if (!data.items.length) break
    } while (items.length < total)
    if (items.length !== total || new Set(items.map(row => row.id)).size !== total) {
      throw new Error('提交列表不完整或有重复，请重新加载')
    }
    rows.value = items
    if (props.offeringId) selected.value = records.value.map(r => r.id)
    loaded.value = true
  } catch (e) { if (scope === generation) error.value = errorMessage(e) }
  finally { if (scope === generation) busy.value = false }
}
async function regrade() {
  if (!canRegrade.value || targetChanged.value || !reason.value.trim() || !selectedIds.value.length || busy.value || running.value || polling.value) return
  const scope = generation
  busy.value = true
  error.value = ''
  try {
    const target = props.offeringId ? [props.offeringId] : []
    if (props.offeringId && props.expectedAssessmentId != null) target.push(props.expectedAssessmentId)
    const payload = { submission_ids: selectedIds.value, reason: reason.value.trim() }
    const { data } = await labsAPI.regradeBatch(props.kind, props.entryId, payload, ...target)
    if (scope !== generation) return
    batch.value = data
    clearSelection()
    polls = 0
    app.showToast('重评批次已创建', 'success')
    await pollBatch()
  } catch (e) {
    if (scope !== generation) return
    if (props.offeringId && e?.response?.status === 409 && e.response.data?.detail?.code === 'LAB_TARGET_CHANGED') {
      targetChanged.value = true
    } else error.value = errorMessage(e)
  } finally { if (scope === generation) busy.value = false }
}
async function pollBatch() {
  if (!batch.value || polling.value) return
  clearTimeout(timer)
  const scope = generation
  const id = batch.value.id
  polling.value = true
  try {
    const { data } = await labsAPI.getRegradeBatch(id)
    if (scope !== generation || id !== batch.value?.id) return
    error.value = ''
    batch.value = data
    if (props.offeringId && data.status === 'succeeded') emit('applied')
    if (data.status === 'running' && polls++ < 1440) timer = setTimeout(pollBatch, 5000)
  } catch (e) {
    if (scope === generation && id === batch.value?.id) error.value = errorMessage(e)
  } finally {
    if (scope === generation) polling.value = false
  }
}
</script>
<template>
  <p v-if="!canRegrade" class="lab-muted">如需重评，请前往对应教学班的「教学任务 → 实验评分配置」，发布本班新评分版本后整班重评。</p>
  <details v-else><summary>使用第 {{ version }} 版标准重评历史提交</summary>
    <p class="lab-muted">{{ offeringId ? '本班该实验全部学生的自动评测提交一起重评；成功后统一采用新标准，失败或撤销授课权限时保留原成绩。' : '仅可核对未分班的历史自动评测提交。已分班的记录请到对应教学班的「教学任务 → 实验评分配置」整班重评。' }}</p>
    <label v-if="!offeringId" class="lab-field">按学生姓名或学号查找<input v-model="query" :disabled="busy || running || polling" @input="clearSelection" placeholder="留空加载本实验的历史提交" /></label>
    <button class="btn btn-secondary btn-sm" type="button" :disabled="busy || running || polling || targetChanged" @click="load">{{ busy ? '处理中…' : offeringId ? '加载本班全部提交' : '加载可选学生' }}</button>
    <p v-if="targetChanged" class="lab-error" role="alert">
      目标评分版本已变化，未发起重评。请先核对新版本，再决定是否重新提交。
      <button v-if="refreshBinding" class="btn btn-ghost btn-sm" type="button" @click="refreshBinding">刷新生效状态</button>
    </p>
    <p v-else-if="error" class="lab-error" role="alert">{{ error }}</p>
    <p v-if="batch" role="status">重评进度：{{ batch.completed || 0 }}/{{ batch.total ?? batch.submission_ids?.length ?? '—' }} · {{ batch.status === 'succeeded' ? '已全部完成并发布' : batch.status === 'needs_review' ? '需要教师处理，原成绩保留' : '正在重评，原成绩暂时保留' }} <button type="button" class="btn btn-ghost btn-sm" :disabled="polling || busy" @click="polls = 0; pollBatch()">刷新</button></p>
    <p v-if="loaded && !records.length" class="lab-muted">没有匹配的自动评测提交。</p>
    <p v-if="!offeringId && records.some(record => record.submissions.some(s => s.offering_id === undefined))" class="lab-muted">部分提交未返回班级归属，提交时将由服务器核验。</p>
    <label v-for="record in records" :key="record.id" class="lab-check"><input v-model="selected" type="checkbox" :value="record.id" :disabled="busy || Boolean(offeringId)" />{{ record.name }} · 全部 {{ record.submissions.length }} 次提交</label>
    <template v-if="records.length">
      <label class="lab-field">批量重评原因<textarea v-model="reason" :disabled="busy" rows="2" maxlength="2000" placeholder="例如：纠正测试标签后，按新标准重评全部历史结果" /></label>
      <button class="btn btn-secondary" type="button" :disabled="busy || polling || targetChanged || !reason.trim() || !selectedIds.length" @click="regrade">重评已选 {{ selected.length }} 位学生的 {{ selectedIds.length }} 次提交</button>
    </template>
  </details>
</template>
