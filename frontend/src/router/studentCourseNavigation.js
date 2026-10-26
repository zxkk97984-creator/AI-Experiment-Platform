import { gradebookAPI } from '../api/gradebook.js'
import { positiveRouteId } from '../utils/taskEditorNavigation.js'

export function legacyCourseRedirect(tab, role = 'student') {
  return async (to) => {
    const coursePath = id => `/${role}/courses/${id}${role === 'student' ? '' : '/manage'}`
    const courseId = positiveRouteId(to.query.course_id)
    const offeringId = positiveRouteId(to.query.offering_id)
    const invalid = () => ({ path: `/${role}/courses`, query: { notice: 'invalid-course-context' } })
    if ((to.query.course_id != null && !courseId) || (to.query.offering_id != null && !offeringId)) return invalid()
    if (!courseId && !offeringId) return `/${role}/courses`
    if (!offeringId) return { path: coursePath(courseId), query: { tab } }
    try {
      const { data } = await gradebookAPI.offerings()
      const offering = (data.items || []).find(item => String(item.id) === offeringId)
      if (!offering || !positiveRouteId(offering.course_id) || (courseId && String(offering.course_id) !== courseId)) return invalid()
      return { path: coursePath(offering.course_id), query: { tab, offering_id: offeringId } }
    } catch { return invalid() }
  }
}
