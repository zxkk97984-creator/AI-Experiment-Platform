import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { defaultConfig } from '../../../labs/labHelpers.js'
import { normalizeProgression } from '../../../labs/labProgressionHelpers.js'

const appState = vi.hoisted(() => ({ showToast: vi.fn() }))
const authState = vi.hoisted(() => ({ role: 'teacher', isAdmin: false }))
const labsAPI = vi.hoisted(() => ({
  getAssessment: vi.fn(), wizard: vi.fn(), saveWizard: vi.fn(), saveAssessment: vi.fn(), baseline: vi.fn(),
  getRun: vi.fn(), publish: vi.fn(), generateRubric: vi.fn(), starter: vi.fn(), uploadCheckScript: vi.fn(),
  uploadReference: vi.fn(), regradeBatch: vi.fn(), getRegradeBatch: vi.fn(),
}))
const experimentsAPI = vi.hoisted(() => ({ getModule: vi.fn(), listSubmissions: vi.fn() }))
const environmentsAPI = vi.hoisted(() => ({ listAvailable: vi.fn(), getVersionSummary: vi.fn() }))

vi.mock('../../../../api/labs.js', () => ({ labsAPI }))
vi.mock('../../../../api/experiments.js', () => ({ experimentsAPI }))
vi.mock('../../../../api/environments.js', () => ({ environmentsAPI }))
vi.mock('../../../../stores/app.js', () => ({ useAppStore: () => appState }))
vi.mock('../../../../stores/auth.js', () => ({ useAuthStore: () => authState }))

import ExperimentSettingsWizard from '../ExperimentSettingsWizard.vue'

const environment = {
  environment_version_id: 7, display_name: 'Python 基础', version_number: 1, minimum_memory_mb: 4096,
  python_version: '3.12.13', availability: 'available', installed: true, packages_status: 'provided',
  packages: [{ pip_name: 'numpy', locked_version: '2.1.0', import_names: ['numpy'] }],
}
const stageCells = [
  { id: 'c1', type: 'markdown', source: '# 读取数据', order: 0, student_editable: false },
  { id: 'c2', type: 'code', source: 'import numpy as np', order: 1, student_editable: true },
  { id: 'c3', type: 'code', source: 'print(10.0)', order: 2, student_editable: true },
]
function makeConfig(overrides = {}) {
  return { ...defaultConfig(), requirements: '用三个样本点拟合经过原点的直线并预测 x=5。', confirmed: true, environment_version_id: 7, ...overrides }
}
function progressionFixture(overrides = {}) {
  return {
    schema_version: 1, mode: 'linear',
    stages: [{ id: 'stage-1', title: '读取数据', cell_ids: ['c1', 'c2'], required: true, check_ids: ['check-1'], report_cell_ids: [], timeout_seconds: null }],
    checks: [{
      id: 'check-1', stage_id: 'stage-1', cell_id: 'c2', kind: 'numeric_range', required: true, variable: 'x', minimum: 150,
      maximum: 150, expected_value: 0, tolerance: 0.000001, expected_output: '', stdout_mode: 'exact', shape: [], script: '',
      message_pass: '通过', message_fail: '请完成本关', student_hint: '', table_columns: [], minimum_rows: null,
      maximum_rows: null, expected_dtypes: {}, array_kind: 'values', expected_length: null, expected_unique: null,
      plot_kind: 'image', expected_annotations: [],
    }],
    feedback: { enabled: false, criteria: [] }, bonus_criteria: [],
    runtime: { timeout_seconds: 7200, idle_reclaim_seconds: 900, device: 'cpu', environment_version_id: null },
    reference: { status: 'pending', cell_map: [], candidates: [] },
    ...overrides,
  }
}
const StageStub = {
  name: 'StageProgressionEditor',
  props: ['progression', 'cells', 'kind', 'entryId', 'offeringId', 'baselineStages', 'requirements', 'disabled'],
  emits: ['update:progression', 'issues', 'reference-cells', 'convert-report-cell', 'working'],
  template: '<div class="stage-editor-stub"><span>StageProgressionEditor</span><button type="button" class="emit-progression" @click="$emit(\'update:progression\', { ...progression, mode: \'linear\' })">emit</button></div>',
}
const wrappers = []
let saveTemplate

