<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import TeacherDialog from '../../components/teacher/ui/TeacherDialog.vue'
import TeacherDateTimeField from '../../components/teacher/ui/TeacherDateTimeField.vue'
import TeacherActionMenu from '../../components/teacher/ui/TeacherActionMenu.vue'
import ExamPagination from '../../components/teacher/exam/ExamPagination.vue'
import { experimentsAPI } from '../../api/experiments.js'
import { studioAPI } from '../../api/studio.js'
import { labsAPI } from '../../api/labs.js'
import { useAppStore } from '../../stores/app.js'
import { useAuthStore } from '../../stores/auth.js'
import { useExamSearch } from '../../components/teacher/exam/useExamSearch.js'
import { createLatestRequestGuard } from '../../utils/latestRequest.js'
import {
  evaluationInfo, formatFullClock, formatRecentUpdate, moduleStatusOf, moduleUpdatedAt,
  moduleVersionInfo, placementInfo,
} from '../../components/teacher/experiment/experimentHelpers.js'
import '../../components/teacher/experiment/experimentA01.css'

const route = useRoute()
const router = useRouter()
const app = useAppStore()
const auth = useAuthStore()
const prefix = computed(() => (auth?.isAdmin ? '/admin' : '/teacher'))

const STATUS_KEYS = ['all', 'draft', 'published', 'offline', 'archived']
const SORT_KEYS = ['recent_desc', 'name_asc', 'id_asc']
const PAGE_SIZES = [10, 20, 50]
const STATUS_OPTIONS = [
  { value: 'all', label: '全部状态' },
  { value: 'draft', label: '草稿' },
  { value: 'published', label: '已发布' },
  { value: 'offline', label: '已下架' },
  { value: 'archived', label: '已归档' },
]
const SORT_OPTIONS = [
  { value: 'recent_desc', label: '最近更新' },
  { value: 'name_asc', label: '按名称排序' },
  { value: 'id_asc', label: '按编号升序' },
]

function normalizeQuery(query = {}) {
  const rawQ = Array.isArray(query.q) ? query.q[0] : query.q
  const rawStatus = Array.isArray(query.status) ? query.status[0] : query.status
  const rawSort = Array.isArray(query.sort) ? query.sort[0] : query.sort
  const rawPage = Array.isArray(query.page) ? query.page[0] : query.page
  const rawSize = Array.isArray(query.page_size) ? query.page_size[0] : query.page_size
  const pageNumber = Number.parseInt(rawPage, 10)
  const sizeNumber = Number.parseInt(rawSize, 10)
  return {
    q: rawQ == null ? '' : String(rawQ).trim(),
    status: STATUS_KEYS.includes(rawStatus) ? rawStatus : 'all',
    sort: SORT_KEYS.includes(rawSort) ? rawSort : 'recent_desc',
    page: Number.isFinite(pageNumber) && pageNumber >= 1 ? pageNumber : 1,
    pageSize: PAGE_SIZES.includes(sizeNumber) ? sizeNumber : 10,
  }
}
const initialQuery = normalizeQuery(route.query || {})
const q = ref(initialQuery.q)
const status = ref(initialQuery.status)
const sort = ref(initialQuery.sort)
const page = ref(initialQuery.page)
const pageSize = ref(initialQuery.pageSize)

const modules = ref([])
const total = ref(0)
const loading = ref(true)
const loadError = ref('')
const rowMeta = reactive({})
const now = ref(new Date())
const requests = createLatestRequestGuard()
let disposed = false
let nowTimer = null

const search = useExamSearch({
  initial: q.value,
  delay: 250,
  onSearch(next) {
    q.value = next
    page.value = 1
    commitQuery()
    void fetchList()
  },
})

const pageCount = computed(() => Math.max(1, Math.ceil(total.value / pageSize.value)))
const hasFilter = computed(() => Boolean(q.value.trim()) || status.value !== 'all')

function firstQueryValue(value) {
  if (Array.isArray(value)) return value[0] == null ? '' : String(value[0]).trim()
  return value == null ? '' : String(value).trim()
}

