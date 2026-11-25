import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { defineComponent } from 'vue'
import NotebookPlayer from '../NotebookPlayer.vue'
import ReportCell from '../ReportCell.vue'
import { useProgressionStore } from '../../../stores/progression.js'
import { useExperimentStore } from '../../../stores/experiment.js'

const routerState = vi.hoisted(() => ({
  push: vi.fn(),
  leaveHook: null,
  updateHook: null,
  route: { query: {} },
}))
vi.mock('vue-router', () => ({
  useRouter: () => ({ push: routerState.push, currentRoute: { value: routerState.route } }),
  onBeforeRouteLeave: (hook) => { routerState.leaveHook = hook },
  onBeforeRouteUpdate: (hook) => { routerState.updateHook = hook },
}))
vi.mock('../../../api/experiments.js', () => ({
  experimentsAPI: {
    ensureForLesson: vi.fn(),
    ensureForModule: vi.fn(),
    getRecordDetail: vi.fn(),
    saveCells: vi.fn(),
    executeCell: vi.fn(),
    getExecution: vi.fn(),
    getActiveExecution: vi.fn(),
    cancelExecution: vi.fn(),
    interrupt: vi.fn(),
    restart: vi.fn(),
  },
}))
vi.mock('../../../api/labs.js', () => ({ labsAPI: { checkCell: vi.fn(), getRun: vi.fn() } }))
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
import { experimentsAPI } from '../../../api/experiments.js'
import { labProgressionAPI } from '../../../api/labProgression.js'

const CodeCellStub = defineComponent({
  name: 'CodeCell',
  props: { cell: { type: Object, required: true }, readonly: Boolean, disabled: Boolean },
  emits: ['execute', 'update:source'],
  template: '<div class="code-cell-stub" :data-id="cell.id" :data-readonly="String(readonly)" :data-disabled="String(disabled)" />',
})
const MarkdownCellStub = defineComponent({
  name: 'MarkdownCell',
  props: { cell: { type: Object, required: true } },
  template: '<div class="markdown-cell-stub" :data-id="cell.id" />',
})

function detailResponse() {
  return {
    data: {
      id: 101,
      record_revision: 3,
      entry_name: 'Iris 分关实验',
      entry_description: '逐关完成',
      lab_enabled: true,
      progression_enabled: true,
      cells: [
        { id: 'c1', type: 'markdown', source: '# 读取数据', order: 0, student_editable: false },
        { id: 'c2', type: 'code', source: 'df = 1', order: 1, student_editable: true },
        { id: 'c3', type: 'code', source: 'pca = 2', order: 2, student_editable: true },
        { id: 'report', type: 'markdown', source: '我的分析', order: 3, student_editable: true },
      ],
    },
  }
}
function progressionPayload(overrides = {}) {
  return {
    enabled: true,
    record_revision: 3,
    progression_revision: 5,
    can_edit: true,
    can_execute: true,
    can_submit: false,
    kernel_state: 'ready',
    active_task: null,
    stages: [
      { id: 'stage-1', title: '数据读取与探索', required: true, cell_ids: ['c1', 'c2', 'report'], report_cell_ids: ['report'], state: 'available', attempt_count: 0, checks: [] },
      { id: 'stage-2', title: 'PCA 降维', required: true, cell_ids: ['c3'], report_cell_ids: [], state: 'locked', attempt_count: 0, checks: [] },
    ],
    datasets: [{ id: 7, name: 'Iris 教学数据', files: [{ id: 11, path: 'iris.csv', size_bytes: 2048 }] }],
    ...overrides,
  }
}

async function mountPlayer() {
  const wrapper = mount(NotebookPlayer, {
    props: { mode: 'module', entryId: 7 },
    global: {
      plugins: [createPinia()],
      stubs: { CodeCell: CodeCellStub, MarkdownCell: MarkdownCellStub, AppIcon: { template: '<span class="icon-stub" />', props: ['name', 'size'] } },
    },
  })
  await flushPromises()
  return wrapper
}

