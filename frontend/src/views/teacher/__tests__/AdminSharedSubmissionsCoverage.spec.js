// 管理员复用教师提交 / 评分视图的跨角色覆盖：
// ① JudgeSubmissionDetailView：AI 详情跳转保持 /admin 前缀，伪造教师 return_to 回退；
// ② ExperimentSubmissionsView：详情保持 /admin 前缀且不加载教师教学班上下文；
// ③ AIGradingReviewView：同一路由动态 push ?appeal=1 时响应式切到成绩异议并请求 /appeals；
// ④ UnifiedSubmissionsView：管理员选定课程后教学班收窄，切换课程清空不匹配的教学班。
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'

const api = vi.hoisted(() => ({
  submissions: { unified: vi.fn(), options: vi.fn(), getTeacherJudgeDetail: vi.fn() },
  judge: { manualScore: vi.fn() },
  experiments: { listSubmissions: vi.fn() },
  aiGrading: { listGrades: vi.fn() },
  appeals: { list: vi.fn(), handle: vi.fn() },
  courses: { list: vi.fn() },
}))
vi.mock('../../../api/submissions.js', () => ({ submissionsAPI: api.submissions }))
vi.mock('../../../api/judge.js', () => ({ judgeAPI: api.judge }))
vi.mock('../../../api/experiments.js', () => ({ experimentsAPI: api.experiments }))
vi.mock('../../../api/aiGrading.js', () => ({ aiGradingAPI: api.aiGrading }))
vi.mock('../../../api/appeals.js', () => ({ appealsAPI: api.appeals }))
vi.mock('../../../api/courses.js', () => ({ coursesAPI: api.courses }))

const context = vi.hoisted(() => ({ load: vi.fn() }))
vi.mock('../../../components/submission/useSubmissionContext.js', () => ({
  offeringDisplay: (offering = {}) => ({
    course: offering.course_title || offering.course_name || offering.title || '',
    className: offering.class_name || offering.name || offering.offering_name || '',
    code: offering.code || offering.offering_code || '',
    term: offering.term_name || '',
  }),
  useSubmissionContext: () => ({
    state: {},
    currentOffering: { value: null },
    currentTerm: { value: null },
    visibleOfferings: { value: [] },
    isReadonly: { value: false },
    load: (...args) => context.load(...args),
    setOffering: vi.fn(),
  }),
}))

const showToast = vi.hoisted(() => vi.fn())
vi.mock('../../../stores/auth.js', () => ({ useAuthStore: () => ({ isAdmin: true, role: 'admin' }) }))
vi.mock('../../../stores/app.js', () => ({ useAppStore: () => ({ showToast }) }))

import JudgeSubmissionDetailView from '../JudgeSubmissionDetailView.vue'
import ExperimentSubmissionsView from '../ExperimentSubmissionsView.vue'
import AIGradingReviewView from '../AIGradingReviewView.vue'
import UnifiedSubmissionsView from '../UnifiedSubmissionsView.vue'

const blank = { template: '<div />' }

function makeRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/admin', component: blank },
      { path: '/admin/submissions', component: blank },
      { path: '/admin/submissions/unified', component: blank },
      { path: '/admin/submissions/:id', component: blank },
      { path: '/admin/judge-submissions/:id', component: blank },
      { path: '/admin/ai-grading', component: blank },
      { path: '/admin/ai-grading/:id', component: blank },
      { path: '/admin/exams/:id/grades/:submissionId', component: blank },
      { path: '/admin/practice/appeals', component: blank },
      { path: '/teacher/judge-submissions/:id', component: blank },
      { path: '/teacher/submissions/unified', component: blank },
      { path: '/teacher/ai-grading', component: blank },
    ],
  })
}

async function mountAt(component, path) {
  const router = makeRouter()
  await router.push(path)
  await router.isReady()
  const wrapper = mount(component, {
    global: {
      plugins: [router],
      stubs: {
        teleport: true,
        AppLayout: { template: '<main><slot /></main>' },
        AppIcon: { template: '<i class="icon-stub" />' },
      },
    },
  })
  await flushPromises()
  return { wrapper, router }
}

