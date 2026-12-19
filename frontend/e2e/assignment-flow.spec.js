import { test, expect } from '@playwright/test'

test.describe('作业提交判题流程', () => {
  test('学生提交代码 → Worker 判题 → 查看结果', async ({ page }) => {
    await page.goto('/login')
    await expect(page.locator('#login-username')).toBeVisible()
    await page.fill('#login-username', 'student')
    await page.fill('#login-password', 'Passw0rd!')
    await page.click('button[type="submit"]')
    // 新版学生首页在 /student（DashboardView），登录成功即到达
    await expect(page).toHaveURL(/\/student(?:\/|$)/, { timeout: 10000 })
    await page.waitForTimeout(1000)

    // 从真实作业目录进入种子作业，避免依赖数据库中恰好为 1 的全局 ID。
    await page.goto('/student/assignments')
    const assignmentRow = page.locator('tbody tr', { hasText: 'E2E 测试作业' }).first()
    await expect(assignmentRow).toBeVisible({ timeout: 15000 })
    await assignmentRow.getByRole('button', { name: /开始作答|继续作答|查看提交|查看结果|查看题目|进入/ }).click()
    await expect(page).toHaveURL(/\/student\/assignments\/\d+/, { timeout: 15000 })

    // 代码编辑器存在。若本机种子库已有成功提交，编辑器会只读并直接显示既有结果；
    // 新库或提交尚未完成时才实际走一次 Worker 判题。
    const editor = page.locator('textarea, .code-editor, [contenteditable]').first()
    await expect(editor).toBeVisible({ timeout: 10000 })
    if (await editor.isEditable()) {
      await editor.fill('def add(a, b):\n    return a + b')
      await page.locator('.btn-submit-code').click()
      const confirmBtn = page.getByTestId('confirm-submit-btn')
      if (await confirmBtn.isVisible({ timeout: 2000 }).catch(() => false)) {
        await confirmBtn.click()
      }
    } else {
      await expect(editor).toBeDisabled()
    }

    // 必须等到 Worker 的最终成功状态，不能只匹配静态“判题”文字。
    await expect(page.locator('.submit-result-card.result-pass')).toBeVisible({ timeout: 30000 })
    await expect(page.locator('.submit-result-card')).toContainText(/自动判题完成|全部通过|AI 评分完成/)
  })
})
