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

  const other = { id: 9, name: '不同数据集', status: 'ready', files: [{ id: 21, path: 'new.csv' }] }
  function defer() {
    let resolve
    let reject
    const promise = new Promise((ok, fail) => { resolve = ok; reject = fail })
    return { promise, resolve, reject }
  }
  function twoDatasets() {
    labProgressionAPI.listNotebookDatasets.mockResolvedValue({
      data: { items: [datasetList.data.items[0], { ...other, files: undefined }], total: 2 },
    })
    labProgressionAPI.getNotebookDataset.mockImplementation(async id => id === 9 ? { data: other } : datasetDetail)
  }
  async function select(w, value) {
    await w.get('select').setValue(value)
    await flushPromises()
  }

  it('切换版本时立即清除旧文件和路径建议，忽略迟到的清单', async () => {
    twoDatasets()
    const old = defer()
    labProgressionAPI.getNotebookDataset.mockReturnValueOnce(old.promise)
    const w = await setup({ cells: [{ id: 'a', type: 'code', source: 'pd.read_csv("./iris.csv")' }] })
    await select(w, '7')
    await select(w, '9')
    old.resolve(datasetDetail)
    await flushPromises()
    expect(w.text()).toContain('/course/new.csv')
    expect(w.text()).not.toContain('/course/iris.csv')
    expect(button(w, '应用建议')).toBeUndefined()
    const next = defer()
    labProgressionAPI.getNotebookDataset.mockReturnValueOnce(next.promise)
    await select(w, '7')
    expect(w.text()).not.toContain('/course/new.csv')
    await select(w, '')
    next.reject(new Error('旧版网络异常'))
    await flushPromises()
    expect(w.text()).not.toContain('旧版网络异常')
    expect(w.find('.notebook-data-detail').exists()).toBe(false)
  })

  it('切换数据集后旧预览不可显示，父级恢复旧版时也清空预览', async () => {
    twoDatasets()
    const old = defer()
    labProgressionAPI.previewNotebookDataset.mockReturnValueOnce(old.promise).mockResolvedValue({
      data: { columns: ['值'], rows: [['新预览']] },
    })
    const w = await setup({ datasetId: 7 })
    await button(w, '预览前').trigger('click')
    await select(w, '9')
    await button(w, '预览前').trigger('click')
    await flushPromises()
    expect(w.text()).toContain('新预览')
    old.resolve({ data: { columns: ['值'], rows: [['过时预览']] } })
    await flushPromises()
    expect(w.text()).toContain('新预览')
    expect(w.text()).not.toContain('过时预览')
    await w.setProps({ modelValue: 7 })
    await flushPromises()
    expect(w.find('.notebook-data-preview').exists()).toBe(false)
  })

  it('同一版内先后预览两份文件，先发请求迟到失败不能干扰新的内容', async () => {
    const old = defer()
    labProgressionAPI.getNotebookDataset.mockResolvedValue({
      data: { ...datasetDetail.data, files: [...datasetDetail.data.files, { id: 23, path: 'notes.txt' }] },
    })
    labProgressionAPI.previewNotebookDataset.mockReturnValueOnce(old.promise).mockResolvedValue({
      data: { columns: ['值'], rows: [['新预览']] },
    })
    const w = await setup({ datasetId: 7 })
    const buttons = w.findAll('.notebook-data-file button')
    await buttons[0].trigger('click')
    await buttons[1].trigger('click')
    await flushPromises()
    old.reject(new Error('过时预览错误'))
    await flushPromises()
    expect(w.text()).toContain('新预览')
    expect(w.find('[role="alert"]').exists()).toBe(false)
  })

  it('清单读取失败时重试当前版本而不是只拉列表', async () => {
    const w = await setup()
    labProgressionAPI.getNotebookDataset.mockRejectedValueOnce(new Error('清单离线'))
    await select(w, '7')
    expect(w.text()).toContain('清单离线')
    await w.get('[role="alert"] button').trigger('click')
    await flushPromises()
    expect(w.text()).toContain('/course/iris.csv')
    expect(w.find('[role="alert"]').exists()).toBe(false)
  })

  it('能加载第二页，刷新后保留该页已选择的版本，重新翻页不重复', async () => {
    labProgressionAPI.listNotebookDatasets.mockImplementation(async ({ page }) => ({
      data: { items: page === 1 ? [datasetList.data.items[0]] : [other], total: 101, page, page_size: 100 },
    }))
    labProgressionAPI.getNotebookDataset.mockResolvedValue({ data: other })
    const w = await setup()
    await button(w, '加载更多版本').trigger('click')
    await flushPromises()
    expect(labProgressionAPI.listNotebookDatasets).toHaveBeenLastCalledWith({ page: 2, page_size: 100 })
    await select(w, '9')
    await button(w, '刷新数据列表').trigger('click')
    await flushPromises()
    expect(w.get('select').element.value).toBe('9')
    await button(w, '加载更多版本').trigger('click')
    await flushPromises()
    expect(w.findAll('option[value="9"]')).toHaveLength(1)
  })

  it('上传校验期间手动选中其他版本，完成后不得偷偷改回上传版本', async () => {
    const pending = defer()
    labProgressionAPI.uploadNotebookDataset.mockResolvedValue({ data: { id: 9, status: 'queued', name: '不同数据集' } })
    labProgressionAPI.getNotebookDataset.mockReturnValueOnce(pending.promise)
    const w = await setup()
    const input = w.get('input[type="file"]')
    Object.defineProperty(input.element, 'files', { value: [new File(['1'], 'test.csv')] })
    await input.trigger('change')
    await flushPromises()
    await select(w, '7')
    pending.resolve({ data: other })
    await flushPromises()
    expect(w.props('modelValue')).toBe(7)
    expect(w.text()).toContain('/course/iris.csv')
    expect(w.text()).not.toContain('已选择该版本')
  })

  it('分页失败重试相同页，列表刷新不替换当前清单', async () => {
    labProgressionAPI.listNotebookDatasets
      .mockResolvedValueOnce({ data: { ...datasetList.data, total: 101 } })
      .mockRejectedValueOnce(new Error('加载第二页失败'))
      .mockResolvedValue({ data: { items: [other], total: 101 } })
    const w = await setup({ datasetId: 7 })
    await button(w, '加载更多版本').trigger('click')
    await flushPromises()
    expect(w.text()).toContain('加载第二页失败')
    await button(w, '重新加载列表').trigger('click')
    await flushPromises()
    expect(labProgressionAPI.listNotebookDatasets.mock.calls.map(([params]) => params.page)).toEqual([1, 2, 2])
    expect(w.get('select').element.value).toBe('7')
    expect(w.text()).toContain('不同数据集')
    expect(w.text()).toContain('/course/iris.csv')
  })

  it('超出清单上限时标示总数和已显示范围，不断言所有读取路径都正确', async () => {
    labProgressionAPI.getNotebookDataset.mockResolvedValue({
      data: { ...datasetDetail.data, file_count: 1001, files_truncated: true },
    })
    const w = await setup({ datasetId: 7, cells: [{ id: 'c1', type: 'markdown', source: '讲解' }] })
    expect(w.text()).toContain('1001 个文件')
    expect(w.text()).toContain('这里只显示前 2 个文件')
    expect(w.text()).not.toContain('读取路径无需调整')
  })
})
