import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
vi.mock('../../../api/labProgression.js', () => ({
  labProgressionAPI: { getNotebookDatasetFile: vi.fn() },
}))
import { labProgressionAPI } from '../../../api/labProgression.js'
import NotebookDataFiles from '../NotebookDataFiles.vue'

let wrapper
const datasets = [
  {
    id: 7,
    name: 'Iris 教学数据',
    files: [
      { id: 11, path: 'iris.csv', size_bytes: 2048 },
      { id: 12, path: 'images/cat.png', size_bytes: 1024 },
    ],
  },
]

function mountPanel(props = { datasets }) {
  wrapper = mount(NotebookDataFiles, { props })
  return wrapper
}

describe('学生端公开教学数据（§4.5）', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    setActivePinia(createPinia())
    URL.createObjectURL = vi.fn(() => 'blob:notebook-data')
    URL.revokeObjectURL = vi.fn()
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  })
  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
  })

  it('renders read-only /course paths with sizes and read examples', async () => {
    const panel = mountPanel()
    await flushPromises()
    expect(panel.text()).toContain('公开教学数据')
    expect(panel.text()).toContain('/course/iris.csv')
    expect(panel.text()).toContain('/course/images/cat.png')
    expect(panel.text()).toContain('2 KiB')
    expect(panel.text()).toContain('pd.read_csv("/course/iris.csv")')
    expect(panel.text()).toContain('Image.open("/course/images/cat.png")')
    expect(panel.text()).toContain('/course 路径')
  })

  it('copies a read example and confirms the action', async () => {
    const panel = mountPanel()
    await panel.findAll('button').find((button) => button.text() === '复制读取示例').trigger('click')
    await flushPromises()
    expect(panel.text()).toContain('已复制')
  })

  it('downloads a public data file through the authorized endpoint', async () => {
    labProgressionAPI.getNotebookDatasetFile.mockResolvedValue({ data: new Blob(['a,b\n1,2\n'], { type: 'text/csv' }) })
    const panel = mountPanel()
    await panel.findAll('button').find((button) => button.text() === '下载').trigger('click')
    await flushPromises()
    expect(labProgressionAPI.getNotebookDatasetFile).toHaveBeenCalledWith(7, 11)
    expect(URL.createObjectURL).toHaveBeenCalledOnce()
    expect(HTMLAnchorElement.prototype.click).toHaveBeenCalled()
  })

  it('renders the public manifest from the progression projection without exposing download ids', async () => {
    const panel = mountPanel({
      datasets: [{ id: 7, name: 'Iris 教学数据', files: [{ path: 'iris.csv', size_bytes: 2048, course_path: '/course/iris.csv', sha256: 'abc' }] }],
    })
    await flushPromises()
    expect(panel.text()).toContain('/course/iris.csv')
    expect(panel.text()).toContain('pd.read_csv("/course/iris.csv")')
    expect(panel.findAll('button').some((item) => item.text() === '下载')).toBe(false)
  })

  it('renders nothing for a notebook without published datasets', () => {
    const panel = mountPanel({ datasets: [] })
    expect(panel.find('section').exists()).toBe(false)
  })

  it('keeps download failures visible to the student without breaking the page', async () => {
    labProgressionAPI.getNotebookDatasetFile.mockRejectedValue({ response: { data: { detail: { message: '数据文件不可用' } } } })
    const panel = mountPanel()
    await panel.findAll('button').find((button) => button.text() === '下载').trigger('click')
    await flushPromises()
    expect(panel.find('section').exists()).toBe(true)
  })
})
