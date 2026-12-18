import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import AccountOperationsView from '../AccountOperationsView.vue'

const mocks = vi.hoisted(() => ({ push: vi.fn(), listTerms: vi.fn(), listClasses: vi.fn(), listMajors: vi.fn(), createClass: vi.fn(), create: vi.fn(), batches: vi.fn(), preview: vi.fn(), previewReset: vi.fn(), previewResetFile: vi.fn(), resetTemplate: vi.fn(), downloadBlob: vi.fn(), audit: vi.fn(), options: vi.fn(), role: 'admin', routeQuery: {} }))
vi.mock('vue-router', () => ({ useRoute: () => ({ query: mocks.routeQuery }), useRouter: () => ({ push: mocks.push }) }))
vi.mock('../../../api/administrative.js', () => ({ administrativeAPI: mocks }))
vi.mock('../../../api/offerings.js', () => ({ offeringsAPI: { options: mocks.options } }))
vi.mock('../../../api/users.js', () => ({ usersAPI: mocks }))
vi.mock('../../../api/accountManagement.js', async (original) => ({ ...await original(), accountAPI: mocks, downloadBlob: mocks.downloadBlob }))
vi.mock('../../../stores/auth.js', () => ({ useAuthStore: () => ({ get role() { return mocks.role }, get user() { return { id: 901, role: mocks.role } } }) }))
const RouterLinkStub = { props: ['to'], template: '<a :href="to"><slot /></a>' }
let wrapper
async function open() {
  wrapper = mount(AccountOperationsView, { global: { stubs: { AppLayout: { template: '<div><slot /></div>' }, TeacherPagination: true, RouterLink: RouterLinkStub } } })
  await flushPromises()
  return wrapper.findAll('.account-panel--operation')[1]
}
function chooseFile(panel) {
  const file = new File(['synthetic'], 'reset.xlsx')
  Object.defineProperty(panel.get('input[type=file]').element, 'files', { configurable: true, value: [file] })
  return { file, input: panel.get('input[type=file]') }
}
function labelWith(wrapper, text) {
  return wrapper.findAll('label').find(label => label.text().includes(text) && label.find('select').exists())
}
async function fillStudentForm(wrapper, { studentNo = '20240009', realName = '新同学', department = '', reason = '补录新生', classId = '5' } = {}) {
  const form = wrapper.get('.student-form')
  await form.get('input[placeholder="须全校唯一"]').setValue(studentNo)
  await form.findAll('input')[1].setValue(realName)
  if (department) await form.findAll('input')[2].setValue(department)
  await form.get('input[placeholder="如：本学期补录学生"]').setValue(reason)
  if (classId) await labelWith(form, '行政班').get('select').setValue(classId)
  return form
}
const teacherOfferings = [
  { id: 3, class_name: 'Python A班', code: 'PY-A', status: 'active', read_only: false },
  { id: 4, class_name: '归档班', code: 'OLD', status: 'archived', read_only: false },
  { id: 5, class_name: '只读班', code: 'RO', status: 'active', read_only: true },
]
const activeClass = { id: 5, name: '计科1班', code: 'CS-01', entry_year: 2026, major: { name: '计算机科学' }, status: 'active' }
beforeEach(() => {
  vi.resetAllMocks()
  mocks.role = 'admin'
  mocks.routeQuery = {}
  mocks.listTerms.mockResolvedValue({ data: { items: [], total: 0 } })
  mocks.listClasses.mockResolvedValue({ data: { items: [activeClass], total: 1 } })
  mocks.listMajors.mockResolvedValue({ data: { items: [{ id: 1, code: 'CS', name: '计算机科学', status: 'active' }] } })
  mocks.createClass.mockResolvedValue({ data: { id: 9, code: 'CS-02', name: '计科2班', entry_year: 2026, major_id: 1, major: { id: 1, name: '计算机科学' }, status: 'active', student_count: 0 } })
  mocks.create.mockResolvedValue({ data: { id: 77, real_name: '新同学', student_no: '20240009' } })
  mocks.batches.mockResolvedValue({ data: { items: [], total: 0 } })
  mocks.audit.mockResolvedValue({ data: { items: [], total: 0 } })
  mocks.options.mockResolvedValue({ data: { items: teacherOfferings } })
  mocks.previewResetFile.mockResolvedValue({ data: { id: 'excel-batch' } })
  mocks.previewReset.mockResolvedValue({ data: { id: 'query-batch' } })
})
afterEach(() => wrapper?.unmount())

