import { computed } from 'vue'
import { useAuthStore } from '../../stores/auth.js'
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
  const auth = useAuthStore()
  const isAdmin = computed(() => auth.isAdmin || auth.role === 'admin')
  const ctx = isAdmin.value ? null : useTeacherContext()
  const currentOffering = computed(() => (!isAdmin.value ? (ctx?.currentOffering?.value ?? null) : null))
  const currentTerm = computed(() => (!isAdmin.value ? (ctx?.currentTerm?.value ?? null) : null))
  const visibleOfferings = computed(() => (!isAdmin.value ? (ctx?.visibleOfferings?.value || ctx?.state?.offerings || []) : []))
  const isReadonly = computed(() => (!isAdmin.value ? Boolean(ctx?.isReadonly?.value) : false))
  const state = ctx?.state || {}
  function load(force = false) {
    if (isAdmin.value) return Promise.resolve()
    return typeof ctx?.load === 'function' ? ctx.load(force) : Promise.resolve()
  }
  function setOffering(id) {
    if (isAdmin.value) return undefined
    return typeof ctx?.setOffering === 'function' ? ctx.setOffering(id) : undefined
  }
  return { state, currentOffering, currentTerm, visibleOfferings, isReadonly, load, setOffering }
}
