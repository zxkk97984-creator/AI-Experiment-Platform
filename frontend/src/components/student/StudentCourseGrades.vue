<script setup>
// StudentCourseGrades：学生个人课程成绩（S07）。
// 仅展示学生本人可见的官方已发布快照；保留往期与仅成绩模式、版本切换、导出与调分说明。
// 绝不从教师草稿或当前题目推断未公开成绩，也不提供单题异议入口。

import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppIcon from '../ui/AppIcon.vue'
import { gradebookAPI } from '../../api/gradebook.js'
import { downloadBlob, errorMessage } from '../../api/accountManagement.js'
import { formatDateTime } from '../../utils/format.js'
import { positiveRouteId } from '../../utils/taskEditorNavigation.js'

const props = defineProps({
  courseId: { type: [String, Number], required: true },
  offeringId: { type: [String, Number], default: '' },
})
const emit = defineEmits(['course-title'])

const route = useRoute()
const router = useRouter()

const offerings = ref([])
const selected = ref('')
const book = ref(null)
const versions = ref([])
const viewing = ref(null)
const loading = ref(false)
const error = ref('')
const versionError = ref('')
const versionLoading = ref(false)
const collapsedCategories = reactive({})

let generation = 0
let versionGeneration = 0

const snapshot = computed(() => viewing.value || book.value?.snapshot || null)
const categories = computed(() => snapshot.value?.payload?.config || [])
const row = computed(() => snapshot.value?.payload?.rows?.[0] || null)
const currentOffering = computed(() => offerings.value.find(item => String(item.id) === selected.value) || null)

const categoryResultMap = computed(() => {
  const map = new Map()
  for (const item of row.value?.categories || []) {
    if (item?.key != null) map.set(item.key, item)
  }
  return map
})

const showCalculatedSeparately = computed(() => (
  row.value?.calculated_score != null
  && String(row.value.calculated_score) !== String(row.value?.final_score ?? '')
))

function offeringLabel(item) {
  const className = item?.class_name || '课程教学班'
  const termName = item?.term_name || ''
  const main = termName && !className.includes(termName) ? `${className} · ${termName}` : className
  const code = String(item?.code || '').trim()
  return code && !main.includes(code) ? `${main} · ${code}` : main
}

function formatWeight(value) {
  if (value == null || value === '') return '等权'
  const text = String(value).trim()
  if (/^\d+\.\d+$/.test(text)) {
    return `${text.replace(/\.?0+$/, '')}%`
  }
  return `${text}%`
}

const states = {
  not_assigned: '未安排',
  scored: '已评分',
  pending: '待评分',
  missing: '确认缺交',
  missing_pending: '缺交待确认',
  exempt: '免修',
}

function displayState(cell) {
  if (!cell) return '—'
  // 自动来源确认缺交后，计算值仍按 0 分计入，但展示状态必须保留“确认缺交”。
  if (cell.entry_state === 'missing') {
    return Number(cell.score) > 0 ? '部分缺交' : states.missing
  }
  if (cell.entry_state === 'exempt') return states.exempt
  return states[cell.state] || '—'
}

function isCategoryExpanded(key) {
  return !collapsedCategories[key]
}

function toggleCategory(key) {
  collapsedCategories[key] = !collapsedCategories[key]
}

async function loadBook() {
  const request = ++generation
  ++versionGeneration
  book.value = null
  versions.value = []
  viewing.value = null
  error.value = ''
  versionError.value = ''
  versionLoading.value = false
  loading.value = Boolean(selected.value)
  if (!selected.value) return
  try {
    const [result, history] = await Promise.all([
      gradebookAPI.read(selected.value),
      gradebookAPI.snapshots(selected.value),
    ])
    if (request !== generation) return
    book.value = result.data
    versions.value = history.data?.items || []
  } catch (err) {
    if (request === generation) {
      error.value = err.response?.status === 403 ? '无权查看该班级的课程成绩。' : errorMessage(err)
    }
  } finally {
    if (request === generation) loading.value = false
  }
}

async function load() {
  const request = ++generation
  ++versionGeneration
  loading.value = true
  error.value = ''
  versionError.value = ''
  versionLoading.value = false
  offerings.value = []
  selected.value = ''
  book.value = null
  versions.value = []
  viewing.value = null
  emit('course-title', '')
  const courseId = positiveRouteId(props.courseId)
  if (!courseId) {
    error.value = '课程参数无效。'
    loading.value = false
    return
  }
  try {
    const { data } = await gradebookAPI.offerings()
    if (request !== generation) return
    offerings.value = (data?.items || []).filter(item => String(item.course_id) === courseId)
    emit('course-title', offerings.value[0]?.course_title || '')
    if (props.offeringId !== '' && props.offeringId != null) {
      const requested = positiveRouteId(props.offeringId)
      if (!requested || !offerings.value.some(item => String(item.id) === requested)) {
        error.value = '指定班级不属于当前课程或无权查看。'
        loading.value = false
        return
      }
      selected.value = requested
    } else if (offerings.value.length === 1) {
      selected.value = String(offerings.value[0].id)
    }
    await loadBook()
  } catch (err) {
    if (request === generation) {
      error.value = errorMessage(err)
      loading.value = false
    }
  }
}

