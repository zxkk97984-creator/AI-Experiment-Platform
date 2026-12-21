import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const pushMock = vi.hoisted(() => vi.fn())
const replaceMock = vi.hoisted(() => vi.fn(() => Promise.resolve()))
const showToastMock = vi.hoisted(() => vi.fn())
const routeState = vi.hoisted(() => ({ query: {} }))

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: pushMock, replace: replaceMock }),
  useRoute: () => ({ query: routeState.query }),
}))

vi.mock('../../../api/users.js', () => ({
  usersAPI: { list: vi.fn(), updateStatus: vi.fn() },
}))

vi.mock('../../../api/accountManagement.js', () => ({
  accountAPI: { previewReset: vi.fn() },
  errorMessage: (e) => e?.response?.data?.detail?.message || '操作失败',
}))

vi.mock('../../../stores/app.js', () => ({
  useAppStore: () => ({ showToast: showToastMock }),
}))

import { accountAPI } from '../../../api/accountManagement.js'
import { usersAPI } from '../../../api/users.js'
import UserListView from '../UserListView.vue'

const studentOne = { id: 1, username: 'student-one', student_no: '20260001', real_name: '张三', role: 'student', status: 'active' }
const teacherOne = { id: 9, username: 'teacher-han', student_no: null, real_name: '韩老师', role: 'teacher', status: 'active' }
const users = [studentOne, teacherOne]

async function selectStatus(wrapper, label) {
  await wrapper.get('button[aria-label="按状态筛选"]').trigger('click')
  const option = wrapper.findAll('[role="option"]').find(o => o.text().includes(label))
  expect(option).toBeTruthy()
  await option.trigger('click')
}

async function selectRoleTab(wrapper, label) {
  const tab = wrapper.findAll('.ul-role-tabs .ws-tab').find(t => t.text().includes(label))
  expect(tab).toBeTruthy()
  await tab.trigger('click')
}

async function mountPage({ stubTeleport = true } = {}) {
  const wrapper = mount(UserListView, {
    attachTo: document.body,
    global: {
      stubs: {
        RouterLink: true,
        Teleport: stubTeleport,
        AppLayout: { template: '<div><slot /></div>' },
        AppIcon: { template: '<svg />' },
      },
    },
  })
  await flushPromises()
  return wrapper
}

