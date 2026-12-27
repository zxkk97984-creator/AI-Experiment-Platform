import { test, expect } from '@playwright/test'
import { layoutFixture } from './fixtures/layout.js'

test('教学班响应晚于其余首屏请求时，成绩菜单只在班级范围确定后出现', async ({ page }) => {
  await layoutFixture(page, 'teacher')
  const scopes = []
  let resolveOfferings
  const gate = new Promise(resolve => { resolveOfferings = resolve })
  await page.route(/\/api\/v1\/offerings(?:\?|$)/, async route => {
    await gate
    await route.fallback()
  })
  await page.route(/\/api\/v1\/exams(?:\?|$)/, async route => {
    scopes.push(new URL(route.request().url()).searchParams.get('offering_id'))
    await route.fulfill({ json: { items: [{ id: 1, title: '期中考试', status: 'published', offering_id: 1 }], total: 1 } })
  })
  const contextRequest = page.waitForRequest(/\/api\/v1\/offerings\?/)
  const options = page.waitForResponse(/\/api\/v1\/offerings\/options/)
  await page.goto('/teacher/exams')
  await Promise.all([contextRequest, options])
  await expect(page.getByRole('heading', { name: '考试管理' })).toBeVisible()
  resolveOfferings()
  await page.getByRole('button', { name: '期中考试 更多操作' }).click()
  await page.getByRole('menuitem', { name: '查看成绩' }).click()
  await expect(page).toHaveURL(/\/teacher\/exams\/1\/grades\?offering_id=1$/)
  expect(scopes).toEqual(['1'])
})

test.describe('考试开始答题交卷流程', () => {
  test('开始考试 → 自动保存 → 交卷 → 等待评分', async ({ page }) => {
    await page.goto('/login')
    await expect(page.locator('#login-username')).toBeVisible()
    await page.fill('#login-username', 'student')
    await page.fill('#login-password', 'Passw0rd!')
    await page.click('button[type="submit"]')
    await expect(page).toHaveURL(/\/student(?:\/|$)/, { timeout: 10000 })
    await page.waitForTimeout(1000)

    // 导航到考试详情（从列表动态进入，不依赖固定 id）——页面必须加载成功
    await page.goto('/student/exams')
    await expect(page).toHaveURL(/\/student\/exams$/, { timeout: 15000 })
    // 进入考试的点击事件绑定在卡片内的 .card-action 按钮上（点击 article 本身不跳转）
    await page.locator('article.exam-card', { hasText: 'E2E 测试考试' }).locator('button.card-action').click()
    await expect(page).toHaveURL(/\/student\/exams\/\d+/, { timeout: 15000 })

    // 考试页面至少显示标题
    await expect(page.getByText('E2E 测试考试')).toBeVisible({ timeout: 10000 })

    // 种子脚本每次都会清理 E2E 学生的历史提交，因此这里必须完整走一遍
    // 开始 → 作答 → 交卷，不能因为已有结果面板而提前通过。
    const startBtn = page.getByRole('button', { name: '确认并开始考试' })
    const resultPanel = page.locator('.result-panel')
    await expect(startBtn).toBeVisible({ timeout: 10000 })

    await startBtn.click()
    await page.getByRole('button', { name: '开始计时' }).click()
    await expect(page.locator('.question-card').first()).toBeVisible({ timeout: 10000 })

    // 选择正确答案 B（选项渲染为 .options label，含 B 的键标签）
    await page.locator('.options label').filter({ hasText: 'B' }).click()

    // 交卷：点击「提交试卷」→ 自定义确认弹窗点「确认交卷」
    await page.getByRole('button', { name: '提交试卷' }).click()
    await page.getByRole('button', { name: '确认交卷' }).click()
    await expect(resultPanel).toContainText(/已交卷|已评分|已完成/, { timeout: 10000 })
  })
})

test.describe('成绩详情打印（教师）', () => {
  test('成绩详情提供打印/保存 PDF，无失效的导出报告按钮', async ({ page }) => {
    await page.goto('/login')
    await page.fill('#login-username', 'teacher')
    await page.fill('#login-password', 'Passw0rd!')
    await page.click('button[type="submit"]')
    await expect(page).toHaveURL(/\/teacher(?:\/|$)/)

    // 从考试管理页进入 E2E 测试考试的成绩总览（不依赖固定 id）
    await page.goto('/teacher/exams')
    // 页面标题唯一，避免与侧栏/面包屑同名文本冲突（strict mode）
    await expect(page.getByRole('heading', { name: '考试管理' })).toBeVisible({ timeout: 15000 })
    const examRow = page.locator('tr', { hasText: 'E2E 测试考试' })
    const directGrades = examRow.getByRole('button', { name: /成绩分析|查看成绩/ })
    if (await directGrades.count()) {
      await directGrades.first().click()
    } else {
      await examRow.getByRole('button', { name: 'E2E 测试考试 更多操作' }).click()
      await page.getByRole('menuitem', { name: '查看成绩' }).click()
    }
    await expect(page.getByRole('heading', { name: /E2E 测试考试 · 成绩/ })).toBeVisible({ timeout: 15000 })

    const detailBtn = page.getByRole('button', { name: '查看答卷' }).first()
    await expect(detailBtn).toBeVisible({ timeout: 10000 })
    await detailBtn.click()

    await expect(page.getByRole('heading', { name: /答卷详情/ })).toBeVisible({ timeout: 10000 })
    // 失效的「导出报告」按钮已移除；打印按钮支持浏览器打印与另存为 PDF
    await expect(page.getByRole('button', { name: /导出报告/ })).toHaveCount(0)
    await expect(page.getByRole('button', { name: /打印 \/ 保存 PDF/ }).first()).toBeVisible()
  })
})
