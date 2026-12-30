import { test, expect } from '@playwright/test'

test.describe('Notebook 实验提交评分流程', () => {
  test('学生运行 cell → 保存 → 提交 → 教师查看评分', async ({ page }) => {
    await page.goto('/login')
    await expect(page.locator('#login-username')).toBeVisible()
    await page.fill('#login-username', 'student')
    await page.fill('#login-password', 'Passw0rd!')
    await page.click('button[type="submit"]')
    await expect(page).toHaveURL(/\/student(?:\/|$)/, { timeout: 10000 })
    await page.waitForTimeout(1000)

    // 导航到实验详情（从列表动态进入，不依赖固定 id）——页面必须加载成功
    await page.goto('/student/experiments')
    await expect(page).toHaveURL(/\/student\/experiments$/, { timeout: 15000 })
    await page.locator('tr', { hasText: 'E2E 测试实验' }).locator('.enter-button').click()
    await expect(page).toHaveURL(/\/student\/experiments\/\d+/, { timeout: 15000 })

    // 实验页面至少显示实验名称
    await expect(page.getByText('E2E 测试实验')).toBeVisible({ timeout: 10000 })

    // 运行 cell，按钮必须存在
    const runBtn = page.getByRole('button', { name: '运行', exact: true })
    await expect(runBtn).toBeVisible()
    await runBtn.click()

    // 等待 Kernel 完成并把输出保存到 record 后再提交（计数随会话复用递增，用正则匹配）
    await expect(page.locator('.exec-count')).toHaveText(/In \[\d+\]/, { timeout: 30000 })
    await expect(page.locator('.output-area')).toContainText('hello e2e')

    // 打开操作菜单并提交，必须出现提交成功状态
    await page.getByRole('button', { name: '更多操作' }).click()
    await page.locator('.menu-submit').click()
    await expect(page.locator('.submit-status.submitted')).toBeVisible({ timeout: 10000 })

    // 管理员进入提交详情并完成评分，覆盖教师端同一套评阅界面
    // 硬刷新登录页仍应恢复学生会话。切换管理员前必须完成真正的服务端退出。
    await page.goto('/login')
    await expect(page).toHaveURL(/\/student$/)
    await page.locator('.ws-user-btn').click()
    const logout = page.waitForResponse(res => new URL(res.url()).pathname === '/api/v1/auth/logout')
    await page.getByRole('menuitem', { name: '退出登录' }).click()
    expect((await logout).status()).toBe(204)
    await expect(page).toHaveURL(/\/login$/)
    await page.fill('#login-username', 'admin')
    await page.fill('#login-password', 'Passw0rd!')
    await page.click('button[type="submit"]')
    await expect(page).toHaveURL(/\/admin\//)

    await page.goto('/admin/submissions')
    await expect(page.locator('table tbody tr').first()).toBeVisible({ timeout: 10000 })
    // 列表按全站最新时间排序且包含演示历史；先按名称筛选本次种子提交。
    await page.getByRole('searchbox').first().fill('E2E 测试实验')
    await expect(page).toHaveURL(/q=/)
    const submissionRow = page.locator('tbody tr', { hasText: 'E2E 测试实验' }).first()
    await expect(submissionRow).toBeVisible({ timeout: 15000 })
    await submissionRow.getByRole('button', { name: /去评分|查看详情/ }).click()
    await expect(page).toHaveURL(/\/admin\/submissions\/\d+/)
    await expect(page.getByRole('tab', { name: '学生提交', exact: true })).toBeVisible()
    await expect(page.getByText("print('hello e2e')")).toBeVisible()
    await expect(page.getByText('hello e2e', { exact: true })).toBeVisible()
    await page.locator('#review-score').fill('95')
    await page.locator('#review-feedback').fill('E2E 评分通过')
    await page.getByRole('button', { name: '仅发布本份', exact: true }).click()
    await expect(page.getByText(/当前已生效\s*95(?:\.00?)?\s*分/)).toBeVisible({ timeout: 10000 })
  })
})

test.describe('实验模块管理（教师）', () => {
  async function loginTeacher(page) {
    await page.goto('/login')
    await page.fill('#login-username', 'teacher')
    await page.fill('#login-password', 'Passw0rd!')
    await page.click('button[type="submit"]')
    await expect(page).toHaveURL(/\/teacher(?:\/|$)/)
  }

  test('编辑模块保存后重载仍然可见（持久化）', async ({ page }) => {
    await loginTeacher(page)
    await page.goto('/teacher/experiments')
    await expect(page.getByRole('heading', { name: '实验管理', exact: true })).toBeVisible({ timeout: 15000 })

    // 编辑教师自己的 E2E 模块（兼容已改名/未改名的状态，保证可重复执行）
    const row = page.locator('tr', { hasText: /E2E 实验模块|E2E 测试实验/ }).first()
    await expect(row).toBeVisible({ timeout: 10000 })
    await row.getByRole('button', { name: /^更多操作：/ }).click()
    await page.getByRole('menuitem', { name: '编辑实验信息', exact: true }).click()

    const nameInput = page.locator('#experiment-name')
    await expect(nameInput).toBeVisible()
    await nameInput.fill('E2E 实验模块')
    await page.getByRole('button', { name: '保存信息', exact: true }).click()

    // 保存后列表刷新并显示新名称
    await expect(page.getByText('E2E 实验模块').first()).toBeVisible({ timeout: 10000 })

    // 重载后名称仍然存在（后端已持久化）
    await page.reload()
    await expect(page.getByText('E2E 实验模块').first()).toBeVisible({ timeout: 10000 })

    // 恢复原模块名，避免影响其他 e2e 流程对种子数据的依赖
    const renamedRow = page.locator('tr', { hasText: 'E2E 实验模块' }).first()
    await renamedRow.getByRole('button', { name: /^更多操作：/ }).click()
    await page.getByRole('menuitem', { name: '编辑实验信息', exact: true }).click()
    await expect(nameInput).toBeVisible()
    await nameInput.fill('E2E 测试实验')
    await page.getByRole('button', { name: '保存信息', exact: true }).click()
    await expect(page.getByText('E2E 测试实验').first()).toBeVisible({ timeout: 10000 })
  })

  test('管理分页控件真实翻页', async ({ page }) => {
    await loginTeacher(page)
    await page.goto('/teacher/experiments')
    await expect(page.getByRole('heading', { name: '实验管理', exact: true })).toBeVisible({ timeout: 15000 })

    // seed_e2e.py 提供一个正式实验和十个分页草稿。
    await expect(page.locator('tbody tr')).toHaveCount(10)
    const firstPage = await page.locator('tbody tr').allTextContents()
    await page.locator('[aria-label="第 2 页"]').click()
    await expect(page.locator('[aria-label="第 2 页"]')).toHaveAttribute('aria-current', 'page')
    await expect(page.locator('tbody tr').first()).toContainText('E2E 分页草稿')
    expect(firstPage).not.toContain(await page.locator('tbody tr').first().textContent())
  })
})