describe('管理员用户列表（AD02/AD05/AD74/AD77）', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    routeState.query = {}
    sessionStorage.clear()
    usersAPI.list.mockResolvedValue({ data: { items: users, total: users.length } })
    usersAPI.updateStatus.mockResolvedValue({ data: { ...studentOne, status: 'disabled' } })
  })

  afterEach(() => {
    vi.useRealTimers()
    document.body.innerHTML = ''
    document.body.style.overflow = ''
  })

  it('按用户名、学号或姓名搜索，支持 IME 组合输入并传递去空格后的关键词', async () => {
    vi.useFakeTimers()
    const wrapper = await mountPage()
    usersAPI.list.mockClear()

    const input = wrapper.get('input[aria-label="搜索用户名、学号或姓名"]')
    await input.trigger('compositionstart')
    await input.setValue('zhang')
    await vi.advanceTimersByTimeAsync(300)
    expect(usersAPI.list).not.toHaveBeenCalled()

    await input.setValue(' 20260001 ')
    await input.trigger('compositionend')
    await vi.advanceTimersByTimeAsync(250)
    await flushPromises()

    expect(usersAPI.list).toHaveBeenLastCalledWith({
      page: 1,
      page_size: 20,
      q: '20260001',
      role: undefined,
      status_filter: undefined,
    })
    wrapper.unmount()
  })

  it('清空关键词后重新加载全部用户，且非学生无勾选框也无密码重置菜单项', async () => {
    vi.useFakeTimers()
    const wrapper = await mountPage()
    const rows = wrapper.findAll('tbody tr')
    expect(rows).toHaveLength(2)
    expect(rows[0].find('input[type="checkbox"]').exists()).toBe(true)
    expect(rows[1].find('input[type="checkbox"]').exists()).toBe(false)

    // 教师行尾菜单不包含「预览密码重置」
    await rows[1].get('button[aria-haspopup="menu"]').trigger('click')
    const menuItems = wrapper.findAll('[role="menuitem"]').map(m => m.text())
    expect(menuItems).toContain('编辑资料')
    expect(menuItems).not.toContain('预览密码重置')
    expect(menuItems).toContain('禁用账号')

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
    wrapper.unmount()
  })

  it('从 route.query 恢复返回时的搜索词、角色、状态与页码', async () => {
    routeState.query = { q: '张三', role: 'student', status: 'active', page: '2' }
    usersAPI.list.mockResolvedValue({ data: { items: [studentOne], total: 25 } })
    const wrapper = await mountPage()
    expect(wrapper.get('input[aria-label="搜索用户名、学号或姓名"]').element.value).toBe('张三')
    expect(usersAPI.list).toHaveBeenCalledWith({
      page: 2,
      page_size: 20,
      q: '张三',
      role: 'student',
      status_filter: 'active',
    })
    wrapper.unmount()
  })

  it.each(['resolve', 'reject'])('快速切换角色，较早响应 %s 不能更换用户或勾选项', async mode => {
    const wrapper = await mountPage()
    const second = { ...studentOne, id: 2, username: 'student-two', real_name: '李同学' }
    let resolve, reject
    usersAPI.list.mockReturnValueOnce(new Promise((ok, fail) => { resolve = ok; reject = fail }))
    await selectRoleTab(wrapper, '教师')
    usersAPI.list.mockResolvedValueOnce({ data: { items: [second], total: 1 } })
    await selectRoleTab(wrapper, '学生')
    await flushPromises()
    await wrapper.get('tbody input[type="checkbox"]').setValue(true)
    if (mode === 'resolve') resolve({ data: { items: users, total: 22 } })
    else reject(new Error('过期查询'))
    await flushPromises()
    expect(showToastMock).not.toHaveBeenCalled()
    expect(wrapper.get('tbody').text()).toContain('李同学')
    expect(wrapper.get('tbody input[type="checkbox"]').element.checked).toBe(true)
    await wrapper.get('.user-link').trigger('click')
    expect(pushMock).toHaveBeenCalledWith('/admin/users/2/edit')
    wrapper.unmount()
  })

  it('防抖和加载失败时不允许沿用旧行或旧勾选，可按当前条件重试', async () => {
    vi.useFakeTimers()
    const wrapper = await mountPage()
    await wrapper.get('tbody input[type="checkbox"]').setValue(true)
    usersAPI.list.mockRejectedValueOnce(new Error('网络中断'))
    const input = wrapper.get('input[aria-label="搜索用户名、学号或姓名"]')
    await input.setValue('李同学')
    expect(wrapper.find('tbody').exists()).toBe(false)
    expect(wrapper.findAll('.ul-selection-btns button').every(b => b.element.disabled)).toBe(true)
    await vi.advanceTimersByTimeAsync(250)
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('加载失败')
    expect(wrapper.find('tbody').exists()).toBe(false)
    expect(wrapper.findAll('.ul-selection-btns button').every(b => b.element.disabled)).toBe(true)
    await wrapper.get('[role="alert"] button').trigger('click')
    await flushPromises()
    expect(usersAPI.list).toHaveBeenLastCalledWith(expect.objectContaining({ q: '李同学' }))
    expect(wrapper.get('tbody input[type="checkbox"]').element.checked).toBe(false)
    wrapper.unmount()
  })

  it('禁用账号弹出 danger 确认框，展示对象与原因，后端拒绝时显示明确错误', async () => {
    const wrapper = await mountPage({ stubTeleport: false })
    await wrapper.get('tbody tr button[aria-haspopup="menu"]').trigger('click')
    const menuItems = [...document.querySelectorAll('[role="menuitem"]')]
    const disableItem = menuItems.find(m => m.textContent.includes('禁用账号'))
    disableItem.click()
    await flushPromises()

    const dialog = document.querySelector('[role="dialog"]')
    expect(dialog.classList.contains('is-danger')).toBe(true)
    expect(dialog.textContent).toContain('确认禁用张三的账号？')
    expect(dialog.textContent).toContain('20260001')
    expect(document.activeElement).toBe(dialog.querySelector('[data-cancel]'))
    const confirmBtn = () => [...dialog.querySelectorAll('button')].find(b => b.textContent.includes('确认禁用'))
    expect(confirmBtn().disabled).toBe(true)

    const ta = dialog.querySelector('textarea')
    ta.value = '本学期暂停使用'
    ta.dispatchEvent(new Event('input', { bubbles: true }))
    await flushPromises()
    expect(confirmBtn().disabled).toBe(false)

    usersAPI.updateStatus.mockRejectedValueOnce({ response: { data: { detail: { message: '不能禁用或降级最后一个有效管理员' } } } })
    confirmBtn().click()
    await flushPromises()
    expect(dialog.textContent).toContain('不能禁用或降级最后一个有效管理员')
    expect(document.querySelector('[role="dialog"]')).not.toBeNull()
    wrapper.unmount()
  })

  it('状态更新后不足两页，自动回到最后有效页', async () => {
    let listTotal = 21
    usersAPI.list.mockImplementation(async (params = {}) => {
      if (params.page_size === 1) return { data: { items: [], total: listTotal } }
      if (params.page === 2 && listTotal <= 20) return { data: { items: [], total: listTotal } }
      return { data: { items: [studentOne], total: listTotal } }
    })
    const wrapper = await mountPage()
    await selectStatus(wrapper, '正常')
    await flushPromises()
    await wrapper.get('button[aria-label="下一页"]').trigger('click')
    await flushPromises()

    listTotal = 20
    await wrapper.get('tbody tr button[aria-haspopup="menu"]').trigger('click')
    await wrapper.findAll('[role="menuitem"]').find(m => m.text().includes('禁用账号')).trigger('click')
    await wrapper.get('[role="dialog"] textarea').setValue('测试禁用')
    await wrapper.get('[role="dialog"] .ws-btn-danger').trigger('click')
    await flushPromises()

    expect(usersAPI.updateStatus).toHaveBeenCalledWith(1, { status: 'disabled', reason: '测试禁用' })
    expect(usersAPI.list).toHaveBeenCalledWith(expect.objectContaining({ page: 1, page_size: 20, status_filter: 'active' }))
    expect(wrapper.get('tbody').text()).toContain('张三')
    wrapper.unmount()
  })

  it('预览等待中更换筛选，不跳转到先前选择的批次', async () => {
    const wrapper = await mountPage()
    let finish
    accountAPI.previewReset.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
    await wrapper.get('tbody input[type="checkbox"]').setValue(true)
    await wrapper.get('.ul-selection-btns button').trigger('click')
    expect(accountAPI.previewReset).toHaveBeenCalledTimes(1)
    await selectStatus(wrapper, '已禁用')
    await flushPromises()
    finish({ data: { id: 33 } })
    await flushPromises()
    expect(pushMock).not.toHaveBeenCalled()
    expect(wrapper.get('tbody input[type="checkbox"]').element.checked).toBe(false)
    wrapper.unmount()
  })
})
