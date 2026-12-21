// Keep list state portable across reload, browser history and problem navigation.
export function practiceCatalogQuery(raw = {}) {
  const query = {}
  if (typeof raw.search === 'string' && raw.search.trim()) query.search = raw.search.trim().slice(0, 100)
  if (typeof raw.tag === 'string' && raw.tag.trim()) query.tag = raw.tag.trim()
  if (['easy', 'medium', 'hard'].includes(raw.difficulty)) query.difficulty = raw.difficulty
  if (['unsolved', 'attempted', 'solved'].includes(raw.completion)) query.completion = raw.completion
  const page = Number(raw.page)
  if (Number.isSafeInteger(page) && page > 1) query.page = String(page)
  return query
}

export function practiceReturnLocation(query = {}, fallback = 'catalog') {
  if (query.from === 'records' || (!query.from && fallback === 'records')) {
    const page = practiceCatalogQuery({ page: query.page }).page
    return { path: '/student/practice/mine', query: page ? { page } : {} }
  }
  return { path: '/student/practice', query: practiceCatalogQuery(query) }
}

/**
 * Extract an explicit quota reset timestamp strictly from an API payload.
 * Never fabricates a reset time from the browser clock when the API omits one.
 */
export function extractApiQuotaResetAt(...sources) {
  for (const src of sources) {
    if (!src || typeof src !== 'object') continue
    const candidates = [
      src.next_reset_at,
      src.quota_reset_at,
      src.reset_at,
      src.quota?.next_reset_at,
      src.quota?.reset_at,
      src.fields?.next_reset_at,
      src.fields?.reset_at,
      src.detail?.next_reset_at,
      src.detail?.quota_reset_at,
      src.detail?.reset_at,
      src.detail?.fields?.next_reset_at,
      src.detail?.fields?.reset_at,
    ]
    for (const value of candidates) {
      if (typeof value === 'string' && value.trim()) {
        const parsed = Date.parse(value)
        if (Number.isFinite(parsed)) return value.trim()
      } else if (typeof value === 'number' && Number.isFinite(value) && value > 0) {
        return new Date(value).toISOString()
      }
    }
  }
  return null
}

/** Allow only safe in-app student/account relative paths returned by the backend. */
export function isSafeStudentRoute(target) {
  if (typeof target !== 'string') return false
  const trimmed = target.trim()
  if (!trimmed.startsWith('/') || trimmed.startsWith('//')) return false
  return trimmed === '/student'
    || trimmed.startsWith('/student/')
    || trimmed.startsWith('/student?')
    || trimmed.startsWith('/account/')
}
