import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const route = vi.hoisted(() => ({ query: {} }))
const replaceMock = vi.hoisted(() => vi.fn())
const pushMock = vi.hoisted(() => vi.fn())

vi.mock('vue-router', () => ({
  useRoute: () => route,
  useRouter: () => ({ replace: replaceMock, push: pushMock }),
}))

const api = vi.hoisted(() => ({
  overview: vi.fn(),
  services: vi.fn(),
  apiTrends: vi.fn(),
  infra: vi.fn(),
  queues: vi.fn(),
  labResources: vi.fn(),
  trace: vi.fn(),
  exams: vi.fn(),
  examDetail: vi.fn(),
  aiOverview: vi.fn(),
  backupHeartbeats: vi.fn(),
  permissions: vi.fn(),
  updatePermissions: vi.fn(),
}))
vi.mock('../../../api/adminMonitoring.js', () => ({
  adminMonitoringAPI: api,
  opsErrorMessage: (e, fallback) => e?.response?.data?.detail?.message || e?.message || fallback || '失败',
  requestIdOf: (e) => e?.response?.headers?.['x-request-id'] || '',
}))
vi.mock('../../../stores/app.js', () => ({ useAppStore: () => ({ showToast: vi.fn() }) }))

import MonitoringCenterView from '../MonitoringCenterView.vue'

const overviewPayload = {
  generated_at: '2026-12-29T10:00:00+00:00',
  identity: { instance_id: 'inst-a', app_version: '1.0.0', git_sha: 'abc123', boot_id: 'b1' },
  config_digest: 'abcdef0123456789',
  maintenance: null,
  service_summary: { ok: 6, degraded: 1, unavailable: 1, disabled: 2 },
  degraded_services: [
    { key: 'worker:judge', label: '作业/考试判题 Worker', state: 'unavailable', reason: '无在线 Worker' },
  ],
  services: [],
  queues: { total_pending: 3, total_running: 1, blocked_workloads: ['assignment_judge'] },
  queue_items: [
    { workload: 'assignment_judge', label: '作业判题', status: 'blocked', pending: 3, running: 1,
      failed: 0, pending_review: 0, oldest_wait_seconds: 150, recent_completed_at: null, online_replicas: 0 },
  ],
  workers: { judge: { online_replicas: 0, enabled: true } },
  infra: [{ source: 'host', status: 'ok', sample_state: 'valid', sampled_at: '2026-12-29T09:59:00+00:00',
            last_valid_at: '2026-12-29T09:59:00+00:00', reason: null }],
  collector: { last_flush_ok_at: '2026-12-29T09:59:30+00:00', flush_failures: 0, dropped_rows: 0 },
  alerts: { open: 2, p1_open: 1 },
  backup: null,
}

const servicesPayload = {
  generated_at: '2026-12-29T10:00:00+00:00',
  identity: { instance_id: 'inst-a', app_version: '1.0.0', git_sha: 'abc123' },
  config_digest: 'abcdef0123456789',
  maintenance: { state: 'quiesced', reason: '升级演练' },
  services: [
    { key: 'api', label: 'API 服务', group: 'core', state: 'ok', sample_state: 'valid',
      sampled_at: '2026-12-29T10:00:00+00:00', last_valid_at: '2026-12-29T10:00:00+00:00', stale_after_seconds: 180,
      liveness: { state: 'alive', reason: null }, readiness: { state: 'ready', reason: null },
      executability: { state: 'degraded', reason: '维护状态：quiesced' }, reason: null,
      affected_features: [], details: { version: '1.0.0' } },
    { key: 'mysql', label: 'MySQL 数据库', group: 'dependency', state: 'degraded', sample_state: 'valid',
      sampled_at: '2026-12-29T10:00:00+00:00', last_valid_at: '2026-12-29T10:00:00+00:00', stale_after_seconds: 180,
      liveness: { state: 'alive', reason: null }, readiness: { state: 'degraded', reason: '连接池占用 90%' },
      executability: { state: 'executable', reason: null }, reason: '连接池占用 90%',
      affected_features: ['登录'], details: {} },
    { key: 'ai', label: '外部 AI 服务', group: 'external', state: 'disabled', sample_state: 'disabled',
      sampled_at: '2026-12-29T10:00:00+00:00', last_valid_at: '2026-12-29T10:00:00+00:00', stale_after_seconds: 180,
      liveness: { state: 'disabled', reason: '未启用' }, readiness: { state: 'disabled', reason: '未启用' },
      executability: { state: 'disabled', reason: '未启用' }, reason: '未启用',
      affected_features: ['作业 AI 评分'], details: {} },
  ],
  infra: [
    { source: 'host', status: 'ok', sample_state: 'valid', sampled_at: '2026-12-29T10:00:00+00:00',
      last_valid_at: '2026-12-29T10:00:00+00:00', reason: null, payload: { cpu_percent: 12.5 } },
    { source: 'redis', status: 'failed', sample_state: 'collection_failed', sampled_at: '2026-12-29T10:00:00+00:00',
      last_valid_at: '2026-12-29T09:50:00+00:00', reason: 'ConnectionError', payload: { latency_ms: 0.4 } },
  ],
  public_config: {},
}

