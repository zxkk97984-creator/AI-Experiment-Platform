import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

const showToastMock = vi.hoisted(() => vi.fn())
const pushMock = vi.hoisted(() => vi.fn())
const replaceMock = vi.hoisted(() => vi.fn())
const routeState = vi.hoisted(() => ({ path: '/teacher/experiments', query: {} }))
const experimentsAPI = vi.hoisted(() => ({
  listModules: vi.fn(), getModule: vi.fn(), createModule: vi.fn(), ensureModuleTemplate: vi.fn(),
  updateModule: vi.fn(), publishModule: vi.fn(), unpublishModule: vi.fn(),
}))
const studioAPI = vi.hoisted(() => ({ getTemplate: vi.fn() }))
const labsAPI = vi.hoisted(() => ({ getAssessment: vi.fn() }))

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: pushMock, replace: replaceMock }),
  useRoute: () => routeState,
}))
vi.mock('../../../api/experiments', () => ({ experimentsAPI }))
vi.mock('../../../api/studio', () => ({ studioAPI }))
vi.mock('../../../api/labs', () => ({ labsAPI }))
vi.mock('../../../stores/app', () => ({ useAppStore: () => ({ showToast: showToastMock }) }))
vi.mock('../../../stores/auth', () => ({ useAuthStore: () => ({ isAdmin: false }) }))

import { formatTeachingDateTime, fromTeachingLocal } from '../../../utils/teacherTime.js'
import { formatRecentUpdate } from '../../../components/teacher/experiment/experimentHelpers.js'

function makeModules(count, overrides = {}) {
  return Array.from({ length: count }, (_, index) => ({
    id: index + 1,
    name: `实验模块 ${index + 1}`,
    description: `描述 ${index + 1}`,
    status: 'draft',
    template_id: index + 10,
    last_content_updated_at: '2026-12-14T07:10:00Z',
    updated_at: '2026-12-14T07:10:00Z',
    ...overrides,
  }))
}
const wrappers = []
async function mountPage() {
  const mod = await import('../ExperimentManageView.vue')
  const wrapper = mount(mod.default, {
    global: { stubs: { AppLayout: { template: '<div><slot /></div>' }, Teleport: true } },
  })
  wrappers.push(wrapper)
  await flushPromises()
  return wrapper
}
function buttonByText(wrapper, text) {
  return wrapper.findAll('button').find((item) => item.text().includes(text))
}
async function openRowMenu(wrapper, index = 0) {
  await wrapper.findAll('tbody .module-row')[index].get('[aria-label^="更多操作"]').trigger('click')
  await flushPromises()
}
async function clickMenuItem(wrapper, text) {
  const item = wrapper.findAll('[role="menuitem"]').find((node) => node.text().includes(text))
  expect(item, `菜单中应有 ${text}`).toBeDefined()
  await item.trigger('click')
  await flushPromises()
}

