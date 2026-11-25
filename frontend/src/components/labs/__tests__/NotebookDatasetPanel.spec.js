import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
vi.mock('../../../api/labProgression.js', () => ({
  labProgressionAPI: {
    listNotebookDatasets: vi.fn(),
    uploadNotebookDataset: vi.fn(),
    getNotebookDataset: vi.fn(),
    previewNotebookDataset: vi.fn(),
    getNotebookDatasetFile: vi.fn(),
  },
}))
import { labProgressionAPI } from '../../../api/labProgression.js'
import NotebookDatasetPanel from '../NotebookDatasetPanel.vue'

const wrappers = []
async function setup(options = {}) {
  let wrapper
  wrapper = mount(NotebookDatasetPanel, {
    props: {
      modelValue: options.datasetId ?? null,
      cells: options.cells || [],
      'onUpdate:modelValue': (value) => wrapper.setProps({ modelValue: value }),
    },
  })
  wrappers.push(wrapper)
  await flushPromises()
  return wrapper
}
const button = (wrapper, text) => wrapper.findAll('button').find((item) => item.text().includes(text))

const datasetList = {
  data: {
    items: [
      { id: 7, name: 'Iris 教学数据', status: 'ready', task_type: 'notebook' },
      { id: 8, name: '其他实验数据', status: 'ready', task_type: 'tabular_classification' },
    ],
    total: 2,
  },
}
const datasetDetail = {
  data: {
    id: 7,
    name: 'Iris 教学数据',
    status: 'ready',
    checksum: 'abcdef0123456789',
    files: [
      { id: 11, path: 'iris.csv', size_bytes: 2048 },
      { id: 12, path: 'images/cat.png', size_bytes: 1024 },
    ],
  },
}

describe('教师端 Notebook 数据面板（§4.5）', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    setActivePinia(createPinia())
    labProgressionAPI.listNotebookDatasets.mockResolvedValue(datasetList)
    labProgressionAPI.getNotebookDataset.mockResolvedValue(datasetDetail)
  })
  afterEach(() => {
    for (const wrapper of wrappers.splice(0)) wrapper.unmount()
  })

  it('lists ready notebook datasets and hides datasets for other task types', async () => {
    const wrapper = await setup()
    expect(labProgressionAPI.listNotebookDatasets).toHaveBeenCalledWith({ page: 1, page_size: 100 })
    const options = wrapper.findAll('select[aria-label="Notebook 数据集版本"] option').map((option) => option.text())
    expect(options.join(' ')).toContain('Iris 教学数据')
    expect(options.join(' ')).not.toContain('其他实验数据')
    expect(wrapper.text()).toContain('/course 路径')
  })

  it('loads the manifest of the selected dataset and renders /course paths with sizes', async () => {
    const wrapper = await setup()
    await wrapper.get('select[aria-label="Notebook 数据集版本"]').setValue('7')
    await flushPromises()
    expect(labProgressionAPI.getNotebookDataset).toHaveBeenCalledWith(7)
    expect(wrapper.props('modelValue')).toBe(7)
    expect(wrapper.text()).toContain('/course/iris.csv')
    expect(wrapper.text()).toContain('/course/images/cat.png')
    expect(wrapper.text()).toContain('2 个文件')
  })

  it('previews bounded tabular data and shows the row limit note', async () => {
    labProgressionAPI.previewNotebookDataset.mockResolvedValue({
      data: { columns: ['sepal_length', 'species'], rows: [[5.1, 'setosa'], [4.9, 'setosa']], total_rows: 150, truncated: true },
    })
    const wrapper = await setup({ datasetId: 7 })
    await flushPromises()
    await button(wrapper, '预览前 20 行').trigger('click')
    await flushPromises()
    expect(labProgressionAPI.previewNotebookDataset).toHaveBeenCalledWith(7, { file_id: 11, row_limit: 20 })
    expect(wrapper.text()).toContain('sepal_length')
    expect(wrapper.text()).toContain('setosa')
    expect(wrapper.text()).toContain('共 150 行')
    expect(wrapper.text()).toContain('仅展示前 2 行')
  })

  it('offers copyable read examples per data format and reports copy results', async () => {
    const wrapper = await setup({ datasetId: 7 })
    await flushPromises()
    expect(wrapper.text()).toContain('pd.read_csv("/course/iris.csv")')
    expect(wrapper.text()).toContain('Image.open("/course/images/cat.png")')
    await button(wrapper, '复制示例').trigger('click')
    await flushPromises()
    expect(button(wrapper, '已复制')).toBeTruthy()
  })

  it('suggests /course paths for legacy relative reads and applies the confirmed fix', async () => {
    const cells = [
      { id: 'c1', type: 'code', source: 'import pandas as pd\ndf = pd.read_csv("./iris.csv")', order: 0, student_editable: true },
      { id: 'c2', type: 'markdown', source: '说明', order: 1 },
    ]
    const wrapper = await setup({ datasetId: 7, cells })
    await flushPromises()
    expect(wrapper.text()).toContain('旧相对路径修改建议')
    expect(wrapper.text()).toContain('./iris.csv')
    expect(wrapper.text()).toContain('/course/iris.csv')
    await button(wrapper, '应用建议').trigger('click')
    const payload = wrapper.emitted('apply-source')[0][0]
    expect(payload.cell_id).toBe('c1')
    expect(payload.source).toContain('pd.read_csv("/course/iris.csv")')
    expect(payload.source).not.toContain('./iris.csv')
  })

  it('uploads a dataset, polls validation and selects the ready version', async () => {
    labProgressionAPI.uploadNotebookDataset.mockResolvedValue({ data: { id: 9, status: 'queued', name: '上传数据' } })
    labProgressionAPI.getNotebookDataset.mockResolvedValue({
      data: { id: 9, name: '上传数据', status: 'ready', files: [{ id: 21, path: 'train.csv', size_bytes: 512 }], checksum: 'ff00' },
    })
    labProgressionAPI.listNotebookDatasets.mockResolvedValue({
      data: { items: [...datasetList.data.items, { id: 9, name: '上传数据', status: 'ready', task_type: 'notebook' }], total: 3 },
    })
    const wrapper = await setup()
    const file = new File(['a,b\n1,2\n'], 'train.csv')
    const input = wrapper.get('input[type="file"]')
    Object.defineProperty(input.element, 'files', { value: [file], configurable: true })
    await input.trigger('change')
    await flushPromises()
    expect(labProgressionAPI.uploadNotebookDataset).toHaveBeenCalledWith(file, 'train.csv')
    expect(labProgressionAPI.getNotebookDataset).toHaveBeenCalledWith(9)
    expect(wrapper.text()).toContain('校验完成')
    expect(wrapper.props('modelValue')).toBe(9)
  })

  it('keeps upload errors visible and retryable', async () => {
    labProgressionAPI.uploadNotebookDataset.mockRejectedValue({ response: { data: { detail: { code: 'STAGE_EVIDENCE_LIMIT', message: '展开体积超过限制' } } } })
    const wrapper = await setup()
    const file = new File(['a'], 'huge.zip')
    const input = wrapper.get('input[type="file"]')
    Object.defineProperty(input.element, 'files', { value: [file], configurable: true })
    await input.trigger('change')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('展开体积超过限制')
    expect(wrapper.get('input[type="file"]').element.disabled).toBe(false)
  })
})
