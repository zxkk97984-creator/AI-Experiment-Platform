export const STUDENT_UNREAD_EVENT = 'student:notifications-unread'
export const WS_UNREAD_EVENT = 'ws:notifications-unread'

export function emitStudentUnreadCount(count) {
  if (typeof window === 'undefined') return
  const numeric = Math.max(0, Number(count || 0))
  window.dispatchEvent(new CustomEvent(STUDENT_UNREAD_EVENT, { detail: { count: numeric } }))
}

// Verified against S14, S27, S37 PNGs; S17 uses feedback sidebar, S19/S20 use contextual sidebars.
export const STUDENT_FULL_WIDTH_ROUTES = new Set([
  'StudentAssignmentDetail',
  'StudentExam',
  'StudentPracticeProblem',
])

export const STUDENT_COURSE_FILTER_ROUTES = new Set([
  'StudentAssignments',
  'StudentExperiments',
  'StudentExams',
])

export const STUDENT_PRIMARY_LINKS = [
  { key: 'home', to: '/student', label: '学习首页', exact: true },
  { key: 'courses', to: '/student/courses', label: '课程' },
  { key: 'assignments', to: '/student/assignments', label: '作业' },
  { key: 'experiments', to: '/student/experiments', label: '实验' },
  { key: 'exams', to: '/student/exams', label: '考试' },
]

export const STUDENT_PRACTICE_LINKS = [
  { to: '/student/practice', label: '练习题库', exact: true },
  { to: '/student/practice/mine', label: '我的记录' },
  { to: '/student/practice/leaderboard', label: '排行榜' },
]

export const STUDENT_FEEDBACK_LINK = {
  key: 'feedback',
  to: '/student/feedback',
  label: '学习反馈',
}

export const STUDENT_MOBILE_LINKS = [
  ...STUDENT_PRIMARY_LINKS,
  { key: 'practice', to: '/student/practice', label: '自主练习' },
  STUDENT_FEEDBACK_LINK,
  { key: 'notifications', to: '/student/notifications', label: '通知中心' },
]

export const STUDENT_SECTION_SWITCHER = [
  { key: 'default', label: '课程学习', to: '/student' },
  { key: 'practice', label: '自主练习', to: '/student/practice' },
  { key: 'feedback', label: '学习反馈', to: '/student/feedback' },
  { key: 'account', label: '个人中心', to: '/account/profile' },
]

export function isStudentNavActive(key, route) {
  const path = route?.path || ''
  if (key === 'home') return path === '/student'
  if (key === 'courses') {
    return (path.startsWith('/student/courses') && !path.includes('/notebook/'))
      || path.startsWith('/student/materials')
      || path.startsWith('/student/gradebook')
      || path.startsWith('/student/offerings')
  }
  if (key === 'assignments') return path === '/student/assignments' || path.startsWith('/student/assignments/')
  if (key === 'experiments') {
    return path === '/student/experiments'
      || path.startsWith('/student/experiments/')
      || (path.startsWith('/student/courses/') && path.includes('/notebook/'))
  }
  if (key === 'exams') return path === '/student/exams' || path.startsWith('/student/exams/')
  if (key === 'practice') return path === '/student/practice' || path.startsWith('/student/practice/')
  if (key === 'feedback') {
    return path.startsWith('/student/feedback')
      || path.startsWith('/student/notifications')
      || path.startsWith('/student/submissions')
      || path.startsWith('/student/history')
  }
  if (key === 'notifications') return path.startsWith('/student/notifications')
  return false
}

export function isStudentPracticeLinkActive(link, route) {
  const path = route?.path || ''
  if (link.exact) return path === link.to || path.startsWith('/student/practice/problems/')
  if (link.to === '/student/practice/mine') {
    return path === '/student/practice/mine' || path.startsWith('/student/practice/submissions/')
  }
  return path === link.to || path.startsWith(`${link.to}/`)
}

export function resolveStudentSidebarMode(route, explicitMode = '') {
  if (explicitMode) return explicitMode
  const path = route?.path || ''
  if (path.startsWith('/account/')) return 'account'
  if (path.startsWith('/student/practice')) return 'practice'
  if (
    path.startsWith('/student/feedback')
    || path.startsWith('/student/notifications')
    || path.startsWith('/student/submissions')
    || path.startsWith('/student/history')
  ) {
    return 'feedback'
  }
  return 'default'
}

const MOBILE_TITLES = {
  StudentHome: '学习首页',
  StudentCourses: '我的课程',
  StudentCourseDetail: '课程详情',
  StudentLesson: '课时学习',
  StudentAssignments: '我的作业',
  StudentAssignmentDetail: '作业作答',
  StudentSubmission: '提交结果',
  StudentExams: '考试中心',
  StudentExam: '考试作答',
  StudentExperiments: '我的实验',
  StudentExperimentDetail: '实验作答',
  StudentNotebook: '课时实验',
  StudentPractice: '练习题库',
  StudentPracticeMine: '我的记录',
  StudentPracticeLeaderboard: '排行榜',
  StudentPracticeProblem: '练习作答',
  StudentPracticeSubmission: '练习反馈',
  StudentFeedback: '学习反馈',
  StudentNotifications: '通知中心',
  StudentHistoryDetail: '往期提交',
  Profile: '个人中心',
  ChangePassword: '账号安全',
}

export function resolveStudentMobileTitle(route, explicitTitle = '') {
  if (explicitTitle) return explicitTitle
  return MOBILE_TITLES[route?.name] || '学习首页'
}
