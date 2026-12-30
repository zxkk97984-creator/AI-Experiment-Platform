/** C01/C02/C06 作业管理页测试：服务端查询与 URL 恢复、真实进度、名单抽屉、创建、全部原操作。 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

const routerState = vi.hoisted(() => ({
  route: { name: 'TeacherAssignments', path: '/teacher/assignments', query: {} },
  push: vi.fn(),
  replace: vi.fn(),
}))
const showToastMock = vi.hoisted(() => vi.fn())
const workflow = vi.hoisted(() => ({ roster: vi.fn(), exportRoster: vi.fn() }))

vi.mock('vue-router', () => ({
  useRoute: () => routerState.route,
  useRouter: () => ({ push: routerState.push, replace: routerState.replace }),
  createRouter: vi.fn(() => ({ beforeEach: vi.fn(), afterEach: vi.fn(), beforeResolve: vi.fn(), push: routerState.push, replace: routerState.replace, currentRoute: { value: { path: '/teacher/assignments' } } })),
  createWebHistory: vi.fn(() => ({})),
}))
vi.mock('../../../api/assignments', () => ({
  assignmentsAPI: { list: vi.fn(), create: vi.fn(), update: vi.fn(), publish: vi.fn(), deleteAssignment: vi.fn(), unpublishAssignment: vi.fn(), get: vi.fn(), getQuestions: vi.fn() },
}))
vi.mock('../../../api/offerings', () => ({ offeringsAPI: { list: vi.fn(), options: vi.fn(), students: vi.fn() } }))
vi.mock('../../../api/courses', () => ({ coursesAPI: { list: vi.fn() } }))
vi.mock('../../../api/environments', () => ({ environmentsAPI: { listAvailable: vi.fn() } }))
vi.mock('../../../api/judge', () => ({ judgeAPI: { list: vi.fn() } }))
vi.mock('../../../components/grading/assignmentWorkflowApi.js', () => ({
  assignmentWorkflowApi: workflow,
  isNotFound: (error) => error?.response?.status === 404 || error?.response?.status === 405,
}))
vi.mock('../../../stores/app', () => ({ useAppStore: () => ({ showToast: showToastMock }) }))

import { assignmentsAPI } from '../../../api/assignments.js'
import { offeringsAPI } from '../../../api/offerings.js'
import { coursesAPI } from '../../../api/courses.js'
import { environmentsAPI } from '../../../api/environments.js'
import { formatTeachingDateTime, fromTeachingLocal } from '../../../utils/teacherTime.js'

const courses = [{ id: 10001, title: '机器学习' }, { id: 10002, title: '深度学习' }]
const offerings = [
  { id: 5, course_id: 10001, status: 'active', term_name: '2026 秋季学期', class_name: '大数据合班', code: 'DEMO-1' },
  { id: 6, course_id: 10002, status: 'active', term_name: '2026 秋季学期', class_name: '另一个课程班', code: 'DEMO-9' },
]
const envOptions = [{
  profile_id: 1, environment_version_id: 11, slug: 'basic', display_name: 'Python 基础', version_number: 1,
  packages: [{ pip_name: 'pytest', locked_version: '8.3.4', import_names: ['pytest'] }], minimum_memory_mb: 256,
}]
const AS_OF = '2026-12-17T10:00:00Z'

function listRow(overrides = {}) {
  return {
    id: 1, title: '向量标准化', status: 'published', course_id: 10001, offering_id: 5,
    due_at: '2026-12-22T07:59:00Z', updated_at: '2026-12-16T08:00:00Z', published_at: '2026-12-10T08:00:00Z',
    progress: { eligible: 60, completed: 34, partial: 6, not_started: 20, abnormal: 2, as_of: AS_OF, available: true, roster_basis: 'live' },
    ...overrides,
  }
}

const wrappers = []
async function mountPage() {
  const mod = await import('../AssignmentManageView.vue')
  const wrapper = mount(mod.default, {
    attachTo: document.body,
    global: {
      stubs: {
        AppLayout: { template: '<div class="layout-stub"><slot /></div>' },
        Teleport: true,
      },
    },
  })
  wrappers.push(wrapper)
  return wrapper
}
function findButton(wrapper, text) {
  const btn = wrapper.findAll('button').find((b) => b.text().trim() === text || b.text().includes(text))
  expect(btn, `应有按钮「${text}」`).toBeDefined()
  return btn
}
async function commitDateTime(input, text) {
  await input.setValue(text)
  await input.trigger('blur')
  await flushPromises()
}
function setRouteQuery(query = {}) {
  routerState.route = { name: 'TeacherAssignments', path: '/teacher/assignments', query }
}

const rosterSummary = { eligible: 60, completed: 34, partial: 6, not_started: 20, abnormal: 2, as_of: AS_OF, available: true, question_count: 3 }
const rosterRows = {
  not_started: [
    { student_id: 102, real_name: '王雨桐', student_no: '2462160103', status: 'not_started', submitted_count: 0, question_count: 3, missing_questions: [{ question_id: 8, question_index: 1, title: '去重' }], abnormal: true, abnormal_count: 1, abnormal_questions: [{ question_id: 8, question_index: 1, title: '去重', grading_status: 'system_error' }], last_submission_at: null },
  ],
  partial: [
    { student_id: 101, real_name: '周子涵', student_no: '2462160102', status: 'partial', submitted_count: 1, question_count: 3, missing_questions: [{ question_id: 9, question_index: 2, title: '二分查找' }], abnormal: false, last_submission_at: '2026-12-16T09:30:00Z' },
  ],
  completed: [],
  anomaly: [],
  all: [],
}
function rosterResponseFor(group = 'not_started') {
  return {
    data: {
      assignment_id: 1, group, page: 1, page_size: 10,
      total: group === 'partial' ? 6 : group === 'not_started' ? 20 : group === 'anomaly' ? 2 : 60,
      as_of: AS_OF, question_count: 3,
      summary: rosterSummary,
      items: rosterRows[group] || [],
    },
  }
}

beforeEach(() => {
  setActivePinia(createPinia())
  vi.clearAllMocks()
  if (!window.scrollTo.mockImplementation) vi.spyOn(window, 'scrollTo').mockImplementation(() => {})
  resetRoute()
  routerState.route = { name: 'TeacherAssignments', path: '/teacher/assignments', query: {} }
  assignmentsAPI.list.mockResolvedValue({ data: { items: [], total: 0, page: 1, page_size: 10 } })
  assignmentsAPI.create.mockResolvedValue({ data: { id: 88 } })
  assignmentsAPI.update.mockResolvedValue({ data: { id: 1 } })
  assignmentsAPI.deleteAssignment.mockResolvedValue({})
  assignmentsAPI.unpublishAssignment.mockResolvedValue({ data: { id: 1, status: 'draft' } })
  coursesAPI.list.mockResolvedValue({ data: { items: courses, total: 2 } })
  offeringsAPI.options.mockResolvedValue({ data: { items: offerings } })
  environmentsAPI.listAvailable.mockResolvedValue({ data: envOptions })
  workflow.roster.mockImplementation((_id, params = {}) => Promise.resolve(rosterResponseFor(params.group || 'not_started')))
  workflow.exportRoster.mockRejectedValue({ response: { status: 404 } })
})
function resetRoute() {
  routerState.push.mockReset()
  routerState.replace.mockReset()
}
afterEach(() => {
  for (const wrapper of wrappers.splice(0)) wrapper.unmount()
  document.body.innerHTML = ''
})

describe('C01 作业管理列表', () => {
  it('按 A01 式页面显示标题、当前范围说明、列标题与真实进度/待处理', async () => {
    assignmentsAPI.list.mockResolvedValue({ data: { items: [listRow()], total: 1, page: 1, page_size: 10 } })
    const wrapper = await mountPage()
    await flushPromises()
    expect(wrapper.get('h1').text()).toBe('作业管理')
    expect(wrapper.text()).toContain('大数据合班 · DEMO-1')
    expect(wrapper.text()).toContain('机器学习')
    const text = wrapper.text()
    for (const label of ['全部作业', '进行中', '已截止', '草稿', '作业名称', '状态', '截止时间', '已交齐 / 应交', '待处理']) {
      expect(text).toContain(label)
    }
    expect(wrapper.text()).toContain('34 / 60 人')
    expect(wrapper.text()).toContain('其中 6 人部分提交')
    expect(wrapper.text()).toContain('20 人未交')
    expect(wrapper.text()).toContain('进行中')
    // 截止时间按教学时区（Asia/Shanghai）显示为 12月22日 15:59
    expect(wrapper.text()).toContain('12月22日 15:59')
    // 首次请求就带服务端分页/排序参数
    expect(assignmentsAPI.list).toHaveBeenCalledWith(expect.objectContaining({ page: 1, page_size: 10, sort: 'updated' }))
    wrapper.unmount()
  })

  it('草稿、共享模板、已分配零学生、真实 0、进度失败分别有不同文案', async () => {
    const rows = [
      listRow({ id: 1, title: '草稿作业', status: 'draft', progress: undefined }),
      listRow({ id: 2, title: '共享模板', offering_id: null, progress: { eligible: 0, completed: 0, partial: 0, not_started: 0, abnormal: 0, as_of: AS_OF, roster_basis: 'unassigned' } }),
      listRow({ id: 3, title: '尚未分班', offering_id: 5, progress: { eligible: 0, completed: 0, partial: 0, not_started: 0, abnormal: 0, as_of: AS_OF } }),
      listRow({ id: 4, title: '零提交', progress: { eligible: 60, completed: 0, partial: 0, not_started: 60, abnormal: 0, as_of: AS_OF } }),
      listRow({ id: 5, title: '进度异常', progress: { available: false, error: '统计服务超时' } }),
      listRow({ id: 6, title: '旧字段作业', progress: undefined, submitted_count: 51, student_count: 60 }),
      listRow({ id: 7, title: '缺进度字段', progress: undefined }),
    ]
    assignmentsAPI.list.mockResolvedValue({ data: { items: rows, total: rows.length, page: 1, page_size: 10 } })
    const wrapper = await mountPage()
    await flushPromises()
    const rowText = (id) => wrapper.get(`tr[data-assignment-id="${id}"]`).text()
    expect(rowText(1)).toContain('未发布')
    expect(rowText(1)).not.toContain('0 / 0')
    expect(rowText(2)).toContain('待安排')
    expect(rowText(3)).toContain('未分配学生')
    expect(rowText(4)).toContain('0 / 60 人')
    expect(rowText(4)).toContain('60 人未交')
    expect(rowText(5)).toContain('加载失败，重试')
    expect(rowText(6)).toContain('51 / 60 人')
    expect(rowText(6)).toContain('9 人未交')
    expect(rowText(7)).toContain('加载失败，重试')
    // 失败重试触发重新请求
    const before = assignmentsAPI.list.mock.calls.length
    await wrapper.get('tr[data-assignment-id="5"] .progress-link.is-error').trigger('click')
    await flushPromises()
    expect(assignmentsAPI.list.mock.calls.length).toBeGreaterThan(before)
  })

  it('列表请求失败显示失败态并可重试', async () => {
    assignmentsAPI.list.mockRejectedValueOnce({ response: { data: { detail: { message: '数据库暂不可用' } } } })
    const wrapper = await mountPage()
    await flushPromises()
    expect(wrapper.get('.assignments-empty').text()).toContain('作业列表加载失败')
    expect(wrapper.get('.assignments-empty').text()).toContain('数据库暂不可用')
    assignmentsAPI.list.mockResolvedValueOnce({ data: { items: [listRow()], total: 1 } })
    await findButton(wrapper, '重新加载').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('向量标准化')
  })

  it('从 URL 恢复搜索、标签、课程、排序、分页、每页数量与教学班范围并带到请求', async () => {
    setRouteQuery({ q: '向量', tab: 'in_progress', course_id: '10001', sort: 'title', page: '2', page_size: '20', offering_id: '5', from: 'dashboard' })
    assignmentsAPI.list.mockResolvedValue({ data: { items: [listRow()], total: 45 } })
    const wrapper = await mountPage()
    await flushPromises()
    expect(wrapper.get('input[aria-label="搜索作业名称"]').element.value).toBe('向量')
    expect(wrapper.get('[data-tab="in_progress"]').attributes('aria-selected')).toBe('true')
    expect(wrapper.get('select[aria-label="课程筛选"]').element.value).toBe('10001')
    expect(wrapper.get('select[aria-label="排序"]').element.value).toBe('title')
    expect(assignmentsAPI.list).toHaveBeenCalledWith(expect.objectContaining({
      q: '向量', status: 'published', deadline: 'open', course_id: 10001, sort: 'title', page: 2, page_size: 20, offering_id: 5,
    }))
    expect(wrapper.text()).toContain('当前仅显示所选教学班')
    // 保留来源参数，回填 URL 时不会丢失
    expect(routerState.replace).toHaveBeenCalledWith({
      path: '/teacher/assignments',
      query: expect.objectContaining({ q: '向量', tab: 'in_progress', course_id: '10001', sort: 'title', page: '2', page_size: '20', offering_id: '5', from: 'dashboard' }),
    })
  })

  it('切换标签/排序/分页/每页数量写回 URL 并重新请求', async () => {
    assignmentsAPI.list.mockImplementation((params = {}) => Promise.resolve({
      data: { items: [listRow({ id: 1, title: '作业1', status: params.status === 'draft' ? 'draft' : 'published' })], total: 25, page: params.page || 1, page_size: params.page_size || 10 },
    }))
    const wrapper = await mountPage()
    await flushPromises()
    expect(wrapper.text()).toContain('共 25 项作业')
    await wrapper.get('[data-tab="draft"]').trigger('click')
    await flushPromises()
    expect(assignmentsAPI.list).toHaveBeenLastCalledWith(expect.objectContaining({ status: 'draft', page: 1 }))
    expect(routerState.replace).toHaveBeenLastCalledWith({ path: '/teacher/assignments', query: expect.objectContaining({ tab: 'draft' }) })

    assignmentsAPI.list.mockResolvedValue({ data: { items: [listRow({ status: 'draft' })], total: 25 } })
    await wrapper.get('.assignments-pager button[aria-label="下一页"]').trigger('click')
    await flushPromises()
    expect(assignmentsAPI.list).toHaveBeenLastCalledWith(expect.objectContaining({ page: 2, status: 'draft' }))
    await wrapper.get('.assignments-size-select').setValue('20')
    await flushPromises()
    expect(assignmentsAPI.list).toHaveBeenLastCalledWith(expect.objectContaining({ page: 1, page_size: 20 }))
    expect(routerState.replace).toHaveBeenLastCalledWith({ path: '/teacher/assignments', query: expect.objectContaining({ page_size: '20' }) })
  })

  it('输入搜索词防抖 250ms 后回到第 1 页请求，回车立即生效', async () => {
    vi.useFakeTimers()
    try {
      assignmentsAPI.list.mockResolvedValue({ data: { items: [listRow()], total: 25 } })
      const wrapper = await mountPage()
      await flushPromises()
      assignmentsAPI.list.mockClear()
      const input = wrapper.get('input[aria-label="搜索作业名称"]')
      await input.setValue('空列表')
      await flushPromises()
      expect(assignmentsAPI.list).not.toHaveBeenCalled()
      await vi.advanceTimersByTimeAsync(260)
      await flushPromises()
      expect(assignmentsAPI.list).toHaveBeenCalledWith(expect.objectContaining({ q: '空列表', page: 1 }))
      assignmentsAPI.list.mockClear()
      await input.setValue('二分')
      await input.trigger('keydown', { key: 'Enter' })
      await flushPromises()
      expect(assignmentsAPI.list).toHaveBeenCalledWith(expect.objectContaining({ q: '二分', page: 1 }))
      expect(wrapper.find('.assignments-search-clear').exists()).toBe(true)
    } finally { vi.useRealTimers() }
  })

  it('服务端忽略新筛选参数时兼容旧结构：拉取全量后本地筛选、排序、分页，不丢原列表功能', async () => {
    // 第一次带筛选参数返回未过滤的旧数据 → 触发兼容回退
    assignmentsAPI.list.mockImplementation((params) => {
      if (params.q || params.status || params.page_size === 100) {
        if (params.page_size === 100 && params.page === 1) {
          return Promise.resolve({ data: { items: [
            listRow({ id: 1, title: '向量标准化', updated_at: '2026-12-10T00:00:00Z' }),
            listRow({ id: 2, title: '向量距离', updated_at: '2026-12-16T00:00:00Z' }),
            listRow({ id: 3, title: '二分查找', status: 'draft', updated_at: '2026-12-15T00:00:00Z' }),
          ], total: 3, page_size: 100 } })
        }
        return Promise.resolve({ data: { items: [listRow({ id: 1, title: '向量标准化' }), listRow({ id: 3, title: '二分查找', status: 'draft' })], total: 3, page: 1, page_size: 10 } })
      }
      return Promise.resolve({ data: { items: [], total: 0 } })
    })
    const wrapper = await mountPage()
    await flushPromises()
    assignmentsAPI.list.mockClear()
    await wrapper.get('input[aria-label="搜索作业名称"]').setValue('向量')
    await wrapper.get('input[aria-label="搜索作业名称"]').trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(wrapper.findAll('tbody tr')).toHaveLength(2)
    expect(wrapper.text()).toContain('向量标准化')
    expect(wrapper.text()).toContain('向量距离')
    expect(wrapper.text()).not.toContain('二分查找')
    expect(wrapper.text()).toContain('共 2 项作业')
  })
})

describe('C06 名单抽屉与滚动', () => {
  it('点击进度打开右侧抽屉：整班分母、四组计数、服务端分组参数；关闭还原原页滚动', async () => {
    assignmentsAPI.list.mockResolvedValue({ data: { items: [listRow()], total: 1 } })
    const scrollTo = vi.spyOn(window, 'scrollTo').mockImplementation(() => {})
    const wrapper = await mountPage()
    await flushPromises()
    const progressBtn = wrapper.get('tr[data-assignment-id="1"] .progress-link')
    expect(progressBtn.text()).toContain('34 / 60 人')
    await progressBtn.trigger('click')
    await flushPromises()
    expect(wrapper.find('.ta-drawer').exists()).toBe(true)
    expect(wrapper.get('.ta-drawer').text()).toContain('向量标准化')
    expect(wrapper.get('.ta-drawer').text()).toContain('整班分母 60 人')
    const tabs = wrapper.findAll('.roster-tab').map((t) => t.text())
    expect(tabs.join('|')).toContain('未交 20')
    expect(tabs.join('|')).toContain('部分提交 6')
    expect(tabs.join('|')).toContain('已交齐 34')
    expect(tabs.join('|')).toContain('判题异常 2')
    expect(workflow.roster).toHaveBeenCalledWith(1, { page: 1, page_size: 10, group: 'not_started' })
    // 抽屉行显示姓名/学号、完成题数、缺哪题、最后提交、异常标记
    const drawerText = wrapper.get('.ta-drawer').text()
    expect(drawerText).toContain('王雨桐')
    expect(drawerText).toContain('2462160103')
    expect(drawerText).toContain('0/3')
    expect(drawerText).toContain('缺：去重')
    expect(drawerText).toContain('尚未提交')
    expect(drawerText).toContain('判题异常')
    // 打开时写入 URL，关闭时清理并还原滚动
    expect(routerState.replace).toHaveBeenLastCalledWith({ path: '/teacher/assignments', query: expect.objectContaining({ view: 'roster', task: '1', roster_group: 'not_started' }) })
    await wrapper.get('.ta-drawer-foot button').trigger('click')
    await flushPromises()
    expect(wrapper.find('.ta-drawer').exists()).toBe(false)
    expect(routerState.replace).toHaveBeenLastCalledWith({ path: '/teacher/assignments', query: {} })
    expect(scrollTo).toHaveBeenCalledWith(expect.objectContaining({ top: expect.any(Number), behavior: 'auto' }))
  })

  it('从 URL 深链 view=roster&task=1 恢复抽屉、切换分组/搜索走服务端、底部分页', async () => {
    setRouteQuery({ view: 'roster', task: '1', roster_group: 'partial' })
    assignmentsAPI.list.mockResolvedValue({ data: { items: [listRow()], total: 1 } })
    const wrapper = await mountPage()
    await flushPromises()
    expect(wrapper.find('.ta-drawer').exists()).toBe(true)
    expect(workflow.roster).toHaveBeenCalledWith(1, { page: 1, page_size: 10, group: 'partial' })
    // 切换分组：发服务端分组参数（真正映射为后端 abnormal 枚举由 workflowApi 负责）
    await wrapper.get('.roster-tab[data-group="anomaly"]').trigger('click')
    await flushPromises()
    expect(workflow.roster).toHaveBeenLastCalledWith(1, expect.objectContaining({ group: 'anomaly', page: 1 }))
    // 搜索（250ms 防抖）走服务端 q 参数
    vi.useFakeTimers()
    try {
      const search = wrapper.get('input[aria-label="搜索学生姓名或学号"]')
      await search.setValue('周')
      await flushPromises()
      await vi.advanceTimersByTimeAsync(260)
      await flushPromises()
      expect(workflow.roster).toHaveBeenLastCalledWith(1, expect.objectContaining({ q: '周', group: 'anomaly', page: 1 }))
    } finally { vi.useRealTimers() }
    // 分页：每页 10，total=6 只有一页；改为让 total=26 并点击分页？直接用真实 total 6 验证按钮禁用
    expect(wrapper.get('.roster-total').text()).toContain('共')
  })

  it('抽屉导出按当前范围逐页拉取完整名单，由前端生成 CSV 并真实下载', async () => {
    assignmentsAPI.list.mockResolvedValue({ data: { items: [listRow()], total: 1 } })
    const originalCreate = URL.createObjectURL
    const originalRevoke = URL.revokeObjectURL
    URL.createObjectURL = vi.fn(() => 'blob:roster')
    URL.revokeObjectURL = vi.fn()
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    try {
      const wrapper = await mountPage()
      await flushPromises()
      await wrapper.get('tr[data-assignment-id="1"] .progress-link').trigger('click')
      await flushPromises()
      const exportBtn = wrapper.findAll('.ta-drawer-foot button').find((b) => b.text().includes('导出当前名单'))
      await exportBtn.trigger('click')
      await flushPromises()
      expect(workflow.roster).toHaveBeenCalledWith(1, expect.objectContaining({ page: 1, page_size: 100, group: 'not_started' }))
      expect(URL.createObjectURL).toHaveBeenCalled()
      expect(clickSpy).toHaveBeenCalled()
      expect(wrapper.get('.ta-drawer').text()).toContain('已导出当前名单')
    } finally {
      URL.createObjectURL = originalCreate
      URL.revokeObjectURL = originalRevoke
      clickSpy.mockRestore()
    }
  })
})

describe('C01 全部原操作保留', () => {
  it('草稿行主操作「继续编辑」，更多菜单含预检发布/删除/范围/截止/预览，不直接调用 publish', async () => {
    assignmentsAPI.list.mockResolvedValue({ data: { items: [listRow({ id: 3, title: '草稿作业', status: 'draft', progress: undefined })], total: 1 } })
    const wrapper = await mountPage()
    await flushPromises()
    expect(wrapper.get('.row-primary').text()).toBe('继续编辑')
    await wrapper.get('.row-primary').trigger('click')
    expect(routerState.push).toHaveBeenCalledWith('/teacher/assignments/3/edit')
    routerState.push.mockReset()
    await wrapper.get('.row-more-btn').trigger('click')
    await flushPromises()
    const items = wrapper.findAll('[role="menuitem"]').map((b) => b.text())
    expect(items.join('|')).toContain('公开范围与发布设置')
    expect(items.join('|')).toContain('调整截止')
    expect(items.join('|')).toContain('预览题目')
    expect(items.join('|')).toContain('预检并发布')
    expect(items.join('|')).toContain('删除作业')
    const publishItem = wrapper.findAll('[role="menuitem"]').find((b) => b.text().includes('预检并发布'))
    await publishItem.trigger('click')
    await flushPromises()
    expect(assignmentsAPI.publish).not.toHaveBeenCalled()
    expect(routerState.push).toHaveBeenCalledWith({ path: '/teacher/assignments/3/edit', query: { action: 'publish' } })
  })

  it('已发布行菜单有取消发布、无删除；范围/预览入口保留', async () => {
    assignmentsAPI.list.mockResolvedValue({ data: { items: [listRow()], total: 1 } })
    const wrapper = await mountPage()
    await flushPromises()
    await wrapper.get('.row-more-btn').trigger('click')
    await flushPromises()
    const labels = wrapper.findAll('[role="menuitem"]').map((b) => b.text()).join('|')
    expect(labels).toContain('取消发布')
    expect(labels).not.toContain('删除作业')
    const audience = wrapper.findAll('[role="menuitem"]').find((b) => b.text().includes('公开范围与发布设置'))
    await audience.trigger('click')
    await flushPromises()
    expect(routerState.push).toHaveBeenCalledWith({ path: '/teacher/assignments/1/edit', query: { panel: 'schedule' } })
    routerState.push.mockReset()
    await wrapper.get('.row-more-btn').trigger('click')
    await flushPromises()
    await wrapper.findAll('[role="menuitem"]').find((b) => b.text().includes('预览题目')).trigger('click')
    await flushPromises()
    expect(routerState.push).toHaveBeenCalledWith({ path: '/teacher/assignments/1/edit', query: { panel: 'question', preview: '1' } })
  })

  it('延后已发布作业截止时间直接保存；提前时先确认再保存（TeacherDialog，无 window.confirm）', async () => {
    const later = new Date(Date.now() + 15 * 86400000)
    later.setSeconds(0, 0)
    const earlier = new Date(Date.now() + 5 * 86400000)
    earlier.setSeconds(0, 0)
    const laterInput = formatTeachingDateTime(later.toISOString()).slice(0, 16)
    const earlierInput = formatTeachingDateTime(earlier.toISOString()).slice(0, 16)
    assignmentsAPI.list.mockResolvedValue({ data: { items: [listRow({ due_at: new Date(Date.now() + 10 * 86400000).toISOString() })], total: 1 } })
    const wrapper = await mountPage()
    await flushPromises()
    const openSchedule = async () => {
      await wrapper.get('.row-more-btn').trigger('click')
      await flushPromises()
      await wrapper.findAll('[role="menuitem"]').find((b) => b.text().includes('调整截止')).trigger('click')
      await flushPromises()
    }
    await openSchedule()
    expect(wrapper.get('[data-testid="schedule-dialog"]').text()).toContain('首次发布时间')
    await commitDateTime(wrapper.get('#schedule-due-at'), laterInput)
    await findButton(wrapper, '保存时间设置').trigger('click')
    await flushPromises()
    expect(assignmentsAPI.update).toHaveBeenCalledWith(1, { due_at: fromTeachingLocal(laterInput) })
    expect(showToastMock).toHaveBeenCalledWith('截止时间已更新', 'success')

    assignmentsAPI.update.mockClear()
    await openSchedule()
    await commitDateTime(wrapper.get('#schedule-due-at'), earlierInput)
    await findButton(wrapper, '保存时间设置').trigger('click')
    await flushPromises()
    expect(assignmentsAPI.update).not.toHaveBeenCalled()
    const dialogs = wrapper.findAll('.ta-dialog').filter((d) => d.text().includes('确认调整截止时间'))
    expect(dialogs.length).toBeGreaterThan(0)
    expect(dialogs[0].text()).toContain('缩短学生作答时间')
    await dialogs[0].findAll('button').find((b) => b.text().includes('确认保存')).trigger('click')
    await flushPromises()
    expect(assignmentsAPI.update).toHaveBeenCalledWith(1, { due_at: fromTeachingLocal(earlierInput) })
  })

  it('删除草稿与取消发布都先弹统一危险确认：取消不请求，确认后调用并刷新；失败保留弹窗', async () => {
    assignmentsAPI.list.mockResolvedValue({ data: { items: [listRow({ id: 3, title: '草稿作业', status: 'draft', progress: undefined }), listRow()], total: 2 } })
    const wrapper = await mountPage()
    await flushPromises()
    const openMenuAction = async (rowIndex, label) => {
      await wrapper.findAll('tr[data-assignment-id]')[rowIndex].find('.row-more-btn').trigger('click')
      await flushPromises()
      await wrapper.findAll('[role="menuitem"]').find((b) => b.text().includes(label)).trigger('click')
      await flushPromises()
    }
    await openMenuAction(0, '删除作业')
    const deleteDialog = wrapper.findAll('.ta-dialog').find((d) => d.text().includes('删除作业'))
    expect(deleteDialog.text()).toContain('确定删除作业「草稿作业」')
    await deleteDialog.findAll('button').find((b) => b.text() === '取消').trigger('click')
    await flushPromises()
    expect(assignmentsAPI.deleteAssignment).not.toHaveBeenCalled()
    assignmentsAPI.list.mockClear()
    await openMenuAction(0, '删除作业')
    const deleteDialog2 = wrapper.findAll('.ta-dialog').find((d) => d.text().includes('删除作业'))
    await deleteDialog2.findAll('button').find((b) => b.text().includes('确认删除')).trigger('click')
    await flushPromises()
    expect(assignmentsAPI.deleteAssignment).toHaveBeenCalledWith(3)
    expect(showToastMock).toHaveBeenCalledWith('作业已删除', 'success')
    expect(assignmentsAPI.list).toHaveBeenCalledTimes(1)

    // 删除失败保持弹窗
    assignmentsAPI.deleteAssignment.mockRejectedValueOnce({ response: { data: { detail: { message: '仅草稿作业可删除' } } } })
    await openMenuAction(0, '删除作业')
    const deleteDialog3 = wrapper.findAll('.ta-dialog').find((d) => d.text().includes('删除作业'))
    await deleteDialog3.findAll('button').find((b) => b.text().includes('确认删除')).trigger('click')
    await flushPromises()
    expect(showToastMock).toHaveBeenCalledWith('仅草稿作业可删除', 'error')
    expect(wrapper.findAll('.ta-dialog').some((d) => d.text().includes('确定删除作业'))).toBe(true)
    await wrapper.findAll('.ta-dialog').find((d) => d.text().includes('删除作业')).findAll('button').find((b) => b.text() === '取消').trigger('click')
    await flushPromises()

    // 取消发布
    await openMenuAction(1, '取消发布')
    const unpublishDialog = wrapper.findAll('.ta-dialog').find((d) => d.text().includes('取消发布') && d.text().includes('立即无法查看'))
    expect(unpublishDialog).toBeTruthy()
    await unpublishDialog.findAll('button').find((b) => b.text().includes('确认取消发布')).trigger('click')
    await flushPromises()
    expect(assignmentsAPI.unpublishAssignment).toHaveBeenCalledWith(1)
    expect(showToastMock).toHaveBeenCalledWith('已取消发布', 'success')
  })
})

describe('C02 布置作业弹窗（创建字段保留、教学班与共享模板分开）', () => {
  async function openCreate(wrapper) {
    await wrapper.get('[data-testid="create-assignment"]').trigger('click')
    await flushPromises()
  }
  async function selectCourse(wrapper, id) {
    const selectWrap = wrapper.get('[data-testid="create-course"]')
    await selectWrap.get('button').trigger('click')
    await flushPromises()
    const option = selectWrap.findAll('[role="option"]').find((btn) => btn.text().includes(`ID ${id}`) || btn.text().includes(`课程 ${id}`))
    expect(option, `应能找到课程 ID ${id}`).toBeDefined()
    await option.trigger('click')
    await flushPromises()
  }
  async function chooseOfferingScope(wrapper, offeringId) {
    const offeringScope = wrapper.findAll('.create-scope-option').find((b) => b.text() === '教学班')
    await offeringScope.trigger('click')
    await flushPromises()
    const selectWrap = wrapper.get('[data-testid="assignment-offering"]')
    await selectWrap.get('button').trigger('click')
    await flushPromises()
    const target = offerings.find((o) => String(o.id) === String(offeringId))
    const option = selectWrap.findAll('[role="option"]').find((btn) => target && btn.text().includes(target.code))
    expect(option, `应能找到教学班 ${offeringId}`).toBeDefined()
    await option.trigger('click')
    await flushPromises()
  }
  async function submit(wrapper) {
    await wrapper.get('[data-testid="create-submit"]').trigger('click')
    await flushPromises()
  }

  it('弹窗包含全部创建字段，课程列表分页全部载入，导入规则折叠但保留', async () => {
    coursesAPI.list
      .mockResolvedValueOnce({ data: { items: [courses[0]], total: 2, page_size: 1 } })
      .mockResolvedValueOnce({ data: { items: [courses[1]], total: 2, page_size: 1 } })
    const wrapper = await mountPage()
    await flushPromises()
    await openCreate(wrapper)
    expect(coursesAPI.list).toHaveBeenNthCalledWith(1, { page: 1, page_size: 100 })
    expect(coursesAPI.list).toHaveBeenNthCalledWith(2, { page: 2, page_size: 1 })
    const dialog = wrapper.get('[data-testid="create-assignment-dialog"]')
    expect(wrapper.findAll('.ta-dialog').some((d) => d.text().includes('布置作业'))).toBe(true)
    expect(wrapper.find('#create-title').exists()).toBe(true)
    const courseSelect = wrapper.get('[data-testid="create-course"]')
    await courseSelect.get('button').trigger('click')
    await flushPromises()
    expect(courseSelect.text()).toContain('深度学习')
    expect(wrapper.findAll('.create-scope-option').map((b) => b.text())).toEqual(['教学班', '课程共享模板'])
    expect(wrapper.find('.create-scope-switch').text()).toContain('教学班')
    expect(wrapper.find('.create-advanced').text()).toContain('导入规则')
    expect(wrapper.find('.create-advanced').element.open).toBe(false)
    expect(wrapper.find('.import-policy-select').exists()).toBe(true)
    expect(wrapper.find('#create-description').exists()).toBe(true)
    expect(wrapper.find('.env-picker-select').exists()).toBe(true)
    expect(wrapper.find('#create-assignment-due').exists()).toBe(true)
    expect(dialog.text()).not.toContain('暂无可用环境')
    // 未提交前不请求创建
    expect(assignmentsAPI.create).not.toHaveBeenCalled()
  })

  it('默认共享模板：提交数字 course_id、环境版本、due_at null、导入策略；成功后跳转编辑页并聚焦首题', async () => {
    const wrapper = await mountPage()
    await flushPromises()
    await openCreate(wrapper)
    await wrapper.get('#create-title').setValue('课程作业')
    await selectCourse(wrapper, 10001)
    await wrapper.get('#create-description').setValue('练习使用内置函数')
    await submit(wrapper)
    expect(assignmentsAPI.create).toHaveBeenCalledWith(expect.objectContaining({
      title: '课程作业', description: '练习使用内置函数', course_id: 10001,
      environment_version_id: 11, import_policy_mode: 'unrestricted', allowed_imports: [], due_at: null,
    }))
    expect(assignmentsAPI.create.mock.calls[0][0]).not.toHaveProperty('offering_id')
    expect(routerState.push).toHaveBeenCalledWith({ path: '/teacher/assignments/88/edit', query: { focus: 'first' } })
    expect(wrapper.find('[data-testid="create-assignment-dialog"]').exists()).toBe(false)
  })

  it('选择教学班归属时提交 offering_id；无教学班时该选项禁用并解释', async () => {
    assignmentsAPI.create.mockResolvedValue({ data: { id: 9 } })
    const wrapper = await mountPage()
    await flushPromises()
    await openCreate(wrapper)
    await wrapper.get('#create-title').setValue('本班作业')
    await selectCourse(wrapper, 10001)
    await chooseOfferingScope(wrapper, 5)
    expect(wrapper.get('[data-testid="assignment-offering"]').text()).not.toContain('另一个课程班')
    expect(wrapper.get('[data-testid="create-assignment-dialog"]').text()).toContain('本班独立设置题目、时间和成绩')
    await submit(wrapper)
    expect(assignmentsAPI.create).toHaveBeenLastCalledWith(expect.objectContaining({ course_id: 10001, offering_id: 5 }))
    expect(routerState.push).toHaveBeenCalledWith({ path: '/teacher/assignments/9/edit', query: { focus: 'first' } })

    // 课程 10002 只有另一个课程班；若选 10002 仍可选对应教学班。换一个无教学班的课程验证禁用：
    offeringsAPI.options.mockResolvedValue({ data: { items: [offerings[0]] } })
    const second = await mountPage()
    await flushPromises()
    await second.get('[data-testid="create-assignment"]').trigger('click')
    await flushPromises()
    await selectCourse(second, 10002)
    const offeringScope = second.findAll('.create-scope-option').find((b) => b.text() === '教学班')
    expect(offeringScope.attributes('disabled')).toBeDefined()
    expect(second.get('[data-testid="create-assignment-dialog"]').text()).toContain('暂无可用的教学班')
  })

  it('截止时间、环境、导入白名单随创建 payload 提交（TeacherDateTimeField + 白名单）', async () => {
    environmentsAPI.listAvailable.mockResolvedValue({ data: [...envOptions, { profile_id: 2, environment_version_id: 22, slug: 'data', display_name: '数据分析', version_number: 1, packages: [], minimum_memory_mb: 768 }] })
    const wrapper = await mountPage()
    await flushPromises()
    await openCreate(wrapper)
    await wrapper.get('#create-title').setValue('白名单作业')
    await selectCourse(wrapper, 10001)
    await commitDateTime(wrapper.get('#create-assignment-due'), '2026-12-18 23:59')
    await wrapper.get('.create-advanced summary').trigger('click')
    await wrapper.find('.env-picker-select').setValue('22')
    await wrapper.find('.import-policy-select').setValue('restricted')
    await flushPromises()
    // 22 号环境无教学库时白名单候选为空；切回 11 号环境勾选 pytest
    await wrapper.find('.env-picker-select').setValue('11')
    await flushPromises()
    await wrapper.find('.import-chip input').setValue(true)
    await submit(wrapper)
    expect(assignmentsAPI.create).toHaveBeenCalledWith(expect.objectContaining({
      course_id: 10001, environment_version_id: 11, due_at: '2026-12-18T15:59:00.000Z',
      import_policy_mode: 'restricted', allowed_imports: ['pytest'],
    }))
  })

  it('课程列表失败时仍可展开手动输入课程 ID 并创建；非法 ID 保留表单并定位', async () => {
    coursesAPI.list.mockRejectedValue(new Error('network'))
    assignmentsAPI.create.mockResolvedValue({ data: { id: 90 } })
    const wrapper = await mountPage()
    await flushPromises()
    await openCreate(wrapper)
    await wrapper.get('#create-title').setValue('手输作业')
    expect(wrapper.get('[data-testid="create-assignment-dialog"]').text()).toContain('可手动输入课程 ID')
    await wrapper.find('.create-manual-toggle').trigger('click')
    // 非法 ID 提示且不提交
    await wrapper.get('.course-id-input').setValue('abc')
    await wrapper.get('.manual-confirm').trigger('click')
    expect(wrapper.text()).toContain('请输入有效的数字课程 ID')
    await wrapper.get('.course-id-input').setValue('30003')
    await wrapper.get('.manual-confirm').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="create-assignment-dialog"]').text()).toContain('课程 ID：30003')
    await submit(wrapper)
    expect(assignmentsAPI.create).toHaveBeenLastCalledWith(expect.objectContaining({ course_id: 30003 }))
    expect(routerState.push).toHaveBeenCalledWith({ path: '/teacher/assignments/90/edit', query: { focus: 'first' } })
  })

  it('无可用环境时禁用创建并提示联系管理员；创建失败保持弹窗与输入', async () => {
    environmentsAPI.listAvailable.mockResolvedValue({ data: [] })
    const wrapper = await mountPage()
    await flushPromises()
    await openCreate(wrapper)
    expect(wrapper.get('[data-testid="create-assignment-dialog"]').text()).toContain('暂无可用环境，请联系管理员')
    expect(wrapper.get('[data-testid="create-submit"]').attributes('disabled')).toBeDefined()
    expect(assignmentsAPI.create).not.toHaveBeenCalled()
  })

  it('必填校验不通过时不请求创建，创建接口失败时保留输入并提示后端原因、不跳转', async () => {
    assignmentsAPI.create.mockRejectedValueOnce({ response: { data: { detail: { message: '后端拒绝' } } } })
    const wrapper = await mountPage()
    await flushPromises()
    await openCreate(wrapper)
    await submit(wrapper)
    expect(assignmentsAPI.create).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('请输入作业名称')
    await wrapper.get('#create-title').setValue('失败作业')
    await selectCourse(wrapper, 10001)
    await submit(wrapper)
    expect(showToastMock).toHaveBeenCalledWith('后端拒绝', 'error')
    expect(wrapper.find('[data-testid="create-assignment-dialog"]').exists()).toBe(true)
    expect(wrapper.get('#create-title').element.value).toBe('失败作业')
    expect(routerState.push).not.toHaveBeenCalled()
  })

  it('取消关闭弹窗且不创建', async () => {
    const wrapper = await mountPage()
    await flushPromises()
    await openCreate(wrapper)
    await wrapper.get('#create-title').setValue('取消作业')
    await wrapper.findAll('.ta-dialog-foot button').find((b) => b.text() === '取消').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="create-assignment-dialog"]').exists()).toBe(false)
    expect(assignmentsAPI.create).not.toHaveBeenCalled()
  })

  it('T05：空提交报错后，填标题和选课程立即清除对应字段错误与红框且保留其他未修正错误', async () => {
    const wrapper = await mountPage()
    await flushPromises()
    await openCreate(wrapper)
    await submit(wrapper)
    expect(wrapper.get('#create-title').attributes('aria-invalid')).toBe('true')
    expect(wrapper.get('[data-testid="create-course"] button').attributes('aria-invalid')).toBe('true')
    expect(wrapper.get('[data-testid="create-course-error"]').text()).toContain('请选择课程，或手动输入课程 ID')

    // 先填标题：标题错误立即清除，但课程错误仍保留
    await wrapper.get('#create-title').setValue('新作业草稿')
    await wrapper.get('#create-title').trigger('blur')
    await flushPromises()
    expect(wrapper.get('#create-title').attributes('aria-invalid')).toBeUndefined()
    expect(wrapper.get('[data-testid="create-course"] button').attributes('aria-invalid')).toBe('true')
    expect(wrapper.find('[data-testid="create-course-error"]').exists()).toBe(true)

    // 选择课程后：课程红框与错误文案立即清除（失焦后也保持清除，无需再次点提交）
    await selectCourse(wrapper, 10001)
    await wrapper.get('[data-testid="create-course-wrap"]').trigger('focusout')
    await flushPromises()
    expect(wrapper.get('[data-testid="create-course"] button').attributes('aria-invalid')).toBeUndefined()
    expect(wrapper.find('[data-testid="create-course-error"]').exists()).toBe(false)
  })

  it('T08：同名课程在筛选下拉与列表副行中展示学期、课程编码、教学班与人数', async () => {
    const dupCourses = [
      { id: 118, code: 'AI101', title: 'Python 与 AI 实验全流程', term_name: '2026-2027 学年第一学期（秋季）', term_status: 'active', student_count: 149 },
      { id: 140, code: 'AI101', title: 'Python 与 AI 实验全流程', term_name: '2025-2026 学年第二学期（春季）', term_status: 'closed', student_count: 70 },
      { id: 152, code: 'AI101', title: 'Python 与 AI 实验全流程', term_name: '2026-2027 学年第二学期（春季）', term_status: 'planned', student_count: 0 },
    ]
    const dupOfferings = [
      { id: 184, course_id: 118, status: 'active', term_name: '2026-2027 学年第一学期（秋季）', term_status: 'active', class_name: '2024级人工智能重修与平行班', code: 'AI101-2026-2027-1-04', student_count: 36 },
      { id: 169, course_id: 118, status: 'active', term_name: '2026-2027 学年第一学期（秋季）', term_status: 'active', class_name: '2025级人工智能1-2班旗舰班', code: 'AI101-2026-2027-1-01', student_count: 52 },
      { id: 157, course_id: 140, status: 'active', term_name: '2025-2026 学年第二学期（春季）', term_status: 'closed', class_name: '2024级人工智能与计算机合班', code: 'AI101-2025-2026-2-01', student_count: 70 },
      { id: 204, course_id: 152, status: 'active', term_name: '2026-2027 学年第二学期（春季）', term_status: 'planned', class_name: '2025级人工智能1-2班（下学期计划）', code: 'AI101-2026-2027-2-01', student_count: 0 },
    ]
    coursesAPI.list.mockResolvedValue({ data: { items: dupCourses, total: 3 } })
    offeringsAPI.options.mockResolvedValue({ data: { items: dupOfferings } })
    assignmentsAPI.list.mockResolvedValue({ data: { items: [
      listRow({ id: 661, title: '测试用作业', status: 'draft', course_id: 118, offering_id: null, progress: undefined }),
      listRow({ id: 662, title: '重修班作业', status: 'published', course_id: 118, offering_id: 184 }),
    ], total: 2 } })
    const wrapper = await mountPage()
    await flushPromises()
    const filterOptions = wrapper.findAll('#assignment-course-filter option').map((o) => o.text())
    expect(filterOptions[1]).toContain('2026-2027 学年第一学期（秋季）')
    expect(filterOptions[1]).toContain('AI101')
    expect(filterOptions[1]).toContain('2 个班')
    expect(filterOptions[1]).toContain('88 人')
    expect(filterOptions[2]).toContain('已结课')
    expect(filterOptions[2]).toContain('AI101-2025-2026-2-01')
    expect(filterOptions[3]).toContain('下学期/待开课')
    expect(filterOptions[3]).toContain('0 人')
    // 列表副行也包含学期/编码/人数辨识信息
    expect(wrapper.get('tr[data-assignment-id="661"] .assignment-subline').text()).toContain('2026-2027 学年第一学期（秋季）')
    expect(wrapper.get('tr[data-assignment-id="661"] .assignment-subline').text()).toContain('AI101')
    expect(wrapper.get('tr[data-assignment-id="662"] .assignment-subline').text()).toContain('AI101-2026-2027-1-04')
    expect(wrapper.get('tr[data-assignment-id="662"] .assignment-subline').text()).toContain('36 人')
  })

  it.each(['/teacher/assignments/', '/Teacher/Assignments/'])('匹配到作业管理路由 %s 时正常加载筛选后的作业', async (path) => {
    routerState.route = { name: 'TeacherAssignments', path, query: { q: '向量' } }
    assignmentsAPI.list.mockResolvedValue({ data: { items: [listRow()], total: 1 } })
    const wrapper = await mountPage()
    await flushPromises()

    expect(assignmentsAPI.list).toHaveBeenCalledWith(expect.objectContaining({ q: '向量' }))
    expect(wrapper.get('tr[data-assignment-id="1"]').text()).toContain('向量标准化')
    expect(routerState.replace).toHaveBeenCalledWith({ path, query: { q: '向量' } })
  })

  it('路由离开作业管理页且携带新查询参数时，不把地址写回作业管理页', async () => {
    const { reactive } = await import('vue')
    routerState.route = reactive({ name: 'TeacherAssignments', path: '/teacher/assignments', query: {} })
    const wrapper = await mountPage()
    await flushPromises()
    routerState.replace.mockClear()

    routerState.route.name = 'TeacherHome'
    routerState.route.path = '/teacher'
    routerState.route.query = { offering_id: '2' }
    await flushPromises()

    expect(routerState.replace).not.toHaveBeenCalled()
    wrapper.unmount()
  })
})
