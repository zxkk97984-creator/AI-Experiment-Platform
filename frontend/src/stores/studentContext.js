import { computed, reactive, readonly } from 'vue'
import { academicsAPI } from '../api/academics.js'
import { announcementsAPI } from '../api/announcements.js'
import { dashboardAPI } from '../api/dashboard.js'
import { fetchAllPages } from '../utils/pagination.js'

// Student workspace context. Only non-sensitive identifiers are stored per user in sessionStorage.
const STORAGE_PREFIX = 'dai.student.context.v1:'

const state = reactive({
  ownerUserId: null,
  ready: false,
  loading: false,
  scopeLoading: false,
  failed: false,
  error: '',
  terms: [],
  termId: null,
  courseId: null,
  offeringId: null,
  hasExplicitSelection: false,
  allDashboard: null,
  dashboard: null,
})

let generation = 0
let scopeGeneration = 0
let loadPromise = null

function storageKey(userId) {
  return userId != null ? `${STORAGE_PREFIX}${userId}` : ''
}

function readSelection(userId) {
  const key = storageKey(userId)
  if (!key) return { termId: null, courseId: null, offeringId: null }
  try {
    const raw = JSON.parse(sessionStorage.getItem(key) || '{}')
    return {
      termId: Number.isInteger(raw.termId) ? raw.termId : null,
      courseId: Number.isInteger(raw.courseId) ? raw.courseId : null,
      offeringId: Number.isInteger(raw.offeringId) ? raw.offeringId : null,
    }
  } catch {
    return { termId: null, courseId: null, offeringId: null }
  }
}

function persistSelection() {
  const key = storageKey(state.ownerUserId)
  if (!key) return
  try {
    sessionStorage.setItem(key, JSON.stringify({
      termId: state.termId,
      courseId: state.courseId,
      offeringId: state.offeringId,
    }))
  } catch { /* context still lives in memory */ }
}

function removePersistedSelection(userId) {
  const key = storageKey(userId)
  if (!key) return
  try { sessionStorage.removeItem(key) } catch { /* optional */ }
}

function normalizeId(value) {
  if (value == null || value === '') return null
  const num = Number(value)
  return Number.isSafeInteger(num) && num > 0 ? num : null
}

function todayIsoDate() {
  const now = new Date()
  return [
    now.getFullYear(),
    String(now.getMonth() + 1).padStart(2, '0'),
    String(now.getDate()).padStart(2, '0'),
  ].join('-')
}

function resolveDefaultTerm(terms) {
  if (!terms.length) return null
  const today = todayIsoDate()
  const includesToday = term => (
    typeof term?.start_date === 'string'
    && typeof term?.end_date === 'string'
    && term.start_date <= today
    && today <= term.end_date
  )
  return terms.find(t => t.status === 'active' && includesToday(t))
    || terms.find(t => t.status === 'active')
    || terms.find(includesToday)
    || terms[0]
}

function offeringMatchesTerm(offering, term) {
  if (!term) return true
  const oid = normalizeId(offering?.academic_term_id ?? offering?.term_id)
  if (oid != null) return oid === term.id
  const name = String(offering?.term_name || '').trim()
  return !name || name === String(term.name || '').trim()
}

function courseMatchesTerm(course, term) {
  if (!term) return true
  const name = String(course?.academic_term || '').trim()
  return !name || name === String(term.name || '').trim()
}

function buildEntries(courses, term) {
  const entries = []
  for (const course of courses || []) {
    const offerings = Array.isArray(course.course_offerings) ? course.course_offerings : []
    if (offerings.length) {
      const matched = offerings.filter(o => offeringMatchesTerm(o, term))
      for (const offering of matched) {
        entries.push({
          key: `${course.id}:${offering.id}`,
          courseId: course.id,
          offeringId: offering.id,
          title: course.title,
          course,
          offering,
          teacherName: offering.teacher_name || '',
          className: offering.class_name || offering.name || '',
          code: offering.code || '',
          termId: normalizeId(offering.academic_term_id ?? offering.term_id),
          termName: offering.term_name || course.academic_term || '',
          readonly: Boolean(offering.read_only || offering.term_status === 'closed'),
          route: `${course.route || `/student/courses/${course.id}`}?offering_id=${offering.id}`,
          lastActivityAt: course.last_activity_at || null,
          pendingAssignmentCount: course.pending_assignment_count || 0,
          upcomingExamCount: course.upcoming_exam_count || 0,
        })
      }
    } else if (courseMatchesTerm(course, term)) {
      entries.push({
        key: `${course.id}:none`,
        courseId: course.id,
        offeringId: null,
        title: course.title,
        course,
        offering: null,
        teacherName: '',
        className: '',
        code: '',
        termId: null,
        termName: course.academic_term || '',
        readonly: false,
        route: course.route || `/student/courses/${course.id}`,
        lastActivityAt: course.last_activity_at || null,
        pendingAssignmentCount: course.pending_assignment_count || 0,
        upcomingExamCount: course.upcoming_exam_count || 0,
      })
    }
  }
  return entries
}

