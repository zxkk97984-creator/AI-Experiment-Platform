import { test, expect } from '@playwright/test'
import { layoutFixture } from './fixtures/layout.js'

function deferred() {
  let resolve
  const promise = new Promise(done => { resolve = done })
  return { promise, resolve }
}

for (const width of [1280, 390]) {
  test(`往期提交切换范围后可重试，旧请求不会恢复其他类型的详情入口 ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 850 })
    await layoutFixture(page, 'student')
    await page.route('**/api/v1/dashboard/student**', route => route.fulfill({ json: { recent_feedback: [] } }))
    const oldStarted = deferred()
    const oldCanFinish = deferred()
    let tries = 0
    await page.route('**/api/v1/users/me/history?*', async route => {
      const kind = new URL(route.request().url()).searchParams.get('kind')
      if (!kind) {
        oldStarted.resolve()
        await oldCanFinish.promise
        return route.fulfill({ json: { total: 1, items: [{ kind: 'assignment', submission_id: 10, entry_title: '旧作业记录' }] } })
      }
      expect(kind).toBe('experiment')
      if (++tries === 1) return route.fulfill({ status: 503, json: { detail: 'unavailable' } })
      return route.fulfill({ json: { total: 1, items: [{ kind: 'experiment', submission_id: 25, entry_title: '本次实验记录' }] } })
    })
    await page.goto('/student/feedback')
    const section = page.getByRole('region', { name: '往期提交' })
    await section.getByRole('button', { name: '查看往期提交与反馈' }).click()
    await oldStarted.promise
    try {
      await page.getByRole('button', { name: '按类型筛选' }).click()
      await page.getByRole('option', { name: '实验', exact: true }).click()
      await expect(section.getByRole('alert')).toContainText('加载失败')
      await section.getByRole('button', { name: '重试' }).click()
      await expect(section.getByRole('button', { name: /本次实验记录/ })).toBeVisible()
      const oldDone = page.waitForResponse(response => {
        const url = new URL(response.url())
        return url.pathname.endsWith('/users/me/history') && !url.searchParams.has('kind')
      })
      oldCanFinish.resolve()
      await (await oldDone).finished()
      await expect(section.locator('.history-row-btn')).toHaveText('本次实验记录 · 提交 #25')
      await expect(section).not.toContainText('旧作业记录')
      expect(tries).toBe(2)
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true)
      await section.getByRole('button', { name: '收起往期提交' }).click()
      await expect(section.locator('.history-row-btn')).toHaveCount(0)
    } finally {
      oldCanFinish.resolve()
    }
  })
}
