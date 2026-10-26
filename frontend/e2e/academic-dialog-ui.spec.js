import { test, expect } from '@playwright/test'
import { layoutFixture } from './fixtures/layout.js'

for (const width of [320, 768, 1024, 1440]) {
  test(`教务档案弹窗布局与关闭 ${width}px`, async ({ page }) => {
    const errors = []
    page.on('pageerror', error => errors.push(error.message))
    await page.setViewportSize({ width, height: 800 })
    await layoutFixture(page, 'admin')
    await page.goto('/admin/academics')

    const opener = page.getByRole('button', { name: '新增专业', exact: true })
    await opener.click()
    const dialog = page.getByRole('dialog', { name: '新增专业', exact: true })
    await expect(dialog.locator('fieldset')).toHaveCSS('border-top-width', '0px')
    await expect(dialog.getByRole('textbox', { name: '编码', exact: true })).toHaveAttribute('required', '')
    await expect(dialog.getByRole('textbox', { name: '名称', exact: true })).toHaveAttribute('required', '')
    expect(await dialog.locator('h2').evaluate(node => getComputedStyle(node).fontFamily))
      .toBe(await page.locator('body').evaluate(node => getComputedStyle(node).fontFamily))
    const box = await dialog.boundingBox()
    expect(box.width).toBeLessThanOrEqual(480)
    expect(box.x).toBeGreaterThanOrEqual(16)
    expect(box.x + box.width).toBeLessThanOrEqual(width - 16)
    expect(await dialog.evaluate(node => node.scrollWidth <= node.clientWidth)).toBe(true)
    await page.screenshot({ path: `/tmp/opencode/dai-major-dialog-${width}.png` })

    await page.keyboard.press('Escape')
    await expect(dialog).toHaveCount(0)
    await expect(opener).toBeFocused()
    await opener.click()
    await page.getByRole('dialog').getByRole('button', { name: '关闭弹窗' }).click()
    await expect(dialog).toHaveCount(0)

    await page.getByRole('button', { name: '新增行政班', exact: true }).click()
    const classDialog = page.getByRole('dialog', { name: '新增行政班', exact: true })
    await expect(classDialog.getByRole('button', { name: '专业', exact: true })).toBeVisible()
    await classDialog.getByRole('textbox', { name: '编码', exact: true }).fill('DATA-2026-01')
    await classDialog.getByRole('textbox', { name: '名称', exact: true }).fill('大数据1班')
    await page.setViewportSize({ width, height: 420 })
    const footer = classDialog.locator('footer')
    await expect(footer.getByRole('button', { name: '保存', exact: true })).toBeInViewport()
    const scrollable = await classDialog.locator('.modal-body').evaluate(node => ({
      scrollHeight: node.scrollHeight, clientHeight: node.clientHeight,
    }))
    expect(scrollable.scrollHeight).toBeGreaterThan(scrollable.clientHeight)
    await footer.getByRole('button', { name: '取消', exact: true }).click()
    await expect(classDialog).toHaveCount(0)
    expect(errors).toEqual([])
  })
}

test('专业保存期间禁止关闭，失败后保留输入并可重试', async ({ page }) => {
  await layoutFixture(page, 'admin')
  let release
  let submissions = 0
  const pending = new Promise(resolve => { release = resolve })
  await page.route('**/api/v1/majors', async route => {
    if (route.request().method() !== 'POST') return route.fallback()
    submissions += 1
    expect(route.request().postDataJSON()).toEqual({ code: 'CS', name: '计算机专业' })
    if (submissions === 1) {
      await pending
      return route.fulfill({ status: 409, json: { detail: { message: '专业编码已存在' } } })
    }
    return route.fulfill({ json: { id: 2, code: 'CS', name: '计算机专业', status: 'active' } })
  })
  await page.goto('/admin/academics')
  await page.getByRole('button', { name: '新增专业', exact: true }).click()
  const dialog = page.getByRole('dialog', { name: '新增专业', exact: true })
  await dialog.getByRole('textbox', { name: '编码', exact: true }).fill('CS')
  await dialog.getByRole('textbox', { name: '名称', exact: true }).fill('计算机专业')
  await dialog.getByRole('button', { name: '保存', exact: true }).click()
  await expect(dialog.getByRole('button', { name: '保存中…', exact: true })).toBeDisabled()
  await expect(dialog.getByRole('button', { name: '关闭弹窗' })).toBeDisabled()
  await expect(dialog.getByRole('button', { name: '取消', exact: true })).toBeDisabled()
  await page.keyboard.press('Escape')
  await page.mouse.click(2, 2)
  await expect(dialog).toBeVisible()

  release()
  await expect(dialog.getByRole('alert')).toHaveText('专业编码已存在')
  await expect(dialog.getByRole('textbox', { name: '编码', exact: true })).toHaveValue('CS')
  await expect(dialog.getByRole('textbox', { name: '名称', exact: true })).toHaveValue('计算机专业')
  await dialog.getByRole('button', { name: '保存', exact: true }).click()
  await expect(dialog).toHaveCount(0)
  expect(submissions).toBe(2)
})
