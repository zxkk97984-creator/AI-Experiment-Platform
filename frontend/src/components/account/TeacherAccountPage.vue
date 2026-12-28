<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'
import { accountAPI, errorMessage } from '../../api/accountManagement.js'
import { useAuthStore } from '../../stores/auth.js'
import { isNavigationApproved, registerDraftSource, requestTeacherNavigation } from '../../composables/useTeacherLeaveGuard.js'
import { useProfileSave } from '../../composables/useProfileSave.js'
import PasswordForm from './PasswordForm.vue'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const profile = ref(null)
const nickname = ref('')
const loading = ref(true)
const failed = ref(false)
const error = ref('')
const saved = ref(false)
const activeTab = computed(() => route.query.tab === 'security' ? 'security' : 'profile')
// On narrow screens the security link sits below the fold. Only reset the
// scroll position after navigation succeeds, so a failed save keeps its context.
watch(activeTab, () => {
  if (window.scrollY > 0) window.scrollTo({ top: 0, behavior: 'instant' })
}, { flush: 'post' })
const originalNickname = ref('')
const dirty = computed(() => Boolean(profile.value) && nickname.value !== originalNickname.value)
const displayRole = computed(() => auth.role === 'teacher' ? '教师' : auth.role === 'admin' ? '管理员' : '学生')

async function load() {
  loading.value = true
  failed.value = false
  error.value = ''
  try {
    const { data } = await accountAPI.profile()
    profile.value = data
    nickname.value = data.nickname || ''
    originalNickname.value = nickname.value
  } catch (e) {
    failed.value = true
    error.value = errorMessage(e)
  } finally {
    loading.value = false
  }
}
const { saving, save: saveProfile } = useProfileSave(async () => {
  error.value = ''
  saved.value = false
  try {
    const { data } = await accountAPI.updateProfile({ nickname: nickname.value })
    const merged = { ...profile.value, ...data }
    profile.value = merged
    auth.setUser(merged)
    nickname.value = merged.nickname || ''
    originalNickname.value = nickname.value
    saved.value = true
    return true
  } catch (e) {
    error.value = errorMessage(e)
    throw e
  }
})
async function handleSaveSubmit() {
  try {
    await saveProfile()
  } catch {
    // The form displays the inline error; the leave guard observes the rejection separately.
  }
}
function goSecurity() {
  requestTeacherNavigation(
    () => router.push({ path: '/account/profile', query: { tab: 'security' } }),
    { actionLabel: '切换到账号安全' },
  )
}
function guardProfileNavigation(to) {
  if (isNavigationApproved()) return true
  if (!dirty.value || activeTab.value !== 'profile') return true
  requestTeacherNavigation(() => router.push(to.fullPath), { actionLabel: '离开个人资料' })
  return false
}
onBeforeRouteLeave(guardProfileNavigation)
onBeforeRouteUpdate(guardProfileNavigation)
const unregister = registerDraftSource('teacher-account-profile', {
  label: '个人资料中的界面昵称',
  isDirty: () => dirty.value && activeTab.value === 'profile',
  save: saveProfile,
})
onMounted(load)
onBeforeUnmount(unregister)
</script>

