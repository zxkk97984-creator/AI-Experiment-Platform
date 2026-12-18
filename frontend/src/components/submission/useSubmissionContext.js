import { computed } from 'vue'
import { useTeacherContext } from '../../stores/teacherContext.js'

// Classroom context used by submission queues and grading headers. The global
// teacher context is loaded at most once by the shell; views only read it and
// ask for a load when the shell has not populated it yet.

export function offeringDisplay(offering) {
  if (!offering) return { course: '', className: '', code: '', term: '' }
  const course = offering.course_title || offering.course_name || offering.title || ''
  const className = offering.class_name || offering.name || offering.offering_name || ''
  const code = offering.code || offering.offering_code || ''
  const term = offering.term_name || ''
  return { course, className, code, term }
}

export function useSubmissionContext() {
  const ctx = useTeacherContext()
  const currentOffering = computed(() => ctx.currentOffering?.value ?? null)
  const currentTerm = computed(() => ctx.currentTerm?.value ?? null)
  const visibleOfferings = computed(() => ctx.visibleOfferings?.value || ctx.state?.offerings || [])
  const isReadonly = computed(() => Boolean(ctx.isReadonly?.value))
  const state = ctx.state || {}
  function load(force = false) {
    return typeof ctx.load === 'function' ? ctx.load(force) : Promise.resolve()
  }
  function setOffering(id) {
    return typeof ctx.setOffering === 'function' ? ctx.setOffering(id) : undefined
  }
  return { state, currentOffering, currentTerm, visibleOfferings, isReadonly, load, setOffering }
}
