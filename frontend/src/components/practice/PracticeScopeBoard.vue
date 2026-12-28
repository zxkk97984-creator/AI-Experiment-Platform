<script setup>
// 学生与教师共用的练习榜单：全平台 / 行政班 × 普通测试 / AI 综合。
// 范围、班级、类型和本人窗口同步到 URL；行政班授权由后端决定。
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import DashboardAsyncState from '../dashboard/DashboardAsyncState.vue'
import DsSelect from '../ui/DsSelect.vue'
import AppIcon from '../ui/AppIcon.vue'
import PracticeNotice from './PracticeNotice.vue'
import PracticeLeaderboardTable from './PracticeLeaderboardTable.vue'
import { listErrorVisible, usePracticeLoad } from './usePracticeLoad.js'
import { practiceErrorMessage } from './practiceHelpers.js'
import { practiceSocialAPI } from '../../api/practice.js'
import { useAppStore } from '../../stores/app.js'
import { formatDateTime } from '../../utils/format.js'

const props = defineProps({
  readonly: { type: Boolean, default: false },
  showOptIn: { type: Boolean, default: false },
})
const app = useAppStore()
const route = useRoute()
const router = useRouter()
const BOARD_OPTIONS = [
  { value: 'deterministic', label: '普通测试' },
  { value: 'ai', label: 'AI 综合' },
]
const scope = ref('platform')
const board = ref('deterministic')
const view = ref('top')
const scopeId = ref('')
const scopes = ref([])
const scopesLoading = ref(true)
const scopeError = ref('')
const data = ref({})
const optIn = ref(false)
const savingOptIn = ref(false)
let stopWatch
let disposed = false

const studentView = computed(() => props.showOptIn && !props.readonly)
const classScope = computed(() => scope.value === 'administrative_class')
const selectedClass = computed(() => scopes.value.find(item => Number(item.id) === Number(scopeId.value)) || null)
const awaitingScope = computed(() => classScope.value && !scopeId.value)
const scopeLabel = computed(() => classScope.value ? (selectedClass.value?.name || '行政班') : '全平台榜')
const boardLabel = computed(() => BOARD_OPTIONS.find(item => item.value === board.value)?.label || '')
const generatedAt = computed(() => data.value.recalculated_at || data.value.generated_at || '')
const isStudentPayload = computed(() => typeof data.value.opt_in === 'boolean')
const notOptedIn = computed(() => scope.value === 'platform' && isStudentPayload.value && !optIn.value)
const me = computed(() => data.value.me || null)
const truncated = computed(() => data.value.truncated === true)
const queue = computed(() => data.value.meta?.queue || {})
const waitingRecompute = computed(() => Number(queue.value.queued) > 0)
const podium = computed(() => Array.isArray(data.value.podium) ? data.value.podium.slice(0, 3) : [])
const podiumSlots = computed(() => {
  if (!podium.value.length) return []
  const slots = podium.value.map((item, index) => ({ item, place: index + 1, rank: item.rank, vacant: false }))
  const nextRank = podium.value[podium.value.length - 1].rank + 1
  while (slots.length < 3) {
    slots.push({ item: null, place: slots.length + 1, rank: nextRank + slots.length - podium.value.length, vacant: true })
  }
  return slots
})
const rows = computed(() => view.value === 'me' ? (data.value.window || []) : (data.value.items || []))
const noClass = computed(() => classScope.value && !scopesLoading.value && !scopes.value.length)
const multipleClasses = computed(() => scopes.value.length > 1)

function classLabel(item) {
  const major = item.major?.name || '未设置专业'
  return `${major} · ${item.entry_year}级 · ${item.name}`
}

const { loading, error, forbidden, quotaExhausted, load, invalidate } = usePracticeLoad(async ({ isCurrent }) => {
  if (awaitingScope.value) return null
  const response = await practiceSocialAPI.leaderboard({
    scope: scope.value,
    scope_id: classScope.value ? Number(scopeId.value) : undefined,
    board: board.value,
    view: studentView.value ? view.value : 'top',
  })
  if (!isCurrent()) return response
  data.value = response.data || {}
  if (typeof data.value.opt_in === 'boolean') optIn.value = data.value.opt_in
  return response
}, { fallbackMessage: '排行榜加载失败，请稍后重试' })

