import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { nextTick } from 'vue'
vi.mock('../../../api/labProgression.js', () => ({
  labProgressionAPI: {
    getProgression: vi.fn(),
    listAttempts: vi.fn(),
    retryStageCheck: vi.fn(),
    createRecovery: vi.fn(),
    cancelRecovery: vi.fn(),
    getNotebookDatasetFile: vi.fn(),
  },
}))
import { labProgressionAPI } from '../../../api/labProgression.js'
import { useExperimentStore } from '../../../stores/experiment.js'
import { useProgressionStore } from '../../../stores/progression.js'
import StageProgressionPanel from '../StageProgressionPanel.vue'

function payload(overrides = {}) {
  return {
    enabled: true,
    record_revision: 3,
    progression_revision: 7,
    can_edit: true,
    can_execute: true,
    can_submit: false,
    kernel_state: 'ready',
    active_task: null,
    stages: [
      {
        id: 'stage-1', title: '数据读取与探索', required: true, cell_ids: ['c1', 'c2'], report_cell_ids: ['report'],
        state: 'program_passed', attempt_count: 1, check_trigger_cell_id: 'c2',
        feedback: { message: '上一关完成得不错', stale: false },
        checks: [{ id: 'check-1', status: 'passed', message_pass: '数据集读取正确' }],
      },
      {
        id: 'stage-2', title: 'PCA 降维', required: true, cell_ids: ['c3'], report_cell_ids: [],
        state: 'not_passed', attempt_count: 2,
        checks: [{ id: 'check-2', status: 'failed', message_fail: '特征矩阵形状应为 150×4' }],
      },
      {
        id: 'stage-3', title: '选做：K 值选择', required: false, cell_ids: ['c4'], report_cell_ids: [],
        state: 'locked', attempt_count: 0, checks: [],
      },
    ],
    datasets: [{ id: 7, name: 'Iris 教学数据', files: [{ id: 11, path: 'iris.csv', size_bytes: 2048 }] }],
    ...overrides,
  }
}

let wrappers = []
async function setup(data = payload()) {
  const experiment = useExperimentStore()
  experiment.recordId = 101
  experiment.recordRevision = 3
  experiment.cells = [
    { id: 'c1', type: 'code', source: 'a=1', order: 0, student_editable: true },
    { id: 'c2', type: 'code', source: 'b=2', order: 1, student_editable: true },
    { id: 'c3', type: 'code', source: 'c=3', order: 2, student_editable: true },
    { id: 'c4', type: 'code', source: 'd=4', order: 3, student_editable: true },
    { id: 'report', type: 'markdown', source: '', order: 4, student_editable: true },
  ]
  vi.spyOn(experiment, 'flushSave').mockResolvedValue(true)
  labProgressionAPI.getProgression.mockResolvedValue({ data })
  const progression = useProgressionStore()
  await progression.open(101)
  const wrapper = mount(StageProgressionPanel)
  wrappers.push(wrapper)
  await flushPromises()
  return { wrapper, progression, experiment }
}
const button = (wrapper, text) => wrapper.findAll('button').find((item) => item.text().includes(text))
const stageItem = (wrapper, stageId) => wrapper.get(`[data-stage-id="${stageId}"]`)

