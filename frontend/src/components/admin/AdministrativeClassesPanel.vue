<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId, watch } from 'vue'
import { administrativeAPI } from '../../api/administrative.js'
import { errorMessage } from '../../api/accountManagement.js'
import { useRouter } from 'vue-router'
import AppIcon from '../ui/AppIcon.vue'
import WsDialog from '../workspace/WsDialog.vue'
import WsDrawer from '../workspace/WsDrawer.vue'
import WsActionMenu from '../workspace/WsActionMenu.vue'
import WsPagination from '../workspace/WsPagination.vue'
import AdministrativeRosterPanel from './AdministrativeRosterPanel.vue'

defineProps({
  embedded: { type: Boolean, default: false },
})
const emit = defineEmits(['state-change'])

const router = useRouter()
const dialogId = useId()

const majors = ref([])
const classes = ref([])
const total = ref(0)
const page = ref(1)
const pageSize = 20
const loading = ref(true)
const loadError = ref('')
const filters = ref({ q: '', major_id: '', entry_year: '', status: 'active' })

const selected = ref(null)
const rosterPanelRef = ref(null)
const majorsDrawerOpen = ref(false)
const action = ref(null)
const busy = ref(false)
const dialogError = ref('')
const notice = ref('')
const majorActiveClassCount = ref(null)
const checkingMajorClasses = ref(false)

let generation = 0
let majorCheckGeneration = 0
let searchTimer = null
let composing = false

const availableMajors = computed(() => majors.value.filter(m => m.status === 'active'))
const hasActiveFilters = computed(() => Boolean(
  filters.value.q.trim()
  || filters.value.major_id
  || String(filters.value.entry_year || '').trim()
  || filters.value.status !== 'active',
))

const actionTitle = computed(() => {
  if (!action.value) return ''
  if (action.value.kind === 'major') return action.value.row ? '编辑专业' : '新建专业'
  return action.value.row ? '编辑行政班' : '新建行政班'
})

const classMemberCount = computed(() => (
  action.value?.kind === 'class' && action.value.row
    ? Number(action.value.row.student_count || 0)
    : 0
))

const archiveBlockedReason = computed(() => {
  const a = action.value
  if (!a?.row || a.status !== 'archived' || a.row.status === 'archived') return ''
  if (a.kind === 'class' && classMemberCount.value > 0) {
    return `当前仍有 ${classMemberCount.value} 名有效成员，无法直接归档，请先办理离班或学籍转班。`
  }
  if (a.kind === 'major' && Number(majorActiveClassCount.value || 0) > 0) {
    return `该专业下仍有 ${majorActiveClassCount.value} 个在用行政班，无法直接归档，请先归档全部下属行政班。`
  }
  return ''
})

const archiveWarningHint = computed(() => {
  const a = action.value
  if (!a?.row || a.row.status === 'archived' || archiveBlockedReason.value) return ''
  if (a.kind === 'class' && classMemberCount.value > 0) {
    return `当前还有 ${classMemberCount.value} 名有效成员。归档前请先处理成员归属。`
  }
  if (a.kind === 'major' && Number(majorActiveClassCount.value || 0) > 0) {
    return `该专业下当前还有 ${majorActiveClassCount.value} 个在用行政班。归档前请先归档下属行政班。`
  }
  return ''
})

const canSubmitAction = computed(() => {
  const a = action.value
  if (!a || busy.value || archiveBlockedReason.value) return false
  if (!String(a.code || '').trim() || !String(a.name || '').trim()) return false
  if (a.kind === 'class' && (!a.major_id || !String(a.entry_year || '').trim())) return false
  if (a.row && !String(a.reason || '').trim()) return false
  return true
})

const rosterSubtitle = computed(() => {
  if (!selected.value) return ''
  const parts = [
    selected.value.major?.name || '未记录专业',
    selected.value.entry_year ? `${selected.value.entry_year} 级` : '',
    selected.value.student_count != null ? `${selected.value.student_count} 人` : '',
  ].filter(Boolean)
  return parts.join(' / ')
})