const trendsPayload = {
  granularity: 'minute',
  window_from: '2026-12-29T04:00:00+00:00',
  window_to: '2026-12-29T10:00:00+00:00',
  endpoint_group: 'all',
  version: 'all',
  bucket_bounds_ms: [50, 100, 250, 500, 1000, 2000, 5000, 10000, 30000],
  sample_count: 42,
  missing_intervals: { count: 2, expected_windows: 360, items: ['2026-12-29T05:00:00+00:00'] },
  summary: [
    { version: 'v1', endpoint_group: 'login', requests: 40, client_errors: 0, server_errors: 2,
      error_rate: 0.05, business_failed_requests: 1, business_failure_rate: 0.025,
      item_count: 0, failed_item_count: 0, item_failure_rate: null,
      latency_ms: { p50: 60, p95: 180, p99: 400, avg: 90 }, sample_count: 40 },
    { version: 'v1', endpoint_group: 'exam_save_batch', requests: 2, client_errors: 0, server_errors: 0,
      error_rate: 0, business_failed_requests: 1, business_failure_rate: 0.5,
      item_count: 6, failed_item_count: 2, item_failure_rate: 0.3333,
      latency_ms: { p50: null, p95: null, p99: null, avg: 120 }, sample_count: 2 },
  ],
  series: [
    { window_start: '2026-12-29T09:50:00+00:00', endpoint_group: 'login', version: 'v1', requests: 20,
      client_errors: 0, server_errors: 1, business_failed_requests: 0, item_count: 0, failed_item_count: 0,
      latency_ms: { p50: 50, p95: 150, p99: 300 } },
    { window_start: '2026-12-29T09:55:00+00:00', endpoint_group: 'login', version: 'v1', requests: 22,
      client_errors: 0, server_errors: 1, business_failed_requests: 1, item_count: 0, failed_item_count: 0,
      latency_ms: { p50: 70, p95: 200, p99: 450 } },
  ],
}

