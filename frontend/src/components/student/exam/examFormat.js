import { parseApiDateTime } from '../../../utils/format.js'

const BEIJING_TZ = 'Asia/Shanghai'

export const EXAM_KIND_LABELS = Object.freeze({
  quiz: '测验',
  midterm: '期中',
  final: '期末',
  other: '其他',
})

export const QUESTION_TYPE_LABELS = Object.freeze({
  single_choice: '单选题',
  multi_choice: '多选题',
  true_false: '判断题',
  fill_blank: '填空题',
  code: '编程题',
})

export const SUBMISSION_REASON_LABELS = Object.freeze({
  time_expired: '到时自动交卷',
  teacher_forced: '教师强制交卷',
  manual: '主动交卷',
})

const PARTS_FORMATTER = new Intl.DateTimeFormat('zh-CN', {
  timeZone: BEIJING_TZ,
  year: 'numeric',
  month: 'numeric',
  day: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hour12: false,
})

function beijingParts(value) {
  if (!value) return null
  const date = value instanceof Date ? value : parseApiDateTime(value)
  if (Number.isNaN(date.getTime())) return null
  const map = {}
  for (const part of PARTS_FORMATTER.formatToParts(date)) {
    if (part.type !== 'literal') map[part.type] = part.value
  }
  const hour = map.hour === '24' ? '00' : map.hour
  return {
    year: map.year,
    month: map.month,
    day: map.day,
    hour,
    minute: map.minute,
    second: map.second,
    dayKey: `${map.year}-${map.month.padStart(2, '0')}-${map.day.padStart(2, '0')}`,
  }
}

export function formatBeijingFull(value, { seconds = false } = {}) {
  const p = beijingParts(value)
  if (!p) return '—'
  const date = `${p.year}-${p.month.padStart(2, '0')}-${p.day.padStart(2, '0')}`
  const time = seconds ? `${p.hour}:${p.minute}:${p.second}` : `${p.hour}:${p.minute}`
  return `${date} ${time}`
}

export function formatBeijingTime(value, { seconds = false } = {}) {
  const p = beijingParts(value)
  if (!p) return ''
  return seconds ? `${p.hour}:${p.minute}:${p.second}` : `${p.hour}:${p.minute}`
}

export function formatBeijingDisplay(value, { serverNow = null, seconds = false, includeYear = 'auto' } = {}) {
  const p = beijingParts(value)
  if (!p) return '—'
  const time = seconds ? `${p.hour}:${p.minute}:${p.second}` : `${p.hour}:${p.minute}`
  const ref = serverNow ? beijingParts(serverNow) : null
  if (ref && p.dayKey === ref.dayKey) {
    return `今天 ${time}`
  }
  const showYear = includeYear === true || (includeYear === 'auto' && ref && p.year !== ref.year)
  const dateLabel = showYear
    ? `${p.year} 年 ${p.month} 月 ${p.day} 日`
    : `${p.month} 月 ${p.day} 日`
  return `${dateLabel} ${time}`
}

export function computeLateEntryTime(endAt, durationMinutes, serverNow = null) {
  const minutes = Number(durationMinutes)
  if (!endAt || !Number.isFinite(minutes) || minutes <= 0) return ''
  const endDate = parseApiDateTime(endAt)
  if (Number.isNaN(endDate.getTime())) return ''
  const cutoff = new Date(endDate.getTime() - minutes * 60_000)
  const ref = serverNow ? beijingParts(serverNow) : null
  const cutoffParts = beijingParts(cutoff)
  const endParts = beijingParts(endDate)
  if (!cutoffParts) return ''
  if ((ref && cutoffParts.dayKey === ref.dayKey) || (endParts && cutoffParts.dayKey === endParts.dayKey)) {
    return `${cutoffParts.hour}:${cutoffParts.minute}`
  }
  return formatBeijingDisplay(cutoff, { serverNow })
}

export function parsePromptBlocks(prompt) {
  const text = String(prompt || '')
  if (!text.includes('```')) {
    return text ? [{ type: 'text', text }] : []
  }
  const blocks = []
  const regex = /```([A-Za-z0-9_+-]*)[ \t]*\r?\n([\s\S]*?)```/g
  let lastIndex = 0
  for (const match of text.matchAll(regex)) {
    const before = text.slice(lastIndex, match.index).replace(/\n+$/, '')
    if (before.trim()) blocks.push({ type: 'text', text: before.replace(/^\n+/, '') })
    blocks.push({
      type: 'code',
      language: (match[1] || 'python').toLowerCase(),
      code: match[2].replace(/\r\n/g, '\n').replace(/\n$/, ''),
    })
    lastIndex = match.index + match[0].length
  }
  const tail = text.slice(lastIndex).replace(/^\n+/, '')
  if (tail.trim()) blocks.push({ type: 'text', text: tail })
  if (!blocks.length && text) return [{ type: 'text', text }]
  return blocks
}

export function firstPromptLine(prompt, fallback = '试题') {
  const cleaned = String(prompt || '')
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/\[\[blank:[^\]]+\]\]/g, '____')
    .split(/\r?\n/)
    .map(line => line.trim())
    .find(Boolean)
  if (!cleaned) return fallback
  return cleaned.length > 18 ? `${cleaned.slice(0, 18)}…` : cleaned
}

export function formatCaseValue(value) {
  if (value === undefined || value === null) return '—'
  if (typeof value === 'string') return value
  try {
    return JSON.stringify(value)
  } catch {
    return String(value)
  }
}

export function formatCaseInput(sample) {
  if (!sample || typeof sample !== 'object') return formatCaseValue(sample)
  if (Object.hasOwn(sample, 'args')) {
    const args = sample.args
    if (Array.isArray(args)) {
      return args.length === 1 ? formatCaseValue(args[0]) : args.map(formatCaseValue).join(', ')
    }
    return formatCaseValue(args)
  }
  if (Object.hasOwn(sample, 'input')) return formatCaseValue(sample.input)
  if (Object.hasOwn(sample, 'kwargs')) return formatCaseValue(sample.kwargs)
  return formatCaseValue(sample)
}

export function formatCaseExpected(sample) {
  if (!sample || typeof sample !== 'object') return '—'
  if (Object.hasOwn(sample, 'expected')) return formatCaseValue(sample.expected)
  if (Object.hasOwn(sample, 'output')) return formatCaseValue(sample.output)
  return '—'
}

export function formatStudentAnswerSummary(question, saved) {
  if (!question || !saved) return '未作答'
  if (question.question_type === 'fill_blank') {
    const entries = Object.values(saved.text_answers || {}).map(v => String(v || '').trim())
    return entries.some(Boolean) ? entries.map(v => v || '（空）').join(' / ') : '未作答'
  }
  if (question.question_type === 'code') {
    const code = String(saved.code_answer || '').trim()
    return code ? '已提交代码' : '未作答'
  }
  const selected = Array.isArray(saved.selected_options) ? saved.selected_options.filter(Boolean) : []
  if (!selected.length) return '未作答'
  if (question.question_type === 'true_false') {
    return selected.map(k => ({ T: '正确（T）', F: '错误（F）' }[k] || k)).join('、')
  }
  return selected.join('、')
}

export function formatQuestionNumbers(questions, idSetOrList) {
  const wanted = new Set([...idSetOrList].map(Number))
  const labels = []
  questions.forEach((q, index) => {
    if (wanted.has(Number(q.id))) labels.push(`第 ${index + 1} 题`)
  })
  return labels
}
