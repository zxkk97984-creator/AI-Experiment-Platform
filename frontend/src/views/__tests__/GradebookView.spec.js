import { flushPromises, mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import GradebookView from '../GradebookView.vue'

const mocks = vi.hoisted(() => ({
  offerings: vi.fn(), read: vi.fn(), configure: vi.fn(), restoreDefault: vi.fn(), entries: vi.fn(),
  adjustment: vi.fn(), publish: vi.fn(), archive: vi.fn(), snapshots: vi.fn(), snapshot: vi.fn(),
  export: vi.fn(), downloadBlob: vi.fn(), routerReplace: vi.fn(), preflight: vi.fn(),
  leaveGuard: null, updateGuard: null, user: { role: 'teacher', id: 7, real_name: '张老师' },
  route: { path: '/teacher/courses/98/manage', params: {}, query: {} },
}))
vi.mock('../../api/gradebook.js', () => ({ gradebookAPI: mocks }))
vi.mock('../../components/teacher/gradebook/preflight.js', async (original) => ({
  ...(await original()), requestGradebookPreflight: mocks.preflight,
}))
vi.mock('../../stores/auth.js', () => ({ useAuthStore: () => ({ user: mocks.user }) }))
vi.mock('vue-router', () => ({
  useRoute: () => mocks.route,
  useRouter: () => ({ replace: mocks.routerReplace, push: vi.fn() }),
  onBeforeRouteLeave: (guard) => { mocks.leaveGuard = guard },
  onBeforeRouteUpdate: (guard) => { mocks.updateGuard = guard },
}))
vi.mock('../../api/accountManagement.js', async (original) => ({ ...await original(), downloadBlob: mocks.downloadBlob }))

const config = [['regular', '平时成绩', '30'], ['labs', '实验成绩', '40'], ['exam', '考核成绩', '30']].map(([key, title, weight]) => ({ key, title, weight, weight_mode: 'custom', columns: [{ key: `${key}-main`, title, weight: '100', source_kind: 'manual', source_id: null, selection: 'highest' }] }))
const student = {
  student_id: 9, student_no: '0009', student_name: '陈同学',
  cells: Object.fromEntries(config.map(category => [category.columns[0].key, { state: 'scored', score: '80.00', entry_state: 'scored', source: { kind: 'manual' } }])),
  categories: config.map(category => ({ key: category.key, score: '80.00', weighted_points: '0.00', effective_weights: { [category.columns[0].key]: '100' } })),
  calculated_score: '80.00', final_score: '80.00', adjustment: null,
}
const published = { id: 'snapshot-1', revision: 3, kind: 'published', created_at: '2026-12-01T08:00:00Z', reason: '期末审核', payload: { config, rows: [student], book_revision: 3 } }
const draft = {
  offering_id: 10, revision: 2, read_only: false, roster_count: 1, config, sources: [],
  draft: { rows: [student], blockers: [], preview_hash: 'a'.repeat(64) }, snapshot: published,
}
const mounted = []
function mountView(options = {}) {
  const wrapper = mount(GradebookView, {
    attachTo: document.body,
    ...options,
    global: { stubs: { Teleport: true }, ...(options.global || {}) },
  })
  mounted.push(wrapper)
  return wrapper
}
async function open(data = draft, options = {}) {
  mocks.read.mockResolvedValue({ data })
  const wrapper = mountView(options)
  await flushPromises()
  return wrapper
}
function findButton(wrapper, text, { exact = false } = {}) {
  return wrapper.findAll('button').find(button => {
    const label = button.text().replace(/\s+/g, ' ').trim()
    return exact ? label === text : label.includes(text)
  })
}
async function clickButton(wrapper, text, options) {
  const button = findButton(wrapper, text, options)
  if (!button) throw new Error(`Button not found: ${text}`)
  await button.trigger('click')
  await flushPromises()
  return button
}
async function chooseOption(wrapper, ariaLabel, optionText) {
  const trigger = wrapper.get(`button[aria-label="${ariaLabel}"]`)
  await trigger.trigger('click')
  await nextTick()
  const option = wrapper.findAll('[role="option"]').find(item => item.text().replace(/\s+/g, ' ').includes(optionText))
  if (!option) throw new Error(`Option not found: ${optionText}`)
  await option.trigger('click')
  await nextTick()
}
async function openExportMenu(wrapper, format = 'csv') {
  const trigger = wrapper.findAll('button').find(button => (button.attributes('aria-label') || '').startsWith('导出官方 v'))
  await trigger.trigger('click')
  await nextTick()
  const label = format === 'csv' ? 'CSV 表格' : 'Excel 工作簿'
  const item = wrapper.findAll('[role="menuitem"]').find(button => button.text().includes(label))
  await item.trigger('click')
}
function publishForm(wrapper) {
  return wrapper.findAll('form').find(form => form.text().includes('发布新版本'))
}
function configForm(wrapper) {
  return wrapper.findAll('form').find(form => form.text().includes('保存栏目与比例'))
}
function drawer(wrapper) {
  const node = wrapper.find('.ta-drawer')
  return node.exists() ? node : null
}

describe('班级课程成绩簿', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    mocks.user = { role: 'teacher', id: 7, real_name: '张老师' }
    mocks.route = { path: '/teacher/courses/98/manage', params: {}, query: {} }
    mocks.leaveGuard = null
    mocks.preflight.mockResolvedValue(null)
    mocks.offerings.mockResolvedValue({ data: { items: [{ id: 10, course_id: 98, course_title: '共享课程', class_name: '授课一班', term_name: '秋季', read_only: false }] } })
    mocks.snapshots.mockResolvedValue({ data: { items: [] } })
    mocks.configure.mockResolvedValue({})
    mocks.restoreDefault.mockResolvedValue({})
    mocks.entries.mockResolvedValue({})
    mocks.snapshot.mockResolvedValue({ data: published })
    mocks.export.mockResolvedValue({ data: new Blob(['csv']) })
  })
  afterEach(() => {
    for (const wrapper of mounted.splice(0)) { try { wrapper.unmount() } catch { /* already unmounted */ } }
    document.body.innerHTML = ''
  })

  it('调分切换学生重新填入该生分数，不携带上一位学生的未提交原因', async () => {
    const other = { ...student, student_id: 10, student_no: '0010', student_name: '李同学',
      final_score: '0.00', adjustment: { score: '0.00', reason: '上次调分记录' } }
    const wrapper = await open({ ...draft, draft: { ...draft.draft, rows: [student, other] } })
    await wrapper.get('button[aria-label="调整陈同学的总成绩"]').trigger('click')
    const score = () => wrapper.get('.gb-adjust-form input[type="number"]')
    const reason = () => wrapper.get('.gb-adjust-form input[maxlength="500"]')
    await score().setValue('91.25')
    await reason().setValue('陈同学的加分依据')
    await wrapper.get('.gb-adjust-student').setValue('9')
    expect(score().element.value).toBe('91.25')
    expect(reason().element.value).toBe('陈同学的加分依据')
    await wrapper.get('.gb-adjust-student').setValue('10')
    expect(score().element.value).toBe('0.00')
    expect(reason().element.value).toBe('')
    expect(findButton(wrapper, '保存调分').element.disabled).toBe(true)
    expect(findButton(wrapper, '撤销该学生调分').element.disabled).toBe(true)
    await reason().setValue('李同学的复核说明')
    await wrapper.get('.gb-adjust-student').setValue('')
    expect(score().element.value).toBe('')
    expect(reason().element.value).toBe('')
    await wrapper.get('.gb-adjust-student').setValue('9')
    expect(score().element.value).toBe('80.00')
    expect(mocks.adjustment).not.toHaveBeenCalled()
  })

  it('教师成绩表按栏目展示全部汇总、总评草稿与操作，不丢失待处理定位', async () => {
    const mixed = [{ key: 'regular', title: '平时成绩', weight: '50', weight_mode: 'custom', columns: [
      { key: 'a', title: '作业一', weight: '50', source_kind: 'manual' },
      { key: 'b', title: '作业二', weight: '50', source_kind: 'manual' },
    ] }, { key: 'labs', title: '实验成绩', weight: '50', weight_mode: 'equal', columns: [
      { key: 'labs-main', title: '实验成绩', source_kind: 'manual' },
    ] }]
    const learner = { ...student, final_score: '0.00', last_updated_at: '2026-10-25T14:32:00Z',
      categories: [{ key: 'regular', score: '75.00', weighted_points: '37.50' }, { key: 'labs', score: '0.00' }],
      cells: { a: { state: 'scored', score: '50.00' }, b: { state: 'scored', score: '100.00' },
        'labs-main': { state: 'scored', score: '0.00' } } }
    const wrapper = await open({ ...draft, config: mixed, draft: { rows: [learner], blockers: [], preview_hash: 'a'.repeat(64) } })
    const table = wrapper.get('.grade-table-scroll table')
    const headers = table.findAll('thead th').map(node => node.text().replace(/\s+/g, ' '))
    expect(headers.some(text => text.includes('平时成绩'))).toBe(true)
    expect(headers.some(text => text.includes('实验成绩'))).toBe(true)
    expect(headers.some(text => text.includes('总评草稿'))).toBe(true)
    expect(headers.some(text => text.includes('操作'))).toBe(true)
    expect(table.text()).toContain('0009')
    expect(table.get('.gb-overall-cell').text()).toContain('0.00')
    const categories = table.findAll('.gb-category-cell')
    expect(categories).toHaveLength(2)
    expect(categories[0].text()).toContain('75.00')
    expect(categories[1].text()).toContain('0.00')
    expect(table.get('tbody .gb-state-cell').text()).toContain('已就绪')
    expect(table.get('tbody .gb-action-cell').text()).toContain('修改')
    expect(table.get('tbody .gb-action-cell').text()).toContain('调分')
  })

  it('全局阻塞或无总分时不能误显示为已就绪', async () => {
    const wrapper = await open({ ...draft, draft: { rows: [{ ...student, final_score: null }],
      blockers: [{ column: 'regular-main', code: 'UNALLOCATED_WEIGHTS', message: '尚未分配' }], preview_hash: 'a'.repeat(64) } })
    expect(wrapper.get('tbody .gb-state-cell').text()).toContain('需处理')
    expect(wrapper.text()).toContain('分项比例待分配')
  })

  it('按待处理问题筛选与分项筛选联动，点击栏目待处理定位首个相关分项', async () => {
    const mixed = [{ key: 'regular', title: '平时成绩', weight: '50', weight_mode: 'custom', columns: [
      { key: 'a', title: '作业一', weight: '50', source_kind: 'manual' },
      { key: 'b', title: '作业二', weight: '50', source_kind: 'manual' },
    ] }, { key: 'labs', title: '实验成绩', weight: '50', weight_mode: 'custom', columns: [
      { key: 'lab', title: '实验一', weight: '100', source_kind: 'manual' },
    ] }]
    const learner = { ...student, final_score: null, categories: [{ key: 'regular', score: null }, { key: 'labs', score: '90.00' }], cells: {
      a: { state: 'scored', score: '80.00' }, b: { state: 'pending', score: null, message: '人工成绩待录入' },
      lab: { state: 'scored', score: '90.00' },
    } }
    const wrapper = await open({ ...draft, config: mixed, draft: { rows: [learner], blockers: [], preview_hash: 'a'.repeat(64) } })
    const table = wrapper.get('.grade-table-scroll table')
    expect(table.get('tbody .gb-state-cell').text()).toContain('待处理 · 1 项')
    expect(wrapper.text()).toContain('人工待录入')
    await chooseOption(wrapper, '按待处理问题筛选', '人工待录入（1）')
    expect(wrapper.get('.grade-table-scroll').text()).toContain('陈同学')
    // 分项筛选收窄到没有该问题的分项时，该学生不再符合条件。
    await chooseOption(wrapper, '按分项筛选', '实验一')
    expect(wrapper.find('.grade-table-scroll').exists()).toBe(false)
    expect(wrapper.text()).toContain('没有符合筛选条件的学生')
    await chooseOption(wrapper, '按分项筛选', '作业二')
    expect(wrapper.get('.grade-table-scroll').text()).toContain('陈同学')
    const pendingCategory = wrapper.findAll('.gb-category-cell .gb-score-button')[0]
    expect(pendingCategory.attributes('aria-label')).toContain('平时成绩')
    await pendingCategory.trigger('click')
    expect(wrapper.findComponent({ name: 'GradebookEntryDrawer' }).props('focusKey')).toBe('b')
    expect(mocks.entries).not.toHaveBeenCalled()
  })

  it('旧的只读快照缺少更新时间时显示空值而不出现写操作', async () => {
    const wrapper = await open({ ...draft, read_only: true, draft: null })
    const row = wrapper.get('.grade-table-scroll tbody tr')
    expect(row.get('.gb-time-cell').text()).toBe('—')
    expect(row.get('.gb-state-cell').text()).toBe('已发布')
    expect(row.get('.gb-action-cell').text()).toBe('—')
    expect(wrapper.find('button[aria-label="编辑陈同学的分项成绩"]').exists()).toBe(false)
  })

  it('查看历史快照时不混入当前草稿的阻塞原因，也不显示草稿修改后的值', async () => {
    mocks.snapshots.mockResolvedValue({ data: { items: [published] } })
    mocks.snapshot.mockResolvedValue({ data: published })
    const draftStudent = { ...student, final_score: '93.00', cells: { ...student.cells, 'regular-main': { state: 'scored', score: '93.00', entry_state: 'scored', source: { kind: 'manual' } } } }
    const wrapper = await open({ ...draft, draft: { ...draft.draft, rows: [draftStudent],
      blockers: [{ student_id: student.student_id, column: 'regular-main', message: '仅当前草稿的阻塞原因' }] } })
    expect(wrapper.get('tbody .gb-overall-cell').attributes('title')).toContain('仅当前草稿的阻塞原因')
    expect(wrapper.get('.grade-table-scroll').text()).toContain('93.00')
    await wrapper.get('.snapshot-button').trigger('click'); await flushPromises()
    expect(wrapper.get('tbody .gb-state-cell').text()).toBe('已发布')
    expect(wrapper.get('tbody .gb-overall-cell').attributes('title')).not.toContain('仅当前草稿的阻塞原因')
    expect(wrapper.get('.grade-table-scroll').text()).toContain('80.00')
    expect(wrapper.get('.grade-table-scroll').text()).not.toContain('93.00')
    expect(wrapper.find('.gb-workqueue').exists()).toBe(false)
  })

  it('默认两级30/40/30配置保存时携带当前修订，出现冲突不会覆盖表单', async () => {
    const wrapper = await open({ ...draft, revision: 0, draft: null, snapshot: null })
    expect(wrapper.text()).toContain('一级栏目合计 100%')
    const form = configForm(wrapper)
    mocks.configure.mockRejectedValue({ response: { data: { detail: { message: '成绩簿已被其他操作修改，请刷新后重试' } } } })
    await form.trigger('submit'); await flushPromises()
    expect(mocks.configure).toHaveBeenCalledWith('10', { expected_revision: 0, categories: config })
    expect(mocks.preflight).not.toHaveBeenCalled()
    expect(wrapper.get('[role="alert"]').text()).toContain('已被其他操作修改')
    expect(mocks.read).toHaveBeenCalledTimes(1)
    expect(wrapper.get('.category-editor input').element.value).toBe('平时成绩')
  })

  it.each(['teacher', 'admin'])('%s 进入成绩页后后台汇总成绩并显示表格', async role => {
    mocks.user = { role, id: 7, real_name: '张老师' }
    const light = { ...draft, draft: null }
    let resolvePreview
    mocks.read.mockResolvedValueOnce({ data: light }).mockReturnValueOnce(new Promise(resolve => { resolvePreview = resolve }))
    const wrapper = mountView()
    await flushPromises()
    expect(mocks.read).toHaveBeenNthCalledWith(1, '10', { include_draft: false })
    expect(mocks.read).toHaveBeenNthCalledWith(2, '10', { include_draft: true })
    expect(wrapper.find('.gb-skeleton-row').exists()).toBe(true)
    expect(findButton(wrapper, '发布新版本').element.disabled).toBe(true)
    expect(wrapper.text()).toContain('正在汇总成绩')
    expect(wrapper.text()).not.toContain('0 项待处理')

    resolvePreview({ data: draft }); await flushPromises()
    expect(wrapper.get('.grade-table-scroll').text()).toContain('陈同学')
    expect(findButton(wrapper, '发布新版本').element.disabled).toBe(false)
    expect(wrapper.text()).toContain('发布课程总评')
    expect(wrapper.text()).not.toContain('按需加载')
  })

  it('输入框把权重字符串转成数字但值未变化时不算未保存', async () => {
    const wrapper = await open()
    const weight = wrapper.get('.category-editor input[type="number"]')
    expect(weight.element.value).toBe('30')
    await weight.setValue('30')
    expect(wrapper.text()).not.toContain('栏目与比例有未保存的修改')
    expect(findButton(wrapper, '发布新版本').element.disabled).toBe(false)
  })

  it('后台汇总完成时保留尚未保存的栏目编辑', async () => {
    let resolvePreview
    mocks.read.mockResolvedValueOnce({ data: { ...draft, draft: null } })
      .mockReturnValueOnce(new Promise(resolve => { resolvePreview = resolve }))
    const wrapper = mountView()
    await flushPromises()
    const input = wrapper.get('.category-editor .category-heading input')
    await input.setValue('还未保存的栏目名称')
    resolvePreview({ data: draft }); await flushPromises()
    expect(input.element.value).toBe('还未保存的栏目名称')
    expect(wrapper.get('.grade-table-scroll').text()).toContain('陈同学')
    expect(wrapper.text()).toContain('栏目与比例有未保存的修改')
    expect(findButton(wrapper, '发布新版本').element.disabled).toBe(true)
  })

  it('班级没有学生时说明原因并禁止发布', async () => {
    const wrapper = await open({ ...draft, draft: { ...draft.draft, rows: [], preview_hash: 'a'.repeat(64) } })
    expect(wrapper.text()).toContain('班级暂无学生')
    expect(findButton(wrapper, '发布新版本').element.disabled).toBe(true)
  })

  it('已归档班级不自动计算草稿，但仍可归档已发布成绩', async () => {
    const wrapper = await open({ ...draft, read_only: true, draft: null })
    expect(mocks.read).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('归档已发布成绩')
    expect(wrapper.findAll('button').some(item => item.text().replace(/\s+/g, ' ').trim() === '发布新版本')).toBe(false)
    expect(wrapper.find('.gb-archive-form').exists()).toBe(true)
  })

  it('后台汇总失败后允许重试，不把未知待处理数显示为零', async () => {
    mocks.read.mockResolvedValueOnce({ data: { ...draft, draft: null } })
      .mockRejectedValueOnce({ response: { data: { detail: { message: '汇总失败' } } } })
      .mockResolvedValueOnce({ data: draft })
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('汇总失败')
    expect(wrapper.find('.gb-workqueue').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('0 项待处理')
    await clickButton(wrapper, '重试成绩预览')
    expect(wrapper.get('.grade-table-scroll').text()).toContain('陈同学')
    expect(mocks.read).toHaveBeenLastCalledWith('10', { include_draft: true })
  })

  it('自动汇总期间其他人修改了成绩册时保留本地编辑并要求刷新', async () => {
    let resolvePreview
    mocks.read.mockResolvedValueOnce({ data: { ...draft, draft: null } })
      .mockReturnValueOnce(new Promise(resolve => { resolvePreview = resolve }))
    const wrapper = mountView()
    await flushPromises()
    const input = wrapper.get('.category-editor .category-heading input')
    await input.setValue('尚未保存')
    resolvePreview({ data: { ...draft, revision: 3 } }); await flushPromises()
    expect(input.element.value).toBe('尚未保存')
    expect(wrapper.get('[role="alert"]').text()).toContain('请刷新成绩状态并重新核对栏目')
    expect(wrapper.find('.grade-table-scroll').exists()).toBe(false)
  })

  it('二级分项可以分别折叠，展开后编辑不会因收起而丢失', async () => {
    const wrapper = await open()
    const first = wrapper.findAll('.column-details')[0]
    const second = wrapper.findAll('.column-details')[1]
    expect(first.attributes('open')).toBeUndefined()
    expect(second.attributes('open')).toBeUndefined()
    first.element.open = true
    await first.trigger('toggle')
    await first.get('.column-editor input').setValue('编辑后的分项')
    first.element.open = false
    await first.trigger('toggle')
    first.element.open = true
    await first.trigger('toggle')
    expect(first.get('.column-editor input').element.value).toBe('编辑后的分项')
    expect(second.attributes('open')).toBeUndefined()
  })

  it('课程内只显示当前课程班级，同名课程不能混入或默认选中', async () => {
    mocks.offerings.mockResolvedValue({ data: { items: [
      { id: 20, course_id: 2, course_title: '共享课程', class_name: '其他课程班级' },
      { id: 10, course_id: 1, course_title: '共享课程', class_name: '本课程班级' },
    ] } })
    mocks.read.mockResolvedValue({ data: draft })
    const wrapper = mountView({ props: { courseId: '1' } })
    await flushPromises()
    expect(mocks.read).toHaveBeenCalledWith('10', { include_draft: false })
    expect(wrapper.get('.offering-picker').text()).toContain('本课程班级')
    expect(wrapper.text()).not.toContain('其他课程班级')
  })

  it('当前课程无班级时显示空态，不加载其他课程成绩', async () => {
    mocks.offerings.mockResolvedValue({ data: { items: [{ id: 20, course_id: 2 }] } })
    const wrapper = mountView({ props: { courseId: '1' } })
    await flushPromises()
    expect(wrapper.text()).toContain('当前课程暂无可访问的授课班级')
    expect(mocks.read).not.toHaveBeenCalled()
  })

  it('分项录入使用当前班学生和栏目，携带修订后保存草稿', async () => {
    const wrapper = await open()
    await wrapper.get('button[aria-label="编辑陈同学的分项成绩"]').trigger('click')
    await nextTick()
    expect(drawer(wrapper)).not.toBeNull()
    const scoreInput = wrapper.get('[data-entry-key="regular-main"] input[type="number"]')
    await scoreInput.setValue('75.5')
    await clickButton(wrapper, '保存分项草稿')
    const request = mocks.entries.mock.calls[0]
    expect(request[0]).toBe('10')
    expect(request[1].expected_revision).toBe(2)
    expect(request[1].entries).toEqual([{ student_id: 9, column_key: 'regular-main', state: 'scored', score: 75.5, reason: null }])
    expect(wrapper.text()).toContain('官方成绩版本保持不变')
    expect(drawer(wrapper)).toBeNull()
  })

  it('有缺交待确认或待评分时禁用发布，仍显示具体处理说明', async () => {
    const wrapper = await open({ ...draft, draft: { ...draft.draft, rows: [student], blockers: [{ student_id: 9, column: 'regular-main', message: '待评分' }] } })
    const button = findButton(wrapper, '发布新版本')
    expect(button.element.disabled).toBe(true)
    expect(wrapper.text()).toContain('确认缺交会将未提交部分记 0 分')
    expect(wrapper.text()).toContain('草稿 r2 仍有 1 项待处理，暂不能发布。')
    expect(mocks.publish).not.toHaveBeenCalled()
  })

  it('学生仅看到已发布本人快照和导出，没有权重、录入或调分入口', async () => {
    mocks.user = { role: 'student', id: 9, real_name: '陈同学' }
    mocks.offerings.mockResolvedValue({ data: { items: [{ id: 10, course_title: '共享课程', class_name: '授课一班', term_name: '秋季' }] } })
    const wrapper = await open({ offering_id: 10, snapshot: published })
    expect(wrapper.text()).toContain('我的已发布成绩')
    expect(wrapper.text()).toContain('仅显示和导出你的成绩')
    expect(wrapper.find('form').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('总成绩调分')
    mocks.export.mockResolvedValue({ data: new Blob(['csv']) })
    await wrapper.findAll('button').find(item => item.text().trim() === '下载 CSV').trigger('click')
    await flushPromises()
    expect(mocks.export).toHaveBeenCalledWith('snapshot-1', 'csv')
    expect(mocks.downloadBlob).toHaveBeenCalledOnce()
  })

  it('发布前先展示单层预览摘要，确认后才提交审核过的来源摘要；来源变化后保留原因并允许刷新', async () => {
    const wrapper = await open()
    const form = publishForm(wrapper)
    await form.get('textarea').setValue('Reviewed semester result')
    await form.trigger('submit'); await flushPromises()
    expect(mocks.publish).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('发布新的官方成绩版本？')
    const preview = wrapper.get('.gb-preview')
    expect(preview.text()).toContain('共享课程')
    expect(preview.text()).toContain('授课一班')
    expect(preview.text()).toContain('草稿 r2')
    expect(preview.text()).toContain('旧官方 v3')
    expect(preview.text()).toContain('Reviewed semester result')
    expect(wrapper.findAll('.ta-dialog')).toHaveLength(1)
    mocks.publish.mockRejectedValue({ response: { data: { detail: { message: '学生名单或来源成绩已变化，请刷新草稿并重新审核' } } } })
    await wrapper.get('.gb-confirm-publish').trigger('click'); await flushPromises()
    expect(mocks.publish).toHaveBeenCalledWith('10', { expected_revision: 2, expected_preview_hash: 'a'.repeat(64), reason: 'Reviewed semester result' })
    expect(form.get('textarea').element.value).toBe('Reviewed semester result')
    expect(wrapper.get('[role="alert"]').text()).toContain('来源成绩已变化')
    expect(wrapper.findAll('button').some(item => item.text().includes('刷新成绩状态'))).toBe(true)
    expect(wrapper.find('.gb-confirm-publish').exists()).toBe(false)
  })

  it('保存栏目成功但刷新失败时只显示错误横幅', async () => {
    const wrapper = await open()
    mocks.read.mockRejectedValueOnce({ response: { data: { detail: { message: '刷新成绩状态失败' } } } })
    await configForm(wrapper).trigger('submit'); await flushPromises()
    expect(mocks.configure).toHaveBeenCalledTimes(1)
    expect(wrapper.get('[role="alert"]').text()).toContain('刷新成绩状态失败')
    expect(wrapper.find('.gb-banner--success').exists()).toBe(false)
  })

  it('只保存实际改动的分项，不把未就绪的自动来源保存成人工待评分', async () => {
    const mixed = [{ key: 'regular', title: '总分', weight: '100', weight_mode: 'custom', columns: [
      { key: 'manual-a', title: '人工一', weight: '50', source_kind: 'manual', source_id: null, selection: 'highest' },
      { key: 'exam-b', title: '考试二', weight: '50', source_kind: 'exam', source_id: 7, selection: 'highest' },
    ] }]
    const learner = { ...student, cells: {
      'manual-a': { state: 'scored', score: '80.00', entry_state: 'scored', source: { kind: 'manual' } },
      'exam-b': { state: 'pending', score: null, entry_state: null, source: null, message: '考试成绩尚未公开' },
    } }
    const wrapper = await open({ ...draft, config: mixed, draft: { rows: [learner], blockers: [], preview_hash: 'a'.repeat(64) } })
    await wrapper.get('button[aria-label="编辑陈同学的分项成绩"]').trigger('click'); await nextTick()
    // 来源未就绪项默认展开，自动来源保持 auto；未改动的项不提交。
    expect(wrapper.get('[data-entry-key="exam-b"] select.gb-entry-state').element.value).toBe('auto')
    expect(wrapper.get('[data-entry-key="exam-b"]').text()).toContain('来源未就绪')
    // 人工已录入项默认折叠，切到「全部」后展开再修改。
    await wrapper.findAll('.ta-drawer [role="tab"]').find(tab => tab.text().includes('全部')).trigger('click'); await nextTick()
    await wrapper.get('[data-entry-key="manual-a"] .gb-entry-row-head').trigger('click'); await nextTick()
    await wrapper.get('[data-entry-key="manual-a"] input[type="number"]').setValue('90')
    await clickButton(wrapper, '保存分项草稿')
    expect(mocks.entries.mock.calls[0][1].entries).toEqual([
      { student_id: 9, column_key: 'manual-a', state: 'scored', score: 90, reason: null },
    ])
  })

  it('按问题筛选只保留存在该问题的学生', async () => {
    const scoredStudent = { ...student, student_name: '陈同学' }
    const pendingStudent = { ...student, student_id: 11, student_no: '0011', student_name: '李同学', cells: {
      ...student.cells,
      'regular-main': { state: 'pending', score: null, entry_state: null, message: '教师标记为待评分' },
    } }
    const wrapper = await open({ ...draft, draft: { rows: [scoredStudent, pendingStudent], blockers: [], preview_hash: 'a'.repeat(64) } })
    expect(wrapper.text()).toContain('人工待录入')
    await chooseOption(wrapper, '按待处理问题筛选', '人工待录入（1）')
    expect(wrapper.get('.grade-table-scroll').text()).toContain('李同学')
    expect(wrapper.get('.grade-table-scroll').text()).not.toContain('陈同学')
  })

  it('归档班级显示已发布成绩但没有录入入口', async () => {
    const wrapper = await open({ ...draft, read_only: true, draft: null })
    expect(wrapper.get('.grade-table-scroll').text()).toContain('陈同学')
    expect(wrapper.find('button[aria-label="编辑陈同学的分项成绩"]').exists()).toBe(false)
    expect(wrapper.find('button[aria-label="调整陈同学的总成绩"]').exists()).toBe(false)
  })

  it('切换班级同步 offering_id 到地址栏', async () => {
    mocks.offerings.mockResolvedValue({ data: { items: [10, 20].map(id => ({
      id, course_id: 98, course_title: '共享课程', class_name: `${id}班`, term_name: '秋季', read_only: false,
    })) } })
    const wrapper = await open()
    mocks.routerReplace.mockClear()
    await chooseOption(wrapper, '选择成绩所属授课班级', '20班')
    await flushPromises()
    expect(mocks.routerReplace).toHaveBeenCalledWith({ path: '/teacher/courses/98/manage', query: { offering_id: '20' } })
  })

  it('确认切换班级后清空本班发布、归档和恢复模板的原因，取消切换则保留', async () => {
    mocks.offerings.mockResolvedValue({ data: { items: [10, 20].map(id => ({
      id, course_id: 98, course_title: '共享课程', class_name: `${id}班`, term_name: '秋季', read_only: false,
    })) } })
    const wrapper = await open()
    const publishReason = wrapper.get('.gb-publish-form textarea')
    const archiveReason = wrapper.get('.gb-archive-form input')
    const restoreReason = wrapper.get('.gb-restore-controls input')
    await publishReason.setValue('一班发布说明')
    await archiveReason.setValue('一班归档说明')
    await restoreReason.setValue('一班模板说明')
    await wrapper.get('.category-editor .category-heading input').setValue('尚未保存的栏目')
    await chooseOption(wrapper, '选择成绩所属授课班级', '20班')
    await flushPromises()
    expect(wrapper.text()).toContain('切换班级前保存计分设置？')
    await clickButton(wrapper, '留在本班')
    expect([publishReason.element.value, archiveReason.element.value, restoreReason.element.value]).toEqual(['一班发布说明', '一班归档说明', '一班模板说明'])
    await chooseOption(wrapper, '选择成绩所属授课班级', '20班')
    await flushPromises()
    await clickButton(wrapper, '放弃并切换')
    expect(mocks.read).toHaveBeenLastCalledWith('20', { include_draft: false })
    expect(wrapper.get('.gb-publish-form textarea').element.value).toBe('')
    expect(wrapper.get('.gb-archive-form input').element.value).toBe('')
    expect(wrapper.get('.gb-restore-controls input').element.value).toBe('')
    expect(wrapper.get('.gb-archive-form button').element.disabled).toBe(true)
    expect(wrapper.get('.gb-restore-controls button').element.disabled).toBe(true)
  })

  it('计分设置有未保存修改时切换班级需要确认，取消后留在本班', async () => {
    mocks.offerings.mockResolvedValue({ data: { items: [10, 20].map(id => ({
      id, course_id: 98, course_title: '共享课程', class_name: `${id}班`, term_name: '秋季', read_only: false,
    })) } })
    const wrapper = await open()
    const reads = mocks.read.mock.calls.length
    await wrapper.get('.category-editor .category-heading input').setValue('尚未保存的栏目')
    await chooseOption(wrapper, '选择成绩所属授课班级', '20班')
    await flushPromises()
    expect(wrapper.text()).toContain('切换班级前保存计分设置？')
    await clickButton(wrapper, '留在本班')
    expect(mocks.read.mock.calls.length).toBe(reads)
    expect(wrapper.get('.category-editor .category-heading input').element.value).toBe('尚未保存的栏目')
  })

  it('保存分项后可继续处理下一位待处理学生，并从其首个异常开始', async () => {
    const pendingCells = Object.fromEntries(config.map(category => [category.columns[0].key, {
      state: 'pending', score: null, source: null, message: '人工成绩待录入',
    }]))
    const second = { ...student, student_id: 11, student_no: '0011', student_name: '李同学', cells: pendingCells, final_score: null, calculated_score: null }
    const wrapper = await open({ ...draft, draft: { rows: [student, second], blockers: [], preview_hash: 'a'.repeat(64) } })
    await wrapper.get('button[aria-label="编辑陈同学的分项成绩"]').trigger('click'); await nextTick()
    await wrapper.get('[data-entry-key="regular-main"] input[type="number"]').setValue('75')
    await clickButton(wrapper, '保存并下一位')
    expect(wrapper.get('.ta-drawer-head h2').text()).toBe('李同学')
    // 李同学三个分项都待录，抽屉默认展开问题项并聚焦第一个异常「平时成绩」。
    expect(wrapper.get('[data-entry-key="regular-main"]').text()).toContain('待录入')
    expect(wrapper.findAll('.gb-entry-panel').length).toBe(3)
    expect(wrapper.findAll('.ta-drawer [data-autofocus]')).toHaveLength(1)
    expect(wrapper.get('[data-entry-key="regular-main"]').findAll('[data-autofocus]').length).toBe(1)
  })

  it('录入抽屉取消时先确认是否放弃未保存修改', async () => {
    const wrapper = await open()
    await wrapper.get('button[aria-label="编辑陈同学的分项成绩"]').trigger('click'); await nextTick()
    await wrapper.get('[data-entry-key="regular-main"] input[type="number"]').setValue('90')
    await clickButton(wrapper, '取消')
    expect(wrapper.text()).toContain('确定放弃并关闭')
    expect(wrapper.text()).toContain('放弃修改')
    // 仍在抽屉内，不会直接关闭。
    expect(drawer(wrapper)).not.toBeNull()
    await clickButton(wrapper, '放弃修改')
    expect(drawer(wrapper)).toBeNull()
  })

  it('发布成功但刷新失败时保留发布原因，并可刷新后重新审核提交', async () => {
    const wrapper = await open()
    mocks.publish.mockResolvedValue({})
    const form = publishForm(wrapper)
    await form.get('textarea').setValue('Reviewed semester result')
    mocks.read.mockRejectedValueOnce({ response: { data: { detail: { message: '刷新成绩状态失败' } } } })
    await form.trigger('submit'); await flushPromises()
    await wrapper.get('.gb-confirm-publish').trigger('click'); await flushPromises()
    expect(wrapper.find('.gb-banner--success').exists()).toBe(false)
    expect(wrapper.get('[role="alert"]').text()).toContain('刷新成绩状态失败')
    mocks.read.mockResolvedValueOnce({ data: draft })
    await clickButton(wrapper, '刷新成绩状态')
    expect(publishForm(wrapper).get('textarea').element.value).toBe('Reviewed semester result')
  })
})