<template>
  <section class="ta-page account-settings">
    <header class="account-settings-head">
      <h1 class="ta-page-title">{{ activeTab === 'security' ? '账号安全' : '个人资料' }}</h1>
      <p class="ta-page-sub">
        <template v-if="activeTab === 'security'">修改当前教师的登录密码</template>
        <template v-else>{{ profile?.department || '未填写所属院系' }} <span class="ta-sep">/</span> {{ displayRole }}</template>
      </p>
    </header>

    <div v-if="loading" class="ta-empty" role="status"><strong>正在加载账号资料…</strong></div>
    <div v-else-if="failed" class="ta-empty" role="alert"><strong>账号资料加载失败</strong><p>{{ error }}</p><button type="button" class="ta-btn" @click="load">重试</button></div>
    <div v-else class="account-settings-grid">
      <main class="account-settings-main">
        <template v-if="activeTab === 'profile'">
          <h2 class="account-section-title">教务身份</h2>
          <dl class="identity-list">
            <div><dt>姓名</dt><dd>{{ profile?.real_name || '—' }}</dd></div>
            <div><dt>登录名</dt><dd>{{ profile?.username || '—' }}</dd></div>
            <div><dt>所属院系</dt><dd>{{ profile?.department || '—' }}</dd></div>
          </dl>
          <form class="teacher-profile-form" @submit.prevent="handleSaveSubmit">
            <label class="ta-field">
              <span>界面昵称</span>
              <input id="teacher-nickname" v-model="nickname" class="ta-input" type="text" maxlength="80" autocomplete="nickname" :readonly="saving" aria-describedby="nickname-help" />
            </label>
            <p id="nickname-help" class="ta-help">用于工作台和个人菜单。报表、名单和评分记录仍使用正式姓名。</p>
            <p v-if="error" class="ta-alert is-danger" role="alert">{{ error }}</p>
            <p v-else-if="saved" class="ta-help" role="status" style="color:var(--ta-green)">个人资料已保存。</p>
            <div><button type="submit" class="ta-btn ta-btn-primary" :disabled="saving">{{ saving ? '正在保存…' : '保存资料' }}</button></div>
          </form>
        </template>
        <template v-else>
          <h2 class="account-section-title">修改密码</h2>
          <PasswordForm variant="teacher" />
        </template>
      </main>
      <aside class="account-settings-aside">
        <template v-if="activeTab === 'profile'">
          <h2>身份信息维护</h2>
          <p>如果正式资料有误，请联系管理员核对。昵称只改变界面称呼，不改变教务身份。</p>
          <button type="button" class="ta-link" @click="goSecurity">账号安全 →</button>
        </template>
        <template v-else>
          <h2>密码要求</h2>
          <p>至少 8 个字符，最多 72 个 UTF-8 字节。不可使用当前密码、共享初始密码、用户名或学号。以服务器当前策略为准。</p>
          <p class="ta-help">保存成功后需要重新登录，请先保存其他页面的工作。</p>
        </template>
      </aside>
    </div>
  </section>
</template>

<style scoped>
.account-settings { max-width: 1180px; }
.account-settings-head { padding-bottom: 25px; border-bottom: 1px solid var(--ta-line-strong); }
.account-settings-head .ta-page-sub { margin-top: 9px; font-size: 14px; color: #5d6965; }
.account-settings-grid { display: grid; grid-template-columns: minmax(0, 1fr) 270px; gap: 42px; padding-top: 26px; align-items: start; }
.account-settings-main { min-width: 0; max-width: 690px; }
.account-section-title { margin: 0 0 22px; font: 600 24px/1.35 var(--ta-title-font); letter-spacing: -.005em; }
.identity-list { margin: 0 0 32px; padding: 0; }
.identity-list > div { display: flex; justify-content: space-between; gap: 24px; min-height: 46px; align-items: center; padding: 8px 0; border-bottom: 1px solid var(--ta-line); }
.identity-list dt { color: var(--ta-ink); font-size: 14px; }
.identity-list dd { margin: 0; color: #5c6763; font-size: 14px; text-align: right; overflow-wrap: anywhere; }
.teacher-profile-form { display: grid; gap: 13px; }
.teacher-profile-form .ta-alert { margin: 0; }
.account-settings-aside { padding-left: 28px; border-left: 1px solid var(--ta-line); min-height: 345px; }
.account-settings-aside h2 { margin: 0 0 16px; font: 600 23px/1.35 var(--ta-title-font); }
.account-settings-aside p { margin: 0 0 16px; color: #56615d; font-size: 14px; line-height: 1.85; }
.account-settings-aside .ta-help { font-size: 13px; line-height: 1.8; }
@media (max-width: 960px) {
  .account-settings-grid { grid-template-columns: minmax(0, 1fr); gap: 28px; }
  .account-settings-aside { padding-left: 0; padding-top: 22px; border-left: 0; border-top: 1px solid var(--ta-line); min-height: 0; }
}
@media (max-width: 720px) {
  .account-settings-head { padding-bottom: 18px; }
  .account-section-title { font-size: 22px; margin-bottom: 16px; }
  .identity-list > div { align-items: flex-start; flex-direction: column; gap: 4px; }
  .identity-list dd { text-align: left; }
  .account-settings-main { width: 100%; }
}
</style>
