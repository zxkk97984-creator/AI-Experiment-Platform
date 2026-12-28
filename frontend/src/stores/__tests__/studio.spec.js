import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

const mocks = vi.hoisted(() => ({
  getTemplate: vi.fn(),
  importExisting: vi.fn(),
  createTemplate: vi.fn(),
  updateTemplate: vi.fn(),
  bindTemplate: vi.fn(),
  saveDraft: vi.fn(),
  previewRun: vi.fn(),
  previewInterrupt: vi.fn(),
  previewReset: vi.fn(),
  publish: vi.fn(),
  publishModule: vi.fn(),
  getVersions: vi.fn(),
  getVersion: vi.fn(),
  exportDraft: vi.fn(),
  exportVersion: vi.fn(),
}))

vi.mock('../../api/studio.js', () => ({
  studioAPI: mocks,
}))

vi.mock('../../api/experiments.js', () => ({
  experimentsAPI: { publishModule: mocks.publishModule },
}))

import { useStudioStore } from '../studio.js'
import { useAppStore } from '../app.js'

const codeCell = (overrides = {}) => ({
  id: 'cell-abc12345',
  type: 'code',
  source: 'print(3)',
  order: 0,
  student_editable: true,
  source_hidden: false,
  ...overrides,
})

const template = (id, revision = 1) => ({
  data: { id, name: '模板' + id, draft_revision: revision, module_id: id, status: 'draft',
    draft_cells: [codeCell({ source: '模板' + id })], draft_environment_version_id: 9 },
})

