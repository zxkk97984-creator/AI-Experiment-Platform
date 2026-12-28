import { test, expect } from '@playwright/test'
import { layoutFixture, notebook } from './fixtures/layout.js'
import { defaultConfig } from '../src/components/labs/labHelpers.js'

// Isolated UI acceptance: all requests are fulfilled locally, including writes.
const config = {
  ...defaultConfig('tabular_classification'),
  requirements: '训练分类模型，对比学习率并解释误差。',
  confirmed: true,
  dataset_id: 4,
  environment_version_id: 2,
  cell_checks: [{ id: 'implementation', cell_id: 'code', kind: 'stdout', stdout_mode: 'exact', expected_output: '2.0' }],
}
const assessment = { id: 6, version: 1, config, status: 'draft', validated: false }
const run = { id: 8, kind: 'train', device: 'cpu', status: 'succeeded', created_at: '2026-09-26T08:00:00Z', result: { curves: [{ epoch: 1, train_loss: 0.9, val_loss: 1.1 }, { epoch: 2, train_loss: 0.4, val_loss: 0.6 }], metrics: { macro_f1: 0.87, accuracy: 0.9 } }, logs: 'Epoch 1 loss=0.9\nEpoch 2 loss=0.4' }
const grade = { id: 2, total: 87, source: 'auto', published_at: '2026-09-26T09:00:00Z', feedback: '实现完整，请继续分析误分类样本。', metrics: run.result.metrics, items: [{ criterion_id: 'implementation', name: '实现与训练方法', score: 40, max_score: 40, reason: '训练与验证分离，算法符合要求。', evidence: [{ cell_id: 'code', line_start: 1, line_end: 2, quote: 'model.fit(train_x, train_y)' }] }] }
async function fixture(page, role, progress = { revision: 0, state: {}, current: null },
  artifacts = [{ id: 5, status: 'ready', source: 'platform', files: [] }]) {
  await layoutFixture(page, role)
  const writes = []
  const current = structuredClone(assessment)
  let published = null
  let attempts = 0
  let training = false
  let reviewed = false
  let draftCells = structuredClone(notebook.cells)
  await page.route('**/api/v1/**', async route => {
    const request = route.request()
    const path = new URL(request.url()).pathname.replace('/api/v1', '')
    if (request.method() !== 'GET') writes.push({ path, body: request.postDataJSON() })
    const reply = json => route.fulfill({ json })
    if (path.endsWith('/wizard')) {
      if (request.method() === 'PUT') {
        const body = request.postDataJSON()
        if (body.revision !== progress.revision) return route.fulfill({status:409,json:{}})
        progress.state = body.state
        progress.revision++
      }
      return reply(progress)
    }
    if (path === '/environments/available') return reply([{ environment_version_id: 2, display_name: '机器学习 CPU', version_number: 1, minimum_memory_mb: 4096, packages: [{ pip_name: 'torch', import_names: ['torch'] }] }])
    const template = { id: 7, name: '图像与表格分类实验', module_id: 3, lesson_id: null, status: 'draft', draft_revision: 1, draft_environment_version_id: 2, draft_cells: draftCells, current_version_id: null }
    if (path === '/studio/templates/7/publish') return reply({id:8,version_number:2})
    if (path === '/experiments/modules/3/publish') return reply({id:3,status:'published'})
    if (path === '/studio/templates/7') return reply(template)
    if (path === '/studio/templates/7/draft') {
      const next = request.postDataJSON().cells
      if (JSON.stringify(next) !== JSON.stringify(draftCells)) current.validated = false
      draftCells = next
      return reply({ ...template, draft_revision: 2, draft_cells: draftCells })
    }
    if (path === '/labs/entries/module/3/assessment') {
      if (request.method() === 'PUT') {
        const next = request.postDataJSON()
        if (JSON.stringify(next) !== JSON.stringify(current.config)) current.validated = false
        current.config = next
        return reply(current)
      }
      return reply({ draft: current, published })
    }
    if (path === '/labs/entries/module/3/assessment/baseline') { current.validation_run_id = 8; return reply({ ...run, kind: 'baseline', status: 'queued' }) }
    if (path === '/labs/runs/8') { current.validated = true; return reply({ ...run, kind: 'baseline' }) }
    if (path === '/labs/entries/module/3/assessment/publish') { published = { ...current, status: 'published' }; return reply(published) }
    if (path === '/labs/datasets') return reply({ items: [{ id: 4, status: 'ready', task_type: 'tabular_classification', name: '花卉教学数据' }], total: 1 })
    if (path === '/experiments/records/99') return reply({ ...notebook, lab_enabled: true, cells: [...notebook.cells, { id: 'report', type: 'markdown', source: '## 结果分析', order: 2, student_editable: true }] })
    if (path === '/experiments/records/99/cells') return reply({ record_revision: 2 })
    if (path === '/experiments/records/99/submit') { attempts++; return reply({ id: 21, attempt_number: attempts, submitted_at: '2026-09-26T09:00:00Z' }) }
    if (path === '/labs/records/99/overview') return reply({ enabled: true, assessment: current, attempts_used: attempts, max_submissions: 5, score: attempts ? 87 : null, runs: training ? [{ ...run, id: 9, status: 'queued' }, run] : [run], artifacts, submissions: attempts ? [{ id: 21, attempt_number: attempts, score: 87 }] : [] })
    if (path === '/labs/records/99/train') { training = true; return reply({ ...run, id: 9, status: 'queued' }) }
    if (path === '/labs/records/99/validate') return reply({ ...run, kind: 'public_validate' })
    if (path === '/experiments/submissions/21') return reply({ id: 21, lab_enabled: true, attempt_number: 1, student_name: '张同学', student_username: '20260001', entry_name: '分类实验', score: reviewed ? 92 : 87, cells_snapshot: { code: 'model.fit(train_x, train_y)' }, cell_metadata: { code: { type: 'code' } } })
    if (path === '/labs/submissions/21') return reply({ enabled: true, assessment: current, grade: reviewed ? { ...grade, total: 92, source: 'manual' } : grade, run: { ...run, kind: 'evaluate' }, history: [], review_requested: false })
    if (path === '/labs/submissions/21/review') { reviewed = true; return reply({ ...grade, total: 92 }) }
    if (path === '/labs/submissions/21/appeal') return reply({ ok: true })
    if (path === '/labs/runtime') return reply({ enabled: true, training_concurrency: 1, total_cpus: 8, total_memory_mb: 16384, interactive_reserved_memory_mb: 4096, max_kernels: 8, gpu_enabled: false, gpu_devices: [], queued: 2, running: 1, leases: [] })
    return route.fallback()
  })
  return writes
}
async function checkPage(page) {
  await expect(page.locator('main')).toBeVisible()
  await expect(page.locator('vite-error-overlay')).toHaveCount(0)
  const sizes = await page.evaluate(() => ({ width: document.documentElement.clientWidth, scroll: document.documentElement.scrollWidth }))
  expect(sizes.scroll).toBeLessThanOrEqual(sizes.width + 1)
}
for (const width of [390, 1440]) {
  test(`查看其他成果文件后仍提交明确选中的模型 ${width}`, async ({ page }, testInfo) => {
    await page.setViewportSize({ width, height: 920 })
    const artifacts = [5, 4, 3].map(id => ({
      id, status: 'ready', source: 'platform', compatible: id !== 3,
      files: [{ id, path: `model-${id}.pkl` }],
    }))
    const writes = await fixture(page, 'student', undefined, artifacts)
    await page.goto('/student/experiments/3')
    if (width < 768) await page.getByRole('tab', { name: '运行记录' }).click()
    for (const id of [3, 4]) {
      const row = page.locator('.artifact-table-wrap tr').filter({ hasText: `成果 #${id}` })
      await row.getByRole('button', { name: '查看文件' }).click()
      await expect(page.locator('.selected-files')).toContainText(`成果 #${id} 的文件`)
      await expect(page.locator('.selected-files .lab-files')).toHaveText(`model-${id}.pkl`)
      await expect(page.getByRole('radio', { name: '选择成果 #5' })).toBeChecked()
    }
    await page.locator('.selected-files').scrollIntoViewIfNeeded()
    await page.screenshot({ path: testInfo.outputPath('preview.png') })
    await page.getByRole('button', { name: '保存并正式提交', exact: true }).click()
    await expect(page.getByRole('dialog')).toContainText('成果 #5')
    await page.getByTestId('confirm-lab-submit-btn').click()
    await expect(page.getByText('当前成绩 87 分')).toBeVisible()
    expect(writes.filter(w => w.path.endsWith('/submit')).map(w => w.body.artifact_id)).toEqual([5])
    await checkPage(page)
  })
}

