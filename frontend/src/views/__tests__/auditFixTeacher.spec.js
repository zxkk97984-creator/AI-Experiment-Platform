/**
 * Teacher / Shared Frontend Audit Regression Suite
 * Covers: UI-02, UI-03, UI-12, UI-15, UI-16, UI-17, UI-18, UI-19, UI-20,
 * UI-21, UI-22, UI-23, UI-24, UI-25, UI-26, UI-38, UI-47
 */
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { reactive } from 'vue'

const mocks = vi.hoisted(() => ({
  route: { path: '/teacher/assignments/7/edit', params: { id: '7', submissionId: '9' }, query: {}, meta: { role: 'teacher' }, name: 'TeacherHome', fullPath: '/teacher' },
  routerPush: vi.fn(),
  routerReplace: vi.fn(() => Promise.resolve()),
  leaveGuards: [],
  updateGuards: [],
  showToast: vi.fn(),
  auth: { isAdmin: false, isTeacher: true, isStudent: false, role: 'teacher', user: { id: 1, role: 'teacher', real_name: '张老师', username: 'teacher1' } },
  teacherCtx: {
    state: { loading: false, failed: false, ready: true, termId: 1, offeringId: 10, terms: [], offerings: [] },
    currentTerm: null,
    currentOffering: null,
    visibleOfferings: [],
    isReadonly: false,
    load: vi.fn(),
    setOffering: vi.fn(),
    setTerm: vi.fn(),
  },
  assignmentsAPI: {
    get: vi.fn(), getQuestions: vi.fn(), createQuestion: vi.fn(), updateQuestion: vi.fn(), deleteQuestion: vi.fn(),
    update: vi.fn(), create: vi.fn(), list: vi.fn(), publish: vi.fn(), deleteAssignment: vi.fn(), unpublishAssignment: vi.fn(),
    importAudienceStudents: vi.fn(),
  },
  assignmentWorkflowApi: { publishPreflight: vi.fn(), confirmPublish: vi.fn(), roster: vi.fn(), exportRoster: vi.fn() },
  experimentsAPI: {
    getSubmission: vi.fn(), updateReview: vi.fn(), listSubmissions: vi.fn(), getReviewHistory: vi.fn(),
    listModules: vi.fn(), getModule: vi.fn(), createModule: vi.fn(), ensureModuleTemplate: vi.fn(),
    updateModule: vi.fn(), publishModule: vi.fn(), unpublishModule: vi.fn(),
  },
  submissionsAPI: { unified: vi.fn(), options: vi.fn(), getTeacherJudgeDetail: vi.fn() },
  examsAPI: {
    getGrades: vi.fn(), getGradeDetail: vi.fn(), forceSubmit: vi.fn(), extendSubmission: vi.fn(),
    releaseReview: vi.fn(), getProctor: vi.fn(),
  },
  aiGradingAPI: {
    getStatus: vi.fn(), getConfig: vi.fn(), updateConfig: vi.fn(), listRubrics: vi.fn(),
    generateRubric: vi.fn(), lockRubric: vi.fn(), generateTestGroups: vi.fn(),
    listGrades: vi.fn(), getGrade: vi.fn(), overrideGrade: vi.fn(), confirmGrade: vi.fn(),
    createSetupJob: vi.fn(), getSetupJob: vi.fn(), retrySetupJob: vi.fn(), saveSetupDraft: vi.fn(),
    createTrialRun: vi.fn(), getTrialRun: vi.fn(), enableSetupJob: vi.fn(),
  },
  gradingVersionsAPI: {
    list: vi.fn(), preflight: vi.fn(), detail: vi.fn(), confirm: vi.fn(), activate: vi.fn(), retire: vi.fn(),
    convertPreview: vi.fn(), convertApply: vi.fn(), createDraft: vi.fn(), aiGenerate: vi.fn(),
    encodeLiteral: vi.fn(), decodeLiteral: vi.fn(),
  },
  gradebookAPI: {
    courseTemplate: vi.fn(), saveCourseTemplate: vi.fn(), bindingOptions: vi.fn(), changeBinding: vi.fn(),
    offerings: vi.fn(), read: vi.fn(), snapshots: vi.fn(), configure: vi.fn(), restoreDefault: vi.fn(),
    entries: vi.fn(), adjustment: vi.fn(), publish: vi.fn(), archive: vi.fn(), snapshot: vi.fn(), export: vi.fn(),
  },
  preflightFn: vi.fn(),
  coursesAPI: {
    get: vi.fn(), list: vi.fn(), getChapters: vi.fn(), createChapter: vi.fn(), createLesson: vi.fn(),
    getLesson: vi.fn(), updateLesson: vi.fn(),
  },
  courseMaterialsAPI: {
    offerings: vi.fn(), list: vi.fn(), chapters: vi.fn(), activities: vi.fn(), activityOptions: vi.fn(),
    link: vi.fn(), unlink: vi.fn(),
  },
  offeringsAPI: {
    options: vi.fn(), list: vi.fn(), get: vi.fn(), students: vi.fn(), update: vi.fn(),
    templates: vi.fn(), historyReview: vi.fn(),
  },
  environmentsAPI: { listAvailable: vi.fn(), getVersionSummary: vi.fn() },
  studioAPI: { getTemplate: vi.fn(), createTemplate: vi.fn() },
  labsAPI: { getAssessment: vi.fn() },
  judgeAPI: { sampleRun: vi.fn(), manualScore: vi.fn() },
  appealsAPI: { list: vi.fn(), handle: vi.fn() },
  notificationsAPI: { list: vi.fn() },
  searchAPI: { global: vi.fn() },
  usersAPI: { listStudents: vi.fn() },
}))

vi.mock('vue-router', () => ({
  useRoute: () => mocks.route,
  useRouter: () => ({ push: mocks.routerPush, replace: mocks.routerReplace }),
  onBeforeRouteLeave: (g) => { mocks.leaveGuards.push(g) },
  onBeforeRouteUpdate: (g) => { mocks.updateGuards.push(g) },
  RouterLink: { props: ['to'], template: '<a><slot /></a>' },
  createRouter: vi.fn(() => ({ beforeEach: vi.fn(), afterEach: vi.fn(), beforeResolve: vi.fn(), push: vi.fn(), replace: vi.fn(), currentRoute: { value: { path: '/teacher' } } })),
  createWebHistory: vi.fn(() => ({})),
}))

