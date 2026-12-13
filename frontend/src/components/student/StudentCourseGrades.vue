<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { gradebookAPI } from '../../api/gradebook.js'
import { downloadBlob, errorMessage } from '../../api/accountManagement.js'
import { formatDateTime } from '../../utils/format.js'
import { positiveRouteId } from '../../utils/taskEditorNavigation.js'

const props = defineProps({ courseId: { type: [String, Number], required: true }, offeringId: { type: [String, Number], default: '' } })
const emit = defineEmits(['course-title'])
const route = useRoute(), router = useRouter()
const offerings = ref([]), selected = ref(''), book = ref(null), versions = ref([]), viewing = ref(null)
const loading = ref(false), error = ref(''), versionError = ref(''), versionLoading = ref(false)
let generation = 0, versionGeneration = 0
const snapshot = computed(() => viewing.value || book.value?.snapshot)
const categories = computed(() => snapshot.value?.payload?.config || [])
const row = computed(() => snapshot.value?.payload?.rows?.[0])
const currentOffering = computed(() => offerings.value.find(item => String(item.id) === selected.value))
function offeringLabel(item) {
  const className = item?.class_name || '课程教学班'
  const termName = item?.term_name || ''
  return termName && !className.includes(termName) ? `${className} · ${termName}` : className
}
const states = { not_assigned: '未安排', scored: '已评分', pending: '待评分', missing: '确认缺交', missing_pending: '缺交待确认', exempt: '免修' }
function displayState(cell) {
  if (!cell) return '—'
  // 自动来源确认缺交后，计算值仍按 0 分计入，但展示状态必须保留“确认缺交”。
  if (cell.entry_state === 'missing') {
    return Number(cell.score) > 0 ? '部分缺交' : states.missing
  }
  if (cell.entry_state === 'exempt') return states.exempt
  return states[cell.state] || '—'
}

async function loadBook() {
  const request = ++generation
  ++versionGeneration
  book.value = null; versions.value = []; viewing.value = null
  error.value = ''; versionError.value = ''; versionLoading.value = false
  loading.value = Boolean(selected.value)
  if (!selected.value) return
  try {
    const [result, history] = await Promise.all([gradebookAPI.read(selected.value), gradebookAPI.snapshots(selected.value)])
    if (request !== generation) return
    book.value = result.data; versions.value = history.data.items || []
  } catch (err) {
    if (request === generation) error.value = err.response?.status === 403 ? '无权查看该班级的课程成绩。' : errorMessage(err)
  } finally { if (request === generation) loading.value = false }
}

async function load() {
  const request = ++generation
  ++versionGeneration
  loading.value = true; error.value = ''; versionError.value = ''; versionLoading.value = false
  offerings.value = []; selected.value = ''; book.value = null; versions.value = []; viewing.value = null
  emit('course-title', '')
  const courseId = positiveRouteId(props.courseId)
  if (!courseId) { error.value = '课程参数无效。'; loading.value = false; return }
  try {
    const { data } = await gradebookAPI.offerings()
    if (request !== generation) return
    offerings.value = (data.items || []).filter(item => String(item.course_id) === courseId)
    emit('course-title', offerings.value[0]?.course_title || '')
    if (props.offeringId !== '' && props.offeringId != null) {
      const requested = positiveRouteId(props.offeringId)
      if (!requested || !offerings.value.some(item => String(item.id) === requested)) {
        error.value = '指定班级不属于当前课程或无权查看。'; loading.value = false; return
      }
      selected.value = requested
    } else if (offerings.value.length === 1) selected.value = String(offerings.value[0].id)
    await loadBook()
  } catch (err) {
    if (request === generation) { error.value = errorMessage(err); loading.value = false }
  }
}
function selectOffering(event) {
  const id = event.target.value
  if (!id || !offerings.value.some(item => String(item.id) === id)) return
  // The route is the source of truth, so browser back/forward restores the class too.
  router.push({ path: route.path, query: { ...route.query, tab: 'grades', offering_id: id } })
}
async function viewVersion(id) {
  const request = ++versionGeneration, context = generation
  versionLoading.value = true; versionError.value = ''
  try {
    const { data } = await gradebookAPI.snapshot(id)
    if (context === generation && request === versionGeneration) viewing.value = data
  } catch (err) { if (context === generation && request === versionGeneration) versionError.value = errorMessage(err) }
  finally { if (context === generation && request === versionGeneration) versionLoading.value = false }
}
async function exportGrades(format) {
  const current = snapshot.value, context = generation, version = versionGeneration
  if (!current || versionLoading.value) return
  try {
    const { data } = await gradebookAPI.export(current.id, format)
    if (context === generation && version === versionGeneration) downloadBlob(data, `课程成绩-版本${current.revision}.${format}`)
  } catch (err) { if (context === generation && version === versionGeneration) versionError.value = errorMessage(err) }
}
watch(() => [props.courseId, props.offeringId], load, { immediate: true })
onBeforeUnmount(() => { ++generation; ++versionGeneration })
</script>

