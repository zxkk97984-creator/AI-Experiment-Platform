<script setup>
// C06 未交名单抽屉：整班分母 + 未交 / 部分提交 / 已交齐 / 判题异常分组。
// 数据优先走后端 progress/students 接口；后端尚未落地时，兼容使用
// 授课班学生 + 题目 + 既有提交列表在本地拼装（不修改任何现有接口）。
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import TeacherDrawer from '../teacher/ui/TeacherDrawer.vue'
import TeacherSelect from '../teacher/ui/TeacherSelect.vue'
import AppIcon from '../ui/AppIcon.vue'
import { useAppStore } from '../../stores/app.js'
import { assignmentWorkflowApi, isNotFound } from './assignmentWorkflowApi.js'
import {
  ROSTER_GROUPS, normalizeRosterResponse, normalizeGroup, filterRosterRows, buildRosterCsv,
  rosterFilename, rosterGroupLabel, triggerBlobDownload,
} from './assignmentProgress.js'
import { assignmentsAPI } from '../../api/assignments.js'
import { offeringsAPI } from '../../api/offerings.js'
import { judgeAPI } from '../../api/judge.js'
import { formatTeachingDateTime } from '../../utils/teacherTime.js'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  assignment: { type: Object, default: null },
  initialGroup: { type: String, default: 'not_started' },
})
const emit = defineEmits(['update:modelValue', 'close'])
const app = useAppStore()

const group = ref('all')
const search = ref('')
const page = ref(1)
const pageSize = ref(10)
const loading = ref(false)
const loadedOnce = ref(false)
const error = ref('')
const rows = ref([])
const total = ref(0)
const summary = ref({ eligible: 0, completed: 0, partial: 0, not_started: 0, anomaly: 0 })
const asOf = ref(null)
const localMode = ref(false)
const localRows = ref([])
const exporting = ref(false)
const exportError = ref('')
const exportNotice = ref('')

let loadTicket = 0
let searchTimer = null

const groupOptions = computed(() => {
  const tabs = ROSTER_GROUPS.map((item) => ({
    value: item.key,
    label: `${item.label}（${countFor(item.key)}）`,
  }))
  return tabs
})

const tabs = computed(() => ROSTER_GROUPS.map((item) => ({ ...item, count: countFor(item.key) })))
const scopeLabel = computed(() => {
  const a = props.assignment || {}
  return a._scopeLabel || a.offering_label || a.class_name || (a.offering_id ? '教学班' : '共享课程模板')
})
const dueText = computed(() => {
  const due = props.assignment?.due_at
  if (!due) return '长期开放'
  return `${formatTeachingDateTime(due)} 截止`
})

function countFor(key) {
  const s = summary.value || {}
  if (key === 'all') return Number(s.eligible || 0)
  return Number(s[key] || 0)
}

function resetState() {
  group.value = ['all', ...ROSTER_GROUPS.map((g) => g.key)].includes(props.initialGroup) ? props.initialGroup : 'not_started'
  search.value = ''
  page.value = 1
  pageSize.value = 10
  rows.value = []
  total.value = 0
  summary.value = { eligible: 0, completed: 0, partial: 0, not_started: 0, anomaly: 0 }
  asOf.value = null
  error.value = ''
  exportError.value = ''
  exportNotice.value = ''
  localMode.value = false
  localRows.value = []
  loadedOnce.value = false
}

function normalizeError(e) {
  return e?.response?.data?.detail?.message || e?.message || '名单加载失败，请重试'
}

