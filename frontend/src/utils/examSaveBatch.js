// 按字节与条数限制考试答题批量保存请求，避免触发代理或接口校验上限。
export const MAX_EXAM_SAVE_BATCH_ITEMS = 100
export const MAX_EXAM_SAVE_BATCH_BYTES = 512 * 1024

export function jsonByteSize(value) {
  const text = JSON.stringify(value)
  try {
    return new TextEncoder().encode(text).length
  } catch {
    return text.length * 3
  }
}

export function selectExamSaveBatch({ entryIds = [], pending = {}, events = [], makePayload, maxItems, maxBytes } = {}) {
  const itemLimit = maxItems || MAX_EXAM_SAVE_BATCH_ITEMS
  const byteLimit = maxBytes || MAX_EXAM_SAVE_BATCH_BYTES
  const entries = []
  const eventBatch = []
  let batchBytes = 2
  for (const rawId of entryIds) {
    const id = String(rawId)
    const payload = makePayload(id, pending[id])
    const itemBytes = jsonByteSize(payload) + 32
    if (entries.length && (entries.length >= itemLimit || batchBytes + itemBytes > byteLimit)) break
    entries.push({ id, value: pending[id], payload })
    batchBytes += itemBytes
  }
  for (const event of events) {
    const eventBytes = jsonByteSize(event) + 2
    if (eventBatch.length >= itemLimit) break
    if ((entries.length || eventBatch.length) && batchBytes + eventBytes > byteLimit) break
    eventBatch.push(event)
    batchBytes += eventBytes
  }
  return { entries, events: eventBatch }
}