function emitHeaderState() {
  emit('state-change', {
    hasActiveMajors: availableMajors.value.length > 0,
    loading: loading.value,
  })
}

async function loadMajors() {
  const result = []
  for (let p = 1; ; p++) {
    const { data } = await administrativeAPI.listMajors({ page: p, page_size: 100 })
    result.push(...(data.items || []))
    if (result.length >= Number(data.total || 0) || !(data.items || []).length) break
  }
  majors.value = result
  emitHeaderState()
}

async function load() {
  const request = ++generation
  loading.value = true
  loadError.value = ''
  emitHeaderState()
  try {
    const { data } = await administrativeAPI.listClasses({
      page: page.value,
      page_size: pageSize,
      q: filters.value.q.trim() || undefined,
      major_id: filters.value.major_id || undefined,
      entry_year: filters.value.entry_year || undefined,
      status: filters.value.status || undefined,
    })
    if (request !== generation) return
    const last = Math.max(1, Math.ceil(Number(data.total || 0) / pageSize))
    if (page.value > last && Number(data.total || 0) > 0) {
      page.value = last
      return load()
    }
    classes.value = data.items || []
    total.value = Number(data.total || 0)
    if (selected.value) {
      selected.value = classes.value.find(c => c.id === selected.value.id) || selected.value
    }
  } catch (e) {
    if (request === generation) {
      loadError.value = errorMessage(e)
      classes.value = []
      total.value = 0
    }
  } finally {
    if (request === generation) {
      loading.value = false
      emitHeaderState()
    }
  }
}

function applyFilters() {
  clearTimeout(searchTimer)
  page.value = 1
  load()
}

function resetFilters() {
  clearTimeout(searchTimer)
  filters.value = { q: '', major_id: '', entry_year: '', status: 'active' }
  page.value = 1
  load()
}

function onSearchInput() {
  if (composing) return
  clearTimeout(searchTimer)
  searchTimer = setTimeout(() => {
    page.value = 1
    load()
  }, 250)
}

function onCompositionStart() {
  composing = true
  clearTimeout(searchTimer)
}

function onCompositionEnd() {
  composing = false
  onSearchInput()
}

function changePage(next) {
  page.value = next
  load()
}

async function checkMajorActiveClasses(majorId) {
  const ticket = ++majorCheckGeneration
  majorActiveClassCount.value = null
  checkingMajorClasses.value = true
  try {
    const { data } = await administrativeAPI.listClasses({ major_id: majorId, status: 'active', page: 1, page_size: 1 })
    if (ticket === majorCheckGeneration) {
      majorActiveClassCount.value = Number(data.total || 0)
    }
  } catch {
    if (ticket === majorCheckGeneration) {
      // Fallback to currently loaded classes if check fails; backend remains final authority.
      majorActiveClassCount.value = classes.value.filter(
        c => Number(c.major_id) === Number(majorId) && c.status === 'active',
      ).length || null
    }
  } finally {
    if (ticket === majorCheckGeneration) checkingMajorClasses.value = false
  }
}

function begin(kind, row = null, presetStatus = null) {
  if (kind === 'class' && !row && !availableMajors.value.length) return
  dialogError.value = ''
  notice.value = ''
  majorCheckGeneration++
  majorActiveClassCount.value = null
  checkingMajorClasses.value = false
  action.value = {
    kind,
    row,
    code: row?.code || '',
    name: row?.name || '',
    major_id: row?.major_id ? String(row.major_id) : '',
    entry_year: row?.entry_year || new Date().getFullYear(),
    status: presetStatus || row?.status || 'active',
    reason: '',
  }
  if (kind === 'major' && row && row.status === 'active') {
    checkMajorActiveClasses(row.id)
  }
}

function closeAction() {
  if (busy.value) return
  majorCheckGeneration++
  action.value = null
  dialogError.value = ''
}