describe('G01/G03/G04 版本、阻塞、影响预检与发布历史', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    mocks.user = { role: 'teacher', id: 7, real_name: '张老师' }
    mocks.route = { path: '/teacher/courses/98/manage', params: {}, query: {} }
    mocks.preflight.mockResolvedValue(null)
    mocks.offerings.mockResolvedValue({ data: { items: [{ id: 10, course_id: 98, course_title: '共享课程', class_name: '大数据合班', term_name: '秋季', read_only: false }] } })
    mocks.snapshots.mockResolvedValue({ data: { items: [] } })
    mocks.configure.mockResolvedValue({})
    mocks.restoreDefault.mockResolvedValue({})
    mocks.entries.mockResolvedValue({})
    mocks.export.mockResolvedValue({ data: new Blob(['csv']) })
  })
  afterEach(() => {
    for (const wrapper of mounted.splice(0)) { try { wrapper.unmount() } catch { /* already unmounted */ } }
    document.body.innerHTML = ''
  })

  it('页头显示课程、班级与教师身份，草稿与官方版本并列且导出菜单下载官方快照', async () => {
    const wrapper = await open()
    const head = wrapper.get('.gb-page-head')
    expect(head.text()).toContain('课程成绩簿')
    expect(head.text()).toContain('共享课程')
    expect(head.text()).toContain('大数据合班 · 秋季')
    expect(head.text()).toContain('任课教师：张老师')
    const versionbar = wrapper.get('.gb-versionbar')
    expect(versionbar.get('[data-version="draft"]').text()).toBe('草稿 r2 · 教师可见')
    expect(versionbar.get('[data-version="official"]').text()).toBe('官方 v3 · 学生可见')
    expect(versionbar.text()).toContain('当前编辑草稿 r2，学生看到的仍是官方 v3。草稿变化不会修改旧官方版本。')
    const exportTrigger = wrapper.get('button[aria-label="导出官方 v3"]')
    expect(exportTrigger.text()).toContain('导出官方 v3')
    await exportTrigger.trigger('click'); await nextTick()
    const items = wrapper.findAll('[role="menuitem"]')
    expect(items.map(item => item.text())).toEqual(['Excel 工作簿（.xlsx）官方 v3 冻结快照', 'CSV 表格（.csv）UTF-8 编码，可直接在表格软件打开'])
    await items[1].trigger('click'); await flushPromises()
    expect(mocks.export).toHaveBeenCalledWith('snapshot-1', 'csv')
    expect(mocks.downloadBlob).toHaveBeenCalledWith(expect.any(Blob), '课程成绩-版本3.csv')
  })

  it('尚无官方版本时说明原因并禁用导出，发布后才可导出', async () => {
    const wrapper = await open({ ...draft, snapshot: null })
    const versionbar = wrapper.get('.gb-versionbar')
    expect(versionbar.get('[data-version="draft"]').text()).toBe('草稿 r2 · 教师可见')
    expect(versionbar.get('[data-version="official"]').text()).toBe('官方 尚未发布 · 学生不可见')
    expect(versionbar.text()).toContain('尚未发布官方版本')
    expect(versionbar.text()).toContain('发布后才能导出官方快照')
    expect(versionbar.text()).toContain('草稿变化不会修改旧官方版本')
    const disabled = findButton(wrapper, '导出官方成绩', { exact: true })
    expect(disabled.element.disabled).toBe(true)
    expect(disabled.attributes('title')).toContain('尚未发布官方版本')
    expect(wrapper.find('button[aria-label^="导出官方 v"]').exists()).toBe(false)
    expect(mocks.export).not.toHaveBeenCalled()
  })

  it('查看版本差异列出官方与草稿的分数变化，不修改任何版本', async () => {
    const changed = { ...student, final_score: '93.00', cells: { ...student.cells, 'regular-main': { state: 'scored', score: '93.00', entry_state: 'scored', source: { kind: 'manual' } } } }
    const wrapper = await open({ ...draft, draft: { ...draft.draft, rows: [changed] } })
    await clickButton(wrapper, '查看版本差异')
    const diff = wrapper.get('.gb-diff')
    expect(diff.text()).toContain('官方 v3')
    expect(diff.text()).toContain('草稿 r2')
    expect(diff.text()).toContain('陈同学')
    expect(diff.text()).toContain('官方 80.00 → 草稿 93.00')
    expect(mocks.publish).not.toHaveBeenCalled()
    expect(mocks.entries).not.toHaveBeenCalled()
  })

  it('待处理按真实原因码汇总、其他分项状态独立展示且不混入发布阻塞', async () => {
    const mixed = [{ key: 'regular', title: '平时成绩', weight: '100', weight_mode: 'equal', columns: [
      { key: 'c1', title: '作业一', source_kind: 'assignment', source_id: 5, selection: 'highest' },
      { key: 'c2', title: '作业二', source_kind: 'manual', source_id: null, selection: 'highest' },
    ] }]
    const learnerA = { ...student, student_id: 9, student_no: '0009', student_name: '陈同学', final_score: null, cells: {
      c1: { state: 'missing_pending', score: null, message: '存在未提交题目，需要教师确认缺交', status_code: 'missing_confirmation_pending', blocking: true },
      c2: { state: 'pending', score: null, message: '人工成绩待录入', status_code: 'manual_pending', blocking: true },
    } }
    const learnerB = { ...student, student_id: 10, student_no: '0010', student_name: '李同学', final_score: null, cells: {
      c1: { state: 'not_assigned', score: null, message: '未安排，不计入本栏权重', status_code: 'not_assigned', blocking: false },
      c2: { state: 'exempt', score: null, entry_state: 'exempt', source: { kind: 'manual' }, status_code: 'exempt', blocking: false },
    } }
    const richDraft = {
      ...draft, config: mixed,
      draft: {
        rows: [learnerA, learnerB], preview_hash: 'b'.repeat(64),
        blockers: [
          { student_id: 9, column: 'c1', code: 'MISSING_CONFIRMATION_PENDING', group: 'missing_confirmation_pending', label: '缺交待确认', message: '缺交待确认' },
          { student_id: 9, column: 'c2', code: 'MANUAL_PENDING', group: 'manual_pending', label: '人工待录入', message: '人工成绩待录入' },
          { column: 'c2', code: 'UNALLOCATED_WEIGHTS', group: 'unallocated_weights', label: '分项比例待分配', message: '尚未分配' },
        ],
        blocker_summary: { total: 3, student_count: 1, groups: [
          { code: 'MISSING_CONFIRMATION_PENDING', group: 'missing_confirmation_pending', label: '缺交待确认', count: 1, student_count: 1 },
          { code: 'MANUAL_PENDING', group: 'manual_pending', label: '人工待录入', count: 1, student_count: 1 },
          { code: 'UNALLOCATED_WEIGHTS', group: 'unallocated_weights', label: '分项比例待分配', count: 1, student_count: 0 },
        ] },
        status_summary: { total: 4, groups: [
          { code: 'missing_confirmation_pending', label: '缺交待确认', count: 1, student_count: 1, blocking: true },
          { code: 'manual_pending', label: '人工待录/待评分', count: 1, student_count: 1, blocking: true },
          { code: 'not_assigned', label: '未安排', count: 1, student_count: 1, blocking: false },
          { code: 'exempt', label: '免修', count: 1, student_count: 1, blocking: false },
        ] },
      },
    }
    const wrapper = await open(richDraft)
    const workqueue = wrapper.get('.gb-workqueue')
    expect(workqueue.text()).toContain('3 项待处理')
    expect(workqueue.text()).toContain('涉及 1 人')
    const statusStrip = wrapper.get('.gb-status-strip')
    expect(statusStrip.text()).toContain('其他分项状态')
    expect(statusStrip.text()).toContain('（不计入发布阻塞）')
    expect(statusStrip.text()).toContain('未安排 1')
    expect(statusStrip.text()).toContain('免修 1')
    expect(statusStrip.text()).not.toContain('缺交待确认')
    expect(statusStrip.text()).not.toContain('人工待录入')
    // 其他分项状态单独筛选：只看免修学生，不改变待处理总数。
    const exemptChip = statusStrip.findAll('.filter-chip').find(chip => chip.text().includes('免修'))
    await exemptChip.trigger('click')
    expect(wrapper.get('.grade-table-scroll').text()).toContain('李同学')
    expect(wrapper.get('.grade-table-scroll').text()).not.toContain('陈同学')
    expect(wrapper.get('.gb-workqueue').text()).toContain('3 项待处理')
    await wrapper.get('.gb-clear-filters').trigger('click'); await nextTick()
    // 问题下拉包含真实计数，全局配置阻塞不可当学生问题筛选。
    const trigger = wrapper.get('button[aria-label="按待处理问题筛选"]')
    await trigger.trigger('click'); await nextTick()
    const options = wrapper.findAll('[role="option"]')
    expect(options.map(item => item.text().replace(/\s+/g, ' '))).toEqual([
      '全部问题仅统计发布阻塞原因',
      '缺交待确认（1）涉及 1 人',
      '人工待录入（1）涉及 1 人',
      '分项比例待分配（1）请到「发布与历史」核对或处理',
    ])
    expect(options[3].attributes('disabled')).toBeDefined()
    await options[1].trigger('click'); await nextTick()
    expect(wrapper.get('.grade-table-scroll').text()).toContain('陈同学')
    expect(wrapper.get('.grade-table-scroll').text()).not.toContain('李同学')
  })

  it('旧后端缺少汇总字段时按真实单元格推导阻塞，不把未安排/免修/已记缺交算作待处理', async () => {
    const columns = [{ key: 'c1', title: '作业', source_kind: 'assignment', source_id: 5 }, { key: 'c2', title: '实验', source_kind: 'manual', source_id: null }]
    const legacy = { ...draft, config: [{ key: 'regular', title: '平时成绩', weight: '100', weight_mode: 'equal', columns }],
      draft: { preview_hash: 'c'.repeat(64), blockers: [], rows: [
        { ...student, student_id: 9, student_name: '缺交同学', final_score: null, cells: { c1: { state: 'missing_pending', score: null, message: '待确认缺交' }, c2: { state: 'pending', score: null, message: '人工成绩待录入' } } },
        { ...student, student_id: 10, student_no: '0010', student_name: '免修同学', final_score: '80.00', cells: { c1: { state: 'not_assigned', score: null, message: '未安排，不计入本栏权重' }, c2: { state: 'exempt', score: null, entry_state: 'exempt', source: { kind: 'manual' } } } },
        { ...student, student_id: 11, student_no: '0011', student_name: '缺交已记同学', final_score: '0.00', cells: { c1: { state: 'scored', score: '0.00', entry_state: 'missing', source: { confirmed_missing: true } }, c2: { state: 'scored', score: '80.00', entry_state: 'scored' } } },
      ] } }
    const wrapper = await open(legacy)
    const workqueue = wrapper.get('.gb-workqueue')
    expect(workqueue.text()).toContain('2 项待处理')
    expect(workqueue.text()).toContain('涉及 1 人')
    expect(workqueue.text()).not.toContain('3 项待处理')
    expect(wrapper.text()).toContain('缺交待确认')
    expect(wrapper.text()).toContain('人工待录入')
    const strip = wrapper.get('.gb-status-strip')
    expect(strip.text()).toContain('未安排 1')
    expect(strip.text()).toContain('免修 1')
    expect(strip.text()).toContain('已记缺交 1')
    expect(strip.text()).toContain('已评分 1')
    const rowOf = name => wrapper.findAll('.grade-table-scroll tbody tr').find(row => row.text().includes(name))
    expect(rowOf('免修同学').text()).toContain('已就绪')
    expect(rowOf('缺交已记同学').text()).toContain('已就绪')
    expect(rowOf('缺交同学').text()).toContain('待处理 · 2 项')
  })

  it('保存权重调整不触发破坏性预检；权重合计不足 100% 时阻止保存并保留输入', async () => {
    const wrapper = await open()
    const categoryInputs = wrapper.findAll('.category-editor .category-heading > label:nth-of-type(2) input')
    // 只调整比例（30→20，40→50），合计仍为 100，不需要清理确认。
    await categoryInputs[0].setValue('20')
    await categoryInputs[1].setValue('50')
    await configForm(wrapper).trigger('submit'); await flushPromises()
    expect(mocks.preflight).not.toHaveBeenCalled()
    expect(mocks.configure).toHaveBeenCalledTimes(1)
    expect(mocks.configure.mock.calls[0][1].categories.map(item => Number(item.weight))).toEqual([20, 50, 30])

    mocks.configure.mockClear()
    const fresh = await open()
    const weight = fresh.get('.category-editor input[type="number"]')
    await weight.setValue('50')
    expect(fresh.text()).toContain('一级权重必须调整为 100%')
    expect(fresh.text()).toContain('一级栏目占比合计 120%，必须调整为 100%')
    await configForm(fresh).trigger('submit'); await flushPromises()
    expect(mocks.configure).not.toHaveBeenCalled()
    expect(weight.element.value).toBe('50')
    expect(fresh.get('[role="alert"]').text()).toContain('120%')
  })

  it('删除分项时先请求服务端预检，携带预检令牌确认后才保存并说明历史边界', async () => {
    const mixed = [{ key: 'regular', title: '平时成绩', weight: '100', weight_mode: 'equal', columns: [
      { key: 'manual-a', title: '人工一', source_kind: 'manual', source_id: null, selection: 'highest' },
      { key: 'lab', title: '实验报告', source_kind: 'manual', source_id: null, selection: 'highest' },
    ] }]
    const learner = { ...student, cells: { 'manual-a': { state: 'scored', score: '80.00', entry_state: 'scored', source: { kind: 'manual' } }, lab: { state: 'scored', score: '93.00', entry_state: 'scored', entry_reason: '已补充实验说明', source: { kind: 'manual' } } } }
    mocks.preflight.mockResolvedValue({
      destructive: true, requiresConfirmation: true, confirmation: 'tok-1', expiresAt: '2026-12-18T00:00:00Z',
      affectedColumns: [{ key: 'lab', title: '实验报告', categoryTitle: '平时成绩', action: 'delete', entryCount: 1 }],
      affectedEntries: [{ studentId: 9, studentName: '陈同学', studentNo: '0009', columnTitle: '实验报告', categoryTitle: '平时成绩', state: 'scored', score: '93.00', reason: '已补充实验说明', action: 'delete' }],
      affectedEntriesTotal: 1, affectedStudentCount: 1,
      historyBoundary: { message: '官方 v3 保持冻结不变，仅清理草稿 r2 中该分项未发布的录入。', draft_revision: 2, published_revision: 3, preserved: true, frozen: true },
    })
    const wrapper = await open({ ...draft, config: mixed, draft: { rows: [learner], blockers: [], preview_hash: 'd'.repeat(64) } })
    await wrapper.findAll('.column-editor .column-remove')[1].trigger('click')
    await configForm(wrapper).trigger('submit'); await flushPromises()
    expect(mocks.preflight).toHaveBeenCalledWith('config', '10', expect.objectContaining({ expected_revision: 2 }))
    expect(mocks.preflight.mock.calls[0][2].categories[0].columns.map(column => column.key)).toEqual(['manual-a'])
    expect(mocks.configure).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('以下影响范围来自服务端预检结果')
    expect(wrapper.text()).toContain('实验报告')
    expect(wrapper.text()).toContain('删除分项后清理')
    expect(wrapper.get('.gb-impact').text()).toContain('陈同学（0009） · 实验报告：已保存分数 93.00 分（备注：已补充实验说明）')
    expect(wrapper.text()).toContain('官方 v3 保持冻结不变')
    await clickButton(wrapper, '确认保存')
    expect(mocks.configure).toHaveBeenCalledTimes(1)
    const body = mocks.configure.mock.calls[0][1]
    expect(body.expected_revision).toBe(2)
    expect(body.confirmation).toBe('tok-1')
    expect(wrapper.text()).toContain('栏目与比例已保存。成绩仍需审核后发布。')
    expect(wrapper.find('.gb-impact').exists()).toBe(false)
  })

  it('服务端预检未落地时前端清晰确认影响范围，不假称已获得服务端令牌', async () => {
    const mixed = [{ key: 'regular', title: '平时成绩', weight: '100', weight_mode: 'equal', columns: [
      { key: 'manual-a', title: '人工一', source_kind: 'manual', source_id: null, selection: 'highest' },
      { key: 'lab', title: '实验报告', source_kind: 'manual', source_id: null, selection: 'highest' },
    ] }]
    const learner = { ...student, cells: { 'manual-a': { state: 'scored', score: '80.00', entry_state: 'scored', source: { kind: 'manual' } }, lab: { state: 'scored', score: '93.00', entry_state: 'scored', source: { kind: 'manual' } } } }
    mocks.preflight.mockResolvedValue(null)
    const wrapper = await open({ ...draft, config: mixed, draft: { rows: [learner], blockers: [], preview_hash: 'd'.repeat(64) } })
    await wrapper.findAll('.column-editor .column-remove')[1].trigger('click')
    await configForm(wrapper).trigger('submit'); await flushPromises()
    expect(mocks.preflight).toHaveBeenCalledTimes(1)
    const impact = wrapper.get('.gb-impact')
    expect(impact.text()).toContain('服务端预检接口当前不可用')
    expect(impact.text()).toContain('前端按已加载的草稿估算')
    expect(impact.text()).toContain('不代表已获得服务端预检令牌')
    expect(impact.text()).toContain('实验报告')
    expect(impact.text()).toContain('陈同学（0009） · 实验报告：已保存分数 93.00 分')
    expect(impact.text()).toContain('官方版本 v3')
    expect(impact.text()).toContain('保持冻结不变')
    await clickButton(wrapper, '确认保存')
    expect(mocks.configure).toHaveBeenCalledTimes(1)
    const body = mocks.configure.mock.calls[0][1]
    expect(body.categories[0].columns).toHaveLength(1)
    expect(Object.prototype.hasOwnProperty.call(body, 'confirmation')).toBe(false)
  })

  it('保存时服务端返回需确认令牌，则展示服务端影响并携带令牌再次提交', async () => {
    const mixed = [{ key: 'regular', title: '平时成绩', weight: '100', weight_mode: 'equal', columns: [
      { key: 'manual-a', title: '人工一', source_kind: 'manual', source_id: null, selection: 'highest' },
      { key: 'lab', title: '实验报告', source_kind: 'manual', source_id: null, selection: 'highest' },
    ] }]
    const wrapper = await open({ ...draft, config: mixed, draft: { rows: [student], blockers: [], preview_hash: 'd'.repeat(64) } })
    mocks.configure.mockRejectedValueOnce({ response: { data: { detail: { code: 'GRADEBOOK_CONFIG_CONFIRM', message: '请确认影响范围', fields: {
      confirmation: ['tok-server'], confirmation_expires_at: '2026-12-18T01:00:00Z',
      affected_columns: [{ key: 'lab', title: '实验报告', category_key: 'regular', action: 'delete', entry_count: 0 }],
      affected_entries: [], affected_entries_total: 0, affected_student_count: 0,
      history_boundary: { message: '服务端历史边界：官方 v3 冻结保留。' },
    } } } } })
    await wrapper.findAll('.column-editor .column-remove')[1].trigger('click')
    await configForm(wrapper).trigger('submit'); await flushPromises()
    await clickButton(wrapper, '确认保存')
    expect(mocks.configure).toHaveBeenCalledTimes(1)
    expect(mocks.configure.mock.calls[0][1].confirmation).toBeUndefined()
    expect(wrapper.text()).toContain('服务端要求再次确认清理范围')
    expect(wrapper.text()).toContain('服务端历史边界：官方 v3 冻结保留。')
    expect(wrapper.text()).toContain('实验报告')
    await clickButton(wrapper, '确认保存')
    expect(mocks.configure).toHaveBeenCalledTimes(2)
    expect(mocks.configure.mock.calls[1][1].confirmation).toBe('tok-server')
    expect(wrapper.text()).toContain('栏目与比例已保存。成绩仍需审核后发布。')
  })

  it('恢复课程默认模板先展示受影响未发布录入与历史边界，确认后携带修订提交', async () => {
    const wrapper = await open()
    const button = wrapper.get('.gb-restore-controls button')
    expect(button.element.disabled).toBe(true)
    await wrapper.get('input[placeholder="说明为什么改用课程模板覆盖本班栏目"]').setValue('本学期改用课程统一模板')
    await button.trigger('click'); await flushPromises()
    expect(mocks.restoreDefault).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('恢复为课程默认？')
    const impact = wrapper.get('.gb-impact')
    expect(impact.text()).toContain('官方版本 v3')
    expect(impact.text()).toContain('陈同学')
    expect(impact.text()).toContain('服务端预检接口当前不可用')
    expect(impact.text()).toContain('不代表已获得服务端预检令牌')
    await clickButton(wrapper, '确认恢复')
    expect(mocks.restoreDefault).toHaveBeenCalledWith('10', { expected_revision: 2, reason: '本学期改用课程统一模板' })
    expect(wrapper.text()).toContain('已按课程默认模板重建本班栏目与比例')
    expect(wrapper.get('.gb-restore-controls input').element.value).toBe('')
  })

  it('发布页按分组列出阻塞项并可跳转到对应筛选与计分设置，具体阻塞项可定位学生', async () => {
    const mixed = [{ key: 'regular', title: '平时成绩', weight: '50', weight_mode: 'custom', columns: [
      { key: 'c1', title: '作业一', weight: '50', source_kind: 'assignment', source_id: 5, selection: 'highest' },
      { key: 'c2', title: '作业二', weight: '50', source_kind: 'exam', source_id: 7, selection: 'highest' },
    ] }, { key: 'labs', title: '实验成绩', weight: '50', weight_mode: 'equal', columns: [
      { key: 'lab', title: '实验报告', source_kind: 'manual', source_id: null, selection: 'highest' },
    ] }]
    const learnerA = { ...student, final_score: null, cells: {
      c1: { state: 'missing_pending', score: null, message: '存在未提交题目，需要教师确认缺交' },
      c2: { state: 'pending', score: null, entry_state: null, message: '考试成绩尚未公开' },
      lab: { state: 'scored', score: '80.00' },
    } }
    const rich = { ...draft, config: mixed, draft: {
      rows: [learnerA], preview_hash: 'e'.repeat(64),
      blockers: [
        { student_id: 9, column: 'c1', code: 'MISSING_CONFIRMATION_PENDING', label: '缺交待确认', message: '存在未提交题目，需要教师确认缺交' },
        { student_id: 9, column: 'c2', code: 'SOURCE_NOT_READY', label: '来源未就绪', message: '考试成绩尚未公开' },
        { column: 'c1', code: 'UNALLOCATED_WEIGHTS', label: '分项比例待分配', message: '自动关联分项尚未分配栏目内比例' },
      ],
      blocker_summary: { total: 3, student_count: 1, groups: [
        { code: 'MISSING_CONFIRMATION_PENDING', label: '缺交待确认', count: 1, student_count: 1 },
        { code: 'SOURCE_NOT_READY', label: '来源未就绪', count: 1, student_count: 1 },
        { code: 'UNALLOCATED_WEIGHTS', label: '分项比例待分配', count: 1, student_count: 0 },
      ] },
    } }
    const wrapper = await open(rich)
    await wrapper.get('#gb-tab-publish').trigger('click'); await nextTick()
    expect(wrapper.get('#gb-tab-publish').attributes('aria-selected')).toBe('true')
    const groups = wrapper.findAll('.gb-blocker-group')
    expect(groups).toHaveLength(3)
    expect(groups[0].text()).toContain('缺交待确认 1 项')
    expect(groups[0].text()).toContain('请核对未交部分')
    expect(groups[1].text()).toContain('来源未就绪 1 项')
    expect(groups[1].text()).toContain('查看原始提交状态')
    expect(groups[2].text()).toContain('分项比例待分配 1 项')
    expect(findButton(wrapper, '发布新版本').element.disabled).toBe(true)
    // 具体阻塞项可定位到学生抽屉与对应分项。
    const items = wrapper.findAll('.gb-blocker-list li')
    expect(items.length).toBe(3)
    expect(items[0].text()).toContain('陈同学')
    expect(items[0].text()).toContain('作业一')
    await items[0].findAll('button').find(button => button.text() === '定位').trigger('click'); await nextTick()
    expect(wrapper.get('.ta-drawer-head h2').text()).toBe('陈同学')
    expect(wrapper.get('[data-entry-key="c1"]').text()).toContain('缺交待确认')
    await clickButton(wrapper, '取消')
    // 分组跳转：缺交待确认 → 成绩明细按该原因筛选。
    await wrapper.get('button[aria-label="逐项核对：缺交待确认"]').trigger('click'); await flushPromises()
    expect(wrapper.get('#gb-tab-sheet').attributes('aria-selected')).toBe('true')
    expect(wrapper.get('button[aria-label="按待处理问题筛选"]').text()).toContain('缺交待确认（1）')
    expect(wrapper.get('.grade-table-scroll').text()).toContain('陈同学')
    // 全局配置阻塞 → 计分设置。
    await wrapper.get('#gb-tab-publish').trigger('click'); await nextTick()
    await wrapper.get('button[aria-label="去调整计分设置：分项比例待分配"]').trigger('click'); await flushPromises()
    expect(wrapper.get('#gb-tab-config').attributes('aria-selected')).toBe('true')
  })

  it('成绩就绪时发布预览只确认一次，确认后才发布并清空原因', async () => {
    mocks.publish.mockResolvedValue({})
    const wrapper = await open()
    const form = publishForm(wrapper)
    await form.get('textarea').setValue('学期总评审核完成')
    await form.trigger('submit'); await flushPromises()
    expect(wrapper.text()).toContain('发布新的官方成绩版本？')
    expect(wrapper.findAll('.ta-dialog')).toHaveLength(1)
    expect(wrapper.text()).toContain('已完整计算 1 人')
    expect(mocks.publish).not.toHaveBeenCalled()
    await wrapper.get('.gb-confirm-publish').trigger('click'); await flushPromises()
    expect(mocks.publish).toHaveBeenCalledWith('10', { expected_revision: 2, expected_preview_hash: 'a'.repeat(64), reason: '学期总评审核完成' })
    expect(wrapper.text()).toContain('成绩已发布，学生现在可查看本人版本。')
    expect(publishForm(wrapper).get('textarea').element.value).toBe('')
    expect(wrapper.findAll('.ta-dialog')).toHaveLength(0)
  })

  it('归档官方版本保留独立副本，草稿变化不替代归档', async () => {
    mocks.archive.mockResolvedValue({})
    const wrapper = await open({ ...draft, snapshot: { ...published, payload: { ...published.payload, book_revision: 2 } } })
    await wrapper.get('#gb-tab-publish').trigger('click'); await nextTick()
    const archiveInput = wrapper.get('.gb-archive-form input')
    const archiveButton = wrapper.get('.gb-archive-form button')
    expect(archiveButton.element.disabled).toBe(true)
    await archiveInput.setValue('保存学期原始成绩')
    expect(archiveButton.element.disabled).toBe(false)
    await wrapper.get('.gb-archive-form').trigger('submit'); await flushPromises()
    expect(mocks.archive).toHaveBeenCalledWith('10', { expected_revision: 2, expected_preview_hash: undefined, reason: '保存学期原始成绩' })
    expect(wrapper.text()).toContain('当前官方成绩已生成独立归档。')
    expect(wrapper.get('.gb-archive-form input').element.value).toBe('')
  })

  it('历史版本列表逐项独立下载 Excel/CSV，不影响当前查看版本', async () => {
    mocks.snapshots.mockResolvedValue({ data: { items: [published, { ...published, id: 'older-1', revision: 1, created_at: '2026-11-01T08:00:00Z', reason: '期中存档', payload: { ...published.payload, rows: [{ ...student, final_score: '75.00' }] } }] } })
    const wrapper = await open()
    await wrapper.get('#gb-tab-publish').trigger('click'); await nextTick()
    const list = wrapper.get('.snapshot-list')
    expect(list.text()).toContain('版本 3 · 已发布')
    expect(list.text()).toContain('学生可见')
    expect(list.text()).toContain('版本 1 · 已发布')
    const olderCsv = wrapper.get('button[aria-label="导出成绩版本 1 CSV"]')
    await olderCsv.trigger('click'); await flushPromises()
    expect(mocks.export).toHaveBeenCalledWith('older-1', 'csv')
    expect(mocks.downloadBlob).toHaveBeenCalledWith(expect.any(Blob), '课程成绩-版本1.csv')
    expect(mocks.snapshot).not.toHaveBeenCalled()
    await wrapper.get('button[aria-label="导出成绩版本 3 Excel"]').trigger('click'); await flushPromises()
    expect(mocks.export).toHaveBeenLastCalledWith('snapshot-1', 'xlsx')
    expect(mocks.downloadBlob).toHaveBeenLastCalledWith(expect.any(Blob), '课程成绩-版本3.xlsx')
  })
})

