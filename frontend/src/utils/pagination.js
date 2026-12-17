// Administrative choices are shared by account creation and teacher rosters.
// A partial directory would silently make some valid classes unselectable.
export async function fetchDirectory(fetchPage, filters = {}) {
  let expected
  const rows = await fetchAllPages(async params => {
    const result = await fetchPage({ ...params, ...filters })
    expected ??= result.data.total
    return result
  }, { maxPages: Infinity })
  const unique = new Map(rows.map(row => [row.id, row]))
  if (unique.size < expected) throw new Error('候选列表已变化，请刷新后重试')
  return [...unique.values()]
}

/**
 * 翻页拉取全量列表（兼容 `{ items, total, page, page_size }` 与裸数组响应）。
 * 若后端或单测 mock 未返回有效 `total`，或首屏已覆盖全部，则只发起 1 次请求。
 */
export async function fetchAllPages(fetchPage, { pageSize = 100, maxPages = 50 } = {}) {
  const firstRes = await fetchPage({ page: 1, page_size: pageSize })
  const firstData = firstRes?.data
  if (Array.isArray(firstData)) return firstData
  const firstItems = Array.isArray(firstData?.items) ? firstData.items : []
  const total = Number(firstData?.total)
  if (!Number.isFinite(total) || total <= firstItems.length || firstItems.length === 0) {
    return firstItems
  }
  const effectivePageSize = Math.max(1, Number(firstData?.page_size) || firstItems.length || pageSize)
  const totalPages = Math.min(Math.ceil(total / effectivePageSize), maxPages)
  const all = [...firstItems]
  for (let page = 2; page <= totalPages; page += 1) {
    const res = await fetchPage({ page, page_size: effectivePageSize })
    const data = res?.data
    const pageItems = Array.isArray(data) ? data : (Array.isArray(data?.items) ? data.items : [])
    if (pageItems.length === 0) break
    all.push(...pageItems)
    if (all.length >= total) break
  }
  return all
}
