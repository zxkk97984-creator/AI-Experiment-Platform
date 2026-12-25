/** C03–C05 题目编辑 / 正式判题规则 / 发布前保存与确认测试 */
import { describe, it, expect, vi, beforeEach, afterEach, beforeAll, afterAll } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { webcrypto } from 'node:crypto'
import { useAuthStore } from '../../../stores/auth.js'
import { formatTeachingDateTime, fromTeachingLocal } from '../../../utils/teacherTime.js'

const navigation = vi.hoisted(() => ({
  route: { params: { id: '7' }, query: {}, meta: { role: 'teacher' } },
  push: vi.fn(),
  leaveGuards: [],
}))
const workflow = vi.hoisted(() => ({
  publishPreflight: vi.fn(), confirmPublish: vi.fn(), roster: vi.fn(), exportRoster: vi.fn(),
}))
const appStore = { showToast: vi.fn() }

vi.mock('vue-router', () => ({
  useRoute: () => navigation.route,
  useRouter: () => ({ push: navigation.push }),
  onBeforeRouteLeave: (guard) => { navigation.leaveGuards.push(guard) },
  onBeforeRouteUpdate: vi.fn(),
  createRouter: vi.fn(() => ({
    beforeEach: vi.fn(), afterEach: vi.fn(), beforeResolve: vi.fn(), push: vi.fn(), replace: vi.fn(),
    currentRoute: { value: { path: '/teacher/assignments/7/edit' } },
  })),
  createWebHistory: vi.fn(() => ({})),
}))
vi.mock('../../../api/assignments', () => ({
  assignmentsAPI: {
    importAudienceStudents: vi.fn(), get: vi.fn(), getQuestions: vi.fn(), createQuestion: vi.fn(),
    updateQuestion: vi.fn(), deleteQuestion: vi.fn(), update: vi.fn(), publish: vi.fn(),
  },
}))
vi.mock('../../../api/environments', () => ({
  environmentsAPI: { listAvailable: vi.fn(), getVersionSummary: vi.fn() },
}))
vi.mock('../../../api/judge', () => ({ judgeAPI: { sampleRun: vi.fn() } }))
vi.mock('../../../api/aiGrading.js', () => ({
  aiGradingAPI: {
    getStatus: vi.fn(), getConfig: vi.fn(), updateConfig: vi.fn(), listRubrics: vi.fn(),
    generateRubric: vi.fn(), lockRubric: vi.fn(), generateTestGroups: vi.fn(),
    createSetupJob: vi.fn(), getSetupJob: vi.fn(), retrySetupJob: vi.fn(),
    createTrialRun: vi.fn(), getTrialRun: vi.fn(), enableSetupJob: vi.fn(),
  },
}))
const gradingApi = vi.hoisted(() => ({
  list: vi.fn(), preflight: vi.fn(), detail: vi.fn(), confirm: vi.fn(), activate: vi.fn(), retire: vi.fn(),
  convertPreview: vi.fn(), convertApply: vi.fn(), createDraft: vi.fn(), aiGenerate: vi.fn(),
  encodeLiteral: vi.fn(), decodeLiteral: vi.fn(),
}))
vi.mock('../../../api/gradingVersions.js', () => ({ gradingVersionsAPI: gradingApi, default: gradingApi }))
vi.mock('../../../api/gradebook.js', () => ({ gradebookAPI: { bindingOptions: vi.fn(), changeBinding: vi.fn() } }))
vi.mock('../../../api/offerings.js', () => ({ offeringsAPI: { options: vi.fn(), students: vi.fn(), list: vi.fn(), get: vi.fn() } }))
vi.mock('../../../api/courses.js', () => ({ coursesAPI: { get: vi.fn(), list: vi.fn() } }))
vi.mock('../../../api/users.js', () => ({ usersAPI: { listStudents: vi.fn() } }))
vi.mock('../../../components/grading/assignmentWorkflowApi.js', () => ({
  assignmentWorkflowApi: workflow,
  isNotFound: (error) => error?.response?.status === 404 || error?.response?.status === 405,
}))
vi.mock('../../../stores/app', () => ({ useAppStore: () => appStore }))

import { assignmentsAPI } from '../../../api/assignments.js'
import { environmentsAPI } from '../../../api/environments.js'
import { judgeAPI } from '../../../api/judge.js'
import { aiGradingAPI } from '../../../api/aiGrading.js'
import { gradebookAPI } from '../../../api/gradebook.js'
import { offeringsAPI } from '../../../api/offerings.js'
import { coursesAPI } from '../../../api/courses.js'
import { usersAPI } from '../../../api/users.js'

const envOptions = [
  { profile_id: 1, environment_version_id: 11, slug: 'basic', display_name: 'Python 基础', version_number: 1, packages: [{ pip_name: 'pytest', locked_version: '8.3.4', import_names: ['pytest'] }], minimum_memory_mb: 256 },
  { profile_id: 2, environment_version_id: 22, slug: 'data', display_name: '数据分析', version_number: 1, packages: [{ pip_name: 'numpy', locked_version: '2.1.3', import_names: ['numpy'] }], minimum_memory_mb: 768 },
]
const DUE = '2026-12-18T15:59:00Z' // Asia/Shanghai 2026-12-18 23:59
const draftAssignment = {
  id: 7, title: '列表练习 · 空列表', status: 'draft', course_id: 1,
  offering_id: 5, environment_version_id: 11, import_policy_mode: 'unrestricted', allowed_imports: [],
  audience_mode: 'all_enrolled', audience_class_ids: [], whitelist_student_ids: [], excluded_student_ids: [],
  published_at: null, due_at: DUE, description: '列表练习。',
}
const baseQuestion = {
  id: 55, assignment_id: 7, title: '列表长度', description: '返回列表的长度。', function_name: 'count_items',
  signature: 'def count_items(items: list) -> int', starter_code: 'def count_items(items):\n    pass',
  public_cases: [{ args: [[1, 2]], expected: 2 }], hidden_tests: 'def test_case_1():\n    assert count_items([1]) == 1',
  time_limit_ms: 10000, memory_limit_mb: 256, grading_mode: 'legacy',
}
const secondQuestion = {
  ...baseQuestion, id: 56, title: '二分查找', description: '在有序列表中查找。', function_name: 'binary_search',
  signature: 'def binary_search(nums: list, target: int) -> int', starter_code: 'def binary_search(nums, target):\n    pass',
  public_cases: [{ args: [[1, 2, 3], 2], expected: 1 }], hidden_tests: 'def test_case_1():\n    assert binary_search([1], 1) == 0',
}
const offeringItems = [
  { id: 5, course_id: 1, status: 'active', term_name: '2026 年秋季学期', class_name: '大数据合班', code: 'DEMO-1' },
]
const REV_A = 'a'.repeat(64)
const REV_B = 'b'.repeat(64)
const DUE_1800 = '2026-12-18T10:00:00.000Z'

function serverPreflight(overrides = {}) {
  const revision = overrides.revision ?? REV_B
  const digest = overrides.digest ?? 'c'.repeat(64)
  return {
    data: {
      assignment_id: 7, title: draftAssignment.title, status: 'draft', course_id: 1, offering_id: 5,
      already_published: false, ready: true, revision, digest,
      target_count: 60, excluded_count: 0, question_count: 1, effective_due_at: DUE,
      schedule: { due_at: DUE, has_deadline: true, is_past: false, timezone: 'UTC' },
      audience: { mode: 'all_enrolled', class_ids: [], classes: [], whitelist_student_ids: [], excluded_student_ids: [], excluded_count: 0, target_count: 60 },
      environment: { environment_version_id: 11, profile_slug: 'basic', version_number: 1, python_version: '3.11', status: 'available', minimum_memory_mb: 256, ready: true },
      environment_ready: true, rules_ready: true,
      grading_rules: [{ question_id: 55, question_index: 1, title: '列表长度', grading_mode: 'legacy', ready: true, active_version: { version_id: 90, version_number: 1, status: 'active' }, executable_version: { version_id: 90, version_number: 1, status: 'active' }, issues: [] }],
      gradebook: { applicable: true, offering_id: 5, will_bind: true, action: 'bind', category_key: 'regular', category_title: '平时成绩', already_bound: false, requires_confirmation: false, message: '发布后计入「平时成绩」分类（将创建成绩册分项）' },
      blockers: [], warnings: [],
      steps: [
        { key: 'questions', label: '至少一道题', status: 'ok', blocker_count: 0, warning_count: 0 },
        { key: 'grading_version', label: '逐题评分规则', status: 'ok', blocker_count: 0, warning_count: 0 },
      ],
      ...overrides,
    },
  }
}
function readyVersionPreflight(overrides = {}) {
  return {
    data: {
      in_flight: 0, unbound_legacy: 0, started_exams: 0, active_version: { id: 90, version: 1, status: 'active' },
      blocking: [], warnings: [], ready: true, expected_active_version_id: 90,
      candidate_version: { version_id: 90, version_number: 1, status: 'active', spec_digest: 'a'.repeat(64) },
      steps: [
        { key: 'save_draft', label: '保存评分版本草稿', status: 'done', done: true, issues: [] },
        { key: 'confirm', label: '确认并冻结逐例独立执行规则', status: 'done', done: true, issues: [] },
        { key: 'activate', label: '启用版本', status: 'done', done: true, issues: [] },
      ],
      ...overrides,
    },
  }
}

// jsdom 未实现 scrollTo
beforeAll(() => {
  vi.spyOn(window, 'scrollTo').mockImplementation(() => {})
  const original = Range.prototype.getClientRects
  if (!original) Object.defineProperty(Range.prototype, 'getClientRects', { configurable: true, value: () => [] })
})
afterAll(() => { delete Range.prototype.getClientRects })

const wrappers = []
afterEach(() => {
  for (const wrapper of wrappers.splice(0)) wrapper.unmount()
  document.body.innerHTML = ''
})