function selectOffering(event) {
  const id = event.target.value
  if (!id || !offerings.value.some(item => String(item.id) === id)) return
  // URL 作为事实源，保证浏览器前进/后退可恢复对应教学班。
  router.push({ path: route.path, query: { ...route.query, tab: 'grades', offering_id: id } })
}

async function viewVersion(id) {
  const request = ++versionGeneration
  const context = generation
  versionLoading.value = true
  versionError.value = ''
  try {
    const { data } = await gradebookAPI.snapshot(id)
    if (context === generation && request === versionGeneration) viewing.value = data
  } catch (err) {
    if (context === generation && request === versionGeneration) versionError.value = errorMessage(err)
  } finally {
    if (context === generation && request === versionGeneration) versionLoading.value = false
  }
}

async function exportGrades(format) {
  const current = snapshot.value
  const context = generation
  const version = versionGeneration
  if (!current || versionLoading.value) return
  try {
    const { data } = await gradebookAPI.export(current.id, format)
    if (context === generation && version === versionGeneration) {
      downloadBlob(data, `课程成绩-版本${current.revision}.${format}`)
    }
  } catch (err) {
    if (context === generation && version === versionGeneration) versionError.value = errorMessage(err)
  }
}

watch(() => [props.courseId, props.offeringId], load, { immediate: true })
onBeforeUnmount(() => { ++generation; ++versionGeneration })
</script>

