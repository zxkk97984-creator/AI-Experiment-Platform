<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import WsSelect from '../../components/workspace/WsSelect.vue'
import WsDialog from '../../components/workspace/WsDialog.vue'
import CredentialExportPanel from '../../components/admin/CredentialExportPanel.vue'
import { accountAPI, errorMessage } from '../../api/accountManagement.js'
import { administrativeAPI } from '../../api/administrative.js'
import { usersAPI } from '../../api/users.js'
import { useAppStore } from '../../stores/app.js'
import { fetchDirectory } from '../../utils/pagination.js'
import { formatDateTime } from '../../utils/format.js'
import { isNavigationApproved, registerDraftSource, requestNavigation } from '../../composables/useLeaveGuard.js'
import { ROLE_MAP, USER_STATUS_MAP, statusBadge } from '../../utils/status.js'

const route = useRoute()
const router = useRouter()
const app = useAppStore()

const isNew = ref(route.params.id === 'new')
const user = ref(null)
const loading = ref(!isNew.value)
const form = ref({
  username: '',
  student_no: '',
  real_name: '',
  role: 'student',
  password: '',
  department: '',
  administrative_class_id: '',
  reason: '',
})
const saving = ref(false)
const formError = ref('')

// Separate state for non-student password reset so inputs never mix with profile/create.
const resetCurrentPassword = ref('')
const resetNewPassword = ref('')
const resetReason = ref('')
const resetBusy = ref(false)
const resetError = ref('')
const resetConfirmOpen = ref(false)

// Separate confirmation dialog when changing role on an existing user.
const roleConfirmOpen = ref(false)
const pendingPatch = ref(null)

// Optional active administrative classes for admin student creation.
const activeClasses = ref([])
const classesLoaded = ref(false)

let disposed = false
let loadSeq = 0
let unregisterDraft = null
let hydrating = false
let leaveBypassed = false

const roleOptions = [
  { value: 'student', label: '学生' },
  { value: 'teacher', label: '教师' },
  { value: 'admin', label: '管理员' },
]

const classOptions = computed(() => [
  { value: '', label: '暂不分班' },
  ...activeClasses.value.map(c => ({
    value: String(c.id),
    label: [c.major?.name, c.entry_year ? `${c.entry_year}级` : '', c.name].filter(Boolean).join(' · ') + (c.code ? `（${c.code}）` : ''),
  })),
])

const roleHeading = computed(() => {
  if (!isNew.value) return '账号与身份'
  if (form.value.role === 'teacher') return '教师身份'
  if (form.value.role === 'admin') return '管理员身份'
  return '学生身份'
})

const submitLabel = computed(() => {
  if (saving.value) return '保存中…'
  if (!isNew.value) return '保存资料'
  if (form.value.role === 'teacher') return '创建教师账号'
  if (form.value.role === 'admin') return '创建管理员账号'
  return '创建学生账号'
})

const roleChanged = computed(() => !isNew.value && Boolean(user.value) && form.value.role !== user.value.role)

const isDirty = computed(() => {
  if (isNew.value) {
    return Boolean(
      form.value.username || form.value.student_no || form.value.real_name
      || form.value.department || form.value.password || form.value.administrative_class_id || form.value.reason,
    )
  }
  if (!user.value) return false
  return form.value.role !== user.value.role
    || form.value.real_name !== (user.value.real_name ?? '')
    || form.value.department !== (user.value.department ?? '')
    || (form.value.role === 'student' && form.value.student_no !== (user.value.student_no ?? ''))
})

function clearSensitiveInputs() {
  form.value.password = ''
  resetCurrentPassword.value = ''
  resetNewPassword.value = ''
  resetReason.value = ''
  resetError.value = ''
  resetConfirmOpen.value = false
}

watch(() => form.value.role, (nextRole, prevRole) => {
  if (hydrating || nextRole === prevRole) return
  clearSensitiveInputs()
  formError.value = ''
  if (isNew.value) {
    if (nextRole === 'student') {
      form.value.username = ''
      ensureClassesLoaded()
    } else {
      form.value.student_no = ''
      form.value.administrative_class_id = ''
    }
  }
})