describe('按 Excel 名单批量重置', () => {
  it('选择匹配范围后默认 Excel，无文件不能误重置全部学生', async () => {
    const panel = await open()
    await panel.get('select').setValue('filter')
    expect(panel.get('input[type=radio][value=file]').element.checked).toBe(true)
    expect(panel.get('button[type=submit], button.operation-submit').element.disabled).toBe(true)
    await panel.get('form').trigger('submit'); await flushPromises()
    expect(mocks.previewReset).not.toHaveBeenCalled()
    expect(mocks.previewResetFile).not.toHaveBeenCalled()
    expect(wrapper.get('[role=alert]').text()).toContain('请选择重置名单文件')
  })
  it('上传仅调用文件预览，跳转逐行确认页面', async () => {
    const panel = await open(); await panel.get('select').setValue('filter')
    const { file, input } = chooseFile(panel); await input.trigger('change')
    await panel.get('form').trigger('submit'); await flushPromises()
    expect(mocks.previewResetFile).toHaveBeenCalledOnce()
    expect(mocks.previewResetFile.mock.calls[0][0].get('file')).toBe(file)
    expect(mocks.previewReset).not.toHaveBeenCalled()
    expect(mocks.push).toHaveBeenCalledWith('/admin/batches/excel-batch')
  })
  it('保留显式条件筛选，与班级选择独立', async () => {
    const panel = await open(); await panel.get('select').setValue('filter')
    await panel.get('input[type=radio][value=query]').setValue(true)
    await panel.get('input:not([type])').setValue('  0001  ')
    await panel.get('form').trigger('submit'); await flushPromises()
    expect(mocks.previewReset).toHaveBeenCalledWith({ all_matching: true, q: '0001' })
    expect(mocks.previewResetFile).not.toHaveBeenCalled()
    await panel.get('select').setValue('class')
    await panel.findAll('select')[1].setValue('5')
    await panel.get('form').trigger('submit'); await flushPromises()
    expect(mocks.previewReset).toHaveBeenLastCalledWith({ administrative_class_id: 5 })
  })
  it('提供模板下载并解释代理超限，不跳到确认页', async () => {
    const panel = await open(); await panel.get('select').setValue('filter')
    const blob = new Blob(['fixture'])
    mocks.resetTemplate.mockResolvedValue({ data: blob })
    await panel.get('.reset-template').trigger('click'); await flushPromises()
    expect(mocks.downloadBlob).toHaveBeenCalledWith(blob, '学生密码重置名单.xlsx')
    const { input } = chooseFile(panel); await input.trigger('change')
    mocks.previewResetFile.mockRejectedValue({ response: { status: 413 } })
    await panel.get('form').trigger('submit'); await flushPromises()
    expect(wrapper.get('[role=alert]').text()).toContain('最大 5 MiB')
    expect(mocks.push).not.toHaveBeenCalled()
  })
  it('行政名单导入使用新版类型，不附带学期或旧班级ID', async () => {
    await open()
    const panel = wrapper.findAll('.account-panel--operation')[0]
    expect(panel.text()).not.toContain('目标学期')
    await panel.get('select').setValue('administrative_class_students')
    await panel.findAll('select')[1].setValue('5')
    const { input } = chooseFile(panel)
    await input.trigger('change')
    mocks.preview.mockResolvedValue({ data: { id: 'new-administrative-batch' } })
    await panel.get('form').trigger('submit'); await flushPromises()
    const form = mocks.preview.mock.calls[0][0]
    expect(form.get('kind')).toBe('administrative_class_students')
    expect(form.get('administrative_class_id')).toBe('5')
    expect(form.has('class_id')).toBe(false)
    expect(form.has('term_id')).toBe(false)
    expect(form.has('offering_id')).toBe(false)
    expect(mocks.push).toHaveBeenCalledWith('/admin/batches/new-administrative-batch')
  })

})

