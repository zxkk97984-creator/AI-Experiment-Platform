// 练习公开样例展示层解码器（S03）：
// 将后端判题类型化编码（{"t": ..., "v": ...}）格式化为学生易读的 Python 字面量表示；
// 纯展示层转换，绝不修改原始判题数据，且对普通文本/非协议值原样透传、绝不抛错。

const MAX_FORMAT_DEPTH = 32
const KNOWN_TAGS = new Set([
  'none', 'bool', 'int', 'float', 'str', 'bytes', 'tuple', 'list', 'set', 'dict', 'array',
])

function isPlainObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
}

/** 判断值是否符合平台类型化值协议（递归校验基础结构，避免误判普通业务 JSON）。 */
export function isTypedValue(value, depth = 0) {
  if (depth > MAX_FORMAT_DEPTH || !isPlainObject(value)) return false
  const tag = value.t
  if (typeof tag !== 'string' || !KNOWN_TAGS.has(tag)) return false
  switch (tag) {
    case 'none':
      return true
    case 'bool':
      return typeof value.v === 'boolean'
    case 'int':
      return (typeof value.v === 'number' && Number.isInteger(value.v))
        || typeof value.v === 'bigint'
    case 'float':
      return typeof value.v === 'number' && Number.isFinite(value.v)
    case 'str':
    case 'bytes':
      return typeof value.v === 'string'
    case 'tuple':
    case 'list':
    case 'set':
      return Array.isArray(value.v)
    case 'dict':
      return (
        (Array.isArray(value.v) && value.v.every((entry) => Array.isArray(entry) && entry.length === 2))
        || isPlainObject(value.v)
      )
    case 'array':
      return Array.isArray(value.shape) && Array.isArray(value.data)
    default:
      return false
  }
}

function escapePythonString(text) {
  const hasSingle = text.includes("'")
  const hasDouble = text.includes('"')
  const quote = hasSingle && !hasDouble ? '"' : "'"
  let out = quote
  for (let i = 0; i < text.length; i += 1) {
    const ch = text[i]
    const code = text.charCodeAt(i)
    if (ch === '\\') out += '\\\\'
    else if (ch === quote) out += `\\${quote}`
    else if (ch === '\n') out += '\\n'
    else if (ch === '\r') out += '\\r'
    else if (ch === '\t') out += '\\t'
    else if (code < 0x20 || code === 0x7f) {
      out += `\\x${code.toString(16).padStart(2, '0')}`
    } else {
      out += ch
    }
  }
  return out + quote
}

function decodeBase64Bytes(b64) {
  if (!b64) return new Uint8Array(0)
  if (typeof atob === 'function') {
    const binary = atob(b64)
    const out = new Uint8Array(binary.length)
    for (let i = 0; i < binary.length; i += 1) out[i] = binary.charCodeAt(i)
    return out
  }
  if (typeof Buffer !== 'undefined') {
    return Uint8Array.from(Buffer.from(b64, 'base64'))
  }
  return null
}

function formatPythonBytes(b64) {
  try {
    const bytes = decodeBase64Bytes(b64)
    if (!bytes) return `b'<base64:${b64}>'`
    let out = "b'"
    for (const byte of bytes) {
      if (byte === 0x5c) out += '\\\\'
      else if (byte === 0x27) out += "\\'"
      else if (byte === 0x0a) out += '\\n'
      else if (byte === 0x0d) out += '\\r'
      else if (byte === 0x09) out += '\\t'
      else if (byte >= 0x20 && byte <= 0x7e) out += String.fromCharCode(byte)
      else out += `\\x${byte.toString(16).padStart(2, '0')}`
    }
    return `${out}'`
  } catch {
    return `b'<base64:${b64}>'`
  }
}

function formatFloat(value) {
  if (Object.is(value, -0)) return '-0.0'
  if (Number.isInteger(value)) return `${value}.0`
  return String(value)
}

function formatArrayElement(item, dtype) {
  if (typeof item === 'boolean') return item ? 'True' : 'False'
  if (typeof item === 'number' && typeof dtype === 'string' && dtype.startsWith('float')) {
    return formatFloat(item)
  }
  return String(item)
}

function reshapeArray(data, shape, dtype, offsetRef) {
  if (!shape.length) {
    const val = data[offsetRef.index]
    offsetRef.index += 1
    return formatArrayElement(val, dtype)
  }
  const [dim, ...rest] = shape
  const items = []
  for (let i = 0; i < dim; i += 1) {
    items.push(reshapeArray(data, rest, dtype, offsetRef))
  }
  return `[${items.join(', ')}]`
}

