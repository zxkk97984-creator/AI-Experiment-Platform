<script setup>
import { computed, onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import WsDialog from '../../components/workspace/WsDialog.vue'
import WsSelect from '../../components/workspace/WsSelect.vue'
import { experimentsAPI } from '../../api/experiments.js'
import { useAppStore } from '../../stores/app.js'
import { createLatestRequestGuard } from '../../utils/latestRequest.js'
import { PUBLISH_STATUS_MAP, statusBadge } from '../../utils/status.js'

const app = useAppStore()
const listGuard = createLatestRequestGuard()

const modules = ref([])
const loading = ref(true)
const loadError = ref('')
const statusTab = ref('')
const sortBy = ref('updated_desc')
const searchInput = ref('')
const searchQuery = ref('')
let composing = false

const busyId = ref(null)
const unpublishTarget = ref(null)
const unpublishError = ref('')
const unpublishRelations = ref([])

const STATUS_TABS = [
  { key: '', label: '全部模块' },
  { key: 'published', label: '已发布' },
  { key: 'draft', label: '草稿' },
  { key: 'archived', label: '已归档' },
]

const SORT_OPTIONS = [
  { value: 'updated_desc', label: '最近更新' },
  { value: 'name_asc', label: '按名称排序' },
  { value: 'id_desc', label: '最新创建' },
]

function timestampOf(value) {
  if (!value) return 0
  const parsed = Date.parse(value)
  return Number.isFinite(parsed) ? parsed : 0
}

const filteredModules = computed(() => {
  const keyword = searchQuery.value.trim().toLowerCase()
  const list = modules.value.filter((item) => {
    if (statusTab.value && item.status !== statusTab.value) return false
    if (!keyword) return true
    const haystack = `${item.name || ''} ${item.description || ''}`.toLowerCase()
    return haystack.includes(keyword)
  })
  return [...list].sort((a, b) => {
    if (sortBy.value === 'name_asc') {
      return String(a.name || '').localeCompare(String(b.name || ''), 'zh-CN')
    }
    if (sortBy.value === 'id_desc') {
      return Number(b.id || 0) - Number(a.id || 0)
    }
    const diff = timestampOf(b.updated_at || b.created_at) - timestampOf(a.updated_at || a.created_at)
    return diff !== 0 ? diff : Number(b.id || 0) - Number(a.id || 0)
  })
})

const hasFilters = computed(() => Boolean(statusTab.value || searchQuery.value.trim()))

function statusToneClass(status) {
  if (status === 'published') return 'is-published'
  if (status === 'draft') return 'is-draft'
  return 'is-muted'
}

function onSearchInput() {
  if (composing) return
  searchQuery.value = searchInput.value
}

function onCompositionStart() {
  composing = true
}

function onCompositionEnd() {
  composing = false
  searchQuery.value = searchInput.value
}

function clearFilters() {
  statusTab.value = ''
  searchInput.value = ''
  searchQuery.value = ''
}

function extractRelations(detail) {
  const fields = detail?.fields || {}
  const groups = [
    [fields.related_objects, null],
    [fields.references, null],
    [fields.offerings, 'offering'],
    [fields.courses, 'course'],
    [fields.submissions, 'submission'],
    [detail?.related_objects, null],
  ]
  const raw = groups.flatMap(([list, kind]) => (Array.isArray(list) ? list.map((item) => ({ item, kind })) : []))
  return raw.map(({ item, kind }, index) => {
    if (typeof item === 'string') return { key: `rel-${index}`, label: item, to: null }
    const relType = item.type || kind
    const label = item.label || item.name || item.title || item.code || `关联对象 #${item.id ?? index + 1}`
    let to = null
    if (item.offering_id || relType === 'offering') {
      const id = item.offering_id || item.id
      if (id) to = `/admin/offerings/${id}`
    } else if (item.course_id || relType === 'course') {
      const id = item.course_id || item.id
      if (id) to = `/admin/courses/${id}/manage`
    } else if (relType === 'submission') {
      to = '/admin/submissions'
    }
    return { key: `rel-${relType || 'x'}-${item.id ?? index}`, label, meta: item.meta || item.term_name || item.status || '', to }
  })
}

async function fetchModules() {
  const request = listGuard.begin()
  loading.value = true
  loadError.value = ''
  try {
    const res = await experimentsAPI.listModules()
    if (!listGuard.isLatest(request)) return
    const data = res?.data
    modules.value = Array.isArray(data?.items) ? data.items : (Array.isArray(data) ? data : [])
  } catch (e) {
    if (!listGuard.isLatest(request)) return
    const msg = e?.response?.data?.detail?.message || '实验模块加载失败，请稍后重试'
    loadError.value = msg
    app.showToast(msg, 'error')
  } finally {
    if (listGuard.isLatest(request)) loading.value = false
  }
}

function openUnpublish(item) {
  if (busyId.value !== null) return
  unpublishTarget.value = item
  unpublishError.value = ''
  unpublishRelations.value = []
}

function closeUnpublish() {
  if (busyId.value !== null) return
  unpublishTarget.value = null
  unpublishError.value = ''
  unpublishRelations.value = []
}

async function confirmUnpublish() {
  const target = unpublishTarget.value
  if (!target || busyId.value !== null) return
  busyId.value = target.id
  unpublishError.value = ''
  unpublishRelations.value = []
  try {
    await experimentsAPI.unpublishModule(target.id)
    app.showToast('已下架，模块已退回草稿状态', 'success')
    unpublishTarget.value = null
    await fetchModules()
  } catch (e) {
    const detail = e?.response?.data?.detail
    unpublishError.value = detail?.message || (typeof detail === 'string' ? detail : '下架失败，请核对关联状态后重试')
    unpublishRelations.value = extractRelations(detail)
  } finally {
    busyId.value = null
  }
}

async function handlePublish(item) {
  if (busyId.value !== null) return
  busyId.value = item.id
  try {
    await experimentsAPI.publishModule(item.id)
    app.showToast('已发布', 'success')
    await fetchModules()
  } catch (e) {
    app.showToast(e?.response?.data?.detail?.message || '发布失败，请确认已绑定并发布 Notebook 模板', 'error')
  } finally {
    busyId.value = null
  }
}

onMounted(fetchModules)
</script>

<template>
  <AppLayout content-mode="list" mobile-title="实验模块">
    <div class="ws-page exp-page">
      <header class="ws-page-head">
        <div>
          <h1 class="ws-page-title">实验模块</h1>
          <p class="ws-page-sub">全平台实验模板的可用状态。</p>
        </div>
        <div class="ws-page-actions">
          <RouterLink to="/admin/environments" class="ws-btn">查看环境档位</RouterLink>
        </div>
      </header>

      <nav class="ws-tabs" role="tablist" aria-label="按状态筛选实验模块">
        <button
          v-for="tab in STATUS_TABS"
          :key="tab.key || 'all'"
          type="button"
          role="tab"
          class="ws-tab"
          :class="{ 'is-active': statusTab === tab.key }"
          :aria-selected="statusTab === tab.key ? 'true' : 'false'"
          @click="statusTab = tab.key"
        >
          {{ tab.label }}
        </button>
      </nav>

      <div class="ws-toolbar exp-toolbar">
        <div class="exp-sort">
          <WsSelect
            v-model="sortBy"
            :options="SORT_OPTIONS"
            :min-width="148"
            aria-label="排序方式"
          />
        </div>
        <div class="ws-toolbar-end exp-search">
          <AppIcon name="search" :size="15" class="exp-search-icon" aria-hidden="true" />
          <input
            v-model="searchInput"
            type="search"
            class="ws-input exp-search-input"
            placeholder="搜索实验名称"
            aria-label="搜索实验名称"
            maxlength="100"
            @input="onSearchInput"
            @compositionstart="onCompositionStart"
            @compositionend="onCompositionEnd"
          />
        </div>
      </div>

      <div v-if="loadError" class="ws-alert is-danger exp-alert" role="alert">
        <span>{{ loadError }}</span>
        <button type="button" class="ws-btn ws-btn-sm" @click="fetchModules">重试</button>
      </div>

      <div v-if="loading && !modules.length" class="exp-skeleton" aria-busy="true" aria-label="正在加载实验模块">
        <div v-for="i in 5" :key="i" class="exp-skeleton-row">
          <span class="exp-skel w-24"></span>
          <span class="exp-skel w-44"></span>
          <span class="exp-skel w-12"></span>
          <span class="exp-skel w-10"></span>
        </div>
      </div>

      <div v-else-if="!filteredModules.length && !loadError" class="ws-empty">
        <strong>{{ hasFilters ? '没有匹配的实验模块' : '暂无实验模块' }}</strong>
        <p>{{ hasFilters ? '尝试切换状态页签或清空搜索关键词。' : '教师在课程中创建的实验模块会汇总在此处管理。' }}</p>
        <button v-if="hasFilters" type="button" class="ws-btn ws-btn-sm" @click="clearFilters">清空筛选</button>
      </div>

      <template v-else-if="filteredModules.length">
        <div class="ws-table-wrap" tabindex="0" role="region" aria-label="实验模块列表">
          <table class="ws-table is-stackable exp-table">
            <thead>
              <tr>
                <th scope="col" class="col-name">模块名称</th>
                <th scope="col">说明</th>
                <th scope="col" class="col-status">状态</th>
                <th scope="col" class="col-actions is-actions">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="m in filteredModules" :key="m.id">
                <td data-label="模块名称" class="exp-name">{{ m.name }}</td>
                <td data-label="说明" class="ws-muted exp-desc">{{ m.description || '—' }}</td>
                <td data-label="状态">
                  <span class="exp-status" :class="statusToneClass(m.status)">
                    {{ statusBadge(PUBLISH_STATUS_MAP, m.status).label }}
                  </span>
                </td>
                <td data-label="操作" class="is-actions">
                  <button
                    v-if="m.status === 'published'"
                    type="button"
                    class="ws-link"
                    :disabled="busyId === m.id"
                    @click="openUnpublish(m)"
                  >
                    {{ busyId === m.id ? '处理中…' : '下架' }}
                  </button>
                  <button
                    v-else-if="m.status !== 'archived'"
                    type="button"
                    class="ws-link"
                    :disabled="busyId === m.id"
                    @click="handlePublish(m)"
                  >
                    {{ busyId === m.id ? '处理中…' : '发布' }}
                  </button>
                  <span v-else class="ws-muted">已归档</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <p class="exp-count">
          共 <span class="ws-mono">{{ filteredModules.length }}</span> 条<template v-if="hasFilters && modules.length !== filteredModules.length">（全部 <span class="ws-mono">{{ modules.length }}</span> 条）</template>
        </p>
      </template>

      <WsDialog
        :model-value="Boolean(unpublishTarget)"
        :title="unpublishTarget ? `下架实验「${unpublishTarget.name}」？` : '下架实验'"
        size="confirm"
        danger
        :busy="Boolean(unpublishTarget && busyId === unpublishTarget.id)"
        :close-on-backdrop="false"
        @update:model-value="(val) => !val && closeUnpublish()"
      >
        <p class="dialog-lead">请核实使用该模块的班级与进行中的教学任务。</p>
        <div class="ws-alert is-danger dialog-note">
          下架后该模块将退回草稿状态，学生端立即不可见；已生成的实验记录与历史提交不会被删除。若仍存在受保护的教学关联，操作将被阻止。
        </div>
        <div v-if="unpublishError" class="ws-alert is-danger dialog-error" role="alert">
          <strong>无法完成下架：</strong>{{ unpublishError }}
          <ul v-if="unpublishRelations.length" class="rel-list">
            <li v-for="rel in unpublishRelations" :key="rel.key">
              <RouterLink v-if="rel.to" :to="rel.to" class="ws-link" @click="closeUnpublish">{{ rel.label }}</RouterLink>
              <span v-else>{{ rel.label }}</span>
              <span v-if="rel.meta" class="ws-muted">（{{ rel.meta }}）</span>
            </li>
          </ul>
          <p class="rel-links">
            核对入口：
            <RouterLink to="/admin/offerings" class="ws-link" @click="closeUnpublish">授课安排</RouterLink>
            ·
            <RouterLink to="/admin/courses" class="ws-link" @click="closeUnpublish">课程管理</RouterLink>
            ·
            <RouterLink to="/admin/submissions" class="ws-link" @click="closeUnpublish">实验提交</RouterLink>
          </p>
        </div>
        <template #footer>
          <button
            type="button"
            class="ws-btn"
            data-cancel
            :disabled="Boolean(unpublishTarget && busyId === unpublishTarget.id)"
            @click="closeUnpublish"
          >
            取消
          </button>
          <button
            type="button"
            class="ws-btn ws-btn-danger"
            :disabled="Boolean(unpublishTarget && busyId === unpublishTarget.id)"
            @click="confirmUnpublish"
          >
            {{ unpublishTarget && busyId === unpublishTarget.id ? '下架中…' : '确认下架' }}
          </button>
        </template>
      </WsDialog>
    </div>
  </AppLayout>
</template>

<style scoped>
.exp-page { display: flex; flex-direction: column; gap: 18px; }
.exp-toolbar { margin-top: 2px; }
.exp-sort { width: 152px; flex: none; }
.exp-search { position: relative; width: 260px; max-width: 100%; }
.exp-search-icon {
  position: absolute;
  left: 12px;
  top: 50%;
  transform: translateY(-50%);
  color: var(--ws-muted);
  pointer-events: none;
}
.exp-search-input { padding-left: 34px; }
.exp-alert { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.exp-table .col-name { width: 30%; }
.exp-table .col-status { width: 140px; }
.exp-table .col-actions { width: 120px; }
.exp-name { font-weight: 600; color: var(--ws-ink); overflow-wrap: anywhere; }
.exp-desc { font-size: var(--ws-secondary-size); overflow-wrap: anywhere; }
.exp-status { font-size: var(--ws-body-size); font-weight: 500; white-space: nowrap; }
.exp-status.is-published { color: var(--ws-primary); }
.exp-status.is-draft { color: var(--ws-warning); }
.exp-status.is-muted { color: var(--ws-muted); }
.exp-count { margin: 0; color: var(--ws-muted); font-size: var(--ws-secondary-size); }

.exp-skeleton { border-top: 1px solid var(--ws-border); }
.exp-skeleton-row {
  display: flex;
  align-items: center;
  gap: 16px;
  height: var(--ws-row-h);
  padding: 0 14px;
  border-bottom: 1px solid var(--ws-border);
}
.exp-skel { height: 14px; border-radius: var(--ws-radius); background: #eceee9; }
.w-10 { width: 10%; }
.w-12 { width: 12%; }
.w-24 { width: 24%; }
.w-44 { width: 44%; flex: 1; }

.dialog-lead { margin: 0 0 14px; color: var(--ws-ink); }
.dialog-note { margin: 0; }
.dialog-error { margin-top: 14px; }
.rel-list { margin: 8px 0 0; padding-left: 18px; line-height: 1.7; }
.rel-links { margin: 8px 0 0; font-size: 12px; }

@media (max-width: 720px) {
  .exp-sort { width: 100%; }
  .exp-search { width: 100%; margin-left: 0; }
}
</style>