<template>
  <section class="course-grades" aria-label="课程成绩">
    <header><h2>课程成绩</h2><p class="account-muted">查看教师已发布的课程总评与分项成绩。</p></header>
    <label v-if="offerings.length > 1" class="offering-picker">班级 / 学期
      <select :value="selected" aria-label="选择成绩班级与学期" :disabled="loading" @change="selectOffering">
        <option value="">请选择班级与学期</option>
        <option v-for="item in offerings" :key="item.id" :value="String(item.id)">{{ offeringLabel(item) }}</option>
      </select>
    </label>
    <p v-else-if="currentOffering" class="account-muted">{{ offeringLabel(currentOffering) }}</p>
    <p v-if="loading" role="status">正在加载课程成绩…</p>
    <div v-else-if="error" role="alert"><p>{{ error }}</p><button type="button" class="btn-outline" @click="load">重试</button></div>
    <p v-else-if="!offerings.length" role="status">暂无可查看成绩的授课班级。</p>
    <p v-else-if="!selected" role="status">请选择本课程的班级与学期。</p>
    <template v-else>
      <p v-if="currentOffering?.read_only" class="account-notice">往期课程成绩，仅供查看。</p>
      <p v-if="!snapshot" role="status">教师尚未发布本班成绩。发布后将在这里显示你的分项与总成绩。</p>
      <template v-else>
        <div class="grade-summary account-panel"><div><span>课程总评</span><strong>{{ row?.final_score ?? '待完成' }}</strong></div><div><span>计算总分</span><strong>{{ row?.calculated_score ?? '待完成' }}</strong></div><p>版本 {{ snapshot.revision }} · {{ formatDateTime(snapshot.created_at) }}</p></div>
        <section v-for="category in categories" :key="category.key" class="account-panel">
          <h3>{{ category.title }} <span class="account-muted">总评占比 {{ category.weight }}%</span></h3>
          <div class="grade-table-wrap"><table class="account-data"><thead><tr><th>分项</th><th>栏目内占比</th><th>成绩</th><th>状态</th></tr></thead><tbody>
            <tr v-for="column in category.columns" :key="column.key"><td>{{ column.title }}</td><td>{{ column.weight == null ? '等权' : `${column.weight}%` }}</td><td>{{ row?.cells?.[column.key]?.score ?? '—' }}</td><td>{{ displayState(row?.cells?.[column.key]) }}</td></tr>
          </tbody></table></div>
        </section>
        <p v-if="row?.adjustment?.reason" class="account-notice">调分说明：{{ row.adjustment.reason }}</p>
        <section class="account-panel"><h3>成绩版本与导出</h3><div class="grade-actions"><button type="button" class="btn-outline" :disabled="versionLoading" @click="exportGrades('xlsx')">下载 Excel</button><button type="button" class="btn-outline" :disabled="versionLoading" @click="exportGrades('csv')">下载 CSV</button></div>
          <p v-if="versionLoading" role="status">正在加载成绩版本…</p>
          <p v-if="versionError" role="alert">{{ versionError }}</p>
          <ul><li v-for="item in versions" :key="item.id"><button type="button" class="btn-ghost" @click="viewVersion(item.id)">版本 {{ item.revision }} · {{ item.kind === 'archive' ? '归档' : '已发布' }} · {{ formatDateTime(item.created_at) }}</button></li></ul>
        </section>
      </template>
    </template>
  </section>
</template>

<style scoped>
.course-grades { display: grid; gap: var(--space-4); min-width: 0; }
.course-grades h2, .course-grades h3 { margin: 0 0 var(--space-2); }
.offering-picker { display: grid; gap: var(--space-2); max-width: 100%; width: fit-content; }
.grade-summary { display: flex; flex-wrap: wrap; gap: var(--space-6); align-items: center; }
.grade-summary strong { display: block; font-size: var(--text-3xl); }
.grade-summary p { margin: 0; color: var(--muted); }
.grade-table-wrap { overflow-x: auto; }
.grade-actions { display: flex; flex-wrap: wrap; gap: var(--space-2); }
.course-grades ul { list-style: none; padding: 0; }
.course-grades select { max-width: 100%; }
</style>
