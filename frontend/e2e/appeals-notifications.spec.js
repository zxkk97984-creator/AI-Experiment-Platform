import { expect, test } from '@playwright/test'

import { appealsFixture } from './fixtures/appeals.js'

// 批次 2 学生通知中心与教师待处理异议：全部请求本地桩接，不写真实后端。
// 依赖未 commit 的热文件 diff：/student/notifications 路由 + AppSidebar 入口 +
// AppHeader 未读角标指向 /student/notifications（见 .runtime/batch2-frontend-hotdiff.md）。

test.beforeEach(async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 })
})

test('学生通知中心展示评分与异议通知，并可全部标记已读', async ({ page }) => {
  await appealsFixture(page, { role: 'student' })
  await page.goto('/student/notifications')

  await expect(page.getByRole('heading', { name: '通知中心' })).toBeVisible()
  await expect(page.getByText('AI 评分已完成')).toBeVisible()
  await expect(page.getByText('成绩异议已改分')).toBeVisible()
  await expect(page.getByText('2 条未读')).toBeVisible()

  await page.getByRole('button', { name: '全部已读' }).click()
  await expect(page.getByText('0 条未读')).toBeVisible()
})

for (const [width, height] of [[1024, 576], [390, 844]]) {
  test(`考试成绩异议长题干与分数、过期提示分开排版 ${width}`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    await appealsFixture(page, { role: 'student' })
    const items = Array.from({ length: 5 }, (_, i) => ({
      target_kind: 'exam_answer', target_id: 300 - i, score: i ? 0 : 20, score_max: 20,
      title: `第 ${i + 1} 题，编写程序合并多余空白字符并保持标点顺序，处理换行和空字符串，解释时间复杂度。${'long_identifier_'.repeat(5)}`,
      subtitle: '程序设计 · 期末考试', graded_at: '2026-12-23T09:50:00Z',
      eligible: i !== 1, ineligible_reason: i === 1 ? '已超过申诉期限' : null,
    }))
    await page.route('**/appeals/candidates*', route => route.fulfill({ json: { items } }))
    await page.goto('/student/notifications?tab=appeals')
    await page.getByRole('button', { name: '申请成绩异议' }).click()
    await page.locator('#manual-appeal-kind').click()
    await page.getByRole('option', { name: '考试编程题', exact: true }).click()
    const rows = page.locator('.candidate-option')
    await expect(rows).toHaveCount(items.length)
    await expect(rows.nth(1)).toBeDisabled()
    const fits = await rows.evaluateAll(nodes => nodes.every((row, i) => {
      const box = name => row.querySelector(name).getBoundingClientRect()
      const rect = row.getBoundingClientRect()
      const title = box('.candidate-option-title')
      const meta = box('.candidate-option-meta')
      const score = box('.candidate-option-right')
      return title.bottom <= meta.top && title.right <= score.left
        && Math.max(meta.bottom, score.bottom) <= rect.bottom && row.scrollWidth <= row.clientWidth + 1
        && (i === 0 || nodes[i - 1].getBoundingClientRect().bottom <= rect.top)
    }))
    expect(fits).toBe(true)
    await rows.first().click()
    await expect(page.locator('#manual-appeal-id')).toHaveValue('300')
  })
}

test('可双向搜索默认候选列表外的本人记录，清空后恢复默认候选', async ({ page }) => {
  await appealsFixture(page, { role: 'student' })
  const recent = { target_kind: 'submission', target_id: 321, title: '最近作业', eligible: true }
  const older = { ...recent, target_id: 81, title: '较早的回归项目' }
  await page.route('**/appeals/candidates*', route => {
    const { searchParams } = new URL(route.request().url())
    expect(searchParams.get('kind')).toBe('submission')
    const q = searchParams.get('q')
    return route.fulfill({ json: { items: !q ? [recent] : older.title.includes(q) ? [older] : [] } })
  })
  await page.goto('/student/notifications?tab=appeals')
  await page.getByRole('button', { name: '申请成绩异议' }).click()
  const options = page.locator('.candidate-option')
  await expect(options).toHaveText(/最近作业/)
  const input = page.getByRole('searchbox', { name: '搜索可申诉的成绩记录' })
  await input.fill('回归项目')
  await expect(options).toHaveText(/较早的回归项目/)
  await options.click()
  await expect(page.locator('#manual-appeal-id')).toHaveValue('81')
  await input.fill('')
  await expect(options).toHaveText(/最近作业/)
})

test('仅未读筛选可切换到空态', async ({ page }) => {
  await appealsFixture(page, {
    role: 'student',
    notifications: [{
      id: 3, type: 'grading', title: 'AI 评分已完成', content: '已评分',
      entity_kind: 'code_grade', entity_id: 9, route: '', priority: 'normal',
      created_at: '2026-10-13T01:00:00Z', is_read: true,
    }],
  })
  await page.goto('/student/notifications')

  await page.getByRole('button', { name: '仅未读' }).click()
  await expect(page.getByText('没有未读通知')).toBeVisible()
})

test('教师可在 AI 评分复核页处理待处理异议', async ({ page }) => {
  const state = await appealsFixture(page, { role: 'teacher' })
  await page.goto('/teacher/ai-grading')

  await page.getByRole('button', { name: '查看异议' }).click()
  await expect(page.getByText('验收学员')).toBeVisible()
  await expect(page.getByText('作业提交 #3')).toBeVisible()

  await page.getByRole('button', { name: '维持' }).click()
  await expect(page.getByRole('dialog', { name: /维持成绩异议/ })).toBeVisible()
  await page.getByPlaceholder('说明维持原因、改分依据或重评理由').fill('已复核，原分无误')
  await page.getByRole('button', { name: '确认处理' }).click()

  await expect.poll(() => state.handled.length).toBe(1)
  expect(state.handled[0]).toMatchObject({ action: 'uphold', comment: '已复核，原分无误' })
})

test('窄屏下通知中心无水平溢出', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await appealsFixture(page, { role: 'student' })
  await page.goto('/student/notifications')

  await expect(page.getByRole('heading', { name: '通知中心' })).toBeVisible()
  const overflow = await page.evaluate(() => {
    const doc = document.documentElement
    return doc.scrollWidth - doc.clientWidth
  })
  expect(overflow).toBeLessThanOrEqual(1)
})
