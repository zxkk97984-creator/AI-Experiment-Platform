import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import BatchDetailView from '../BatchDetailView.vue'

const mocks = vi.hoisted(() => ({ batch: vi.fn(), confirm: vi.fn(), role: 'admin' }))
vi.mock('../../../api/accountManagement.js', async (original) => ({ ...await original(), accountAPI: mocks }))
vi.mock('../../../stores/auth.js', () => ({ useAuthStore: () => ({ get role() { return mocks.role }, user: { id: 7 } }) }))
vi.mock('vue-router', () => ({ useRoute: () => ({ params: { id: 'batch-9' } }) }))
const RouterLinkStub = { props: ['to'], template: '<a :href="to"><slot /></a>' }

const preview = { id: 'batch-9', actor_id: 7, kind: 'password_reset', status: 'preview', total: 45, preview_digest: 'fixed-preview', summary: { selected: 45, eligible: 43, skipped: 2, errors: 0 }, items: [{ row_number: 1, data: { student_no: '001', real_name: '陈同学' }, result: { message: '可重置' }, status: 'pending' }] }
const importPreview = { ...preview, kind: 'administrative_students', total: 3, summary: { selected: 3, new_accounts: 2, reused_accounts: 1, errors: 0 }, items: [{ row_number: 1, data: { student_no: '002', real_name: '林同学' }, result: { message: '将创建账号' }, status: 'pending' }] }
let wrapper
async function mountBatch(data = preview) {
  mocks.batch.mockResolvedValue({ data })
  wrapper = mount(BatchDetailView, { global: { stubs: { AppLayout: { template: '<div><slot /></div>' }, RouterLink: RouterLinkStub } } })
  await flushPromises()
  return wrapper
}
const reviewDialog = () => wrapper.find('.review-dialog')

describe('管理批次确认', () => {
  beforeEach(() => { vi.resetAllMocks(); mocks.role = 'admin'; mocks.confirm.mockResolvedValue({}) })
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

  it('存在预检错误即使勾选确认也无法执行', async () => {
    await mountBatch({ ...preview, kind: 'students', summary: { errors: 1 }, items: [{ ...preview.items[0], result: { errors: ['学号对应账号已禁用'] } }] })
    await wrapper.get('input[type="checkbox"]').setValue(true)
    expect(wrapper.get('form button').element.disabled).toBe(true)
    await wrapper.get('form button').trigger('click')
    expect(mocks.confirm).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('学号对应账号已禁用')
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

  it('管理员未绑定教学班的导入保持旧行为：仅勾选确认（批量建号仍需二次确认）', async () => {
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
})

describe('批量自动建班二次确认', () => {
  beforeEach(() => { vi.resetAllMocks(); mocks.role = 'teacher'; mocks.confirm.mockResolvedValue({}) })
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
  beforeEach(() => { vi.resetAllMocks(); mocks.role = 'teacher'; mocks.confirm.mockResolvedValue({}) })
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