function draftAssessment(config, overrides = {}) {
  return { id: 4, version: 1, status: 'draft', validated: false, config, config_hash: 'hash1', template_version_id: 1, ...overrides }
}
async function setup({
  config = makeConfig(), assessment = draftAssessment(config), published = null, wizardState = {}, current = 1,
  wizardRevision = 1, envOptions = [environment], envLoadError = null, props = {}, templateDirty = false,
  getRun, getModule, templateSignature = 'sig',
} = {}) {
  labsAPI.getAssessment.mockResolvedValue({ data: { draft: assessment, published } })
  labsAPI.wizard.mockResolvedValue({ data: { revision: wizardRevision, current, state: wizardState } })
  labsAPI.saveWizard.mockResolvedValue({ data: { revision: wizardRevision + 1 } })
  labsAPI.saveAssessment.mockImplementation(async (_kind, _id, next) => ({ data: draftAssessment(next, { validated: false }) }))
  labsAPI.getRun.mockReset()
  if (getRun) getRun()
  else labsAPI.getRun.mockResolvedValue({ data: { id: 1, kind: 'baseline', status: 'succeeded', logs: '' } })
  labsAPI.publish.mockReset()
  labsAPI.baseline.mockReset()
  experimentsAPI.getModule.mockReset()
  if (getModule) getModule()
  else experimentsAPI.getModule.mockResolvedValue({ data: { id: 3, offerings: [] } })
  if (envLoadError) environmentsAPI.listAvailable.mockRejectedValueOnce(envLoadError)
  else environmentsAPI.listAvailable.mockResolvedValue({ data: envOptions })
  environmentsAPI.getVersionSummary.mockRejectedValue(new Error('not found'))
  saveTemplate = vi.fn().mockResolvedValue(true)
  const wrapper = mount(ExperimentSettingsWizard, {
    props: {
      title: '拟合直线与预测', kind: 'module', entryId: 3, wizard: true, cells: stageCells, environmentId: 7,
      templateSignature, templateDirty, saveTemplate, draftRevision: 2, ...props,
    },
    global: {
      stubs: {
        Teleport: true,
        StageProgressionEditor: StageStub,
        LabCellCheckEditor: { name: 'LabCellCheckEditor', template: '<div class="cell-check-stub" />' },
        LabDatasetPicker: { name: 'LabDatasetPicker', template: '<div class="dataset-picker-stub" />' },
        NotebookDatasetPanel: { name: 'NotebookDatasetPanel', template: '<div class="notebook-dataset-stub" />' },
      },
    },
  })
  wrappers.push(wrapper)
  await flushPromises()
  return wrapper
}
function nav(wrapper, label) {
  const button = wrapper.findAll('.wizard-nav-btn').find((item) => item.text().includes(label))
  expect(button, `步骤导航应有 ${label}`).toBeDefined()
  return button
}
function button(wrapper, text) {
  return wrapper.findAll('button').find((item) => item.text() === text || item.text().includes(text))
}
function textarea(wrapper) { return wrapper.get('textarea[aria-label="任务与预期结果"]') }

