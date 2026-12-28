import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, nextTick, reactive } from 'vue'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

const routerState = vi.hoisted(() => ({
  push: vi.fn(),
  replace: vi.fn(),
  back: vi.fn(),
  leaveHook: null,
  updateHook: null,
  route: null,
}))

vi.mock('vue-router', async (importOriginal) => {
  const actual = await importOriginal()
  const { reactive: vueReactive } = await import('vue')
  const route = vueReactive({ path: '/student', name: 'StudentHome', params: { id: '3' }, query: {} })
  routerState.route = route
  return {
    ...actual,
    useRouter: () => ({
      push: routerState.push,
      replace: routerState.replace,
      back: routerState.back,
      currentRoute: { value: route },
    }),
    useRoute: () => route,
    onBeforeRouteLeave: (hook) => { routerState.leaveHook = hook },
    onBeforeRouteUpdate: (hook) => { routerState.updateHook = hook },
  }
})

const examsMock = vi.hoisted(() => ({
  getSession: vi.fn(),
  start: vi.fn(),
  saveAnswers: vi.fn(),
  sampleRun: vi.fn(),
  submit: vi.fn(),
  takeover: vi.fn(),
  list: vi.fn(),
}))

const assignmentsMock = vi.hoisted(() => ({
  list: vi.fn(),
  get: vi.fn(),
  getQuestions: vi.fn(),
  myProgress: vi.fn(),
}))

const judgeMock = vi.hoisted(() => ({
  submit: vi.fn(),
  getResult: vi.fn(),
  sampleRun: vi.fn(),
}))

const dashboardMock = vi.hoisted(() => ({ student: vi.fn() }))
const academicsMock = vi.hoisted(() => ({ listTerms: vi.fn() }))
const accountMock = vi.hoisted(() => ({ profile: vi.fn() }))
const announcementsMock = vi.hoisted(() => ({ markRead: vi.fn() }))
const coursesMock = vi.hoisted(() => ({ get: vi.fn(), getChapters: vi.fn(), enroll: vi.fn() }))
const progressMock = vi.hoisted(() => ({ getCourse: vi.fn() }))
const offeringsMock = vi.hoisted(() => ({ experiments: vi.fn() }))
const gradebookMock = vi.hoisted(() => ({ offerings: vi.fn(), read: vi.fn(), snapshots: vi.fn() }))
const experimentsMock = vi.hoisted(() => ({
  listStudentCatalog: vi.fn(),
  listRecords: vi.fn(),
  ensureForLesson: vi.fn(),
  ensureForModule: vi.fn(),
  getRecordDetail: vi.fn(),
  saveCells: vi.fn(),
  executeCell: vi.fn(),
  getExecution: vi.fn(),
  getActiveExecution: vi.fn(),
  cancelExecution: vi.fn(),
  interrupt: vi.fn(),
  restart: vi.fn(),
  submitRecord: vi.fn(),
  listSubmissions: vi.fn(),
}))
const labsMock = vi.hoisted(() => ({
  getOverview: vi.fn(),
  getSubmission: vi.fn(),
  getRun: vi.fn(),
  checkCell: vi.fn(),
  train: vi.fn(),
  validate: vi.fn(),
  uploadArtifact: vi.fn(),
  cancelRun: vi.fn(),
  deleteArtifact: vi.fn(),
  artifactFiles: vi.fn(),
  appeal: vi.fn(),
  getAssessment: vi.fn(),
  saveAssessment: vi.fn(),
  wizard: vi.fn(),
  saveWizard: vi.fn(),
}))
const labProgressionMock = vi.hoisted(() => ({
  getProgression: vi.fn(),
  listAttempts: vi.fn(),
  retryStageCheck: vi.fn(),
  createRecovery: vi.fn(),
  cancelRecovery: vi.fn(),
  getNotebookDatasetFile: vi.fn(),
  importReferenceNotebook: vi.fn(),
  generateStageChecks: vi.fn(),
}))
const environmentsMock = vi.hoisted(() => ({ listAvailable: vi.fn() }))
const studioMock = vi.hoisted(() => ({ getTemplate: vi.fn() }))

vi.mock('../../api/exams.js', () => ({ examsAPI: examsMock }))
vi.mock('../../api/assignments.js', () => ({ assignmentsAPI: assignmentsMock }))
vi.mock('../../api/judge.js', () => ({ judgeAPI: judgeMock }))
vi.mock('../../api/dashboard.js', () => ({ dashboardAPI: dashboardMock }))
vi.mock('../../api/academics.js', () => ({ academicsAPI: academicsMock }))
vi.mock('../../api/accountManagement.js', () => ({ accountAPI: accountMock, downloadBlob: vi.fn(), errorMessage: (e) => e?.message || 'error' }))
vi.mock('../../api/announcements.js', () => ({ announcementsAPI: announcementsMock }))
vi.mock('../../api/courses.js', () => ({ coursesAPI: coursesMock }))
vi.mock('../../api/progress.js', () => ({ progressAPI: progressMock }))
vi.mock('../../api/offerings.js', () => ({ offeringsAPI: offeringsMock }))
vi.mock('../../api/gradebook.js', () => ({ gradebookAPI: gradebookMock }))
vi.mock('../../api/experiments.js', () => ({ experimentsAPI: experimentsMock }))
vi.mock('../../api/labs.js', () => ({ labsAPI: labsMock }))
vi.mock('../../api/labProgression.js', () => ({ labProgressionAPI: labProgressionMock }))
vi.mock('../../api/environments.js', () => ({ environmentsAPI: environmentsMock }))
vi.mock('../../api/studio.js', () => ({ studioAPI: studioMock }))

