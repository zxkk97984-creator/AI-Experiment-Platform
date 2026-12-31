import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { reactive } from 'vue'
import UserEditView from '../UserEditView.vue'
import { usersAPI } from '../../../api/users.js'
import { administrativeAPI } from '../../../api/administrative.js'
import { accountAPI } from '../../../api/accountManagement.js'
import {
  canSavePending,
  clearDraftSources,
  hasDirtyDrafts,
  registerDraftSource,
  requestNavigation,
  saveDirtyAndLeave,
  useLeaveGuard,
} from '../../../composables/useLeaveGuard.js'

const pushMock = vi.hoisted(() => vi.fn())
const replaceMock = vi.hoisted(() => vi.fn(() => Promise.resolve()))
const showToastMock = vi.hoisted(() => vi.fn())
const routeParams = vi.hoisted(() => ({ id: '17' }))

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: pushMock, replace: replaceMock }),
  useRoute: () => reactive({ params: routeParams }),
  onBeforeRouteLeave: vi.fn(),
}))
vi.mock('../../../api/users.js', () => ({
  usersAPI: { get: vi.fn(), create: vi.fn(), update: vi.fn(), resetPassword: vi.fn() },
}))
vi.mock('../../../api/administrative.js', () => ({
  administrativeAPI: { listClasses: vi.fn() },
}))
vi.mock('../../../stores/app.js', () => ({ useAppStore: () => ({ showToast: showToastMock }) }))
vi.mock('../../../api/accountManagement.js', () => ({
  accountAPI: { previewReset: vi.fn(), policy: vi.fn() },
  errorMessage: vi.fn(() => '操作失败'),
}))

function mountPage() {
  return mount(UserEditView, {
    global: {
      stubs: {
        AppLayout: { template: '<div><slot /></div>' },
        AppIcon: { template: '<svg />' },
        RouterLink: true,
        Teleport: true,
        CredentialExportPanel: true,
      },
    },
  })
}

async function pickRole(wrapper, label) {
  await wrapper.get('#user-role').trigger('click')
  const option = wrapper.findAll('[role="option"]').find(o => o.text().trim() === label)
  expect(option).toBeTruthy()
  await option.trigger('click')
}

