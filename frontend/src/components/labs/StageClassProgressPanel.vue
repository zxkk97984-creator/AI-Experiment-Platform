<script setup>
import { randomUuid } from '../../utils/randomUuid.js'
import { computed, ref, watch } from 'vue'
import { labProgressionAPI } from '../../api/labProgression.js'
import { formatDateTime } from '../../utils/format.js'
import { errorMessage, statusLabel } from './labHelpers.js'
import { stageStateLabel, stageStateTone } from './labProgressionHelpers.js'
import './labs.css'

const props = defineProps({
  recordId: { type: [Number, String], default: null },
  offeringId: { type: [Number, String], default: null },
  kind: { type: String, default: null },
  entryId: { type: [Number, String], default: null },
})
const classMode = computed(() => Boolean(props.offeringId && props.kind && props.entryId))
const summary = ref(null)
const selectedRecord = ref(null)
const progress = ref(null)
const activeRecord = computed(() => classMode.value ? selectedRecord.value : props.recordId)
const attempts = ref({})
const opened = ref({})
const decision = ref(null)
const reason = ref('')
const decisionError = ref('')
const deciding = ref(false)
const loading = ref(false)
const loadingRecord = ref(false)
const loadError = ref('')
const recordError = ref('')
let summaryGeneration = 0
let progressGeneration = 0
let attemptGeneration = 0
let requestKey = ''
let requestId = null

async function loadSummary() {
  const generation = ++summaryGeneration
  if (!classMode.value) return
  loading.value = true
  loadError.value = ''
  try {
    const { data } = await labProgressionAPI.getClassProgressionSummary(props.offeringId, props.kind, props.entryId)
    if (generation !== summaryGeneration) return
    summary.value = data
    if (selectedRecord.value && !data.students?.some(student => student.record_id === selectedRecord.value)) selectedRecord.value = null
  } catch (error) {
    if (generation === summaryGeneration) loadError.value = errorMessage(error, '班级分关进度加载失败。')
  } finally {
    if (generation === summaryGeneration) loading.value = false
  }
}
async function loadRecord(decidedStage) {
  const generation = ++progressGeneration
  const id = activeRecord.value
  if (!id) { loadingRecord.value = false; return }
  loadingRecord.value = true
  recordError.value = ''
  try {
    const { data } = await labProgressionAPI.getProgression(id)
    if (generation !== progressGeneration) return
    progress.value = data
    // A decision is itself a new attempt. Never let a pending history response predate the fresh state.
    const previous = attempts.value
    attemptGeneration++
    attempts.value = {}
    for (const stage of data.stages || []) {
      if (!opened.value[stage.id]) continue
      loadAttempts(stage.id, stage.id === decidedStage ? 1 : previous[stage.id]?.page)
    }
  } catch (error) {
    if (generation !== progressGeneration) return
    progress.value = null
    if (error.response?.status !== 404) recordError.value = errorMessage(error, '学生分关进度加载失败。')
  } finally {
    if (generation === progressGeneration) loadingRecord.value = false
  }
}
watch(() => [props.offeringId, props.kind, props.entryId], () => {
  selectedRecord.value = null
  summary.value = null
  loadSummary()
}, { immediate: true })
watch(activeRecord, () => {
  progress.value = null
  recordError.value = ''
  attempts.value = {}
  opened.value = {}
  attemptGeneration++
  decision.value = null
  loadRecord()
}, { immediate: true })

