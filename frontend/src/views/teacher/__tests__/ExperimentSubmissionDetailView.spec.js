import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { nextTick, reactive } from 'vue'
import { createPinia, setActivePinia } from 'pinia'

vi.mock('../../../api/experiments.js', () => ({
  experimentsAPI: { getSubmission: vi.fn(), updateReview: vi.fn(), listSubmissions: vi.fn(), getReviewHistory: vi.fn() },
}))
vi.mock('../../../api/submissions.js', () => ({ submissionsAPI: { unified: vi.fn() } }))
vi.mock('../../../stores/auth.js', () => ({ useAuthStore: () => ({ isAdmin: false, user: { id: 1, role: 'teacher' } }) }))

const routerState = vi.hoisted(() => ({
  push: vi.fn(), replace: vi.fn(),
  route: { params: { id: '21' }, query: {}, meta: { role: 'teacher' }, path: '/teacher/submissions/21' },
}))
vi.mock('vue-router', () => ({
  useRoute: () => routerState.route,
  useRouter: () => ({ push: routerState.push, replace: routerState.replace }),
}))

const contextState = vi.hoisted(() => ({ readonly: false, offering: null, load: vi.fn() }))
vi.mock('../../../components/submission/useSubmissionContext.js', () => ({
  offeringDisplay: (offering) => ({
    course: offering?.course_title || '', className: offering?.class_name || offering?.name || '',
    code: offering?.code || '', term: offering?.term_name || '',
  }),
  useSubmissionContext: () => ({
    state: {}, currentOffering: { get value() { return contextState.offering } }, currentTerm: { value: null },
    visibleOfferings: { value: [] }, isReadonly: { get value() { return contextState.readonly } },
    load: (...args) => contextState.load(...args), setOffering: vi.fn(),
  }),
}))

import { experimentsAPI } from '../../../api/experiments.js'
import { submissionsAPI } from '../../../api/submissions.js'
import ExperimentSubmissionDetailView from '../ExperimentSubmissionDetailView.vue'

function makeDetail(overrides = {}) {
  return {
    id: 21, record_id: 101, attempt_number: 2, student_name: '张三', student_username: '20260001',
    course_name: '机器学习实践', entry_name: '数据分析入门', entry_type: 'lesson', entry_id: 8,
    offering_id: 3, class_name: '大数据合班', term_name: '2026 秋',
    submitted_at: '2026-08-07T01:54:33Z', score: null, feedback: null, reviewed_at: null,
    review_revision: 3, lab_enabled: false,
    cells_snapshot: { markdown: '# 数据分析入门', code: 'print("hello")', empty: '' },
    cell_metadata: { markdown: { type: 'markdown', order: 0 }, code: { type: 'code', order: 1 }, empty: { type: 'code', order: 2 } },
    outputs_snapshot: { code: { execution_count: 1, outputs: [{ output_type: 'stream', text: 'hello\n' }] } },
    ...overrides,
  }
}
function queueItems(ids = [20, 21, 22]) {
  return ids.map((id) => ({ id, kind: 'experiment', entry_title: `实验 ${id}`, student_name: `学生 ${id}`, status: 'pending_grading' }))
}
function setupRoute({ query = {}, path = '/teacher/submissions/21', id = '21', meta = { role: 'teacher' } } = {}) {
  routerState.route = reactive({ params: { id: String(id) }, query, meta, path })
}
function mountPage(extraStubs = {}) {
  const pinia = createPinia()
  setActivePinia(pinia)
  return mount(ExperimentSubmissionDetailView, {
    global: {
      plugins: [pinia],
      stubs: {
        AppLayout: { template: '<main><slot /></main>' },
        AppIcon: { template: '<i class="icon-stub" />' },
        Teleport: true,
        ...extraStubs,
      },
    },
  })
}

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear(); sessionStorage.clear()
  contextState.readonly = false
  contextState.offering = null
  setupRoute()
  experimentsAPI.getSubmission.mockResolvedValue({ data: makeDetail() })
  experimentsAPI.updateReview.mockResolvedValue({ data: makeDetail({ score: 90 }) })
  experimentsAPI.listSubmissions.mockResolvedValue({ data: { items: [] } })
  experimentsAPI.getReviewHistory.mockResolvedValue({ data: [] })
  submissionsAPI.unified.mockResolvedValue({ data: { items: [] } })
})

