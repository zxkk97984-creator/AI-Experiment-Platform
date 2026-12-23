<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import WsSelect from '../../components/workspace/WsSelect.vue'
import WsActionMenu from '../../components/workspace/WsActionMenu.vue'
import WsDialog from '../../components/workspace/WsDialog.vue'
import WsPagination from '../../components/workspace/WsPagination.vue'
import { accountAPI, errorMessage } from '../../api/accountManagement.js'
import { usersAPI } from '../../api/users.js'
import { useAppStore } from '../../stores/app.js'
import { createLatestRequestGuard } from '../../utils/latestRequest.js'
import { statusBadge, ROLE_MAP, USER_STATUS_MAP } from '../../utils/status.js'

const route = useRoute()
const router = useRouter()
const app = useAppStore()

const VALID_ROLES = new Set(['', 'student', 'teacher', 'admin'])
const VALID_STATUSES = new Set(['', 'active', 'disabled'])

const users = ref([])
const selected = ref([])
const batchBusy = ref(false)
const loading = ref(true)
const loadFailed = ref(false)
const requests = createLatestRequestGuard()

const initialQuery = route?.query || {}
const pageSize = ref(20)
const page = ref(Math.max(1, Number.parseInt(String(initialQuery.page || '1'), 10) || 1))
const total = ref(0)
const filters = ref({
  query: typeof initialQuery.q === 'string' ? initialQuery.q : '',
  role: VALID_ROLES.has(String(initialQuery.role || '')) ? String(initialQuery.role || '') : '',
  status: VALID_STATUSES.has(String(initialQuery.status || '')) ? String(initialQuery.status || '') : '',
})
const roleCounts = reactive({ all: null, student: null, teacher: null, admin: null })
const mobileFiltersOpen = ref(false)

// Status toggle confirm dialog (AD05)
const statusDialogUser = ref(null)
const statusReason = ref('')
const statusBusy = ref(false)
const statusError = ref('')

let searchTimer
let disposed = false
let composing = false
let skipNextQueryWatch = false
let countToken = 0

const statusOptions = [
  { value: '', label: '全部状态' },
  { value: 'active', label: '正常' },
  { value: 'disabled', label: '已禁用' },
]

const hasExtraFilter = computed(() => Boolean(filters.value.query.trim()) || Boolean(filters.value.status))

const roleTabs = computed(() => [
  { value: '', label: '全部用户', count: !hasExtraFilter.value ? roleCounts.all : (filters.value.role === '' ? total.value : null) },
  { value: 'student', label: '学生', count: !hasExtraFilter.value ? roleCounts.student : (filters.value.role === 'student' ? total.value : null) },
  { value: 'teacher', label: '教师', count: !hasExtraFilter.value ? roleCounts.teacher : (filters.value.role === 'teacher' ? total.value : null) },
  { value: 'admin', label: '管理员', count: !hasExtraFilter.value ? roleCounts.admin : (filters.value.role === 'admin' ? total.value : null) },
])

const activeRoleLabel = computed(() => roleTabs.value.find(tab => tab.value === filters.value.role)?.label || '全部用户')
const pageStudents = computed(() => users.value.filter(u => u.role === 'student'))
const allPageStudentsSelected = computed(() => (
  pageStudents.value.length > 0 && pageStudents.value.every(u => selected.value.includes(u.id))
))
const somePageStudentsSelected = computed(() => (
  selected.value.length > 0 && !allPageStudentsSelected.value
))
const canResetAllMatching = computed(() => (
  !loading.value && !loadFailed.value && total.value > 0 && !batchBusy.value
  && (!filters.value.role || filters.value.role === 'student')
))
const pageCount = computed(() => Math.max(1, Math.ceil(total.value / pageSize.value)))

const subtitleText = computed(() => {
  const scope = hasExtraFilter.value || filters.value.role ? '当前筛选' : '全平台'
  if (loading.value && total.value === 0) return `${scope}  /  读取中…`
  if (loadFailed.value) return `${scope}  /  暂无法获取数量`
  return `${scope}  /  ${total.value} 名用户`
})