describe('成绩簿快照与导出上下文', () => {
  let wrapper
  const otherStudent = { ...student, student_id: 19, student_name: '二班学生' }
  const older = { ...published, id: 'older-1', revision: 1, payload: { config, rows: [{ ...student, student_name: '一班旧版本学生' }] } }
  const newer = { ...published, id: 'newer-1', revision: 2, payload: { config, rows: [{ ...student, student_name: '一班新版本学生' }] } }
  const otherBook = { ...draft, offering_id: 20, roster_count: 2, draft: { ...draft.draft, rows: [otherStudent] },
    snapshot: { ...published, id: 'other-20', revision: 8, payload: { config, rows: [otherStudent], book_revision: 2 } } }
  function deferred() {
    let resolve, reject
    const promise = new Promise((yes, no) => { resolve = yes; reject = no })
    return { promise, resolve, reject }
  }
  async function openBooks() {
    wrapper = mountView()
    await flushPromises()
  }
  async function choose(id) {
    if (id === '') {
      const clear = wrapper.find('button[aria-label="清空选择"]')
      if (!clear.exists()) throw new Error('clear control not found')
      await clear.trigger('click')
    } else {
      await wrapper.get('button[aria-label="选择成绩所属授课班级"]').trigger('click'); await nextTick()
      const option = wrapper.findAll('[role="option"]').find(item => item.text().includes(`${id}班`))
      await option.trigger('click')
    }
    await flushPromises()
  }
  async function click(text) {
    const button = findButton(wrapper, text)
    if (!button) throw new Error(`button not found ${text}`)
    await button.trigger('click')
    await flushPromises()
  }
  beforeEach(() => {
    vi.resetAllMocks()
    mocks.user = { role: 'teacher', id: 7, real_name: '张老师' }
    mocks.route = { path: '/teacher/courses/98/manage', params: {}, query: {} }
    mocks.preflight.mockResolvedValue(null)
    mocks.offerings.mockResolvedValue({ data: { items: [10, 20].map(id => ({ id, course_id: 98,
      course_title: '共享课程', class_name: `${id}班`, term_name: '秋季', read_only: false })) } })
    mocks.read.mockImplementation(id => Promise.resolve({ data: String(id) === '10' ? draft : otherBook }))
    mocks.snapshots.mockResolvedValue({ data: { items: [older, newer] } })
    mocks.snapshot.mockImplementation(id => Promise.resolve({ data: id === older.id ? older : newer }))
    mocks.configure.mockResolvedValue({})
  })
  afterEach(() => {
    for (const item of mounted.splice(0)) { try { item.unmount() } catch { /* already unmounted */ } }
    wrapper = null
    document.body.innerHTML = ''
  })

  it.each(['success', 'failure'])('换班后旧快照%s不覆盖新班成绩或错误状态', async outcome => {
    const pending = deferred()
    await openBooks()
    mocks.snapshot.mockReturnValueOnce(pending.promise)
    await click('版本 1 ·')
    await choose(20)
    expect(wrapper.get('.grade-table-scroll').text()).toContain('二班学生')
    if (outcome === 'success') pending.resolve({ data: older })
    else pending.reject({ response: { data: { detail: { message: '一班旧请求失败' } } } })
    await flushPromises()
    expect(wrapper.get('.grade-table-scroll').text()).toContain('二班学生')
    expect(wrapper.text()).not.toContain('一班旧版本学生')
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  })

  it.each(['success', 'failure'])('自动汇总期间切班，旧班%s不覆盖新班成绩', async outcome => {
    const pending = deferred()
    mocks.read.mockImplementation((id, options) => {
      if (String(id) === '10') return options.include_draft ? pending.promise : Promise.resolve({ data: { ...draft, draft: null } })
      return Promise.resolve({ data: options.include_draft ? otherBook : { ...otherBook, draft: null } })
    })
    await openBooks()
    await choose(20)
    expect(wrapper.get('.grade-table-scroll').text()).toContain('二班学生')
    if (outcome === 'success') pending.resolve({ data: draft })
    else pending.reject(new Error('旧班汇总失败'))
    await flushPromises()
    expect(wrapper.get('.grade-table-scroll').text()).toContain('二班学生')
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  })

  it.each(['success', 'failure'])('两版本请求倒序%s只保留最后选择的版本', async outcome => {
    const first = deferred()
    await openBooks()
    mocks.snapshot.mockReturnValueOnce(first.promise)
    await click('版本 1 ·')
    await click('版本 2 ·')
    if (outcome === 'success') first.resolve({ data: older })
    else first.reject(new Error('old version failure'))
    await flushPromises()
    expect(wrapper.get('.grade-table-scroll').text()).toContain('一班新版本学生')
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  })

  it('历史请求途中返回草稿，旧响应不能重新打开历史版本', async () => {
    const pending = deferred()
    await openBooks()
    await click('版本 1 ·')
    mocks.snapshot.mockReturnValueOnce(pending.promise)
    await click('版本 2 ·')
    await click('返回当前草稿')
    pending.resolve({ data: newer })
    await flushPromises()
    expect(wrapper.text()).toContain('当前成绩草稿')
    expect(wrapper.get('.grade-table-scroll').text()).toContain('陈同学')
    expect(wrapper.text()).not.toContain('历史版本 2')
  })

  it('清空班级选择立即清理数据并作废旧快照', async () => {
    const pending = deferred()
    await openBooks()
    mocks.snapshot.mockReturnValueOnce(pending.promise)
    await click('版本 1 ·')
    await choose('')
    pending.resolve({ data: older })
    await flushPromises()
    expect(wrapper.find('.grade-table-scroll').exists()).toBe(false)
    expect(wrapper.find('.snapshot-list').exists()).toBe(false)
  })

  it.each(['offering', 'snapshot', 'draft', 'unmount'])('导出期间改变%s上下文，丢弃迟到下载', async change => {
    const pending = deferred()
    mocks.export.mockReturnValueOnce(pending.promise)
    await openBooks()
    await click('版本 1 ·')
    await openExportMenu(wrapper, 'csv')
    await nextTick()
    expect(mocks.export).toHaveBeenCalledWith('older-1', 'csv')
    if (change === 'offering') await choose(20)
    if (change === 'snapshot') await click('版本 2 ·')
    if (change === 'draft') await click('返回当前草稿')
    if (change === 'unmount') { wrapper.unmount(); wrapper = null }
    pending.resolve({ data: new Blob(['old grades']) })
    await flushPromises()
    expect(mocks.downloadBlob).not.toHaveBeenCalled()
  })

  it('当前快照导出使用点击时版本命名，换班后的旧错误不显示', async () => {
    const pending = deferred()
    const blob = new Blob(['version one'])
    mocks.export.mockResolvedValueOnce({ data: blob }).mockReturnValueOnce(pending.promise)
    await openBooks()
    await click('版本 1 ·')
    await openExportMenu(wrapper, 'csv'); await flushPromises()
    expect(mocks.downloadBlob).toHaveBeenCalledWith(blob, '课程成绩-版本1.csv')
    await openExportMenu(wrapper, 'csv'); await nextTick()
    await choose(20)
    pending.reject({ response: { data: { detail: { message: '旧导出失败' } } } })
    await flushPromises()
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  })

  it('卸载期间候选响应不继续加载成绩簿', async () => {
    const pending = deferred()
    mocks.offerings.mockReturnValueOnce(pending.promise)
    await openBooks()
    wrapper.unmount(); wrapper = null
    pending.resolve({ data: { items: [{ id: 10 }] } })
    await flushPromises()
    expect(mocks.read).not.toHaveBeenCalled()
  })

  it.each(['success', 'failure'])('换班后旧保存%s不刷新新班或写入错误提示', async outcome => {
    const pending = deferred()
    mocks.configure.mockReturnValueOnce(pending.promise)
    await openBooks()
    const form = configForm(wrapper)
    await form.trigger('submit'); await flushPromises()
    await choose(20)
    if (outcome === 'success') pending.resolve({})
    else pending.reject({ response: { data: { detail: { message: '一班保存失败' } } } })
    await flushPromises()
    expect(mocks.read).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).not.toContain('栏目与比例已保存')
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  })

  it('旧班发布完成不清空新班原因，旧finally不解除新班忙状态', async () => {
    const olderPublish = deferred(), newerPublish = deferred()
    mocks.publish.mockReturnValueOnce(olderPublish.promise).mockReturnValueOnce(newerPublish.promise)
    await openBooks()
    let form = publishForm(wrapper)
    await form.get('textarea').setValue('一班原因')
    await form.trigger('submit'); await flushPromises()
    await wrapper.get('.gb-confirm-publish').trigger('click'); await flushPromises()
    await choose(20)
    form = publishForm(wrapper)
    await form.get('textarea').setValue('二班原因')
    await form.trigger('submit'); await flushPromises()
    expect(wrapper.find('.gb-confirm-publish').element.disabled).toBe(false)
    await wrapper.get('.gb-confirm-publish').trigger('click'); await flushPromises()
    olderPublish.resolve({})
    await flushPromises()
    expect(form.get('textarea').element.value).toBe('二班原因')
    // 新班自己的发布仍在进行中：忙碌状态不能被旧班 finally 解除，预览确认按钮保持禁用。
    expect(wrapper.get('.gb-confirm-publish').element.disabled).toBe(true)
    newerPublish.resolve({})
    await flushPromises()
    expect(mocks.publish).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).toContain('成绩已发布，学生现在可查看本人版本。')
  })
})

