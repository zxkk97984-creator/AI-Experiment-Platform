export function courseOfferingLabel(offering, { teacher = true } = {}) {
  if (!offering) return ''
  const term = String(offering.term_name || '').trim()
  const className = String(offering.class_name || offering.name || '课程教学班').trim()
  const main = term && !className.includes(term) ? `${term} · ${className}` : className
  const teacherName = teacher ? String(offering.teacher_name || '').trim() : ''
  return teacherName ? `${main} · ${teacherName}` : main
}
