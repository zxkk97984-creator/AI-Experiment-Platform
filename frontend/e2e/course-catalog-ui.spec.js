import { test, expect } from '@playwright/test'
import { layoutFixture } from './fixtures/layout.js'

const chapters = [
  {
    id: 11,
    title: '第1章 Python 基础与函数',
    lessons: [
      { id: 111, chapter_id: 11, title: 'Python 基础与函数：概念导读', content_type: 'markdown', status: 'published', content: '课程简介' },
      { id: 112, chapter_id: 11, title: 'Python 基础与函数：动手实验', content_type: 'notebook', status: 'draft', duration_minutes: 45 },
      { id: 113, chapter_id: 11, title: 'Python 基础与函数：需要换行显示的较长标题以及VeryLongLessonTitleWithoutSpaces', content_type: 'video', status: 'pending' },
    ],
  },
  { id: 12, title: '第2章 列表、字典与集合', lessons: [] },
]

async function openCatalog(page, width) {
  await page.setViewportSize({ width, height: 900 })
  await layoutFixture(page, 'teacher')
  await page.route(url => url.pathname === '/api/v1/courses/1/chapters', route => route.fulfill({ json: chapters }))
  await page.goto('/teacher/courses/1/manage')
  await expect(page.getByRole('heading', { name: '课程目录' })).toBeVisible()
}

for (const width of [320, 768, 1024, 1440]) {
  test(`课程目录在 ${width}px 下保持内容可见且不横向溢出`, async ({ page }, testInfo) => {
    const errors = []
    page.on('pageerror', error => errors.push(error.message))
    await openCatalog(page, width)

    await expect(page.locator('.catalog-summary')).toContainText('2 章 · 3 课时 · 1 实验 · 1 / 3 已发布')
    await expect(page.locator('.lesson-title').filter({ hasText: 'Python 基础与函数：动手实验' })).toBeVisible()
    await expect(page.locator('.lesson-row').nth(1)).toContainText('约 45 分钟')
    await expect(page.locator('.lesson-row').first()).not.toContainText('未设置')

    const bounds = await page.evaluate(() => {
      const pageWidth = document.documentElement.clientWidth
      const elements = [...document.querySelectorAll('.chapter-header, .lesson-row, .lesson-title, .type-cell, .publish-status, .lesson-actions')]
      return {
        pageWidth,
        scrollWidth: document.documentElement.scrollWidth,
        overflowing: elements.filter(element => {
          const rect = element.getBoundingClientRect()
          const container = element.matches('.type-cell, .publish-status') ? element.closest('.lesson-row') : element.parentElement
          const parent = container.getBoundingClientRect()
          return rect.left < parent.left - 1 || rect.right > parent.right + 1
        }).map(element => element.className),
      }
    })
    expect(bounds.scrollWidth).toBeLessThanOrEqual(bounds.pageWidth + 1)
    expect(bounds.overflowing).toEqual([])

    const titleOffsets = await page.locator('.lesson-title').evaluateAll(buttons => buttons.map(button => {
      const text = document.createRange()
      text.selectNodeContents(button)
      return text.getClientRects()[0].left - button.getBoundingClientRect().left
    }))
    expect(titleOffsets.every(offset => Math.abs(offset) < 1)).toBe(true)

    if (width >= 1024) {
      for (const selector of ['.type-cell', '.publish-status', '.lesson-actions']) {
        const positions = await page.locator(selector).evaluateAll(elements => elements.map(element => element.getBoundingClientRect().left))
        expect(Math.max(...positions) - Math.min(...positions)).toBeLessThan(1)
      }
    }

    await page.screenshot({ path: testInfo.outputPath(`catalog-${width}.png`), fullPage: true, animations: 'disabled' })
    expect(errors).toEqual([])
  })
}

test('课程目录保留章节与课时操作，并记住展开状态', async ({ page }) => {
  await openCatalog(page, 1440)
  const chapterToggle = page.getByRole('button', { name: '第1章 Python 基础与函数' })
  await expect(chapterToggle).toHaveAttribute('aria-expanded', 'true')
  await page.getByRole('button', { name: '全部展开' }).click()
  await page.getByRole('button', { name: '全部收起' }).click()
  await expect(chapterToggle).toHaveAttribute('aria-expanded', 'false')
  await expect(page.locator('.lesson-title').filter({ hasText: 'Python 基础与函数：概念导读' })).toBeHidden()
  await page.reload()
  await expect(chapterToggle).toHaveAttribute('aria-expanded', 'false')
  await page.getByRole('button', { name: '全部展开' }).click()
  await expect(chapterToggle).toHaveAttribute('aria-expanded', 'true')

  await page.getByRole('button', { name: '章节更多操作' }).first().click()
  await page.getByRole('menuitem', { name: '编辑章节' }).click()
  await expect(page.getByRole('dialog', { name: '编辑章节' })).toBeVisible()
  await page.keyboard.press('Escape')

  await page.locator('.lesson-row').first().getByRole('button', { name: '预览' }).click()
  await expect(page.getByRole('dialog', { name: '课时预览' })).toBeVisible()
  await page.keyboard.press('Escape')

  const title = page.locator('.lesson-title').filter({ hasText: 'Python 基础与函数：概念导读' })
  await title.focus()
  await expect(title).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(/\/teacher\/courses\/1\/lessons\/111\/edit$/)
})
