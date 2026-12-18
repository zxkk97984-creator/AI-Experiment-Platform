// 成绩簿破坏性配置变更的服务端影响预检适配器（task-8 并行落地的新接口）。
// api/gradebook.js 不在本次可改范围内，因此新增接口集中在这里；旧后端没有该路由时返回 null，
// 由页面退回到「清晰的前端影响确认」，不假称已获得服务端预检令牌。
import client from '../../../api/client.js'

export const CONFIRMATION_CODES = ['GRADEBOOK_CONFIG_CONFIRM', 'GRADEBOOK_BINDING_CONFIRM']

function firstToken(value) {
  if (Array.isArray(value)) return String(value[0] ?? '')
  return value ? String(value) : ''
}

function pick(data, impact, key) {
  if (data && data[key] !== undefined && data[key] !== null) return data[key]
  if (impact && impact[key] !== undefined && impact[key] !== null) return impact[key]
  return undefined
}

/** 把预检响应 / 409 fields 归一页展示结构。缺失字段保持空值，不编造服务端结论。 */
export function normalizePreflight(data = {}) {
  const impact = data.impact && typeof data.impact === 'object' ? data.impact : {}
  const columnsRaw = pick(data, impact, 'affected_columns')
  const entriesRaw = pick(data, impact, 'affected_entries')
  const affectedColumns = (Array.isArray(columnsRaw) ? columnsRaw : []).map(item => ({
    key: item.key || item.column_key || '',
    title: item.title || item.column_title || item.key || '未命名分项',
    categoryKey: item.category_key || item.categoryKey || '',
    categoryTitle: item.category_title || item.categoryTitle || '',
    sourceKind: item.source_kind || '',
    sourceId: item.source_id ?? null,
    action: item.action || 'delete',
    entryCount: Number(item.entry_count ?? item.count ?? 0),
  }))
  const affectedEntries = (Array.isArray(entriesRaw) ? entriesRaw : []).map(item => ({
    studentId: item.student_id,
    studentNo: item.student_no || '',
    studentName: item.student_name || '',
    columnTitle: item.column_title || item.title || '',
    categoryTitle: item.category_title || '',
    state: item.state || '',
    score: item.score,
    reason: item.reason || '',
    action: item.action || 'delete',
    unpublished: item.unpublished !== false,
  }))
  const totalRaw = pick(data, impact, 'affected_entries_total')
  const studentRaw = pick(data, impact, 'affected_student_count')
  const confirmation = firstToken(data.confirmation_token ?? data.confirmation)
  const requires = data.requires_confirmation ?? impact.requires_confirmation
  return {
    destructive: pick(data, impact, 'destructive') !== false,
    requiresConfirmation: requires !== undefined ? Boolean(requires) : Boolean(confirmation),
    confirmation,
    expiresAt: data.confirmation_expires_at || impact.confirmation_expires_at || '',
    affectedColumns,
    affectedEntries,
    affectedEntriesTotal: Number(totalRaw ?? affectedEntries.length),
    affectedStudentCount: Number(studentRaw ?? new Set(affectedEntries.map(item => item.studentId).filter(id => id != null)).size),
    affectedEntryStateCounts: pick(data, impact, 'affected_entry_state_counts') || {},
    historyBoundary: pick(data, impact, 'history_boundary') || null,
  }
}

function preflightPath(kind, offeringId, extra = {}) {
  if (kind === 'restore') return `/gradebooks/offerings/${offeringId}/config/restore-default/preflight`
  if (kind === 'binding') return `/gradebooks/offerings/${offeringId}/binding/${extra.bindingKind}/${extra.sourceId}/preflight`
  return `/gradebooks/offerings/${offeringId}/config/preflight`
}

/**
 * 请求预检。返回 null 表示服务端尚未提供该接口（旧后端 404/405/501）。
 * 其它错误（修订冲突、校验失败、网络失败）原样抛出，由页面提示，不静默降级。
 */
export async function requestGradebookPreflight(kind, offeringId, payload, extra = {}) {
  try {
    const response = await client.post(preflightPath(kind, offeringId, extra), payload)
    return normalizePreflight(response?.data || {})
  } catch (error) {
    const status = error?.response?.status
    if (status === 404 || status === 405 || status === 501) return null
    throw error
  }
}

/** 保存时服务端返回 409 确认类错误 → 取出新的预检令牌与影响范围；其它错误返回 null。 */
export function preflightFromError(error) {
  const detail = error?.response?.data?.detail
  if (!detail || typeof detail !== 'object') return null
  if (!CONFIRMATION_CODES.includes(detail.code)) return null
  const fields = detail.fields && typeof detail.fields === 'object' ? detail.fields : detail
  return normalizePreflight({ ...fields, requires_confirmation: true })
}