describe('Studio 草稿与模板会话隔离', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    setActivePinia(createPinia())
    mocks.getTemplate.mockImplementation(async id => template(id))
  })

  it('导出草稿的 409 Blob 只提示重新核对，不自动下载新版', async () => {
    const store = useStudioStore()
    await store.open(1)
    const detail = { code: 'REVISION_CONFLICT', message: '草稿已变化，请刷新后重试' }
    const body = new Blob([JSON.stringify({ detail })], { type: 'application/json' })
    body.text = async () => JSON.stringify({ detail })
    mocks.exportDraft.mockRejectedValueOnce({ response: { status: 409, data: body } })
    await store.exportDraft()
    expect(store.conflict).toBe(true)
    expect(store.conflictMessage).toBe(detail.message)
    expect(store.cells[0].source).toBe('模板1')
    await store.exportDraft()
    expect(mocks.exportDraft).toHaveBeenCalledTimes(1)
    expect(mocks.getTemplate).toHaveBeenCalledTimes(1)
  })

  it('原窗口迟到的导出冲突不能冻结新模板，普通失败仍允许再次尝试', async () => {
    const store = useStudioStore()
    await store.open(1)
    let reject
    mocks.exportDraft.mockImplementationOnce(() => new Promise((_, fail) => { reject = fail }))
    const first = store.exportDraft()
    await store.open(2)
    reject({ response: { status: 409, data: { detail: { code: 'REVISION_CONFLICT' } } } })
    await first
    expect(store.conflict).toBe(false)
    expect(useAppStore().toastMessage).not.toBe('导出失败')
    mocks.exportDraft.mockRejectedValueOnce({ response: { status: 409, data: { detail: { code: 'ASSET_MISSING' } } } })
    await store.exportDraft()
    expect(store.conflict).toBe(false)
    expect(useAppStore().toastMessage).toBe('导出失败')
  })

  it('迟到的模板导入不能替换重新打开的草稿', async () => {
    const store = useStudioStore()
    await store.open(1)
    let finish
    mocks.importExisting.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    const old = store.importExisting(new File(['{}'], 'draft.ipynb'))
    store.destroy()
    await store.open(2)
    finish(template(1, 3))
    expect(await old).toBeNull()
    expect(store.cells[0].source).toBe('模板2')
    expect(store.draftRevision).toBe(1)
  })

  it('在另一个模板重新预览同名格时，旧输出不再回填', async () => {
    const store = useStudioStore()
    await store.open(1)
    let finish
    mocks.previewRun.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    const old = store.previewRun('cell-abc12345')
    await store.open(2)
    finish({ data: { outputs: ['先前模板'] } })
    await old
    expect(store.cells[0]._previewOutputs).toBeUndefined()
  })

  it('T09：保存期间的新修改自动合并排队并紧接着保存下一版，不丢内容也不弹出误导错误', async () => {
    const store = useStudioStore()
    await store.open(1)
    store.updateCellSource('cell-abc12345', '第一版')
    let finishFirst
    let finishSecond
    mocks.saveDraft
      .mockImplementationOnce((_, payload) => new Promise(resolve => {
        finishFirst = () => resolve({ data: { ...template(1, 2).data, draft_cells: payload.cells } })
      }))
      .mockImplementationOnce((_, payload) => new Promise(resolve => {
        finishSecond = () => resolve({ data: { ...template(1, 3).data, draft_cells: payload.cells, draft_environment_version_id: 10 } })
      }))
    const first = store.saveDraft()
    store.updateCellSource('cell-abc12345', '第二版')
    store.addCell('markdown', 'cell-abc12345')
    store.setEnvironment(10, 'restricted', ['numpy'])
    store.setKernelConfig({ cellTimeoutSeconds: 240 })

    finishFirst()
    await vi.waitFor(() => {
      expect(mocks.saveDraft).toHaveBeenCalledTimes(2)
    })
    expect(store.cells).toHaveLength(2)
    expect(store.cells[0].source).toBe('第二版')
    expect(store.draftRevision).toBe(2)

    finishSecond()
    expect(await first).toBe(true)
    expect(mocks.saveDraft).toHaveBeenLastCalledWith(1, expect.objectContaining({
      draft_revision: 2, environment_version_id: 10, allowed_imports: ['numpy'], cell_timeout_seconds: 240,
      cells: expect.arrayContaining([expect.objectContaining({ source: '第二版' })]),
    }))
    expect(store.dirty).toBe(false)
    expect(store.saved).toBe(true)
    expect(store.draftRevision).toBe(3)
    expect(useAppStore().toastMessage).not.toContain('保存期间有新修改')
  })

  it('T09：自动保存期间修改配置时，publish 自动保存新修改但中止发布以便教师核对', async () => {
    const store = useStudioStore()
    await store.open(1)
    store.setKernelConfig({ cellTimeoutSeconds: 180 })
    let finishFirst
    mocks.saveDraft
      .mockImplementationOnce((_, payload) => new Promise(resolve => {
        finishFirst = () => resolve({ data: { ...template(1, 2).data, draft_cells: payload.cells } })
      }))
      .mockImplementationOnce(async (_, payload) => ({
        data: { ...template(1, 3).data, draft_cells: payload.cells, draft_environment_version_id: payload.environment_version_id },
      }))
    const pending = store.publish()
    store.setEnvironment(12)
    finishFirst()
    expect(await pending).toBeNull()
    expect(mocks.publish).not.toHaveBeenCalled()
    expect(mocks.saveDraft).toHaveBeenCalledTimes(2)
    expect(store.environmentVersionId).toBe(12)
    expect(store.dirty).toBe(false)
  })

  it('T09：自动保存期间继续编辑并点击运行，等待最新修改保存完毕后运行最新代码', async () => {
    const store = useStudioStore()
    await store.open(1)
    store.updateCellSource('cell-abc12345', 'print(1)')
    let finishFirst
    let finishSecond
    const events = []
    mocks.saveDraft
      .mockImplementationOnce((_, payload) => new Promise(resolve => {
        events.push(`save1:${payload.cells[0].source}`)
        finishFirst = () => resolve({ data: { ...template(1, 2).data, draft_cells: payload.cells } })
      }))
      .mockImplementationOnce((_, payload) => new Promise(resolve => {
        events.push(`save2:${payload.cells[0].source}`)
        finishSecond = () => resolve({ data: { ...template(1, 3).data, draft_cells: payload.cells } })
      }))
    mocks.previewRun.mockImplementationOnce(async (_id, body) => {
      events.push(`run:${body.cell_id}:rev${store.draftRevision}`)
      return { data: { outputs: [{ output_type: 'stream', text: '2\n' }], execution_time_ms: 42 } }
    })

    const autosave = store.saveDraft()
    store.updateCellSource('cell-abc12345', 'print(2)')
    const running = store.previewRun('cell-abc12345')
    expect(store.runState.stage).toBe('saving')
    expect(mocks.previewRun).not.toHaveBeenCalled()

    finishFirst()
    await vi.waitFor(() => {
      expect(mocks.saveDraft).toHaveBeenCalledTimes(2)
    })
    expect(mocks.previewRun).not.toHaveBeenCalled()

    finishSecond()
    const [saveOk, runRes] = await Promise.all([autosave, running])
    expect(saveOk).toBe(true)
    expect(runRes.outputs).toEqual([{ output_type: 'stream', text: '2\n' }])
    expect(events).toEqual(['save1:print(1)', 'save2:print(2)', 'run:cell-abc12345:rev3'])
    expect(store.cells[0]._previewOutputs.outputs).toEqual([{ output_type: 'stream', text: '2\n' }])
    expect(store.runState.stage).toBe('completed')
  })

  it('先打开的模板迟到，不污染后打开的内容与保存目标', async () => {
    const store = useStudioStore()
    let finish
    mocks.getTemplate.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    const old = store.open(1)
    await store.open(2)
    finish(template(1))
    await old
    expect(store.templateId).toBe(2)
    expect(store.cells[0].source).toBe('模板2')
    expect(store.moduleId).toBe(2)
  })

  it('重进同一模板后旧保存不能覆盖新草稿或解除新保存锁', async () => {
    const store = useStudioStore()
    await store.open(1)
    let oldDone, latestDone
    mocks.saveDraft.mockImplementationOnce(() => new Promise(resolve => { oldDone = resolve }))
      .mockImplementationOnce(() => new Promise(resolve => { latestDone = resolve }))
    const old = store.saveDraft()
    store.destroy()
    await store.open(1)
    store.updateCellSource('cell-abc12345', '新窗口')
    const latest = store.saveDraft()
    oldDone(template(1, 2))
    await old
    expect(store.saving).toBe(true)
    expect(store.cells[0].source).toBe('新窗口')
    latestDone(template(1, 3))
    expect(await latest).toBe(true)
    expect(store.saving).toBe(false)
  })

  it('模板发布等待时切换实验，不将后打开的模块发布', async () => {
    const store = useStudioStore()
    await store.open(1)
    let finish
    mocks.publish.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    const old = store.publish()
    store.destroy()
    await store.open(2)
    finish({ data: { id: 7, version_number: 1 } })
    await old
    expect(mocks.publishModule).not.toHaveBeenCalledWith(2)
    expect(store.status).toBe('draft')
    expect(store.currentVersionId).not.toBe(7)
  })
})

