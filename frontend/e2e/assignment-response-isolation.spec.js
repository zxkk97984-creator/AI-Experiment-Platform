import { test, expect } from '@playwright/test'
import { layoutFixture } from './fixtures/layout.js'

const pageErrors = new WeakMap()
test.beforeEach(async ({ page }) => {
  pageErrors.set(page, [])
  page.on('pageerror', error => pageErrors.get(page).push(error.message))
})
test.afterEach(async ({ page }) => {
  expect(pageErrors.get(page)).toEqual([])
  await expect(page.locator('vite-error-overlay')).toHaveCount(0)
})

// All API traffic is local fixture data, including the deliberately delayed requests.
async function prepare(page, submissions = []) {
  await layoutFixture(page, 'student')
  await page.route('**/api/v1/assignments/1/questions', route => route.fulfill({ json: [10, 20].map(id => ({
    id, title: `题目 ${id}`, description: `完成题目 ${id}`, starter_code: `starter_${id}`,
    public_cases: [], grading_mode: 'legacy',
  })) }))
  await page.route('**/api/v1/assignments/1/my-progress', route => route.fulfill({ json: { items: submissions.map(s => ({ ...s, latest_submission_id: s.id, completed: ['accepted', 'graded'].includes(s.status) })) } }))
}

async function deferredRoute(page, pattern) {
  let release
  const received = new Promise(resolve => { release = resolve })
  await page.route(pattern, route => { release(route) })
  return { received }
}

for (const width of [1440, 390]) {
  test(`切题后迟到历史不显示在当前题 ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    await prepare(page, [{ id: 200, question_id: 20, status: 'wrong_answer' }])
    const { received: held } = await deferredRoute(page, '**/api/v1/judge/submissions/200/result')
    await page.goto('/student/assignments/1')
    await expect(page.locator('#code-editor')).toHaveValue('starter_10')
    await (width <= 768 ? page.getByRole('button', { name: '下一题' }) : page.locator('.q-dot').nth(1)).click()
    const delayed = await held
    await (width <= 768 ? page.getByRole('button', { name: '上一题' }) : page.locator('.q-dot').nth(0)).click()
    const response = page.waitForResponse('**/api/v1/judge/submissions/200/result')
    await delayed.fulfill({ json: { id: 200, question_id: 20, code: 'saved_20', status: 'wrong_answer' } })
    await (await response).finished()
    if (width <= 768) await page.getByRole('tab', { name: '结果', exact: true }).click()
    await page.locator('.bottom-tab').filter({ hasText: '提交' }).click()
    await expect(page.locator('.q-dot[aria-current=step]')).toContainText('题目 10')
    await expect(page.locator('#code-editor')).toHaveValue('starter_10')
    await expect(page.locator('.submit-result-card')).toHaveCount(0)
    await expect(page.locator('.btn-submit-code')).toBeEnabled()
  })

  test(`切题后迟到自测不污染当前题 ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    await prepare(page)
    const { received: held } = await deferredRoute(page, '**/api/v1/judge/questions/10/sample-run')
    await page.goto('/student/assignments/1')
    await expect(page.locator('#code-editor')).toHaveValue('starter_10')
    await page.locator('.btn-self-test').click()
    const delayed = await held
    await (width <= 768 ? page.getByRole('button', { name: '下一题' }) : page.locator('.q-dot').nth(1)).click()
    const response = page.waitForResponse('**/api/v1/judge/questions/10/sample-run')
    await delayed.fulfill({ json: { status: 'runtime_error', diagnostic: { message: '旧题诊断不得出现在新题' } } })
    await (await response).finished()
    await expect(page.locator('.q-dot[aria-current=step]')).toContainText('题目 20')
    await expect(page.locator('.btn-self-test')).toBeEnabled()
    await expect(page.locator('.terminal-panel')).toHaveCount(0)
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true)
  })
}

test('离开后迟到的运行中历史不会重新开始轮询', async ({ page }) => {
  await page.clock.install()
  await prepare(page, [{ id: 100, question_id: 10, status: 'running' }])
  let requests = 0
  let release
  const held = new Promise(resolve => { release = resolve })
  await page.route('**/api/v1/judge/submissions/100/result', async route => {
    requests += 1
    if (requests === 1) release(route)
    else await route.fulfill({ json: { id: 100, status: 'running' } })
  })
  await page.goto('/student/assignments/1')
  const delayed = await held
  await expect(page.locator('#code-editor')).toHaveValue('starter_10')
  await page.locator('.back-btn').click()
  await expect(page).toHaveURL(/\/student\/assignments$/)
  const response = page.waitForResponse('**/api/v1/judge/submissions/100/result')
  await delayed.fulfill({ json: { id: 100, question_id: 10, code: 'saved_10', status: 'running' } })
  await (await response).finished()
  await page.clock.runFor(2500)
  expect(requests).toBe(1)
})

test('全局搜索切换作业时确认草稿并加载新题面', async ({ page }) => {
  await prepare(page)
  await page.route('**/api/v1/search?*', route => route.fulfill({ json: {
    assignments: [{ id: 2, title: '另一份作业', route: '/student/assignments/2' }],
  } }))
  await page.route('**/api/v1/assignments/2', route => route.fulfill({ json: {
    id: 2, course_id: 1, title: '另一份作业', status: 'published', due_at: null,
  } }))
  await page.route('**/api/v1/assignments/2/questions', route => route.fulfill({ json: [
    { id: 22, title: '新题目', starter_code: 'another_assignment', public_cases: [] },
  ] }))

  await page.goto('/student/assignments/1')
  await expect(page.locator('#code-editor')).toHaveValue('starter_10')
  await page.locator('#code-editor').fill('unfinished_draft')
  await page.getByRole('button', { name: '搜索学习内容' }).click()
  await page.getByRole('combobox', { name: '搜索学习内容' }).fill('另一份作业')
  await page.getByRole('option', { name: /另一份作业/ }).click()

  await expect(page.getByRole('dialog')).toContainText('有尚未提交的代码')
  await expect(page).toHaveURL(/\/student\/assignments\/1$/)
  await page.getByRole('button', { name: '放弃草稿并离开' }).click()

  await expect(page).toHaveURL(/\/student\/assignments\/2$/)
  await expect(page.getByRole('heading', { name: '另一份作业' })).toBeVisible()
  await expect(page.locator('#code-editor')).toHaveValue('another_assignment')
})
