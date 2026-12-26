<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import PracticeGrowthPanel from '../components/practice/PracticeGrowthPanel.vue'
import AppLayout from '../components/layout/AppLayout.vue'
import AppIcon from '../components/ui/AppIcon.vue'
import PasswordForm from '../components/account/PasswordForm.vue'
import TeacherAccountPage from '../components/account/TeacherAccountPage.vue'
import { accountAPI, errorMessage } from '../api/accountManagement.js'
import { useAuthStore } from '../stores/auth.js'
import { registerDraftSource, requestNavigation } from '../composables/useLeaveGuard.js'
import { createLatestRequestGuard } from '../utils/latestRequest.js'

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()

const isStudent = computed(() => auth.role === 'student' || auth.isStudent === true)
const isTeacher = computed(() => auth.role === 'teacher' || auth.isTeacher === true)
const isAdmin = computed(() => auth.role === 'admin' || auth.isAdmin === true)

const tabs = computed(() => [
  { key: 'profile', label: '账号资料', icon: 'user' },
  ...(isStudent.value ? [{ key: 'growth', label: '成长记录', icon: 'chart' }] : []),
  { key: 'security', label: '账号安全', icon: 'lock' },
])
const activeTab = computed(() => (tabs.value.some(tab => tab.key === route.query.tab) ? route.query.tab : 'profile'))

watch(() => [route.query.tab, isStudent.value, isTeacher.value], () => {
  if (route.query.tab && !tabs.value.some(tab => tab.key === route.query.tab)) {
    router.replace({ path: route.path, query: { ...route.query, tab: 'profile' } })
  }
}, { immediate: true })

const profile = ref(null)
const nickname = ref('')
const originalNickname = ref('')
const loading = ref(false)
const loadFailed = ref(false)
const error = ref('')
const message = ref('')
const busy = ref(false)
const requestGuard = createLatestRequestGuard()

const dirty = computed(() => !isTeacher.value && Boolean(profile.value) && nickname.value !== originalNickname.value)
const pageTitle = computed(() => {
  if (activeTab.value === 'security') return '账号安全'
  if (activeTab.value === 'growth') return '成长记录'
  return '个人资料'
})
const displayName = computed(() => profile.value?.real_name || auth.user?.real_name || (isAdmin.value ? '管理员' : '当前账号'))
const roleLabel = computed(() => (isAdmin.value ? '管理员' : isStudent.value ? '学生' : '账号'))
const identitySummary = computed(() => {
  if (isStudent.value) {
    return [roleLabel.value, profile.value?.administrative_class?.name].filter(Boolean).join(' · ')
  }
  return roleLabel.value
})
const canManageGlobalSecurity = computed(() => isAdmin.value)

function selectTab(tab) {
  if (tab === activeTab.value) return
  requestNavigation(() => {
    error.value = ''
    message.value = ''
    return router.push({ path: route.path, query: { ...route.query, tab } })
  }, { actionLabel: '切换个人中心栏目' })
}

async function loadProfile() {
  if (isTeacher.value) return
  const token = requestGuard.begin()
  loading.value = true
  loadFailed.value = false
  error.value = ''
  try {
    const { data } = await accountAPI.profile()
    if (!requestGuard.isLatest(token)) return
    profile.value = data
    nickname.value = data.nickname || ''
    originalNickname.value = nickname.value
  } catch (e) {
    if (!requestGuard.isLatest(token)) return
    loadFailed.value = true
    error.value = errorMessage(e)
  } finally {
    if (requestGuard.isLatest(token)) loading.value = false
  }
}

async function save() {
  if (busy.value) return false
  busy.value = true
  error.value = ''
  message.value = ''
  try {
    const { data } = await accountAPI.updateProfile({ nickname: nickname.value })
    const merged = { ...(profile.value || {}), ...(data || {}) }
    profile.value = merged
    nickname.value = merged.nickname || ''
    originalNickname.value = nickname.value
    auth.setUser(merged)
    message.value = '昵称已保存'
    return true
  } catch (e) {
    error.value = errorMessage(e)
    throw e
  } finally {
    busy.value = false
  }
}

async function handleSaveSubmit() {
  try {
    await save()
  } catch {
    // Error message is already rendered inline.
  }
}

let unregisterDraft = null
onMounted(() => {
  if (!isTeacher.value) {
    unregisterDraft = registerDraftSource('account-profile-nickname', {
      label: '个人资料中的界面昵称',
      isDirty: () => dirty.value && activeTab.value === 'profile',
      save,
    })
    loadProfile()
  }
})

