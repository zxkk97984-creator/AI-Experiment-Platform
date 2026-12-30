import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import { authAPI } from '../api/auth.js'
import {
  beginAuthRefresh,
  coordinatedRefresh,
  waitForPeerToken,
} from '../api/authRefreshCoordinator.js'
import { resetSessionScopes } from './authSessionBoundary.js'

function safeGetJSON(key, fallback = null) {
  try {
    const raw = localStorage.getItem(key)
    return raw ? JSON.parse(raw) : fallback
  } catch { return fallback }
}

function safeSetItem(key, value) {
  try { localStorage.setItem(key, value) } catch { /* quota exceeded */ }
}

export const useAuthStore = defineStore('auth', () => {
  // 启动时清除旧 localStorage 中可能存在的 token（迁移到 HttpOnly Cookie）
  ;(function _clearLegacyTokens() {
    try {
      if (localStorage.getItem('access_token')) localStorage.removeItem('access_token')
      if (localStorage.getItem('refresh_token')) localStorage.removeItem('refresh_token')
    } catch { /* private browsing */ }
  })()

  // Access token 仅存 Pinia 内存（安全：浏览器关闭即清除）
  const accessToken = ref('')
  // User 信息可存 localStorage 用于 UI 显示（不含敏感 token）
  const user = ref(safeGetJSON('user'))
  const isRefreshing = ref(false)
  // 每次登录/退出都会推进代际，用于丢弃旧会话中迟到的刷新响应。
  const sessionGeneration = ref(0)
  let restorePromise = null

  const isAuthenticated = computed(() => !!accessToken.value)
  const role = computed(() => user.value?.role || '')
  const isAdmin = computed(() => role.value === 'admin')
  const isTeacher = computed(() => role.value === 'teacher')
  const isStudent = computed(() => role.value === 'student')

  function setAccessToken(token) {
    accessToken.value = token
  }

  function identityKey(value) {
    if (value?.id == null || !value?.role) return null
    return `${value.id}:${value.role}`
  }

  function setUser(u, { resetBoundary = true } = {}) {
    const previousIdentity = identityKey(user.value)
    const nextIdentity = identityKey(u)
    if (resetBoundary && previousIdentity !== nextIdentity && previousIdentity !== null) {
      sessionGeneration.value += 1
      resetSessionScopes('identity')
    }
    user.value = u
    if (u) safeSetItem('user', JSON.stringify(u))
    else {
      try { localStorage.removeItem('user') } catch { /* storage may be unavailable */ }
    }
  }

  async function login(username, password) {
    const res = await authAPI.login(username, password)
    const data = res.data
    if (!data.access_token) {
      throw new Error('登录响应缺少 access_token')
    }
    sessionGeneration.value += 1
    resetSessionScopes('login')
    // Access token 仅存内存，refresh token 已在 HttpOnly Cookie
    setAccessToken(data.access_token)
    setUser(data.user || null, { resetBoundary: false })
    return data.user
  }

  /** 页面刷新时通过 cookie 恢复登录 */
  async function tryRestoreSession({ allowAnonymous = false } = {}) {
    if (accessToken.value) return true  // 已有有效 token
    if (restorePromise) return restorePromise

    isRefreshing.value = true
    const restoreGeneration = sessionGeneration.value
    let appliedGeneration = restoreGeneration
    const finishSessionRestore = beginAuthRefresh()
    const applySession = (data) => {
      const token = data?.access_token || data?.accessToken
      if (token) setAccessToken(token)
      if (data?.user) setUser(data.user)
    }
    let pending
    pending = (async () => {
      try {
        const data = await coordinatedRefresh({
          refresh: () => authAPI.refresh({ allowAnonymous }).then(res => res.status === 204 ? null : res.data),
          apply: (payload) => {
            applySession(payload)
            appliedGeneration = sessionGeneration.value
          },
          isCurrent: () => sessionGeneration.value === restoreGeneration,
          isPeerCurrent: () => sessionGeneration.value === appliedGeneration && isAuthenticated.value,
        })
        if (data === null) {
          if (user.value) clearSession()
          return false
        }
        if (data.user) setUser(data.user)
        else await fetchMe()
        return !!accessToken.value
      } catch (error) {
        if (error.sessionChanged) {
          // 退出期间服务端可能刚轮换 Cookie；使用迟到响应中的 token 再清理一次。
          if (error.data?.access_token) {
            await authAPI.logout(error.data.access_token).catch(() => {})
          }
          return false
        }
        // 另一个标签页可能刚好完成刷新；短暂等待广播，避免重复消费一次性
        // refresh cookie 后被判定为未登录。
        const peer = await waitForPeerToken()
        if (peer && sessionGeneration.value === restoreGeneration) {
          applySession(peer)
          if (!peer.user) await fetchMe()
          return !!accessToken.value
        }
        // Cookie 中没有有效 refresh token
        return false
      } finally {
        if (restorePromise === pending) {
          restorePromise = null
          isRefreshing.value = false
        }
        finishSessionRestore()
      }
    })()
    restorePromise = pending
    return pending
  }

  async function fetchMe() {
    const startedGeneration = sessionGeneration.value
    try {
      const res = await authAPI.me()
      if (sessionGeneration.value !== startedGeneration) return null
      setUser(res.data)
      return res.data
    } catch (e) {
      if (e.response?.status === 401 && sessionGeneration.value === startedGeneration) {
        void logout()
      }
      return null
    }
  }

  /** 只清本地会话，不调用后端 logout（避免撤销其他标签页刚轮换的会话）。 */
  function clearSession() {
    sessionGeneration.value += 1
    resetSessionScopes('clearSession')
    accessToken.value = ''
    user.value = null
    try {
      localStorage.removeItem('user')
      // 答案队列、代码运行记录和标签页锁属于刚退出的会话。
      for (let index = localStorage.length - 1; index >= 0; index -= 1) {
        const key = localStorage.key(index)
        if (
          key?.startsWith('exam-answer-queue:') ||
          key?.startsWith('exam-code-runs:') ||
          key?.startsWith('exam-tab-lock:')
        ) {
          localStorage.removeItem(key)
        }
      }
    } catch { /* in-memory session is already cleared */ }
  }

  function logout() {
    const token = accessToken.value
    const request = authAPI.logout(token).catch(() => {})
    clearSession()
    return request
  }

  return {
    accessToken, user, isRefreshing, sessionGeneration,
    isAuthenticated, role, isAdmin, isTeacher, isStudent,
    setAccessToken, setUser, login, tryRestoreSession, fetchMe, logout, clearSession,
  }
})
