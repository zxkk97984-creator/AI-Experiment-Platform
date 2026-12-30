<script setup>
// 环境档位 tab（旧模式）：档位列表 + 新建档位 + 版本管理（复制新版本/触发构建）。
// 检测到 V2 editor-options 或 draft 字段时委托给 EnvironmentEditorPanel。
// available 版本不可编辑、不可重建、不可切换；新版本从旧版本复制（source_version_id）。
import { onMounted, ref } from 'vue'
import { environmentsAPI } from '../../../api/environments.js'
import { useAppStore } from '../../../stores/app.js'
import { createLatestRequestGuard } from '../../../utils/latestRequest.js'
import { statusBadge } from '../../../utils/status.js'
import EnvironmentEditorPanel from './EnvironmentEditorPanel.vue'

const props = defineProps({
  // 由父视图传入的模块级缓存探测结果，避免每次切换页签重复触发 409。
  editorV2Promise: { type: Promise, default: null },
})
const app = useAppStore()
const emit = defineEmits(['v2-detected', 'refresh', 'open-builds'])
const versionsGuard = createLatestRequestGuard()

const profiles = ref([])
const loading = ref(true)
const isV2 = ref(false)
const showCreate = ref(false)
const creating = ref(false)
const createError = ref('')
const createForm = ref({ slug: '', display_name: '', description: '' })

const expandedProfile = ref(null)
const versions = ref([])
const versionsLoading = ref(false)
const showNewVersion = ref(false)
const creatingVersion = ref(false)
const buildingVersionId = ref(null)
const versionForm = ref({ source_version_id: null, package_ids: [], minimum_memory_mb: 256 })
const packagesCatalog = ref([])

const PROFILE_STATUS_MAP = {
  active: { label: '正常', color: 'primary' },
  inactive: { label: '已停用', color: 'muted' },
}
const VERSION_STATUS_MAP = {
  draft: { label: '草稿', color: 'muted' },
  queued: { label: '排队中', color: 'info' },
  building: { label: '构建中', color: 'warning' },
  available: { label: '已发布（不可变）', color: 'primary' },
  failed: { label: '构建失败', color: 'danger' },
  inactive: { label: '已停用', color: 'muted' },
}

function canBuildVersion(ver) {
  if (!ver || ver.status === 'available' || ver.status === 'queued' || ver.status === 'building') return false
  if (ver.capabilities) return ver.capabilities.can_build === true
  return ver.status === 'draft' || ver.status === 'failed' || ver.status === 'inactive'
}

function canCreateVersion(profile) {
  if (profile?.capabilities) return profile.capabilities.can_create_version === true
  return true
}

function pkgSummary(version) {
  const pkgs = version?.packages || []
  return pkgs.map((p) => p.pip_name).join(' · ') || '—'
}

async function fetchProfiles() {
  loading.value = true
  try {
    const res = await environmentsAPI.listProfiles()
    profiles.value = res.data || []
    let probeDetected = false
    if (props.editorV2Promise) {
      probeDetected = Boolean(await props.editorV2Promise)
    } else if (typeof environmentsAPI.getEditorOptions === 'function') {
      const optionsProbe = await Promise.resolve(environmentsAPI.getEditorOptions()).catch(() => null)
      probeDetected = Boolean(optionsProbe?.data)
    }
    isV2.value = probeDetected || profiles.value.some((profile) => Object.prototype.hasOwnProperty.call(profile, 'draft'))
    if (isV2.value) emit('v2-detected')
  } catch {
    app.showToast('加载失败', 'error')
  } finally {
    loading.value = false
  }
}

function refreshV2() {
  emit('refresh')
  fetchProfiles()
}

async function handleCreate() {
  createError.value = ''
  if (creating.value) return
  const slug = createForm.value.slug.trim()
  const displayName = createForm.value.display_name.trim()
  if (!slug && !displayName) {
    createError.value = '请填写 slug 与展示名'
    return
  }
  if (!slug) {
    createError.value = '请填写 slug'
    return
  }
  if (!displayName) {
    createError.value = '请填写展示名'
    return
  }
  creating.value = true
  try {
    await environmentsAPI.createProfile({
      slug,
      display_name: displayName,
      description: createForm.value.description.trim(),
    })
    app.showToast('档位已创建', 'success')
    showCreate.value = false
    createForm.value = { slug: '', display_name: '', description: '' }
    fetchProfiles()
  } catch (e) {
    app.showToast(e.response?.data?.detail?.message || '创建失败', 'error')
  } finally {
    creating.value = false
  }
}