async function load() {
  const assignment = props.assignment
  if (!props.modelValue || !assignment?.id) return
  const ticket = ++loadTicket
  loading.value = true
  error.value = ''
  try {
    if (localMode.value) {
      if (ticket !== loadTicket) return
      applyLocalSlice()
      return
    }
    const params = { page: page.value, page_size: pageSize.value }
    if (group.value !== 'all') params.group = group.value
    if (search.value.trim()) params.q = search.value.trim()
    let payload
    try {
      const response = await assignmentWorkflowApi.roster(assignment.id, params)
      payload = response?.data
      if (ticket !== loadTicket) return
      const normalized = normalizeRosterResponse(payload, params)
      // 服务端若未实现分组筛选（返回了其他分组的行）则在已返回数据上做保底过滤
      if (group.value !== 'all' && group.value !== 'anomaly'
        && normalized.items.some((row) => row.group !== group.value) && !normalized.groups) {
        const filtered = normalized.items.filter((row) => row.group === group.value)
        rows.value = filtered
        total.value = filtered.length
      } else {
        rows.value = normalized.items
        total.value = normalized.total
      }
      const hasAnySummary = normalized.summary.eligible > 0 || normalized.total > 0
        || payload?.summary != null || payload?.counts != null
      if (hasAnySummary) summary.value = normalized.summary
      asOf.value = normalized.asOf
      loadedOnce.value = true
      if (!hasAnySummary && payload == null) throw new Error('名单接口无数据')
    } catch (e) {
      if (ticket !== loadTicket) return
      if (isNotFound(e)) {
        // 新接口尚未落地：兼容旧结构本地拼装（仅当可以看到授课班学生/题目/提交时）
        await loadLegacyRoster(ticket)
        return
      }
      throw e
    }
  } catch (e) {
    if (ticket !== loadTicket) return
    error.value = normalizeError(e)
    rows.value = []
  } finally {
    if (ticket === loadTicket) loading.value = false
  }
}

function applyLocalSlice() {
  const filtered = filterRosterRows(localRows.value, { group: group.value, q: search.value })
  total.value = filtered.length
  const start = (page.value - 1) * pageSize.value
  rows.value = filtered.slice(start, start + pageSize.value)
  loadedOnce.value = true
}

function submissionTime(row) {
  return row?.created_at || row?.submitted_at || row?.updated_at || row?.finished_at || ''
}

/** 旧结构兼容：从授课班名单 + 题目 + 提交记录拼装整班名单（去重到学生×题目）。 */
async function loadLegacyRoster(ticket) {
  const assignment = props.assignment
  if (!assignment?.offering_id) {
    localMode.value = true
    localRows.value = []
    summary.value = { eligible: 0, completed: 0, partial: 0, not_started: 0, anomaly: 0 }
    applyLocalSlice()
    return
  }
  const [studentsRes, questionsRes] = await Promise.all([
    offeringsAPI.students(assignment.offering_id),
    assignmentsAPI.getQuestions(assignment.id),
  ])
  if (ticket !== loadTicket) return
  const students = studentsRes?.data?.items || studentsRes?.data || []
  const questions = questionsRes?.data?.items || questionsRes?.data || []
  const questionIds = new Set(questions.map((q) => Number(q.id)))
  const submissions = []
  let p = 1
  let totalPages
  do {
    const res = await judgeAPI.list({ page: p, page_size: 100 })
    if (ticket !== loadTicket) return
    const data = res?.data || {}
    const items = data.items || data || []
    for (const item of items) {
      if (questionIds.has(Number(item.question_id))) submissions.push(item)
    }
    const totalCount = Number(data.total ?? items.length)
    totalPages = Math.max(1, Math.ceil(totalCount / 100))
    p += 1
  } while (p <= totalPages && p <= 100)
  if (ticket !== loadTicket) return

  const latestByKey = new Map()
  for (const item of submissions) {
    const key = `${item.student_id}:${item.question_id}`
    const previous = latestByKey.get(key)
    if (!previous || Number(item.id || 0) >= Number(previous.id || 0)) latestByKey.set(key, item)
  }
  const whitelist = new Set((assignment.whitelist_student_ids || []).map(Number))
  const excluded = new Set((assignment.excluded_student_ids || []).map(Number))
  const onlyWhitelist = assignment.audience_mode === 'whitelist_only' && whitelist.size > 0
  const visibleStudents = students.filter((s) => {
    const id = Number(s.id ?? s.student_id)
    const status = String(s.status ?? s.enrollment_status ?? 'active').toLowerCase()
    if (['removed', 'dropped', 'withdrawn', 'inactive', 'transferred'].includes(status)) return false
    if (excluded.has(id)) return false
    if (onlyWhitelist && !whitelist.has(id)) return false
    return true
  })
  const assembled = visibleStudents.map((student) => {
    const id = Number(student.id ?? student.student_id)
    const missingQuestions = []
    let completedCount = 0
    let anomaly = false
    let anomalyReason = ''
    let lastAt = ''
    for (const q of questions) {
      const sub = latestByKey.get(`${id}:${q.id}`)
      if (!sub) { missingQuestions.push(q.title || `题目 ${q.id}`); continue }
      completedCount += 1
      const at = submissionTime(sub)
      if (at && (!lastAt || new Date(at).getTime() > new Date(lastAt).getTime())) lastAt = at
      const gradeState = String(sub.grading_status || sub.status || '').toLowerCase()
      if (['failed', 'error', 'system_error'].includes(gradeState)) {
        anomaly = true
        anomalyReason = sub.error_message || sub.grading_message || '判题异常'
      }
    }
    const totalQuestions = questions.length
    let rowGroup
    if (completedCount <= 0) rowGroup = 'not_started'
    else if (totalQuestions > 0 && completedCount >= totalQuestions) rowGroup = 'completed'
    else rowGroup = 'partial'
    return {
      student_id: id,
      student_name: student.real_name || student.name || student.nickname || `学生 #${id}`,
      student_no: student.student_no || student.username || '',
      group: rowGroup,
      abnormal: anomaly,
      abnormal_questions: anomaly ? [{ title: anomalyReason || '判题异常' }] : [],
      completed_count: completedCount,
      total_questions: totalQuestions,
      missing_questions: missingQuestions,
      last_submission_at: lastAt || null,
      anomaly_reason: anomalyReason,
    }
  })
  const normalized = normalizeRosterResponse({ items: assembled, total: assembled.length, page: 1, page_size: assembled.length || 10 }, {})
  localMode.value = true
  localRows.value = normalized.items.map((row, i) => ({ ...row, key: `local-${i}` }))
  summary.value = normalized.summary
  asOf.value = new Date().toISOString()
  page.value = 1
  applyLocalSlice()
}

