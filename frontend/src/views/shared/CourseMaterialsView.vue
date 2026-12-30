<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import ConfirmDialog from '../../components/ui/ConfirmDialog.vue'
import MaterialEditor from '../../components/materials/MaterialEditor.vue'
import { vDialogFocus } from '../../directives/dialogFocus.js'
import { coursesAPI } from '../../api/courses.js'
import { courseMaterialsAPI as api } from '../../api/courseMaterials.js'
import { useAuthStore } from '../../stores/auth.js'
import { positiveRouteId } from '../../utils/taskEditorNavigation.js'
import { pickDefaultOffering } from '../../utils/courseOffering.js'

const props = defineProps({ embedded: Boolean, courseId: { type: [String, Number], default: '' }, offeringId: { type: [String, Number], default: '' } })
const route = useRoute(), router = useRouter(), auth = useAuthStore()
const courses = ref([]), selectedCourseId = ref(''), offerings = ref([]), selectedOfferingId = ref('')
const chapters = ref([]), materials = ref([]), activities = ref([]), canEdit = ref(false)
const ordinaryMaxBytes = ref(null), largeMaxBytes = ref(null)
const loading = ref(true), error = ref(''), editorError = ref(''), actionError = ref('')
const editor = ref(null)
const checkCreateUrl = ref('')
const editing = ref(false), editorMaterial = ref(null), busy = ref(false), progress = ref(null), preview = ref(null), removing = ref(null)
const pageSize = 50
const page = ref(1), total = ref(0), chapterFilter = ref(''), search = ref('')
const activityOptions = ref([])
const linkForm = ref({ chapter_id: '', target_type: 'assignment', target_id: '' })
let controller = null, requestSerial = 0
const categories = { lecture: '课件与讲义', notebook: 'Notebook', tool: '软件与工具', video: '视频' }
// ── A01（仅教师路由）：类型筛选、折叠与确认状态 ──────────────────────
const typeFilter = ref('all')
const collapsedGroups = ref({})
const linkPanelOpen = ref(false)
const unlinkTarget = ref(null)
const newMaterialChapter = ref(null)
const a01 = computed(() => auth.role === 'teacher' || auth.isTeacher === true || String(route.path || '').startsWith('/teacher'))
const isAdmin = computed(() => auth.role === 'admin' || auth.isAdmin === true || String(route.path || '').startsWith('/admin'))
const isStudent = computed(() => !a01.value && !isAdmin.value)
const showOfferingSelect = computed(() => !props.embedded || !isStudent.value || offerings.value.length > 1)

