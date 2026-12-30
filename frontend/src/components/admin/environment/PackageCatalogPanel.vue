<script setup>
// 库清单 tab：受控包目录管理（V2 模式下严格只读审计）。
// 表单只包含包元数据（包名/版本/import 名/分类/来源），无 Dockerfile/requirements/pip 参数输入。
import { computed, onMounted, ref } from 'vue'
import AppIcon from '../../ui/AppIcon.vue'
import WsSelect from '../../workspace/WsSelect.vue'
import { environmentsAPI } from '../../../api/environments.js'
import { useAppStore } from '../../../stores/app.js'
import { statusBadge } from '../../../utils/status.js'

const props = defineProps({
  readOnly: { type: Boolean, default: false },
})

const app = useAppStore()
const packages = ref([])
const loading = ref(true)
const showCreate = ref(false)
const editing = ref(null)
const saving = ref(false)
const formError = ref('')
const formFieldErrors = ref([])
const sourceFilter = ref('')
const searchInput = ref('')
const searchQuery = ref('')
let composing = false

const SOURCE_MAP = { pypi: 'PyPI', pytorch_cpu: 'PyTorch CPU' }
const SOURCE_FILTER_OPTIONS = [
  { value: '', label: '全部来源' },
  { value: 'pypi', label: 'PyPI' },
  { value: 'pytorch_cpu', label: 'PyTorch CPU' },
]
const SOURCE_FORM_OPTIONS = [
  { value: 'pypi', label: 'PyPI' },
  { value: 'pytorch_cpu', label: 'PyTorch CPU（官方 CPU index）' },
]
const STATUS_FORM_OPTIONS = [
  { value: 'active', label: '正常' },
  { value: 'inactive', label: '停用' },
]
const PKG_STATUS_MAP = {
  active: { label: '正常', color: 'primary' },
  inactive: { label: '已停用', color: 'muted' },
}

const createForm = ref({
  pip_name: '',
  locked_version: '',
  import_names: '',
  category_tags: '',
  source_key: 'pypi',
})
const editForm = ref({ category_tags: '', status: 'active' })

const filteredPackages = computed(() => {
  const keyword = searchQuery.value.trim().toLowerCase()
  return packages.value.filter((pkg) => {
    if (sourceFilter.value && pkg.source_key !== sourceFilter.value) return false
    if (!keyword) return true
    const haystack = `${pkg.pip_name || ''} ${pkg.locked_version || ''} ${(pkg.category_tags || []).join(' ')}`.toLowerCase()
    return haystack.includes(keyword)
  })
})

function onSearchInput() {
  if (!composing) searchQuery.value = searchInput.value
}

async function fetchPackages() {
  loading.value = true
  try {
    const res = await environmentsAPI.listPackages()
    packages.value = res.data || []
  } catch {
    app.showToast('加载失败', 'error')
  } finally {
    loading.value = false
  }
}

function parseList(value) {
  return String(value || '')
    .split(/[,，]/)
    .map((s) => s.trim())
    .filter(Boolean)
}

function canEditPkg(pkg) {
  if (props.readOnly) return false
  return pkg?.capabilities ? pkg.capabilities.can_edit === true : true
}

function canDeactivatePkg(pkg) {
  if (props.readOnly || pkg?.status !== 'active') return false
  return pkg?.capabilities ? pkg.capabilities.can_deactivate === true : true
}

async function handleCreate() {
  if (props.readOnly || saving.value) return
  formError.value = ''
  formFieldErrors.value = []
  const pipName = createForm.value.pip_name.trim()
  const lockedVersion = createForm.value.locked_version.trim()
  if (!pipName || !lockedVersion) {
    formError.value = '请填写包名与版本'
    if (!pipName) formFieldErrors.value.push({ path: '包名', code: 'required', message: '必填' })
    if (!lockedVersion) formFieldErrors.value.push({ path: '版本', code: 'required', message: '必填' })
    return
  }
  saving.value = true
  try {
    await environmentsAPI.createPackage({
      pip_name: pipName,
      locked_version: lockedVersion,
      import_names: parseList(createForm.value.import_names),
      category_tags: parseList(createForm.value.category_tags),
      source_key: createForm.value.source_key,
    })
    app.showToast('包已创建', 'success')
    showCreate.value = false
    createForm.value = { pip_name: '', locked_version: '', import_names: '', category_tags: '', source_key: 'pypi' }
    fetchPackages()
  } catch (e) {
    const detail = e.response?.data?.detail || {}
    formError.value = detail.message || '创建失败'
    formFieldErrors.value = detail.field_errors || []
    app.showToast(formError.value, 'error')
  } finally {
    saving.value = false
  }
}

function startEdit(pkg) {
  if (!canEditPkg(pkg)) return
  editing.value = pkg
  editForm.value = {
    category_tags: (pkg.category_tags || []).join(', '),
    status: pkg.status,
  }
}

