import { computed } from 'vue'

export function usePrimaryLinks(context) {
  const gradebookTarget = computed(() => {
    const offering = context.currentOffering.value
    if (offering?.course_id) return { path: `/teacher/courses/${offering.course_id}/manage`, query: { tab: 'grades', offering_id: offering.id } }
    return { path: '/teacher/grades' }
  })
  const primaryLinks = computed(() => [
    { to: '/teacher', label: '工作台', exact: true },
    { to: '/teacher/courses', label: '课程' },
    { to: '/teacher/assignments', label: '作业' },
    { to: '/teacher/experiments', label: '实验' },
    { to: '/teacher/exams', label: '考试' },
    { to: gradebookTarget.value, label: '成绩簿', keys: ['/teacher/courses/', '/teacher/grades'] },
  ])
  return primaryLinks
}