function openRosterFromDialog() {
  const row = action.value?.row
  if (!row || busy.value) return
  action.value = null
  dialogError.value = ''
  selected.value = row
}

async function apply() {
  if (!canSubmitAction.value) return
  busy.value = true
  dialogError.value = ''
  try {
    const a = action.value
    const payload = { code: a.code.trim(), name: a.name.trim() }
    if (a.kind === 'class') {
      payload.major_id = Number(a.major_id)
      payload.entry_year = Number(a.entry_year)
    }
    if (a.row) {
      payload.status = a.status
      payload.reason = a.reason.trim()
    }
    if (a.kind === 'major') {
      if (a.row) await administrativeAPI.updateMajor(a.row.id, payload)
      else await administrativeAPI.createMajor(payload)
    } else if (a.row) {
      await administrativeAPI.updateClass(a.row.id, payload)
    } else {
      await administrativeAPI.createClass(payload)
    }
    notice.value = `${actionTitle.value}已保存。`
    action.value = null
    await loadMajors()
    await load()
  } catch (e) {
    dialogError.value = errorMessage(e)
  } finally {
    busy.value = false
  }
}

function rowMenuItems(klass) {
  const items = [
    { key: 'roster', label: '查看成员' },
    { key: 'edit', label: '编辑行政班' },
  ]
  if (klass.status === 'active') {
    items.push({ key: 'import', label: '导入班内学生' })
    items.push({
      key: 'archive',
      label: '归档行政班',
      hint: Number(klass.student_count || 0) > 0 ? `仍有 ${klass.student_count} 名有效成员` : undefined,
      dividerBefore: true,
      danger: true,
    })
  } else {
    items.push({ key: 'restore', label: '恢复在用', dividerBefore: true })
  }
  return items
}

function onRowMenuSelect(item, klass) {
  if (item.key === 'roster') selected.value = klass
  else if (item.key === 'edit') begin('class', klass)
  else if (item.key === 'import') router.push({ path: '/admin/accounts', query: { administrative_class_id: klass.id } })
  else if (item.key === 'archive') begin('class', klass, 'archived')
  else if (item.key === 'restore') begin('class', klass, 'active')
}

function focusAddMember() {
  nextTick(() => rosterPanelRef.value?.focusSearch?.())
}

watch(() => [filters.value.major_id, filters.value.status], () => {
  applyFilters()
})

defineExpose({
  openCreateMajor: () => begin('major'),
  openCreateClass: () => begin('class'),
})

onMounted(async () => {
  try {
    await loadMajors()
    await load()
  } catch (e) {
    loadError.value = errorMessage(e)
    loading.value = false
    emitHeaderState()
  }
})

onBeforeUnmount(() => {
  generation++
  majorCheckGeneration++
  clearTimeout(searchTimer)
})
</script>

