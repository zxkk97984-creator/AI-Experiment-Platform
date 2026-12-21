import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'

const envApi = vi.hoisted(() => ({
  getEditorOptions: vi.fn(),
  getBuildReadiness: vi.fn(),
  getProfile: vi.fn(),
  createProfile: vi.fn(),
  saveDraft: vi.fn(),
  buildDraft: vi.fn(),
  publish: vi.fn(),
  retryBuild: vi.fn(),
  updateProfile: vi.fn(),
  getBuildLog: vi.fn(),
}))

const expApi = vi.hoisted(() => ({
  ensureForLesson: vi.fn(),
  ensureForModule: vi.fn(),
  getRecordDetail: vi.fn(),
  saveCells: vi.fn(),
  executeCell: vi.fn(),
  getExecution: vi.fn(),
  getActiveExecution: vi.fn(),
  cancelExecution: vi.fn(),
  restart: vi.fn(),
  interrupt: vi.fn(),
}))

const notifApi = vi.hoisted(() => ({
  list: vi.fn(),
  markRead: vi.fn(),
  markAllRead: vi.fn(),
}))

const practiceApi = vi.hoisted(() => ({
  getSubmission: vi.fn(),
  getSettings: vi.fn(),
  getAiPreflight: vi.fn(),
  updateSettings: vi.fn(),
  createProblem: vi.fn(),
  updateProblem: vi.fn(),
  getProblem: vi.fn(),
  publishProblem: vi.fn(),
  archiveProblem: vi.fn(),
}))

const gradebookApi = vi.hoisted(() => ({
  offerings: vi.fn(),
  getBook: vi.fn(),
  snapshots: vi.fn(),
  entries: vi.fn(),
}))

const assignmentsApi = vi.hoisted(() => ({
  get: vi.fn(),
  myProgress: vi.fn(),
  getQuestions: vi.fn(),
}))

const judgeApi = vi.hoisted(() => ({
  submit: vi.fn(),
  getResult: vi.fn(),
  listSubmissions: vi.fn(),
}))

vi.mock('../../api/environments.js', () => ({ environmentsAPI: envApi }))
vi.mock('../../api/experiments.js', () => ({ experimentsAPI: expApi }))
vi.mock('../../api/notifications.js', () => ({ notificationsAPI: notifApi }))
vi.mock('../../api/practice.js', () => ({
  practiceAPI: practiceApi,
  adminPracticeAPI: practiceApi,
}))
vi.mock('../../api/gradebook.js', () => ({ gradebookAPI: gradebookApi }))
vi.mock('../../api/assignments.js', () => ({ assignmentsAPI: assignmentsApi }))
vi.mock('../../api/judge.js', () => ({ judgeAPI: judgeApi }))

import {
  clearDraftSources,
  discardAndLeave,
  hasDirtyDrafts,
  installLeaveGuard,
  registerDraftSource,
  useLeaveGuard,
} from '../../composables/useLeaveGuard.js'
import EnvironmentEditorPanel from '../../components/admin/environment/EnvironmentEditorPanel.vue'
import NotificationsView from '../teacher/NotificationsView.vue'
import PracticeSubmissionView from '../student/PracticeSubmissionView.vue'
import PracticeSettingsView from '../admin/PracticeSettingsView.vue'
import PracticeProblemEditView from '../admin/PracticeProblemEditView.vue'
import { useExperimentStore } from '../../stores/experiment.js'

enableAutoUnmount(afterEach)

