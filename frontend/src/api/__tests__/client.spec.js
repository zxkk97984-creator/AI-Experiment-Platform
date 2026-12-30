import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'


const state = vi.hoisted(() => {
  const auth = {
    isAuthenticated: false,
    accessToken: '',
    sessionGeneration: 0,
    setAccessToken: vi.fn(),
    setUser: vi.fn(),
    clearSession: vi.fn(),
    logout: vi.fn(),
  }
  const client = Object.assign(vi.fn(), {
    post: vi.fn(),
    get: vi.fn(),
    interceptors: {
      request: { use: vi.fn() },
      response: {
        use: vi.fn((onFulfilled, onRejected) => {
          state.responseRejected = onRejected
        }),
      },
    },
  })
  return {
    auth,
    client,
    axiosPost: vi.fn(),
    routerPush: vi.fn(),
    responseRejected: null,
  }
})

vi.mock('axios', () => ({
  default: {
    create: vi.fn(() => state.client),
    post: state.axiosPost,
  },
}))

vi.mock('../../stores/auth.js', () => ({
  useAuthStore: () => state.auth,
}))

vi.mock('../../router/index.js', () => ({
  default: { push: state.routerPush },
}))


describe('认证 401 拦截', () => {
  beforeAll(async () => {
    await import('../client.js')
  })

  beforeEach(() => {
    vi.clearAllMocks()
    state.auth.isAuthenticated = false
    state.auth.accessToken = ''
    state.auth.sessionGeneration = 0
  })

  it('未登录请求收到 401 时不调用 logout 形成递归', async () => {
    const error = {
      config: { url: '/courses' },
      response: { status: 401 },
    }

    await expect(state.responseRejected(error)).rejects.toBe(error)

    expect(state.auth.logout).not.toHaveBeenCalled()
    expect(state.routerPush).toHaveBeenCalledWith('/login')
  })

  it('显式跳过刷新流程的认证请求原样返回 401', async () => {
    const error = {
      config: { url: '/auth/logout', skipAuthRefresh: true },
      response: { status: 401 },
    }

    await expect(state.responseRejected(error)).rejects.toBe(error)

    expect(state.auth.logout).not.toHaveBeenCalled()
    expect(state.routerPush).not.toHaveBeenCalled()
  })

  it('手动退出发生在刷新期间时丢弃刷新结果并清除旋转后的 Cookie', async () => {
    let resolveRefresh
    state.auth.isAuthenticated = true
    state.axiosPost
      .mockImplementationOnce(
        () => new Promise((resolve) => {
          resolveRefresh = resolve
        }),
      )
      .mockResolvedValueOnce({})
    const error = {
      config: { url: '/courses', headers: {} },
      response: { status: 401 },
    }

    const retry = state.responseRejected(error)
    await Promise.resolve()
    state.auth.isAuthenticated = false
    state.auth.sessionGeneration += 1
    resolveRefresh({ data: { access_token: 'rotated-access-token' } })

    await expect(retry).rejects.toThrow('会话已改变')
    expect(state.auth.setAccessToken).not.toHaveBeenCalled()
    expect(state.client).not.toHaveBeenCalled()
    expect(state.axiosPost).toHaveBeenNthCalledWith(
      2,
      '/api/v1/auth/logout',
      {},
      {
        timeout: 10000,
        withCredentials: true,
        headers: { Authorization: 'Bearer rotated-access-token' },
      },
    )
  })

  it('新会话已经建立时丢弃旧刷新结果但不清除新会话 Cookie', async () => {
    let resolveRefresh
    state.auth.isAuthenticated = true
    state.axiosPost.mockImplementationOnce(
      () => new Promise((resolve) => {
        resolveRefresh = resolve
      }),
    )
    const error = {
      config: { url: '/courses', headers: {} },
      response: { status: 401 },
    }

    const retry = state.responseRejected(error)
    await Promise.resolve()
    state.auth.sessionGeneration += 1
    resolveRefresh({ data: { access_token: 'old-rotated-access-token' } })

    await expect(retry).rejects.toThrow('会话已改变')
    expect(state.auth.setAccessToken).not.toHaveBeenCalled()
    expect(state.axiosPost).toHaveBeenCalledTimes(1)
  })

  it('并发 401 只刷新一次，两个请求都使用刷新后的 token', async () => {
    let resolveRefresh
    state.auth.isAuthenticated = true
    state.axiosPost.mockImplementationOnce(
      () => new Promise((resolve) => {
        resolveRefresh = resolve
      }),
    )
    const first = {
      config: { url: '/courses', headers: {} },
      response: { status: 401 },
    }
    const second = {
      config: { url: '/exams', headers: {} },
      response: { status: 401 },
    }

    const retries = [state.responseRejected(first), state.responseRejected(second)]
    await Promise.resolve()
    resolveRefresh({ data: { access_token: 'single-flight-token' } })
    await Promise.all(retries)

    expect(state.axiosPost).toHaveBeenCalledTimes(1)
    expect(state.auth.setAccessToken).toHaveBeenCalledWith('single-flight-token')
    expect(state.client).toHaveBeenCalledTimes(2)
    for (const call of state.client.mock.calls) {
      expect(call[0].headers.Authorization).toBe('Bearer single-flight-token')
    }
  })

  it('刷新失败时只清理本地会话，不调用后端 logout 撤销其他标签页的新会话', async () => {
    state.auth.isAuthenticated = true
    state.axiosPost.mockRejectedValueOnce({ response: { status: 401 } })
    const error = {
      config: { url: '/courses', headers: {} },
      response: { status: 401 },
    }

    await expect(state.responseRejected(error)).rejects.toBe(error)

    expect(state.axiosPost).toHaveBeenCalledTimes(1)
    expect(state.auth.clearSession).toHaveBeenCalledTimes(1)
    expect(state.auth.logout).not.toHaveBeenCalled()
    expect(state.routerPush).toHaveBeenCalledWith('/login')
  })
})