describe('useStudioStore previewRun', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    setActivePinia(createPinia())
  })

  it('草稿未保存（dirty）时先保存草稿，再按 cell.id 发起预览运行', async () => {
    const store = useStudioStore()
    store.templateId = 11
    store.draftRevision = 1
    store.dirty = true
    const cell = codeCell()
    store.cells = [cell]
    mocks.saveDraft.mockResolvedValue({
      data: {
        draft_revision: 2,
        draft_cells: [{ ...cell }],
        status: 'draft',
        name: '222',
      },
    })
    mocks.previewRun.mockResolvedValue({ data: { outputs: [], execution_time_ms: 1 } })

    const result = await store.previewRun(cell.id)

    // 必须先保存：后端 preview_run 只查数据库 draft_cells，未保存时必然 404
    expect(mocks.saveDraft).toHaveBeenCalledTimes(1)
    expect(mocks.previewRun).toHaveBeenCalledTimes(1)
    expect(mocks.previewRun).toHaveBeenCalledWith(
      11,
      { cell_id: cell.id, draft_revision: 2 },
      expect.objectContaining({ timeout: 135000, signal: expect.any(AbortSignal) }),
    )
    expect(result.outputs).toEqual([])
  })

  it('运行期间修改代码后丢弃上一版输出，跨窗口版本冲突不覆盖本地草稿', async () => {
    const store = useStudioStore()
    mocks.getTemplate.mockResolvedValueOnce(template(11, 2))
    await store.open(11)
    const id = store.cells[0].id
    let finish
    mocks.previewRun.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    const pending = store.previewRun(id)
    store.updateCellSource(id, 'print(42)')
    finish({ data: { outputs: [{ text: '旧输出' }], draft_revision: 2 } })
    expect(await pending).toBeNull()
    expect(store.runState.stage).toBe('stale')
    expect(store.cells[0]._previewOutputs).toBeFalsy()
    expect(store.cells[0].source).toBe('print(42)')
    expect(store.dirty).toBe(true)
    mocks.saveDraft.mockImplementationOnce(async (_, payload) => ({
      data: { ...template(11, 3).data, draft_cells: payload.cells },
    }))
    mocks.previewRun.mockRejectedValueOnce({ response: { data: { detail: { code: 'REVISION_CONFLICT' } } } })
    await store.retryPreviewRun(id)
    expect(store.conflict).toBe(true)
    expect(store.runState.canRetry).toBe(false)
    expect(store.cells[0].source).toBe('print(42)')
  })

  it('T09：预览运行汇报启动/运行阶段与耗时，并支持取消、超时中断、重试与重置内核重试', async () => {
    vi.useFakeTimers()
    try {
      const store = useStudioStore()
      store.templateId = 11
      store.dirty = false
      store.cells = [codeCell()]
      let resolveRun
      let capturedSignal
      mocks.previewRun.mockImplementationOnce((_id, _body, config) => new Promise((resolve) => {
        capturedSignal = config.signal
        resolveRun = resolve
      }))

      const firstRun = store.previewRun('cell-abc12345')
      expect(store.runState.stage).toBe('starting')
      expect(store.runState.elapsedSeconds).toBe(0)

      await vi.advanceTimersByTimeAsync(3000)
      expect(store.runState.stage).toBe('running')
      expect(store.runState.elapsedSeconds).toBeGreaterThanOrEqual(3)

      // 取消运行：中止请求并中断内核，可重试
      await store.cancelPreviewRun()
      expect(capturedSignal.aborted).toBe(true)
      expect(mocks.previewInterrupt).toHaveBeenCalledWith(11)
      expect(store.runningCellId).toBeNull()
      expect(store.runState.stage).toBe('cancelled')
      expect(store.runState.canRetry).toBe(true)
      resolveRun({ data: { outputs: ['晚到输出'] } })
      await firstRun
      expect(store.cells[0]._previewOutputs).toBeUndefined()

      // 超时处理：标记 timeout 并请求中断内核，允许重试或重置后重试
      mocks.previewRun.mockRejectedValueOnce({ code: 'ECONNABORTED', message: 'timeout of 135000ms exceeded' })
      expect(await store.retryPreviewRun()).toBeNull()
      expect(store.runState.stage).toBe('timeout')
      expect(store.runState.timedOut).toBe(true)
      expect(store.runState.canRetry).toBe(true)
      expect(mocks.previewInterrupt).toHaveBeenCalledTimes(2)

      // 重置内核并重试
      mocks.previewReset.mockResolvedValueOnce({ data: {} })
      mocks.previewRun.mockResolvedValueOnce({ data: { outputs: [{ output_type: 'stream', text: 'ok' }], execution_time_ms: 8 } })
      const retried = await store.resetAndRetryPreviewRun()
      expect(mocks.previewReset).toHaveBeenCalledWith(11)
      expect(retried.outputs).toEqual([{ output_type: 'stream', text: 'ok' }])
      expect(store.runState.stage).toBe('completed')
    } finally {
      vi.useRealTimers()
    }
  })

  it('T09：等待保存阶段取消运行，不发起运行但让草稿继续保存完成', async () => {
    const store = useStudioStore()
    store.templateId = 11
    store.draftRevision = 1
    store.dirty = true
    store.cells = [codeCell({ source: 'x = 42' })]
    let finishSave
    mocks.saveDraft.mockImplementationOnce((_, payload) => new Promise((resolve) => {
      finishSave = () => resolve({ data: { draft_revision: 2, draft_cells: payload.cells, status: 'draft', name: 'T' } })
    }))

    const pendingRun = store.previewRun('cell-abc12345')
    expect(store.runState.stage).toBe('saving')
    await store.cancelPreviewRun()
    expect(store.runState.stage).toBe('cancelled')
    expect(store.runState.error).toContain('草稿修改仍会继续保存')

    finishSave()
    expect(await pendingRun).toBeNull()
    expect(mocks.previewRun).not.toHaveBeenCalled()
    expect(store.dirty).toBe(false)
    expect(store.draftRevision).toBe(2)
  })

  it('保存失败时中止预览，不发送运行请求', async () => {
    const store = useStudioStore()
    store.templateId = 11
    store.dirty = true
    store.cells = [codeCell()]
    mocks.saveDraft.mockRejectedValue({
      response: { data: { detail: { code: 'SAVE_FAILED' } } },
    })

    const result = await store.previewRun('cell-abc12345')

    expect(result).toBeNull()
    expect(mocks.previewRun).not.toHaveBeenCalled()
  })

  it('草稿已保存（非 dirty）时直接发起预览运行', async () => {
    const store = useStudioStore()
    store.templateId = 11
    store.dirty = false
    store.cells = [codeCell()]
    mocks.previewRun.mockResolvedValue({ data: { outputs: [], execution_time_ms: 2 } })

    await store.previewRun('cell-abc12345')

    expect(mocks.saveDraft).not.toHaveBeenCalled()
    expect(mocks.previewRun).toHaveBeenCalledTimes(1)
  })

  it('未指定 cell_id 时不发送请求并提示', async () => {
    const store = useStudioStore()
    store.templateId = 11
    store.dirty = false
    store.cells = [codeCell()]
    mocks.previewRun.mockResolvedValue({ data: { outputs: [], execution_time_ms: 1 } })

    const result = await store.previewRun(undefined)

    expect(result).toBeNull()
    expect(mocks.previewRun).not.toHaveBeenCalled()
    expect(mocks.saveDraft).not.toHaveBeenCalled()
  })
})