async function ensureClassesLoaded() {
  if (classesLoaded.value || !administrativeAPI?.listClasses) return
  try {
    activeClasses.value = await fetchDirectory(administrativeAPI.listClasses, { status: 'active' })
    classesLoaded.value = true
  } catch { /* optional field; do not block creation */ }
}

function syncFormFromUser(data) {
  if (!data) return
  hydrating = true
  user.value = data
  form.value = {
    username: data.username || '',
    student_no: data.student_no || '',
    real_name: data.real_name || '',
    role: data.role || form.value.role,
    department: data.department || '',
    administrative_class_id: '',
    reason: '',
    password: '',
  }
  hydrating = false
}

function resetFormClean() {
  hydrating = true
  form.value = {
    username: '',
    student_no: '',
    real_name: '',
    role: 'student',
    password: '',
    department: '',
    administrative_class_id: '',
    reason: '',
  }
  hydrating = false
}

function goBackToList({ bypassGuard = false } = {}) {
  let savedQuery = null
  try {
    const raw = sessionStorage.getItem('adm_users_return_query')
    if (raw) savedQuery = JSON.parse(raw)
  } catch { /* ignore */ }
  const clean = {}
  if (savedQuery && typeof savedQuery === 'object') {
    for (const key of ['q', 'role', 'status', 'page']) {
      if (savedQuery[key]) clean[key] = String(savedQuery[key])
    }
  }
  const target = Object.keys(clean).length ? { path: '/admin/users', query: clean } : '/admin/users'
  if (bypassGuard) {
    leaveBypassed = true
    return Promise.resolve(router.push(target)).finally(() => {
      leaveBypassed = false
    })
  }
  requestNavigation(() => router.push(target), { actionLabel: '返回用户目录' })
}

onBeforeRouteLeave((to) => {
  if (leaveBypassed || isNavigationApproved()) return true
  if (!isDirty.value) return true
  requestNavigation(() => router.push(to.fullPath), { actionLabel: '离开用户编辑页' })
  return false
})

async function loadUser(paramId) {
  const seq = ++loadSeq
  isNew.value = paramId === 'new'
  user.value = null
  formError.value = ''
  roleConfirmOpen.value = false
  pendingPatch.value = null
  hydrating = true
  clearSensitiveInputs()

  if (isNew.value) {
    form.value = {
      username: '',
      student_no: '',
      real_name: '',
      role: 'student',
      password: '',
      department: '',
      administrative_class_id: '',
      reason: '',
    }
    loading.value = false
    hydrating = false
    ensureClassesLoaded()
    return
  }

  loading.value = true
  try {
    const res = await usersAPI.get(paramId)
    if (disposed || seq !== loadSeq) return
    user.value = res.data
    form.value = {
      username: res.data.username,
      student_no: res.data.student_no || '',
      real_name: res.data.real_name || '',
      role: res.data.role,
      department: res.data.department || '',
      administrative_class_id: '',
      reason: '',
      password: '',
    }
  } catch {
    if (disposed || seq !== loadSeq) return
    app.showToast('用户不存在', 'error')
    router.push('/admin/users')
  } finally {
    hydrating = false
    if (!disposed && seq === loadSeq) loading.value = false
  }
}

function buildUpdatePatch() {
  // Do not restore a role or login ID changed by another administrator
  // while this form was open for a name/department correction.
  const patch = {}
  for (const key of ['role', 'real_name', 'department']) {
    if (form.value[key] !== (user.value[key] ?? '')) patch[key] = form.value[key] || null
  }
  if (form.value.role === 'student' && (patch.role || form.value.student_no !== (user.value.student_no ?? ''))) {
    patch.student_no = form.value.student_no.trim()
  } else if (patch.role && user.value.role === 'student') {
    patch.student_no = null
  }
  return patch
}