describe('G02 分项录入抽屉', () => {
  const mixedConfig = [{ key: 'regular', title: '平时成绩', weight: '40', weight_mode: 'custom', columns: [
    { key: 'auto-ok', title: '作业一', weight: '25', source_kind: 'assignment', source_id: 5, selection: 'highest' },
    { key: 'auto-missing', title: '作业二', weight: '25', source_kind: 'assignment', source_id: 6, selection: 'highest' },
    { key: 'manual-new', title: '课堂表现', weight: '25', source_kind: 'manual', source_id: null, selection: 'highest' },
    { key: 'auto-pending', title: '小测', weight: '25', source_kind: 'exam', source_id: 7, selection: 'highest' },
  ] }, { key: 'labs', title: '实验成绩', weight: '60', weight_mode: 'equal', columns: [
    { key: 'lab', title: '实验报告', source_kind: 'manual', source_id: null, selection: 'highest' },
  ] }]
  const learner = {
    ...student, student_id: 9, student_no: '0009', student_name: '陈同学', final_score: null,
    categories: [{ key: 'regular', score: null, effective_weights: { 'auto-ok': '33.3333', 'auto-missing': '33.3333', 'manual-new': '33.3333', 'auto-pending': '0' } }, { key: 'labs', score: null }],
    cells: {
      'auto-ok': { state: 'scored', score: '23.33', entry_state: null, source: { kind: 'assignment', id: 5 } },
      'auto-missing': { state: 'scored', score: '0.00', entry_state: 'missing', entry_reason: '未提交', source: { kind: 'assignment', confirmed_missing: true } },
      'manual-new': { state: 'pending', score: null, entry_state: null, message: '人工成绩待录入' },
      'auto-pending': { state: 'pending', score: null, entry_state: null, source: null, message: '考试成绩尚未发布' },
      lab: { state: 'scored', score: '80.00', entry_state: 'scored', source: { kind: 'manual' } },
    },
  }
  const second = { ...learner, student_id: 10, student_no: '0010', student_name: '李同学', cells: {
    ...learner.cells,
    'manual-new': { state: 'scored', score: '85.00', entry_state: 'scored', source: { kind: 'manual' } },
    'auto-pending': { state: 'pending', score: null, entry_state: null, source: null, message: '考试成绩尚未发布' },
    lab: { state: 'pending', score: null, entry_state: null, message: '人工成绩待录入' },
  } }
  const book = { ...draft, config: mixedConfig, sources: [{ kind: 'assignment', id: 5, title: '作业一（正数求和）' }, { kind: 'assignment', id: 6, title: '作业二' }, { kind: 'exam', id: 7, title: '小测' }], draft: { rows: [learner, second], blockers: [], preview_hash: 'f'.repeat(64) } }

  beforeEach(() => {
    vi.resetAllMocks()
    mocks.user = { role: 'teacher', id: 7, real_name: '张老师' }
    mocks.route = { path: '/teacher/courses/98/manage', params: {}, query: {} }
    mocks.preflight.mockResolvedValue(null)
    mocks.offerings.mockResolvedValue({ data: { items: [{ id: 10, course_id: 98, course_title: '共享课程', class_name: '大数据合班', term_name: '秋季', read_only: false }] } })
    mocks.snapshots.mockResolvedValue({ data: { items: [] } })
    mocks.entries.mockResolvedValue({})
    mocks.read.mockResolvedValue({ data: book })
  })
  afterEach(() => {
    for (const wrapper of mounted.splice(0)) { try { wrapper.unmount() } catch { /* already unmounted */ } }
    document.body.innerHTML = ''
  })
  async function openDrawer(wrapper) {
    await wrapper.get('button[aria-label="编辑陈同学的分项成绩"]').trigger('click'); await nextTick()
    return drawer(wrapper)
  }

  it('默认展开问题项并定位首个异常，非问题项折叠；每项展示来源、折算依据、模式与总评影响', async () => {
    const wrapper = await open(book)
    const panel = await openDrawer(wrapper)
    expect(panel).not.toBeNull()
    expect(panel.get('.ta-drawer-head h2').text()).toBe('陈同学')
    expect(panel.text()).toContain('学号 0009')
    expect(panel.text()).toContain('仅修改草稿 r2')
    // 待处理：课堂表现（人工待录）、小测（来源未就绪）；作业二为已确认缺交、作业一自动取分、实验报告已录入。
    const pendingTab = panel.findAll('[role="tab"]').find(tab => tab.text().includes('待处理'))
    expect(pendingTab.attributes('aria-selected')).toBe('true')
    expect(pendingTab.text()).toContain('2')
    const allTab = panel.findAll('[role="tab"]').find(tab => tab.text().includes('全部'))
    expect(allTab.text()).toContain('5')
    expect(panel.find('[data-entry-key="manual-new"] .gb-entry-panel').exists()).toBe(true)
    expect(panel.find('[data-entry-key="auto-pending"] .gb-entry-panel').exists()).toBe(true)
    // 首个异常（课堂表现）被聚焦。
    expect(panel.find('[data-entry-key="manual-new"] [data-autofocus]').exists()).toBe(true)
    const facts = panel.get('[data-entry-key="manual-new"] .gb-entry-facts').text()
    expect(facts).toContain('来源')
    expect(facts).toContain('人工录入（教师直接填写百分制成绩）')
    expect(facts).toContain('折算依据')
    expect(facts).toContain('自定义比例：本栏目内占 33.3333%')
    expect(facts).toContain('栏目占总评 40%，折算到总评 13.3333%')
    expect(facts).toContain('当前模式')
    expect(facts).toContain('对总评影响')
    // 切到「全部」：非问题项默认折叠。
    await allTab.trigger('click'); await nextTick()
    const livePanel = drawer(wrapper)
    expect(livePanel.find('[data-entry-key="auto-ok"] .gb-entry-panel').exists()).toBe(false)
    expect(livePanel.find('[data-entry-key="auto-missing"] .gb-entry-panel').exists()).toBe(false)
    expect(livePanel.find('[data-entry-key="lab"] .gb-entry-panel').exists()).toBe(false)
    expect(livePanel.get('[data-entry-key="auto-ok"]').text()).toContain('自动取分 23.33 分')
    // 展开已折叠的自动分项，可看到来源任务与自动取分模式。
    await wrapper.get('[data-entry-key="auto-ok"] .gb-entry-row-head').trigger('click'); await nextTick()
    const autoFacts = wrapper.get('[data-entry-key="auto-ok"] .gb-entry-facts').text()
    expect(autoFacts).toContain('作业「作业一（正数求和）」 · 最高已发布分')
    expect(autoFacts).toContain('自动取分（跟随来源）')
    expect(autoFacts).toContain('按当前来源分数约占课程总评')
    await wrapper.get('[data-entry-key="auto-missing"] .gb-entry-row-head').trigger('click'); await nextTick()
    expect(wrapper.get('[data-entry-key="auto-missing"]').text()).toContain('确认缺交')
  })

  it('记 0、空值、免修与未安排清楚区分，提交 payload 语义互不混淆', async () => {
    const learnerWithUnassigned = { ...learner, student_id: 12, student_no: '0012', student_name: '未安排同学', cells: {
      ...learner.cells,
      'auto-ok': { state: 'not_assigned', score: null, entry_state: null, source: { kind: 'assignment', id: 5, assigned: false }, message: '未安排，不计入本栏权重' },
      'auto-missing': { state: 'scored', score: '0.00', entry_state: 'missing', entry_reason: '未提交', source: { kind: 'assignment', confirmed_missing: true } },
      'manual-new': { state: 'scored', score: '88.00', entry_state: 'scored', source: { kind: 'manual' } },
      'auto-pending': { state: 'scored', score: '88.00', entry_state: 'scored', source: { kind: 'manual' } },
      lab: { state: 'scored', score: '88.00', entry_state: 'scored', source: { kind: 'manual' } },
    } }
    const wrapper = await open({ ...book, draft: { ...book.draft, rows: [...book.draft.rows, learnerWithUnassigned] } })
    // 1) 人工项填 0：保存为实得 0 分，而不是空值。
    await openDrawer(wrapper)
    const manualRow = wrapper.get('[data-entry-key="manual-new"]')
    await manualRow.get('input[type="number"]').setValue('0')
    await clickButton(wrapper, '保存分项草稿')
    expect(mocks.entries).toHaveBeenLastCalledWith('10', { expected_revision: 2, entries: [{ student_id: 9, column_key: 'manual-new', state: 'scored', score: 0, reason: null }] })

    // 2) 空值/暂缓评分：不带分数，不写 0。
    mocks.entries.mockClear()
    await wrapper.get('button[aria-label="编辑陈同学的分项成绩"]').trigger('click'); await nextTick()
    const newRow = wrapper.get('[data-entry-key="manual-new"]')
    await newRow.get('select.gb-entry-state').setValue('pending')
    await nextTick()
    const pendingRow = wrapper.get('[data-entry-key="manual-new"]')
    expect(pendingRow.find('input[type="number"]').exists()).toBe(false)
    expect(pendingRow.text()).toContain('空值（待评分），不会写成 0 分')
    await clickButton(wrapper, '保存分项草稿')
    expect(mocks.entries).toHaveBeenLastCalledWith('10', { expected_revision: 2, entries: [{ student_id: 9, column_key: 'manual-new', state: 'pending', score: null, reason: null }] })

    // 3) 免修必须填写原因，且与确认缺交/0 分不同。
    mocks.entries.mockClear()
    await wrapper.get('button[aria-label="编辑陈同学的分项成绩"]').trigger('click'); await nextTick()
    await wrapper.findAll('.ta-drawer [role="tab"]').find(tab => tab.text().includes('全部')).trigger('click'); await nextTick()
    await wrapper.get('[data-entry-key="lab"] .gb-entry-row-head').trigger('click'); await nextTick()
    await wrapper.get('[data-entry-key="lab"] select.gb-entry-state').setValue('exempt'); await nextTick()
    const exemptNow = wrapper.get('[data-entry-key="lab"]')
    expect(exemptNow.text()).toContain('免修表示该项不计入本栏目')
    expect(findButton(wrapper, '保存分项草稿').element.disabled).toBe(true)
    expect(wrapper.get('.gb-entry-error').text()).toContain('免修需要填写原因')
    await wrapper.get('[data-entry-key="lab"] input[maxlength="500"]').setValue('已获免修认定')
    await clickButton(wrapper, '保存分项草稿')
    expect(mocks.entries).toHaveBeenLastCalledWith('10', { expected_revision: 2, entries: [{ student_id: 9, column_key: 'lab', state: 'exempt', score: null, reason: '已获免修认定' }] })

    // 4) 未安排项没有录入控件，只说明不计入权重。
    await wrapper.get('#gb-tab-sheet').trigger('click'); await nextTick()
    await wrapper.get('input[aria-label="搜索学生"]').setValue('未安排同学'); await nextTick()
    await wrapper.get('button[aria-label="编辑未安排同学的分项成绩"]').trigger('click'); await nextTick()
    const unassignedRow = wrapper.get('[data-entry-key="auto-ok"]')
    expect(unassignedRow.text()).toContain('未安排')
    expect(unassignedRow.text()).toContain('不计入本栏权重')
    expect(unassignedRow.find('select.gb-entry-state').exists()).toBe(false)
    expect(unassignedRow.find('input[type="number"]').exists()).toBe(false)
    expect(wrapper.findAll('.ta-drawer [role="tab"]').find(tab => tab.text().includes('待处理')).text()).toContain('0')
  })

  it('保存失败留在本人原位并保留输入；成功后才移向下一位', async () => {
    const wrapper = await open(book)
    await openDrawer(wrapper)
    await wrapper.get('[data-entry-key="manual-new"] input[type="number"]').setValue('77')
    mocks.entries.mockRejectedValueOnce({ response: { data: { detail: { code: 'GRADEBOOK_REVISION_CONFLICT', message: '成绩簿已被其他操作修改，请刷新后重试' } } } })
    await clickButton(wrapper, '保存并下一位')
    expect(wrapper.get('.ta-drawer-head h2').text()).toBe('陈同学')
    expect(wrapper.get('[data-entry-key="manual-new"] input[type="number"]').element.value).toBe('77')
    expect(wrapper.get('.gb-entry-error').text()).toContain('成绩簿已被其他操作修改')
    expect(wrapper.text()).toContain('待保存')
    // 重试成功后，才移到下一位待处理学生，并自动定位其首个异常。
    await clickButton(wrapper, '保存并下一位')
    expect(wrapper.get('.ta-drawer-head h2').text()).toBe('李同学')
    const nextPending = wrapper.find('[data-entry-key="auto-pending"]')
    expect(nextPending.find('.gb-entry-panel').exists()).toBe(true)
    expect(nextPending.find('[data-autofocus]').exists()).toBe(true)
  })

  it('只改备注时只提交本人该项且不改变原始分数，不写入其他学生', async () => {
    const wrapper = await open(book)
    await openDrawer(wrapper)
    await wrapper.findAll('.ta-drawer [role="tab"]').find(tab => tab.text().includes('全部')).trigger('click'); await nextTick()
    await wrapper.get('[data-entry-key="lab"] .gb-entry-row-head').trigger('click'); await nextTick()
    await wrapper.get('[data-entry-key="lab"] input[maxlength="500"]').setValue('补充实验说明，仅改备注')
    await clickButton(wrapper, '保存分项草稿')
    expect(mocks.entries).toHaveBeenCalledWith('10', { expected_revision: 2, entries: [
      { student_id: 9, column_key: 'lab', state: 'scored', score: 80, reason: '补充实验说明，仅改备注' },
    ] })
  })

  it('切学生未存先确认；草稿按学生隔离保存并恢复，放弃后不泄漏给其他学生', async () => {
    const wrapper = await open(book)
    await openDrawer(wrapper)
    await wrapper.get('[data-entry-key="manual-new"] input[type="number"]').setValue('91')
    // 切换学生：未存确认，不写入对方，也不丢失本人草稿。
    await chooseOption(wrapper, '切换录入学生', '李同学')
    expect(wrapper.text()).toContain('当前有 1 项修改尚未保存')
    expect(wrapper.get('.ta-drawer-head h2').text()).toBe('陈同学')
    await clickButton(wrapper, '保留草稿并切换')
    expect(wrapper.get('.ta-drawer-head h2').text()).toBe('李同学')
    await wrapper.findAll('.ta-drawer [role="tab"]').find(tab => tab.text().includes('全部')).trigger('click'); await nextTick()
    await wrapper.get('[data-entry-key="manual-new"] .gb-entry-row-head').trigger('click'); await nextTick()
    expect(wrapper.get('[data-entry-key="manual-new"] input[type="number"]').element.value).toBe('85.00')
    expect(wrapper.get('[data-entry-key="auto-ok"]').text()).toContain('自动取分 23.33 分')
    // 切回陈同学：仅恢复陈同学自己的草稿。
    await chooseOption(wrapper, '切换录入学生', '陈同学')
    expect(wrapper.get('.ta-drawer-head h2').text()).toBe('陈同学')
    expect(wrapper.get('[data-entry-key="manual-new"] input[type="number"]').element.value).toBe('91')
    expect(wrapper.text()).toContain('待保存')
    // 放弃未存修改后关闭，重新打开恢复为服务端值。
    await clickButton(wrapper, '取消')
    await clickButton(wrapper, '放弃修改')
    expect(drawer(wrapper)).toBeNull()
    await wrapper.get('button[aria-label="编辑陈同学的分项成绩"]').trigger('click'); await nextTick()
    // 人工项默认被视为 scored（空输入），此时显示原有服务端值（为空）。
    expect(wrapper.get('[data-entry-key="manual-new"] input[type="number"]').element.value).toBe('')
  })

  it('离开路由守卫检查未保存计分设置与分项草稿，可留页或确认放弃', async () => {
    const wrapper = await open(book)
    expect(typeof mocks.leaveGuard).toBe('function')
    let next = vi.fn()
    mocks.leaveGuard({ path: '/teacher' }, {}, next)
    expect(next).toHaveBeenCalledWith()
    expect(wrapper.text()).not.toContain('离开成绩簿？')
    // 进入计分设置制造未保存修改。
    await wrapper.get('#gb-tab-config').trigger('click'); await nextTick()
    await wrapper.get('.category-editor .category-heading input').setValue('未保存的栏目名')
    next = vi.fn()
    mocks.leaveGuard({ path: '/teacher' }, {}, next)
    await nextTick()
    expect(next).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('离开成绩簿？')
    expect(wrapper.text()).toContain('计分设置中尚未保存的栏目、比例和来源修改')
    await clickButton(wrapper, '继续编辑')
    expect(next).toHaveBeenCalledWith(false)
    // 同一路由内切页签也会卸载成绩簿视图：路由更新守卫同样需要确认。
    const updateNext = vi.fn()
    mocks.updateGuard({ path: mocks.route.path, query: { tab: 'materials' } }, { path: mocks.route.path, query: { tab: 'grades' } }, updateNext)
    await nextTick()
    expect(updateNext).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('离开成绩簿？')
    await clickButton(wrapper, '继续编辑')
    expect(updateNext).toHaveBeenCalledWith(false)
    // 返回成绩明细并打开录入抽屉制造草稿；路由离开时提示分项草稿。
    await wrapper.get('#gb-tab-sheet').trigger('click'); await nextTick()
    await clickButton(wrapper, '放弃修改')
    await wrapper.get('button[aria-label="编辑陈同学的分项成绩"]').trigger('click'); await nextTick()
    await wrapper.get('[data-entry-key="manual-new"] input[type="number"]').setValue('66')
    next = vi.fn()
    mocks.leaveGuard({ path: '/teacher' }, {}, next)
    await nextTick()
    expect(wrapper.text()).toContain('分项录入抽屉中尚未保存的分项草稿')
    await clickButton(wrapper, '放弃并离开')
    expect(next).toHaveBeenCalledWith()
  })

  it('P2-29：切换至无草稿学生后，离开守卫仍检测并提示前一名学生的未保存分项草稿', async () => {
    const secondLearner = {
      ...learner,
      student_id: 10,
      student_no: '0010',
      student_name: '林同学',
    }
    const twoStudentBook = {
      ...book,
      draft: {
        ...book.draft,
        rows: [learner, secondLearner],
      },
    }
    const wrapper = await open(twoStudentBook)
    await wrapper.get('button[aria-label="编辑陈同学的分项成绩"]').trigger('click'); await nextTick()
    await wrapper.get('[data-entry-key="manual-new"] input[type="number"]').setValue('77')
    await nextTick()
    // 切到没有草稿的林同学（当前 entryDirty 变为 false，但 entryDrafts.size === 1）
    const switcher = wrapper.find('.ge-drawer select, [data-testid="entry-student-select"]')
    if (switcher.exists()) {
      await switcher.setValue('10')
    } else {
      await wrapper.get('button[aria-label="编辑林同学的分项成绩"]').trigger('click')
    }
    await nextTick()

    const next = vi.fn()
    mocks.leaveGuard({ path: '/teacher' }, {}, next)
    await nextTick()
    expect(next).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('离开成绩簿？')
    expect(wrapper.text()).toContain('陈同学')
    await clickButton(wrapper, '放弃并离开')
    expect(next).toHaveBeenCalledWith()
  })
})
