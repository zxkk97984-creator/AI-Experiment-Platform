import { test, expect } from '@playwright/test'

test.describe('课程学习主流程', () => {
  test('学生登录、选课、阅读课时', async ({ page }) => {
    await page.route('https://fonts.googleapis.com/**', route => route.fulfill({ contentType: 'text/css', body: '' }))
    // 学生登录
    await page.goto('/login')
    await expect(page.locator('#login-username')).toBeVisible()
    await page.fill('#login-username', 'student')
    await page.fill('#login-password', 'Passw0rd!')
    await page.click('button[type="submit"]')

    // 登录后进入新版学生首页（/student），显式导航到课程列表
    await expect(page).toHaveURL(/\/student(?:\/|$)/)
    await page.goto('/student/courses')
    await expect(page).toHaveURL(/\/student\/courses$/)

    // 选择带已发布章节的 E2E 课程，避免“第一门课程”受排序或其他测试数据影响。
    const courseCard = page.locator('.course-row', { hasText: 'E2E 测试课程' }).first()
    await expect(courseCard).toBeVisible({ timeout: 10000 })
    await courseCard.locator('.course-row-link').click()

    // 应跳转到课程详情页
    await expect(page).toHaveURL(/\/student\/courses\/\d+/)

    // 切换到「章节内容」标签后打开第一课并实际读取课时内容
    await page.locator('.course-tab', { hasText: '章节内容' }).click()
    const recordedStart = page.waitForResponse(r => r.request().method() === 'POST' && /\/lessons\/\d+\/progress\/start(?:\?|$)/.test(r.url()))
    await page.getByRole('region', { name: '章节与课时' }).getByRole('row', { name: /第一课/ }).getByRole('button').click()
    await expect(page).toHaveURL(/\/student\/courses\/\d+\/lessons\/\d+/)
    await expect(page.getByText('测试课时')).toBeVisible()
    expect((await recordedStart).ok()).toBe(true)
    const lessonUrl = page.url()

    // Merely reading isn't completion, but the student must be able to resume
    // the first lesson from 进行中 without marking it complete first.
    await page.goto('/student/courses')
    await expect(courseCard.locator('.status-text')).toHaveText('进行中')
    await expect(courseCard.locator('.progress-text')).toHaveText(/\b0\s*\/\s*\d+\s*课时\s*·\s*0%/)
    await page.getByRole('tab', { name: '进行中', exact: true }).click()
    await courseCard.getByRole('button', { name: '继续学习', exact: true }).click()
    await expect(page).toHaveURL(lessonUrl)
  })
})
