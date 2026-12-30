import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'

const routeState = vi.hoisted(() => ({ query: {} }))
const replaceMock = vi.hoisted(() => vi.fn())

vi.mock('vue-router', () => ({
  useRoute: () => routeState,
  useRouter: () => ({ replace: replaceMock, push: vi.fn() }),
}))

const api = vi.hoisted(() => ({
  tasks: vi.fn(),
  audits: vi.fn(),
  preview: vi.fn(),
  execute: vi.fn(),
}))
vi.mock('../../../api/adminMonitoring.js', () => ({
  adminTaskRecoveryAPI: api,
  opsErrorMessage: (e, fallback) => e?.response?.data?.detail?.message || e?.message || fallback || '操作失败',
  requestIdOf: (e) => e?.response?.headers?.['x-request-id'] || '',
}))

import AdminTaskRecoveryView from '../AdminTaskRecoveryView.vue'

const scrollIntoViewMock = vi.fn()

const tasksPayload = {
  items: [
    {
      task_type: 'judge_assignment', task_id: 101, category: 'interrupted',
      category_label: '执行中断', reason: 'Worker 崩溃后中断', state_version: 2,
      state: { grading_status: 'running', attempts: 1 },
      last_activity_at: '2026-12-29T10:00:00+00:00', last_activity_age_seconds: 1433944,
      allowed_actions: ['requeue', 'to_review'],
    },
    {
      task_type: 'judge_exam', task_id: 202, category: 'unclaimed',
      category_label: '已入库未认领', reason: '长时间未认领', state_version: 1,
      state: {}, last_activity_at: '2026-12-29T10:00:00+00:00',
      last_activity_age_seconds: 45,
      allowed_actions: ['requeue'],
    },
    {
      task_type: 'lab_run', task_id: 303, category: 'manual_finalized',
      category_label: '人工已定分', reason: '教师已人工定分', state_version: 3,
      state: { score: 80 }, last_activity_at: '2026-12-29T10:00:00+00:00',
      last_activity_age_seconds: 125,
      allowed_actions: ['preserve'],
    },
    {
      task_type: 'kernel_exec', task_id: 404, category: 'ownership_conflict_or_external_unknown',
      category_label: '归属冲突或外部结果未知', reason: '容器归属不明', state_version: 4,
      state: {}, last_activity_at: '2026-12-29T10:00:00+00:00',
      last_activity_age_seconds: 3661,
      allowed_actions: ['freeze'],
    },
  ],
  counts: { interrupted: 1, unclaimed: 1, manual_finalized: 1 },
}

const auditsPayload = {
  items: [{
    id: 1, created_at: '2026-12-29T09:00:00+00:00', task_type: 'judge_assignment',
    task_id: 101, category: 'interrupted', action: 'requeue', reason: '补发唤醒',
    result: 'succeeded', idempotency_key: 'rec-judge_assignment-101-old',
  }],
}

function mountView(options = {}) {
  return mount(AdminTaskRecoveryView, {
    attachTo: document.body,
    global: {
      stubs: { AppLayout: { template: '<div><slot /></div>' } },
    },
    ...options,
  })
}

async function openFirstTask(wrapper) {
  const row = wrapper.find('[data-task="judge_assignment:101"]')
  await row.findAll('button').find(b => b.text() === '预览与处理').trigger('click')
  await flushPromises()
}

includeScrollStub()
function includeScrollStub() {
  if (typeof HTMLElement !== 'undefined') {
    HTMLElement.prototype.scrollIntoView = scrollIntoViewMock
  }
}

enableAutoUnmount(afterEach)