describe('实验管理页 ExperimentManageView（A01）', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
    routeState.path = '/teacher/experiments'
    routeState.query = {}
    experimentsAPI.listModules.mockResolvedValue({ data: { items: [], total: 0, page: 1, page_size: 10 } })
    experimentsAPI.getModule.mockResolvedValue({ data: { id: 1, offerings: [] } })
    experimentsAPI.createModule.mockResolvedValue({ data: { id: 11, template_id: 20 } })
    experimentsAPI.ensureModuleTemplate.mockResolvedValue({ data: { id: 11, template_id: 20 } })
    experimentsAPI.updateModule.mockResolvedValue({ data: { id: 1, template_id: 11 } })
    experimentsAPI.publishModule.mockResolvedValue({ data: { id: 1, status: 'published' } })
    experimentsAPI.unpublishModule.mockResolvedValue({ data: { id: 1, status: 'draft' } })
    studioAPI.getTemplate.mockResolvedValue({ data: { draft_revision: 2, current_version: null } })
    labsAPI.getAssessment.mockResolvedValue({ data: { draft: null, published: null } })
  })
  afterEach(() => {
    for (const wrapper of wrappers.splice(0)) wrapper.unmount()
    vi.useRealTimers()
  })

  it('A01 页面结构、主操作与创建实验弹窗：名称必填、描述可留空，行内校验并自动聚焦', async () => {
    const wrapper = await mountPage()
    expect(wrapper.get('h1').text()).toBe('实验管理')
    expect(wrapper.text()).toContain('编辑模板后，选择评测版本并安排到教学班')
    expect(wrapper.find('[data-action="arrange"]').text()).toBe('安排已有')
    expect(wrapper.find('[data-action="view-submissions"]').text()).toBe('查看提交')
    expect(wrapper.find('[data-action="create-module"]').text()).toContain('创建实验')
    expect(wrapper.find('.ta-page-head').exists()).toBe(true)

    await wrapper.get('[data-action="create-module"]').trigger('click')
    await flushPromises()
    const dialog = wrapper.get('.ta-dialog')
    expect(dialog.get('.ta-dialog-head').text()).toContain('创建实验')
    expect(wrapper.find('#experiment-name').exists()).toBe(true)
    expect(wrapper.find('#experiment-description').exists()).toBe(true)
    expect(wrapper.find('#experiment-due-at').exists()).toBe(true)
    // T03：必填/可选标记与占位文案保持一致
    expect(dialog.text()).toContain('必填')
    expect(dialog.text()).toContain('可选')
    expect(wrapper.get('#experiment-name').attributes('aria-required')).toBe('true')
    expect(wrapper.get('#experiment-description').attributes('placeholder')).toContain('可留空于编辑时')

    // 空名称提交：行内展示字段错误、不发请求、自动聚焦到名称输入框
    await wrapper.get('#experiment-module-form').trigger('submit')
    await flushPromises()
    expect(experimentsAPI.createModule).not.toHaveBeenCalled()
    expect(wrapper.get('#experiment-name-error').text()).toContain('请输入实验名称')
    expect(wrapper.get('#experiment-name').attributes('aria-invalid')).toBe('true')

    // 补填合法名称后立即清除名称字段错误，且允许描述留空直接创建（与“可留空于编辑时”一致）
    await wrapper.get('#experiment-name').setValue('拟合直线与预测')
    await flushPromises()
    expect(wrapper.find('#experiment-name-error').exists()).toBe(false)
    expect(wrapper.get('#experiment-name').attributes('aria-invalid')).toBeUndefined()

    await wrapper.get('#experiment-module-form').trigger('submit')
    await flushPromises()
    expect(experimentsAPI.createModule).toHaveBeenCalledWith(expect.objectContaining({
      name: '拟合直线与预测', description: null, due_at: null,
    }))
    expect(pushMock).toHaveBeenCalledWith('/teacher/experiments/11/studio/20')
  })

  it('T03：创建实验填写描述时保留描述，且弹窗关闭后重新打开不残留旧校验错误', async () => {
    const wrapper = await mountPage()
    await wrapper.get('[data-action="create-module"]').trigger('click')
    await flushPromises()

    await wrapper.get('#experiment-module-form').trigger('submit')
    await flushPromises()
    expect(wrapper.find('#experiment-name-error').exists()).toBe(true)

    await buttonByText(wrapper, '取消').trigger('click')
    await flushPromises()
    await wrapper.get('[data-action="create-module"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('#experiment-name-error').exists()).toBe(false)

    await wrapper.get('#experiment-name').setValue('回归分析实践')
    await wrapper.get('#experiment-description').setValue('根据三个样本点拟合一条经过原点的直线并预测')
    await wrapper.get('#experiment-module-form').trigger('submit')
    await flushPromises()
    expect(experimentsAPI.createModule).toHaveBeenCalledWith(expect.objectContaining({
      name: '回归分析实践', description: '根据三个样本点拟合一条经过原点的直线并预测', due_at: null,
    }))
  })

  it('列表按真实内容更新时间展示，区分模板草稿、评测版本与班级安排同步状态', async () => {
    experimentsAPI.listModules.mockResolvedValue({ data: { items: [
      ...makeModules(1, { name: '循环实验 · 累加器', status: 'draft', template_id: 11, last_content_updated_at: '2026-12-14T07:10:00Z' }),
      ...makeModules(1, { id: 2, name: '拟合直线与预测', status: 'published', template_id: 12, last_content_updated_at: '2026-12-17T12:46:00Z' }),
    ], total: 2 } })
    studioAPI.getTemplate.mockImplementation(async (templateId) => ({
      data: templateId === 11 ? { draft_revision: 2, current_version: null } : { draft_revision: 3, current_version: { version_number: 2 } },
    }))
    labsAPI.getAssessment.mockResolvedValue({ data: { draft: null, published: { id: 9, version: 2 } } })
    experimentsAPI.getModule.mockResolvedValue({ data: { id: 2, offerings: [
      { offering_id: 1, course_title: '人工智能基础', class_name: '1 班', assessment_id: 9 },
      { offering_id: 2, course_title: '人工智能基础', class_name: '2 班', assessment_id: 9 },
    ] } })
    const wrapper = await mountPage()
    const rows = wrapper.findAll('tbody tr.module-row')
    expect(rows).toHaveLength(2)
    expect(rows[0].text()).toContain('循环实验 · 累加器')
    expect(rows[0].get('.exp-version').text()).toBe('草稿 r2')
    expect(rows[0].get('.exp-eval').text()).toBe('自动评测 v2')
    expect(rows[0].get('.exp-sync-hint').text()).toBe('评测已生效')
    expect(rows[1].get('.exp-version').text()).toBe('已发布 v2')
    expect(rows[1].text()).toContain('2 个班')
    // 读取的是服务端聚合字段 last_content_updated_at，不是浏览/本地时间重新计算
    expect(rows[0].get('time').attributes('datetime')).toBe('2026-12-14T07:10:00Z')
    expect(rows[1].get('time').text()).toBe(formatRecentUpdate('2026-12-17T12:46:00Z'))
    expect(experimentsAPI.listModules).toHaveBeenCalledWith({ page: 1, page_size: 10, sort: 'recent_desc' })
  })

  it('保留旧字段时也能区分人工评分、未安排与版本待同步', async () => {
    experimentsAPI.listModules.mockResolvedValue({ data: { items: [
      ...makeModules(1, { id: 1, name: '手工实验', legacy: true }),
      ...makeModules(1, { id: 2, name: '待同步实验' }),
    ], total: 2 } })
    labsAPI.getAssessment.mockResolvedValueOnce({ data: { draft: null, published: null } }).mockResolvedValueOnce({ data: { published: { id: 9, version: 2 } } })
    experimentsAPI.getModule.mockResolvedValueOnce({ data: { id: 1, offerings: [] } }).mockResolvedValueOnce({ data: { id: 2, offerings: [
      { offering_id: 3, class_name: '1 班', assessment_id: 5 },
    ] } })
    const wrapper = await mountPage()
    const rows = wrapper.findAll('tbody tr.module-row')
    expect(rows[0].get('.exp-eval').text()).toBe('人工评分')
    expect(rows[0].text()).toContain('未安排')
    expect(rows[1].text()).toContain('1 个班')
    expect(rows[1].get('.exp-sync-hint').text()).toBe('班级版本待同步')
  })

  it('加载失败显示常驻错误与重试，空库与筛选为空分别呈现', async () => {
    experimentsAPI.listModules.mockRejectedValueOnce(new Error('offline'))
    const wrapper = await mountPage()
    expect(wrapper.get('[role="alert"]').text()).toContain('加载实验列表失败')
    expect(wrapper.text()).toContain('实验列表加载失败')
    experimentsAPI.listModules.mockResolvedValueOnce({ data: { items: [], total: 0 } })
    await wrapper.get('[data-action="retry"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('还没有实验')

    wrapper.unmount()
    wrappers.splice(wrappers.indexOf(wrapper), 1)
    routeState.query = { q: '不存在的实验' }
    experimentsAPI.listModules.mockResolvedValue({ data: { items: [], total: 0 } })
    const filtered = await mountPage()
    expect(filtered.text()).toContain('没有符合条件的实验')
    await buttonByText(filtered, '清空筛选').trigger('click')
    await flushPromises()
    expect(experimentsAPI.listModules).toHaveBeenLastCalledWith(expect.not.objectContaining({ q: expect.anything() }))
  })

  it('分页使用服务端总数并同步 URL；恢复 URL 后按同一筛选重新请求', async () => {
    experimentsAPI.listModules.mockImplementation(async ({ page = 1, page_size: size = 10 }) => {
      const all = makeModules(12).map((item) => ({ ...item, name: `第 ${item.id} 个实验` }))
      return { data: { items: all.slice((page - 1) * size, page * size), total: 12, page, page_size: size } }
    })
    const wrapper = await mountPage()
    expect(wrapper.findAll('tbody tr.module-row')).toHaveLength(10)
    expect(wrapper.find('.exam-pagination-total').text()).toBe('共 12 个实验')
    await wrapper.get('[aria-label="第 2 页"]').trigger('click')
    await flushPromises()
    expect(experimentsAPI.listModules).toHaveBeenLastCalledWith({ page: 2, page_size: 10, sort: 'recent_desc' })
    expect(wrapper.findAll('tbody tr.module-row')).toHaveLength(2)
    expect(replaceMock).toHaveBeenLastCalledWith({ path: '/teacher/experiments', query: { page: '2' } })

    routeState.query = { q: '拟合', status: 'published', sort: 'name_asc', page: '1', page_size: '20' }
    const restored = await mountPage()
    expect(experimentsAPI.listModules).toHaveBeenLastCalledWith({ page: 1, page_size: 20, sort: 'name_asc', q: '拟合', status: 'published' })
    expect(restored.get('[aria-label="搜索实验名称"]').element.value).toBe('拟合')
    expect(restored.get('[aria-label="按状态筛选"]').element.value).toBe('published')
    expect(restored.get('[aria-label="排序方式"]').element.value).toBe('name_asc')
    expect(restored.findAll('tbody tr.module-row')).toHaveLength(12)
  })

  it('搜索约 250ms 防抖，中文 IME 组词期间不请求，结束组词后再查并重置页码', async () => {
    experimentsAPI.listModules.mockResolvedValue({ data: { items: makeModules(1), total: 1 } })
    routeState.query = { page: '2' }
    const wrapper = await mountPage()
    vi.useFakeTimers()
    const input = wrapper.get('[aria-label="搜索实验名称"]')
    await input.trigger('compositionstart')
    await input.setValue('拟合')
    await input.trigger('input')
    await vi.advanceTimersByTimeAsync(400)
    await flushPromises()
    expect(experimentsAPI.listModules).toHaveBeenCalledTimes(1)
    await input.trigger('compositionend')
    await vi.advanceTimersByTimeAsync(260)
    await flushPromises()
    expect(experimentsAPI.listModules).toHaveBeenLastCalledWith({ page: 1, page_size: 10, sort: 'recent_desc', q: '拟合' })
    expect(replaceMock).toHaveBeenLastCalledWith({ path: '/teacher/experiments', query: { q: '拟合' } })
    await input.setValue('拟合直线')
    await input.trigger('input')
    await vi.advanceTimersByTimeAsync(200)
    expect(experimentsAPI.listModules).toHaveBeenCalledTimes(2)
    await vi.advanceTimersByTimeAsync(70)
    await flushPromises()
    expect(experimentsAPI.listModules).toHaveBeenCalledTimes(3)
    expect(experimentsAPI.listModules).toHaveBeenLastCalledWith(expect.objectContaining({ q: '拟合直线', page: 1 }))
  })

  it('状态与排序变化同步 URL 并按服务端参数刷新；重置筛选清空 q 与 status', async () => {
    routeState.query = { q: 'x', status: 'draft', sort: 'recent_desc', page: '3' }
    experimentsAPI.listModules.mockResolvedValue({ data: { items: makeModules(1), total: 1 } })
    const wrapper = await mountPage()
    await wrapper.get('[aria-label="按状态筛选"]').setValue('published')
    await flushPromises()
    expect(experimentsAPI.listModules).toHaveBeenLastCalledWith({ page: 1, page_size: 10, sort: 'recent_desc', q: 'x', status: 'published' })
    expect(replaceMock).toHaveBeenLastCalledWith({ path: '/teacher/experiments', query: { q: 'x', status: 'published' } })
    await wrapper.get('[aria-label="排序方式"]').setValue('name_asc')
    await flushPromises()
    expect(experimentsAPI.listModules).toHaveBeenLastCalledWith({ page: 1, page_size: 10, sort: 'name_asc', q: 'x', status: 'published' })
    expect(replaceMock).toHaveBeenLastCalledWith({ path: '/teacher/experiments', query: { q: 'x', status: 'published', sort: 'name_asc' } })
  })

  it('点击实验名称或「继续编辑/编辑模板」进入 Studio；历史模块自动初始化模板', async () => {
    experimentsAPI.listModules.mockResolvedValue({ data: { items: makeModules(2), total: 2 } })
    const wrapper = await mountPage()
    await wrapper.findAll('[data-action="open-module"]')[1].trigger('click')
    await flushPromises()
    expect(pushMock).toHaveBeenLastCalledWith('/teacher/experiments/2/studio/11')
    await wrapper.findAll('[data-action="edit-module"]')[0].trigger('click')
    await flushPromises()
    expect(pushMock).toHaveBeenLastCalledWith('/teacher/experiments/1/studio/10')

    const legacy = makeModules(1)
    legacy[0].template_id = null
    experimentsAPI.listModules.mockResolvedValue({ data: { items: legacy, total: 1 } })
    experimentsAPI.ensureModuleTemplate.mockResolvedValue({ data: { id: 1, template_id: 33 } })
    const second = await mountPage()
    await second.get('[data-action="edit-module"]').trigger('click')
    await flushPromises()
    expect(experimentsAPI.ensureModuleTemplate).toHaveBeenCalledWith(1)
    expect(pushMock).toHaveBeenLastCalledWith('/teacher/experiments/1/studio/33')
  })

  it('编辑实验信息：名称/描述/教学时区截止时间；未修改截止时间不发送 due_at', async () => {
    const modules = makeModules(1)
    modules[0].due_at = '2026-08-01T14:30:45Z'
    experimentsAPI.listModules.mockResolvedValue({ data: { items: modules, total: 1 } })
    const wrapper = await mountPage()
    await openRowMenu(wrapper)
    await clickMenuItem(wrapper, '编辑实验信息')
    expect(wrapper.get('.ta-dialog-head').text()).toContain('编辑实验信息')
    expect(wrapper.get('#experiment-due-at').element.value).toBe(formatTeachingDateTime('2026-08-01T14:30:45Z'))
    await wrapper.get('#experiment-name').setValue('改名后的实验')
    expect(buttonByText(wrapper, '保存信息')).toBeDefined()
    await buttonByText(wrapper, '保存信息').trigger('click')
    await flushPromises()
    expect(experimentsAPI.updateModule).toHaveBeenCalledWith(1, expect.objectContaining({ name: '改名后的实验' }))
    expect(experimentsAPI.updateModule.mock.calls[0][1]).not.toHaveProperty('due_at')
    expect(showToastMock).toHaveBeenCalledWith('保存成功', 'success')
    expect(wrapper.find('.ta-dialog').exists()).toBe(false)
    expect(experimentsAPI.listModules).toHaveBeenCalledTimes(2)
  })

  it('编辑截止时间使用教学时区转换并传输带偏移语义的 UTC 时间；清空期限发送 null', async () => {
    const modules = makeModules(1)
    modules[0].due_at = '2026-08-01T10:30:00Z'
    experimentsAPI.listModules.mockResolvedValue({ data: { items: modules, total: 1 } })
    const wrapper = await mountPage()
    await openRowMenu(wrapper)
    await clickMenuItem(wrapper, '编辑实验信息')
    const input = wrapper.get('#experiment-due-at')
    await input.setValue('2026-08-03 11:15')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    await buttonByText(wrapper, '保存信息').trigger('click')
    await flushPromises()
    expect(experimentsAPI.updateModule).toHaveBeenCalledWith(1, expect.objectContaining({
      due_at: fromTeachingLocal('2026-08-03 11:15'),
    }))

    experimentsAPI.updateModule.mockClear()
    await openRowMenu(wrapper)
    await clickMenuItem(wrapper, '编辑实验信息')
    await wrapper.get('[aria-label="清空时间"]').trigger('click')
    await flushPromises()
    await buttonByText(wrapper, '保存信息').trigger('click')
    await flushPromises()
    expect(experimentsAPI.updateModule).toHaveBeenCalledWith(1, expect.objectContaining({ due_at: null }))
  })

  it('发布与下架是带确认的独立动作，取消不写库，确认后刷新列表', async () => {
    experimentsAPI.listModules.mockResolvedValue({ data: { items: makeModules(1), total: 1 } })
    const wrapper = await mountPage()
    await openRowMenu(wrapper)
    await clickMenuItem(wrapper, '发布模板')
    expect(wrapper.get('.ta-dialog-head').text()).toContain('发布实验模板')
    await buttonByText(wrapper, '取消').trigger('click')
    await flushPromises()
    expect(experimentsAPI.publishModule).not.toHaveBeenCalled()

    await openRowMenu(wrapper)
    await clickMenuItem(wrapper, '发布模板')
    await buttonByText(wrapper, '确认发布').trigger('click')
    await flushPromises()
    expect(experimentsAPI.publishModule).toHaveBeenCalledWith(1)
    expect(showToastMock).toHaveBeenCalledWith('已发布', 'success')
    expect(experimentsAPI.listModules).toHaveBeenCalledTimes(2)

    const published = makeModules(1, { status: 'published' })
    experimentsAPI.listModules.mockResolvedValue({ data: { items: published, total: 1 } })
    wrapper.unmount()
    wrappers.splice(wrappers.indexOf(wrapper), 1)
    const second = await mountPage()
    expect(second.findAll('[data-action="edit-module"]')[0].text()).toBe('编辑模板')
    await openRowMenu(second)
    await clickMenuItem(second, '下架实验')
    expect(second.get('.ta-dialog-head').text()).toContain('下架实验')
    await buttonByText(second, '确认下架').trigger('click')
    await flushPromises()
    expect(experimentsAPI.unpublishModule).toHaveBeenCalledWith(1)
    expect(showToastMock).toHaveBeenCalledWith('已下架', 'success')
  })

  it('页头查看全部提交，行内菜单只查看该独立实验的提交；安排已有跳转教学班', async () => {
    experimentsAPI.listModules.mockResolvedValue({ data: { items: makeModules(2), total: 2 } })
    const wrapper = await mountPage()
    await wrapper.get('.ta-page-head [data-action="view-submissions"]').trigger('click')
    expect(pushMock).toHaveBeenLastCalledWith('/teacher/submissions')
    await openRowMenu(wrapper, 1)
    await clickMenuItem(wrapper, '查看提交')
    expect(pushMock).toHaveBeenLastCalledWith({ path: '/teacher/submissions', query: { entry_id: '2', entry_type: 'module' } })
    await wrapper.get('[data-action="arrange"]').trigger('click')
    expect(pushMock).toHaveBeenLastCalledWith('/teacher/offerings')
    expect(pushMock).toHaveBeenCalledTimes(3)
  })

  it('元数据读取失败时保留列表并显示占位，不造假状态', async () => {
    experimentsAPI.listModules.mockResolvedValue({ data: { items: makeModules(1), total: 1 } })
    studioAPI.getTemplate.mockRejectedValue(new Error('offline'))
    labsAPI.getAssessment.mockRejectedValue(new Error('offline'))
    experimentsAPI.getModule.mockRejectedValue(new Error('offline'))
    const wrapper = await mountPage()
    const row = wrapper.get('tbody tr.module-row')
    expect(row.get('.exp-version').text()).toBe('草稿')
    expect(row.get('.exp-eval').text()).toBe('—')
    expect(row.text()).toContain('班级读取失败')
    expect(wrapper.findAll('tbody tr.module-row')).toHaveLength(1)
  })
})