function syncQuery() {
  const query = { ...route.query }
  if (scope.value === 'administrative_class') query.scope = 'class'
  else delete query.scope
  if (classScope.value && scopeId.value) query.class_id = String(scopeId.value)
  else delete query.class_id
  if (board.value !== 'deterministic') query.board = board.value
  else delete query.board
  if (studentView.value && view.value === 'me') query.view = 'me'
  else delete query.view
  router.push({ path: route.path, query })
}

function applyRoute() {
  scope.value = route.query.scope === 'class' ? 'administrative_class' : 'platform'
  board.value = route.query.board === 'ai' ? 'ai' : 'deterministic'
  view.value = studentView.value && route.query.view === 'me' ? 'me' : 'top'
  const requested = Number(route.query.class_id)
  if (classScope.value) {
    if (Number.isSafeInteger(requested) && scopes.value.some(item => Number(item.id) === requested)) scopeId.value = String(requested)
    else scopeId.value = scopes.value.length === 1 ? String(scopes.value[0].id) : ''
  }
}

async function loadScopes() {
  if (disposed) return
  scopesLoading.value = true
  scopeError.value = ''
  try {
    const { data: payload } = await practiceSocialAPI.scopes()
    if (disposed) return
    scopes.value = payload.items || []
    if (payload.current_class_id && !scopeId.value) scopeId.value = String(payload.current_class_id)
  } catch (e) {
    if (!disposed) scopeError.value = practiceErrorMessage(e, '行政班范围加载失败，请重试')
  } finally {
    if (!disposed) scopesLoading.value = false
  }
}

function loadFromRoute() {
  if (disposed) return
  applyRoute()
  invalidate()
  data.value = {}
  if (!awaitingScope.value && !noClass.value) return load()
}

async function retryScopes() {
  await loadScopes()
  if (disposed || scopeError.value) return
  await loadFromRoute()
}

function changeScope(next) {
  if (scope.value === next) return
  invalidate()
  data.value = {}
  scope.value = next
  if (next === 'administrative_class' && !scopeId.value && scopes.value.length === 1) scopeId.value = String(scopes.value[0].id)
  syncQuery()
}
function changeBoard(next) {
  if (board.value === next) return
  board.value = next
  syncQuery()
}
function changeView(next) {
  if (view.value === next) return
  view.value = next
  syncQuery()
}
function changeClass(value) {
  scopeId.value = value
  syncQuery()
}
async function toggleOptIn() {
  const next = !optIn.value
  savingOptIn.value = true
  try {
    const response = await practiceSocialAPI.setOptIn(next)
    optIn.value = response.data?.opt_in === true
    app.showToast(next ? '已加入全平台榜（以化名展示）' : '已退出全平台榜', 'success')
    if (!awaitingScope.value) await load({ silent: true })
  } catch (e) {
    app.showToast(practiceErrorMessage(e, '操作失败，请稍后重试'), 'error')
  } finally {
    savingOptIn.value = false
  }
}

onMounted(async () => {
  await loadScopes()
  if (disposed) return
  stopWatch = watch(() => [route.query.scope, route.query.class_id, route.query.board, route.query.view], loadFromRoute)
  loadFromRoute()
})
onBeforeUnmount(() => { disposed = true; stopWatch?.(); invalidate() })
</script>