function formatTypedInner(value, depth) {
  if (depth > MAX_FORMAT_DEPTH) return '…'
  const tag = value.t
  switch (tag) {
    case 'none':
      return 'None'
    case 'bool':
      return value.v ? 'True' : 'False'
    case 'int':
      return String(value.v)
    case 'float':
      return formatFloat(value.v)
    case 'str':
      return escapePythonString(value.v)
    case 'bytes':
      return formatPythonBytes(value.v)
    case 'list':
      return `[${value.v.map((item) => formatAny(item, depth + 1)).join(', ')}]`
    case 'tuple': {
      const items = value.v.map((item) => formatAny(item, depth + 1))
      if (items.length === 0) return '()'
      if (items.length === 1) return `(${items[0]},)`
      return `(${items.join(', ')})`
    }
    case 'set': {
      if (value.v.length === 0) return 'set()'
      return `{${value.v.map((item) => formatAny(item, depth + 1)).join(', ')}}`
    }
    case 'dict': {
      if (Array.isArray(value.v)) {
        if (value.v.length === 0) return '{}'
        const pairs = value.v.map(([k, v]) => `${formatAny(k, depth + 1)}: ${formatAny(v, depth + 1)}`)
        return `{${pairs.join(', ')}}`
      }
      const entries = Object.entries(value.v)
      if (entries.length === 0) return '{}'
      const pairs = entries.map(([k, v]) => `${escapePythonString(k)}: ${formatAny(v, depth + 1)}`)
      return `{${pairs.join(', ')}}`
    }
    case 'array': {
      const shape = value.shape.map((d) => Math.max(0, Number(d) || 0))
      const expected = shape.reduce((acc, d) => acc * d, 1)
      if (value.data.length !== expected) {
        return `[${value.data.map((item) => formatArrayElement(item, value.dtype)).join(', ')}]`
      }
      return reshapeArray(value.data, shape, value.dtype, { index: 0 })
    }
    default:
      return safeJson(value)
  }
}

function safeJson(value) {
  try {
    return JSON.stringify(value)
  } catch {
    return String(value)
  }
}

function formatRawJs(value, depth) {
  if (depth > MAX_FORMAT_DEPTH) return '…'
  if (value === null) return 'None'
  if (typeof value === 'boolean') return value ? 'True' : 'False'
  if (typeof value === 'number' || typeof value === 'bigint') return String(value)
  if (typeof value === 'string') return escapePythonString(value)
  if (Array.isArray(value)) {
    return `[${value.map((item) => formatAny(item, depth + 1)).join(', ')}]`
  }
  return safeJson(value)
}

function formatAny(value, depth) {
  if (isTypedValue(value, depth)) return formatTypedInner(value, depth)
  return formatRawJs(value, depth)
}

/**
 * 格式化单个样例值：
 * - 类型化编码（{"t": ..., "v": ...}）→ 学生可读 Python 表达；
 * - 普通字符串 / 原始文本 → 原样透传；
 * - null / undefined → '—'；
 * - 非协议对象 → JSON 字符串安全回退。
 */
export function formatTypedValue(value) {
  if (value === null || value === undefined) return '—'
  if (typeof value === 'string') return value
  if (isTypedValue(value)) return formatTypedInner(value, 0)
  if (typeof value === 'boolean') return value ? 'True' : 'False'
  if (typeof value === 'number' || typeof value === 'bigint') return String(value)
  if (Array.isArray(value)) return formatRawJs(value, 0)
  return safeJson(value)
}

/**
 * 格式化公开样例「输入」列：
 * 后端按 `encode_value(tuple(args))` 封装位置参数列表：
 * - 0 个参数 → `()`
 * - 1 个参数 → 直接展示该参数（例如 `[1, 2, 3]`，若该参数本身是单元素元组则展示 `(42,)`）
 * - 多个参数 → 逗号分隔（例如 `12, 18`）
 * 非类型化纯文本（如 `"[1, -2, 3]"`）原样透传。
 */
export function formatSampleInput(value) {
  if (value === null || value === undefined) return '—'
  if (typeof value === 'string') return value
  if (isTypedValue(value) && value.t === 'tuple') {
    const args = value.v
    if (args.length === 0) return '()'
    if (args.length === 1) return formatAny(args[0], 0)
    return args.map((item) => formatAny(item, 0)).join(', ')
  }
  if (Array.isArray(value)) {
    if (value.length === 0) return '()'
    if (value.length === 1) return formatAny(value[0], 0)
    return value.map((item) => formatAny(item, 0)).join(', ')
  }
  return formatTypedValue(value)
}

/** 格式化公开样例「输出」列。 */
export function formatSampleOutput(value) {
  return formatTypedValue(value)
}