const judgeDetail = {
  id: 11, question_id: 3, student_id: 9, student_name: '张三', student_no: '0001',
  code: 'def add(a, b):\n    return a + b', status: 'succeeded', grading_status: 'completed',
  score: 60, tests_passed: 2, tests_total: 2, result_revision: 3,
  stdout: 'ok', stderr: '', created_at: '2026-08-12T04:00:00Z',
  question_title: '两数之和', assignment_title: '第一次作业', course_title: '程序设计',
  ai_grade_id: 8, ai_score: 72, ai_needs_review: true, ai_review_reason: null,
  grading_source: 'ai', grading_source_label: 'AI 正式评分', language: 'python',
  python_version: '3.12.13', runtime_label: 'Python 3.12.13',
  environment_name: 'Python 基础', environment_version_number: 1,
}

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  sessionStorage.clear()
  api.submissions.unified.mockResolvedValue({
    data: { items: [], total: 0, page: 1, page_size: 10, summary: { total: 0, pending: 0, graded: 0, review: 0, failed: 0 } },
  })
  api.submissions.options.mockResolvedValue({ data: { courses: [], entries: [], offerings: [] } })
  api.experiments.listSubmissions.mockResolvedValue({
    data: { items: [], total: 0, page: 1, page_size: 10, summary: { total: 0, pending: 0, graded: 0 }, filter_options: { courses: [], entries: [] } },
  })
  api.aiGrading.listGrades.mockResolvedValue({ data: { items: [], total: 0 } })
  api.appeals.list.mockResolvedValue({ data: { items: [], total: 0 } })
  api.courses.list.mockResolvedValue({ data: { items: [] } })
})

afterEach(() => {
  sessionStorage.clear()
})

