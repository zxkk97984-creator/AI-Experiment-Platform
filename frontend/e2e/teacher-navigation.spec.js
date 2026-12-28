import { test, expect } from '@playwright/test'
import { layoutFixture } from './fixtures/layout.js'

test('从作业管理切换教学班时同步工作台、地址和侧栏', async ({ page }) => {
  await page.setViewportSize({ width: 1314, height: 568 })
  await layoutFixture(page, 'teacher')
  const items = ['A', 'B'].map((letter, i) => ({
    id: i + 1, course_id: 1, course_title: 'Python 编程', class_name: `平行班 ${letter}`,
    code: `PY-${letter}`, academic_term_id: 1, status: 'active', student_count: 12,
  }))
  await page.route(/\/api\/v1\/offerings(?:\?|$)/, route => route.fulfill({ json: { items, total: 2 } }))
  await page.goto('/teacher?offering_id=1')
  const sidebar = page.locator('.ta-sidebar')
  await expect(page.locator('.dash-heading')).toContainText('PY-A')
  await sidebar.getByRole('link', { name: '作业管理' }).click()
  await expect(page).toHaveURL(/\/teacher\/assignments$/)
  await sidebar.getByRole('button', { name: /PY-B/ }).click()
  await expect(page).toHaveURL(/\/teacher\?offering_id=2$/)
  await expect(page.locator('.dash-heading')).toContainText('PY-B')
  await expect(sidebar.getByRole('button', { name: /PY-B/ })).toHaveAttribute('aria-pressed', 'true')
})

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
