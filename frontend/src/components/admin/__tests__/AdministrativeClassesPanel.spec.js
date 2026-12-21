import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const { api, routerPush } = vi.hoisted(() => ({
  api: {
    listMajors: vi.fn(),
    createMajor: vi.fn(),
    updateMajor: vi.fn(),
    listClasses: vi.fn(),
    createClass: vi.fn(),
    updateClass: vi.fn(),
  },
  routerPush: vi.fn(),
}))

vi.mock('../../../api/administrative.js', () => ({ administrativeAPI: api }))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: routerPush }) }))

import AdministrativeClassesPanel from '../AdministrativeClassesPanel.vue'

const wrappers = []
const majors = [{ id: 1, code: 'DATA', name: '大数据专业', status: 'active' }]
const classes = [
  { id: 11, code: 'DATA-2024-01', name: '大数据 1 班', major_id: 1, major: majors[0], entry_year: 2024, status: 'active', student_count: 10 },
  { id: 12, code: 'DATA-2024-02', name: '大数据 2 班', major_id: 1, major: majors[0], entry_year: 2024, status: 'active', student_count: 0 },
]

async function mountPanel(props = {}) {
  const wrapper = mount(AdministrativeClassesPanel, {
    attachTo: document.body,
    props,
    global: {
      stubs: {
        RouterLink: true,
        AppIcon: true,
        AdministrativeRosterPanel: { template: '<div class="stub-roster">成员名单内容</div>' },
      },
    },
  })
  wrappers.push(wrapper)
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  vi.resetAllMocks()
  api.listMajors.mockResolvedValue({ data: { items: majors, total: majors.length } })
  api.listClasses.mockResolvedValue({ data: { items: classes, total: classes.length } })
})

afterEach(() => {
  wrappers.splice(0).forEach(w => w.unmount())
  document.body.innerHTML = ''
})

describe('专业与行政班面板（AD14–AD16）', () => {
  it('展示行政班列表与无在用专业时的明确提示', async () => {
    api.listMajors.mockResolvedValueOnce({ data: { items: [], total: 0 } })
    api.listClasses.mockResolvedValueOnce({ data: { items: [], total: 0 } })
    const wrapper = await mountPanel()
    expect(wrapper.text()).toContain('尚未建立在用专业')
    const createBtn = wrapper.findAll('button').find(b => b.text().includes('新建行政班'))
    expect(createBtn.element.disabled).toBe(true)
  })

  it('归档仍有有效成员的行政班时明确展示阻止原因并禁止提交', async () => {
    const wrapper = await mountPanel()
    const firstRow = wrapper.findAll('tbody tr')[0]
    await firstRow.findAll('button').find(b => b.text() === '编辑').trigger('click')
    await flushPromises()

    const dialog = document.body.querySelector('[role="dialog"]')
    expect(dialog.textContent).toContain('当前还有 10 名有效成员')
    const statusSelect = dialog.querySelector('select[id$="-status"]')
    statusSelect.value = 'archived'
    statusSelect.dispatchEvent(new Event('change', { bubbles: true }))
    const reasonInput = dialog.querySelector('input[id$="-reason"]')
    reasonInput.value = '尝试归档'
    reasonInput.dispatchEvent(new Event('input', { bubbles: true }))
    await flushPromises()
    expect(dialog.querySelector('[role="alert"]')?.textContent).toContain('当前仍有 10 名有效成员，无法直接归档')
    const saveBtn = [...dialog.querySelectorAll('button')].find(b => b.textContent.trim() === '保存修改')
    expect(saveBtn.disabled).toBe(true)
    dialog.querySelector('form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    await flushPromises()
    expect(api.updateClass).not.toHaveBeenCalled()
  })

  it('归档仍有在用行政班的专业时明确展示阻止原因并禁止提交', async () => {
    api.listClasses
      .mockResolvedValueOnce({ data: { items: classes, total: classes.length } })
      .mockResolvedValueOnce({ data: { items: [classes[0]], total: 2 } })
    const wrapper = await mountPanel()
    await wrapper.findAll('button').find(b => b.text().includes('维护专业目录')).trigger('click')
    await flushPromises()
    const editBtn = [...document.body.querySelectorAll('.admin-options button')].find(b => b.textContent.trim() === '编辑')
    editBtn.click()
    await flushPromises()

    const dialogs = document.body.querySelectorAll('[role="dialog"]')
    const dialog = dialogs[dialogs.length - 1]
    const statusSelect = dialog.querySelector('select[id$="-status"]')
    statusSelect.value = 'archived'
    statusSelect.dispatchEvent(new Event('change', { bubbles: true }))
    const reasonInput = dialog.querySelector('input[id$="-reason"]')
    reasonInput.value = '尝试归档专业'
    reasonInput.dispatchEvent(new Event('input', { bubbles: true }))
    await flushPromises()
    expect(dialog.querySelector('[role="alert"]')?.textContent).toContain('该专业下仍有 2 个在用行政班，无法直接归档')
    const saveBtn = [...dialog.querySelectorAll('button')].find(b => b.textContent.trim() === '保存修改')
    expect(saveBtn.disabled).toBe(true)
    dialog.querySelector('form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    await flushPromises()
    expect(api.updateMajor).not.toHaveBeenCalled()
  })

  it('点击成员在右侧抽屉中打开行政班成员名单', async () => {
    const wrapper = await mountPanel()
    await wrapper.findAll('tbody tr')[0].findAll('button').find(b => b.text() === '成员').trigger('click')
    await flushPromises()
    const drawer = document.body.querySelector('[role="dialog"]')
    expect(drawer.textContent).toContain('大数据 1 班 · 成员')
    expect(drawer.querySelector('.stub-roster')).not.toBeNull()
  })
})