async function handleSave() {
  if (saving.value || (!isNew.value && !user.value)) return
  formError.value = ''

  if (form.value.role !== 'student' && !form.value.username.trim()) {
    formError.value = '请输入登录用户名'
    app.showToast('请输入用户名', 'error')
    return
  }
  if (form.value.role === 'student' && !form.value.student_no.trim()) {
    formError.value = '学生必须填写学号'
    app.showToast('学生必须填写学号', 'error')
    return
  }
  if (isNew.value && !form.value.real_name.trim()) {
    formError.value = '请输入真实姓名'
    app.showToast('请输入真实姓名', 'error')
    return
  }

  if (isNew.value) {
    if (form.value.role !== 'student' && !form.value.password) {
      formError.value = '请输入初始密码'
      app.showToast('请输入密码', 'error')
      return
    }
    await submitCreate()
    return
  }

  const patch = buildUpdatePatch()
  if (!Object.keys(patch).length) {
    app.showToast('没有需要保存的更改', 'info')
    return
  }
  if (patch.role) {
    if (!form.value.reason.trim()) {
      formError.value = '调整用户角色时请填写操作原因'
      app.showToast('请填写操作原因', 'error')
      return
    }
    pendingPatch.value = patch
    roleConfirmOpen.value = true
    return
  }
  await submitUpdate(patch)
}

async function submitCreate() {
  saving.value = true
  try {
    const student = form.value.role === 'student'
    const payload = {
      username: student ? '' : form.value.username.trim(),
      real_name: form.value.real_name.trim(),
      role: form.value.role,
      department: form.value.department.trim() || undefined,
      student_no: student ? form.value.student_no.trim() : undefined,
      password: student ? undefined : form.value.password,
      reason: form.value.reason.trim() || undefined,
    }
    if (student && form.value.administrative_class_id) {
      payload.administrative_class_id = Number(form.value.administrative_class_id)
    }
    const result = await usersAPI.create(payload)
    if (disposed) return
    app.showToast('用户已创建', 'success')
    if (result.data.role === 'student') {
      isNew.value = false
      syncFormFromUser(result.data)
      leaveBypassed = true
      try {
        await router.replace?.(`/admin/users/${result.data.id}/edit`)
      } finally {
        leaveBypassed = false
      }
      return
    }
    resetFormClean()
    await goBackToList({ bypassGuard: true })
  } catch (e) {
    if (!disposed) {
      const msg = e?.response?.data?.detail?.message || '保存失败'
      formError.value = msg
      app.showToast(msg, 'error')
    }
  } finally {
    if (!disposed) saving.value = false
  }
}

async function submitUpdate(patch) {
  if (!patch || saving.value || !user.value) return
  saving.value = true
  try {
    // Never include password in profile update payload.
    const { data } = await usersAPI.update(user.value.id, { ...patch, reason: form.value.reason.trim() || null })
    if (disposed) return
    if (data) syncFormFromUser(data)
    else syncFormFromUser({ ...user.value, ...patch })
    roleConfirmOpen.value = false
    pendingPatch.value = null
    app.showToast('用户已更新', 'success')
    await goBackToList({ bypassGuard: true })
  } catch (e) {
    if (!disposed) {
      const msg = e?.response?.data?.detail?.message || '保存失败'
      formError.value = msg
      roleConfirmOpen.value = false
      app.showToast(msg, 'error')
    }
  } finally {
    if (!disposed) saving.value = false
  }
}

async function resetStudent() {
  if (resetBusy.value || !user.value) return
  resetBusy.value = true
  try {
    const { data } = await accountAPI.previewReset({ student_ids: [user.value.id] })
    if (!disposed) await router.push(`/admin/batches/${data.id}`)
  } catch (e) {
    if (!disposed) app.showToast(errorMessage(e), 'error')
  } finally {
    if (!disposed) resetBusy.value = false
  }
}

function requestResetOther() {
  if (resetBusy.value || !user.value) return
  resetError.value = ''
  if (!resetCurrentPassword.value || !resetNewPassword.value || !resetReason.value.trim()) {
    resetError.value = '请填写管理员当前密码、新的临时密码与重置原因'
    return
  }
  resetConfirmOpen.value = true
}

async function confirmResetOther() {
  if (resetBusy.value || !user.value) return
  resetBusy.value = true
  resetError.value = ''
  try {
    await usersAPI.resetPassword(user.value.id, {
      current_password: resetCurrentPassword.value,
      password: resetNewPassword.value,
      reason: resetReason.value.trim(),
    })
    if (disposed) return
    resetConfirmOpen.value = false
    resetCurrentPassword.value = ''
    resetNewPassword.value = ''
    resetReason.value = ''
    app.showToast('密码已重置', 'success')
  } catch (e) {
    if (!disposed) {
      const msg = errorMessage(e)
      resetError.value = msg
      resetConfirmOpen.value = false
      app.showToast(msg, 'error')
    }
  } finally {
    resetCurrentPassword.value = ''
    if (!disposed) resetBusy.value = false
  }
}