describe('useStudioStore 新增 Cell', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    setActivePinia(createPinia())
  })

  const mk = (id, order) => ({
    id,
    type: 'markdown',
    source: id,
    order,
    student_editable: false,
    source_hidden: false,
  })

  it('在中间 Cell 后新增代码时插入其后，而不是追加到末尾', () => {
    const store = useStudioStore()
    store.cells = [mk('A', 0), mk('B', 1), mk('C', 2)]

    store.addCell('code', 'B')

    const result = store.sortedCells
    expect(result.map((cell) => cell.id)).toEqual([
      'A',
      'B',
      expect.stringMatching(/^cell-/),
      'C',
    ])
    expect(result.map((cell) => cell.order)).toEqual([0, 1, 2, 3])
    expect(result[2]).toMatchObject({ type: 'code', student_editable: true })
  })

  it('复制中间 Cell 时把副本插入原 Cell 后，而不是追加到末尾', () => {
    const store = useStudioStore()
    store.cells = [mk('A', 0), mk('B', 1), mk('C', 2)]

    store.duplicateCell('B')

    const result = store.sortedCells
    expect(result.map((cell) => cell.id)).toEqual([
      'A',
      'B',
      expect.stringMatching(/^cell-/),
      'C',
    ])
    expect(result.map((cell) => cell.order)).toEqual([0, 1, 2, 3])
    expect(result[2]).toMatchObject({ type: 'markdown', source: 'B' })
  })

  it('在中间 Cell 后新增讲解时保留讲解类型与只读默认值', () => {
    const store = useStudioStore()
    store.cells = [mk('A', 0), mk('B', 1), mk('C', 2)]

    store.addCell('markdown', 'B')

    const result = store.sortedCells
    expect(result.map((cell) => cell.id)).toEqual([
      'A',
      'B',
      expect.stringMatching(/^cell-/),
      'C',
    ])
    expect(result[2]).toMatchObject({ type: 'markdown', student_editable: false })
  })

  it('以末尾 Cell 为锚点时追加到末尾', () => {
    const store = useStudioStore()
    store.cells = [mk('A', 0), mk('B', 1), mk('C', 2)]

    store.addCell('code', 'C')

    expect(store.sortedCells.map((cell) => cell.id)).toEqual([
      'A',
      'B',
      'C',
      expect.stringMatching(/^cell-/),
    ])
  })

  it('未提供锚点时保持原有的末尾追加行为', () => {
    const store = useStudioStore()
    store.cells = [mk('A', 0), mk('B', 1)]

    store.addCell('code')

    expect(store.sortedCells.map((cell) => cell.id)).toEqual([
      'A',
      'B',
      expect.stringMatching(/^cell-/),
    ])
  })

  it('原始数组乱序时仍按 order 找到锚点并插入', () => {
    const store = useStudioStore()
    store.cells = [mk('C', 2), mk('A', 0), mk('B', 1)]

    store.addCell('code', 'B')

    expect(store.sortedCells.map((cell) => cell.id)).toEqual([
      'A',
      'B',
      expect.stringMatching(/^cell-/),
      'C',
    ])
    expect(store.sortedCells.map((cell) => cell.order)).toEqual([0, 1, 2, 3])
  })

  it('保存草稿时按插入后的顺序提交连续 order，并按响应顺序回填', async () => {
    const store = useStudioStore()
    store.templateId = 20
    store.draftRevision = 1
    store.cells = [mk('A', 0), mk('B', 1), mk('C', 2)]
    store.addCell('markdown', 'B')
    mocks.saveDraft.mockImplementation(async (_templateId, payload) => ({
      data: {
        name: '测试模板',
        status: 'draft',
        draft_revision: 2,
        draft_cells: payload.cells,
      },
    }))

    await store.saveDraft()

    const payload = mocks.saveDraft.mock.calls[0][1]
    expect(payload.cells.map((cell) => cell.id)).toEqual([
      'A',
      'B',
      expect.stringMatching(/^cell-/),
      'C',
    ])
    expect(payload.cells.map((cell) => cell.order)).toEqual([0, 1, 2, 3])
    expect(store.sortedCells.map((cell) => cell.id)).toEqual(payload.cells.map((cell) => cell.id))
  })
})