<template>
  <section class="practice-board-workspace" :class="{ 'student-board': studentView }">
    <PracticeNotice v-if="forbidden" tone="danger" title="权限不足" assertive>
      当前账号不能查看这个行政班或全平台练习榜。
    </PracticeNotice>

    <PracticeNotice v-else-if="quotaExhausted" tone="danger" title="今日额度已用完" assertive>
      AI 综合榜会等额度恢复后更新；普通测试不受影响。
    </PracticeNotice>

    <p v-if="scopeError" role="alert" class="scope-error">{{ scopeError }} <button type="button" :disabled="scopesLoading" @click="retryScopes">重试</button></p>

    <div v-if="!forbidden" class="leaderboard-toolbar">
      <div class="scope-switch" role="group" aria-label="榜单范围">
        <span class="filter-label" aria-hidden="true">范围</span>
        <button type="button" :class="{ active: scope === 'platform' }" :aria-pressed="scope === 'platform'" @click="changeScope('platform')">全平台</button>
        <button type="button" :class="{ active: classScope }" :aria-pressed="classScope" @click="changeScope('administrative_class')">{{ studentView ? '我的班级' : '行政班' }}</button>
      </div>
      <div class="board-switch" role="group" aria-label="评分类型">
        <span class="filter-label" aria-hidden="true">评分</span>
        <button v-for="option in BOARD_OPTIONS" :key="option.value" type="button" :class="{ active: board === option.value }" :aria-pressed="board === option.value" @click="changeBoard(option.value)">{{ option.label }}</button>
      </div>
      <DsSelect v-if="classScope && multipleClasses" :model-value="scopeId" aria-label="选择行政班" @update:model-value="changeClass">
        <option value="">选择行政班</option>
        <option v-for="item in scopes" :key="item.id" :value="item.id">{{ classLabel(item) }}</option>
      </DsSelect>
      <span v-else-if="classScope && selectedClass" class="class-name">{{ classLabel(selectedClass) }}</span>
      <button type="button" class="refresh" :disabled="awaitingScope || scopesLoading" @click="load"><AppIcon name="refresh" :size="14" />刷新</button>
    </div>

    <PracticeNotice v-if="noClass && !forbidden" tone="info" title="尚未分配行政班">
      请联系教师或管理员分配专业、入学年份和行政班；全平台榜仍可正常查看。
    </PracticeNotice>
    <PracticeNotice v-else-if="classScope && scopes.length > 1 && !scopeId && !forbidden" tone="info" title="请选择行政班">
      只展示你有权限查看的行政班。
    </PracticeNotice>
    <PracticeNotice v-if="!forbidden && waitingRecompute" tone="warning" :title="`等待重算 · 判题队列排队 ${queue.queued} 项`">
      后台会在判题完成后重算榜单；排队中的成绩不会提前计入。
    </PracticeNotice>

    <template v-if="!forbidden && !awaitingScope && !noClass">
      <section v-if="podiumSlots.length" class="podium" aria-label="榜单前三名">
        <article v-for="slot in podiumSlots" :key="slot.vacant ? `vacant-${slot.rank}` : `${slot.item.rank}-${slot.item.display_name}`" :class="[`place-${slot.place}`, { mine: slot.item?.is_me, vacant: slot.vacant }]">
          <span class="podium-rank">#{{ slot.rank }}</span>
          <div v-if="slot.vacant"><strong>虚位以待</strong><small>暂无上榜同学</small></div>
          <template v-else>
            <div><strong>{{ slot.item.display_name }}</strong><small>{{ slot.item.solved_count }} 题 · {{ slot.item.total_score }} 分</small></div>
            <span v-if="slot.item.is_me" class="mine-tag">我</span>
          </template>
        </article>
      </section>

      <div v-if="studentView" class="me-summary">
        <div>
          <span class="summary-label">我的名次</span>
          <strong :class="{ empty: !me }">{{ me ? `#${me.rank}` : '暂未上榜' }}</strong>
          <small v-if="me">{{ me.solved_count }} 题 · {{ me.total_score }} 分</small>
          <small v-else>完成练习并判题后会出现在这里</small>
        </div>
        <button type="button" class="btn btn-secondary" @click="changeView(view === 'me' ? 'top' : 'me')">{{ view === 'me' ? '返回榜单' : '查看我的名次' }}</button>
      </div>

      <div v-if="studentView && scope === 'platform' && !forbidden" class="opt-in-row">
        <label class="opt-in">
          <input type="checkbox" :checked="optIn" :disabled="savingOptIn" @change="toggleOptIn" />
          <span>加入全平台榜（以化名展示，可随时退出）</span>
        </label>
        <p>全平台榜不展示学号、姓名或源码；退出后班内榜与历史成绩不受影响。</p>
      </div>
      <PracticeNotice v-if="notOptedIn && !forbidden" tone="info" title="你尚未加入全平台榜">
        你仍可查看全平台排名；加入后会以化名参与。
      </PracticeNotice>
      <PracticeNotice v-if="view === 'me' && !me && !forbidden" tone="info" title="暂时没有你的名次">
        当前范围还没有计入榜单的练习成绩。
      </PracticeNotice>

      <p class="board-caption">{{ scopeLabel }} · {{ boardLabel }} · {{ data.total || 0 }} 人<span v-if="truncated">（展示前 100 名，本人名次按完整榜单计算）</span></p>
      <DashboardAsyncState :loading="loading" :error="listErrorVisible(error, forbidden)" :empty="!rows.length" :empty-title="waitingRecompute ? '等待重算，榜单尚未更新' : '还没有人完成练习'" :empty-body="waitingRecompute ? '后台正在处理判题队列，完成后会重算并展示真实榜单。' : '完成并判题后，真实成绩会出现在这里。'" @retry="load">
        <PracticeLeaderboardTable v-if="rows.length" :items="rows" />
      </DashboardAsyncState>
      <p v-if="generatedAt" class="generated-at">榜单快照时间：{{ formatDateTime(generatedAt) }} · 由后台重算</p>
    </template>
  </section>