function buildQuery() {
  const base = {}
  for (const [key, value] of Object.entries(route.query || {})) {
    if (!['q', 'status', 'sort', 'page', 'page_size', 'create', 'arrange'].includes(key)) base[key] = value
  }
  if (q.value.trim()) base.q = q.value.trim()
  if (status.value !== 'all') base.status = status.value
  if (sort.value !== 'recent_desc') base.sort = sort.value
  if (page.value > 1) base.page = String(page.value)
  if (pageSize.value !== 10) base.page_size = String(pageSize.value)
  return base
}
function commitQuery() {
  if (typeof router.replace !== 'function') return
  try {
    const result = router.replace({ path: route.path || '/teacher/experiments', query: buildQuery() })
    if (result?.catch) result.catch(() => {})
  } catch { /* URL restoration still works on next load via API state */ }
}
function applyRouteQuery(query) {
  const next = normalizeQuery(query || {})
  let changed = false
  if (next.q !== q.value) { q.value = next.q; changed = true }
  if (next.q !== search.applied.value) search.reset(next.q)
  if (next.status !== status.value) { status.value = next.status; changed = true }
  if (next.sort !== sort.value) { sort.value = next.sort; changed = true }
  if (next.page !== page.value) { page.value = next.page; changed = true }
  if (next.pageSize !== pageSize.value) { pageSize.value = next.pageSize; changed = true }
  return changed
}
function fetchParams() {
  const params = { page: page.value, page_size: pageSize.value, sort: sort.value }
  if (q.value.trim()) params.q = q.value.trim()
  if (status.value !== 'all') params.status = status.value
  return params
}
async function enrichRow(item, token) {
  const id = item.id
  if (!rowMeta[id]) rowMeta[id] = {}
  const meta = rowMeta[id]
  meta.loading = true
  const tasks = []
  if (item.template_id && typeof studioAPI?.getTemplate === 'function') {
    tasks.push(studioAPI.getTemplate(item.template_id).then((res) => {
      if (!requests.isLatest(token) || disposed) return
      meta.template = res?.data || null
    }).catch(() => { if (requests.isLatest(token) && !disposed) meta.template = null }))
  }
  if (typeof labsAPI?.getAssessment === 'function') {
    tasks.push(labsAPI.getAssessment('module', id).then((res) => {
      if (!requests.isLatest(token) || disposed) return
      meta.assessment = res?.data || null
      meta.assessmentError = false
    }).catch((cause) => {
      if (!requests.isLatest(token) || disposed) return
      meta.assessmentError = true
      meta.assessmentDisabled = cause?.response?.status === 503 && JSON.stringify(cause?.response?.data || '').includes('LAB_DISABLED')
    }))
  }
  if (typeof experimentsAPI.getModule === 'function') {
    tasks.push(experimentsAPI.getModule(id).then((res) => {
      if (!requests.isLatest(token) || disposed) return
      meta.detail = res?.data || null
      meta.detailError = false
    }).catch(() => { if (requests.isLatest(token) && !disposed) meta.detailError = true }))
  }
  await Promise.all(tasks)
  if (requests.isLatest(token) && !disposed) meta.loading = false
}

async function fetchList() {
  if (disposed) return
  const token = requests.begin()
  loadError.value = ''
  loading.value = true
  try {
    const res = await experimentsAPI.listModules(fetchParams())
    if (!requests.isLatest(token) || disposed) return
    const data = res.data ?? {}
    const items = Array.isArray(data) ? data : (Array.isArray(data.items) ? data.items : [])
    modules.value = items
    total.value = Number(data.total ?? items.length)
    for (const key of Object.keys(rowMeta)) {
      if (!items.some((item) => String(item.id) === key)) delete rowMeta[key]
    }
    for (const item of items) {
      rowMeta[item.id] = { loading: true, template: undefined, assessment: undefined, detail: undefined, assessmentError: false, detailError: false, assessmentDisabled: false }
    }
    loading.value = false
    if (!items.length && page.value > 1 && total.value > 0) {
      const lastPage = Math.max(1, Math.ceil(total.value / pageSize.value))
      if (page.value > lastPage) {
        page.value = lastPage
        commitQuery()
        await fetchList()
        return
      }
    }
    for (const item of items) void enrichRow(item, token)
  } catch {
    if (!requests.isLatest(token) || disposed) return
    modules.value = []
    total.value = 0
    loadError.value = '加载实验列表失败，请检查网络后重试。'
  } finally {
    if (requests.isLatest(token) && !disposed) loading.value = false
  }
}

