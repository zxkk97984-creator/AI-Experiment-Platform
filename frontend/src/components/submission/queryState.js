// URL/返回来源 helpers shared by the teacher submission & grading views.
// Only same-role, known list routes are accepted as a return target; arbitrary
// internal paths or external URLs are dropped.

const ROLE_PREFIX = { teacher: '/teacher', admin: '/admin' }

const ALLOWED_RETURN_PATHS = {
  teacher: [/^\/teacher$/, /^\/teacher\/submissions$/, /^\/teacher\/submissions\/unified$/, /^\/teacher\/ai-grading$/],
  admin: [/^\/admin$/, /^\/admin\/submissions$/, /^\/admin\/submissions\/unified$/, /^\/admin\/ai-grading$/],
}

export function roleArea(role) {
  return role === 'admin' ? 'admin' : 'teacher'
}

export function rolePrefix(role) {
  return ROLE_PREFIX[roleArea(role)]
}

export function safeReturnTo(value) {
  if (typeof value !== 'string' || !value.trim()) return ''
  const raw = value.trim()
  if (raw.includes('\\') || raw.split('').some((ch) => ch.charCodeAt(0) < 32)) return ''
  let parsed
  try {
    parsed = new URL(raw, 'http://dai.internal')
  } catch {
    return ''
  }
  if (parsed.origin !== 'http://dai.internal') return ''
  const role = parsed.pathname.startsWith('/admin/') || parsed.pathname === '/admin' ? 'admin' : 'teacher'
  if (!ALLOWED_RETURN_PATHS[role].some((pattern) => pattern.test(parsed.pathname))) return ''
  return `${parsed.pathname}${parsed.search}`
}

export function isAdminPath(path) {
  return typeof path === 'string' && (path === '/admin' || path.startsWith('/admin/'))
}

// Row routes come from the server (e.g. an exam grade detail). Accept only
// same-site teacher/admin paths and never an absolute or protocol-relative URL.
export function safeInternalPath(value) {
  if (typeof value !== 'string' || !value.trim()) return ''
  const raw = value.trim()
  if (raw.includes('\\') || raw.split('').some((ch) => ch.charCodeAt(0) < 32)) return ''
  let parsed
  try { parsed = new URL(raw, 'http://dai.internal') } catch { return '' }
  if (parsed.origin !== 'http://dai.internal') return ''
  if (!/^\/(teacher|admin)\//.test(parsed.pathname)) return ''
  if (parsed.pathname === '/teacher/login' || parsed.pathname === '/admin/login') return ''
  return `${parsed.pathname}${parsed.search}`
}

export function cleanQuery(input) {
  const output = {}
  for (const [key, value] of Object.entries(input || {})) {
    if (value == null) continue
    if (typeof value === 'string') {
      if (!value.trim()) continue
      output[key] = value
    } else if (typeof value === 'number' || typeof value === 'boolean') {
      output[key] = String(value)
    } else if (Array.isArray(value)) {
      const kept = value.filter((item) => item != null && String(item).trim() !== '')
      if (kept.length) output[key] = kept.map(String)
    }
  }
  return output
}

export function querySignature(input) {
  const query = cleanQuery(input)
  return Object.keys(query)
    .sort()
    .map((key) => {
      const value = Array.isArray(query[key]) ? query[key].join(',') : query[key]
      return `${key}=${value}`
    })
    .join('&')
}

export function queryFromLocation(location) {
  return cleanQuery(location || {})
}

export function queryString(input) {
  const query = cleanQuery(input)
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(query)) {
    if (Array.isArray(value)) value.forEach((item) => search.append(key, item))
    else search.set(key, value)
  }
  const text = search.toString()
  return text ? `?${text}` : ''
}

export function buildPath(pathname, input) {
  return `${pathname}${queryString(input)}`
}

export function positiveInt(value) {
  if (value == null || value === '') return null
  const number = Number(value)
  return Number.isInteger(number) && number > 0 ? number : null
}

export function nonNegativeInt(value) {
  if (value == null || value === '') return null
  const number = Number(value)
  return Number.isInteger(number) && number >= 0 ? number : null
}

export function readString(value, fallback = '') {
  return typeof value === 'string' ? value : fallback
}

export function rememberScroll(key) {
  if (!key || typeof window === 'undefined') return
  try {
    const value = Math.max(0, Math.round(window.scrollY || 0))
    sessionStorage.setItem(`dai.teacher.listScroll.v1:${key}`, String(value))
  } catch { /* storage is optional */ }
}

export function restoreScroll(key) {
  if (!key || typeof window === 'undefined') return
  try {
    const saved = Number(sessionStorage.getItem(`dai.teacher.listScroll.v1:${key}`))
    if (!Number.isFinite(saved) || saved <= 0) return
    const scroll = () => {
      try { window.scrollTo(0, saved) } catch { /* jsdom / readonly viewport */ }
    }
    if (typeof window.requestAnimationFrame === 'function') window.requestAnimationFrame(scroll)
    else scroll()
  } catch { /* storage is optional */ }
}

export function rememberFocusHint(key, id) {
  if (!key || id == null || typeof sessionStorage === 'undefined') return
  try {
    sessionStorage.setItem(`dai.teacher.focusHint.v1:${key}`, String(id))
  } catch { /* storage is optional */ }
}

export function consumeFocusHint(key) {
  if (!key || typeof sessionStorage === 'undefined') return null
  try {
    const storageKey = `dai.teacher.focusHint.v1:${key}`
    const value = sessionStorage.getItem(storageKey)
    if (value != null) sessionStorage.removeItem(storageKey)
    return value || null
  } catch {
    return null
  }
}