describe('管理员复用教师提交 / 评分视图', () => {
  it('① /admin/judge-submissions/:id：查看 AI 评分详情走 /admin/ai-grading/:id，伪造教师 return_to 回退到管理员统一提交', async () => {
    api.submissions.getTeacherJudgeDetail.mockResolvedValue({ data: judgeDetail })
    const forged = encodeURIComponent('/teacher/submissions/unified?status=graded')
    const { wrapper, router } = await mountAt(
      JudgeSubmissionDetailView,
      `/admin/judge-submissions/11?return_to=${forged}`,
    )
    expect(context.load).not.toHaveBeenCalled()
    expect(router.currentRoute.value.path).toBe('/admin/judge-submissions/11')

    // 返回入口不得跳到伪造的教师地址
    const backButton = wrapper.findAll('button').find((button) => button.text().includes('提交与评分'))
    await backButton.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/admin/submissions/unified')

    await router.push(`/admin/judge-submissions/11?return_to=${forged}`)
    await flushPromises()
    const aiButton = wrapper.findAll('button').find((button) => button.text() === '查看 AI 评分详情')
    expect(aiButton).toBeTruthy()
    await aiButton.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/admin/ai-grading/8')
    expect(router.currentRoute.value.query).toMatchObject({
      return_to: '/admin/submissions/unified',
      status: 'review_required',
    })
  })

  it('② /admin/submissions：详情跳转保持 /admin/submissions/:id 前缀且不加载教师教学班上下文', async () => {
    api.experiments.listSubmissions.mockResolvedValue({
      data: {
        items: [{
          id: 21, student_name: '张三', student_username: '20260001', course_id: 3, course_name: '机器学习基础',
          entry_id: 8, entry_name: '数据分析入门', entry_type: 'lesson', attempt_number: 1, attempt_count: 1,
          run_status: 'succeeded', submitted_at: '2026-10-13T02:00:00Z', score: null,
        }],
        total: 1, page: 1, page_size: 10, summary: { total: 1, pending: 1, graded: 0 },
        filter_options: { courses: [], entries: [] },
      },
    })
    const { wrapper, router } = await mountAt(ExperimentSubmissionsView, '/admin/submissions')
    expect(context.load).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('全平台 · 查看课程课时与独立实验的提交记录')
    expect(api.experiments.listSubmissions.mock.calls[0][0]).toMatchObject({ review_status: 'pending', page: 1 })

    await wrapper.get('tbody tr').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/admin/submissions/21')
    expect(router.currentRoute.value.query.return_to).toBe('/admin/submissions')
  })

  it('③ /admin/ai-grading：同一路由动态 push ?appeal=1 时响应式切换到成绩异议并请求 /appeals', async () => {
    api.appeals.list.mockResolvedValue({
      data: {
        items: [{
          id: 5, target_kind: 'submission', target_id: 11, status: 'pending', reason: '申请复核',
          score_before: 73, score_max: 100, result_revision_snapshot: 4,
          student_name: '学生 1', student_no: '2026001',
        }],
        total: 1,
        status_counts: { pending: 1, regrading: 0, processed: 0, withdrawn: 0, all: 1 },
      },
    })
    const { wrapper, router } = await mountAt(AIGradingReviewView, '/admin/ai-grading')
    expect(wrapper.get('h1').text()).toBe('AI 评分复核')
    expect(api.aiGrading.listGrades).toHaveBeenCalled()
    expect(api.appeals.list).not.toHaveBeenCalled()

    await router.push({ query: { appeal: '1' } })
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/admin/ai-grading')
    expect(router.currentRoute.value.query.appeal).toBe('1')
    expect(wrapper.get('h1').text()).toBe('成绩异议')
    expect(api.appeals.list).toHaveBeenCalledWith({ page: 1, page_size: 20, status_group: 'pending' })
    expect(wrapper.get('tbody').text()).toContain('申请复核')
    expect(wrapper.find('a[href="/admin/practice/appeals"]').exists()).toBe(true)
  })

  it('④ /admin/submissions/unified：管理员选择课程后教学班按课程收窄，切换课程清空不匹配教学班', async () => {
    api.submissions.options.mockResolvedValue({
      data: {
        courses: [
          { id: 7, name: '机器学习基础', code: 'ML101' },
          { id: 8, name: '数据结构', code: 'CS201' },
        ],
        entries: [],
        offerings: [
          { id: 3, course_id: 7, course_title: '机器学习基础', name: '大数据1班', code: 'ML-01', term_name: '2026春' },
          { id: 4, course_id: 8, course_title: '数据结构', name: '计科2班', code: 'CS-02', term_name: '2026春' },
        ],
      },
    })
    api.submissions.unified.mockResolvedValue({
      data: {
        items: [{
          kind: 'assignment', id: 11, student_name: '陈雨桐', student_no: '2026011203',
          entry_title: '特征工程 · 题一', course_title: '机器学习基础', class_name: '大数据1班',
          grading_source: 'pending', grading_source_label: '待处理', status: 'pending_grading',
          submitted_at: '2026-08-14T18:32:00Z', route: '/teacher/judge-submissions/11',
        }],
        total: 1, page: 1, page_size: 10,
        summary: { total: 1, pending: 1, graded: 0, review: 0, failed: 0 },
      },
    })
    const { wrapper, router } = await mountAt(UnifiedSubmissionsView, '/admin/submissions/unified')
    expect(context.load).not.toHaveBeenCalled()
    const offeringSelect = () => wrapper.get('select[aria-label="按教学班筛选"]')
    const offeringTexts = () => Array.from(offeringSelect().element.options).map((option) => option.textContent.trim())
    expect(offeringTexts()).toEqual([
      '全部教学班',
      '机器学习基础 / 大数据1班 / ML-01',
      '数据结构 / 计科2班 / CS-02',
    ])

    await wrapper.get('select[aria-label="按课程筛选"]').setValue('7')
    await flushPromises()
    expect(offeringTexts()).toEqual(['全部教学班', '机器学习基础 / 大数据1班 / ML-01'])
    expect(api.submissions.unified.mock.lastCall[0]).toMatchObject({ course_id: 7 })
    expect(api.submissions.unified.mock.lastCall[0]).not.toHaveProperty('offering_id')

    await offeringSelect().setValue('3')
    await flushPromises()
    expect(api.submissions.unified.mock.lastCall[0]).toMatchObject({ course_id: 7, offering_id: 3 })
    expect(router.currentRoute.value.query).toMatchObject({ course_id: '7', offering_id: '3' })

    await wrapper.get('select[aria-label="按课程筛选"]').setValue('8')
    await flushPromises()
    expect(offeringTexts()).toEqual(['全部教学班', '数据结构 / 计科2班 / CS-02'])
    expect(offeringSelect().element.value).toBe('')
    expect(api.submissions.unified.mock.lastCall[0]).toMatchObject({ course_id: 8 })
    expect(api.submissions.unified.mock.lastCall[0]).not.toHaveProperty('offering_id')
    expect(router.currentRoute.value.query).toMatchObject({ course_id: '8' })
    expect(router.currentRoute.value.query).not.toHaveProperty('offering_id')
  })
})