function versionInfo(module) {
  const meta = rowMeta[module.id] || {}
  return moduleVersionInfo(module, meta.template || null)
}
function evalInfo(module) {
  const meta = rowMeta[module.id] || {}
  if (meta.assessment !== undefined) return evaluationInfo(meta.assessment)
  if (meta.assessmentError) {
    if (meta.assessmentDisabled) return evaluationInfo(null)
    return { text: '—', tone: 'unknown' }
  }
  return { text: '…', tone: 'muted' }
}
function placeInfo(module) {
  const meta = rowMeta[module.id] || {}
  if (meta.detail !== undefined) return placementInfo(meta.detail, meta.assessment)
  if (meta.detailError) return { text: '—', hint: '班级读取失败', detailText: '', tone: 'unknown', count: 0 }
  return { text: '…', hint: '', detailText: '', tone: 'unknown', count: 0 }
}
function editingLabel(module) {
  return moduleStatusOf(module) === 'published' ? '编辑模板' : '继续编辑'
}
function updatedOf(module) { return moduleUpdatedAt(module) }
function recentText(module) { return formatRecentUpdate(updatedOf(module), now.value) }
function shortDescription(module) {
  const text = String(module.description || '').trim()
  return text.length > 48 ? `${text.slice(0, 48)}…` : text
}
function rowMenuItems(module) {
  const published = moduleStatusOf(module) === 'published'
  return [
    { key: 'info', label: '编辑实验信息' },
    { key: 'publish', label: published ? '下架实验' : '发布模板', danger: published, dividerBefore: true },
    { key: 'submissions', label: '查看提交' },
  ]
}
function onRowMenuSelect(module, item) {
  if (!item?.key) return
  if (item.key === 'info') openInfoModal(module)
  else if (item.key === 'publish') requestToggle(module)
  else if (item.key === 'submissions') goToSubmissions(module)
}

// ── filters / pagination ───────────────────────────────────────
function onStatusChange(event) {
  status.value = event.target.value
  page.value = 1
  commitQuery()
  void fetchList()
}
function onSortChange(event) {
  sort.value = event.target.value
  page.value = 1
  commitQuery()
  void fetchList()
}
function clearSearch() {
  search.clear()
}
function clearAllFilters() {
  search.reset('')
  q.value = ''
  status.value = 'all'
  page.value = 1
  commitQuery()
  void fetchList()
}
function onPageChange(next) {
  page.value = next
  commitQuery()
  void fetchList()
  if (typeof window !== 'undefined') window.scrollTo?.({ top: 0, behavior: 'smooth' })
}
function onPageSizeChange(size) {
  if (!PAGE_SIZES.includes(Number(size))) return
  pageSize.value = Number(size)
  page.value = 1
  commitQuery()
  void fetchList()
}
function refresh() {
  void fetchList()
}

// ── create / edit dialog ───────────────────────────────────────
const showModuleModal = ref(false)
const modalMode = ref('create')
const modalBusy = ref(false)
const editorBusyModuleId = ref(null)
const editingModuleId = ref(null)
const originalDue = ref(null)
const formError = ref('')
const dateError = ref('')
const fieldErrors = reactive({ name: '', due_at: '' })
const nameInputRef = ref(null)
const dueFieldWrapRef = ref(null)
const form = reactive({ name: '', description: '', due_at: null })
const modalTitle = computed(() => (modalMode.value === 'create' ? '创建实验' : '编辑实验信息'))