function close() {
  emit('update:modelValue', false)
  emit('close')
}

function setGroup(next) {
  const key = normalizeGroup(next) || 'all'
  if (key === group.value) return
  group.value = key
  page.value = 1
  load()
}

function onSearchInput() {
  if (searchTimer) clearTimeout(searchTimer)
  searchTimer = setTimeout(() => { page.value = 1; load() }, 250)
}
function applySearchNow() {
  if (searchTimer) clearTimeout(searchTimer)
  page.value = 1
  load()
}
function setPageSize(value) {
  const n = Number(value)
  pageSize.value = [10, 20, 50].includes(n) ? n : 10
  page.value = 1
  load()
}
function goPage(next) {
  const max = Math.max(1, Math.ceil(total.value / pageSize.value))
  const target = Math.max(1, Math.min(max, next))
  if (target === page.value) return
  page.value = target
  load()
}

const pageCount = computed(() => Math.max(1, Math.ceil(total.value / pageSize.value)))
const pageNumbers = computed(() => {
  const count = pageCount.value
  const current = page.value
  if (count <= 7) return Array.from({ length: count }, (_, i) => i + 1)
  const set = new Set([1, count, current, current - 1, current + 1])
  const list = [...set].filter((n) => n >= 1 && n <= count).sort((a, b) => a - b)
  const result = []
  let previous = 0
  for (const n of list) {
    if (previous && n - previous > 1) result.push('…')
    result.push(n)
    previous = n
  }
  return result
})

function formatLast(at) {
  if (!at) return '尚未提交'
  return formatTeachingDateTime(at) || '—'
}

function csvFallbackAndDownload(sourceRows) {
  const csv = buildRosterCsv(sourceRows)
  const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' })
  triggerBlobDownload(blob, rosterFilename(props.assignment, group.value))
}

