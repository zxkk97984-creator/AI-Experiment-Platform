import { test, expect } from '@playwright/test'
import { readFile } from 'node:fs/promises'
import { layoutFixture } from './fixtures/layout.js'

const config = [{ key: 'score', title: '总评', weight: '100', columns: [
  { key: 'manual', title: '人工分', weight: '100', source_kind: 'manual' },
] }]
const row = id => ({ student_id: id, student_no: `000${id}`, student_name: `班级${id}学生`,
  cells: { manual: { state: 'scored', score: '80.00', source: { kind: 'manual' } } },
  calculated_score: '80.00', final_score: '80.00' })
const snapshot = id => ({ id: `snapshot-${id}`, revision: id, kind: 'published', reason: 'fixture',
  created_at: '2026-10-09T00:00:00Z', payload: { config, rows: [row(id)] } })

async function prepare(page) {
  await layoutFixture(page, 'teacher')
  await page.route('**/api/v1/gradebooks/**', route => {
    const url = new URL(route.request().url())
    const path = url.pathname.replace('/api/v1/gradebooks', '')
    const includeDraft = url.searchParams.get('include_draft') === 'true'
    if (path === '/offerings') return route.fulfill({ json: { items: [1, 2].map(id => ({
      id, course_id: 1, course_title: '测试课', class_name: `班级${id}`, term_name: '秋季', read_only: false,
    })) } })
    for (const id of [1, 2]) {
      if (path === `/offerings/${id}`) return route.fulfill({ json: {
        offering_id: id, revision: 1, read_only: false, roster_count: 1, config, sources: [],
        draft: includeDraft ? { rows: [row(id)], blockers: [], preview_hash: 'fixture' } : null, snapshot: snapshot(id),
      } })
      if (path === `/offerings/${id}/snapshots`) return route.fulfill({ json: { items: [snapshot(id)] } })
      if (path === `/snapshots/snapshot-${id}/export`) return route.fulfill({
        contentType: 'text/csv', body: `student,score\nclass-${id},80\n`,
      })
    }
    return route.fulfill({ status: 404, json: { detail: { message: '测试资源不存在' } } })
  })
}

async function selectClass(page, id) {
  await page.getByRole('button', { name: '选择成绩所属授课班级', exact: true }).click()
  await page.getByRole('option', { name: `班级${id} · 秋季 测试课`, exact: true }).click()
  await expect(page.locator('.grade-table-scroll')).toContainText(`班级${id}学生`)
}
async function exportCsv(page, version) {
  await page.getByRole('button', { name: `导出官方 v${version}`, exact: true }).click()
  await page.getByRole('menuitem', { name: /CSV 表格/ }).click()
}

async function flushResponse(page, response) {
  await (await response).finished()
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))))
}

for (const width of [1440, 390]) {
  test(`旧班历史快照不会覆盖新班表格 ${width}px`, async ({ page }, testInfo) => {
    await page.setViewportSize({ width, height: 900 })
    await prepare(page)
    const errors = []
    page.on('pageerror', error => errors.push(error.message))
    let release
    const held = new Promise(resolve => { release = resolve })
    await page.route('**/api/v1/gradebooks/snapshots/snapshot-1', route => { release(route) })
    await page.goto('/teacher/courses/1/manage?tab=grades')
    await expect(page.locator('.grade-table-scroll')).toContainText('班级1学生')
    await page.getByRole('tab', { name: /发布与历史/ }).click()
    await page.locator('.snapshot-list button').first().click()
    const delayed = await held
    await selectClass(page, 2)
    const response = page.waitForResponse('**/api/v1/gradebooks/snapshots/snapshot-1')
    await delayed.fulfill({ json: snapshot(1) })
    await (await response).finished()
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))))
    await expect(page.getByRole('button', { name: '选择成绩所属授课班级', exact: true })).toContainText('班级2')
    await expect(page.locator('.grade-table-scroll')).toContainText('班级2学生')
    await expect(page.locator('.grade-table-scroll')).not.toContainText('班级1学生')
    await expect(page.getByRole('heading', { name: '当前成绩草稿', exact: true })).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true)
    await page.screenshot({ path: testInfo.outputPath('gradebook-context.png'), fullPage: true })
    expect(errors).toEqual([])
  })

  test(`切班后丢弃旧导出并下载当前版本 ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    await prepare(page)
    let release
    const held = new Promise(resolve => { release = resolve })
    const downloads = []
    page.on('download', download => downloads.push(download.suggestedFilename()))
    await page.route('**/api/v1/gradebooks/snapshots/snapshot-1/export?*', route => { release(route) })
    await page.goto('/teacher/courses/1/manage?tab=grades')
    await expect(page.locator('.grade-table-scroll')).toContainText('班级1学生')
    await exportCsv(page, 1)
    const delayed = await held
    await selectClass(page, 2)

    // A hung export from the other class must not disable exports in this class.
    await expect(page.getByRole('button', { name: '导出官方 v2', exact: true })).toBeEnabled()
    const download = page.waitForEvent('download')
    await exportCsv(page, 2)
    const file = await download

    const response = page.waitForResponse('**/api/v1/gradebooks/snapshots/snapshot-1/export?*')
    await delayed.fulfill({ contentType: 'text/csv', body: 'student,score\nclass-1,80\n' })
    await flushResponse(page, response)
    expect(file.suggestedFilename()).toBe('课程成绩-版本2.csv')
    expect(await readFile(await file.path(), 'utf8')).toContain('class-2,80')
    expect(downloads).toEqual(['课程成绩-版本2.csv'])
  })
}

test('切回原班时旧导出不能清除同一快照的新请求状态', async ({ page }) => {
  await prepare(page)
  const requests = []
  const downloads = []
  page.on('download', download => downloads.push(download.suggestedFilename()))
  const path = '**/api/v1/gradebooks/snapshots/snapshot-1/export?*'
  await page.route(path, route => { requests.push(route) })
  await page.goto('/teacher/courses/1/manage?tab=grades')
  await expect(page.locator('.grade-table-scroll')).toContainText('班级1学生')
  await exportCsv(page, 1)
  await expect.poll(() => requests.length).toBe(1)

  await selectClass(page, 2)
  await selectClass(page, 1)
  await exportCsv(page, 1)
  await expect.poll(() => requests.length).toBe(2)
  const action = page.getByRole('button', { name: '导出官方 v1', exact: true })
  await expect(action).toBeDisabled()
  const stale = page.waitForResponse(path)
  await requests[0].fulfill({ status: 503, json: { detail: { message: '旧导出过时' } } })
  await flushResponse(page, stale)
  await expect(action).toBeDisabled()
  await expect(page.getByText('旧导出过时', { exact: true })).toHaveCount(0)

  const downloaded = page.waitForEvent('download')
  await requests[1].fulfill({ contentType: 'text/csv', body: 'student,score\ncurrent-class-1,80\n' })
  const current = await downloaded
  expect(await readFile(await current.path(), 'utf8')).toContain('current-class-1,80')
  await expect(action).toBeEnabled()
  expect(downloads).toEqual(['课程成绩-版本1.csv'])
})
