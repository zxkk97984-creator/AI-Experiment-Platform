import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { defineComponent } from 'vue'
import NotebookPlayer from '../NotebookPlayer.vue'
import { useExperimentStore } from '../../../stores/experiment.js'

const routerState = vi.hoisted(() => ({
  push: vi.fn(),
  leaveHook: null,
  updateHook: null,
  route: { query: {} },
}))

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: routerState.push, currentRoute: { value: routerState.route } }),
  onBeforeRouteLeave: (hook) => {
    routerState.leaveHook = hook
  },
  onBeforeRouteUpdate: (hook) => {
    routerState.updateHook = hook
  },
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
    listSubmissions: vi.fn(),
    cancelExecution: vi.fn(),
    interrupt: vi.fn(),
    restart: vi.fn(),
  },
}))

import { experimentsAPI } from '../../../api/experiments.js'

const CodeCellStub = defineComponent({
  name: 'CodeCell',
  props: {
    cell: { type: Object, required: true },
    readonly: { type: Boolean, default: false },
  },
  emits: ['execute', 'update:source'],
  template: '<div class="code-cell-stub" :data-id="cell.id" :data-readonly="String(readonly)" />',
})

const MarkdownCellStub = defineComponent({
  name: 'MarkdownCell',
  props: { cell: { type: Object, required: true } },
  template: '<div class="markdown-cell-stub" :data-id="cell.id" />',
})

function detailResponse(overrides = {}) {
  return {
    data: {
      id: 101,
      record_revision: 2,
      entry_name: '统一 Player',
      entry_description: '课程与独立实验共用',
      cells: [
        {
          id: 'intro',
          type: 'markdown',
          source: '# Intro',
          order: 0,
          student_editable: false,
        },
        {
          id: 'seed',
          type: 'code',
          source: 'seed = 1',
          order: 1,
          student_editable: false,
        },
        {
          id: 'work',
          type: 'code',
          source: 'answer = 0',
          order: 2,
          student_editable: true,
        },
      ],
      ...overrides,
    },
  }
}

async function mountPlayer(props = { mode: 'module', entryId: 7 }) {
  const wrapper = mount(NotebookPlayer, {
    props,
    global: {
      plugins: [createPinia()],
      stubs: {
        CodeCell: CodeCellStub,
        MarkdownCell: MarkdownCellStub,
        AppIcon: { template: '<span class="icon-stub" />', props: ['name', 'size'] },
      },
    },
  })
  await flushPromises()
  return wrapper
}