for (const width of [320, 768, 1024, 1440]) {
  test(`学生训练、报告与正式提交 ${width}`, async ({ page }, testInfo) => {
    await page.setViewportSize({ width, height: 1000 })
    const errors = []
    page.on('pageerror', error => errors.push(error.message))
    const writes = await fixture(page, 'student')
    await page.goto('/student/experiments/3')
    if (width <= 768) await page.getByRole('tab', { name: '运行记录' }).click()
    await expect(page.getByRole('heading', { name: '训练与评测' })).toBeVisible()
    await page.getByRole('button', { name: '保存并开始训练', exact: true }).click()
    await expect(page.getByRole('button', { name: '已有训练任务进行中' })).toBeDisabled()
    if (width <= 768) await page.getByRole('tab', { name: '实验内容' }).click()
    await page.getByLabel('报告内容 report').fill('验证集误差较高，需要分析过拟合。')
    if (width <= 768) await page.getByRole('tab', { name: '运行记录' }).click()
    await page.getByRole('button', { name: '保存并正式提交', exact: true }).click()
    const confirmLabBtn = page.getByTestId('confirm-lab-submit-btn')
    if (await confirmLabBtn.isVisible({ timeout: 2000 }).catch(() => false)) {
      await confirmLabBtn.click()
    }
    await expect(page.getByText('当前成绩 87 分')).toBeVisible()
    const submission = writes.filter(w => w.path.endsWith('/submit'))
    expect(submission).toHaveLength(1)
    expect(submission[0].body).toMatchObject({ artifact_id: 5, expected_record_revision: 2 })
    await page.getByRole('tab', { name: '第 1 次 · 87 分' }).click()
    await expect(page.getByText('实现完整，请继续分析误分类样本。')).toBeVisible()
    await checkPage(page)
    expect(errors).toEqual([])
    await page.evaluate(() => window.scrollTo(0, 0))
    await page.screenshot({ path: testInfo.outputPath(`lab-student-${width}.png`), fullPage: true })
  })
}
async function goWizardStep(page, index) {
  await expect(page.locator('.wizard-section-title')).toBeVisible()
  const mobileBar = page.locator('.wizard-mobile-bar')
  if (await mobileBar.isVisible()) await mobileBar.click()
  const nav = page.locator('.wizard-nav button')
  const target = index === -1 ? nav.last() : nav.nth(index)
  await target.click()
}

