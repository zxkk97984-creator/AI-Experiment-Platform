import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import GradebookView from '../GradebookView.vue'

const mocks = vi.hoisted(() => ({ offerings: vi.fn(), read: vi.fn(), configure: vi.fn(), entries: vi.fn(), adjustment: vi.fn(), publish: vi.fn(), archive: vi.fn(), snapshots: vi.fn(), snapshot: vi.fn(), export: vi.fn(), downloadBlob: vi.fn(), routerReplace: vi.fn(), user: { role: 'teacher' },
  route: { path: '/teacher/courses/98/manage', params: {}, query: {} } }))
vi.mock('../../api/gradebook.js', () => ({ gradebookAPI: mocks }))
vi.mock('../../stores/auth.js', () => ({ useAuthStore: () => ({ user: mocks.user }) }))
vi.mock('vue-router', () => ({ useRoute: () => mocks.route, useRouter: () => ({ replace: mocks.routerReplace }) }))
vi.mock('../../api/accountManagement.js', async (original) => ({ ...await original(), downloadBlob: mocks.downloadBlob }))

const config = [['regular', '平时成绩', '30'], ['labs', '实验成绩', '40'], ['exam', '考核成绩', '30']].map(([key, title, weight]) => ({ key, title, weight, columns: [{ key: `${key}-main`, title, weight: '100', source_kind: 'manual', source_id: null, selection: 'highest' }] }))
const student = { student_id: 9, student_no: '0009', student_name: '陈同学', cells: Object.fromEntries(config.map(category => [category.columns[0].key, { state: 'scored', score: '80.00', source: { kind: 'manual' } }])), calculated_score: '80.00', final_score: '80.00', adjustment: null }
const published = { id: 'snapshot-1', revision: 3, kind: 'published', payload: { config, rows: [student], book_revision: 3 } }
const draft = { offering_id: 10, revision: 2, read_only: false, config, sources: [], draft: { rows: [student], blockers: [], preview_hash: 'a'.repeat(64) }, snapshot: published }
const stubs = { AppLayout: { template: '<div><slot /></div>' } }

async function open(data = draft) {
  mocks.read.mockResolvedValue({ data })
  const wrapper = mount(GradebookView, { global: { stubs } })
  await flushPromises()
  return wrapper
}

