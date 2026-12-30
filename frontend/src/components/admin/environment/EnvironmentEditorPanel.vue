<script setup>
// V2 环境编辑器（AD57 / AD58 / AD60 / AD61）：
// 严格遵循服务端 capabilities、readiness 与版本状态，绝不默认开启编辑或发布。
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import AppIcon from '../../ui/AppIcon.vue'
import WsDialog from '../../workspace/WsDialog.vue'
import WsDrawer from '../../workspace/WsDrawer.vue'
import WsSelect from '../../workspace/WsSelect.vue'
import { environmentsAPI } from '../../../api/environments.js'
import { registerDraftSource, requestNavigation } from '../../../composables/useLeaveGuard.js'
import { useAppStore } from '../../../stores/app.js'
import { createLatestRequestGuard } from '../../../utils/latestRequest.js'

const props = defineProps({
  profiles: { type: Array, default: () => [] },
  editorOptions: { type: Object, default: null },
})
const emit = defineEmits(['refresh', 'open-builds'])

const app = useAppStore()
const logGuard = createLatestRequestGuard()
const candidateGuards = {
  pip: createLatestRequestGuard(),
  apt: createLatestRequestGuard(),
}

const options = ref(null)
const readiness = ref(null)
const selectedId = ref(null)
const detail = ref(null)
const loadingDetail = ref(false)
const creating = ref(false)
const saving = ref(false)
const savingProfile = ref(false)
const building = ref(false)
const publishing = ref(false)
const rollingBackId = ref(null)
const retrying = ref(false)
const archiving = ref(false)
const abandoning = ref(false)
const errorMessage = ref('')
const fieldErrors = ref([])
const conflict = ref(null)

const showLog = ref(false)
const logJob = ref(null)
const logText = ref('')
const logLoading = ref(false)

const showPublishDialog = ref(false)
const showCreate = ref(false)
const createNameInput = ref(null)
const createError = ref('')
const createForm = reactive({ display_name: '', description: '' })
const profileForm = reactive({ display_name: '', description: '' })

let pollTimer = null
let detailRequestSequence = 0
let detailAbortController = null
let pollInFlight = false

const draftForm = reactive({
  revision: 1,
  python_version: '3.12',
  minimum_memory_mb: 256,
  python_packages: [],
  system_packages: [],
})
const newPython = reactive({ name: '', version: '' })
const newSystem = reactive({ name: '', version: '' })
const candidateResults = reactive({ pip: [], apt: [] })
const candidateLoading = reactive({ pip: false, apt: false })

const DRAFT_STATE_MAP = {
  editing: { label: '编辑中', cls: 'is-muted' },
  queued: { label: '排队中', cls: 'is-info' },
  building: { label: '构建中', cls: 'is-info' },
  ready: { label: '待确认（未发布）', cls: 'is-warning' },
  failed: { label: '构建失败', cls: 'is-danger' },
}

const VERSION_STATE_LABELS = {
  queued: '排队中',
  building: '构建中',
  available: '待发布',
  failed: '构建失败',
}

function draftStateMeta(state) {
  return DRAFT_STATE_MAP[state] || { label: state || '待构建', cls: 'is-muted' }
}

const pythonVersionOptions = computed(() => (
  (options.value?.python_versions || ['3.10', '3.11', '3.12']).map((v) => ({ value: v, label: `Python ${v}` }))
))

const currentProfile = computed(() => detail.value)
const draft = computed(() => currentProfile.value?.draft || null)
const capabilities = computed(() => draft.value?.capabilities || currentProfile.value?.capabilities || {})
const savedSpec = computed(() => draft.value?.requested_spec || { schema_version: 1, python_packages: [], system_packages: [] })
const draftSpec = computed(() => ({
  schema_version: 1,
  python_packages: draftForm.python_packages,
  system_packages: draftForm.system_packages,
}))

const dirty = computed(() => Boolean(draft.value) && (
  draftForm.python_version !== draft.value.python_version
  || draftForm.minimum_memory_mb !== draft.value.minimum_memory_mb
  || JSON.stringify(draftSpec.value) !== JSON.stringify(savedSpec.value)
))
const profileDirty = computed(() => Boolean(currentProfile.value) && (
  profileForm.display_name !== (currentProfile.value.display_name || '')
  || profileForm.description !== (currentProfile.value.description || '')
))

// 仅当草稿与基本信息均已保存、构建服务就绪且后端授予 can_build 时才允许构建。
const hasBuildableDraft = computed(() => (
  Boolean(draft.value)
  && readiness.value?.ready === true
  && !dirty.value
  && !profileDirty.value
  && capabilities.value.can_build === true
))

const candidateVersion = computed(() => (
  (currentProfile.value?.versions || []).find((version) => version.id === draft.value?.candidate_version_id)
))

const canPublishCandidate = computed(() => (
  Boolean(draft.value?.candidate_version_id)
  && draft.value?.state === 'ready'
  && capabilities.value.can_publish === true
))

const errorDetailText = computed(() => {
  const detailError = currentProfile.value?.recent_build?.error_detail
  return detailError ? JSON.stringify(detailError, null, 2) : ''
})

function diffCount(diff, key) {
  const item = diff?.[key]
  if (!item) return 0
  return (item.added || []).length + (item.removed || []).length + (item.changed || []).length
}