const queuesPayload = {
  generated_at: '2026-12-29T10:00:00+00:00',
  items: [
    { workload: 'assignment_judge', label: '作业判题', task_type: 'judge_assignment', status: 'blocked',
      pending: 4, running: 0, failed: 1, pending_review: 2, oldest_wait_seconds: 300, recent_completed_at: null,
      worker: { roles: ['judge'], online_replicas: 0, total_replicas: 1, stalled: false, recovering: false,
        replicas: [{ role: 'judge', state: 'offline', reason: '心跳已超过 45 秒未更新', active_tasks: 0,
          heartbeat_at: '2026-12-29T09:50:00+00:00', last_claim_at: null, last_progress_at: null,
          last_completed_at: null, app_version: '1.0.0' }] },
      transport: 'list', queue_name: 'judge:queue', redis_depth: 4, redis_depth_status: 'value', enabled: true,
      details: { note: 'test' }, extra: { offering_ids: [12, 13], affected_offering_count: 2 } },
    { workload: 'kernel', label: 'Notebook 内核执行', task_type: 'kernel_exec', status: 'idle',
      pending: 0, running: 0, failed: 0, pending_review: 0, oldest_wait_seconds: null, recent_completed_at: null,
      worker: { roles: ['kernel'], online_replicas: 1, total_replicas: 1, stalled: false, recovering: false, replicas: [] },
      transport: 'pubsub', queue_name: 'kernel-executions', redis_depth: null, redis_depth_status: 'not_applicable',
      enabled: true, details: {}, extra: { offering_ids: [], affected_offering_count: 0 } },
  ],
  workers: {
    judge: { role: 'judge', label: '作业/考试判题 Worker', enabled: true, online_replicas: 0, total_replicas: 1,
      representative: { state: 'offline', reason: '心跳超时', heartbeat_at: '2026-12-29T09:50:00+00:00', queues: ['judge:queue'] }, replicas: [] },
    kernel: { role: 'kernel', label: 'Notebook 内核 Worker', enabled: true, online_replicas: 1, total_replicas: 1,
      representative: { state: 'idle', reason: '空闲待命', heartbeat_at: '2026-12-29T10:00:00+00:00', queues: ['kernel-executions'] }, replicas: [] },
  },
  summary: { total_pending: 4, total_running: 0, blocked_workloads: ['assignment_judge'] },
}

const labPayload = {
  generated_at: '2026-12-29T10:00:00+00:00',
  docker: { available: true, server_version: '27' },
  capacity: {
    total_cpus: 4, used_cpus: 3, free_cpus: 1, total_memory_mb: 8192, used_memory_mb: 2048,
    free_memory_mb: 6144, interactive_reserved_memory_mb: 2048, max_kernels: 20,
    training_concurrency: 1, min_free_disk_mb: 2048, disk_free_mb: 52000, gpu_enabled: true,
    gpu_devices: [{ device: '0', leases: [], exclusive_used: false }],
  },
  counts: { active: 1, idle: 0, starting: 0, recovering: 0, pending_reclaim: 1, unknown_owner: 1 },
  leases: [
    { key: 'kernel:record:1', kind: 'kernel', state: 'active', expired: false, container_state: 'running',
      container: { name: 'kernel:record:1', state: 'running' }, cpus: 1, memory_mb: 512, gpu: null, expires_at: '2026-12-29T10:10:00+00:00' },
    { key: 'lab:run:2', kind: 'training', state: 'pending_reclaim', expired: true, container_state: 'running',
      container: null, cpus: 2, memory_mb: 1024, gpu: '0', expires_at: '2026-12-29T09:50:00+00:00' },
  ],
  containers: { available: true, total: 3, unknown_owner: [{ name: 'dai-lab-orphan' }] },
  attribution: [{ cause: 'quota_exhausted', message: '实验资源配额已满，新任务需排队等待' }],
}

function mountView(initialQuery = {}) {
  route.query = { ...initialQuery }
  return mount(MonitoringCenterView, {
    global: {
      stubs: {
        AppLayout: { template: '<div><slot /></div>' },
        WsEChart: {
          props: ['title', 'categories', 'series', 'loading', 'error', 'emptyText', 'unit', 'stale'],
          template: '<div class="ws-chart-stub" :data-title="title">{{ title }}|{{ categories.length }}|{{ series.length }}</div>',
        },
      },
    },
  })
}

