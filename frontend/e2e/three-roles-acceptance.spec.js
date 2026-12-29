// 08.3 / 01.6 / 06.2 浏览器回归：管理员监控中心（桌面与移动）、告警与任务恢复、
// 教师考试保障视图。所有 API 在浏览器内本地桩返回，不写业务数据库。
import { test, expect } from '@playwright/test'
import { layoutFixture } from './fixtures/layout.js'

const overview = {
  generated_at: '2026-12-29T10:00:00+00:00',
  identity: { instance_id: 'inst-e2e', app_version: '1.0.0', git_sha: 'abc123' },
  config_digest: '0123456789abcdef',
  maintenance: null,
  service_summary: { ok: 5, degraded: 1, unavailable: 0, disabled: 2 },
  degraded_services: [{ key: 'worker:judge', label: '作业/考试判题 Worker', state: 'degraded', reason: '最久等待 150 秒' }],
  services: [],
  queues: { total_pending: 2, total_running: 1, blocked_workloads: ['assignment_judge'] },
  queue_items: [{ workload: 'assignment_judge', label: '作业判题', status: 'blocked', pending: 2, running: 1,
                  failed: 0, pending_review: 0, oldest_wait_seconds: 150, recent_completed_at: null, online_replicas: 1 }],
  workers: { judge: { online_replicas: 1, enabled: true } },
  infra: [{ source: 'host', status: 'ok', sample_state: 'valid', sampled_at: '2026-12-29T09:59:00+00:00',
            last_valid_at: '2026-12-29T09:59:00+00:00', reason: null }],
  collector: { last_flush_ok_at: '2026-12-29T09:59:30+00:00', flush_failures: 0, dropped_rows: 0 },
  alerts: { open: 1, p1_open: 0 },
  backup: null,
}

const examAssurance = {
  exam_id: 1, title: '端到端模拟考试', counts: { expected: 40, started: 38, save_abnormal: 1, save_recovered: 2,
    no_change: 0, timeout_pending: 1, submitted: 4, grading: 6, graded: 24, pending_grading: 8, pending_review: 2, review_required: 2 },
  rates: { save_request_failure_rate: 0.02, item_failure_rate: 0.01, affected_ratio: 0.0263,
           denominator_status: { save_requests: 'value', items: 'value', started: 'value' } },
  save_stats: { requests: 200, failed_requests: 4, expected_rejections: 1, items: 400, failed_items: 4,
                events_pending: 1, events_recovered: 2, events_rejected: 1 },
  alerts: { has_pending_anomaly: true, has_timeout_pending: true },
  students: [{ submission_id: 11, student_id: 3, student_no: '20260003', name: '验收学员', status: 'grading',
               submission_reason: 'manual', last_saved_at: '2026-12-29T09:30:00+00:00', max_answer_version: 3,
               save_anomaly_questions: 1, score: null, pending: false }],
  events: [{ id: 1, exam_id: 1, submission_id: 11, question_id: 2, request_id: 'req_e2e_1', entry: 'save_answer_batch',
             error_code: 'ANSWER_VERSION_CONFLICT', outcome: 'pending', occurred_at: '2026-12-29T09:20:00+00:00',
             recovery_basis: null }],
}

async function mockMonitoring(page) {
  await page.route('**/api/v1/admin/monitoring/overview', route => route.fulfill({ json: overview }))
  await page.route('**/api/v1/admin/monitoring/services', route => route.fulfill({ json: {
    generated_at: overview.generated_at, identity: overview.identity, config_digest: overview.config_digest,
    maintenance: null, summary: { ok: 2 }, services: [
      { key: 'api', label: 'API 服务', group: 'core', state: 'ok', sample_state: 'valid',
        sampled_at: overview.generated_at, last_valid_at: overview.generated_at, stale_after_seconds: 180,
        liveness: { state: 'alive' }, readiness: { state: 'ready' }, executability: { state: 'executable' },
        reason: null, affected_features: [], details: {} },
    ],
    infra: overview.infra, public_config: {},
  } }))
  await page.route('**/api/v1/admin/monitoring/api-trends**', route => route.fulfill({ json: {
    granularity: 'minute', window_from: overview.generated_at, window_to: overview.generated_at,
    bucket_bounds_ms: [50, 100, 250, 500, 1000, 2000, 5000, 10000, 30000], sample_count: 0,
    missing_intervals: { count: 1, expected_windows: 1, items: [] }, summary: [], series: [], note: '零样本',
  } }))
  await page.route('**/api/v1/admin/monitoring/queues', route => route.fulfill({ json: {
    generated_at: overview.generated_at, items: [], workers: {}, summary: overview.queues,
  } }))
  await page.route('**/api/v1/admin/monitoring/lab-resources', route => route.fulfill({ json: {
    generated_at: overview.generated_at, docker: { available: true }, counts: {}, leases: [],
    capacity: { total_cpus: 4, free_cpus: 2, total_memory_mb: 8192, free_memory_mb: 4096,
                max_kernels: 20, training_concurrency: 1, min_free_disk_mb: 2048, disk_free_mb: 52000,
                gpu_enabled: false, gpu_devices: [] },
    attribution: [], containers: { available: true, total: 0, unknown_owner: [] },
  } }))
  await page.route('**/api/v1/admin/monitoring/exams', route => route.fulfill({ json: { items: [], summary: {} } }))
  await page.route('**/api/v1/admin/monitoring/ai-overview**', route => route.fulfill({ json: {
    generated_at: overview.generated_at, status: { enabled: false, ready: false, allowed_modules: [] },
    summary: { attempts: 0, logical_calls: 0, estimated_cost: 0, billed_unknown: 0, failed: 0, review_required: 0 },
    items: [], backlog: [],
  } }))
}