import ExamView from '../student/ExamView.vue'
import ExamReviewView from '../../components/student/exam/ExamReviewView.vue'
import AssignmentDetailView from '../student/AssignmentDetailView.vue'
import DashboardView from '../student/DashboardView.vue'
import CourseDetailView from '../student/CourseDetailView.vue'
import LabStudentPanel from '../../components/labs/LabStudentPanel.vue'
import LabRunCard from '../../components/labs/LabRunCard.vue'
import NotebookPlayer from '../../components/notebook/NotebookPlayer.vue'
import StageProgressionPanel from '../../components/notebook/StageProgressionPanel.vue'
import StudioEditor from '../../components/notebook/StudioEditor.vue'
import { defaultConfig } from '../../components/labs/labHelpers.js'
import { useAuthStore } from '../../stores/auth.js'
import { resetStudentContext, useStudentContext } from '../../stores/studentContext.js'
import { useStudioStore } from '../../stores/studio.js'
import { useExperimentStore } from '../../stores/experiment.js'
import { useProgressionStore } from '../../stores/progression.js'

const SERVER_NOW = '2026-08-12T03:00:00Z'
const EXAM_QUESTIONS = [
  { id: 1, question_type: 'single_choice', prompt: '题1', options: { A: '甲', B: '乙' }, points: 10 },
  {
    id: 3,
    question_type: 'code',
    prompt: '实现 add',
    starter_code: 'def add(a, b):\n    return 0',
    public_cases: [{ input: '1, 2', expected: 3 }],
    points: 20,
  },
]

function deferred() {
  let resolve
  let reject
  const promise = new Promise((res, rej) => { resolve = res; reject = rej })
  return { promise, resolve, reject }
}

function examSession(overrides = {}) {
  return {
    server_now: SERVER_NOW,
    can_write: true,
    takeover_required: false,
    exam: {
      id: 3,
      title: '阶段测验',
      course_id: 2,
      offering_id: 21,
      duration_minutes: 60,
      max_score: 30,
      timing_mode: 'unified',
      student_status: 'in_progress',
      start_at: '2026-08-12T02:00:00Z',
      end_at: '2026-08-12T04:00:00Z',
      ...(overrides.exam || {}),
    },
    submission: {
      id: 7,
      status: 'started',
      write_generation: 1,
      expires_at: '2026-08-12T04:00:00Z',
      last_saved_at: SERVER_NOW,
      ...(overrides.submission || {}),
    },
    questions: overrides.questions || EXAM_QUESTIONS,
    saved_answers: overrides.saved_answers || [],
    visibility: overrides.visibility || {},
  }
}

const mountedWrappers = []
function track(wrapper) {
  mountedWrappers.push(wrapper)
  return wrapper
}

beforeEach(() => {
  setActivePinia(createPinia())
  vi.clearAllMocks()
  localStorage.clear()
  sessionStorage.clear()
  resetStudentContext()
  routerState.leaveHook = null
  routerState.updateHook = null
  routerState.route.path = '/student'
  routerState.route.params = { id: '3' }
  routerState.route.query = reactive({})
  class IsolatedBroadcastChannel {
    postMessage() {}
    close() {}
  }
  vi.stubGlobal('BroadcastChannel', IsolatedBroadcastChannel)
})

afterEach(() => {
  while (mountedWrappers.length) {
    mountedWrappers.pop().unmount()
  }
  try { useProgressionStore().destroy() } catch { /* ignore */ }
  try { useExperimentStore().destroy() } catch { /* ignore */ }
  resetStudentContext()
  vi.useRealTimers()
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
  document.body.style.overflow = ''
})

