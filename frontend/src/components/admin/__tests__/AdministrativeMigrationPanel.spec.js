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

const result = (id = 'initial') => ({ data: {
  preview_id: id, summary: { students: 1, assign: 1, unchanged: 0, conflicts: 0 }, items: [],
} })
const nextPage = { data: {
  items: [{ id: 21, name: '新页面', code: 'NEXT', term_name: '春季', active_members: 1 }], total: 21,
} }

async function chooseMapping() {
  administrativeAPI.migrationInventory.mockResolvedValueOnce({ data: {
    items: [{ id: 1, name: '旧班', code: 'OLD', term_name: '秋季', active_members: 1 }], total: 21,
  } })
  const wrapper = mount(Panel, { global: { stubs: {
    DsSelect: { props: ['modelValue'], emits: ['update:modelValue'], template: '<select :value="modelValue" @change="$emit(\'update:modelValue\', $event.target.value)"><slot /></select>' },
    AppIcon: true,
  } } })
  await flushPromises()
  await wrapper.get('input[type="checkbox"]').setValue(true)
  await wrapper.get('select').setValue('10')
  return wrapper
}

async function readyToConfirm() {
  const wrapper = await chooseMapping()
  administrativeAPI.previewMigration.mockResolvedValueOnce(result())
  await wrapper.get('button.btn-primary').trigger('click')
  await flushPromises()
  await wrapper.get('.admin-preview input').setValue('仅针对第一批')
  return wrapper
}

it('翻页后不再展示上一页迟到的预览，更不能送出上一批的确认', async () => {
  const wrapper = await chooseMapping()
  let resolvePreview
  administrativeAPI.previewMigration.mockReturnValueOnce(new Promise(resolve => { resolvePreview = resolve }))
  await wrapper.get('button.btn-primary').trigger('click')
  administrativeAPI.migrationInventory.mockResolvedValueOnce(nextPage)
  await wrapper.get('[aria-label="下一页"]').trigger('click')
  await flushPromises()
  expect(wrapper.text()).toContain('新页面')
  resolvePreview(result('late'))
  await flushPromises()
  expect(wrapper.find('.admin-preview').exists()).toBe(false)
  expect(wrapper.get('button.btn-primary').element.disabled).toBe(true)
  expect(administrativeAPI.confirmMigration).not.toHaveBeenCalled()
  wrapper.unmount()
})

it('翻页加载期间立即失效旧预览，加载失败后只能重试，不能提交旧名单', async () => {
  const wrapper = await readyToConfirm()
  let rejectLoad
  administrativeAPI.migrationInventory.mockReturnValueOnce(new Promise((_, reject) => { rejectLoad = reject }))
  await wrapper.get('[aria-label="下一页"]').trigger('click')
  const duringLoad = wrapper.find('.admin-preview').exists()
  rejectLoad(new Error('断网'))
  await flushPromises()
  expect(duringLoad).toBe(false)
  expect(wrapper.find('.admin-preview').exists()).toBe(false)
  expect(wrapper.find('tbody tr').exists()).toBe(false)
  expect(wrapper.find('[role="alert"]').exists()).toBe(true)
  administrativeAPI.migrationInventory.mockResolvedValueOnce(nextPage)
  await wrapper.get('.admin-section-head button').trigger('click')
  await flushPromises()
  expect(wrapper.text()).toContain('新页面')
  expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  wrapper.unmount()
})

it('重新预览失败时不能继续确认旧快照，新预览成功后仅提交最新编号', async () => {
  const wrapper = await readyToConfirm()
  administrativeAPI.previewMigration.mockRejectedValueOnce(new Error('重试'))
  await wrapper.get('button.btn-primary').trigger('click')
  await flushPromises()
  await wrapper.get('.admin-preview form').trigger('submit')
  await flushPromises()
  expect(administrativeAPI.confirmMigration).not.toHaveBeenCalled()
  administrativeAPI.previewMigration.mockResolvedValueOnce(result('fresh'))
  await wrapper.get('button.btn-primary').trigger('click')
  await flushPromises()
  administrativeAPI.confirmMigration.mockResolvedValueOnce({ data: { assign: 1, unchanged: 0 } })
  await wrapper.get('.admin-preview form').trigger('submit')
  await flushPromises()
  expect(administrativeAPI.confirmMigration).toHaveBeenCalledWith({ preview_id: 'fresh', reason: '仅针对第一批' })
  wrapper.unmount()
})

it('换页后重新选择映射时不沿用上一批原因，必须重新填写', async () => {
  const wrapper = await readyToConfirm()
  administrativeAPI.migrationInventory.mockResolvedValueOnce(nextPage)
  await wrapper.get('[aria-label="下一页"]').trigger('click')
  await flushPromises()
  await wrapper.get('input[type="checkbox"]').setValue(true)
  await wrapper.get('select').setValue('10')
  administrativeAPI.previewMigration.mockResolvedValueOnce(result('second'))
  await wrapper.get('button.btn-primary').trigger('click')
  await flushPromises()
  expect(wrapper.get('.admin-preview input').element.value).toBe('')
  expect(wrapper.get('.admin-preview button').element.disabled).toBe(true)
  wrapper.unmount()
})

it('确认提交时锁定页码，返回成功后刷新失败也不得再次确认同一批', async () => {
  const wrapper = await readyToConfirm()
  let finish
  administrativeAPI.confirmMigration.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
  await wrapper.get('.admin-preview form').trigger('submit')
  await wrapper.get('[aria-label="下一页"]').trigger('click')
  const before = administrativeAPI.migrationInventory.mock.calls.length
  administrativeAPI.migrationInventory.mockRejectedValueOnce(new Error('刷新失败'))
  finish({ data: { assign: 1, unchanged: 0 } })
  await flushPromises()
  expect(before).toBe(1)
  expect(wrapper.text()).toContain('已确认映射')
  expect(wrapper.find('[role="alert"]').exists()).toBe(true)
  expect(wrapper.find('.admin-preview').exists()).toBe(false)
  expect(administrativeAPI.confirmMigration).toHaveBeenCalledTimes(1)
  wrapper.unmount()
})