</template>

<style scoped>
.practice-board-workspace { display: flex; flex-direction: column; gap: 18px; }
.scope-error { display: flex; gap: 12px; align-items: center; margin: 0; color: var(--danger); }
.leaderboard-toolbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px 24px;
  padding-bottom: 16px;
  border-bottom: 1px solid var(--border);
}
.scope-switch, .board-switch { display: flex; align-items: center; gap: 6px; }
.filter-label { margin-right: 4px; color: #596862; font-size: 14px; }
.leaderboard-toolbar button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-height: 38px;
  padding: 0 14px;
  border: 1px solid #cbd4cf;
  border-radius: 5px;
  color: #33423e;
  background: #fff;
  font-size: 14px;
  white-space: nowrap;
}
.leaderboard-toolbar button:hover:not(:disabled, .active) { border-color: #438269; color: #10563e; background: #f3f8f5; }
.leaderboard-toolbar button.active { border-color: #136548; background: #e5f2eb; color: #0f593e; font-weight: 600; }
.leaderboard-toolbar button:focus-visible { outline: 2px solid #136548; outline-offset: 2px; }
.leaderboard-toolbar :deep(select), .class-name { min-width: 0; max-width: min(100%, 310px); font-size: 14px; }
.class-name { overflow-wrap: anywhere; }
.refresh { margin-left: auto; }
.refresh:disabled { opacity: .55; }
.podium { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; }
.podium article { display: flex; align-items: center; gap: 12px; min-width: 0; padding: 16px; border: 1px solid var(--border); border-radius: var(--radius-lg); background: var(--surface); }
.podium article.place-1 { border-color: color-mix(in srgb, var(--accent) 35%, var(--border)); background: linear-gradient(135deg, var(--accent-soft), var(--surface)); }
.podium article.mine { box-shadow: inset 0 0 0 1px var(--accent); }
.podium article.vacant { border-style: dashed; background: var(--surface-sunken); }
.podium article.vacant strong { color: var(--muted); font-weight: 500; }
.podium article.vacant .podium-rank { color: var(--faint); }
.podium-rank { font: 700 20px var(--font-mono); color: var(--accent); }
.podium div { display: grid; min-width: 0; gap: 3px; }
.podium strong { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.podium small { color: var(--muted); }
.mine-tag { margin-left: auto; padding: 2px 7px; border-radius: 99px; color: var(--accent); background: var(--accent-soft); font-size: var(--text-xs); }
.me-summary { display: flex; align-items: center; justify-content: space-between; gap: 16px; padding: 16px 18px; border: 1px solid var(--border); border-radius: var(--radius-lg); background: var(--surface); }
.me-summary > div { display: flex; align-items: baseline; gap: 12px; min-width: 0; }
.summary-label { color: var(--muted); }
.me-summary strong { color: var(--accent); font-size: 22px; }
.me-summary strong.empty { color: var(--muted); font-size: 18px; }
.me-summary small { color: var(--muted); }
.opt-in-row { display: grid; gap: 4px; }
.opt-in { display: inline-flex; align-items: center; gap: 8px; font-weight: 600; }
.opt-in-row p, .board-caption, .generated-at { margin: 0; color: var(--muted); font-size: var(--text-sm); }
.board-caption span { margin-left: 6px; }
@media (max-width: 640px) {
  .leaderboard-toolbar { display: grid; grid-template-columns: minmax(0, 1fr); gap: 10px; }
  .scope-switch, .board-switch { display: grid; grid-template-columns: auto 1fr 1fr; }
  .leaderboard-toolbar button { min-height: 44px; padding: 0 8px; }
  .leaderboard-toolbar :deep(select) { width: 100%; max-width: none; }
  .refresh { margin-left: 0; }
  .podium { grid-template-columns: 1fr; }
  .podium article { padding: 11px 13px; }
  .me-summary { align-items: flex-start; flex-direction: column; }
  .me-summary > div { align-items: flex-start; flex-wrap: wrap; }
}
</style>
