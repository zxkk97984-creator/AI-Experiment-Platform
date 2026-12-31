export function courseOfferingLabel(offering, { teacher = true } = {}) {
  if (!offering) return ''
  const term = String(offering.term_name || '').trim()
  const className = String(offering.class_name || offering.name || '课程教学班').trim()
  const main = term && !className.includes(term) ? `${term} · ${className}` : className
  const teacherName = teacher ? String(offering.teacher_name || '').trim() : ''
  return teacherName ? `${main} · ${teacherName}` : main
}

const CLOSED_TERM_STATUSES = new Set(['closed', 'archived', 'ended'])

export function offeringIsReadOnly(offering) {
  if (!offering) return true
  return Boolean(offering.read_only || offering.readonly || offering.is_readonly || offering.can_write === false)
}

export function offeringTermClosed(offering) {
  if (!offering) return true
  if (offering.term_closed === true) return true
  return CLOSED_TERM_STATUSES.has(String(offering.term_status || '').toLowerCase())
}

/**
 * 未显式指定 offering_id 时的默认教学班选择。
 * 优先在授可写且学期未关闭的班，避免高 id 的只读/已归档班抢占默认视图；
 * 无显式标记的旧数据仍按原顺序回退，保持既有行为。
 */
export function pickDefaultOffering(offerings) {
  const rows = Array.isArray(offerings) ? offerings.filter(Boolean) : []
  if (!rows.length) return null
  const isActive = row => String(row.status || '').toLowerCase() === 'active'
  return rows.find(row => isActive(row) && !offeringIsReadOnly(row) && !offeringTermClosed(row))
    || rows.find(row => isActive(row))
    || rows.find(row => !offeringIsReadOnly(row))
    || rows[0]
}