describe('认证 API', () => {
  beforeAll(async () => {
    const { authAPI } = await import('../auth.js')
    state.authAPI = authAPI
  })

  beforeEach(() => {
    vi.clearAllMocks()
  })

  it.each([
    ['login', ['teacher', 'secret']],
    ['refresh', []],
  ])('%s 请求跳过通用 401 刷新拦截器', async (method, args) => {
    await state.authAPI[method](...args)

    expect(state.client.post).toHaveBeenCalledWith(
      expect.any(String),
      expect.any(Object),
      { skipAuthRefresh: true },
    )
  })

  it('访客恢复明确请求允许匿名结果，且不触发通用刷新重试', async () => {
    await state.authAPI.refresh({ allowAnonymous: true })
    expect(state.client.post).toHaveBeenCalledWith('/auth/refresh', {}, {
      skipAuthRefresh: true, params: { allow_anonymous: true },
    })
  })

  it('logout 使用调用方快照的 access token 清除服务端会话', () => {
    state.authAPI.logout('access-token')

    expect(state.client.post).toHaveBeenCalledWith(
      '/auth/logout',
      {},
      {
        skipAuthRefresh: true,
        headers: { Authorization: 'Bearer access-token' },
      },
    )
  })

  it('login 等待旧 refresh 完整收尾后才建立新会话', async () => {
    const { beginAuthRefresh } = await import('../authRefreshCoordinator.js')
    const finishRefresh = beginAuthRefresh()

    const loginRequest = state.authAPI.login('teacher', 'secret')
    await Promise.resolve()
    expect(state.client.post).not.toHaveBeenCalled()

    finishRefresh()
    await loginRequest
    expect(state.client.post).toHaveBeenCalledWith(
      '/auth/login',
      { username: 'teacher', password: 'secret' },
      { skipAuthRefresh: true },
    )
  })

  it('login 等待直接调用的 session restore refresh 返回', async () => {
    let resolveRefresh
    state.client.post
      .mockImplementationOnce(
        () => new Promise((resolve) => {
          resolveRefresh = resolve
        }),
      )
      .mockResolvedValueOnce({})

    const refreshRequest = state.authAPI.refresh()
    const loginRequest = state.authAPI.login('teacher', 'secret')
    await Promise.resolve()

    expect(state.client.post).toHaveBeenCalledTimes(1)
    resolveRefresh({ data: { access_token: 'restored-token' } })
    await refreshRequest
    await loginRequest
    expect(state.client.post).toHaveBeenNthCalledWith(
      2,
      '/auth/login',
      { username: 'teacher', password: 'secret' },
      { skipAuthRefresh: true },
    )
  })
})