<template>
  <section class="course-grades" aria-label="课程成绩">
    <div v-if="offerings.length > 1 || currentOffering" class="grades-scope-bar">
      <div class="grades-scope-copy">
        <p v-if="currentOffering && offerings.length === 1" class="ws-muted grades-scope-label">
          {{ offeringLabel(currentOffering) }}
        </p>
        <p class="ws-help">查看教师已发布的官方总评与分项成绩，草稿修改不影响已发布版本。</p>
      </div>
      <label v-if="offerings.length > 1" class="offering-picker">
        <span class="ws-label">班级 / 学期</span>
        <select
          :value="selected"
          class="ws-input offering-select"
          aria-label="选择成绩班级与学期"
          :disabled="loading"
          @change="selectOffering"
        >
          <option value="">请选择班级与学期</option>
          <option v-for="item in offerings" :key="item.id" :value="String(item.id)">
            {{ offeringLabel(item) }}
          </option>
        </select>
      </label>
    </div>

    <div v-if="loading" class="ws-empty" role="status" aria-busy="true">
      <p>正在加载课程成绩…</p>
    </div>

    <div v-else-if="error" class="grades-error-wrap" role="alert">
      <p class="ws-alert is-danger">{{ error }}</p>
      <div class="ws-empty">
        <strong>成绩信息暂不可用</strong>
        <button type="button" class="ws-btn retry-btn" @click="load">重试</button>
      </div>
    </div>

    <div v-else-if="!offerings.length" class="ws-empty" role="status">
      <strong>暂无可查看成绩的授课班级</strong>
      <p>当前课程下尚未关联可读取成绩的教学班。</p>
    </div>

    <div v-else-if="!selected" class="ws-empty" role="status">
      <strong>请选择本课程的班级与学期</strong>
      <p>你在本课程有多个教学班记录，请选择后查看对应官方成绩快照。</p>
    </div>

    <template v-else>
      <p v-if="currentOffering?.read_only" class="ws-alert is-warning">
        往期课程成绩，仅供查看。
      </p>

      <div v-if="!snapshot" class="ws-empty" role="status">
        <strong>教师尚未发布本班成绩</strong>
        <p>发布后将在这里显示你的分项与总成绩。</p>
      </div>

      <template v-else>
        <div class="grade-summary">
          <div class="grade-summary-main">
            <span class="grade-summary-label">已发布总评</span>
            <strong class="grade-summary-score ws-mono">
              {{ row?.final_score != null ? `${row.final_score} 分` : '待完成' }}
            </strong>
            <span v-if="showCalculatedSeparately" class="grade-summary-calc">
              计算总分 <span class="ws-mono">{{ row.calculated_score }}</span>
            </span>
            <span class="grade-summary-version">
              版本 {{ snapshot.revision }} · {{ snapshot.kind === 'archive' ? '归档快照' : '官方发布' }}
            </span>
          </div>
          <p class="grade-summary-time ws-mono">{{ formatDateTime(snapshot.created_at) }} 发布</p>
        </div>

        <p v-if="row?.adjustment?.reason" class="ws-alert is-info">
          调分说明：{{ row.adjustment.reason }}
        </p>

        <div class="grades-grid">
          <div class="grades-main">
            <section class="grades-block">
              <h2 class="ws-section-title">总评构成</h2>
              <div class="ws-table-wrap" tabindex="0" role="region" aria-label="总评构成">
                <table class="ws-table is-stackable">
                  <thead>
                    <tr>
                      <th scope="col">成绩栏目</th>
                      <th scope="col">百分制成绩</th>
                      <th scope="col">占比</th>
                      <th scope="col">计入总分</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="category in categories" :key="category.key">
                      <td data-label="成绩栏目" class="grade-cat-name">{{ category.title }}</td>
                      <td data-label="百分制成绩" class="is-numeric">
                        {{ categoryResultMap.get(category.key)?.score ?? '—' }}
                      </td>
                      <td data-label="占比" class="is-numeric">{{ formatWeight(category.weight) }}</td>
                      <td data-label="计入总分" class="is-numeric">
                        {{ categoryResultMap.get(category.key)?.weighted_points ?? '—' }}
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </section>

            <section v-for="category in categories" :key="`detail-${category.key}`" class="grades-detail">
              <button
                type="button"
                class="grades-detail-toggle"
                :aria-expanded="isCategoryExpanded(category.key)"
                @click="toggleCategory(category.key)"
              >
                <span class="grades-detail-title">
                  {{ category.title }}明细
                  <span class="ws-muted grades-detail-weight">总评占比 {{ formatWeight(category.weight) }}</span>
                </span>
                <span class="ws-link grades-detail-action">
                  {{ isCategoryExpanded(category.key) ? '收起分项' : '查看分项' }}
                  <AppIcon :name="isCategoryExpanded(category.key) ? 'chevron-up' : 'chevron-down'" :size="15" aria-hidden="true" />
                </span>
              </button>

              <div
                v-if="isCategoryExpanded(category.key)"
                class="ws-table-wrap grades-detail-table"
                tabindex="0"
                role="region"
                :aria-label="`${category.title}明细`"
              >
                <table class="ws-table is-stackable">
                  <thead>
                    <tr>
                      <th scope="col">分项</th>
                      <th scope="col">栏目内占比</th>
                      <th scope="col">成绩</th>
                      <th scope="col">状态</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="column in category.columns" :key="column.key">
                      <td data-label="分项">{{ column.title }}</td>
                      <td data-label="栏目内占比" class="is-numeric">{{ formatWeight(column.weight) }}</td>
                      <td data-label="成绩" class="is-numeric">{{ row?.cells?.[column.key]?.score ?? '—' }}</td>
                      <td data-label="状态">{{ displayState(row?.cells?.[column.key]) }}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </section>

            <p class="ws-help grades-footnote">
              仅显示本次发布时已计入的分项，后续作业可能尚未包含在内。
            </p>
          </div>

          <aside class="grades-aside" aria-label="成绩说明与版本">
            <section class="grades-aside-block">
              <h3 class="ws-section-title grades-aside-title">发布说明</h3>
              <p class="grades-aside-text">
                {{ snapshot.reason || '本学期成绩以教师发布的官方快照为准，未公开的草稿或后续修改不会影响当前显示结果。' }}
              </p>
            </section>

            <section class="grades-aside-block">
              <h3 class="grades-aside-sub">查看单次反馈</h3>
              <p class="grades-aside-text">
                在学习反馈中查看教师评语、提交记录与已开放的成绩。
              </p>
              <button type="button" class="ws-link" @click="router.push('/student/feedback')">
                学习反馈
                <AppIcon name="arrow-right" :size="14" aria-hidden="true" />
              </button>
            </section>

            <section class="grades-aside-block">
              <h3 class="grades-aside-sub">成绩版本与导出</h3>
              <div class="grade-actions">
                <button type="button" class="ws-btn ws-btn-sm" :disabled="versionLoading" @click="exportGrades('xlsx')">
                  <AppIcon name="download" :size="14" aria-hidden="true" />
                  下载 Excel
                </button>
                <button type="button" class="ws-btn ws-btn-sm" :disabled="versionLoading" @click="exportGrades('csv')">
                  <AppIcon name="download" :size="14" aria-hidden="true" />
                  下载 CSV
                </button>
              </div>
              <p v-if="versionLoading" class="ws-help" role="status">正在加载成绩版本…</p>
              <p v-if="versionError" class="ws-error" role="alert">{{ versionError }}</p>
              <ul v-if="versions.length" class="version-list">
                <li v-for="item in versions" :key="item.id">
                  <button
                    type="button"
                    class="version-btn"
                    :class="{ 'is-active': snapshot.id === item.id }"
                    @click="viewVersion(item.id)"
                  >
                    版本 {{ item.revision }} · {{ item.kind === 'archive' ? '归档' : '已发布' }} · {{ formatDateTime(item.created_at) }}
                  </button>
                </li>
              </ul>
            </section>
          </aside>
        </div>
      </template>
    </template>
  </section>
