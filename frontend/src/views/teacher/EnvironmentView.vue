<script setup>
import { computed, onMounted, ref } from 'vue'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import { environmentsAPI } from '../../api/environments.js'

const options = ref([])
const loading = ref(true)
const failed = ref(false)
const selectedId = ref(null)
const packageQuery = ref('')
const expanded = ref(true)

const EFFECTIVE_SCOPE_LABELS = {
  teacher_selectable: '新建任务可选当前版本',
  bound_history: '仅已绑定历史任务使用',
}

function packageImportNames(pkg) {
  const raw = Array.isArray(pkg?.import_names)
    ? pkg.import_names
    : (pkg?.import_name ? [pkg.import_name] : [])
  const seen = new Set()
  const names = []
  for (const item of raw) {
    const name = typeof item === 'string' ? item.trim() : ''
    if (name && !seen.has(name)) {
      seen.add(name)
      names.push(name)
    }
  }
  return names
}

function packageKey(pkg) {
  return pkg?.pip_name || packageImportNames(pkg)[0] || pkg?.locked_version || ''
}

function packageLabel(pkg) {
  const pipName = pkg?.pip_name || ''
  const imports = packageImportNames(pkg)
  if (!pipName) return imports.join(', ')
  const extraImports = imports.filter(name => name.toLocaleLowerCase() !== pipName.toLocaleLowerCase())
  return extraImports.length ? `${pipName} (import: ${extraImports.join(', ')})` : pipName
}

function effectiveScopeLabel(option) {
  if (option?.scope) return EFFECTIVE_SCOPE_LABELS[option.scope] || option.scope
  if (option?.effective_scope) return EFFECTIVE_SCOPE_LABELS[option.effective_scope] || option.effective_scope
  return '新建任务可选当前版本'
}

const selected = computed(() => options.value.find(option => option.environment_version_id === selectedId.value) || options.value[0] || null)
const selectedPackages = computed(() => (selected.value?.packages || []).filter(pkg => {
  const q = packageQuery.value.trim().toLocaleLowerCase()
  if (!q) return true
  const imports = packageImportNames(pkg).join(' ')
  return `${imports} ${pkg.pip_name || ''} ${pkg.locked_version || ''}`.toLocaleLowerCase().includes(q)
}))
function pythonLabel(option) {
  return option.python_version || option.runtime_version || '未提供'
}
function statusLabel(option) {
  if (option.available === false || option.installed === false || option.availability === 'not_installed' || option.status === 'unavailable') return '未预装'
  return '可用'
}
function statusAvailable(option) { return statusLabel(option) === '可用' }
function memoryLabel(option) {
  return option.minimum_memory_mb == null ? '未提供' : `${option.minimum_memory_mb} MB`
}
async function load() {
  loading.value = true
  failed.value = false
  try {
    const res = await environmentsAPI.listAvailable()
    options.value = Array.isArray(res.data) ? res.data : res.data?.items || []
    if (!options.value.some(option => option.environment_version_id === selectedId.value)) selectedId.value = options.value[0]?.environment_version_id ?? null
  } catch {
    failed.value = true
  } finally {
    loading.value = false
  }
}
function choose(option) {
  if (selectedId.value === option.environment_version_id && expanded.value) { expanded.value = false; return }
  selectedId.value = option.environment_version_id
  expanded.value = true
  packageQuery.value = ''
}
onMounted(load)
</script>

