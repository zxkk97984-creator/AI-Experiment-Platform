<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import WsDialog from '../../components/workspace/WsDialog.vue'
import WsSelect from '../../components/workspace/WsSelect.vue'
import { examsAPI } from '../../api/exams.js'
import { useAuthStore } from '../../stores/auth.js'
import { useStudentContext } from '../../stores/studentContext.js'
import { parseApiDateTime } from '../../utils/format.js'
import { fetchAllPages } from '../../utils/pagination.js'
import {
  EXAM_KIND_LABELS,
  formatBeijingDisplay,
  formatBeijingFull,
} from '../../components/student/exam/examFormat.js'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const context = useStudentContext()

const exams = ref([])
const loading = ref(false)
const failed = ref(false)
const waitingExam = ref(null)
const statusTab = ref('all')
const sortBy = ref('start_asc')
const searchInput = ref('')
const appliedQuery = ref('')
const selectedCourseKey = ref('all')

let refreshTimer = null
let searchTimer = null
let composing = false
let disposed = false
let loadSeq = 0

const STATUS_TABS = [
  { key: 'all', label: '全部考试' },
  { key: 'ready', label: '可入场' },
  { key: 'in_progress', label: '作答中' },
  { key: 'scheduled', label: '未开始' },
  { key: 'ended', label: '已结束' },
]

const SORT_OPTIONS = [
  { value: 'start_asc', label: '按开考时间' },
  { value: 'end_asc', label: '按截止时间' },
  { value: 'title_asc', label: '按考试名称' },
]

const ENDED_STATUSES = new Set(['submitted', 'grading', 'review_required', 'graded', 'missed'])

const statusMeta = {
  scheduled: { label: '未开始', tone: 'scheduled', action: '查看时间安排' },
  ready: { label: '可入场', tone: 'ready', action: '进入考试' },
  in_progress: { label: '作答中', tone: 'progress', action: '继续答题' },
  submitted: { label: '已结束', tone: 'done', action: '查看提交状态', hint: '等待评分' },
  grading: { label: '已结束', tone: 'done', action: '查看提交状态', hint: '评分中' },
  review_required: { label: '已结束', tone: 'warn', action: '查看提交状态', hint: '待教师复核' },
  graded: { label: '已结束', tone: 'done', action: '查看结果', hint: '评分完成' },
  missed: { label: '缺考', tone: 'missed', action: '已错过最晚进入时间' },
}

const examKindLabel = (exam) => EXAM_KIND_LABELS[exam.exam_kind] || '测验'
const timingLabel = (exam) => (exam.timing_mode === 'per_student' ? '进入后完整时长' : '统一收卷')
const metaFor = (exam) => {
  const base = statusMeta[exam.student_status] || statusMeta.scheduled
  if (exam.student_status === 'graded' && exam.review_released_at) {
    return { ...base, hint: '讲评已开放' }
  }
  return base
}

const offeringLookup = computed(() => {
  const byOffering = new Map()
  const byCourse = new Map()
  for (const entry of context.offerings.value || []) {
    if (entry.offeringId != null) byOffering.set(Number(entry.offeringId), entry)
    if (!byCourse.has(Number(entry.courseId))) byCourse.set(Number(entry.courseId), entry)
  }
  return { byOffering, byCourse }
})

function courseInfoFor(exam) {
  const oid = exam.offering_id != null ? Number(exam.offering_id) : null
  const cid = exam.course_id != null ? Number(exam.course_id) : null
  const entry = (oid != null ? offeringLookup.value.byOffering.get(oid) : null)
    || (cid != null ? offeringLookup.value.byCourse.get(cid) : null)
    || null
  const title = exam.course_title || entry?.title || ''
  const className = exam.class_name || entry?.className || ''
  const code = exam.offering_code || entry?.code || ''
  return { title, className, code }
}

function examSubtitle(exam) {
  const { title, className } = courseInfoFor(exam)
  const parts = []
  if (title) parts.push(title)
  if (className) parts.push(className)
  parts.push(examKindLabel(exam))
  parts.push(timingLabel(exam))
  if (exam.shuffle_questions) parts.push('题目乱序')
  if (exam.shuffle_options) parts.push('选项乱序')
  return parts.join(' · ')
}