for (const width of [320, 1440]) {
test(`教师试跑与发布门禁 ${width}`, async ({ page }) => {
  await page.setViewportSize({ width, height: 1000 })
  const errors = []
  page.on('pageerror', error => errors.push(error.message))
  const writes = await fixture(page, 'teacher')
  await page.goto('/teacher/experiments/3/studio/7')
  await page.locator('[data-action="open-settings"]').click()
  await page.getByRole('radio', { name: /自动测评/ }).check()
  await page.getByLabel('任务与预期结果').fill('实现分类算法，并讨论验证结果与过拟合。')
  await page.getByRole('button', { name: '← 返回正文' }).click()
  await page.locator('[data-action="open-settings"]').click()
  await expect(page.getByLabel('任务与预期结果')).toHaveValue('实现分类算法，并讨论验证结果与过拟合。')
  await goWizardStep(page, -1)
  await expect(page.getByRole('button', { name: '发布实验评测', exact: true })).toBeDisabled()
  await page.getByRole('checkbox', { name: /确认评分要求/ }).check()
  await page.getByRole('button', { name: '保存并参考试跑', exact: true }).click()
  await page.getByRole('button', { name: '刷新状态' }).click()
  await expect(page.getByText('参考试跑通过，可发布当前评测版本。')).toBeVisible()
  await page.getByRole('button', { name: '← 返回正文' }).click()
  await page.locator('button[aria-label^="更多操作："]').first().click()
  await page.getByRole('menuitem', { name: /设为可填写|设为只读讲解|设为学生可编辑|设为学生只读/ }).click()
  await page.getByRole('button', { name: '保存草稿', exact: true }).click()
  await expect.poll(() => writes.filter(w => w.path === '/studio/templates/7/draft').length).toBe(1)
  await page.locator('[data-action="open-settings"]').click()
  await goWizardStep(page, -1)
  await expect(page.getByRole('button', { name: '发布实验评测', exact: true })).toBeDisabled()
  await page.getByRole('checkbox', { name: /确认评分要求/ }).check()
  await page.getByRole('button', { name: '保存并参考试跑', exact: true }).click()
  await expect(page.getByText('参考试跑已加入队列')).toBeVisible()
  await page.getByRole('button', { name: '刷新状态' }).click()
  await expect(page.getByRole('button', { name: '发布实验评测', exact: true })).toBeEnabled()
  await page.getByRole('button', { name: '发布实验评测', exact: true }).click()
  await page.getByRole('dialog', { name: /确认冻结并发布实验评测/ }).getByRole('button', { name: '确认冻结并发布', exact: true }).click()
  await expect(page.locator('.publish-result')).toContainText('实验评测已发布')
  expect(writes.filter(w => w.path.endsWith('/assessment/publish'))).toHaveLength(1)
  await checkPage(page)
  expect(errors).toEqual([])
})
}
test('教师复核记录原因并发布分数', async ({ page }) => {
  await fixture(page, 'teacher')
  await page.goto('/teacher/submissions/21')
  await expect(page.getByRole('heading', { name: '评测与复核' })).toBeVisible()
  await expect(page.getByRole('button', { name: '发布复核成绩' })).toBeDisabled()
  await page.getByLabel('最终成绩', { exact: true }).fill('92')
  await page.getByLabel('复核或重评原因（必填）').fill('已检查提交代码，参数比较符合要求。')
  await page.getByRole('button', { name: '发布复核成绩' }).click()
  await expect(page.getByText('成绩：92 / 100')).toBeVisible()
  await checkPage(page)
})
test('管理员查看生效资源预算', async ({ page }) => {
  await fixture(page, 'admin')
  await page.goto('/admin/environments')
  await page.getByRole('button', { name: '训练资源与队列', exact: true }).click()
  await expect(page.getByText('16,384 MiB', { exact: true })).toBeVisible()
  const stats = page.getByRole('region', { name: '队列与能力概览' })
  await expect(stats.locator('.rt-stat', { hasText: '排队' }).locator('strong')).toHaveText('2')
  await expect(stats.locator('.rt-stat', { hasText: '运行' }).locator('strong')).toHaveText('1')
  await checkPage(page)
})