describe('ExamView regressions (UI-01, UI-04, UI-05, UI-39)', () => {
  it('UI-01: flushPending terminates cleanly without spinning when secondaryTab flips true with queued answers/monitor events, and clearLocalQueue clears monitorEvents', async () => {
    const channels = []
    class TrackedChannel {
      constructor() { channels.push(this) }
      postMessage() {}
      close() {}
    }
    vi.stubGlobal('BroadcastChannel', TrackedChannel)
    examsMock.getSession.mockResolvedValue({ data: examSession() })
    examsMock.saveAnswers.mockResolvedValue({
      data: { server_now: SERVER_NOW, results: [{ question_id: 1, ok: true, version: 1 }] },
    })

    const wrapper = track(mount(ExamView, {
      global: { stubs: { AppLayout: { template: '<div><slot /></div>' }, teleport: true } },
    }))
    await flushPromises()

    // Queue both a pending answer and a monitor event
    wrapper.vm.stageAnswer(1, ['A'])
    window.dispatchEvent(new Event('blur'))
    expect(Object.keys(wrapper.vm.pending)).toEqual(['1'])
    expect(wrapper.vm.monitorEvents.length).toBeGreaterThan(0)

    // Lock as secondary tab and invoke flushPending (previously hung forever in microtask loop)
    channels[0].onmessage({ data: { type: 'active', target: wrapper.vm.tabId, sender: 'primary-tab' } })
    await nextTick()
    const result = await wrapper.vm.flushPending()
    expect(result).toEqual({ ok: false, skipped: true })
    expect(examsMock.saveAnswers).not.toHaveBeenCalled()

    // clearLocalQueue must also empty monitorEvents
    wrapper.vm.clearLocalQueue()
    expect(wrapper.vm.pending).toEqual({})
    expect(wrapper.vm.monitorEvents).toEqual([])
  })

  it('UI-04: superseded-device re-takeover fetches latest server write_generation into a separate expected variable without mutating frozen writeGeneration on failure', async () => {
    examsMock.getSession.mockResolvedValueOnce({ data: examSession({ submission: { write_generation: 1 } }) })
    examsMock.saveAnswers.mockRejectedValueOnce({
      response: { status: 409, data: { detail: { code: 'DEVICE_SUPERSEDED', message: '已换机' } } },
    })

    const wrapper = track(mount(ExamView, {
      global: { stubs: { AppLayout: { template: '<div><slot /></div>' }, teleport: true } },
    }))
    await flushPromises()

    wrapper.vm.stageAnswer(1, ['A'])
    await wrapper.vm.flushPending()
    await flushPromises()
    expect(wrapper.vm.deviceSuperseded).toBe(true)
    expect(wrapper.vm.writeGeneration).toBe(1)

    // Re-takeover with wrong password first: fetches server gen 3, sends expected_write_generation=3, keeps writeGeneration frozen at 1
    examsMock.getSession.mockResolvedValueOnce({ data: examSession({ submission: { write_generation: 3 } }) })
    examsMock.takeover.mockRejectedValueOnce({
      response: { status: 403, data: { detail: { code: 'CURRENT_PASSWORD_INVALID' } } },
    })
    wrapper.vm.openTakeover()
    await nextTick()
    wrapper.vm.takeoverPassword = 'wrong'
    await wrapper.vm.confirmTakeover()
    await flushPromises()

    expect(examsMock.takeover).toHaveBeenLastCalledWith(3, expect.objectContaining({
      expected_write_generation: 3,
      current_password: 'wrong',
    }))
    expect(wrapper.vm.writeGeneration).toBe(1)
    expect(wrapper.vm.deviceSuperseded).toBe(true)

    // Re-takeover with valid password succeeds with fresh server generation
    examsMock.getSession
      .mockResolvedValueOnce({ data: examSession({ submission: { write_generation: 3 } }) })
      .mockResolvedValueOnce({ data: examSession({ submission: { write_generation: 4 } }) })
    examsMock.takeover.mockResolvedValueOnce({ data: { submission: { write_generation: 4 } } })
    wrapper.vm.takeoverPassword = 'correct-pass'
    await wrapper.vm.confirmTakeover()
    await flushPromises()

    expect(examsMock.takeover).toHaveBeenLastCalledWith(3, expect.objectContaining({
      expected_write_generation: 3,
      current_password: 'correct-pass',
    }))
    expect(wrapper.vm.deviceSuperseded).toBe(false)
    expect(wrapper.vm.writeGeneration).toBe(4)
  })

  it('UI-05: multi-tab lock uses epoch-comparable joinedAt and tabId tie-breaking', async () => {
    const sent = []
    const channels = []
    class SpyChannel {
      constructor() { channels.push(this) }
      postMessage(msg) { sent.push(msg) }
      close() {}
    }
    vi.stubGlobal('BroadcastChannel', SpyChannel)
    examsMock.getSession.mockResolvedValue({ data: examSession() })

    track(mount(ExamView, {
      global: { stubs: { AppLayout: { template: '<div><slot /></div>' }, teleport: true } },
    }))
    await flushPromises()

    const hello = sent.find(m => m.type === 'hello')
    expect(hello).toBeTruthy()
    // Epoch timestamp (ms since 1970), not relative performance.now() offset
    expect(hello.joinedAt).toBeGreaterThan(1_700_000_000_000)

    // Newer tab says hello -> this older tab locks it
    channels[0].onmessage({ data: { type: 'hello', sender: 'tab-newer', joinedAt: hello.joinedAt + 500 } })
    expect(sent).toContainEqual(expect.objectContaining({ type: 'active', target: 'tab-newer' }))

    // Older tab says hello -> this tab does NOT lock it
    const activeCountBefore = sent.filter(m => m.type === 'active').length
    channels[0].onmessage({ data: { type: 'hello', sender: 'tab-older', joinedAt: hello.joinedAt - 500 } })
    expect(sent.filter(m => m.type === 'active').length).toBe(activeCountBefore)

    // Identical joinedAt -> lexicographically smaller tabId wins
    channels[0].onmessage({ data: { type: 'hello', sender: 'zzzzzzzz-tie', joinedAt: hello.joinedAt } })
    expect(sent).toContainEqual(expect.objectContaining({ type: 'active', target: 'zzzzzzzz-tie' }))

    const countBeforeSmaller = sent.filter(m => m.type === 'active').length
    channels[0].onmessage({ data: { type: 'hello', sender: '00000000-tie', joinedAt: hello.joinedAt } })
    expect(sent.filter(m => m.type === 'active').length).toBe(countBeforeSmaller)
  })

  it('UI-39: editing code while sampleRun is in flight does not stamp codeRunVersions or overwrite result with stale run', async () => {
    const runDeferred = deferred()
    examsMock.getSession.mockResolvedValue({ data: examSession() })
    examsMock.saveAnswers.mockImplementation((_examId, items) => Promise.resolve({
      data: {
        server_now: SERVER_NOW,
        results: items.map(item => ({ question_id: item.question_id, ok: true, version: item.expected_version + 1 })),
      },
    }))
    examsMock.sampleRun.mockReturnValueOnce(runDeferred.promise)

    const wrapper = track(mount(ExamView, {
      global: { stubs: { AppLayout: { template: '<div><slot /></div>' }, teleport: true } },
    }))
    await flushPromises()

    const codeArea = wrapper.get('textarea.code-editor')
    await codeArea.setValue('def add(a, b):\n    return a + b')
    const runPromise = wrapper.vm.runCode(EXAM_QUESTIONS[1])
    await flushPromises()
    expect(examsMock.sampleRun).toHaveBeenCalledTimes(1)

    // Edit code while sampleRun is still in flight
    await codeArea.setValue('def add(a, b):\n    return a - b  # untested')
    await flushPromises()

    runDeferred.resolve({ data: { status: 'accepted', output: 'passed', execution_time_ms: 10 } })
    await runPromise
    await flushPromises()

    expect(wrapper.vm.codeRunVersions[3]).toBeUndefined()
    expect(wrapper.vm.codeRuns[3]).toEqual({ running: false, result: null })
  })
})