function remainingMinutesLabel(exam) {
  if (exam.student_status !== 'in_progress' || !exam.attempt_expires_at || !exam.server_now) return ''
  const diff = parseApiDateTime(exam.attempt_expires_at) - parseApiDateTime(exam.server_now)
  if (!Number.isFinite(diff)) return ''
  if (diff <= 0) return '即将到时'
  const minutes = Math.ceil(diff / 60_000)
  return `剩余约 ${minutes} 分钟`
}

const courseOptions = computed(() => {
  const options = [{ value: 'all', label: '全部课程' }]
  const seen = new Set()
  const titleCounts = new Map()
  for (const entry of context.offerings.value || []) {
    titleCounts.set(entry.title, (titleCounts.get(entry.title) || 0) + 1)
  }
  for (const entry of context.offerings.value || []) {
    const key = entry.offeringId != null ? `o:${entry.courseId}:${entry.offeringId}` : `c:${entry.courseId}`
    if (seen.has(key)) continue
    seen.add(key)
    const metaParts = []
    if (entry.className) metaParts.push(entry.className)
    if (entry.teacherName) metaParts.push(entry.teacherName)
    if (entry.code && (titleCounts.get(entry.title) || 0) > 1) metaParts.push(entry.code)
    options.push({
      value: key,
      label: entry.title,
      description: metaParts.join(' · '),
    })
  }
  for (const exam of exams.value) {
    if (exam.course_id == null) continue
    const key = exam.offering_id != null ? `o:${exam.course_id}:${exam.offering_id}` : `c:${exam.course_id}`
    if (seen.has(key)) continue
    seen.add(key)
    options.push({
      value: key,
      label: exam.course_title || `课程 #${exam.course_id}`,
      description: exam.class_name || '',
    })
  }
  return options
})

function matchesCourse(exam, key) {
  if (!key || key === 'all') return true
  if (key.startsWith('o:')) {
    const [, cid, oid] = key.split(':')
    return Number(exam.course_id) === Number(cid) && Number(exam.offering_id) === Number(oid)
  }
  if (key.startsWith('c:')) {
    const [, cid] = key.split(':')
    return Number(exam.course_id) === Number(cid)
  }
  return true
}

function matchesTab(exam, tab) {
  if (tab === 'all') return true
  if (tab === 'ended') return ENDED_STATUSES.has(exam.student_status)
  return exam.student_status === tab
}

function tabCount(tabKey) {
  if (tabKey === 'all') return exams.value.length
  return exams.value.filter(exam => matchesTab(exam, tabKey)).length
}

const filteredExams = computed(() => {
  const q = appliedQuery.value.trim().toLocaleLowerCase()
  const list = exams.value.filter((exam) => {
    if (!matchesTab(exam, statusTab.value)) return false
    if (!matchesCourse(exam, selectedCourseKey.value)) return false
    if (q) {
      const info = courseInfoFor(exam)
      const haystack = `${exam.title || ''} ${info.title} ${info.className} ${examKindLabel(exam)}`.toLocaleLowerCase()
      if (!haystack.includes(q)) return false
    }
    return true
  })
  return [...list].sort((a, b) => {
    if (sortBy.value === 'title_asc') {
      return String(a.title || '').localeCompare(String(b.title || ''), 'zh-CN')
    }
    if (sortBy.value === 'end_asc') {
      const ta = a.end_at ? parseApiDateTime(a.end_at).getTime() : Infinity
      const tb = b.end_at ? parseApiDateTime(b.end_at).getTime() : Infinity
      if (ta !== tb) return ta - tb
    }
    const ta = a.start_at ? parseApiDateTime(a.start_at).getTime() : Infinity
    const tb = b.start_at ? parseApiDateTime(b.start_at).getTime() : Infinity
    if (ta !== tb) return ta - tb
    return Number(a.id) - Number(b.id)
  })
})

const hasActiveFilters = computed(() => (
  statusTab.value !== 'all'
  || selectedCourseKey.value !== 'all'
  || Boolean(appliedQuery.value.trim())
))