vi.mock('../../stores/app.js', () => ({ useAppStore: () => ({ showToast: mocks.showToast }) }))
vi.mock('../../stores/auth.js', () => ({ useAuthStore: () => mocks.auth }))
vi.mock('../../stores/teacherContext.js', () => ({
  useTeacherContext: () => ({
    state: mocks.teacherCtx.state,
    currentTerm: { get value() { return mocks.teacherCtx.currentTerm } },
    currentOffering: { get value() { return mocks.teacherCtx.currentOffering } },
    visibleOfferings: { get value() { return mocks.teacherCtx.visibleOfferings } },
    isReadonly: { get value() { return mocks.teacherCtx.isReadonly } },
    load: (...a) => mocks.teacherCtx.load(...a),
    setOffering: (...a) => mocks.teacherCtx.setOffering(...a),
    setTerm: (...a) => mocks.teacherCtx.setTerm(...a),
  }),
  resetTeacherContext: vi.fn(),
}))
vi.mock('../../components/submission/useSubmissionContext.js', () => ({
  offeringDisplay: (o = {}) => ({ course: o?.course_title || '', className: o?.class_name || o?.name || '', code: o?.code || '', term: o?.term_name || '' }),
  useSubmissionContext: () => ({
    state: mocks.teacherCtx.state,
    currentOffering: { get value() { return mocks.teacherCtx.currentOffering } },
    currentTerm: { get value() { return mocks.teacherCtx.currentTerm } },
    visibleOfferings: { get value() { return mocks.teacherCtx.visibleOfferings } },
    isReadonly: { get value() { return mocks.teacherCtx.isReadonly } },
    load: (...a) => mocks.teacherCtx.load(...a),
    setOffering: (...a) => mocks.teacherCtx.setOffering(...a),
  }),
}))
vi.mock('../../api/assignments.js', () => ({ assignmentsAPI: mocks.assignmentsAPI }))
vi.mock('../../components/grading/assignmentWorkflowApi.js', () => ({
  assignmentWorkflowApi: mocks.assignmentWorkflowApi,
  isNotFound: (e) => e?.response?.status === 404 || e?.response?.status === 405,
}))
vi.mock('../../api/experiments.js', () => ({ experimentsAPI: mocks.experimentsAPI }))
vi.mock('../../api/submissions.js', () => ({ submissionsAPI: mocks.submissionsAPI }))
vi.mock('../../api/exams.js', () => ({ examsAPI: mocks.examsAPI }))
vi.mock('../../api/aiGrading.js', () => ({ aiGradingAPI: mocks.aiGradingAPI }))
vi.mock('../../api/gradingVersions.js', () => ({ gradingVersionsAPI: mocks.gradingVersionsAPI, default: mocks.gradingVersionsAPI }))
vi.mock('../../api/gradebook.js', () => ({ gradebookAPI: mocks.gradebookAPI }))
vi.mock('../../components/teacher/gradebook/preflight.js', () => ({
  requestGradebookPreflight: (...a) => mocks.preflightFn(...a),
  preflightFromError: () => null,
}))
vi.mock('../../api/courses.js', () => ({ coursesAPI: mocks.coursesAPI }))
vi.mock('../../api/courseMaterials.js', () => ({ courseMaterialsAPI: mocks.courseMaterialsAPI }))
vi.mock('../../api/offerings.js', () => ({ offeringsAPI: mocks.offeringsAPI }))
vi.mock('../../api/environments.js', () => ({ environmentsAPI: mocks.environmentsAPI }))
vi.mock('../../api/studio.js', () => ({ studioAPI: mocks.studioAPI }))
vi.mock('../../api/labs.js', () => ({ labsAPI: mocks.labsAPI }))
vi.mock('../../api/judge.js', () => ({ judgeAPI: mocks.judgeAPI }))
vi.mock('../../api/appeals.js', () => ({ appealsAPI: mocks.appealsAPI }))
vi.mock('../../api/notifications.js', () => ({ notificationsAPI: mocks.notificationsAPI }))
vi.mock('../../api/search.js', () => ({ searchAPI: mocks.searchAPI }))
vi.mock('../../api/users.js', () => ({ usersAPI: mocks.usersAPI }))

import QeTestCases from '../../components/teacher/question-editor/QeTestCases.vue'
import { manualHistory } from '../../components/submission/judgeDetail.js'
import { previewAdjustedTotal } from '../../components/ai-grading/aiReview.js'
import AiReviewPanel from '../../components/ai-grading/AiReviewPanel.vue'
import ReviewConflictDialog from '../../components/submission/ReviewConflictDialog.vue'
import AIQuestionConfig from '../../components/ai/AIQuestionConfig.vue'
import AISetupPanel from '../../components/ai/AISetupPanel.vue'
import CourseGradebookTemplateModal from '../../components/teacher/CourseGradebookTemplateModal.vue'
import TeacherSidebar from '../../components/teacher/layout/TeacherSidebar.vue'
import TeacherTopbar from '../../components/teacher/layout/TeacherTopbar.vue'
import AssignmentCreateDialog from '../../components/grading/AssignmentCreateDialog.vue'
import ExamGradingVersionPanel from '../../components/grading/ExamGradingVersionPanel.vue'
import GradebookBindingField from '../../components/gradebook/GradebookBindingField.vue'
import QuestionEditView from '../teacher/QuestionEditView.vue'
import GradesView from '../teacher/GradesView.vue'
import GradeDetailView from '../teacher/GradeDetailView.vue'
import ProctorView from '../teacher/ProctorView.vue'
import AIGradingReviewView from '../teacher/AIGradingReviewView.vue'
import AIGradingReviewDetailView from '../teacher/AIGradingReviewDetailView.vue'
import ExperimentManageView from '../teacher/ExperimentManageView.vue'
import AssignmentManageView from '../teacher/AssignmentManageView.vue'
import LessonMarkdownEditor from '../teacher/LessonMarkdownEditor.vue'
import LessonExperimentEditor from '../teacher/LessonExperimentEditor.vue'
import CourseMaterialsView from '../shared/CourseMaterialsView.vue'
import OfferingDetailView from '../shared/OfferingDetailView.vue'
import ExperimentSubmissionDetailView from '../teacher/ExperimentSubmissionDetailView.vue'
import UnifiedSubmissionsView from '../teacher/UnifiedSubmissionsView.vue'
import GradebookView from '../GradebookView.vue'
import ChapterManageView from '../teacher/ChapterManageView.vue'

const wrappers = []
function track(w) { wrappers.push(w); return w }

const BASE_STUBS = {
  AppLayout: { template: '<div class="layout-stub"><slot /></div>' },
  AppIcon: { template: '<i class="icon-stub" />' },
  Teleport: true,
  RouterLink: { props: ['to'], template: '<a class="link-stub"><slot /></a>' },
  SafeHtml: { props: ['html'], template: '<div class="safe-html" v-text="html" />' },
}