describe('F03/F04 普通实验评分工作台', () => {
  it('展示 A01 全宽双栏上下文、Markdown/代码/输出、空单元格折叠与来源队列导航', async () => {
    submissionsAPI.unified.mockResolvedValue({ data: { items: queueItems() } })
    const wrapper = mountPage()
    await flushPromises()
    const text = wrapper.text()
    expect(text).toContain('数据分析入门')
    expect(text).toContain('第 2 次提交')
    expect(text).toContain('张三')
    expect(text).toContain('20260001')
    expect(text).toContain('机器学习实践')
    expect(text).toContain('大数据合班')
    expect(text).toContain('返回提交与评分')
    expect(wrapper.find('.markdown-body h1').text()).toBe('数据分析入门')
    expect(text).toContain('print("hello")')
    expect(text).toContain('hello')
    expect(text).toContain('2 / 3')
    expect(wrapper.find('.ta-alert.is-info').exists()).toBe(false)

    expect(wrapper.findAll('.snapshot-cell')).toHaveLength(2)
    expect(wrapper.text()).toContain('1 个空单元格已收起')
    await wrapper.get('.sm-snapshot-footer button').trigger('click')
    expect(wrapper.findAll('.snapshot-cell')).toHaveLength(3)
    expect(wrapper.text()).toContain('收起空单元格')

    const nextButton = wrapper.findAll('button').find((button) => button.text() === '下一份')
    await nextButton.trigger('click')
    expect(routerState.push).toHaveBeenCalledWith({ path: '/teacher/submissions/22', query: { return_to: '/teacher/submissions/unified' } })
  })

  it('未运行输出给出只读提示；任务要求与评分历史来自详情/历史接口', async () => {
    experimentsAPI.getSubmission.mockResolvedValue({ data: makeDetail({ outputs_snapshot: {}, entry_description: '实现列表长度统计，考虑空列表。' }) })
    experimentsAPI.getReviewHistory.mockResolvedValue({ data: [
      { id: 2, revision: 2, action: 'feedback_only', score_before: 88.3, score_after: 88.3, feedback_before: '旧', feedback_after: '新', reason: '', actor_name: '王老师', created_at: '2026-12-16T10:00:00Z' },
      { id: 1, revision: 1, action: 'first_score', score_before: null, score_after: 88.3, feedback_before: '', feedback_after: '旧', reason: '首次给分', actor_name: '王老师', created_at: '2026-12-15T10:00:00Z' },
    ] })
    const wrapper = mountPage()
    await flushPromises()
    expect(wrapper.text()).toContain('学生提交前没有运行代码。当前只读快照中没有输出。')
    await wrapper.findAll('[role="tab"]').find((tab) => tab.text() === '任务要求').trigger('click')
    expect(wrapper.text()).toContain('实现列表长度统计，考虑空列表。')
    await wrapper.findAll('[role="tab"]').find((tab) => tab.text() === '历史记录').trigger('click')
    await flushPromises()
    expect(experimentsAPI.getReviewHistory).toHaveBeenCalledWith(21)
    const historyText = wrapper.get('[aria-label="评分历史"]').text()
    expect(historyText).toContain('仅改评语')
    expect(historyText).toContain('首次给分')
    expect(historyText).toContain('成绩：88.3 → 88.3')
    expect(historyText).toContain('原因：首次给分')
    expect(historyText).toContain('王老师')
  })

  it('历史 88.3 只改评语：不提交 score/不取整/不要求原因；成功后刷新详情与历史', async () => {
    const existing = makeDetail({ score: 88.3, feedback: '旧评语', review_revision: 5 })
    const updated = makeDetail({ score: 88.3, feedback: '仅更新评语', review_revision: 6 })
    experimentsAPI.getSubmission.mockResolvedValueOnce({ data: existing }).mockResolvedValueOnce({ data: updated })
    experimentsAPI.updateReview.mockResolvedValueOnce({ data: updated })
    submissionsAPI.unified.mockResolvedValue({ data: { items: queueItems([21]) } })
    const wrapper = mountPage()
    await flushPromises()
    expect(wrapper.get('#review-score').element.value).toBe('88.3')
    await wrapper.get('#review-feedback').setValue('仅更新评语')
    await wrapper.get('.save-button').trigger('click')
    await flushPromises()
    expect(experimentsAPI.updateReview).toHaveBeenCalledTimes(1)
    const payload = experimentsAPI.updateReview.mock.calls[0][1]
    expect(payload).toMatchObject({ expected_revision: 5, feedback: '仅更新评语' })
    expect(payload.operation_id).toEqual(expect.any(String))
    expect(payload).not.toHaveProperty('score')
    expect(payload).not.toHaveProperty('reason')
    expect(experimentsAPI.getSubmission).toHaveBeenCalledTimes(2)
    expect(routerState.push).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('评分已发布')
    expect(wrapper.text()).toContain('本批已处理到最后一份')
    expect(wrapper.get('#review-score').element.value).toBe('88.3')
    expect(wrapper.get('#review-feedback').element.value).toBe('仅更新评语')
    expect(wrapper.text()).not.toContain('已恢复本机保存的未发布草稿')
  })

  it('首评 0 分发布并评下一份：服务端确认前不跳转，确认后才进入下一份', async () => {
    submissionsAPI.unified.mockResolvedValue({ data: { items: queueItems() } })
    let resolveSave
    experimentsAPI.updateReview.mockImplementationOnce(() => new Promise((resolve) => { resolveSave = resolve }))
    const wrapper = mountPage()
    await flushPromises()
    await wrapper.get('#review-score').setValue('0')
    await wrapper.get('#review-feedback').setValue('首次给分')
    const button = wrapper.get('.save-button')
    await button.trigger('click')
    expect(experimentsAPI.updateReview).toHaveBeenCalledTimes(1)
    const payload = experimentsAPI.updateReview.mock.calls[0][1]
    expect(payload).toMatchObject({ expected_revision: 3, score: 0, feedback: '首次给分' })
    expect(payload).not.toHaveProperty('reason')
    expect(routerState.push).not.toHaveBeenCalled()
    expect(button.attributes('disabled')).toBeDefined()
    await button.trigger('click')
    expect(experimentsAPI.updateReview).toHaveBeenCalledTimes(1)
    resolveSave({ data: makeDetail({ score: 0, feedback: '首次给分', review_revision: 4 }) })
    await flushPromises()
    expect(routerState.push).toHaveBeenCalledWith({ path: '/teacher/submissions/22', query: { return_to: '/teacher/submissions/unified' } })
  })

  it('409 REVIEW_CONFLICT 不静默重试：三栏对照保留草稿，显式基于最新版本重审才用新 revision 再提交', async () => {
    submissionsAPI.unified.mockResolvedValue({ data: { items: queueItems([21]) } })
    const conflictError = {
      response: { status: 409, data: { detail: { code: 'REVIEW_CONFLICT', message: '提交评分已在其他页面更新，请刷新后重新提交', fields: {
        expected_revision: 3, current_revision: 4,
        current: makeDetail({ score: 88.3, feedback: '请补上空输入判断，运行后再看结果。', review_revision: 4, reviewed_by_name: '李老师', reviewed_at: '2026-12-17T10:00:00Z' }),
      } } } },
    }
    experimentsAPI.updateReview.mockRejectedValueOnce(conflictError)
    experimentsAPI.getSubmission.mockResolvedValueOnce({ data: makeDetail() })
    const wrapper = mountPage()
    await flushPromises()
    await wrapper.get('#review-score').setValue('70')
    await wrapper.get('#review-feedback').setValue('请补全函数，并补充空列表的处理。')
    await wrapper.get('.save-button').trigger('click')
    await flushPromises()

    expect(experimentsAPI.updateReview).toHaveBeenCalledTimes(1)
    expect(routerState.push).not.toHaveBeenCalled()
    expect(wrapper.findAll('[role="dialog"]')).toHaveLength(1)
    expect(wrapper.text()).toContain('这份提交已有新评分')
    const rows = wrapper.findAll('.sm-conflict-table tbody tr').map((row) => row.text())
    expect(rows[0]).toContain('打开页面时')
    expect(rows[0]).toContain('未评分')
    expect(rows[1]).toContain('当前已生效')
    expect(rows[1]).toContain('88.3')
    expect(rows[1]).toContain('李老师')
    expect(rows[1]).toContain('修订号 4')
    expect(rows[1]).toContain('请补上空输入判断')
    expect(rows[2]).toContain('本页草稿')
    expect(rows[2]).toContain('70')
    expect(rows[2]).toContain('请补全函数')
    expect(wrapper.text()).toContain('本页草稿已保留')
    expect(wrapper.get('#review-score').element.value).toBe('70')
    expect(wrapper.get('#review-feedback').element.value).toBe('请补全函数，并补充空列表的处理。')

    // 返回核对两版：草稿仍在，不写入、不自动重试
    await wrapper.findAll('button').find((button) => button.text() === '返回核对两版').trigger('click')
    await flushPromises()
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    expect(wrapper.get('#review-score').element.value).toBe('70')
    expect(experimentsAPI.updateReview).toHaveBeenCalledTimes(1)

    // 再次打开冲突，基于最新版本重新提交需要弹窗内显式确认
    experimentsAPI.updateReview.mockRejectedValueOnce(conflictError)
    await wrapper.get('.save-button').trigger('click')
    await flushPromises()
    expect(experimentsAPI.updateReview).toHaveBeenCalledTimes(2)
    await wrapper.get('.sm-reconfirm-open').trigger('click')
    expect(wrapper.text()).toContain('确认基于最新版本重新评分？')
    expect(wrapper.text()).toContain('修订号 4')
    expect(wrapper.text()).toContain('李老师')
    expect(experimentsAPI.updateReview).toHaveBeenCalledTimes(2)
    // 当前已存在生效分数 88.3，草稿改为 70 且未填改分原因时，须填写改分原因后才允许确认提交
    expect(wrapper.get('.sm-reconfirm-submit').attributes('disabled')).toBeDefined()
    await wrapper.get('#conflict-reconfirm-reason').setValue('核对边界条件后调整分数')
    expect(wrapper.get('.sm-reconfirm-submit').attributes('disabled')).toBeUndefined()

    const updated = makeDetail({ score: 70, feedback: '请补全函数，并补充空列表的处理。', review_revision: 5 })
    experimentsAPI.updateReview.mockResolvedValueOnce({ data: updated })
    experimentsAPI.getSubmission.mockResolvedValue({ data: updated })
    await wrapper.get('.sm-reconfirm-submit').trigger('click')
    await flushPromises()
    expect(experimentsAPI.updateReview).toHaveBeenCalledTimes(3)
    const firstPayload = experimentsAPI.updateReview.mock.calls[0][1]
    const reconfirmPayload = experimentsAPI.updateReview.mock.calls[2][1]
    expect(firstPayload.expected_revision).toBe(3)
    expect(reconfirmPayload).toMatchObject({
      expected_revision: 4, score: 70, feedback: '请补全函数，并补充空列表的处理。', reason: '核对边界条件后调整分数',
    })
    expect(reconfirmPayload.operation_id).toEqual(expect.any(String))
    expect(reconfirmPayload.operation_id).not.toBe(firstPayload.operation_id)
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('评分已发布')
  })

  it('采用当前版本后用当前 88.3 与当前 revision 作为新基线，不取整', async () => {
    submissionsAPI.unified.mockResolvedValue({ data: { items: queueItems([21]) } })
    const conflictError = {
      response: { status: 409, data: { detail: { code: 'REVIEW_CONFLICT', fields: {
        expected_revision: 3, current_revision: 4,
        current: makeDetail({ score: 88.3, feedback: '当前生效评语', review_revision: 4, reviewed_by_name: '李老师', reviewed_at: '2026-12-17T10:00:00Z' }),
      } } } },
    }
    experimentsAPI.updateReview.mockRejectedValueOnce(conflictError)
    const wrapper = mountPage()
    await flushPromises()
    await wrapper.get('#review-feedback').setValue('将被丢弃的草稿')
    await wrapper.get('.save-button').trigger('click')
    await flushPromises()
    await wrapper.findAll('button').find((button) => button.text() === '采用当前版本').trigger('click')
    await flushPromises()
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    expect(wrapper.get('#review-score').element.value).toBe('88.3')
    expect(wrapper.get('#review-feedback').element.value).toBe('当前生效评语')

    experimentsAPI.updateReview.mockResolvedValueOnce({ data: makeDetail({ score: 88.3, feedback: '基于当前继续修改', review_revision: 5 }) })
    experimentsAPI.getSubmission.mockResolvedValue({ data: makeDetail({ score: 88.3, feedback: '基于当前继续修改', review_revision: 5 }) })
    await wrapper.get('#review-feedback').setValue('基于当前继续修改')
    await wrapper.get('.save-button').trigger('click')
    await flushPromises()
    const payload = experimentsAPI.updateReview.mock.calls[1][1]
    expect(payload).toMatchObject({ expected_revision: 4, feedback: '基于当前继续修改' })
    expect(payload).not.toHaveProperty('score')
    expect(wrapper.text()).toContain('评分已发布')
  })

  it('409 未附当前版本且已失权：提示不可查看，禁用重新提交，草稿保留在本人', async () => {
    submissionsAPI.unified.mockResolvedValue({ data: { items: queueItems([21]) } })
    experimentsAPI.getSubmission
      .mockResolvedValueOnce({ data: makeDetail() })
      .mockRejectedValueOnce({ response: { status: 403, data: { detail: { code: 'FORBIDDEN', message: '无权查看' } } } })
    experimentsAPI.updateReview.mockRejectedValueOnce({
      response: { status: 409, data: { detail: { code: 'REVIEW_CONFLICT', fields: { expected_revision: 3, current_revision: 4 } } } },
    })
    const wrapper = mountPage()
    await flushPromises()
    await wrapper.get('#review-feedback').setValue('失权前草稿')
    await wrapper.get('.save-button').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('不可查看')
    expect(wrapper.text()).toContain('你已无权查看这份提交的最新评分')
    expect(wrapper.get('.sm-reconfirm-open').attributes('disabled')).toBeDefined()
    expect(wrapper.findAll('button').find((button) => button.text().includes('采用当前版本')).attributes('disabled')).toBeDefined()
    expect(wrapper.get('#review-feedback').element.value).toBe('失权前草稿')
    expect(JSON.stringify(localStorage)).toContain('失权前草稿')
  })

  it('非冲突失败保留草稿、留在当前学生且不刷新详情；只读时禁用全部评分控件', async () => {
    submissionsAPI.unified.mockResolvedValue({ data: { items: queueItems([21]) } })
    experimentsAPI.updateReview.mockRejectedValueOnce(new Error('offline'))
    const wrapper = mountPage()
    await flushPromises()
    await wrapper.get('#review-feedback').setValue('离线下仍要保留的草稿')
    await wrapper.get('.save-button').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('offline')
    expect(wrapper.get('#review-feedback').element.value).toBe('离线下仍要保留的草稿')
    expect(experimentsAPI.getSubmission).toHaveBeenCalledTimes(1)
    expect(routerState.push).not.toHaveBeenCalled()
    expect(JSON.stringify(localStorage)).toContain('离线下仍要保留的草稿')
    wrapper.unmount()

    // 侧栏选中只读教学班但详情本身为在教教学班（read_only=false）时不误锁
    contextState.readonly = true
    experimentsAPI.getSubmission.mockResolvedValueOnce({ data: makeDetail({ read_only: false }) })
    const activeWithArchivedSidebar = mountPage()
    await flushPromises()
    expect(activeWithArchivedSidebar.text()).not.toContain('当前学期已关闭或教学班只读')
    expect(activeWithArchivedSidebar.get('#review-score').attributes('disabled')).toBeUndefined()
    activeWithArchivedSidebar.unmount()

    // 详情返回 read_only=true 时禁用全部评分控件
    experimentsAPI.getSubmission.mockResolvedValueOnce({ data: makeDetail({ read_only: true }) })
    const readonly = mountPage()
    await flushPromises()
    expect(readonly.text()).toContain('当前学期已关闭或教学班只读')
    expect(readonly.get('#review-score').attributes('disabled')).toBeDefined()
    expect(readonly.get('#review-feedback').attributes('disabled')).toBeDefined()
    expect(readonly.get('.save-button').attributes('disabled')).toBeDefined()
  })

  it('LabSubmission 继续走原专用复核组件，普通评分入口不出现也不发 PATCH', async () => {
    experimentsAPI.getSubmission.mockResolvedValue({ data: makeDetail({ lab_enabled: true }) })
    const wrapper = mountPage({
      LabReviewPanel: { template: '<div class="lab-review-stub" />' },
      StageClassProgressPanel: { template: '<div class="lab-progress-stub" />' },
    })
    await flushPromises()
    expect(wrapper.find('.lab-review-stub').exists()).toBe(true)
    expect(wrapper.find('.lab-progress-stub').exists()).toBe(true)
    expect(wrapper.find('.sm-review-panel').exists()).toBe(false)
    expect(wrapper.find('#review-score').exists()).toBe(false)
    expect(wrapper.text()).toContain('LabSubmission')
    expect(experimentsAPI.updateReview).not.toHaveBeenCalled()
  })

  it('初始加载无权查看、404 与网络失败分别说明；历史不可用优雅降级', async () => {
    experimentsAPI.getSubmission.mockRejectedValueOnce({ response: { status: 403, data: { detail: { code: 'FORBIDDEN' } } } })
    const forbidden = mountPage()
    await flushPromises()
    expect(forbidden.text()).toContain('无权查看这份提交')
    forbidden.unmount()

    experimentsAPI.getSubmission.mockRejectedValueOnce({ response: { status: 404, data: { detail: { code: 'SUBMISSION_NOT_FOUND' } } } })
    const missing = mountPage()
    await flushPromises()
    expect(missing.text()).toContain('提交记录不存在或已不可见')
    missing.unmount()

    experimentsAPI.getSubmission.mockRejectedValueOnce(new Error('network'))
    const failed = mountPage()
    await flushPromises()
    expect(failed.text()).toContain('提交详情暂时无法加载')
    experimentsAPI.getSubmission.mockResolvedValueOnce({ data: makeDetail() })
    await failed.findAll('button').find((button) => button.text() === '重新加载').trigger('click')
    await flushPromises()
    expect(failed.text()).toContain('数据分析入门')
    experimentsAPI.getReviewHistory.mockRejectedValueOnce(new Error('404'))
    await failed.findAll('[role="tab"]').find((tab) => tab.text() === '历史记录').trigger('click')
    await flushPromises()
    expect(failed.text()).toContain('评分历史暂时无法读取')
  })

  it('按 return_to 返回来源队列并恢复来源筛选；非法外部返回地址被忽略', async () => {
    setupRoute({ query: { return_to: '/teacher/submissions?review_status=pending&page=2&course_id=3' } })
    const wrapper = mountPage()
    await flushPromises()
    expect(wrapper.text()).toContain('返回批改队列')
    expect(submissionsAPI.unified).not.toHaveBeenCalled()
    expect(experimentsAPI.listSubmissions).toHaveBeenCalledWith(expect.objectContaining({ page: 1, page_size: 100, review_status: 'pending', course_id: 3 }))
    await wrapper.findAll('button').find((button) => button.text().includes('返回批改队列')).trigger('click')
    expect(routerState.push).toHaveBeenCalledWith('/teacher/submissions?review_status=pending&page=2&course_id=3')
    wrapper.unmount()

    setupRoute({ query: { return_to: 'https://evil.example/teacher/submissions' } })
    const unsafe = mountPage()
    await flushPromises()
    await unsafe.findAll('button').find((button) => button.text().includes('返回提交与评分')).trigger('click')
    expect(routerState.push).toHaveBeenLastCalledWith('/teacher/submissions/unified')
    unsafe.unmount()

    contextState.readonly = true
    contextState.load.mockClear()
    setupRoute({ path: '/admin/submissions/21', meta: { role: 'admin' }, query: { return_to: '/teacher/submissions?page=2' } })
    const adminPage = mountPage()
    await flushPromises()
    expect(contextState.load).not.toHaveBeenCalled()
    await adminPage.findAll('button').find((button) => button.text().includes('返回提交与评分')).trigger('click')
    expect(routerState.push).toHaveBeenLastCalledWith('/admin/submissions/unified')
  })

  it('T04：任务要求页签渲染原始实验要求与只读提示格（不含学生作答），提供保留批改返回上下文的源实验链接', async () => {
    setupRoute({
      id: '3630',
      path: '/teacher/submissions/3630',
      query: { return_to: '/teacher/submissions/unified?offering_id=184' },
    })
    experimentsAPI.getSubmission.mockResolvedValue({
      data: makeDetail({
        id: 3630,
        entry_name: '条件判断与循环结构：动手实验',
        entry_type: 'lesson',
        entry_id: 1367,
        course_id: 118,
        offering_id: 184,
        template_id: 105,
        task_requirement: '## 实验目标\n完成 `for` 循环统计。',
        task_requirement_source: 'lesson',
        assessment_requirements: '所有边界测试用例均须通过。',
        task_prompt_cells: [
          { id: 'intro', source: '### 步骤一\n阅读数据并编写循环。', order: 0 },
        ],
        source_experiment_status: 'available',
        source_experiment_target: 'course_manage',
        cells_snapshot: {
          intro: '### 步骤一\n阅读数据并编写循环。',
          exercise: 'print("STUDENT_SECRET_ANSWER")',
        },
        cell_metadata: {
          intro: { type: 'markdown', order: 0, student_editable: false },
          exercise: { type: 'code', order: 1, student_editable: true },
        },
        // 兼容历史列表格式 outputs_snapshot
        outputs_snapshot: {
          exercise: [{ type: 'stream', name: 'stdout', text: 'STUDENT_SECRET_ANSWER\n' }],
        },
      }),
    })

    const wrapper = mountPage()
    await flushPromises()

    // 兼容列表格式输出正常展示
    expect(wrapper.text()).toContain('STUDENT_SECRET_ANSWER')

    await wrapper.findAll('[role="tab"]').find((tab) => tab.text() === '任务要求').trigger('click')
    await flushPromises()
    const taskPanel = wrapper.get('[aria-label="原始实验任务要求"]')
    expect(taskPanel.text()).toContain('实验目标')
    expect(taskPanel.text()).toContain('完成 for 循环统计。')
    expect(taskPanel.text()).toContain('所有边界测试用例均须通过。')
    expect(taskPanel.text()).toContain('步骤一')
    expect(taskPanel.text()).not.toContain('STUDENT_SECRET_ANSWER')
    expect(taskPanel.text()).not.toContain('提交详情未返回任务要求')

    const sourceBtn = taskPanel.get('.sm-source-exp-link')
    await sourceBtn.trigger('click')
    expect(routerState.push).toHaveBeenCalledWith({
      path: '/teacher/courses/118/manage',
      query: expect.objectContaining({
        offering_id: '184',
        lesson_id: '1367',
        return_to: '/teacher/submissions/3630?return_to=%2Fteacher%2Fsubmissions%2Funified%3Foffering_id%3D184',
      }),
    })
  })

  it('T04：源实验缺失或无权访问时给出可执行说明而非空白回退', async () => {
    experimentsAPI.getSubmission.mockResolvedValue({
      data: makeDetail({
        entry_description: null,
        task_requirement: null,
        task_prompt_cells: [],
        source_experiment_status: 'deleted',
        source_experiment_target: null,
        source_experiment_unavailable_reason: '原始实验或模板已被删除，无法跳转查看。',
      }),
    })
    const wrapper = mountPage()
    await flushPromises()
    await wrapper.findAll('[role="tab"]').find((tab) => tab.text() === '任务要求').trigger('click')
    await flushPromises()
    const taskPanel = wrapper.get('[aria-label="原始实验任务要求"]')
    expect(taskPanel.text()).toContain('原始实验或模板已被删除，无法跳转查看。')
    expect(taskPanel.find('.sm-source-exp-link').exists()).toBe(false)
  })
})

