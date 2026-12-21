import { test, expect } from '@playwright/test'
import { layoutFixture } from './fixtures/layout.js'

const managementPages = [
  { path: '/teacher/experiments', title: '实验管理', label: '搜索实验名称', placeholder: '按实验名称查找', endpoint: '/experiments/modules' },
  { path: '/teacher/exams', title: '考试管理', label: '搜索考试名称或课程', placeholder: '搜索考试名称或课程', endpoint: '/exams' },
  { path: '/teacher/assignments', title: '作业管理', label: '搜索作业名称', placeholder: '搜索作业名称', endpoint: '/assignments' },
]

const studentPages = [
  { path: '/student/courses', title: '我的课程', placeholder: '搜索课程名称' },
  { path: '/student/experiments', title: '我的实验', placeholder: '搜索实验' },
]

test.describe('教师管理列表搜索框', () => {
  for (const { path, title, label, placeholder, endpoint } of managementPages) {
    test(`${title}可搜索和清空，并只刷新一次列表`, async ({ page }) => {
      await layoutFixture(page, 'teacher')
      const requests = []
      const list = `**/api/v1${endpoint}?*`
      await page.route(list, route => {
        const url = new URL(route.request().url())
        requests.push(url.searchParams.get('q') || '')
        return route.fulfill({ json: { items: [], total: 0 } })
      })
      const initial = page.waitForResponse(list)
      await page.goto(path)
      await initial
      await expect(page.getByRole('heading', { name: title, level: 1, exact: true })).toBeVisible()
      const input = page.getByRole('searchbox', { name: label, exact: true })
      await expect(input).toHaveCount(1)
      await expect(input).toHaveAttribute('type', 'search')
      await expect(input).toHaveAttribute('placeholder', placeholder)
      const keyword = '真实教师搜索'
      await input.fill(keyword)
      await expect.poll(() => requests.filter(q => q === keyword)).toEqual([keyword])
      const clear = page.getByRole('button', { name: '清空搜索', exact: true })
      await expect(clear).toBeVisible()
      const icon = clear.locator('svg')
      const visibleWidth = () => icon.evaluate(svg => svg.getBoundingClientRect().width)
      await expect.poll(visibleWidth).toBeGreaterThan(0)
      const iconWidth = await visibleWidth()
      await clear.hover()
      expect(await icon.evaluate(svg => svg.getBoundingClientRect().width)).toBe(iconWidth)

      requests.length = 0
      const fresh = page.waitForResponse(list)
      await clear.click()
      await (await fresh).finished()
      await expect(input).toHaveValue('')
      await expect(clear).toHaveCount(0)
      await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))))
      expect(requests).toEqual([''])
      expect(new URL(page.url()).searchParams.get('q')).toBeNull()
    })
  }
})

test.describe('学生列表搜索框', () => {
  test.beforeEach(async ({ page }) => {
    await page.goto('/login')
    await page.fill('#login-username', 'student')
    await page.fill('#login-password', 'Passw0rd!')
    await page.click('button[type="submit"]')
    await expect(page).toHaveURL(/\/student(?:\/|$)/)
  })

  for (const { path, title, placeholder } of studentPages) {
    test(`${title}使用课程管理的标准搜索框`, async ({ page }) => {
      await page.goto(path)
      await expect(page.getByRole('heading', { name: title, exact: true, level: 1 })).toBeVisible({ timeout: 15000 })

      const input = page.getByRole('searchbox')
      const searchbox = input.locator('..')
      await expect(searchbox).toHaveCount(1)
      await expect(input).toHaveAttribute('type', 'search')
      await expect(input).toHaveClass(/\bws-input\b/)
      await expect(input).toHaveAttribute('placeholder', placeholder)
      await expect(searchbox.locator(':scope > svg')).toHaveCSS('position', 'absolute')
      expect(await input.evaluate(el => parseFloat(getComputedStyle(el).paddingLeft))).toBeGreaterThanOrEqual(28)

      await input.fill('测试')
      const clearButton = searchbox.getByRole('button', { name: /清空.*搜索/ })
      const clearIcon = clearButton.locator('svg')
      await expect(clearButton).toBeVisible()
      const iconWidth = (await clearIcon.boundingBox()).width
      expect(iconWidth).toBeGreaterThan(0)
      await clearButton.hover()
      expect((await clearIcon.boundingBox()).width).toBe(iconWidth)

      await clearButton.click()
      await expect(input).toHaveValue('')
      await expect(clearButton).toHaveCount(0)
    })
  }
})
