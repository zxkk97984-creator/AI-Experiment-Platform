import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { labsAPI } from '../../../api/labs.js'
import LabDatasetPicker from '../LabDatasetPicker.vue'

vi.mock('../../../api/labs.js', () => ({
  labsAPI: { listDatasets: vi.fn(), getDataset: vi.fn(), uploadDataset: vi.fn() },
}))

const ready = (id, task_type = 'tabular_classification') => ({ id, task_type, name: '样例' + id, status: 'ready' })
const list = { data: { items: [ready(1), ready(2, 'tabular_regression')], total: 2 } }
let wrapper
async function open(value = null) {
  wrapper = mount(LabDatasetPicker, { props: {
    taskType: 'tabular_classification',
    modelValue: value,
    'onUpdate:modelValue': id => wrapper.setProps({ modelValue: id }),
  } })
  await flushPromises()
  return wrapper
}
async function upload(w) {
  const file = w.get('input[type="file"]')
  Object.defineProperty(file.element, 'files', { value: [new File(['sample'], 'table.csv')], configurable: true })
  await file.trigger('change')
  await flushPromises()
}
function pause() {
  let finish
  labsAPI.getDataset.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
  return id => finish({ data: ready(id) })
}

describe('表格与图像数据集版本选择', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    setActivePinia(createPinia())
    labsAPI.listDatasets.mockResolvedValue(list)
    labsAPI.uploadDataset.mockResolvedValue({ data: { ...ready(3), status: 'queued' } })
    labsAPI.getDataset.mockImplementation(async id => ({ data: ready(id) }))
  })
  afterEach(() => wrapper.unmount())

  it('校验完成时没有其他选择，仍自动使用新版本', async () => {
    const w = await open()
    await upload(w)
    expect(w.props('modelValue')).toBe(3)
    expect(w.get('select').element.value).toBe('3')
  })

  it('上传期间主动改选的同类型数据不会被迟到校验覆盖', async () => {
    const w = await open()
    const complete = pause()
    await upload(w)
    await w.get('select').setValue('1')
    complete(3)
    await flushPromises()
    expect(w.props('modelValue')).toBe(1)
    expect(w.text()).toContain('已就绪')
    expect(w.findAll('option[value="3"]')).toHaveLength(1)
  })

  it('切换任务类型后不会写回旧分类的数据集 ID', async () => {
    const w = await open()
    const complete = pause()
    await upload(w)
    await w.setProps({ taskType: 'tabular_regression' })
    await w.get('select').setValue('2')
    complete(3)
    await flushPromises()
    expect(w.props('modelValue')).toBe(2)
    expect(w.get('select').element.value).toBe('2')
    expect(w.emitted('update:modelValue')).toEqual([[2]])
  })

  it('手动刷新旧上传尚在途时，新上传完成后仍保留新版本', async () => {
    const w = await open()
    labsAPI.getDataset.mockResolvedValueOnce({ data: { ...ready(3), status: 'queued' } })
    await upload(w)
    const complete = pause()
    await w.findAll('button').find(b => b.text() === '刷新校验状态').trigger('click')
    labsAPI.uploadDataset.mockResolvedValueOnce({ data: { ...ready(4), status: 'queued' } })
    await upload(w)
    complete(3)
    await flushPromises()
    expect(w.props('modelValue')).toBe(4)
    expect(w.emitted('update:modelValue')).toEqual([[4]])
  })

  it('补取旧选项不会挤掉最后一条分页数据，也不会显示重复的版本', async () => {
    const first = Array.from({ length: 100 }, (_, i) => ready(101 - i))
    labsAPI.listDatasets.mockResolvedValueOnce({ data: { items: first, total: 101 } })
      .mockResolvedValueOnce({ data: { items: [ready(1)], total: 101 } })
    const w = await open(1)
    expect(w.get('select').element.value).toBe('1')
    await w.findAll('button').find(b => b.text() === '加载更多数据集').trigger('click')
    await flushPromises()
    expect(labsAPI.listDatasets).toHaveBeenLastCalledWith({ page: 2, page_size: 100 })
    expect(w.findAll('option[value="1"]')).toHaveLength(1)
  })

  it('列表断线后可以重试，不会误提交父表单', async () => {
    labsAPI.listDatasets.mockRejectedValueOnce(new Error('网络暂不可用'))
    const w = await open()
    const retry = w.get('[role="alert"] button')
    expect(retry.attributes('type')).toBe('button')
    await retry.trigger('click')
    await flushPromises()
    expect(w.find('[role="alert"]').exists()).toBe(false)
    expect(w.get('select').text()).toContain('样例1')
  })
})