const isDisabling = computed(() => statusDialogUser.value?.status === 'active')
const statusDialogTitle = computed(() => {
  const u = statusDialogUser.value
  if (!u) return ''
  const name = u.real_name || u.username
  return isDisabling.value ? `确认禁用${name}的账号？` : `确认启用${name}的账号？`
})
const canConfirmStatus = computed(() => {
  if (!statusDialogUser.value || statusBusy.value) return false
  return isDisabling.value ? Boolean(statusReason.value.trim()) : true
})

function syncRouteQuery() {
  if (typeof router?.replace !== 'function') return
  const next = {}
  const q = filters.value.query.trim()
  if (q) next.q = q
  if (filters.value.role) next.role = filters.value.role
  if (filters.value.status) next.status = filters.value.status
  if (page.value > 1) next.page = String(page.value)
  const current = route?.query || {}
  const keys = ['q', 'role', 'status', 'page']
  const same = keys.every(key => String(current[key] ?? '') === String(next[key] ?? ''))
  if (!same) router.replace({ query: next }).catch(() => {})
}

function requestParams() {
  return {
    page: page.value,
    page_size: pageSize.value,
    q: filters.value.query.trim() || undefined,
    role: filters.value.role || undefined,
    status_filter: filters.value.status || undefined,
  }
}

function clearResults() {
  clearTimeout(searchTimer)
  loading.value = true
  loadFailed.value = false
  selected.value = []
  users.value = []
  total.value = 0
}

async function fetchRoleCounts() {
  const ticket = ++countToken
  const [allRes, stuRes, teaRes, admRes] = await Promise.allSettled([
    usersAPI.list({ page: 1, page_size: 1 }),
    usersAPI.list({ page: 1, page_size: 1, role: 'student' }),
    usersAPI.list({ page: 1, page_size: 1, role: 'teacher' }),
    usersAPI.list({ page: 1, page_size: 1, role: 'admin' }),
  ])
  if (disposed || ticket !== countToken) return
  roleCounts.all = allRes.status === 'fulfilled' && Number.isFinite(allRes.value?.data?.total) ? allRes.value.data.total : null
  roleCounts.student = stuRes.status === 'fulfilled' && Number.isFinite(stuRes.value?.data?.total) ? stuRes.value.data.total : null
  roleCounts.teacher = teaRes.status === 'fulfilled' && Number.isFinite(teaRes.value?.data?.total) ? teaRes.value.data.total : null
  roleCounts.admin = admRes.status === 'fulfilled' && Number.isFinite(admRes.value?.data?.total) ? admRes.value.data.total : null
}

async function fetch() {
  const token = requests.begin()
  clearResults()
  syncRouteQuery()
  try {
    const res = await usersAPI.list(requestParams())
    if (!requests.isLatest(token) || disposed) return
    total.value = res.data.total
    const lastPage = Math.max(1, Math.ceil(total.value / pageSize.value))
    if (page.value > lastPage) {
      page.value = lastPage
      return fetch()
    }
    users.value = res.data.items
    if (!hasExtraFilter.value) {
      const key = filters.value.role || 'all'
      if (Number.isFinite(res.data.total)) roleCounts[key] = res.data.total
    }
  } catch {
    if (requests.isLatest(token) && !disposed) loadFailed.value = true
  } finally {
    if (requests.isLatest(token) && !disposed) loading.value = false
  }
}

function resetAndFetch() {
  page.value = 1
  fetch()
}

function selectRole(roleValue) {
  if (filters.value.role === roleValue) return
  filters.value.role = roleValue
  resetAndFetch()
}

function onStatusChange(value) {
  filters.value.status = value ?? ''
  resetAndFetch()
}

function clearFilters() {
  skipNextQueryWatch = true
  filters.value.query = ''
  filters.value.role = ''
  filters.value.status = ''
  skipNextQueryWatch = false
  resetAndFetch()
}

function toggleSelectAllPage(checked) {
  selected.value = checked ? pageStudents.value.map(u => u.id) : []
}

function toggleStudent(id, checked) {
  if (checked) {
    if (!selected.value.includes(id)) selected.value = [...selected.value, id]
  } else {
    selected.value = selected.value.filter(item => item !== id)
  }
}