for (const viewport of [{ name: '桌面', width: 1440, height: 900 }, { name: '移动', width: 390, height: 844 }]) {
  test(`接口趋势按时间窗展示合并分位并能展开数据表（${viewport.name}）`, async ({ page }) => {
    const failures = []
    page.on('pageerror', error => failures.push(error.message))
    page.on('console', event => {
      if (['warning', 'error'].includes(event.type()) && /ECharts|Vue warn/.test(event.text())) {
        failures.push(event.text())
      }
    })
    await page.setViewportSize({ width: viewport.width, height: viewport.height })
    await layoutFixture(page, 'admin')
    await mockMonitoring(page)
    const first = {
      window_start: '2026-12-29T09:58:00Z', requests: 100, business_failed_requests: 0,
      latency_ms: { p50: 25.3, p95: 48, p99: 50 },
    }
    await page.route('**/api/v1/admin/monitoring/api-trends**', route => route.fulfill({ json: {
      window_from: first.window_start, window_to: overview.generated_at,
      sample_count: 200, granularity: 'minute', summary: [],
      windows: [first, { ...first, window_start: overview.generated_at }],
      series: [
        { ...first, requests: 99, endpoint_group: 'login', latency_ms: { p95: 47.5 } },
        { ...first, requests: 1, endpoint_group: 'exam_save_batch', latency_ms: { p95: 100 } },
      ],
    } }))
    await page.goto('/admin/monitoring?tab=trends')
    const panel = page.getByRole('tabpanel', { name: '接口趋势' })
    const latency = panel.locator('.ws-chart').filter({ hasText: '耗时分位' })
    await expect(latency.locator('canvas').first()).toBeVisible()
    await latency.getByRole('button', { name: '数据表' }).click()
    const rows = latency.locator('tbody tr')
    await expect(rows).toHaveCount(3)
    await expect(rows.nth(0).locator('td').first()).toHaveText(/^48\s*ms$/)
    await expect(rows.nth(1).locator('td').first()).toHaveText('—')
    await latency.getByRole('button', { name: '收起数据表' }).click()
    await expect(latency.locator('table')).toHaveCount(0)
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(2)
    expect(failures).toEqual([])
  })

  test(`管理员监控中心与告警/任务恢复页面可用且无横向溢出（${viewport.name}）`, async ({ page }) => {
    await page.setViewportSize({ width: viewport.width, height: viewport.height })
    await layoutFixture(page, 'admin')
    await mockMonitoring(page)
    await page.route('**/api/v1/admin/alerts**', route => route.fulfill({ json: { items: [] } }))
    await page.route('**/api/v1/admin/alerts/rules', route => route.fulfill({ json: { items: [] } }))
    await page.route('**/api/v1/admin/alerts/silences**', route => route.fulfill({ json: { items: [] } }))
    await page.route('**/api/v1/admin/alerts/channels', route => route.fulfill({ json: { items: [] } }))
    await page.route('**/api/v1/admin/alerts/deliveries**', route => route.fulfill({ json: { items: [] } }))
    await page.route('**/api/v1/admin/task-recovery/tasks**', route => route.fulfill({ json: {
      items: [{ task_type: 'judge_assignment', task_id: 9, category: 'interrupted', category_label: '执行中断',
        reason: '运行中任务已 2000 秒无心跳', allowed_actions: ['requeue', 'to_review'], state_version: 'v1',
        last_activity_at: '2026-12-29T09:00:00+00:00', last_activity_age_seconds: 3600,
        state: { grading_status: 'running', status: 'running', attempts: 1 } }],
      counts: { interrupted: 1 },
    } }))
    await page.route('**/api/v1/admin/task-recovery/audits**', route => route.fulfill({ json: { items: [] } }))

    await page.goto('/admin/monitoring')
    await expect(page.getByRole('heading', { name: '运行监控中心' })).toBeVisible()
    await expect(page.getByText('inst-e2e')).toBeVisible()
    await expect(page.getByText('作业/考试判题 Worker').first()).toBeVisible()
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
    expect(overflow).toBeLessThanOrEqual(2)

    await page.getByRole('tab', { name: '服务状态' }).click()
    await expect(page.getByText('API 服务')).toBeVisible()
    await page.getByRole('tab', { name: '接口趋势' }).click()
    await expect(page.getByText('零样本')).toBeVisible()
    if (viewport.width < 720) {
      await page.getByRole('button', { name: '打开管理导航' }).click()
    }
    await page.goto('/admin/alerts')
    await expect(page.getByRole('heading', { name: '告警中心' })).toBeVisible()
    await page.goto('/admin/task-recovery')
    await expect(page.getByRole('heading', { name: '任务恢复' })).toBeVisible()
    await expect(page.getByText('judge_assignment#9')).toBeVisible()
    const taskOverflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
    expect(taskOverflow).toBeLessThanOrEqual(2)
  })
}

test('教师考试保障页展示人数口径与保存异常（桌面与窄屏）', async ({ page }) => {
  for (const width of [1280, 390]) {
    await page.setViewportSize({ width, height: 844 })
    await layoutFixture(page, 'teacher')
    await page.route(/\/api\/v1\/exams\/1\/assurance(?:\?|$)/, route => route.fulfill({ json: examAssurance }))
    await page.goto('/teacher/exams/1/assurance')
    await expect(page.getByRole('heading', { name: /端到端模拟考试 · 考试保障/ })).toBeVisible()
    await expect(page.getByText('ANSWER_VERSION_CONFLICT')).toBeVisible()
    await expect(page.getByText('未恢复的保存异常').first()).toBeVisible()
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
    expect(overflow).toBeLessThanOrEqual(2)
  }
})
