import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import BatchDetailView from '../BatchDetailView.vue'

import { reactive } from 'vue'
const mocks = vi.hoisted(() => ({ batch: vi.fn(), confirm: vi.fn(), report: vi.fn(), preview: vi.fn(), previewResetFile: vi.fn(), push: vi.fn(), downloadBlob: vi.fn(), role: 'admin', routeId: 'batch-9' }))
vi.mock('../../../api/accountManagement.js', async (original) => ({ ...await original(), accountAPI: mocks, downloadBlob: mocks.downloadBlob }))
vi.mock('../../../stores/auth.js', () => ({ useAuthStore: () => ({ get role() { return mocks.role }, user: { id: 7 } }) }))
vi.mock('vue-router', () => ({ useRoute: () => reactive({ params: { id: mocks.routeId } }), useRouter: () => ({ push: mocks.push }) }))
const RouterLinkStub = { props: ['to'], template: '<a :href="typeof to === \'string\' ? to : to.path"><slot /></a>' }

const preview = { id: 'batch-9', actor_id: 7, kind: 'password_reset', status: 'preview', total: 45, preview_digest: 'fixed-preview', summary: { selected: 45, eligible: 43, skipped: 2, errors: 0 }, items: [{ row_number: 1, data: { student_no: '001', real_name: '陈同学' }, result: { message: '可重置' }, status: 'pending' }] }
const importPreview = { ...preview, kind: 'administrative_students', total: 3, summary: { selected: 3, new_accounts: 2, reused_accounts: 1, errors: 0 }, items: [{ row_number: 1, data: { student_no: '002', real_name: '林同学' }, result: { message: '将创建账号' }, status: 'pending' }] }
let wrapper
async function mountBatch(data = preview) {
  mocks.batch.mockResolvedValue({ data })
  wrapper = mount(BatchDetailView, { global: { stubs: { AppLayout: { template: '<div><slot /></div>' }, RouterLink: RouterLinkStub, Teleport: true } } })
  await flushPromises()
  return wrapper
}
const reviewDialog = () => wrapper.find('.ws-dialog, .review-dialog')
const buttonByText = (scope, text) => scope.findAll('button').find(node => node.text() === text)