describe('班级课程成绩簿', () => {
  beforeEach(() => {
    vi.resetAllMocks(); mocks.user.role = 'teacher'
    mocks.offerings.mockResolvedValue({ data: { items: [{ id: 10, course_title: '共享课程', class_name: '授课一班', term_name: '秋季', read_only: false }] } })
    mocks.snapshots.mockResolvedValue({ data: { items: [] } })
    mocks.configure.mockResolvedValue({}); mocks.entries.mockResolvedValue({})
  })

  it('调分切换学生重新填入该生分数，不携带上一位学生的未提交原因', async () => {
    const other = { ...student, student_id: 10, student_no: '0010', student_name: '李同学',
      final_score: '0.00', adjustment: { score: '0.00', reason: '上次调分记录' } }
    const wrapper = await open({ ...draft, draft: { ...draft.draft, rows: [student, other] } })
    await wrapper.get('button[aria-label="调整陈同学的总成绩"]').trigger('click')
    const form = wrapper.get('.gb-adjust-form')
    const score = form.get('input[type="number"]')
    const reason = form.get('input[maxlength="500"]')
    await score.setValue('91.25')
    await reason.setValue('陈同学的加分依据')
    await form.get('select').setValue('9')
    expect(score.element.value).toBe('91.25')
    expect(reason.element.value).toBe('陈同学的加分依据')
    await form.get('select').setValue('10')
    expect(score.element.value).toBe('0.00')
    expect(reason.element.value).toBe('')
    expect(form.get('button[type="submit"]').element.disabled).toBe(true)
    expect(form.get('button.btn-danger').element.disabled).toBe(true)
    await reason.setValue('李同学的复核说明')
    await form.get('select').setValue('')
    expect(score.element.value).toBe('')
    expect(reason.element.value).toBe('')
    await form.get('select').setValue('9')
    expect(score.element.value).toBe('80.00')
    expect(mocks.adjustment).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('教师成绩表按八列展示，下拉只切换一级栏目汇总', async () => {
    const mixed = [{ key: 'regular', title: '平时成绩', weight: '50', columns: [
      { key: 'a', title: '作业一', source_kind: 'manual' },
      { key: 'b', title: '作业二', source_kind: 'manual' },
    ] }, { key: 'labs', title: '实验成绩', weight: '50', columns: [
      { key: 'labs-main', title: '实验成绩', source_kind: 'manual' },
    ] }]
    const learner = { ...student, final_score: '0.00', last_updated_at: '2026-10-25T14:32:00Z',
      categories: [{ key: 'regular', score: '75.00', weighted_points: '37.50' }, { key: 'labs', score: '0.00' }],
      cells: { a: { state: 'scored', score: '50.00' }, b: { state: 'scored', score: '100.00' },
        'labs-main': { state: 'scored', score: '0.00' } } }
    const wrapper = await open({ ...draft, config: mixed, draft: { rows: [learner], blockers: [], preview_hash: 'a'.repeat(64) } })
    const table = wrapper.get('.grade-table-scroll table')
    expect(table.findAll('thead th')).toHaveLength(8)
    expect(table.findAll('tbody tr td')).toHaveLength(8)
    expect(table.text()).toContain('0009')
    expect(table.get('.gb-overall-cell').text()).toContain('0.00')
    expect(table.get('.gb-score-cell').text()).toContain('75.00')
    expect(table.get('tbody .gb-state-cell').text()).toContain('已就绪')
    const picker = table.get('select[aria-label="切换显示成绩"]')
    expect(picker.findAll('option').map(option => option.text())).toEqual(['平时成绩', '实验成绩'])
    await picker.setValue('category:labs')
    expect(table.get('.gb-score-cell').text()).toContain('0.00')
    expect(table.get('.gb-overall-cell').text()).toContain('0.00')
    expect(table.get('tbody .gb-state-cell').text()).toContain('已就绪')
    wrapper.unmount()
  })

  it('全局阻塞或无总分时不能误显示为已就绪', async () => {
    const wrapper = await open({ ...draft, draft: { rows: [{ ...student, final_score: null }],
      blockers: [{ column: 'regular-main', code: 'UNALLOCATED_WEIGHTS' }], preview_hash: 'a'.repeat(64) } })
    expect(wrapper.get('tbody .gb-state-cell').text()).toContain('需处理')
    wrapper.unmount()
  })

  it('按当前一级栏目筛选问题，点击栏目待处理定位首个相关分项', async () => {
    const mixed = [{ key: 'regular', title: '平时成绩', weight: '50', columns: [
      { key: 'a', title: '作业一', source_kind: 'manual' },
      { key: 'b', title: '作业二', source_kind: 'manual' },
    ] }, { key: 'labs', title: '实验成绩', weight: '50', columns: [
      { key: 'lab', title: '实验一', source_kind: 'manual' },
    ] }]
    const learner = { ...student, final_score: null, categories: [{ key: 'regular', score: null }, { key: 'labs', score: '90.00' }], cells: {
      a: { state: 'scored', score: '80.00' }, b: { state: 'pending', score: null, message: '人工成绩待录入' },
      lab: { state: 'scored', score: '90.00' },
    } }
    const wrapper = await open({ ...draft, config: mixed, draft: { rows: [learner], blockers: [], preview_hash: 'a'.repeat(64) } })
    const table = wrapper.get('.grade-table-scroll table')
    expect(table.get('tbody .gb-state-cell').text()).toContain('待处理 · 1 项')
    const chip = wrapper.findAll('.filter-chip').find(item => item.text().includes('人工待录入'))
    expect(chip.text()).toContain('1')
    await chip.trigger('click')
    await table.get('select[aria-label="切换显示成绩"]').setValue('category:labs')
    expect(table.get('.gb-score-cell').text()).toContain('90.00')
    expect(wrapper.findAll('.filter-chip').some(item => item.text().includes('人工待录入'))).toBe(false)
    expect(table.get('tbody .gb-state-cell').text()).toContain('待处理 · 1 项')
    expect(mocks.entries).not.toHaveBeenCalled()
    await table.get('select[aria-label="切换显示成绩"]').setValue('category:regular')
    await table.get('.gb-score-button').trigger('click')
    expect(wrapper.findComponent({ name: 'GradebookEntryDrawer' }).props('focusKey')).toBe('b')
    wrapper.unmount()
  })

  it('旧的只读快照缺少更新时间时显示空值而不出现写操作', async () => {
    const wrapper = await open({ ...draft, read_only: true, draft: null })
    const row = wrapper.get('.grade-table-scroll tbody tr')
    expect(row.findAll('td')).toHaveLength(8)
    expect(row.get('.gb-time-cell').text()).toBe('—')
    expect(row.get('.gb-state-cell').text()).toBe('已发布')
    expect(row.get('.gb-action-cell').text()).toBe('—')
    wrapper.unmount()
  })

  it('查看历史快照时不混入当前草稿的阻塞原因', async () => {
    mocks.snapshots.mockResolvedValue({ data: { items: [published] } })
    mocks.snapshot.mockResolvedValue({ data: published })
    const wrapper = await open({ ...draft, draft: { ...draft.draft,
      blockers: [{ student_id: student.student_id, message: '仅当前草稿的阻塞原因' }] } })
    expect(wrapper.get('tbody .gb-state-cell').attributes('title')).toContain('仅当前草稿的阻塞原因')
    await wrapper.get('.snapshot-button').trigger('click'); await flushPromises()
    expect(wrapper.get('tbody .gb-state-cell').text()).toBe('已发布')
    expect(wrapper.get('tbody .gb-state-cell').attributes('title')).not.toContain('仅当前草稿的阻塞原因')
    wrapper.unmount()
  })

  it('默认两级30/40/30配置保存时携带当前修订，出现冲突不会覆盖表单', async () => {
    const wrapper = await open({ ...draft, revision: 0, draft: null, snapshot: null })
    expect(wrapper.text()).toContain('一级比例合计 100%')
    const form = wrapper.findAll('form').find(item => item.text().includes('保存栏目与比例'))
    mocks.configure.mockRejectedValue({ response: { data: { detail: { message: '成绩簿已被其他操作修改，请刷新后重试' } } } })
    await form.trigger('submit'); await flushPromises()
    expect(mocks.configure).toHaveBeenCalledWith('10', { expected_revision: 0, categories: config })
    expect(wrapper.get('[role="alert"]').text()).toContain('已被其他操作修改')
    expect(mocks.read).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it.each(['teacher', 'admin'])('%s 进入成绩页后后台汇总成绩并显示表格', async role => {
    mocks.user.role = role
    const light = { ...draft, draft: null }
    let resolvePreview
    mocks.read.mockResolvedValueOnce({ data: light }).mockReturnValueOnce(new Promise(resolve => { resolvePreview = resolve }))
    const wrapper = mount(GradebookView, { global: { stubs } })
    await flushPromises()
    expect(mocks.read).toHaveBeenNthCalledWith(1, '10', { include_draft: false })
    expect(mocks.read).toHaveBeenNthCalledWith(2, '10', { include_draft: true })
    expect(wrapper.find('.gb-skeleton-row').exists()).toBe(true)
    const disabled = wrapper.findAll('button').find(item => item.text() === '发布新成绩版本')
    expect(disabled.element.disabled).toBe(true)
    expect(wrapper.text()).toContain('正在汇总成绩')
    expect(wrapper.get('.metric-strip').text()).toContain('—待处理项')

    resolvePreview({ data: draft }); await flushPromises()
    expect(wrapper.get('.grade-table-scroll').text()).toContain('陈同学')
    const enabled = wrapper.findAll('button').find(item => item.text() === '发布新成绩版本')
    expect(enabled.element.disabled).toBe(false)
    expect(wrapper.text()).toContain('发布课程成绩')
    expect(wrapper.text()).not.toContain('按需加载')
    wrapper.unmount()
  })

  it('输入框把权重字符串转成数字但值未变化时不算未保存', async () => {
    const wrapper = await open()
    const weight = wrapper.get('.category-heading input[type="number"]')
    expect(weight.element.value).toBe('30')
    await weight.setValue('30')
    expect(wrapper.text()).not.toContain('栏目与比例有未保存的修改')
    expect(wrapper.findAll('button').find(item => item.text() === '发布新成绩版本').element.disabled).toBe(false)
    wrapper.unmount()
  })

  it('后台汇总完成时保留尚未保存的栏目编辑', async () => {
    let resolvePreview
    mocks.read.mockResolvedValueOnce({ data: { ...draft, draft: null } })
      .mockReturnValueOnce(new Promise(resolve => { resolvePreview = resolve }))
    const wrapper = mount(GradebookView, { global: { stubs } })
    await flushPromises()
    const input = wrapper.get('.category-heading input')
    await input.setValue('还未保存的栏目名称')
    resolvePreview({ data: draft }); await flushPromises()
    expect(input.element.value).toBe('还未保存的栏目名称')
    expect(wrapper.get('.grade-table-scroll').text()).toContain('陈同学')
    expect(wrapper.text()).toContain('栏目与比例有未保存的修改')
    expect(wrapper.findAll('button').find(item => item.text() === '发布新成绩版本').element.disabled).toBe(true)
    wrapper.unmount()
  })

  it('班级没有学生时说明原因并禁止发布', async () => {
    const wrapper = await open({ ...draft, draft: { ...draft.draft, rows: [] } })
    expect(wrapper.text()).toContain('班级暂无学生')
    expect(wrapper.findAll('button').find(item => item.text() === '发布新成绩版本').element.disabled).toBe(true)
    wrapper.unmount()
  })

  it('已归档班级不自动计算草稿，但仍可归档已发布成绩', async () => {
    const wrapper = await open({ ...draft, read_only: true, draft: null })
    expect(mocks.read).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('归档已发布成绩')
    expect(wrapper.findAll('button').some(item => item.text() === '发布新成绩版本')).toBe(false)
    wrapper.unmount()
  })

  it('后台汇总失败后允许重试，不把未知待处理数显示为零', async () => {
    mocks.read.mockResolvedValueOnce({ data: { ...draft, draft: null } })
      .mockRejectedValueOnce({ response: { data: { detail: { message: '汇总失败' } } } })
      .mockResolvedValueOnce({ data: draft })
    const wrapper = mount(GradebookView, { global: { stubs } })
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('汇总失败')
    expect(wrapper.get('.metric-strip').text()).toContain('—待处理项')
    await wrapper.findAll('button').find(item => item.text() === '重试成绩预览').trigger('click')
    await flushPromises()
    expect(wrapper.get('.grade-table-scroll').text()).toContain('陈同学')
    wrapper.unmount()
  })

  it('自动汇总期间其他人修改了成绩册时保留本地编辑并要求刷新', async () => {
    let resolvePreview
    mocks.read.mockResolvedValueOnce({ data: { ...draft, draft: null } })
      .mockReturnValueOnce(new Promise(resolve => { resolvePreview = resolve }))
    const wrapper = mount(GradebookView, { global: { stubs } })
    await flushPromises()
    const input = wrapper.get('.category-heading input')
    await input.setValue('尚未保存')
    resolvePreview({ data: { ...draft, revision: 3 } }); await flushPromises()
    expect(input.element.value).toBe('尚未保存')
    expect(wrapper.get('[role="alert"]').text()).toContain('请刷新成绩状态并重新核对栏目')
    expect(wrapper.find('.grade-table-scroll').exists()).toBe(false)
    wrapper.unmount()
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
    wrapper.unmount()
  })

  it('课程内只显示当前课程班级，同名课程不能混入或默认选中', async () => {
    mocks.offerings.mockResolvedValue({ data: { items: [
      { id: 20, course_id: 2, course_title: '共享课程', class_name: '其他课程班级' },
      { id: 10, course_id: 1, course_title: '共享课程', class_name: '本课程班级' },
    ] } })
    mocks.read.mockResolvedValue({ data: draft })
    const wrapper = mount(GradebookView, { props: { courseId: '1' }, global: { stubs } })
    await flushPromises()
    expect(mocks.read).toHaveBeenCalledWith('10', { include_draft: false })
    expect(wrapper.get('.offering-picker').text()).toContain('本课程班级')
    expect(wrapper.text()).not.toContain('其他课程班级')
    wrapper.unmount()
  })

  it('当前课程无班级时显示空态，不加载其他课程成绩', async () => {
    mocks.offerings.mockResolvedValue({ data: { items: [{ id: 20, course_id: 2 }] } })
    const wrapper = mount(GradebookView, { props: { courseId: '1' }, global: { stubs } })
    await flushPromises()
    expect(wrapper.text()).toContain('当前课程暂无可访问的授课班级')
    expect(mocks.read).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('分项录入使用当前班学生和栏目，携带修订后保存草稿', async () => {
    const wrapper = await open()
    await wrapper.get('button[aria-label="编辑陈同学的分项成绩"]').trigger('click')
    const form = wrapper.findAll('form').find(item => item.text().includes('保存分项草稿'))
    await form.find('input[type="number"]').setValue('75.5')
    await form.trigger('submit'); await flushPromises()
    const request = mocks.entries.mock.calls[0]
    expect(request[0]).toBe('10')
    expect(request[1].expected_revision).toBe(2)
    expect(request[1].entries[0]).toMatchObject({ student_id: 9, column_key: 'regular-main', state: 'scored', score: 75.5 })
    expect(wrapper.text()).toContain('官方成绩版本保持不变')
    wrapper.unmount()
  })

  it('有缺交待确认或待评分时禁用发布，仍显示具体处理说明', async () => {
    const wrapper = await open({ ...draft, draft: { rows: [student], blockers: [{ student_id: 9, column: 'regular-main', message: '待评分' }] } })
    const button = wrapper.findAll('button').find(item => item.text() === '发布新成绩版本')
    expect(button.element.disabled).toBe(true)
    expect(wrapper.text()).toContain('确认缺交会将未提交部分记 0 分')
    expect(mocks.publish).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('学生仅看到已发布本人快照和导出，没有权重、录入或调分入口', async () => {
    mocks.user.role = 'student'
    const wrapper = await open({ offering_id: 10, snapshot: published })
    expect(wrapper.text()).toContain('我的已发布成绩')
    expect(wrapper.text()).toContain('仅显示和导出你的成绩')
    expect(wrapper.find('form').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('总成绩调分')
    mocks.export.mockResolvedValue({ data: new Blob(['csv']) })
    await wrapper.findAll('button').find(item => item.text() === '下载 CSV').trigger('click')
    await flushPromises()
    expect(mocks.export).toHaveBeenCalledWith('snapshot-1', 'csv')
    expect(mocks.downloadBlob).toHaveBeenCalledOnce()
    wrapper.unmount()
  })

  it('发布提交审核过的来源摘要，来源变化后保留原因并允许刷新重新审核', async () => {
    const wrapper = await open()
    const form = wrapper.findAll('form').find(item => item.text().includes('发布新成绩版本'))
    await form.get('input').setValue('Reviewed semester result')
    mocks.publish.mockRejectedValue({ response: { data: { detail: { message: '学生名单或来源成绩已变化，请刷新草稿并重新审核' } } } })
    await form.trigger('submit'); await flushPromises()
    expect(mocks.publish).toHaveBeenCalledWith('10', { expected_revision: 2, expected_preview_hash: 'a'.repeat(64), reason: 'Reviewed semester result' })
    expect(form.get('input').element.value).toBe('Reviewed semester result')
    expect(wrapper.get('[role="alert"]').text()).toContain('来源成绩已变化')
    expect(wrapper.findAll('button').some(item => item.text() === '刷新成绩状态')).toBe(true)
    wrapper.unmount()
  })

  it('保存栏目成功但刷新失败时只显示错误横幅', async () => {
    const wrapper = await open()
    mocks.read.mockRejectedValueOnce({ response: { data: { detail: { message: '刷新成绩状态失败' } } } })
    const form = wrapper.findAll('form').find(item => item.text().includes('保存栏目与比例'))
    await form.trigger('submit'); await flushPromises()
    expect(mocks.configure).toHaveBeenCalledTimes(1)
    expect(wrapper.get('[role="alert"]').text()).toContain('刷新成绩状态失败')
    expect(wrapper.find('.gb-banner--success').exists()).toBe(false)
    wrapper.unmount()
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
    await wrapper.get('button[aria-label="编辑陈同学的分项成绩"]').trigger('click')
    const form = wrapper.findAll('form').find(item => item.text().includes('保存分项草稿'))
    expect(form.get('[data-entry-key="exam-b"] .ds-select-native').element.value).toBe('auto')
    await form.find('input[type="number"]').setValue('90')
    await form.trigger('submit'); await flushPromises()
    expect(mocks.entries.mock.calls[0][1].entries).toEqual([
      { student_id: 9, column_key: 'manual-a', state: 'scored', score: 90, reason: null },
    ])
    wrapper.unmount()
  })

  it('按问题筛选只保留存在该问题的学生', async () => {
    const scoredStudent = { ...student, student_name: '陈同学' }
    const pendingStudent = { ...student, student_id: 11, student_no: '0011', student_name: '李同学', cells: {
      ...student.cells,
      'regular-main': { state: 'pending', score: null, entry_state: null, message: '教师标记为待评分' },
    } }
    const wrapper = await open({ ...draft, draft: { rows: [scoredStudent, pendingStudent], blockers: [], preview_hash: 'a'.repeat(64) } })
    const manualChip = wrapper.findAll('.filter-chip').find(item => item.text().includes('人工待录入'))
    expect(manualChip.text()).toContain('1')
    await manualChip.trigger('click')
    expect(wrapper.get('.grade-table-scroll').text()).toContain('李同学')
    expect(wrapper.get('.grade-table-scroll').text()).not.toContain('陈同学')
    wrapper.unmount()
  })

  it('归档班级显示已发布成绩但没有录入入口', async () => {
    const wrapper = await open({ ...draft, read_only: true, draft: null })
    expect(wrapper.get('.grade-table-scroll').text()).toContain('陈同学')
    expect(wrapper.find('button[aria-label="编辑陈同学的分项成绩"]').exists()).toBe(false)
    expect(wrapper.find('button[aria-label="调整陈同学的总成绩"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('切换班级同步 offering_id 到地址栏', async () => {
    mocks.offerings.mockResolvedValue({ data: { items: [10, 20].map(id => ({
      id, course_title: '共享课程', class_name: `${id}班`, term_name: '秋季', read_only: false,
    })) } })
    const wrapper = await open()
    mocks.routerReplace.mockClear()
    await wrapper.get('.offering-picker select').setValue('20'); await flushPromises()
    expect(mocks.routerReplace).toHaveBeenCalledWith({ path: '/teacher/courses/98/manage', query: { offering_id: '20' } })
    wrapper.unmount()
  })

  it('确认切换班级后清空本班发布、归档和恢复模板的原因，取消切换则保留', async () => {
    mocks.offerings.mockResolvedValue({ data: { items: [10, 20].map(id => ({
      id, course_title: '共享课程', class_name: `${id}班`, term_name: '秋季', read_only: false,
    })) } })
    const wrapper = await open()
    const reasons = () => wrapper.findAll('.gb-publish-form input, .gb-restore-controls input')
    const notes = ['一班模板说明', '一班发布说明', '一班归档说明']
    expect(reasons()).toHaveLength(notes.length)
    for (const [index, input] of reasons().entries()) await input.setValue(notes[index])
    await wrapper.get('.category-heading input').setValue('尚未保存的栏目')
    const picker = wrapper.get('.offering-picker select')
    await picker.setValue('20')
    await wrapper.findAll('button').find(item => item.text() === '留在本班').trigger('click')
    await flushPromises()
    expect(reasons().map(input => input.element.value)).toEqual(notes)
    await picker.setValue('20')
    await wrapper.findAll('button').find(item => item.text() === '放弃并切换').trigger('click')
    await flushPromises()
    expect(mocks.read).toHaveBeenLastCalledWith('20', { include_draft: false })
    expect(reasons().map(input => input.element.value)).toEqual(['', '', ''])
    expect(wrapper.get('.gb-archive button').element.disabled).toBe(true)
    expect(wrapper.get('.gb-restore button').element.disabled).toBe(true)
    wrapper.unmount()
  })

  it('计分设置有未保存修改时切换班级需要确认，取消后留在本班', async () => {
    mocks.offerings.mockResolvedValue({ data: { items: [10, 20].map(id => ({
      id, course_title: '共享课程', class_name: `${id}班`, term_name: '秋季', read_only: false,
    })) } })
    const wrapper = await open()
    const reads = mocks.read.mock.calls.length
    await wrapper.get('.category-heading input').setValue('尚未保存的栏目')
    await wrapper.get('.offering-picker select').setValue('20'); await flushPromises()
    expect(wrapper.text()).toContain('切换班级前保存计分设置？')
    await wrapper.findAll('button').find(item => item.text() === '留在本班').trigger('click')
    await flushPromises()
    expect(mocks.read.mock.calls.length).toBe(reads)
    expect(wrapper.get('.category-heading input').element.value).toBe('尚未保存的栏目')
    wrapper.unmount()
  })

  it('保存分项后可继续处理下一位待处理学生', async () => {
    const pendingCells = Object.fromEntries(config.map(category => [category.columns[0].key, {
      state: 'pending', score: null, source: null, message: '人工成绩待录入',
    }]))
    const second = { ...student, student_id: 11, student_no: '0011', student_name: '李同学', cells: pendingCells, final_score: null, calculated_score: null }
    const wrapper = await open({ ...draft, draft: { rows: [student, second], blockers: [], preview_hash: 'a'.repeat(64) } })
    await wrapper.get('button[aria-label="编辑陈同学的分项成绩"]').trigger('click')
    const form = wrapper.findAll('form').find(item => item.text().includes('保存分项草稿'))
    await form.find('input[type="number"]').setValue('75')
    await form.findAll('button').find(item => item.text() === '保存并下一位').trigger('click')
    await flushPromises()
    expect(wrapper.get('.gb-entry-drawer h2').text()).toBe('李同学')
    wrapper.unmount()
  })

  it('录入抽屉取消时先确认是否放弃未保存修改', async () => {
    const wrapper = await open()
    await wrapper.get('button[aria-label="编辑陈同学的分项成绩"]').trigger('click')
    const form = wrapper.findAll('form').find(item => item.text().includes('保存分项草稿'))
    await form.find('input[type="number"]').setValue('90')
    await form.findAll('button').find(item => item.text() === '取消').trigger('click')
    expect(wrapper.text()).toContain('确定放弃并关闭')
    expect(wrapper.text()).toContain('放弃修改')
    wrapper.unmount()
  })

  it('发布成功但刷新失败时保留发布原因', async () => {
    const wrapper = await open()
    mocks.publish.mockResolvedValue({})
    let form = wrapper.findAll('form').find(item => item.text().includes('发布新成绩版本'))
    await form.get('input').setValue('Reviewed semester result')
    mocks.read.mockRejectedValueOnce({ response: { data: { detail: { message: '刷新成绩状态失败' } } } })
    await form.trigger('submit'); await flushPromises()
    expect(wrapper.find('.gb-banner--success').exists()).toBe(false)
    expect(wrapper.get('[role="alert"]').text()).toContain('刷新成绩状态失败')
    mocks.read.mockResolvedValueOnce({ data: draft })
    await wrapper.findAll('button').find(item => item.text() === '刷新成绩状态').trigger('click')
    await flushPromises()
    form = wrapper.findAll('form').find(item => item.text().includes('发布新成绩版本'))
    expect(form.get('input').element.value).toBe('Reviewed semester result')
    wrapper.unmount()
  })
})

describe('成绩簿快照与导出上下文', () => {
  let wrapper
  const otherStudent = { ...student, student_id: 19, student_name: '二班学生' }
  const older = { ...published, id: 'older-1', revision: 1,
    payload: { config, rows: [{ ...student, student_name: '一班旧版本学生' }] } }
  const newer = { ...published, id: 'newer-1', revision: 2,
    payload: { config, rows: [{ ...student, student_name: '一班新版本学生' }] } }
  const otherBook = { ...draft, offering_id: 20, draft: { ...draft.draft, rows: [otherStudent] },
    snapshot: { ...published, id: 'other-20', revision: 8, payload: { config, rows: [otherStudent] } } }
  function deferred() {
    let resolve, reject
    const promise = new Promise((yes, no) => { resolve = yes; reject = no })
    return { promise, resolve, reject }
  }
  async function openBooks() {
    wrapper = mount(GradebookView, { global: { stubs } })
    await flushPromises()
  }
  async function choose(id) { await wrapper.get('.offering-picker select').setValue(String(id)); await flushPromises() }
  async function click(text) {
    await wrapper.findAll('button').find(button => button.text().includes(text)).trigger('click')
    await flushPromises()
  }
  beforeEach(() => {
    vi.resetAllMocks(); mocks.user.role = 'teacher'
    mocks.offerings.mockResolvedValue({ data: { items: [10, 20].map(id => ({ id,
      course_title: '共享课程', class_name: `${id}班`, term_name: '秋季', read_only: false })) } })
    mocks.read.mockImplementation(id => Promise.resolve({ data: String(id) === '10' ? draft : otherBook }))
    mocks.snapshots.mockResolvedValue({ data: { items: [older, newer] } })
    mocks.snapshot.mockImplementation(id => Promise.resolve({ data: id === older.id ? older : newer }))
  })
  afterEach(() => { wrapper?.unmount(); wrapper = null })

  it.each(['success', 'failure'])('换班后旧快照%s不覆盖新班成绩或错误状态', async outcome => {
    const pending = deferred()
    mocks.snapshot.mockReturnValueOnce(pending.promise)
    await openBooks()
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
    mocks.snapshot.mockReturnValueOnce(first.promise)
    await openBooks()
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
    mocks.snapshot.mockReturnValueOnce(pending.promise)
    await openBooks()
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
    await click('下载 CSV')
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
    await click('下载 CSV')
    expect(mocks.downloadBlob).toHaveBeenCalledWith(blob, '课程成绩-版本1.csv')
    await click('下载 CSV')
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
    const form = wrapper.findAll('form').find(item => item.text().includes('保存栏目与比例'))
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
    const older = deferred(), newer = deferred()
    mocks.publish.mockReturnValueOnce(older.promise).mockReturnValueOnce(newer.promise)
    await openBooks()
    let form = wrapper.findAll('form').find(item => item.text().includes('发布新成绩版本'))
    await form.get('input').setValue('一班原因')
    await form.trigger('submit'); await flushPromises()
    await choose(20)
    form = wrapper.findAll('form').find(item => item.text().includes('发布新成绩版本'))
    await form.get('input').setValue('二班原因')
    expect(form.get('.btn-primary').element.disabled).toBe(false)
    await form.trigger('submit'); await flushPromises()
    older.resolve({})
    await flushPromises()
    expect(form.get('input').element.value).toBe('二班原因')
    expect(form.get('.btn-primary').element.disabled).toBe(true)
    newer.resolve({})
    await flushPromises()
    expect(mocks.publish).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).toContain('成绩已发布，学生现在可查看本人版本。')
  })
})
