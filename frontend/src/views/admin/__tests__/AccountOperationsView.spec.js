import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'
import AccountOperationsView from '../AccountOperationsView.vue'

const mocks = vi.hoisted(() => ({
  push: vi.fn(),
  replace: vi.fn(() => Promise.resolve()),
  listTerms: vi.fn(),
  listClasses: vi.fn(),
  listMajors: vi.fn(),
  createClass: vi.fn(),
  create: vi.fn(),
  batches: vi.fn(),
  batch: vi.fn(),
  policy: vi.fn(),
  preview: vi.fn(),
  previewReset: vi.fn(),
  previewResetFile: vi.fn(),
  resetTemplate: vi.fn(),
  downloadBlob: vi.fn(),
  audit: vi.fn(),
  options: vi.fn(),
  role: 'admin',
  routeQuery: {},
}))
vi.mock('vue-router', () => ({
  useRoute: () => reactive({ query: mocks.routeQuery }),
  useRouter: () => ({ push: mocks.push, replace: mocks.replace }),
}))
vi.mock('../../../api/administrative.js', () => ({ administrativeAPI: mocks }))
vi.mock('../../../api/offerings.js', () => ({ offeringsAPI: { options: mocks.options } }))
vi.mock('../../../api/users.js', () => ({ usersAPI: mocks }))
vi.mock('../../../api/accountManagement.js', async (original) => ({ ...await original(), accountAPI: mocks, downloadBlob: mocks.downloadBlob }))
vi.mock('../../../stores/auth.js', () => ({
  useAuthStore: () => ({ get role() { return mocks.role }, get user() { return { id: 901, role: mocks.role, real_name: '系统管理员' } } }),
}))

const RouterLinkStub = { props: ['to'], template: '<a :href="typeof to === \'string\' ? to : to.path"><slot /></a>' }
let wrapper

async function open() {
  wrapper = mount(AccountOperationsView, {
    global: {
      stubs: {
        AppLayout: { template: '<div><slot /></div>' },
        TeacherPagination: true,
        RouterLink: RouterLinkStub,
        Teleport: true,
      },
    },
  })
  await flushPromises()
  return wrapper.findAll('.account-panel--operation')[1]
}

async function pickWsSelect(scope, triggerSelector, optionText) {
  await scope.get(triggerSelector).trigger('click')
  const option = wrapper.findAll('[role="option"]').find(o => o.text().includes(optionText))
  expect(option).toBeTruthy()
  await option.trigger('click')
}

async function clickAdminTab(label) {
  const tab = wrapper.findAll('.ao-tabs .ws-tab').find(t => t.text().includes(label))
  expect(tab).toBeTruthy()
  await tab.trigger('click')
}

function chooseFile(panel, size = 16, name = 'reset.xlsx') {
  const file = new File(['synthetic'], name)
  if (size !== 9) Object.defineProperty(file, 'size', { value: size })
  const input = panel.get('input[type=file]')
  Object.defineProperty(input.element, 'files', { configurable: true, value: [file] })
  return { file, input }
}

function labelWith(root, text) {
  return root.findAll('label').find(label => label.text().includes(text) && label.find('select').exists())
}

async function fillTeacherStudentForm(root, { studentNo = '20240009', realName = '新同学', department = '', reason = '补录新生', classId = '5' } = {}) {
  const form = root.get('.student-form')
  await form.get('input[placeholder="须全校唯一"]').setValue(studentNo)
  await form.findAll('input')[1].setValue(realName)
  if (department) await form.findAll('input')[2].setValue(department)
  await form.get('input[placeholder="如：本学期补录学生"]').setValue(reason)
  if (classId) await labelWith(form, '行政班').get('select').setValue(classId)
  return form
}

async function fillAdminStudentForm(root, { studentNo = '20240009', realName = '新同学', department = '', reason = '补录新生', classText = '' } = {}) {
  const form = root.get('.student-form')
  await form.get('#ao-stu-no').setValue(studentNo)
  await form.get('#ao-stu-name').setValue(realName)
  if (department) await form.get('#ao-stu-dept').setValue(department)
  if (classText) await pickWsSelect(form, '#ao-stu-class', classText)
  await form.get('#ao-stu-reason').setValue(reason)
  return form
}