describe('管理批次确认', () => {
  beforeEach(() => { vi.resetAllMocks(); mocks.role = 'admin'; mocks.routeId = 'batch-9'; mocks.confirm.mockResolvedValue({}); mocks.report.mockResolvedValue({ data: new Blob(['r']) }); mocks.preview.mockResolvedValue({ data: { id: 'new-batch' } }); mocks.previewResetFile.mockResolvedValue({ data: { id: 'new-reset-batch' } }) })
  afterEach(() => wrapper?.unmount())

  it('批量重置按已提交结果显示进度，不把预检人数当作实际结果', async () => {
    await mountBatch({ ...preview, status: 'applying', progress: { pending: 10, succeeded: 31, skipped: 4 } })
    expect(wrapper.text()).toContain('成功：31')
    expect(wrapper.text()).toContain('跳过：4')
    expect(wrapper.text()).toContain('待执行：10')
    expect(wrapper.text()).not.toContain('可重置：43')
  })

  it('显示固定目标总数与可执行数，必须核对影响后才能确认', async () => {
    await mountBatch()
    expect(wrapper.text()).toContain('已选择：45')
    expect(wrapper.text()).toContain('可重置：43')
    expect(wrapper.text()).toContain('跳过：2')
    expect(wrapper.text()).toContain('本批次 45 行')
    const confirmButton = wrapper.get('form button')
    expect(confirmButton.element.disabled).toBe(true)
    expect(wrapper.get('textarea').attributes('required')).toBeDefined()
    expect(wrapper.get('input[type="password"]').attributes('required')).toBeDefined()
    expect(wrapper.text()).toContain('管理员当前密码')
    await wrapper.get('textarea').setValue('新学期开课前重置')
    await wrapper.get('input[type="password"]').setValue('admin-private-password')
    await wrapper.get('input[type="checkbox"]').setValue(true)
    expect(confirmButton.element.disabled).toBe(false)
    mocks.batch.mockResolvedValue({ data: { ...preview, status: 'succeeded' } })
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(mocks.confirm).toHaveBeenCalledWith('batch-9', { preview_digest: 'fixed-preview', current_password: 'admin-private-password', reason: '新学期开课前重置' })
    expect(wrapper.find('form').exists()).toBe(false)
  })

  it('AD07 存在预检错误时整批阻止，不渲染密码与确认执行控件', async () => {
    await mountBatch({ ...preview, kind: 'students', total: 2, summary: { errors: 1, selected: 2 }, items: [{ ...preview.items[0], result: { errors: ['学号对应账号已禁用'] } }] })
    expect(wrapper.find('input[type="password"]').exists()).toBe(false)
    expect(wrapper.find('input[type="checkbox"]').exists()).toBe(false)
    expect(wrapper.find('form').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('确认并后台执行')
    expect(wrapper.text()).toContain('学号对应账号已禁用')
    expect(wrapper.text()).toContain('下载修正清单')
    expect(wrapper.text()).toContain('重新上传并预检')
    expect(mocks.confirm).not.toHaveBeenCalled()
  })

  it('AD75 预检摘要过期或冲突时阻止执行并保留只读范围与重新预检入口', async () => {
    await mountBatch({
      ...preview,
      status: 'conflict',
      error_code: 'PREVIEW_CHANGED',
      scope: { administrative_class_id: 5 },
      created_at: '2026-12-17T12:30:00Z',
    })
    expect(wrapper.get('h1').text()).toBe('重置预览已失效')
    expect(wrapper.find('form').exists()).toBe(false)
    expect(wrapper.find('input[type="password"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('原预检范围')
    expect(wrapper.text()).toContain('只读')
    expect(wrapper.text()).toContain('重新预检')
  })

  it.each(['queued', 'preparing', 'applying', 'succeeded', 'partially_succeeded', 'failed', 'conflict', 'expired'])('状态 %s 不再提供确认入口', async (status) => {
    await mountBatch({ ...preview, status })
    expect(wrapper.find('form').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('确认并后台执行')
  })

  it('其他管理员仅查看批次，不能确认创建者的操作', async () => {
    await mountBatch({ ...preview, actor_id: 8 })
    expect(wrapper.find('form').exists()).toBe(false)
    expect(wrapper.text()).toContain('陈同学')
  })

  it('AD08 管理员未绑定教学班的导入保持旧行为：仅勾选确认（批量建号仍需二次确认）', async () => {
    await mountBatch({ ...importPreview, status: 'preview' })
    expect(wrapper.find('textarea').exists()).toBe(false)
    expect(wrapper.find('input[type="password"]').exists()).toBe(false)
    await wrapper.get('input[type="checkbox"]').setValue(true)
    expect(wrapper.get('form button').element.disabled).toBe(false)
    await wrapper.get('form').trigger('submit'); await flushPromises()
    // 预检显示将新建账号：必须先经过汇总弹窗二次确认。
    expect(mocks.confirm).not.toHaveBeenCalled()
    expect(reviewDialog().exists()).toBe(true)
    await reviewDialog().findAll('button').find(button => button.text() === '确认执行').trigger('click'); await flushPromises()
    expect(mocks.confirm).toHaveBeenCalledWith('batch-9', { preview_digest: 'fixed-preview', current_password: null, reason: null })
  })

  it('无新建账号/行政班的批次直接确认，不弹二次确认', async () => {
    await mountBatch({ ...importPreview, summary: { selected: 3, reused_accounts: 3, errors: 0 }, status: 'preview' })
    await wrapper.get('input[type="checkbox"]').setValue(true)
    await wrapper.get('form').trigger('submit'); await flushPromises()
    expect(reviewDialog().exists()).toBe(false)
    expect(mocks.confirm).toHaveBeenCalledOnce()
  })

  it('行政班档案导入使用行政班文案与行/个计数单位，不显示教学班或人', async () => {
    await mountBatch({
      ...importPreview,
      kind: 'administrative_classes',
      total: 3,
      scope: { schema_version: 2 },
      summary: { selected: 3, create_class: 2, unchanged: 1, errors: 0 },
      items: [
        { row_number: 1, data: { class_code: 'CS-01', class_name: '计科1班', entry_year: 2026, major_code: 'CS' }, result: { action: 'create_class', message: '将创建行政班' }, status: 'pending' },
      ],
    })
    const text = wrapper.text()
    expect(text).toContain('新建行政班：2')
    expect(text).toContain('新建行政班2 个')
    expect(text).toContain('已选择3 行')
    expect(text).toContain('无变化1 行')
    expect(text).toContain('按预检档案新建行政班')
    expect(text).not.toContain('新教学班')
    expect(text).not.toContain('新建教学班')
    expect(text).not.toContain('2 人')
    expect(text).not.toContain('3 人')
    expect(text).not.toContain('1 人')
  })
})

describe('批量自动建班二次确认', () => {
  beforeEach(() => { vi.resetAllMocks(); mocks.role = 'teacher'; mocks.routeId = 'batch-9'; mocks.confirm.mockResolvedValue({}); mocks.report.mockResolvedValue({ data: new Blob(['r']) }); mocks.preview.mockResolvedValue({ data: { id: 'new-batch' } }); mocks.previewResetFile.mockResolvedValue({ data: { id: 'new-reset-batch' } }) })
  afterEach(() => wrapper?.unmount())

  it('展示新建行政班数量，并在汇总弹窗确认后才提交', async () => {
    const batch = {
      ...importPreview,
      total: 5,
      scope: { schema_version: 2, class_policy: 'required' },
      summary: { selected: 5, new_classes: 2, new_accounts: 3, reused_accounts: 1, errors: 0 },
    }
    await mountBatch(batch)
    expect(wrapper.text()).toContain('新建行政班：2')
    expect(wrapper.get('textarea').attributes('required')).toBeDefined()
    expect(wrapper.get('input[type="password"]').attributes('required')).toBeDefined()
    await wrapper.get('textarea').setValue('新学期建号入班')
    await wrapper.get('input[type="password"]').setValue('teacher-private-password')
    await wrapper.get('input[type="checkbox"]').setValue(true)
    await wrapper.get('form').trigger('submit'); await flushPromises()
    expect(mocks.confirm).not.toHaveBeenCalled()
    const dialog = reviewDialog()
    expect(dialog.exists()).toBe(true)
    expect(dialog.text()).toContain('创建 2 个行政班')
    expect(dialog.text()).toContain('新建 3 个学生账号')
    expect(dialog.text()).toContain('复用 1 个已有账号')
    await dialog.findAll('button').find(button => button.text() === '返回核对').trigger('click')
    expect(reviewDialog().exists()).toBe(false)
    expect(mocks.confirm).not.toHaveBeenCalled()
    await wrapper.get('form').trigger('submit'); await flushPromises()
    await reviewDialog().findAll('button').find(button => button.text() === '确认执行').trigger('click')
    await flushPromises()
    expect(mocks.confirm).toHaveBeenCalledWith('batch-9', { preview_digest: 'fixed-preview', current_password: 'teacher-private-password', reason: '新学期建号入班' })
  })
})

describe('教师批次复核', () => {
  beforeEach(() => { vi.resetAllMocks(); mocks.role = 'teacher'; mocks.routeId = 'batch-9'; mocks.confirm.mockResolvedValue({}); mocks.report.mockResolvedValue({ data: new Blob(['r']) }); mocks.preview.mockResolvedValue({ data: { id: 'new-batch' } }); mocks.previewResetFile.mockResolvedValue({ data: { id: 'new-reset-batch' } }) })
  afterEach(() => wrapper?.unmount())

  it('教师密码复核文案为「当前密码」，批次链接使用教师路径', async () => {
    await mountBatch()
    expect(wrapper.text()).toContain('当前密码')
    expect(wrapper.text()).not.toContain('管理员当前密码')
    expect(wrapper.findAll('a').map(link => link.attributes('href'))).toContain('/teacher/accounts')
    await wrapper.get('textarea').setValue('学生忘记密码')
    await wrapper.get('input[type="password"]').setValue('teacher-private-password')
    await wrapper.get('input[type="checkbox"]').setValue(true)
    mocks.batch.mockResolvedValue({ data: { ...preview, status: 'succeeded' } })
    await wrapper.get('form').trigger('submit'); await flushPromises()
    expect(mocks.confirm).toHaveBeenCalledWith('batch-9', { preview_digest: 'fixed-preview', current_password: 'teacher-private-password', reason: '学生忘记密码' })
  })

  it('绑定教学班的导入批次必须填写原因与当前密码并展示目标教学班', async () => {
    const batch = {
      ...importPreview,
      summary: { selected: 3, reused_accounts: 3, errors: 0 },
      scope: { schema_version: 2, offering_id: 4 },
      offering: { id: 4, code: 'PY-A', name: 'Python A班', status: 'active', read_only: false },
    }
    await mountBatch(batch)
    expect(wrapper.text()).toContain('目标教学班')
    expect(wrapper.text()).toContain('Python A班')
    expect(wrapper.get('textarea').attributes('required')).toBeDefined()
    expect(wrapper.get('input[type="password"]').attributes('required')).toBeDefined()
    expect(wrapper.get('form button').element.disabled).toBe(true)
    await wrapper.get('input[type="checkbox"]').setValue(true)
    expect(wrapper.get('form button').element.disabled).toBe(true)
    await wrapper.get('textarea').setValue('新学期建号入班')
    expect(wrapper.get('form button').element.disabled).toBe(true)
    await wrapper.get('input[type="password"]').setValue('teacher-private-password')
    expect(wrapper.get('form button').element.disabled).toBe(false)
    await wrapper.get('form').trigger('submit'); await flushPromises()
    expect(mocks.confirm).toHaveBeenCalledWith('batch-9', { preview_digest: 'fixed-preview', current_password: 'teacher-private-password', reason: '新学期建号入班' })
  })

  it('教师导入即使未绑定教学班/未标记 class_policy 也要求复核', async () => {
    await mountBatch({ ...importPreview, summary: { selected: 3, reused_accounts: 3, errors: 0 } })
    expect(wrapper.get('textarea').attributes('required')).toBeDefined()
    expect(wrapper.get('input[type="password"]').attributes('required')).toBeDefined()
  })

  it('操作人权限变化文案与角色无关', async () => {
    await mountBatch({ ...importPreview, status: 'failed', error_code: 'ACTOR_UNAVAILABLE' })
    expect(wrapper.text()).toContain('操作人的权限已变化，任务已停止')
    expect(wrapper.text()).not.toContain('管理权限')
  })
})

describe('教师导入预检与高风险重置（H08/H09）', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    mocks.role = 'teacher'; mocks.routeId = 'batch-9'; mocks.confirm.mockResolvedValue({})
    mocks.report.mockResolvedValue({ data: new Blob(['r']) })
    mocks.preview.mockResolvedValue({ data: { id: 'new-batch' } })
    mocks.previewResetFile.mockResolvedValue({ data: { id: 'new-reset-batch' } })
  })
  afterEach(() => wrapper?.unmount())

  const errorBatch = {
    ...importPreview,
    id: 'batch-9',
    total: 2,
    scope: { schema_version: 2, offering_id: 4 },
    summary: { selected: 2, new_accounts: 1, reused_accounts: 1, errors: 1 },
    items: [
      { row_number: 2, data: { student_no: '20261217092', real_name: '周试', class_code: 'CS-01' }, result: { message: '拟新建账号', errors: [] }, status: 'pending' },
      {
        row_number: 3, data: { student_no: '20261217092', real_name: '周试二', class_code: 'CS-01' },
        result: { errors: ['同学号基础资料不一致'], error_details: [{ row: 3, field: 'real_name', code: 'STUDENT_IDENTITY_CONFLICT', message: '同学号基础资料不一致', conflict_with_row: 2 }], conflict_with_row: 2 },
        status: 'pending',
      },
    ],
  }

  it('H08 有错误行时整批不可执行：错误置顶说明冲突行与字段，隐藏密码与确认表单并保持折叠', async () => {
    await mountBatch(errorBatch)
    expect(wrapper.text()).toContain('第 3 行与第 2 行学号相同，姓名不同。')
    expect(wrapper.text()).toContain('尚未写入任何账号')
    expect(wrapper.find('input[type="password"]').exists()).toBe(false)
    expect(wrapper.find('textarea').exists()).toBe(false)
    expect(wrapper.find('.batch-confirm-form').exists()).toBe(false)
    expect(wrapper.find('.batch-confirm-collapsed').exists()).toBe(true)
    expect(wrapper.find('.batch-confirm-collapsed').element.open).toBe(false)
    expect(wrapper.find('.batch-confirm-collapsed input').exists()).toBe(false)
    expect(wrapper.findAll('.batch-table tbody tr')).toHaveLength(2)
    expect(wrapper.findAll('.batch-table tbody tr.is-error')).toHaveLength(1)
    expect(wrapper.get('.batch-table tbody tr.is-error').text()).toContain('第 3 行与第 2 行学号相同，姓名不同。')
    await wrapper.findAll('.batch-filter-tabs button')[1].trigger('click')
    expect(wrapper.findAll('.batch-table tbody tr')).toHaveLength(1)
    expect(wrapper.get('.batch-table tbody tr').text()).toContain('周试二')
    expect(wrapper.text()).toContain('下载修正清单')
    expect(wrapper.text()).toContain('重新上传文件')
  })

  it('H08 字符串 errors 回退展示字段/冲突，下载修正清单与重新上传生成新预检', async () => {
    const legacy = {
      ...errorBatch,
      items: [
        errorBatch.items[0],
        { row_number: 3, data: { student_no: '20261217092', real_name: '周试二' }, result: { errors: ['学号对应账号已禁用'], conflict_with_row: 2 }, status: 'pending' },
      ],
    }
    await mountBatch(legacy)
    expect(wrapper.text()).toContain('学号对应账号已禁用')
    expect(wrapper.text()).toContain('第 3 行与第 2 行冲突')
    await buttonByText(wrapper, '下载修正清单').trigger('click'); await flushPromises()
    expect(mocks.report).toHaveBeenCalledWith('batch-9')
    expect(mocks.downloadBlob).toHaveBeenCalledWith(expect.any(Blob), '名单修正清单.xlsx')
    const file = new File(['synthetic'], 'fixed.xlsx')
    const input = wrapper.get('input[aria-label="重新上传名单文件"]')
    Object.defineProperty(input.element, 'files', { configurable: true, value: [file] })
    await input.trigger('change'); await flushPromises()
    expect(mocks.preview).toHaveBeenCalledOnce()
    const form = mocks.preview.mock.calls[0][0]
    expect(form.get('kind')).toBe('administrative_students')
    expect(form.get('file')).toBe(file)
    expect(form.get('offering_id')).toBe('4')
    expect(mocks.push).toHaveBeenCalledWith('/teacher/batches/new-batch')
  })

  it('H08 零错误预检才展示确认区；成功批次展示逐行结果与下载', async () => {
    await mountBatch({ ...importPreview, scope: { schema_version: 2, offering_id: 4 }, summary: { selected: 2, new_accounts: 1, reused_accounts: 1, errors: 0 } })
    expect(wrapper.find('.batch-confirm-form').exists()).toBe(true)
    expect(wrapper.find('input[type="password"]').exists()).toBe(true)
    await mountBatch({ ...importPreview, status: 'succeeded', summary: { selected: 2, new_accounts: 1, reused_accounts: 1, errors: 0 }, items: [
      { row_number: 1, data: { student_no: '20261217001', real_name: '林同学' }, result: { action: 'create_user', message: '已创建学生账号' }, status: 'succeeded' },
      { row_number: 2, data: { student_no: '20261217002', real_name: '周同学' }, result: { action: 'reuse_user', message: '复用现有账号' }, status: 'succeeded' },
    ] })
    expect(wrapper.find('.batch-confirm-form').exists()).toBe(false)
    expect(wrapper.findAll('.batch-table tbody tr')).toHaveLength(2)
    expect(wrapper.get('.batch-table tbody tr').text()).toContain('已创建学生账号')
    expect(wrapper.findAll('.batch-table tbody tr')[1].text()).toContain('复用现有账号')
    await buttonByText(wrapper, '下载逐行结果').trigger('click'); await flushPromises()
    expect(mocks.downloadBlob).toHaveBeenCalledWith(expect.any(Blob), '名单逐行结果.xlsx')
  })

  it('H09 重置预检成功确认：展示范围/影响/后果/当前密码/原因/勾选，取消不执行且清除密码', async () => {
    const reset = { ...preview, scope: { offering_id: 4 }, offering: { id: 4, code: 'PY-A', name: 'Python A班', status: 'active', read_only: false } }
    await mountBatch(reset)
    const dialog = () => wrapper.get('.ta-dialog')
    expect(dialog().text()).toContain('确认重置学生密码')
    expect(dialog().text()).toContain('Python A班 · PY-A')
    expect(dialog().text()).toContain('已核对的 43 名学生')
    expect(dialog().text()).toContain('执行后旧密码将失效')
    expect(dialog().text()).toContain('当前密码')
    expect(dialog().text()).toContain('范围由预检锁定')
    expect(dialog().find('input[type="password"]').exists()).toBe(true)
    const submit = () => buttonByText(dialog(), '确认执行')
    expect(submit().element.disabled).toBe(true)
    await dialog().get('textarea').setValue('学生忘记密码')
    await dialog().get('input[type="password"]').setValue('teacher-private-password')
    expect(submit().element.disabled).toBe(true)
    await dialog().get('input[type="checkbox"]').setValue(true)
    expect(submit().element.disabled).toBe(false)
    await buttonByText(dialog(), '取消').trigger('click'); await flushPromises()
    expect(wrapper.find('.ta-dialog').exists()).toBe(false)
    expect(mocks.confirm).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('重置预检已通过')
    await buttonByText(wrapper, '打开确认窗口').trigger('click'); await flushPromises()
    expect(dialog().get('input[type="password"]').element.value).toBe('')
    expect(dialog().get('input[type="checkbox"]').element.checked).toBe(false)
    await dialog().get('textarea').setValue('学生忘记密码')
    await dialog().get('input[type="password"]').setValue('teacher-private-password')
    await dialog().get('input[type="checkbox"]').setValue(true)
    mocks.batch.mockResolvedValue({ data: { ...reset, status: 'succeeded' } })
    await dialog().get('form').trigger('submit'); await flushPromises()
    expect(mocks.confirm).toHaveBeenCalledWith('batch-9', { preview_digest: 'fixed-preview', current_password: 'teacher-private-password', reason: '学生忘记密码' })
    expect(wrapper.find('.ta-dialog').exists()).toBe(false)
  })

  it('H09 确认失败保留原因与错误但清除当前密码，且提交中防重入', async () => {
    const reset = { ...preview, scope: { offering_id: 4 }, offering: { id: 4, code: 'PY-A', name: 'Python A班', status: 'active', read_only: false } }
    await mountBatch(reset)
    const dialog = () => wrapper.get('.ta-dialog')
    await dialog().get('textarea').setValue('学生忘记密码')
    await dialog().get('input[type="password"]').setValue('wrong-password')
    await dialog().get('input[type="checkbox"]').setValue(true)
    mocks.confirm.mockRejectedValueOnce({ response: { data: { detail: { message: '当前密码错误' } } } })
    await dialog().get('form').trigger('submit'); await flushPromises()
    expect(mocks.confirm).toHaveBeenCalledOnce()
    expect(dialog().text()).toContain('当前密码错误')
    expect(dialog().get('textarea').element.value).toBe('学生忘记密码')
    expect(dialog().get('input[type="password"]').element.value).toBe('')
    let finish
    mocks.confirm.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
    await dialog().get('input[type="password"]').setValue('teacher-private-password')
    await dialog().get('form').trigger('submit')
    await dialog().get('form').trigger('submit')
    expect(mocks.confirm).toHaveBeenCalledTimes(2)
    mocks.batch.mockResolvedValue({ data: { ...reset, status: 'succeeded' } })
    finish({}); await flushPromises()
    expect(wrapper.find('.ta-dialog').exists()).toBe(false)
  })

  it('H09 跳过的学生行显示已跳过警示徽标，不误标为已核对', async () => {
    const reset = {
      ...preview,
      scope: { offering_id: 4 },
      offering: { id: 4, code: 'PY-A', name: 'Python A班', status: 'active', read_only: false },
      status: 'succeeded',
      items: [
        { row_number: 1, data: { student_no: '001', real_name: '林书瑶' }, status: 'succeeded', result: { message: '密码已重置' } },
        { row_number: 2, data: { student_no: '002', real_name: '赵晨曦' }, status: 'skipped', result: { message: '账号已禁用，跳过' } },
      ],
    }
    await mountBatch(reset)
    const rows = wrapper.findAll('.batch-table tbody tr')
    expect(rows).toHaveLength(2)
    expect(rows[0].get('.ta-badge').text()).toBe('成功')
    expect(rows[1].get('.ta-badge').text()).toBe('已跳过')
    expect(rows[1].get('.ta-badge').classes()).toContain('is-warn')
    expect(rows[1].text()).toContain('账号已禁用，跳过')
    expect(rows[1].text()).not.toContain('已核对')
  })
})