describe('MonitoringCenterView', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    api.overview.mockResolvedValue({ data: overviewPayload })
    api.services.mockResolvedValue({ data: servicesPayload })
    api.apiTrends.mockResolvedValue({ data: trendsPayload })
    api.queues.mockResolvedValue({ data: queuesPayload })
    api.labResources.mockResolvedValue({ data: labPayload })
  })

  it('总览展示服务、队列、基础设施与告警摘要，并可从工作台进入', async () => {
    const wrapper = mountView({ range: '24h' })
    await flushPromises()
    expect(api.overview).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('运行监控中心')
    expect(wrapper.text()).toContain('inst-a')
    expect(wrapper.text()).toContain('作业/考试判题 Worker')
    expect(wrapper.text()).toContain('无在线 Worker')
    expect(wrapper.text()).toContain('作业判题')
    expect(wrapper.text()).toContain('积压 1 项')
    expect(wrapper.text()).toContain('未恢复 · P1 1')
    expect(wrapper.text()).toContain('进入告警中心')
  })

  it('服务状态区分存活/就绪/可执行与采样状态，刷新失败保留上次数据并可重试', async () => {
    const wrapper = mountView({ tab: 'services' })
    await flushPromises()
    expect(api.services).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('API 服务')
    expect(wrapper.text()).toContain('存活')
    expect(wrapper.text()).toContain('依赖就绪')
    expect(wrapper.text()).toContain('任务可执行')
    expect(wrapper.text()).toContain('未启用')
    expect(wrapper.text()).toContain('采集失败')
    expect(wrapper.text()).toContain('ConnectionError')
    expect(wrapper.text()).toContain('连接池占用 90%')
    expect(wrapper.find('[data-service="mysql"]').text()).toContain('降级')
    // 刷新失败时保留旧数据并展示重试
    api.services.mockRejectedValueOnce({ response: { status: 500, data: { detail: { message: '跟踪失败' } }, headers: { 'x-request-id': 'req_123' } } })
    await wrapper.find('button.ws-btn-primary').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('刷新失败')
    expect(wrapper.text()).toContain('req_123')
    expect(wrapper.text()).toContain('API 服务')
    api.services.mockResolvedValueOnce({ data: servicesPayload })
    const retry = wrapper.findAll('button').find(b => b.text() === '重试')
    await retry.trigger('click')
    await flushPromises()
    expect(api.services).toHaveBeenCalledTimes(3)
  })

  it('接口趋势按版本/接口组筛选并展示分位与缺失区间，忽略迟到响应', async () => {
    const wrapper = mountView({ tab: 'trends', range: '6h', version: 'v1' })
    await flushPromises()
    expect(api.apiTrends).toHaveBeenCalledWith(expect.objectContaining({ version: 'v1', granularity: 'auto' }))
    expect(wrapper.text()).toContain('样本数 42')
    expect(wrapper.text()).toContain('缺失区间：2')
    expect(wrapper.text()).toContain('5.0%')
    expect(wrapper.text()).toContain('180 ms')
    expect(wrapper.text()).toContain('未知')
    // 切换接口组触发新请求，旧迟到响应不得覆盖
    let resolveSlow
    const slow = new Promise((r) => { resolveSlow = r })
    api.apiTrends.mockImplementationOnce(() => slow).mockResolvedValueOnce({
      data: { ...trendsPayload, sample_count: 7, summary: [{ ...trendsPayload.summary[0], requests: 7 }] },
    })
    await wrapper.find('select[aria-label="发布版本"]').setValue('v1')
    await flushPromises()
    await wrapper.find('select[aria-label="接口组"]').setValue('exam_save_batch')
    await flushPromises()
    expect(wrapper.text()).toContain('样本数 7')
    resolveSlow({ data: trendsPayload })
    await flushPromises()
    expect(wrapper.text()).toContain('样本数 7')
    expect(wrapper.text()).not.toContain('样本数 42')
  })

  it('队列视图展示 Redis 深度口径并展开 Worker 副本详情', async () => {
    const wrapper = mountView({ tab: 'queues' })
    await flushPromises()
    expect(api.queues).toHaveBeenCalledTimes(1)
    const judgeRow = wrapper.find('[data-workload="assignment_judge"]')
    expect(judgeRow.text()).toContain('积压')
    expect(judgeRow.text()).toContain('5 分 0 秒')
    expect(wrapper.find('[data-workload="kernel"]').text()).toContain('不适用')
    await judgeRow.find('button.ws-link').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('作业判题 · 详情')
    expect(wrapper.text()).toContain('心跳已超过 45 秒未更新')
    expect(wrapper.text()).toContain('judge:queue')
    expect(replaceMock).toHaveBeenCalled()
  })

  it('实验资源展示额度、租约归属与未知容器', async () => {
    const wrapper = mountView({ tab: 'lab' })
    await flushPromises()
    expect(api.labResources).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('1 / 4')
    expect(wrapper.text()).toContain('kernel:record:1')
    expect(wrapper.text()).toContain('待回收')
    expect(wrapper.text()).toContain('dai-lab-orphan')
    expect(wrapper.text()).toContain('quota_exhausted')
    expect(wrapper.text()).toContain('GPU 设备独占租约')
  })

  it('权限不足时显示错误并支持重试；初始 URL tab 生效', async () => {
    api.overview.mockRejectedValueOnce({ response: { status: 403, data: { detail: { message: '缺少运维权限' } } } })
    const wrapper = mountView({})
    await flushPromises()
    expect(wrapper.text()).toContain('缺少运维权限')
    api.overview.mockResolvedValue({ data: overviewPayload })
    await wrapper.findAll('button').find(b => b.text() === '重试').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('inst-a')
  })

  it('请求追踪按编号展示任务链路、异常与日志', async () => {
    api.trace.mockResolvedValue({
      data: {
        request_id: 'req_abc',
        found: true,
        tasks: [{
          task_type: 'judge_assignment', task_id: '9', client_idempotency_key: 'idem-1',
          final_outcome: 'completed',
          all_attempts: [
            { attempt_no: 0, outcome: 'enqueued', worker_role: '', execution_instance: '', started_at: null,
              ended_at: null, result_revision: null, error_class: null },
            { attempt_no: 1, outcome: 'completed', worker_role: 'judge', execution_instance: 'inst:a',
              started_at: '2026-12-29T09:00:00+00:00', ended_at: '2026-12-29T09:00:05+00:00',
              result_revision: 2, error_class: null },
          ],
        }],
        exam_save_events: [],
        logs: [{ ts: '2026-12-29T09:00:00+00:00', level: 'ERROR', message: 'http_request', _source: 'api' }],
      },
    })
    const wrapper = mountView({ tab: 'trace', request_id: 'req_abc' })
    await flushPromises()
    expect(api.trace).toHaveBeenCalledWith('req_abc')
    expect(wrapper.text()).toContain('judge_assignment#9')
    expect(wrapper.text()).toContain('已完成')
    expect(wrapper.text()).toContain('执行实例')
    expect(wrapper.text()).toContain('相关日志（1）')
    expect(wrapper.text()).toContain('http_request')
  })

  it('深链 ?tab=exams&exam=28 同时请求考试列表与详情，直接渲染场次保障且可返回列表', async () => {
    api.exams.mockResolvedValue({
      data: {
        items: [{
          exam_id: 28, title: '数据结构期末', status: 'published',
          counts: {
            expected: 40, started: 38, save_abnormal: 1, timeout_pending: 1,
            pending_grading: 5, pending_review: 2,
          },
        }],
      },
    })
    api.examDetail.mockResolvedValue({
      data: {
        exam_id: 28, title: '数据结构期末',
        counts: {
          expected: 40, started: 38, in_progress: 5, no_change: 2,
          save_abnormal: 1, save_recovered: 1, timeout_pending: 1,
          submitted: 10, grading: 12, pending_grading: 5, pending_review: 2,
        },
        rates: {
          save_request_failure_rate: 0.04, item_failure_rate: 0.02, affected_ratio: 0.0526,
          denominator_status: { save_requests: 'value' },
        },
        save_stats: { expected_rejections: 1 },
        students: [{
          submission_id: 101, student_no: '20250001', name: '张三', status: 'grading',
          submission_reason: 'manual', last_saved_at: '2026-12-29T09:40:00+00:00',
          max_answer_version: 4, save_anomaly_questions: 1, score: null, pending: false,
        }],
        events: [{
          id: 1, occurred_at: '2026-12-29T09:30:00+00:00', request_id: 'req_fail_1',
          submission_id: 101, question_id: 3, entry: 'save_answer',
          error_code: 'ANSWER_VERSION_CONFLICT', outcome: 'pending', recovery_basis: null,
        }],
      },
    })
    const wrapper = mountView({ tab: 'exams', exam: '28' })
    await flushPromises()
    expect(api.exams).toHaveBeenCalledTimes(1)
    expect(api.examDetail).toHaveBeenCalledWith(28)
    expect(wrapper.text()).toContain('数据结构期末 · 场次保障')
    expect(wrapper.text()).toContain('逐人核对')
    expect(wrapper.text()).toContain('张三')
    expect(wrapper.text()).toContain('ANSWER_VERSION_CONFLICT')

    const back = wrapper.findAll('button').find(b => b.text() === '返回考试列表')
    expect(back).toBeTruthy()
    await back.trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-exam="28"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('查看保障视图')
  })

  it('深链场景列表加载失败时仍渲染场次详情与加载/错误兜底，不出现空白面板', async () => {
    api.exams.mockRejectedValueOnce({
      response: { status: 500, data: { detail: { message: '列表加载失败' } } },
    })
    api.examDetail.mockResolvedValueOnce({
      data: {
        exam_id: 28, title: '数据结构期末', counts: { expected: 40 },
        rates: {}, save_stats: {}, students: [], events: [],
      },
    })
    const wrapper = mountView({ tab: 'exams', exam: '28' })
    await flushPromises()
    expect(api.exams).toHaveBeenCalledTimes(1)
    expect(api.examDetail).toHaveBeenCalledWith(28)
    expect(wrapper.text()).toContain('数据结构期末 · 场次保障')
    expect(wrapper.text()).not.toBe('')
  })

  it('返回列表后忽略迟到的详情，切换考试时不显示上一场数据', async () => {
    api.exams.mockResolvedValue({ data: { items: [{ exam_id: 29, title: '新考试', counts: {} }] } })
    let finishPrevious
    api.examDetail.mockImplementationOnce(() => new Promise(resolve => { finishPrevious = resolve }))
      .mockRejectedValueOnce(new Error('新场次加载失败'))
    const wrapper = mountView({ tab: 'exams', exam: '28' })
    await flushPromises()
    await wrapper.findAll('button').find(b => b.text() === '返回考试列表').trigger('click')
    finishPrevious({ data: { exam_id: 28, title: '旧场次', counts: {}, students: [], events: [] } })
    await flushPromises()
    await wrapper.get('[data-exam="29"] button').trigger('click')
    await flushPromises()
    expect(api.examDetail).toHaveBeenLastCalledWith(29)
    expect(wrapper.text()).not.toContain('旧场次')
    expect(wrapper.findAll('button').some(b => b.text() === '重试')).toBe(true)
  })

  it('深链详情请求失败时显示错误与重试按钮而非空白', async () => {
    api.exams.mockResolvedValue({
      data: { items: [{ exam_id: 28, title: '数据结构期末', status: 'published', counts: {} }] },
    })
    api.examDetail.mockRejectedValueOnce({
      response: { status: 500, headers: { 'x-request-id': 'req_exam_1' },
        data: { detail: { message: '场次详情暂不可用' } } },
    })
    const wrapper = mountView({ tab: 'exams', exam: '28' })
    await flushPromises()
    expect(wrapper.text()).toContain('场次详情暂不可用')
    expect(wrapper.text()).toContain('req_exam_1')
    expect(wrapper.findAll('button').some(b => b.text() === '重试')).toBe(true)
    api.examDetail.mockResolvedValueOnce({
      data: {
        exam_id: 28, title: '数据结构期末', counts: { expected: 40 },
        rates: {}, save_stats: {}, students: [], events: [],
      },
    })
    await wrapper.findAll('button').find(b => b.text() === '重试').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('数据结构期末 · 场次保障')
  })
})
