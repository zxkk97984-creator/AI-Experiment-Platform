<script setup>
/** 学生实验目录展示组件（S18）：状态 tab、筛选搜索排序、表格与分页。数据与请求由父组件驱动。 */
import { computed } from 'vue'
import AppIcon from '../ui/AppIcon.vue'
import WsSelect from '../workspace/WsSelect.vue'
import StudentPagination from './StudentPagination.vue'
import { formatDateTime } from '../../utils/format.js'
import { EXPERIMENT_STATUS_MAP, statusBadge } from '../../utils/status.js'

const props = defineProps({
  items: { type: Array, required: true },
  loading: Boolean,
  failed: Boolean,
  total: { type: Number, required: true },
  page: { type: Number, required: true },
  pageCount: { type: Number, required: true },
  activeStatus: { type: String, default: '' },
  // 父组件传入实时搜索输入（父负责防抖后发起请求）
  query: { type: String, default: '' },
  sortBy: { type: String, default: 'default' },
  summary: { type: Object, required: true },
  courseOptions: { type: Array, default: () => [] },
  selectedCourse: { type: String, default: '' },
  selectedKind: { type: String, default: '' },
  showKindFilter: { type: Boolean, default: false },
})
const emit = defineEmits([
  'retry',
  'page',
  'open',
  'update:query',
  'update:sort-by',
  'update:selected-course',
  'update:selected-kind',
  'select-status',
])

const kindOptions = [
  { value: '', label: '全部类型' },
  { value: 'module', label: '独立实验' },
  { value: 'lesson', label: '课时实验' },
]

const statusTabs = computed(() => [
  { value: '', label: '全部实验', count: props.summary.total },
  { value: 'started', label: '进行中', count: props.summary.started },
  { value: 'not_started', label: '未开始', count: props.summary.not_started },
  { value: 'submitted', label: '已提交', count: props.summary.submitted },
  { value: 'graded', label: '已评分', count: props.summary.graded },
])

const isFiltered = computed(() => Boolean(props.query || props.activeStatus || props.selectedCourse || props.selectedKind))

function statusMeta(value) {
  return statusBadge(EXPERIMENT_STATUS_MAP, value)
}

function statusToneClass(value) {
  if (value === 'graded' || value === 'completed') return 'is-ink'
  if (value === 'started') return 'is-primary'
  if (value === 'submitted') return 'is-primary'
  return 'is-muted'
}

function actionLabel(value) {
  if (value === 'not_started') return '开始实验'
  if (value === 'graded') return '查看实验'
  return '继续实验'
}

function isBlocked(entry) {
  return entry?.can_enter === false
}

function accessStatus(entry) {
  return entry?.access_status || entry?.window_status || 'open'
}

function displayStatus(entry) {
  const base = statusMeta(entry.learning_status)
  if (isBlocked(entry)) {
    const access = accessStatus(entry)
    if (access === 'not_open') {
      return {
        label: '未开放',
        toneClass: 'is-warning',
        subLabel: base.label,
      }
    }
    if (access === 'ended') {
      return {
        label: '已截止',
        toneClass: 'is-warning',
        subLabel: entry.learning_status === 'started' ? '进行中 · 不可继续' : base.label,
      }
    }
    if (access === 'read_only') {
      return {
        label: '已归档',
        toneClass: 'is-muted',
        subLabel: base.label,
      }
    }
  }
  return {
    label: base.label,
    toneClass: statusToneClass(entry.learning_status),
    subLabel: entry.window_status === 'ended' && entry.learning_status === 'graded' ? '已截止 · 可查看' : '',
  }
}

