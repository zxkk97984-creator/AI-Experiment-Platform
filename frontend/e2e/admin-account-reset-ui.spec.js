import { test, expect } from '@playwright/test'
import { layoutFixture } from './fixtures/layout.js'

for (const width of [1542, 390]) {
  test(`保存后离开时单独确认角色变更 ${width}px`, async ({ page }, testInfo) => {
    const writes = []
    const errors = []
    page.on('pageerror', e => errors.push(e.message))
    await page.setViewportSize({ width, height: 900 })
    await layoutFixture(page, 'admin')
    const student = { id: 17, username: 'edit-test', real_name: '测试学生', role: 'student', student_no: '10017', status: 'active' }
    await page.route('**/api/v1/users/17', async route => {
      if (route.request().method() === 'PATCH') writes.push(route.request().postDataJSON())
      await route.fulfill({ json: { ...student, ...writes.at(-1) } })
    })
    await page.goto('/admin/users/17/edit')
    await page.locator('#user-role').click()
    await page.getByRole('option', { name: '教师', exact: true }).click()
    await page.locator('#user-reason').fill('教务审批通过')
    await page.locator('.ue-head').getByRole('button', { name: '用户目录' }).click()
    const saveOnLeave = page.getByRole('button', { name: '保存后离开' })
    await saveOnLeave.click()
    const confirmation = page.getByRole('dialog', { name: '确认调整用户角色？' })
    await expect(confirmation).toContainText('教务审批通过')
    await expect(confirmation.getByRole('button', { name: '确认调整角色' })).toBeInViewport()
    await page.screenshot({ path: testInfo.outputPath('role-confirm.png') })
    await confirmation.getByRole('button', { name: '取消' }).click()
    await expect(saveOnLeave).toBeEnabled()
    expect(writes).toHaveLength(0)
    await saveOnLeave.click()
    await confirmation.getByRole('button', { name: '确认调整角色' }).click()
    await expect(page).toHaveURL(/\/admin\/users$/)
    expect(writes).toEqual([{ role: 'teacher', student_no: null, reason: '教务审批通过' }])
    expect(errors).toEqual([])
  })

  test(`Excel 重置预览与两侧面板排版 ${width}px`, async ({ page }, testInfo) => {
    const errors = []
    page.on('pageerror', e => errors.push(e.message))
    await page.setViewportSize({ width, height: 900 })
    await layoutFixture(page, 'admin')
    await page.route('**/api/v1/admin/batches?*', route => route.fulfill({ json: { items: [], total: 0 } }))
    const batch = { id: 'ui-reset', actor_id: 7, kind: 'password_reset', status: 'preview', preview_digest: 'fixture', total: 2, scope: { selection: 'excel' },
      summary: { selected: 2, eligible: 1, skipped: 0, errors: 1 },
      items: [{ row_number: 2, data: { student_no: '0001', real_name: '测试学生' }, status: 'pending', result: { message: '重置后旧登录失效，必须改密' } },
        { row_number: 3, data: { student_no: '9999', real_name: '未知学生' }, status: 'pending', result: { errors: ['学号不存在，请先核对学生账号'] } }] }
    let uploads = 0
    await page.route('**/api/v1/admin/password-resets/preview-file', async route => {
      uploads += 1
      expect(route.request().headers()['content-type']).toContain('multipart/form-data; boundary=')
      expect(route.request().postDataBuffer().toString()).toContain('reset.xlsx')
      await route.fulfill({ json: batch })
    })
    await page.route('**/api/v1/admin/batches/ui-reset?*', route => route.fulfill({ json: batch }))
    await page.goto('/admin/accounts')
    await page.getByRole('navigation', { name: '名单与批次操作' }).getByRole('button', { name: '批量重置' }).click()
    const panel = page.locator('.account-panel--operation').nth(1)
    await panel.getByRole('button', { name: '选择重置方式' }).click()
    await page.getByRole('option', { name: '全部匹配学生' }).click()
    await expect(panel.getByRole('button', { name: '预览重置名单' })).toBeDisabled()
    await panel.locator('input[type=file]').setInputFiles({ name: 'reset.xlsx', mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', buffer: Buffer.from('synthetic fixture') })
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true)
    await page.screenshot({ path: testInfo.outputPath(`dai-accounts-excel-${width}.png`), fullPage: true })
    await panel.getByRole('button', { name: '预览重置名单' }).click()
    await expect(page).toHaveURL(/\/admin\/batches\/ui-reset$/)
    await expect(page.getByText('学号不存在，请先核对学生账号').first()).toBeVisible()
    // AD07：有错误行整批阻止，不渲染密码与确认执行控件
    await expect(page.getByRole('button', { name: '确认并后台执行' })).toHaveCount(0)
    await expect(page.getByLabel('管理员当前密码')).toHaveCount(0)
    expect(uploads).toBe(1)
    expect(errors).toEqual([])
  })

  test(`授课安排表单布局与选择状态 ${width}px`, async ({ page }, testInfo) => {
    await page.setViewportSize({ width, height: 900 })
    await layoutFixture(page, 'admin')
    await page.route('**/api/v1/offerings', route => route.fulfill({ json: { items: [] } }))
    await page.route('**/api/v1/users?*', route => route.fulfill({ json: { items: [{ id: 3, real_name: '授课教师', username: 'teacher-demo' }], total: 1 } }))
    await page.goto('/admin/offerings')
    await page.getByRole('main').getByRole('button', { name: '新建教学班', exact: true }).click()
    const form = page.getByRole('dialog', { name: '新建教学班' })
    await expect(form.getByRole('button', { name: '创建教学班' })).toBeDisabled()
    await expect(form.getByLabel('教学班编码')).toHaveValue('')
    await expect(form.getByLabel('教学班名称')).toHaveValue('')
    await form.locator('select').first().selectOption('1')
    await form.getByLabel('教学班编码').fill('PYTHON-A')
    await form.getByLabel('教学班名称').fill('Python A班')
    await form.getByRole('button', { name: '选择授课教师' }).click()
    const dialog = page.getByRole('dialog')
    await dialog.getByText('授课教师 · teacher-demo', { exact: true }).click()
    await dialog.getByRole('button', { name: '确认选择' }).click()
    await expect(form.getByRole('button', { name: '选择授课教师' })).toContainText('teacher-demo')
    await expect(form.getByRole('button', { name: '创建教学班' })).toBeDisabled()
    await form.getByRole('button', { name: '选择课程' }).click()
    const courseDialog = page.getByRole('dialog')
    await courseDialog.getByRole('radio').first().check()
    await courseDialog.getByRole('button', { name: '确认选择' }).click()
    await expect(form.getByRole('button', { name: '创建教学班' })).toBeEnabled()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    await page.screenshot({ path: testInfo.outputPath('offering-create.png'), fullPage: true })
    await expect(page.locator('vite-error-overlay')).toHaveCount(0)
  })
}
