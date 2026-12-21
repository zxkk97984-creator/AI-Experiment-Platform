import { afterEach, expect, it, vi } from 'vitest'
import { coordinatedRefresh } from '../authRefreshCoordinator.js'

afterEach(() => vi.unstubAllGlobals())

it('only synchronizes peer refreshes for the same live account', async () => {
  let channel
  vi.stubGlobal('BroadcastChannel', class {
    constructor() { channel = this }
    postMessage() {}
  })
  const apply = vi.fn()
  let active = true
  const user = { id: 1, role: 'teacher' }
  await coordinatedRefresh({
    refresh: async () => ({ access_token: 'first', user }),
    apply,
    isCurrent: () => active,
  })
  const peer = user => channel.onmessage({ data: { type: 'refreshed', accessToken: 'next', user } })
  peer(user)
  expect(apply).toHaveBeenCalledTimes(2)
  peer({ ...user, id: 2 })
  peer({ ...user, role: 'admin' })
  active = false
  peer(user)
  expect(apply).toHaveBeenCalledTimes(2)
})