describe('useStudioStore 排序操作（moveCell / moveCellTo）', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    setActivePinia(createPinia())
  })

  const mk = (id, order) => ({ id, type: 'markdown', source: '', order, student_editable: true, source_hidden: false })
  // 有序数组
  const ordered = () => [mk('A', 0), mk('B', 1), mk('C', 2)]
  // 数组乱序但 order 正确（模拟加载未排序的极端情况）
  const shuffled = () => [mk('C', 2), mk('A', 0), mk('B', 1)]

  it('上移有效：B 上移后到第一位', () => {
    const store = useStudioStore()
    store.cells = ordered()
    store.moveCell('B', 'up')
    expect(store.sortedCells.map(c => c.id)).toEqual(['B', 'A', 'C'])
    expect(store.sortedCells.map(c => c.order)).toEqual([0, 1, 2])
    expect(store.dirty).toBe(true)
  })

  it('下移有效：A 下移后到第二位', () => {
    const store = useStudioStore()
    store.cells = ordered()
    store.moveCell('A', 'down')
    expect(store.sortedCells.map(c => c.id)).toEqual(['B', 'A', 'C'])
    expect(store.dirty).toBe(true)
  })

  it('边界：首位上移、末位下移不生效也不置脏', () => {
    const store = useStudioStore()
    store.cells = ordered()
    store.dirty = false
    store.moveCell('A', 'up')
    store.moveCell('C', 'down')
    expect(store.sortedCells.map(c => c.id)).toEqual(['A', 'B', 'C'])
    expect(store.dirty).toBe(false)
  })

  it('数组乱序时移动仍按 order 语义生效', () => {
    const store = useStudioStore()
    store.cells = shuffled()
    store.moveCell('B', 'up')
    expect(store.sortedCells.map(c => c.id)).toEqual(['B', 'A', 'C'])
    store.moveCell('C', 'up')
    expect(store.sortedCells.map(c => c.id)).toEqual(['B', 'C', 'A'])
  })

  it('moveCellTo：A 拖到第 2 位（B 与 C 之间）', () => {
    const store = useStudioStore()
    store.cells = ordered()
    store.moveCellTo('A', 2)
    expect(store.sortedCells.map(c => c.id)).toEqual(['B', 'A', 'C'])
    expect(store.dirty).toBe(true)
  })

  it('moveCellTo：C 拖到第 1 位', () => {
    const store = useStudioStore()
    store.cells = ordered()
    store.moveCellTo('C', 0)
    expect(store.sortedCells.map(c => c.id)).toEqual(['C', 'A', 'B'])
  })

  it('moveCellTo：拖到末尾（index = length）', () => {
    const store = useStudioStore()
    store.cells = ordered()
    store.moveCellTo('A', 3)
    expect(store.sortedCells.map(c => c.id)).toEqual(['B', 'C', 'A'])
  })

  it('moveCellTo：原地（idx 或 idx+1）不生效也不置脏', () => {
    const store = useStudioStore()
    store.cells = ordered()
    store.dirty = false
    store.moveCellTo('B', 1)
    store.moveCellTo('B', 2)
    expect(store.sortedCells.map(c => c.id)).toEqual(['A', 'B', 'C'])
    expect(store.dirty).toBe(false)
  })

  it('moveCellTo：非法 id / 越界下标直接忽略', () => {
    const store = useStudioStore()
    store.cells = ordered()
    store.moveCellTo('NOPE', 1)
    store.moveCellTo('A', -1)
    store.moveCellTo('A', 99)
    expect(store.sortedCells.map(c => c.id)).toEqual(['A', 'B', 'C'])
  })
})

