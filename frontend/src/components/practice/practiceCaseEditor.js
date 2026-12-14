// 后端读取的是判题协议值，写入接口只接受普通 JSON 的 args/expected。
// 不可无损往返的历史用例只读保留，不能为了编辑题面而改变判题语义。
function jsonValue({ t, v }) {
  if (t === 'none') return null
  if (t === 'bool' && typeof v === 'boolean') return v
  if (t === 'str' && typeof v === 'string') return v
  if (t === 'int' && Number.isSafeInteger(v)) return v
  if (t === 'float' && Number.isFinite(v) && !Number.isInteger(v)) return v
  if (t === 'list') return v.map(jsonValue)
  if (t === 'dict' && v.every(([key]) => key.t === 'str')) {
    return Object.fromEntries(v.map(([key, item]) => [jsonValue(key), jsonValue(item)]))
  }
  throw new Error('用例包含无法用普通 JSON 表示的值')
}

export function editableCases(cases = []) {
  try {
    const items = cases.map(({ input, expected, ...rest }) => {
      if (!input && Array.isArray(rest.args)) return { ...rest, expected }
      if (input.t !== 'tuple') throw new Error('非位置参数用例')
      return { ...rest, args: input.v.map(jsonValue), expected: jsonValue(expected) }
    })
    return { text: JSON.stringify(items, null, 2), readOnly: false }
  } catch {
    return { text: JSON.stringify(cases, null, 2), readOnly: true }
  }
}
