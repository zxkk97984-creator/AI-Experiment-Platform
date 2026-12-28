// 学生参考 UI 非破坏冒烟：
// 登录 → 首页 / 课程列表 / 课程详情 / 任务中心 / 反馈页；
// 练习标签、搜索、筛选、用户菜单、课程范围切换、主导航；
// 绝不提交作业、考试、实验、公告或选课；
// 任何未捕获页面错误、console 错误、404 或 500 都会使测试失败。
import { test, expect } from '@playwright/test'

test.describe('学生参考 UI 冒烟（非破坏）', () => {
  const errors = []

  test.beforeEach(async ({ page }) => {
    errors.length = 0
    await page.setViewportSize({ width: 1440, height: 900 })
    await page.route('https://fonts.googleapis.com/**', route => route.fulfill({ contentType: 'text/css', body: '' }))
    page.on('pageerror', (err) => errors.push(`pageerror: ${err.message}`))
    page.on('console', (msg) => {
      if (msg.type() === 'error') errors.push(`console: ${msg.text()}`)
    })
    page.on('response', (res) => {
      if (res.status() >= 400) errors.push(`http ${res.status()}: ${res.url()}`)
    })

    await page.goto('/login', { waitUntil: 'domcontentloaded' })
    await page.fill('#login-username', 'student')
    await page.fill('#login-password', 'Passw0rd!')
    const login = page.waitForResponse(res => new URL(res.url()).pathname === '/api/v1/auth/login')
    await page.click('button[type="submit"]')
    expect((await login).status()).toBe(200)
    await expect(page).toHaveURL(/\/student$/)
  })

  test('五个学生路由可导航且无 404/500', async ({ page }) => {
    const nav = page.getByRole('navigation', { name: '学生主导航' })
    await expect(page.getByRole('heading', { name: 'E2E 测试课程', level: 1 })).toBeVisible()
    await page.getByRole('button', { name: '全部课程概览' }).click()
    await expect(page.getByRole('heading', { name: '学习总览' })).toBeVisible()
    await page.locator('.ws-user-btn').click()
    const menu = page.getByRole('menu', { name: '账号菜单' })
    await expect(menu).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(menu).toHaveCount(0)
    await expect(page.getByRole('complementary', { name: '学生学习上下文' })).toBeVisible()

    // ── 我的课程 ──────────────────────────────────────────────
    await nav.getByRole('link', { name: '课程', exact: true }).click()
    await expect(page).toHaveURL(/\/student\/courses$/)
    await expect(page.locator('main h1')).toContainText('我的课程')
    const firstRow = page.locator('.course-row').first()
    await expect(firstRow).toBeVisible()

    // 搜索过滤（客户端）
    const firstTitle = (await page.locator('.course-row-link .course-identity__title').first().textContent()) || ''
    await page.fill('.search-input', firstTitle.trim())
    await expect(page.locator('.course-row')).toHaveCount(1)
    await page.fill('.search-input', '')

    // 状态标签页
    await page.locator('.tab-btn', { hasText: '进行中' }).first().click()
    await page.locator('.tab-btn', { hasText: '全部课程' }).first().click()

    // ── 课程详情 ──────────────────────────────────────────────
    await page.locator('.course-row-link').first().click()
    await expect(page).toHaveURL(/\/student\/courses\/\d+/)
    await expect(page.getByRole('tablist', { name: '课程栏目' })).toBeVisible()

    // 标签切换（概览 ↔ 作业），不改变课程身份
    await page.locator('.course-tab', { hasText: '作业' }).click()
    await page.locator('.course-tab', { hasText: '概览' }).click()
    await expect(page.locator('.overview-grid')).toBeVisible()

    // ── 任务中心 ──────────────────────────────────────────────
    await nav.getByRole('link', { name: '作业', exact: true }).click()
    await expect(page).toHaveURL(/\/student\/assignments$/)
    await expect(page.getByRole('tablist', { name: '作业状态' })).toBeVisible()
    await page.getByRole('tab', { name: /逾期/ }).click()
    await page.getByRole('tab', { name: /全部作业/ }).click()
    await page.getByRole('button', { name: '排序方式' }).click()
    await page.getByRole('option', { name: '按标题', exact: true }).click()
    await page.getByRole('button', { name: '重置筛选', exact: true }).click()

    // ── 反馈页 ────────────────────────────────────────────────
    const feedback = page.waitForResponse(res => new URL(res.url()).pathname === '/api/v1/dashboard/student')
    await page.getByRole('link', { name: '学习反馈', exact: true }).click()
    await expect(page).toHaveURL(/\/student\/feedback/)
    await expect(page.getByRole('heading', { name: '提交与反馈' })).toBeVisible()
    await expect(page.getByRole('tablist', { name: '反馈状态' })).toBeVisible()
    const response = await feedback
    expect(response.status()).toBe(200)
    const { recent_feedback: items } = await response.json()
    expect(Array.isArray(items)).toBe(true)
    await expect(page.locator('.feedback-row')).toHaveCount(items.length)
    if (items.length) {
      await expect(page.locator('.result-count')).toHaveText(`共 ${items.length} 条反馈`)
      await expect(page.locator('.page-footer')).toBeVisible()
    } else {
      await expect(page.getByText('暂无反馈', { exact: true })).toBeVisible()
      await expect(page.locator('.page-footer')).toHaveCount(0)
    }
    await expect(page.getByRole('link', { name: '学习反馈', exact: true })).toHaveAttribute('aria-current', 'page')

    // ── 汇总断言：零 404/500、零页面错误、零 console 错误 ──────
    const httpErrors = errors.filter((e) => /^http (404|500)/.test(e))
    expect(httpErrors).toEqual([])
    const pageErrors = errors.filter((e) => /^(pageerror|console)/.test(e))
    expect(pageErrors).toEqual([])
  })

  test('实验目录快速连续搜索保留最新结果（防抖与防竞态）', async ({ page }) => {
    await page.goto('/student/experiments')
    await expect(page.getByRole('heading', { name: '我的实验', exact: true })).toBeVisible({ timeout: 15000 })

    const searchBox = page.getByRole('searchbox', { name: '搜索实验模块名称' })
    await expect(searchBox).toBeVisible()

    // 快速连续输入：中间词会触发请求，但最终结果必须对应最后输入
    await searchBox.fill('不存在的实验关键词xyz')
    await page.waitForTimeout(100)
    await searchBox.fill('')

    // 清空后应回到全部列表（最新请求结果胜出，旧结果不覆盖）
    await expect(page.getByRole('tab', { name: /全部实验/ })).toBeVisible()
    await expect(page.getByRole('row', { name: /E2E 测试实验/ })).toBeVisible({ timeout: 10000 })
  })
})