async function loadVersions(profileId) {
  const request = versionsGuard.begin()
  versionsLoading.value = true
  try {
    const res = await environmentsAPI.listVersions(profileId)
    if (versionsGuard.isLatest(request)) versions.value = res.data || []
  } catch {
    if (versionsGuard.isLatest(request)) app.showToast('版本列表加载失败', 'error')
  } finally {
    if (versionsGuard.isLatest(request)) versionsLoading.value = false
  }
}

function toggleVersions(profile) {
  if (expandedProfile.value === profile.id) {
    expandedProfile.value = null
    showNewVersion.value = false
    versionsGuard.invalidate()
    return
  }
  expandedProfile.value = profile.id
  showNewVersion.value = false
  loadVersions(profile.id)
}

async function openNewVersion(profile) {
  const request = versionsGuard.begin()
  expandedProfile.value = profile.id
  showNewVersion.value = true
  versionsLoading.value = true
  try {
    const [versRes, pkgsRes] = await Promise.all([
      environmentsAPI.listVersions(profile.id),
      environmentsAPI.listPackages('active'),
    ])
    if (!versionsGuard.isLatest(request)) return
    versions.value = versRes.data || []
    packagesCatalog.value = pkgsRes.data || []
    const newest = versions.value[0] || null
    versionForm.value = {
      source_version_id: newest ? newest.id : null,
      package_ids: newest ? (newest.packages || []).map((p) => p.id).filter(Boolean) : [],
      minimum_memory_mb: newest ? newest.minimum_memory_mb : 256,
    }
  } catch {
    if (versionsGuard.isLatest(request)) app.showToast('加载失败', 'error')
  } finally {
    if (versionsGuard.isLatest(request)) versionsLoading.value = false
  }
}

function togglePackage(packageId) {
  const ids = versionForm.value.package_ids
  const idx = ids.indexOf(packageId)
  if (idx >= 0) ids.splice(idx, 1)
  else ids.push(packageId)
}

async function handleCreateVersion() {
  const profile = profiles.value.find((p) => p.id === expandedProfile.value)
  if (!profile || creatingVersion.value) return
  creatingVersion.value = true
  try {
    await environmentsAPI.createVersion(profile.id, {
      source_version_id: versionForm.value.source_version_id,
      package_ids: versionForm.value.package_ids,
      minimum_memory_mb: versionForm.value.minimum_memory_mb,
    })
    app.showToast('新版本已创建（草稿）', 'success')
    showNewVersion.value = false
    await loadVersions(profile.id)
  } catch (e) {
    app.showToast(e.response?.data?.detail?.message || '创建失败', 'error')
  } finally {
    creatingVersion.value = false
  }
}

async function handleBuild(version) {
  if (!canBuildVersion(version) || buildingVersionId.value === version.id) return
  buildingVersionId.value = version.id
  try {
    await environmentsAPI.createBuild(version.id)
    app.showToast('构建任务已入队', 'success')
    if (expandedProfile.value != null) await loadVersions(expandedProfile.value)
  } catch (e) {
    app.showToast(e.response?.data?.detail?.message || '入队失败', 'error')
  } finally {
    buildingVersionId.value = null
  }
}

function sourceLabel() {
  const src = versions.value.find((v) => v.id === versionForm.value.source_version_id)
  return src ? `从 v${src.version_number} 复制` : '全新版本（无包）'
}

function activeProfileName() {
  return profiles.value.find((p) => p.id === expandedProfile.value)?.display_name || ''
}

onMounted(fetchProfiles)
</script>