watch(() => [auth.user?.id ?? null, auth.role], ([nextId, nextRole], [prevId, prevRole]) => {
  if (nextId === prevId && nextRole === prevRole) return
  profile.value = null
  nickname.value = ''
  originalNickname.value = ''
  error.value = ''
  message.value = ''
  if (isTeacher.value) {
    unregisterDraft?.()
    unregisterDraft = null
    return
  }
  if (!unregisterDraft) {
    unregisterDraft = registerDraftSource('account-profile-nickname', {
      label: '个人资料中的界面昵称',
      isDirty: () => dirty.value && activeTab.value === 'profile',
      save,
    })
  }
  loadProfile()
})

onBeforeUnmount(() => {
  requestGuard.invalidate()
  unregisterDraft?.()
})
</script>

<template>
  <AppLayout content-mode="form">
    <TeacherAccountPage v-if="isTeacher" />
    <div v-else class="ws-page account-page profile-page">
      <header class="profile-head">
        <h1 class="ws-page-title">{{ pageTitle }}</h1>
        <p class="ws-page-sub profile-sub">
          <span>{{ displayName }}</span>
          <span class="profile-sep" aria-hidden="true">/</span>
          <span>{{ roleLabel }}</span>
        </p>
      </header>

      <nav class="ws-tabs tabs profile-tabs" role="tablist" aria-label="个人中心栏目">
        <button
          v-for="tab in tabs"
          :key="tab.key"
          type="button"
          class="ws-tab tab"
          role="tab"
          :aria-selected="activeTab === tab.key"
          :aria-current="activeTab === tab.key ? 'page' : undefined"
          :class="{ active: activeTab === tab.key, 'is-active': activeTab === tab.key }"
          @click="selectTab(tab.key)"
        >
          <AppIcon :name="tab.icon" :size="15" aria-hidden="true" />{{ tab.label }}
        </button>
      </nav>

      <div class="profile-sections">
        <template v-if="activeTab === 'profile'">
          <div v-if="loading && !profile" class="ws-empty profile-state" aria-busy="true">
            <strong>正在加载账号资料…</strong>
          </div>
          <div v-else-if="loadFailed && !profile" class="ws-empty profile-state" role="alert">
            <strong>账号资料加载失败</strong>
            <p>{{ error }}</p>
            <button type="button" class="ws-btn" @click="loadProfile">重试</button>
          </div>
          <div v-else-if="profile" class="profile-grid">
            <section class="account-panel profile-main" aria-labelledby="profile-identity-heading">
              <h2 id="profile-identity-heading" class="ws-section-title profile-section-title">账号资料</h2>
              <p class="ws-help profile-lead">
                {{ isStudent ? '教务学籍信息由管理员维护，不可自行修改；昵称仅用于你的界面展示。' : '此处展示当前管理员本人的教务身份，与全平台用户管理相互独立。' }}
              </p>
              <dl class="identity-list">
                <div class="identity-row">
                  <dt>正式姓名</dt>
                  <dd>{{ profile.real_name || '—' }}</dd>
                </div>
                <div class="identity-row">
                  <dt>账号</dt>
                  <dd class="ws-mono">{{ profile.username || '—' }}</dd>
                </div>
                <div v-if="isStudent" class="identity-row">
                  <dt>学号</dt>
                  <dd class="ws-mono">{{ profile.student_no || '—' }}</dd>
                </div>
                <div class="identity-row">
                  <dt>身份</dt>
                  <dd>{{ identitySummary }}</dd>
                </div>
                <div class="identity-row">
                  <dt>院系</dt>
                  <dd>{{ profile.department || '—' }}</dd>
                </div>
                <template v-if="isStudent">
                  <div class="identity-row">
                    <dt>专业</dt>
                    <dd>{{ profile.administrative_class?.major?.name || '尚未分配' }}</dd>
                  </div>
                  <div class="identity-row">
                    <dt>入学年份</dt>
                    <dd class="ws-mono">{{ profile.administrative_class ? `${profile.administrative_class.entry_year}级` : '—' }}</dd>
                  </div>
                  <div class="identity-row">
                    <dt>行政班</dt>
                    <dd>{{ profile.administrative_class?.name || '尚未分班' }}</dd>
                  </div>
                </template>
              </dl>

              <form class="account-form profile-form" @submit.prevent="handleSaveSubmit">
                <label class="ws-field" for="profile-nickname">
                  <span>昵称</span>
                  <input
                    id="profile-nickname"
                    v-model="nickname"
                    class="ws-input"
                    type="text"
                    maxlength="80"
                    autocomplete="nickname"
                    placeholder="选填，仅用于界面称呼"
                    :disabled="busy"
                    aria-describedby="profile-nickname-help"
                  />
                </label>
                <p id="profile-nickname-help" class="ws-help">
                  {{ isStudent ? '只用于自己的界面显示，不改变正式资料、成绩单与报表中的实名。' : '只用于自己的界面显示，不改变正式资料与审计记录中的实名。' }}
                </p>
                <p v-if="error" role="alert" class="ws-alert is-danger account-error">{{ error }}</p>
                <p v-else-if="message" role="status" class="ws-help profile-saved">{{ message }}</p>
                <div class="profile-form-actions">
                  <button type="submit" class="ws-btn ws-btn-primary btn-primary" :disabled="busy">
                    {{ busy ? '正在保存…' : '保存昵称' }}
                  </button>
                </div>
              </form>
            </section>

            <aside class="profile-aside" aria-label="资料维护说明">
              <h2>资料维护</h2>
              <p v-if="isStudent">正式身份信息由教务人员维护。请先核对当前登录身份；如需更正姓名、学号或行政班，请联系教务管理员。</p>
              <template v-else>
                <p>正式身份信息由教务人员维护。请先核对当前登录身份；本页仅管理你本人的个人资料。</p>
                <p>个人身份与全局密码策略相互独立，不会影响其他账号设置。</p>
              </template>
              <div class="profile-aside-links">
                <button type="button" class="ws-link" @click="selectTab('security')">前往账号安全 →</button>
                <RouterLink v-if="canManageGlobalSecurity" to="/admin/account-security" class="ws-link">全局密码策略与审计 →</RouterLink>
              </div>
            </aside>
          </div>
        </template>

        <section v-else-if="isStudent && activeTab === 'growth'" class="profile-growth-wrap" aria-label="成长记录">
          <PracticeGrowthPanel />
        </section>

        <div v-else-if="activeTab === 'security'" class="profile-grid">
          <section class="account-panel profile-main profile-security" aria-labelledby="profile-security-heading">
            <h2 id="profile-security-heading" class="ws-section-title profile-section-title">修改密码</h2>
            <p v-if="isAdmin" class="ws-help profile-lead">
              此处仅修改你当前登录账号的个人密码，不会修改全局密码策略，也不会重置其他用户的密码。
            </p>
            <PasswordForm />
            <p class="profile-relogin-note">密码修改成功后需要重新登录，请先保存其他页面的工作。</p>
          </section>

          <aside class="profile-aside" aria-label="密码要求与范围说明">
            <h2>密码要求</h2>
            <p>请使用至少 8 个字符，最多 72 个 UTF-8 字节，不能与当前密码、共享初始密码、用户名或学号相同。具体以当前密码策略为准。</p>
            <p class="ws-help">首次登录或被强制改密时，系统会要求通过独立改密页完成后再继续使用，无法跳过。</p>
            <template v-if="canManageGlobalSecurity">
              <hr class="ws-divider profile-aside-rule" />
              <h3>管理范围区分</h3>
              <p>修改个人密码与管理全局安全策略、重置他人密码使用不同入口与接口请求。</p>
              <div class="profile-aside-links">
                <RouterLink to="/admin/account-security" class="ws-link">密码策略与审计 →</RouterLink>
                <RouterLink to="/admin/users" class="ws-link">前往用户管理重置他人密码 →</RouterLink>
                <RouterLink :to="{ path: '/admin/accounts', query: { tab: 'reset' } }" class="ws-link">批量重置账号 →</RouterLink>
              </div>
            </template>
          </aside>
        </div>
      </div>
    </div>
  </AppLayout>