function scheduleSearch() {
  // 关键词更改即撤销旧选中项，不等防抖结束。
  requests.invalidate()
  clearResults()
  page.value = 1
  searchTimer = setTimeout(fetch, 250)
}

function onCompositionStart() {
  composing = true
}

function onCompositionEnd() {
  composing = false
  scheduleSearch()
}

watch(() => filters.value.query, () => {
  if (skipNextQueryWatch || composing) return
  scheduleSearch()
}, { flush: 'sync' })

function onPageChange(nextPage) {
  page.value = nextPage
  fetch()
}

function onPageSizeChange(nextSize) {
  pageSize.value = nextSize
  page.value = 1
  fetch()
}

function rowMenuItems(u) {
  const items = [
    { key: 'edit', label: '编辑资料' },
  ]
  if (u.role === 'student') {
    items.push({ key: 'reset', label: '预览密码重置' })
  }
  items.push({
    key: 'toggle-status',
    label: u.status === 'active' ? '禁用账号' : '启用账号',
    danger: u.status === 'active',
    dividerBefore: true,
  })
  return items
}

function onRowMenuSelect(u, item) {
  if (item.key === 'edit') {
    openEdit(u)
  } else if (item.key === 'reset') {
    if (u.role === 'student') resetSingleStudent(u)
  } else if (item.key === 'toggle-status') {
    openStatusDialog(u)
  }
}

function openEdit(u) {
  try {
    sessionStorage.setItem('adm_users_return_query', JSON.stringify({
      q: filters.value.query.trim() || undefined,
      role: filters.value.role || undefined,
      status: filters.value.status || undefined,
      page: page.value > 1 ? String(page.value) : undefined,
    }))
  } catch { /* ignore storage errors */ }
  router.push(`/admin/users/${u.id}/edit`)
}

function openStatusDialog(u) {
  statusDialogUser.value = u
  statusReason.value = ''
  statusError.value = ''
}

function closeStatusDialog() {
  if (statusBusy.value) return
  statusDialogUser.value = null
  statusReason.value = ''
  statusError.value = ''
}

async function confirmStatusChange() {
  const u = statusDialogUser.value
  if (!u || !canConfirmStatus.value) return
  const newStatus = u.status === 'active' ? 'disabled' : 'active'
  statusBusy.value = true
  statusError.value = ''
  try {
    const payload = { status: newStatus }
    const trimmedReason = statusReason.value.trim()
    if (trimmedReason) payload.reason = trimmedReason
    await usersAPI.updateStatus(u.id, payload)
    if (disposed) return
    app.showToast(newStatus === 'disabled' ? '账号已禁用' : '账号已启用', 'success')
    statusDialogUser.value = null
    statusReason.value = ''
    fetch()
    fetchRoleCounts()
  } catch (error) {
    if (!disposed) {
      const msg = error?.response?.data?.detail?.message || '操作失败，请稍后重试'
      statusError.value = msg
      app.showToast(msg, 'error')
    }
  } finally {
    if (!disposed) statusBusy.value = false
  }
}

async function resetSingleStudent(u) {
  if (batchBusy.value || loading.value || loadFailed.value) return
  const token = requests.begin()
  batchBusy.value = true
  try {
    const { data } = await accountAPI.previewReset({ student_ids: [u.id] })
    if (requests.isLatest(token) && !disposed) await router.push(`/admin/batches/${data.id}`)
  } catch (e) {
    if (requests.isLatest(token) && !disposed) app.showToast(errorMessage(e), 'error')
  } finally {
    if (!disposed) batchBusy.value = false
  }
}

async function resetSelected(allMatching = false) {
  if (loading.value || loadFailed.value || batchBusy.value) return
  const token = requests.begin()
  batchBusy.value = true
  try {
    const selection = allMatching
      ? { all_matching: true, q: filters.value.query.trim() || null, status_filter: filters.value.status || null }
      : { student_ids: selected.value }
    const { data } = await accountAPI.previewReset(selection)
    if (requests.isLatest(token) && !disposed) await router.push(`/admin/batches/${data.id}`)
  } catch (e) {
    if (requests.isLatest(token) && !disposed) app.showToast(errorMessage(e), 'error')
  } finally {
    if (!disposed) batchBusy.value = false
  }
}

