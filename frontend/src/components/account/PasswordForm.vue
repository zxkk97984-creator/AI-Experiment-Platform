<script setup>
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { accountAPI, errorMessage } from '../../api/accountManagement.js'
import { useAuthStore } from '../../stores/auth.js'
import { useAppStore } from '../../stores/app.js'
const props = defineProps({
  variant: { type: String, default: 'legacy' },
})
const auth = useAuthStore()
const app = useAppStore()
const router = useRouter()
const current = ref('')
const password = ref('')
const confirmation = ref('')
const busy = ref(false)
const error = ref('')
async function submit() {
  error.value = ''
  if (!current.value) { error.value = '请输入当前密码'; return }
  if (password.value !== confirmation.value) { error.value = '两次新密码不一致'; return }
  if (password.value.length < 8 || new TextEncoder().encode(password.value).length > 72) {
    error.value = '密码至少 8 个字符，最多 72 个 UTF-8 字节'; return
  }
  busy.value = true
  try {
    await accountAPI.changePassword({ current_password: current.value, password: password.value })
    current.value = password.value = confirmation.value = ''
    await auth.logout()
    app.showToast('密码已修改，请重新登录', 'success')
    await router.replace('/login')
  } catch (e) { error.value = errorMessage(e) }
  finally { busy.value = false }
}
</script>
<template>
  <form :class="props.variant === 'teacher' ? 'teacher-password-form' : 'account-form'" @submit.prevent="submit">
    <p v-if="props.variant !== 'teacher'" class="account-muted">至少 8 个字符；不能使用当前密码、共享初始密码、用户名或学号。</p>
    <label :class="props.variant === 'teacher' ? 'ta-field' : ''"><span v-if="props.variant === 'teacher'">当前密码</span><template v-else>当前密码</template><input v-model="current" :class="{ 'ta-input': props.variant === 'teacher' }" type="password" autocomplete="current-password" :placeholder="props.variant === 'teacher' ? '请输入原密码' : undefined" required /></label>
    <label :class="props.variant === 'teacher' ? 'ta-field' : ''"><span v-if="props.variant === 'teacher'">新密码</span><template v-else>新密码</template><input v-model="password" :class="{ 'ta-input': props.variant === 'teacher' }" type="password" autocomplete="new-password" minlength="8" :placeholder="props.variant === 'teacher' ? '请输入新密码' : undefined" required /></label>
    <label :class="props.variant === 'teacher' ? 'ta-field' : ''"><span v-if="props.variant === 'teacher'">确认新密码</span><template v-else>确认新密码</template><input v-model="confirmation" :class="{ 'ta-input': props.variant === 'teacher' }" type="password" autocomplete="new-password" minlength="8" :placeholder="props.variant === 'teacher' ? '再次输入新密码' : undefined" required /></label>
    <p v-if="props.variant === 'teacher'" class="ta-alert" style="background:#f4f5f1;border-left-color:#87938b;color:#3e4a46">保存成功后需要重新登录，请先保存其他页面的工作。</p>
    <p v-if="error" role="alert" :class="props.variant === 'teacher' ? 'ta-alert is-danger' : 'account-error'">{{ error }}</p>
    <div v-if="props.variant === 'teacher'"><button type="submit" class="ta-btn ta-btn-primary" :disabled="busy">{{ busy ? '正在修改…' : '修改密码并重新登录' }}</button></div>
    <button v-else class="btn-primary" :disabled="busy">{{ busy ? '正在修改…' : '修改密码并重新登录' }}</button>
  </form>
</template>

<style scoped>
.teacher-password-form { display: grid; gap: 16px; max-width: 690px; }
.teacher-password-form .ta-field > span { font-size: 14px; font-weight: 500; }
.teacher-password-form .ta-input { min-height: 43px; background: #fff; }
.teacher-password-form .ta-alert { margin: 0; }
.teacher-password-form .ta-btn { min-width: 184px; min-height: 37px; }
</style>