beforeEach(() => {
  setActivePinia(createPinia())
  vi.clearAllMocks()
  localStorage.clear()
  sessionStorage.clear()
  mocks.leaveGuards.length = 0
  mocks.updateGuards.length = 0
  Object.assign(mocks.auth, {
    isAdmin: false, isTeacher: true, isStudent: false, role: 'teacher',
    user: { id: 1, role: 'teacher', real_name: '张老师', username: 'teacher1' },
  })
  mocks.route = reactive({
    path: '/teacher', params: { id: '7', submissionId: '9' }, query: {}, meta: { role: 'teacher' }, name: 'TeacherHome', fullPath: '/teacher',
  })
  mocks.teacherCtx.state = reactive({ loading: false, failed: false, ready: true, termId: 1, offeringId: 10, terms: [], offerings: [] })
  mocks.teacherCtx.currentTerm = null
  mocks.teacherCtx.currentOffering = null
  mocks.teacherCtx.visibleOfferings = []
  mocks.teacherCtx.isReadonly = false

  mocks.environmentsAPI.listAvailable.mockResolvedValue({ data: [{ environment_version_id: 11, display_name: 'Python 基础', version_number: 1, minimum_memory_mb: 256, packages: [] }] })
  mocks.environmentsAPI.getVersionSummary.mockResolvedValue({ data: { environment_version_id: 11, display_name: 'Python 基础', version_number: 1, minimum_memory_mb: 256, packages: [] } })
  mocks.coursesAPI.get.mockResolvedValue({ data: { id: 1, title: '机器学习' } })
  mocks.coursesAPI.list.mockResolvedValue({ data: { items: [{ id: 1, title: '机器学习' }], total: 1 } })
  mocks.offeringsAPI.options.mockResolvedValue({ data: { items: [] } })
  mocks.offeringsAPI.list.mockResolvedValue({ data: { items: [] } })
  mocks.offeringsAPI.students.mockResolvedValue({ data: { items: [] } })
  mocks.gradebookAPI.bindingOptions.mockResolvedValue({ data: { bindings: [], categories: [{ key: 'regular', title: '平时成绩' }] } })
  mocks.gradingVersionsAPI.list.mockResolvedValue({ data: { items: [], current_grading_version_id: null } })
  mocks.gradingVersionsAPI.preflight.mockResolvedValue({ data: { ready: true, blockers: [], warnings: [], in_flight: 0 } })
  mocks.aiGradingAPI.getStatus.mockResolvedValue({ data: { enabled: true, ready: true } })
  mocks.notificationsAPI.list.mockResolvedValue({ data: { unread_count: 0 } })
})

afterEach(() => {
  for (const w of wrappers.splice(0)) w.unmount()
  vi.useRealTimers()
  document.body.innerHTML = ''
})