async function exportRoster() {
  if (exporting.value || loading.value) return
  exporting.value = true
  exportError.value = ''
  exportNotice.value = ''
  try {
    if (localMode.value) {
      csvFallbackAndDownload(filterRosterRows(localRows.value, { group: group.value, q: search.value }))
      exportNotice.value = '已导出当前名单'
      app.showToast?.('已导出当前名单', 'success')
      return
    }
    // 后端本轮未提供名单导出端点（be-assignment 确认）：按当前分组/搜索逐页拉取完整名单后
    // 在前端生成 CSV 并触发真实下载，导出的是「当前名单」而不是仅当前页 10 人。
    const params = {}
    if (group.value !== 'all') params.group = group.value
    if (search.value.trim()) params.q = search.value.trim()
    const all = []
    let p = 1
    let maxPages = 1
    do {
      const res = await assignmentWorkflowApi.roster(props.assignment.id, { ...params, page: p, page_size: 100 })
      const normalized = normalizeRosterResponse(res?.data, { page: p, page_size: 100 })
      all.push(...normalized.items)
      const pages = Math.max(1, Math.ceil((normalized.total || normalized.items.length) / 100))
      maxPages = Math.min(100, pages)
      p += 1
    } while (p <= maxPages)
    csvFallbackAndDownload(all)
    exportNotice.value = '已导出当前名单'
    app.showToast?.('已导出当前名单', 'success')
  } catch (e) {
    exportError.value = normalizeError(e)
    app.showToast?.(exportError.value, 'error')
  } finally {
    exporting.value = false
  }
}

watch(
  () => [props.modelValue, props.assignment?.id],
  ([open]) => {
    if (open) {
      resetState()
      load()
    } else {
      loadTicket += 1
      if (searchTimer) clearTimeout(searchTimer)
    }
  },
  { immediate: true },
)
watch(() => props.initialGroup, (value) => {
  if (props.modelValue && value && value !== group.value) setGroup(value)
})

onBeforeUnmount(() => {
  loadTicket += 1
  if (searchTimer) clearTimeout(searchTimer)
})

defineExpose({ load, exportRoster, setGroup, applySearchNow })
</script>

