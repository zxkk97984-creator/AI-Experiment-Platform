import { beforeEach, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
vi.mock('../../../api/administrative.js', () => ({
  administrativeAPI: { migrationInventory: vi.fn(), previewMigration: vi.fn(), confirmMigration: vi.fn() },
  allAdministrativeClasses: vi.fn(),
}))
import { administrativeAPI, allAdministrativeClasses } from '../../../api/administrative.js'
import Panel from '../AdministrativeMigrationPanel.vue'

beforeEach(() => {
  vi.clearAllMocks()
  administrativeAPI.migrationInventory.mockResolvedValue({ data: {
    items: [{ id: 1, name: '旧班', code: 'OLD', term_name: '秋季', active_members: 1 }], total: 1,
  } })
  allAdministrativeClasses.mockResolvedValue([{ id: 10, name: '二班', code: 'NEW', entry_year: 2024 }])
})

it('逐人选择变化保留服务器统计，重新预览成功前禁止确认', async () => {
  administrativeAPI.previewMigration.mockResolvedValueOnce({ data: {
    preview_id: 'first', summary: { students: 1, assign: 0, unchanged: 0, conflicts: 2 },
    items: [{ student_id: 4, real_name: '学生', action: 'conflict', candidate_class_ids: [10] }],
  } }).mockResolvedValueOnce({ data: {
    preview_id: 'second', summary: { students: 1, assign: 1, unchanged: 0, conflicts: 0 }, items: [],
  } })
  const wrapper = mount(Panel, { global: { stubs: {
    DsSelect: { props: ['modelValue'], emits: ['update:modelValue'], template: '<select :value="modelValue" @change="$emit(\'update:modelValue\', $event.target.value)"><slot /></select>' },
  } } })
  await flushPromises()
  await wrapper.find('input[type="checkbox"]').setValue(true)
  await wrapper.find('select').setValue('10')
  const preview = () => wrapper.findAll('button').find(b => /预览/.test(b.text()))
  await preview().trigger('click')
  await flushPromises()
  await wrapper.find('.admin-preview select').setValue('10')
  await wrapper.find('.admin-preview input').setValue('已核对归属')
  expect(wrapper.text()).toContain('待处理 2 人')
  expect(wrapper.text()).toContain('归属选择已修改，请重新预览')
  expect(wrapper.find('.admin-preview button').element.disabled).toBe(true)
  await preview().trigger('click')
  await flushPromises()
  expect(administrativeAPI.previewMigration).toHaveBeenLastCalledWith({ mappings: [{ legacy_class_id: 1, administrative_class_id: 10 }], assignments: [{ student_id: 4, administrative_class_id: 10 }] })
  expect(wrapper.find('.admin-preview button').element.disabled).toBe(false)
  administrativeAPI.confirmMigration.mockResolvedValue({ data: { assign: 1, unchanged: 0 } })
  await wrapper.find('.admin-preview form').trigger('submit')
  await flushPromises()
  expect(administrativeAPI.confirmMigration).toHaveBeenCalledWith({ preview_id: 'second', reason: '已核对归属' })
  expect(wrapper.find('.admin-preview').exists()).toBe(false)
  wrapper.unmount()
})