watch(() => route.params.id, nextId => {
  if (nextId !== undefined) loadUser(nextId)
})

onMounted(() => {
  loadUser(route.params.id)
  unregisterDraft = registerDraftSource('admin-user-edit', {
    label: isNew.value ? '新建用户表单' : '编辑用户资料',
    isDirty: () => isDirty.value,
    handlesRouteGuard: true,
  })
})

onBeforeUnmount(() => {
  disposed = true
  clearSensitiveInputs()
  unregisterDraft?.()
})
</script>

<template>
  <AppLayout content-mode="form">
    <div class="ws-page account-page--admin ue-page">
      <header class="ws-page-head ue-head">
        <div>
          <h1 class="ws-page-title">
            {{ isNew ? '创建用户' : `编辑用户 · ${user?.real_name || user?.username || ''}` }}
          </h1>
          <p class="ws-page-sub ue-sub">
            <button type="button" class="ws-link" @click="goBackToList">
              <AppIcon name="back" :size="14" aria-hidden="true" />
              用户目录
            </button>
            <span v-if="!isNew && user" class="ws-muted ws-mono">用户 ID {{ user.id }}</span>
          </p>
        </div>
        <div v-if="!isNew && user" class="ws-page-actions">
          <RouterLink
            class="ws-btn"
            :to="{ path: '/admin/account-security', query: { target_id: String(user.id) } }"
          >
            查看操作记录
          </RouterLink>
        </div>
      </header>

      <hr class="ws-divider ue-divider" />

      <p v-if="loading" class="ws-muted" role="status">正在加载用户信息…</p>

      <div v-else class="ue-grid">
        <div class="ue-main">
          <section aria-labelledby="ue-form-heading">
            <h2 id="ue-form-heading" class="ws-section-title ue-section-title">{{ roleHeading }}</h2>

            <form class="form-card ue-form" @submit.prevent="handleSave">
              <div class="ue-form-row">
                <div v-if="isNew" class="ws-field">
                  <label for="user-role">用户角色</label>
                  <WsSelect id="user-role" v-model="form.role" :options="roleOptions" aria-label="用户角色" :disabled="saving" />
                </div>
                <div class="ws-field">
                  <label for="user-real_name">{{ isNew ? '真实姓名 *' : '姓名' }}</label>
                  <input
                    id="user-real_name"
                    v-model="form.real_name"
                    class="ws-input"
                    :required="isNew"
                    maxlength="120"
                    :disabled="saving"
                    placeholder="输入真实姓名"
                  />
                </div>
                <div v-if="!isNew" class="ws-field">
                  <label for="user-role">角色</label>
                  <WsSelect id="user-role" v-model="form.role" :options="roleOptions" aria-label="角色" :disabled="saving" />
                </div>
              </div>

              <div v-if="form.role === 'student'" class="ue-form-row">
                <div class="ws-field">
                  <label for="user-student_no">{{ isNew ? '学号 *' : '学号' }}</label>
                  <input
                    id="user-student_no"
                    v-model="form.student_no"
                    class="ws-input ws-mono"
                    required
                    maxlength="80"
                    :disabled="saving"
                    placeholder="输入唯一学号"
                  />
                </div>
                <div class="ws-field">
                  <label for="user-department">{{ isNew ? '院系（选填）' : '院系' }}</label>
                  <input
                    id="user-department"
                    v-model="form.department"
                    class="ws-input"
                    maxlength="120"
                    :disabled="saving"
                    placeholder="如：计算机学院"
                  />
                </div>
              </div>

              <template v-else>
                <div class="ws-field">
                  <label for="user-username">{{ isNew ? '登录用户名 *' : '登录用户名' }}</label>
                  <input
                    id="user-username"
                    v-model="form.username"
                    class="ws-input ws-mono"
                    :disabled="!isNew || saving"
                    :required="isNew"
                    maxlength="80"
                    placeholder="输入登录用户名"
                  />
                </div>
                <div class="ws-field">
                  <label for="user-department">{{ isNew ? '院系（选填）' : '院系' }}</label>
                  <input
                    id="user-department"
                    v-model="form.department"
                    class="ws-input"
                    maxlength="120"
                    :disabled="saving"
                    placeholder="如：计算机学院"
                  />
                </div>
              </template>

              <div v-if="!isNew && form.role === 'student' && user && user.username !== user.student_no" class="ws-field">
                <label for="user-username">登录用户名</label>
                <input id="user-username" :value="form.username" class="ws-input ws-mono" disabled />
              </div>

              <div v-if="isNew && form.role === 'student'" class="ws-field">
                <label for="user-admin-class">行政班（可选）</label>
                <WsSelect
                  id="user-admin-class"
                  v-model="form.administrative_class_id"
                  :options="classOptions"
                  aria-label="行政班"
                  :disabled="saving"
                />
                <p class="ws-help">管理员可留空创建暂未分班学生；后续可在教务管理中补全归属。</p>
              </div>

              <div v-if="isNew && form.role !== 'student'" class="ws-field">
                <label for="user-password">初始密码 *</label>
                <input
                  id="user-password"
                  v-model="form.password"
                  class="ws-input"
                  type="password"
                  required
                  autocomplete="new-password"
                  :disabled="saving"
                  placeholder="设置符合当前策略的密码"
                />
              </div>

              <p v-if="!isNew" class="ws-alert ue-neutral-note">
                <template v-if="form.role === 'student'">
                  此账号使用学号登录。更正学号时将同步更新登录名，其他资料修改不影响密码。
                </template>
                <template v-else>
                  原登录用户名保持不变。资料保存不会修改密码，留空任何密码字段均不会覆盖原密码。
                </template>
              </p>

              <div class="ws-field">
                <label for="user-reason">操作原因 {{ roleChanged ? '*' : '（选填）' }}</label>
                <textarea
                  id="user-reason"
                  v-model="form.reason"
                  class="ws-textarea"
                  rows="3"
                  maxlength="500"
                  :disabled="saving"
                  :required="roleChanged"
                  :placeholder="isNew ? '说明创建原因（可选）' : '说明资料更正或角色调整原因'"
                />
              </div>

              <p v-if="formError" role="alert" class="ws-alert is-danger">{{ formError }}</p>

              <div class="ue-form-actions">
                <button type="submit" class="ws-btn ws-btn-primary" :disabled="saving || (!isNew && !user)">
                  {{ submitLabel }}
                </button>
                <button type="button" class="ws-btn" :disabled="saving" @click="goBackToList">取消</button>
              </div>
            </form>
          </section>

          <div v-if="user?.role === 'student'" class="ue-cred-section adm-cred-embed">
            <CredentialExportPanel :user-id="user.id" />
          </div>
        </div>

        <aside class="ue-rail" :aria-label="isNew ? '创建说明' : '账号安全'">
          <template v-if="isNew">
            <h2 class="ws-section-title ue-section-title">创建说明</h2>
            <template v-if="form.role === 'teacher'">
              <p class="ue-rail-text">请先核对登录名与真实姓名。创建教师账号后，可在授课安排中指定教学班。</p>
              <RouterLink class="ws-link ue-rail-link" to="/admin/offerings">
                查看授课安排
                <AppIcon name="arrow-right" :size="14" aria-hidden="true" />
              </RouterLink>
            </template>
            <template v-else-if="form.role === 'student'">
              <p class="ue-rail-text">学号即登录账号，系统为学生生成独立随机临时密码。创建后请下载凭据单独发放，首次登录须修改密码。</p>
              <p class="ue-rail-text">行政班可暂留空（管理员例外），不自动关联教学班。</p>
              <RouterLink class="ws-link ue-rail-link" to="/admin/academics">
                查看行政班
                <AppIcon name="arrow-right" :size="14" aria-hidden="true" />
              </RouterLink>
            </template>
            <template v-else>
              <p class="ue-rail-text">管理员账号拥有全平台管理权限，请核实身份并设置符合当前策略的初始密码。</p>
            </template>
          </template>

          <template v-else-if="user">
            <h2 class="ws-section-title ue-section-title">账号安全</h2>
            <dl class="ue-kv">
              <div>
                <dt>当前状态</dt>
                <dd :class="user.status === 'active' ? 'is-ok' : 'is-warn'">
                  {{ statusBadge(USER_STATUS_MAP, user.status).label }}
                </dd>
              </div>
              <div>
                <dt>登录用户名</dt>
                <dd class="ws-mono">{{ user.username }}</dd>
              </div>
              <div v-if="user.must_change_password">
                <dt>密码状态</dt>
                <dd class="is-warn">需首次改密</dd>
              </div>
              <div v-if="user.temporary_password_expires_at">
                <dt>临时密码截止</dt>
                <dd class="ws-mono">{{ formatDateTime(user.temporary_password_expires_at) }}</dd>
              </div>
              <div v-if="user.role === 'student'">
                <dt>行政班</dt>
                <dd>
                  <template v-if="user.administrative_class?.name">{{ user.administrative_class.name }}</template>
                  <RouterLink v-else class="ws-link" to="/admin/academics">在教务管理查看</RouterLink>
                </dd>
              </div>
            </dl>

            <section class="ue-reset-block" aria-labelledby="ue-reset-heading">
              <h3 id="ue-reset-heading" class="ue-reset-title">独立密码重置</h3>
              <template v-if="user.role === 'student'">
                <p class="ue-rail-text">重置后原登录会话将失效。请先核实身份，再预览重置范围。</p>
                <button type="button" class="ws-btn" :disabled="resetBusy" @click="resetStudent">
                  {{ resetBusy ? '生成预览中…' : '预览学生密码重置' }}
                </button>
              </template>
              <form v-else class="ue-reset-form" @submit.prevent="requestResetOther">
                <p class="ue-rail-text">重置会撤销该用户旧登录；资料保存不会修改密码。</p>
                <div class="ws-field">
                  <label for="reset-current-pwd">管理员当前密码 *</label>
                  <input
                    id="reset-current-pwd"
                    v-model="resetCurrentPassword"
                    class="ws-input"
                    type="password"
                    required
                    autocomplete="current-password"
                    :disabled="resetBusy"
                  />
                </div>
                <div class="ws-field">
                  <label for="reset-new-pwd">新的临时密码 *</label>
                  <input
                    id="reset-new-pwd"
                    v-model="resetNewPassword"
                    class="ws-input"
                    type="password"
                    required
                    minlength="8"
                    autocomplete="new-password"
                    :disabled="resetBusy"
                  />
                </div>
                <div class="ws-field">
                  <label for="reset-reason">重置原因 *</label>
                  <input
                    id="reset-reason"
                    v-model="resetReason"
                    class="ws-input"
                    required
                    maxlength="500"
                    :disabled="resetBusy"
                  />
                </div>
                <p v-if="resetError" role="alert" class="ws-alert is-danger">{{ resetError }}</p>
                <button type="submit" class="ws-btn" :disabled="resetBusy">
                  {{ resetBusy ? '重置中…' : '重置密码' }}
                </button>
              </form>
            </section>
          </template>
        </aside>
      </div>

      <WsDialog
        :model-value="roleConfirmOpen"
        title="确认调整用户角色？"
        size="confirm"
        danger
        :busy="saving"
        :close-on-backdrop="false"
        @update:model-value="value => { if (!value && !saving) roleConfirmOpen = false }"
      >
        <div v-if="user" class="ue-dialog-body">
          <p>
            即将把 <strong>{{ user.real_name || user.username }}</strong>（<span class="ws-mono">{{ user.username }}</span>）的角色从
            <strong>{{ statusBadge(ROLE_MAP, user.role).label }}</strong> 调整为
            <strong>{{ statusBadge(ROLE_MAP, form.role).label }}</strong>。
          </p>
          <p class="ws-alert is-danger">
            角色变更会影响该账号的访问权限；若存在进行中的考试或为最后一个有效管理员，服务端将阻止此操作。
          </p>
          <p class="ws-help">操作原因：{{ form.reason }}</p>
        </div>
        <template #footer>
          <button type="button" class="ws-btn" data-cancel :disabled="saving" @click="roleConfirmOpen = false">取消</button>
          <button type="button" class="ws-btn ws-btn-danger" :disabled="saving" @click="submitUpdate(pendingPatch)">
            {{ saving ? '保存中…' : '确认调整角色' }}
          </button>
        </template>
      </WsDialog>

      <WsDialog
        :model-value="resetConfirmOpen"
        title="确认重置该用户密码？"
        size="confirm"
        danger
        :busy="resetBusy"
        :close-on-backdrop="false"
        @update:model-value="value => { if (!value && !resetBusy) resetConfirmOpen = false }"
      >
        <div v-if="user" class="ue-dialog-body">
          <p>
            即将重置 <strong>{{ user.real_name || user.username }}</strong>（<span class="ws-mono">{{ user.username }}</span>）的登录密码。
          </p>
          <p class="ws-alert is-danger">重置后该用户原有登录会话将立即失效，并需使用新临时密码重新登录。</p>
        </div>
        <template #footer>
          <button type="button" class="ws-btn" data-cancel :disabled="resetBusy" @click="resetConfirmOpen = false">取消</button>
          <button type="button" class="ws-btn ws-btn-danger" :disabled="resetBusy" @click="confirmResetOther">
            {{ resetBusy ? '重置中…' : '确认重置密码' }}
          </button>
        </template>
      </WsDialog>
    </div>
  </AppLayout>