describe('ExperimentSettingsWizard（D03–D07）', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    authState.role = 'teacher'
    authState.isAdmin = false
    environmentsAPI.listAvailable.mockResolvedValue({ data: [environment] })
    environmentsAPI.getVersionSummary.mockRejectedValue(new Error('not found'))
    labsAPI.wizard.mockResolvedValue({ data: { revision: 1, current: 1, state: {} } })
    labsAPI.saveWizard.mockResolvedValue({ data: { revision: 2 } })
    labsAPI.getAssessment.mockResolvedValue({ data: { draft: draftAssessment(makeConfig()), published: null } })
    labsAPI.getRun.mockResolvedValue({ data: { id: 1, kind: 'baseline', status: 'succeeded', logs: '' } })
    experimentsAPI.getModule.mockResolvedValue({ data: { id: 3, offerings: [] } })
  })
  afterEach(() => {
    for (const wrapper of wrappers.splice(0)) wrapper.unmount()
    vi.useRealTimers()
  })

  it('D03 手动评分只保留三步并保留原自动测评草稿，切回自动后恢复全部字段', async () => {
    const wrapper = await setup()
    expect(wrapper.findAll('.wizard-nav-btn').map((b) => b.text())).toEqual(['1实验任务', '2运行环境', '3评分标准', '4分关设置', '5确认与试跑'])
    await textarea(wrapper).setValue('保留这段自动测评任务说明')
    await wrapper.get('input[aria-label="人工评分"]').setValue(true)
    await flushPromises()
    expect(wrapper.findAll('.wizard-nav-btn').map((b) => b.text())).toEqual(['1实验任务', '2运行环境', '3确认发布'])
    expect(wrapper.text()).not.toContain('评分标准')
    expect(wrapper.text()).toContain('人工评分')
    expect(textarea(wrapper).element.value).toBe('保留这段自动测评任务说明')
    await nav(wrapper, '运行环境').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('教学环境')
    expect(wrapper.text()).not.toContain('正式提交次数')
    await nav(wrapper, '实验任务').trigger('click')
    await wrapper.get('input[aria-label="自动测评"]').setValue(true)
    await flushPromises()
    expect(wrapper.findAll('.wizard-nav-btn')).toHaveLength(5)
    expect(textarea(wrapper).element.value).toBe('保留这段自动测评任务说明')
  })

  it('D02/D07 仅浏览步骤不 PUT 草稿；只有真实编辑才自动保存向导草稿', async () => {
    const wrapper = await setup()
    vi.useFakeTimers()
    await nav(wrapper, '运行环境').trigger('click')
    await nav(wrapper, '实验任务').trigger('click')
    await vi.advanceTimersByTimeAsync(1000)
    expect(labsAPI.saveWizard).not.toHaveBeenCalled()
    await textarea(wrapper).setValue('真实修改任务要求')
    await flushPromises()
    expect(labsAPI.saveWizard).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(760)
    await flushPromises()
    expect(labsAPI.saveWizard).toHaveBeenCalledTimes(1)
    expect(labsAPI.saveWizard.mock.calls[0][0]).toBe('module')
    expect(labsAPI.saveWizard.mock.calls[0][1]).toBe(3)
    expect(labsAPI.saveWizard.mock.calls[0][2]).toMatchObject({ revision: 1, state: expect.objectContaining({ step: 0, mode: 'auto', config: expect.objectContaining({ requirements: '真实修改任务要求' }) }) })
    await nav(wrapper, '运行环境').trigger('click')
    await nav(wrapper, '实验任务').trigger('click')
    await vi.advanceTimersByTimeAsync(1000)
    await flushPromises()
    expect(labsAPI.saveWizard).toHaveBeenCalledTimes(1)
    wrapper.unmount()
    wrappers.splice(wrappers.indexOf(wrapper), 1)
  })

  it('D04 仅从服务端可用环境选择，展示 Python 版本、内存下限与依赖，即时校验内存并保留输入', async () => {
    const wrapper = await setup({ config: makeConfig({ resources: { cpus: 1, memory_mb: 2048, timeout_seconds: 1800, disk_mb: 2048 } }) })
    await nav(wrapper, '运行环境').trigger('click')
    await flushPromises()
    expect(environmentsAPI.listAvailable).toHaveBeenCalled()
    expect(wrapper.text()).toContain('Python 3.12.13')
    expect(wrapper.text()).toContain('最低内存：4096 MB')
    expect(wrapper.text()).toContain('numpy 2.1.0')
    expect(wrapper.text()).toContain('训练内存 2048 MiB 低于所选环境的最低要求 4096 MiB')
    const trainingMemory = wrapper.get('input[aria-label="训练内存（MiB）"]')
    expect(trainingMemory.element.value).toBe('2048')
    await trainingMemory.setValue('4096')
    await flushPromises()
    expect(wrapper.text()).not.toContain('训练内存 2048 MiB 低于所选环境的最低要求 4096 MiB')
    const evalMemory = wrapper.get('input[aria-label="评测内存（MiB）"]')
    await evalMemory.setValue('1024')
    await flushPromises()
    expect(wrapper.text()).toContain('评测内存 1024 MiB 低于所选环境的最低要求 4096 MiB')
    expect(evalMemory.element.value).toBe('1024')
    // 修改资源不会直接写评测草稿，只有明确保存/试跑才提交
    expect(labsAPI.saveAssessment).not.toHaveBeenCalled()
    expect(labsAPI.baseline).not.toHaveBeenCalled()
  })

  it('D04 区分环境缺失、未安装不可用与加载失败', async () => {
    const missing = await setup({ config: makeConfig({ environment_version_id: null }), envOptions: [], props: { environmentId: null } })
    await nav(missing, '运行环境').trigger('click')
    await flushPromises()
    expect(missing.text()).toContain('当前没有可用的运行环境档位')
    missing.unmount()
    wrappers.splice(wrappers.indexOf(missing), 1)

    const unavailable = await setup({ envOptions: [{ ...environment, availability: 'not_installed', installed: false }] })
    await nav(unavailable, '运行环境').trigger('click')
    await flushPromises()
    expect(unavailable.text()).toContain('不可用（尚未安装）')
    unavailable.unmount()
    wrappers.splice(wrappers.indexOf(unavailable), 1)

    const failed = await setup({ envLoadError: new Error('offline') })
    await nav(failed, '运行环境').trigger('click')
    await flushPromises()
    expect(failed.text()).toContain('运行环境列表加载失败')
    expect(failed.text()).not.toContain('当前没有可用的运行环境档位')
  })

  it('D05 评分项实时合计、增删、错误定位并保留老师输入；出错时保存草稿不写入', async () => {
    const wrapper = await setup()
    await nav(wrapper, '评分标准').trigger('click')
    await flushPromises()
    expect(wrapper.get('.rubric-total').text()).toContain('100 / 100')
    const rows = () => wrapper.findAll('tr[data-criterion-index]')
    expect(rows()).toHaveLength(2)
    await rows()[0].get('button').trigger('click')
    await flushPromises()
    const maxScore = wrapper.get('input[aria-label="评分项满分"]')
    await maxScore.setValue('50')
    await flushPromises()
    expect(wrapper.get('.rubric-total').text()).toContain('80 / 100')
    expect(wrapper.text()).toContain('还差 20 分')
    expect(maxScore.element.value).toBe('50')
    await button(wrapper, '保存草稿').trigger('click')
    await flushPromises()
    expect(labsAPI.saveAssessment).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('还差 20 分')
    const nameInput = wrapper.get('input[aria-label="评分项名称"]')
    await nameInput.setValue('')
    await flushPromises()
    const nameError = wrapper.findAll('button').find((b) => b.text().includes('请填写评分项名称'))
    expect(nameError, '应显示可定位的逐项错误').toBeDefined()
    await nameError.trigger('click')
    await flushPromises()
    expect(wrapper.get('input[aria-label="评分项名称"]').element.value).toBe('')
    await wrapper.get('input[aria-label="评分项名称"]').setValue('修正后的评分项')
    await flushPromises()
    expect(wrapper.text()).not.toContain('请填写评分项名称')
    expect(wrapper.get('input[aria-label="评分项名称"]').element.value).toBe('修正后的评分项')
    await button(wrapper, '添加评分项').trigger('click')
    await flushPromises()
    expect(rows()).toHaveLength(3)
    // 新增项默认 10 分，合计 90；仍有合计提示，输入保留
    expect(wrapper.get('.rubric-total').text()).toContain('90 / 100')
    await button(wrapper, '删除这项标准').trigger('click')
    await flushPromises()
    expect(rows()).toHaveLength(2)
  })

  it('D06 分关缺失映射在试跑/发布前提示；展示依赖关系、参考配对与学生视角', async () => {
    const broken = progressionFixture({ stages: [{ ...progressionFixture().stages[0], cell_ids: ['c1', 'gone-cell'] }] })
    const wrapper = await setup({ config: makeConfig({ progression: normalizeProgression(broken) }), assessment: draftAssessment(makeConfig({ progression: normalizeProgression(broken) })) })
    await nav(wrapper, '分关设置').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('映射失效')
    expect(wrapper.text()).toContain('缺失映射')
    expect(wrapper.text()).toContain('修复前不能参考试跑或发布')
    expect(wrapper.text()).toContain('起始关卡')
    expect(wrapper.text()).toContain('未配对')
    expect(wrapper.get('.student-preview-list').text()).toContain('第 1 关')
    expect(wrapper.get('.student-preview-list').text()).toContain('读取数据')
    expect(wrapper.get('.student-preview-list').text()).toContain('可开始')
    await wrapper.get('select[aria-label="模拟学生已通过关卡数"]').setValue(1)
    await flushPromises()
    expect(wrapper.get('.student-preview-list').text()).toContain('程序通过')
    await nav(wrapper, '确认与试跑').trigger('click')
    await flushPromises()
    expect(button(wrapper, '发布实验评测').element.disabled).toBe(true)
    expect(button(wrapper, '保存并参考试跑').element.disabled).toBe(true)
  })

  it('D07 刷新回来按 validation_run_id 重新查询运行中状态，完成后可发布；发布与整班重评分离', async () => {
    const config = makeConfig()
    const draft = draftAssessment(config, { validated: true, config_hash: 'hash1', validation_run_id: 19 })
    let runCalls = 0
    const wrapper = await setup({
      config, assessment: draft,
      getRun: () => labsAPI.getRun.mockImplementation(async () => {
        runCalls += 1
        if (runCalls === 1) return { data: { id: 19, kind: 'baseline', status: 'running', created_at: '2026-12-17T12:00:00Z', logs: ['[cell 1] 斜率检查通过', '[cell 2] 10.0'] } }
        return { data: { id: 19, kind: 'baseline', status: 'succeeded', created_at: '2026-12-17T12:00:00Z', finished_at: '2026-12-17T12:00:02Z', logs: ['[cell 1] 斜率检查通过', '[cell 2] 10.0'] } }
      }),
      getModule: () => experimentsAPI.getModule.mockResolvedValue({ data: { id: 3, offerings: [{ offering_id: 11, course_id: 8, course_title: '人工智能基础', class_name: '1 班', assessment_id: 9 }] } }),
    })
    await nav(wrapper, '确认与试跑').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('参考试跑 #19')
    expect(wrapper.text()).toContain('运行中')
    expect(wrapper.text()).toContain('[cell 1] 斜率检查通过')
    expect(labsAPI.baseline).not.toHaveBeenCalled() // 刷新恢复只查询，不重复提交
    await button(wrapper, '刷新状态').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('已完成')
    expect(wrapper.text()).toContain('参考试跑通过，可发布当前评测版本。')
    labsAPI.publish.mockResolvedValueOnce({ data: { id: 22, version: 2, status: 'published', config, config_hash: 'hash2', template_version_id: 1 } })
    const publishButton = button(wrapper, '发布实验评测')
    expect(publishButton.element.disabled).toBe(false)
    await publishButton.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('确认冻结并发布实验评测')
    await button(wrapper, '确认冻结并发布').trigger('click')
    await flushPromises()
    expect(labsAPI.publish).toHaveBeenCalledTimes(1)
    expect(labsAPI.publish).toHaveBeenCalledWith('module', 3, null, { expected_base: 1, expected_hash: 'hash1' })
    expect(labsAPI.saveAssessment).not.toHaveBeenCalled()
    expect(labsAPI.regradeBatch).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('第 2 版实验评测已发布')
    expect(wrapper.text()).toContain('不会自动影响已有班级或重评成绩')
    expect(wrapper.text()).toContain('班级使用版本')
  })

  it('D07 只试跑未改内容不会保存模板或评测草稿，不误失效已验证状态', async () => {
    const config = makeConfig()
    const draft = draftAssessment(config, { validated: true, config_hash: 'hash1' })
    const wrapper = await setup({ config, assessment: draft, wizardState: { mode: 'auto', config, base: 1, step: 0 } })
    expect(wrapper.text()).toContain('已保存到草稿')
    await nav(wrapper, '确认与试跑').trigger('click')
    await flushPromises()
    expect(button(wrapper, '发布实验评测').element.disabled).toBe(false)
    labsAPI.baseline.mockResolvedValueOnce({ data: { id: 20, kind: 'baseline', status: 'queued', logs: [] } })
    labsAPI.getRun.mockResolvedValueOnce({ data: { id: 20, kind: 'baseline', status: 'queued', logs: [] } })
    await button(wrapper, '重新试跑').trigger('click')
    await flushPromises()
    expect(saveTemplate).not.toHaveBeenCalled()
    expect(labsAPI.saveWizard).not.toHaveBeenCalled()
    expect(labsAPI.saveAssessment).not.toHaveBeenCalled()
    expect(labsAPI.baseline).toHaveBeenCalledTimes(1)
    expect(labsAPI.baseline).toHaveBeenCalledWith('module', 3)
    expect(wrapper.text()).toContain('参考试跑 #20')
    expect(wrapper.text()).toContain('排队中')
  })

  it('D07 刷新时 failed 试跑显示失败原因且不假成功；可重新试跑但不自动发布', async () => {
    const config = makeConfig()
    const draft = draftAssessment(config, { validated: false, validation_run_id: 21 })
    const wrapper = await setup({
      config, assessment: draft,
      getRun: () => labsAPI.getRun.mockResolvedValue({ data: { id: 21, kind: 'baseline', status: 'failed', error_message: '容器启动失败', logs: ['traceback...'] } }),
    })
    await nav(wrapper, '确认与试跑').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('参考试跑 #21')
    expect(wrapper.text()).toContain('失败')
    expect(wrapper.text()).toContain('容器启动失败')
    expect(wrapper.text()).not.toContain('参考试跑通过，可发布当前评测版本。')
    expect(wrapper.text()).not.toContain('参考试跑通过，可发布本版标准')
    expect(button(wrapper, '发布实验评测').element.disabled).toBe(true)
    expect(button(wrapper, '保存并参考试跑').element.disabled).toBe(false)
    expect(labsAPI.publish).not.toHaveBeenCalled()
  })

  it('模板保存失败时停止评测保存与试跑，输入与错误提示保留', async () => {
    const wrapper = await setup({ templateDirty: true })
    saveTemplate.mockResolvedValue(false)
    await nav(wrapper, '确认与试跑').trigger('click')
    await flushPromises()
    labsAPI.baseline.mockResolvedValue({ data: { id: 20, kind: 'baseline', status: 'queued' } })
    await button(wrapper, '保存并参考试跑').trigger('click')
    await flushPromises()
    expect(saveTemplate).toHaveBeenCalledTimes(1)
    expect(labsAPI.saveAssessment).not.toHaveBeenCalled()
    expect(labsAPI.baseline).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('Notebook 保存冲突')
  })

  it('发布门禁：未确认评分标准时不能参考试跑或发布', async () => {
    const wrapper = await setup({ config: makeConfig({ confirmed: false }) })
    await nav(wrapper, '确认与试跑').trigger('click')
    await flushPromises()
    expect(button(wrapper, '保存并参考试跑').element.disabled).toBe(true)
    expect(button(wrapper, '发布实验评测').element.disabled).toBe(true)
    const checkbox = wrapper.get('input[aria-label="确认评分要求、等级和分值"]')
    await checkbox.setValue(true)
    await flushPromises()
    expect(button(wrapper, '保存并参考试跑').element.disabled).toBe(false)
  })

  it('班级链接按角色生成：教师保持 /teacher，管理员使用 /admin', async () => {
    const offeringPayload = { id: 3, offerings: [{ offering_id: 9, course_id: 4, course_title: '机器学习', class_name: '1班', assessment_id: null }] }
    const teacherWrapper = await setup({ getModule: () => experimentsAPI.getModule.mockResolvedValue({ data: offeringPayload }) })
    await nav(teacherWrapper, '确认与试跑').trigger('click')
    await flushPromises()
    expect(teacherWrapper.get('.offering-links a').attributes('href')).toBe('/teacher/courses/4/manage?offering_id=9')

    authState.role = 'admin'
    authState.isAdmin = true
    const adminWrapper = await setup({ getModule: () => experimentsAPI.getModule.mockResolvedValue({ data: offeringPayload }) })
    await nav(adminWrapper, '确认与试跑').trigger('click')
    await flushPromises()
    expect(adminWrapper.get('.offering-links a').attributes('href')).toBe('/admin/courses/4/manage?offering_id=9')
  })
})