<template>
  <EnvironmentEditorPanel
    v-if="isV2"
    :profiles="profiles"
    @refresh="refreshV2"
    @open-builds="emit('open-builds')"
  />
  <div v-else class="panel">
    <div class="panel-bar">
      <p class="ws-help">勾选受控包组合成不可变版本，版本构建成功后教师可见。</p>
      <button type="button" class="ws-btn ws-btn-primary" @click="showCreate = !showCreate; createError = ''">
        {{ showCreate ? '取消' : '新建档位' }}
      </button>
    </div>

    <section v-if="showCreate" class="inline-panel" aria-label="新建环境档位">
      <div class="form-grid">
        <label class="ws-field">
          <span>slug *</span>
          <input v-model="createForm.slug" class="ws-input ws-mono" name="slug" placeholder="小写字母/数字/短横线，如 torch-cpu" />
        </label>
        <label class="ws-field">
          <span>展示名 *</span>
          <input v-model="createForm.display_name" class="ws-input" name="display_name" placeholder="如 PyTorch CPU" />
        </label>
        <label class="ws-field span-2">
          <span>描述</span>
          <textarea v-model="createForm.description" class="ws-textarea" name="description" rows="2" placeholder="档位用途说明"></textarea>
        </label>
      </div>
      <p v-if="createError" class="ws-error create-error" role="alert">{{ createError }}</p>
      <div class="form-actions">
        <button type="button" class="ws-btn ws-btn-primary" :disabled="creating" @click="handleCreate">
          {{ creating ? '创建中…' : '确认创建' }}
        </button>
      </div>
    </section>

    <div v-if="loading" class="skel-list" aria-busy="true">
      <div v-for="i in 3" :key="i" class="skel-row"></div>
    </div>
    <div v-else-if="profiles.length === 0" class="ws-empty">
      <strong>暂无环境档位</strong>
      <p>点击「新建档位」创建第一个运行环境。</p>
    </div>
    <div v-else class="ws-table-wrap" tabindex="0" role="region" aria-label="环境档位列表">
      <table class="ws-table is-stackable">
        <thead>
          <tr>
            <th scope="col">环境</th>
            <th scope="col">当前版本</th>
            <th scope="col">包摘要</th>
            <th scope="col">最低内存</th>
            <th scope="col">状态</th>
            <th scope="col" class="is-actions">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="profile in profiles" :key="profile.id">
            <td data-label="环境">
              <strong class="strong">{{ profile.display_name }}</strong>
              <span class="sub-slug ws-mono">{{ profile.slug }}</span>
            </td>
            <td data-label="当前版本">
              <span v-if="profile.latest_version" class="st-text is-primary">v{{ profile.latest_version.version_number }} 已发布</span>
              <span v-else class="ws-muted">未发布</span>
            </td>
            <td data-label="包摘要" class="ws-muted">{{ profile.latest_version ? pkgSummary(profile.latest_version) : '—' }}</td>
            <td data-label="最低内存" class="is-numeric">{{ profile.latest_version ? `${profile.latest_version.minimum_memory_mb} MB` : '—' }}</td>
            <td data-label="状态">
              <span class="st-text" :class="`is-${statusBadge(PROFILE_STATUS_MAP, profile.status).color}`">
                {{ statusBadge(PROFILE_STATUS_MAP, profile.status).label }}
              </span>
            </td>
            <td data-label="操作" class="is-actions actions-cell">
              <button type="button" class="ws-link" @click="toggleVersions(profile)">
                {{ expandedProfile === profile.id ? '收起版本' : '版本' }}
              </button>
              <button
                v-if="canCreateVersion(profile)"
                type="button"
                class="ws-link new-version-btn"
                @click="openNewVersion(profile)"
              >
                新版本
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <section v-if="expandedProfile !== null" class="versions-section" aria-label="版本列表">
      <div class="versions-head">
        <h2 class="ws-section-title">{{ activeProfileName() }} · 版本列表</h2>
        <span class="ws-help">已发布（available）版本内容不可更改、不可重建。</span>
      </div>
      <p v-if="versionsLoading" class="ws-muted" role="status">加载中…</p>
      <div v-else class="ws-table-wrap">
        <table class="ws-table is-stackable">
          <thead>
            <tr>
              <th scope="col">版本</th>
              <th scope="col">状态</th>
              <th scope="col">内存</th>
              <th scope="col">包集合</th>
              <th scope="col">镜像</th>
              <th scope="col" class="is-actions">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="ver in versions" :key="ver.id">
              <td data-label="版本" class="is-numeric">v{{ ver.version_number }}</td>
              <td data-label="状态">
                <span class="st-text" :class="`is-${statusBadge(VERSION_STATUS_MAP, ver.status).color}`">
                  {{ statusBadge(VERSION_STATUS_MAP, ver.status).label }}
                </span>
              </td>
              <td data-label="内存" class="is-numeric">{{ ver.minimum_memory_mb }} MB</td>
              <td data-label="包集合" class="ws-muted">{{ pkgSummary(ver) }}</td>
              <td data-label="镜像" class="is-numeric ws-muted">
                <span v-if="ver.image_digest" :title="ver.image_digest">{{ ver.image_digest.slice(0, 12) }}…</span>
                <span v-else>—</span>
              </td>
              <td data-label="操作" class="is-actions">
                <button
                  v-if="canBuildVersion(ver)"
                  type="button"
                  class="ws-btn ws-btn-sm build-btn"
                  :disabled="buildingVersionId === ver.id"
                  @click="handleBuild(ver)"
                >
                  {{ buildingVersionId === ver.id ? '入队中…' : '构建' }}
                </button>
                <span v-else class="ws-muted">—</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <section v-if="showNewVersion" class="new-version-form" aria-label="创建新版本">
        <h3>创建新版本</h3>
        <p class="source-hint">
          {{ sourceLabel() }}
          <span v-if="versionForm.source_version_id" class="ws-muted"> — 包集合与内存将复制自源版本</span>
        </p>
        <div class="form-grid">
          <label class="ws-field">
            <span>内存下限（MB）</span>
            <input v-model.number="versionForm.minimum_memory_mb" class="ws-input ws-mono" type="number" name="minimum_memory_mb" min="64" max="65536" />
          </label>
          <div class="ws-field span-2">
            <span class="ws-label">包集合（勾选受控包）</span>
            <div class="pkg-checklist">
              <label v-for="pkg in packagesCatalog" :key="pkg.id" class="pkg-check">
                <input
                  type="checkbox"
                  :checked="versionForm.package_ids.includes(pkg.id)"
                  @change="togglePackage(pkg.id)"
                />
                <span class="ws-mono">{{ pkg.pip_name }}=={{ pkg.locked_version }}</span>
                <span v-if="pkg.status === 'inactive'" class="ws-muted">（停用）</span>
              </label>
            </div>
          </div>
        </div>
        <div class="form-actions">
          <button type="button" class="ws-btn ws-btn-primary" :disabled="creatingVersion" @click="handleCreateVersion">
            {{ creatingVersion ? '创建中…' : '创建草稿版本' }}
          </button>
          <button type="button" class="ws-btn" @click="showNewVersion = false">取消</button>
        </div>
      </section>
    </section>

    <section class="scope-note">
      <h2>版本生效范围</h2>
      <p>已发布版本内容不可更改。创建新草稿、构建并确认后，再供新任务选择。</p>
    </section>
  </div>
