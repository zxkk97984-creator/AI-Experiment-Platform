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
