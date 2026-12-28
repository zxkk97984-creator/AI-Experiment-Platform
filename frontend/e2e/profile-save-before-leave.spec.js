import { expect, test } from '@playwright/test'
import { layoutFixture } from './fixtures/layout.js'

test('profile: failed teacher save keeps nickname and retries before leaving', async ({ page }) => {
  await layoutFixture(page, 'teacher')
  await page.setViewportSize({ width: 390, height: 844 })
  const user = { id: 7, username: 'ui_fixture', real_name: '测试教师', role: 'teacher', status: 'active', nickname: '旧昵称' }
  const writes = []
  await page.route('**/api/v1/users/me/profile', async route => {
    if (route.request().method() === 'GET') return route.fulfill({ json: user })
    writes.push(route.request().postDataJSON())
    if (writes.length === 1) return route.fulfill({ status: 503, json: { detail: { message: '服务暂时不可用' } } })
    return route.fulfill({ json: { ...user, nickname: writes.at(-1).nickname } })
  })

  await page.goto('/account/profile')
  await page.getByLabel('界面昵称').fill('新昵称')
  await page.getByRole('button', { name: '账号安全', exact: true }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByRole('button', { name: '保存后离开' }).click()
  await expect(dialog.getByRole('alert')).toHaveText('服务暂时不可用')
  await expect(page).toHaveURL(/\/account\/profile$/)
  await expect(page.getByLabel('界面昵称')).toHaveValue('新昵称')
  await dialog.getByRole('button', { name: '保存后离开' }).click()
  await expect(page).toHaveURL(/tab=security/)
  await expect(dialog).toHaveCount(0)
  const heading = page.getByRole('heading', { name: '账号安全', exact: true })
  await expect(heading).toBeVisible()
  await expect.poll(() => heading.evaluate(node =>
    node.getBoundingClientRect().top - document.querySelector('.ta-topbar').getBoundingClientRect().bottom,
  )).toBeGreaterThanOrEqual(0)
  expect(writes).toEqual([{ nickname: '新昵称' }, { nickname: '新昵称' }])
})
