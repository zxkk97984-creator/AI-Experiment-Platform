export function offeringClassLabel(offering) {
  const label = offering?.class_name || offering?.students_class_name || offering?.name || ''
  const prefix = offering?.course_title && offering.course_title + ' · '
  return prefix && label.startsWith(prefix) ? label.slice(prefix.length) || label : label
}
