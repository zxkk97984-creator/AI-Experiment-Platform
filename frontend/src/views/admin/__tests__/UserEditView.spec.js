import { flushPromises, mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import UserEditView from '../UserEditView.vue'
import { usersAPI } from '../../../api/users.js'

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: vi.fn() }),
  useRoute: () => ({ params: { id: '17' } }),
}))
vi.mock('../../../api/users.js', () => ({ usersAPI: { get: vi.fn(), update: vi.fn() } }))
vi.mock('../../../stores/app.js', () => ({ useAppStore: () => ({ showToast: vi.fn() }) }))
vi.mock('../../../api/accountManagement.js', () => ({ accountAPI: {}, errorMessage: vi.fn() }))

it('只更正院系时不回写旧角色、姓名或登录学号', async () => {
  usersAPI.get.mockResolvedValue({ data: {
    id: 17, username: '007', student_no: '007', role: 'student', real_name: '张同学',
  } })
  const wrapper = mount(UserEditView, { global: { stubs: {
    AppLayout: { template: '<div><slot /></div>' }, CredentialExportPanel: true,
  } } })
  await flushPromises()
  await wrapper.get('#user-department').setValue('工程学院')
  await wrapper.get('#user-reason').setValue(' 信息更正 ')
  await wrapper.get('.form-card').trigger('submit')
  await flushPromises()
  expect(usersAPI.update).toHaveBeenCalledWith(17, { department: '工程学院', reason: '信息更正' })
  wrapper.unmount()
})
