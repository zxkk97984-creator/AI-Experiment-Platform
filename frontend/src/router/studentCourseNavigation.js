import { gradebookAPI } from '../api/gradebook.js'
import { positiveRouteId } from '../utils/taskEditorNavigation.js'

export function legacyCourseRedirect(tab) {
  return async (to) => {
    const courseId = positiveRouteId(to.query.course_id)
    const offeringId = positiveRouteId(to.query.offering_id)
    const invalid = () => ({ path: '/student/courses', query: { notice: 'invalid-course-context' } })
    if ((to.query.course_id != null && !courseId) || (to.query.offering_id != null && !offeringId)) return invalid()
    if (!courseId && !offeringId) return '/student/courses'
    if (!offeringId) return { path: `/student/courses/${courseId}`, query: { tab } }
    try {
      const { data } = await gradebookAPI.offerings()
      const offering = (data.items || []).find(item => String(item.id) === offeringId)
      if (!offering || !positiveRouteId(offering.course_id) || (courseId && String(offering.course_id) !== courseId)) return invalid()
      return { path: `/student/courses/${offering.course_id}`, query: { tab, offering_id: offeringId } }
    } catch { return invalid() }
  }
}
