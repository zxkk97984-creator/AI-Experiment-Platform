/**
 * E01 考试管理：A01 版式 + 当前班上下文 + 服务端筛选/分页/URL 恢复 + 防抖/IME 搜索；
 * 统一计数分列（未入场/作答中/累计已交/应考），旧字段兼容；创建考试集成（防重入/失败保留/成功跳转）。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { createPinia, setActivePinia } from 'pinia'

const pushMock = vi.hoisted(() => vi.fn())
const replaceMock = vi.hoisted(() => vi.fn())
const showToastMock = vi.hoisted(() => vi.fn())
const navigation = vi.hoisted(() => ({ route: { path: '/teacher/exams', params: {}, query: {} } }))

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: pushMock, replace: replaceMock }),
  useRoute: () => navigation.route,
  createRouter: vi.fn(() => ({ beforeEach: vi.fn(), afterEach: vi.fn(), beforeResolve: vi.fn(), push: pushMock, replace: replaceMock, currentRoute: { value: { path: '/teacher/exams' } } })),
  createWebHistory: vi.fn(() => ({})),
}))
vi.mock('../../../api/exams', () => ({ examsAPI: { list: vi.fn(), create: vi.fn() } }))
vi.mock('../../../api/offerings', () => ({ offeringsAPI: { list: vi.fn(), options: vi.fn() } }))
vi.mock('../../../api/courses', () => ({ coursesAPI: { list: vi.fn() } }))
vi.mock('../../../api/academics', () => ({ academicsAPI: { listTerms: vi.fn() } }))
vi.mock('../../../stores/app', () => ({ useAppStore: () => ({ showToast: showToastMock }) }))

import { examsAPI } from '../../../api/exams.js'
import { offeringsAPI } from '../../../api/offerings.js'
import { coursesAPI } from '../../../api/courses.js'
import { academicsAPI } from '../../../api/academics.js'
import { useAuthStore } from '../../../stores/auth.js'
import { resetTeacherContext, useTeacherContext } from '../../../stores/teacherContext.js'

const courses = [{ id: 10001, title: '机器学习', code: 'CS101' }, { id: 10002, title: '深度学习', code: 'CS102' }]
const offerings = [
  { id: 501, course_id: 10001, status: 'active', term_name: '2026 秋季', class_name: '大数据合班', code: 'DEMO-1' },
  { id: 502, course_id: 10002, status: 'active', term_name: '2026 秋季', class_name: '平行班 B', code: 'DEMO-2' },
]

async function mountPage() {
  const mod = await import('../ExamManageView.vue')
  const wrapper = mount(mod.default, {
    attachTo: document.body,
    global: { stubs: { AppLayout: { template: '<div><slot /></div>' }, Teleport: true } },
  })
  await flushPromises()
  return wrapper
}
async function searchEnter(wrapper, value) {
  const input = wrapper.get('input[aria-label="搜索考试名称或课程"]')
  await input.setValue(value)
  await input.trigger('keydown', { key: 'Enter' })
  await flushPromises()
}
async function pickCourse(wrapper, text) {
  const trigger = wrapper.get('[data-testid="exam-course"] button.ta-input')
  trigger.element.click()
  await nextTick()
  await flushPromises()
  const option = wrapper.findAll('.ta-select-option').find(node => node.text().includes(text))
  expect(option, `应找到选项 ${text}`).toBeTruthy()
  await option.trigger('click')
  await nextTick()
  await flushPromises()
}
function rowByTitle(wrapper, title) {
  return wrapper.findAll('.exam-manage-table tbody tr').find(row => row.text().includes(title))
}

describe('考试管理页 ExamManageView（E01）', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    // QA-001：教师上下文必须绑定已认证教师；为独立的考试页单测提供正常登录身份。
    useAuthStore().setAccessToken('qa-unit-token')
    useAuthStore().setUser({ id: 1, username: 'teacher', real_name: '测试教师', role: 'teacher' })
    vi.resetAllMocks()
    resetTeacherContext()
    sessionStorage.clear()
    navigation.route = { path: '/teacher/exams', params: {}, query: {} }
    academicsAPI.listTerms.mockResolvedValue({ data: { items: [{ id: 1, name: '2026 秋季', status: 'active' }] } })
    offeringsAPI.list.mockResolvedValue({ data: { items: offerings, total: offerings.length, page: 1, page_size: 200 } })
    offeringsAPI.options.mockResolvedValue({ data: { items: offerings } })
    coursesAPI.list.mockResolvedValue({ data: { items: courses, total: courses.length, page_size: 100 } })
    examsAPI.list.mockResolvedValue({ data: { items: [], total: 0, page: 1, page_size: 10 } })
  })
  afterEach(() => {
    vi.useRealTimers()
    document.body.innerHTML = ''
  })

  it('从后续分页加载全部课程，并用当前教学班上下文过滤；可切换查看全部教学班', async () => {
    coursesAPI.list
      .mockResolvedValueOnce({ data: { items: [courses[0]], total: 2, page_size: 1 } })
      .mockResolvedValueOnce({ data: { items: [courses[1]], total: 2, page_size: 1 } })
    useTeacherContext().setOffering(501)
    const wrapper = await mountPage()
    expect(coursesAPI.list).toHaveBeenNthCalledWith(1, { page: 1, page_size: 100 })
    expect(coursesAPI.list).toHaveBeenNthCalledWith(2, { page: 2, page_size: 1 })
    expect(examsAPI.list).toHaveBeenCalledWith({ page: 1, page_size: 10, sort: 'updated_desc', offering_id: 501 })
    expect(wrapper.get('.exam-manage').text()).toContain('当前教学班 #501')
    const toggle = wrapper.findAll('button').find(node => node.text() === '查看全部教学班')
    await toggle.trigger('click')
    await flushPromises()
    expect(examsAPI.list).toHaveBeenLastCalledWith({ page: 1, page_size: 10, sort: 'updated_desc' })
    expect(replaceMock).toHaveBeenLastCalledWith(expect.objectContaining({ query: expect.objectContaining({ offering_id: '501', scope: 'all' }) }))
    expect(wrapper.findAll('button').some(node => node.text() === '仅看当前班')).toBe(true)
    wrapper.unmount()
  })

  it('从 URL 恢复页签/类型/排序/搜索/分页，并在变更时写回 URL（重置页码）', async () => {
    navigation.route = {
      path: '/teacher/exams', params: {},
      query: { tab: 'draft', kind: 'midterm', sort: 'title_asc', q: '期中', page: '2', size: '20' },
    }
    const wrapper = await mountPage()
    expect(examsAPI.list).toHaveBeenCalledWith({ page: 2, page_size: 20, sort: 'title_asc', status: 'draft', exam_kind: 'midterm', q: '期中' })
    expect(wrapper.get('input[aria-label="搜索考试名称或课程"]').element.value).toBe('期中')
    expect(wrapper.get('.exam-tab.is-active').text()).toBe('草稿')
    expect(wrapper.get('select[aria-label="考试类型筛选"]').element.value).toBe('midterm')
    expect(wrapper.get('select[aria-label="排序"]').element.value).toBe('title_asc')

    const activeTab = wrapper.findAll('.exam-tab').find(node => node.text() === '进行中')
    await activeTab.trigger('click')
    await flushPromises()
    expect(examsAPI.list).toHaveBeenLastCalledWith({ page: 1, page_size: 20, sort: 'title_asc', status: 'published', phase: 'active', exam_kind: 'midterm', q: '期中' })
    expect(replaceMock).toHaveBeenLastCalledWith({
      path: '/teacher/exams',
      query: { tab: 'active', kind: 'midterm', sort: 'title_asc', q: '期中', size: '20' },
    })

    await wrapper.get('select[aria-label="考试类型筛选"]').setValue('all')
    await flushPromises()
    expect(examsAPI.list).toHaveBeenLastCalledWith({ page: 1, page_size: 20, sort: 'title_asc', status: 'published', phase: 'active', q: '期中' })

    const upcoming = wrapper.findAll('.exam-tab').find(node => node.text() === '未开始')
    await upcoming.trigger('click')
    await flushPromises()
    expect(examsAPI.list).toHaveBeenLastCalledWith(expect.objectContaining({ page: 1, status: 'published', phase: 'upcoming' }))

    await wrapper.get('select[aria-label="排序"]').setValue('updated_desc')
    await flushPromises()
    expect(examsAPI.list).toHaveBeenLastCalledWith(expect.objectContaining({ sort: 'updated_desc', phase: 'upcoming' }))
    wrapper.unmount()
  })

  it('侧栏正在加载首个教学班时，不显示随后会被卸载的临时考试菜单', async () => {
    let release
    offeringsAPI.list.mockReturnValueOnce(new Promise(resolve => { release = resolve }))
    const loading = useTeacherContext().load()
    examsAPI.list.mockResolvedValue({ data: { items: [{ id: 1, title: '期中', status: 'published' }], total: 1 } })
    const wrapper = await mountPage()
    expect(examsAPI.list).not.toHaveBeenCalled()
    expect(wrapper.find('[data-exam-id]').exists()).toBe(false)
    release({ data: { items: offerings, total: offerings.length } })
    await loading
    await flushPromises()
    expect(examsAPI.list).toHaveBeenCalledTimes(1)
    expect(examsAPI.list).toHaveBeenCalledWith(expect.objectContaining({ offering_id: 501 }))
    await wrapper.get('[aria-label="期中 更多操作"]').trigger('click')
    const grades = wrapper.findAll('[role="menuitem"]').find(item => item.text() === '查看成绩')
    expect(grades).toBeDefined()
    await grades.trigger('click')
    expect(pushMock.mock.calls.at(-1)[0].path).toBe('/teacher/exams/1/grades')
    wrapper.unmount()
  })

  it('新会话深链 page=2 无 offering_id：教学班上下文自动补全时保留原 page/filter 并写入 URL', async () => {
    navigation.route = {
      path: '/teacher/exams', params: {},
      query: { page: '2', tab: 'active', kind: 'midterm', q: '期中', sort: 'title_asc', size: '20' },
    }
    const wrapper = await mountPage()
    // 上下文尚未加载：先按原深链条件请求，没有 offering_id
    expect(examsAPI.list).toHaveBeenNthCalledWith(1, {
      page: 2, page_size: 20, sort: 'title_asc', status: 'published', phase: 'active', exam_kind: 'midterm', q: '期中',
    })
    examsAPI.list.mockClear()
    replaceMock.mockClear()
    // AppLayout 中 TeacherSidebar 的 onMounted 会调用 context.load() 自动选中第一个教学班
    await useTeacherContext().load()
    await flushPromises()
    await nextTick()
    await flushPromises()
    expect(examsAPI.list).toHaveBeenCalledTimes(1)
    expect(examsAPI.list).toHaveBeenCalledWith({
      page: 2, page_size: 20, sort: 'title_asc', status: 'published', phase: 'active', exam_kind: 'midterm', q: '期中', offering_id: 501,
    })
    expect(replaceMock).toHaveBeenLastCalledWith({
      path: '/teacher/exams',
      query: expect.objectContaining({
        offering_id: '501', page: '2', size: '20', tab: 'active', kind: 'midterm', q: '期中', sort: 'title_asc',
      }),
    })
    expect(replaceMock.mock.calls.at(-1)[0].query).not.toHaveProperty('scope')
    const crumbs = wrapper.get('.exam-crumbs').text()
    expect(crumbs).toContain('当前教学班')
    expect(crumbs).toContain('大数据合班 · DEMO-1')

    // 之后用户主动在侧栏切换教学班：仍应重置到第一页并按新教学班过滤
    examsAPI.list.mockClear()
    useTeacherContext().setOffering(502)
    await nextTick()
    await flushPromises()
    expect(examsAPI.list).toHaveBeenLastCalledWith({
      page: 1, page_size: 20, sort: 'title_asc', status: 'published', phase: 'active', exam_kind: 'midterm', q: '期中', offering_id: 502,
    })
    wrapper.unmount()
  })

  it('搜索输入约 250ms 防抖，中文 IME 组词期间不查询，组词结束后才查询', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    const wrapper = await mountPage()
    examsAPI.list.mockClear()
    const input = wrapper.get('input[aria-label="搜索考试名称或课程"]')
    await input.setValue('期中')
    await input.trigger('input')
    expect(examsAPI.list).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(200)
    expect(examsAPI.list).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(60)
    await flushPromises()
    expect(examsAPI.list).toHaveBeenCalledTimes(1)
    expect(examsAPI.list).toHaveBeenLastCalledWith(expect.objectContaining({ q: '期中', page: 1 }))

    examsAPI.list.mockClear()
    await input.trigger('compositionstart')
    await input.setValue('期中测试')
    await input.trigger('input')
    await vi.advanceTimersByTimeAsync(400)
    expect(examsAPI.list).not.toHaveBeenCalled()
    await input.trigger('compositionend')
    await vi.advanceTimersByTimeAsync(250)
    await flushPromises()
    expect(examsAPI.list).toHaveBeenCalledTimes(1)
    expect(examsAPI.list).toHaveBeenLastCalledWith(expect.objectContaining({ q: '期中测试' }))
    wrapper.unmount()
  })

  it('旧搜索响应晚到不会覆盖新结果；当前筛选失败时清空列表并可重试', async () => {
    const wrapper = await mountPage()
    let finishOld
    examsAPI.list
      .mockImplementationOnce(() => new Promise(resolve => { finishOld = resolve }))
      .mockResolvedValueOnce({ data: { items: [{ id: 2, title: '绿组考试', status: 'draft' }], total: 1 } })
    await searchEnter(wrapper, '蓝组')
    await searchEnter(wrapper, '绿组')
    expect(wrapper.get('.exam-table').text()).toContain('绿组考试')
    finishOld({ data: { items: [{ id: 1, title: '蓝组考试', status: 'draft' }], total: 23 } })
    await flushPromises()
    expect(wrapper.get('.exam-table').text()).toContain('绿组考试')
    expect(wrapper.text()).not.toContain('蓝组考试')
    expect(showToastMock).not.toHaveBeenCalled()

    examsAPI.list.mockRejectedValueOnce(new Error('offline'))
    await searchEnter(wrapper, '失败')
    expect(wrapper.find('.exam-table').exists()).toBe(false)
    expect(wrapper.get('[role="alert"]').text()).toContain('考试加载失败')
    examsAPI.list.mockResolvedValueOnce({ data: { items: [{ id: 3, title: '恢复考试', status: 'draft' }], total: 1 } })
    await wrapper.get('[role="alert"] button').trigger('click')
    await flushPromises()
    expect(examsAPI.list).toHaveBeenLastCalledWith(expect.objectContaining({ q: '失败' }))
    expect(wrapper.get('.exam-table').text()).toContain('恢复考试')
    wrapper.unmount()
  })

  it('服务端分页使用 total；URL 指向的页尾已被删空时自动回退上一页并重读', async () => {
    navigation.route = { path: '/teacher/exams', params: {}, query: { page: '3', size: '10' } }
    examsAPI.list
      .mockResolvedValueOnce({ data: { items: [], total: 20, page: 3, page_size: 10 } })
      .mockResolvedValueOnce({ data: { items: [{ id: 20, title: '最后一页考试', status: 'draft' }], total: 20, page: 2, page_size: 10 } })
    const wrapper = await mountPage()
    // 第 3 页已空：自动回退到第 2 页并重读，不展示空页
    expect(examsAPI.list).toHaveBeenLastCalledWith(expect.objectContaining({ page: 2 }))
    expect(wrapper.get('.exam-table').text()).toContain('最后一页考试')
    expect(wrapper.get('.exam-pagination-total').text()).toBe('共 20 场考试')
    expect(wrapper.get('[aria-label="考试列表分页"] .is-active').text()).toBe('2')
    wrapper.unmount()
  })

  it('服务端分页使用 total 与 URL 页码；点击下一页按新页码请求', async () => {
    examsAPI.list
      .mockResolvedValueOnce({ data: { items: [{ id: 1, title: '第一页考试', status: 'draft' }], total: 25, page: 1, page_size: 10 } })
      .mockResolvedValueOnce({ data: { items: [{ id: 11, title: '第二页考试', status: 'draft' }], total: 25, page: 2, page_size: 10 } })
    const wrapper = await mountPage()
    expect(wrapper.get('.exam-pagination-total').text()).toBe('共 25 场考试')
    await wrapper.get('[aria-label="考试列表分页"] button[aria-label="下一页"]').trigger('click')
    await flushPromises()
    expect(examsAPI.list).toHaveBeenLastCalledWith({ page: 2, page_size: 10, sort: 'updated_desc' })
    expect(wrapper.get('.exam-table').text()).toContain('第二页考试')
    expect(replaceMock).toHaveBeenLastCalledWith({ path: '/teacher/exams', query: { page: '2' } })
    wrapper.unmount()
  })

  it('分列展示未入场/作答中/累计已交/应考（新字段），不同状态动作不同，旧字段仅回退为已交与应考', async () => {
    const base = { status: 'published', duration_minutes: 60, server_now: '2026-12-17T12:00:00Z' }
    examsAPI.list.mockResolvedValue({ data: { total: 5, items: [
      {
        ...base, id: 1, title: '进行中考试', exam_kind: 'quiz', start_at: '2026-12-17T11:00:00Z', end_at: '2026-12-17T13:00:00Z',
        eligible_count: 60, expected_count: 60, not_entered_count: 58, in_progress_count: 1, submitted_total: 1,
        submitted_breakdown: { submitted: 0, grading: 0, review_required: 0, graded: 1 }, total_people_count: 60,
      },
      { ...base, id: 2, title: '草稿考试', status: 'draft', expected_count: 0 },
      { ...base, id: 3, title: '未开始考试', start_at: '2026-12-18T01:00:00Z', end_at: '2026-12-18T03:00:00Z', eligible_count: 30, expected_count: 30, not_entered_count: 30, in_progress_count: 0, submitted_total: 0, submitted_breakdown: { submitted: 0, grading: 0, review_required: 0, graded: 0 } },
      { ...base, id: 4, title: '已结束考试', start_at: '2026-12-10T01:00:00Z', end_at: '2026-12-10T03:00:00Z', eligible_count: 20, expected_count: 20, not_entered_count: 1, in_progress_count: 0, submitted_total: 19, missed_count: 1, submitted_breakdown: { submitted: 0, grading: 0, review_required: 0, graded: 19 } },
      { ...base, id: 5, title: '旧字段考试', expected_count: 60, participant_count: 2 },
    ] } })
    const wrapper = await mountPage()
    const activeRow = rowByTitle(wrapper, '进行中考试')
    expect(activeRow.findAll('td')[1].text()).toBe('进行中')
    expect(activeRow.findAll('td')[3].text()).toBe('58')
    expect(activeRow.findAll('td')[4].text()).toBe('1')
    expect(activeRow.findAll('td')[5].text()).toContain('已评分 1')
    expect(activeRow.findAll('td')[6].text()).toBe('60')
    expect(activeRow.get('.exam-state').text()).toContain('进行中')
    expect(activeRow.findAll('.exam-row-action').map(node => node.text())).toEqual(['进入监考'])

    const draftRow = rowByTitle(wrapper, '草稿考试')
    expect(draftRow.findAll('td')[1].text()).toBe('草稿')
    expect(draftRow.findAll('td').slice(3, 6).map(cell => cell.text())).toEqual(['—', '—', '—'])
    expect(draftRow.findAll('td')[6].text()).toBe('未发布')
    expect(draftRow.findAll('.exam-row-action').map(node => node.text())).toEqual(['编辑试卷'])

    const upcomingRow = rowByTitle(wrapper, '未开始考试')
    expect(upcomingRow.findAll('td')[1].text()).toBe('未开始')
    expect(upcomingRow.findAll('.exam-row-action').map(node => node.text())).toEqual(['查看设置'])

    const endedRow = rowByTitle(wrapper, '已结束考试')
    expect(endedRow.findAll('td')[1].text()).toBe('已结束')
    expect(endedRow.findAll('td')[3].text()).toBe('1')
    expect(endedRow.findAll('td')[4].text()).toBe('0')
    expect(endedRow.findAll('td')[5].text()).toContain('已评分 19')
    expect(endedRow.findAll('td')[6].text()).toBe('20')
    expect(endedRow.findAll('.exam-row-action').map(node => node.text())).toEqual(['成绩分析'])

    const legacyRow = rowByTitle(wrapper, '旧字段考试')
    // 新字段缺失时不伪造作答中/未入场人数，只回退展示已交与应考
    expect(legacyRow.findAll('td').slice(3, 7).map(cell => cell.text())).toEqual(['—', '—', '2', '60'])

    // 数字列可带条件跳转成绩页同页筛选
    await activeRow.get('button[aria-label*="未入场"]').trigger('click')
    expect(pushMock).toHaveBeenLastCalledWith({ path: '/teacher/exams/1/grades', query: { status: 'not_entered' } })
    await activeRow.findAll('.exam-row-action')[0].trigger('click')
    expect(pushMock).toHaveBeenLastCalledWith('/teacher/exams/1/proctor')
    wrapper.unmount()
  })

  it('行操作菜单按状态保留编辑/成绩/监考/发布检查，管理员路由前缀正确且不出现监考入口', async () => {
    navigation.route = { path: '/teacher/exams', params: {}, query: {} }
    examsAPI.list.mockResolvedValue({ data: { total: 1, items: [{ id: 9, title: '草稿考试', status: 'draft', exam_kind: 'other' }] } })
    let wrapper = await mountPage()
    const row = rowByTitle(wrapper, '草稿考试')
    const menuTrigger = row.findAll('button').find(node => (node.attributes('aria-label') || '').includes('更多操作'))
    menuTrigger.element.click()
    await nextTick()
    const labels = wrapper.findAll('[role="menuitem"]').map(node => node.text())
    expect(labels).toContain('查看成绩')
    expect(labels).toContain('发布检查')
    const gradesItem = wrapper.findAll('[role="menuitem"]').find(node => node.text() === '查看成绩')
    await gradesItem.trigger('click')
    expect(pushMock).toHaveBeenLastCalledWith('/teacher/exams/9/grades')
    wrapper.unmount()

    resetTeacherContext()
    navigation.route = { path: '/admin/exams', params: {}, query: {} }
    examsAPI.list.mockResolvedValue({ data: { total: 1, items: [{
      id: 10, title: '管理员视图考试', status: 'published', duration_minutes: 60, server_now: '2026-12-17T12:00:00Z',
      start_at: '2026-12-17T11:00:00Z', end_at: '2026-12-17T13:00:00Z', eligible_count: 2, expected_count: 2,
      not_entered_count: 0, in_progress_count: 2, submitted_total: 0, submitted_breakdown: { submitted: 0, grading: 0, review_required: 0, graded: 0 },
    }] } })
    wrapper = await mountPage()
    const adminRow = rowByTitle(wrapper, '管理员视图考试')
    expect(adminRow.findAll('.exam-row-action').map(node => node.text())).toEqual(['查看成绩'])
    const adminMenuTrigger = adminRow.findAll('button').find(node => (node.attributes('aria-label') || '').includes('更多操作'))
    adminMenuTrigger.element.click()
    await nextTick()
    expect(wrapper.findAll('[role="menuitem"]').some(node => node.text().includes('监考'))).toBe(false)
    await adminRow.get('button[aria-label*="作答中"]').trigger('click')
    expect(pushMock).toHaveBeenLastCalledWith({ path: '/admin/exams/10/grades', query: { status: 'in_progress' } })
    wrapper.unmount()
  })

  it('创建考试：单层弹窗提交防重入，失败保留表单与原因，成功关闭并跳转编题', async () => {
    const wrapper = await mountPage()
    const createButton = wrapper.findAll('button').find(node => node.text().includes('创建考试'))
    await createButton.trigger('click')
    await nextTick()
    expect(wrapper.find('.ta-dialog[role="dialog"]').exists()).toBe(true)
    expect(wrapper.findAll('.ta-dialog').length).toBe(1)
    await wrapper.get('#exam-create-title').setValue('期中考试')
    await pickCourse(wrapper, '大数据合班')

    let finish
    examsAPI.create.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    const saveButton = wrapper.get('[data-action="save-exam"]')
    await saveButton.trigger('click')
    await nextTick()
    expect(wrapper.get('[data-action="save-exam"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-action="save-exam"]').text()).toContain('正在创建')
    await wrapper.get('[data-action="save-exam"]').trigger('click')
    expect(examsAPI.create).toHaveBeenCalledTimes(1)
    expect(examsAPI.create).toHaveBeenCalledWith(expect.objectContaining({ title: '期中考试', course_id: 10001, offering_id: 501 }))

    // 失败：保留表单与原因，按钮恢复可重试
    const rejectError = { response: { data: { detail: { message: '考试窗口无效，请核对时间' } } } }
    finish(Promise.reject(rejectError))
    await flushPromises()
    expect(wrapper.find('.ta-dialog').exists()).toBe(true)
    expect(wrapper.get('#exam-create-title').element.value).toBe('期中考试')
    expect(wrapper.get('.ta-dialog [role="alert"]').text()).toContain('考试窗口无效')
    expect(wrapper.get('[data-action="save-exam"]').attributes('disabled')).toBeUndefined()

    examsAPI.create.mockResolvedValueOnce({ data: { id: 23 } })
    await wrapper.get('[data-action="save-exam"]').trigger('click')
    await flushPromises()
    expect(examsAPI.create).toHaveBeenCalledTimes(2)
    expect(wrapper.find('.ta-dialog').exists()).toBe(false)
    expect(pushMock).toHaveBeenCalledWith({ path: '/teacher/exams/23/edit', query: { from: 'exams' } })
    expect(showToastMock).toHaveBeenCalledWith(expect.stringContaining('考试草稿已创建'), 'success')
    wrapper.unmount()
  })

  it('?create=1 自动打开创建考试；标题为空失焦不插入错误，首次点击课程与教学班即打开选项', async () => {
    navigation.route = { path: '/teacher/exams', params: {}, query: { create: '1' } }
    const wrapper = await mountPage()
    await nextTick()
    expect(wrapper.find('.ta-dialog').exists()).toBe(true)
    expect(wrapper.get('.ta-dialog h2').text()).toBe('创建考试')
    const title = wrapper.get('#exam-create-title')
    await title.trigger('focus')
    await title.trigger('blur')
    await flushPromises()
    expect(wrapper.find('.ta-error').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('请输入考试名称')
    // 首次点击（不先填标题）直接打开 TeacherSelect 菜单，且未因错误文本插入而下移
    wrapper.get('[data-testid="exam-course"] button.ta-input').element.click()
    await nextTick()
    await flushPromises()
    const options = wrapper.findAll('.ta-select-option')
    expect(options.length).toBeGreaterThan(0)
    expect(options.some(node => node.text().includes('大数据合班'))).toBe(true)
    expect(wrapper.find('.ta-error').exists()).toBe(false)
    wrapper.unmount()
  })

  it('管理员视图不泄露残留教师上下文 offering_id 到成绩跳转链接', async () => {
    useTeacherContext().setOffering(501)
    navigation.route = { path: '/admin/exams', params: {}, query: {} }
    examsAPI.list.mockResolvedValue({ data: { items: [{ id: 10, title: '管理员考试', status: 'published', start_at: '2026-01-01T00:00:00Z', end_at: '2099-01-01T00:00:00Z', expected_count: 10, in_progress_count: 1 }], total: 1 } })
    const wrapper = await mountPage()
    const row = wrapper.findAll('tbody tr').find(tr => tr.text().includes('管理员考试'))
    await row.get('.exam-row-action').trigger('click')
    expect(pushMock).toHaveBeenLastCalledWith('/admin/exams/10/grades')
    wrapper.unmount()
  })

  it('A04/A05：列表展示完整年份与时区及课程教学班标识，进入编辑页携带来源与筛选分页参数', async () => {
    navigation.route = {
      path: '/admin/exams',
      params: {},
      query: { tab: 'upcoming', kind: 'final', q: '期末', page: '2', size: '20' },
    }
    examsAPI.list.mockResolvedValue({
      data: {
        total: 25,
        items: [{
          id: 430,
          title: '人工智能导论 期末考试',
          status: 'published',
          exam_kind: 'final',
          timing_mode: 'unified',
          course_id: 129,
          course_title: '人工智能导论',
          offering_id: 200,
          offering_code: 'AI102-2026-2027-1-02',
          class_name: '人工智能导论 · 2026级人工智能与计算机合班',
          term_name: '2026-2027 学年第一学期（秋季）',
          start_at: '2027-01-04T09:00:00Z',
          end_at: '2027-01-06T15:00:00Z',
          server_now: '2026-12-24T00:00:00Z',
          eligible_count: 45,
          expected_count: 45,
          not_entered_count: 45,
          in_progress_count: 0,
          submitted_total: 0,
          submitted_breakdown: { submitted: 0, grading: 0, review_required: 0, graded: 0 },
        }],
      },
    })
    const wrapper = await mountPage()
    expect(wrapper.get('.exam-manage-table thead').text()).toContain('开考时间（UTC+8）')
    const row = rowByTitle(wrapper, '人工智能导论 期末考试')
    expect(row.get('.start-datetime').text()).toBe('2027-01-04 17:00')
    expect(row.get('.start-tz').text()).toContain('UTC+8')
    expect(row.get('.exam-cell-context').text()).toContain('人工智能导论')
    expect(row.get('.exam-cell-context').text()).toContain('AI102-2026-2027-1-02')
    expect(row.get('.exam-cell-context').text()).toContain('2026级人工智能与计算机合班')
    expect(row.get('.exam-cell-context').text()).toContain('2026-2027 学年第一学期（秋季）')

    await row.get('.exam-row-action').trigger('click')
    expect(pushMock).toHaveBeenLastCalledWith({
      path: '/admin/exams/430/edit',
      query: {
        from: 'exams',
        return_tab: 'upcoming',
        return_kind: 'final',
        return_q: '期末',
        return_page: '2',
        return_size: '20',
      },
    })
    wrapper.unmount()
  })

  it('带 offering_id 进入后切换到无教学班学期：透传 academic_term_id、清除旧 URL/页头并保留全局模式切换', async () => {
    const multiTerms = [
      { id: 1, name: '2026 秋季', status: 'active' },
      { id: 2, name: '2027 春季', status: 'planned' },
    ]
    const termScopedOfferings = [
      { id: 501, course_id: 10001, academic_term_id: 1, status: 'active', term_name: '2026 秋季', class_name: '大数据合班', code: 'DEMO-1' },
      { id: 502, course_id: 10002, academic_term_id: 1, status: 'active', term_name: '2026 秋季', class_name: '平行班 B', code: 'DEMO-2' },
    ]
    academicsAPI.listTerms.mockResolvedValue({ data: { items: multiTerms } })
    offeringsAPI.list.mockResolvedValue({ data: { items: termScopedOfferings, total: 2, page: 1, page_size: 200 } })
    offeringsAPI.options.mockResolvedValue({ data: { items: termScopedOfferings } })
    navigation.route = { path: '/teacher/exams', params: {}, query: { offering_id: '501' } }

    const wrapper = await mountPage()
    await useTeacherContext().load()
    await flushPromises()
    expect(examsAPI.list).toHaveBeenLastCalledWith({ page: 1, page_size: 10, sort: 'updated_desc', offering_id: 501 })

    examsAPI.list.mockClear()
    replaceMock.mockClear()
    useTeacherContext().setTerm(2)
    await nextTick()
    await flushPromises()

    expect(examsAPI.list).toHaveBeenCalledTimes(1)
    expect(examsAPI.list).toHaveBeenLastCalledWith({ page: 1, page_size: 10, sort: 'updated_desc', academic_term_id: 2 })
    expect(replaceMock).toHaveBeenLastCalledWith({ path: '/teacher/exams', query: {} })
    const crumbs = wrapper.get('.exam-crumbs').text()
    expect(crumbs).toContain('2027 春季')
    expect(crumbs).toContain('当前学期暂无教学班')
    expect(crumbs).not.toContain('当前教学班 #501')

    // 空教学班学期下仍可主动切换到「查看全部教学班」全局模式，并切回当前学期
    examsAPI.list.mockClear()
    replaceMock.mockClear()
    const toggleAll = wrapper.findAll('.exam-crumbs button').find(node => node.text() === '查看全部教学班')
    expect(toggleAll).toBeTruthy()
    await toggleAll.trigger('click')
    await flushPromises()
    expect(examsAPI.list).toHaveBeenLastCalledWith({ page: 1, page_size: 10, sort: 'updated_desc' })
    expect(replaceMock).toHaveBeenLastCalledWith({ path: '/teacher/exams', query: { scope: 'all' } })

    examsAPI.list.mockClear()
    const toggleTerm = wrapper.findAll('.exam-crumbs button').find(node => node.text() === '仅看当前学期')
    expect(toggleTerm).toBeTruthy()
    await toggleTerm.trigger('click')
    await flushPromises()
    expect(examsAPI.list).toHaveBeenLastCalledWith({ page: 1, page_size: 10, sort: 'updated_desc', academic_term_id: 2 })
    wrapper.unmount()
  })

  it('管理员视图不受教师上下文切到空学期影响，保持全量查询与管理员页头', async () => {
    const multiTerms = [
      { id: 1, name: '2026 秋季', status: 'active' },
      { id: 2, name: '2027 春季', status: 'planned' },
    ]
    academicsAPI.listTerms.mockResolvedValue({ data: { items: multiTerms } })
    await useTeacherContext().load()
    useTeacherContext().setTerm(2)

    navigation.route = { path: '/admin/exams', params: {}, query: {} }
    const wrapper = await mountPage()
    expect(examsAPI.list).toHaveBeenLastCalledWith({ page: 1, page_size: 10, sort: 'updated_desc' })
    expect(wrapper.get('.exam-crumbs').text()).toContain('管理员视图')
    wrapper.unmount()
  })
})