describe('ExamReviewView mobile TOC jump (UI-41)', () => {
  it('UI-41: defers scrollIntoView until after mobile WsDrawer closes and restores focus', async () => {
    const host = document.createElement('div')
    document.body.appendChild(host)
    const callOrder = []

    const rafQueue = []
    vi.stubGlobal('requestAnimationFrame', (cb) => {
      rafQueue.push(cb)
      return rafQueue.length
    })
    vi.stubGlobal('cancelAnimationFrame', vi.fn())

    const wrapper = track(mount(ExamReviewView, {
      attachTo: host,
      props: {
        exam: { id: 12, title: '测验', max_score: 100, server_now: SERVER_NOW },
        submission: { id: 88, status: 'graded', score: 80, score_visible: true, submitted_at: SERVER_NOW, submission_reason: 'manual' },
        questions: [
          { id: 101, question_type: 'single_choice', prompt: '第一题', options: { A: '1' }, correct_answer: { correct: ['A'] }, points: 50 },
          { id: 102, question_type: 'single_choice', prompt: '第二题', options: { A: '2' }, correct_answer: { correct: ['A'] }, points: 50 },
        ],
        savedAnswerMap: new Map([[101, { question_id: 101, selected_options: ['A'], score: 50 }]]),
        visibility: { score: true, questions: true, answers: true, review_released: true },
        scoreVisible: true,
        resultTitle: '成绩已开放',
        resultMessage: '讲评已开放',
        trueFalseOptions: [{ key: 'T', label: '正确' }, { key: 'F', label: '错误' }],
      },
      global: {
        stubs: { AppIcon: { template: '<span />' }, Teleport: true },
      },
    }))

    const triggerBtn = wrapper.get('.ex-toc-trigger').element
    triggerBtn.focus()
    const origFocus = triggerBtn.focus.bind(triggerBtn)
    triggerBtn.focus = () => {
      callOrder.push('drawer-restore-focus')
      origFocus()
    }
    const targetCard = wrapper.get('#review-question-102').element
    targetCard.scrollIntoView = vi.fn(() => callOrder.push('scrollIntoView'))

    await wrapper.get('.ex-toc-trigger').trigger('click')
    await flushPromises()

    // Click question 2 inside WsDrawer
    const drawerBtns = wrapper.findAll('.ws-drawer .ex-rail-item')
    expect(drawerBtns.length).toBe(2)
    await drawerBtns[1].trigger('click')

    // Must NOT have scrolled synchronously before drawer finishes closing & restoring focus
    expect(targetCard.scrollIntoView).not.toHaveBeenCalled()
    await flushPromises()
    await nextTick()

    // Flush deferred animation frames
    while (rafQueue.length) {
      const fn = rafQueue.shift()
      fn(0)
    }

    expect(targetCard.scrollIntoView).toHaveBeenCalledWith({ behavior: 'smooth', block: 'start' })
    expect(callOrder.indexOf('scrollIntoView')).toBeGreaterThan(callOrder.indexOf('drawer-restore-focus'))
  })
})

describe('AssignmentDetailView mobile navigation on closed assignment (UI-13)', () => {
  it('UI-13: keeps question-switcher mounted when deadlineClosed and renders 上一题/下一题 independently so Q3+ is reachable', async () => {
    routerState.route.params = { id: '4' }
    assignmentsMock.get.mockResolvedValue({
      data: { id: 4, course_id: 1, title: '已截止作业', due_at: '2020-01-01T00:00:00Z' },
    })
    assignmentsMock.getQuestions.mockResolvedValue({
      data: [10, 20, 30].map(id => ({
        id, title: `题目 ${id}`, description: '描述', starter_code: `code_${id}`,
        public_cases: [], grading_mode: 'legacy',
      })),
    })
    assignmentsMock.myProgress.mockResolvedValue({ data: { items: [] } })

    const wrapper = track(mount(AssignmentDetailView, {
      global: { stubs: { AppLayout: { template: '<main><slot /></main>' } } },
    }))
    await flushPromises()

    expect(wrapper.find('.deadline-banner.closed').exists()).toBe(true)
    expect(wrapper.find('.question-switcher').exists()).toBe(true)

    const navButtons = () => wrapper.findAll('.mobile-nav-step button').map(b => b.text())
    expect(navButtons()).toEqual(['下一题'])

    // Q1 -> Q2
    await wrapper.findAll('.mobile-nav-step button').find(b => b.text() === '下一题').trigger('click')
    expect(navButtons()).toEqual(['上一题', '下一题'])

    // Q2 -> Q3
    await wrapper.findAll('.mobile-nav-step button').find(b => b.text() === '下一题').trigger('click')
    expect(navButtons()).toEqual(['上一题'])
    expect(wrapper.text()).toContain('题目 30')
  })
})