<template>
  <section class="admin-panel" aria-label="专业与行政班管理">
    <header v-if="!embedded" class="admin-section-head">
      <div>
        <h2>专业与行政班</h2>
        <p class="admin-muted">行政班跨学期保留，用于维护学生长期学籍归属；课程教学名单请前往授课安排。</p>
      </div>
      <div class="admin-actions">
        <button type="button" class="ws-btn" @click="begin('major')">新建专业</button>
        <button
          type="button"
          class="ws-btn ws-btn-primary"
          :disabled="!availableMajors.length"
          :title="!availableMajors.length ? '请先新建在用专业后再创建行政班' : undefined"
          @click="begin('class')"
        >
          <AppIcon name="plus" :size="15" aria-hidden="true" />
          新建行政班
        </button>
      </div>
    </header>

    <div v-if="!loading && !availableMajors.length && !loadError" class="ws-alert is-info acad-inline-banner" role="status">
      <span>尚未建立在用专业，请先新建专业档案后再创建行政班。</span>
      <button type="button" class="ws-link" @click="begin('major')">新建专业</button>
    </div>

    <div v-if="loadError" class="ws-alert is-danger acad-inline-banner" role="alert">
      <span>{{ loadError }}</span>
      <button type="button" class="ws-link" @click="load">重试</button>
    </div>

    <div v-if="notice" class="ws-alert" role="status">{{ notice }}</div>

    <form class="admin-toolbar" role="search" @submit.prevent="applyFilters">
      <select v-model="filters.major_id" class="acad-native-select" aria-label="按专业筛选">
        <option value="">全部专业</option>
        <option v-for="m in majors" :key="m.id" :value="String(m.id)">
          {{ m.name }}{{ m.status === 'archived' ? '（已归档）' : '' }}
        </option>
      </select>

      <input
        v-model="filters.entry_year"
        class="ws-input acad-year-input"
        type="number"
        min="1900"
        max="9999"
        placeholder="入学年份"
        aria-label="按入学年份筛选"
        @change="applyFilters"
      />

      <select v-model="filters.status" class="acad-native-select" aria-label="按状态筛选">
        <option value="active">在用</option>
        <option value="archived">已归档</option>
        <option value="">全部状态</option>
      </select>

      <button v-if="hasActiveFilters" type="button" class="ws-btn ws-btn-text ws-btn-sm" @click="resetFilters">
        重置
      </button>

      <label class="acad-search ws-toolbar-end">
        <AppIcon name="search" :size="16" aria-hidden="true" />
        <input
          v-model="filters.q"
          type="text"
          maxlength="80"
          placeholder="班名或编码"
          aria-label="搜索行政班名称或编码"
          @input="onSearchInput"
          @compositionstart="onCompositionStart"
          @compositionend="onCompositionEnd"
        />
        <button
          v-if="filters.q"
          type="button"
          class="acad-search-clear"
          aria-label="清空搜索"
          @click="filters.q = ''; applyFilters()"
        >
          <AppIcon name="close" :size="14" aria-hidden="true" />
        </button>
      </label>
    </form>

    <div v-if="loading" class="acad-loading" role="status" aria-label="正在加载行政班">
      <span v-for="i in 5" :key="i"></span>
    </div>

    <div v-else-if="!classes.length && !loadError" class="ws-empty">
      <strong>{{ hasActiveFilters ? '没有符合条件的行政班' : '暂无行政班' }}</strong>
      <p>{{ hasActiveFilters ? '请调整筛选条件后重试。' : '行政班用于长期管理学生学籍归属，与课程教学班分开维护。' }}</p>
      <button v-if="hasActiveFilters" type="button" class="ws-btn ws-btn-sm" @click="resetFilters">清除筛选</button>
      <button v-else-if="availableMajors.length" type="button" class="ws-btn ws-btn-primary ws-btn-sm" @click="begin('class')">新建行政班</button>
    </div>

    <div v-else-if="classes.length" class="ws-table-wrap">
      <table class="ws-table is-stackable">
        <thead>
          <tr>
            <th scope="col">行政班</th>
            <th scope="col">专业</th>
            <th scope="col">入学年份</th>
            <th scope="col">在班人数</th>
            <th scope="col">状态</th>
            <th scope="col" class="is-actions">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="klass in classes" :key="klass.id">
            <td data-label="行政班">
              <button type="button" class="acad-cell-primary acad-cell-btn" @click="selected = klass">
                <strong>{{ klass.name }}</strong>
                <small>{{ klass.code }}</small>
              </button>
            </td>
            <td data-label="专业">{{ klass.major?.name || '—' }}</td>
            <td data-label="入学年份" class="is-numeric">{{ klass.entry_year }}</td>
            <td data-label="在班人数" class="is-numeric">{{ klass.student_count ?? 0 }} 人</td>
            <td data-label="状态">
              <span :class="klass.status === 'active' ? 'acad-status-active' : 'acad-status-muted'">
                {{ klass.status === 'active' ? '在用' : '已归档' }}
              </span>
            </td>
            <td data-label="操作" class="is-actions">
              <div class="acad-row-actions">
                <button type="button" class="ws-link" @click="selected = klass">成员</button>
                <button type="button" class="ws-link" @click="begin('class', klass)">编辑</button>
                <WsActionMenu
                  :items="rowMenuItems(klass)"
                  :label="`更多 ${klass.name} 操作`"
                  @select="onRowMenuSelect($event, klass)"
                />
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <div v-if="!loading && !loadError && total > 0" class="acad-table-foot">
      <WsPagination
        :page="page"
        :page-size="pageSize"
        :total="total"
        :show-page-size="false"
        aria-label="行政班列表分页"
        @change="changePage"
      />
    </div>

    <div class="acad-footer-link">
      <button type="button" class="ws-link" @click="majorsDrawerOpen = true">
        维护专业目录
        <AppIcon name="chevron-right" :size="15" aria-hidden="true" />
      </button>
    </div>

    <!-- AD16: 行政班成员抽屉 -->
    <WsDrawer
      :model-value="!!selected"
      :title="selected ? `${selected.name} · 成员` : '行政班成员'"
      :subtitle="rosterSubtitle"
      :width="560"
      @update:model-value="val => { if (!val) selected = null }"
    >
      <AdministrativeRosterPanel
        v-if="selected"
        ref="rosterPanelRef"
        :klass="selected"
        in-drawer
        @close="selected = null"
        @changed="load"
      />
      <template #footer="{ close }">
        <button type="button" class="ws-btn" @click="close('button')">关闭</button>
        <button
          v-if="selected?.status === 'active'"
          type="button"
          class="ws-btn ws-btn-primary"
          @click="focusAddMember"
        >
          添加成员
        </button>
      </template>
    </WsDrawer>

    <!-- 专业目录抽屉 -->
    <WsDrawer
      v-model="majorsDrawerOpen"
      title="专业目录"
      subtitle="专业与行政班跨学期延续，归档专业前需先归档全部在用行政班。"
      :width="500"
    >
      <div v-if="!majors.length" class="ws-empty">
        <strong>暂无专业</strong>
        <p>请先建立专业档案，用于管理行政班的专业归属。</p>
      </div>
      <ul v-else class="admin-options">
        <li v-for="m in majors" :key="m.id">
          <div class="acad-cell-primary">
            <strong>{{ m.name }}</strong>
            <small>{{ m.code }} · {{ m.status === 'active' ? '在用' : '已归档' }}</small>
          </div>
          <button type="button" class="ws-link" @click="begin('major', m)">编辑</button>
        </li>
      </ul>
      <template #footer="{ close }">
        <button type="button" class="ws-btn" @click="close('button')">关闭</button>
        <button type="button" class="ws-btn ws-btn-primary" @click="begin('major')">新建专业</button>
      </template>
    </WsDrawer>

    <!-- AD15: 新建 / 编辑专业或行政班 -->
    <WsDialog
      :model-value="!!action"
      :title="actionTitle"
      size="form"
      :busy="busy"
      :close-on-backdrop="!busy"
      @update:model-value="val => { if (!val) closeAction() }"
    >
      <form v-if="action" :id="`${dialogId}-form`" class="acad-form" @submit.prevent="apply">
        <fieldset class="acad-fieldset" :disabled="busy">
          <div v-if="dialogError" class="ws-alert is-danger" role="alert">{{ dialogError }}</div>

          <template v-if="action.kind === 'class'">
            <div class="ws-field">
              <label :for="`${dialogId}-major`">所属专业<span class="acad-required" aria-hidden="true">*</span></label>
              <select
                :id="`${dialogId}-major`"
                v-model="action.major_id"
                class="acad-native-select"
                required
              >
                <option value="">请选择专业</option>
                <option
                  v-for="m in majors"
                  :key="m.id"
                  :value="String(m.id)"
                  :disabled="m.status !== 'active' && String(m.id) !== String(action.row?.major_id || '')"
                >
                  {{ m.name }} · {{ m.code }}{{ m.status !== 'active' ? '（已归档）' : '' }}
                </option>
              </select>
            </div>

            <div class="acad-form-row">
              <div class="ws-field">
                <label :for="`${dialogId}-year`">入学年份<span class="acad-required" aria-hidden="true">*</span></label>
                <input
                  :id="`${dialogId}-year`"
                  v-model="action.entry_year"
                  class="ws-input"
                  type="number"
                  min="1900"
                  max="9999"
                  required
                />
              </div>
              <div class="ws-field">
                <label :for="`${dialogId}-code`">班级编码<span class="acad-required" aria-hidden="true">*</span></label>
                <input
                  :id="`${dialogId}-code`"
                  v-model="action.code"
                  class="ws-input"
                  placeholder="例如：DATA-2024-01"
                  maxlength="80"
                  required
                />
              </div>
            </div>

            <div class="ws-field">
              <label :for="`${dialogId}-name`">行政班名称<span class="acad-required" aria-hidden="true">*</span></label>
              <input
                :id="`${dialogId}-name`"
                v-model="action.name"
                class="ws-input"
                placeholder="例如：大数据 1 班"
                maxlength="160"
                required
              />
            </div>
          </template>

          <template v-else>
            <div class="ws-field">
              <label :for="`${dialogId}-code`">专业编码<span class="acad-required" aria-hidden="true">*</span></label>
              <input
                :id="`${dialogId}-code`"
                v-model="action.code"
                class="ws-input"
                placeholder="例如：DATA"
                maxlength="80"
                required
              />
            </div>
            <div class="ws-field">
              <label :for="`${dialogId}-name`">专业名称<span class="acad-required" aria-hidden="true">*</span></label>
              <input
                :id="`${dialogId}-name`"
                v-model="action.name"
                class="ws-input"
                placeholder="例如：大数据专业"
                maxlength="160"
                required
              />
            </div>
          </template>

          <template v-if="action.row">
            <div class="ws-field">
              <label :for="`${dialogId}-status`">状态</label>
              <select :id="`${dialogId}-status`" v-model="action.status" class="acad-native-select">
                <option value="active">在用</option>
                <option value="archived">已归档</option>
              </select>
            </div>

            <p v-if="action.kind === 'major' && checkingMajorClasses" class="ws-help" role="status">
              正在检查下属行政班状态…
            </p>

            <div v-if="archiveBlockedReason" class="ws-alert is-danger acad-inline-banner" role="alert">
              <span>{{ archiveBlockedReason }}</span>
              <button
                v-if="action.kind === 'class'"
                type="button"
                class="ws-link"
                @click="openRosterFromDialog"
              >
                查看成员
              </button>
            </div>
            <div v-else-if="archiveWarningHint" class="ws-alert is-warning acad-inline-banner" role="status">
              <span>{{ archiveWarningHint }}</span>
              <button
                v-if="action.kind === 'class'"
                type="button"
                class="ws-link"
                @click="openRosterFromDialog"
              >
                查看成员
              </button>
            </div>

            <div class="ws-field">
              <label :for="`${dialogId}-reason`">操作原因<span class="acad-required" aria-hidden="true">*</span></label>
              <input
                :id="`${dialogId}-reason`"
                v-model="action.reason"
                class="ws-input"
                placeholder="请说明本次修改的原因"
                maxlength="500"
                required
              />
            </div>
          </template>
        </fieldset>
      </form>
      <template #footer>
        <button type="button" class="ws-btn" data-cancel :disabled="busy" @click="closeAction">取消</button>
        <button
          type="submit"
          :form="`${dialogId}-form`"
          class="ws-btn ws-btn-primary"
          :disabled="!canSubmitAction"
        >
          {{ busy ? '保存中…' : action?.row ? '保存修改' : '确认创建' }}
        </button>
      </template>
    </WsDialog>
  </section>
</template>
