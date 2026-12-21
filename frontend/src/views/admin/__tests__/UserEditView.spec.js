import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { reactive } from 'vue'
import UserEditView from '../UserEditView.vue'
import { usersAPI } from '../../../api/users.js'
import { administrativeAPI } from '../../../api/administrative.js'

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
vi.mock('../../../api/accountManagement.js', () => ({ accountAPI: { previewReset: vi.fn() }, errorMessage: vi.fn(() => '操作失败') }))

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
    vi.clearAllMocks()
    sessionStorage.clear()
    routeParams.id = '17'
    administrativeAPI.listClasses.mockResolvedValue({ data: { items: [], total: 0 } })
    usersAPI.get.mockResolvedValue({
      data: { id: 17, username: '007', student_no: '007', role: 'student', real_name: '张同学', status: 'active' },
    })
    usersAPI.update.mockResolvedValue({
      data: { id: 17, username: '007', student_no: '007', role: 'student', real_name: '张同学', department: '工程学院', status: 'active' },
    })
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
})