describe('NotebookPlayer', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    routerState.leaveHook = null
    routerState.updateHook = null
    routerState.route = { query: {} }
    setActivePinia(createPinia())
    experimentsAPI.ensureForLesson.mockResolvedValue({
      data: { id: 101, record_revision: 2 },
    })
    experimentsAPI.ensureForModule.mockResolvedValue({
      data: { id: 101, record_revision: 2 },
    })
    experimentsAPI.getRecordDetail.mockResolvedValue(detailResponse())
  })

  it.each([
    [{ mode: 'lesson', entryId: 11, courseId: 3 }, 'ensureForLesson', 11],
    [{ mode: 'module', entryId: 7 }, 'ensureForModule', 7],
  ])('loads both student routes through the shared player', async (props, method, id) => {
    const wrapper = await mountPlayer(props)

    expect(experimentsAPI[method]).toHaveBeenCalledWith(id)
    expect(wrapper.get('.player-title').text()).toBe('统一 Player')
    expect(wrapper.findAll('.code-cell-stub')).toHaveLength(2)
  })

  it('renders fixed notebook structure and passes readonly only to locked cells', async () => {
    const wrapper = await mountPlayer()
    const codeCells = wrapper.findAll('.code-cell-stub')

    expect(codeCells[0].attributes('data-readonly')).toBe('true')
    expect(codeCells[1].attributes('data-readonly')).toBe('false')
    expect(wrapper.text()).not.toMatch(/添加 Cell|删除 Cell|复制 Cell|上移|下移|排序/)
  })

  it('keeps advanced Kernel actions in the secondary menu', async () => {
    const wrapper = await mountPlayer()

    expect(wrapper.text()).not.toContain('重启 Kernel')
    await wrapper.get('[title="更多操作"]').trigger('click')
    expect(wrapper.text()).toContain('全部运行')
    expect(wrapper.text()).toContain('中断运行')
    expect(wrapper.text()).toContain('重启 Kernel')
  })

  it('shows the running cell status and cancels the active execution from the menu', async () => {
    const wrapper = await mountPlayer()
    const store = useExperimentStore()
    experimentsAPI.cancelExecution.mockResolvedValue({ data: { id: 5, status: 'cancelled' } })
    store.cells[0].isRunning = true
    store.executingCellId = 'intro'
    store.activeExecutionId = 5
    await wrapper.vm.$nextTick()

    expect(wrapper.get('.player-exec-alert.running').text()).toContain('正在运行单元格')
    await wrapper.get('[title="更多操作"]').trigger('click')
    await wrapper.findAll('.menu-item').find((item) => item.text().includes('中断运行')).trigger('click')
    expect(experimentsAPI.cancelExecution).toHaveBeenCalledWith(101, 5)
  })

  it('shows a unified revision conflict banner with a page refresh action', async () => {
    const wrapper = await mountPlayer()
    const store = useExperimentStore()
    store.conflict = true
    store.error = { code: 'RECORD_REVISION_CONFLICT', message: '作答已在其他页面更新，请刷新页面后重试' }
    await wrapper.vm.$nextTick()

    const banner = wrapper.get('.player-conflict')
    expect(banner.attributes('role')).toBe('alert')
    expect(banner.text()).toContain('作答已在其他页面更新')
    expect(banner.findAll('button').some((button) => button.text() === '刷新页面')).toBe(true)
    wrapper.unmount()
  })

  it('offers a manual continue when long execution polling reaches its deadline', async () => {
    const wrapper = await mountPlayer()
    const store = useExperimentStore()
    store.cells[0].isRunning = true
    store.executingCellId = 'seed'
    store.executionPollingPaused = { executionId: 41, cellId: 'seed', execRecordId: 101, timeoutSeconds: 3600 }
    await wrapper.vm.$nextTick()

    const alert = wrapper.get('.player-exec-alert.warning')
    expect(alert.text()).toContain('任务仍在运行')
    expect(alert.text()).toContain('继续等待')
    const resume = vi.spyOn(store, 'resumeExecutionPolling').mockReturnValue(true)
    await alert.get('button').trigger('click')
    expect(resume).toHaveBeenCalled()
    wrapper.unmount()
  })

  it('surfaces state-lost as an explicit alert instead of a silent failure', async () => {
    const wrapper = await mountPlayer()
    const store = useExperimentStore()
    store.kernelStateLost = true
    await wrapper.vm.$nextTick()

    expect(wrapper.get('.player-exec-alert.error').text()).toContain('内核状态已丢失')
    expect(wrapper.get('.player-exec-alert.error').text()).toContain('从头重新运行')
  })

  it('shows a dedicated not-released state instead of a generic load failure', async () => {
    experimentsAPI.ensureForLesson.mockRejectedValue({
      response: {
        status: 403,
        data: { detail: { code: 'EXPERIMENT_NOT_RELEASED', message: '该实验尚未向本班发布' } },
      },
    })
    const wrapper = await mountPlayer({ mode: 'lesson', entryId: 875, courseId: 98 })

    expect(wrapper.text()).toContain('实验尚未发布')
    expect(wrapper.text()).toContain('该实验尚未向本班发布')
    expect(wrapper.text()).toContain('返回课程')
    expect(wrapper.text()).not.toContain('加载失败')
  })

  it.each([false, true])('连续返回共享同一次保存判定，只放行最后一次导航（允许=%s）', async allowed => {
    const view = await mountPlayer()
    let decide
    const check = vi.spyOn(useExperimentStore(), 'canNavigate').mockReturnValue(
      new Promise(resolve => { decide = resolve }),
    )
    const first = routerState.leaveHook({}, {})
    const second = routerState.leaveHook({}, {})
    const settled = vi.fn()
    second.then(settled)
    await flushPromises()
    expect(settled).not.toHaveBeenCalled()
    decide(allowed)
    await expect(Promise.all([first, second])).resolves.toEqual([false, allowed])
    expect(check).toHaveBeenCalledOnce()
    view.unmount()
  })

  it('离开被其他守卫取消后，下次返回仍需检查新修改', async () => {
    const view = await mountPlayer()
    const check = vi.spyOn(useExperimentStore(), 'canNavigate').mockResolvedValueOnce(true).mockResolvedValueOnce(false)
    await expect(routerState.leaveHook({}, {})).resolves.toBe(true)
    await expect(routerState.leaveHook({}, {})).resolves.toBe(false)
    expect(check).toHaveBeenCalledTimes(2)
    view.unmount()
  })

  it('返回与原地切换实验交错时，取消离开不会切换记录', async () => {
    const view = await mountPlayer()
    const store = useExperimentStore()
    const check = vi.spyOn(store, 'canNavigate').mockResolvedValue(false)
    const destroy = vi.spyOn(store, 'destroy')
    experimentsAPI.ensureForModule.mockClear()
    const leave = routerState.leaveHook({}, {})
    const update = routerState.updateHook({ params: { id: 8 } }, { params: { id: 7 } })
    await expect(Promise.all([leave, update])).resolves.toEqual([false, false])
    expect(check).toHaveBeenCalledOnce()
    expect(destroy).not.toHaveBeenCalled()
    expect(experimentsAPI.ensureForModule).not.toHaveBeenCalled()
    view.unmount()
  })

  it('保存期间连续切换实验只加载最后一个目标', async () => {
    const view = await mountPlayer()
    const check = vi.spyOn(useExperimentStore(), 'canNavigate').mockResolvedValue(true)
    experimentsAPI.ensureForModule.mockClear()
    const first = routerState.updateHook({ params: { id: 8 } }, { params: { id: 7 } })
    const second = routerState.updateHook({ params: { id: 9 } }, { params: { id: 7 } })
    await Promise.all([first, second])
    expect(check).toHaveBeenCalledOnce()
    expect(experimentsAPI.ensureForModule.mock.calls).toEqual([[9]])
    view.unmount()
  })

  it('blocks route leave when the store cannot safely save', async () => {
    const wrapper = await mountPlayer()
    const store = useExperimentStore()
    vi.spyOn(store, 'canNavigate').mockResolvedValue(false)

    await expect(routerState.leaveHook({}, {})).resolves.toBe(false)
    expect(store.canNavigate).toHaveBeenCalledOnce()

    wrapper.unmount()
  })

  it('allows route leave after a successful flush', async () => {
    const wrapper = await mountPlayer()
    const store = useExperimentStore()
    vi.spyOn(store, 'canNavigate').mockResolvedValue(true)

    await expect(routerState.leaveHook({}, {})).resolves.toBe(true)

    wrapper.unmount()
  })

  it('does not replace the record when an in-place route update cannot save', async () => {
    const wrapper = await mountPlayer()
    const store = useExperimentStore()
    vi.spyOn(store, 'canNavigate').mockResolvedValue(false)
    experimentsAPI.ensureForModule.mockClear()

    await expect(routerState.updateHook({ params: { id: '8' } }, {})).resolves.toBe(false)
    expect(experimentsAPI.ensureForModule).not.toHaveBeenCalled()

    wrapper.unmount()
  })
  it('keeps the offering query on initial load and on an in-place route change', async () => {
    routerState.route = { query: { offering_id: '11' } }
    const wrapper = await mountPlayer()
    expect(experimentsAPI.ensureForModule).toHaveBeenCalledWith(7, 11)
    const store = useExperimentStore()
    vi.spyOn(store, 'canNavigate').mockResolvedValue(true)
    await routerState.updateHook({ params: { id: 8 }, query: { offering_id: '12' } }, {})
    expect(experimentsAPI.ensureForModule).toHaveBeenCalledWith(8, 12)
    wrapper.unmount()
  })
  it('updates load errors and reloads history when a route reuses the player', async () => {
    experimentsAPI.ensureForModule
      .mockRejectedValueOnce({ response: { status: 404 } })
      .mockResolvedValueOnce({ data: { id: 102, record_revision: 2 } })
    experimentsAPI.listSubmissions.mockResolvedValueOnce({ data: { items: [{ attempt_number: 3 }] } })
    const wrapper = await mountPlayer()
    expect(wrapper.text()).toContain('资源不存在')

    await routerState.updateHook({ params: { id: 8 }, query: {} }, { params: { id: 7 }, query: {} })
    expect(experimentsAPI.listSubmissions).toHaveBeenCalledWith({ record_id: 102 })
    expect(wrapper.text()).toContain('统一 Player')
    expect(wrapper.text()).toContain('最近提交：第 3 次')

    experimentsAPI.ensureForModule.mockRejectedValueOnce({ response: { status: 404 } })
    await routerState.updateHook({ params: { id: 9 }, query: {} }, { params: { id: 8 }, query: {} })
    expect(wrapper.text()).toContain('资源不存在')
    expect(wrapper.text()).not.toContain('统一 Player')
    wrapper.unmount()
  })
  it('shows environment hint under the title (Phase 5)', async () => {
    experimentsAPI.getRecordDetail.mockResolvedValue(detailResponse({
      environment_summary: {
        display_name: '数据分析',
        version_label: 'v1',
        python_version: '3.12',
        imports: ['numpy', 'pandas', 'sklearn'],
        import_policy_mode: 'restricted',
        allowed_imports: ['numpy'],
      },
    }))
    const wrapper = await mountPlayer()
    const env = wrapper.find('.player-env')
    expect(env.exists()).toBe(true)
    expect(env.text()).toContain('数据分析')
    expect(env.text()).toContain('v1')
    expect(env.text()).toContain('numpy · pandas · sklearn')
    expect(env.text()).toContain('允许导入：numpy')
    wrapper.unmount()
  })

  it('hides environment hint when no summary (Phase 5)', async () => {
    const wrapper = await mountPlayer()
    expect(wrapper.find('.player-env').exists()).toBe(false)
    wrapper.unmount()
  })
})