function openCreateModal() {
  modalMode.value = 'create'
  editingModuleId.value = null
  originalDue.value = null
  form.name = ''
  form.description = ''
  form.due_at = null
  formError.value = ''
  dateError.value = ''
  fieldErrors.name = ''
  fieldErrors.due_at = ''
  showModuleModal.value = true
}
function openInfoModal(module) {
  modalMode.value = 'edit'
  editingModuleId.value = module.id
  form.name = module.name || ''
  form.description = module.description || ''
  originalDue.value = module.due_at || null
  form.due_at = module.due_at || null
  formError.value = ''
  dateError.value = ''
  fieldErrors.name = ''
  fieldErrors.due_at = ''
  showModuleModal.value = true
}
function closeModuleModal() {
  if (!modalBusy.value) showModuleModal.value = false
}
function clearNameErrorIfValid() {
  if (fieldErrors.name && form.name.trim()) {
    fieldErrors.name = ''
  }
}
function onDateError(message) {
  dateError.value = message || ''
  fieldErrors.due_at = message || ''
}
watch(() => form.name, (value) => {
  if (fieldErrors.name && String(value || '').trim()) {
    fieldErrors.name = ''
  }
})
function buildModulePayload() {
  const payload = { name: form.name.trim(), description: form.description.trim() || null }
  if (modalMode.value === 'create' || (form.due_at || null) !== (originalDue.value || null)) {
    payload.due_at = form.due_at || null
  }
  return payload
}
function focusFirstInvalidField(field) {
  nextTick(() => {
    const target = field === 'name'
      ? nameInputRef.value
      : dueFieldWrapRef.value?.querySelector?.('input')
    target?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' })
    target?.focus?.()
  })
}
function validateModuleForm() {
  fieldErrors.name = ''
  fieldErrors.due_at = ''
  formError.value = ''
  if (!form.name.trim()) {
    fieldErrors.name = '请输入实验名称'
    app.showToast('请输入实验名称', 'error')
    focusFirstInvalidField('name')
    return false
  }
  if (dateError.value) {
    fieldErrors.due_at = dateError.value
    app.showToast(dateError.value, 'error')
    focusFirstInvalidField('due_at')
    return false
  }
  return true
}
async function submitCreateModal() {
  if (modalBusy.value || !validateModuleForm()) return
  modalBusy.value = true
  formError.value = ''
  try {
    const payload = buildModulePayload()
    const moduleRes = await experimentsAPI.createModule(payload)
    const moduleId = moduleRes.data?.id ?? moduleRes.id
    const templateId = moduleRes.data?.template_id ?? moduleRes.template_id
    if (!templateId) throw new Error('实验编辑器尚未初始化，请重试')
    showModuleModal.value = false
    app.showToast('创建成功，正在进入实验编辑', 'success')
    router.push(`${prefix.value}/experiments/${moduleId}/studio/${templateId}`)
  } catch (error) {
    const detail = error.response?.data?.detail
    formError.value = (typeof detail === 'string' ? detail : detail?.message) || error.message || '创建失败'
    app.showToast(formError.value, 'error')
    await fetchList()
  } finally {
    modalBusy.value = false
  }
}
async function saveEditModal() {
  if (modalBusy.value || !validateModuleForm()) return
  modalBusy.value = true
  formError.value = ''
  try {
    const payload = buildModulePayload()
    await experimentsAPI.updateModule(editingModuleId.value, payload)
    showModuleModal.value = false
    app.showToast('保存成功', 'success')
    await fetchList()
  } catch (error) {
    const detail = error.response?.data?.detail
    formError.value = (typeof detail === 'string' ? detail : detail?.message) || '保存失败'
    app.showToast(formError.value, 'error')
  } finally {
    modalBusy.value = false
  }
}