export function resetStudentContext() {
  const prevUserId = state.ownerUserId
  generation += 1
  scopeGeneration += 1
  loadPromise = null
  state.ownerUserId = null
  state.ready = false
  state.loading = false
  state.scopeLoading = false
  state.failed = false
  state.error = ''
  state.terms = []
  state.termId = null
  state.courseId = null
  state.offeringId = null
  state.hasExplicitSelection = false
  state.allDashboard = null
  state.dashboard = null
  removePersistedSelection(prevUserId)
}

export function useStudentContext() {
  const currentTerm = computed(() => state.terms.find(t => t.id === state.termId) || null)
  const courses = computed(() => state.allDashboard?.courses || [])
  const offerings = computed(() => buildEntries(courses.value, null))
  const visibleCourses = computed(() => buildEntries(courses.value, currentTerm.value))
  const currentEntry = computed(() => {
    if (state.courseId == null) return null
    return offerings.value.find(item => (
      item.courseId === state.courseId
      && (state.offeringId == null ? item.offeringId == null : item.offeringId === state.offeringId)
    )) || null
  })
  const currentCourse = computed(() => (
    state.courseId != null ? (courses.value.find(c => c.id === state.courseId) || null) : null
  ))
  const currentOffering = computed(() => currentEntry.value?.offering || null)
  const announcements = computed(() => (
    state.dashboard?.announcements ?? state.allDashboard?.announcements ?? []
  ))
  const continueLearning = computed(() => (
    state.dashboard?.continue_learning ?? state.allDashboard?.continue_learning ?? null
  ))

  // Preserve cross-course urgent exams/deadlines even when a single course/offering is selected.
  const urgentOtherCourseItems = computed(() => {
    const items = state.allDashboard?.priority_items || []
    return items.filter(item => {
      const isUrgent = (item.kind === 'exam' && (item.in_progress || item.urgency === 'urgent'))
        || item.urgency === 'urgent'
      if (!isUrgent) return false
      if (state.courseId == null) return false
      if (item.course_id !== state.courseId) return true
      if (state.offeringId != null && item.offering_id != null && item.offering_id !== state.offeringId) return true
      return false
    })
  })

  const activeOtherCourseExams = computed(() => (
    urgentOtherCourseItems.value.filter(item => item.kind === 'exam')
  ))

  function setOwner(userId) {
    const normalized = userId == null || userId === '' ? null : String(userId)
    if (state.ownerUserId === normalized) return
    if (state.ownerUserId !== null) {
      resetStudentContext()
    }
    state.ownerUserId = normalized
    if (normalized !== null) {
      const saved = readSelection(normalized)
      state.termId = saved.termId
      state.courseId = saved.courseId
      state.offeringId = saved.offeringId
      state.hasExplicitSelection = saved.courseId != null
    }
  }

  function validateSelectionAgainstData() {
    if (!state.terms.some(t => t.id === state.termId)) {
      state.termId = resolveDefaultTerm(state.terms)?.id ?? null
    }
    const allEntries = offerings.value
    if (state.courseId != null) {
      const exists = allEntries.some(item => (
        item.courseId === state.courseId
        && (state.offeringId == null || item.offeringId === state.offeringId)
      ))
      if (!exists) {
        state.courseId = null
        state.offeringId = null
        state.hasExplicitSelection = false
      } else if (state.offeringId != null) {
        const matched = allEntries.find(item => item.courseId === state.courseId && item.offeringId === state.offeringId)
        if (matched?.termId != null && state.terms.some(t => t.id === matched.termId)) {
          state.termId = matched.termId
        }
      }
    }
    persistSelection()
  }

  async function loadScope(courseId = state.courseId, offeringId = state.offeringId) {
    const cid = normalizeId(courseId)
    const oid = normalizeId(offeringId)
    const ticket = ++scopeGeneration
    const owner = state.ownerUserId
    state.error = ''
    if (cid == null && oid == null) {
      state.dashboard = state.allDashboard
      state.scopeLoading = false
      return state.allDashboard
    }
    state.dashboard = null
    state.scopeLoading = true
    try {
      const params = {}
      if (cid != null) params.course_id = cid
      if (oid != null) params.offering_id = oid
      const { data } = await dashboardAPI.student(params)
      if (ticket !== scopeGeneration || state.ownerUserId !== owner) return null
      state.dashboard = data
      return data
    } catch (error) {
      if (ticket === scopeGeneration && state.ownerUserId === owner) {
        state.dashboard = null
        state.error = error?.response?.data?.detail?.message || '切换课程范围失败'
      }
      return null
    } finally {
      if (ticket === scopeGeneration && state.ownerUserId === owner) {
        state.scopeLoading = false
      }
    }
  }

  async function load({ force = false, userId = undefined } = {}) {
    if (userId !== undefined) setOwner(userId)
    if (state.ready && !force) return state.allDashboard
    if (loadPromise && !force) return loadPromise
    const ticket = ++generation
    const owner = state.ownerUserId
    state.loading = true
    state.failed = false
    state.error = ''
    const request = Promise.allSettled([
      fetchAllPages(academicsAPI.listTerms),
      dashboardAPI.student(),
    ]).then(async ([termsResult, dashboardResult]) => {
      if (ticket !== generation || state.ownerUserId !== owner) return null
      if (termsResult.status === 'fulfilled') {
        state.terms = Array.isArray(termsResult.value) ? termsResult.value : []
      }
      if (dashboardResult.status === 'rejected') {
        throw dashboardResult.reason
      }
      state.allDashboard = dashboardResult.value?.data || null
      validateSelectionAgainstData()
      if (state.courseId != null) {
        await loadScope(state.courseId, state.offeringId)
      } else {
        state.dashboard = state.allDashboard
      }
      if (ticket !== generation || state.ownerUserId !== owner) return null
      state.ready = true
      return state.allDashboard
    }).catch(error => {
      if (ticket === generation && state.ownerUserId === owner) {
        state.failed = true
        state.error = error?.response?.data?.detail?.message || '课程上下文加载失败，请稍后重试。'
      }
      return null
    }).finally(() => {
      if (ticket === generation && state.ownerUserId === owner) {
        state.loading = false
        loadPromise = null
      }
    })
    loadPromise = request
    return request
  }

  function setTerm(id) {
    const next = normalizeId(id)
    if (state.termId === next) return
    state.termId = next
    const term = state.terms.find(t => t.id === next) || null
    const inTerm = buildEntries(courses.value, term)
    const stillValid = state.courseId != null && inTerm.some(item => (
      item.courseId === state.courseId
      && (state.offeringId == null || item.offeringId === state.offeringId)
    ))
    if (!stillValid) {
      state.courseId = null
      state.offeringId = null
      state.hasExplicitSelection = false
      state.dashboard = state.allDashboard
    }
    persistSelection()
  }

  function selectCourse(courseId, offeringId = null, { fetchScope = true } = {}) {
    const cid = normalizeId(courseId)
    const oid = normalizeId(offeringId)
    const changed = state.courseId !== cid || state.offeringId !== oid
    state.courseId = cid
    state.offeringId = oid
    state.hasExplicitSelection = cid != null
    if (oid != null) {
      const matched = offerings.value.find(item => item.courseId === cid && item.offeringId === oid)
      if (matched?.termId != null && state.terms.some(t => t.id === matched.termId)) {
        state.termId = matched.termId
      }
    }
    persistSelection()
    if (changed && fetchScope) return loadScope(cid, oid)
    return Promise.resolve(state.dashboard)
  }

  function clearCourseSelection() {
    state.courseId = null
    state.offeringId = null
    state.hasExplicitSelection = false
    scopeGeneration += 1
    state.scopeLoading = false
    state.dashboard = state.allDashboard
    persistSelection()
  }

  function syncFromRoute(route) {
    if (!route) return
    const queryCourse = normalizeId(route.query?.course_id)
    const queryOffering = normalizeId(route.query?.offering_id)
    const paramCourse = route.path?.startsWith('/student/courses/') ? normalizeId(route.params?.id) : null
    const targetCourse = paramCourse ?? queryCourse
    if (targetCourse != null) {
      selectCourse(targetCourse, queryOffering, { fetchScope: state.ready })
    }
  }

  function patchAnnouncementRead(id, isRead = true) {
    const apply = payload => {
      if (!payload || !Array.isArray(payload.announcements)) return payload
      let delta = 0
      const next = payload.announcements.map(item => {
        if (item.id !== id) return item
        if (!item.is_read && isRead) delta = -1
        else if (item.is_read && !isRead) delta = 1
        return { ...item, is_read: isRead }
      })
      return {
        ...payload,
        announcements: next,
        summary: payload.summary ? {
          ...payload.summary,
          unread_announcement_count: Math.max(0, (payload.summary.unread_announcement_count || 0) + delta),
        } : payload.summary,
      }
    }
    state.dashboard = apply(state.dashboard)
    if (state.allDashboard !== state.dashboard) {
      state.allDashboard = apply(state.allDashboard)
    }
  }

  async function markAnnouncementRead(notice) {
    if (!notice || notice.is_read) return true
    patchAnnouncementRead(notice.id, true)
    try {
      await announcementsAPI.markRead(notice.id)
      return true
    } catch {
      patchAnnouncementRead(notice.id, false)
      return false
    }
  }

  return {
    state: readonly(state),
    currentTerm,
    courses,
    offerings,
    visibleCourses,
    currentEntry,
    currentCourse,
    currentOffering,
    announcements,
    continueLearning,
    urgentOtherCourseItems,
    activeOtherCourseExams,
    setOwner,
    load,
    loadScope,
    setTerm,
    selectCourse,
    clearCourseSelection,
    syncFromRoute,
    markAnnouncementRead,
    reset: resetStudentContext,
  }
}