async function mountPage() {
  const mod = await import('../QuestionEditView.vue')
  const wrapper = mount(mod.default, {
    attachTo: document.body,
    global: {
      stubs: {
        AppLayout: { template: '<div class="layout-stub"><slot /></div>' },
        Teleport: true,
        AIQuestionConfig: {
          name: 'AIQuestionConfig', props: ['kind', 'questionId', 'expanded', 'closable'], emits: ['saved'],
          template: '<div class="ai-config-stub" />',
        },
      },
    },
  })
  wrappers.push(wrapper)
  return wrapper
}
function buttons(wrapper) { return wrapper.findAll('button') }
async function clickText(wrapper, text, { exact = false } = {}) {
  const btn = buttons(wrapper).find((b) => {
    const t = b.text().trim()
    return exact ? t === text : t.includes(text)
  })
  expect(btn, `应有按钮「${text}」`).toBeTruthy()
  await btn.trigger('click')
  await flushPromises()
  return btn
}
async function commitDateTime(input, text) {
  await input.setValue(text)
  await input.trigger('keydown', { key: 'Enter' })
  await flushPromises()
}
async function openPanel(wrapper, label) {
  const btn = wrapper.findAll('.qe-nav-sections button').find((b) => b.text().trim() === label)
  expect(btn, `应有面板入口「${label}」`).toBeTruthy()
  await btn.trigger('click')
  await flushPromises()
}
function confirmDialog(wrapper) {
  return wrapper.findAll('.ta-dialog').find((d) => d.find('[data-testid="qe-confirm"]').exists())
}
function publishDialog(wrapper) {
  return wrapper.findAll('.ta-dialog').find((d) => d.find('[data-testid="publish-confirm"]').exists())
}
function saveBeforeDialog(wrapper) {
  return wrapper.findAll('.ta-dialog').find((d) => d.find('[data-testid="save-before-publish"]').exists())
}

beforeEach(() => {
  setActivePinia(createPinia())
  vi.clearAllMocks()
  navigation.route = { params: { id: '7' }, query: {}, meta: { role: 'teacher' } }
  navigation.leaveGuards.length = 0
  window.scrollTo.mockClear()
  assignmentsAPI.get.mockResolvedValue({ data: { ...draftAssignment } })
  assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [] } })
  assignmentsAPI.createQuestion.mockResolvedValue({ data: { id: 99 } })
  assignmentsAPI.updateQuestion.mockResolvedValue({})
  assignmentsAPI.deleteQuestion.mockResolvedValue({})
  assignmentsAPI.update.mockImplementation((_id, payload) => Promise.resolve({ data: { ...draftAssignment, ...payload, revision: REV_A, digest: 'd'.repeat(64) } }))
  assignmentsAPI.publish.mockResolvedValue({})
  workflow.publishPreflight.mockResolvedValue(serverPreflight())
  workflow.confirmPublish.mockResolvedValue({ data: { ...draftAssignment, status: 'published', revision: REV_B, digest: 'c'.repeat(64), already_published: false } })
  gradingApi.list.mockResolvedValue({ data: { items: [{ id: 90, version: 1, status: 'active', source_kind: 'manual', case_count: 2, spec_digest: 'a'.repeat(64) }], current_grading_version_id: 90 } })
  gradingApi.preflight.mockResolvedValue(readyVersionPreflight())
  gradingApi.detail.mockResolvedValue({ data: { payload: { binary_cases: [] } } })
  aiGradingAPI.getStatus.mockResolvedValue({ data: { enabled: true, ready: true } })
  aiGradingAPI.getConfig.mockResolvedValue({ data: { grading_mode: 'legacy', teacher_constraints: {}, reference_solution: null, test_groups: [], score_cap_rules: [] } })
  aiGradingAPI.updateConfig.mockResolvedValue({ data: { ok: true } })
  aiGradingAPI.createSetupJob.mockResolvedValue({ data: {
    id: 88, question_kind: 'assignment', question_id: 55, stage: 'draft_ready', progress: 100,
    draft_rubric: { rubric_version: 1, algorithm_criteria: [{ id: 'A1', name: '正确性', points: 10 }], quality_criteria: [] },
    draft_rubric_status: 'draft', draft_test_groups: [{ id: 'F1', dimension: 'F', name: '功能', max_score: 60 }],
    draft_entry_function: 'count_items', generate_test_groups: true, error_code: null, error_message: null,
  } })
  judgeAPI.sampleRun.mockResolvedValue({ data: { status: 'passed', output: '1 passed', execution_time_ms: 12 } })
  environmentsAPI.listAvailable.mockResolvedValue({ data: envOptions })
  environmentsAPI.getVersionSummary.mockResolvedValue({ data: envOptions[0] })
  gradebookAPI.bindingOptions.mockResolvedValue({ data: { bindings: [], categories: [{ key: 'regular', title: '平时成绩' }, { key: 'midterm', title: '期中成绩' }, { key: 'final', title: '期末成绩' }] } })
  gradebookAPI.changeBinding.mockResolvedValue({ data: {} })
  offeringsAPI.options.mockResolvedValue({ data: { items: offeringItems } })
  offeringsAPI.students.mockResolvedValue({ data: { items: [] } })
  offeringsAPI.list.mockResolvedValue({ data: { items: [] } })
  offeringsAPI.get.mockResolvedValue({ data: { id: 5 } })
  coursesAPI.get.mockResolvedValue({ data: { id: 1, title: 'Python 与 AI 实验全流程' } })
  coursesAPI.list.mockResolvedValue({ data: { items: [], total: 0 } })
  usersAPI.listStudents.mockResolvedValue({ data: { items: [], total: 0 } })
})

