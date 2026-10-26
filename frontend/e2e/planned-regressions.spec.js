import { test, expect } from '@playwright/test'
import { layoutFixture } from './fixtures/layout.js'

test('教师归档班级的成绩册显示只读提示', async ({ page }) => {
  await layoutFixture(page, 'teacher')
  await page.route('**/api/v1/gradebooks/**', route => {
    const path = new URL(route.request().url()).pathname.replace('/api/v1', '')
    if (path === '/gradebooks/offerings') return route.fulfill({ json: { items: [{
      id: 31, course_id: 1, course_title: '人工智能通识实践', class_name: '归档班',
      term_name: '2025 秋季', status: 'archived', read_only: true,
    }] } })
    if (path === '/gradebooks/offerings/31') return route.fulfill({ json: {
      offering_id: 31, revision: 4, read_only: true, config: [], sources: [], draft: null, snapshot: null,
    } })
    if (path === '/gradebooks/offerings/31/snapshots') return route.fulfill({ json: { items: [] } })
    return route.fulfill({ status: 404, json: { detail: { message: '测试资源不存在' } } })
  })
  await page.goto('/teacher/courses/1/manage?tab=grades')
  await expect(page.getByText('该授课班级或学期已归档，成绩只读。')).toBeVisible()
  await expect(page.getByRole('button', { name: '发布新成绩版本' })).toHaveCount(0)
  await expect(page.getByRole('region', { name: '成绩草稿加载中' })).toHaveCount(0)
})

test('学生题目接口失败后显示重试并恢复题目', async ({ page }) => {
  await layoutFixture(page, 'student')
  let fail = true
  await page.route('**/api/v1/assignments/1/questions', route => {
    if (fail) {
      fail = false
      return route.fulfill({ status: 503, json: { detail: { message: '题目服务暂不可用' } } })
    }
    return route.fulfill({ json: [{
      id: 2, title: '正数求和', description: '返回列表中所有正数的和；空列表返回 0。',
      function_name: 'sum_positive', starter_code: 'def sum_positive(values):\n    return 0',
    }] })
  })
  await page.goto('/student/assignments/1')
  await expect(page.getByText('题目加载失败')).toBeVisible()
  await page.getByRole('button', { name: '重新加载题目' }).click()
  await expect(page.locator('#code-editor')).toHaveValue(/sum_positive/)
  await expect(page.getByText('题目加载失败')).toHaveCount(0)
})

test('统一提交状态筛选只改变列表，统计保持不变', async ({ page }) => {
  await layoutFixture(page, 'teacher')
  const summary = { total: 9, pending: 4, graded: 3, review: 1, failed: 1 }
  const row = status => ({
    id: status === 'pending_grading' ? 1 : 2, kind: 'assignment', entry_title: status === 'pending_grading' ? '待评分作业' : '已评分作业',
    course_title: 'Python 实践', student_name: '张同学', student_no: '20260001', status,
    submitted_at: '2026-10-03T12:00:00Z',
  })
  await page.route('**/api/v1/submissions/unified**', route => {
    const url = new URL(route.request().url())
    if (url.pathname.endsWith('/unified/options')) {
      return route.fulfill({ json: { courses: [], entries: [] } })
    }
    const status = url.searchParams.get('status')
    const items = status === 'graded' ? [row('graded')] : status === 'pending_grading' ? [row('pending_grading')] : [row('pending_grading'), row('graded')]
    return route.fulfill({ json: { items, total: items.length, summary } })
  })
  await page.goto('/teacher/submissions/unified')
  const metric = label => page.locator('.metric', { hasText: label }).locator('.m-value')
  await expect(metric('全部提交')).toHaveText('9')
  await expect(page.getByText('待评分作业')).toBeVisible()
  await expect(page.getByText('已评分作业')).toBeVisible()

  await page.getByRole('button', { name: '按状态筛选' }).click()
  await page.getByRole('option', { name: '已评分', exact: true }).click()
  await expect(page.getByText('已评分作业')).toBeVisible()
  await expect(page.getByText('待评分作业')).toHaveCount(0)
  await expect(metric('全部提交')).toHaveText('9')
  await expect(metric('待评分')).toHaveText('4')
  await expect(metric('已评分')).toHaveText('3')
})

test('授课列表按页读取并加载轻量下拉选项', async ({ page }) => {
  await layoutFixture(page, 'admin')
  const requests = []
  await page.route('**/api/v1/offerings**', route => {
    const url = new URL(route.request().url())
    requests.push({ path: url.pathname, page: url.searchParams.get('page'), pageSize: url.searchParams.get('page_size') })
    if (url.pathname.endsWith('/offerings/options')) return route.fulfill({ json: { items: [] } })
    const pageNo = Number(url.searchParams.get('page') || 1)
    const size = Number(url.searchParams.get('page_size') || 20)
    const items = Array.from({ length: 25 }, (_, index) => ({
      id: index + 1, course_id: 1, course_title: '共享课程', class_name: `${index + 1}班`,
      code: `C-${index + 1}`, name: `${index + 1}班`, term_name: '2026 秋季', term_status: 'active',
      status: 'active', teacher_name: '验收教师', read_only: false,
    })).slice((pageNo - 1) * size, pageNo * size)
    return route.fulfill({ json: { items, page: pageNo, page_size: size, total: 25 } })
  })
  await page.goto('/admin/offerings')
  await expect(page.locator('.class-card')).toHaveCount(20)
  expect(requests.some(item => item.path === '/api/v1/offerings/options')).toBe(true)
  await page.getByRole('button', { name: '下一页' }).click()
  await expect(page.locator('.class-card')).toHaveCount(5)
  expect(requests).toContainEqual({ path: '/api/v1/offerings', page: '2', pageSize: '20' })
})