</template>

<style scoped>
.course-grades {
  display: flex;
  flex-direction: column;
  gap: 20px;
  min-width: 0;
}

.grades-scope-bar {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px 20px;
}

.grades-scope-copy {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.grades-scope-label {
  margin: 0;
  font-size: var(--ws-body-size, 14px);
}

.offering-picker {
  display: flex;
  align-items: center;
  gap: 10px;
  max-width: 100%;
}

.offering-select {
  width: auto;
  min-width: 220px;
  max-width: 100%;
}

.grades-error-wrap {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.grade-summary {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px 24px;
  padding: 16px 0;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
}

.grade-summary-main {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 8px 18px;
}

.grade-summary-label {
  color: var(--ws-muted, #596862);
  font-size: var(--ws-body-size, 14px);
}

.grade-summary-score {
  font-size: 28px;
  font-weight: 600;
  line-height: 1.15;
  color: var(--ws-primary, #136548);
}

.grade-summary-calc,
.grade-summary-version,
.grade-summary-time {
  margin: 0;
  font-size: var(--ws-secondary-size, 13px);
  color: var(--ws-muted, #596862);
}

.grades-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 300px;
  gap: 28px 36px;
  align-items: start;
}

.grades-main {
  display: flex;
  flex-direction: column;
  gap: 24px;
  min-width: 0;
}

.grades-block {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.grade-cat-name {
  font-weight: 500;
}

.grades-detail {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.grades-detail-toggle {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  width: 100%;
  min-height: 40px;
  padding: 6px 0;
  border: 0;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
  background: transparent;
  color: var(--ws-ink, #222a29);
  text-align: left;
  cursor: pointer;
}

.grades-detail-toggle:hover .grades-detail-title {
  color: var(--ws-primary, #136548);
}

.grades-detail-title {
  display: inline-flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 16px;
  font-weight: 600;
}

.grades-detail-weight {
  font-size: 13px;
  font-weight: 400;
}

.grades-detail-action {
  font-size: 13px;
  flex-shrink: 0;
}

.grades-footnote {
  margin-top: -8px;
}

.grades-aside {
  display: flex;
  flex-direction: column;
  gap: 24px;
  min-width: 0;
  padding-left: 28px;
  border-left: 1px solid var(--ws-border, #e1e4df);
}

.grades-aside-block {
  display: flex;
  flex-direction: column;
  gap: 10px;
  align-items: flex-start;
}

.grades-aside-title {
  font-size: 19px;
}

.grades-aside-sub {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  color: var(--ws-ink, #222a29);
}

.grades-aside-text {
  margin: 0;
  font-size: var(--ws-secondary-size, 13px);
  line-height: 1.65;
  color: var(--ws-muted, #596862);
}

.grade-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.version-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
  width: 100%;
  margin: 4px 0 0;
  padding: 0;
  list-style: none;
}

.version-btn {
  width: 100%;
  padding: 8px 10px;
  border: 0;
  border-left: 2px solid transparent;
  border-radius: var(--ws-radius, 4px);
  background: transparent;
  color: var(--ws-muted, #596862);
  font-size: 13px;
  text-align: left;
  cursor: pointer;
}

.version-btn:hover {
  background: var(--ws-surface-hover, #f4f5f1);
  color: var(--ws-ink, #222a29);
}

.version-btn.is-active {
  border-left-color: var(--ws-primary, #136548);
  background: var(--ws-selected, #e1ebe3);
  color: var(--ws-primary, #136548);
  font-weight: 500;
}

@media (max-width: 960px) {
  .grades-grid {
    grid-template-columns: minmax(0, 1fr);
    gap: 24px;
  }
  .grades-aside {
    padding-left: 0;
    padding-top: 20px;
    border-left: 0;
    border-top: 1px solid var(--ws-border, #e1e4df);
  }
}
</style>