describe('DashboardView module experiment deadlines & entry-window gates (UI-14)', () => {
  it('UI-14: unscoped view preserves deadlines, filters not_open/archived, and disables ended non-enterable experiments', async () => {
    const nowMs = Date.now()
    const inTwoHours = new Date(nowMs + 2 * 3600 * 1000).toISOString()
    const futureOpen = new Date(nowMs + 48 * 3600 * 1000).toISOString()
    const pastDeadline = new Date(nowMs - 24 * 3600 * 1000).toISOString()

    useAuthStore().setUser({ id: 1, username: 'stu', real_name: '测试生', role: 'student' })
    academicsMock.listTerms.mockResolvedValue({
      data: { items: [{ id: 2, name: '2026秋', start_date: '2026-01-01', end_date: '2027-01-01', status: 'active' }] },
    })
    accountMock.profile.mockResolvedValue({ data: { administrative_class: { id: 1, name: '1班' } } })
    dashboardMock.student.mockResolvedValue({
      data: {
        summary: { course_count: 1, pending_assignment_count: 0, upcoming_exam_count: 0, unread_announcement_count: 0 },
        priority_items: [],
        continue_learning: null,
        courses: [{
          id: 2, title: '机器学习', route: '/student/courses/2',
          course_offerings: [{ id: 21, academic_term_id: 2, class_name: 'A班', status: 'active' }],
        }],
        recent_feedback: [],
        announcements: [],
      },
    })
    assignmentsMock.list.mockResolvedValue({ data: { items: [] } })
    examsMock.list.mockResolvedValue({ data: { items: [] } })
    experimentsMock.listRecords.mockResolvedValue({ data: { items: [] } })
    offeringsMock.experiments.mockResolvedValue({ data: { items: [] } })
    experimentsMock.listStudentCatalog.mockResolvedValue({
      data: {
        items: [
          {
            id: 101, name: '进行中模块实验', offering_id: 21, course_title: '机器学习',
            learning_status: 'not_started', deadline: inTwoHours, window_status: 'open',
            access_status: 'open', can_enter: true,
          },
          {
            id: 102, name: '未开放模块实验', offering_id: 21, course_title: '机器学习',
            learning_status: 'not_started', opens_at: futureOpen, deadline: null,
            window_status: 'not_open', access_status: 'not_open', can_enter: false,
            unavailable_reason: '尚未到达开放时间',
          },
          {
            id: 103, name: '已截止模块实验', offering_id: 21, course_title: '机器学习',
            learning_status: 'not_started', deadline: pastDeadline,
            window_status: 'ended', access_status: 'ended', can_enter: false,
            unavailable_reason: '已过开放截止时间',
          },
          {
            id: 104, name: '归档不可进实验', offering_id: 21, course_title: '机器学习',
            learning_status: 'not_started', deadline: null,
            window_status: 'open', access_status: 'read_only', can_enter: false,
            unavailable_reason: '当前学期或教学班已归档，不可继续作答',
          },
        ],
      },
    })

    const wrapper = track(mount(DashboardView, {
      global: {
        stubs: {
          AppLayout: { template: '<main><slot /></main>' },
          RouterLink: { props: ['to'], template: '<a><slot /></a>' },
          WsDrawer: { props: ['modelValue'], template: '<div v-if="modelValue"><slot /></div>' },
        },
      },
    }))
    await flushPromises()

    // Pending tab: only 进行中模块实验 (with urgent due date)
    expect(wrapper.text()).toContain('进行中模块实验')
    expect(wrapper.text()).not.toContain('未开放模块实验')
    expect(wrapper.text()).not.toContain('已截止模块实验')
    expect(wrapper.text()).not.toContain('归档不可进实验')
    expect(wrapper.find('.task-col-due.is-urgent').exists()).toBe(true)

    // All tab: 已截止模块实验 appears as disabled (cannot route to 409 error page); not_open & archived remain hidden
    await wrapper.get('[data-task-tab="all"]').trigger('click')
    expect(wrapper.text()).toContain('已截止模块实验')
    expect(wrapper.text()).not.toContain('未开放模块实验')
    expect(wrapper.text()).not.toContain('归档不可进实验')

    const endedRow = wrapper.findAll('.task-row').find(r => r.text().includes('已截止模块实验'))
    expect(endedRow.get('.task-action-btn').element.disabled).toBe(true)
    expect(endedRow.get('.task-title-btn').element.disabled).toBe(true)
    expect(endedRow.text()).toContain('已截止')
  })
})

describe('CourseDetailView grades offeringId forwarding (UI-40)', () => {
  it.each([
    ['未指定班级时使用课程默认班级', {}, '42'],
    ['指定往期成绩班级时不被当前授课班级替换', { offering_id: '31' }, '31'],
    ['无权查看指定班级时不回退到其他班级', { offering_id: '99' }, null],
  ])('UI-40: %s', async (_label, query, expected) => {
    routerState.route.path = '/student/courses/7'
    routerState.route.params = { id: '7' }
    routerState.route.query = reactive({ tab: 'grades', ...query })
    useAuthStore().setUser({ id: 1, username: 'stu', real_name: '测试生', role: 'student' })

    coursesMock.get.mockResolvedValue({
      data: {
        id: 7, title: '机器学习导论', status: 'published', is_enrolled: true,
        course_offerings: [
          { id: 42, course_id: 7, name: '1班', status: 'active' },
          { id: 43, course_id: 7, name: '2班', status: 'active' },
        ],
      },
    })
    coursesMock.getChapters.mockResolvedValue({ data: { items: [] } })
    offeringsMock.experiments.mockResolvedValue({ data: { items: [] } })
    assignmentsMock.list.mockResolvedValue({ data: { items: [] } })
    examsMock.list.mockResolvedValue({ data: { items: [] } })
    progressMock.getCourse.mockResolvedValue({ data: { total: 0, completed: 0, percent: 0, items: [] } })
    dashboardMock.student.mockResolvedValue({ data: { summary: {}, priority_items: [], recent_feedback: [], announcements: [], courses: [] } })
    gradebookMock.offerings.mockResolvedValue({
      data: {
        items: [
          { id: 42, course_id: 7, course_title: '机器学习导论', class_name: '1班' },
          { id: 43, course_id: 7, course_title: '机器学习导论', class_name: '2班' },
          { id: 31, course_id: 7, course_title: '机器学习导论', class_name: '往期班', read_only: true },
        ],
      },
    })
    gradebookMock.read.mockResolvedValue({ data: { snapshot: null } })
    gradebookMock.snapshots.mockResolvedValue({ data: { items: [] } })

    const wrapper = track(mount(CourseDetailView, {
      global: { stubs: { AppLayout: { template: '<main><slot /></main>' } } },
    }))
    await flushPromises()

    if (expected === null) {
      expect(wrapper.text()).toContain('指定班级不属于当前课程或无权查看')
      expect(gradebookMock.read).not.toHaveBeenCalled()
      expect(gradebookMock.snapshots).not.toHaveBeenCalled()
      return
    }
    expect(gradebookMock.read).toHaveBeenCalledWith(expected)
    expect(gradebookMock.snapshots).toHaveBeenCalledWith(expected)
    expect(gradebookMock.read.mock.calls.every(([id]) => id === expected)).toBe(true)
    expect(wrapper.text()).not.toContain('请选择本课程的班级与学期')
  })
})