describe('F03/F04 异步竞态、冲突弹窗与跨学生防错改', () => {
  it('慢详情响应晚返回不覆盖当前提交，返回 ID 与路由不符时拒绝渲染与提交', async () => {
    let resolve21
    let resolve22
    const detail21 = makeDetail({ id: 21, student_name: '学生21', student_username: '20260021', review_revision: 3 })
    const detail22 = makeDetail({ id: 22, student_name: '学生22', student_username: '20260022', review_revision: 3 })
    experimentsAPI.getSubmission.mockImplementation((submissionId) => {
      if (String(submissionId) === '21') return new Promise((resolve) => { resolve21 = resolve })
      if (String(submissionId) === '22') return new Promise((resolve) => { resolve22 = resolve })
      return Promise.resolve({ data: makeDetail({ id: Number(submissionId) }) })
    })
    experimentsAPI.updateReview.mockResolvedValue({ data: makeDetail({ id: 22, score: 95, feedback: '22号评语', review_revision: 4 }) })
    submissionsAPI.unified.mockResolvedValue({ data: { items: queueItems([21, 22]) } })

    const wrapper = mountPage()
    await nextTick()

    routerState.route.params = { id: '22' }
    routerState.route.path = '/teacher/submissions/22'
    await nextTick()
    resolve22({ data: detail22 })
    await flushPromises()
    resolve21({ data: detail21 })
    await flushPromises()

    expect(wrapper.text()).toContain('学生22')
    expect(wrapper.text()).not.toContain('学生21')

    await wrapper.get('#review-score').setValue('95')
    await wrapper.get('#review-feedback').setValue('22号评语')
    await wrapper.get('.save-button').trigger('click')
    await flushPromises()
    expect(experimentsAPI.updateReview).toHaveBeenCalledTimes(1)
    expect(experimentsAPI.updateReview).toHaveBeenCalledWith(22, expect.objectContaining({ score: 95, feedback: '22号评语' }))
    wrapper.unmount()

    vi.clearAllMocks()
    setupRoute({ id: '21', path: '/teacher/submissions/21' })
    experimentsAPI.getSubmission.mockResolvedValueOnce({ data: makeDetail({ id: 99, student_name: '错位学生' }) })
    const mismatched = mountPage()
    await flushPromises()
    expect(mismatched.text()).not.toContain('错位学生')
    expect(mismatched.find('.save-button').exists()).toBe(false)
    expect(mismatched.text()).toContain('提交详情暂时无法加载')
    mismatched.unmount()
  })

  it('在途发布期间离开页面（卸载）：返回后清理原草稿且绝不触发自动跳转', async () => {
    submissionsAPI.unified.mockResolvedValue({ data: { items: queueItems([20, 21, 22]) } })
    let resolveSave
    experimentsAPI.updateReview.mockImplementationOnce(() => new Promise((resolve) => { resolveSave = resolve }))

    const wrapper = mountPage()
    await flushPromises()
    await wrapper.get('#review-score').setValue('85')
    await wrapper.get('#review-feedback').setValue('21号草稿')
    expect(localStorage.getItem('dai.teacher.experimentReviewDraft.v1:1:21:unified')).toContain('21号草稿')
    await wrapper.get('.save-button').trigger('click')
    await nextTick()

    // 在 updateReview 未返回前离开页面（模拟 App.vue 路由切换导致组件卸载）
    wrapper.unmount()
    resolveSave({ data: makeDetail({ id: 21, score: 85, feedback: '21号草稿', review_revision: 4 }) })
    await flushPromises()
    expect(routerState.push).not.toHaveBeenCalled()
    expect(localStorage.getItem('dai.teacher.experimentReviewDraft.v1:1:21:unified')).toBeNull()

    // 也在 updateReview 成功后、loadHistory 挂起期间离开页面，验证同样不触发自动跳转
    vi.clearAllMocks()
    localStorage.clear()
    setupRoute({ id: '21', path: '/teacher/submissions/21' })
    submissionsAPI.unified.mockResolvedValue({ data: { items: queueItems([20, 21, 22]) } })
    experimentsAPI.getSubmission.mockResolvedValue({ data: makeDetail({ id: 21 }) })
    experimentsAPI.updateReview.mockResolvedValueOnce({ data: makeDetail({ id: 21, score: 88, feedback: '待跳转', review_revision: 4 }) })
    let resolveHistory
    experimentsAPI.getReviewHistory.mockImplementationOnce(() => new Promise((resolve) => { resolveHistory = resolve }))

    const second = mountPage()
    await flushPromises()
    await second.get('#review-score').setValue('88')
    await second.get('#review-feedback').setValue('待跳转')
    await second.get('.save-button').trigger('click')
    await nextTick()
    await flushPromises()
    second.unmount()
    resolveHistory({ data: [] })
    await flushPromises()
    expect(routerState.push).not.toHaveBeenCalled()
  })

  it('在途发布期间切至其他提交：旧成功不覆写新页草稿与数据，旧 409 冲突不弹出在新页上', async () => {
    submissionsAPI.unified.mockResolvedValue({ data: { items: queueItems([20, 21, 22]) } })
    experimentsAPI.getSubmission.mockImplementation((submissionId) => Promise.resolve({
      data: makeDetail({ id: Number(submissionId), student_name: `学生${submissionId}`, review_revision: 3 }),
    }))
    let resolveSave21
    experimentsAPI.updateReview.mockImplementationOnce(() => new Promise((resolve) => { resolveSave21 = resolve }))

    // 预置 22 号学生的本机草稿
    localStorage.setItem('dai.teacher.experimentReviewDraft.v1:1:22:unified', JSON.stringify({
      version: 1, savedAt: new Date().toISOString(), teacherId: 1, submissionId: 22, source: 'unified',
      scoreInput: '76', feedback: '22号未发布草稿', reason: '',
    }))

    const wrapper = mountPage()
    await flushPromises()
    await wrapper.get('#review-score').setValue('90')
    await wrapper.get('#review-feedback').setValue('21号评语')
    await wrapper.get('.save-button').trigger('click')
    await nextTick()

    routerState.route.params = { id: '22' }
    routerState.route.path = '/teacher/submissions/22'
    await flushPromises()
    expect(wrapper.text()).toContain('学生22')
    expect(wrapper.get('#review-feedback').element.value).toBe('22号未发布草稿')

    // 21 号提交滞后成功：不能覆盖 22 号数据/草稿、不能触发跳转
    resolveSave21({ data: makeDetail({ id: 21, student_name: '学生21', score: 90, feedback: '21号评语', review_revision: 4 }) })
    await flushPromises()
    expect(routerState.push).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('学生22')
    expect(wrapper.text()).not.toContain('学生21')
    expect(wrapper.get('#review-feedback').element.value).toBe('22号未发布草稿')
    expect(localStorage.getItem('dai.teacher.experimentReviewDraft.v1:1:21:unified')).toBeNull()
    expect(localStorage.getItem('dai.teacher.experimentReviewDraft.v1:1:22:unified')).toContain('22号未发布草稿')

    // 再次验证：22 号提交在途时切到 20 号，22 号返回 409 不得把冲突弹窗弹在 20 号页面上
    let rejectConflict22
    experimentsAPI.updateReview.mockImplementationOnce(() => new Promise((_, reject) => { rejectConflict22 = reject }))
    await wrapper.get('.save-button').trigger('click')
    await nextTick()

    routerState.route.params = { id: '20' }
    routerState.route.path = '/teacher/submissions/20'
    await flushPromises()
    expect(wrapper.text()).toContain('学生20')

    rejectConflict22({
      response: { status: 409, data: { detail: { code: 'REVIEW_CONFLICT', fields: {
        expected_revision: 3, current_revision: 4,
        current: makeDetail({ id: 22, student_name: '学生22', score: 88.3, feedback: '22号他人评语', review_revision: 4 }),
      } } } },
    })
    await flushPromises()
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('学生20')
    expect(wrapper.text()).not.toContain('22号他人评语')
    wrapper.unmount()
  })

  it('慢评分历史与慢队列响应晚返回不污染当前记录历史页签或下一份目标', async () => {
    let resolveHistory21
    let resolveHistory22
    experimentsAPI.getSubmission.mockImplementation((submissionId) => Promise.resolve({
      data: makeDetail({ id: Number(submissionId), student_name: `学生${submissionId}` }),
    }))
    experimentsAPI.getReviewHistory.mockImplementation((submissionId) => {
      if (String(submissionId) === '21') return new Promise((resolve) => { resolveHistory21 = resolve })
      if (String(submissionId) === '22') return new Promise((resolve) => { resolveHistory22 = resolve })
      return Promise.resolve({ data: [] })
    })

    let resolveQueueOld
    let resolveQueueNew
    submissionsAPI.unified.mockImplementation((params = {}) => {
      if (params.course_id === 1) return new Promise((resolve) => { resolveQueueOld = resolve })
      if (params.course_id === 2) return new Promise((resolve) => { resolveQueueNew = resolve })
      return Promise.resolve({ data: { items: [] } })
    })

    setupRoute({ id: '21', path: '/teacher/submissions/21', query: { return_to: '/teacher/submissions/unified?course_id=1' } })
    const wrapper = mountPage()
    await flushPromises()

    // 触发 21 号历史加载（挂起），同时变更 return_to 触发新队列请求
    await wrapper.findAll('[role="tab"]').find((tab) => tab.text() === '历史记录').trigger('click')
    await nextTick()
    routerState.route.query = { return_to: '/teacher/submissions/unified?course_id=2' }
    await nextTick()

    // 新队列先返回，旧队列后返回：下一份必须是新队列的 32，而不是旧队列的 29
    resolveQueueNew({ data: { items: queueItems([21, 32]) } })
    await flushPromises()
    resolveQueueOld({ data: { items: queueItems([21, 29]) } })
    await flushPromises()

    const nextButton = wrapper.findAll('button').find((button) => button.text() === '下一份')
    await nextButton.trigger('click')
    expect(routerState.push).toHaveBeenLastCalledWith({
      path: '/teacher/submissions/32',
      query: { return_to: '/teacher/submissions/unified?course_id=2' },
    })

    // 切换到 22 号并打开历史：21 号慢历史不得阻塞 22 号历史加载，也不得写入 22 号历史列表
    routerState.route.params = { id: '22' }
    routerState.route.path = '/teacher/submissions/22'
    await flushPromises()
    await wrapper.findAll('[role="tab"]').find((tab) => tab.text() === '历史记录').trigger('click')
    await nextTick()
    expect(experimentsAPI.getReviewHistory).toHaveBeenCalledWith(22)

    resolveHistory22({ data: [{ id: 202, revision: 2, action: 'first_score', score_before: null, score_after: 92, feedback_before: '', feedback_after: '22号历史', reason: '22号原因', actor_name: '王老师', created_at: '2026-12-16T10:00:00Z' }] })
    await flushPromises()
    resolveHistory21({ data: [{ id: 201, revision: 1, action: 'first_score', score_before: null, score_after: 60, feedback_before: '', feedback_after: '21号历史', reason: '21号原因', actor_name: '李老师', created_at: '2026-12-15T10:00:00Z' }] })
    await flushPromises()

    const historyText = wrapper.get('[aria-label="评分历史"]').text()
    expect(historyText).toContain('22号历史')
    expect(historyText).not.toContain('21号历史')
    wrapper.unmount()
  })
})