describe('Stage 6 audit frontend regressions (P2-29..P2-37)', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    clearDraftSources()
    setActivePinia(createPinia())
  })

  afterEach(() => {
    vi.useRealTimers()
    clearDraftSources()
  })

  // P2-30: Router-level leave guard intercepts programmatic router.push & RouterLink
  it('P2-30: installLeaveGuard blocks programmatic navigation when dirty and proceeds on discard', async () => {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/edit', component: { template: '<div>edit</div>' } },
        { path: '/list', component: { template: '<div>list</div>' } },
      ],
    })
    installLeaveGuard(router)
    await router.push('/edit')
    await router.isReady()

    let dirty = true
    const unregister = registerDraftSource('p2-30-test', {
      label: '未保存表单',
      isDirty: () => dirty,
    })

    const guard = useLeaveGuard()
    await router.push('/list')
    expect(router.currentRoute.value.path).toBe('/edit')
    expect(guard.state.open).toBe(true)
    expect(guard.state.dirtyLabels).toContain('未保存表单')

    discardAndLeave()
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/list')
    expect(guard.state.open).toBe(false)

    dirty = false
    unregister()
  })

  // P2-31: EnvironmentEditorPanel guards profile switching & preserves dirty edits during polling
  it('P2-31: EnvironmentEditorPanel protects dirty draft on profile switch and 2.5s build polling', async () => {
    vi.useFakeTimers()
    const profile1 = {
      id: 1,
      slug: 'env-1',
      display_name: '环境一',
      description: '描述一',
      status: 'active',
      current_version: null,
      draft: {
        profile_id: 1,
        revision: 1,
        state: 'building',
        python_version: '3.12',
        minimum_memory_mb: 256,
        requested_spec: { schema_version: 1, python_packages: [], system_packages: [] },
        capabilities: { can_edit_draft: true, can_edit_profile: true, can_build: false },
      },
      versions: [],
      capabilities: { can_edit_draft: true, can_edit_profile: true },
    }
    const profile2 = {
      ...profile1,
      id: 2,
      slug: 'env-2',
      display_name: '环境二',
      draft: { ...profile1.draft, profile_id: 2, state: 'editing' },
    }

    envApi.getEditorOptions.mockResolvedValue({
      data: { python_versions: ['3.11', '3.12'], default_python_version: '3.12', default_memory_mb: 256 },
    })
    envApi.getBuildReadiness.mockResolvedValue({ data: { ready: true, checks: {} } })
    envApi.getProfile.mockImplementation((id) => Promise.resolve({
      data: JSON.parse(JSON.stringify(id === 1 ? profile1 : profile2)),
    }))

    const wrapper = mount(EnvironmentEditorPanel, {
      props: { profiles: [profile1, profile2] },
      global: { plugins: [createPinia()], stubs: { teleport: true } },
    })
    await flushPromises()

    // Edit display_name (profileDirty becomes true)
    const editInput = wrapper.find('#v2-profile-name')
    expect(editInput.exists()).toBe(true)
    await editInput.setValue('管理员修改后的名称')
    expect(hasDirtyDrafts()).toBe(true)

    // Advance 2.5s build polling -> server returns old '环境一', local edit MUST NOT be overwritten
    await vi.advanceTimersByTimeAsync(2600)
    await flushPromises()
    expect(editInput.element.value).toBe('管理员修改后的名称')

    // Click profile 2 -> leave guard dialog opens instead of silently switching
    const guard = useLeaveGuard()
    const switchBtn = wrapper.findAll('.profile-table tbody tr')[1].find('button')
    await switchBtn.trigger('click')
    expect(guard.state.open).toBe(true)
    expect(envApi.getProfile).not.toHaveBeenCalledWith(2, expect.anything())

    // Confirm discard -> now switches to profile 2
    discardAndLeave()
    await flushPromises()
    expect(envApi.getProfile).toHaveBeenCalledWith(2, expect.anything())
  })

  // P2-32: experiment store ignores stale poll errors/responses after restartKernel or record switch
  it('P2-32: experiment store ignores stale poll catch and late response after restartKernel', async () => {
    const store = useExperimentStore()
    store.recordId = 10
    store.cells = [{ id: 'c1', type: 'code', source: 'x=1', outputs: null, isRunning: false, student_editable: true }]

    let rejectPoll
    expApi.executeCell.mockResolvedValue({ data: { execution_id: 101, timeout_seconds: 30 } })
    expApi.getExecution.mockImplementation(() => new Promise((_res, rej) => { rejectPoll = rej }))
    expApi.restart.mockResolvedValue({ data: { ok: true } })

    const execPromise = store.executeCell('c1', false)
    await flushPromises()
    expect(store.executingCellId).toBe('c1')
    expect(store.activeExecutionId).toBe(101)

    // Restart kernel while poll 101 is still in flight
    await store.restartKernel()
    expect(store.executingCellId).toBeNull()
    expect(store.activeExecutionId).toBeNull()

    // Start a brand-new execution state on current record, then reject the OLD poll 101
    store.executingCellId = 'c1'
    store.activeExecutionId = 202
    rejectPoll(new Error('network glitch'))
    await execPromise
    await flushPromises()

    // Stale catch MUST NOT clear new execution or write error notice
    expect(store.executingCellId).toBe('c1')
    expect(store.activeExecutionId).toBe(202)
    expect(store.executionNotices.c1).toBeUndefined()
  })

  // P2-33: NotificationsView sends type filter to server API for teaching / announcement tabs
  it('P2-33: NotificationsView passes type filter to server API for teaching and announcement tabs', async () => {
    notifApi.list.mockResolvedValue({
      data: { items: [], unread_count: 2, total: 0, page: 1, page_size: 20, has_more: false },
    })
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/teacher/notifications', component: NotificationsView }],
    })
    await router.push('/teacher/notifications')
    await router.isReady()

    const wrapper = mount(NotificationsView, {
      global: {
        plugins: [router, createPinia()],
        stubs: { AppLayout: { template: '<div><slot /></div>' } },
      },
    })
    await flushPromises()
    expect(notifApi.list).toHaveBeenLastCalledWith({
      page: 1,
      page_size: 20,
      unread_only: undefined,
      type: undefined,
    })

    const tabs = wrapper.findAll('[role="tab"]')
    await tabs.find((b) => b.text().includes('课程公告')).trigger('click')
    await flushPromises()
    expect(notifApi.list).toHaveBeenLastCalledWith({
      page: 1,
      page_size: 20,
      unread_only: undefined,
      type: 'announcement',
    })

    await tabs.find((b) => b.text().includes('教学任务')).trigger('click')
    await flushPromises()
    expect(notifApi.list).toHaveBeenLastCalledWith({
      page: 1,
      page_size: 20,
      unread_only: undefined,
      type: 'teaching',
    })
  })

  // P2-34: PracticeSubmissionView preserves data & retries polling on transient poll failure
  it('P2-34: PracticeSubmissionView preserves submission and continues polling after transient poll error', async () => {
    vi.useFakeTimers()
    const runningSub = {
      id: 301,
      problem: { id: 12, title: '两数之和', grading_mode: 'ai' },
      code: 'def solution(a, b): return a + b',
      grading_mode: 'ai',
      grading_status: 'running',
      score: null,
      max_score: 100,
      created_at: '2026-12-21T10:00:00Z',
    }
    const doneSub = { ...runningSub, grading_status: 'completed', score: 95 }

    practiceApi.getSubmission
      .mockResolvedValueOnce({ data: runningSub })
      .mockRejectedValueOnce(new Error('temporary 502'))
      .mockResolvedValueOnce({ data: doneSub })

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/student/practice/submissions/:id', component: PracticeSubmissionView },
        { path: '/student/practice/mine', component: { template: '<div />' } },
      ],
    })
    await router.push('/student/practice/submissions/301')
    await router.isReady()

    const wrapper = mount(PracticeSubmissionView, {
      global: {
        plugins: [router, createPinia()],
        stubs: { Teleport: true, AppLayout: { template: '<div><slot /></div>' } },
      },
    })
    await flushPromises()
    expect(wrapper.text()).toContain('两数之和')

    // First poll at 3s fails transiently: submission stays visible, lightweight retry notice shown
    await vi.advanceTimersByTimeAsync(3100)
    await flushPromises()
    expect(wrapper.text()).toContain('两数之和')
    expect(wrapper.text()).toContain('自动刷新暂时受阻')

    // Backoff retry at 6s succeeds and displays final score 95
    await vi.advanceTimersByTimeAsync(6100)
    await flushPromises()
    expect(wrapper.text()).toContain('95 / 100')
    expect(wrapper.text()).not.toContain('自动刷新暂时受阻')
  })

  // P2-35: PracticeSettingsView renders ai_budget usage & exhausted notice from backend contract
  it('P2-35: PracticeSettingsView displays ai_budget usage and exhausted notice', async () => {
    practiceApi.getSettings.mockResolvedValue({
      data: {
        grading_mode: 'ai',
        daily_submission_cap_per_student: 20,
        daily_ai_budget_tokens: 100000,
        daily_ai_budget_amount: 50,
        max_concurrent_practice_jobs: 4,
      },
    })
    practiceApi.getAiPreflight.mockResolvedValue({
      data: {
        ready: true,
        ai_service_ready: true,
        problems: [],
        queue: { queued: 0, running: 0, max_concurrent: 4 },
        ai_budget: {
          tokens_limit: 100000,
          amount_limit: 50,
          tokens_budget: 100000,
          tokens_used: 100000,
          amount_budget: 50,
          amount_used: 50,
          exhausted: true,
        },
      },
    })
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/admin/practice/settings', component: PracticeSettingsView },
        { path: '/admin/practice/usage', component: { template: '<div />' } },
      ],
    })
    await router.push('/admin/practice/settings')
    await router.isReady()

    const wrapper = mount(PracticeSettingsView, {
      global: {
        plugins: [router, createPinia()],
        stubs: { AppLayout: { template: '<div><slot /></div>' } },
      },
    })
    await flushPromises()
    expect(wrapper.text()).toContain('今日额度已用完')
    expect(wrapper.text()).toContain('今日 AI 用量')
    expect(wrapper.text()).toContain('50.00 / 50.00')
  })

  // P2-37: PracticeProblemEditView exposes function_name with default 'solution' and identifier validation
  it('P2-37: PracticeProblemEditView submits function_name and validates Python identifier', async () => {
    practiceApi.getAiPreflight.mockResolvedValue({ data: { ready: true, problems: [], ai_budget: {} } })
    practiceApi.createProblem.mockResolvedValue({
      data: {
        id: 77,
        title: '两数之和',
        difficulty: 'easy',
        tags: [],
        function_name: 'two_sum',
        prompt: '求和',
        starter_code: '',
        public_cases: [],
        hidden_tests: [],
        status: 'draft',
      },
    })
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/admin/practice/problems/new', component: PracticeProblemEditView },
        { path: '/admin/practice/problems/:id/edit', component: PracticeProblemEditView },
      ],
    })
    await router.push('/admin/practice/problems/new')
    await router.isReady()

    const wrapper = mount(PracticeProblemEditView, {
      global: {
        plugins: [router, createPinia()],
        stubs: { Teleport: true, AppLayout: { template: '<div><slot /></div>' } },
      },
    })
    await flushPromises()

    const fnInput = wrapper.find('input[placeholder="solution"]')
    expect(fnInput.exists()).toBe(true)
    expect(fnInput.element.value).toBe('solution')
    // Starter code placeholder reflects 'solution', not misleading 'solve'
    const starterArea = wrapper.find('textarea.code-textarea')
    expect(starterArea.attributes('placeholder')).toContain('def solution(')

    // Invalid Python identifier rejected
    const titleInput = wrapper.find('input[type="text"]')
    const saveBtn = wrapper.findAll('button.ws-btn').find((b) => b.text().trim() === '保存')
    expect(saveBtn).toBeTruthy()
    await titleInput.setValue('两数之和')
    await fnInput.setValue('123bad')
    await saveBtn.trigger('click')
    await flushPromises()
    expect(practiceApi.createProblem).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('Python 标识符')

    // Valid identifier submitted in payload
    await fnInput.setValue('two_sum')
    expect(starterArea.attributes('placeholder')).toContain('def two_sum(')
    await saveBtn.trigger('click')
    await flushPromises()
    expect(practiceApi.createProblem).toHaveBeenCalledWith(expect.objectContaining({
      title: '两数之和',
      function_name: 'two_sum',
    }))
  })
})