describe('Stores regressions (UI-06, UI-07, UI-08, UI-36)', () => {
  it('UI-06: studentContext.selectCourse(cid, null) resolves term offeringId and preserves currentEntry/currentOffering', async () => {
    academicsMock.listTerms.mockResolvedValue({
      data: { items: [{ id: 2, name: '2026秋', status: 'active' }], total: 1 },
    })
    dashboardMock.student.mockResolvedValue({
      data: {
        courses: [{
          id: 2, title: '机器学习', route: '/student/courses/2',
          course_offerings: [
            { id: 21, academic_term_id: 2, class_name: 'A班', teacher_name: '张老师', status: 'active' },
          ],
        }],
        announcements: [], priority_items: [], recent_feedback: [],
      },
    })

    const ctx = useStudentContext()
    ctx.setOwner(7)
    await ctx.load()
    ctx.clearCourseSelection()
    expect(ctx.state.offeringId).toBeNull()

    await ctx.selectCourse(2, null)
    expect(ctx.state.courseId).toBe(2)
    expect(ctx.state.offeringId).toBe(21)
    expect(ctx.currentEntry.value?.offeringId).toBe(21)
    expect(ctx.currentOffering.value?.id).toBe(21)
  })

  it('UI-07: studio.moveCellTo downward drag reorder matches visual preview coordinates', () => {
    const store = useStudioStore()
    store.cells = [
      { id: 'A', type: 'code', source: '1', order: 0 },
      { id: 'B', type: 'code', source: '2', order: 1 },
      { id: 'C', type: 'code', source: '3', order: 2 },
    ]
    store.moveCellTo('A', 2)
    expect(store.sortedCells.map(c => c.id)).toEqual(['B', 'A', 'C'])
  })

  it('UI-08: experiment.executeAllCells stops on failure/cancellation and aborts on destroy()', async () => {
    const store = useExperimentStore()
    store.recordId = 55
    store.recordRevision = 1
    store.cells = [
      { id: 'c1', type: 'code', source: '1', student_editable: true },
      { id: 'c2', type: 'code', source: '2', student_editable: true },
    ]
    store.cellCheckTargets = ['c2']

    // Failure / cancel stops loop immediately
    experimentsMock.executeCell.mockResolvedValueOnce({ data: { execution_id: 1, timeout_seconds: 60 } })
    experimentsMock.getExecution.mockResolvedValueOnce({ data: { id: 1, status: 'cancelled' } })
    await store.executeAllCells()
    expect(experimentsMock.executeCell).toHaveBeenCalledTimes(1)
    expect(labsMock.checkCell).not.toHaveBeenCalled()

    // destroy() mid-flight invalidates loop and clears recordId
    vi.clearAllMocks()
    const firstExec = deferred()
    experimentsMock.executeCell.mockReturnValueOnce(firstExec.promise)
    const runAll = store.executeAllCells()
    store.destroy()
    expect(store.recordId).toBeNull()
    firstExec.resolve({ data: { execution_id: 2, timeout_seconds: 60 } })
    await runAll
    expect(experimentsMock.executeCell).toHaveBeenCalledTimes(1)
    expect(labsMock.checkCell).not.toHaveBeenCalled()
  })

  it('UI-36: progression.recover() preserves detailed waitForRecovery() error_message', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    const exp = useExperimentStore()
    exp.recordId = 101
    exp.recordRevision = 3
    vi.spyOn(exp, 'flushSave').mockResolvedValue(true)

    labProgressionMock.getProgression
      .mockResolvedValueOnce({
        data: {
          enabled: true, record_revision: 3, progression_revision: 5,
          can_edit: true, can_execute: true, can_submit: false,
          kernel_state: 'needs_recovery', active_task: null,
          stages: [{ id: 's1', title: '关1', required: true, cell_ids: ['c1'], state: 'available' }],
        },
      })
      .mockResolvedValueOnce({
        data: {
          enabled: true, record_revision: 3, progression_revision: 5,
          can_edit: true, can_execute: true, can_submit: false,
          kernel_state: 'needs_recovery', active_task: null,
          recovery: { status: 'failed', error_message: '第 2 格 NameError: x 未定义' },
          stages: [{ id: 's1', title: '关1', required: true, cell_ids: ['c1'], state: 'available' }],
        },
      })
    labProgressionMock.createRecovery.mockResolvedValueOnce({ data: { id: 9 } })

    const prog = useProgressionStore()
    await prog.open(101)
    const promise = prog.recover()
    await vi.advanceTimersByTimeAsync(2600)
    const ok = await promise
    expect(ok).toBe(false)
    expect(prog.error).toBe('第 2 格 NameError: x 未定义')
  })
})