describe('C03 作业题目编辑页', () => {
  it('加载后自动选中首题，展示三栏布局、导航与发布前检查', async () => {
    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [baseQuestion] } })
    const wrapper = await mountPage()
    await flushPromises()
    expect(wrapper.get('h1').text()).toContain('列表练习 · 空列表')
    expect(wrapper.get('.qe-assignment-sub').text()).toContain('Python 与 AI 实验全流程')
    expect(wrapper.get('.qe-assignment-sub').text()).toContain('大数据合班 · DEMO-1')
    expect(wrapper.get('.qe-assignment-sub').text()).toContain('草稿')
    expect(wrapper.get('#qe-title-input').element.value).toBe('列表长度')
    expect(wrapper.get('.qe-nav-question.is-active').text()).toContain('列表长度')
    // 四项面板入口与可见范围说明保留
    expect(wrapper.findAll('.qe-nav-sections button').map((b) => b.text().trim())).toEqual(['作业设置', '发布时间与范围', '运行环境', '计分与发布'])
    const legend = wrapper.get('.qe-legend').text()
    for (const text of ['学生代码模板', '教师参考解', '公开样例', '私有测试']) expect(legend).toContain(text)
    // 右侧发布前检查固定栏
    const rail = wrapper.get('.qe-publish-rail').text()
    expect(rail).toContain('发布前检查')
    expect(rail).toContain('教学班')
    expect(rail).toContain('60 人')
    expect(rail).toContain('Python 基础 v1')
    expect(rail).toContain('已添加 1 项，待运行')
    expect(rail).toContain('已启用第1版')
    expect(rail).toContain('全作业检查项')
    expect(wrapper.find('[data-testid="dirty-bar"]').exists()).toBe(false)
    expect(workflow.publishPreflight).toHaveBeenCalledWith('7', { gradebook_enabled: true, gradebook_category_key: 'regular' })
    // 自动加载每道题的正式规则状态以支撑全作业检查
    expect(gradingApi.list).toHaveBeenCalledWith(55, 'assignment')
  })

  it('首次加载失败显示错误态与重试，不自动进入空题目表单', async () => {
    assignmentsAPI.get.mockRejectedValueOnce(new Error('unavailable'))
    const wrapper = await mountPage()
    await flushPromises()
    expect(wrapper.find('.qe-load-error').exists()).toBe(true)
    expect(wrapper.find('#qe-title-input').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('添加题目')
    assignmentsAPI.get.mockResolvedValue({ data: { ...draftAssignment } })
    await clickText(wrapper, '重新加载')
    await flushPromises()
    expect(wrapper.find('.qe-load-error').exists()).toBe(false)
    expect(wrapper.find('#qe-title-input').exists()).toBe(true)
  })

  it('详情缺少课程名时按 course_id 解析真实课程名（列表兜底），列表/确认弹窗同步显示', async () => {
    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [baseQuestion] } })
    coursesAPI.get.mockRejectedValueOnce(new Error('课程详情不可用'))
    coursesAPI.list.mockResolvedValueOnce({ data: { items: [{ id: 1, title: 'Python 与 AI 实验全流程（课程列表）' }], total: 1 } })
    const wrapper = await mountPage()
    await flushPromises()
    expect(coursesAPI.get).toHaveBeenCalledWith(1)
    expect(coursesAPI.list).toHaveBeenCalledWith({ page: 1, page_size: 100 })
    const header = wrapper.get('.qe-assignment-sub').text()
    expect(header).toContain('Python 与 AI 实验全流程（课程列表）')
    expect(header).toContain('大数据合班 · DEMO-1')
    expect(header).not.toContain('课程 #1')
    await wrapper.get('[data-testid="publish-button"]').trigger('click')
    await flushPromises()
    const confirm = publishDialog(wrapper).get('[data-testid="publish-confirm"]').text()
    expect(confirm).toContain('Python 与 AI 实验全流程（课程列表） / 大数据合班 · DEMO-1')
    expect(confirm).not.toContain('课程 #1')
  })

  it('课程详情与课程列表都失败时显示「课程 #id」兜底，不显示缺失课程名的错误文案', async () => {
    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [baseQuestion] } })
    coursesAPI.get.mockRejectedValue(new Error('课程详情不可用'))
    coursesAPI.list.mockRejectedValue(new Error('课程列表不可用'))
    const wrapper = await mountPage()
    await flushPromises()
    const header = wrapper.get('.qe-assignment-sub').text()
    expect(header).toContain('课程 #1')
    expect(header).toContain('大数据合班 · DEMO-1')
    expect(header).not.toMatch(/^课程\s*\/|课程\s*\/\s*大数据合班/)
    await wrapper.get('[data-testid="publish-button"]').trigger('click')
    await flushPromises()
    const confirm = publishDialog(wrapper).get('[data-testid="publish-confirm"]').text()
    expect(confirm).toContain('课程 #1 / 大数据合班 · DEMO-1')
  })

  it('返回导航：管理员来源/管理员直接进入/教师列表/工作台看名单来源', async () => {
    navigation.route = { params: { id: '7' }, query: { from: 'materials', course_id: '999', offering_id: '109' }, meta: { role: 'admin' } }
    assignmentsAPI.get.mockResolvedValue({ data: { ...draftAssignment, course_id: 101, offering_id: 109 } })
    let wrapper = await mountPage()
    await flushPromises()
    await wrapper.findAll('.qe-nav-back button')[0].trigger('click')
    expect(navigation.push).toHaveBeenLastCalledWith({ path: '/admin/materials', query: { course_id: '101', offering_id: '109' } })
    wrapper.unmount(); wrappers.pop()

    navigation.push.mockClear()
    navigation.route.meta.role = 'admin'
    navigation.route.query = {}
    wrapper = await mountPage()
    await flushPromises()
    await wrapper.findAll('.qe-nav-back button')[0].trigger('click')
    expect(navigation.push).toHaveBeenLastCalledWith('/admin/offerings')
    wrapper.unmount(); wrappers.pop()

    navigation.push.mockClear()
    navigation.route = { params: { id: '7' }, query: {}, meta: { role: 'teacher' } }
    wrapper = await mountPage()
    await flushPromises()
    await wrapper.findAll('.qe-nav-back button')[0].trigger('click')
    expect(navigation.push).toHaveBeenLastCalledWith('/teacher/assignments')
    wrapper.unmount(); wrappers.pop()

    navigation.push.mockClear()
    navigation.route = { params: { id: '7' }, query: { from: 'dashboard', offering_id: '5' }, meta: { role: 'teacher' } }
    wrapper = await mountPage()
    await flushPromises()
    expect(wrapper.findAll('.qe-nav-back button')[0].text()).toContain('返回工作台')
    await wrapper.findAll('.qe-nav-back button')[0].trigger('click')
    expect(navigation.push).toHaveBeenLastCalledWith({ path: '/teacher', query: { offering_id: '5' } })
  })

  it('空题目作业自动进入新题目草稿并聚焦标题输入', async () => {
    const wrapper = await mountPage()
    await flushPromises()
    expect(wrapper.find('.qe-nav-new-draft').exists()).toBe(true)
    expect(wrapper.find('#qe-title-input').exists()).toBe(true)
    expect(document.activeElement?.id).toBe('qe-title-input')
  })

  it('修改截止时间立即汇总差异：右侧与常驻条说明未生效；保存时间变更后清除', async () => {
    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [baseQuestion] } })
    const wrapper = await mountPage()
    await flushPromises()
    const dueInput = wrapper.get('#assignment-due-at')
    expect(dueInput.element.value).toBe('2026-12-18 23:59')
    await commitDateTime(dueInput, '2026-12-18 18:00')
    const hint = wrapper.get('[data-testid="due-unsaved-hint"]').text()
    expect(hint).toContain('原时间为 2026-12-18 23:59')
    expect(hint).toContain('拟提交为 2026-12-18 18:00')
    expect(hint).toContain('修改尚未保存')
    const dirty = wrapper.get('[data-testid="dirty-bar"]').text()
    expect(dirty).toContain('截止时间')
    expect(dirty).toContain('尚未生效')
    // 作业草稿保存字段不丢原有标题/题目草稿
    await wrapper.get('[data-testid="save-due"]').trigger('click')
    await flushPromises()
    expect(assignmentsAPI.update).toHaveBeenCalledWith('7', { due_at: DUE_1800 })
    expect(wrapper.find('[data-testid="due-unsaved-hint"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="dirty-bar"]').exists()).toBe(false)
  })

  it('已发布作业提前截止：先展示影响确认，取消不保存，确认后才 PATCH', async () => {
    const later = new Date(Date.now() + 10 * 86400000); later.setSeconds(0, 0)
    const earlier = new Date(Date.now() + 5 * 86400000); earlier.setSeconds(0, 0)
    const dueIso = later.toISOString()
    assignmentsAPI.get.mockResolvedValue({ data: { ...draftAssignment, status: 'published', published_at: '2026-12-10T08:00:00Z', due_at: dueIso } })
    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [baseQuestion] } })
    assignmentsAPI.update.mockResolvedValue({ data: { ...draftAssignment, status: 'published', due_at: earlier.toISOString(), revision: REV_A } })
    const wrapper = await mountPage()
    await flushPromises()
    const earlierInput = formatTeachingDateTime(earlier.toISOString()).slice(0, 16)
    await commitDateTime(wrapper.get('#assignment-due-at'), earlierInput)
    await wrapper.get('[data-testid="save-due"]').trigger('click')
    await flushPromises()
    expect(assignmentsAPI.update).not.toHaveBeenCalled()
    const dialog = wrapper.findAll('.ta-dialog').find((d) => d.find('[data-testid="qe-confirm"][data-confirm-key="schedule"]').exists())
    expect(dialog).toBeTruthy()
    expect(dialog.text()).toContain('缩短学生作答时间')
    await dialog.get('[data-testid="qe-confirm-primary"]').trigger('click')
    await flushPromises()
    expect(assignmentsAPI.update).toHaveBeenCalledWith('7', { due_at: fromTeachingLocal(earlierInput) })
    expect(appStore.showToast).toHaveBeenCalledWith('截止时间已更新', 'success')
  })

  it('修改当前题触发汇总；切换题目用统一弹窗，支持继续编辑、放弃并切换、保存后切换', async () => {
    const confirmSpy = vi.spyOn(window, 'confirm')
    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [baseQuestion, secondQuestion] } })
    assignmentsAPI.updateQuestion.mockResolvedValue({})
    const wrapper = await mountPage()
    await flushPromises()
    await wrapper.get('#qe-title-input').setValue('列表长度（修订）')
    await flushPromises()
    expect(wrapper.get('[data-testid="dirty-bar"]').text()).toContain('第 1 题「列表长度（修订）」')
    const navButtons = wrapper.findAll('.qe-nav-question')
    await navButtons[1].trigger('click')
    await flushPromises()
    expect(confirmSpy).not.toHaveBeenCalled()
    let dialog = confirmDialog(wrapper)
    expect(dialog).toBeTruthy()
    expect(dialog.text()).toContain('切换题目')
    expect(dialog.text()).toContain('放弃并切换')
    expect(dialog.text()).toContain('保存后切换')
    await dialog.get('[data-testid="qe-confirm-cancel"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('.qe-nav-question.is-active').text()).toContain('列表长度')
    expect(wrapper.get('#qe-title-input').element.value).toBe('列表长度（修订）')
    // 放弃并切换
    await wrapper.findAll('.qe-nav-question')[1].trigger('click')
    await flushPromises()
    await confirmDialog(wrapper).get('[data-testid="qe-confirm-primary"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('.qe-nav-question.is-active').text()).toContain('二分查找')
    expect(wrapper.get('#qe-title-input').element.value).toBe('二分查找')
    // 保存后切换
    await wrapper.get('#qe-title-input').setValue('二分查找（修订）')
    await wrapper.findAll('.qe-nav-question')[0].trigger('click')
    await flushPromises()
    await confirmDialog(wrapper).get('[data-testid="qe-confirm-secondary"]').trigger('click')
    await flushPromises()
    expect(assignmentsAPI.updateQuestion).toHaveBeenCalledWith('7', 56, expect.objectContaining({ title: '二分查找（修订）' }))
    expect(wrapper.get('.qe-nav-question.is-active').text()).toContain('列表长度')
    confirmSpy.mockRestore()
  })

  it('编辑已有题目回填并保存：保留继承约定，提示「第 1 题已保存」', async () => {
    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [baseQuestion] } })
    const wrapper = await mountPage()
    await flushPromises()
    await wrapper.get('#qe-title-input').setValue('列表长度（修订）')
    await wrapper.get('[data-testid="save-question"]').trigger('click')
    await flushPromises()
    expect(assignmentsAPI.updateQuestion).toHaveBeenCalledWith('7', 55, expect.objectContaining({
      title: '列表长度（修订）', environment_version_id: null, import_policy_mode: 'inherit', allowed_imports: [],
    }))
    expect(appStore.showToast).toHaveBeenCalledWith('第 1 题已保存', 'success')
    expect(wrapper.find('[data-testid="dirty-bar"]').exists()).toBe(false)
  })

  it('新建题：签名自动解析函数名并继承作业环境；保存成功刷新列表', async () => {
    const created = { ...baseQuestion, id: 99, title: '两数之和', function_name: 'add', signature: 'def add(a: int, b: int) -> int' }
    assignmentsAPI.getQuestions
      .mockResolvedValueOnce({ data: { items: [baseQuestion] } })
      .mockResolvedValue({ data: { items: [baseQuestion, created] } })
    assignmentsAPI.createQuestion.mockResolvedValue({ data: { id: 99 } })
    const wrapper = await mountPage()
    await flushPromises()
    await wrapper.get('[data-testid="add-question"]').trigger('click')
    await flushPromises()
    await wrapper.get('#qe-title-input').setValue('两数之和')
    await wrapper.get('#qe-signature-input').setValue('def add(a: int, b: int) -> int')
    await flushPromises()
    expect(wrapper.text()).toContain('已识别函数名「add」')
    await wrapper.get('[data-testid="save-question"]').trigger('click')
    await flushPromises()
    expect(assignmentsAPI.createQuestion).toHaveBeenCalledWith('7', expect.objectContaining({
      title: '两数之和', function_name: 'add', environment_version_id: null, import_policy_mode: 'inherit', allowed_imports: [],
      grading_mode: 'legacy', teacher_constraints: {}, test_groups: [], score_cap_rules: [],
    }))
    expect(appStore.showToast).toHaveBeenCalledWith('第 2 题已保存', 'success')
    expect(wrapper.findAll('.qe-nav-question').some((b) => b.text().includes('两数之和'))).toBe(true)
    expect(wrapper.get('#qe-title-input').element.value).toBe('两数之和')
  })

  it('T06：空草稿新建第 1 题后点击顶部“保存修改”停留在第 1 题，不生成或跳到空白“新题目草稿”；仅“保存并添加下一题”才切新题', async () => {
    const savedQ1 = {
      ...baseQuestion, id: 1865, title: '测试：两数相加', function_name: 'add',
      signature: 'def add(a: int, b: int) -> int', description: '返回两数之和。',
    }
    assignmentsAPI.getQuestions
      .mockResolvedValueOnce({ data: { items: [] } })
      .mockResolvedValue({ data: { items: [savedQ1] } })
    assignmentsAPI.createQuestion.mockResolvedValue({ data: { id: 1865 } })

    const wrapper = await mountPage()
    await flushPromises()
    expect(wrapper.find('.qe-nav-new-draft').exists()).toBe(true)
    await wrapper.get('#qe-title-input').setValue('测试：两数相加')
    await wrapper.get('#qe-signature-input').setValue('def add(a: int, b: int) -> int')
    await flushPromises()

    // 点击顶部“保存修改”
    await wrapper.get('[data-testid="save-all"]').trigger('click')
    await flushPromises()

    expect(assignmentsAPI.createQuestion).toHaveBeenCalledTimes(1)
    expect(appStore.showToast).toHaveBeenCalledWith('第 1 题已保存', 'success')
    expect(wrapper.get('[data-testid="save-status"]').text()).toContain('第 1 题已保存')
    // 绝不跳到空白第 2 题“新题目草稿”
    expect(wrapper.find('.qe-nav-new-draft').exists()).toBe(false)
    expect(wrapper.findAll('.qe-nav-question')).toHaveLength(1)
    expect(wrapper.get('.qe-nav-question.is-active').text()).toContain('测试：两数相加')
    expect(wrapper.get('#qe-title-input').element.value).toBe('测试：两数相加')
    expect(wrapper.vm.activeId).toBe(1865)
    expect(wrapper.vm.editingId).toBe(1865)
    expect(wrapper.find('[data-testid="dirty-bar"]').exists()).toBe(false)

    // 显式点击“保存并添加下一题”才切到下一道空白草稿
    await wrapper.get('#qe-title-input').setValue('测试：两数相加（已修订）')
    await wrapper.get('[data-testid="save-and-add-next"]').trigger('click')
    await flushPromises()
    expect(assignmentsAPI.updateQuestion).toHaveBeenCalledWith('7', 1865, expect.objectContaining({ title: '测试：两数相加（已修订）' }))
    expect(appStore.showToast).toHaveBeenCalledWith('第 1 题已保存，已进入下一题', 'success')
    expect(wrapper.vm.activeId).toBe('new')
    expect(wrapper.find('.qe-nav-new-draft').exists()).toBe(true)
    expect(wrapper.get('#qe-title-input').element.value).toBe('')
    wrapper.unmount(); wrappers.pop()

    // 模拟刷新页面：只呈现服务端已保存的 1 道题，无幻影空白题
    const refreshed = await mountPage()
    await flushPromises()
    expect(refreshed.findAll('.qe-nav-question')).toHaveLength(1)
    expect(refreshed.find('.qe-nav-new-draft').exists()).toBe(false)
    expect(refreshed.get('#qe-title-input').element.value).toBe('测试：两数相加')
  })

  it('签名无法解析或标题为空时阻止保存，定位字段且保留输入', async () => {
    const wrapper = await mountPage()
    await flushPromises()
    await wrapper.get('#qe-title-input').setValue('坏签名题')
    await wrapper.get('#qe-signature-input').setValue('hello world')
    await flushPromises()
    expect(wrapper.text()).toContain('未识别到 def 签名')
    await wrapper.get('[data-testid="save-question"]').trigger('click')
    await flushPromises()
    expect(assignmentsAPI.createQuestion).not.toHaveBeenCalled()
    expect(appStore.showToast).toHaveBeenCalledWith('请填写标题和函数名', 'error')
    expect(wrapper.get('#qe-signature-input').attributes('aria-invalid')).toBe('true')
    expect(document.activeElement?.id).toBe('qe-signature-input')
    expect(wrapper.get('#qe-title-input').element.value).toBe('坏签名题')
    // 清空标题并填有效签名 → 定位到标题
    await wrapper.get('#qe-signature-input').setValue('def add(a, b)')
    await wrapper.get('#qe-title-input').setValue('')
    await wrapper.get('[data-testid="save-question"]').trigger('click')
    await flushPromises()
    expect(assignmentsAPI.createQuestion).not.toHaveBeenCalled()
    expect(document.activeElement?.id).toBe('qe-title-input')
  })

  it('保留学生代码模板 CodeMirror 编辑器（固定高度，内部滚动）', async () => {
    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [baseQuestion] } })
    const wrapper = await mountPage()
    await flushPromises()
    await vi.waitFor(() => { expect(wrapper.find('.qe-code .cm-content').exists()).toBe(true) }, { timeout: 5000 })
    expect(wrapper.get('.qe-code').attributes('style')).toContain('380px')
    expect(wrapper.find('.qe-code .cm-editor').exists()).toBe(true)
  })

  it('公开样例可视化编辑后按原 JSON 数组合约保存；批量导入与分页保留', async () => {
    const questionNoCases = { ...baseQuestion, public_cases: [] }
    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [questionNoCases] } })
    const wrapper = await mountPage()
    await flushPromises()
    const cases = wrapper.getComponent({ name: 'QeTestCases' })
    expect(cases.text()).toContain('公开样例')
    expect(cases.text()).toContain('私有测试')
    await clickText(cases, '+ 添加样例')
    await flushPromises()
    await clickText(cases, '+ 参数')
    await clickText(cases, '+ 参数')
    const argInputs = cases.findAll('.qe-cases__input--arg')
    await argInputs[0].setValue('1')
    await argInputs[1].setValue('2')
    await cases.find('input[placeholder="如 3、ok 或 [1,2]"]').setValue('3')
    await cases.find('input[placeholder="说明（可选）"]').setValue('正数相加')
    await cases.get('.qe-cases__op--save').trigger('click')
    await flushPromises()
    expect(cases.text()).toContain('正数相加')
    await wrapper.get('[data-testid="save-question"]').trigger('click')
    await flushPromises()
    expect(assignmentsAPI.updateQuestion).toHaveBeenCalledWith('7', 55, expect.objectContaining({
      public_cases: [{ args: [1, 2], expected: 3, desc: '正数相加' }],
    }))
    // 批量导入 12 条并分页（每页 10 条）
    await cases.get('.qe-cases__table-wrap').exists()
    await clickText(cases, '批量导入')
    await flushPromises()
    const imported = Array.from({ length: 12 }, (_, i) => ({ args: [i], expected: i + 1 }))
    await cases.get('.qe-cases__import-ta').setValue(JSON.stringify(imported))
    await clickText(cases, '导入追加')
    await flushPromises()
    expect(cases.text()).toContain('共 13 条 / 显示 11–13')
    await cases.findAll('.qe-cases__pager-btn')[0].trigger('click')
    await flushPromises()
    expect(cases.text()).toContain('显示 1–10')
  })

  it('私有测试支持可视化表格保存为 pytest 与 pytest 高级模式入口', async () => {
    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [{ ...baseQuestion, public_cases: [], hidden_tests: '' }] } })
    const wrapper = await mountPage()
    await flushPromises()
    const cases = wrapper.getComponent({ name: 'QeTestCases' })
    await cases.findAll('.qe-cases__tab')[1].trigger('click')
    await flushPromises()
    expect(cases.text()).toContain('pytest 高级模式')
    await clickText(cases, '+ 添加用例')
    await flushPromises()
    await clickText(cases, '+ 参数')
    await cases.findAll('.qe-cases__input--arg')[0].setValue('3')
    await cases.find('input[placeholder="如 3、ok 或 [1,2]"]').setValue('6')
    await cases.get('.qe-cases__op--save').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="save-question"]').trigger('click')
    await flushPromises()
    expect(assignmentsAPI.updateQuestion).toHaveBeenCalledWith('7', 55, expect.objectContaining({
      hidden_tests: expect.stringContaining('def test_case_1()'),
    }))
    expect(assignmentsAPI.updateQuestion.mock.calls[0][2].hidden_tests).toContain('assert count_items(3) == 6')
  })

  it('运行测试调用 sample-run，结果同步到右侧公开样例检查', async () => {
    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [baseQuestion] } })
    const wrapper = await mountPage()
    await flushPromises()
    await clickText(wrapper, '▶ 运行测试')
    await flushPromises()
    expect(judgeAPI.sampleRun).toHaveBeenCalledWith(55, { question_id: 55, code: baseQuestion.starter_code })
    expect(wrapper.get('.qe-publish-rail').text()).toContain('通过 1 / 1')
    expect(wrapper.getComponent({ name: 'QeTestCases' }).text()).toContain('全部通过')
  })

  it('同一教师刷新后只恢复匹配的试跑计数，缓存不含代码与原始输出', async () => {
    vi.stubGlobal('crypto', webcrypto)
    const key = 'dai.sampleCheck.72.7.55'
    try {
      useAuthStore().user = { id: 72, role: 'teacher' }
      assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [baseQuestion] } })
      judgeAPI.sampleRun.mockResolvedValueOnce({ data: {
        status: 'accepted', tests_passed: 1, tests_total: 1, output: 'private-output',
      } })
      const wrapper = await mountPage()
      await flushPromises()
      await clickText(wrapper, '▶ 运行测试')
      await vi.waitFor(() => expect(sessionStorage.getItem(key)).toBeTruthy())
      const saved = sessionStorage.getItem(key)
      expect(saved).not.toContain('count_items')
      expect(saved).not.toContain('private-output')
      wrapper.unmount()
      const refreshed = await mountPage()
      await vi.waitFor(() => expect(refreshed.get('.qe-publish-rail').text()).toContain('通过 1 / 1（本次会话）'))
      refreshed.unmount()
      useAuthStore().user = { id: 73, role: 'teacher' }
      const other = await mountPage()
      await flushPromises()
      expect(other.get('.qe-publish-rail').text()).toContain('待运行')
      other.unmount()
    } finally {
      sessionStorage.removeItem(key)
      vi.unstubAllGlobals()
    }
  })

  it('修改样例后作废上一次试跑，迟到的成功结果不能覆盖新草稿', async () => {
    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [baseQuestion] } })
    let finish
    judgeAPI.sampleRun.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
    const wrapper = await mountPage()
    await flushPromises()
    await clickText(wrapper, '▶ 运行测试')
    const cases = wrapper.getComponent({ name: 'QeTestCases' })
    expect(cases.get('.qe-cases__run').attributes('disabled')).toBeDefined()
    cases.vm.$emit('update:publicCases', [...baseQuestion.public_cases, { args: [[1]], expected: 1 }])
    await flushPromises()
    finish({ data: { status: 'accepted', tests_total: 1, tests_passed: 1 } })
    await flushPromises()
    expect(wrapper.get('.qe-publish-rail').text()).toContain('已添加 2 项，待运行')
    expect(cases.text()).not.toContain('全部通过')
  })

  it('运行环境与导入规则变更汇总并保存；已发布作业环境只读', async () => {
    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [baseQuestion] } })
    const wrapper = await mountPage()
    await flushPromises()
    await openPanel(wrapper, '运行环境')
    await wrapper.get('#qe-import-policy').setValue('restricted')
    await flushPromises()
    const chip = wrapper.get('.import-chip input')
    await chip.setValue(true)
    await flushPromises()
    const dirty = wrapper.get('[data-testid="dirty-bar"]').text()
    expect(dirty).toContain('运行环境与导入规则')
    expect(dirty).toContain('导入不限制')
    expect(dirty).toContain('限定白名单：pytest')
    await wrapper.get('[data-testid="save-env"]').trigger('click')
    await flushPromises()
    expect(assignmentsAPI.update).toHaveBeenCalledWith('7', { environment_version_id: 11, import_policy_mode: 'restricted', allowed_imports: ['pytest'] })
    expect(wrapper.find('[data-testid="dirty-bar"]').exists()).toBe(false)
    expect(appStore.showToast).toHaveBeenCalledWith('作业环境设置已保存', 'success')
    wrapper.unmount(); wrappers.pop()

    assignmentsAPI.get.mockResolvedValue({ data: { ...draftAssignment, status: 'published' } })
    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [baseQuestion] } })
    const published = await mountPage()
    await flushPromises()
    await openPanel(published, '运行环境')
    expect(published.get('.env-picker-select').attributes('disabled')).toBeDefined()
    expect(published.get('#qe-import-policy').attributes('disabled')).toBeDefined()
    expect(published.get('#qe-env-panel').text()).toContain('环境已锁定')
    expect(published.find('[data-testid="save-env"]').exists()).toBe(false)
  })

  it('发布范围变更汇总并通过 PATCH 保存；保存失败保留其他草稿并定位范围面板', async () => {
    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [baseQuestion] } })
    const wrapper = await mountPage()
    await flushPromises()
    await openPanel(wrapper, '发布时间与范围')
    const picker = wrapper.findComponent({ name: 'TaskAudiencePicker' })
    await picker.vm.$emit('update:audienceMode', 'whitelist_only')
    await picker.vm.$emit('update:whitelistIds', [12, 13])
    await flushPromises()
    const dirty = wrapper.get('[data-testid="dirty-bar"]').text()
    expect(dirty).toContain('发布范围')
    expect(dirty).toContain('仅白名单学生（白名单 2 人）')
    assignmentsAPI.update.mockRejectedValueOnce({ response: { data: { detail: { message: '发布范围不合法' } } } })
    await wrapper.get('[data-testid="save-audience"]').trigger('click')
    await flushPromises()
    expect(appStore.showToast).toHaveBeenCalledWith('发布范围不合法', 'error')
    expect(wrapper.get('#qe-audience-section').text()).toContain('发布范围不合法')
    expect(wrapper.get('[data-testid="dirty-bar"]').text()).toContain('发布范围')
    // 去掉失败后重新保存成功
    assignmentsAPI.update.mockImplementation((_id, payload) => Promise.resolve({ data: { ...draftAssignment, ...payload, revision: REV_A } }))
    await wrapper.get('[data-testid="save-audience"]').trigger('click')
    await flushPromises()
    expect(assignmentsAPI.update).toHaveBeenLastCalledWith('7', expect.objectContaining({
      audience_mode: 'whitelist_only', whitelist_student_ids: [12, 13],
    }))
    expect(wrapper.find('[data-testid="dirty-bar"]').exists()).toBe(false)
  })

  it('范围/环境保存失败时保留当前题未存草稿，不重新加载覆盖', async () => {
    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [baseQuestion] } })
    const wrapper = await mountPage()
    await flushPromises()
    await wrapper.get('#qe-title-input').setValue('列表长度（未保存）')
    await openPanel(wrapper, '运行环境')
    await wrapper.get('#qe-import-policy').setValue('restricted')
    await flushPromises()
    assignmentsAPI.update.mockRejectedValueOnce({ response: { data: { detail: { message: '环境设置失败' } } } })
    await wrapper.get('[data-testid="save-env"]').trigger('click')
    await flushPromises()
    expect(appStore.showToast).toHaveBeenCalledWith('环境设置失败', 'error')
    expect(assignmentsAPI.get).toHaveBeenCalledTimes(1) // 没有整页重新加载
    const dirty = wrapper.get('[data-testid="dirty-bar"]').text()
    expect(dirty).toContain('第 1 题「列表长度（未保存）」')
    expect(dirty).toContain('运行环境与导入规则')
    await wrapper.findAll('.qe-nav-question')[0].trigger('click')
    await flushPromises()
    expect(wrapper.get('#qe-title-input').element.value).toBe('列表长度（未保存）')
  })

  it('计分归属变更进入未存汇总并随发布确认提交（普通保存不单独落库）', async () => {
    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [baseQuestion] } })
    const wrapper = await mountPage()
    await flushPromises()
    await openPanel(wrapper, '运行环境')
    const binding = wrapper.findComponent({ name: 'GradebookBindingField' })
    expect(binding.exists()).toBe(true)
    await binding.vm.$emit('update:modelValue', { enabled: true, category_key: 'midterm' })
    await flushPromises()
    const dirty = wrapper.get('[data-testid="dirty-bar"]').text()
    expect(dirty).toContain('计分归属')
    expect(dirty).toContain('平时成绩')
    expect(dirty).toContain('期中成绩')
    await wrapper.get('[data-testid="save-all"]').trigger('click')
    await flushPromises()
    expect(assignmentsAPI.update).not.toHaveBeenCalled()
    expect(wrapper.get('[data-testid="dirty-bar"]').text()).toContain('计分归属')
    // 仅计分归属未存时发布不出现保存弹窗，直接预检并进入 C07
    await wrapper.get('[data-testid="publish-button"]').trigger('click')
    await flushPromises()
    expect(saveBeforeDialog(wrapper)).toBeFalsy()
    const dialog = publishDialog(wrapper)
    expect(dialog).toBeTruthy()
    expect(dialog.get('[data-testid="publish-confirm"]').text()).toContain('计入课程总评 · 期中成绩')
    expect(workflow.publishPreflight).toHaveBeenLastCalledWith('7', { gradebook_enabled: true, gradebook_category_key: 'midterm' })
    await wrapper.get('[data-testid="publish-confirm-submit"]').trigger('click')
    await flushPromises()
    expect(workflow.confirmPublish).toHaveBeenCalledWith('7', expect.objectContaining({
      gradebook_binding: { enabled: true, category_key: 'midterm' },
      expected_revision: REV_B, expected_digest: 'c'.repeat(64),
    }))
  })

  it('私有测试未回填：只改标题不提交 hidden_tests；填写后保存需统一确认才能替换', async () => {
    const confirmSpy = vi.spyOn(window, 'confirm')
    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [{ ...baseQuestion, hidden_tests: undefined }] } })
    const wrapper = await mountPage()
    await flushPromises()
    expect(wrapper.text()).toContain('列表未回填私有测试')
    await wrapper.get('#qe-title-input').setValue('列表长度（修订）')
    await wrapper.get('[data-testid="save-question"]').trigger('click')
    await flushPromises()
    expect(assignmentsAPI.updateQuestion).toHaveBeenCalledTimes(1)
    expect(assignmentsAPI.updateQuestion.mock.calls[0][2]).not.toHaveProperty('hidden_tests')
    const cases = wrapper.getComponent({ name: 'QeTestCases' })
    cases.vm.$emit('update:hiddenTests', 'def test_ok(): pass')
    await flushPromises()
    await wrapper.get('[data-testid="save-question"]').trigger('click')
    await flushPromises()
    let dialog = confirmDialog(wrapper)
    expect(dialog).toBeTruthy()
    expect(dialog.attributes('data-confirm-key') || dialog.get('[data-testid="qe-confirm"]').attributes('data-confirm-key')).toBe('private-tests')
    expect(dialog.text()).toContain('替换原有私有测试')
    expect(assignmentsAPI.updateQuestion).toHaveBeenCalledTimes(1)
    await dialog.get('[data-testid="qe-confirm-cancel"]').trigger('click')
    await flushPromises()
    expect(assignmentsAPI.updateQuestion).toHaveBeenCalledTimes(1)
    await wrapper.get('[data-testid="save-question"]').trigger('click')
    await flushPromises()
    await confirmDialog(wrapper).get('[data-testid="qe-confirm-primary"]').trigger('click')
    await flushPromises()
    expect(assignmentsAPI.updateQuestion).toHaveBeenLastCalledWith('7', 55, expect.objectContaining({ hidden_tests: 'def test_ok(): pass' }))
    expect(confirmSpy).not.toHaveBeenCalled()
    confirmSpy.mockRestore()
  })

  it('删除题目：统一危险确认；取消不删，确认后删除并刷新；已发布作业无删除入口', async () => {
    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [baseQuestion] } })
    const wrapper = await mountPage()
    await flushPromises()
    await wrapper.get('[data-testid="delete-question"]').trigger('click')
    await flushPromises()
    let dialog = confirmDialog(wrapper)
    expect(dialog.text()).toContain('确定删除题目「列表长度」')
    await dialog.get('[data-testid="qe-confirm-cancel"]').trigger('click')
    await flushPromises()
    expect(assignmentsAPI.deleteQuestion).not.toHaveBeenCalled()
    await wrapper.get('[data-testid="delete-question"]').trigger('click')
    await flushPromises()
    await confirmDialog(wrapper).get('[data-testid="qe-confirm-primary"]').trigger('click')
    await flushPromises()
    expect(assignmentsAPI.deleteQuestion).toHaveBeenCalledWith('7', 55)
    expect(appStore.showToast).toHaveBeenCalledWith('题目已删除', 'success')
    expect(assignmentsAPI.getQuestions.mock.calls.length).toBeGreaterThanOrEqual(2)
    wrapper.unmount(); wrappers.pop()
    // 删除失败提示后端原因
    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [baseQuestion] } })
    assignmentsAPI.deleteQuestion.mockRejectedValueOnce({ response: { data: { detail: { message: '该作业已有学生提交，评分输入与规则不可修改' } } } })
    const second = await mountPage()
    await flushPromises()
    await second.get('[data-testid="delete-question"]').trigger('click')
    await flushPromises()
    await confirmDialog(second).get('[data-testid="qe-confirm-primary"]').trigger('click')
    await flushPromises()
    expect(appStore.showToast).toHaveBeenCalledWith('该作业已有学生提交，评分输入与规则不可修改', 'error')
    second.unmount(); wrappers.pop()
    // 已发布作业不显示删除按钮
    assignmentsAPI.get.mockResolvedValue({ data: { ...draftAssignment, status: 'published' } })
    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [baseQuestion] } })
    const published = await mountPage()
    await flushPromises()
    expect(published.find('[data-testid="delete-question"]').exists()).toBe(false)
  })

  it('AI 评分配置保留在题面下方：已有题内嵌 AIQuestionConfig，新建题保存提交 AI 草稿并可重试同一题', async () => {
    assignmentsAPI.getQuestions
      .mockResolvedValueOnce({ data: { items: [baseQuestion] } })
      .mockResolvedValue({ data: { items: [baseQuestion] } })
    const wrapper = await mountPage()
    await flushPromises()
    expect(wrapper.get('#ai-config-section').text()).toContain('教师参考解与 AI 评分')
    const cfg = wrapper.findComponent({ name: 'AIQuestionConfig' })
    expect(cfg.exists()).toBe(true)
    expect(cfg.props()).toMatchObject({ kind: 'assignment', questionId: 55, expanded: true, closable: false })
    // 新建题：AI 草稿随保存提交；AI 配置失败时保留草稿，重试只更新同一题
    await wrapper.get('[data-testid="add-question"]').trigger('click')
    await flushPromises()
    const draft = wrapper.get('.qe-ai-draft')
    expect(draft.find('select').exists()).toBe(true)
    await draft.find('select').setValue('shadow')
    await flushPromises()
    expect(draft.find('.qe-warn-card').exists()).toBe(true)
    expect(draft.text()).toContain('尚无可发布的 Rubric，请先保存题目后生成并锁定')
    await wrapper.get('#qe-title-input').setValue('AI 影子题')
    await wrapper.get('#qe-signature-input').setValue('def add(a, b)')
    aiGradingAPI.updateConfig.mockRejectedValueOnce(new Error('配置服务失败'))
    await wrapper.get('[data-testid="save-question"]').trigger('click')
    await flushPromises()
    expect(assignmentsAPI.createQuestion).toHaveBeenCalledTimes(1)
    expect(assignmentsAPI.createQuestion.mock.calls[0][1]).toEqual(expect.objectContaining({
      title: 'AI 影子题', grading_mode: 'shadow', teacher_constraints: {}, test_groups: [], score_cap_rules: [],
    }))
    expect(aiGradingAPI.updateConfig).toHaveBeenCalledWith('assignment', 99, expect.objectContaining({ grading_mode: 'shadow' }))
    expect(appStore.showToast).toHaveBeenCalledWith('AI 配置未保存：配置服务失败', 'error')
    expect(wrapper.get('.qe-body [role="alert"]').text()).toContain('99')
    expect(wrapper.get('#qe-title-input').element.value).toBe('AI 影子题')
    await wrapper.get('[data-testid="save-question"]').trigger('click')
    await flushPromises()
    expect(assignmentsAPI.createQuestion).toHaveBeenCalledTimes(1)
    expect(assignmentsAPI.updateQuestion).toHaveBeenCalledWith('7', 99, expect.objectContaining({ title: 'AI 影子题' }))
    expect(aiGradingAPI.updateConfig).toHaveBeenCalledTimes(2)
    expect(appStore.showToast).toHaveBeenCalledWith('第 2 题已保存', 'success')
  })

  it('新建题 AI 草稿未存时切换题目：统一弹窗确认放弃并重置草稿', async () => {
    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [baseQuestion] } })
    const wrapper = await mountPage()
    await flushPromises()
    await wrapper.get('[data-testid="add-question"]').trigger('click')
    await flushPromises()
    await wrapper.get('.qe-ai-draft select').setValue('shadow')
    await flushPromises()
    await wrapper.findAll('.qe-nav-question')[0].trigger('click')
    await flushPromises()
    const dialog = confirmDialog(wrapper)
    expect(dialog).toBeTruthy()
    await dialog.get('[data-testid="qe-confirm-primary"]').trigger('click')
    await flushPromises()
    expect(appStore.showToast).toHaveBeenCalledWith('当前新题的 AI 配置草稿未保存，已丢弃', 'error')
    expect(wrapper.get('#qe-title-input').element.value).toBe('列表长度')
    expect(wrapper.find('.qe-ai-draft').exists()).toBe(false)
  })

  it('AIQuestionConfig 保存成功与 AI 治理门横幅保留', async () => {
    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [baseQuestion] } })
    aiGradingAPI.getStatus.mockResolvedValue({ data: { enabled: false, ready: false } })
    const wrapper = await mountPage()
    await flushPromises()
    expect(wrapper.get('.qe-ai-notice').text()).toContain('未完成数据治理审批')
    wrapper.unmount(); wrappers.pop()
    aiGradingAPI.getStatus.mockResolvedValue({ data: { enabled: true, ready: true } })
    const second = await mountPage()
    await flushPromises()
    expect(second.find('.qe-ai-notice').exists()).toBe(false)
    const cfg = second.findComponent({ name: 'AIQuestionConfig' })
    cfg.vm.$emit('saved', 55)
    await flushPromises()
    expect(assignmentsAPI.getQuestions.mock.calls.length).toBeGreaterThanOrEqual(2)
    expect(appStore.showToast).toHaveBeenCalledWith('AI 配置已保存，已进入下一题', 'success')
  })

  it('学生预览只展示学生可见内容，不泄露私有测试', async () => {
    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [{ ...baseQuestion, hidden_tests: 'SECRET_HIDDEN_ASSERTION = 1' }] } })
    const wrapper = await mountPage()
    await flushPromises()
    await clickText(wrapper, '学生预览')
    await flushPromises()
    const preview = wrapper.get('[data-testid="student-preview"]')
    const text = preview.text()
    expect(text).toContain('列表长度')
    expect(text).toContain('返回列表的长度。')
    expect(text).toContain('学生起始代码')
    expect(text).toContain('公开样例')
    expect(text).toContain('返回列表的长度')
    expect(text).not.toContain('SECRET_HIDDEN_ASSERTION')
    expect(text).toContain('仅教师可见')
  })

  it('一键 AI 判题默认值取自当前题目原始字段（参考解/教师约束/评分模式），并原样进入 setup-jobs 提交参数', async () => {
    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [{
      ...baseQuestion,
      reference_solution: 'def count_items(items):\n    return len(items)',
      teacher_constraints: { requirements_text: '强调空列表边界条件' },
      grading_mode: 'shadow',
    }] } })
    const wrapper = await mountPage()
    await flushPromises()
    // 页面保留一个统一「编辑」入口（返回当前题并聚焦标题），不改变已保存题目的 AI 默认值来源
    const editEntry = wrapper.findAll('button').find((button) => button.text() === '编辑')
    expect(editEntry).toBeTruthy()
    await editEntry.trigger('click')
    await flushPromises()
    expect(document.activeElement?.id).toBe('qe-title-input')

    const trigger = wrapper.get('.ai-setup-trigger')
    await trigger.trigger('click')
    await flushPromises()
    const dialog = wrapper.get('.ai-setup-dialog')
    const textareas = dialog.findAll('textarea')
    expect(textareas).toHaveLength(2)
    expect(textareas[0].element.value).toBe('def count_items(items):\n    return len(items)')
    expect(textareas[1].element.value).toBe('强调空列表边界条件')
    expect(dialog.get('.ds-select-value').text()).toContain('影子评分')
    await dialog.get('.dialog-actions .btn-primary').trigger('click')
    await flushPromises()
    expect(aiGradingAPI.createSetupJob).toHaveBeenCalledTimes(1)
    expect(aiGradingAPI.createSetupJob.mock.calls[0][0]).toMatchObject({
      question_kind: 'assignment',
      question_id: 55,
      reference_solution: 'def count_items(items):\n    return len(items)',
      teacher_constraints: { requirements_text: '强调空列表边界条件' },
      grading_mode: 'shadow',
      generate_test_groups: true,
    })
  })
})

