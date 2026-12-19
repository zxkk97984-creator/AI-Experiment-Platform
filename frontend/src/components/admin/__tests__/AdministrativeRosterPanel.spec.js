import { beforeEach, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { administrativeAPI, allAdministrativeClasses } from '../../../api/administrative.js'
import { usersAPI } from '../../../api/users.js'
import Panel from '../AdministrativeRosterPanel.vue'
import DsSelect from '../../ui/DsSelect.vue'

vi.mock('../../../api/administrative.js', () => ({
  administrativeAPI: { listStudents: vi.fn(), transferStudents: vi.fn(), removeStudent: vi.fn() },
  allAdministrativeClasses: vi.fn(),
}))
vi.mock('../../../api/users.js', () => ({ usersAPI: { listStudents: vi.fn() } }))

const members = ['甲', '乙'].map((real_name, i) => ({
  id: i + 1, membership_id: i + 1, real_name, status: 'active', student_no: 'E' + (i + 1),
}))
const classes = [{ id: 7, name: '原班' }, { id: 8, name: '目标班' }]
const page = (items = members, total = items.length) => ({ data: { items, total } })
const transfer = wrapper => wrapper.get('.admin-toolbar button[type="button"]')
const select = (wrapper, i, checked = true) => wrapper.findAll('tbody input')[i].setValue(checked)

beforeEach(() => {
  vi.resetAllMocks()
  administrativeAPI.listStudents.mockResolvedValue(page())
  allAdministrativeClasses.mockResolvedValue(classes)
})

async function mountRoster() {
  const wrapper = mount(Panel, {
    props: { klass: { ...classes[0], status: 'active' } },
    global: { components: { DsSelect }, stubs: { teleport: true, RouterLink: true, AppIcon: true } },
  })
  await flushPromises()
  return wrapper
}

it('请求转班目标中改选其他学生，不得悄悄替换转班对象', async () => {
  const wrapper = await mountRoster()
  let finish
  allAdministrativeClasses.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
  await select(wrapper, 0)
  await transfer(wrapper).trigger('click')
  await select(wrapper, 0, false)
  await select(wrapper, 1)
  finish(classes)
  await flushPromises()
  expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
  await transfer(wrapper).trigger('click')
  await flushPromises()
  const dialog = wrapper.get('[role="dialog"]')
  expect(dialog.text()).toContain('乙')
  expect(dialog.text()).toContain('E2')
  await dialog.get('input').setValue('已核准')
  await dialog.get('form').trigger('submit')
  expect(administrativeAPI.transferStudents).not.toHaveBeenCalled()
  wrapper.getComponent(DsSelect).vm.$emit('update:modelValue', 8)
  await flushPromises()
  await dialog.get('form').trigger('submit')
  await flushPromises()
  expect(administrativeAPI.transferStudents).toHaveBeenCalledWith(7, { student_ids: [2], target_class_id: 8, reason: '已核准' })
  wrapper.unmount()
})

it('转班候选迟到时不覆盖更新的移出确认框', async () => {
  const wrapper = await mountRoster()
  let finish
  allAdministrativeClasses.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
  await select(wrapper, 0)
  await transfer(wrapper).trigger('click')
  await wrapper.findAll('tbody tr')[1].get('button[data-action="remove"]').trigger('click')
  finish(classes)
  await flushPromises()
  expect(wrapper.get('[role="dialog"]').text()).toContain('移出：乙')
  wrapper.unmount()
})

it('切换历史关系立即清空选择，加载失败不暴露旧可操作名单，支持原条件重试', async () => {
  const wrapper = await mountRoster()
  await select(wrapper, 0)
  administrativeAPI.listStudents.mockRejectedValueOnce(new Error('加载失败'))
  await wrapper.get('.admin-check input').setValue(true)
  await flushPromises()
  expect(transfer(wrapper).element.disabled).toBe(true)
  expect(wrapper.find('tbody').exists()).toBe(false)
  await wrapper.findAll('button').find(b => b.text().includes('重试')).trigger('click')
  await flushPromises()
  expect(administrativeAPI.listStudents).toHaveBeenLastCalledWith(7, expect.objectContaining({ history: true }))
  expect(wrapper.get('tbody').text()).toContain('甲')
  wrapper.unmount()
})

it('移出末页最后一名学生后重读最后有效页', async () => {
  administrativeAPI.listStudents.mockResolvedValueOnce(page(members, 21))
    .mockResolvedValueOnce(page([members[0]], 21))
    .mockResolvedValueOnce(page([], 20))
    .mockResolvedValueOnce(page([members[1]], 20))
  const wrapper = await mountRoster()
  await wrapper.get('[aria-label="下一页"]').trigger('click')
  await flushPromises()
  await wrapper.get('tbody tr button[data-action="remove"]').trigger('click')
  const dialog = wrapper.get('[role="dialog"]')
  await dialog.get('input').setValue('名单已核实')
  await dialog.get('form').trigger('submit')
  await flushPromises()
  expect(administrativeAPI.listStudents).toHaveBeenLastCalledWith(7, expect.objectContaining({ page: 1 }))
  expect(wrapper.get('tbody').text()).toContain('乙')
  wrapper.unmount()
})

it('修改检索词后既不保留旧候选，也不接收先前搜索的迟到响应', async () => {
  const wrapper = await mountRoster()
  const input = wrapper.get('.admin-toolbar input')
  const search = () => wrapper.get('.admin-toolbar').trigger('submit')
  await input.setValue('甲')
  usersAPI.listStudents.mockResolvedValueOnce(page([members[0]]))
  await search()
  await flushPromises()
  expect(wrapper.get('.admin-candidates').text()).toContain('甲')
  let finish
  usersAPI.listStudents.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
  await search()
  await input.setValue('乙')
  const candidates = wrapper.find('.admin-candidates').exists()
  finish(page([members[0]]))
  await flushPromises()
  expect(candidates).toBe(false)
  expect(wrapper.find('.admin-candidates').exists()).toBe(false)
  wrapper.unmount()
})
