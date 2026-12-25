const EXAM_LIST_TABS = new Set(['active', 'upcoming', 'ended', 'draft'])
const EXAM_LIST_KINDS = new Set(['quiz', 'midterm', 'final', 'other'])
const EXAM_LIST_SORTS = new Set(['updated_desc', 'title_asc'])
const EXAM_LIST_SIZES = new Set(['10', '20', '50'])

function singleQueryValue(value) {
  return typeof value === 'string' ? value : ''
}

export function positiveRouteId(value) {
  if (typeof value !== 'string' && typeof value !== 'number') return undefined
  if (!/^\d+$/.test(String(value))) return undefined
  const id = Number(value)
  return Number.isSafeInteger(id) && id > 0 ? String(id) : undefined
}

function sanitizeExamListQuery(raw = {}, { prefix = '' } = {}) {
  const get = key => singleQueryValue(raw[`${prefix}${key}`])
  const out = {}
  const tab = get('tab')
  if (EXAM_LIST_TABS.has(tab)) out.tab = tab
  const kind = get('kind') || get('exam_kind')
  if (EXAM_LIST_KINDS.has(kind)) out.kind = kind
  const sort = get('sort')
  if (EXAM_LIST_SORTS.has(sort) && sort !== 'updated_desc') out.sort = sort
  const q = get('q').trim().slice(0, 120)
  if (q) out.q = q
  const page = positiveRouteId(get('page'))
  if (page && Number(page) > 1) out.page = page
  const size = get('size') || get('page_size')
  if (EXAM_LIST_SIZES.has(size) && size !== '10') out.size = size
  const offeringId = positiveRouteId(get('offering_id'))
  if (offeringId) out.offering_id = offeringId
  if (get('scope') === 'all' && offeringId) out.scope = 'all'
  return out
}

export function buildExamListReturnQuery(listQuery = {}) {
  const clean = sanitizeExamListQuery(listQuery)
  const result = { from: 'exams' }
  for (const [key, value] of Object.entries(clean)) {
    result[`return_${key}`] = value
  }
  return result
}

export function extractExamListQuery(query = {}) {
  const prefixed = sanitizeExamListQuery(query, { prefix: 'return_' })
  if (Object.keys(prefixed).length) return prefixed
  return sanitizeExamListQuery(query)
}

function destinationWithQuery(path, query = {}) {
  return Object.keys(query).length ? { path, query } : path
}

function parseSafeHistoryBack(historyBack, role, kind) {
  if (typeof historyBack !== 'string' || !historyBack.startsWith('/') || historyBack.startsWith('//')) {
    return null
  }
  let url
  try {
    url = new URL(historyBack, 'http://local.invalid')
  } catch {
    return null
  }
  if (url.origin !== 'http://local.invalid') return null
  const pathname = url.pathname
  const params = Object.fromEntries(url.searchParams.entries())
  if (role === 'admin') {
    if (kind === 'exam' && pathname === '/admin/exams') {
      return { destination: destinationWithQuery('/admin/exams', sanitizeExamListQuery(params)), label: '返回考试列表' }
    }
    if (pathname === '/admin/offerings') {
      const q = {}
      if (params.q && params.q.trim()) q.q = params.q.trim().slice(0, 100)
      if (['active', 'pending_assignment', 'archived'].includes(params.status)) q.status = params.status
      const page = positiveRouteId(params.page)
      if (page && Number(page) > 1) q.page = page
      return { destination: destinationWithQuery('/admin/offerings', q), label: '返回授课安排' }
    }
    const offeringMatch = /^\/admin\/offerings\/(\d+)$/.exec(pathname)
    if (offeringMatch && positiveRouteId(offeringMatch[1])) {
      return { destination: `/admin/offerings/${offeringMatch[1]}`, label: '返回教学班' }
    }
    if (pathname === '/admin/materials') {
      const context = {}
      for (const key of ['course_id', 'offering_id']) {
        const id = positiveRouteId(params[key])
        if (id) context[key] = id
      }
      return { destination: { path: '/admin/materials', query: context }, label: '返回课程资料' }
    }
    return null
  }
  if (kind === 'exam' && pathname === '/teacher/exams') {
    return { destination: destinationWithQuery('/teacher/exams', sanitizeExamListQuery(params)), label: '返回考试列表' }
  }
  if (pathname === '/teacher/offerings') {
    const q = {}
    if (params.q && params.q.trim()) q.q = params.q.trim().slice(0, 100)
    if (['active', 'pending_assignment', 'archived'].includes(params.status)) q.status = params.status
    const page = positiveRouteId(params.page)
    if (page && Number(page) > 1) q.page = page
    return { destination: destinationWithQuery('/teacher/offerings', q), label: '返回授课安排' }
  }
  const teacherOfferingMatch = /^\/teacher\/offerings\/(\d+)$/.exec(pathname)
  if (teacherOfferingMatch && positiveRouteId(teacherOfferingMatch[1])) {
    return { destination: `/teacher/offerings/${teacherOfferingMatch[1]}`, label: '返回教学班' }
  }
  return null
}

