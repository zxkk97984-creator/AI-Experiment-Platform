<script setup>
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useAuthStore } from '../stores/auth.js'
import PasswordForm from '../components/account/PasswordForm.vue'

const auth = useAuthStore()
const router = useRouter()
const loggingOut = ref(false)

const isAdmin = computed(() => auth.role === 'admin' || auth.isAdmin === true || auth.user?.role === 'admin')
const displayName = computed(() => auth.user?.real_name || (isAdmin.value ? '管理员' : '同学'))
const promptCopy = computed(() => (
  isAdmin.value
    ? `${displayName.value}，你的账号正在使用临时密码。请设置个人密码后再继续。此页面仅用于修改当前账号的个人密码。`
    : `${displayName.value}，你的账号正在使用临时密码。请设置个人密码后再继续。`
))

async function logout() {
  if (loggingOut.value) return
  loggingOut.value = true
  try {
    await auth.logout()
    await router.replace('/login')
  } finally {
    loggingOut.value = false
  }
}
</script>

<template>
  <div class="password-gate-shell">
    <main class="password-gate account-page">
      <section class="account-panel gate-panel" aria-labelledby="password-gate-title">
        <div class="gate-brand" aria-label="人工智能基础实验平台">
          <span class="gate-brand-mark" aria-hidden="true">D</span>
          <span class="gate-brand-name">人工智能基础实验平台</span>
        </div>

        <header class="gate-head">
          <p class="gate-eyebrow account-muted">
            <span>账号安全</span>
            <span aria-hidden="true">/</span>
            <span>首次登录</span>
          </p>
          <h1 id="password-gate-title" class="gate-title">设置个人密码</h1>
          <p class="gate-copy">{{ promptCopy }}</p>
        </header>

        <div class="gate-form-wrap">
          <PasswordForm />
          <div class="gate-logout-wrap">
            <button type="button" class="btn-ghost gate-logout" :disabled="loggingOut" @click="logout">
              {{ loggingOut ? '正在退出…' : '退出登录' }}
            </button>
          </div>
        </div>
      </section>
    </main>
  </div>
</template>

<style scoped>
.password-gate-shell {
  --gate-canvas: #ffffff;
  --gate-ink: #222a29;
  --gate-muted: #596862;
  --gate-primary: #136548;
  --gate-hover: #0e5239;
  --gate-border: #e1e4df;
  --gate-border-strong: #cfd5cf;
  --gate-danger: #a23e33;
  --gate-danger-bg: #faeae6;
  --gate-radius: 4px;
  --gate-font-title: Georgia, "Noto Serif SC", "Source Han Serif SC", "Songti SC", SimSun, serif;
  --gate-font-body: "Noto Sans SC", "Microsoft YaHei", "PingFang SC", system-ui, sans-serif;

  min-height: 100vh;
  background: var(--gate-canvas);
  color: var(--gate-ink);
  font-family: var(--gate-font-body);
  font-size: 14px;
  line-height: 1.55;
  -webkit-font-smoothing: antialiased;
}

.password-gate {
  width: 100%;
  max-width: 592px;
  margin: 0 auto;
  padding: clamp(40px, 8vh, 84px) 20px 64px;
}

.gate-panel {
  background: var(--gate-canvas);
}

.gate-brand {
  display: inline-flex;
  align-items: center;
  gap: 14px;
  width: 100%;
  padding-bottom: 24px;
  border-bottom: 1px solid #44504c;
}

.gate-brand-mark {
  position: relative;
  display: grid;
  place-items: center;
  width: 36px;
  height: 36px;
  border-radius: 7px;
  background: #101b1a;
  color: #f4f3ee;
  font: 700 24px/1 Georgia, "Times New Roman", serif;
  flex-shrink: 0;
}

.gate-brand-mark::after {
  content: "";
  position: absolute;
  right: 6px;
  top: 6px;
  width: 3px;
  height: 9px;
  border-radius: 1px;
  background: #d75d47;
}

.gate-brand-name {
  font: 500 19px/1.2 var(--gate-font-title);
  color: var(--gate-ink);
  letter-spacing: 0.01em;
}