const selectedOffering = computed(() => offerings.value.find(row => String(row.id) === String(selectedOfferingId.value)))
const offeringReadOnly = computed(() => {
  const o = selectedOffering.value
  if (!o) return false
  if (o.read_only || o.readonly || o.is_readonly || o.can_write === false) return true
  if (o.status && o.status !== 'active') return true
  return ['closed', 'archived', 'ended'].includes(String(o.term_status || '').toLowerCase())
})
const offeringStatusText = computed(() => {
  const o = selectedOffering.value
  if (!o) return ''
  if (['closed', 'archived', 'ended'].includes(String(o.term_status || '').toLowerCase())) return '学期已关闭 · 只读'
  if (o.status === 'archived') return '已归档 · 只读'
  if (o.status && o.status !== 'active') return '待确认 · 只读'
  if (o.read_only || o.readonly || o.is_readonly || o.can_write === false) return '只读'
  return '教学中'
})
const canLink = computed(() => auth.role !== 'student' && Boolean(selectedOffering.value) && !offeringReadOnly.value)
const filteredOptions = computed(() => activityOptions.value.filter(row => row.target_type === linkForm.value.target_type))
const groups = computed(() => {
  const entries = [{ id: null, title: '课程公共资料' }, ...chapters.value]
  return entries.filter(ch => !chapterFilter.value || String(ch.id) === chapterFilter.value).map(ch => ({ ...ch,
    materials: materials.value.filter(row => row.chapter_id === ch.id), activities: activities.value.filter(row => row.chapter_id === ch.id) }))
})
// A01 视图：类型筛选（纯展示过滤，不改服务端列表 API）
const visibleGroups = computed(() => groups.value.map(group => {
  const allMaterials = group.materials
  const materialsFiltered = typeFilter.value === 'all' ? allMaterials : allMaterials.filter(row => row.category === typeFilter.value)
  return { ...group, totalMaterials: allMaterials.length, materials: materialsFiltered }
}))
const offeringScopeLabel = computed(() => selectedOffering.value?.class_name || selectedOffering.value?.name || '本班')
const offeringScopeFullLabel = computed(() => {
  const o = selectedOffering.value
  if (!o) return '本班'
  return [o.class_name || o.name, o.code].filter(Boolean).join(' · ') || '本班'
})
function activityTypeLabel(row) {
  const kind = row?.target_type
  if (kind === 'assignment' || /\/assignments\//.test(row?.route || '')) return isAdmin.value ? '班级作业' : '作业'
  if (kind === 'exam' || /\/exams\//.test(row?.route || '')) return isAdmin.value ? '班级考试' : '考试'
  if (kind === 'lesson') return '课程实验'
  if (kind === 'module' || /\/experiments\//.test(row?.route || '')) return '独立实验'
  return '班级活动'
}
function activityActionLabel(row) {
  if (isAdmin.value) return '查看'
  if (/\/(assignments|exams)\//.test(row?.route || '') || ['assignment', 'exam'].includes(row?.target_type)) return '去作答'
  return '查看'
}
function groupCountLabel(group) {
  const m = group.materials.length
  const a = group.activities.length
  if (m && a) return `${m} 份资料 · ${a} 项活动`
  if (a) return `${a} 项活动`
  return `${m} 份`
}
const newMaterialSeed = computed(() => (!editorMaterial.value && newMaterialChapter.value != null) ? { chapter_id: newMaterialChapter.value } : null)

const message = err => err.response?.data?.detail?.message || '操作失败，请稍后重试'
const size = value => value == null ? '' : `${(value / 1048576).toFixed(1)} MiB`
const materialTypeLabel = category => ({ lecture: '讲义', notebook: 'Notebook', tool: '软件与工具', video: '视频' })[category] || '资料'
const groupKey = group => group.id == null ? 'common' : String(group.id)
const groupHasContent = group => group.materials.length > 0 || group.activities.length > 0
const isGroupCollapsed = group => collapsedGroups.value[groupKey(group)] === true
function toggleGroup(group) {
  collapsedGroups.value = { ...collapsedGroups.value, [groupKey(group)]: !isGroupCollapsed(group) }
}
function emptyGroupText(group) {
  if (typeFilter.value !== 'all') return '当前类型下暂无资料'
  return group.id == null ? '暂无课程公共资料' : '本章节暂无资料或活动'
}

async function allChapters(id) {
  const first = (await api.chapters(id, { page: 1, page_size: 100 })).data
  if (Array.isArray(first)) return first
  const rest = []
  for (let index = 2; index <= Math.ceil((first.total || 0) / 100); index++) rest.push(api.chapters(id, { page: index, page_size: 100 }))
  const pages = await Promise.all(rest)
  return [...(first.items || []), ...pages.flatMap(result => result.data.items || [])]
}

async function load() {
  const serial = ++requestSerial
  loading.value = true; error.value = ''; actionError.value = ''; preview.value = null
  ordinaryMaxBytes.value = null; largeMaxBytes.value = null; canEdit.value = false
  try {
    const id = selectedCourseId.value
    const { data } = await api.offerings(id)
    if (serial !== requestSerial) return
    offerings.value = data.items || []
    if (selectedOfferingId.value && !offerings.value.some(row => String(row.id) === String(selectedOfferingId.value))) {
      throw { response: { data: { detail: { message: '指定班级不属于当前课程或无权访问。' } } } }
    }
    if (!selectedOfferingId.value) selectedOfferingId.value = String(pickDefaultOffering(offerings.value)?.id || '')
    const params = { page: page.value, page_size: pageSize, q: search.value || undefined,
      chapter_id: chapterFilter.value || undefined, offering_id: selectedOfferingId.value || undefined }
    const [listing, sections] = await Promise.all([api.list(id, params), allChapters(id)])
    if (serial !== requestSerial) return
    let dataPage = listing.data
    // 移除或移出当前筛选范围的最后一份资料后，原页可能已不存在。
    const lastPage = Math.max(1, Math.ceil(dataPage.total / pageSize))
    if (params.page > lastPage) {
      dataPage = (await api.list(id, { ...params, page: lastPage })).data
      if (serial !== requestSerial) return
      page.value = lastPage
    }
    materials.value = dataPage.items; canEdit.value = dataPage.can_edit; total.value = dataPage.total
    ordinaryMaxBytes.value = dataPage.ordinary_max_bytes; largeMaxBytes.value = dataPage.large_max_bytes
    chapters.value = sections
    const activityResults = await Promise.all([
      selectedOfferingId.value ? api.activities(selectedOfferingId.value) : Promise.resolve({ data: [] }),
      canLink.value ? api.activityOptions(selectedOfferingId.value) : Promise.resolve({ data: [] }),
    ])
    if (serial !== requestSerial) return
    activities.value = activityResults[0].data; activityOptions.value = activityResults[1].data
  } catch (err) { if (serial === requestSerial) error.value = message(err) }
  finally { if (serial === requestSerial) loading.value = false }
}
async function init() {
  ++requestSerial
  loading.value = true; error.value = ''; selectedCourseId.value = ''
  materials.value = []; activities.value = []; offerings.value = []; chapters.value = []; page.value = 1; chapterFilter.value = ''; preview.value = null
  typeFilter.value = 'all'; collapsedGroups.value = {}; linkPanelOpen.value = false; unlinkTarget.value = null; newMaterialChapter.value = null
  if (props.embedded) {
    const id = positiveRouteId(props.courseId)
    if (!id) { error.value = '课程参数无效。'; loading.value = false; return }
    selectedCourseId.value = id; courses.value = [{ id }]
    selectedOfferingId.value = String(props.offeringId || '')
    await load()
    return
  }
  try {
    const { data } = await coursesAPI.list({ page_size: 100 })
    courses.value = data.items || []
    const requestedValue = route.params.courseId ?? route.query.course_id
    const requested = positiveRouteId(requestedValue)
    if (requestedValue != null && requestedValue !== '' && !requested) {
      error.value = '课程参数无效，请重新选择课程。'
      return
    }
    if (requested && !courses.value.some(row => String(row.id) === requested)) {
      const { data: course } = await coursesAPI.get(requested)
      courses.value = [...courses.value, course]
    }
    selectedCourseId.value = requested || String(courses.value[0]?.id || '')
    selectedOfferingId.value = String(route.query.offering_id || '')
    if (selectedCourseId.value) await load()
  } catch (err) { error.value = message(err) }
  finally { loading.value = false }
}
function filterChanged() { page.value = 1; load() }
function offeringChanged() {
  if (props.embedded) {
    router.push({ path: route.path, query: { ...route.query, tab: 'materials', offering_id: selectedOfferingId.value } })
  } else filterChanged()
}
function courseChanged() { selectedOfferingId.value = ''; chapterFilter.value = ''; filterChanged() }
function clearCreateCheck() { checkCreateUrl.value = ''; editorError.value = '' }
function edit(row = null, chapterId = undefined) {
  if (row) newMaterialChapter.value = null
  else if (chapterId !== undefined) newMaterialChapter.value = chapterId
  else newMaterialChapter.value = chapterFilter.value ? Number(chapterFilter.value) : null
  editorMaterial.value = row; clearCreateCheck(); editing.value = true
}
function cancelEdit() {
  if (busy.value) return
  editing.value = false
  // 失败前可能已创建草稿或替换了文件；关闭后按服务器记录更新列表。
  if (editorError.value) load()
}
async function save(form) {
  if (busy.value || checkCreateUrl.value) return
  const serial = requestSerial
  busy.value = true; editorError.value = ''; progress.value = null
  try {
    let row = editorMaterial.value
    const metadata = { title: form.title.trim(), description: form.description || null, chapter_id: form.chapter_id,
      category: form.category, order_index: form.order_index }
    if (!row) row = (await api.create(selectedCourseId.value, { ...metadata, source: form.source,
      external_url: form.source === 'external' ? form.external_url : null })).data
    else {
      // 失败重试时复用已确认的版本；只有内容真的变化才再次写入元数据。
      if (row.source === 'external') metadata.external_url = form.external_url
      if (Object.keys(metadata).some(key => metadata[key] !== row[key])) {
        row = (await api.update(row.id, { ...metadata, version: row.version })).data
      }
    }
    if (serial !== requestSerial) return
    editorMaterial.value = row
    if (form.file) {
      controller = new AbortController(); progress.value = 0
      row = (await api.upload(row.id, form.file, row.version, { signal: controller.signal,
        onUploadProgress: event => { progress.value = event.total ? Math.round(event.loaded / event.total * 100) : 0 } })).data
      if (serial !== requestSerial) return
      editorMaterial.value = row
      editor.value?.clearFile()
      controller = null; progress.value = null
    }
    if (row.status !== form.status) row = (await api.update(row.id, { version: row.version, status: form.status })).data
    if (serial !== requestSerial) return
    editing.value = false; await load()
  } catch (err) {
    if (serial !== requestSerial) return
    const status = err.response?.status
    // Only the initial POST lacks a confirmed material ID. A lost response
    // cannot be safely retried or matched by a non-unique title.
    if (!editorMaterial.value && (!status || status === 408 || status >= 500)) {
      const query = new URLSearchParams({ tab: 'materials' })
      if (selectedOfferingId.value) query.set('offering_id', selectedOfferingId.value)
      checkCreateUrl.value = `/${isAdmin.value ? 'admin' : 'teacher'}/courses/${selectedCourseId.value}/manage?${query}`
      editorError.value = '未收到确认，可能已创建草稿。请先核对资料列表。若找到草稿，请在列表中编辑该草稿，不要重复新建。'
    } else {
      editorError.value = err.code === 'ERR_CANCELED' ? '上传请求已取消，请刷新确认资料状态。' : message(err)
    }
  }
  finally { busy.value = false; progress.value = null; controller = null }
}
async function access(row, inline = false) {
  const serial = requestSerial
  actionError.value = ''
  try {
    const { data } = await api.access(row.id, { offering_id: selectedOfferingId.value || undefined, preview: inline })
    if (serial !== requestSerial) return
    if (!data.url.startsWith('/api/v1/media/course-materials/')) throw new Error('invalid media URL')
    if (inline && data.previewable) preview.value = { ...row, url: data.url }
    else { const anchor = document.createElement('a'); anchor.href = data.url; anchor.download = row.filename || row.title; anchor.click() }
  } catch (err) { if (serial === requestSerial) actionError.value = message(err) }
}
async function archive() {
  busy.value = true
  try { await api.archive(removing.value.id, removing.value.version); removing.value = null; await load() }
  catch (err) { actionError.value = message(err); removing.value = null }
  finally { busy.value = false }
}
async function addLink() {
  if (!canLink.value || busy.value) return
  busy.value = true; actionError.value = ''
  try { await api.link(selectedOfferingId.value, { ...linkForm.value, chapter_id: Number(linkForm.value.chapter_id), target_id: Number(linkForm.value.target_id) }); linkPanelOpen.value = false; await load() }
  catch (err) { actionError.value = message(err) }
  finally { busy.value = false }
}
// 移除关联只解除本班展示，不删除源任务：先确认再调用 unlink。
async function unlink(row) {
  if (!canLink.value || busy.value) return
  actionError.value = ''
  busy.value = true
  try { await api.unlink(row.id); await load() } catch (err) { actionError.value = message(err) }
  finally { busy.value = false }
}
function askUnlink(row) {
  if (!canLink.value || busy.value) return
  unlinkTarget.value = row
}
async function confirmUnlink() {
  const row = unlinkTarget.value
  if (!row || busy.value) return
  unlinkTarget.value = null
  await unlink(row)
}
function closeUnlink() {
  if (busy.value) return
  unlinkTarget.value = null
}
function goActivity(row) {
  const expectedPrefix = isAdmin.value ? '/admin/' : (a01.value ? '/teacher/' : '/student/')
  if (typeof row?.route === 'string' && row.route.startsWith(expectedPrefix)) router.push(row.route)
}
onMounted(() => { if (!props.embedded) init() })
watch(() => [props.courseId, props.offeringId], () => { if (props.embedded) init() }, { immediate: true })
onBeforeUnmount(() => { ++requestSerial; controller?.abort() })
</script>

<template>
  <component :is="embedded ? 'section' : AppLayout" v-bind="embedded ? {} : { contentMode: 'list' }">
    <div class="materials-page" :class="{ 'materials-a01': a01, 'materials-ws': !a01, 'is-admin': isAdmin, 'is-student': isStudent }">
      <!-- ── A01 教师视图：共享资料 / 本班活动分范围、空章节单行、折叠与关联确认 ── -->
      <template v-if="a01">
        <header v-if="!embedded" class="materials-head ta-page-head">
          <div>
            <h1 class="ta-page-title">课程资料</h1>
            <p class="materials-sub">按章节查看课件、Notebook、软件与视频，以及本班的学习活动。</p>
          </div>
          <div class="materials-actions">
            <button v-if="canLink" type="button" class="ta-btn link-panel-toggle" :aria-expanded="linkPanelOpen" @click="linkPanelOpen = !linkPanelOpen">关联活动</button>
            <button v-if="canEdit" type="button" class="ta-btn ta-btn-primary add-material-btn" @click="edit()">
              <AppIcon name="plus" :size="15" />添加资料
            </button>
          </div>
        </header>
        <div v-else class="materials-embedded-actions">
          <button v-if="canLink" type="button" class="ta-btn link-panel-toggle" :aria-expanded="linkPanelOpen" @click="linkPanelOpen = !linkPanelOpen">关联活动</button>
          <button v-if="canEdit" type="button" class="ta-btn ta-btn-primary add-material-btn" @click="edit()">
            <AppIcon name="plus" :size="15" />添加资料
          </button>
        </div>

        <p v-if="selectedOffering" class="materials-class-meta" aria-label="当前教学班">
          <span class="meta-class-name">{{ offeringScopeLabel }}</span>
          <template v-if="selectedOffering.code"><span class="meta-dot" aria-hidden="true">·</span><span>{{ selectedOffering.code }}</span></template>
          <template v-if="selectedOffering.term_name"><span class="meta-dot" aria-hidden="true">·</span><span>{{ selectedOffering.term_name }}</span></template>
          <span class="meta-dot" aria-hidden="true">·</span>
          <span>{{ offeringStatusText }}</span>
        </p>

        <div class="filters materials-filters">
          <label v-if="!embedded">课程
            <select v-model="selectedCourseId" :disabled="loading" @change="courseChanged">
              <option v-for="course in courses" :key="course.id" :value="String(course.id)">{{ course.title }}</option>
            </select>
          </label>
          <label>授课班级
            <select v-model="selectedOfferingId" aria-label="授课班级" :disabled="loading || !offerings.length" @change="offeringChanged">
              <option v-if="!offerings.length" value="">共享课程内容</option>
              <option v-for="offering in offerings" :key="offering.id" :value="String(offering.id)">{{ offering.class_name }} · {{ offering.term_name }}</option>
            </select>
          </label>
          <label>章节
            <select v-model="chapterFilter" aria-label="章节筛选" :disabled="loading" @change="filterChanged">
              <option value="">全部章节</option>
              <option v-for="chapter in chapters" :key="chapter.id" :value="String(chapter.id)">{{ chapter.title }}</option>
            </select>
          </label>
          <label>类型
            <select v-model="typeFilter" aria-label="资料类型">
              <option value="all">所有类型</option>
              <option v-for="(label, key) in categories" :key="key" :value="key">{{ materialTypeLabel(key) }}</option>
            </select>
          </label>
          <form class="search" @submit.prevent="filterChanged">
            <label>搜索资料<input v-model="search" type="search" maxlength="200" placeholder="资料标题" aria-label="搜索资料" /></label>
            <button type="submit" class="ta-btn ta-btn-sm" :disabled="loading || !selectedCourseId">搜索</button>
          </form>
        </div>

        <p v-if="!canEdit && auth.role !== 'student' && selectedCourseId" class="notice">共享资料由课程负责人维护；你可以管理自己授课班级的活动关联。</p>
        <p v-if="actionError" role="alert" class="ta-alert is-danger materials-error">{{ actionError }}</p>

        <div v-if="loading" class="state materials-state" role="status" aria-busy="true">正在加载课程资料…</div>
        <div v-else-if="error" class="state materials-error" role="alert">
          <span>{{ error }}</span>
          <button type="button" class="ta-btn ta-btn-sm" @click="selectedCourseId ? load() : init()">重试</button>
        </div>
        <div v-else-if="!courses.length" class="state materials-state">暂无可访问的课程，请联系授课教师。</div>
        <template v-else>
          <section
            v-for="group in visibleGroups"
            :key="group.id ?? 'common'"
            class="chapter-section materials-group"
            :class="{ 'is-empty': !groupHasContent(group), 'is-collapsed': isGroupCollapsed(group) }"
          >
            <template v-if="groupHasContent(group)">
              <header class="materials-group-head">
                <button
                  type="button"
                  class="materials-group-toggle"
                  :aria-expanded="!isGroupCollapsed(group)"
                  :aria-controls="`materials-group-${group.id ?? 'common'}`"
                  @click="toggleGroup(group)"
                >
                  <AppIcon :name="isGroupCollapsed(group) ? 'chevron-right' : 'chevron-down'" :size="16" />
                  <span class="group-title">{{ group.title }}</span>
                  <span class="group-scope">{{ group.id == null ? '整门课程' : '章节资料' }}</span>
                </button>
                <span class="group-count">{{ group.materials.length + group.activities.length }} 份资料</span>
                <button v-if="canEdit" type="button" class="ta-link group-add" @click="edit(null, group.id == null ? null : Number(group.id))">添加到本章</button>
              </header>
              <div v-show="!isGroupCollapsed(group)" :id="`materials-group-${group.id ?? 'common'}`" class="materials-group-body">
                <div class="materials-columns" aria-hidden="true">
                  <span>内容</span><span>类型</span><span>对谁可见</span><span>操作</span>
                </div>
                <ul class="material-list">
                  <li v-for="row in group.materials" :key="row.id" class="material-row">
                    <div class="material-copy">
                      <h3>{{ row.title }}<span v-if="row.status !== 'published'" class="ta-badge is-warn">草稿</span></h3>
                      <p v-if="row.description">{{ row.description }}</p>
                      <p class="meta">{{ row.source === 'external' ? '官网链接' : (row.filename || '待上传文件') }} {{ size(row.size_bytes) }} · 版本 {{ row.version }}</p>
                    </div>
                    <span class="material-type">{{ materialTypeLabel(row.category) }}</span>
                    <span class="scope-cell"><span class="ta-badge is-green">课程共享</span><span class="scope-detail">整门课程</span></span>
                    <div class="actions">
                      <a v-if="row.source === 'external'" :href="row.external_url" target="_blank" rel="noopener noreferrer" class="ta-link">打开官网</a>
                      <template v-else>
                        <button v-if="row.previewable" type="button" class="ta-link" @click="access(row, true)">预览</button>
                        <button type="button" class="ta-link" :disabled="!row.filename" @click="access(row)">下载</button>
                      </template>
                      <button v-if="canEdit" type="button" class="ta-link" @click="edit(row)">编辑</button>
                      <button v-if="canEdit" type="button" class="ta-link is-danger" @click="removing = row">移除</button>
                    </div>
                  </li>
                </ul>
                <ul v-if="group.activities.length" class="activities material-activity-list">
                  <li v-for="row in group.activities" :key="row.id" class="activity-row">
                    <div class="activity-copy">
                      <button type="button" class="activity-title" @click="goActivity(row)">{{ row.title }}</button>
                      <span v-if="row.status !== 'published'" class="ta-badge is-warn">草稿</span>
                      <p class="meta">班级学习活动</p>
                    </div>
                    <span class="material-type">班级活动</span>
                    <span class="scope-cell"><span class="ta-badge is-info">本班活动</span><span class="scope-detail">{{ offeringScopeLabel }}</span></span>
                    <div class="actions activity-actions">
                      <button type="button" class="ta-link" @click="goActivity(row)">查看</button>
                      <button v-if="canLink" type="button" class="ta-link is-danger" :aria-label="`移除 ${row.title} 的关联`" @click="askUnlink(row)">移除关联</button>
                    </div>
                  </li>
                </ul>
              </div>
            </template>
            <div v-else class="materials-group-head is-empty-row">
              <div class="materials-empty-title">
                <AppIcon name="chevron-right" :size="16" />
                <span class="group-title">{{ group.title }}</span>
                <span class="empty-copy">{{ emptyGroupText(group) }}</span>
              </div>
              <div class="materials-empty-actions">
                <span class="group-count">{{ group.totalMaterials ? `共 ${group.totalMaterials} 份资料` : '0 份资料' }}</span>
                <button v-if="canEdit" type="button" class="ta-link group-add" @click="edit(null, group.id == null ? null : Number(group.id))">添加资料</button>
              </div>
            </div>
          </section>

          <div v-if="total > pageSize" class="pagination">
            <button type="button" class="ta-btn ta-btn-sm" :disabled="page === 1" @click="page--; load()">上一页</button>
            <span>第 {{ page }} 页 · {{ total }} 份资料</span>
            <button type="button" class="ta-btn ta-btn-sm" :disabled="page * pageSize >= total" @click="page++; load()">下一页</button>
          </div>

          <section v-if="canLink" class="link-panel" :class="{ 'is-open': linkPanelOpen }">
            <div class="link-panel-head">
              <div>
                <h2>关联本班学习活动</h2>
                <p class="notice link-description">将已有的本班作业、考试或实验放到对应章节，方便学生在课程资料中找到。学生只能看到已发布且对自己开放的活动。</p>
              </div>
              <button type="button" class="ta-btn ta-btn-sm" :aria-expanded="linkPanelOpen" @click="linkPanelOpen = !linkPanelOpen">{{ linkPanelOpen ? '收起' : '关联活动' }}</button>
            </div>
            <form v-show="linkPanelOpen" class="link-form" @submit.prevent="addLink">
              <label>章节<select v-model="linkForm.chapter_id" required><option value="" disabled>选择章节</option><option v-for="chapter in chapters" :key="chapter.id" :value="chapter.id">{{ chapter.title }}</option></select></label>
              <label>活动类型<select v-model="linkForm.target_type" @change="linkForm.target_id = ''"><option value="assignment">作业</option><option value="exam">考试</option><option value="lesson">课程实验</option><option value="module">独立实验</option></select></label>
              <label>本班活动<select v-model="linkForm.target_id" required><option value="" disabled>{{ filteredOptions.length ? '选择已有活动' : '暂无可关联的活动' }}</option><option v-for="target in filteredOptions" :key="target.target_id" :value="target.target_id">{{ target.title }}{{ target.status === 'published' ? '' : '（草稿）' }}</option></select></label>
              <button type="submit" class="ta-btn ta-btn-primary" :disabled="busy || !linkForm.target_id">关联活动</button>
            </form>
            <p class="notice">关联不会创建或发布活动；移除关联也不会删除原活动。实验需先安排到本班。</p>
          </section>
        </template>
      </template>

      <!-- ── Workspace 视图（学生 S06 / 管理员 AD31）：课程共享文件与本班活动分列 ── -->
      <template v-else>
        <h2 v-if="embedded" class="ws-sr-only">课程资料</h2>
        <header v-if="!embedded" class="ws-page-head page-heading materials-ws-head">
          <div>
            <h1 class="ws-page-title">课程资料</h1>
            <p class="ws-page-sub">
              {{ isAdmin ? '课程文件跨班共享，教学活动限定于所选班级。' : '按章节查看课件、Notebook、软件与视频，以及本班的学习活动。' }}
            </p>
          </div>
          <div v-if="canLink || canEdit" class="ws-page-actions">
            <button v-if="canLink" type="button" class="ws-btn link-panel-toggle" :aria-expanded="linkPanelOpen" @click="linkPanelOpen = !linkPanelOpen">关联本班活动</button>
            <button v-if="canEdit" type="button" class="ws-btn ws-btn-primary add-material-btn" @click="edit()">
              <AppIcon name="plus" :size="15" aria-hidden="true" />上传资料
            </button>
          </div>
        </header>
        <div v-else-if="canLink || canEdit" class="materials-ws-embedded-bar">
          <p v-if="selectedOffering" class="materials-ws-meta" aria-label="当前教学班">
            <span class="meta-class-name">{{ offeringScopeFullLabel }}</span>
            <template v-if="selectedOffering.term_name"><span aria-hidden="true">/</span><span>{{ selectedOffering.term_name }}</span></template>
            <span aria-hidden="true">/</span>
            <span>{{ offeringStatusText }}</span>
          </p>
          <div class="ws-page-actions">
            <button v-if="canLink" type="button" class="ws-btn link-panel-toggle" :aria-expanded="linkPanelOpen" @click="linkPanelOpen = !linkPanelOpen">关联本班活动</button>
            <button v-if="canEdit" type="button" class="ws-btn ws-btn-primary add-material-btn" @click="edit()">
              <AppIcon name="plus" :size="15" aria-hidden="true" />上传资料
            </button>
          </div>
        </div>

        <p v-if="!embedded && selectedOffering && isAdmin" class="materials-ws-meta" aria-label="当前教学班">
          <span class="meta-class-name">{{ offeringScopeFullLabel }}</span>
          <template v-if="selectedOffering.term_name"><span aria-hidden="true">·</span><span>{{ selectedOffering.term_name }}</span></template>
          <span aria-hidden="true">·</span>
          <span>管理员视图</span>
          <span aria-hidden="true">·</span>
          <span>{{ offeringStatusText }}</span>
        </p>

        <div class="filters materials-ws-filters" aria-label="资料筛选">
          <label v-if="!embedded" class="ws-filter-field">
            <span class="ws-sr-only">课程</span>
            <select v-model="selectedCourseId" class="ws-input ws-filter-select" aria-label="课程" :disabled="loading" @change="courseChanged">
              <option v-for="course in courses" :key="course.id" :value="String(course.id)">{{ course.title }}</option>
            </select>
          </label>
          <label v-if="showOfferingSelect" class="ws-filter-field">
            <span class="ws-sr-only">授课班级</span>
            <select v-model="selectedOfferingId" class="ws-input ws-filter-select" aria-label="授课班级" :disabled="loading || !offerings.length" @change="offeringChanged">
              <option v-if="!offerings.length" value="">共享课程内容</option>
              <option v-for="offering in offerings" :key="offering.id" :value="String(offering.id)">{{ offering.class_name }} · {{ offering.term_name }}</option>
            </select>
          </label>
          <label class="ws-filter-field">
            <span class="ws-sr-only">章节</span>
            <select v-model="chapterFilter" class="ws-input ws-filter-select" aria-label="章节筛选" :disabled="loading" @change="filterChanged">
              <option value="">全部章节</option>
              <option v-for="chapter in chapters" :key="chapter.id" :value="String(chapter.id)">{{ chapter.title }}</option>
            </select>
          </label>
          <label class="ws-filter-field">
            <span class="ws-sr-only">类型</span>
            <select v-model="typeFilter" class="ws-input ws-filter-select" aria-label="资料类型">
              <option value="all">全部类型</option>
              <option v-for="(label, key) in categories" :key="key" :value="key">{{ materialTypeLabel(key) }}</option>
            </select>
          </label>
          <form class="search materials-ws-search" @submit.prevent="filterChanged">
            <div class="ws-search-box">
              <AppIcon name="search" :size="15" aria-hidden="true" />
              <input v-model="search" type="search" maxlength="200" placeholder="搜索资料标题" aria-label="搜索资料" />
            </div>
            <button type="submit" class="ws-btn ws-btn-sm" :disabled="loading || !selectedCourseId">搜索</button>
          </form>
        </div>

        <p v-if="!canEdit && isAdmin && selectedCourseId" class="ws-alert notice materials-ws-notice">共享资料由课程负责人维护；你可以管理当前授课班级的活动关联。</p>
        <p v-if="actionError" role="alert" class="ws-alert is-danger error materials-ws-notice">{{ actionError }}</p>

        <div v-if="loading" class="ws-empty state" role="status" aria-busy="true">正在加载课程资料…</div>
        <div v-else-if="error" class="ws-empty state" role="alert">
          <p>{{ error }}</p>
          <button type="button" class="ws-btn ws-btn-sm" @click="selectedCourseId ? load() : init()">重试</button>
        </div>
        <div v-else-if="!courses.length" class="ws-empty state">暂无可访问的课程，请联系授课教师。</div>
        <template v-else>
          <section
            v-for="group in visibleGroups"
            :key="group.id ?? 'common'"
            class="chapter-section materials-ws-group"
            :class="{ 'is-empty': !groupHasContent(group), 'is-collapsed': isGroupCollapsed(group) }"
          >
            <template v-if="groupHasContent(group)">
              <header class="materials-ws-group-head">
                <button
                  type="button"
                  class="materials-ws-group-toggle"
                  :aria-expanded="!isGroupCollapsed(group)"
                  :aria-controls="`ws-materials-group-${group.id ?? 'common'}`"
                  @click="toggleGroup(group)"
                >
                  <AppIcon :name="isGroupCollapsed(group) ? 'chevron-right' : 'chevron-down'" :size="15" aria-hidden="true" />
                  <span class="group-title">{{ group.title }}</span>
                </button>
                <span class="group-count">{{ groupCountLabel(group) }}</span>
                <button v-if="canEdit" type="button" class="ws-link group-add" @click="edit(null, group.id == null ? null : Number(group.id))">添加到本章</button>
              </header>
              <div v-show="!isGroupCollapsed(group)" :id="`ws-materials-group-${group.id ?? 'common'}`" class="materials-ws-group-body">
                <div class="materials-ws-columns" aria-hidden="true">
                  <span>{{ isAdmin ? '内容' : '资料与活动' }}</span>
                  <span>类型</span>
                  <span>{{ isAdmin ? '可见范围' : '适用范围' }}</span>
                  <span>操作</span>
                </div>
                <ul class="material-list">
                  <li v-for="row in group.materials" :key="row.id" class="material-row">
                    <div class="material-copy">
                      <h3>
                        <span>{{ row.title }}</span>
                        <span v-if="row.status !== 'published'" class="ws-badge is-warning badge">草稿</span>
                      </h3>
                      <p v-if="row.description" class="material-desc">{{ row.description }}</p>
                      <p class="meta">{{ row.source === 'external' ? '官网链接' : (row.filename || '待上传文件') }} {{ size(row.size_bytes) }} · 版本 {{ row.version }}</p>
                    </div>
                    <span class="material-type">{{ materialTypeLabel(row.category) }}</span>
                    <span class="scope-cell">
                      <span class="ws-badge is-primary">课程共享</span>
                      <span v-if="isAdmin" class="scope-detail">整门课程</span>
                    </span>
                    <div class="actions">
                      <a v-if="row.source === 'external'" :href="row.external_url" target="_blank" rel="noopener noreferrer" class="ws-link">打开官网</a>
                      <template v-else>
                        <button v-if="row.previewable" type="button" class="ws-link" @click="access(row, true)">预览</button>
                        <button type="button" class="ws-link" :disabled="!row.filename" @click="access(row)">下载</button>
                      </template>
                      <button v-if="canEdit" type="button" class="ws-link" @click="edit(row)">编辑</button>
                      <button v-if="canEdit" type="button" class="ws-link is-danger" @click="removing = row">移除</button>
                    </div>
                  </li>
                </ul>
                <ul v-if="group.activities.length" class="activities material-activity-list">
                  <li v-for="row in group.activities" :key="row.id" class="activity-row">
                    <div class="activity-copy">
                      <button type="button" class="activity-title" @click="goActivity(row)">{{ row.title }}</button>
                      <span v-if="row.status !== 'published'" class="ws-badge is-warning badge">草稿</span>
                      <p class="meta">班级学习活动</p>
                    </div>
                    <span class="material-type">{{ activityTypeLabel(row) }}</span>
                    <span class="scope-cell">
                      <span class="ws-badge is-info">本班活动</span>
                      <span class="scope-detail">{{ offeringScopeFullLabel }}</span>
                    </span>
                    <div class="actions activity-actions">
                      <button type="button" class="ws-link" @click="goActivity(row)">{{ activityActionLabel(row) }}</button>
                      <button v-if="canLink" type="button" class="ws-link is-danger" :aria-label="`移除 ${row.title} 的关联`" @click="askUnlink(row)">移除关联</button>
                    </div>
                  </li>
                </ul>
              </div>
            </template>
            <div v-else class="materials-ws-group-head is-empty-row">
              <div class="materials-empty-title">
                <AppIcon name="chevron-right" :size="15" aria-hidden="true" />
                <span class="group-title">{{ group.title }}</span>
                <span class="empty-copy empty">{{ emptyGroupText(group) }}</span>
              </div>
              <div class="materials-empty-actions">
                <span class="group-count">{{ group.totalMaterials ? `共 ${group.totalMaterials} 份` : '0 份' }}</span>
                <button v-if="canEdit" type="button" class="ws-link group-add" @click="edit(null, group.id == null ? null : Number(group.id))">添加资料</button>
              </div>
            </div>
          </section>

          <div v-if="total > pageSize" class="pagination materials-ws-pagination">
            <button type="button" class="ws-btn ws-btn-sm" :disabled="page === 1" @click="page--; load()">上一页</button>
            <span>第 {{ page }} 页 · {{ total }} 份资料</span>
            <button type="button" class="ws-btn ws-btn-sm" :disabled="page * pageSize >= total" @click="page++; load()">下一页</button>
          </div>

          <section v-if="canLink" class="materials-ws-link-panel" :class="{ 'is-open': linkPanelOpen }">
            <div class="link-panel-head">
              <div>
                <h2 class="ws-section-title link-panel-title">关联本班活动</h2>
                <p class="ws-help link-description">将已有的本班作业、考试或实验放到对应章节，方便学生在课程资料中找到。学生只能看到已发布且对自己开放的活动。</p>
              </div>
              <button type="button" class="ws-btn ws-btn-sm" :aria-expanded="linkPanelOpen" @click="linkPanelOpen = !linkPanelOpen">{{ linkPanelOpen ? '收起' : '关联活动' }}</button>
            </div>
            <form v-show="linkPanelOpen" class="link-form materials-ws-link-form" @submit.prevent="addLink">
              <label class="ws-field"><span>章节</span><select v-model="linkForm.chapter_id" class="ws-input" required><option value="" disabled>选择章节</option><option v-for="chapter in chapters" :key="chapter.id" :value="chapter.id">{{ chapter.title }}</option></select></label>
              <label class="ws-field"><span>活动类型</span><select v-model="linkForm.target_type" class="ws-input" @change="linkForm.target_id = ''"><option value="assignment">作业</option><option value="exam">考试</option><option value="lesson">课程实验</option><option value="module">独立实验</option></select></label>
              <label class="ws-field"><span>本班活动</span><select v-model="linkForm.target_id" class="ws-input" required><option value="" disabled>{{ filteredOptions.length ? '选择已有活动' : '暂无可关联的活动' }}</option><option v-for="target in filteredOptions" :key="target.target_id" :value="target.target_id">{{ target.title }}{{ target.status === 'published' ? '' : '（草稿）' }}</option></select></label>
              <button type="submit" class="ws-btn ws-btn-primary" :disabled="busy || !linkForm.target_id">关联活动</button>
            </form>
            <p class="ws-help">关联不会创建或发布活动；移除关联也不会删除原活动。实验需先安排到本班。</p>
          </section>
        </template>
      </template>

      <MaterialEditor v-if="editing" ref="editor" :material="editorMaterial || newMaterialSeed" :chapters="chapters" :ordinary-max-bytes="ordinaryMaxBytes" :large-max-bytes="largeMaxBytes" :busy="busy" :progress="progress" :error="editorError" :check-create-url="checkCreateUrl" @checked-empty="clearCreateCheck" @save="save" @cancel="cancelEdit" @abort="controller?.abort()" />
      <ConfirmDialog v-if="removing" title="移除课程资料" message="资料将对所有授课班级不可见，文件不再提供下载。保留版本信息。" confirm-text="移除" danger :busy="busy" @confirm="archive" @cancel="removing = null" />
      <ConfirmDialog v-if="unlinkTarget" title="移除活动关联" :message="`仅解除「${unlinkTarget.title}」在本班课程资料中的展示，不会删除原作业、考试或实验任务，也不影响其他班级。`" confirm-text="移除关联" danger :busy="busy" @confirm="confirmUnlink" @cancel="closeUnlink" />
      <div v-if="preview" class="modal-backdrop preview-backdrop" @click.self="preview = null" @keydown.esc="preview = null"><section v-dialog-focus class="modal preview-modal" role="dialog" aria-modal="true" :aria-label="preview.title"><header class="modal-head preview-head"><h2>{{ preview.title }}</h2><button type="button" class="btn-ghost preview-close" @click="preview = null">关闭预览</button></header><video v-if="preview.content_type?.startsWith('video/')" :src="preview.url" controls preload="metadata"></video><iframe v-else :src="preview.url" :title="`${preview.title} PDF 预览`"></iframe><p class="notice preview-note">预览地址有效期 15 分钟；失效后请关闭并重新打开。</p></section></div>
    </div>
  </component>
</template>

<style scoped>
/* ── 旧版（学生 / 管理员复用）样式保持原样 ───────────────────────────── */
.materials-page { display: flex; flex-direction: column; gap: var(--space-5); min-width: 0; }
.page-heading { display: flex; align-items: flex-start; justify-content: space-between; gap: var(--space-3); }
h1 { margin: 0; font-size: var(--text-xl); } h2 { margin: 0 0 var(--space-3); font-size: var(--text-lg); } h3 { margin: 0; font-size: var(--text-base); overflow-wrap: anywhere; }
.page-heading p, .notice, .meta, .empty { color: var(--muted); font-size: var(--text-sm); }
.link-description { margin: 0 0 var(--space-3); }
.filters, .link-form { display: flex; flex-wrap: wrap; gap: var(--space-3); align-items: end; }
label { display: flex; flex-direction: column; gap: var(--space-1); min-width: 0; flex: 1 1 160px; font-size: var(--text-sm); }
input, select { min-width: 0; width: 100%; } .search { display: flex; flex: 1 1 220px; gap: var(--space-2); align-items: end; }
.chapter-section { background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius-lg); padding: var(--space-4); }
.material-list, .activities { list-style: none; margin: 0; padding: 0; }
.material-row { display: flex; justify-content: space-between; gap: var(--space-4); padding: var(--space-3) 0; border-bottom: 1px solid var(--border); }
.material-row:last-child { border-bottom: 0; } .material-copy { min-width: 0; flex: 1; } .material-copy p { margin: var(--space-1) 0; overflow-wrap: anywhere; }
.actions { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2); } .badge { margin-left: var(--space-2); font-size: var(--text-sm); color: var(--muted); }
.activities { display: flex; flex-wrap: wrap; gap: var(--space-2); margin-top: var(--space-3); } .activities li { display: flex; flex-wrap: wrap; gap: var(--space-1); }
.state { padding: var(--space-6); text-align: center; } .error { color: var(--danger); } .pagination { display: flex; justify-content: center; gap: var(--space-3); align-items: center; }
.preview-modal { width: min(960px, 94vw); max-width: 960px; } .preview-modal iframe, .preview-modal video { width: 100%; height: min(65vh, 650px); border: 0; } .preview-modal p { padding: 0 var(--space-3); }
@media (max-width: 640px) { .page-heading, .material-row { flex-direction: column; } .actions { width: 100%; } .chapter-section { padding: var(--space-3); } .pagination { flex-wrap: wrap; } }

/* ── A01 教师视图（仅 .materials-a01 作用域） ─────────────────────────── */
.materials-a01 { display: flex; flex-direction: column; gap: 0; min-width: 0; color: #222a29; }
.materials-a01 .materials-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 24px; margin: 0 0 12px; }
.materials-a01 .materials-head .ta-page-title { margin: 0; color: #202827; font: 600 32px/1.22 Georgia, "Noto Serif SC", "Source Han Serif SC", "Songti SC", SimSun, serif; letter-spacing: -0.015em; }
.materials-a01 .materials-sub { margin: 10px 0 0; color: #66706c; font-size: 14px; }
.materials-a01 .materials-actions, .materials-a01 .materials-embedded-actions { display: flex; flex-wrap: wrap; justify-content: flex-end; align-items: center; gap: 10px; margin: 0 0 16px; }
.materials-a01 .ta-btn { display: inline-flex; align-items: center; justify-content: center; gap: 6px; min-height: 37px; padding: 0 16px; border: 1px solid #cfd5cf; border-radius: 4px; background: #fff; color: #222a29; font-family: inherit; font-size: 14px; font-weight: 500; line-height: 1.2; text-decoration: none; white-space: nowrap; cursor: pointer; }
.materials-a01 .ta-btn:hover:not(:disabled) { border-color: #8f9e96; background: #f8f9f6; }
.materials-a01 .ta-btn-primary { border-color: #136548; background: #136548; color: #fff; }
.materials-a01 .ta-btn-primary:hover:not(:disabled) { border-color: #0e5239; background: #0e5239; }
.materials-a01 .ta-btn-sm { min-height: 34px; padding: 0 12px; font-size: 13px; }
.materials-a01 .ta-btn:disabled { opacity: .48; cursor: not-allowed; }
.materials-a01 .ta-link { padding: 0; border: 0; background: transparent; color: #136548; font-family: inherit; font-size: 13px; font-weight: 500; line-height: 1.5; text-decoration: none; cursor: pointer; }
.materials-a01 .ta-link:hover:not(:disabled) { text-decoration: underline; }
.materials-a01 .materials-class-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 8px; margin: 0 0 12px; color: #66706c; font-size: 13px; line-height: 1.6; }
.materials-a01 .meta-class-name { color: #202827; font-weight: 500; }
.materials-a01 .meta-dot { color: #a2aaa6; }

.materials-a01 .filters { display: flex; flex-wrap: wrap; gap: 10px 12px; align-items: flex-end; margin: 0 0 14px; }
.materials-a01 .filters > label { display: flex; flex-direction: column; gap: 5px; flex: 0 1 180px; min-width: 0; color: #66706c; font-size: 12px; font-weight: 400; }
.materials-a01 .filters select, .materials-a01 .filters input { width: 100%; min-width: 0; height: 38px; padding: 6px 10px; border: 1px solid #cfd5cf; border-radius: 4px; background-color: #fff; color: #222a29; font: inherit; font-size: 13px; }
.materials-a01 .filters select { padding-right: 26px; appearance: none; background-image: linear-gradient(45deg, transparent 50%, #53615c 50%), linear-gradient(135deg, #53615c 50%, transparent 50%); background-position: calc(100% - 15px) 16px, calc(100% - 10px) 16px; background-size: 5px 5px, 5px 5px; background-repeat: no-repeat; }
.materials-a01 .filters select:focus, .materials-a01 .filters input:focus { border-color: #136548; outline: none; box-shadow: 0 0 0 3px rgb(19 101 72 / 10%); }
.materials-a01 .filters .search { display: flex; flex: 1 1 260px; align-items: flex-end; gap: 8px; }
.materials-a01 .filters .search label { flex: 1 1 180px; display: flex; flex-direction: column; gap: 5px; min-width: 0; color: #66706c; font-size: 12px; }
.materials-a01 .filters .search .ta-btn { min-height: 38px; }

.materials-a01 .notice { margin: 0 0 12px; padding: 10px 12px; border-left: 2px solid #cfd5cf; background: #f7f7f3; color: #5f6b66; font-size: 13px; line-height: 1.65; }
.materials-a01 .materials-error { margin: 0 0 12px; padding: 12px 14px; font-size: 13px; }
.materials-a01 .ta-alert.is-danger { border-left: 3px solid #a23e33; background: #faeae6; color: #7a3028; }
.materials-a01 .state { padding: 26px 16px; border-top: 1px solid #e1e4df; color: #66706c; font-size: 14px; text-align: center; }
.materials-a01 .state.materials-error { display: flex; align-items: center; justify-content: center; flex-wrap: wrap; gap: 12px; }
.materials-a01 .state p { margin: 0; }

.materials-a01 .chapter-section.materials-group { margin: 0; padding: 0; border: 0; border-bottom: 1px solid #e1e4df; border-radius: 0; background: transparent; }
.materials-a01 .materials-group:first-of-type { border-top: 1px solid #cfd5cf; }
.materials-a01 .materials-group-head { display: flex; align-items: center; gap: 12px; min-height: 52px; padding: 4px 0; }
.materials-a01 .materials-group-toggle { display: inline-flex; align-items: center; gap: 8px; min-width: 0; padding: 8px 0; border: 0; background: transparent; color: #202827; font-family: inherit; text-align: left; cursor: pointer; }
.materials-a01 .materials-group-toggle:hover .group-title { color: #136548; }
.materials-a01 .group-title { color: #202827; font-size: 15px; font-weight: 500; line-height: 1.45; overflow-wrap: anywhere; }
.materials-a01 .group-scope { flex: none; padding: 1px 6px; border: 1px solid #e1e4df; border-radius: 3px; background: #fafaf8; color: #66706c; font-size: 12px; }
.materials-a01 .group-count { margin-left: auto; color: #66706c; font-size: 13px; white-space: nowrap; }
.materials-a01 .group-add { flex: none; margin-left: 12px; padding: 4px 0; border: 0; background: transparent; color: #136548; font-size: 13px; font-weight: 500; cursor: pointer; white-space: nowrap; }
.materials-a01 .group-add:hover { text-decoration: underline; }
.materials-a01 .is-empty-row { min-height: 46px; cursor: default; }
.materials-a01 .materials-empty-title { display: flex; align-items: center; gap: 8px; flex: 1; min-width: 0; flex-wrap: wrap; }
.materials-a01 .empty-copy { color: #66706c; font-size: 13px; margin-left: 4px; }
.materials-a01 .materials-empty-actions { display: flex; align-items: center; gap: 12px; flex: none; }
.materials-a01 .materials-empty-actions .group-count { margin-left: 0; }
.materials-a01 .materials-group-body { padding: 0 0 10px; }
.materials-a01 .materials-columns { display: grid; grid-template-columns: minmax(0, 1fr) 120px 200px 220px; align-items: center; gap: 12px; height: 42px; padding: 0 14px; border-top: 1px solid #e1e4df; border-bottom: 1px solid #cfd5cf; background: #f6f6f2; color: #37433f; font-size: 13px; font-weight: 500; }
.materials-a01 .materials-columns span:last-child { text-align: right; }
.materials-a01 .material-list, .materials-a01 .activities { list-style: none; margin: 0; padding: 0; }
.materials-a01 .material-row, .materials-a01 .activity-row { display: grid; grid-template-columns: minmax(0, 1fr) 120px 200px 220px; align-items: center; gap: 12px; min-height: 58px; padding: 10px 14px; border-bottom: 1px solid #e1e4df; }
.materials-a01 .activity-row { min-height: 54px; background: #fcfcfa; }
.materials-a01 .material-row:last-child, .materials-a01 .activity-row:last-child { border-bottom: 0; }
.materials-a01 .material-copy { min-width: 0; }
.materials-a01 .material-copy h3 { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin: 0; color: #202827; font-size: 15px; font-weight: 500; line-height: 1.45; overflow-wrap: anywhere; }
.materials-a01 .material-copy p { margin: 3px 0 0; color: #66706c; font-size: 12px; line-height: 1.5; overflow-wrap: anywhere; }
.materials-a01 .material-copy .meta { color: #68746f; }
.materials-a01 .material-type { color: #37433f; font-size: 14px; }
.materials-a01 .scope-cell { display: flex; flex-direction: column; align-items: flex-start; gap: 3px; min-width: 0; }
.materials-a01 .scope-detail { color: #66706c; font-size: 12px; overflow-wrap: anywhere; }
.materials-a01 .ta-badge { display: inline-flex; align-items: center; min-height: 22px; padding: 1px 7px; border-radius: 3px; background: #eef0ec; color: #46534f; font-size: 12px; font-weight: 500; white-space: nowrap; }
.materials-a01 .ta-badge.is-green { background: #e1ebe3; color: #136548; }
.materials-a01 .ta-badge.is-info { background: #edf3f8; color: #2e5f8f; }
.materials-a01 .ta-badge.is-warn { background: #fcf1df; color: #8a5417; }
.materials-a01 .material-row .actions, .materials-a01 .activity-row .actions { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 12px; }
.materials-a01 .actions .ta-link { padding: 4px 0; border: 0; background: transparent; color: #136548; font-size: 14px; font-weight: 500; text-decoration: none; white-space: nowrap; cursor: pointer; }
.materials-a01 .actions .ta-link:hover:not(:disabled) { text-decoration: underline; }
.materials-a01 .actions .ta-link:disabled { opacity: .45; cursor: not-allowed; }
.materials-a01 .actions .is-danger { color: #a23e33; }
.materials-a01 .activity-copy { min-width: 0; }
.materials-a01 .activity-title { padding: 0; border: 0; background: transparent; color: #202827; font-family: inherit; font-size: 15px; font-weight: 500; line-height: 1.45; text-align: left; cursor: pointer; overflow-wrap: anywhere; }
.materials-a01 .activity-title:hover { color: #136548; }
.materials-a01 .activity-copy .meta { margin: 3px 0 0; color: #66706c; font-size: 12px; }
.materials-a01 .activity-actions { justify-content: flex-end; }

.materials-a01 .pagination { display: flex; justify-content: flex-end; align-items: center; gap: 12px; padding: 16px 0 0; color: #66706c; font-size: 13px; }
.materials-a01 .link-panel { margin: 18px 0 0; padding: 16px; border: 1px solid #e1e4df; border-radius: 4px; background: #fafaf8; }
.materials-a01 .link-panel-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; margin-bottom: 12px; }
.materials-a01 .link-panel-head h2 { margin: 0 0 4px; color: #202827; font: 600 16px/1.4 Georgia, "Noto Serif SC", "SimSun", serif; }
.materials-a01 .link-panel .link-description { margin: 0; padding: 0; border: 0; background: transparent; color: #66706c; font-size: 13px; }
.materials-a01 .link-form { display: flex; flex-wrap: wrap; align-items: flex-end; gap: 12px; margin: 0 0 10px; }
.materials-a01 .link-form label { display: flex; flex-direction: column; gap: 5px; flex: 1 1 160px; min-width: 0; color: #66706c; font-size: 12px; }
.materials-a01 .link-form select { width: 100%; height: 38px; padding: 6px 10px; border: 1px solid #cfd5cf; border-radius: 4px; background: #fff; color: #222a29; font: inherit; font-size: 13px; }
.materials-a01 .link-form .ta-btn { min-height: 38px; }
.materials-a01 .link-panel > .notice { margin: 0; padding: 0; border: 0; background: transparent; font-size: 12px; }

@media (max-width: 900px) {
  .materials-a01 .materials-head { flex-direction: column; gap: 12px; }
  .materials-a01 .materials-head .ta-page-title { font-size: 27px; }
  .materials-a01 .materials-columns { display: none; }
  .materials-a01 .material-row, .materials-a01 .activity-row { grid-template-columns: minmax(0, 1fr); gap: 6px; padding: 12px 2px; }
  .materials-a01 .material-row .actions, .materials-a01 .activity-row .actions { justify-content: flex-start; }
  .materials-a01 .scope-cell { flex-direction: row; flex-wrap: wrap; align-items: center; gap: 6px; }
  .materials-a01 .materials-group-head { flex-wrap: wrap; gap: 4px 10px; }
  .materials-a01 .materials-empty-actions { margin-left: auto; }
  .materials-a01 .materials-embedded-actions { justify-content: flex-start; }
  .materials-a01 .materials-actions .ta-btn, .materials-a01 .materials-embedded-actions .ta-btn { min-height: 44px; }
  .materials-a01 .filters > label, .materials-a01 .filters .search { flex: 1 1 100%; }
  .materials-a01 .filters select, .materials-a01 .filters input { height: 44px; }
  .materials-a01 .pagination { flex-wrap: wrap; justify-content: center; }
}

/* ── Workspace 视图（学生 S06 / 管理员 AD31，仅 .materials-ws 作用域） ──── */
.materials-ws { display: flex; flex-direction: column; gap: 0; min-width: 0; color: var(--ws-ink, #222a29); }
.materials-ws-head { margin: 0 0 12px; }
.materials-ws-embedded-bar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px; margin: 0 0 14px; }
.materials-ws-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 8px; margin: 0 0 14px; color: var(--ws-muted, #596862); font-size: 13px; }
.materials-ws-meta .meta-class-name { color: var(--ws-ink, #222a29); font-weight: 500; }
.materials-ws-filters { display: flex; flex-wrap: wrap; align-items: center; gap: 10px 12px; margin: 0 0 18px; }
.materials-ws-filters .ws-filter-field { display: block; flex: 0 1 176px; min-width: 130px; }
.materials-ws-filters .ws-filter-select { height: 40px; min-height: 40px; padding: 6px 10px; font-size: 13px; }
.materials-ws-search { display: flex; align-items: center; gap: 8px; margin-left: auto; flex: 0 1 300px; min-width: 220px; }
.materials-ws-search .ws-search-box { display: flex; align-items: center; gap: 8px; flex: 1; min-width: 0; height: 40px; padding: 0 12px; border: 1px solid var(--ws-border-strong, #cfd5cf); border-radius: var(--ws-radius, 4px); background: var(--ws-canvas, #ffffff); color: var(--ws-muted, #596862); }
.materials-ws-search .ws-search-box:focus-within { border-color: var(--ws-primary, #136548); box-shadow: 0 0 0 3px rgb(19 101 72 / 12%); }
.materials-ws-search input { flex: 1; min-width: 0; height: 36px; border: 0; outline: 0; background: transparent; color: var(--ws-ink, #222a29); font: inherit; font-size: 13px; }
.materials-ws-search .ws-btn { height: 40px; min-height: 40px; }
.materials-ws-notice { margin: 0 0 14px; }
.materials-ws .state { min-height: 160px; border-top: 1px solid var(--ws-border, #e1e4df); }
.materials-ws .chapter-section.materials-ws-group { margin: 0; padding: 0; border: 0; border-bottom: 1px solid var(--ws-border, #e1e4df); border-radius: 0; background: transparent; }
.materials-ws .materials-ws-group:first-of-type { border-top: 1px solid var(--ws-border, #e1e4df); }
.materials-ws-group-head { display: flex; align-items: center; gap: 12px; min-height: 52px; padding: 4px 0; }
.materials-ws-group-toggle { display: inline-flex; align-items: center; gap: 8px; min-width: 0; padding: 8px 0; border: 0; background: transparent; color: var(--ws-ink, #222a29); font: inherit; text-align: left; cursor: pointer; }
.materials-ws-group-toggle:hover .group-title { color: var(--ws-primary, #136548); }
.materials-ws .group-title { color: var(--ws-ink, #222a29); font-size: 15px; font-weight: 600; line-height: 1.45; overflow-wrap: anywhere; }
.materials-ws .group-count { margin-left: auto; color: var(--ws-muted, #596862); font-size: 13px; white-space: nowrap; font-variant-numeric: tabular-nums; }
.materials-ws .group-add { flex: none; margin-left: 12px; font-size: 13px; white-space: nowrap; }
.materials-ws .is-empty-row { min-height: 48px; }
.materials-ws .materials-empty-title { display: flex; align-items: center; gap: 8px; flex: 1; min-width: 0; flex-wrap: wrap; color: var(--ws-muted, #596862); }
.materials-ws .empty-copy { color: var(--ws-muted, #596862); font-size: 13px; margin: 0 0 0 4px; }
.materials-ws .materials-empty-actions { display: flex; align-items: center; gap: 12px; flex: none; }
.materials-ws-group-body { padding: 0 0 12px; }
.materials-ws-columns { display: grid; grid-template-columns: minmax(0, 1fr) 120px 210px 200px; align-items: center; gap: 12px; height: 42px; padding: 0 14px; border-top: 1px solid var(--ws-border, #e1e4df); border-bottom: 1px solid var(--ws-border, #e1e4df); background: var(--ws-surface-subtle, #f6f6f2); color: var(--ws-muted, #596862); font-size: 13px; font-weight: 500; }
.materials-ws-columns span:last-child { text-align: right; }
.materials-ws .material-list, .materials-ws .activities { list-style: none; margin: 0; padding: 0; display: block; }
.materials-ws .material-row, .materials-ws .activity-row { display: grid; grid-template-columns: minmax(0, 1fr) 120px 210px 200px; align-items: center; gap: 12px; min-height: 58px; padding: 10px 14px; border-bottom: 1px solid var(--ws-border, #e1e4df); }
.materials-ws .activity-row { min-height: 54px; background: #fcfcfa; }
.materials-ws .material-row:last-child, .materials-ws .activity-row:last-child { border-bottom: 0; }
.materials-ws .material-copy, .materials-ws .activity-copy { min-width: 0; }
.materials-ws .material-copy h3 { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin: 0; font-size: 14.5px; font-weight: 600; color: var(--ws-ink, #222a29); overflow-wrap: anywhere; }
.materials-ws .material-copy p, .materials-ws .activity-copy .meta { margin: 3px 0 0; color: var(--ws-muted, #596862); font-size: 12px; line-height: 1.5; overflow-wrap: anywhere; }
.materials-ws .activity-title { padding: 0; border: 0; background: transparent; color: var(--ws-ink, #222a29); font: inherit; font-size: 14.5px; font-weight: 600; text-align: left; cursor: pointer; overflow-wrap: anywhere; }
.materials-ws .activity-title:hover { color: var(--ws-primary, #136548); }
.materials-ws .material-type { color: var(--ws-ink, #222a29); font-size: 14px; }
.materials-ws .scope-cell { display: flex; flex-direction: column; align-items: flex-start; gap: 3px; min-width: 0; }
.materials-ws .scope-detail { color: var(--ws-muted, #596862); font-size: 12px; overflow-wrap: anywhere; }
.materials-ws .badge { margin-left: 0; }
.materials-ws .actions { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 14px; }
.materials-ws .actions .ws-link { font-size: 14px; white-space: nowrap; }
.materials-ws .actions .ws-link:disabled { opacity: 0.45; cursor: not-allowed; }
.materials-ws .actions .is-danger { color: var(--ws-danger, #a23e33); }
.materials-ws .actions .is-danger:hover:not(:disabled) { color: var(--ws-danger-hover, #873229); }
.materials-ws-pagination { display: flex; justify-content: flex-end; align-items: center; gap: 12px; padding: 16px 0 0; color: var(--ws-muted, #596862); font-size: 13px; }
.materials-ws-link-panel { margin: 22px 0 0; padding: 18px 0 0; border-top: 1px solid var(--ws-border, #e1e4df); }
.materials-ws-link-panel .link-panel-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; margin-bottom: 12px; }
.materials-ws-link-panel .link-panel-title { font-size: 16px; margin: 0 0 4px; }
.materials-ws-link-form { display: flex; flex-wrap: wrap; align-items: flex-end; gap: 12px; margin: 0 0 12px; padding: 16px; border: 1px solid var(--ws-border, #e1e4df); border-radius: var(--ws-radius, 4px); background: var(--ws-surface-subtle, #f6f6f2); }
.materials-ws-link-form .ws-field { flex: 1 1 180px; min-width: 150px; }
.materials-ws-link-form select { height: 40px; min-height: 40px; font-size: 13px; }
.materials-ws-link-form .ws-btn { height: 40px; min-height: 40px; }
.preview-backdrop { position: fixed; inset: 0; z-index: 1050; display: flex; align-items: center; justify-content: center; padding: 12px; background: rgb(23 34 30 / 42%); }
.preview-modal { background: #ffffff; border: 1px solid #e1e4df; border-radius: 8px; overflow: hidden; box-shadow: 0 24px 68px rgb(16 33 26 / 22%); }
.preview-head { display: flex; align-items: center; justify-content: space-between; gap: 16px; padding: 16px 20px; border-bottom: 1px solid #eef0ec; }
.preview-head h2 { margin: 0; font-size: 18px; }
.preview-note { padding: 10px 20px; margin: 0; border-top: 1px solid #eef0ec; background: #fafaf8; }
@media (max-width: 900px) {
  .materials-ws-filters .ws-filter-field, .materials-ws-search { flex: 1 1 100%; margin-left: 0; }
  .materials-ws-columns { display: none; }
  .materials-ws .material-row, .materials-ws .activity-row { grid-template-columns: minmax(0, 1fr); gap: 6px; padding: 12px 2px; }
  .materials-ws .actions { justify-content: flex-start; }
  .materials-ws .scope-cell { flex-direction: row; flex-wrap: wrap; align-items: center; gap: 6px; }
  .materials-ws-group-head { flex-wrap: wrap; gap: 4px 10px; }
  .materials-ws .materials-empty-actions { margin-left: auto; }
  .materials-ws-pagination { flex-wrap: wrap; justify-content: center; }
}
</style>