const hiddenInProgressExams = computed(() => {
  const visibleIds = new Set(filteredExams.value.map(item => item.id))
  return exams.value.filter(item => item.student_status === 'in_progress' && !visibleIds.has(item.id))
})

const totalText = computed(() => `共 ${exams.value.length} 场考试`)
const scopeSubtitle = computed(() => {
  const parts = []
  parts.push(context.currentTerm.value?.name || '本学期')
  parts.push('统一使用北京时间')
  parts.push('按服务器时间开放')
  return parts
})

// 只用服务端给出的时间差安排下一次查询，不由浏览器时钟判定开考或缺考。
function scheduleRefresh() {
  let delay = Infinity
  for (const exam of exams.value) {
    const boundary = exam.student_status === 'scheduled' ? exam.start_at
      : exam.student_status === 'ready' ? exam.end_at
        : exam.student_status === 'in_progress' ? exam.attempt_expires_at : null
    if (!boundary || !exam.server_now) continue
    const remaining = parseApiDateTime(boundary) - parseApiDateTime(exam.server_now)
    if (remaining > 0) delay = Math.min(delay, remaining)
  }
  if (Number.isFinite(delay)) {
    refreshTimer = setTimeout(refreshIfVisible, Math.min(Math.max(delay, 250), 2_147_483_647))
  }
}