function actionState(entry) {
  if (isBlocked(entry)) {
    const access = accessStatus(entry)
    if (access === 'not_open') {
      return {
        disabled: true,
        label: '未开放',
        reason: entry.unavailable_reason || '尚未到达开放时间',
      }
    }
    if (access === 'ended') {
      return {
        disabled: true,
        label: '已截止',
        reason: entry.unavailable_reason || '已过开放截止时间',
      }
    }
    return {
      disabled: true,
      label: '不可进入',
      reason: entry.unavailable_reason || '当前不可进入',
    }
  }
  return {
    disabled: false,
    label: actionLabel(entry.learning_status),
    reason: '',
  }
}

function kindLabel(entry) {
  if (entry.entry_kind === 'lesson' || entry.lesson_id != null) return '课时实验 · Notebook'
  if (entry.progression_enabled) return '分关实验'
  if (entry.lab_enabled) return '独立实验 · 训练与评测'
  return '独立实验 · Notebook'
}

function windowText(entry) {
  const close = entry.deadline || entry.close_at
  const open = entry.opens_at || entry.open_at
  if (open && close) return `开放时间：${formatDateTime(open)} – ${formatDateTime(close)}`
  if (close) return `截止时间：${formatDateTime(close)}`
  if (open) return `${formatDateTime(open)} 起开放`
  return ''
}

function rowKey(entry) {
  const kind = entry.entry_kind || (entry.lesson_id != null ? 'lesson' : 'module')
  return `${kind}:${entry.offering_id || 'legacy'}:${entry.id}`
}
</script>