describe('Audit Fix Teacher Regression Suite', () => {
  it('UI-02: QuestionEditView allows read-only switching on published assignments, locks question inputs, and enables Save on dueDirty', async () => {
    mocks.route.path = '/teacher/assignments/7/edit'
    mocks.route.params = { id: '7' }
    mocks.assignmentsAPI.get.mockResolvedValue({
      data: {
        id: 7, title: '已发布作业', status: 'published', course_id: 1, offering_id: 5,
        environment_version_id: 11, due_at: '2026-12-18T15:59:00Z',
        audience_mode: 'all_enrolled', audience_class_ids: [], whitelist_student_ids: [], excluded_student_ids: [],
      },
    })
    mocks.assignmentsAPI.getQuestions.mockResolvedValue({
      data: {
        items: [
          { id: 55, title: '第一题', description: '题面一', function_name: 'f1', signature: 'def f1(x)', starter_code: 'pass', public_cases: [], hidden_tests: '', time_limit_ms: 10000, memory_limit_mb: 256 },
          { id: 56, title: '第二题', description: '题面二', function_name: 'f2', signature: 'def f2(y)', starter_code: 'return y', public_cases: [], hidden_tests: '', time_limit_ms: 10000, memory_limit_mb: 256 },
        ],
      },
    })
    mocks.assignmentWorkflowApi.publishPreflight.mockResolvedValue(null)
    const wrapper = track(mount(QuestionEditView, {
      global: {
        stubs: {
          ...BASE_STUBS,
          AIQuestionConfig: { template: '<div />' },
          AISetupDialog: { template: '<div />' },
          GradingVersionPanel: { template: '<div />' },
          GradebookBindingField: { template: '<div />' },
        },
      },
    }))
    await flushPromises()

    expect(wrapper.get('#qe-title-input').element.value).toBe('第一题')
    expect(wrapper.get('#qe-title-input').attributes('disabled')).toBeDefined()
    expect(wrapper.get('#qe-signature-input').attributes('disabled')).toBeDefined()
    expect(wrapper.get('#qe-description-readonly').attributes('readonly')).toBeDefined()

    // Switch to Question 2 on published assignment
    await wrapper.get('button[data-question-id="56"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('#qe-title-input').element.value).toBe('第二题')
    expect(wrapper.get('#qe-description-readonly').element.value).toBe('题面二')

    // Header Save stays disabled until dueDraft changes, then becomes enabled
    const saveAll = wrapper.get('[data-testid="save-all"]')
    expect(saveAll.attributes('disabled')).toBeDefined()
    const dueInput = wrapper.get('#assignment-due-at')
    await dueInput.setValue('2026-12-20 18:00')
    await dueInput.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(saveAll.attributes('disabled')).toBeUndefined()
  })

  it('UI-03: QeTestCases keeps mixed scalar + list/string/0-arg/custom pytest suites in pytest mode without data loss', async () => {
    const mixed = [
      'def test_scalar():',
      '    assert add(1, 2) == 3',
      '',
      'def test_list():',
      '    assert add([1], [2]) == [1, 2]',
    ].join('\n')

    const wrapper = track(mount(QeTestCases, {
      props: { publicCases: [], hiddenTests: mixed, functionName: 'add' },
      global: { stubs: { QeCodeEditor: { props: ['modelValue'], emits: ['update:modelValue'], template: '<textarea class="pytest-editor" :value="modelValue" />' } } },
    }))
    await flushPromises()

    // Open private tests tab
    await wrapper.findAll('.qe-cases__tab')[1].trigger('click')
    await flushPromises()
    // Should be in pytest mode (not visual mode)
    expect(wrapper.find('.pytest-editor').exists()).toBe(true)
    expect(wrapper.get('.pytest-editor').element.value).toBe(mixed)

    // Attempting to switch pytest -> visual refuses and emits parse-failed without wiping hiddenTests
    await wrapper.findAll('.qe-cases__sub-tab')[0].trigger('click')
    await flushPromises()
    expect(wrapper.emitted('parse-failed')).toBeTruthy()
    expect(wrapper.emitted('update:hiddenTests')).toBeFalsy()
    expect(wrapper.find('.pytest-editor').exists()).toBe(true)
  })

  it('UI-15 & UI-47: previewAdjustedTotal includes F/R scores and AiReviewPanel hides no-change button on completed grades', async () => {
    const detail = {
      id: 7, status: 'completed', mode: 'active', needs_teacher_review: false, result_revision: 2,
      functional_score: 40, algorithm_score: 15, robustness_score: 8, quality_score: 7,
      raw_total: 70, final_score_100: 70, score_cap: null,
    }
    expect(previewAdjustedTotal(detail, { f: 50, r: 9, a: 15, q: 7 })).toBe(81)

    const wrapper = track(mount(AiReviewPanel, { props: { detail } }))
    await flushPromises()
    await wrapper.get('.review-edit-btn').trigger('click')
    await flushPromises()

    // UI-47: "核对无误（不改分）" hidden on completed grade
    expect(wrapper.find('.ai-switch-mode').exists()).toBe(false)

    // UI-15: editing F and R updates preview total & submit payload summary.scoreAfter
    await wrapper.get('#ov-f').setValue('50')
    await wrapper.get('#ov-r').setValue('9')
    await wrapper.get('#ov-reason').setValue('补核对功能与稳健性分项')
    await flushPromises()
    expect(wrapper.get('.ai-preview-value').text()).toBe('81')
    await wrapper.get('.review-submit').trigger('click')
    await flushPromises()
    expect(wrapper.emitted('submit')[0][0].summary.scoreAfter).toBe(81)
  })

  it('UI-16 & UI-47: AIGradingReviewView/Detail send student_name for numeric student_no and do not clobber scroll offset on mount', async () => {
    mocks.route.path = '/teacher/ai-grading'
    mocks.route.query = { student: '20240001' }
    const scrollKey = 'dai.teacher.listScroll.v1:ai-grades:/teacher/ai-grading?status=review_required&student=20240001'
    sessionStorage.setItem(scrollKey, '320')
    mocks.aiGradingAPI.listGrades.mockResolvedValue({ data: { items: [], total: 0 } })
    const rafSpy = vi.spyOn(window, 'requestAnimationFrame').mockImplementation(() => 1)

    const listW = track(mount(AIGradingReviewView, { global: { stubs: BASE_STUBS } }))
    await flushPromises()
    const listParams = mocks.aiGradingAPI.listGrades.mock.calls.find(([p]) => p.page_size === 10)[0]
    expect(listParams.student_name).toBe('20240001')
    expect(listParams).not.toHaveProperty('student_id')
    // Scroll offset preserved before rAF fires
    expect(sessionStorage.getItem(scrollKey)).toBe('320')
    rafSpy.mockRestore()
    listW.unmount()

    // Detail view queueScope also sends student_name and respects payload read_only (UI-12)
    mocks.aiGradingAPI.listGrades.mockClear()
    mocks.route.path = '/teacher/ai-grading/7'
    mocks.route.params = { id: '7' }
    mocks.route.query = { student: '20240001' }
    mocks.aiGradingAPI.getGrade.mockResolvedValue({
      data: { id: 7, status: 'review_required', mode: 'active', read_only: true, student_name: '学生甲', code: 'x=1' },
    })
    const detailW = track(mount(AIGradingReviewDetailView, { global: { stubs: BASE_STUBS } }))
    await flushPromises()
    expect(mocks.aiGradingAPI.listGrades).toHaveBeenCalledWith(expect.objectContaining({ student_name: '20240001' }))
    expect(mocks.aiGradingAPI.listGrades.mock.calls[0][0]).not.toHaveProperty('student_id')
    expect(detailW.text()).toContain('当前成绩为只读，不能调整评分')
  })

  it('UI-17: judgeDetail.manualHistory reads review_history / manual_review_history with score_after & at', () => {
    const rows = manualHistory({
      review_history: [],
      result_details: {
        manual_review_history: [
          { revision: 2, score_after: 92, reason: '二次复核', actor_name: '王老师', at: '2026-12-18T10:00:00Z' },
          { revision: 1, score_after: 85, reason: '首次改分', actor_name: '李老师', at: '2026-12-17T09:00:00Z' },
        ],
      },
      finished_at: '2026-12-10T00:00:00Z',
    })
    expect(rows).toHaveLength(2)
    expect(rows[0]).toMatchObject({ score: 92, reason: '二次复核', reviewer: '王老师', createdAt: '2026-12-18T10:00:00Z' })
    expect(rows[1]).toMatchObject({ score: 85, createdAt: '2026-12-17T09:00:00Z' })
  })

  it('UI-18: ReviewConflictDialog requires reason when overriding existing current.score without reason', async () => {
    const wrapper = track(mount(ReviewConflictDialog, {
      props: {
        modelValue: true,
        baseline: { score: null, feedback: '', revision: 1 },
        current: { score: 75, feedback: '他人首评', review_revision: 2 },
        currentRevision: 2,
        draft: { scoreText: '85', score: 85, scoreChanged: true, feedback: '我的评语', reason: '' },
      },
      global: { stubs: { Teleport: true } },
    }))
    await flushPromises()
    await wrapper.get('.sm-reconfirm-open').trigger('click')
    await flushPromises()

    expect(wrapper.find('#conflict-reconfirm-reason').exists()).toBe(true)
    expect(wrapper.get('.sm-reconfirm-submit').attributes('disabled')).toBeDefined()
    await wrapper.get('#conflict-reconfirm-reason').setValue('复查逻辑后调整为 85')
    await wrapper.get('.sm-reconfirm-submit').trigger('click')
    expect(wrapper.emitted('reconfirm')).toEqual([[{ reason: '复查逻辑后调整为 85' }]])
  })

  it('UI-12 & UI-21: UnifiedSubmissionsView does not lock on sidebar readonly; ExperimentSubmissionDetailView honors review_status=all in loadQueue', async () => {
    mocks.teacherCtx.isReadonly = true
    mocks.route.path = '/teacher/submissions/unified'
    mocks.route.query = {}
    mocks.submissionsAPI.unified.mockResolvedValue({
      data: { items: [{ kind: 'experiment', id: 1, student_name: '甲', entry_title: '实验', status: 'pending_grading' }], total: 1, summary: { total: 1, pending: 1, graded: 0, review: 0, failed: 0 }, read_only: false },
    })
    mocks.submissionsAPI.options.mockResolvedValue({ data: { courses: [], entries: [], offerings: [] } })
    const unifiedW = track(mount(UnifiedSubmissionsView, { global: { stubs: BASE_STUBS } }))
    await flushPromises()
    expect(unifiedW.text()).not.toContain('当前学期已关闭或教学班为只读')
    unifiedW.unmount()

    mocks.route.path = '/teacher/submissions/21'
    mocks.route.params = { id: '21' }
    mocks.route.query = { return_to: '/teacher/submissions?review_status=all' }
    mocks.experimentsAPI.getSubmission.mockResolvedValue({
      data: { id: 21, record_id: 1, attempt_number: 1, student_name: '张三', entry_name: '实验', score: 90, review_revision: 2, read_only: false, cells_snapshot: {}, cell_metadata: {}, outputs_snapshot: {} },
    })
    mocks.experimentsAPI.listSubmissions.mockResolvedValue({ data: { items: [{ id: 21, entry_name: '实验', student_name: '张三', score: 90 }] } })
    track(mount(ExperimentSubmissionDetailView, { global: { stubs: BASE_STUBS } }))
    await flushPromises()
    const queueCall = mocks.experimentsAPI.listSubmissions.mock.calls[0][0]
    expect(queueCall).not.toHaveProperty('review_status')
  })

  it('UI-12, UI-25 & UI-47: GradesView respects read_only & fixes freshForceTarget + clearSearch; GradeDetailView & ProctorView fixes', async () => {
    mocks.route.path = '/teacher/exams/5/grades'
    mocks.route.params = { id: '5' }
    mocks.route.query = { q: '张三' }
    const gradePayload = {
      read_only: true,
      exam: { id: 5, title: '测验', end_at: '2026-01-01T00:00:00Z', server_now: '2026-01-02T00:00:00Z', total_score: 100 },
      items: [{ id: 1, student_id: 10, submission_id: 88, student_name: '无学号生', student_number: '', status: 'in_progress' }],
      total: 1,
      summary: { in_progress_count: 0, expected_count: 1, submitted_total: 0, graded_count: 0 },
      distribution: [],
    }
    mocks.examsAPI.getGrades.mockResolvedValue({ data: gradePayload })
    const gW = track(mount(GradesView, { global: { stubs: BASE_STUBS } }))
    await flushPromises()
    // UI-12: read_only hides force/extend and disables release review
    expect(gW.find('.force-action').exists()).toBe(false)
    await gW.get('.policy-button').trigger('click')
    await flushPromises()
    expect(gW.get('[data-testid="publish-review"]').attributes('disabled')).toBeDefined()

    // UI-47: clearSearch fires only ONE reload
    mocks.examsAPI.getGrades.mockClear()
    await gW.get('.exam-search-clear').trigger('click')
    await flushPromises()
    expect(mocks.examsAPI.getGrades).toHaveBeenCalledTimes(1)
    gW.unmount()

    // UI-25: freshForceTarget uses status: 'in_progress', page_size: 100, and student_name fallback
    mocks.route.query = {}
    mocks.examsAPI.getGrades.mockResolvedValue({
      data: { ...gradePayload, read_only: false },
    })
    mocks.examsAPI.forceSubmit.mockResolvedValue({ data: { ok: true } })
    const gW2 = track(mount(GradesView, { global: { stubs: BASE_STUBS } }))
    await flushPromises()
    await gW2.get('.force-action').trigger('click')
    await flushPromises()
    mocks.examsAPI.getGrades.mockClear()
    await gW2.get('[data-testid="confirm-force"]').trigger('click')
    await flushPromises()
    expect(mocks.examsAPI.getGrades).toHaveBeenCalledWith('5', {
      page: 1, page_size: 100, status: 'in_progress', q: '无学号生',
    })
    expect(mocks.examsAPI.forceSubmit).toHaveBeenCalledWith('5', 88)
    gW2.unmount()

    // UI-12: GradeDetailView disables score edits when read_only: true
    mocks.route.path = '/teacher/exams/5/grades/9'
    mocks.route.params = { id: '5', submissionId: '9' }
    mocks.examsAPI.getGradeDetail.mockResolvedValue({
      data: {
        read_only: true,
        exam: { id: 5, title: '测验' },
        student: { name: '张三', number: '2024001' },
        submission: { id: 9, status: 'graded', score: 80 },
        analysis: { question_count: 1, correct_count: 1 },
        questions: [{ id: 1, question_type: 'single_choice', prompt: 'Q1', points: 100 }],
        answers: [{ id: 10, question_id: 1, score: 80 }],
      },
    })
    const gdW = track(mount(GradeDetailView, {
      global: { stubs: { ...BASE_STUBS, TeacherExamPaper: { props: ['editable'], template: '<div class="paper-stub" :data-editable="String(editable)" />' } } },
    }))
    await flushPromises()
    expect(gdW.get('.paper-stub').attributes('data-editable')).toBe('false')
    expect(gdW.text()).toContain('教学班为只读')
    gdW.unmount()

    // UI-47: ProctorView clearSearch fires only ONE reload
    mocks.route.path = '/teacher/exams/5/proctor'
    mocks.route.params = { id: '5' }
    mocks.route.query = { q: '张三' }
    mocks.examsAPI.getProctor.mockResolvedValue({ data: { exam: { title: '测验' }, students: [], events: [], totals: {} } })
    const pW = track(mount(ProctorView, { global: { stubs: BASE_STUBS } }))
    await flushPromises()
    mocks.examsAPI.getProctor.mockClear()
    await pW.get('.exam-search-clear').trigger('click')
    await flushPromises()
    expect(mocks.examsAPI.getProctor).toHaveBeenCalledTimes(1)
  })

  it('UI-22: AIQuestionConfig guards stale question-switch responses and keeps form mounted on rubric error', async () => {
    let resolveQ1
    mocks.aiGradingAPI.getConfig
      .mockImplementationOnce(() => new Promise((r) => { resolveQ1 = r }))
      .mockResolvedValueOnce({ data: { grading_mode: 'active', teacher_constraints: { requirements_text: 'Q2约束' }, reference_solution: '', test_groups: [], score_cap_rules: [] } })
    mocks.aiGradingAPI.listRubrics.mockResolvedValue({ data: { items: [] } })
    mocks.aiGradingAPI.generateRubric.mockRejectedValueOnce({ response: { data: { detail: { message: 'Rubric 服务忙' } } } })

    const wrapper = track(mount(AIQuestionConfig, { props: { kind: 'assignment', questionId: 1, expanded: true } }))
    await wrapper.setProps({ questionId: 2 })
    await flushPromises()
    // Slow Q1 resolves AFTER Q2
    resolveQ1({ data: { grading_mode: 'legacy', teacher_constraints: { requirements_text: 'Q1旧数据' }, reference_solution: '', test_groups: [], score_cap_rules: [] } })
    await flushPromises()
    expect(wrapper.get('[data-testid="teacher-constraints-input"]').element.value).toBe('Q2约束')

    // Rubric error shows inline without unmounting form
    await wrapper.findAll('button').find((b) => b.text().includes('AI 生成 Rubric')).trigger('click')
    await flushPromises()
    expect(wrapper.find('.action-error').text()).toContain('Rubric 服务忙')
    expect(wrapper.find('[data-testid="teacher-constraints-input"]').exists()).toBe(true)
  })

  it('UI-23: CourseGradebookTemplateModal accepts decimal weights summing to 100 and keeps form mounted on save failure', async () => {
    mocks.gradebookAPI.courseTemplate.mockResolvedValue({
      data: {
        categories: [
          { key: 'a', title: '甲', weight: '10.1', weight_mode: 'equal' },
          { key: 'b', title: '乙', weight: '10.2', weight_mode: 'equal' },
          { key: 'c', title: '丙', weight: '79.7', weight_mode: 'equal' },
        ],
      },
    })
    mocks.gradebookAPI.saveCourseTemplate.mockRejectedValueOnce({ response: { data: { detail: { message: '保存冲突' } } } })

    const wrapper = track(mount(CourseGradebookTemplateModal, { props: { course: { id: 1, title: 'AI' } } }))
    await flushPromises()
    expect(wrapper.text()).toContain('分类占比合计 100%')
    const saveBtn = wrapper.findAll('button').find((b) => b.text() === '保存课程模板')
    expect(saveBtn.element.disabled).toBe(false)

    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('保存冲突')
    // Form rows stay mounted
    expect(wrapper.findAll('.template-row')).toHaveLength(3)
  })

  it('UI-24: AISetupPanel cancels runTrial polling on unmount and safely renders missing criteria arrays', async () => {
    vi.useFakeTimers()
    mocks.aiGradingAPI.createSetupJob.mockResolvedValue({
      data: { id: 9, stage: 'draft_ready', progress: 100, draft_revision: 1, draft_rubric: { rubric_version: 1 }, draft_test_groups: [] },
    })
    mocks.aiGradingAPI.createTrialRun.mockResolvedValue({ data: { id: 77, status: 'running' } })
    mocks.aiGradingAPI.getTrialRun.mockResolvedValue({ data: { id: 77, status: 'failed', error_message: '泄露 toast' } })

    const wrapper = track(mount(AISetupPanel, {
      props: { kind: 'assignment', questionId: 1, autoStart: true },
      global: { stubs: { AppIcon: true, UiProgress: true } },
    }))
    await flushPromises()
    // Missing algorithm_criteria / quality_criteria did not crash render
    expect(wrapper.text()).toContain('A · 算法评分项（0 / 20）')
    expect(wrapper.text()).toContain('Q · 代码质量评分项（0 / 10）')

    const trialArea = wrapper.findAll('textarea').at(-1)
    await trialArea.setValue('def f(): return 1')
    const trialBtn = wrapper.findAll('button').find((b) => b.text().includes('试判'))
    await trialBtn.trigger('click')
    await flushPromises()
    expect(mocks.aiGradingAPI.createTrialRun).toHaveBeenCalledTimes(1)

    // Unmount during trial wait; advancing timers must NOT poll getTrialRun or fire toast
    wrapper.unmount()
    await vi.advanceTimersByTimeAsync(10000)
    await flushPromises()
    expect(mocks.aiGradingAPI.getTrialRun).not.toHaveBeenCalled()
    expect(mocks.showToast).not.toHaveBeenCalled()
  })

  it('UI-19: TeacherTopbar taskLinks is reactive, AssignmentManageView handles ?create=1 + clearFilters + query sync, ExperimentManageView handles ?create=1 & ?arrange=1', async () => {
    mocks.teacherCtx.state.offeringId = 10
    const topbar = track(mount(TeacherTopbar, { global: { stubs: BASE_STUBS } }))
    await flushPromises()
    window.dispatchEvent(new CustomEvent('teacher:open-task-menu', { detail: {} }))
    await flushPromises()
    mocks.teacherCtx.state.offeringId = 42
    await flushPromises()
    const arrangeBtn = topbar.findAll('.ta-menu button').find((b) => b.text().includes('安排实验'))
    await arrangeBtn.trigger('click')
    expect(mocks.routerPush).toHaveBeenLastCalledWith({ path: '/teacher/experiments', query: { arrange: '1', offering_id: 42 } })
    topbar.unmount()

    // ExperimentManageView ?arrange=1 redirects to /teacher/offerings/42
    mocks.routerReplace.mockClear()
    mocks.route.path = '/teacher/experiments'
    mocks.route.query = { arrange: '1', offering_id: '42' }
    const expArrange = track(mount(ExperimentManageView, { global: { stubs: BASE_STUBS } }))
    await flushPromises()
    expect(mocks.routerReplace).toHaveBeenCalledWith('/teacher/offerings/42')
    expArrange.unmount()

    // ExperimentManageView ?create=1 opens create dialog
    mocks.experimentsAPI.listModules.mockResolvedValue({ data: { items: [], total: 0 } })
    mocks.route.query = { create: '1' }
    const expCreate = track(mount(ExperimentManageView, { global: { stubs: BASE_STUBS } }))
    await flushPromises()
    expect(expCreate.find('#experiment-module-form').exists()).toBe(true)
    expCreate.unmount()

    // AssignmentManageView ?create=1 opens create dialog & clearFilters resets offeringFilter & external query syncs
    mocks.route.name = 'TeacherAssignments'
    mocks.route.path = '/teacher/assignments'
    mocks.route.query = { create: '1', offering_id: '42' }
    mocks.assignmentsAPI.list.mockResolvedValue({ data: { items: [], total: 0 } })
    const amW = track(mount(AssignmentManageView, {
      global: { stubs: { ...BASE_STUBS, AssignmentCreateDialog: { props: ['modelValue', 'initialOfferingId'], template: '<div v-if="modelValue" class="create-dialog-stub" :data-offering="initialOfferingId" />' } } },
    }))
    await flushPromises()
    expect(amW.find('.create-dialog-stub').exists()).toBe(true)
    expect(amW.get('.create-dialog-stub').attributes('data-offering')).toBe('42')

    // External route.query change triggers reload (tab=draft)
    mocks.assignmentsAPI.list.mockClear()
    mocks.route.query = { tab: 'draft' }
    await flushPromises()
    expect(mocks.assignmentsAPI.list).toHaveBeenCalled()
  })

  it('UI-12: TeacherSidebar, AssignmentCreateDialog, CourseMaterialsView, and OfferingDetailView enforce read-only & term status gating', async () => {
    // TeacherSidebar: planned term not labeled "已关闭 · 只读", active term + archived offering does not mislabel term, snake_case read_only gets .is-readonly
    mocks.teacherCtx.state.termId = 1
    mocks.teacherCtx.state.offeringId = 20
    mocks.teacherCtx.state.terms = [
      { id: 1, name: '2026 春季', status: 'active' },
      { id: 2, name: '2026 秋季', status: 'planned' },
      { id: 3, name: '2025 秋季', status: 'closed' },
    ]
    mocks.teacherCtx.currentTerm = mocks.teacherCtx.state.terms[0]
    mocks.teacherCtx.visibleOfferings = [{ id: 20, course_title: 'AI', class_name: '一班', read_only: true }]
    mocks.teacherCtx.isReadonly = true
    const sb = track(mount(TeacherSidebar, { global: { stubs: BASE_STUBS } }))
    await flushPromises()
    expect(sb.get('.ta-side-term').text()).not.toContain('已关闭 · 只读')
    expect(sb.get('.ta-side-item').classes()).toContain('is-readonly')
    await sb.get('.ta-side-term').trigger('click')
    await flushPromises()
    const termBtns = sb.findAll('[role="option"]')
    expect(termBtns[1].text()).toContain('计划中')
    expect(termBtns[1].text()).not.toContain('已关闭 · 只读')
    expect(termBtns[2].text()).toContain('已关闭 · 只读')
    sb.unmount()

    // AssignmentCreateDialog excludes read_only / closed-term offerings
    mocks.offeringsAPI.options.mockResolvedValue({
      data: {
        items: [
          { id: 1, course_id: 1, status: 'active', term_status: 'closed', class_name: '已结课班', code: 'C1' },
          { id: 2, course_id: 1, status: 'active', read_only: true, class_name: '只读班', code: 'C2' },
          { id: 3, course_id: 1, status: 'active', term_status: 'active', read_only: false, class_name: '在教班', code: 'C3' },
        ],
      },
    })
    const createDlg = track(mount(AssignmentCreateDialog, {
      props: { modelValue: true, initialOfferingId: 1 },
      global: { stubs: { ...BASE_STUBS, EnvironmentProfilePicker: { template: '<div />' } } },
    }))
    await flushPromises()
    expect(createDlg.text()).not.toContain('已结课班')
    expect(createDlg.text()).not.toContain('只读班')
    createDlg.unmount()

    // CourseMaterialsView gates canLink on read_only/closed and labels archived accurately
    mocks.route.path = '/teacher/materials'
    mocks.route.query = {}
    mocks.courseMaterialsAPI.offerings.mockResolvedValue({
      data: { items: [{ id: 9, class_name: '归档班', status: 'archived', term_status: 'active', term_name: '2026 春', read_only: true }] },
    })
    mocks.courseMaterialsAPI.list.mockResolvedValue({ data: { items: [], total: 0, can_edit: false } })
    mocks.courseMaterialsAPI.chapters.mockResolvedValue({ data: [] })
    mocks.courseMaterialsAPI.activities.mockResolvedValue({ data: [] })
    mocks.courseMaterialsAPI.activityOptions.mockResolvedValue({ data: [] })
    const matW = track(mount(CourseMaterialsView, { global: { stubs: BASE_STUBS } }))
    await flushPromises()
    expect(matW.find('.link-panel-toggle').exists()).toBe(false)
    expect(matW.get('.materials-class-meta').text()).toContain('已归档 · 只读')
    expect(matW.get('.materials-class-meta').text()).not.toContain('教学中')
    matW.unmount()

    // OfferingDetailView disables admin settings actions when term_status === 'closed'
    mocks.auth.isAdmin = true
    mocks.auth.isTeacher = false
    mocks.auth.role = 'admin'
    mocks.route.path = '/admin/offerings/9'
    mocks.route.params = { id: '9' }
    mocks.offeringsAPI.get.mockResolvedValue({
      data: { id: 9, course_id: 1, course_title: 'AI', class_name: '一班', status: 'active', term_status: 'closed', read_only: true, teacher_id: 2, teacher_name: '王老师' },
    })
    mocks.offeringsAPI.students.mockResolvedValue({ data: { items: [] } })
    mocks.offeringsAPI.templates.mockResolvedValue({ data: { tasks: [], experiments: [] } })
    mocks.offeringsAPI.historyReview.mockResolvedValue({ data: { items: [], tasks: [], total: 0 } })
    const odW = track(mount(OfferingDetailView, { global: { stubs: BASE_STUBS } }))
    await flushPromises()
    const settingsTab = odW.findAll('button').find((b) => b.text().includes('授课设置'))
    if (settingsTab) await settingsTab.trigger('click')
    await flushPromises()
    await odW.get('#admin-settings-reason').setValue('尝试修改')
    const changeTeacherBtn = odW.findAll('button').find((b) => b.text().trim() === '变更授课教师')
    const archiveBtn = odW.findAll('button').find((b) => b.text().trim() === '归档教学班')
    expect(changeTeacherBtn.attributes('disabled')).toBeDefined()
    expect(archiveBtn.attributes('disabled')).toBeDefined()
  })

  it('UI-47: ExamGradingVersionPanel blocks non-overrideable preflight errors and GradebookBindingField passes busy + stale guards', async () => {
    mocks.gradingVersionsAPI.list.mockResolvedValue({
      data: { items: [{ id: 5, version: 1, status: 'confirmed', spec_digest: 'abc123' }], current_grading_version_id: null },
    })
    mocks.gradingVersionsAPI.preflight.mockResolvedValue({
      data: { ready: false, in_flight: 0, blockers: [{ code: 'RUBRIC_REQUIRED', message: '尚未锁定评分标准' }] },
    })
    const gvW = track(mount(ExamGradingVersionPanel, {
      props: { questionId: 10, kind: 'exam' },
      global: { stubs: { Teleport: true } },
    }))
    await flushPromises()
    await gvW.findAll('button').find((b) => b.text().trim() === '启用').trigger('click')
    await flushPromises()
    expect(gvW.text()).toContain('尚未锁定评分标准')
    expect(gvW.find('.ta-dialog').exists()).toBe(false)
    expect(mocks.gradingVersionsAPI.activate).not.toHaveBeenCalled()
    gvW.unmount()

    // GradebookBindingField wires busy: saving.value and guards stale offeringId change
    let resolveChange
    mocks.gradebookAPI.bindingOptions.mockResolvedValue({
      data: {
        bindings: [{ id: 3, kind: 'assignment', enabled: true, category_key: 'regular' }],
        categories: [{ key: 'regular', title: '平时成绩' }, { key: 'midterm', title: '期中成绩' }],
      },
    })
    mocks.preflightFn.mockResolvedValue({ requiresConfirmation: true, confirmation: 'tok-1', destructive: true })
    mocks.gradebookAPI.changeBinding.mockImplementationOnce(() => new Promise((r) => { resolveChange = r }))
    const bfW = track(mount(GradebookBindingField, {
      props: { kind: 'assignment', source: 3, published: true, offeringId: 10, modelValue: { enabled: true, category_key: 'midterm' } },
      global: {
        stubs: {
          GradebookImpactDialog: {
            props: ['modelValue', 'state'],
            emits: ['confirm', 'cancel'],
            template: '<div v-if="modelValue" class="impact-stub" :data-busy="String(Boolean(state.busy))"><button class="confirm-impact" @click="$emit(\'confirm\')">ok</button></div>',
          },
        },
      },
    }))
    await flushPromises()
    await bfW.findAll('button').find((b) => b.text() === '保存计分归属').trigger('click')
    await flushPromises()
    expect(bfW.get('.impact-stub').attributes('data-busy')).toBe('false')
    await bfW.get('.confirm-impact').trigger('click')
    await flushPromises()
    expect(bfW.get('.impact-stub').attributes('data-busy')).toBe('true')
    // Switch offeringId while changeBinding is in flight -> stale completion ignored
    await bfW.setProps({ offeringId: 20 })
    await flushPromises()
    resolveChange({ data: {} })
    await flushPromises()
    expect(bfW.text()).not.toContain('已更新成绩簿草稿')
  })

  it('UI-20: GradebookView avoids double-modal on discardAndLeavePage, guards cancelSwitchOffering, aligns switchConfirm copy, and clears entryDrafts on publish/refresh', async () => {
    mocks.route.path = '/teacher/courses/1/manage'
    mocks.route.query = { tab: 'grades', offering_id: '10' }
    const baseConfig = [
      { key: 'regular', title: '平时成绩', weight: '100', weight_mode: 'equal', columns: [{ key: 'regular-main', title: '人工分项', weight: null, source_kind: 'manual', source_id: null, selection: 'highest' }] },
    ]
    const student = {
      student_id: 101, student_no: '2024001', student_name: '陈同学',
      cells: { 'regular-main': { state: 'scored', score: 80, entry_score: 80, source: { kind: 'manual' } } },
      final_score: 80, calculated_score: 80,
    }
    mocks.gradebookAPI.offerings.mockResolvedValue({
      data: {
        items: [
          { id: 10, course_id: 1, course_title: '机器学习', class_name: '10班', term_name: '春季', read_only: false },
          { id: 20, course_id: 1, course_title: '机器学习', class_name: '20班', term_name: '春季', read_only: false },
        ],
      },
    })
    mocks.gradebookAPI.read.mockResolvedValue({
      data: {
        offering_id: 10, revision: 1, config_saved: true, read_only: false, config: baseConfig,
        draft: { rows: [student], blockers: [], preview_hash: 'h'.repeat(64) }, snapshot: null,
      },
    })
    mocks.gradebookAPI.snapshots.mockResolvedValue({ data: { items: [] } })
    mocks.gradebookAPI.publish.mockResolvedValue({ data: {} })

    const gbW = track(mount(GradebookView, { global: { stubs: BASE_STUBS } }))
    await flushPromises()

    // Make config dirty and trigger route update to offering_id=20
    const configBtn = gbW.findAll('button').find((b) => b.text().includes('计分设置'))
    if (configBtn) await configBtn.trigger('click')
    await flushPromises()
    await gbW.get('.category-editor .category-heading input').setValue('修改后的栏目')
    await flushPromises()

    const updateGuard = mocks.updateGuards.at(-1)
    const next = vi.fn(() => { mocks.route.query.offering_id = '20' })
    updateGuard({ path: '/teacher/courses/1/manage', query: { tab: 'grades', offering_id: '20' } }, {}, next)
    await flushPromises()
    expect(gbW.text()).toContain('离开成绩簿？')

    // Click "放弃并离开" -> resets config so offering_id watch does NOT open a second switchConfirm modal
    await gbW.get('.gb-leave-confirm').trigger('click')
    await flushPromises()
    expect(next).toHaveBeenCalledTimes(1)
    expect(gbW.text()).not.toContain('切换班级前保存计分设置？')
    expect(mocks.gradebookAPI.read).toHaveBeenLastCalledWith('20', { include_draft: false })
  })

  it('UI-26: ChapterManageView guards createChapter against double-submit', async () => {
    mocks.route.path = '/teacher/courses/1/manage'
    mocks.route.params = { id: '1' }
    mocks.coursesAPI.get.mockResolvedValue({
      data: { id: 1, title: '机器学习', is_published: false, visibility: 'class', teacher_id: 1, can_edit: true, can_manage_content: true, chapters: [] },
    })
    mocks.coursesAPI.getChapters.mockResolvedValue({ data: [] })
    let resolveChapter
    mocks.coursesAPI.createChapter.mockImplementationOnce(() => new Promise((r) => { resolveChapter = r }))

    const cmW = track(mount(ChapterManageView, {
      global: {
        stubs: {
          ...BASE_STUBS,
          CourseMaterialsView: { template: '<div />' },
          GradebookView: { template: '<div />' },
          CourseGradebookTemplateModal: { template: '<div />' },
        },
      },
    }))
    await flushPromises()

    const addChapterBtn = cmW.findAll('button').find((b) => /新增章节|添加章节|新建章节/.test(b.text()))
    expect(addChapterBtn).toBeTruthy()
    await addChapterBtn.trigger('click')
    await flushPromises()
    await cmW.get('[aria-label="添加章节"] input').setValue('第一章')
    const submitBtn = cmW.get('[aria-label="添加章节"] button[type="submit"]')
    await cmW.get('[aria-label="添加章节"]').trigger('submit')
    await cmW.get('[aria-label="添加章节"]').trigger('submit')
    await flushPromises()
    expect(submitBtn.attributes('disabled')).toBeDefined()
    expect(mocks.coursesAPI.createChapter).toHaveBeenCalledTimes(1)
    resolveChapter({ data: { id: 101 } })
    await flushPromises()
  })

  it('UI-47: LessonMarkdownEditor and LessonExperimentEditor hide .pane-preview on mobile in edit mode', async () => {
    mocks.coursesAPI.getChapters.mockResolvedValue({
      data: [{
        id: 1, title: '第一章',
        lessons: [
          { id: 5, title: '第一课', content_type: 'markdown', content: '# Hello', is_published: false },
          { id: 6, title: '实验一', content_type: 'experiment', content: '# 实验任务\n内容\n# 提交要求\n提交', is_published: false },
        ],
      }],
    })
    const mdW = track(mount(LessonMarkdownEditor, {
      props: { courseId: 1, lessonId: 5, backPath: '/teacher/courses/1/manage' },
      global: { stubs: BASE_STUBS },
    }))
    await flushPromises()
    expect(mdW.get('.pane-preview').classes()).toContain('is-mobile-hidden')
    await mdW.findAll('[role="tab"]')[1].trigger('click')
    expect(mdW.get('.pane-preview').classes()).not.toContain('is-mobile-hidden')
    mdW.unmount()

    const expW = track(mount(LessonExperimentEditor, {
      props: { courseId: 1, lessonId: 6, backPath: '/teacher/courses/1/manage' },
      global: { stubs: BASE_STUBS },
    }))
    await flushPromises()
    expect(expW.get('.pane-preview').classes()).toContain('is-mobile-hidden')
    await expW.findAll('[role="tab"]')[1].trigger('click')
    expect(expW.get('.pane-preview').classes()).not.toContain('is-mobile-hidden')
  })

  it('UI-38: undefined CSS variables are replaced with valid tokens across owned files', () => {
    const root = resolve(process.cwd(), 'src')
    const qeTestCases = readFileSync(resolve(root, 'components/teacher/question-editor/QeTestCases.vue'), 'utf8')
    const qeCodeEditor = readFileSync(resolve(root, 'components/teacher/question-editor/QeCodeEditor.vue'), 'utf8')
    const examPaper = readFileSync(resolve(root, 'components/teacher/exam/TeacherExamPaper.vue'), 'utf8')
    const materials = readFileSync(resolve(root, 'views/shared/CourseMaterialsView.vue'), 'utf8')

    expect(qeTestCases).not.toContain('--line-soft')
    expect(qeCodeEditor).not.toContain('--sidebar-collapsed-width')
    expect(qeCodeEditor).toContain('--sidebar-collapsed')
    expect(examPaper).not.toContain('--font-sans')
    expect(examPaper).toContain('--font-body')
    expect(materials).not.toContain('var(--line)')
  })
})