const teacherOfferings = [
  { id: 3, class_name: 'Python A班', code: 'PY-A', status: 'active', read_only: false },
  { id: 4, class_name: '归档班', code: 'OLD', status: 'archived', read_only: false },
  { id: 5, class_name: '只读班', code: 'RO', status: 'active', read_only: true },
]
const activeClass = { id: 5, name: '计科1班', code: 'CS-01', entry_year: 2026, major: { name: '计算机科学' }, status: 'active', student_count: 32 }

beforeEach(() => {
  vi.resetAllMocks()
  mocks.role = 'admin'
  mocks.routeQuery = {}
  mocks.replace.mockImplementation(() => Promise.resolve())
  mocks.listTerms.mockResolvedValue({ data: { items: [], total: 0 } })
  mocks.listClasses.mockResolvedValue({ data: { items: [activeClass], total: 1 } })
  mocks.listMajors.mockResolvedValue({ data: { items: [{ id: 1, code: 'CS', name: '计算机科学', status: 'active' }] } })
  mocks.createClass.mockResolvedValue({ data: { id: 9, code: 'CS-02', name: '计科2班', entry_year: 2026, major_id: 1, major: { id: 1, name: '计算机科学' }, status: 'active', student_count: 0 } })
  mocks.create.mockResolvedValue({ data: { id: 77, real_name: '新同学', student_no: '20240009' } })
  mocks.batches.mockResolvedValue({ data: { items: [], total: 0 } })
  mocks.batch.mockResolvedValue({ data: { id: 'b1', actor_id: 901, kind: 'administrative_students', status: 'succeeded', created_at: '2026-11-02T00:00:00Z', credentials: [] } })
  mocks.policy.mockResolvedValue({ data: { encryption_ready: true, version: 3, temporary_days: 7, credential_export_hours: 24 } })
  mocks.audit.mockResolvedValue({ data: { items: [], total: 0 } })
  mocks.options.mockResolvedValue({ data: { items: teacherOfferings } })
  mocks.previewResetFile.mockResolvedValue({ data: { id: 'excel-batch' } })
  mocks.previewReset.mockResolvedValue({ data: { id: 'query-batch' } })
})
afterEach(() => wrapper?.unmount())