<template>
  <TeacherDrawer
    :model-value="modelValue"
    :title="assignment?.title || '提交名单'"
    :width="540"
    :busy="exporting"
    @update:model-value="emit('update:modelValue', $event)"
    @close="emit('close')"
  >
    <template #meta>
      <p class="ta-drawer-meta roster-meta">
        <span>{{ scopeLabel }}</span>
        <span class="roster-sep">/</span>
        <span>{{ dueText }}</span>
      </p>
    </template>
    <template #tabs>
      <div class="roster-tabs" role="tablist" aria-label="提交情况分组">
        <button
          v-for="tab in tabs"
          :key="tab.key"
          type="button"
          role="tab"
          class="roster-tab"
          :class="{ 'is-active': group === tab.key }"
          :aria-selected="group === tab.key"
          :data-group="tab.key"
          @click="setGroup(tab.key)"
        >{{ tab.label }} <span class="roster-tab-count">{{ tab.count }}</span></button>
      </div>
    </template>

    <div class="roster-body">
      <div class="roster-tools">
        <TeacherSelect
          :model-value="group"
          :options="groupOptions"
          aria-label="学生状态筛选"
          class="roster-group-select"
          @update:model-value="setGroup"
        />
        <label class="roster-search">
          <AppIcon name="search" :size="16" />
          <input
            v-model="search"
            class="ta-input"
            type="search"
            placeholder="搜索姓名或学号"
            aria-label="搜索学生姓名或学号"
            @input="onSearchInput"
            @keydown.enter.prevent="applySearchNow"
          />
        </label>
      </div>

      <p class="roster-denominator">
        整班分母 <strong>{{ summary.eligible }}</strong> 人
        <span v-if="asOf" class="roster-asof">· 统计截至 {{ formatTeachingDateTime(asOf) }}</span>
      </p>

      <div v-if="loading && !loadedOnce" class="roster-skeleton" aria-label="正在加载名单">
        <span v-for="i in 6" :key="i"></span>
      </div>
      <div v-else-if="error" class="roster-error ta-alert is-danger" role="alert">
        <p>{{ error }}</p>
        <button type="button" class="ta-btn ta-btn-sm" @click="load">重试</button>
      </div>
      <div v-else-if="!rows.length" class="roster-empty">
        <strong>{{ summary.eligible === 0 ? '本班暂无应交学生' : '当前条件下没有学生' }}</strong>
        <p v-if="summary.eligible === 0">发布范围未包含在册学生，或教学班尚未分配学生。</p>
        <p v-else>可切换上方分组或清空搜索关键词。</p>
      </div>
      <div v-else class="ta-table-wrap roster-table-wrap" :class="{ 'is-loading': loading }">
        <table class="ta-table roster-table">
          <thead>
            <tr><th>学生</th><th>完成题数</th><th>状态</th><th>缺哪题 / 最后提交</th></tr>
          </thead>
          <tbody>
            <tr v-for="row in rows" :key="row.key" :data-student-id="row.studentId ?? undefined" :data-group="row.group">
              <td>
                <strong class="roster-name">{{ row.name }}</strong>
                <small class="roster-no">{{ row.studentNo || '未登记学号' }}</small>
              </td>
              <td class="is-numeric roster-count">
                <template v-if="row.totalQuestions != null">{{ row.completedCount ?? 0 }}/{{ row.totalQuestions }}</template>
                <template v-else>{{ row.completedCount ?? '—' }}</template>
              </td>
              <td>
                <span class="ta-badge roster-badge" :class="{
                  'is-danger': row.abnormal || row.group === 'anomaly',
                  'is-warn': row.group === 'partial' || row.group === 'not_started',
                  'is-green': row.group === 'completed',
                }">{{ rosterGroupLabel(row.group) }}</span>
                <span v-if="row.abnormal" class="ta-badge is-danger roster-abnormal-flag">判题异常</span>
              </td>
              <td class="roster-detail">
                <small v-if="row.missing.length" class="roster-missing">缺：{{ row.missing.join('、') }}</small>
                <small v-else-if="row.group === 'completed'" class="roster-complete">全部应交题目已提交</small>
                <small v-if="row.anomalyReason" class="roster-anomaly">{{ row.anomalyReason }}</small>
                <small class="roster-last">最后提交：{{ formatLast(row.lastSubmissionAt) }}</small>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <div v-if="loadedOnce && !error" class="roster-pagination">
        <span class="roster-total">共 {{ total }} 人</span>
        <label class="roster-size">
          每页
          <select class="ta-select roster-size-select" aria-label="每页显示人数" :value="pageSize" @change="setPageSize($event.target.value)">
            <option :value="10">10 条</option>
            <option :value="20">20 条</option>
            <option :value="50">50 条</option>
          </select>
        </label>
        <nav class="roster-pager" aria-label="名单分页">
          <button type="button" class="roster-page-btn" :disabled="page <= 1 || loading" aria-label="上一页" @click="goPage(page - 1)">‹</button>
          <template v-for="(item, index) in pageNumbers" :key="`${item}-${index}`">
            <span v-if="item === '…'" class="roster-ellipsis">…</span>
            <button
              v-else
              type="button"
              class="roster-page-btn"
              :class="{ 'is-current': item === page }"
              :aria-current="item === page ? 'page' : undefined"
              :disabled="loading"
              @click="goPage(item)"
            >{{ item }}</button>
          </template>
          <button type="button" class="roster-page-btn" :disabled="page >= pageCount || loading" aria-label="下一页" @click="goPage(page + 1)">›</button>
        </nav>
      </div>
      <p v-if="exportError" class="ta-error roster-export-error" role="alert">{{ exportError }}</p>
      <p v-if="exportNotice" class="ta-help" role="status">{{ exportNotice }}</p>
    </div>

    <template #footer>
      <button type="button" class="ta-btn" :disabled="exporting" data-autofocus @click="close">关闭</button>
      <button type="button" class="ta-btn ta-btn-primary" :disabled="exporting || loading || Boolean(error)" @click="exportRoster">
        <AppIcon name="download" :size="16" />
        {{ exporting ? '导出中…' : '导出当前名单' }}
      </button>
    </template>
  </TeacherDrawer>
</template>

