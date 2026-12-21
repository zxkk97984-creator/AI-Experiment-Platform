import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import axios from 'axios'

import client from '../client.js'
import { useAuthStore } from '../../stores/auth.js'

const originalAdapter = client.defaults.adapter

function authError(config) {
  return {
    config,
    isAxiosError: true,
    message: 'Request failed with status code 401',
    response: { status: 401, data: { detail: { code: 'AUTH_REQUIRED', message: '请重新登录' } }, headers: {}, config },
  }
}

describe('client session generation fence', () => {
  beforeEach(() => {
    localStorage.clear()
    sessionStorage.clear()
    setActivePinia(createPinia())
  })

  afterEach(() => {
    client.defaults.adapter = originalAdapter
    vi.restoreAllMocks()
  })

  it('does not replay an old teacher request with the next account token after 401', async () => {
    const auth = useAuthStore()
    auth.setAccessToken('token-a')
    auth.setUser({ id: 11, role: 'teacher', username: 'teacher_a' })
    const post = vi.spyOn(axios, 'post')
    const seen = []
    client.defaults.adapter = async (config) => {
      seen.push(String(config.headers?.Authorization || ''))
      auth.clearSession()
      auth.setAccessToken('token-b')
      auth.setUser({ id: 12, role: 'teacher', username: 'teacher_b' })
      throw authError(config)
    }

    await expect(client.get('/teacher/private')).rejects.toMatchObject({ response: { status: 401 } })

    expect(seen).toEqual(['Bearer token-a'])
    expect(post).not.toHaveBeenCalled()
    expect(auth.accessToken).toBe('token-b')
    expect(auth.user?.id).toBe(12)
  })

  it('keeps normal same-session refresh and retry working', async () => {
    const auth = useAuthStore()
    auth.setAccessToken('token-a')
    auth.setUser({ id: 11, role: 'teacher', username: 'teacher_a' })
    const post = vi.spyOn(axios, 'post').mockResolvedValue({
      data: { access_token: 'token-a2', user: { id: 11, role: 'teacher', username: 'teacher_a' } },
    })
    const seen = []
    client.defaults.adapter = async (config) => {
      seen.push(String(config.headers?.Authorization || ''))
      if (seen.length === 1) throw authError(config)
      return { data: { ok: true }, status: 200, statusText: 'OK', headers: {}, config }
    }

    await expect(client.get('/teacher/own')).resolves.toMatchObject({ data: { ok: true } })

    expect(seen).toEqual(['Bearer token-a', 'Bearer token-a2'])
    expect(post).toHaveBeenCalledTimes(1)
    expect(auth.accessToken).toBe('token-a2')
  })

  it('does not let an earlier 401 refresh failure clear a newly logged-in account', async () => {
    const auth = useAuthStore()
    auth.setAccessToken('token-a')
    auth.setUser({ id: 11, role: 'teacher', username: 'teacher_a' })
    let rejectRefresh
    vi.spyOn(axios, 'post').mockImplementation(() => new Promise((_, reject) => { rejectRefresh = reject }))
    client.defaults.adapter = async (config) => {
      auth.clearSession()
      auth.setAccessToken('token-b')
      auth.setUser({ id: 12, role: 'teacher', username: 'teacher_b' })
      throw authError(config)
    }

    await expect(client.get('/teacher/private')).rejects.toMatchObject({ response: { status: 401 } })
    expect(rejectRefresh).toBeUndefined()
    expect(auth.accessToken).toBe('token-b')
    expect(auth.user?.id).toBe(12)
  })
})