describe('新建学生与新建行政班', () => {
  it('教师缺少行政班不能提交；填写后创建学生账号并加入所选行政班', async () => {
    mocks.role = 'teacher'
    await open()
    expect(mocks.listClasses).toHaveBeenCalledWith({ status: 'active', page: 1, page_size: 100 })
    const form = await fillStudentForm(wrapper, { classId: '' })
    const submit = form.get('button.btn-primary')
    expect(submit.element.disabled).toBe(true)
    await labelWith(form, '行政班').get('select').setValue('5')
    expect(submit.element.disabled).toBe(false)
    await form.trigger('submit'); await flushPromises()
    expect(mocks.create).toHaveBeenCalledWith({ student_no: '20240009', real_name: '新同学', role: 'student', administrative_class_id: 5, reason: '补录新生' })
    expect(wrapper.get('[role=status]').text()).toContain('新同学')
    expect(mocks.audit).toHaveBeenCalledTimes(2)
  })

  it('新建账号和建班可以选择后续页的行政班和专业', async () => {
    mocks.listClasses.mockImplementation(async ({ page }) => ({
      data: { total: 2, page_size: 1, items: [page === 1 ? activeClass : { ...activeClass, id: 6, name: '第二页行政班' }] },
    }))
    mocks.listMajors.mockImplementation(async ({ page }) => ({
      data: { total: 2, page_size: 1, items: [{ id: page, name: '专业' + page }] },
    }))
    await open()
    const form = await fillStudentForm(wrapper, { classId: '6' })
    expect(labelWith(form, '行政班').get('select').element.value).toBe('6')
    await form.findAll('button').find(button => button.text() === '新建行政班').trigger('click')
    await flushPromises()
    expect(labelWith(wrapper.get('.class-dialog'), '专业').text()).toContain('专业2')
  })

  it('管理员可创建未分班学生（行政班留空仍可提交）', async () => {
    await open()
    const form = await fillStudentForm(wrapper, { classId: '' })
    const submit = form.get('button.btn-primary')
    expect(submit.element.disabled).toBe(false)
    await form.trigger('submit'); await flushPromises()
    expect(mocks.create).toHaveBeenCalledWith({ student_no: '20240009', real_name: '新同学', role: 'student', reason: '补录新生' })
    expect(wrapper.get('[role=status]').text()).toContain('未分班')
  })

  it('管理员新建学生不显示教学班快捷入班', async () => {
    await open()
    const studentPanel = wrapper.get('.account-panel--student')
    expect(studentPanel.text()).toContain('新建学生')
    expect(studentPanel.text()).not.toContain('同时加入教学班')
    expect(mocks.options).not.toHaveBeenCalled()
  })

  it('新建行政班成功后自动加入列表并选中，学生可选新班提交', async () => {
    await open()
    await wrapper.get('.student-form').findAll('button').find(button => button.text() === '新建行政班').trigger('click')
    await flushPromises()
    const dialog = wrapper.get('.class-dialog')
    expect(mocks.listMajors).toHaveBeenCalledWith({ status: 'active', page: 1, page_size: 100 })
    await labelWith(dialog, '专业').get('select').setValue('1')
    await dialog.get('input[type="number"]').setValue('2026')
    await dialog.get('input[placeholder="如 24621601"]').setValue(' CS-02 ')
    await dialog.get('input[placeholder="如 2026级1班"]').setValue(' 计科2班 ')
    await dialog.get('input[placeholder="如：新生分班"]').setValue('新生分班')
    await dialog.get('form').trigger('submit'); await flushPromises()
    expect(mocks.createClass).toHaveBeenCalledWith({ code: 'CS-02', name: '计科2班', entry_year: 2026, major_id: 1, reason: '新生分班' })
    expect(wrapper.find('.class-dialog').exists()).toBe(false)
    const classSelect = labelWith(wrapper.get('.student-form'), '行政班').get('select')
    expect(classSelect.findAll('option').map(option => option.text())).toContain('计算机科学 · 2026级 · 计科2班（CS-02）')
    expect(classSelect.element.value).toBe('9')
    await wrapper.get('.student-form').get('input[placeholder="须全校唯一"]').setValue('20240010')
    await wrapper.get('.student-form').findAll('input')[1].setValue('丁同学')
    await wrapper.get('.student-form').get('input[placeholder="如：本学期补录学生"]').setValue('新生建号')
    await wrapper.get('.student-form').trigger('submit'); await flushPromises()
    expect(mocks.create).toHaveBeenCalledWith({ student_no: '20240010', real_name: '丁同学', role: 'student', administrative_class_id: 9, reason: '新生建号' })
  })

  it('新建行政班失败时保留对话框并展示后端错误', async () => {
    await open()
    mocks.createClass.mockRejectedValue({ response: { data: { detail: { message: '行政班编码已存在' } } } })
    await wrapper.get('.student-form').findAll('button').find(button => button.text() === '新建行政班').trigger('click')
    await flushPromises()
    const dialog = wrapper.get('.class-dialog')
    await labelWith(dialog, '专业').get('select').setValue('1')
    await dialog.get('input[type="number"]').setValue('2026')
    await dialog.get('input[placeholder="如 24621601"]').setValue('CS-01')
    await dialog.get('input[placeholder="如 2026级1班"]').setValue('计科1班')
    await dialog.get('input[placeholder="如：新生分班"]').setValue('新生分班')
    await dialog.get('form').trigger('submit'); await flushPromises()
    expect(wrapper.get('.class-dialog [role=alert]').text()).toContain('行政班编码已存在')
  })
})

