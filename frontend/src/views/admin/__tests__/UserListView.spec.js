import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const pushMock = vi.hoisted(() => vi.fn())
const showToastMock = vi.hoisted(() => vi.fn())

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: pushMock }),
}))

vi.mock('../../../api/users.js', () => ({
  usersAPI: { list: vi.fn(), updateStatus: vi.fn() },
}))

vi.mock('../../../api/accountManagement.js', () => ({
  accountAPI: { previewReset: vi.fn() },
}))

vi.mock('../../../stores/app.js', () => ({
  useAppStore: () => ({ showToast: showToastMock }),
}))

import { accountAPI } from '../../../api/accountManagement.js'
import { usersAPI } from '../../../api/users.js'
import UserListView from '../UserListView.vue'

const users = [
  { id: 1, username: 'student-one', student_no: '20260001', real_name: '张三', role: 'student', status: 'active' },
]

async function mountPage() {
  const wrapper = mount(UserListView, {
    global: {
      stubs: {
        RouterLink: true,
        AppLayout: { template: '<div><slot /></div>' },
        AppIcon: { template: '<svg />' },
      },
    },
  })
  await flushPromises()
  return wrapper
}

describe('管理员用户列表搜索', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    usersAPI.list.mockResolvedValue({ data: { items: users, total: users.length } })
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('按用户名、学号或姓名搜索，并向接口传递去空格后的关键词', async () => {
    vi.useFakeTimers()
    const wrapper = await mountPage()
    usersAPI.list.mockClear()

    const input = wrapper.get('input[aria-label="搜索用户名、学号或姓名"]')
    await input.setValue(' 20260001 ')
    await vi.advanceTimersByTimeAsync(250)
    await flushPromises()

    expect(usersAPI.list).toHaveBeenLastCalledWith({
      page: 1,
      page_size: 20,
      q: '20260001',
      role: undefined,
      status_filter: undefined,
    })
  })

  it('清空关键词后重新加载全部用户', async () => {
    vi.useFakeTimers()
    const wrapper = await mountPage()
    const input = wrapper.get('input[aria-label="搜索用户名、学号或姓名"]')
    await input.setValue('张三')
    await vi.advanceTimersByTimeAsync(250)
    await flushPromises()
    usersAPI.list.mockClear()

    await wrapper.get('button[aria-label="清空搜索"]').trigger('click')
    await vi.advanceTimersByTimeAsync(250)
    await flushPromises()

    expect(usersAPI.list).toHaveBeenLastCalledWith({
      page: 1,
      page_size: 20,
      q: undefined,
      role: undefined,
      status_filter: undefined,
    })
  })

  it.each(['resolve', 'reject'])('快速切换角色，较早响应 %s 不能更换用户或勾选项', async mode => {
    const wrapper = await mountPage()
    const second = { ...users[0], id: 2, username: 'student-two', real_name: '李同学' }
    let resolve, reject
    usersAPI.list.mockReturnValueOnce(new Promise((ok, fail) => { resolve = ok; reject = fail }))
    const role = wrapper.findAll('select')[0]
    await role.setValue('teacher')
    usersAPI.list.mockResolvedValueOnce({ data: { items: [second], total: 1 } })
    await role.setValue('student')
    await flushPromises()
    await wrapper.get('tbody input').setValue(true)
    if (mode === 'resolve') resolve({ data: { items: users, total: 22 } })
    else reject(new Error('过期查询'))
    await flushPromises()
    expect(showToastMock).not.toHaveBeenCalled()
    expect(wrapper.get('tbody').text()).toContain('李同学')
    expect(wrapper.get('tbody input').element.checked).toBe(true)
    expect(wrapper.find('nav.pagination').exists()).toBe(false)
    await wrapper.get('.user-link').trigger('click')
    expect(pushMock).toHaveBeenCalledWith('/admin/users/2/edit')
    wrapper.unmount()
  })

  it('防抖和加载失败时不允许沿用旧行或旧勾选，可按当前条件重试', async () => {
    vi.useFakeTimers()
    const wrapper = await mountPage()
    await wrapper.get('tbody input').setValue(true)
    usersAPI.list.mockRejectedValueOnce(new Error('网络中断'))
    const input = wrapper.get('input[aria-label="搜索用户名、学号或姓名"]')
    await input.setValue('李同学')
    expect(wrapper.find('tbody').exists()).toBe(false)
    expect(wrapper.findAll('.account-actions button').every(b => b.element.disabled)).toBe(true)
    await vi.advanceTimersByTimeAsync(250)
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('加载失败')
    expect(wrapper.find('tbody').exists()).toBe(false)
    expect(wrapper.findAll('.account-actions button').every(b => b.element.disabled)).toBe(true)
    await wrapper.get('[role="alert"] button').trigger('click')
    await flushPromises()
    expect(usersAPI.list).toHaveBeenLastCalledWith(expect.objectContaining({ q: '李同学' }))
    expect(wrapper.get('tbody input').element.checked).toBe(false)
    wrapper.unmount()
  })

  it('状态更新后不足两页，自动回到最后有效页', async () => {
    usersAPI.list.mockResolvedValueOnce({ data: { items: users, total: 21 } })
      .mockResolvedValueOnce({ data: { items: users, total: 21 } })
      .mockResolvedValueOnce({ data: { items: users, total: 21 } })
      .mockResolvedValueOnce({ data: { items: [], total: 20 } })
      .mockResolvedValueOnce({ data: { items: users, total: 20 } })
    const wrapper = await mountPage()
    await wrapper.findAll('select')[1].setValue('active')
    await flushPromises()
    await wrapper.findAll('nav.pagination button')[1].trigger('click')
    await flushPromises()
    await wrapper.get('.actions-cell .btn-danger-outline').trigger('click')
    await flushPromises()
    expect(usersAPI.list).toHaveBeenLastCalledWith(expect.objectContaining({ page: 1, status_filter: 'active' }))
    expect(wrapper.get('tbody').text()).toContain('张三')
    wrapper.unmount()
  })

  it('预览等待中更换筛选，不跳转到先前选择的批次', async () => {
    const wrapper = await mountPage()
    let finish
    accountAPI.previewReset.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
    await wrapper.get('tbody input').setValue(true)
    await wrapper.get('.account-actions button').trigger('click')
    expect(accountAPI.previewReset).toHaveBeenCalledTimes(1)
    await wrapper.findAll('select')[1].setValue('disabled')
    await flushPromises()
    finish({ data: { id: 33 } })
    await flushPromises()
    expect(pushMock).not.toHaveBeenCalled()
    expect(wrapper.get('tbody input').element.checked).toBe(false)
    wrapper.unmount()
  })
})