describe('useStudioStore Phase 4 草稿环境绑定', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    setActivePinia(createPinia())
  })

  it('open 回填草稿环境三件套', async () => {
    mocks.getTemplate.mockResolvedValue({
      data: {
        id: 9, name: 'T', status: 'draft', draft_revision: 3, draft_cells: [],
        current_version_id: null, lesson_id: 1, module_id: null, owner_id: 2,
        draft_environment_version_id: 22, draft_import_policy_mode: 'restricted',
        draft_allowed_imports: ['numpy', 'pandas'],
      },
    })
    const store = useStudioStore()
    await store.open(9)
    expect(store.environmentVersionId).toBe(22)
    expect(store.importPolicyMode).toBe('restricted')
    expect(store.allowedImports).toEqual(['numpy', 'pandas'])
  })

  it('saveDraft payload 携带环境三件套，与 cells 同一 revision 提交', async () => {
    const store = useStudioStore()
    store.templateId = 20
    store.draftRevision = 1
    store.cells = [codeCell()]
    store.environmentVersionId = 11
    store.importPolicyMode = 'restricted'
    store.allowedImports = ['pytest']
    mocks.saveDraft.mockResolvedValue({
      data: {
        name: 'T', status: 'draft', draft_revision: 2, draft_cells: [codeCell()],
        draft_environment_version_id: 11, draft_import_policy_mode: 'restricted',
        draft_allowed_imports: ['pytest'],
      },
    })

    await store.saveDraft()

    const payload = mocks.saveDraft.mock.calls[0][1]
    expect(payload.environment_version_id).toBe(11)
    expect(payload.import_policy_mode).toBe('restricted')
    expect(payload.allowed_imports).toEqual(['pytest'])
    expect(payload.draft_revision).toBe(1)
    expect(store.draftRevision).toBe(2)
  })

  it('setEnvironment 修改环境后纳入 dirty，保存后生效', async () => {
    const store = useStudioStore()
    store.dirty = false
    store.setEnvironment(22, 'unrestricted', [])
    expect(store.environmentVersionId).toBe(22)
    expect(store.importPolicyMode).toBe('unrestricted')
    expect(store.dirty).toBe(true)
  })

  it('setImportPolicy 切换 restricted 并写入白名单', async () => {
    const store = useStudioStore()
    store.dirty = false
    store.setImportPolicy('restricted', ['numpy'])
    expect(store.importPolicyMode).toBe('restricted')
    expect(store.allowedImports).toEqual(['numpy'])
    expect(store.dirty).toBe(true)
  })
})

