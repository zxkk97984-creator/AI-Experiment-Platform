import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
vi.mock('../../../api/labs.js', () => ({ labsAPI: { getOverview: vi.fn(), artifactFiles: vi.fn(), train: vi.fn(), validate: vi.fn(), uploadArtifact: vi.fn(), cancelRun: vi.fn(), deleteArtifact: vi.fn(), getSubmission: vi.fn(), appeal: vi.fn() } }))
import { labsAPI } from '../../../api/labs.js'
import { useExperimentStore } from '../../../stores/experiment.js'
import LabStudentPanel from '../LabStudentPanel.vue'
import { defaultConfig } from '../labHelpers.js'
const overview = (overrides = {}) => ({ enabled: true, assessment: { id: 4, version: 1, config: defaultConfig('tabular_classification') }, attempts_used: 0, max_submissions: 5, runs: [], artifacts: [{ id: 8, status: 'ready', source: 'platform', files: [] }], submissions: [], ...overrides })
function deferred() {
  let resolve, reject
  const promise = new Promise((res, rej) => { resolve = res; reject = rej })
  return { promise, resolve, reject }
}
let wrappers = []
async function setup(data = overview()) {
  setActivePinia(createPinia())
  labsAPI.getOverview.mockResolvedValue({ data })
  const store = useExperimentStore()
  store.recordId = 5
  store.recordRevision = 3
  vi.spyOn(store, 'flushSave').mockImplementation(async () => { store.recordRevision = 4; return true })
  const wrapper = mount(LabStudentPanel)
  wrappers.push(wrapper)
  await flushPromises()
  return { wrapper, store }
}
const button = (wrapper, text) => wrapper.findAll('button').find(b => b.text().includes(text))
describe('学生实验训练与提交', () => {
  beforeEach(() => vi.resetAllMocks())
  afterEach(() => { wrappers.forEach(w => w.unmount()); wrappers = []; vi.useRealTimers() })
  it('refreshes the open submission and keeps the student’s unsent review notes', async () => {
    const attempt = (id, total) => ({ id: 7, attempt_number: 2, enabled: true, grade: { id, total } })
    const original = attempt(3, 66.67)
    const revised = attempt(4, 77.34)
    const { wrapper } = await setup(overview({ submissions: [original] }))
    labsAPI.getSubmission.mockResolvedValueOnce({ data: original }).mockResolvedValue({ data: revised })
    await button(wrapper, '第 2 次').trigger('click')
    await flushPromises()
    const panel = wrapper.get('.feedback-panel')
    expect(panel.text()).toContain('66.67 / 100')
    await panel.get('textarea').setValue('想核对第 3 项')
    labsAPI.getOverview.mockResolvedValue({ data: overview({ submissions: [revised] }) })
    await button(wrapper, '刷新任务与成绩').trigger('click')
    await flushPromises()
    expect(button(wrapper, '第 2 次').text()).toContain('77.34')
    expect(panel.text()).toContain('77.34 / 100')
    expect(panel.get('textarea').element.value).toBe('想核对第 3 项')
  })
  it('ignores a delayed detail response after a newer grade is loaded', async () => {
    const old = deferred()
    const initial = { id: 2, attempt_number: 1, enabled: true, grade: { id: 5, total: 87 } }
    const latest = { ...initial, grade: { id: 6, total: 0 } }
    const { wrapper } = await setup(overview({ submissions: [initial] }))
    labsAPI.getSubmission.mockReturnValueOnce(old.promise).mockResolvedValue({ data: latest })
    await button(wrapper, '第 1 次').trigger('click')
    await flushPromises()
    labsAPI.getOverview.mockResolvedValue({ data: overview({ submissions: [latest] }) })
    await wrapper.vm.load({ silent: true })
    await flushPromises()
    old.resolve({ data: initial })
    await flushPromises()
    expect(wrapper.get('.feedback-panel').text()).toContain('成绩：0 / 100')
    expect(wrapper.get('.feedback-panel').text()).not.toContain('87 / 100')
  })
  it('loads more artifact files only on request', async () => {
    const files = Array.from({ length: 50 }, (_, i) => ({ id: i + 1, path: `output-${i}` }))
    const { wrapper } = await setup(overview({ artifacts: [{ id: 8, status: 'ready', source: 'platform', files, files_truncated: true, file_count: 51 }] }))
    expect(labsAPI.artifactFiles).not.toHaveBeenCalled()
    labsAPI.artifactFiles.mockResolvedValue({ data: { items: [{ id: 51, path: 'model-final.pt' }], total: 51 } })
    await button(wrapper, '加载更多文件').trigger('click')
    await flushPromises()
    expect(labsAPI.artifactFiles).toHaveBeenCalledWith(8, 2)
    expect(wrapper.text()).toContain('model-final.pt')
    expect(button(wrapper, '加载更多文件')).toBeUndefined()
  })
  it('查看旧版或其他成果的文件不改变公开验证和正式提交选择', async () => {
    const artifacts = [8, 7, 6].map(id => ({
      id, status: 'ready', source: 'platform', compatible: id !== 6,
      files: [{ id, path: `model-${id}.pkl` }],
    }))
    const { wrapper, store } = await setup(overview({ artifacts }))
    const preview = async id => {
      const row = wrapper.findAll('tbody tr').find(tr => tr.text().includes(`成果 #${id}`))
      await button(row, '查看文件').trigger('click')
      expect(wrapper.get('.selected-files').text()).toContain(`model-${id}.pkl`)
      expect(wrapper.get('input[type="radio"]:checked').element.value).toBe('8')
    }
    await preview(6)
    await preview(7)
    labsAPI.validate.mockResolvedValue({ data: {} })
    await button(wrapper, '公开验证（不占提交次数）').trigger('click')
    await flushPromises()
    expect(labsAPI.validate).toHaveBeenCalledWith(5, expect.objectContaining({ artifact_id: 8 }))
    const submit = vi.spyOn(store, 'submitExperiment').mockResolvedValue(true)
    await wrapper.vm.submit()
    expect(submit).toHaveBeenCalledWith({ artifact_id: 8 })
    await wrapper.get('[aria-label="选择成果 #7"]').setValue()
    await wrapper.vm.submit()
    expect(submit).toHaveBeenLastCalledWith({ artifact_id: 7 })
  })
  it('does not select an artifact from an incompatible assessment version', async () => {
    const { wrapper, store } = await setup(overview({ artifacts: [{ id: 8, status: 'ready', compatible: false, files: [] }] }))
    expect(button(wrapper, '保存并正式提交').element.disabled).toBe(true)
    const submit = vi.spyOn(store, 'submitExperiment')
    await wrapper.vm.submit()
    expect(submit).not.toHaveBeenCalled()
  })
  it('flushes edits before training and uses the resulting revision', async () => {
    const { wrapper, store } = await setup()
    labsAPI.train.mockResolvedValue({ data: { id: 9 } })
    await button(wrapper, '保存并开始训练').trigger('click')
    await flushPromises()
    expect(store.flushSave).toHaveBeenCalledOnce()
    expect(labsAPI.train).toHaveBeenCalledWith(5, expect.objectContaining({ expected_record_revision: 4, device: 'cpu' }))
    expect(labsAPI.train.mock.calls[0][1].client_request_id).toMatch(/^[0-9a-f-]{36}$/)
  })
  it('does not train after a failed save', async () => {
    const { wrapper, store } = await setup()
    store.flushSave.mockResolvedValue(false)
    await button(wrapper, '保存并开始训练').trigger('click')
    await flushPromises()
    expect(labsAPI.train).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('请先保存 Notebook')
  })
  it('reuses a training request id after an uncertain network failure', async () => {
    const { wrapper } = await setup()
    labsAPI.train.mockRejectedValueOnce(new Error('网络断开')).mockResolvedValue({ data: {} })
    await button(wrapper, '保存并开始训练').trigger('click')
    await flushPromises()
    await button(wrapper, '保存并开始训练').trigger('click')
    await flushPromises()
    expect(labsAPI.train.mock.calls[0][1].client_request_id).toBe(labsAPI.train.mock.calls[1][1].client_request_id)
  })
  it('public validation does not call formal submission', async () => {
    const { wrapper, store } = await setup()
    const submit = vi.spyOn(store, 'submitExperiment')
    labsAPI.validate.mockResolvedValue({ data: {} })
    await button(wrapper, '公开验证').trigger('click')
    await flushPromises()
    expect(labsAPI.validate).toHaveBeenCalledWith(5, expect.objectContaining({ artifact_id: 8 }))
    expect(submit).not.toHaveBeenCalled()
  })
  it('prevents submitting from either the panel or exposed menu action when attempts are exhausted', async () => {
    const { wrapper, store } = await setup(overview({ attempts_used: 5 }))
    const submit = vi.spyOn(store, 'submitExperiment')
    expect(button(wrapper, '保存并正式提交').element.disabled).toBe(true)
    await wrapper.vm.submit()
    expect(submit).not.toHaveBeenCalled()
  })
  it('does not enqueue another formal submission while evaluation is running', async () => {
    const { wrapper, store } = await setup(overview({ runs: [{ id: 4, kind: 'evaluate', status: 'queued' }] }))
    const submit = vi.spyOn(store, 'submitExperiment')
    expect(button(wrapper, '正在评测上次提交').element.disabled).toBe(true)
    await wrapper.vm.submit()
    expect(submit).not.toHaveBeenCalled()
  })
  it('keeps legacy experiments hidden without submitting or training', async () => {
    const { wrapper } = await setup({ enabled: false })
    expect(wrapper.find('section').exists()).toBe(false)
    expect(labsAPI.train).not.toHaveBeenCalled()
  })
  it('requires confirmation before deleting a model and keeps referenced-model errors visible', async () => {
    const { wrapper } = await setup()
    labsAPI.deleteArtifact.mockRejectedValue({ response: { data: { detail: { message: '成果已被正式提交引用' } } } })
    await button(wrapper, '删除成果').trigger('click')
    await flushPromises()
    expect(labsAPI.deleteArtifact).not.toHaveBeenCalled()
    const dialog = document.body.querySelector('[role="dialog"]')
    expect(dialog).toBeTruthy()
    const buttons = dialog.querySelectorAll('button')
    buttons[buttons.length - 1].click()
    await flushPromises()
    expect(labsAPI.deleteArtifact).toHaveBeenCalledWith(8)
    expect(wrapper.text()).toContain('成果已被正式提交引用')
  })

  it('disables deleting an artifact already referenced by a submission and confirms formal submit via dialog', async () => {
    const { wrapper, store } = await setup(overview({
      attempts_used: 1,
      max_submissions: 3,
      artifacts: [
        { id: 8, status: 'ready', source: 'platform', files: [] },
        { id: 9, status: 'ready', source: 'platform', files: [] },
      ],
      submissions: [{ id: 101, attempt_number: 1, artifact_id: 8, enabled: true, grade: { id: 1, total: 84 } }],
    }))
    const deleteButtons = wrapper.findAll('button').filter((b) => b.text().includes('删除成果'))
    expect(deleteButtons[0].element.disabled).toBe(true)
    expect(deleteButtons[1].element.disabled).toBe(false)

    const submitSpy = vi.spyOn(store, 'submitExperiment').mockResolvedValue(true)
    await button(wrapper, '保存并正式提交').trigger('click')
    await flushPromises()
    expect(submitSpy).not.toHaveBeenCalled()
    const dialog = document.body.querySelector('[role="dialog"]')
    expect(dialog).toBeTruthy()
    expect(dialog.textContent).toContain('成果 #8')
    expect(dialog.textContent).toContain('剩余 1 次')
    expect(dialog.textContent).toContain('取同标准最高分')
    dialog.querySelector('[data-testid="confirm-lab-submit-btn"]').click()
    await flushPromises()
    expect(submitSpy).toHaveBeenCalledWith({ artifact_id: 8 })
  })
  it('keeps the latest evaluation state when a slower manual refresh resolves after submission', async () => {
    vi.useFakeTimers()
    const { wrapper, store } = await setup()
    const submit = vi.spyOn(store, 'submitExperiment').mockResolvedValue(true)
    const stale = deferred()
    const running = overview({ attempts_used: 1, runs: [{ id: 22, kind: 'evaluate', status: 'queued' }] })
    labsAPI.getOverview.mockReturnValueOnce(stale.promise)
      .mockResolvedValueOnce({ data: running })
      .mockResolvedValueOnce({ data: overview({ attempts_used: 1, score: 87 }) })
    const pending = wrapper.vm.load()
    await wrapper.vm.submit()
    stale.resolve({ data: overview() })
    await pending
    await flushPromises()
    expect(wrapper.text()).toContain('已用 1 / 5 次')
    expect(button(wrapper, '正在评测上次提交').element.disabled).toBe(true)
    await wrapper.vm.submit()
    expect(submit).toHaveBeenCalledOnce()
    await vi.advanceTimersByTimeAsync(5000)
    expect(wrapper.text()).toContain('当前成绩 87 分')
  })

  it('ignores a late failed refresh instead of replacing fresh state with an error', async () => {
    const { wrapper } = await setup()
    const stale = deferred()
    labsAPI.getOverview.mockReturnValueOnce(stale.promise)
      .mockResolvedValueOnce({ data: overview({ score: 97 }) })
    const pending = wrapper.vm.load()
    await wrapper.vm.load()
    stale.reject(new Error('过期的错误'))
    await pending
    await flushPromises()
    expect(wrapper.text()).toContain('当前成绩 97 分')
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  })

  it.each([503, 404])('blocks another formal submission after a failed overview refresh (%i), until retry succeeds', async (status) => {
    const { wrapper, store } = await setup()
    const submit = vi.spyOn(store, 'submitExperiment').mockResolvedValue(true)
    labsAPI.getOverview.mockRejectedValueOnce({ response: { status } })
      .mockResolvedValueOnce({ data: overview({ attempts_used: 1 }) })
    await wrapper.vm.submit()
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('重试加载')
    expect(button(wrapper, '保存并正式提交').element.disabled).toBe(true)
    await wrapper.vm.submit()
    expect(submit).toHaveBeenCalledOnce()
    await button(wrapper, '重试加载').trigger('click')
    await flushPromises()
    expect(button(wrapper, '保存并正式提交').element.disabled).toBe(false)
    expect(wrapper.text()).toContain('已用 1 / 5 次')
  })

  it.each(['train', 'upload'])('does not %s against a different record after saving', async operation => {
    const { wrapper, store } = await setup()
    const saving = deferred()
    store.flushSave.mockReturnValueOnce(saving.promise)
    if (operation === 'train') await button(wrapper, '保存并开始训练').trigger('click')
    else {
      const input = wrapper.get('input[type="file"]')
      Object.defineProperty(input.element, 'files', { value: [new File(['data'], 'model.zip')] })
      await input.trigger('change')
    }
    expect(store.flushSave).toHaveBeenCalledOnce()
    store.recordId = 12
    saving.resolve(true)
    await flushPromises()
    expect(labsAPI.train).not.toHaveBeenCalled()
    expect(labsAPI.uploadArtifact).not.toHaveBeenCalled()
  })
  it('stops polling queued jobs when the component leaves the page', async () => {
    vi.useFakeTimers()
    const { wrapper } = await setup(overview({ runs: [{ id: 1, kind: 'train', status: 'queued' }] }))
    expect(labsAPI.getOverview).toHaveBeenCalledOnce()
    wrapper.unmount()
    wrappers = []
    await vi.advanceTimersByTimeAsync(15000)
    expect(labsAPI.getOverview).toHaveBeenCalledOnce()
  })
})
