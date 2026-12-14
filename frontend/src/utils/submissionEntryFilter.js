// 各来源的主键独立递增，不能用数字编号单独表示一个选项。
const labels = { assignment: '作业', exam: '考试', lesson: '课时实验', module: '独立实验', experiment: '实验' }

export function submissionEntry({ id, kind, entry_type: type }) {
  const entryType = (!kind || kind === 'experiment') && ['lesson', 'module'].includes(type) ? type : null
  const key = [kind, entryType, id].filter(Boolean).join(':')
  return { key, id: Number(id), kind, entryType }
}

export function submissionOptions(entries) {
  const options = new Map()
  for (const entry of entries) {
    const option = submissionEntry(entry)
    const previous = options.get(option.key)
    if (previous) {
      // 旧接口不区分课时和独立实验，明示同号合并，不猜测来源。
      previous.label += ' / ' + entry.name
      continue
    }
    const prefix = labels[option.entryType || option.kind]
    option.label = prefix ? prefix + ' · ' + entry.name : entry.name
    options.set(option.key, option)
  }
  return [...options.values()]
}