describe('useStudioStore publish（实验模块联动发布）', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    setActivePinia(createPinia())
  })

  it.each(['REVISION_CONFLICT', 'VERSION_CHANGED'])('发布中遇到 %s 时锁住旧草稿，主动刷新后才可再发布', async code => {
    const store = useStudioStore()
    const template = revision => ({ data: { id: 64, name: '练习', draft_revision: revision,
      status: 'draft', draft_cells: [codeCell({ source: 'v' + revision })] } })
    mocks.getTemplate.mockResolvedValueOnce(template(2)).mockResolvedValue(template(3))
    await store.open(64)
    mocks.publish.mockRejectedValueOnce({ response: { status: 409, data: { detail: {
      code, message: '草稿已变化，请刷新后核对', fields: { current_revision: 3 },
    } } } }).mockResolvedValue({ data: { id: 9, version_number: 1 } })

    expect(await store.publish(0)).toBeNull()
    expect(store.conflict).toBe(true)
    expect(store.conflictMessage).toContain('请刷新后核对')
    expect(store.status).toBe('draft')
    expect(store.cells[0].source).toBe('v2')
    expect(store.draftRevision).toBe(2)
    expect(await store.publish(0)).toBeNull()
    expect(mocks.publish).toHaveBeenCalledTimes(1)
    expect(mocks.getTemplate).toHaveBeenCalledTimes(1)
    expect(mocks.publishModule).not.toHaveBeenCalled()

    await store.open(64)
    expect(store.conflict).toBe(false)
    expect(store.cells[0].source).toBe('v3')
    expect(await store.publish(0)).toEqual({ id: 9, version_number: 1 })
    expect(mocks.publish).toHaveBeenCalledTimes(2)
  })

  it('课时模板（未绑定模块）：仅发布模板版本，提示已发布版本', async () => {
    const store = useStudioStore()
    store.templateId = 64
    store.moduleId = null
    store.dirty = false
    mocks.publish.mockResolvedValue({ data: { id: 9, version_number: 3 } })
    const app = useAppStore()

    const result = await store.publish()

    expect(mocks.publish).toHaveBeenCalledWith(64)
    expect(mocks.publishModule).not.toHaveBeenCalled()
    expect(app.toastMessage).toBe('已发布版本 3')
    expect(app.toastType).toBe('success')
    expect(result).toEqual({ id: 9, version_number: 3 })
    expect(store.status).toBe('published')
  })

  it('实验模板：模板版本发布成功后显式发布模块，提示实验发布成功', async () => {
    const store = useStudioStore()
    store.templateId = 64
    store.moduleId = 62
    store.dirty = false
    mocks.publish.mockResolvedValue({ data: { id: 9, version_number: 1 } })
    mocks.publishModule.mockResolvedValue({ data: { id: 62, status: 'published' } })
    const app = useAppStore()

    await store.publish()

    expect(mocks.publish).toHaveBeenCalledTimes(1)
    expect(mocks.publish).toHaveBeenCalledWith(64)
    expect(mocks.publishModule).toHaveBeenCalledTimes(1)
    expect(mocks.publishModule).toHaveBeenCalledWith(62)
    expect(app.toastMessage).toBe('实验发布成功')
    expect(app.toastType).toBe('success')
  })

  it('模块发布失败（部分成功）：不提示成功，明确报错，返回版本数据', async () => {
    const store = useStudioStore()
    store.templateId = 64
    store.moduleId = 62
    store.dirty = false
    mocks.publish.mockResolvedValue({ data: { id: 9, version_number: 2 } })
    mocks.publishModule.mockRejectedValue({
      response: { data: { detail: { message: '模板不存在或尚未发布版本' } } },
    })
    const app = useAppStore()

    const result = await store.publish()

    expect(mocks.publishModule).toHaveBeenCalledWith(62)
    // 避免假成功：绝不能出现成功提示
    expect(app.toastMessage).not.toBe('实验发布成功')
    expect(app.toastType).toBe('error')
    expect(app.toastMessage).toContain('实验发布失败')
    expect(app.toastMessage).toContain('模板不存在或尚未发布版本')
    // 模板版本已发布是真实状态：返回版本数据（弹窗关闭），模块发布可回列表重试
    expect(result).toEqual({ id: 9, version_number: 2 })
  })

  it('模板发布失败：不调用模块发布，返回 null', async () => {
    const store = useStudioStore()
    store.templateId = 64
    store.moduleId = 62
    store.dirty = false
    mocks.publish.mockRejectedValue({
      response: { data: { detail: { message: '发布失败' } } },
    })

    const result = await store.publish()

    expect(result).toBeNull()
    expect(mocks.publishModule).not.toHaveBeenCalled()
  })

  it('保存草稿时完整提交 Markdown 单元格内联图片附件', async () => {
    const store = useStudioStore()
    const attachments = { 'guide.png': { 'image/png': 'iVBORw0KGgo=' } }
    const base = { id: 1, name: '模板1', draft_revision: 1, module_id: 1, status: 'draft',
      draft_environment_version_id: 9 }
    mocks.getTemplate.mockResolvedValueOnce({
      data: {
        ...base,
        draft_cells: [codeCell({
          id: 'md-attachment', type: 'markdown', source: '![图](attachment:guide.png)', attachments,
        })],
      },
    })
    mocks.saveDraft.mockImplementationOnce(async (_id, payload) => ({
      data: { ...base, draft_revision: payload.draft_revision + 1, draft_cells: payload.cells },
    }))
    await store.open(1)
    expect(await store.saveDraft()).toBe(true)
    const [, payload] = mocks.saveDraft.mock.calls.at(-1)
    expect(payload.cells[0].attachments).toEqual(attachments)
    expect(store.cells[0].attachments).toEqual(attachments)
  })
})