describe('学生端分关学习面板', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    setActivePinia(createPinia())
  })
  afterEach(() => {
    for (const wrapper of wrappers.splice(0)) wrapper.unmount()
    try { useProgressionStore().destroy() } catch { /* ignore */ }
    vi.useRealTimers()
  })

  it('renders stage states, progress summary, feedback, checks and public data', async () => {
    const { wrapper } = await setup()
    expect(wrapper.get('.stage-progression-head').text()).toContain('必做关 1 / 2 已通过')
    expect(stageItem(wrapper, 'stage-1').text()).toContain('程序通过')
    expect(stageItem(wrapper, 'stage-2').text()).toContain('未通过')
    expect(stageItem(wrapper, 'stage-3').text()).toContain('未解锁')
    expect(stageItem(wrapper, 'stage-2').text()).toContain('特征矩阵形状应为 150×4')
    expect(stageItem(wrapper, 'stage-2').text()).toContain('尝试 2 次')
    expect(stageItem(wrapper, 'stage-3').text()).toContain('完成前面的必做关后自动解锁')
    expect(stageItem(wrapper, 'stage-1').text()).toContain('报告格 1')
    expect(wrapper.text()).toContain('公开教学数据')
    expect(wrapper.text()).toContain('/course/iris.csv')
  })

  it('refreshes queued AI feedback through completion without disabling submission', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    const feedbackPayload = feedback => {
      const stages = payload().stages
      stages[0].feedback = feedback
      return { data: payload({ stages, can_submit: true }) }
    }
    const { wrapper } = await setup(feedbackPayload({ status: 'queued' }).data)
    expect(wrapper.text()).toContain('AI 反馈排队中')
    expect(button(wrapper, '提交实验').element.disabled).toBe(false)
    labProgressionAPI.getProgression
      .mockResolvedValueOnce(feedbackPayload({ status: 'running' }))
      .mockResolvedValueOnce(feedbackPayload({
        status: 'ready',
        result: { summary: '检查已完成', strengths: ['成功读取数据'], suggestions: ['补充异常值说明'] },
      }))
    await vi.advanceTimersByTimeAsync(2500)
    expect(wrapper.text()).toContain('正在生成 AI 反馈')
    await vi.advanceTimersByTimeAsync(2500)
    expect(stageItem(wrapper, 'stage-1').text()).toContain('亮点：成功读取数据')
    expect(stageItem(wrapper, 'stage-1').text()).toContain('建议：补充异常值说明')
    await vi.advanceTimersByTimeAsync(5000)
    expect(labProgressionAPI.getProgression).toHaveBeenCalledTimes(3)
  })

  it('runs the current stage and all stages through store actions', async () => {
    const { wrapper, progression } = await setup()
    const runStageSpy = vi.spyOn(progression, 'runStage').mockResolvedValue(true)
    const runAllSpy = vi.spyOn(progression, 'runAll').mockResolvedValue(true)
    await button(wrapper, '运行当前关').trigger('click')
    expect(runStageSpy.mock.calls[0][0]).toBe('stage-2')
    await button(wrapper, '运行全部').trigger('click')
    expect(runAllSpy).toHaveBeenCalled()
    // 下移的 stage-2 允许运行，锁定关卡按钮禁用
    expect(stageItem(wrapper, 'stage-3').findAll('button').find((item) => item.text() === '运行本关').element.disabled).toBe(true)
  })

  it('continues running subsequent stages when execution triggers an automatic progress refresh', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    const [required, , optional] = payload().stages
    required.state = 'available'
    required.cell_ids = ['c2']
    const { wrapper, experiment } = await setup(payload({ stages: [required, optional] }))
    const execute = vi.spyOn(experiment, 'executeCell').mockImplementation(async cellId => {
      experiment.executingCellId = cellId
      await nextTick()
      experiment.progressionRevision += 1
      labProgressionAPI.getProgression.mockResolvedValue({ data: payload({
        progression_revision: experiment.progressionRevision,
        stages: [
          { ...required, state: 'program_passed' },
          { ...optional, state: cellId === 'c2' ? 'available' : 'program_passed' },
        ],
      }) })
      experiment.executingCellId = null
      return { status: 'succeeded' }
    })
    await button(wrapper, '运行全部').trigger('click')
    await vi.advanceTimersByTimeAsync(5000)
    expect(execute.mock.calls.map(([id]) => id)).toEqual(['c2', 'c4'])
    expect(stageItem(wrapper, 'stage-3').text()).toContain('程序通过')
    expect(wrapper.text()).not.toContain('已取消本次运行')
  })

  it('shows the read-only lock and lets the student cancel an active check', async () => {
    const { wrapper, progression } = await setup(payload({
      active_task: { kind: 'stage_check', id: 21, status: 'running', stage_id: 'stage-2', progress: { index: 1, total: 2 } },
    }))
    expect(wrapper.text()).toContain('程序检查进行中')
    expect(wrapper.text()).toContain('整份作答暂时只读')
    expect(button(wrapper, '运行全部').element.disabled).toBe(true)
    const cancelSpy = vi.spyOn(progression, 'cancelActive').mockResolvedValue(true)
    await button(wrapper, '停止等待检查').trigger('click')
    expect(cancelSpy).toHaveBeenCalled()
  })

  it('shows the kernel recovery prompt with the cells to rerun and triggers one-click recovery', async () => {
    const { wrapper, progression } = await setup(payload({
      kernel_state: 'needs_recovery',
      recovery: { id: 5, status: 'queued', cell_ids: ['c1', 'c2'] },
    }))
    const alert = wrapper.get('.stage-recovery')
    expect(alert.text()).toContain('运行环境需要恢复')
    expect(alert.text()).toContain('待重跑')
    expect(alert.text()).toContain('c1')
    const recoverSpy = vi.spyOn(progression, 'recover').mockResolvedValue(true)
    await button(wrapper, '一键恢复前置状态').trigger('click')
    expect(recoverSpy).toHaveBeenCalled()
  })

  it('offers check retry and attempt history for a failed stage', async () => {
    labProgressionAPI.listAttempts.mockResolvedValue({
      data: { items: [{ id: 1, attempt_number: 2, status: 'failed', created_at: '2026-11-02T17:04:05', checks: [{ id: 'check-2', status: 'failed', message: '形状不正确' }], teacher_decision: { action: 'confirm', reason: '课堂检查' } }], total: 1 },
    })
    const { wrapper, progression } = await setup()
    const retrySpy = vi.spyOn(progression, 'retryCheck').mockResolvedValue(true)
    await button(wrapper, '重试检查').trigger('click')
    expect(retrySpy).toHaveBeenCalledWith('stage-2')
    // 尝试历史按需加载
    const failedStage = stageItem(wrapper, 'stage-2')
    await failedStage.findAll('button').find((item) => item.text() === '查看尝试记录').trigger('click')
    await flushPromises()
    expect(labProgressionAPI.listAttempts).toHaveBeenCalledWith(101, 'stage-2', { page: 1, page_size: 20 })
    expect(failedStage.text()).toContain('第 2 次')
    expect(failedStage.get('.stage-attempt-time').text()).toBe(new Date('2026-11-02T17:04:05Z').toLocaleString('zh-CN'))
    expect(failedStage.text()).toContain('教师确认通过：课堂检查')
  })

  it('翻页失败时不伪装空记录，重试仍取该页，能回到最新尝试', async () => {
    const page = n => ({ data: {
      items: [{ id: n, status: 'failed', attempt_number: n === 1 ? 21 : 1 }], total: 21, page: n, page_size: 20,
    } })
    labProgressionAPI.listAttempts.mockResolvedValueOnce(page(1)).mockRejectedValueOnce(new Error('断网'))
      .mockResolvedValueOnce(page(2)).mockResolvedValueOnce(page(1))
    const { wrapper } = await setup()
    const failed = stageItem(wrapper, 'stage-2')
    await button(failed, '查看尝试记录').trigger('click')
    await flushPromises()
    const history = failed.get('.stage-attempts')
    expect(history.text()).toContain('第 21 次')
    expect(history.text()).toContain('1 / 2')
    await button(history, '下一页').trigger('click')
    await flushPromises()
    expect(history.find('[role="alert"]').exists()).toBe(true)
    expect(history.text()).not.toContain('暂无尝试记录')
    await button(history, '重试').trigger('click')
    await flushPromises()
    expect(history.text()).toContain('第 1 次')
    expect(button(history, '下一页').element.disabled).toBe(true)
    await button(history, '上一页').trigger('click')
    await flushPromises()
    expect(history.text()).toContain('第 21 次')
    expect(labProgressionAPI.listAttempts.mock.calls.map(([, , params]) => params.page)).toEqual([1, 2, 2, 1])
  })

  it('关卡尝试次数变化时重新载入展开的历史，关闭后不重复请求', async () => {
    const { wrapper, progression } = await setup()
    labProgressionAPI.listAttempts.mockResolvedValueOnce({ data: { items: [{ id: 2 }] } })
      .mockResolvedValueOnce({ data: { items: [{ id: 3 }] } })
    const stage = stageItem(wrapper, 'stage-2')
    await button(stage, '查看尝试记录').trigger('click')
    await flushPromises()
    const update = async count => {
      const data = payload()
      data.stages[1].attempt_count = count
      labProgressionAPI.getProgression.mockResolvedValue({ data })
      await progression.refresh()
      await flushPromises()
    }
    await update(2)
    expect(labProgressionAPI.listAttempts).toHaveBeenCalledTimes(1)
    await update(3)
    expect(stage.get('.stage-attempts').text()).toContain('第 3 次')
    await button(stage, '收起尝试').trigger('click')
    await update(4)
    expect(labProgressionAPI.listAttempts).toHaveBeenCalledTimes(2)
  })

  it('only enables formal submission when the server permission allows it', async () => {
    const first = await setup()
    expect(button(first.wrapper, '提交实验').element.disabled).toBe(true)
    first.wrapper.unmount()
    wrappers = wrappers.filter((item) => item !== first.wrapper)
    const stages = payload().stages
    stages[2].state = 'teacher_confirmed'
    const { wrapper, experiment } = await setup(payload({ can_submit: true, stages }))
    expect(stageItem(wrapper, 'stage-3').get('input[type="checkbox"]').element.checked).toBe(true)
    const submitSpy = vi.spyOn(experiment, 'submitExperiment').mockResolvedValue(true)
    await button(wrapper, '提交实验').trigger('click')
    expect(submitSpy).toHaveBeenCalledWith({ optional_stage_ids: ['stage-3'] })
  })

  it('refreshes stage states when a save or execution bumps the progression revision', async () => {
    const { wrapper, experiment, progression } = await setup()
    const refresh = vi.spyOn(progression, 'refresh').mockResolvedValue(null)
    experiment.progressionRevision = 11
    await flushPromises()
    expect(refresh).toHaveBeenCalled()
    expect(wrapper.find('.stage-progression').exists()).toBe(true)
  })

  it('shows a resumable pause when a long execution stops auto-refreshing', async () => {
    const { wrapper, experiment, progression } = await setup()
    experiment.executionPollingPaused = { executionId: 41, cellId: 'c2', execRecordId: 101, timeoutSeconds: 3600 }
    await flushPromises()
    const paused = wrapper.get('.stage-paused')
    expect(paused.text()).toContain('已暂停自动刷新')
    expect(button(wrapper, '运行全部').element.disabled).toBe(true)
    const resume = vi.spyOn(experiment, 'resumeExecutionPolling').mockReturnValue(true)
    await paused.findAll('button').find((item) => item.text().includes('继续等待')).trigger('click')
    expect(resume).toHaveBeenCalled()
    expect(progression.enabled).toBe(true)
    experiment.executionPollingPaused = null
  })

  it('shows an operation error with a retry action and never hides failed checks as passed', async () => {
    const { wrapper, progression } = await setup()
    progression.error = '有执行、检查或恢复任务正在进行，请稍候'
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('有执行、检查或恢复任务正在进行')
    const refreshSpy = vi.spyOn(progression, 'refresh').mockResolvedValue(null)
    await button(wrapper, '重试加载').trigger('click')
    expect(refreshSpy).toHaveBeenCalled()
  })
})