// ── publish / unpublish / confirm ─────────────────────────────
const confirmState = ref(null)
const confirmBusy = ref(false)
const confirmTitle = computed(() => (confirmState.value?.type === 'unpublish' ? '下架实验？' : '发布实验模板？'))
const confirmMessage = computed(() => {
  const state = confirmState.value
  if (!state) return ''
  const name = state.module?.name || '该实验'
  if (state.type === 'unpublish') return `下架「${name}」后，学生端将立即不可见，也无法再从已安排的教学班进入；已有提交与成绩记录会保留。`
  return `发布「${name}」后，已安排的教学班可看到该实验。发布模板不会自动发布新的自动评测版本，也不会自动重评已有班级。`
})
const confirmButtonText = computed(() => (confirmState.value?.type === 'unpublish' ? '确认下架' : '确认发布'))
function requestToggle(module) {
  confirmState.value = { type: moduleStatusOf(module) === 'published' ? 'unpublish' : 'publish', module }
}
async function performConfirmedAction() {
  const state = confirmState.value
  if (!state || confirmBusy.value) return
  confirmBusy.value = true
  try {
    if (state.type === 'unpublish') {
      await experimentsAPI.unpublishModule(state.module.id)
      app.showToast('已下架', 'success')
    } else {
      await experimentsAPI.publishModule(state.module.id)
      app.showToast('已发布', 'success')
    }
    confirmState.value = null
    await fetchList()
  } catch (error) {
    const detail = error.response?.data?.detail
    app.showToast((typeof detail === 'string' ? detail : detail?.message) || '操作失败', 'error')
  } finally {
    confirmBusy.value = false
  }
}

// ── navigation / editor ───────────────────────────────────────
async function openModuleEditor(module) {
  if (editorBusyModuleId.value) return
  editorBusyModuleId.value = module.id
  try {
    let templateId = module.template_id
    if (!templateId) {
      const res = await experimentsAPI.ensureModuleTemplate(module.id)
      templateId = res.data?.template_id ?? res.template_id
      if (templateId) module.template_id = templateId
    }
    if (!templateId) throw new Error('实验编辑器尚未初始化')
    router.push(`${prefix.value}/experiments/${module.id}/studio/${templateId}`)
  } catch (error) {
    const detail = error.response?.data?.detail
    app.showToast((typeof detail === 'string' ? detail : detail?.message) || error.message || '无法打开实验编辑器', 'error')
  } finally {
    editorBusyModuleId.value = null
  }
}
function goToSubmissions(module) {
  const path = `${prefix.value}/submissions`
  router.push(module ? { path, query: { entry_id: String(module.id), entry_type: 'module' } } : path)
}
function goToOfferings(offeringId = '') {
  const cleanId = /^\d+$/.test(String(offeringId || '').trim()) ? String(offeringId).trim() : ''
  router.push(cleanId ? `${prefix.value}/offerings/${cleanId}` : `${prefix.value}/offerings`)
}
function handleIntentQuery(query = {}) {
  if (['1', 'true'].includes(firstQueryValue(query.create))) {
    openCreateModal()
    commitQuery()
    return 'create'
  }
  if (['1', 'true'].includes(firstQueryValue(query.arrange))) {
    const offeringId = firstQueryValue(query.offering_id)
    const target = /^\d+$/.test(offeringId) ? `${prefix.value}/offerings/${offeringId}` : `${prefix.value}/offerings`
    if (typeof router.replace === 'function') router.replace(target)
    else router.push(target)
    return 'arrange'
  }
  return ''
}

watch(() => route.query, (query) => {
  const changed = applyRouteQuery(query)
  const intent = handleIntentQuery(query || {})
  if (changed && intent !== 'arrange') void fetchList()
}, { deep: true })
onMounted(() => {
  nowTimer = setInterval(() => { now.value = new Date() }, 60000)
  const intent = handleIntentQuery(route.query || {})
  if (intent === 'arrange') return
  void fetchList()
})
onBeforeUnmount(() => {
  disposed = true
  requests.invalidate()
  clearInterval(nowTimer)
})
</script>