async function loadExams() {
  const termId = context.listTermId.value
  if (loading.value || termId === null) return
  clearTimeout(refreshTimer)
  loading.value = true
  const seq = ++loadSeq
  try {
    const items = await fetchAllPages((params) => examsAPI.list({ ...params, academic_term_id: termId }))
    if (disposed || seq !== loadSeq) return
    exams.value = items
    failed.value = false
    if (waitingExam.value) {
      waitingExam.value = items.find(item => item.id === waitingExam.value.id && item.student_status === 'scheduled') ?? null
    }
    scheduleRefresh()
  } catch {
    if (disposed || seq !== loadSeq) return
    failed.value = true
    waitingExam.value = null
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

function refreshIfVisible() {
  if (!document.hidden) loadExams()
}

function syncCourseFromRoute() {
  const cid = Number(route.query?.course_id)
  const oid = Number(route.query?.offering_id)
  if (Number.isSafeInteger(cid) && cid > 0) {
    selectedCourseKey.value = Number.isSafeInteger(oid) && oid > 0 ? `o:${cid}:${oid}` : `c:${cid}`
    return
  }
  selectedCourseKey.value = 'all'
}

function onCourseChange(key) {
  selectedCourseKey.value = key || 'all'
  const query = { ...(route.query || {}) }
  delete query.course_id
  delete query.offering_id
  if (selectedCourseKey.value.startsWith('o:')) {
    const [, cid, oid] = selectedCourseKey.value.split(':')
    query.course_id = cid
    query.offering_id = oid
    context.selectCourse(Number(cid), Number(oid), { fetchScope: false })
  } else if (selectedCourseKey.value.startsWith('c:')) {
    const [, cid] = selectedCourseKey.value.split(':')
    query.course_id = cid
    context.selectCourse(Number(cid), null, { fetchScope: false })
  } else {
    context.clearCourseSelection()
  }
  router.replace?.({ path: route.path || '/student/exams', query })
}

function onSearchInput() {
  if (composing) return
  window.clearTimeout(searchTimer)
  searchTimer = window.setTimeout(() => {
    appliedQuery.value = searchInput.value
  }, 250)
}

function onCompositionStart() {
  composing = true
}

function onCompositionEnd() {
  composing = false
  window.clearTimeout(searchTimer)
  appliedQuery.value = searchInput.value
}

function clearSearch() {
  window.clearTimeout(searchTimer)
  searchInput.value = ''
  appliedQuery.value = ''
}

function resetFilters() {
  statusTab.value = 'all'
  clearSearch()
  onCourseChange('all')
}

function openExam(exam) {
  if (exam.student_status === 'scheduled') {
    waitingExam.value = exam
    return
  }
  if (exam.student_status === 'missed') return
  router.push(`/student/exams/${exam.id}`)
}

watch(() => [route.query?.course_id, route.query?.offering_id], () => {
  syncCourseFromRoute()
})

watch(() => auth.user?.id ?? null, (nextId, prevId) => {
  if (prevId != null && nextId !== prevId) {
    loadSeq += 1
    clearTimeout(refreshTimer)
    exams.value = []
    waitingExam.value = null
    failed.value = false
    loading.value = false
    statusTab.value = 'all'
    selectedCourseKey.value = 'all'
    clearSearch()
    if (nextId != null) loadExams()
  }
})

onMounted(() => {
  syncCourseFromRoute()
  watch(context.listTermId, () => {
    loadSeq += 1
    clearTimeout(refreshTimer)
    exams.value = []
    waitingExam.value = null
    failed.value = false
    loading.value = false
    loadExams()
  }, { immediate: true })
  document.addEventListener('visibilitychange', refreshIfVisible)
  window.addEventListener('online', refreshIfVisible)
})

onBeforeUnmount(() => {
  disposed = true
  clearTimeout(refreshTimer)
  window.clearTimeout(searchTimer)
  document.removeEventListener('visibilitychange', refreshIfVisible)
  window.removeEventListener('online', refreshIfVisible)
})
</script>

<template>
  <AppLayout content-mode="list">
    <section class="ws-page exam-center">
      <header class="ws-page-head ex-head">
        <div>
          <h1 class="ws-page-title">考试中心</h1>
          <p class="ws-page-sub">
            <template v-for="(part, idx) in scopeSubtitle" :key="part">
              <span v-if="idx > 0" class="ex-sep" aria-hidden="true">/</span>
              <span>{{ part }}</span>
            </template>
            <template v-if="!failed && !loading">
              <span class="ex-sep" aria-hidden="true">/</span>
              <span class="ws-mono">{{ totalText }}</span>
            </template>
          </p>
        </div>
        <div class="ws-page-actions">
          <button type="button" class="ws-btn" :disabled="loading" @click="loadExams">
            <AppIcon name="refresh" :size="15" aria-hidden="true" />
            {{ loading ? '刷新中…' : failed ? '重试' : '刷新安排' }}
          </button>
        </div>
      </header>

      <div class="ws-tabs ex-tabs" role="tablist" aria-label="按状态筛选考试">
        <button
          v-for="tab in STATUS_TABS"
          :key="tab.key"
          type="button"
          role="tab"
          class="ws-tab"
          :class="{ 'is-active': statusTab === tab.key }"
          :aria-selected="statusTab === tab.key"
          @click="statusTab = tab.key"
        >
          <span>{{ tab.label }}</span>
          <span v-if="!loading && !failed && tabCount(tab.key) > 0 && tab.key !== 'all'" class="ws-mono ex-tab-count">
            {{ tabCount(tab.key) }}
          </span>
        </button>
      </div>

      <div class="ws-toolbar ex-toolbar">
        <div class="ex-filter-select">
          <WsSelect
            :model-value="selectedCourseKey"
            :options="courseOptions"
            aria-label="按课程筛选"
            :min-width="180"
            @change="onCourseChange"
          />
        </div>
        <div class="ex-filter-select is-sort">
          <WsSelect
            v-model="sortBy"
            :options="SORT_OPTIONS"
            aria-label="排序方式"
            :min-width="148"
          />
        </div>
        <div class="ws-toolbar-end ex-search-wrap">
          <AppIcon name="search" :size="15" class="ex-search-icon" aria-hidden="true" />
          <input
            v-model="searchInput"
            type="search"
            class="ws-input ex-search-input"
            placeholder="搜索考试"
            aria-label="搜索考试"
            @input="onSearchInput"
            @compositionstart="onCompositionStart"
            @compositionend="onCompositionEnd"
          />
          <button
            v-if="searchInput"
            type="button"
            class="ws-icon-btn ex-search-clear"
            aria-label="清空搜索"
            @click="clearSearch"
          >
            <AppIcon name="close" :size="14" aria-hidden="true" />
          </button>
        </div>
      </div>

      <div v-if="failed" class="ws-alert is-danger" role="alert">
        {{ exams.length ? '刷新失败，以下为上次加载的考试安排，请重试。' : '考试列表加载失败，请重试。' }}
      </div>

      <div v-if="hiddenInProgressExams.length" class="ws-alert is-warning ex-cross-alert" role="status">
        <span>
          当前筛选外仍有 <strong>{{ hiddenInProgressExams.length }}</strong> 场进行中的考试（{{ hiddenInProgressExams[0].title }}），请勿遗漏作答。
        </span>
        <div class="ex-cross-actions">
          <button type="button" class="ws-link" @click="openExam(hiddenInProgressExams[0])">
            进入该场考试
          </button>
          <button type="button" class="ws-link" @click="statusTab = 'in_progress'; onCourseChange('all'); clearSearch()">
            查看全部作答中
          </button>
        </div>
      </div>

      <div v-if="loading && !exams.length" class="ex-skeleton-list" role="status" aria-label="正在加载考试">
        <div v-for="i in 3" :key="i" class="ex-skeleton-row">
          <span class="ex-skel-bar is-wide"></span>
          <span class="ex-skel-bar is-mid"></span>
          <span class="ex-skel-bar is-short"></span>
        </div>
      </div>

      <section v-else-if="!failed && exams.length === 0" class="ws-empty">
        <strong>当前没有考试安排</strong>
        <p>教师发布考试后会显示在这里。</p>
      </section>

      <section v-else-if="exams.length && filteredExams.length === 0" class="ws-empty">
        <strong>没有符合条件的考试</strong>
        <p>可以切换状态页签或清空课程与关键词筛选。</p>
        <button v-if="hasActiveFilters" type="button" class="ws-btn" @click="resetFilters">清空筛选</button>
      </section>

      <section v-else-if="filteredExams.length" class="ex-list-region" aria-label="考试列表">
        <div class="ex-list-head" aria-hidden="true">
          <span>考试 / 课程</span>
          <span>开考时间</span>
          <span>收卷时间</span>
          <span>时长</span>
          <span>状态</span>
          <span class="is-right">操作</span>
        </div>
        <div class="ex-list-body">
          <article
            v-for="exam in filteredExams"
            :key="exam.id"
            class="exam-card ex-row"
            :class="[`is-${metaFor(exam).tone}`, { disabled: exam.student_status === 'missed' }]"
          >
            <div class="ex-cell is-title">
              <h2 class="ex-row-title">{{ exam.title }}</h2>
              <p class="ex-row-sub">{{ examSubtitle(exam) }}</p>
            </div>
            <div class="ex-cell ws-mono" :title="formatBeijingFull(exam.start_at)">
              <span class="ex-col-label">开考时间</span>
              <span>{{ formatBeijingDisplay(exam.start_at, { serverNow: exam.server_now }) }}</span>
            </div>
            <div class="ex-cell ws-mono" :title="exam.end_at ? formatBeijingFull(exam.end_at) : undefined">
              <span class="ex-col-label">{{ exam.timing_mode === 'per_student' ? '最晚可开考' : '收卷时间' }}</span>
              <span>{{ exam.end_at ? formatBeijingDisplay(exam.end_at, { serverNow: exam.server_now }) : '无统一截止' }}</span>
            </div>
            <div class="ex-cell ws-mono">
              <span class="ex-col-label">时长</span>
              <span>{{ exam.duration_minutes }} 分钟</span>
            </div>
            <div class="ex-cell is-status">
              <span class="ex-col-label">状态</span>
              <div class="ex-status-stack">
                <span class="status-label">{{ metaFor(exam).label }}</span>
                <span v-if="remainingMinutesLabel(exam)" class="ws-mono ex-status-hint is-progress-hint">
                  {{ remainingMinutesLabel(exam) }}
                </span>
                <span v-else-if="metaFor(exam).hint" class="ex-status-hint">
                  {{ metaFor(exam).hint }}
                </span>
              </div>
            </div>
            <div class="ex-cell is-action">
              <button
                type="button"
                class="ws-link card-action"
                :disabled="exam.student_status === 'missed'"
                @click="openExam(exam)"
              >
                {{ metaFor(exam).action }}
              </button>
            </div>
          </article>
        </div>
      </section>

      <footer class="ex-notice">
        <h3>入场须知</h3>
        <p>进入说明页不会开始计时。确认开始后，退出或刷新都不会暂停计时。</p>
      </footer>
    </section>

    <WsDialog
      :model-value="Boolean(waitingExam)"
      title="考试尚未开始"
      size="confirm"
      @update:model-value="val => { if (!val) waitingExam = null }"
    >
      <template v-if="waitingExam">
        <p class="ex-dialog-lead">{{ waitingExam.title }}</p>
        <dl class="ex-dialog-kv">
          <div>
            <dt>开放时间</dt>
            <dd class="ws-mono">{{ formatBeijingFull(waitingExam.start_at) }}</dd>
          </div>
          <div v-if="waitingExam.end_at">
            <dt>{{ waitingExam.timing_mode === 'per_student' ? '最晚可开考' : '统一收卷时间' }}</dt>
            <dd class="ws-mono">{{ formatBeijingFull(waitingExam.end_at) }}</dd>
          </div>
          <div>
            <dt>考试时长</dt>
            <dd>{{ waitingExam.duration_minutes }} 分钟</dd>
          </div>
        </dl>
        <p class="ws-alert is-info ex-dialog-note">
          本场考试将于 {{ formatBeijingFull(waitingExam.start_at) }} 开放。系统以服务器时间为准，请到时再进入。
        </p>
      </template>
      <template #footer>
        <button type="button" class="ws-btn btn-ghost" data-cancel @click="waitingExam = null">返回列表</button>
        <button type="button" class="ws-btn ws-btn-primary" @click="waitingExam = null">知道了</button>
      </template>
    </WsDialog>
  </AppLayout>
</template>

<style scoped>
.exam-center {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.ex-head {
  margin-bottom: 4px;
}

.ex-sep {
  color: var(--ws-border-strong, #cfd5cf);
}

.ex-tabs {
  margin-top: -2px;
}

.ex-tab-count {
  font-size: 12px;
  color: var(--ws-muted, #596862);
}

.ws-tab.is-active .ex-tab-count {
  color: var(--ws-primary, #136548);
}

.ex-toolbar {
  gap: 12px;
}

.ex-filter-select {
  width: 190px;
  flex-shrink: 0;
}

.ex-filter-select.is-sort {
  width: 160px;
}

.ex-search-wrap {
  position: relative;
  width: 248px;
  max-width: 100%;
}

.ex-search-icon {
  position: absolute;
  left: 12px;
  top: 50%;
  transform: translateY(-50%);
  color: var(--ws-muted, #596862);
  pointer-events: none;
}

.ex-search-input {
  padding-left: 34px;
  padding-right: 34px;
}

.ex-search-clear {
  position: absolute;
  right: 4px;
  top: 50%;
  transform: translateY(-50%);
  width: 28px;
  min-width: 28px;
  height: 28px;
  min-height: 28px;
}

.ex-cross-alert {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px 18px;
}

.ex-cross-actions {
  display: inline-flex;
  align-items: center;
  gap: 16px;
}

.ex-list-region {
  width: 100%;
  border-top: 1px solid var(--ws-border, #e1e4df);
}

.ex-list-head,
.ex-row {
  display: grid;
  grid-template-columns: minmax(220px, 2.3fr) minmax(136px, 1.15fr) minmax(136px, 1.15fr) 92px 104px minmax(112px, auto);
  align-items: center;
  gap: 12px;
  padding: 0 14px;
}

.ex-list-head {
  height: var(--ws-table-head-h, 42px);
  border-bottom: 1px solid var(--ws-border, #e1e4df);
  background: var(--ws-surface-subtle, #f6f6f2);
  color: var(--ws-muted, #596862);
  font-size: 13px;
  font-weight: 500;
}

.ex-list-head .is-right {
  text-align: right;
}

.ex-row {
  min-height: 68px;
  padding-block: 14px;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
  background: var(--ws-canvas, #ffffff);
  transition: background var(--ws-duration, 150ms) ease;
}

.ex-row:hover {
  background: #fafaf7;
}

.ex-row.disabled {
  background: #fafaf8;
}

.ex-cell {
  min-width: 0;
  font-size: 14px;
  color: var(--ws-ink, #222a29);
}

.ex-col-label {
  display: none;
  color: var(--ws-muted, #596862);
  font-family: var(--ws-font-body);
  font-size: 12px;
  flex-shrink: 0;
}

.ex-row-title {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  line-height: 1.4;
  color: var(--ws-ink, #222a29);
  word-break: break-word;
}

.ex-row-sub {
  margin: 3px 0 0;
  font-size: 13px;
  line-height: 1.45;
  color: var(--ws-muted, #596862);
  word-break: break-word;
}

.ex-status-stack {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.status-label {
  font-size: 13px;
  font-weight: 500;
  color: var(--ws-muted, #596862);
}

.is-ready .status-label {
  color: var(--ws-info, #3e6a9a);
}

.is-progress .status-label,
.is-warn .status-label {
  color: var(--ws-warning, #9a5a16);
}

.is-missed .status-label {
  color: var(--ws-danger, #a23e33);
}

.ex-status-hint {
  font-size: 12px;
  color: var(--ws-muted, #596862);
}

.ex-status-hint.is-progress-hint {
  color: var(--ws-warning, #9a5a16);
}

.ex-cell.is-action {
  text-align: right;
  white-space: nowrap;
}

.card-action {
  font-size: 14px;
  font-weight: 500;
  white-space: nowrap;
}

.card-action:disabled {
  color: var(--ws-faint, #687570);
  text-decoration: none;
  cursor: not-allowed;
}

.ex-skeleton-list {
  border-top: 1px solid var(--ws-border, #e1e4df);
}

.ex-skeleton-row {
  display: flex;
  align-items: center;
  gap: 20px;
  height: 68px;
  padding: 0 14px;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
}

.ex-skel-bar {
  display: block;
  height: 14px;
  border-radius: var(--ws-radius, 4px);
  background: #eceee9;
}

.ex-skel-bar.is-wide { width: 34%; }
.ex-skel-bar.is-mid { width: 18%; }
.ex-skel-bar.is-short { width: 12%; margin-left: auto; }

.ex-notice {
  padding-top: 10px;
}

.ex-notice h3 {
  margin: 0 0 6px;
  font-size: 14px;
  font-weight: 600;
  color: var(--ws-ink, #222a29);
}

.ex-notice p {
  margin: 0;
  font-size: 13px;
  line-height: 1.65;
  color: var(--ws-muted, #596862);
}

.ex-dialog-lead {
  margin: 0 0 14px;
  font-size: 14px;
  color: var(--ws-muted, #596862);
}

.ex-dialog-kv {
  margin: 0 0 16px;
  border-top: 1px solid var(--ws-border, #e1e4df);
}

.ex-dialog-kv > div {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  padding: 12px 0;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
  font-size: 14px;
}

.ex-dialog-kv dt {
  color: var(--ws-ink, #222a29);
}

.ex-dialog-kv dd {
  margin: 0;
  color: var(--ws-muted, #596862);
  text-align: right;
}

.ex-dialog-note {
  margin: 0;
}

@media (max-width: 960px) {
  .ex-list-head {
    display: none;
  }

  .ex-row {
    grid-template-columns: minmax(0, 1fr);
    gap: 8px;
    padding: 14px 4px;
  }

  .ex-cell:not(.is-title) {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: 12px;
    text-align: right;
    font-size: 13px;
  }

  .ex-col-label {
    display: inline;
  }

  .ex-status-stack {
    align-items: flex-end;
  }

  .ex-cell.is-action {
    justify-content: flex-end;
    padding-top: 4px;
  }

  .ex-cell.is-action .card-action {
    min-height: 36px;
  }
}

@media (max-width: 680px) {
  .ex-filter-select,
  .ex-filter-select.is-sort,
  .ex-search-wrap {
    width: 100%;
    margin-left: 0;
  }
}
</style>