<template>
  <AppLayout content-mode="list">
    <section class="ta-page env-page">
      <header class="ta-page-head">
        <div>
          <h1 class="ta-page-title">运行环境</h1>
          <p class="ta-page-sub">查看授课可用的环境版本、内存要求和教学库。</p>
        </div>
      </header>

      <div v-if="failed && !options.length" class="ta-empty" role="alert"><strong>运行环境加载失败</strong><p>当前无法确认可用档位，请重试。</p><button type="button" class="ta-btn" @click="load">重试</button></div>
      <div v-else class="ta-panel">
        <div class="ta-table-wrap">
          <table class="ta-table env-table">
            <thead><tr><th>环境</th><th>当前版本</th><th>Python</th><th>最低内存</th><th>可用状态</th><th class="is-actions">操作</th></tr></thead>
            <tbody>
              <tr v-if="loading"><td colspan="6"><div class="ta-empty" role="status"><strong>正在加载可用环境…</strong></div></td></tr>
              <tr v-else-if="!options.length"><td colspan="6"><div class="ta-empty"><strong>暂无可用的运行环境</strong><p>管理员尚未发布环境版本。教师端只读，不会在此处构建环境。</p></div></td></tr>
              <template v-else>
              <tr v-for="option in options" :key="option.environment_version_id" :class="{ 'is-selected': selected?.environment_version_id === option.environment_version_id }">
                <td><strong>{{ option.display_name || option.slug }}</strong><small>{{ option.description || option.slug }}</small></td>
                <td class="is-numeric">v{{ option.version_number }}</td>
                <td class="is-numeric">{{ pythonLabel(option) }}</td>
                <td class="is-numeric">{{ memoryLabel(option) }}</td>
                <td><span class="ta-badge" :class="statusAvailable(option) ? 'is-green' : 'is-warn'">{{ statusLabel(option) }}</span></td>
                <td class="is-actions"><button type="button" class="ta-link" :aria-expanded="selected?.environment_version_id === option.environment_version_id && expanded" @click="choose(option)">{{ selected?.environment_version_id === option.environment_version_id && expanded ? '收起' : '查看详情' }} <AppIcon :name="selected?.environment_version_id === option.environment_version_id && expanded ? 'chevron-up' : 'chevron-down'" :size="14" /></button></td>
              </tr>
              </template>
            </tbody>
          </table>
        </div>
      </div>

      <div v-if="selected && expanded" class="env-detail">
        <section class="env-detail-main">
          <h2>{{ selected.display_name || selected.slug }} · v{{ selected.version_number }}</h2>
          <p class="env-desc">{{ selected.description || '当前版本未提供详细说明。' }}</p>
          <div class="ta-alert is-info" style="background:#f4f5f1;border-left-color:#87938b;color:#44504b">
            {{ selectedPackages.length && packageQuery ? `找到 ${selectedPackages.length} 个匹配的预装包` : (selected.packages?.length ? `已记录 ${selected.packages.length} 个预装包及版本。` : '当前版本未提供预装包明细。具体可用库以环境发布清单为准。') }}
          </div>
          <div v-if="selected.packages?.length" style="margin-top:18px">
            <label class="ta-field" style="max-width:360px">
              <span>检索预装包</span>
              <input v-model="packageQuery" class="ta-input" type="search" placeholder="输入 import 名称、包名或版本" />
            </label>
            <div class="package-list">
              <span v-for="pkg in selectedPackages" :key="packageKey(pkg)" class="ta-badge">
                {{ packageLabel(pkg) }} <template v-if="pkg.locked_version"> {{ pkg.locked_version }}</template>
              </span>
              <p v-if="!selectedPackages.length" class="ta-help">没有匹配的预装包。</p>
            </div>
          </div>
          <dl v-if="selected.capabilities?.length" class="capability-list">
            <div v-for="capability in selected.capabilities" :key="capability"><dt>能力</dt><dd>{{ capability }}</dd></div>
          </dl>
          <dl class="capability-list">
            <div><dt>Python</dt><dd>{{ pythonLabel(selected) }}</dd></div>
            <div><dt>最低内存</dt><dd>{{ memoryLabel(selected) }}</dd></div>
            <div><dt>生效范围</dt><dd>{{ effectiveScopeLabel(selected) }}</dd></div>
            <div><dt>状态</dt><dd>{{ statusLabel(selected) }}<template v-if="!statusAvailable(selected)"> · 当前不可选，已有绑定记录保持原版本</template></dd></div>
          </dl>
        </section>
        <aside class="env-aside">
          <h2>使用说明</h2>
          <p>已发布任务继续使用绑定的版本。创建新任务时可选择当前可用版本。教师不能在此构建、修改或发布环境。</p>
        </aside>
      </div>
    </section>
  </AppLayout>
</template>

<style scoped>
.env-page { display: flex; flex-direction: column; gap: 0; }
.env-table td { height: 58px; }
.env-table td strong { display: block; font-weight: 500; color: var(--ta-ink); }
.env-table td small { display: block; margin-top: 1px; color: var(--ta-muted); font-size: 12px; }
.env-table tbody tr.is-selected { background: #fbfbf8; }
.env-detail { display: grid; grid-template-columns: minmax(0, 1fr) 260px; gap: 40px; margin-top: 22px; align-items: start; }
.env-detail-main { min-width: 0; }
.env-detail-main h2 { margin: 0 0 14px; font: 600 24px/1.35 var(--ta-title-font); }
.env-desc { margin: 0 0 20px; color: #4f5c57; font-size: 14px; line-height: 1.8; }
.env-aside { padding-left: 30px; border-left: 1px solid var(--ta-line); }
.env-aside h2 { margin: 0 0 18px; font: 600 23px/1.35 var(--ta-title-font); }
.env-aside p { margin: 0; color: #4f5c57; font-size: 14px; line-height: 1.9; }
.package-list { display: flex; flex-wrap: wrap; gap: 7px; margin-top: 14px; }
.capability-list { margin: 22px 0 0; }
.capability-list > div { display: grid; grid-template-columns: 120px minmax(0, 1fr); gap: 16px; padding: 9px 0; border-bottom: 1px solid var(--ta-line); font-size: 13px; }
.capability-list dt { color: var(--ta-muted); }
.capability-list dd { margin: 0; color: var(--ta-ink); overflow-wrap: anywhere; }
@media (max-width: 860px) {
  .env-detail { grid-template-columns: 1fr; gap: 24px; }
  .env-aside { padding-left: 0; padding-top: 22px; border-left: 0; border-top: 1px solid var(--ta-line); }
}
@media (max-width: 640px) {
  .env-table thead { display: none; }
  .env-table, .env-table tbody, .env-table tr, .env-table td { display: block; width: 100%; }
  .env-table tr { padding: 12px 14px; border-bottom: 1px solid var(--ta-line); }
  .env-table td { display: flex; justify-content: space-between; gap: 15px; height: auto; padding: 6px 0; border: 0; text-align: right; }
  .env-table td:first-child { display: block; text-align: left; padding-bottom: 10px; }
  .env-table td.is-actions { padding-top: 10px; text-align: right; }
}
</style>
