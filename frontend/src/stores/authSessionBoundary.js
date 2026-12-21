// Authentication transitions are the single source of truth for clearing
// account-scoped UI state. Context stores register here so cleanup still runs
// when their layout is unmounted (for example, after a passive 401).
const resetters = new Set()

export function registerSessionResetter(resetter) {
  if (typeof resetter !== 'function') return () => {}
  resetters.add(resetter)
  return () => resetters.delete(resetter)
}

export function resetSessionScopes(reason = 'session') {
  for (const resetter of [...resetters]) {
    try {
      resetter(reason)
    } catch {
      // One broken optional presenter must not stop the auth boundary from
      // clearing the remaining account-scoped stores.
    }
  }
}
