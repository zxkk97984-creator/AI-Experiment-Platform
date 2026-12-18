import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import GradebookBindingField from '../GradebookBindingField.vue'

const mocks = vi.hoisted(() => ({ bindingOptions: vi.fn(), changeBinding: vi.fn(), preflight: vi.fn() }))
vi.mock('../../../api/gradebook.js', () => ({ gradebookAPI: mocks }))
vi.mock('../../teacher/gradebook/preflight.js', async (original) => ({
  ...(await original()), requestGradebookPreflight: mocks.preflight,
}))

const CATEGORIES = [
  { key: 'regular', title: '平时成绩', weight_mode: 'equal' },
  { key: 'midterm', title: '期中成绩', weight_mode: 'equal' },
  { key: 'final', title: '期末成绩', weight_mode: 'equal' },
]
const lastEmit = wrapper => wrapper.emitted('update:modelValue')?.at(-1)?.[0]

// 模拟父组件 v-model：把组件 emit 的值回灌成 prop，才能断言受控状态。
async function mountField(props = {}) {
  const wrapper = mount(GradebookBindingField, {
    props: { modelValue: { enabled: true, category_key: null }, ...props },
    global: { stubs: { Teleport: true } },
  })
  await flushPromises()
  await applyEmit(wrapper)
  return wrapper
}

async function applyEmit(wrapper) {
  const value = lastEmit(wrapper)
  if (value) await wrapper.setProps({ modelValue: value })
  await flushPromises()
}

