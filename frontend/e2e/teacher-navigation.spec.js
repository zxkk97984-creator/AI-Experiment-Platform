import { test, expect } from '@playwright/test'
import { layoutFixture } from './fixtures/layout.js'

for (const width of [390, 1024]) {
  test('全宽评分页可从移动目录进入考试 ' + width, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 })
    await layoutFixture(page, 'teacher')
    await page.goto('/teacher/submissions/1')
    const open = page.getByRole('button', { name: '打开导航目录' })
    await open.click()
    const nav = page.getByRole('navigation', { name: '教师主导航' })
    await expect(nav.getByRole('link')).toHaveCount(8)
    await page.keyboard.press('Escape')
    await expect(open).toBeFocused()
    await open.click()
    await nav.getByText('考试', { exact: true }).click()
    await expect(page).toHaveURL(/\/teacher\/exams$/)
    await expect(page.locator('.ta-mobile-scrim')).toHaveCount(0)
    await open.click()
    await nav.getByText('教务管理', { exact: true }).click()
    await expect(page).toHaveURL(/\/teacher\/offerings$/)
    await open.click()
    await nav.getByText('教务管理', { exact: true }).click()
    await expect(page.locator('.ta-mobile-scrim')).toHaveCount(0)
    await open.click()
    await page.setViewportSize({ width: 1440, height: 900 })
    await expect(page.locator('.ta-mobile-nav-btn')).toHaveAttribute('aria-expanded', 'false')
    await expect(page.locator('main')).not.toHaveAttribute('inert', '')
  })
}