.gate-head {
  padding: 36px 0 26px;
}

.gate-eyebrow {
  display: flex;
  align-items: center;
  gap: 10px;
  margin: 0 0 18px;
  color: var(--gate-muted);
  font-size: 13px;
}

.gate-title {
  margin: 0 0 20px;
  font: 600 32px/1.22 var(--gate-font-title);
  letter-spacing: -0.015em;
  color: var(--gate-ink);
}

.gate-copy {
  margin: 0;
  color: var(--gate-muted);
  font-size: 14px;
  line-height: 1.75;
}

.gate-form-wrap {
  position: relative;
}

.gate-form-wrap :deep(.account-form) {
  display: grid;
  gap: 18px;
}

.gate-form-wrap :deep(.account-form .account-muted) {
  margin: -6px 0 0;
  color: var(--gate-muted);
  font-size: 12.5px;
  line-height: 1.6;
}

.gate-form-wrap :deep(.account-form label) {
  display: grid;
  gap: 7px;
  color: var(--gate-ink);
  font-size: 13.5px;
  font-weight: 500;
}

.gate-form-wrap :deep(.account-form input) {
  width: 100%;
  min-width: 0;
  min-height: 42px;
  padding: 8px 12px;
  border: 1px solid var(--gate-border-strong);
  border-radius: var(--gate-radius);
  background: var(--gate-canvas);
  color: var(--gate-ink);
  font: inherit;
  font-size: 14px;
  font-weight: 400;
  outline: none;
  transition: border-color 150ms ease, box-shadow 150ms ease;
}

.gate-form-wrap :deep(.account-form input:focus) {
  border-color: var(--gate-primary);
  box-shadow: 0 0 0 3px rgb(19 101 72 / 12%);
}

.gate-form-wrap :deep(.account-form .account-error) {
  margin: 0;
  padding: 12px 16px;
  border-left: 3px solid var(--gate-danger);
  border-radius: var(--gate-radius);
  background: var(--gate-danger-bg);
  color: #7a3028;
  font-size: 13px;
}

.gate-form-wrap :deep(.account-form .btn-primary) {
  justify-self: end;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 38px;
  min-width: 158px;
  margin-top: 18px;
  padding: 0 18px;
  border: 1px solid var(--gate-primary);
  border-radius: var(--gate-radius);
  background: var(--gate-primary);
  color: #ffffff;
  font: inherit;
  font-size: 14px;
  font-weight: 500;
  cursor: pointer;
}

.gate-form-wrap :deep(.account-form .btn-primary:hover:not(:disabled)) {
  border-color: var(--gate-hover);
  background: var(--gate-hover);
}

.gate-form-wrap :deep(.account-form .btn-primary:disabled) {
  opacity: 0.48;
  cursor: not-allowed;
}

.gate-logout-wrap {
  position: relative;
  margin-top: -58px;
  padding-top: 20px;
  border-top: 1px solid var(--gate-border);
  pointer-events: none;
}

.gate-logout {
  pointer-events: auto;
  display: inline-flex;
  align-items: center;
  min-height: 38px;
  padding: 0 4px;
  border: 0;
  border-radius: var(--gate-radius);
  background: transparent;
  color: var(--gate-primary);
  font: inherit;
  font-size: 14px;
  font-weight: 500;
  cursor: pointer;
}

.gate-logout:hover:not(:disabled) {
  color: var(--gate-hover);
  text-decoration: underline;
}

.gate-logout:disabled {
  opacity: 0.48;
  cursor: not-allowed;
}

@media (max-width: 480px) {
  .password-gate {
    padding: 28px 16px 48px;
  }

  .gate-title {
    font-size: 27px;
  }

  .gate-form-wrap :deep(.account-form .btn-primary) {
    width: 100%;
    min-height: 44px;
    margin-top: 10px;
  }

  .gate-logout-wrap {
    margin-top: 18px;
    padding-top: 14px;
    pointer-events: auto;
  }

  .gate-logout {
    width: 100%;
    justify-content: center;
    min-height: 44px;
    border: 1px solid var(--gate-border-strong);
    color: var(--gate-ink);
  }
}
</style>
