import { expect, test } from '@playwright/test'
import { layoutFixture } from './fixtures/layout.js'

const title = '两数相加'
const signature = 'def add(a: int, b: int) -> int'
const code = [
  'print(add(2, 3))  # 5',
  `print(add(${'1234567890'.repeat(14)}, 2))`,
].join('\n')
const description = [
  '## 计算两数之和', '',
  '- 输入两个整数', '- 返回它们的和', '',
  '示例代码  ', '请保留换行。', '',
  '```python', code, '```', '',
  '<script>window.unsafeQuestion = true</script>',
  '<a href="javascript:alert(1)" onclick="window.unsafeQuestion = true">链接</a>',
].join('\n')

async function checkDescription(container) {
  await expect(container.getByRole('heading', { level: 2 })).toHaveText('计算两数之和')
  await expect(container.locator('li')).toHaveText(['输入两个整数', '返回它们的和'])
  await expect(container.locator('p br')).toHaveCount(1)
  expect(await container.locator('pre code').textContent()).toBe(code + '\n')
  await expect(container.locator('script, [onclick], a[href^="javascript:"]')).toHaveCount(0)
  expect(await container.page().evaluate(() => window.unsafeQuestion)).toBeUndefined()
  return container.innerHTML()
}

test('作业首次保存仍选中原题，同题教师预览与学生作答显示一致', async ({ page, context }, testInfo) => {
  const student = await context.newPage()
  const errors = []
  const writes = []
  let saved
  for (const [view, role] of [[page, 'teacher'], [student, 'student']]) {
    await view.setViewportSize({ width: 1024, height: 576 })
    // layoutFixture 拦截所有 API，题目仅在本测试中保存，学生页直接消费教师提交的公开字段。
    await layoutFixture(view, role)
    await view.route('**/api/v1/environments/available*', route => route.fulfill({ json: [] }))
    view.on('pageerror', error => errors.push(error.message))
    view.on('console', message => {
      if (message.type() === 'error' && !message.location().url.startsWith('https://fonts.')) errors.push(message.text())
    })
    await view.route('**/api/v1/assignments/1', route => route.fulfill({
      json: { id: 1, title: '函数练习', course_id: 1, status: role === 'teacher' ? 'draft' : 'published' },
    }))
    await view.route('**/api/v1/assignments/1/questions', route => {
      const request = route.request()
      if (request.method() === 'POST') {
        writes.push(request.method())
        saved = { ...request.postDataJSON(), id: 12 }
        return route.fulfill({ status: 201, json: saved })
      }
      if (!saved) return route.fulfill({ json: [] })
      const { id, title, signature, function_name, description, starter_code, public_cases } = saved
      return route.fulfill({ json: [{ id, title, signature, function_name, description, starter_code, public_cases }] })
    })
  }
  await page.route('**/api/v1/assignments/1/questions/12', route => {
    writes.push(route.request().method())
    saved = { ...saved, ...route.request().postDataJSON() }
    return route.fulfill({ json: saved })
  })
  await page.goto('/teacher/assignments/1/edit')
  await expect(page).toHaveURL(/\/teacher\/assignments\/1\/edit$/)
  await expect(page.locator('h1.qe-assignment-title')).toHaveText('函数练习')
  await expect(page.locator('.qe-nav-new-draft')).toBeVisible()
  await page.locator('#qe-title-input').fill(title)
  await page.locator('#qe-signature-input').fill(signature)
  await page.locator('.qe-md__textarea').fill(description)
  await page.getByTestId('save-all').click()
  await expect(page.getByTestId('save-status')).toContainText('第 1 题已保存')
  await expect(page.locator('.qe-nav-new-draft')).toHaveCount(0)
  await expect(page.locator('.qe-nav-question[aria-current="true"]')).toHaveAttribute('data-question-id', '12')
  await expect(page.getByTestId('dirty-bar')).toHaveCount(0)
  await page.reload()
  await expect(page.locator('.qe-nav-question')).toHaveCount(1)
  await expect(page.locator('#qe-title-input')).toHaveValue(title)
  await expect(page.locator('.qe-md__textarea')).toHaveValue(description)
  expect(writes).toEqual(['POST'])

  await page.locator('.qe-md__tabs').getByRole('button', { name: '预览' }).click()
  const editorHtml = await checkDescription(page.locator('.qe-md__preview'))
  await page.getByRole('button', { name: '学生预览', exact: true }).click()
  const preview = page.getByTestId('student-preview')
  await expect(preview.locator('.preview-title')).toHaveText(title)
  expect(await checkDescription(preview.locator('.preview-desc'))).toBe(editorHtml)
  await preview.locator('.preview-desc').scrollIntoViewIfNeeded()
  await page.screenshot({ path: testInfo.outputPath('teacher.png') })
  await student.goto('/student/assignments/1')
  await expect(student).toHaveURL(/\/student\/assignments\/1$/)
  await expect(student.locator('h1')).toContainText('函数练习')
  await expect(student.locator('.question-heading')).toHaveText(title)
  expect(await checkDescription(student.locator('.problem-desc'))).toBe(editorHtml)
  await student.screenshot({ path: testInfo.outputPath('student.png') })

  for (const width of [1024, 390]) {
    for (const area of [preview.locator('.preview-desc'), student.locator('.problem-desc')]) {
      await area.page().setViewportSize({ width, height: width === 390 ? 844 : 576 })
      if (width === 390 && area.page() === student) {
        await student.getByRole('tab', { name: '题目', exact: true }).click()
      }
      await expect(area).toBeVisible()
      const pre = area.locator('pre')
      await expect(pre).toHaveCSS('white-space', 'pre')
      expect(await pre.evaluate(el => el.scrollWidth > el.clientWidth && ['auto', 'scroll'].includes(getComputedStyle(el).overflowX))).toBe(true)
      expect(await area.evaluate(el => el.scrollWidth <= el.clientWidth + 1 && el.getBoundingClientRect().right <= innerWidth + 1)).toBe(true)
      await expect(area.page().locator('vite-error-overlay')).toHaveCount(0)
    }
  }
  await page.getByRole('button', { name: '关闭预览' }).click()
  await page.setViewportSize({ width: 1024, height: 576 })
  await page.locator('#qe-title-input').fill('两数求和')
  await page.getByTestId('save-and-add-next').click()
  await expect(page.locator('.qe-nav-new-draft')).toHaveCount(1)
  await expect(page.locator('#qe-title-input')).toHaveValue('')
  await page.reload()
  await expect(page.locator('#qe-title-input')).toHaveValue('两数求和')
  await expect(page.locator('.qe-nav-question')).toHaveCount(1)
  expect(writes).toEqual(['POST', 'PATCH'])
  expect(errors).toEqual([])
})