</template>

<style scoped>
.ue-page {
  gap: 0;
}

.ue-head {
  margin-bottom: 14px;
}

.ue-sub {
  gap: 16px;
  font-size: var(--ws-secondary-size);
}

.ue-divider {
  margin: 0 0 28px;
}

.ue-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 320px;
  gap: 40px;
  align-items: start;
}

.ue-main {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 32px;
}

.ue-section-title {
  margin-bottom: 18px;
}

.ue-form {
  display: grid;
  gap: 18px;
  max-width: 720px;
}

.ue-form-row {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px 20px;
}

.ue-neutral-note {
  margin: 0;
  border-left-color: var(--ws-muted);
  background: var(--ws-surface-subtle);
  color: var(--ws-ink);
}

.ue-form-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  padding-top: 4px;
}

.ue-cred-section {
  max-width: 720px;
  padding-top: 24px;
  border-top: 1px solid var(--ws-border);
}

.ue-rail {
  min-width: 0;
  padding-left: 32px;
  border-left: 1px solid var(--ws-border);
}

.ue-rail-text {
  margin: 0 0 12px;
  color: var(--ws-muted);
  font-size: var(--ws-secondary-size);
  line-height: 1.7;
}

.ue-rail-link {
  font-size: var(--ws-secondary-size);
}