describe('NotebookPlayer 分关模式', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    setActivePinia(createPinia())
    routerState.leaveHook = null
    routerState.updateHook = null
    routerState.route = { query: {} }
    experimentsAPI.ensureForModule.mockResolvedValue({ data: { id: 101, record_revision: 3 } })
    experimentsAPI.getRecordDetail.mockResolvedValue(detailResponse())
    experimentsAPI.getActiveExecution.mockResolvedValue({ data: { execution: null } })
    labProgressionAPI.getProgression.mockResolvedValue({ data: progressionPayload() })
  })

  it('switches to staged learning UI and locks content outside the unlocked stage', async () => {
    const wrapper = await mountPlayer()
    expect(labProgressionAPI.getProgression).toHaveBeenCalledWith(101)
    expect(wrapper.find('.stage-progression').exists()).toBe(true)
    expect(wrapper.text()).toContain('分关学习')
    expect(wrapper.text()).toContain('数据读取与探索')
    expect(wrapper.text()).toContain('/course/iris.csv')
    // 非分关的 LabStudentPanel 不渲染，避免与逐关流程重复
    expect(wrapper.find('[aria-label="实验训练与评测"]').exists()).toBe(false)
    const codeCells = wrapper.findAll('.code-cell-stub')
    expect(codeCells[0].attributes('data-readonly')).toBe('false')
    expect(codeCells[1].attributes('data-readonly')).toBe('true')
    wrapper.unmount()
  })

  it('keeps the whole notebook read-only while an execution or check is active', async () => {
    const wrapper = await mountPlayer()
    const progression = useProgressionStore()
    progression.data.active_task = { kind: 'stage_check', id: 21, status: 'running', stage_id: 'stage-1' }
    await wrapper.vm.$nextTick()
    const codeCells = wrapper.findAll('.code-cell-stub')
    expect(codeCells[0].attributes('data-readonly')).toBe('true')
    const reportTextarea = wrapper.get('.report-cell textarea')
    expect(reportTextarea.attributes('readonly')).toBeDefined()
    expect(wrapper.findAll('.code-cell-stub')[0].attributes('data-disabled')).toBe('true')
    wrapper.unmount()
  })

  it('keeps the notebook read-only while a long execution is paused awaiting manual continue', async () => {
    const wrapper = await mountPlayer()
    const experimentStore = useExperimentStore()
    experimentStore.executionPollingPaused = { executionId: 41, cellId: 'c2', execRecordId: 101, timeoutSeconds: 3600 }
    await wrapper.vm.$nextTick()
    expect(wrapper.findAll('.code-cell-stub')[0].attributes('data-readonly')).toBe('true')
    expect(wrapper.get('.report-cell textarea').attributes('readonly')).toBeDefined()
    expect(wrapper.text()).toContain('已暂停自动刷新')
    experimentStore.executionPollingPaused = null
    wrapper.unmount()
  })

  it('keeps report cells editable during an ordinary stage run when the answer is unlocked', async () => {
    const wrapper = await mountPlayer()
    const report = wrapper.get('.report-cell textarea')
    expect(report.attributes('readonly')).toBeUndefined()
    wrapper.unmount()
  })

  it('gates formal submission on the server-provided can_submit permission', async () => {
    const wrapper = await mountPlayer()
    await wrapper.get('[title="更多操作"]').trigger('click')
    expect(wrapper.get('.menu-submit').element.disabled).toBe(true)
    const progression = useProgressionStore()
    progression.data.can_submit = true
    await wrapper.vm.$nextTick()
    expect(wrapper.get('.menu-submit').element.disabled).toBe(false)
    wrapper.unmount()
  })

  it('routes the menu run/stop actions through the staged state machine', async () => {
    const wrapper = await mountPlayer()
    const progression = useProgressionStore()
    const runAllSpy = vi.spyOn(progression, 'runAll').mockResolvedValue(true)
    const cancelSpy = vi.spyOn(progression, 'cancelActive').mockResolvedValue(true)
    await wrapper.get('[title="更多操作"]').trigger('click')
    await wrapper.findAll('.menu-item').find((item) => item.text().includes('全部运行')).trigger('click')
    expect(runAllSpy).toHaveBeenCalled()
    await wrapper.get('[title="更多操作"]').trigger('click')
    progression.data.active_task = { kind: 'execution', id: 9, status: 'running', stage_id: 'stage-1' }
    await wrapper.vm.$nextTick()
    await wrapper.findAll('.menu-item').find((item) => item.text().includes('中断运行')).trigger('click')
    expect(cancelSpy).toHaveBeenCalled()
    wrapper.unmount()
  })

  it('keeps legacy notebooks free of staged UI and progression requests', async () => {
    experimentsAPI.getRecordDetail.mockResolvedValue({
      data: { id: 101, record_revision: 3, entry_name: '普通实验', lab_enabled: false, cells: [{ id: 'c1', type: 'code', source: 'a=1', order: 0, student_editable: true }] },
    })
    const wrapper = await mountPlayer()
    expect(labProgressionAPI.getProgression).not.toHaveBeenCalled()
    expect(wrapper.find('.stage-progression').exists()).toBe(false)
    expect(wrapper.find('.notebook-player').exists()).toBe(true)
    wrapper.unmount()
  })

  it('keeps the report cell component readonly-capable for other hosts', () => {
    const wrapper = mount(ReportCell, { props: { cell: { id: 'r', source: '' }, readonly: true } })
    expect(wrapper.get('textarea').attributes('readonly')).toBeDefined()
    wrapper.unmount()
  })
})
