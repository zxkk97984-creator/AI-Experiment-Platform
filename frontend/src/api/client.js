import axios from 'axios'
import { useAuthStore } from '../stores/auth.js'
let routerPromise = null

async function getRouter() {
  if (!routerPromise) routerPromise = import('../router/index.js').then((m) => m.default)
  return routerPromise
}
import { beginAuthRefresh, coordinatedRefresh } from './authRefreshCoordinator.js'

const client = axios.create({
  baseURL: '/api/v1',
  headers: { 'Content-Type': 'application/json' },
  timeout: 30000,
  withCredentials: true,  // 发送 HttpOnly refresh cookie
})

// Request interceptor: attach access token from memory
client.interceptors.request.use((config) => {
  // Axios 在进入浏览器适配器前会把带默认 JSON 头的 FormData 转为 {"file":{}}。
  // 只移除该默认值，交给浏览器生成带 boundary 的 multipart 请求头。
  if (config.data instanceof FormData && config.headers.getContentType() === 'application/json') {
    config.headers.setContentType(undefined)
  }
  const auth = useAuthStore()
  if (auth.accessToken && !config.headers.Authorization) {
    config.headers.Authorization = `Bearer ${auth.accessToken}`
  }
  // Bind every request to the session that was actually active when it was
  // sent. Late 401s from an old account must never be retried with a new one.
  config._authGeneration = auth.sessionGeneration
  return config
}, undefined, { synchronous: true })

function staleRequest(config) {
  return config?._authGeneration !== undefined
    && config._authGeneration !== useAuthStore().sessionGeneration
}

// Response interceptor: handle 401 → cookie refresh → retry
client.interceptors.response.use(
  (res) => {
    // Refresh/logout manage their own late responses, including cookie cleanup.
    if (!res.config?.skipAuthRefresh && staleRequest(res.config)) {
      throw new axios.CanceledError('会话已切换')
    }
    return res
  },
  async (error) => {
    const { config, response } = error
    // Old requests must never prompt, change passwords, log out or retry as a new user.
    if (staleRequest(config)) return Promise.reject(error)
    const code = response?.data?.detail?.code
    if (code === 'GRADEBOOK_BINDING_CONFIRM' && !config.bindingConfirmed) {
      const detail = response.data.detail
      if (!window.confirm(detail.message)) {
        detail.message = '已取消修改，原分类和成绩保持不变'
        return Promise.reject(error)
      }
      const data = typeof config.data === 'string' ? JSON.parse(config.data) : config.data
      const binding = data.gradebook_binding || data
      binding.confirmation = detail.fields.confirmation[0]
      return client.request({ ...config, bindingConfirmed: true, data })
    }
    if (code === 'PASSWORD_CHANGE_REQUIRED') {
      const auth = useAuthStore()
      auth.setUser({ ...auth.user, must_change_password: true })
      const router = await getRouter()
      if (!staleRequest(config)) router.replace('/account/password')
      return Promise.reject(error)
    }
    if (code === 'TEMPORARY_PASSWORD_EXPIRED') {
      const auth = useAuthStore()
      await auth.logout()
      const router = await getRouter()
      if (!auth.isAuthenticated) router.replace('/login')
      return Promise.reject(error)
    }
    if (
      !response ||
      response.status !== 401 ||
      config?._retry ||
      config?.skipAuthRefresh
    ) {
      return Promise.reject(error)
    }

    const auth = useAuthStore()
    if (!auth.isAuthenticated) {
      const router = await getRouter()
      if (!auth.isAuthenticated && !staleRequest(config)) router.push('/login')
      return Promise.reject(error)
    }

    // 另一个标签页可能已经完成刷新并广播了新 token：当前内存 token 与
    // 失败请求携带的 token 不同时直接重试，避免重复消费一次性 refresh cookie。
    const usedToken = String(config?.headers?.Authorization || '').replace(/^Bearer\s+/i, '')
    if (auth.accessToken && usedToken && auth.accessToken !== usedToken) {
      config._retry = true
      config.headers = { ...(config.headers || {}), Authorization: `Bearer ${auth.accessToken}` }
      return client(config)
    }

    config._retry = true
    const refreshGeneration = auth.sessionGeneration
    const finishAuthRefresh = beginAuthRefresh()

    try {
      const data = await coordinatedRefresh({
        refresh: () => axios.post('/api/v1/auth/refresh', {},
          { timeout: 10000, withCredentials: true },
        ).then((res) => res.data),
        apply: (payload) => {
          // Another tab may have replaced the shared refresh cookie.
          if (auth.user && payload.user && (
            auth.user.id !== payload.user.id || auth.user.role !== payload.user.role
          )) {
            throw Object.assign(new Error('登录账号已变更'), { accountChanged: true })
          }
          const token = payload.access_token || payload.accessToken
          if (token) auth.setAccessToken(token)
          if (payload.user) auth.setUser(payload.user)
        },
        isCurrent: () => (
          auth.sessionGeneration === refreshGeneration && auth.isAuthenticated
        ),
      })

      if (data === null) return Promise.reject(error)
      const newToken = data.access_token || data.accessToken
      if (auth.sessionGeneration !== refreshGeneration || !auth.isAuthenticated) {
        return Promise.reject(error)
      }
      config.headers = { ...(config.headers || {}), Authorization: `Bearer ${newToken}` }
      return client(config)
    } catch (refreshError) {
      if (refreshError.sessionChanged) {
        const newToken = refreshError.data?.access_token
        const newSessionIsActive = (
          auth.isAuthenticated && auth.sessionGeneration !== refreshGeneration
        )
        if (!newSessionIsActive && newToken) {
          // 手动退出与 refresh 并发时，响应 Cookie 可能已被轮换。
          // 没有新会话时，用迟到 token 幂等清理旋转后的旧 Cookie。
          await axios.post('/api/v1/auth/logout', {}, {
            timeout: 10000,
            withCredentials: true,
            headers: { Authorization: `Bearer ${newToken}` },
          }).catch(() => {})
        }
        return Promise.reject(refreshError)
      }
      if (refreshError.accountChanged || refreshError.response?.status === 401 || refreshError.response?.data?.detail?.code === 'TEMPORARY_PASSWORD_EXPIRED') {
        if (auth.sessionGeneration !== refreshGeneration) return Promise.reject(error)
        if (auth.isAuthenticated) {
          // 只清本标签页，绝不能调用后端 logout：轮换后的 Cookie 可能
          // 属于另一个标签页刚建立的会话。
          auth.clearSession()
        }
        const clearedGeneration = auth.sessionGeneration
        const router = await getRouter()
        if (auth.sessionGeneration === clearedGeneration) router.push('/login')
      }
      return Promise.reject(error)
    } finally {
      finishAuthRefresh()
    }
  }
)

export default client