describe('教师账号与名单', () => {
  it('教师导入说明 7 列模板与行政班必填/自动建班，教学班可选', async () => {
    mocks.role = 'teacher'
    await open()
    const panel = wrapper.findAll('.account-panel--operation')[0]
    expect(mocks.options).toHaveBeenCalled()
    expect(panel.findAll('option').map(option => option.text())).not.toContain('行政班档案')
    expect(panel.text()).toContain('模板共 7 列')
    expect(panel.text()).toContain('行政班编码每行必填')
    expect(panel.text()).toContain('自动建班')
    const offering = panel.findAll('select').find(select => select.findAll('option').some(option => option.text().includes('Python A班')))
    expect(offering).toBeTruthy()
    expect(labelWith(panel, '目标教学班').text()).toContain('可选')
    expect(offering.findAll('option').map(option => option.text())).toEqual(['暂不绑定教学班', 'Python A班（PY-A）'])
    const { input } = chooseFile(panel)
    await input.trigger('change')
    mocks.preview.mockResolvedValue({ data: { id: 'teacher-batch' } })
    // 教学班可选：未选择时也可预检。
    await panel.get('form').trigger('submit'); await flushPromises()
    expect(mocks.preview).toHaveBeenCalledOnce()
    expect(mocks.preview.mock.calls[0][0].has('offering_id')).toBe(false)
    await offering.setValue('3')
    await panel.get('form').trigger('submit'); await flushPromises()
    expect(mocks.preview.mock.calls[1][0].get('offering_id')).toBe('3')
    expect(mocks.push).toHaveBeenCalledWith('/teacher/batches/teacher-batch')
  })

  it('教师新建学生可同时加入本人教学班', async () => {
    mocks.role = 'teacher'
    await open()
    const form = await fillStudentForm(wrapper)
    expect(form.text()).toContain('同时加入教学班')
    const offeringSelect = labelWith(form, '同时加入教学班').get('select')
    expect(offeringSelect.findAll('option').map(option => option.text())).toEqual(['暂不加入教学班', 'Python A班（PY-A）'])
    await offeringSelect.setValue('3')
    await form.trigger('submit'); await flushPromises()
    expect(mocks.create).toHaveBeenCalledWith({ student_no: '20240009', real_name: '新同学', role: 'student', administrative_class_id: 5, reason: '补录新生', offering_id: 3 })
  })

  it('教师批次链接与操作记录按教师区域前缀展示', async () => {
    mocks.role = 'teacher'
    mocks.batches.mockResolvedValue({ data: { items: [{ id: 'b1', kind: 'administrative_students', status: 'succeeded', created_at: '2026-11-02T00:00:00Z' }], total: 1 } })
    mocks.audit.mockResolvedValue({ data: { items: [{ id: 'e1', action: 'roster_import.confirm', target_type: 'admin_batch', target_id: 'b1', target_label: '学生及行政归属导入', reason: '补录学生', created_at: '2026-11-02T00:00:00Z', batch_id: 'b1', changes: { actor_role: 'teacher' } }], total: 1 } })
    await open()
    expect(wrapper.text()).toContain('我的账号操作记录')
    expect(wrapper.text()).toContain('学生及行政归属导入')
    expect(wrapper.text()).toContain('补录学生')
    expect(wrapper.text()).toContain('教师')
    const hrefs = wrapper.findAll('a').map(link => link.attributes('href'))
    expect(hrefs).toContain('/teacher/batches/b1')
  })

  it('操作记录将 administrative_class.create 映射为「创建行政班」', async () => {
    mocks.audit.mockResolvedValue({ data: { items: [{ id: 'e2', action: 'administrative_class.create', target_type: 'administrative_class', target_id: 9, target_label: '计科2班', reason: '新生分班', created_at: '2026-11-02T00:00:00Z', changes: { actor_role: 'teacher' } }], total: 1 } })
    await open()
    expect(wrapper.text()).toContain('创建行政班')
    expect(wrapper.text()).toContain('计科2班')
    expect(wrapper.text()).not.toContain('administrative_class.create')
  })

  it('管理员仍显示全部导入类型且不上传教学班字段', async () => {
    await open()
    const panel = wrapper.findAll('.account-panel--operation')[0]
    expect(panel.findAll('option').map(option => option.text())).toContain('行政班档案')
    expect(panel.text()).not.toContain('目标教学班')
    expect(mocks.options).not.toHaveBeenCalled()
  })

  it('H07 教师账号页按新建账号/批量导入/批量重置/批次记录四项分开，并展示本次操作说明', async () => {
    mocks.role = 'teacher'
    await open()
    expect(wrapper.get('h1').text()).toBe('账号与名单')
    const tabs = wrapper.findAll('.teacher-account-tabs .ta-tab').map(node => node.text())
    expect(tabs).toEqual(['新建账号', '批量导入', '批量重置', '批次记录'])
    expect(wrapper.get('.teacher-account-tabs .ta-tab.is-active').text()).toBe('新建账号')
    expect(wrapper.get('.teacher-account-side').text()).toContain('本次操作')
    expect(wrapper.get('.teacher-account-side').text()).toContain('新建登录账号')
    expect(wrapper.get('.teacher-account-side').text()).toContain('已有账号')
    await wrapper.findAll('.teacher-account-tabs .ta-tab')[1].trigger('click')
    expect(wrapper.get('.teacher-account-tabs .ta-tab.is-active').text()).toBe('批量导入')
    expect(wrapper.get('.teacher-account-side').text()).toContain('预检后确认')
    expect(wrapper.findAll('.account-panel--operation')[0].element.style.display).toBe('')
    expect(wrapper.findAll('.account-panel--operation')[1].element.style.display).toBe('none')
    await wrapper.findAll('.teacher-account-tabs .ta-tab')[2].trigger('click')
    expect(wrapper.get('.teacher-account-side').text()).toContain('确认与审计')
    expect(wrapper.findAll('.account-panel--operation')[1].element.style.display).toBe('')
    await wrapper.findAll('.teacher-account-tabs .ta-tab')[3].trigger('click')
    expect(wrapper.get('.teacher-account-side').text()).toContain('批次记录')
    expect(wrapper.get('.teacher-account-audit').element.style.display).toBe('')
  })

  it('H07 教师从链接进入时继承教学班与行政班上下文并带入新建账号与导入', async () => {
    mocks.role = 'teacher'
    mocks.routeQuery = { offering_id: '3', administrative_class_id: '5', tab: 'import' }
    mocks.options.mockResolvedValue({ data: { items: [
      { ...teacherOfferings[0], course_title: 'Python 与 AI 实验全流程', term_name: '2026 秋季' },
      teacherOfferings[1], teacherOfferings[2],
    ] } })
    await open()
    expect(wrapper.get('.teacher-account-tabs .ta-tab.is-active').text()).toBe('批量导入')
    expect(wrapper.get('.teacher-account-context').text()).toContain('Python 与 AI 实验全流程')
    expect(wrapper.get('.teacher-account-context').text()).toContain('Python A班（PY-A）')
    expect(wrapper.get('.teacher-account-context').text()).toContain('2026 秋季')
    const importPanel = wrapper.findAll('.account-panel--operation')[0]
    const offering = importPanel.findAll('select').find(select => select.findAll('option').some(option => option.text().includes('Python A班')))
    expect(offering.element.value).toBe('3')
    expect(labelWith(wrapper.get('.student-form'), '同时加入教学班').get('select').element.value).toBe('3')
    expect(labelWith(wrapper.get('.student-form'), '行政班').get('select').element.value).toBe('5')
    await wrapper.get('.student-form').get('input[placeholder="须全校唯一"]').setValue('20240020')
    await wrapper.get('.student-form').findAll('input')[1].setValue('继承同学')
    await wrapper.get('.student-form').get('input[placeholder="如：本学期补录学生"]').setValue('链接继承补录')
    await wrapper.get('.student-form').trigger('submit'); await flushPromises()
    expect(mocks.create).toHaveBeenCalledWith({ student_no: '20240020', real_name: '继承同学', role: 'student', administrative_class_id: 5, reason: '链接继承补录', offering_id: 3 })
  })
})
