<script setup>
// 课程管理（A01）：页签状态 + 细线表格 + 发布/归档确认。
// 业务逻辑与 API 不变：真实课程列表、搜索/筛选/排序/分页、发布、归档、删除与创建。

import { ref, computed, nextTick, onMounted, onBeforeUnmount, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import CourseCreateModal from '../../components/teacher/CourseCreateModal.vue'
import TeacherPagination from '../../components/teacher/TeacherPagination.vue'
import TeacherActionMenu from '../../components/teacher/ui/TeacherActionMenu.vue'
import TeacherDialog from '../../components/teacher/ui/TeacherDialog.vue'
import { coursesAPI } from '../../api/courses.js'
import { academicsAPI } from '../../api/academics.js'
import { useAppStore } from '../../stores/app.js'
import { coursePublishMissingMessage } from '../../utils/coursePublish.js'
import { createLatestRequestGuard } from '../../utils/latestRequest.js'

const route = useRoute()
const router = useRouter()
const app = useAppStore()
const courses = ref([])
const terms = ref([])
const total = ref(0)
const page = ref(1)
const pageSize = 10
const loading = ref(true)
const loadError = ref('')
const showCreate = ref(false)
let createOpener = null
function openCreate(event) {
  createOpener = event.currentTarget
  showCreate.value = true
}
async function closeCreate() {
  const opener = createOpener
  createOpener = null
  showCreate.value = false
  await nextTick()
  if (opener?.isConnected) opener.focus()
}
const requests = createLatestRequestGuard()
const publishing = ref(new Set())
let queryTimer
let disposed = false

const TABS = [
  { value: 'all', label: '全部课程' },
  { value: 'published', label: '已发布' },
  { value: 'draft', label: '草稿' },
  { value: 'archived', label: '已归档' },
]
const STATUS_VALUES = ['all', 'published', 'draft', 'archived']

const query = ref('')
const statusFilter = ref('all')
const termFilter = ref('all')
const sortOrder = ref('updated')

const confirmAction = ref(null)
const actionBusy = ref(false)
const actionError = ref('')

const rolePrefix = computed(() => (route.path?.startsWith('/admin') ? '/admin' : '/teacher'))
const isAdmin = computed(() => rolePrefix.value === '/admin')
const pageCount = computed(() => Math.max(1, Math.ceil(total.value / pageSize)))
const hasActiveFilters = computed(() => Boolean(query.value.trim()) || statusFilter.value !== 'all' || termFilter.value !== 'all')
const managePath = (course) => `${rolePrefix.value}/courses/${course.id}/manage`

const courseStatus = (course) => course.status || 'draft'
const courseLabel = (status) => ({ published: '已发布', draft: '草稿', archived: '已归档' })[status] || status
const isReadOnlyCourse = (course) => Boolean(course.read_only)
const canManageCourse = (course) => course.can_manage !== false
const canWriteCourse = (course) => canManageCourse(course) && course.can_write !== false && !isReadOnlyCourse(course)

function courseCode(course) {
  return course.code || `课程 #${course.id}`
}

function ownerText(course) {
  return course.teacher_name
    || course.owner_name
    || course.teacher?.real_name
    || course.owner?.real_name
    || course.teacher?.name
    || course.owner?.name
    || '未提供'
}

function courseOfferingText(course) {
  const term = course.academic_term?.name || course.term_name || ''
  const names = (course.course_offerings || [])
    .map(item => item.class_name || item.name || '')
    .map(name => (term && name.startsWith(term)) ? name.slice(term.length).trim() : name)
    .filter(Boolean)
  return names.length ? names.join('、') : '未安排'
}

function chapterCount(course) {
  return Number(course.chapter_count) || 0
}

function lessonCount(course) {
  return Number(course.lesson_count) || 0
}

function primaryActionLabel(course) {
  if (!canManageCourse(course) || isReadOnlyCourse(course)) return '查看'
  if (courseStatus(course) === 'draft') return '继续编辑'
  return courseStatus(course) === 'published' ? '管理' : '查看'
}

function canQuickPublish(course) {
  return courseStatus(course) === 'draft' && canWriteCourse(course)
}

function courseMenuItems(course) {
  const items = [
    { key: 'settings', label: '课程设置' },
    { key: 'materials', label: '课程资料' },
  ]
  if (courseStatus(course) === 'draft') {
    items.push({ key: 'publish', label: '发布课程', dividerBefore: true, disabled: !canWriteCourse(course) })
  }
  if (courseStatus(course) === 'published') {
    items.push({ key: 'archive', label: '归档课程', dividerBefore: true, disabled: !canWriteCourse(course) })
  }
  if (courseStatus(course) === 'archived') {
    items.push({ key: 'restore', label: '恢复为草稿', dividerBefore: true, disabled: !canWriteCourse(course) })
  }
  if (canManageCourse(course)) {
    items.push({ key: 'delete', label: '删除课程', danger: true, dividerBefore: true, disabled: isReadOnlyCourse(course) })
  }
  return items
}

function readInitialQuery() {
  const params = route.query || {}
  statusFilter.value = STATUS_VALUES.includes(String(params.status)) && params.status !== 'all' ? String(params.status) : 'all'
  termFilter.value = /^\d+$/.test(String(params.term ?? '')) ? String(params.term) : 'all'
  sortOrder.value = params.sort === 'title' ? 'title' : 'updated'
  const requestedPage = Number(params.page)
  page.value = Number.isInteger(requestedPage) && requestedPage > 0 ? requestedPage : 1
  query.value = typeof params.q === 'string' ? params.q : ''
}

function syncUrl() {
  const next = { ...(route.query || {}) }
  for (const key of ['status', 'term', 'sort', 'page', 'q']) delete next[key]
  if (statusFilter.value !== 'all') next.status = statusFilter.value
  if (termFilter.value !== 'all') next.term = String(termFilter.value)
  if (sortOrder.value !== 'updated') next.sort = sortOrder.value
  if (page.value > 1) next.page = String(page.value)
  if (query.value.trim()) next.q = query.value.trim()
  const normalized = (value) => JSON.stringify(Object.keys(value).sort().map(key => [key, value[key]]))
  if (normalized(next) === normalized(route.query || {})) return
  Promise.resolve(router.replace({ path: route.path, query: next })).catch(() => {})
}

function resetPage() {
  page.value = 1
  fetchCourses()
}

function goToPage(next) {
  if (next === page.value) return
  page.value = next
  fetchCourses()
}

function selectStatus(status) {
  if (statusFilter.value === status) return
  statusFilter.value = status
  resetPage()
}

function clearFilters() {
  query.value = ''
  statusFilter.value = 'all'
  termFilter.value = 'all'
  resetPage()
}

async function fetchCourses() {
  clearTimeout(queryTimer)
  const token = requests.begin()
  loading.value = true
  loadError.value = ''
  try {
    const res = await coursesAPI.list({
      page: page.value, page_size: pageSize,
      q: query.value.trim() || undefined,
      status_filter: statusFilter.value === 'all' ? undefined : statusFilter.value,
      academic_term_id: termFilter.value === 'all' ? undefined : Number(termFilter.value),
      sort_by: sortOrder.value,
    })
    if (!requests.isLatest(token)) return
    total.value = res.data.total || 0
    // 筛选草稿时，发布/删除可能移走末页最后一项。
    if (page.value > pageCount.value) {
      page.value = pageCount.value
      return fetchCourses()
    }
    courses.value = res.data.items || []
    syncUrl()
  } catch {
    if (!requests.isLatest(token)) return
    loadError.value = '课程暂时无法加载，请稍后重试。'
    app.showToast('加载失败', 'error')
  } finally {
    if (requests.isLatest(token)) loading.value = false
  }
}

function handleCourseCreated(course, destination = 'chapters') {
  showCreate.value = false
  if (!course?.id) {
    fetchCourses()
    return
  }
  if (destination === 'dismiss') {
    fetchCourses()
    return
  }
  if (destination === 'offering') {
    router.push(`${rolePrefix.value}/offerings?course_id=${course.id}`)
    return
  }
  if (destination === 'existing') {
    const offering = Array.isArray(course.course_offerings) ? course.course_offerings[0] : null
    if (offering?.id) {
      router.push(`${managePath(course)}?offering_id=${offering.id}`)
      return
    }
  }
  router.push(managePath(course))
}

function goManage(course, tab) {
  const base = managePath(course)
  router.push(tab ? `${base}?tab=${tab}` : base)
}

function publishBlockReason(course) {
  if (!canManageCourse(course)) return '你无权管理该课程。'
  if (isReadOnlyCourse(course)) return '所属学期已关闭，当前课程为只读。'
  if (course.can_write === false) return '当前账号对该课程没有写入权限。'
  return ''
}

function requestPublish(course) {
  if (publishing.value.has(course.id) || actionBusy.value) return
  const blocked = publishBlockReason(course)
  if (blocked) { app.showToast(blocked, 'error'); return }
  const missingMessage = coursePublishMissingMessage(course)
  if (missingMessage) {
    app.showToast(missingMessage, 'error')
    return
  }
  actionError.value = ''
  confirmAction.value = {
    type: 'publish',
    course,
    title: '发布课程',
    confirmText: '确认发布',
    danger: false,
    message: `发布后，教学班学生可以看到“${course.title}”（${courseCode(course)}）的课程内容。发布前请确认章节、课时与教学安排已就绪。`,
  }
}

function requestArchive(course) {
  if (actionBusy.value) return
  if (!canWriteCourse(course)) { app.showToast(isReadOnlyCourse(course) ? '所属学期已关闭，当前课程为只读。' : '你无权归档该课程。', 'error'); return }
  actionError.value = ''
  confirmAction.value = {
    type: 'archive',
    course,
    title: '归档课程',
    confirmText: '归档课程',
    danger: true,
    message: `归档“${course.title}”（${courseCode(course)}）后，课程将不再出现在进行中的开放范围，已有成绩快照与历史保留。归档前请核对进行中的任务与教学班。`,
  }
}

function requestDelete(course) {
  if (actionBusy.value) return
  if (!canManageCourse(course) || isReadOnlyCourse(course)) { app.showToast('当前课程不可删除。', 'error'); return }
  actionError.value = ''
  confirmAction.value = {
    type: 'delete',
    course,
    title: '删除课程',
    confirmText: '确认删除',
    danger: true,
    message: `“删除”会将“${course.title}”（${courseCode(course)}）归档为已归档状态：归档后学生不可见，已有成绩快照与历史保留；可在课程管理的「已归档」列表中查看，并随时恢复为草稿。`,
  }
}

function onCourseMenu(course, item) {
  if (item.disabled) return
  switch (item.key) {
    case 'settings': goManage(course, 'settings'); break
    case 'materials': goManage(course, 'materials'); break
    case 'publish': requestPublish(course); break
    case 'archive': requestArchive(course); break
    case 'restore': restoreCourse(course); break
    case 'delete': requestDelete(course); break
    default: break
  }
}

async function restoreCourse(course) {
  if (actionBusy.value || publishing.value.has(course.id)) return
  if (!canWriteCourse(course)) { app.showToast('当前账号无法恢复该课程。', 'error'); return }
  publishing.value.add(course.id)
  try {
    await coursesAPI.update(course.id, { status: 'draft' })
    if (disposed) return
    app.showToast('课程已恢复为草稿', 'success')
    await fetchCourses()
  } catch (err) {
    if (!disposed) app.showToast(err.response?.data?.detail?.message || '操作失败', 'error')
  } finally {
    publishing.value.delete(course.id)
  }
}

async function executeConfirmed() {
  const action = confirmAction.value
  if (!action || actionBusy.value) return
  const { type, course } = action
  if (type === 'publish' && publishing.value.has(course.id)) return
  actionBusy.value = true
  actionError.value = ''
  if (type === 'publish') publishing.value.add(course.id)
  if (type === 'delete') publishing.value.add(course.id)
  try {
    let toastMessage = ''
    if (type === 'publish') {
      await coursesAPI.update(course.id, { status: 'published' })
      toastMessage = '已发布'
    } else if (type === 'archive') {
      await coursesAPI.update(course.id, { status: 'archived' })
      toastMessage = '课程已归档'
    } else if (type === 'delete') {
      await coursesAPI.delete(course.id)
      toastMessage = '课程已删除'
    }
    if (disposed) return
    confirmAction.value = null
    app.showToast(toastMessage, 'success')
    await fetchCourses()
  } catch (err) {
    if (disposed) return
    const detail = err.response?.data?.detail
    const message = typeof detail === 'string' ? detail : detail?.message || '操作失败，请稍后重试'
    actionError.value = message
    app.showToast(message, 'error')
  } finally {
    if (type === 'publish' || type === 'delete') publishing.value.delete(course.id)
    actionBusy.value = false
  }
}

function closeConfirm() {
  if (actionBusy.value) return
  confirmAction.value = null
  actionError.value = ''
}

// 初始值在注册防抖监听前从 URL 恢复，避免把 URL 里的页码重置为第 1 页。
readInitialQuery()

watch(query, () => {
  // 输入即失效：防抖等待期间也不能显示上一条搜索结果的操作入口。
  requests.invalidate()
  loading.value = true
  page.value = 1
  clearTimeout(queryTimer)
  queryTimer = setTimeout(fetchCourses, 250)
}, { flush: 'sync' })

onMounted(async () => {
  fetchCourses()
  try {
    const res = await academicsAPI.listTerms({ page_size: 100 })
    if (!disposed) terms.value = res.data.items || []
  } catch { terms.value = [] }
})

onBeforeUnmount(() => {
  disposed = true
  clearTimeout(queryTimer)
  requests.invalidate()
})
</script>

<template>
  <AppLayout content-mode="list">
    <div class="course-page ta-page">
      <header class="ta-page-head course-head">
        <div>
          <h1 class="ta-page-title">课程管理</h1>
          <p class="course-sub">{{ isAdmin ? '全平台 · 课程内容可以在不同教学班复用。' : '课程内容可以在不同教学班复用。' }}</p>
        </div>
        <div class="ta-page-actions">
          <button type="button" class="ta-btn ta-btn-primary" @click="openCreate">
            <AppIcon name="plus" :size="15" />创建课程
          </button>
        </div>
      </header>

      <div class="course-tabs-row">
        <nav class="course-tabs ta-tabs" role="tablist" aria-label="课程状态">
          <button
            v-for="tab in TABS"
            :key="tab.value"
            type="button"
            role="tab"
            class="ta-tab course-tab"
            :class="{ 'is-active': statusFilter === tab.value }"
            :aria-selected="statusFilter === tab.value"
            :data-status="tab.value"
            @click="selectStatus(tab.value)"
          >{{ tab.label }}</button>
        </nav>
        <label class="course-search" :class="{ 'has-value': query }">
          <AppIcon name="search" :size="16" />
          <input
            v-model="query"
            type="search"
            placeholder="搜索课程或编号"
            aria-label="搜索课程名称或编号"
            autocomplete="off"
          />
          <button v-if="query" type="button" class="clear" aria-label="清空搜索" @click="query = ''">
            <AppIcon name="close" :size="14" />
          </button>
        </label>
      </div>

      <section class="course-table-section" aria-label="课程列表">
        <div class="course-toolbar ta-toolbar">
          <label class="filter-field">
            <span class="ta-muted">学期</span>
            <select v-model="termFilter" class="ta-input course-filter" aria-label="学期筛选" @change="resetPage">
              <option value="all">全部学期</option>
              <option v-for="term in terms" :key="term.id" :value="String(term.id)">{{ term.name }}</option>
            </select>
          </label>
          <label class="filter-field">
            <span class="ta-muted">排序</span>
            <select v-model="sortOrder" class="ta-input course-filter" aria-label="排序" @change="resetPage">
              <option value="updated">按最近更新排序</option>
              <option value="title">按课程名称排序</option>
            </select>
          </label>
          <button
            v-if="hasActiveFilters"
            type="button"
            class="ta-btn ta-btn-text ta-btn-sm course-clear"
            @click="clearFilters"
          >清除筛选</button>
        </div>

        <div v-if="loading" class="course-skeleton-list" aria-label="正在加载课程">
          <div v-for="i in 6" :key="i" class="course-skeleton"><span class="ta-skeleton"></span></div>
        </div>

        <div v-else-if="loadError" class="ta-alert is-danger course-error" role="alert">
          <span>{{ loadError }}</span>
          <button type="button" class="ta-btn ta-btn-sm" @click="fetchCourses">重试</button>
        </div>

        <div v-else-if="courses.length === 0" class="ta-empty course-empty">
          <div class="empty-mark"><AppIcon name="course" :size="22" /></div>
          <strong>{{ hasActiveFilters ? '暂无符合条件的课程' : '还没有课程' }}</strong>
          <p>{{ hasActiveFilters ? '调整筛选条件，或清除筛选后查看全部课程。' : '创建第一门课程，开始组织章节、课时与教学班。' }}</p>
          <div class="empty-actions">
            <button v-if="hasActiveFilters" type="button" class="ta-btn ta-btn-sm" @click="clearFilters">清除筛选</button>
            <button type="button" class="ta-btn ta-btn-primary ta-btn-sm" @click="openCreate">创建课程</button>
          </div>
        </div>

        <template v-else>
          <div class="ta-table-wrap">
            <table class="ta-table course-table">
              <colgroup>
                <col style="width: 30%" />
                <col style="width: 12%" />
                <col style="width: 19%" />
                <col style="width: 14%" />
                <col style="width: 9%" />
                <col style="width: 16%" />
              </colgroup>
              <thead>
                <tr>
                  <th scope="col">课程 / 编号</th>
                  <th scope="col">负责人</th>
                  <th scope="col">授课班级</th>
                  <th scope="col">章节与课时</th>
                  <th scope="col">状态</th>
                  <th scope="col" class="col-actions">操作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="course in courses" :key="course.id">
                  <td class="course-cell">
                    <button type="button" class="cell-main course-link" :title="course.title" @click="goManage(course)">{{ course.title }}</button>
                    <div class="cell-sub course-code">{{ courseCode(course) }}</div>
                  </td>
                  <td class="owner-cell">{{ ownerText(course) }}</td>
                  <td class="offering-cell" :title="courseOfferingText(course)">{{ courseOfferingText(course) }}</td>
                  <td class="counts-cell">
                    <span>{{ chapterCount(course) }} 章</span>
                    <span>{{ lessonCount(course) }} 课时</span>
                  </td>
                  <td class="status-cell"><span class="status-text" :class="`is-${courseStatus(course)}`">{{ courseLabel(courseStatus(course)) }}</span></td>
                  <td class="col-actions course-actions">
                    <button type="button" class="ta-link row-primary" @click="goManage(course)">{{ primaryActionLabel(course) }}</button>
                    <button
                      v-if="canQuickPublish(course)"
                      type="button"
                      class="ta-link row-publish"
                      :disabled="publishing.has(course.id) || actionBusy"
                      @click="requestPublish(course)"
                    >{{ publishing.has(course.id) ? '发布中…' : '发布' }}</button>
                    <TeacherActionMenu
                      :items="courseMenuItems(course)"
                      label="更多操作"
                      :disabled="actionBusy || publishing.has(course.id)"
                      @select="onCourseMenu(course, $event)"
                    />
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <TeacherPagination
            :current-page="page"
            :page-count="pageCount"
            :total="total"
            :page-size="pageSize"
            total-suffix="门课程"
            aria-label="课程列表分页"
            @change="goToPage"
          />
        </template>
      </section>

      <CourseCreateModal v-if="showCreate" :terms="terms" @close="closeCreate" @created="handleCourseCreated" />

      <TeacherDialog
        :model-value="Boolean(confirmAction)"
        :title="confirmAction?.title || '确认操作'"
        size="confirm"
        :busy="actionBusy"
        :close-on-backdrop="!actionBusy"
        @close="closeConfirm"
      >
        <template v-if="confirmAction">
          <p class="confirm-course">{{ confirmAction.course.title }} <span class="ta-muted">· {{ courseCode(confirmAction.course) }}</span></p>
          <p class="confirm-message">{{ confirmAction.message }}</p>
          <p v-if="actionError" class="ta-alert is-danger" role="alert">{{ actionError }}</p>
        </template>
        <template #footer>
          <button type="button" class="ta-btn ta-btn-ghost" data-autofocus :disabled="actionBusy" @click="closeConfirm">取消</button>
          <button
            type="button"
            class="ta-btn"
            :class="confirmAction?.danger ? 'ta-btn-danger' : 'ta-btn-primary'"
            :disabled="actionBusy"
            @click="executeConfirmed"
          >{{ actionBusy ? '处理中…' : (confirmAction?.confirmText || '确认') }}</button>
        </template>
      </TeacherDialog>
    </div>
  </AppLayout>
</template>

<style scoped>
.course-page { min-width: 0; color: #222a29; }
.course-head { margin-bottom: 8px; }
.course-sub { margin: 10px 0 0; color: #66706c; font-size: 14px; }
.course-head h1 { font: 600 32px/1.22 Georgia, "Noto Serif SC", "Source Han Serif SC", "Songti SC", SimSun, serif; letter-spacing: -0.015em; color: #202827; }

.course-tabs-row { display: flex; align-items: flex-end; justify-content: space-between; gap: 18px; border-bottom: 1px solid #cfd5cf; margin-top: 20px; }
.course-tabs { flex: 1; min-width: 0; gap: 30px; border-bottom: 0; overflow: visible; }
.course-tabs .course-tab { position: relative; display: inline-flex; align-items: center; min-height: 44px; padding: 0 1px 1px; border: 0; background: transparent; color: #34413e; font-size: 15px; cursor: pointer; white-space: nowrap; }
.course-tabs .course-tab:hover { color: #136548; }
.course-tabs .course-tab.is-active { color: #136548; font-weight: 600; }
.course-tabs .course-tab.is-active::after { content: ""; position: absolute; left: 0; right: 0; bottom: -1px; height: 3px; background: #136548; }
.course-search { display: flex; align-items: center; gap: 8px; width: 260px; max-width: 45%; height: 38px; margin-bottom: 3px; color: #66706c; }
.course-search input { flex: 1; min-width: 0; height: 36px; border: 0; background: transparent; color: #222a29; font: inherit; font-size: 14px; outline: none; text-align: right; }
.course-search input::placeholder { color: #66706c; }
.course-search:focus-within { box-shadow: inset 0 -1px 0 #136548; }
.course-search .clear { display: inline-grid; place-items: center; width: 26px; height: 26px; border: 0; border-radius: 4px; background: transparent; color: #66706c; cursor: pointer; }
.course-search .clear:hover { background: #f0f2ed; color: #136548; }

.course-toolbar { gap: 14px; margin: 14px 0 10px; }
.filter-field { display: inline-flex; align-items: center; gap: 8px; font-size: 13px; white-space: nowrap; }
.course-filter { width: 170px; min-height: 36px; height: 36px; padding: 5px 28px 5px 10px; border: 1px solid #cfd5cf; border-radius: 4px; background-color: #fff; color: #222a29; font-size: 13px; appearance: none; background-image: linear-gradient(45deg, transparent 50%, #53615c 50%), linear-gradient(135deg, #53615c 50%, transparent 50%); background-position: calc(100% - 16px) 15px, calc(100% - 11px) 15px; background-size: 5px 5px, 5px 5px; background-repeat: no-repeat; cursor: pointer; }
.course-filter:focus { border-color: #136548; outline: none; box-shadow: 0 0 0 3px rgb(19 101 72 / 10%); }
.course-clear { margin-left: auto; }

.course-table-section { min-width: 0; }
.course-table { table-layout: fixed; min-width: 840px; border-collapse: collapse; }
.course-table th { height: 42px; padding: 0 16px; border-bottom: 1px solid #cfd5cf; background: #f6f6f2; color: #37433f; font-size: 13px; font-weight: 500; text-align: left; white-space: nowrap; }
.course-table td { height: 58px; padding: 9px 16px; border-bottom: 1px solid #e1e4df; color: #222a29; font-size: 14px; vertical-align: middle; overflow-wrap: anywhere; }
.course-table tbody tr:hover { background: #fafaf7; }
.course-table .course-link { display: block; width: 100%; max-width: 100%; padding: 0; border: 0; background: transparent; color: #202827; font-family: inherit; font-size: 15px; font-weight: 500; line-height: 1.4; text-align: left; cursor: pointer; white-space: normal; overflow-wrap: anywhere; }
.course-table .course-link:hover { color: #136548; }
.cell-sub { margin-top: 2px; color: #66706c; font-size: 12px; line-height: 1.4; overflow-wrap: anywhere; }
.owner-cell { font-size: 14px; }
.offering-cell { font-size: 14px; }
.counts-cell { font-size: 13px; color: #37433f; font-variant-numeric: tabular-nums; white-space: nowrap; }
.counts-cell span + span { margin-left: 10px; }
.status-text { font-size: 14px; white-space: nowrap; }
.status-text.is-published { color: #136548; }
.status-text.is-draft { color: #9a5a16; }
.status-text.is-archived { color: #66706c; }
.course-table .col-actions { text-align: left; }
.course-actions { white-space: nowrap; }
.course-actions .ta-link { padding: 4px 0; border: 0; background: transparent; color: #136548; font-size: 14px; font-weight: 500; cursor: pointer; }
.course-actions .ta-link:hover:not(:disabled) { text-decoration: underline; }
.course-actions .ta-link:disabled { opacity: 0.5; cursor: not-allowed; }
.course-actions .row-publish { margin-left: 12px; }
.course-actions :deep(.ta-action-menu-anchor) { margin-left: 8px; vertical-align: middle; }
.course-actions :deep(.ta-icon-button) { width: 32px; height: 32px; }
.course-actions :deep(.ta-icon-button:hover) { background: #f0f2ed; color: #136548; }

.course-skeleton-list { border-top: 1px solid #cfd5cf; }
.course-skeleton { display: flex; align-items: center; height: 58px; padding: 0 16px; border-bottom: 1px solid #e1e4df; }
.course-skeleton .ta-skeleton { display: block; width: 45%; height: 14px; border-radius: 3px; background: #eef0ec; }
.course-error { display: flex; align-items: center; justify-content: space-between; gap: 14px; margin-top: 12px; }
.course-empty { border: 0; min-height: 280px; }
.course-empty .empty-mark { display: grid; place-items: center; width: 46px; height: 46px; border: 1px solid #e1e4df; border-radius: 50%; color: #66706c; }
.course-empty strong { font-size: 16px; font-weight: 600; color: #202827; }
.course-empty p { margin: 0; max-width: 420px; color: #66706c; font-size: 13px; }
.course-empty .empty-actions { display: flex; gap: 10px; flex-wrap: wrap; justify-content: center; margin-top: 6px; }

.confirm-course { margin: 0 0 10px; font-size: 15px; font-weight: 500; color: #202827; overflow-wrap: anywhere; }
.confirm-message { margin: 0; color: #37433f; font-size: 14px; line-height: 1.75; }
.confirm-message + .ta-alert { margin-top: 12px; }

@media (max-width: 720px) {
  .course-head { flex-direction: column; align-items: stretch; }
  .course-head .ta-page-actions { width: 100%; }
  .course-head .ta-page-actions .ta-btn { width: 100%; min-height: 44px; }
  .course-tabs-row { flex-wrap: wrap; align-items: stretch; }
  .course-tabs { flex: 1 1 100%; gap: 22px; overflow-x: auto; }
  .course-search { width: 100%; max-width: none; margin-bottom: 8px; }
  .course-search input { text-align: left; }
  .course-toolbar { gap: 10px; }
  .filter-field { flex: 1 1 100%; }
  .course-filter { flex: 1; width: auto; min-height: 44px; height: 44px; }
  .course-clear { margin-left: 0; }
}
</style>