<style scoped>
.roster-meta { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.roster-sep { color: #a2aaa6; }
.roster-tabs { display: flex; gap: 22px; margin-top: 16px; border-bottom: 1px solid #e1e4df; overflow-x: auto; }
.roster-tab {
  position: relative; display: inline-flex; align-items: center; gap: 6px; min-height: 42px; padding: 0;
  border: 0; background: transparent; color: #34413e; white-space: nowrap; font-size: 14px;
}
.roster-tab:hover { color: var(--ta-green, #136548); }
.roster-tab.is-active { color: var(--ta-green, #136548); font-weight: 600; }
.roster-tab.is-active::after { content: ''; position: absolute; left: 0; right: 0; bottom: -1px; height: 3px; background: var(--ta-green, #136548); }
.roster-tab-count { font-family: var(--ta-mono, Consolas, monospace); font-size: 13px; font-weight: 500; }
.roster-body { padding-top: 16px; }
.roster-tools { display: grid; grid-template-columns: 150px minmax(0, 1fr); gap: 10px; align-items: center; }
.roster-search { position: relative; display: flex; align-items: center; }
.roster-search :deep(svg) { position: absolute; left: 11px; color: #6b7772; pointer-events: none; }
.roster-search input { padding-left: 34px; }
.roster-denominator { margin: 12px 0 8px; color: #5c6864; font-size: 13px; }
.roster-denominator strong { color: var(--ta-ink, #222a29); font-size: 15px; }
.roster-asof { margin-left: 6px; color: #8a938f; font-size: 12px; }
.roster-table-wrap { margin-top: 6px; border-top: 1px solid #e1e4df; }
.roster-table-wrap.is-loading { opacity: .6; }
.roster-table { min-width: 468px; }
.roster-table th, .roster-table td { padding-left: 8px; padding-right: 8px; }
.roster-table td { height: auto; min-height: 56px; padding-top: 11px; padding-bottom: 11px; vertical-align: top; }
.roster-name { display: block; font-weight: 600; font-size: 14px; color: var(--ta-ink, #222a29); }
.roster-no { display: block; margin-top: 2px; color: #6b7772; font-size: 12px; font-family: var(--ta-mono, Consolas, monospace); }
.roster-count { white-space: nowrap; font-size: 13px; }
.roster-badge { min-height: 22px; padding: 1px 7px; }
.roster-detail small { display: block; font-size: 12px; line-height: 1.5; color: #6b7772; overflow-wrap: anywhere; }
.roster-detail .roster-complete { color: var(--ta-green, #136548); }
.roster-detail .roster-anomaly { color: var(--ta-danger, #a23e33); }
.roster-detail .roster-missing { color: #8a5417; }
.roster-last { margin-top: 2px; color: #8a938f !important; }
.roster-empty { display: grid; gap: 6px; justify-items: center; padding: 34px 16px; color: #66706c; text-align: center; }
.roster-empty strong { color: var(--ta-ink, #222a29); font-size: 15px; }
.roster-empty p { margin: 0; font-size: 13px; }
.roster-error { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.roster-error p { margin: 0; }
.roster-skeleton { display: grid; gap: 10px; padding: 14px 0; }
.roster-skeleton span { height: 44px; border-radius: 4px; background: #f0f2ed; }
.roster-pagination { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; margin-top: 14px; padding-top: 12px; border-top: 1px solid #eef0ec; font-size: 12px; color: #5c6864; }
.roster-total { margin-right: auto; }
.roster-size { display: inline-flex; align-items: center; gap: 5px; white-space: nowrap; }
.roster-size-select { width: auto; min-height: 32px; height: 32px; padding: 2px 6px; font-size: 12px; }
.roster-pager { display: inline-flex; align-items: center; gap: 2px; }
.roster-page-btn { min-width: 28px; height: 30px; padding: 0 6px; border: 0; border-radius: 4px; background: transparent; color: #34413e; font-size: 12px; }
.roster-page-btn:hover:not(:disabled) { background: #eef2ed; }
.roster-page-btn.is-current { color: var(--ta-green, #136548); font-weight: 700; }
.roster-page-btn:disabled { opacity: .4; }
.roster-ellipsis { padding: 0 2px; color: #8a938f; }
.roster-export-error { margin-top: 10px; }
@media (max-width: 520px) {
  .roster-tools { grid-template-columns: 1fr; }
}
</style>