onMounted(() => {
  fetch()
  fetchRoleCounts()
})

onBeforeUnmount(() => {
  disposed = true
  countToken += 1
  clearTimeout(searchTimer)
  requests.invalidate()
})
</script>

<template>
  <AppLayout content-mode="list">
    <div class="ws-page ul-page">
      <header class="ws-page-head ul-head">
        <div>
          <h1 class="ws-page-title">用户管理</h1>
          <p class="ws-page-sub ul-head-sub">{{ subtitleText }}</p>
        </div>
        <div class="ws-page-actions ul-head-actions">
          <RouterLink to="/admin/accounts" class="ws-btn">导入与批次记录</RouterLink>
          <button type="button" class="ws-btn ws-btn-primary" @click="router.push('/admin/users/new/edit')">
            <AppIcon name="plus" :size="15" aria-hidden="true" />
            创建用户
          </button>
        </div>
        <button
          type="button"
          class="ws-link ul-mobile-filter-toggle"
          :aria-expanded="mobileFiltersOpen"
          @click="mobileFiltersOpen = !mobileFiltersOpen"
        >
          筛选
          <AppIcon :name="mobileFiltersOpen ? 'chevron-up' : 'chevron-down'" :size="15" aria-hidden="true" />
        </button>
      </header>

      <nav class="ws-tabs ul-role-tabs" :class="{ 'is-open-mobile': mobileFiltersOpen }" aria-label="按角色筛选用户">
        <button
          v-for="tab in roleTabs"
          :key="tab.value || 'all'"
          type="button"
          class="ws-tab"
          :class="{ 'is-active': filters.role === tab.value }"
          :aria-pressed="filters.role === tab.value"
          @click="selectRole(tab.value)"
        >
          <span>{{ tab.label }}</span>
          <span v-if="tab.count !== null" class="ws-mono ul-tab-count">{{ tab.count }}</span>
        </button>
      </nav>

      <div class="ws-toolbar ul-toolbar">
        <div class="ul-status-select" :class="{ 'is-open-mobile': mobileFiltersOpen }">
          <WsSelect
            :model-value="filters.status"
            :options="statusOptions"
            aria-label="按状态筛选"
            :min-width="140"
            @change="onStatusChange"
          />
        </div>

        <label class="searchbox user-searchbox ul-searchbox" :class="{ 'has-value': filters.query }">
          <AppIcon name="search" :size="15" class="ul-search-icon" aria-hidden="true" />
          <input
            v-model="filters.query"
            type="search"
            class="input ws-input ul-search-input"
            placeholder="用户名、学号或姓名"
            aria-label="搜索用户名、学号或姓名"
            @compositionstart="onCompositionStart"
            @compositionend="onCompositionEnd"
          />
          <button v-if="filters.query" type="button" class="clear ul-search-clear" aria-label="清空搜索" @click="filters.query = ''">
            <AppIcon name="close" :size="13" aria-hidden="true" />
          </button>
        </label>
      </div>

      <div class="account-actions ul-selection-bar">
        <div class="ul-selection-info">
          <template v-if="selected.length">
            <span class="ul-selection-active">已选本页 <span class="ws-mono">{{ selected.length }}</span> 名学生</span>
            <button type="button" class="ws-link ul-clear-sel" @click="selected = []">清空</button>
          </template>
          <span v-else class="ws-muted ul-selection-hint">
            <template v-if="filters.role && filters.role !== 'student'">仅学生账号支持批量密码重置</template>
            <template v-else>选择仅作用于当前页；跨页请使用「预览全部匹配学生」</template>
          </span>
        </div>
        <div class="ul-selection-btns">
          <button
            type="button"
            class="ws-btn"
            :disabled="!selected.length || batchBusy || loading || loadFailed"
            @click="resetSelected(false)"
          >
            预览重置已选 {{ selected.length }} 人
          </button>
          <button
            type="button"
            class="ws-btn"
            :disabled="!canResetAllMatching"
            @click="resetSelected(true)"
          >
            预览全部匹配学生
          </button>
        </div>
      </div>

      <div class="ul-mobile-summary">
        <strong>{{ activeRoleLabel }} · 共 <span class="ws-mono">{{ loadFailed ? '—' : total }}</span> 人</strong>
        <button
          v-if="pageStudents.length"
          type="button"
          class="ws-link"
          @click="toggleSelectAllPage(!allPageStudentsSelected)"
        >
          {{ allPageStudentsSelected ? '取消当前页' : '选择当前页' }}
        </button>
      </div>

      <div v-if="loading" class="ul-skeleton" aria-busy="true" aria-label="正在加载用户列表">
        <div v-for="i in 5" :key="i" class="ul-skeleton-row">
          <span class="ul-skel-bar is-sm"></span>
          <span class="ul-skel-bar is-md"></span>
          <span class="ul-skel-bar is-lg"></span>
        </div>
      </div>

      <div v-else-if="loadFailed" class="ws-alert is-danger ul-error" role="alert">
        <span>用户列表加载失败，请重试。</span>
        <button type="button" class="ws-btn ws-btn-sm" @click="fetch">重试</button>
      </div>

      <div v-else-if="users.length === 0" class="ws-empty ul-empty">
        <strong>{{ hasExtraFilter || filters.role ? '没有匹配的用户' : '暂无用户账号' }}</strong>
        <p>{{ hasExtraFilter || filters.role ? '请检查输入的用户名、学号或姓名（精确匹配），或清空筛选条件。' : '点击右上角「创建用户」或通过「导入与批次记录」添加学生。' }}</p>
        <button v-if="hasExtraFilter || filters.role" type="button" class="ws-btn" @click="clearFilters">清空筛选</button>
        <button v-else type="button" class="ws-btn ws-btn-primary" @click="router.push('/admin/users/new/edit')">创建用户</button>
      </div>

      <template v-else>
        <div class="ws-table-wrap ul-desktop-table">
          <table class="ws-table">
            <thead>
              <tr>
                <th scope="col" class="ul-col-check">
                  <input
                    type="checkbox"
                    aria-label="选择当前页学生"
                    :disabled="pageStudents.length === 0"
                    :checked="allPageStudentsSelected"
                    :indeterminate.prop="somePageStudentsSelected"
                    @change="toggleSelectAllPage($event.target.checked)"
                  />
                </th>
                <th scope="col" class="ul-col-id">ID</th>
                <th scope="col">登录名 / 学号</th>
                <th scope="col">姓名</th>
                <th scope="col">角色</th>
                <th scope="col">状态</th>
                <th scope="col" class="is-actions">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="u in users" :key="u.id">
                <td class="ul-col-check">
                  <input
                    v-if="u.role === 'student'"
                    type="checkbox"
                    :checked="selected.includes(u.id)"
                    :aria-label="`选择 ${u.real_name || u.username}`"
                    @change="toggleStudent(u.id, $event.target.checked)"
                  />
                </td>
                <td class="is-numeric ws-muted">{{ u.id }}</td>
                <td>
                  <button type="button" class="ws-link user-link ws-mono" @click="openEdit(u)">{{ u.username }}</button>
                  <span v-if="u.student_no && u.student_no !== u.username" class="ul-sub-mono ws-mono">{{ u.student_no }}</span>
                </td>
                <td>{{ u.real_name }}</td>
                <td>{{ statusBadge(ROLE_MAP, u.role).label }}</td>
                <td>
                  <span class="ul-status-text" :class="u.status === 'active' ? 'is-active' : 'is-disabled'">
                    {{ statusBadge(USER_STATUS_MAP, u.status).label }}
                  </span>
                </td>
                <td class="is-actions actions-cell">
                  <button type="button" class="ws-link ul-edit-link" @click="openEdit(u)">编辑</button>
                  <WsActionMenu
                    :items="rowMenuItems(u)"
                    :label="`${u.real_name || u.username} 的更多操作`"
                    @select="onRowMenuSelect(u, $event)"
                  />
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <ul class="ul-mobile-list" aria-label="用户列表">
          <li v-for="u in users" :key="`${u.id}-m`" class="ul-mobile-item">
            <label v-if="u.role === 'student'" class="ul-mobile-item-check">
              <input
                type="checkbox"
                :checked="selected.includes(u.id)"
                :aria-label="`选择 ${u.real_name || u.username}`"
                @change="toggleStudent(u.id, $event.target.checked)"
              />
            </label>
            <div v-else class="ul-mobile-item-check" aria-hidden="true"></div>
            <div class="ul-mobile-item-body">
              <strong class="ul-mobile-name">{{ u.real_name || u.username }}</strong>
              <span class="ul-mobile-meta">
                <span class="ws-mono">{{ u.student_no || u.username }}</span>
                <span aria-hidden="true">·</span>
                <span v-if="u.role !== 'student'">{{ statusBadge(ROLE_MAP, u.role).label }} · </span>
                <span class="ul-status-text" :class="u.status === 'active' ? 'is-active' : 'is-disabled'">
                  {{ statusBadge(USER_STATUS_MAP, u.status).label }}
                </span>
              </span>
            </div>
            <div class="ul-mobile-item-actions">
              <button type="button" class="ws-link" @click="openEdit(u)">
                编辑
                <AppIcon name="chevron-right" :size="14" aria-hidden="true" />
              </button>
              <WsActionMenu
                :items="rowMenuItems(u)"
                :label="`${u.real_name || u.username} 的更多操作`"
                @select="onRowMenuSelect(u, $event)"
              />
            </div>
          </li>
        </ul>

        <div v-if="canResetAllMatching" class="ul-mobile-full-match">
          <button type="button" class="ws-link" :disabled="batchBusy" @click="resetSelected(true)">
            预览全部匹配学生（不限于当前页） →
          </button>
        </div>

        <WsPagination
          v-if="total > 0"
          class="ul-desktop-pagination"
          :page="page"
          :page-size="pageSize"
          :total="total"
          aria-label="用户列表分页"
          @change="onPageChange"
          @size-change="onPageSizeChange"
        />

        <nav v-if="total > 0" class="ul-mobile-pagination" aria-label="移动端用户列表分页">
          <span class="ws-muted">第 {{ page }} / {{ pageCount }} 页</span>
          <div class="ul-mobile-pg-btns">
            <button v-if="page > 1" type="button" class="ws-link" @click="onPageChange(page - 1)">上一页</button>
            <button v-if="page < pageCount" type="button" class="ws-link" @click="onPageChange(page + 1)">
              下一页
              <AppIcon name="chevron-right" :size="14" aria-hidden="true" />
            </button>
          </div>
        </nav>
      </template>

      <div v-if="selected.length" class="ul-mobile-sticky-bar" role="region" aria-label="已选学生操作">
        <strong class="ul-mobile-sticky-count">已选 {{ selected.length }} 人</strong>
        <div class="ul-mobile-sticky-actions">
          <button type="button" class="ws-btn" :disabled="batchBusy" @click="selected = []">清空</button>
          <button type="button" class="ws-btn ws-btn-primary" :disabled="batchBusy" @click="resetSelected(false)">
            {{ batchBusy ? '预览中…' : '预览重置' }}
          </button>
        </div>
      </div>

      <WsDialog
        :model-value="Boolean(statusDialogUser)"
        :title="statusDialogTitle"
        size="confirm"
        :danger="isDisabling"
        :busy="statusBusy"
        :close-on-backdrop="!statusBusy && !isDisabling"
        @update:model-value="value => { if (!value) closeStatusDialog() }"
      >
        <div v-if="statusDialogUser" class="ul-status-dialog">
          <dl class="ul-kv">
            <div>
              <dt>账号</dt>
              <dd class="ws-mono">
                {{ statusDialogUser.student_no || statusDialogUser.username }}
                <span v-if="statusDialogUser.student_no && statusDialogUser.student_no !== statusDialogUser.username" class="ws-muted">
                  （{{ statusDialogUser.username }}）
                </span>
              </dd>
            </div>
            <div>
              <dt>角色</dt>
              <dd>{{ statusBadge(ROLE_MAP, statusDialogUser.role).label }}</dd>
            </div>
          </dl>

          <p class="ws-alert" :class="isDisabling ? 'is-danger' : 'is-info'">
            {{ isDisabling ? '禁用后该用户将无法登录。请核对当前是否存在进行中的考试。' : '启用后该用户可重新登录平台。' }}
          </p>

          <div class="ws-field">
            <label for="status-change-reason">操作原因 {{ isDisabling ? '*' : '（选填）' }}</label>
            <textarea
              id="status-change-reason"
              v-model="statusReason"
              class="ws-textarea"
              rows="3"
              maxlength="500"
              :disabled="statusBusy"
              :placeholder="isDisabling ? '如：本学期暂停使用' : '如：核实后恢复登录'"
            />
          </div>

          <p v-if="statusError" role="alert" class="ws-alert is-danger">{{ statusError }}</p>
        </div>

        <template #footer>
          <button type="button" class="ws-btn" data-cancel :disabled="statusBusy" @click="closeStatusDialog">取消</button>
          <button
            type="button"
            class="ws-btn"
            :class="isDisabling ? 'ws-btn-danger' : 'ws-btn-primary'"
            :disabled="!canConfirmStatus"
            @click="confirmStatusChange"
          >
            {{ statusBusy ? '处理中…' : isDisabling ? '确认禁用' : '确认启用' }}
          </button>
        </template>
      </WsDialog>
    </div>
  </AppLayout>
