import { expect, test } from '@playwright/test'
import { layoutFixture } from './fixtures/layout.js'

test.beforeEach(async ({ page }) => {
  await layoutFixture(page, 'student')
  const terms = [
    { id: 1, name: '秋季学期', status: 'active' },
    { id: 2, name: '春季学期', status: 'active' },
  ]
  await page.route('**/api/v1/academic-terms?*', r => r.fulfill({ json: { items: terms, total: 2 } }))
  await page.route('**/api/v1/dashboard/student*', r => {
    const term = Number(new URL(r.request().url()).searchParams.get('academic_term_id'))
    const courses = [1, 2].map(id => ({
      id, title: 'Python', course_offerings: [{
        id: term * 10 + id, academic_term_id: term, class_name: '教学班' + id, code: 'PY-' + id,
      }],
    }))
    return r.fulfill({ json: { courses } })
  })
})

test('同名课程按教学班筛选整个实验目录，清除范围并切换学期后重新计数', async ({ page }) => {
  const requests = []
  await page.route('**/api/v1/experiments/modules/student-catalog?*', r => {
    const q = Object.fromEntries(new URL(r.request().url()).searchParams)
    requests.push(q)
    const term = Number(q.academic_term_id)
    const scoped = q.offering_id === '12'
    const total = scoped ? 1 : 11
    const items = [{
      id: 3, course_title: 'Python', name: scoped ? '二班实验' : '学期实验' + term,
      offering_id: scoped ? 12 : term * 10 + 1, learning_status: 'started',
    }]
    return r.fulfill({ json: { items, total, summary: { total, started: total } } })
  })
  await page.goto('/student/experiments')
  const sidebar = page.getByRole('complementary', { name: '学生学习上下文' })
  await expect(page.getByText('学期实验1')).toBeVisible()
  await expect(sidebar.getByRole('button', { name: '全部课程' })).toHaveAttribute('aria-pressed', 'true')
  await page.getByRole('button', { name: '下一页' }).click()
  await expect.poll(() => requests.at(-1).page).toBe('2')
  await page.getByRole('button', { name: '按课程筛选' }).click()
  await page.getByRole('option', { name: /教学班2/ }).click()
  await expect(page.getByText('二班实验')).toBeVisible()
  expect(requests.at(-1)).toMatchObject({ academic_term_id: '1', course_id: '2', offering_id: '12', page: '1' })
  await expect(page.getByRole('tab', { name: /全部实验/ })).toContainText('1')
  await expect(sidebar.getByRole('button', { name: /教学班2/ })).toHaveAttribute('aria-pressed', 'true')
  await sidebar.getByRole('button', { name: '秋季学期' }).click()
  await page.getByRole('option', { name: '春季学期' }).click()
  await expect(page.getByText('学期实验2')).toBeVisible()
  await expect(page.getByRole('tab', { name: /全部实验/ })).toContainText('11')
  expect(requests.at(-1)).not.toHaveProperty('offering_id')
  expect(requests.at(-1)).not.toHaveProperty('course_id')
  await page.reload()
  await expect(page.getByText('学期实验2')).toBeVisible()
  await expect(page.getByLabel('正在加载实验模块')).toHaveCount(0)
})

for (const kind of ['assignments', 'exams']) {
  test(`切换学期后更新 ${kind} 列表，并丢弃上一学期的迟到响应`, async ({ page }) => {
    let release
    const first = new Promise(resolve => { release = resolve })
    const item = title => ({ id: 1, title, status: 'published', student_status: 'ready', course_id: 1 })
    await page.route('**/api/v1/' + kind + '?*', r => {
      const term = new URL(r.request().url()).searchParams.get('academic_term_id')
      if (term === '1') return release(r)
      return r.fulfill({ json: { items: [item(term === '2' ? '春季任务' : '未筛选')], total: 1 } })
    })
    await page.goto('/student/' + kind)
    const old = await first
    await page.getByRole('button', { name: '秋季学期' }).click()
    await page.getByRole('option', { name: '春季学期' }).click()
    await expect(page.locator('main')).toContainText('春季任务')
    const late = page.waitForResponse(response => response.url() === old.request().url())
    await old.fulfill({ json: { items: [item('秋季任务')], total: 1 } })
    await (await late).finished()
    await expect(page.locator('main')).toContainText('春季任务')
    await expect(page.locator('main')).not.toContainText('秋季任务')
  })
}
