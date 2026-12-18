export const DEFAULT_TEACHING_TIMEZONE = import.meta.env.VITE_TEACHING_TIMEZONE || 'Asia/Shanghai'

export function isValidTimeZone(timeZone) {
  try {
    new Intl.DateTimeFormat('en-US', { timeZone }).format(new Date())
    return true
  } catch { return false }
}

export function zonedParts(date, timeZone = DEFAULT_TEACHING_TIMEZONE) {
  const value = date instanceof Date ? date : new Date(date)
  if (Number.isNaN(value.getTime())) return null
  const formatter = new Intl.DateTimeFormat('en-CA', {
    timeZone, calendar: 'iso8601', numberingSystem: 'latn', hourCycle: 'h23',
    year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit',
  })
  const parts = Object.fromEntries(formatter.formatToParts(value).filter(p => p.type !== 'literal').map(p => [p.type, p.value]))
  return { year: Number(parts.year), month: Number(parts.month), day: Number(parts.day), hour: Number(parts.hour), minute: Number(parts.minute), second: Number(parts.second) }
}

const pad = value => String(value).padStart(2, '0')

export function formatTeachingDateTime(value, { timeZone = DEFAULT_TEACHING_TIMEZONE, seconds = false } = {}) {
  if (!value) return ''
  const parts = zonedParts(parseStoredTime(value), timeZone)
  if (!parts) return ''
  return `${parts.year}-${pad(parts.month)}-${pad(parts.day)} ${pad(parts.hour)}:${pad(parts.minute)}${seconds ? `:${pad(parts.second)}` : ''}`
}

export function parseStoredTime(value) {
  if (!value) return null
  if (typeof value === 'string' && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?$/.test(value)) {
    // Backend contract treats timezone-less DB values as UTC.
    return new Date(`${value}Z`)
  }
  return new Date(value)
}

export function parseTeachingInput(text) {
  const match = String(text || '').trim().match(/^(\d{4})[-/](\d{1,2})[-/](\d{1,2})[ T](\d{1,2}):(\d{2})$/)
  if (!match) return null
  const [, year, month, day, hour, minute] = match.map(Number)
  if (year < 1970 || year > 2100 || month < 1 || month > 12 || hour > 23 || minute > 59) return null
  const probe = new Date(Date.UTC(year, month - 1, day))
  if (probe.getUTCFullYear() !== year || probe.getUTCMonth() !== month - 1 || probe.getUTCDate() !== day) return null
  return { year, month, day, hour, minute }
}

/** Convert a wall-clock date/time in the teaching zone to an offset-aware ISO timestamp. */
export function fromTeachingLocal(text, timeZone = DEFAULT_TEACHING_TIMEZONE) {
  const parts = typeof text === 'string' ? parseTeachingInput(text) : text
  if (!parts) return null
  const wanted = Date.UTC(parts.year, parts.month - 1, parts.day, parts.hour, parts.minute)
  let guess = wanted
  for (let index = 0; index < 3; index += 1) {
    const actual = zonedParts(new Date(guess), timeZone)
    if (!actual) return null
    const actualAsUtc = Date.UTC(actual.year, actual.month - 1, actual.day, actual.hour, actual.minute, actual.second)
    const diff = wanted - actualAsUtc
    if (diff === 0) break
    guess += diff
  }
  const result = new Date(guess)
  if (Number.isNaN(result.getTime())) return null
  return result.toISOString()
}

export function dateKeyInZone(date, timeZone = DEFAULT_TEACHING_TIMEZONE) {
  const parts = zonedParts(date, timeZone)
  return parts ? `${parts.year}-${pad(parts.month)}-${pad(parts.day)}` : ''
}