const stats = computed(() => summary.value?.stage_stats || [])
const decisionHistoryLabels = { confirm: '教师确认通过', revoke: '教师撤销确认' }
function stageFor(student, id) { return (student.stages || []).find(stage => stage.id === id) }
function stateText(stage) { return stage?.status === 'not_started' ? '未开始' : stageStateLabel(stage?.state) }
async function loadAttempts(stageId, page = 1) {
  const id = activeRecord.value
  const generation = attemptGeneration
  const old = attempts.value[stageId]
  if (old?.loading) return
  attempts.value[stageId] = { ...old, loading: true, error: '' }
  try {
    const { data } = await labProgressionAPI.listAttempts(id, stageId, { page })
    if (generation !== attemptGeneration) return
    attempts.value[stageId] = { ...data, loading: false }
  } catch (error) {
    if (generation === attemptGeneration) attempts.value[stageId] = { ...old, loading: false, retryPage: page, error: errorMessage(error, '尝试记录加载失败。') }
  }
}
function toggle(stageId) {
  opened.value[stageId] = !opened.value[stageId]
  if (opened.value[stageId] && !attempts.value[stageId]) loadAttempts(stageId)
}
function beginDecision(stage, action) {
  reason.value = ''
  decisionError.value = ''
  requestKey = ''
  decision.value = {
    stage,
    action,
    record: activeRecord.value,
    recordRevision: progress.value.record_revision,
    progressionRevision: progress.value.progression_revision,
  }
}
const decisionLabel = computed(() => decision.value?.action === 'revoke' ? '撤销确认' : '确认通过')
async function submitDecision() {
  const current = decision.value
  const text = reason.value.trim()
  if (!text || !current || current.expired || deciding.value) return
  const key = JSON.stringify([current.record, current.stage.id, current.action, text])
  if (requestKey !== key) { requestKey = key; requestId = randomUuid() }
  deciding.value = true
  decisionError.value = ''
  try {
    await labProgressionAPI.decideStage(current.record, current.stage.id, {
      action: current.action,
      reason: text,
      expected_record_revision: current.recordRevision,
      expected_progression_revision: current.progressionRevision,
      client_request_id: requestId,
    })
    if (decision.value !== current) return
    decision.value = null
    await Promise.all([loadRecord(current.stage.id), loadSummary()])
  } catch (error) {
    if (decision.value !== current) return
    decisionError.value = errorMessage(error, '保存决定失败。')
    if (error.response?.status === 409) {
      // Replacing the expected revisions would turn a stale click into a new decision.
      current.expired = true
      await Promise.all([loadRecord(current.stage.id), loadSummary()])
    }
  } finally { deciding.value = false }
}
</script>