</template>

<style scoped>
.profile-page {
  max-width: 1180px;
}

.profile-head {
  padding-bottom: 18px;
}

.profile-sub {
  margin-top: 8px;
  font-size: 14px;
  color: var(--ws-muted, #596862);
}

.profile-sep {
  color: #9ba5a0;
}

.profile-tabs {
  margin: 0 0 26px;
}

.profile-sections {
  min-width: 0;
}

.profile-state {
  min-height: 220px;
}

.profile-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 280px;
  gap: 44px;
  align-items: start;
}

.profile-main {
  min-width: 0;
  max-width: 690px;
}

.profile-section-title {
  margin: 0 0 16px;
  font-size: 22px;
}

.profile-lead {
  margin: 0 0 18px;
  font-size: 13px;
  line-height: 1.65;
  color: var(--ws-muted, #596862);
}

.identity-list {
  margin: 0 0 28px;
  padding: 0;
}

.identity-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 24px;
  min-height: 46px;
  padding: 8px 0;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
}

.identity-row dt {
  color: var(--ws-ink, #222a29);
  font-size: 14px;
  font-weight: 400;
  flex-shrink: 0;
}

.identity-row dd {
  margin: 0;
  color: var(--ws-muted, #596862);
  font-size: 14px;
  text-align: right;
  overflow-wrap: anywhere;
}

.profile-form {
  display: grid;
  gap: 12px;
}

.profile-form .ws-field > span {
  font-size: 14px;
  font-weight: 500;
  color: var(--ws-ink, #222a29);
}

.profile-form .ws-input {
  min-height: 42px;
}

.profile-saved {
  color: var(--ws-primary, #136548);
  font-size: 13px;
  font-weight: 500;
}

.profile-form-actions {
  margin-top: 6px;
}

.profile-security :deep(.account-form) {
  display: grid;
  gap: 16px;
  max-width: 690px;
}

.profile-security :deep(.account-form .account-muted) {
  margin: 0;
  color: var(--ws-muted, #596862);
  font-size: 13px;
  line-height: 1.6;
}

.profile-security :deep(.account-form label) {
  display: grid;
  gap: 7px;
  color: var(--ws-ink, #222a29);
  font-size: 14px;
  font-weight: 500;
}

.profile-security :deep(.account-form input) {
  width: 100%;
  min-width: 0;
  min-height: 42px;
  padding: 8px 12px;
  border: 1px solid var(--ws-border-strong, #cfd5cf);
  border-radius: var(--ws-radius, 4px);
  background: var(--ws-canvas, #ffffff);
  color: var(--ws-ink, #222a29);
  font-size: 14px;
  font-weight: 400;
  outline: none;
  transition: border-color var(--ws-duration, 150ms) ease, box-shadow var(--ws-duration, 150ms) ease;
}

.profile-security :deep(.account-form input:focus) {
  border-color: var(--ws-primary, #136548);
  box-shadow: 0 0 0 3px rgb(19 101 72 / 12%);
}

.profile-security :deep(.account-form .account-error) {
  margin: 0;
  padding: 12px 16px;
  border-left: 3px solid var(--ws-danger, #a23e33);
  border-radius: var(--ws-radius, 4px);
  background: var(--ws-danger-bg, #faeae6);
  color: #7a3028;
  font-size: 13px;
}

.profile-security :deep(.account-form .btn-primary) {
  justify-self: start;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: var(--ws-btn-h, 37px);
  padding: 0 18px;
  border: 1px solid var(--ws-primary, #136548);
  border-radius: var(--ws-radius, 4px);
  background: var(--ws-primary, #136548);
  color: #ffffff;
  font-size: 14px;
  font-weight: 500;
  cursor: pointer;
}

.profile-security :deep(.account-form .btn-primary:hover:not(:disabled)) {
  border-color: var(--ws-hover, #0e5239);
  background: var(--ws-hover, #0e5239);
}

.profile-security :deep(.account-form .btn-primary:disabled) {
  opacity: 0.48;
  cursor: not-allowed;
}

.profile-relogin-note {
  margin: 18px 0 0;
  padding: 12px 16px;
  border-left: 3px solid #87938b;
  border-radius: var(--ws-radius, 4px);
  background: #f4f5f1;
  color: #3e4a46;
  font-size: 13px;
  line-height: 1.6;
}

.profile-aside {
  min-height: 320px;
  padding-left: 28px;
  border-left: 1px solid var(--ws-border, #e1e4df);
}

.profile-aside h2 {
  margin: 0 0 14px;
  font: 600 20px/1.35 var(--ws-font-title);
  color: var(--ws-ink, #222a29);
}

.profile-aside h3 {
  margin: 0 0 10px;
  font: 600 15px/1.4 var(--ws-font-title);
  color: var(--ws-ink, #222a29);
}

.profile-aside p {
  margin: 0 0 14px;
  color: var(--ws-muted, #596862);
  font-size: 14px;
  line-height: 1.8;
}

.profile-aside-rule {
  margin: 18px 0;
}

.profile-aside-links {
  display: grid;
  justify-items: start;
  gap: 10px;
  margin-top: 8px;
  font-size: 13px;
}

.profile-growth-wrap {
  min-width: 0;
}

@media (max-width: 960px) {
  .profile-grid {
    grid-template-columns: minmax(0, 1fr);
    gap: 28px;
  }

  .profile-aside {
    min-height: 0;
    padding: 22px 0 0;
    border-left: 0;
    border-top: 1px solid var(--ws-border, #e1e4df);
  }
}

@media (max-width: 720px) {
  .profile-section-title {
    font-size: 20px;
  }

  .identity-row {
    flex-direction: column;
    align-items: flex-start;
    gap: 4px;
  }

  .identity-row dd {
    text-align: left;
  }

  .profile-form .ws-btn,
  .profile-security :deep(.account-form .btn-primary) {
    min-height: var(--ws-touch-h, 44px);
  }
}
</style>