</template>

<style scoped>
.panel { display: flex; flex-direction: column; gap: 18px; }
.panel-bar { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.inline-panel {
  padding: 18px 0;
  border-top: 1px solid var(--ws-border);
  border-bottom: 1px solid var(--ws-border);
}
.form-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
.span-2 { grid-column: 1 / -1; }
.form-actions { display: flex; gap: 10px; margin-top: 14px; }
.create-error { margin: 10px 0 0; }
.strong { display: block; font-weight: 600; color: var(--ws-ink); }
.sub-slug { display: block; font-size: 12px; color: var(--ws-muted); }
.actions-cell { white-space: nowrap; }
.actions-cell .ws-link + .ws-link { margin-left: 14px; }

.st-text { font-weight: 500; white-space: nowrap; }
.st-text.is-primary { color: var(--ws-primary); }
.st-text.is-warning { color: var(--ws-warning); }
.st-text.is-danger { color: var(--ws-danger); }
.st-text.is-info { color: var(--ws-info); }
.st-text.is-muted { color: var(--ws-muted); }

.skel-list { border-top: 1px solid var(--ws-border); }
.skel-row { height: var(--ws-row-h); border-bottom: 1px solid var(--ws-border); background: linear-gradient(90deg, #f3f4f0 25%, #fafaf7 50%, #f3f4f0 75%); }

.versions-section {
  padding-top: 20px;
  border-top: 1px solid var(--ws-border);
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.versions-head { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.new-version-form { padding-top: 16px; border-top: 1px solid var(--ws-border-soft); }
.new-version-form h3 { margin: 0 0 6px; font-size: 15px; font-weight: 600; }
.source-hint { margin: 0 0 12px; font-size: var(--ws-secondary-size); color: var(--ws-primary); font-weight: 500; }
.pkg-checklist { display: flex; flex-wrap: wrap; gap: 8px 18px; max-height: 180px; overflow-y: auto; padding: 8px 0; }
.pkg-check { display: inline-flex; align-items: center; gap: 6px; font-size: var(--ws-secondary-size); }

.scope-note { margin-top: 6px; padding-top: 16px; border-top: 1px solid var(--ws-border); }
.scope-note h2 { margin: 0 0 6px; font-size: 14px; font-weight: 600; }
.scope-note p { margin: 0; color: var(--ws-muted); font-size: var(--ws-secondary-size); }

@media (max-width: 640px) {
  .form-grid { grid-template-columns: 1fr; }
}
</style>