function formatBytes(bytes) {
  const n = Number(bytes)
  if (!Number.isFinite(n) || n <= 0) return '—'
  if (n >= 1024 * 1024 * 1024) return `${(n / (1024 * 1024 * 1024)).toFixed(2)} GB`
  if (n >= 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`
  if (n >= 1024) return `${(n / 1024).toFixed(0)} KB`
  return `${n} B`
}

function clone(value) {
  return JSON.parse(JSON.stringify(value))
}

function hydrateDraft(value) {
  const spec = value?.requested_spec || { schema_version: 1, python_packages: [], system_packages: [] }
  draftForm.revision = value?.revision || 1
  draftForm.python_version = value?.python_version || options.value?.default_python_version || '3.12'
  draftForm.minimum_memory_mb = value?.minimum_memory_mb || options.value?.default_memory_mb || 256
  draftForm.python_packages = clone(spec.python_packages || [])
  draftForm.system_packages = clone(spec.system_packages || [])
}

function clearError() {
  errorMessage.value = ''
  fieldErrors.value = []
}

function showApiError(error, fallback = '操作失败') {
  const detailError = error?.response?.data?.detail || {}
  errorMessage.value = detailError.message || fallback
  fieldErrors.value = detailError.field_errors || []
  if (detailError.code === 'DRAFT_REVISION_CONFLICT') {
    conflict.value = { code: detailError.code }
  }
}

async function loadDetail(id = selectedId.value, { preserveEdits = false, silent = false } = {}) {
  if (!id) return
  const sameProfile = selectedId.value === id && Boolean(detail.value)
  const keepProfileEdits = preserveEdits && sameProfile && profileDirty.value
  const keepDraftEdits = preserveEdits && sameProfile && dirty.value
  selectedId.value = id
  const sequence = ++detailRequestSequence
  detailAbortController?.abort()
  detailAbortController = new AbortController()
  if (!silent) loadingDetail.value = true
  if (!silent) clearError()
  try {
    const res = await environmentsAPI.getProfile(id, { signal: detailAbortController.signal })
    if (sequence !== detailRequestSequence || selectedId.value !== id) return
    detail.value = res.data
    if (!keepProfileEdits) {
      profileForm.display_name = detail.value?.display_name || ''
      profileForm.description = detail.value?.description || ''
    }
    if (!keepDraftEdits) {
      hydrateDraft(detail.value?.draft)
    }
    if (detail.value?.draft?.state === 'building') startPolling()
  } catch (error) {
    if (error?.code === 'ERR_CANCELED' || error?.name === 'CanceledError') return
    if (sequence !== detailRequestSequence || selectedId.value !== id) return
    showApiError(error, '无法加载环境详情')
  } finally {
    if (sequence === detailRequestSequence) loadingDetail.value = false
  }
}

function applySelectProfile(profile) {
  stopPolling()
  closeLog()
  showPublishDialog.value = false
  candidateResults.pip = []
  candidateResults.apt = []
  conflict.value = null
  detail.value = null
  loadDetail(profile.id)
}

function selectProfile(profile) {
  if (profile.id === selectedId.value && detail.value) return
  if (detail.value && (dirty.value || profileDirty.value)) {
    requestNavigation(() => applySelectProfile(profile), { actionLabel: '切换环境档位' })
    return
  }
  applySelectProfile(profile)
}

function openCreateModal() {
  createError.value = ''
  clearError()
  showCreate.value = true
  nextTick(() => createNameInput.value?.focus())
}

function closeCreateModal() {
  if (creating.value) return
  showCreate.value = false
}

async function createProfile() {
  if (creating.value || !createForm.display_name.trim()) return
  creating.value = true
  createError.value = ''
  clearError()
  try {
    const res = await environmentsAPI.createProfile({
      display_name: createForm.display_name.trim(),
      description: createForm.description.trim() || null,
      slug: null,
    })
    createForm.display_name = ''
    createForm.description = ''
    showCreate.value = false
    emit('refresh')
    await loadDetail(res.data?.id)
    app.showToast('环境草稿已创建', 'success')
  } catch (error) {
    const detailError = error?.response?.data?.detail || {}
    createError.value = detailError.message || '创建环境失败'
    showApiError(error, '创建环境失败')
  } finally {
    creating.value = false
  }
}

function addPythonPackage() {
  const name = newPython.name.trim()
  if (!name || draftForm.python_packages.some((item) => item.name === name)) return
  draftForm.python_packages.push({ name, version: newPython.version.trim() || null, import_names: [] })
  newPython.name = ''
  newPython.version = ''
}

function addSystemPackage() {
  const name = newSystem.name.trim()
  if (!name || draftForm.system_packages.some((item) => item.name === name)) return
  draftForm.system_packages.push({ name, version: newSystem.version.trim() || null })
  newSystem.name = ''
  newSystem.version = ''
}

async function searchCandidates(manager) {
  const query = manager === 'pip' ? newPython.name.trim() : newSystem.name.trim()
  if (!query || !draftForm.python_version) return
  const request = candidateGuards[manager].begin()
  candidateLoading[manager] = true
  try {
    const res = await environmentsAPI.listPackageCandidates({
      manager,
      q: query,
      python_version: draftForm.python_version,
    })
    if (candidateGuards[manager].isLatest(request)) candidateResults[manager] = res.data || []
  } catch (error) {
    if (candidateGuards[manager].isLatest(request)) showApiError(error, '包候选搜索失败')
  } finally {
    if (candidateGuards[manager].isLatest(request)) candidateLoading[manager] = false
  }
}

function useCandidate(manager, candidate, version = '') {
  if (candidate?.denied) return
  if (manager === 'pip') {
    newPython.name = candidate.name
    newPython.version = version
  } else {
    newSystem.name = candidate.name
    newSystem.version = version
  }
}

function removePackage(manager, index) {
  draftForm[manager].splice(index, 1)
}

function setImportNames(item, value) {
  item.import_names = value.split(/[,，]/).map((name) => name.trim()).filter(Boolean)
}

async function save() {
  if (!draft.value || saving.value || capabilities.value.can_edit_draft !== true) return
  saving.value = true
  clearError()
  try {
    const res = await environmentsAPI.saveDraft(selectedId.value, {
      revision: draftForm.revision,
      python_version: draftForm.python_version,
      minimum_memory_mb: draftForm.minimum_memory_mb,
      requested_spec: draftSpec.value,
    })
    detail.value = { ...detail.value, draft: res.data }
    hydrateDraft(res.data)
    conflict.value = null
    emit('refresh')
    app.showToast('草稿已保存', 'success')
  } catch (error) {
    showApiError(error, '保存草稿失败')
  } finally {
    saving.value = false
  }
}

async function saveProfile() {
  if (!currentProfile.value || !profileDirty.value || savingProfile.value || capabilities.value.can_edit_profile !== true) return
  savingProfile.value = true
  clearError()
  try {
    const res = await environmentsAPI.updateProfile(selectedId.value, {
      display_name: profileForm.display_name.trim(),
      description: profileForm.description.trim() || null,
    })
    detail.value = {
      ...detail.value,
      display_name: res.data?.display_name ?? profileForm.display_name.trim(),
      description: res.data?.description ?? (profileForm.description.trim() || null),
    }
    profileForm.display_name = detail.value.display_name
    profileForm.description = detail.value.description || ''
    emit('refresh')
    app.showToast('环境基本信息已保存', 'success')
  } catch (error) {
    showApiError(error, '保存环境基本信息失败')
  } finally {
    savingProfile.value = false
  }
}

async function createDraft() {
  if (!currentProfile.value || capabilities.value.can_create_draft !== true) return
  clearError()
  try {
    const res = await environmentsAPI.createDraft(selectedId.value)
    detail.value = { ...detail.value, draft: res.data }
    hydrateDraft(res.data)
    emit('refresh')
  } catch (error) {
    showApiError(error, '创建草稿失败')
  }
}

async function abandonDraft() {
  if (!draft.value || capabilities.value.can_abandon_draft !== true || abandoning.value) return
  abandoning.value = true
  clearError()
  try {
    await environmentsAPI.abandonDraft(selectedId.value, draft.value.revision)
    app.showToast('草稿已放弃', 'success')
    emit('refresh')
    await loadDetail(selectedId.value)
  } catch (error) {
    showApiError(error, '放弃草稿失败')
  } finally {
    abandoning.value = false
  }
}

async function refreshDetail({ preserveEdits = true, silent = true } = {}) {
  if (!selectedId.value || pollInFlight) return
  pollInFlight = true
  const prevState = detail.value?.draft?.state
  try {
    await loadDetail(selectedId.value, { preserveEdits, silent })
    const nextState = detail.value?.draft?.state
    if (nextState !== 'building' && nextState !== 'queued') stopPolling()
    if ((prevState === 'building' || prevState === 'queued') && nextState !== 'building' && nextState !== 'queued') {
      emit('refresh')
    }
  } finally {
    pollInFlight = false
  }
}

async function build() {
  if (!hasBuildableDraft.value || building.value) return
  building.value = true
  clearError()
  try {
    await environmentsAPI.buildDraft(selectedId.value)
    app.showToast('构建已入队，完成后请核对报告再发布', 'success')
    await refreshDetail()
    emit('refresh')
    startPolling()
  } catch (error) {
    showApiError(error, '构建提交失败')
  } finally {
    building.value = false
  }
}

function openPublishDialog() {
  if (!canPublishCandidate.value) return
  showPublishDialog.value = true
}

function closePublishDialog() {
  if (publishing.value) return
  showPublishDialog.value = false
}

async function publish() {
  const candidate = detail.value?.draft?.candidate_version_id
  if (!candidate || capabilities.value.can_publish !== true || publishing.value) return
  publishing.value = true
  try {
    await environmentsAPI.publish(selectedId.value, {
      environment_version_id: candidate,
      expected_current_version_id: detail.value.current_version?.id || null,
    })
    showPublishDialog.value = false
    app.showToast('环境版本已发布', 'success')
    emit('refresh')
    await loadDetail(selectedId.value)
  } catch (error) {
    showApiError(error, '发布失败')
    showPublishDialog.value = false
  } finally {
    publishing.value = false
  }
}

async function rollback(version) {
  if (!version?.published || version.current || capabilities.value.can_rollback !== true || rollingBackId.value !== null) return
  rollingBackId.value = version.id
  try {
    await environmentsAPI.publish(selectedId.value, {
      environment_version_id: version.id,
      expected_current_version_id: detail.value.current_version?.id || null,
    })
    app.showToast(`已回滚到 v${version.version_number}`, 'success')
    emit('refresh')
    await loadDetail(selectedId.value)
  } catch (error) {
    showApiError(error, '回滚失败')
  } finally {
    rollingBackId.value = null
  }
}

async function retry() {
  const job = detail.value?.recent_build
  if (!job?.capabilities?.can_retry || retrying.value) return
  retrying.value = true
  try {
    await environmentsAPI.retryBuild(job.id)
    app.showToast('已重新入队', 'success')
    await refreshDetail()
    emit('refresh')
    startPolling()
  } catch (error) {
    showApiError(error, '重试失败')
  } finally {
    retrying.value = false
  }
}

async function loadLog(job = detail.value?.recent_build) {
  if (!job) return
  const request = logGuard.begin()
  // 切换任务立即清空旧日志。
  logJob.value = job
  logText.value = ''
  logLoading.value = true
  showLog.value = true
  try {
    const res = await environmentsAPI.getBuildLog(job.id)
    if (logGuard.isLatest(request)) logText.value = res.data?.log_text || ''
  } catch {
    if (logGuard.isLatest(request)) logText.value = '无法加载构建日志'
  } finally {
    if (logGuard.isLatest(request)) logLoading.value = false
  }
}

function closeLog() {
  logGuard.invalidate()
  showLog.value = false
  logJob.value = null
  logText.value = ''
  logLoading.value = false
}

async function setProfileStatus(active) {
  if (archiving.value) return
  const allowed = active ? capabilities.value.can_restore === true : capabilities.value.can_archive === true
  if (!allowed) return
  archiving.value = true
  try {
    await environmentsAPI.updateProfile(selectedId.value, { status: active ? 'active' : 'inactive' })
    emit('refresh')
    await loadDetail(selectedId.value)
  } catch (error) {
    showApiError(error, active ? '恢复失败' : '归档失败')
  } finally {
    archiving.value = false
  }
}

function useServerDraft() {
  conflict.value = null
  loadDetail(selectedId.value, { preserveEdits: false, silent: false })
}

async function reapplyLocalDraft() {
  const targetId = selectedId.value
  if (!conflict.value || !detail.value?.draft || !targetId || saving.value) return
  saving.value = true
  clearError()
  try {
    const latestRes = await environmentsAPI.getDraft(targetId)
    if (selectedId.value !== targetId) return
    const serverDraft = latestRes?.data
    const serverRevision = serverDraft?.revision
    if (!serverRevision) {
      throw new Error('无法获取最新草稿版本，请先刷新后重试')
    }
    detail.value = { ...detail.value, draft: { ...detail.value.draft, ...serverDraft } }
    draftForm.revision = serverRevision
    conflict.value = null
    const res = await environmentsAPI.saveDraft(targetId, {
      revision: serverRevision,
      python_version: draftForm.python_version,
      minimum_memory_mb: draftForm.minimum_memory_mb,
      requested_spec: draftSpec.value,
    })
    if (selectedId.value !== targetId) return
    detail.value = { ...detail.value, draft: res.data }
    hydrateDraft(res.data)
    emit('refresh')
    app.showToast('已基于最新版本重新保存草稿', 'success')
  } catch (error) {
    if (selectedId.value === targetId) showApiError(error, '重新应用本地修改失败')
  } finally {
    saving.value = false
  }
}

function startPolling() {
  stopPolling()
  pollTimer = setInterval(refreshDetail, 2500)
}

function stopPolling() {
  if (pollTimer) clearInterval(pollTimer)
  pollTimer = null
}

async function loadSupportData() {
  try {
    const [optionRes, readinessRes] = await Promise.all([
      props.editorOptions ? { data: props.editorOptions } : environmentsAPI.getEditorOptions(),
      environmentsAPI.getBuildReadiness(),
    ])
    options.value = optionRes.data
    readiness.value = readinessRes.data
  } catch (error) {
    showApiError(error, '构建服务状态暂时不可用')
  }
}

watch(
  () => props.profiles,
  (profiles) => {
    if (profiles?.length && !profiles.some((profile) => profile.id === selectedId.value)) {
      selectProfile(profiles[0])
    }
  },
  { immediate: true },
)

const unregisterDraft = registerDraftSource('environment-v2-draft', {
  label: '环境档位未保存修改',
  isDirty: () => dirty.value || profileDirty.value,
})

onMounted(loadSupportData)
onBeforeUnmount(() => {
  unregisterDraft()
  stopPolling()
  logGuard.invalidate()
  candidateGuards.pip.invalidate()
  candidateGuards.apt.invalidate()
  detailRequestSequence += 1
  detailAbortController?.abort()
})
</script>

<template>
  <div class="v2-editor">
    <section class="v2-toolbar">
      <p class="ws-help">声明依赖、构建不可变镜像，核对报告后再发布给教师。</p>
      <button class="ws-btn ws-btn-primary" type="button" :aria-expanded="showCreate" @click="openCreateModal">
        <AppIcon name="plus" :size="15" aria-hidden="true" />新建环境
      </button>
    </section>

    <div v-if="readiness && !readiness.ready" class="ws-alert is-warning" role="status">
      <strong>构建服务需要关注：</strong>
      <template v-for="(check, key) in readiness.checks" :key="key">
        <span v-if="check.status !== 'healthy' && check.status !== 'configured'">{{ check.message }} </span>
      </template>
    </div>

    <!-- 环境列表（扁平细线，区分现用版 / 草稿 / 构建中 / 历史） -->
    <section class="profile-strip" aria-label="环境档位列表">
      <div v-if="!profiles.length" class="ws-empty" role="status">
        <strong>还没有环境</strong>
        <p>点击「新建环境」创建一个草稿。</p>
      </div>
      <div v-else class="ws-table-wrap" tabindex="0" role="region" aria-label="环境档位">
        <table class="ws-table is-stackable profile-table">
          <thead>
            <tr>
              <th scope="col">环境</th>
              <th scope="col">当前版本</th>
              <th scope="col">Python</th>
              <th scope="col">最低内存</th>
              <th scope="col">草稿状态</th>
              <th scope="col" class="is-actions">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="profile in profiles"
              :key="profile.id"
              :class="{ 'is-selected-row': selectedId === profile.id }"
            >
              <td data-label="环境">
                <strong class="strong">{{ profile.display_name }}</strong>
                <span class="sub-slug ws-mono">{{ profile.slug }}</span>
              </td>
              <td data-label="当前版本">
                <span v-if="profile.current_version" class="st-text is-primary">v{{ profile.current_version.version_number }} 已发布</span>
                <span v-else class="ws-muted">未发布</span>
                <span v-if="profile.status === 'inactive'" class="ws-badge" style="margin-left:6px">已归档</span>
              </td>
              <td data-label="Python" class="is-numeric">
                {{ profile.draft?.python_version || profile.current_version?.python_version || '—' }}
              </td>
              <td data-label="最低内存" class="is-numeric">
                {{ (profile.draft?.minimum_memory_mb || profile.current_version?.minimum_memory_mb) ? `${profile.draft?.minimum_memory_mb || profile.current_version?.minimum_memory_mb} MB` : '—' }}
              </td>
              <td data-label="草稿状态">
                <span v-if="profile.draft" class="st-text" :class="draftStateMeta(profile.draft.state).cls">
                  {{ draftStateMeta(profile.draft.state).label }}
                </span>
                <span v-else class="ws-muted">无草稿</span>
              </td>
              <td data-label="操作" class="is-actions">
                <button type="button" class="ws-link" @click="selectProfile(profile)">
                  {{ selectedId === profile.id ? '当前编辑中' : (profile.draft?.state === 'ready' ? '核对报告' : '编辑草稿') }}
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- 选中环境的草稿编辑器（AD58 双栏细线布局） -->
    <section v-if="loadingDetail" class="ws-muted" role="status">正在加载环境详情…</section>
    <section v-else-if="currentProfile" class="editor-shell" aria-labelledby="editor-title">
      <header class="editor-head">
        <div>
          <h2 id="editor-title" class="ws-section-title editor-heading">
            {{ currentProfile.display_name }} · 编辑草稿
          </h2>
          <p class="ws-help editor-meta">
            <span class="ws-mono">{{ currentProfile.slug }}</span>
            <span aria-hidden="true"> / </span>
            <template v-if="currentProfile.current_version">当前发布 v{{ currentProfile.current_version.version_number }}</template>
            <template v-else>尚未发布</template>
            <span v-if="dirty" class="ws-badge is-warning" style="margin-left:8px">草稿有未保存修改</span>
          </p>
        </div>
        <div class="editor-head-actions">
          <button
            v-if="dirty || profileDirty"
            class="ws-btn ws-btn-ghost ws-btn-sm"
            type="button"
            :disabled="loadingDetail || saving || savingProfile"
            @click="useServerDraft"
          >
            恢复服务器值
          </button>
          <button
            v-if="draft"
            class="ws-btn btn-primary"
            type="button"
            :disabled="!dirty || saving || capabilities.can_edit_draft !== true"
            @click="save"
          >
            {{ saving ? '保存中…' : '保存草稿' }}
          </button>
          <button
            v-if="draft"
            class="ws-btn ws-btn-primary"
            type="button"
            :disabled="!hasBuildableDraft || building"
            @click="build"
          >
            {{ building ? '提交中…' : '构建并解析' }}
          </button>
          <button
            v-if="draft"
            class="ws-btn ws-btn-ghost ws-btn-sm"
            type="button"
            :disabled="capabilities.can_abandon_draft !== true || abandoning"
            @click="abandonDraft"
          >
            {{ abandoning ? '处理中…' : '放弃草稿' }}
          </button>
          <button
            v-if="currentProfile.status === 'active'"
            class="ws-btn ws-btn-ghost ws-btn-sm"
            type="button"
            :disabled="capabilities.can_archive !== true || archiving"
            @click="setProfileStatus(false)"
          >
            {{ archiving ? '处理中…' : '归档' }}
          </button>
          <button
            v-else
            class="ws-btn ws-btn-ghost ws-btn-sm"
            type="button"
            :disabled="capabilities.can_restore !== true || archiving"
            @click="setProfileStatus(true)"
          >
            {{ archiving ? '处理中…' : '恢复' }}
          </button>
        </div>
      </header>

      <div v-if="errorMessage" class="ws-alert is-danger" role="alert">
        <strong>{{ errorMessage }}</strong>
        <ul v-if="fieldErrors.length" class="err-list">
          <li v-for="field in fieldErrors" :key="`${field.path}-${field.code}`">{{ field.path }}：{{ field.message }}</li>
        </ul>
      </div>

      <div v-if="conflict" class="ws-alert is-warning conflict-box" role="alert">
        <span>草稿已被其他管理员更新，你的本地修改仍保留。</span>
        <div class="conflict-actions">
          <button class="ws-btn ws-btn-sm" type="button" :disabled="saving" @click="useServerDraft">使用服务器草稿</button>
          <button class="ws-btn ws-btn-primary ws-btn-sm" type="button" :disabled="saving" @click="reapplyLocalDraft">基于最新 revision 重新应用</button>
        </div>
      </div>

      <div class="editor-split">
        <div class="editor-main">
          <template v-if="draft">
            <section class="dep-section">
              <div class="sec-head">
                <h3 class="ws-section-title">依赖设置</h3>
                <span class="ws-help ws-mono">草稿 r{{ draftForm.revision }}</span>
              </div>
              <div class="two-col">
                <div class="ws-field">
                  <label for="v2-python">Python 版本</label>
                  <WsSelect
                    id="v2-python"
                    v-model="draftForm.python_version"
                    :options="pythonVersionOptions"
                    aria-label="Python 版本"
                    :disabled="capabilities.can_edit_draft !== true"
                  />
                </div>
                <label class="ws-field">
                  <span>最低内存（MB）</span>
                  <input
                    id="v2-memory"
                    v-model.number="draftForm.minimum_memory_mb"
                    class="ws-input ws-mono"
                    type="number"
                    min="64"
                    max="65536"
                    :disabled="capabilities.can_edit_draft !== true"
                  />
                </label>
              </div>
            </section>

            <section class="dep-section">
              <div class="sec-head">
                <h4>Python 包</h4>
                <span class="ws-help">pip 直接依赖 · 未填版本 = 最新兼容稳定版</span>
              </div>
              <div class="add-row">
                <label class="ws-sr-only" for="v2-python-name">Python 包名</label>
                <input
                  id="v2-python-name"
                  v-model="newPython.name"
                  class="ws-input ws-mono"
                  placeholder="包名，例如 numpy"
                  :disabled="capabilities.can_edit_draft !== true"
                  @keyup.enter="addPythonPackage"
                />
                <label class="ws-sr-only" for="v2-python-version">Python 包版本</label>
                <input
                  id="v2-python-version"
                  v-model="newPython.version"
                  class="ws-input ws-mono"
                  placeholder="精确版本（可选）"
                  :disabled="capabilities.can_edit_draft !== true"
                  @keyup.enter="addPythonPackage"
                />
                <button class="ws-btn btn-ghost" type="button" :disabled="capabilities.can_edit_draft !== true" @click="addPythonPackage">添加</button>
                <button
                  class="ws-btn ws-btn-ghost ws-btn-sm"
                  type="button"
                  :disabled="capabilities.can_edit_draft !== true || candidateLoading.pip"
                  @click="searchCandidates('pip')"
                >
                  {{ candidateLoading.pip ? '搜索中…' : '搜索候选' }}
                </button>
              </div>
              <div v-if="candidateResults.pip.length" class="candidate-list" aria-label="Python 包候选">
                <div v-for="candidate in candidateResults.pip" :key="`pip-${candidate.name}`" class="candidate-item">
                  <button class="cand-btn is-name" type="button" :disabled="candidate.denied" @click="useCandidate('pip', candidate)">
                    {{ candidate.name }}（最新兼容版）
                  </button>
                  <button
                    v-for="version in candidate.versions"
                    :key="`${candidate.name}-${version}`"
                    class="cand-btn ws-mono"
                    type="button"
                    :disabled="candidate.denied"
                    @click="useCandidate('pip', candidate, version)"
                  >
                    {{ version }}
                  </button>
                  <span v-if="candidate.denied" class="ws-error">{{ candidate.deny_reason || '策略禁止' }}</span>
                  <span v-else-if="candidate.indexing" class="ws-help">索引生成中，构建时会再次验证</span>
                </div>
              </div>
              <table v-if="draftForm.python_packages.length" class="ws-table dep-table">
                <thead>
                  <tr>
                    <th scope="col">包名</th>
                    <th scope="col">版本</th>
                    <th scope="col">import 名（可选）</th>
                    <th scope="col" class="is-actions">操作</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="(item, index) in draftForm.python_packages" :key="`${item.name}-${index}`">
                    <td class="ws-mono">{{ item.name }}</td>
                    <td class="ws-mono ws-muted">{{ item.version || '最新兼容版' }}</td>
                    <td>
                      <input
                        class="ws-input import-input ws-mono"
                        :value="(item.import_names || []).join(', ')"
                        placeholder="逗号分隔"
                        :aria-label="`${item.name} 的 import 名`"
                        :disabled="capabilities.can_edit_draft !== true"
                        @input="setImportNames(item, $event.target.value)"
                      />
                    </td>
                    <td class="is-actions">
                      <button
                        class="ws-link"
                        type="button"
                        :aria-label="`删除 ${item.name}`"
                        :disabled="capabilities.can_edit_draft !== true"
                        @click="removePackage('python_packages', index)"
                      >
                        移除
                      </button>
                    </td>
                  </tr>
                </tbody>
              </table>
              <p v-else class="ws-help">暂无直接 Python 包。</p>
            </section>

            <section class="dep-section">
              <div class="sec-head">
                <h4>系统包</h4>
                <span class="ws-help">Debian 快照 · 平台安全策略会在构建前校验</span>
              </div>
              <div class="add-row">
                <label class="ws-sr-only" for="v2-system-name">系统包名</label>
                <input
                  id="v2-system-name"
                  v-model="newSystem.name"
                  class="ws-input ws-mono"
                  placeholder="apt 包名，例如 ffmpeg"
                  :disabled="capabilities.can_edit_draft !== true"
                  @keyup.enter="addSystemPackage"
                />
                <label class="ws-sr-only" for="v2-system-version">系统包版本</label>
                <input
                  id="v2-system-version"
                  v-model="newSystem.version"
                  class="ws-input ws-mono"
                  placeholder="快照版本（可选）"
                  :disabled="capabilities.can_edit_draft !== true"
                  @keyup.enter="addSystemPackage"
                />
                <button class="ws-btn btn-ghost" type="button" :disabled="capabilities.can_edit_draft !== true" @click="addSystemPackage">添加</button>
                <button
                  class="ws-btn ws-btn-ghost ws-btn-sm"
                  type="button"
                  :disabled="capabilities.can_edit_draft !== true || candidateLoading.apt"
                  @click="searchCandidates('apt')"
                >
                  {{ candidateLoading.apt ? '搜索中…' : '搜索候选' }}
                </button>
              </div>
              <div v-if="candidateResults.apt.length" class="candidate-list" aria-label="系统包候选">
                <div v-for="candidate in candidateResults.apt" :key="`apt-${candidate.name}`" class="candidate-item">
                  <button class="cand-btn is-name" type="button" :disabled="candidate.denied" @click="useCandidate('apt', candidate)">
                    {{ candidate.name }}（最新快照版）
                  </button>
                  <button
                    v-for="version in candidate.versions"
                    :key="`${candidate.name}-${version}`"
                    class="cand-btn ws-mono"
                    type="button"
                    :disabled="candidate.denied"
                    @click="useCandidate('apt', candidate, version)"
                  >
                    {{ version }}
                  </button>
                  <span v-if="candidate.description" class="ws-help">{{ candidate.description }}</span>
                  <span v-if="candidate.denied" class="ws-error">{{ candidate.deny_reason || '策略禁止' }}</span>
                  <span v-else-if="candidate.indexing" class="ws-help">apt 索引尚未生成，可直接输入后构建验证</span>
                </div>
              </div>
              <table v-if="draftForm.system_packages.length" class="ws-table dep-table">
                <thead>
                  <tr>
                    <th scope="col">包名</th>
                    <th scope="col">版本（选填）</th>
                    <th scope="col" class="is-actions">操作</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="(item, index) in draftForm.system_packages" :key="`${item.name}-${index}`">
                    <td class="ws-mono">{{ item.name }}</td>
                    <td class="ws-mono ws-muted">{{ item.version || '快照版本' }}</td>
                    <td class="is-actions">
                      <button
                        class="ws-link"
                        type="button"
                        :aria-label="`删除 ${item.name}`"
                        :disabled="capabilities.can_edit_draft !== true"
                        @click="removePackage('system_packages', index)"
                      >
                        移除
                      </button>
                    </td>
                  </tr>
                </tbody>
              </table>
              <p v-else class="ws-help">暂无直接系统包。</p>
              <p v-if="dirty || profileDirty" class="ws-help">请先保存草稿和基本信息后再提交构建。</p>
            </section>

            <!-- 候选版本构建报告 -->
            <section v-if="draft.candidate_version_id" class="report-section" aria-label="构建报告">
              <div class="sec-head">
                <h4>构建报告</h4>
                <span class="ws-badge" :class="draft.state === 'failed' ? 'is-danger' : (draft.state === 'ready' ? 'is-warning' : 'is-info')">
                  {{ draftStateMeta(draft.state).label }}
                </span>
              </div>

              <p v-if="draft.state === 'building'" class="ws-help">Worker 正在解析依赖和验证镜像，编辑区已锁定。</p>
              <p v-else-if="draft.state === 'failed'" class="ws-error">构建失败，请查看构建日志或修改草稿后重新构建。</p>
              <p v-else-if="draft.state === 'ready'" class="ws-alert is-warning">
                候选版本已构建成功，但<strong>尚未发布</strong>。核对报告并确认发布后，才会成为教师可选版本。
              </p>

              <p v-if="detail.recent_build?.error_code" class="ws-error">
                错误码：<span class="ws-mono">{{ detail.recent_build.error_code }}</span>
              </p>

              <p v-if="candidateVersion?.diff" class="ws-help">
                相对来源版本：Python {{ candidateVersion.diff.python_version?.from || '新建' }} → {{ candidateVersion.diff.python_version?.to }}；
                {{ diffCount(candidateVersion.diff, 'python_packages') }} 个 Python 依赖变化，
                {{ diffCount(candidateVersion.diff, 'system_packages') }} 个系统依赖变化。
              </p>

              <dl v-if="candidateVersion?.build_report" class="report-kv">
                <div>
                  <dt>镜像大小</dt>
                  <dd class="ws-mono">{{ formatBytes(candidateVersion.build_report.image_size_bytes) }}</dd>
                </div>
                <div>
                  <dt>lock SHA256</dt>
                  <dd class="ws-mono">{{ candidateVersion.build_report.lock_sha256 || '—' }}</dd>
                </div>
                <div>
                  <dt>自动发现 import</dt>
                  <dd>{{ (candidateVersion.build_report.imports || []).join('、') || '—' }}</dd>
                </div>
              </dl>

              <pre v-if="errorDetailText" class="report-pre ws-mono">{{ errorDetailText }}</pre>

              <div class="report-actions">
                <button v-if="detail.recent_build" class="ws-btn ws-btn-sm" type="button" :disabled="logLoading" @click="loadLog()">
                  {{ logLoading ? '加载日志…' : '查看日志' }}
                </button>
                <button
                  v-if="detail.recent_build?.capabilities?.can_retry === true || capabilities.can_retry === true"
                  class="ws-btn ws-btn-sm"
                  type="button"
                  :disabled="retrying"
                  @click="retry"
                >
                  {{ retrying ? '重试提交中…' : '重试最近一次构建' }}
                </button>
                <button
                  v-if="canPublishCandidate"
                  class="ws-btn ws-btn-primary ws-btn-sm"
                  type="button"
                  :disabled="publishing"
                  @click="openPublishDialog"
                >
                  发布候选版本
                </button>
              </div>
            </section>
          </template>

          <div v-else class="ws-alert is-warning no-draft-box">
            <span>当前没有草稿。创建草稿后可基于当前发布版本继续修改。</span>
            <button
              class="ws-btn ws-btn-primary ws-btn-sm"
              type="button"
              :disabled="capabilities.can_create_draft !== true"
              @click="createDraft"
            >
              创建草稿
            </button>
          </div>
        </div>

        <!-- 右栏：基本信息（独立保存）+ 版本历史 -->
        <aside class="editor-rail" aria-label="环境基本信息与版本历史">
          <section class="rail-section">
            <h3 class="ws-section-title">环境基本信息</h3>
            <label class="ws-field">
              <span>环境名称</span>
              <input
                id="v2-profile-name"
                v-model="profileForm.display_name"
                class="ws-input"
                :disabled="capabilities.can_edit_profile !== true"
              />
            </label>
            <label class="ws-field">
              <span>环境描述</span>
              <textarea
                id="v2-profile-description"
                v-model="profileForm.description"
                class="ws-textarea"
                rows="3"
                :disabled="capabilities.can_edit_profile !== true"
              ></textarea>
            </label>
            <div class="rail-save-row">
              <button
                class="ws-btn ws-btn-sm"
                type="button"
                :disabled="!profileDirty || !profileForm.display_name.trim() || savingProfile || capabilities.can_edit_profile !== true"
                @click="saveProfile"
              >
                {{ savingProfile ? '保存中…' : '保存基本信息' }}
              </button>
              <span v-if="profileDirty" class="ws-help">尚未保存</span>
            </div>
          </section>

          <section class="rail-section rail-history">
            <h4>版本历史</h4>
            <p class="ws-help">已发布版本内容不可修改。</p>
            <ul v-if="currentProfile.versions?.length" class="history-list">
              <li v-for="version in currentProfile.versions" :key="version.id" class="history-row">
                <div class="history-main">
                  <strong class="ws-mono">v{{ version.version_number }}</strong>
                  <span v-if="version.current" class="st-text is-primary">当前已发布</span>
                  <span v-else-if="version.published" class="ws-muted">曾发布</span>
                  <span v-else class="ws-muted">{{ VERSION_STATE_LABELS[version.status] || version.status }}</span>
                  <span class="ws-help ws-mono">Python {{ version.python_version || '—' }}</span>
                </div>
                <button
                  v-if="version.published && !version.current && capabilities.can_rollback === true"
                  class="ws-link"
                  type="button"
                  :disabled="rollingBackId !== null"
                  @click="rollback(version)"
                >
                  {{ rollingBackId === version.id ? '回滚中…' : '回滚' }}
                </button>
              </li>
            </ul>
            <p v-else class="ws-help">暂无版本记录。</p>
            <button type="button" class="ws-link" @click="emit('open-builds')">
              检查构建记录 <AppIcon name="chevron-right" :size="15" aria-hidden="true" />
            </button>
          </section>
        </aside>
      </div>
    </section>

    <section class="scope-note">
      <h2>版本生效范围</h2>
      <p>已发布版本内容不可更改。创建新草稿、构建并核对报告后，再将候选版本发布给教师。</p>
    </section>

    <!-- 新建环境弹窗 -->
    <WsDialog
      :model-value="showCreate"
      title="新建环境"
      size="form"
      :busy="creating"
      :close-on-backdrop="false"
      @update:model-value="(val) => !val && closeCreateModal()"
    >
      <form id="create-env-form" class="create-form" @submit.prevent="createProfile">
        <div v-if="createError" class="ws-alert is-danger" role="alert">{{ createError }}</div>
        <label class="ws-field">
          <span>环境名称 *</span>
          <input ref="createNameInput" id="v2-display-name" v-model="createForm.display_name" class="ws-input" autocomplete="off" />
        </label>
        <label class="ws-field">
          <span>描述</span>
          <input id="v2-description" v-model="createForm.description" class="ws-input" autocomplete="off" />
        </label>
      </form>
      <template #footer>
        <button class="ws-btn" type="button" data-cancel :disabled="creating" @click="closeCreateModal">取消</button>
        <button
          class="ws-btn ws-btn-primary"
          type="submit"
          form="create-env-form"
          :disabled="creating || !createForm.display_name.trim()"
        >
          {{ creating ? '创建中…' : '创建并编辑' }}
        </button>
      </template>
    </WsDialog>

    <!-- AD61 发布候选版本确认弹窗 -->
    <WsDialog
      :model-value="showPublishDialog"
      :title="`发布${currentProfile?.display_name || ''} v${candidateVersion?.version_number || ''}？`"
      size="form"
      :busy="publishing"
      :close-on-backdrop="false"
      @update:model-value="(val) => !val && closePublishDialog()"
    >
      <dl v-if="candidateVersion" class="pub-kv">
        <div>
          <dt>当前版</dt>
          <dd class="ws-mono">{{ currentProfile?.current_version ? `v${currentProfile.current_version.version_number}` : '未发布' }}</dd>
        </div>
        <div>
          <dt>候选版</dt>
          <dd class="ws-mono">
            v{{ candidateVersion.version_number }}
            <template v-if="detail?.recent_build?.id"> · 构建 #{{ detail.recent_build.id }}</template>
          </dd>
        </div>
        <div>
          <dt>最低内存</dt>
          <dd class="ws-mono">{{ candidateVersion.minimum_memory_mb || draftForm.minimum_memory_mb }} MB</dd>
        </div>
        <div>
          <dt>Python</dt>
          <dd class="ws-mono">{{ candidateVersion.python_version || draftForm.python_version }}</dd>
        </div>
        <div>
          <dt>依赖变更</dt>
          <dd>
            <template v-if="candidateVersion.diff">
              {{ diffCount(candidateVersion.diff, 'python_packages') }} 个 Python 包，
              {{ diffCount(candidateVersion.diff, 'system_packages') }} 个系统包
            </template>
            <template v-else>—</template>
          </dd>
        </div>
        <div v-if="candidateVersion.build_report?.image_size_bytes">
          <dt>镜像大小</dt>
          <dd class="ws-mono">{{ formatBytes(candidateVersion.build_report.image_size_bytes) }}</dd>
        </div>
      </dl>
      <p class="ws-alert pub-note">
        发布后教师可为新任务选择此版本。已绑定旧版本的历史作业与考试不会自动升级。
      </p>
      <template #footer>
        <button class="ws-btn" type="button" data-cancel :disabled="publishing" @click="closePublishDialog">返回核对</button>
        <button class="ws-btn ws-btn-primary" type="button" :disabled="publishing" @click="publish">
          {{ publishing ? '发布中…' : `发布 v${candidateVersion?.version_number || ''}` }}
        </button>
      </template>
    </WsDialog>

    <!-- AD60 构建日志抽屉：纯文本，严禁 v-html -->
    <WsDrawer
      :model-value="showLog"
      :title="logJob ? `构建日志 #${logJob.id}` : '构建日志'"
      :subtitle="currentProfile ? `${currentProfile.display_name} / 第 ${logJob?.attempt_number || 1} 次尝试` : ''"
      :width="560"
      @update:model-value="(val) => !val && closeLog()"
    >
      <div class="log-box">
        <header class="log-box-head">
          <span>构建记录 · 已脱敏</span>
          <button type="button" class="ws-link" :disabled="logLoading" @click="loadLog(logJob)">刷新</button>
        </header>
        <pre v-if="logLoading" class="log-text ws-mono" role="status">加载中…</pre>
        <pre v-else class="log-text ws-mono">{{ logText || '暂无日志' }}</pre>
      </div>
      <template #footer>
        <button type="button" class="ws-btn" @click="closeLog">关闭</button>
      </template>
    </WsDrawer>
  </div>
</template>

<style scoped>
.v2-editor { display: flex; flex-direction: column; gap: 22px; }
.v2-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.strong { display: block; font-weight: 600; color: var(--ws-ink); }
.sub-slug { display: block; font-size: 12px; color: var(--ws-muted); }
.is-selected-row td { background: #f3f7f4; }

.st-text { font-weight: 500; white-space: nowrap; }
.st-text.is-primary { color: var(--ws-primary); }
.st-text.is-warning { color: var(--ws-warning); }
.st-text.is-danger { color: var(--ws-danger); }
.st-text.is-info { color: var(--ws-info); }
.st-text.is-muted { color: var(--ws-muted); }

.editor-shell {
  padding-top: 22px;
  border-top: 1px solid var(--ws-border);
  display: flex;
  flex-direction: column;
  gap: 20px;
}
.editor-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; flex-wrap: wrap; }
.editor-heading { font-size: 22px; }
.editor-meta { margin-top: 4px; }
.editor-head-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.err-list { margin: 6px 0 0; padding-left: 18px; }
.conflict-box { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.conflict-actions { display: flex; gap: 8px; }

.editor-split {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 300px;
  gap: 36px;
  align-items: start;
}
.editor-main { display: flex; flex-direction: column; gap: 22px; min-width: 0; }
.dep-section { display: flex; flex-direction: column; gap: 12px; }
.sec-head { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.sec-head h4 { margin: 0; font-size: 15px; font-weight: 600; color: var(--ws-ink); }
.two-col { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; }
.add-row { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.add-row input { flex: 1; min-width: 150px; }

.candidate-list { display: flex; flex-direction: column; gap: 6px; }
.candidate-item {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  padding: 8px 10px;
  border: 1px dashed var(--ws-border-strong);
  border-radius: var(--ws-radius);
}
.cand-btn {
  padding: 4px 8px;
  border: 1px solid var(--ws-border);
  border-radius: var(--ws-radius);
  background: var(--ws-surface-subtle);
  color: var(--ws-ink);
  font-size: 12px;
}
.cand-btn.is-name { color: var(--ws-primary); font-weight: 600; }
.cand-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.import-input { min-height: 32px; padding: 4px 8px; font-size: 12px; }

.report-section {
  padding-top: 18px;
  border-top: 1px solid var(--ws-border);
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.report-kv { margin: 0; display: flex; flex-direction: column; }
.report-kv > div {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  padding: 8px 0;
  border-bottom: 1px solid var(--ws-border-soft);
}
.report-kv dt { color: var(--ws-muted); font-size: var(--ws-secondary-size); }
.report-kv dd { margin: 0; font-size: var(--ws-secondary-size); overflow-wrap: anywhere; text-align: right; }
.report-pre {
  margin: 0;
  padding: 12px;
  max-height: 180px;
  overflow: auto;
  border: 1px solid var(--ws-border);
  border-radius: var(--ws-radius);
  background: var(--ws-surface-subtle);
  font-size: 12px;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.report-actions { display: flex; flex-wrap: wrap; gap: 10px; }
.no-draft-box { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }

.editor-rail {
  padding-left: 28px;
  border-left: 1px solid var(--ws-border);
  display: flex;
  flex-direction: column;
  gap: 24px;
  min-width: 0;
}
.rail-section { display: flex; flex-direction: column; gap: 12px; }
.rail-section h4 { margin: 0; font-size: 14px; font-weight: 600; }
.rail-save-row { display: flex; align-items: center; gap: 10px; }
.rail-history { padding-top: 20px; border-top: 1px solid var(--ws-border); }
.history-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; }
.history-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 0;
  border-bottom: 1px solid var(--ws-border-soft);
}
.history-main { display: flex; flex-wrap: wrap; align-items: baseline; gap: 6px 10px; font-size: var(--ws-secondary-size); }

.scope-note { padding-top: 16px; border-top: 1px solid var(--ws-border); }
.scope-note h2 { margin: 0 0 6px; font-size: 14px; font-weight: 600; }
.scope-note p { margin: 0; color: var(--ws-muted); font-size: var(--ws-secondary-size); }

.create-form { display: flex; flex-direction: column; gap: 14px; }
.pub-kv { margin: 0; display: flex; flex-direction: column; }
.pub-kv > div {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 0;
  border-bottom: 1px solid var(--ws-border);
}
.pub-kv dt { color: var(--ws-muted); }
.pub-kv dd { margin: 0; text-align: right; color: var(--ws-ink); }
.pub-note {
  margin: 16px 0 0;
  border-left-color: var(--ws-muted);
  background: var(--ws-surface-subtle);
  color: var(--ws-ink);
}

.log-box { border: 1px solid var(--ws-border); border-radius: var(--ws-radius); overflow: hidden; }
.log-box-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 10px 14px;
  border-bottom: 1px solid var(--ws-border);
  background: var(--ws-surface-subtle);
  color: var(--ws-muted);
  font-size: var(--ws-secondary-size);
}
.log-text {
  margin: 0;
  padding: 14px;
  max-height: 60dvh;
  overflow: auto;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  font-size: 12.5px;
  line-height: 1.65;
}

@media (max-width: 960px) {
  .editor-split { grid-template-columns: 1fr; gap: 24px; }
  .editor-rail { padding-left: 0; padding-top: 20px; border-left: 0; border-top: 1px solid var(--ws-border); }
}
@media (max-width: 640px) {
  .two-col { grid-template-columns: 1fr; }
}
</style>