describe('C04 正式判题规则面板与全作业检查', () => {
  it('规则面板保留评分方式、三步状态与业务版本序号（第1版，不显示记录 ID 当序号）', async () => {
    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [baseQuestion] } })
    const wrapper = await mountPage()
    await flushPromises()
    await openPanel(wrapper, '计分与发布')
    const panel = wrapper.get('#qe-rules-panel')
    expect(panel.text()).toContain('正式判题规则')
    expect(panel.text()).toContain('评分方式')
    expect(panel.text()).toContain('公开样例 已添加 1 条')
    expect(panel.text()).toContain('私有测试 已添加')
    expect(panel.text()).toContain('正式规则 已启用')
    expect(panel.text()).toContain('系统不会替教师自动接受规则')
    const gv = panel.get('.gv-panel')
    expect(gv.get('[data-testid="gv-current"]').text()).toContain('当前启用：第1版')
    expect(gv.get('[data-testid="gv-current"]').text()).not.toContain('90')
    expect(gv.get('[data-testid="gv-row-90"]').text()).toContain('第1版')
    const steps = gv.get('[data-testid="gv-steps"]').text()
    expect(steps).toContain('保存评分版本草稿')
    expect(steps).toContain('确认并冻结逐例独立执行规则')
    expect(steps).toContain('启用版本')
    expect(gradingApi.preflight).toHaveBeenCalledWith(55, 'assignment')
  })

  it('当前题有未存修改时规则面板提示先保存；规则面板可切换题目', async () => {
    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [baseQuestion, secondQuestion] } })
    const wrapper = await mountPage()
    await flushPromises()
    await wrapper.get('#qe-title-input').setValue('列表长度（未保存）')
    await openPanel(wrapper, '计分与发布')
    expect(wrapper.get('#qe-rules-panel').text()).toContain('当前题有未保存的修改')
    await wrapper.findAll('.qe-rules-question-tab')[1].trigger('click')
    await flushPromises()
    expect(confirmDialog(wrapper)).toBeTruthy()
    await confirmDialog(wrapper).get('[data-testid="qe-confirm-cancel"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('.qe-rules-question-title').text()).toContain('列表长度')
  })

  it('发布预检结构化阻塞项可直达对应题目的规则面板，且不能进入 C07', async () => {
    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [baseQuestion, secondQuestion] } })
    workflow.publishPreflight.mockResolvedValue(serverPreflight({
      ready: false, question_count: 2, rules_ready: false,
      grading_rules: [
        { question_id: 55, question_index: 1, title: '列表长度', ready: true, active_version: { version_id: 90, version_number: 1 }, issues: [] },
        { question_id: 56, question_index: 2, title: '二分查找', ready: false, active_version: null, issues: [{ code: 'GRADING_VERSION_MISSING', message: '尚未保存评分版本草稿' }] },
      ],
      blockers: [{
        code: 'GRADING_VERSION_REQUIRED', step: 'grading_version', substep: 'save_draft', field: null,
        message: '第 2 题（题 ID 56，二分查找）缺少已启用的可信逐例隔离评分版本：尚未保存评分版本草稿',
        question_id: 56, question_index: 2, question_title: '二分查找', reason_code: 'GRADING_VERSION_MISSING',
      }],
    }))
    const wrapper = await mountPage()
    await flushPromises()
    const checks = wrapper.get('[data-testid="whole-assignment-checks"]').text()
    expect(checks).toContain('第 2 题 · 二分查找')
    expect(checks).toContain('核对并启用正式判题规则')
    expect(checks).not.toContain('第 1 题 · 列表长度')
    expect(checks).not.toContain('第2题')
    // 点击阻塞项直达第 2 题规则面板
    const jump = wrapper.findAll('.qe-check-jump').find((b) => b.text().includes('去处理'))
    await jump.trigger('click')
    await flushPromises()
    expect(wrapper.find('#qe-rules-panel').exists()).toBe(true)
    expect(wrapper.get('.qe-rules-question-title').text()).toContain('第 2 题')
    expect(wrapper.get('.qe-rules-question-title').text()).toContain('二分查找')
    // 发布被预检阻止，不进入 C07
    await wrapper.get('[data-testid="publish-button"]').trigger('click')
    await flushPromises()
    expect(publishDialog(wrapper)).toBeFalsy()
    expect(workflow.confirmPublish).not.toHaveBeenCalled()
    expect(wrapper.get('[data-testid="publish-notice"]').text()).toContain('发布前检查未通过')
    expect(appStore.showToast).toHaveBeenCalledWith('发布前检查未通过，请先处理阻塞项', 'error')
  })

  it('预检服务异常时显示可重试的失败态，发布被阻止', async () => {
    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [baseQuestion] } })
    workflow.publishPreflight.mockRejectedValue({ response: { status: 500, data: { detail: { message: '预检服务异常' } } } })
    const wrapper = await mountPage()
    await flushPromises()
    const checks = wrapper.get('[data-testid="whole-assignment-checks"]').text()
    expect(checks).toContain('预检暂不可用')
    expect(checks).toContain('预检服务异常')
    await wrapper.get('[data-testid="publish-button"]').trigger('click')
    await flushPromises()
    expect(publishDialog(wrapper)).toBeFalsy()
    expect(workflow.confirmPublish).not.toHaveBeenCalled()
    expect(wrapper.get('[data-testid="publish-notice"]').text()).toContain('无法发布')
  })
})