</template>

<style scoped>
.ul-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.ul-head {
  margin-bottom: 4px;
}

.ul-mobile-filter-toggle {
  display: none;
  font-size: var(--ws-body-size);
}

.ul-tab-count {
  font-size: 13px;
  font-weight: 500;
}

.ul-toolbar {
  justify-content: space-between;
  gap: 12px;
}

.ul-status-select {
  min-width: 148px;
}

.ul-searchbox {
  position: relative;
  display: flex;
  align-items: center;
  width: 280px;
  max-width: 100%;
}

.ul-search-icon {
  position: absolute;
  left: 12px;
  color: var(--ws-muted);
  pointer-events: none;
}

.ul-search-input {
  -webkit-appearance: none;
  appearance: none;
  padding-left: 34px;
  padding-right: 34px;
}

.ul-search-input::-webkit-search-cancel-button {
  -webkit-appearance: none;
  appearance: none;
}

.ul-search-clear {
  position: absolute;
  right: 6px;
  display: inline-grid;
  place-items: center;
  width: 28px;
  height: 28px;
  padding: 0;
  border: 0;
  border-radius: var(--ws-radius);
  background: transparent;
  color: var(--ws-muted);
}

.ul-search-clear:hover {
  background: var(--ws-surface-hover);
  color: var(--ws-ink);
}