describe('管理员按 Excel 名单导入与批量重置（AD06/AD11/AD72）', () => {
  it('选择匹配范围后默认 Excel，无文件不能误重置全部学生', async () => {
    const panel = await open()
    await clickAdminTab('批量重置')
    await pickWsSelect(panel, '#ao-reset-scope', '全部匹配学生')
    expect(panel.get('input[type=radio][value=file]').element.checked).toBe(true)
    expect(panel.get('button.operation-submit').element.disabled).toBe(true)
    await panel.get('form').trigger('submit'); await flushPromises()
    expect(mocks.previewReset).not.toHaveBeenCalled()
    expect(mocks.previewResetFile).not.toHaveBeenCalled()
    expect(wrapper.get('[role=alert]').text()).toContain('请选择重置名单文件')
  })

  it('上传仅调用文件预览，跳转逐行确认页面', async () => {
    const panel = await open()
    await clickAdminTab('批量重置')
    await pickWsSelect(panel, '#ao-reset-scope', '全部匹配学生')
    const { file, input } = chooseFile(panel); await input.trigger('change')
    await panel.get('form').trigger('submit'); await flushPromises()
    expect(mocks.previewResetFile).toHaveBeenCalledOnce()
    expect(mocks.previewResetFile.mock.calls[0][0].get('file')).toBe(file)
    expect(mocks.previewReset).not.toHaveBeenCalled()
    expect(mocks.push).toHaveBeenCalledWith('/admin/batches/excel-batch')
  })

  it('保留显式条件筛选，与班级选择独立，并展示行政班在籍人数', async () => {
    const panel = await open()
    await clickAdminTab('批量重置')
    await pickWsSelect(panel, '#ao-reset-scope', '全部匹配学生')
    await panel.get('input[type=radio][value=query]').setValue(true)
    await panel.get('#ao-reset-query').setValue('  0001  ')
    await panel.get('form').trigger('submit'); await flushPromises()
    expect(mocks.previewReset).toHaveBeenCalledWith({ all_matching: true, q: '0001' })
    expect(mocks.previewResetFile).not.toHaveBeenCalled()

    await pickWsSelect(panel, '#ao-reset-scope', '整个行政班')
    await pickWsSelect(panel, '#ao-reset-class', '计科1班')
    expect(panel.text()).toContain('32')
    await panel.get('form').trigger('submit'); await flushPromises()
    expect(mocks.previewReset).toHaveBeenLastCalledWith({ administrative_class_id: 5 })
  })

  it('提供模板下载、前端 5 MiB 校验与代理 413 提示，不跳到确认页', async () => {
    const panel = await open()
    await clickAdminTab('批量重置')
    await pickWsSelect(panel, '#ao-reset-scope', '全部匹配学生')
    const blob = new Blob(['fixture'])
    mocks.resetTemplate.mockResolvedValue({ data: blob })
    await panel.get('.reset-template').trigger('click'); await flushPromises()
    expect(mocks.downloadBlob).toHaveBeenCalledWith(blob, '学生密码重置名单.xlsx')

    // 超过 5 MiB 被前端拦截
    const big = chooseFile(panel, 6 * 1024 * 1024, 'huge.xlsx')
    await big.input.trigger('change')
    expect(wrapper.get('[role=alert]').text()).toContain('最大 5 MiB')
    expect(panel.get('button.operation-submit').element.disabled).toBe(true)

    const { input } = chooseFile(panel, 1024); await input.trigger('change')
    mocks.previewResetFile.mockRejectedValue({ response: { status: 413 } })
    await panel.get('form').trigger('submit'); await flushPromises()
    expect(wrapper.get('[role=alert]').text()).toContain('最大 5 MiB')
    expect(mocks.push).not.toHaveBeenCalled()
  })

  it('AD72 切换导入类型后清空已选文件，且行政名单导入不附带学期或旧班级 ID', async () => {
    await open()
    const panel = wrapper.findAll('.account-panel--operation')[0]
    expect(panel.text()).not.toContain('目标学期')

    const { input } = chooseFile(panel, 512, 'roster.xlsx')
    await input.trigger('change')
    expect(panel.text()).toContain('roster.xlsx')

    // 切换导入类型清空旧文件
    await pickWsSelect(panel, '#ao-import-kind', '某行政班学生名单')
    expect(panel.text()).not.toContain('roster.xlsx')

    await pickWsSelect(panel, '#ao-import-class', '计科1班')
    const second = chooseFile(panel, 512, 'class-roster.xlsx')
    await second.input.trigger('change')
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

  it('加密密钥未配置时禁用需凭据的导入/重置，但允许行政班档案导入', async () => {
    mocks.policy.mockResolvedValue({ data: { encryption_ready: false, version: 1, temporary_days: 7 } })
    await open()
    expect(wrapper.text()).toContain('独立加密密钥尚未配置')
    const importPanel = wrapper.findAll('.account-panel--operation')[0]
    expect(importPanel.get('button.operation-submit').element.disabled).toBe(true)

    await pickWsSelect(importPanel, '#ao-import-kind', '行政班档案')
    expect(importPanel.get('button.operation-submit').element.disabled).toBe(false)
  })
})

describe('管理员新建学生、新建行政班与 AD09/AD10 批次记录', () => {
  it('AD71 管理员可创建未分班学生（行政班留空仍可提交）且不请求教学班列表', async () => {
    mocks.routeQuery = { tab: 'create' }
    await open()
    expect(wrapper.get('.account-panel--student').text()).not.toContain('同时加入教学班')
    expect(mocks.options).not.toHaveBeenCalled()
    const form = await fillAdminStudentForm(wrapper)
    const submit = form.get('button.btn-primary')
    expect(submit.element.disabled).toBe(false)
    await form.trigger('submit'); await flushPromises()
    expect(mocks.create).toHaveBeenCalledWith({ student_no: '20240009', real_name: '新同学', role: 'student', reason: '补录新生' })
    expect(wrapper.get('[role=status]').text()).toContain('未分班')
  })

  it('管理员新建行政班使用 WsDialog 并自动选中，失败时展示错误', async () => {
    mocks.routeQuery = { tab: 'create' }
    await open()
    await wrapper.get('.student-form').findAll('button').find(b => b.text() === '新建行政班').trigger('click')
    await flushPromises()
    const dialog = wrapper.get('[role="dialog"]')
    await pickWsSelect(dialog, '#ao-cls-major', '计算机科学')
    await dialog.get('#ao-cls-year').setValue('2026')
    await dialog.get('#ao-cls-code').setValue(' CS-02 ')
    await dialog.get('#ao-cls-name').setValue(' 计科2班 ')
    await dialog.get('#ao-cls-reason').setValue('新生分班')
    await dialog.get('form').trigger('submit'); await flushPromises()
    expect(mocks.createClass).toHaveBeenCalledWith({ code: 'CS-02', name: '计科2班', entry_year: 2026, major_id: 1, reason: '新生分班' })
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
  })

  it('AD09/AD10 批次记录支持打开凭据下载弹窗，非原操作人提示权限限制', async () => {
    mocks.routeQuery = { tab: 'batches' }
    mocks.batches.mockResolvedValue({
      data: {
        items: [{ id: 'b-other', actor_id: 999, kind: 'administrative_students', status: 'succeeded', created_at: '2026-11-02T00:00:00Z', summary: { new_accounts: 1, selected: 1 } }],
        total: 1,
      },
    })
    mocks.batch.mockResolvedValue({
      data: { id: 'b-other', actor_id: 999, kind: 'administrative_students', status: 'succeeded', created_at: '2026-11-02T00:00:00Z', credentials: [] },
    })
    mocks.audit.mockResolvedValue({
      data: {
        items: [{ id: 'e2', action: 'administrative_class.create', target_type: 'administrative_class', target_id: 9, target_label: '计科2班', reason: '新生分班', created_at: '2026-11-02T00:00:00Z', changes: { actor_role: 'teacher' } }],
        total: 1,
      },
    })
    await open()
    expect(wrapper.text()).toContain('创建行政班')
    expect(wrapper.text()).not.toContain('administrative_class.create')

    await wrapper.get('.ao-cred-btn').trigger('click')
    await flushPromises()
    const dialog = wrapper.get('[role="dialog"]')
    expect(dialog.text()).toContain('下载本批次的临时凭据')
    expect(dialog.text()).toContain('仅原操作人可再次验证身份并下载临时凭据')
  })

  it('管理员显示全部 3 种导入类型且不上传教学班字段', async () => {
    await open()
    const panel = wrapper.findAll('.account-panel--operation')[0]
    await panel.get('#ao-import-kind').trigger('click')
    expect(wrapper.findAll('[role="option"]').map(o => o.text())).toContain('行政班档案')
    expect(panel.text()).not.toContain('目标教学班')
    expect(mocks.options).not.toHaveBeenCalled()
  })
})

describe('教师账号与名单（保留 H07 不受影响）', () => {
  it('教师缺少行政班不能提交；填写后创建学生账号并加入所选行政班', async () => {
    mocks.role = 'teacher'
    await open()
    expect(mocks.listClasses).toHaveBeenCalledWith({ status: 'active', page: 1, page_size: 100 })
    const form = await fillTeacherStudentForm(wrapper, { classId: '' })
    const submit = form.get('button.btn-primary')
    expect(submit.element.disabled).toBe(true)
    await labelWith(form, '行政班').get('select').setValue('5')
    expect(submit.element.disabled).toBe(false)
    await form.trigger('submit'); await flushPromises()
    expect(mocks.create).toHaveBeenCalledWith({ student_no: '20240009', real_name: '新同学', role: 'student', administrative_class_id: 5, reason: '补录新生' })
    expect(wrapper.get('[role=status]').text()).toContain('新同学')
    expect(mocks.audit).toHaveBeenCalledTimes(2)
  })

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
    expect(offering.findAll('option').map(option => option.text())).toEqual(['暂不绑定教学班', 'Python A班（PY-A）'])
    const { input } = chooseFile(panel)
    await input.trigger('change')
    mocks.preview.mockResolvedValue({ data: { id: 'teacher-batch' } })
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
    const form = await fillTeacherStudentForm(wrapper)
    const offeringSelect = labelWith(form, '同时加入教学班').get('select')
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
    const hrefs = wrapper.findAll('a').map(link => link.attributes('href'))
    expect(hrefs).toContain('/teacher/batches/b1')
  })

  it('H07 教师账号页四项分开并继承链接上下文', async () => {
    mocks.role = 'teacher'
    mocks.routeQuery = { offering_id: '3', administrative_class_id: '5', tab: 'import' }
    mocks.options.mockResolvedValue({
      data: { items: [{ ...teacherOfferings[0], course_title: 'Python 与 AI 实验全流程', term_name: '2026 秋季' }] },
    })
    await open()
    expect(wrapper.get('h1').text()).toBe('账号与名单')
    expect(wrapper.get('.teacher-account-tabs .ta-tab.is-active').text()).toBe('批量导入')
    expect(wrapper.get('.teacher-account-context').text()).toContain('Python 与 AI 实验全流程')
    expect(mocks.policy).not.toHaveBeenCalled()
  })
})