describe('C05/C07 发布前保存与发布确认', () => {
  it('未存截止变更 → 先保存确认 → 权威保存 → 重新预检 → C07 确认后才调用 confirm 接口', async () => {
    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [baseQuestion] } })
    assignmentsAPI.get.mockResolvedValueOnce({ data: { ...draftAssignment } }).mockResolvedValue({ data: { ...draftAssignment, status: 'published', published_at: '2026-12-17T16:00:00Z' } })
    assignmentsAPI.update.mockResolvedValue({ data: { ...draftAssignment, due_at: DUE_1800, revision: 'e'.repeat(64), digest: 'f'.repeat(64) } })
    workflow.publishPreflight.mockResolvedValue(serverPreflight({
      revision: REV_B, digest: 'c'.repeat(64), effective_due_at: DUE_1800,
      schedule: { due_at: DUE_1800, has_deadline: true, is_past: false, timezone: 'UTC' },
      gradebook: { applicable: true, offering_id: 5, will_bind: true, action: 'bind', category_key: 'regular', category_title: '平时成绩', already_bound: false, requires_confirmation: false },
    }))
    const wrapper = await mountPage()
    await flushPromises()
    await commitDateTime(wrapper.get('#assignment-due-at'), '2026-12-18 18:00')
    await wrapper.get('[data-testid="publish-button"]').trigger('click')
    await flushPromises()
    const saveDialog = saveBeforeDialog(wrapper)
    expect(saveDialog).toBeTruthy()
    expect(saveDialog.text()).toContain('先保存修改的截止时间')
    expect(saveDialog.text()).toContain('2026-12-18 23:59')
    expect(saveDialog.text()).toContain('2026-12-18 18:00')
    expect(saveDialog.text()).toContain('尚未生效')
    expect(saveDialog.text()).toContain('保存后还需要核对正式判题规则')
    expect(saveDialog.text()).toContain('作业会继续保留为草稿')
    expect(assignmentsAPI.update).not.toHaveBeenCalled()
    expect(workflow.confirmPublish).not.toHaveBeenCalled()
    expect(publishDialog(wrapper)).toBeFalsy()
    // 返回编辑不保存不发布
    await saveDialog.get('[data-testid="save-before-cancel"]').trigger('click')
    await flushPromises()
    expect(assignmentsAPI.update).not.toHaveBeenCalled()
    expect(wrapper.get('[data-testid="due-unsaved-hint"]').exists()).toBe(true)
    // 保存变更并继续
    await wrapper.get('[data-testid="publish-button"]').trigger('click')
    await flushPromises()
    await saveBeforeDialog(wrapper).get('[data-testid="save-before-continue"]').trigger('click')
    await flushPromises()
    expect(assignmentsAPI.update).toHaveBeenCalledWith('7', { due_at: DUE_1800 })
    expect(workflow.publishPreflight).toHaveBeenLastCalledWith('7', { gradebook_enabled: true, gradebook_category_key: 'regular' })
    expect(workflow.confirmPublish).not.toHaveBeenCalled()
    const c07 = publishDialog(wrapper)
    expect(c07).toBeTruthy()
    const body = c07.get('[data-testid="publish-confirm"]').text()
    expect(body).toContain('列表练习 · 空列表')
    expect(body).toContain('Python 与 AI 实验全流程 / 大数据合班 · DEMO-1')
    expect(body).toContain('本班 60 人，无排除')
    expect(body).toContain('2026-12-18 18:00')
    expect(body).toContain('平时成绩')
    expect(body).toContain('发布后学生可以查看题目，运行环境和导入规则将锁定')
    expect(c07.get('[data-testid="publish-confirm-submit"]').text()).toContain('发布给 60 人')
    await c07.get('[data-testid="publish-confirm-submit"]').trigger('click')
    await flushPromises()
    expect(workflow.confirmPublish).toHaveBeenCalledWith('7', {
      gradebook_binding: { enabled: true, category_key: 'regular' },
      expected_revision: REV_B,
      expected_digest: 'c'.repeat(64),
    })
    expect(assignmentsAPI.publish).not.toHaveBeenCalled()
    expect(appStore.showToast).toHaveBeenCalledWith('作业已发布', 'success')
    expect(publishDialog(wrapper)).toBeFalsy()
    expect(wrapper.get('[data-testid="publish-button"]').text()).toBe('已发布')
    expect(wrapper.get('[data-testid="publish-button"]').attributes('disabled')).toBeDefined()
  })

  it('发布前保存失败：留在本页、定位失败字段、保留草稿且绝不发布', async () => {
    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [baseQuestion] } })
    assignmentsAPI.update.mockRejectedValueOnce({ response: { status: 422, data: { detail: { message: '截止时间不合法' } } } })
    const wrapper = await mountPage()
    await flushPromises()
    await commitDateTime(wrapper.get('#assignment-due-at'), '2026-12-18 18:00')
    const preflightCallsBefore = workflow.publishPreflight.mock.calls.length
    await wrapper.get('[data-testid="publish-button"]').trigger('click')
    await flushPromises()
    await saveBeforeDialog(wrapper).get('[data-testid="save-before-continue"]').trigger('click')
    await flushPromises()
    expect(assignmentsAPI.update).toHaveBeenCalledTimes(1)
    expect(workflow.confirmPublish).not.toHaveBeenCalled()
    expect(workflow.publishPreflight.mock.calls.length).toBe(preflightCallsBefore)
    expect(publishDialog(wrapper)).toBeFalsy()
    expect(saveBeforeDialog(wrapper)).toBeFalsy()
    expect(wrapper.get('[data-testid="due-unsaved-hint"]').exists()).toBe(true)
    expect(wrapper.get('[data-testid="publish-notice"]').text()).toContain('保存未完成，本次没有发布')
    expect(wrapper.get('.qe-publish-rail').text()).toContain('截止时间不合法')
    expect(appStore.showToast).toHaveBeenCalledWith('截止时间不合法', 'error')
    expect(document.activeElement?.id).toBe('assignment-due-at')
    expect(wrapper.get('[data-testid="dirty-bar"]').text()).toContain('2026-12-18 18:00')
  })

  it('部分保存成功、当前题校验失败时保留其余草稿且不发布', async () => {
    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [baseQuestion] } })
    const wrapper = await mountPage()
    await flushPromises()
    await commitDateTime(wrapper.get('#assignment-due-at'), '2026-12-18 18:00')
    await wrapper.get('#qe-title-input').setValue('')
    const preflightCallsBefore = workflow.publishPreflight.mock.calls.length
    await wrapper.get('[data-testid="publish-button"]').trigger('click')
    await flushPromises()
    const dialog = saveBeforeDialog(wrapper)
    expect(dialog.text()).toContain('截止时间')
    expect(dialog.text()).toContain('第 1 题')
    await dialog.get('[data-testid="save-before-continue"]').trigger('click')
    await flushPromises()
    // 截止时间已权威保存；题目保存校验失败，未调用 updateQuestion / 未发布 / 未重新预检
    expect(assignmentsAPI.update).toHaveBeenCalledWith('7', { due_at: DUE_1800 })
    expect(assignmentsAPI.updateQuestion).not.toHaveBeenCalled()
    expect(workflow.confirmPublish).not.toHaveBeenCalled()
    // 已成功保存的截止时间触发一次权威预检刷新；未保存成功的当前题不会被当作已提交
    expect(workflow.publishPreflight.mock.calls.length).toBeGreaterThan(preflightCallsBefore)
    expect(publishDialog(wrapper)).toBeFalsy()
    expect(wrapper.find('[data-testid="due-unsaved-hint"]').exists()).toBe(false)
    const dirty = wrapper.get('[data-testid="dirty-bar"]').text()
    expect(dirty).toContain('第 1 题')
    expect(dirty).not.toContain('截止时间')
    expect(document.activeElement?.id).toBe('qe-title-input')
    expect(wrapper.get('[data-testid="publish-notice"]').text()).toContain('保存未完成，本次没有发布')
  })

  it('发布前当前题未保存且必填缺失：定位题目标题，不创建也不发布', async () => {
    const wrapper = await mountPage()
    await flushPromises()
    await wrapper.get('#qe-signature-input').setValue('def add(a, b)')
    await flushPromises()
    await wrapper.get('[data-testid="publish-button"]').trigger('click')
    await flushPromises()
    expect(saveBeforeDialog(wrapper)).toBeTruthy()
    await saveBeforeDialog(wrapper).get('[data-testid="save-before-continue"]').trigger('click')
    await flushPromises()
    expect(assignmentsAPI.createQuestion).not.toHaveBeenCalled()
    expect(workflow.confirmPublish).not.toHaveBeenCalled()
    expect(publishDialog(wrapper)).toBeFalsy()
    expect(wrapper.get('.qe-body').text()).toContain('请填写题目标题')
    expect(document.activeElement?.id).toBe('qe-title-input')
    expect(wrapper.get('#qe-signature-input').element.value).toBe('def add(a, b)')
  })

  it('发布确认遇到 409 过期：留在页面、关闭确认、刷新权威数据并重新预检，不自动重试确认', async () => {
    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [baseQuestion] } })
    assignmentsAPI.get.mockResolvedValue({ data: { ...draftAssignment, title: '列表练习 · 空列表' } })
    workflow.publishPreflight
      .mockResolvedValueOnce(serverPreflight({ revision: REV_A, digest: 'a'.repeat(64) }))
      .mockResolvedValue(serverPreflight({ revision: 'e'.repeat(64), digest: 'f'.repeat(64) }))
    workflow.confirmPublish
      .mockRejectedValueOnce({ response: { status: 409, data: { detail: { code: 'ASSIGNMENT_PUBLISH_STALE', message: '作业草稿已变化，请重新预检后再发布' } } } })
      .mockResolvedValueOnce({ data: { ...draftAssignment, status: 'published', revision: 'e'.repeat(64) } })
    const wrapper = await mountPage()
    await flushPromises()
    const initialGetCalls = assignmentsAPI.get.mock.calls.length
    const initialPreflightCalls = workflow.publishPreflight.mock.calls.length
    await wrapper.get('[data-testid="publish-button"]').trigger('click')
    await flushPromises()
    expect(publishDialog(wrapper)).toBeTruthy()
    await wrapper.get('[data-testid="publish-confirm-submit"]').trigger('click')
    await flushPromises()
    expect(workflow.confirmPublish).toHaveBeenCalledTimes(1)
    expect(publishDialog(wrapper)).toBeFalsy()
    expect(wrapper.get('[data-testid="publish-notice"]').text()).toContain('已重新预检')
    expect(appStore.showToast).toHaveBeenCalledWith('作业草稿已变化，请重新预检后再发布', 'error')
    expect(assignmentsAPI.get.mock.calls.length).toBeGreaterThan(initialGetCalls)
    expect(workflow.publishPreflight.mock.calls.length).toBeGreaterThan(initialPreflightCalls + 1)
    // 第二次点击使用刷新后的修订号
    await wrapper.get('[data-testid="publish-button"]').trigger('click')
    await flushPromises()
    const c07 = publishDialog(wrapper)
    expect(c07).toBeTruthy()
    await c07.get('[data-testid="publish-confirm-submit"]').trigger('click')
    await flushPromises()
    expect(workflow.confirmPublish).toHaveBeenCalledTimes(2)
    expect(workflow.confirmPublish.mock.calls[1][1]).toEqual(expect.objectContaining({
      expected_revision: 'e'.repeat(64), expected_digest: 'f'.repeat(64),
    }))
    expect(publishDialog(wrapper)).toBeFalsy()
    expect(appStore.showToast).toHaveBeenCalledWith('作业已发布', 'success')
  })

  it('提交中防重入：连续点击只发送一次；非过期失败留在确认弹窗并显示错误，可重试', async () => {
    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [baseQuestion] } })
    let resolveConfirm
    workflow.confirmPublish.mockImplementationOnce(() => new Promise((resolve) => { resolveConfirm = resolve }))
    let wrapper = await mountPage()
    await flushPromises()
    await wrapper.get('[data-testid="publish-button"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="publish-confirm-submit"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="publish-confirm-submit"]').attributes('disabled')).toBeDefined()
    await wrapper.get('[data-testid="publish-confirm-submit"]').trigger('click')
    expect(workflow.confirmPublish).toHaveBeenCalledTimes(1)
    resolveConfirm({ data: { status: 'published' } })
    await flushPromises()
    wrapper.unmount(); wrappers.pop()

    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [baseQuestion] } })
    workflow.confirmPublish.mockReset()
    workflow.confirmPublish.mockRejectedValueOnce({ response: { status: 500, data: { detail: { message: '数据库连接失败' } } } })
    workflow.confirmPublish.mockResolvedValueOnce({ data: { status: 'published' } })
    wrapper = await mountPage()
    await flushPromises()
    const getCalls = assignmentsAPI.get.mock.calls.length
    await wrapper.get('[data-testid="publish-button"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="publish-confirm-submit"]').trigger('click')
    await flushPromises()
    const dialog = publishDialog(wrapper)
    expect(dialog).toBeTruthy()
    expect(dialog.get('[data-testid="publish-dialog-error"]').text()).toContain('发布失败：数据库连接失败')
    expect(assignmentsAPI.get.mock.calls.length).toBe(getCalls)
    await dialog.get('[data-testid="publish-confirm-submit"]').trigger('click')
    await flushPromises()
    expect(workflow.confirmPublish).toHaveBeenCalledTimes(2)
    expect(publishDialog(wrapper)).toBeFalsy()
  })

  it('服务端预检接口不可用时回退本地完整性检查：规则未启用阻塞，启用后可进入确认且不带修订号', async () => {
    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [baseQuestion] } })
    workflow.publishPreflight.mockResolvedValue(null)
    gradingApi.list.mockResolvedValue({ data: { items: [], current_grading_version_id: null } })
    const wrapper = await mountPage()
    await flushPromises()
    let checks = wrapper.get('[data-testid="whole-assignment-checks"]').text()
    expect(checks).toContain('第 1 题 · 列表长度')
    expect(checks).toContain('核对并启用正式判题规则')
    expect(checks).toContain('服务端预检接口暂未就绪')
    await wrapper.get('[data-testid="publish-button"]').trigger('click')
    await flushPromises()
    expect(publishDialog(wrapper)).toBeFalsy()
    expect(wrapper.get('[data-testid="publish-notice"]').text()).toContain('发布前检查未通过')
    // 规则启用后，本地检查通过
    gradingApi.list.mockResolvedValue({ data: { items: [{ id: 90, version: 2, status: 'active' }], current_grading_version_id: 90 } })
    await openPanel(wrapper, '计分与发布')
    await wrapper.get('[data-testid="publish-button"]').trigger('click')
    await flushPromises()
    const c07 = publishDialog(wrapper)
    expect(c07).toBeTruthy()
    expect(c07.get('[data-testid="publish-confirm"]').text()).toContain('1 题，已启用第2版')
    await c07.get('[data-testid="publish-confirm-submit"]').trigger('click')
    await flushPromises()
    expect(workflow.confirmPublish).toHaveBeenCalledWith('7', { gradebook_binding: { enabled: true, category_key: 'regular' } })
    expect(workflow.publishPreflight).toHaveBeenCalledWith('7', { gradebook_enabled: true, gradebook_category_key: 'regular' })
  })

  it('从作业列表「预检并发布…」进入（?action=publish）自动开始预检并在通过后打开 C07', async () => {
    navigation.route = { params: { id: '7' }, query: { action: 'publish' }, meta: { role: 'teacher' } }
    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [baseQuestion] } })
    const wrapper = await mountPage()
    await flushPromises()
    await flushPromises()
    expect(publishDialog(wrapper)).toBeTruthy()
    expect(workflow.publishPreflight).toHaveBeenCalledWith('7', { gradebook_enabled: true, gradebook_category_key: 'regular' })
  })
})