.ul-selection-bar {
  justify-content: space-between;
  padding: 2px 0;
}

.ul-selection-info {
  display: flex;
  align-items: center;
  gap: 12px;
  font-size: var(--ws-secondary-size);
}

.ul-selection-active {
  color: var(--ws-primary);
  font-weight: 500;
}

.ul-clear-sel {
  font-size: var(--ws-secondary-size);
}

.ul-selection-btns {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}

.ul-mobile-summary,
.ul-mobile-list,
.ul-mobile-full-match,
.ul-mobile-pagination,
.ul-mobile-sticky-bar {
  display: none;
}

.ul-col-check {
  width: 48px;
}

.ul-col-id {
  width: 72px;
}

.user-link {
  color: var(--ws-ink);
  font-weight: 400;
}

.user-link:hover {
  color: var(--ws-primary);
}

.ul-sub-mono {
  display: block;
  margin-top: 2px;
  color: var(--ws-muted);
  font-size: 12px;
}

.ul-status-text {
  font-size: var(--ws-body-size);
}

.ul-status-text.is-active {
  color: var(--ws-primary);
}

.ul-status-text.is-disabled {
  color: var(--ws-warning);
}

.actions-cell {
  white-space: nowrap;
}

.ul-edit-link {
  margin-right: 4px;
  font-size: var(--ws-body-size);
}