describe('发布任务：计入课程总评与分类', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    mocks.bindingOptions.mockResolvedValue({ data: { categories: CATEGORIES } })
    mocks.preflight.mockResolvedValue(null)
    mocks.changeBinding.mockResolvedValue({})
  })

  it('默认勾选，并读取班级成绩册分类后预选默认分类', async () => {
    const wrapper = await mountField({ offeringId: 10, defaultKey: 'midterm' })
    expect(mocks.bindingOptions).toHaveBeenCalledWith(10)
    expect(wrapper.get('input[type="checkbox"]').element.checked).toBe(true)
    expect(lastEmit(wrapper)).toEqual({ enabled: true, category_key: 'midterm' })
    expect(wrapper.get('select').element.value).toBe('midterm')
  })

  it('没有授课实例时用内置四类兜底，仍可改分类', async () => {
    const wrapper = await mountField({ defaultKey: 'regular' })
    expect(mocks.bindingOptions).not.toHaveBeenCalled()
    expect(lastEmit(wrapper)).toEqual({ enabled: true, category_key: 'regular' })
    await wrapper.get('select').setValue('final')
    expect(lastEmit(wrapper)).toEqual({ enabled: true, category_key: 'final' })
  })

  it('分类接口失败时回退内置四类，不阻塞发布', async () => {
    mocks.bindingOptions.mockRejectedValue(new Error('offline'))
    const wrapper = await mountField({ offeringId: 10, defaultKey: 'final' })
    expect(lastEmit(wrapper)).toEqual({ enabled: true, category_key: 'final' })
    expect(wrapper.get('select').element.options).toHaveLength(4)
  })

  it('取消勾选后不再携带分类', async () => {
    const wrapper = await mountField({ offeringId: 10, defaultKey: 'regular' })
    await wrapper.get('input[type="checkbox"]').setValue(false)
    expect(lastEmit(wrapper)).toEqual({ enabled: false, category_key: null })
    await applyEmit(wrapper)
    expect(wrapper.find('select').exists()).toBe(false)
  })

  it('考试类型变化时跟随新的默认分类，教师改过分类后不再跟随', async () => {
    const wrapper = await mountField({ offeringId: 10, defaultKey: 'regular' })
    await wrapper.setProps({ defaultKey: 'midterm' })
    expect(lastEmit(wrapper)).toEqual({ enabled: true, category_key: 'midterm' })
    await applyEmit(wrapper)
    await wrapper.get('select').setValue('final')
    expect(lastEmit(wrapper)).toEqual({ enabled: true, category_key: 'final' })
    await applyEmit(wrapper)
    await wrapper.setProps({ defaultKey: 'regular' })
    expect(lastEmit(wrapper)).toEqual({ enabled: true, category_key: 'final' })
  })

  it('其他类型考试必须由教师显式选择分类，不自动预选', async () => {
    const wrapper = await mountField({ offeringId: 10, defaultKey: '', requireChoice: true })
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
    expect(wrapper.get('select').element.value).toBe('')
  })

  it.each([
    ['exam', false, 'final'],
    ['assignment', false, 'final'],
    ['exam', true, null],
    ['experiment', false, null],
  ])('%s 默认分类已移除，重新勾选总评时不提交失效分类 (显式选择：%s)', async (kind, requireChoice, expected) => {
    mocks.bindingOptions.mockResolvedValue({ data: { categories: [CATEGORIES[2]], bindings: [] } })
    const wrapper = await mountField({ kind, offeringId: 10, defaultKey: 'regular', requireChoice })
    const toggle = wrapper.get('input[type="checkbox"]')
    await toggle.setValue(false)
    await applyEmit(wrapper)
    await toggle.setValue(true)
    expect(lastEmit(wrapper)).toEqual({ enabled: true, category_key: expected })
    await applyEmit(wrapper)
    expect(wrapper.get('select').element.value).toBe(expected ?? '')
  })

  it('已发布任务的计分归属变更先展示服务端预检影响，确认后携带令牌保存', async () => {
    mocks.bindingOptions.mockResolvedValue({ data: { categories: CATEGORIES, bindings: [{ kind: 'exam', id: 7, enabled: true, category_key: 'midterm' }] } })
    mocks.preflight.mockResolvedValue({
      destructive: true, requiresConfirmation: true, confirmation: 'bind-tok', expiresAt: '2026-12-18T00:15:00Z',
      affectedColumns: [{ key: 'exam-7', title: '期末考试', categoryKey: 'midterm', categoryTitle: '', action: 'move_category', entryCount: 1 }],
      affectedEntries: [{ studentId: 1, studentNo: '0001', studentName: '陈同学', columnTitle: '期末考试', categoryTitle: '', state: 'scored', score: '88.00', reason: '复核调分', action: 'move_category', unpublished: true }],
      affectedEntriesTotal: 1, affectedStudentCount: 1,
      historyBoundary: { message: '官方 v3 保持冻结不变，仅重算草稿。', preserved: true, frozen: true },
    })
    const wrapper = await mountField({ kind: 'exam', offeringId: 10, source: 7, published: true, defaultKey: 'regular' })
    expect(wrapper.get('select').element.value).toBe('midterm')
    await wrapper.get('select').setValue('final')
    await applyEmit(wrapper)
    const save = wrapper.findAll('button').find(button => button.text() === '保存计分归属')
    await save.trigger('click'); await flushPromises()
    expect(mocks.preflight).toHaveBeenCalledWith('binding', 10, { enabled: true, category_key: 'final' }, { bindingKind: 'exam', sourceId: 7 })
    expect(mocks.changeBinding).not.toHaveBeenCalled()
    const impact = wrapper.get('.gb-impact')
    expect(impact.text()).toContain('以下影响范围来自服务端预检结果')
    expect(impact.text()).toContain('期末考试')
    expect(impact.text()).toContain('移入所选分类并重算')
    expect(impact.text()).toContain('陈同学（0001） · 期末考试：已保存分数 88.00 分（备注：复核调分）')
    expect(impact.text()).toContain('官方 v3 保持冻结不变，仅重算草稿。')
    expect(impact.text()).toContain('确认后成绩册草稿会按新的计分归属重算')
    const confirm = wrapper.findAll('button').find(button => button.text().trim() === '确认变更')
    await confirm.trigger('click'); await flushPromises()
    expect(mocks.changeBinding).toHaveBeenCalledWith(10, 'exam', 7, { enabled: true, category_key: 'final', confirmation: 'bind-tok' })
    expect(wrapper.text()).toContain('已更新成绩簿草稿，请核对栏目比例')
    expect(wrapper.find('.gb-impact').exists()).toBe(false)
  })

  it('旧后端没有预检接口时直接提交；409 返回令牌后展示影响并确认重试', async () => {
    mocks.bindingOptions.mockResolvedValue({ data: { categories: CATEGORIES, bindings: [{ kind: 'exam', id: 7, enabled: true, category_key: 'midterm' }] } })
    mocks.preflight.mockResolvedValue(null)
    mocks.changeBinding.mockRejectedValueOnce({ response: { data: { detail: {
      code: 'GRADEBOOK_BINDING_CONFIRM', message: '请确认修改草稿？',
      fields: {
        confirmation: ['tok-409'], confirmation_expires_at: '2026-12-18T00:10:00Z',
        impact: {
          destructive: true, requires_confirmation: true, action: 'disable',
          affected_columns: [{ key: 'exam-7', column_key: 'exam-7', title: '期末考试', category_key: 'midterm', action: 'disable', entry_count: 1 }],
          affected_entries: [{ student_id: 1, student_no: '0001', student_name: '陈同学', column_key: 'exam-7', column_title: '期末考试', category_key: 'midterm', state: 'scored', score: '88.00', reason: null, action: 'deactivate', unpublished: true }],
          affected_entries_total: 1, affected_student_count: 1,
          history_boundary: { message: '官方版本与归档保持不变。' },
        },
        history_boundary: { message: '官方版本与归档保持不变。' },
      },
    } } } }).mockResolvedValueOnce({})
    const wrapper = await mountField({ kind: 'exam', offeringId: 10, source: 7, published: true, defaultKey: 'regular' })
    await wrapper.get('input[type="checkbox"]').setValue(false)
    await applyEmit(wrapper)
    const save = wrapper.findAll('button').find(button => button.text() === '保存计分归属')
    await save.trigger('click'); await flushPromises()
    expect(mocks.changeBinding).toHaveBeenCalledTimes(1)
    expect(mocks.changeBinding.mock.calls[0][3]).toEqual({ enabled: false, category_key: null })
    const impact = wrapper.get('.gb-impact')
    expect(impact.text()).toContain('以下影响范围来自服务端预检结果')
    expect(impact.text()).toContain('取消计入后停用分项')
    expect(impact.text()).toContain('官方版本与归档保持不变。')
    const confirm = wrapper.findAll('button').find(button => button.text().trim() === '确认变更')
    await confirm.trigger('click'); await flushPromises()
    expect(mocks.changeBinding).toHaveBeenCalledTimes(2)
    expect(mocks.changeBinding.mock.calls[1][3]).toEqual({ enabled: false, category_key: null, confirmation: 'tok-409' })
    expect(wrapper.text()).toContain('已更新成绩簿草稿，请核对栏目比例')
  })

  it('计分归属没有变化时不请求预检也不重复保存', async () => {
    mocks.bindingOptions.mockResolvedValue({ data: { categories: CATEGORIES, bindings: [{ kind: 'exam', id: 7, enabled: true, category_key: 'midterm' }] } })
    const wrapper = await mountField({ kind: 'exam', offeringId: 10, source: 7, published: true, defaultKey: 'regular' })
    const save = wrapper.findAll('button').find(button => button.text() === '保存计分归属')
    await save.trigger('click'); await flushPromises()
    expect(mocks.preflight).not.toHaveBeenCalled()
    expect(mocks.changeBinding).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('计分归属没有变化')
  })
})