describe('管理员用户创建与编辑（AD03/AD04）', () => {
  beforeEach(() => {
    clearDraftSources()
    vi.clearAllMocks()
    sessionStorage.clear()
    routeParams.id = '17'
    accountAPI.policy.mockResolvedValue({ data: { encryption_ready: true, temporary_days: 7 } })
    administrativeAPI.listClasses.mockResolvedValue({ data: { items: [], total: 0 } })
    usersAPI.get.mockResolvedValue({
      data: { id: 17, username: '007', student_no: '007', role: 'student', real_name: '张同学', status: 'active' },
    })
    usersAPI.update.mockResolvedValue({
      data: { id: 17, username: '007', student_no: '007', role: 'student', real_name: '张同学', department: '工程学院', status: 'active' },
    })
  })

  it('临时加载失败时不谎报用户不存在，可原地重试且不显示可提交的空表单', async () => {
    usersAPI.get.mockRejectedValueOnce({ response: { status: 503 } })
    const wrapper = mountPage()
    try {
      await flushPromises()
      expect(pushMock).not.toHaveBeenCalled()
      expect(wrapper.get('[role="alert"]').text()).toContain('用户资料加载失败')
      expect(wrapper.find('.form-card').exists()).toBe(false)
      await wrapper.get('[role="alert"] button').trigger('click')
      await flushPromises()
      expect(usersAPI.get).toHaveBeenCalledTimes(2)
      expect(wrapper.get('#user-real_name').element.value).toBe('张同学')
    } finally { wrapper.unmount() }
  })

  it.each([[403, '无权查看该用户资料'], [404, '用户不存在']])('只有已确认的 %s 结果才提示后返回目录', async (status, message) => {
    usersAPI.get.mockRejectedValueOnce({ response: { status } })
    const wrapper = mountPage()
    try {
      await flushPromises()
      expect(showToastMock).toHaveBeenCalledWith(message, 'error')
      expect(pushMock).toHaveBeenCalledWith('/admin/users')
    } finally { wrapper.unmount() }
  })

  it('只更正院系时不回写旧角色、姓名或登录学号，也不提交密码', async () => {
    const wrapper = mountPage()
    await flushPromises()
    await wrapper.get('#user-department').setValue('工程学院')
    await wrapper.get('#user-reason').setValue(' 信息更正 ')
    await wrapper.get('.form-card').trigger('submit')
    await flushPromises()
    expect(usersAPI.update).toHaveBeenCalledWith(17, { department: '工程学院', reason: '信息更正' })
    expect(usersAPI.update.mock.calls[0][1]).not.toHaveProperty('password')
    wrapper.unmount()
  })

  it('创建模式切换角色会清空旧密码与敏感输入，并保留管理员未分班学生例外', async () => {
    routeParams.id = 'new'
    usersAPI.create.mockResolvedValue({ data: { id: 88, username: '20260088', student_no: '20260088', role: 'student', real_name: '新学生' } })
    const wrapper = mountPage()
    await flushPromises()

    await pickRole(wrapper, '教师')
    await wrapper.get('#user-username').setValue('teacher_han')
    await wrapper.get('#user-password').setValue('TempSecret123!')
    expect(wrapper.get('#user-password').element.value).toBe('TempSecret123!')

    // 切回学生再切回教师，旧密码必须已被清空
    await pickRole(wrapper, '学生')
    await pickRole(wrapper, '教师')
    expect(wrapper.get('#user-password').element.value).toBe('')

    // 切回学生不选行政班也能创建
    await pickRole(wrapper, '学生')
    await wrapper.get('#user-real_name').setValue('新学生')
    await wrapper.get('#user-student_no').setValue('20260088')
    await wrapper.get('.form-card').trigger('submit')
    await flushPromises()
    expect(usersAPI.create).toHaveBeenCalledWith(expect.objectContaining({
      role: 'student',
      student_no: '20260088',
      real_name: '新学生',
      password: undefined,
    }))
    expect(usersAPI.create.mock.calls[0][0]).not.toHaveProperty('administrative_class_id')
    wrapper.unmount()
  })

  it.each([['教师', 'teacher'], ['管理员', 'admin']])('创建%s后只提交一次，不把已落库的资料当作未保存草稿', async (label, role) => {
    routeParams.id = 'new'
    sessionStorage.setItem('adm_users_return_query', JSON.stringify({ q: '许', role }))
    const saved = { id: 88, username: 'new_user', real_name: '许老师', role, status: 'active' }
    let finish
    usersAPI.create.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    const wrapper = mountPage()
    try {
      await flushPromises()
      await pickRole(wrapper, label)
      await wrapper.get('#user-real_name').setValue(' 许老师 ')
      await wrapper.get('#user-username').setValue('new_user')
      await wrapper.get('#user-password').setValue('FixtureOnly123!')
      await wrapper.get('.form-card').trigger('submit')
      await wrapper.get('.form-card').trigger('submit')
      expect(usersAPI.create).toHaveBeenCalledTimes(1)
      expect(hasDirtyDrafts()).toBe(true)
      expect(pushMock).not.toHaveBeenCalled()
      finish({ data: saved })
      await flushPromises()
      expect(hasDirtyDrafts()).toBe(false)
      expect(useLeaveGuard().state.open).toBe(false)
      expect(pushMock).toHaveBeenCalledWith({ path: '/admin/users', query: { q: '许', role } })
    } finally { wrapper.unmount() }
  })

  it('创建学生后以接口确认的学号、姓名和院系为准，能进入该学生的初始凭据交付页面', async () => {
    routeParams.id = 'new'
    usersAPI.create.mockResolvedValueOnce({ data: { id: 88, role: 'student', username: '2026088', student_no: '2026088', real_name: '许同学', department: '工程学院' } })
    const wrapper = mountPage()
    try {
      await flushPromises()
      await wrapper.get('#user-real_name').setValue(' 许同学 ')
      await wrapper.get('#user-student_no').setValue(' 2026088 ')
      await wrapper.get('#user-department').setValue(' 工程学院 ')
      await wrapper.get('.form-card').trigger('submit')
      await flushPromises()
      expect(replaceMock).toHaveBeenCalledWith('/admin/users/88/edit')
      expect(hasDirtyDrafts()).toBe(false)
      expect(wrapper.get('#user-student_no').element.value).toBe('2026088')
    } finally { wrapper.unmount() }
  })

  it('更新后以接口确认的资料为准，不把同时更新的姓名误当未保存修改，其他草稿仍受保护', async () => {
    const wrapper = mountPage()
    const unregister = registerDraftSource('unrelated', { label: '另一份草稿', isDirty: () => true })
    try {
      await flushPromises()
      usersAPI.update.mockResolvedValueOnce({ data: { id: 17, username: '007', student_no: '007', role: 'student', real_name: '新姓名', department: '工程学院' } })
      await wrapper.get('#user-department').setValue('工程学院')
      await wrapper.get('.form-card').trigger('submit')
      await flushPromises()
      expect(usersAPI.update).toHaveBeenCalledWith(17, { department: '工程学院', reason: null })
      expect(wrapper.get('#user-real_name').element.value).toBe('新姓名')
      expect(pushMock).not.toHaveBeenCalled()
      expect(useLeaveGuard().state.dirtyLabels).toEqual(['另一份草稿'])
    } finally { unregister(); wrapper.unmount() }
  })

  it('保存被拒绝时保留原表单和离开保护，修正后还能重试', async () => {
    routeParams.id = 'new'
    usersAPI.create.mockRejectedValueOnce({ response: { data: { detail: { message: '学号已存在' } } } })
    const wrapper = mountPage()
    try {
      await flushPromises()
      await wrapper.get('#user-real_name').setValue('许同学')
      await wrapper.get('#user-student_no').setValue('007')
      await wrapper.get('.form-card').trigger('submit')
      await flushPromises()
      expect(wrapper.text()).toContain('学号已存在')
      expect(hasDirtyDrafts()).toBe(true)
      expect(wrapper.get('#user-student_no').element.value).toBe('007')
      expect(pushMock).not.toHaveBeenCalled()
      expect(replaceMock).not.toHaveBeenCalled()
      usersAPI.create.mockResolvedValueOnce({ data: { id: 88, role: 'student', student_no: '008', username: '008', real_name: '许同学' } })
      await wrapper.get('#user-student_no').setValue('008')
      await wrapper.get('.form-card').trigger('submit')
      await flushPromises()
      expect(replaceMock).toHaveBeenCalledWith('/admin/users/88/edit')
      expect(hasDirtyDrafts()).toBe(false)
    } finally { wrapper.unmount() }
  })

  it('编辑模式调整角色必须填写原因并经独立 danger 确认弹窗', async () => {
    const wrapper = mountPage()
    await flushPromises()
    await pickRole(wrapper, '教师')
    await wrapper.get('.form-card').trigger('submit')
    expect(usersAPI.update).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('请填写操作原因')

    await wrapper.get('#user-reason').setValue('转任助教教师')
    await wrapper.get('.form-card').trigger('submit')
    expect(usersAPI.update).not.toHaveBeenCalled()
    const dialog = wrapper.get('[role="dialog"]')
    expect(dialog.classes()).toContain('is-danger')
    expect(dialog.text()).toContain('确认调整用户角色？')

    await dialog.get('.ws-btn-danger').trigger('click')
    await flushPromises()
    expect(usersAPI.update).toHaveBeenCalledWith(17, { role: 'teacher', student_no: null, reason: '转任助教教师' })
    wrapper.unmount()
  })

  it('新建用户时加密密钥未配置会提示并禁用学生提交，教师/管理员创建不受影响', async () => {
    routeParams.id = 'new'
    accountAPI.policy.mockResolvedValueOnce({ data: { encryption_ready: false, temporary_days: 7 } })
    const wrapper = mountPage()
    try {
      await flushPromises()
      expect(accountAPI.policy).toHaveBeenCalledTimes(1)
      const alert = wrapper.get('.ue-key-alert')
      expect(alert.text()).toContain('独立加密密钥尚未配置')
      expect(alert.text()).toContain('教师/管理员创建不受影响')
      const submit = wrapper.get('.form-card button[type="submit"]')
      expect(submit.element.disabled).toBe(true)

      await pickRole(wrapper, '教师')
      expect(wrapper.find('.ue-key-alert').exists()).toBe(false)
      expect(submit.element.disabled).toBe(false)

      await pickRole(wrapper, '管理员')
      expect(wrapper.find('.ue-key-alert').exists()).toBe(false)
      expect(submit.element.disabled).toBe(false)

      await pickRole(wrapper, '学生')
      expect(wrapper.get('.ue-key-alert').text()).toContain('独立加密密钥尚未配置')
      expect(submit.element.disabled).toBe(true)
    } finally { wrapper.unmount() }
  })

  it('新建用户策略读取失败时静默容错，不阻断表单提交', async () => {
    routeParams.id = 'new'
    accountAPI.policy.mockRejectedValueOnce(new Error('policy unavailable'))
    const wrapper = mountPage()
    try {
      await flushPromises()
      expect(wrapper.find('.ue-key-alert').exists()).toBe(false)
      expect(wrapper.get('.form-card button[type="submit"]').element.disabled).toBe(false)
    } finally { wrapper.unmount() }
  })

  it('离开确认框支持保存后离开，保存成功更新基线且不重复触发路由跳转', async () => {
    const wrapper = mountPage()
    try {
      await flushPromises()
      await wrapper.get('#user-department').setValue('工程学院')
      expect(hasDirtyDrafts()).toBe(true)
      const navigate = vi.fn()
      expect(requestNavigation(navigate, { actionLabel: '切换页面' })).toBe(false)
      expect(useLeaveGuard().state.open).toBe(true)
      expect(canSavePending()).toBe(true)

      await saveDirtyAndLeave()
      await flushPromises()
      expect(usersAPI.update).toHaveBeenCalledWith(17, { department: '工程学院', reason: null })
      expect(useLeaveGuard().state.open).toBe(false)
      expect(hasDirtyDrafts()).toBe(false)
      expect(pushMock).not.toHaveBeenCalled()
      expect(navigate).toHaveBeenCalledTimes(1)
    } finally { wrapper.unmount() }
  })

  it('保存后离开同样需要确认角色变更，取消后保留草稿且不会触发写入', async () => {
    const wrapper = mountPage()
    try {
      await flushPromises()
      await pickRole(wrapper, '教师')
      await wrapper.get('#user-reason').setValue('转任助教教师')
      const navigate = vi.fn()
      requestNavigation(navigate)
      const cancelled = saveDirtyAndLeave()
      await flushPromises()
      expect(usersAPI.update).not.toHaveBeenCalled()
      expect(wrapper.get('[role="dialog"]').text()).toContain('确认调整用户角色')
      await wrapper.get('[role="dialog"] [data-cancel]').trigger('click')
      await cancelled
      expect(navigate).not.toHaveBeenCalled()
      expect(hasDirtyDrafts()).toBe(true)
      expect(useLeaveGuard().state.open).toBe(true)
      expect(useLeaveGuard().state.busy).toBe(false)
      const saved = saveDirtyAndLeave()
      await flushPromises()
      expect(usersAPI.update).not.toHaveBeenCalled()
      await wrapper.get('[role="dialog"] .ws-btn-danger').trigger('click')
      await saved
      await flushPromises()
      expect(usersAPI.update).toHaveBeenCalledTimes(1)
      expect(usersAPI.update).toHaveBeenCalledWith(17, { role: 'teacher', student_no: null, reason: '转任助教教师' })
      expect(navigate).toHaveBeenCalledTimes(1)
      expect(pushMock).not.toHaveBeenCalled()
    } finally { wrapper.unmount() }
  })

  it('离开确认框保存失败或校验不通过时留在原页并展示错误', async () => {
    const wrapper = mountPage()
    try {
      await flushPromises()
      await wrapper.get('#user-department').setValue('软件学院')
      usersAPI.update.mockRejectedValueOnce({
        response: { data: { detail: { message: '院系保存被拒绝' } } },
      })
      const navigate = vi.fn()
      expect(requestNavigation(navigate, { actionLabel: '切换页面' })).toBe(false)
      await saveDirtyAndLeave()
      await flushPromises()
      expect(useLeaveGuard().state.open).toBe(true)
      expect(useLeaveGuard().state.error).toContain('院系保存被拒绝')
      expect(hasDirtyDrafts()).toBe(true)
      expect(navigate).not.toHaveBeenCalled()
      expect(wrapper.get('#user-department').element.value).toBe('软件学院')
    } finally { wrapper.unmount() }
  })

  it('新建用户缺少必填项时保存后离开被校验拦截并保留错误', async () => {
    routeParams.id = 'new'
    const wrapper = mountPage()
    try {
      await flushPromises()
      await wrapper.get('#user-real_name').setValue('许同学')
      const navigate = vi.fn()
      expect(requestNavigation(navigate, { actionLabel: '切换页面' })).toBe(false)
      await saveDirtyAndLeave()
      await flushPromises()
      expect(useLeaveGuard().state.open).toBe(true)
      expect(useLeaveGuard().state.error).toContain('学生必须填写学号')
      expect(usersAPI.create).not.toHaveBeenCalled()
      expect(navigate).not.toHaveBeenCalled()
    } finally { wrapper.unmount() }
  })

  it('重置非学生账号密码后即时刷新右栏密码状态', async () => {
    usersAPI.get.mockResolvedValue({
      data: { id: 17, username: 't_wang', role: 'teacher', real_name: '王老师', status: 'active' },
    })
    usersAPI.resetPassword.mockResolvedValue({
      data: {
        id: 17,
        username: 't_wang',
        role: 'teacher',
        real_name: '王老师',
        status: 'active',
        must_change_password: true,
        temporary_password_expires_at: '2026-12-31T08:00:00Z',
      },
    })
    const wrapper = mountPage()
    try {
      await flushPromises()
      expect(wrapper.text()).not.toContain('需首次改密')
      await wrapper.get('#reset-current-pwd').setValue('admin-current')
      await wrapper.get('#reset-new-pwd').setValue('TempSecret123!')
      await wrapper.get('#reset-reason').setValue('忘记密码，核实身份后重置')
      await wrapper.get('.ue-reset-form').trigger('submit')
      const dialog = wrapper.get('[role="dialog"]')
      await dialog.get('.ws-btn-danger').trigger('click')
      await flushPromises()
      expect(usersAPI.resetPassword).toHaveBeenCalledWith(17, {
        current_password: 'admin-current',
        password: 'TempSecret123!',
        reason: '忘记密码，核实身份后重置',
      })
      expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
      expect(wrapper.text()).toContain('需首次改密')
      expect(wrapper.text()).toContain('临时密码截止')
    } finally { wrapper.unmount() }
  })
})