test('双设备恢复未完成量表', async ({ page, browser }) => {
  const shared = { revision: 0, state: {}, current: null }
  const other = await browser.newPage()
  for (const device of [page, other]) {
    await fixture(device, 'teacher', shared)
    await device.goto('/teacher/experiments/3/studio/7')
    await device.locator('[data-action="open-settings"]').click()
    if (device === page) {
      await device.getByRole('radio', { name: /自动测评/ }).check()
      await device.locator('.wizard-nav button').nth(2).click()
      await device.locator('tr[data-criterion-index="0"]').getByRole('button', { name: '编辑' }).click()
      await device.getByLabel('评分项满分').fill('70')
      await expect.poll(() => shared.state.config?.criteria[0].max_score).toBe(70)
    }
    await expect(device.locator('.wizard-section-title')).toHaveText('评分标准')
    await expect(device.locator('tr[data-criterion-index="0"]')).toContainText('70 分')
  }
  await other.locator('.wizard-nav button').first().click()
  await other.getByLabel('任务与预期结果').fill('另一设备更新后的任务说明')
  await expect.poll(() => shared.revision).toBe(2)
  await page.getByLabel('评分项满分').fill('65')
  await expect(page.getByText(/其他设备已更新向导草稿/)).toBeVisible()
  await page.getByRole('button', { name: '载入服务器草稿' }).click()
  await expect(page.locator('.wizard-section-title')).toHaveText('实验任务')
  await expect(page.getByLabel('任务与预期结果')).toHaveValue('另一设备更新后的任务说明')
  await other.close()
})

test('人工评分与向导布局', async ({ page }, testInfo) => {
  await fixture(page, 'teacher')
  await page.goto('/teacher/experiments/3/studio/7')
  await page.locator('[data-action="open-settings"]').click()
  const nav = page.locator('.wizard-nav button')
  await expect(nav).toHaveCount(5)
  await page.getByRole('radio', { name: /人工评分/ }).check()
  await expect(nav).toHaveCount(3)
  await nav.last().click()
  await expect(page.getByRole('button', { name: '核对运行参数并发布模板' })).toBeVisible()
  await nav.first().click()
  await page.getByRole('radio', { name: /自动测评/ }).check()
  await expect(nav).toHaveCount(5)
  await page.getByLabel('实验类型').selectOption('notebook')
  await page.getByLabel('任务与预期结果').fill('实现归一化函数，编写单元测试并分析边界情况。')
  for (const [width, height] of [[1366, 768], [1920, 1080]]) {
    await page.setViewportSize({ width, height })
    for (const i of [0, 1, 2, 3, 4]) {
      await nav.nth(i).click()
      const rect = await page.locator('.wizard-footer').boundingBox()
      expect(rect.y + rect.height).toBeLessThanOrEqual(height + 1)
      await page.screenshot({ path: testInfo.outputPath(`wizard-${width}-${i}.png`) })
    }
  }
})

test('人工评分发布不启动试跑', async ({ page }) => {
  const writes = await fixture(page, 'teacher')
  await page.goto('/teacher/experiments/3/studio/7')
  await page.locator('[data-action="open-settings"]').click()
  await page.getByRole('radio', { name: /人工评分/ }).check()
  await page.locator('.wizard-nav button').last().click()
  await page.getByRole('button', { name: '核对运行参数并发布模板' }).click()
  await page.getByRole('dialog', { name: '发布实验模板' }).getByRole('button', { name: '发布模板', exact: true }).click()
  await expect.poll(() => writes.some(w => w.path === '/studio/templates/7/publish')).toBe(true)
  expect(writes.some(w => w.path.includes('/assessment'))).toBe(false)
})