<template>
  <section class="catalog-section" aria-label="实验目录">
    <div class="ws-tabs status-tabs" role="tablist" aria-label="按实验状态筛选">
      <button
        v-for="tab in statusTabs"
        :key="tab.value || 'all'"
        type="button"
        role="tab"
        class="ws-tab"
        :aria-selected="activeStatus === tab.value"
        :class="{ active: activeStatus === tab.value, 'is-active': activeStatus === tab.value }"
        @click="emit('select-status', tab.value)"
      >
        <span>{{ tab.label }}</span>
        <span class="tab-count ws-mono">{{ tab.count }}</span>
      </button>
    </div>

    <div class="ws-toolbar catalog-toolbar">
      <div v-if="courseOptions.length > 1" class="filter-select filter-select--course">
        <WsSelect
          :model-value="selectedCourse"
          :options="courseOptions"
          aria-label="按课程筛选"
          placeholder="全部课程"
          @update:model-value="emit('update:selected-course', $event ?? '')"
        />
      </div>
      <div v-if="showKindFilter" class="filter-select">
        <WsSelect
          :model-value="selectedKind"
          :options="kindOptions"
          aria-label="按实验类型筛选"
          placeholder="全部类型"
          @update:model-value="emit('update:selected-kind', $event ?? '')"
        />
      </div>
      <div class="sort-select">
        <DsSelect :value="sortBy" aria-label="实验排序" @change="emit('update:sort-by', $event.target.value)">
          <option value="default">默认排序</option>
          <option value="recent_desc">最近学习</option>
          <option value="name_asc">名称排序</option>
        </DsSelect>
      </div>
      <label class="search-field ws-toolbar-end" :class="{ 'has-value': query }">
        <AppIcon name="search" :size="15" class="search-icon" aria-hidden="true" />
        <input
          :value="query"
          type="search"
          class="ws-input search-input"
          placeholder="搜索实验"
          aria-label="搜索实验模块名称"
          @input="emit('update:query', $event.target.value)"
        />
        <button
          v-if="query"
          type="button"
          class="ws-icon-btn search-clear"
          aria-label="清空实验搜索"
          @click="emit('update:query', '')"
        >
          <AppIcon name="close" :size="13" aria-hidden="true" />
        </button>
      </label>
    </div>

    <div v-if="loading" class="loading-shell" aria-label="正在加载实验模块">
      <div v-for="index in 5" :key="index" class="skeleton-row">
        <span class="skeleton-bar skeleton-name"></span>
        <span class="skeleton-bar skeleton-course"></span>
        <span class="skeleton-bar skeleton-date"></span>
        <span class="skeleton-bar skeleton-status"></span>
        <span class="skeleton-bar skeleton-action"></span>
      </div>
    </div>

    <div v-else-if="failed" class="ws-empty state-panel" role="alert">
      <strong>实验模块加载失败</strong>
      <p>请检查网络连接后重试。</p>
      <button type="button" class="ws-btn retry-button" @click="emit('retry')">重新加载</button>
    </div>

    <div v-else-if="items.length === 0" class="ws-empty state-panel">
      <strong>{{ isFiltered ? '没有找到匹配的实验模块' : '暂无可学习的实验模块' }}</strong>
      <p>{{ isFiltered ? '请尝试更换关键词或筛选条件。' : '教师发布实验后会显示在这里。' }}</p>
    </div>

    <div v-else class="ws-table-wrap" tabindex="0" role="region" aria-label="实验列表表格">
      <table class="ws-table is-stackable catalog-table">
        <thead>
          <tr>
            <th style="width: 34%">实验名称</th>
            <th style="width: 24%">课程</th>
            <th style="width: 19%">最近学习</th>
            <th style="width: 12%">状态</th>
            <th class="is-actions" style="width: 11%">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="module in items" :key="rowKey(module)">
            <td data-label="实验名称">
              <strong class="module-name" :title="module.name">{{ module.name }}</strong>
              <small class="module-kind">{{ kindLabel(module) }}</small>
              <small v-if="windowText(module)" class="module-window ws-mono">{{ windowText(module) }}</small>
            </td>
            <td data-label="课程">
              <span class="course-title">{{ module.course_title || '—' }}</span>
              <small v-if="module.term_name || module.class_name" class="offering-context">
                {{ [module.term_name, module.class_name].filter(Boolean).join(' · ') }}
              </small>
            </td>
            <td data-label="最近学习" class="last-learning ws-mono">
              <span>{{ module.last_learning_at ? formatDateTime(module.last_learning_at) : '—' }}</span>
              <small v-if="module.submission_count > 0" class="sub-count">已提交 {{ module.submission_count }} 次</small>
            </td>
            <td data-label="状态">
              <span class="status-label" :class="displayStatus(module).toneClass">
                {{ displayStatus(module).label }}
              </span>
              <small v-if="displayStatus(module).subLabel" class="status-sub">
                {{ displayStatus(module).subLabel }}
              </small>
            </td>
            <td data-label="操作" class="is-actions">
              <button
                type="button"
                class="ws-link enter-button"
                :class="{ 'is-disabled': actionState(module).disabled }"
                :disabled="actionState(module).disabled"
                :aria-disabled="actionState(module).disabled ? 'true' : undefined"
                :title="actionState(module).reason || undefined"
                @click="!actionState(module).disabled && emit('open', module)"
              >
                {{ actionState(module).label }}
              </button>
              <small v-if="actionState(module).reason" class="action-hint">
                {{ actionState(module).reason }}
              </small>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <div class="catalog-pagination">
      <StudentPagination
        :current-page="page"
        :page-count="pageCount"
        :total="total"
        :page-size="10"
        aria-label="实验模块分页"
        @change="emit('page', $event)"
      />
    </div>
  </section>
</template>