.ul-skeleton {
  border-top: 1px solid var(--ws-border);
}

.ul-skeleton-row {
  display: flex;
  align-items: center;
  gap: 18px;
  height: var(--ws-row-h);
  border-bottom: 1px solid var(--ws-border);
}

.ul-skel-bar {
  height: 12px;
  border-radius: var(--ws-radius);
  background: #eceee9;
}

.ul-skel-bar.is-sm { width: 12%; }
.ul-skel-bar.is-md { width: 22%; }
.ul-skel-bar.is-lg { width: 30%; }

.ul-error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.ul-status-dialog {
  display: grid;
  gap: 16px;
}

.ul-kv {
  margin: 0;
  border-top: 1px solid var(--ws-border);
}

.ul-kv > div {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 16px;
  padding: 12px 0;
  border-bottom: 1px solid var(--ws-border);
}

.ul-kv dt {
  color: var(--ws-muted);
  font-size: var(--ws-secondary-size);
}

.ul-kv dd {
  margin: 0;
  color: var(--ws-ink);
  font-size: var(--ws-body-size);
  text-align: right;
  overflow-wrap: anywhere;
}

.ul-status-dialog .ws-alert {
  margin: 0;
}

@media (max-width: 720px) {
  .ul-page {
    padding-bottom: 76px;
    gap: 14px;
  }
  .ul-head {
    flex-direction: row;
    align-items: center;
    justify-content: space-between;
  }
  .ul-head-sub,
  .ul-head-actions,
  .ul-selection-bar,
  .ul-desktop-table,
  .ul-desktop-pagination {
    display: none;
  }
  .ul-mobile-filter-toggle {
    display: inline-flex;
  }
  .ul-role-tabs {
    display: none;
  }
  .ul-role-tabs.is-open-mobile {
    display: flex;
  }
  .ul-status-select {
    display: none;
    width: 100%;
  }
  .ul-status-select.is-open-mobile {
    display: block;
  }
  .ul-toolbar {
    flex-direction: column-reverse;
    align-items: stretch;
  }
  .ul-searchbox {
    width: 100%;
  }
  .ul-mobile-summary {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding-top: 4px;
    font-size: var(--ws-body-size);
  }
  .ul-mobile-list {
    display: block;
    list-style: none;
    margin: 0;
    padding: 0;
    border-top: 1px solid var(--ws-border);
  }
  .ul-mobile-item {
    display: grid;
    grid-template-columns: 44px minmax(0, 1fr) auto;
    align-items: center;
    gap: 10px;
    min-height: 68px;
    padding: 12px 0;
    border-bottom: 1px solid var(--ws-border);
  }
  .ul-mobile-item-check {
    display: flex;
    align-items: center;
    justify-content: center;
    min-width: 44px;
    min-height: 44px;
    cursor: pointer;
  }
  .ul-mobile-item-check input[type="checkbox"] {
    width: 20px;
    height: 20px;
    margin: 0;
  }
  .ul-mobile-item-body {
    display: flex;
    flex-direction: column;
    gap: 4px;
    min-width: 0;
  }
  .ul-mobile-name {
    color: var(--ws-ink);
    font-size: 15px;
    font-weight: 600;
    overflow-wrap: anywhere;
  }
  .ul-mobile-meta {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px;
    color: var(--ws-muted);
    font-size: var(--ws-secondary-size);
  }
  .ul-mobile-item-actions {
    display: inline-flex;
    align-items: center;
    gap: 2px;
  }
  .ul-mobile-full-match {
    display: flex;
    justify-content: flex-start;
    padding-top: 2px;
    font-size: var(--ws-secondary-size);
  }
  .ul-mobile-pagination {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding-top: 8px;
    font-size: var(--ws-secondary-size);
  }
  .ul-mobile-pg-btns {
    display: inline-flex;
    align-items: center;
    gap: 14px;
  }
  .ul-mobile-sticky-bar {
    position: fixed;
    left: 0;
    right: 0;
    bottom: 0;
    z-index: 40;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 10px 16px calc(10px + env(safe-area-inset-bottom, 0px));
    border-top: 1px solid var(--ws-border);
    background: var(--ws-canvas);
    box-shadow: 0 -6px 20px rgb(20 36 29 / 8%);
  }
  .ul-mobile-sticky-count {
    font-size: 15px;
    font-weight: 600;
    color: var(--ws-ink);
  }
  .ul-mobile-sticky-actions {
    display: flex;
    align-items: center;
    gap: 10px;
  }
}
</style>