async function handleEditSave() {
  if (props.readOnly || saving.value || !editing.value) return
  saving.value = true
  const patch = {
    category_tags: parseList(editForm.value.category_tags),
    status: editForm.value.status,
  }
  if (!editing.value.referenced) {
    patch.pip_name = editing.value.pip_name
    patch.locked_version = editing.value.locked_version
    patch.import_names = editing.value.import_names
    patch.source_key = editing.value.source_key
  }
  try {
    await environmentsAPI.updatePackage(editing.value.id, patch)
    app.showToast('已保存', 'success')
    editing.value = null
    fetchPackages()
  } catch (e) {
    app.showToast(e.response?.data?.detail?.message || '保存失败', 'error')
  } finally {
    saving.value = false
  }
}

async function handleDeactivate(pkg) {
  if (!canDeactivatePkg(pkg) || saving.value) return
  saving.value = true
  try {
    await environmentsAPI.deactivatePackage(pkg.id)
    app.showToast('包已停用', 'success')
    fetchPackages()
  } catch (e) {
    app.showToast(e.response?.data?.detail?.message || '操作失败', 'error')
  } finally {
    saving.value = false
  }
}

onMounted(fetchPackages)
</script>

<template>
  <div class="panel">
    <div class="ws-toolbar">
      <div class="source-select">
        <WsSelect
          v-model="sourceFilter"
          :options="SOURCE_FILTER_OPTIONS"
          :min-width="152"
          aria-label="按来源筛选"
        />
      </div>
      <div class="ws-toolbar-end pkg-search">
        <AppIcon name="search" :size="15" class="pkg-search-icon" aria-hidden="true" />
        <input
          v-model="searchInput"
          type="search"
          class="ws-input pkg-search-input"
          placeholder="搜索包名"
          aria-label="搜索包名"
          maxlength="100"
          @input="onSearchInput"
          @compositionstart="composing = true"
          @compositionend="composing = false; onSearchInput()"
        />
      </div>
      <button
        v-if="!props.readOnly"
        type="button"
        class="ws-btn ws-btn-primary create-pkg-btn"
        @click="showCreate = !showCreate; formError = ''; formFieldErrors = []"
      >
        {{ showCreate ? '取消' : '新建包' }}
      </button>
    </div>

    <section v-if="showCreate && !props.readOnly" class="inline-panel pkg-form" aria-label="新建受控包">
      <div v-if="formError" class="ws-alert is-danger form-error" role="alert">
        <strong>{{ formError }}</strong>
        <ul v-if="formFieldErrors.length">
          <li v-for="field in formFieldErrors" :key="`${field.path}-${field.code}`">{{ field.path }}：{{ field.message }}</li>
        </ul>
      </div>
      <div class="form-grid">
        <label class="ws-field">
          <span>包名 *</span>
          <input v-model="createForm.pip_name" class="ws-input ws-mono" name="pip_name" placeholder="如 numpy" />
        </label>
        <label class="ws-field">
          <span>版本 *</span>
          <input v-model="createForm.locked_version" class="ws-input ws-mono" name="locked_version" placeholder="精确版本，如 2.1.3" />
        </label>
        <label class="ws-field">
          <span>import 名</span>
          <input v-model="createForm.import_names" class="ws-input ws-mono" name="import_names" placeholder="逗号分隔，如 numpy, numpy.testing" />
        </label>
        <label class="ws-field">
          <span>分类</span>
          <input v-model="createForm.category_tags" class="ws-input" name="category_tags" placeholder="逗号分隔，如 data" />
        </label>
        <div class="ws-field">
          <label for="pkg-source-key">来源</label>
          <WsSelect id="pkg-source-key" v-model="createForm.source_key" :options="SOURCE_FORM_OPTIONS" aria-label="来源" />
        </div>
      </div>
      <div class="form-actions">
        <button type="button" class="ws-btn ws-btn-primary submit-btn" :disabled="saving" @click="handleCreate">
          {{ saving ? '创建中…' : '确认创建' }}
        </button>
      </div>
    </section>

    <section v-if="editing && !props.readOnly" class="inline-panel pkg-form" aria-label="编辑受控包">
      <h3 class="form-title">编辑包：{{ editing.pip_name }}=={{ editing.locked_version }}</h3>
      <p v-if="editing.referenced" class="ws-alert is-warning edit-hint">
        该包已被环境版本引用：修改将创建新目录版本，历史环境不变。
      </p>
      <p v-else class="ws-help edit-hint">
        该包未被任何环境版本引用，可修改分类与状态；核心字段变更将原地生效。
      </p>
      <div class="form-grid">
        <label class="ws-field">
          <span>分类</span>
          <input v-model="editForm.category_tags" class="ws-input" name="category_tags" placeholder="逗号分隔" />
        </label>
        <div class="ws-field">
          <label for="pkg-edit-status">状态</label>
          <WsSelect id="pkg-edit-status" v-model="editForm.status" :options="STATUS_FORM_OPTIONS" aria-label="状态" />
        </div>
      </div>
      <div class="form-actions">
        <button type="button" class="ws-btn ws-btn-primary submit-btn" :disabled="saving" @click="handleEditSave">保存</button>
        <button type="button" class="ws-btn" @click="editing = null">取消</button>
      </div>
    </section>

    <div v-if="loading" class="skel-list" aria-busy="true">
      <div v-for="i in 4" :key="i" class="skel-row"></div>
    </div>
    <div v-else-if="!filteredPackages.length" class="ws-empty">
      <strong>{{ searchQuery || sourceFilter ? '没有匹配的包条目' : '暂无包目录条目' }}</strong>
      <p>{{ searchQuery || sourceFilter ? '尝试放宽搜索关键词或来源筛选。' : '当前目录还没有受控包记录。' }}</p>
    </div>
    <div v-else class="ws-table-wrap" tabindex="0" role="region" aria-label="受控库清单">
      <table class="ws-table is-stackable">
        <thead>
          <tr>
            <th scope="col">包名称</th>
            <th scope="col">版本</th>
            <th scope="col">import 名</th>
            <th scope="col">分类</th>
            <th scope="col">来源</th>
            <th scope="col">状态</th>
            <th scope="col" class="is-actions">{{ props.readOnly ? '访问方式' : '操作' }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="pkg in filteredPackages" :key="pkg.id">
            <td data-label="包名称">
              <span class="pkg-name ws-mono">{{ pkg.pip_name }}</span>
              <span v-if="pkg.referenced" class="ws-badge is-primary ref-badge" title="已被环境版本引用">已引用</span>
            </td>
            <td data-label="版本" class="is-numeric">{{ pkg.locked_version }}</td>
            <td data-label="import 名" class="ws-mono ws-muted">{{ (pkg.import_names || []).join(', ') || '—' }}</td>
            <td data-label="分类">{{ (pkg.category_tags || []).join('、') || '—' }}</td>
            <td data-label="来源">{{ SOURCE_MAP[pkg.source_key] || pkg.source_key }}</td>
            <td data-label="状态">
              <span class="st-text" :class="`is-${statusBadge(PKG_STATUS_MAP, pkg.status).color}`">
                {{ statusBadge(PKG_STATUS_MAP, pkg.status).label }}
              </span>
            </td>
            <td :data-label="props.readOnly ? '访问方式' : '操作'" class="is-actions actions-cell">
              <span v-if="props.readOnly" class="ws-muted">只读</span>
              <template v-else>
                <button v-if="canEditPkg(pkg)" type="button" class="ws-link edit-pkg-btn" @click="startEdit(pkg)">编辑</button>
                <button
                  v-if="canDeactivatePkg(pkg)"
                  type="button"
                  class="ws-link is-danger deactivate-btn"
                  @click="handleDeactivate(pkg)"
                >
                  停用
                </button>
              </template>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <p v-if="props.readOnly" class="ws-alert audit-note">
      请从对应环境的草稿修改依赖。历史版本的清单不随新草稿更新，本页仅用于只读审计。
    </p>
  </div>
</template>

<style scoped>
.panel { display: flex; flex-direction: column; gap: 18px; }
.source-select { width: 156px; flex: none; }
.pkg-search { position: relative; width: 250px; max-width: 100%; }
.pkg-search-icon {
  position: absolute;
  left: 12px;
  top: 50%;
  transform: translateY(-50%);
  color: var(--ws-muted);
  pointer-events: none;
}
.pkg-search-input { padding-left: 34px; }

.inline-panel {
  padding: 18px 0;
  border-top: 1px solid var(--ws-border);
  border-bottom: 1px solid var(--ws-border);
}
.form-error { margin-bottom: 14px; }
.form-error ul { margin: 6px 0 0; padding-left: 18px; }
.form-title { margin: 0 0 10px; font-size: 15px; font-weight: 600; }
.edit-hint { margin: 0 0 14px; }
.form-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 14px; }
.form-actions { display: flex; gap: 10px; margin-top: 14px; }

.pkg-name { font-weight: 600; color: var(--ws-ink); }
.ref-badge { margin-left: 8px; }
.st-text { font-weight: 500; white-space: nowrap; }
.st-text.is-primary { color: var(--ws-primary); }
.st-text.is-muted { color: var(--ws-muted); }

.actions-cell { white-space: nowrap; }
.actions-cell .ws-link + .ws-link { margin-left: 14px; }
.ws-link.is-danger { color: var(--ws-danger); }

.skel-list { border-top: 1px solid var(--ws-border); }
.skel-row { height: var(--ws-row-h); border-bottom: 1px solid var(--ws-border); background: #f4f5f1; }

.audit-note {
  margin: 0;
  border-left-color: var(--ws-muted);
  background: var(--ws-surface-subtle);
  color: var(--ws-ink);
}

@media (max-width: 720px) {
  .pkg-search { width: 100%; margin-left: 0; }
}
</style>