.ue-kv {
  margin: 0 0 24px;
  border-top: 1px solid var(--ws-border);
}

.ue-kv > div {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 0;
  border-bottom: 1px solid var(--ws-border);
  font-size: var(--ws-secondary-size);
}

.ue-kv dt {
  color: var(--ws-ink);
}

.ue-kv dd {
  margin: 0;
  color: var(--ws-muted);
  text-align: right;
  overflow-wrap: anywhere;
}

.ue-kv dd.is-ok { color: var(--ws-primary); }
.ue-kv dd.is-warn { color: var(--ws-warning); }

.ue-reset-title {
  margin: 0 0 8px;
  font-size: var(--ws-body-size);
  font-weight: 600;
  color: var(--ws-ink);
}

.ue-reset-form {
  display: grid;
  gap: 12px;
}

.ue-reset-form .ws-btn {
  justify-self: start;
}

.ue-dialog-body {
  display: grid;
  gap: 12px;
  font-size: var(--ws-body-size);
  line-height: 1.6;
}

.ue-dialog-body p {
  margin: 0;
}

@media (max-width: 960px) {
  .ue-grid {
    grid-template-columns: minmax(0, 1fr);
    gap: 28px;
  }
  .ue-rail {
    padding-left: 0;
    padding-top: 24px;
    border-left: 0;
    border-top: 1px solid var(--ws-border);
  }
}

@media (max-width: 600px) {
  .ue-form-row {
    grid-template-columns: 1fr;
  }
}
</style>