describe('AdminTaskRecoveryView', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    routeState.query = {}
    api.tasks.mockResolvedValue({ data: tasksPayload })
    api.audits.mockResolvedValue({ data: auditsPayload })
    api.preview.mockImplementation(async ({ task_type, task_id, action }) => ({
      data: {
        task: tasksPayload.items.find(t => t.task_type === task_type && t.task_id === task_id),
        action, allowed: true, note: '将重新入队并唤醒 Worker', planned_changes: { requeued: true },
      },
    }))
    api.execute.mockResolvedValue({
      data: { idempotent_replay: false, audit: { id: 9, action: 'requeue', result: 'succeeded' } },
    })
  })

  it('任务类型/异常分类筛选联动接口参数，并将 ?task_type= 同步到 URL', async () => {
    const wrapper = mountView()
    await flushPromises()
    expect(api.tasks).toHaveBeenCalledWith({ limit: 200 })
    expect(wrapper.find('[data-task="judge_assignment:101"]').text()).toContain('执行中断')

    await wrapper.find('select[aria-label="任务类型"]').setValue('judge_exam')
    await flushPromises()
    expect(api.tasks).toHaveBeenLastCalledWith({ limit: 200, task_type: 'judge_exam' })
    expect(replaceMock).toHaveBeenCalledWith({ query: { task_type: 'judge_exam' } })

    await wrapper.find('select[aria-label="异常分类"]').setValue('unclaimed')
    await flushPromises()
    expect(api.tasks).toHaveBeenLastCalledWith({
      limit: 200, task_type: 'judge_exam', category: 'unclaimed',
    })

    vi.clearAllMocks()
    routeState.query = { task_type: 'lab_run' }
    api.tasks.mockResolvedValue({ data: tasksPayload })
    api.audits.mockResolvedValue({ data: auditsPayload })
    mountView()
    await flushPromises()
    expect(api.tasks).toHaveBeenCalledWith({ limit: 200, task_type: 'lab_run' })
  })

  it('点击「预览与处理」立即加载影响预览并滚动聚焦到操作面板', async () => {
    const wrapper = mountView()
    await flushPromises()
    await openFirstTask(wrapper)

    expect(api.preview).toHaveBeenCalledWith({
      task_type: 'judge_assignment', task_id: 101, action: 'requeue',
    })
    const panel = wrapper.find('[aria-label="任务恢复操作"]')
    expect(panel.exists()).toBe(true)
    expect(panel.attributes('tabindex')).toBe('-1')
    expect(panel.text()).toContain('judge_assignment#101')
    expect(panel.text()).toContain('将重新入队并唤醒 Worker')
    expect(scrollIntoViewMock).toHaveBeenCalledWith({ behavior: 'smooth', block: 'nearest' })
    expect(document.activeElement).toBe(panel.element)
  })

  it('任务切换后忽略迟到的旧预览，处理的任务与展示一致', async () => {
    let finishOld
    api.preview.mockImplementationOnce(() => new Promise(resolve => { finishOld = resolve }))
    const wrapper = mountView()
    await flushPromises()
    await openFirstTask(wrapper)
    await wrapper.get('[data-task="judge_exam:202"] button').trigger('click')
    await flushPromises()
    finishOld({ data: { task: tasksPayload.items[0], action: 'requeue', allowed: true, note: '旧任务的影响' } })
    await flushPromises()
    expect(wrapper.get('.rec-preview').text()).toContain('将重新入队并唤醒 Worker')
    expect(wrapper.text()).not.toContain('旧任务的影响')
    await wrapper.get('input[placeholder^="例如"]').setValue('已确认任务')
    await wrapper.get('.rec-card-focus .ws-btn-primary').trigger('click')
    expect(api.execute).toHaveBeenCalledWith(expect.objectContaining({ task_type: 'judge_exam', task_id: 202 }))
  })

  it.each([
    ['拒绝', { task: tasksPayload.items[0], action: 'requeue', allowed: false, blocking_reason: '已恢复' }],
    ['版本已变', { task: { ...tasksPayload.items[0], state_version: 3 }, action: 'requeue', allowed: true }],
    ['动作不匹配', { task: tasksPayload.items[0], action: 'freeze', allowed: true }],
    ['预览失败', null],
  ])('预览%s时禁止提交处理动作', async (_label, data) => {
    if (data) api.preview.mockResolvedValueOnce({ data })
    else api.preview.mockRejectedValueOnce(new Error('预览失败'))
    const wrapper = mountView()
    await flushPromises()
    await openFirstTask(wrapper)
    await wrapper.get('input[placeholder^="例如"]').setValue('已核对任务')
    const execute = wrapper.get('.rec-card-focus .ws-btn-primary')
    expect(execute.element.disabled).toBe(true)
    await execute.trigger('click')
    expect(api.execute).not.toHaveBeenCalled()
  })

  it('切换筛选自动清空旧选中面板与残留提示', async () => {
    const wrapper = mountView()
    await flushPromises()
    await openFirstTask(wrapper)
    expect(wrapper.find('[aria-label="任务恢复操作"]').exists()).toBe(true)

    await wrapper.find('input[placeholder^="例如"]').setValue('x')
    await wrapper.findAll('button').find(b => b.text() === '执行恢复').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('必须填写处理原因（至少 2 个字符）')

    await wrapper.find('select[aria-label="异常分类"]').setValue('interrupted')
    await flushPromises()
    expect(wrapper.find('[aria-label="任务恢复操作"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('必须填写处理原因')
  })

  it('处理原因少于 2 个字符被拦截；合法提交携带幂等标识与状态版本', async () => {
    const wrapper = mountView()
    await flushPromises()
    await openFirstTask(wrapper)

    const reasonInput = wrapper.find('input[placeholder^="例如"]')
    await reasonInput.setValue('a')
    await wrapper.findAll('button').find(b => b.text() === '执行恢复').trigger('click')
    await flushPromises()
    expect(api.execute).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('必须填写处理原因（至少 2 个字符）')

    await reasonInput.setValue('已核对认领过期')
    await wrapper.findAll('button').find(b => b.text() === '执行恢复').trigger('click')
    await flushPromises()
    expect(api.execute).toHaveBeenCalledWith(expect.objectContaining({
      task_type: 'judge_assignment',
      task_id: 101,
      action: 'requeue',
      reason: '已核对认领过期',
      expected_state: 2,
      idempotency_key: expect.stringMatching(/^rec-judge_assignment-101-/),
    }))
    expect(wrapper.text()).toContain('已执行「补发唤醒 / 重新入队」')
    expect(wrapper.find('[aria-label="任务恢复操作"]').exists()).toBe(false)
    expect(api.tasks.mock.calls.length).toBeGreaterThanOrEqual(2)
  })

  it('幂等重放时明确提示已执行过且未重复处理', async () => {
    api.execute.mockResolvedValue({
      data: { idempotent_replay: true, audit: { id: 88 } },
    })
    const wrapper = mountView()
    await flushPromises()
    await openFirstTask(wrapper)
    await wrapper.find('input[placeholder^="例如"]').setValue('重复提交恢复')
    await wrapper.findAll('button').find(b => b.text() === '执行恢复').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('该幂等标识已执行过（审计记录 #88），未重复处理。')
  })

  it('最后活动时间将原始秒数格式化为可读中文时长', async () => {
    const wrapper = mountView()
    await flushPromises()
    const text = wrapper.text()
    expect(wrapper.find('[data-task="judge_assignment:101"]').text()).toContain('16 天 14 小时前')
    expect(wrapper.find('[data-task="judge_exam:202"]').text()).toContain('45 秒前')
    expect(wrapper.find('[data-task="lab_run:303"]').text()).toContain('2 分钟前')
    expect(wrapper.find('[data-task="kernel_exec:404"]').text()).toContain('1 小时 1 分钟前')
    expect(text).not.toContain('1433944 秒前')
    expect(wrapper.text()).toContain('恢复审计记录')
    expect(wrapper.text()).toContain('补发唤醒')
  })
})