describe('Read-only experiment gating across stores, labs, and notebook components (UI-11)', () => {
  it('UI-11 (stores): experiment and progression stores block all mutations when recordReadOnly is true', async () => {
    const exp = useExperimentStore()
    exp.recordId = 88
    exp.recordRevision = 2
    exp.recordReadOnly = true
    exp.cells = [{ id: 'c1', type: 'code', source: 'x=1', student_editable: true }]
    exp.cellCheckTargets = ['c1']

    await exp.executeAllCells()
    await exp.restartKernel()
    expect(experimentsMock.executeCell).not.toHaveBeenCalled()
    expect(labsMock.checkCell).not.toHaveBeenCalled()
    expect(experimentsMock.restart).not.toHaveBeenCalled()

    labProgressionMock.getProgression.mockResolvedValueOnce({
      data: {
        enabled: true, record_revision: 2, progression_revision: 3,
        can_edit: true, can_execute: true, can_submit: true,
        kernel_state: 'needs_recovery', active_task: null,
        stages: [{ id: 's1', title: '关1', required: true, cell_ids: ['c1'], state: 'not_passed' }],
      },
    })
    const prog = useProgressionStore()
    await prog.open(88)
    expect(prog.canEdit).toBe(false)
    expect(prog.canExecute).toBe(false)
    expect(prog.canSubmit).toBe(false)
    expect(prog.notebookReadonly).toBe(true)
    expect(prog.canRunStage(prog.stages[0])).toBe(false)
    expect(prog.canRetryCheck(prog.stages[0])).toBe(false)
    expect(prog.canRecover()).toBe(false)
    expect(await prog.recover()).toBe(false)
    expect(labProgressionMock.createRecovery).not.toHaveBeenCalled()
  })

  it('UI-11 (LabStudentPanel & LabSubmissionFeedback): disables mutating controls and passes readOnly to feedback', async () => {
    const exp = useExperimentStore()
    exp.recordId = 5
    exp.recordRevision = 3
    exp.recordReadOnly = true
    const cfg = { ...defaultConfig('tabular_classification'), allow_external: true, require_platform_training: false }
    labsMock.getOverview.mockResolvedValue({
      data: {
        enabled: true,
        assessment: { id: 4, version: 1, config: cfg },
        attempts_used: 1,
        max_submissions: 5,
        runs: [{ id: 12, kind: 'train', status: 'running', result: {} }],
        artifacts: [{ id: 8, status: 'ready', source: 'platform', files: [] }],
        submissions: [{ id: 7, attempt_number: 1, enabled: true, grade: { id: 3, total: 80 } }],
      },
    })
    labsMock.getSubmission.mockResolvedValue({
      data: { id: 7, enabled: true, grade: { id: 3, total: 80 }, review_requested: false },
    })

    const wrapper = track(mount(LabStudentPanel))
    await flushPromises()

    const findBtn = (txt) => wrapper.findAll('button').find(b => b.text().includes(txt))
    expect(findBtn('已有训练任务进行中').element.disabled).toBe(true)
    expect(findBtn('公开验证').element.disabled).toBe(true)
    expect(findBtn('保存并正式提交').element.disabled).toBe(true)
    expect(findBtn('删除成果').element.disabled).toBe(true)
    expect(wrapper.get('input[type="file"]').element.disabled).toBe(true)
    expect(findBtn('取消任务')).toBeUndefined()

    // Also verify non-running train button is disabled on recordReadOnly
    labsMock.getOverview.mockResolvedValueOnce({
      data: {
        enabled: true,
        assessment: { id: 4, version: 1, config: cfg },
        attempts_used: 0,
        max_submissions: 5,
        runs: [],
        artifacts: [{ id: 8, status: 'ready', source: 'platform', files: [] }],
        submissions: [{ id: 7, attempt_number: 1, enabled: true, grade: { id: 3, total: 80 } }],
      },
    })
    await wrapper.vm.load()
    await flushPromises()
    expect(findBtn('保存并开始训练').element.disabled).toBe(true)

    // Open feedback: appeal form must NOT render when recordReadOnly is true
    await findBtn('第 1 次').trigger('click')
    await flushPromises()
    expect(wrapper.find('.appeal-form').exists()).toBe(false)
    expect(wrapper.find('.review-readonly').exists()).toBe(true)
  })

  it('UI-11 (NotebookPlayer & StageProgressionPanel): disables 运行全部, 检查本关, 重启 Kernel, and stage actions on recordReadOnly', async () => {
    experimentsMock.ensureForModule.mockResolvedValue({ data: { id: 101, record_revision: 3 } })
    experimentsMock.getRecordDetail.mockResolvedValue({
      data: {
        id: 101, record_revision: 3, entry_name: '只读分关实验',
        lab_enabled: true, progression_enabled: true, read_only: true,
        cells: [{ id: 'c1', type: 'code', source: 'x = 1', order: 0, student_editable: true }],
      },
    })
    experimentsMock.listSubmissions.mockResolvedValue({ data: { items: [], total: 0 } })
    experimentsMock.getActiveExecution.mockResolvedValue({ data: { execution: null } })
    labsMock.getOverview.mockResolvedValue({
      data: { enabled: true, assessment: { version: 1, config: { task_type: 'notebook' } }, attempts_used: 0, max_submissions: 3, runs: [], submissions: [], artifacts: [] },
    })
    labProgressionMock.getProgression.mockResolvedValue({
      data: {
        enabled: true, record_revision: 3, progression_revision: 5,
        can_edit: true, can_execute: true, can_submit: true,
        kernel_state: 'needs_recovery', active_task: null,
        stages: [{ id: 's1', title: '关1', required: true, cell_ids: ['c1'], state: 'not_passed', checks: [] }],
      },
    })

    const CodeCellStub = defineComponent({
      props: {
        cell: { type: Object, required: true },
        readonly: { type: Boolean, default: false },
        disabled: { type: Boolean, default: false },
      },
      template: '<div />',
    })
    const pinia = createPinia()
    setActivePinia(pinia)
    const wrapper = track(mount(NotebookPlayer, {
      props: { mode: 'module', entryId: 7 },
      global: {
        plugins: [pinia],
        stubs: { CodeCell: CodeCellStub, MarkdownCell: true, AppIcon: true },
      },
    }))
    await flushPromises()

    // Open More menu
    await wrapper.get('.menu-trigger').trigger('click')
    const findBtn = (txt) => wrapper.findAll('button').find(b => b.text().trim() === txt)
    expect(findBtn('检查本关').element.disabled).toBe(true)
    expect(findBtn('全部运行').element.disabled).toBe(true)
    expect(findBtn('重启 Kernel').element.disabled).toBe(true)
    expect(findBtn('运行当前关').element.disabled).toBe(true)
    expect(findBtn('运行全部').element.disabled).toBe(true)
    expect(findBtn('运行本关').element.disabled).toBe(true)
    expect(findBtn('一键恢复前置状态').element.disabled).toBe(true)
    expect(findBtn('重试检查')).toBeUndefined()
    expect(wrapper.findAll('button').filter(b => b.text().trim() === '提交实验').every(b => b.element.disabled)).toBe(true)
  })
})