<style scoped>
.catalog-section {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.status-tabs {
  margin-bottom: 18px;
}

.tab-count {
  margin-left: 2px;
  color: var(--ws-faint);
  font-size: 12px;
  font-weight: 400;
}

.ws-tab.is-active .tab-count {
  color: var(--ws-primary);
}

.catalog-toolbar {
  margin-bottom: 18px;
  gap: 10px 12px;
}

.filter-select {
  width: 144px;
  flex: 0 0 auto;
}

.filter-select--course {
  width: 168px;
}

.sort-select {
  width: 140px;
  flex: 0 0 auto;
}

.sort-select :deep(.ds-select) {
  height: var(--ws-input-h);
  border-radius: var(--ws-radius);
}

.sort-select :deep(.ds-select-trigger) {
  padding: 0 10px 0 12px;
  border-color: var(--ws-border-strong);
  border-radius: var(--ws-radius);
  background: var(--ws-canvas);
  font-size: var(--ws-body-size);
}

.search-field {
  position: relative;
  display: flex;
  align-items: center;
  flex: 0 1 268px;
  min-width: 200px;
}

.search-icon {
  position: absolute;
  left: 12px;
  color: var(--ws-muted);
  pointer-events: none;
}

.search-input {
  padding-left: 34px;
  padding-right: 32px;
}

.search-clear {
  position: absolute;
  right: 4px;
  width: 28px;
  height: 28px;
  min-width: 28px;
  min-height: 28px;
}

.module-name {
  display: block;
  color: var(--ws-ink);
  font-size: 14px;
  font-weight: 600;
  line-height: 1.45;
  overflow-wrap: anywhere;
}

.module-kind,
.module-window,
.offering-context,
.sub-count {
  display: block;
  margin-top: 2px;
  color: var(--ws-muted);
  font-size: 12px;
  font-weight: 400;
  line-height: 1.4;
}

.course-title {
  display: block;
  color: var(--ws-ink);
  line-height: 1.45;
}

.last-learning {
  color: var(--ws-ink);
  font-size: 13px;
  white-space: nowrap;
}

.status-label {
  font-size: 14px;
  font-weight: 500;
  white-space: nowrap;
}

.status-label.is-primary { color: var(--ws-primary); }
.status-label.is-ink { color: var(--ws-ink); }
.status-label.is-warning { color: var(--ws-warning, #9a5a16); }
.status-label.is-muted { color: var(--ws-muted); }

.status-sub,
.action-hint {
  display: block;
  margin-top: 2px;
  color: var(--ws-muted);
  font-size: 12px;
  line-height: 1.4;
}

.enter-button {
  font-size: 14px;
  white-space: nowrap;
}

.enter-button.is-disabled,
.enter-button:disabled {
  color: var(--ws-muted);
  cursor: not-allowed;
  text-decoration: none;
  opacity: 0.75;
}

.loading-shell {
  border-top: 1px solid var(--ws-border);
}

.skeleton-row {
  display: grid;
  grid-template-columns: 34% 24% 19% 12% 11%;
  align-items: center;
  gap: 12px;
  height: 60px;
  padding: 0 14px;
  border-bottom: 1px solid var(--ws-border);
}

.skeleton-bar {
  height: 12px;
  border-radius: 3px;
  background: #eceee8;
}

.skeleton-name { width: 62%; }
.skeleton-course { width: 58%; }
.skeleton-date { width: 70%; }
.skeleton-status { width: 52px; }
.skeleton-action { width: 56px; justify-self: end; }

.catalog-pagination :deep(.student-pagination) {
  border-top: 0;
  padding: 12px 0 4px;
  min-height: 48px;
}

.catalog-pagination :deep(.student-pagination button) {
  border-radius: var(--ws-radius);
}

.catalog-pagination :deep(.student-pagination button.active) {
  border-color: transparent;
  background: var(--ws-selected);
  color: var(--ws-primary);
  font-weight: 600;
}

@media (max-width: 900px) {
  .search-field {
    flex: 1 1 220px;
    margin-left: 0;
  }
}

@media (max-width: 720px) {
  .filter-select,
  .filter-select--course,
  .sort-select,
  .search-field {
    width: 100%;
    flex: 1 1 100%;
    min-width: 0;
  }
  .sort-select :deep(.ds-select) {
    height: var(--ws-touch-h);
  }
  .skeleton-row {
    grid-template-columns: 1fr auto;
    height: 76px;
  }
  .skeleton-course,
  .skeleton-date,
  .skeleton-status {
    display: none;
  }
}
</style>