<template>
  <section v-if="decision || loading || loadingRecord || loadError || recordError || summary?.enabled || progress?.enabled" class="lab-record" aria-label="教师分关进度">
    <div class="lab-heading"><h3>{{ classMode ? '班级分关进度' : '学生分关进度' }}</h3>
      <button class="btn btn-ghost btn-sm" type="button" :disabled="loading || loadingRecord || deciding" @click="loadSummary(); loadRecord()">刷新</button>
    </div>
    <p v-if="loading || loadingRecord" role="status">正在加载分关进度…</p>
    <p v-if="loadError || recordError" class="lab-error" role="alert">{{ loadError || recordError }}</p>
    <template v-if="summary?.enabled">
      <ul class="stage-stats">
        <li v-for="stat in stats" :key="stat.stage_id">
          {{ stat.title }}：程序通过 {{ stat.passed_count }}，人工确认 {{ stat.teacher_confirmed_count }}，未通过 {{ stat.failed_count }}，待复验 {{ stat.stale_count }}，未开始 {{ stat.not_started_count }}
        </li>
      </ul>
      <p v-if="!summary.students?.length" class="lab-muted">本班暂无在籍学生。</p>
      <div v-else class="stage-table-wrap">
        <table class="stage-table">
          <caption>学生 × 关卡状态</caption>
          <thead><tr><th scope="col">学生</th><th scope="col">必做进度</th><th v-for="stage in summary.stages" :key="stage.id" scope="col">{{ stage.title }}<span v-if="!stage.required">（选做）</span></th></tr></thead>
          <tbody>
            <tr v-for="student in summary.students" :key="student.student_id">
              <th scope="row">
                <button v-if="student.record_id" class="btn btn-ghost btn-sm" type="button" :aria-pressed="student.record_id === selectedRecord" :disabled="deciding" @click="selectedRecord = student.record_id">{{ student.real_name }} {{ student.student_no }}</button>
                <span v-else>{{ student.real_name }} {{ student.student_no }}</span>
              </th>
              <td>{{ student.passed_required_count }} / {{ student.required_total }}</td>
              <td v-for="stage in summary.stages" :key="stage.id" :title="stageFor(student, stage.id)?.latest_failed_message || ''">{{ stateText(stageFor(student, stage.id)) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
    <ol v-if="progress?.enabled" class="teacher-stage-list">
      <li v-for="stage in progress.stages" :key="stage.id" class="lab-record">
        <div class="lab-heading"><strong>{{ stage.title }}</strong><span :class="stageStateTone(stage.state)">{{ stateText(stage) }}</span></div>
        <ul v-if="stage.checks?.length"><li v-for="check in stage.checks" :key="check.id">{{ statusLabel(check.status) }} · {{ check.message || check.id }}</li></ul>
        <div class="lab-actions">
          <button class="btn btn-ghost btn-sm" type="button" @click="toggle(stage.id)">{{ opened[stage.id] ? '收起历史' : '查看尝试历史' }}</button>
          <button v-if="stage.state === 'teacher_confirmed'" class="btn btn-secondary btn-sm" type="button" :disabled="deciding || loadingRecord || Boolean(decision)" @click="beginDecision(stage, 'revoke')">撤销确认</button>
          <button v-else-if="!['locked', 'program_passed'].includes(stage.state)" class="btn btn-secondary btn-sm" type="button" :disabled="deciding || loadingRecord || Boolean(decision)" @click="beginDecision(stage, 'confirm')">确认通过</button>
        </div>
        <div v-if="opened[stage.id]">
          <p v-if="attempts[stage.id]?.loading" role="status">正在加载尝试记录…</p>
          <p v-else-if="attempts[stage.id]?.error" role="alert">{{ attempts[stage.id].error }} <button type="button" class="btn btn-ghost btn-sm" @click="loadAttempts(stage.id, attempts[stage.id].retryPage)">重试</button></p>
          <p v-else-if="!attempts[stage.id]?.items?.length" class="lab-muted">暂无尝试记录。</p>
          <ul v-else>
            <li v-for="attempt in attempts[stage.id].items" :key="attempt.id">
              #{{ attempt.attempt_number }} · {{ decisionHistoryLabels[attempt.teacher_decision?.action] || statusLabel(attempt.status) }} · {{ formatDateTime(attempt.created_at) }}
              <p v-if="attempt.teacher_decision?.reason">{{ attempt.teacher_decision.reason }}</p>
              <ul v-if="attempt.checks?.length"><li v-for="check in attempt.checks" :key="check.id">{{ statusLabel(check.status) }} · {{ check.message || check.id }}</li></ul>
            </li>
          </ul>
          <div v-if="attempts[stage.id]?.total > attempts[stage.id]?.page_size" class="lab-actions">
            <button type="button" class="btn btn-ghost btn-sm" :disabled="attempts[stage.id].loading || attempts[stage.id].page <= 1" @click="loadAttempts(stage.id, attempts[stage.id].page - 1)">上一页</button>
            <button type="button" class="btn btn-ghost btn-sm" :disabled="attempts[stage.id].loading || attempts[stage.id].page * attempts[stage.id].page_size >= attempts[stage.id].total" @click="loadAttempts(stage.id, attempts[stage.id].page + 1)">下一页</button>
          </div>
        </div>
      </li>
    </ol>
    <Teleport to="body">
      <div v-if="decision" class="stage-dialog-backdrop" @keydown.esc="!deciding && (decision = null)">
        <form class="stage-dialog lab-record" role="dialog" aria-modal="true" aria-label="教师关卡决定" @submit.prevent="submitDecision">
          <h4>{{ decisionLabel }}：{{ decision.stage.title }}</h4>
          <p v-if="decision.action === 'revoke'" class="lab-muted">撤销后，受影响的后续关卡可能需要重新验证。</p>
          <label class="lab-field">原因<textarea v-model="reason" :readonly="decision.expired || deciding" rows="3" maxlength="2000" required autofocus /></label>
          <p v-if="decisionError" class="lab-error" role="alert">{{ decisionError }}</p>
          <p v-if="decision.expired">请关闭此窗口，查看最新进度后重新选择操作。可先复制上方原因。</p>
          <div class="lab-actions">
            <button type="button" class="btn btn-ghost btn-sm" :disabled="deciding" @click="decision = null">{{ decision.expired ? '关闭' : '取消' }}</button>
            <button v-if="!decision.expired" type="submit" class="btn btn-primary btn-sm" :disabled="deciding || !reason.trim()">{{ decisionLabel }}</button>
          </div>
        </form>
      </div>
    </Teleport>
  </section>
</template>

<style scoped>
.stage-stats { margin-block: var(--space-2); padding-inline-start: var(--space-5); }
.stage-table-wrap { overflow-x: auto; }
.stage-table { width: 100%; border-collapse: collapse; }
.stage-table th, .stage-table td { padding: var(--space-2); border-bottom: 1px solid var(--border); text-align: start; min-width: 6rem; }
.teacher-stage-list { list-style: none; padding: 0; }
.stage-dialog-backdrop { position: fixed; inset: 0; z-index: 1200; display: grid; place-items: center; background: rgb(0 0 0 / 50%); }
.stage-dialog { width: min(92vw, 34rem); background: var(--surface); color: var(--fg); padding: var(--space-4); border-radius: var(--radius-md); }
</style>