describe('LabRunCard & LabAssessmentPanel run switching (UI-42)', () => {
  it('UI-42: clears old logs/detail/polling timer when props.run.id changes without remount and LabAssessmentPanel keys LabRunCard', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    labsMock.getRun.mockImplementation((id) => {
      if (id === 10) {
        return Promise.resolve({ data: { id: 10, status: 'running', logs: 'stale-run-10-log', result: { elapsed_seconds: 99 } } })
      }
      return Promise.resolve({ data: { id: 11, status: 'succeeded', logs: 'fresh-run-11-log', result: { elapsed_seconds: 5 } } })
    })

    const wrapper = track(mount(LabRunCard, {
      props: { run: { id: 10, kind: 'train', status: 'running', result: {} } },
    }))
    const details = wrapper.get('details')
    details.element.open = true
    await vi.advanceTimersByTimeAsync(0)
    await flushPromises()
    expect(labsMock.getRun).toHaveBeenCalledTimes(1)
    expect(labsMock.getRun).toHaveBeenCalledWith(10)
    expect(wrapper.get('pre').text()).toBe('stale-run-10-log')

    // Switch to a new run id on the same instance (run 10 had a 5s polling timer scheduled)
    await wrapper.setProps({ run: { id: 11, kind: 'train', status: 'succeeded', result: {} } })
    await flushPromises()

    expect(labsMock.getRun).toHaveBeenLastCalledWith(11)
    expect(wrapper.get('pre').text()).toBe('fresh-run-11-log')

    // Advancing timers well past 5s must NEVER poll old run 10 again
    await vi.advanceTimersByTimeAsync(15_000)
    expect(labsMock.getRun.mock.calls.filter(([id]) => id === 10)).toHaveLength(1)
    expect(labsMock.getRun).toHaveBeenCalledTimes(2)

    const panelSrc = readFileSync(
      resolve(process.cwd(), 'src/components/labs/LabAssessmentPanel.vue'),
      'utf8',
    )
    expect(panelSrc).toContain('<LabRunCard v-if="referenceRun" :key="referenceRun.id" :run="referenceRun" />')
    expect(panelSrc).toContain('<LabRunCard v-if="baseline" :key="baseline.id" :run="baseline" />')
  })
})

describe('StudioEditor unsaved teaching dataset leave guard (UI-43)', () => {
  it('UI-43: includes dataDirty in hasUnsavedChanges for beforeunload, goBack, and route leave guard', async () => {
    environmentsMock.listAvailable.mockResolvedValue({ data: [] })
    studioMock.getTemplate.mockResolvedValue({
      data: {
        id: 9, name: '实验模板', status: 'draft', draft_revision: 1,
        lesson_id: 12, module_id: null, draft_cells: [{ id: 'c1', type: 'code', source: 'x=1', order: 0 }],
      },
    })
    labsMock.getAssessment.mockResolvedValue({
      data: { draft: { status: 'draft', config: { task_type: 'notebook', dataset_id: 1 } } },
    })

    const DatasetPanelStub = defineComponent({
      name: 'NotebookDatasetPanel',
      props: { modelValue: { type: [Number, String, null], default: null } },
      emits: ['update:modelValue'],
      template: '<button type="button" class="change-ds" @click="$emit(\'update:modelValue\', 2)">换数据集</button>',
    })

    const wrapper = track(mount(StudioEditor, {
      props: { templateId: 9 },
      global: {
        stubs: {
          CodeCell: true,
          MarkdownCell: true,
          AppIcon: true,
          TeacherActionMenu: true,
          ExperimentSettingsWizard: true,
          NotebookDatasetPanel: DatasetPanelStub,
        },
      },
    }))
    await flushPromises()

    // Switch to 教学数据 tab and change dataset selection (only dataDirty becomes true)
    const dataTabBtn = wrapper.findAll('button').find(b => b.text().includes('教学数据'))
    await dataTabBtn.trigger('click')
    await flushPromises()
    await wrapper.get('.change-ds').trigger('click')
    await nextTick()

    expect(useStudioStore().dirty).toBe(false)

    // beforeunload must block unload
    const ev = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(ev)
    expect(ev.defaultPrevented).toBe(true)

    // route leave guard must prompt instead of returning true immediately
    const leaveResult = routerState.leaveHook()
    expect(leaveResult).toBeInstanceOf(Promise)
    await nextTick()
    expect(wrapper.text()).toContain('确定离开吗？未保存的内容将丢失。')
  })
})

describe('StageProgressionPanel read-only contract (UI-11)', () => {
  it('UI-11: StageProgressionPanel hides retry-check and disables all mutating controls when experiment.recordReadOnly is true', async () => {
    const exp = useExperimentStore()
    exp.recordId = 101
    exp.recordRevision = 3
    exp.recordReadOnly = true
    exp.cells = [{ id: 'c1', type: 'code', source: 'a=1', order: 0, student_editable: true }]
    labProgressionMock.getProgression.mockResolvedValue({
      data: {
        enabled: true, record_revision: 3, progression_revision: 7,
        can_edit: true, can_execute: true, can_submit: true,
        kernel_state: 'ready', active_task: null,
        stages: [
          { id: 's1', title: '关1', required: true, cell_ids: ['c1'], state: 'not_passed', checks: [] },
        ],
      },
    })
    const prog = useProgressionStore()
    await prog.open(101)
    const wrapper = track(mount(StageProgressionPanel))
    await flushPromises()
    expect(wrapper.findAll('button').find(b => b.text().includes('运行当前关')).element.disabled).toBe(true)
    expect(wrapper.findAll('button').find(b => b.text().includes('运行全部')).element.disabled).toBe(true)
    expect(wrapper.findAll('button').find(b => b.text().includes('提交实验')).element.disabled).toBe(true)
    expect(wrapper.findAll('button').find(b => b.text().includes('重试检查'))).toBeUndefined()
  })
})