describe('离开保护（统一弹窗 + 草稿登记）', () => {
  it('路由离开有未存修改时弹统一弹窗：继续编辑取消导航，放弃并离开才放行，不使用 window.confirm', async () => {
    const confirmSpy = vi.spyOn(window, 'confirm')
    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [baseQuestion] } })
    const wrapper = await mountPage()
    await flushPromises()
    await wrapper.get('#qe-title-input').setValue('列表长度（未保存）')
    const guard = navigation.leaveGuards.at(-1)
    const next = vi.fn()
    guard({}, {}, next)
    await flushPromises()
    expect(next).not.toHaveBeenCalled()
    expect(wrapper.get('[data-testid="leave-dialog"]').exists()).toBe(true)
    expect(wrapper.get('[data-testid="leave-dialog"]').text()).toContain('第 1 题「列表长度（未保存）」')
    await wrapper.get('[data-testid="leave-cancel"]').trigger('click')
    await flushPromises()
    expect(next).toHaveBeenCalledWith(false)
    const next2 = vi.fn()
    guard({}, {}, next2)
    await flushPromises()
    await wrapper.get('[data-testid="leave-discard"]').trigger('click')
    await flushPromises()
    expect(next2).toHaveBeenCalled()
    expect(confirmSpy).not.toHaveBeenCalled()
    confirmSpy.mockRestore()
  })

  it('离开弹窗「保存后离开」先权威保存当前题再放行；保存失败留在本页并解释', async () => {
    assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [baseQuestion] } })
    const wrapper = await mountPage()
    await flushPromises()
    await wrapper.get('#qe-title-input').setValue('列表长度（保存后离开）')
    let guard = navigation.leaveGuards.at(-1)
    assignmentsAPI.updateQuestion.mockRejectedValueOnce({ response: { data: { detail: { message: '题目保存失败' } } } })
    const nextFail = vi.fn()
    guard({}, {}, nextFail)
    await flushPromises()
    await wrapper.get('[data-testid="leave-save"]').trigger('click')
    await flushPromises()
    expect(nextFail).not.toHaveBeenCalled()
    expect(wrapper.get('[data-testid="leave-dialog"]').text()).toContain('题目保存失败')
    expect(wrapper.get('#qe-title-input').element.value).toBe('列表长度（保存后离开）')
    // 再次保存成功
    assignmentsAPI.updateQuestion.mockResolvedValueOnce({})
    await wrapper.get('[data-testid="leave-save"]').trigger('click')
    await flushPromises()
    expect(nextFail).toHaveBeenCalled()
    expect(assignmentsAPI.updateQuestion).toHaveBeenLastCalledWith('7', 55, expect.objectContaining({ title: '列表长度（保存后离开）' }))
    expect(appStore.showToast).toHaveBeenCalledWith('第 1 题已保存', 'success')
  })
})