export function taskEditorReturn({ role, kind, task, query = {}, historyBack = '' }) {
  const isAdmin = role === 'admin'
  const from = singleQueryValue(query.from)

  if (from === 'dashboard') {
    if (isAdmin) return { destination: '/admin', label: '返回管理概览' }
    const offeringId = positiveRouteId(query.offering_id)
    return {
      destination: offeringId ? { path: '/teacher', query: { offering_id: offeringId } } : '/teacher',
      label: '返回工作台',
    }
  }

  if (kind === 'exam' && from === 'exams') {
    const basePath = isAdmin ? '/admin/exams' : '/teacher/exams'
    const restored = sanitizeExamListQuery(query, { prefix: 'return_' })
    if (!isAdmin && !restored.offering_id) {
      const oid = positiveRouteId(query.offering_id)
      if (oid) restored.offering_id = oid
      if (singleQueryValue(query.scope) === 'all' && oid) restored.scope = 'all'
    }
    return { destination: destinationWithQuery(basePath, restored), label: '返回考试列表' }
  }

  if (kind === 'exam' && from === 'grades') {
    const examId = positiveRouteId(task?.id) || positiveRouteId(query.exam_id)
    if (examId) {
      const basePath = isAdmin ? `/admin/exams/${examId}/grades` : `/teacher/exams/${examId}/grades`
      const ctx = {}
      const oid = positiveRouteId(query.offering_id)
      if (!isAdmin && oid) ctx.offering_id = oid
      return { destination: destinationWithQuery(basePath, ctx), label: '返回本场成绩' }
    }
  }

  if (from === 'offerings') {
    return { destination: isAdmin ? '/admin/offerings' : '/teacher/offerings', label: '返回授课安排' }
  }

  if (from === 'offering') {
    const offeringId = positiveRouteId(query.offering_id) || positiveRouteId(task?.offering_id)
    const basePath = isAdmin ? '/admin/offerings' : '/teacher/offerings'
    return offeringId
      ? { destination: `${basePath}/${offeringId}`, label: '返回教学班' }
      : { destination: basePath, label: '返回授课安排' }
  }

  if (isAdmin && from === 'materials') {
    const context = {}
    for (const key of ['course_id', 'offering_id']) {
      const id = positiveRouteId(task?.[key]) || positiveRouteId(query[key])
      if (id) context[key] = id
    }
    return { destination: { path: '/admin/materials', query: context }, label: '返回课程资料' }
  }

  if (!from && historyBack) {
    const fromHistory = parseSafeHistoryBack(historyBack, role, kind)
    if (fromHistory) return fromHistory
  }

  if (!isAdmin) {
    if (kind === 'exam') {
      const oid = !from ? positiveRouteId(query.offering_id) : undefined
      return {
        destination: oid ? { path: '/teacher/exams', query: { offering_id: oid } } : '/teacher/exams',
        label: '返回考试列表',
      }
    }
    return { destination: `/teacher/${kind}s`, label: '取消' }
  }

  if (kind === 'exam') {
    return { destination: '/admin/exams', label: '返回考试列表' }
  }
  return { destination: '/admin/offerings', label: '返回授课安排' }
}