<template>
  <AppLayout content-mode="list">
    <div class="exp-manage exam-a01 ta-page">
      <header class="ta-page-head page-head">
        <div>
          <h1 class="ta-page-title">实验管理</h1>
          <p class="ta-page-sub">编辑模板后，选择评测版本并安排到教学班。</p>
        </div>
        <div class="exp-head-actions ta-page-actions">
          <button type="button" class="ta-icon-button" aria-label="刷新实验列表" title="刷新实验列表" :disabled="loading" @click="refresh"><AppIcon name="refresh" :size="18" /></button>
          <button type="button" class="ta-btn" data-action="view-submissions" @click="goToSubmissions()">查看提交</button>
          <button type="button" class="ta-btn ta-btn-ghost" data-action="arrange" @click="goToOfferings">安排已有</button>
          <button type="button" class="ta-btn ta-btn-primary" data-action="create-module" @click="openCreateModal"><AppIcon name="plus" :size="16" /> 创建实验</button>
        </div>
      </header>

      <div class="exp-toolbar" role="search">
        <select class="exam-filter-select" :value="status" aria-label="按状态筛选" @change="onStatusChange">
          <option v-for="option in STATUS_OPTIONS" :key="option.value" :value="option.value">{{ option.label }}</option>
        </select>
        <select class="exam-filter-select" :value="sort" aria-label="排序方式" @change="onSortChange">
          <option v-for="option in SORT_OPTIONS" :key="option.value" :value="option.value">{{ option.label }}</option>
        </select>
        <label class="exam-search">
          <AppIcon name="search" :size="17" />
          <input
            :value="search.text.value"
            type="search"
            placeholder="按实验名称查找"
            aria-label="搜索实验名称"
            autocomplete="off"
            @input="search.onInput"
            @compositionstart="search.onCompositionStart"
            @compositionend="search.onCompositionEnd"
            @keydown="search.onKeydown"
          />
          <button v-if="search.text.value" type="button" class="exam-search-clear" aria-label="清空搜索" @click="clearSearch"><AppIcon name="close" :size="14" /></button>
        </label>
      </div>

      <section class="ta-panel exp-list-panel" aria-label="实验列表">
        <div v-if="loading" class="exp-skeleton" aria-label="正在加载实验列表"><span v-for="i in 6" :key="i"></span></div>
        <div v-else-if="loadError" class="exam-empty exp-state-panel" role="alert">
          <AppIcon name="warning" :size="28" />
          <strong>实验列表加载失败</strong>
          <p>{{ loadError }}</p>
          <button type="button" class="ta-btn" data-action="retry" @click="refresh">重试</button>
        </div>
        <div v-else-if="modules.length === 0" class="exam-empty exp-state-panel">
          <AppIcon name="experiment" :size="30" />
          <template v-if="hasFilter">
            <strong>没有符合条件的实验</strong>
            <p>调整搜索名称或状态筛选后再试。</p>
            <button type="button" class="ta-btn" @click="clearAllFilters">清空筛选</button>
          </template>
          <template v-else>
            <strong>还没有实验</strong>
            <p>创建第一个实验模板，或到教学班安排已有实验。</p>
            <button type="button" class="ta-btn ta-btn-primary" @click="openCreateModal">＋ 创建实验</button>
          </template>
        </div>
        <template v-else>
          <div class="exp-table-scroll">
            <table class="exp-table">
              <thead>
                <tr>
                  <th scope="col">实验名称</th>
                  <th scope="col">内容版本</th>
                  <th scope="col">评测方式</th>
                  <th scope="col">已安排</th>
                  <th scope="col">最近更新</th>
                  <th scope="col" style="text-align:right">操作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="module in modules" :key="module.id" class="module-row" @click="openModuleEditor(module)">
                  <td>
                    <button type="button" class="exp-name-btn" data-action="open-module" @click.stop="openModuleEditor(module)">{{ module.name }}</button>
                    <span v-if="module.description" class="exp-cell-sub" :title="module.description">{{ shortDescription(module) }}</span>
                  </td>
                  <td>
                    <span class="exp-version" :class="`is-${versionInfo(module).tone}`">{{ versionInfo(module).text }}</span>
                  </td>
                  <td>
                    <span class="exp-eval" :class="`exp-eval-${evalInfo(module).tone}`">{{ evalInfo(module).text }}</span>
                  </td>
                  <td>
                    <span>{{ placeInfo(module).text }}</span>
                    <span v-if="placeInfo(module).hint" class="exp-sync-hint" :class="`is-${placeInfo(module).tone}`" :title="placeInfo(module).detailText">{{ placeInfo(module).hint }}</span>
                  </td>
                  <td>
                    <time class="exp-time" :datetime="updatedOf(module) || undefined" :title="updatedOf(module) ? formatFullClock(updatedOf(module)) : ''">{{ recentText(module) }}</time>
                  </td>
                  <td>
                    <div class="exp-actions">
                      <button type="button" class="exp-link-btn" data-action="edit-module" :disabled="editorBusyModuleId === module.id" @click.stop="openModuleEditor(module)">{{ editorBusyModuleId === module.id ? '正在打开…' : editingLabel(module) }}</button>
                      <span @click.stop><TeacherActionMenu :items="rowMenuItems(module)" :label="`更多操作：${module.name}`" @select="onRowMenuSelect(module, $event)" /></span>
                    </div>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <div class="exp-mobile-cards">
            <article v-for="module in modules" :key="`m-${module.id}`" class="exp-card">
              <div class="exp-card-head">
                <button type="button" class="exp-name-btn" @click="openModuleEditor(module)">{{ module.name }}</button>
                <span class="exp-version" :class="`is-${versionInfo(module).tone}`">{{ versionInfo(module).text }}</span>
              </div>
              <div class="exp-card-meta">
                <span>{{ evalInfo(module).text }}</span>
                <span>{{ placeInfo(module).text }}{{ placeInfo(module).hint ? ` · ${placeInfo(module).hint}` : '' }}</span>
                <span>{{ recentText(module) }}</span>
              </div>
              <div class="exp-card-actions">
                <button type="button" class="exp-link-btn" :disabled="editorBusyModuleId === module.id" @click="openModuleEditor(module)">{{ editingLabel(module) }}</button>
                <span @click.stop><TeacherActionMenu :items="rowMenuItems(module)" :label="`更多操作：${module.name}`" @select="onRowMenuSelect(module, $event)" /></span>
              </div>
            </article>
          </div>
          <ExamPagination
            :page="page" :page-count="pageCount" :total="total" :page-size="pageSize"
            unit-suffix="个实验" aria-label="实验列表分页"
            @change="onPageChange" @update:page-size="onPageSizeChange"
          />
        </template>
      </section>

      <section class="exp-note" aria-label="版本说明">
        <h2>版本说明</h2>
        <p>发布新模板后，已经开课的教学班仍使用原版本。到教学任务中检查各班的版本；发布新评测版本与整班重评是两个独立动作。</p>
      </section>

      <!-- 创建 / 编辑实验信息 -->
      <TeacherDialog :model-value="showModuleModal" :title="modalTitle" size="form" :busy="modalBusy" @update:model-value="(value) => { if (!value) closeModuleModal() }">
        <div class="exp-wizard">
        <form id="experiment-module-form" class="wizard-form" novalidate @submit.prevent="modalMode === 'create' ? submitCreateModal() : saveEditModal()">
          <p v-if="formError" class="exp-form-error exp-submit-error" role="alert">{{ formError }}</p>
          <div class="wizard-field">
            <label class="field-label" for="experiment-name">
              <span>实验名称</span>
              <span class="exp-required" aria-hidden="true">*</span>
              <span class="exp-required-tag">必填</span>
            </label>
            <input
              id="experiment-name"
              ref="nameInputRef"
              v-model="form.name"
              type="text"
              maxlength="200"
              required
              aria-required="true"
              placeholder="例如：拟合直线与预测"
              :aria-invalid="Boolean(fieldErrors.name) || undefined"
              :aria-describedby="fieldErrors.name ? 'experiment-name-error' : undefined"
              @input="clearNameErrorIfValid"
              @blur="clearNameErrorIfValid"
            />
            <p v-if="fieldErrors.name" id="experiment-name-error" class="exp-form-error exp-field-error" role="alert">{{ fieldErrors.name }}</p>
          </div>
          <div class="wizard-field">
            <label class="field-label" for="experiment-description">
              <span>实验描述</span>
              <span class="exp-optional">可选</span>
            </label>
            <textarea id="experiment-description" v-model="form.description" rows="3" placeholder="说明实验目标和步骤，可留空于编辑时"></textarea>
          </div>
          <div ref="dueFieldWrapRef" class="wizard-field">
            <label class="field-label" for="experiment-due-at">
              <span>截止时间</span>
              <span class="exp-optional">可选</span>
            </label>
            <TeacherDateTimeField id="experiment-due-at" v-model="form.due_at" optional clearable :disabled="modalBusy" :invalid="Boolean(fieldErrors.due_at)" aria-label="截止时间（可选）" @error="onDateError" />
          </div>
          <p class="ta-help">{{ modalMode === 'create' ? '创建后会生成实验 Notebook 草稿并进入编辑器，之后可在编辑器内发布模板。' : '修改名称或描述会刷新列表的最近内容更新时间；不会产生新的评测版本。' }}</p>
        </form>
        </div>
        <template #footer>
          <button type="button" class="ta-btn ta-btn-ghost" data-cancel :disabled="modalBusy" @click="closeModuleModal">取消</button>
          <button type="button" class="ta-btn ta-btn-primary" :disabled="modalBusy" @click="modalMode === 'create' ? submitCreateModal() : saveEditModal()">
            {{ modalBusy ? '处理中…' : (modalMode === 'edit' ? '保存信息' : '创建并进入编辑器') }}
          </button>
        </template>
      </TeacherDialog>

      <!-- 危险/发布确认 -->
      <TeacherDialog :model-value="Boolean(confirmState)" :title="confirmTitle" size="confirm" :busy="confirmBusy" @update:model-value="(value) => { if (!value && !confirmBusy) confirmState = null }">
        <p class="exp-confirm-copy">{{ confirmMessage }}</p>
        <p class="ta-help">此操作需明确确认，提交期间不会重复执行。</p>
        <template #footer>
          <button type="button" class="ta-btn ta-btn-ghost" data-cancel :disabled="confirmBusy" @click="confirmState = null">取消</button>
          <button
            type="button" class="ta-btn" :class="confirmState?.type === 'unpublish' ? 'ta-btn-danger' : 'ta-btn-primary'"
            :disabled="confirmBusy" @click="performConfirmedAction"
          >{{ confirmBusy ? '处理中…' : confirmButtonText }}</button>
        </template>
      </TeacherDialog>
    </div>
  </AppLayout>
</template>

<style scoped>
.exp-list-panel { overflow: hidden; }
.exp-mobile-cards { border-top: 1px solid var(--ta-line); }
.exp-manage .exp-sync-hint { display: block; }
.exp-manage .exp-actions :deep(.ta-action-menu-anchor) { display: inline-flex; }
.exp-manage .ta-icon-button:disabled { opacity: .45; }
.exp-wizard .field-label { display: inline-flex; align-items: center; gap: 5px; }
.exp-required { color: var(--ta-danger, #a23e33); font-weight: 700; }
.exp-required-tag { color: var(--ta-danger, #a23e33); font-size: 12px; font-weight: 500; }
.exp-optional { color: var(--ta-muted, #66706c); font-size: 12px; font-weight: 400; }
.exp-field-error { margin: 2px 0 0; font-size: 12px; color: var(--ta-danger, #a23e33); line-height: 1.5; }
.exp-submit-error { margin: 0; padding: 9px 12px; border-left: 3px solid var(--ta-danger, #a23e33); background: var(--ta-danger-bg, #faeae6); color: #7a3028; font-size: 13px; }
</style>
