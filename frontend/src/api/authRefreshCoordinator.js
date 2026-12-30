const activeAuthTransitions = new Set()
const LOCK_NAME = 'dai-auth-refresh'
const CHANNEL_NAME = 'dai-auth'

let channel = null
let peerApply = null
let lastBroadcast = null
let broadcastVersion = 0
let localRefresh = null
const peerWaiters = new Set()

function registerTransition(promise) {
  let tracked
  tracked = Promise.resolve(promise)
    .catch(() => undefined)
    .finally(() => activeAuthTransitions.delete(tracked))
  activeAuthTransitions.add(tracked)
}

export function beginAuthRefresh() {
  let finish
  let finished = false
  const pending = new Promise((resolve) => {
    finish = resolve
  })
  registerTransition(pending)

  return () => {
    if (finished) return
    finished = true
    finish()
  }
}

export function trackAuthLogout(request) {
  const promise = Promise.resolve(request)
  registerTransition(promise)
  return promise
}

export function trackAuthRefresh(request) {
  const promise = Promise.resolve(request)
  registerTransition(promise)
  return promise
}

export async function waitForAuthTransitions() {
  while (activeAuthTransitions.size > 0) {
    await Promise.all([...activeAuthTransitions])
  }
}

function ensureChannel() {
  if (!channel && typeof BroadcastChannel !== 'undefined') {
    channel = new BroadcastChannel(CHANNEL_NAME)
    channel.onmessage = (event) => {
      const data = event.data
      if (!data || data.type !== 'refreshed' || !data.accessToken) return
      lastBroadcast = data
      broadcastVersion += 1
      try {
        peerApply?.(data)
      } catch {
        // 对端会话可能已退出；广播只做尽力同步
      }
      for (const waiter of [...peerWaiters]) waiter(data)
      peerWaiters.clear()
    }
  }
}

function publish(data) {
  lastBroadcast = data
  broadcastVersion += 1
  if (channel) channel.postMessage(data)
}

function sessionChangedError() {
  const error = new Error('会话已改变，已丢弃迟到的刷新结果')
  error.sessionChanged = true
  return error
}

/**
 * 跨标签页单飞刷新：优先用 Web Locks 串行化，拿锁后发现对端已经刷新过
 * 就直接复用广播里的 token；没有 Web Locks 时退化为单标签内的并发去重。
 */
export function coordinatedRefresh({ refresh, apply, isCurrent, isPeerCurrent }) {
  ensureChannel()
  const startVersion = broadcastVersion
  if (localRefresh) return localRefresh

  const accept = (data) => {
    apply(data)
    // Only an established session can accept subsequent unsolicited refreshes.
    // Never resurrect a logged-out tab or switch accounts via a broadcast.
    const { id, role } = data.user || {}
    const checkPeerCurrent = typeof isPeerCurrent === 'function' ? isPeerCurrent : isCurrent
    peerApply = (peer) => {
      if (id != null && peer.user?.id === id && peer.user.role === role && checkPeerCurrent()) {
        apply(peer)
      }
    }
  }
  const run = async () => {
    if (broadcastVersion > startVersion && lastBroadcast) {
      if (!isCurrent()) throw sessionChangedError()
      accept(lastBroadcast)
      return lastBroadcast
    }
    if (!isCurrent()) throw sessionChangedError()
    const data = await refresh()
    if (!isCurrent()) {
      const error = sessionChangedError()
      error.data = data
      throw error
    }
    // A guest-page probe without a cookie has no session to apply or broadcast.
    if (data === null) return null
    accept(data)
    publish({
      type: 'refreshed',
      accessToken: data.access_token || data.accessToken,
      user: data.user || null,
    })
    return data
  }

  localRefresh = (
    typeof navigator !== 'undefined' && navigator.locks?.request
      ? navigator.locks.request(LOCK_NAME, run)
      : run()
  ).finally(() => {
    localRefresh = null
  })
  return localRefresh
}

/** 会话恢复失败时短暂等待其他标签页的刷新广播，避免重复消费 refresh cookie。 */
export function waitForPeerToken(timeout = 400) {
  ensureChannel()
  return new Promise((resolve) => {
    let timer
    const waiter = (data) => {
      clearTimeout(timer)
      peerWaiters.delete(waiter)
      resolve(data)
    }
    peerWaiters.add(waiter)
    timer = setTimeout(() => {
      peerWaiters.delete(waiter)
      resolve(null)
    }, timeout)
  })
}
