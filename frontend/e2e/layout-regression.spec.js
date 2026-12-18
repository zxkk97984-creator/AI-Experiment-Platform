import { test, expect } from '@playwright/test'
import { layoutFixture, longTitle } from './fixtures/layout.js'

const sizes = [[1280, 800], [1440, 900], [1920, 1080]]
async function noOverflow(page) {
  const result = await page.evaluate(() => ({ client: document.documentElement.clientWidth, scroll: document.documentElement.scrollWidth }))
  expect(result.scroll).toBeLessThanOrEqual(result.client + 1)
  await expect(page.locator('main')).toHaveCount(1)
}
async function capture(page, testInfo) {
  await page.screenshot({ path: testInfo.outputPath('desktop.png'), fullPage: true, timeout: 10000 })
}
for (const [width, height] of sizes) {
  test(`作业首屏包含题干、300px 编辑器和操作 ${width}`, async ({ page }, testInfo) => {
    await page.setViewportSize({ width, height })
    await layoutFixture(page, 'student')
    await page.goto('/student/assignments/1')
    await expect(page.locator('#code-editor')).toBeVisible()
    const editor = await page.locator('#code-editor').boundingBox()
    const actions = await page.locator('.action-bar').boundingBox()
    expect(editor.height).toBeGreaterThanOrEqual(300)
    expect(editor.y + editor.height).toBeLessThanOrEqual(height)
    expect(actions.y + actions.height).toBeLessThanOrEqual(height)
    await page.locator('.action-bar').getByRole('button', { name: '自测', exact: true }).click()
    await expect(page.getByText('全部测试通过', { exact: false })).toBeVisible()
    await noOverflow(page)
    await capture(page, testInfo)
  })
  test(`课程长描述与课程教学班字段不挤走操作 ${width}`, async ({ page }, testInfo) => {
    await page.setViewportSize({ width, height })
    await layoutFixture(page, 'teacher')
    await page.goto('/teacher/courses')
    await expect(page.getByRole('button', { name: longTitle, exact: true })).toBeVisible()
    const scroll = await page.locator('.course-table').evaluate(el => ({ table: el.getBoundingClientRect().width, container: el.parentElement.clientWidth }))
    expect(scroll.table).toBeLessThanOrEqual(scroll.container + 1)
    await expect(page.locator('.course-table tbody tr').first()).toContainText('Python A班')
    const actions = await page.locator('.course-actions').boundingBox()
    expect(actions.x + actions.width).toBeLessThanOrEqual(width)
    await noOverflow(page)
    await capture(page, testInfo)
  })
  test(`班级侧栏与学员名单宽度 ${width}`, async ({ page }, testInfo) => {
    await page.setViewportSize({ width, height })
    await layoutFixture(page, 'teacher')
    await page.goto('/teacher/classes')
    await expect(page.getByText('验收学员 1', { exact: true })).toBeVisible()
    const rail = await page.getByRole('complementary', { name: '我的教学班' }).boundingBox()
    const main = await page.getByRole('region', { name: '授课名单' }).boundingBox()
    expect(rail.width).toBeGreaterThanOrEqual(260)
    expect(main.width).toBeGreaterThan(rail.width)
    await noOverflow(page)
    await capture(page, testInfo)
  })
  test(`讲义正文与目录无横向溢出 ${width}`, async ({ page }, testInfo) => {
    await page.setViewportSize({ width, height })
    await layoutFixture(page, 'student')
    await page.goto('/student/courses/1/lessons/3')
    await expect(page.getByRole('heading', { name: '认识 Python' })).toBeVisible()
    await page.getByRole('link', { name: '函数与数据', exact: true }).click()
    await noOverflow(page)
    await capture(page, testInfo)
  })
}

test('用户资料优先且输入框填满表单列', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 1280, height: 800 })
  await layoutFixture(page, 'admin')
  await page.goto('/admin/users/7/edit')
  await expect(page.getByLabel('真实姓名')).toHaveValue('布局验收用户')
  const profile = await page.locator('.form-card').boundingBox()
  const reset = await page.getByRole('heading', { name: '独立密码重置' }).boundingBox()
  expect(reset.y).toBeGreaterThan(profile.y + profile.height)
  const input = await page.getByLabel('真实姓名').boundingBox()
  expect(input.width).toBeGreaterThan(350)
  await noOverflow(page)
  await capture(page, testInfo)
})

test('短屏创建课程弹窗焦点循环并返回入口', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 1366, height: 768 })
  await layoutFixture(page, 'teacher')
  await page.goto('/teacher/courses')
  const entry = page.getByRole('button', { name: '创建课程', exact: true })
  await entry.click()
  const dialog = page.getByRole('dialog')
  await expect(dialog).toBeVisible()
  const box = await dialog.boundingBox()
  expect(box.y).toBeGreaterThanOrEqual(0)
  expect(box.y + box.height).toBeLessThanOrEqual(768)
  await page.keyboard.press('Shift+Tab')
  expect(await dialog.evaluate(el => el.contains(document.activeElement))).toBe(true)
  await dialog.getByRole('button', { name: '取消', exact: true }).click()
  await expect(dialog).toHaveCount(0)
  await expect(entry).toBeFocused()
  await capture(page, testInfo)
})

for (const role of ['student', 'teacher']) {
  test(`视频课时缺少视频时仍可读取和操作 ${role}`, async ({ page }, testInfo) => {
    await page.setViewportSize({ width: 1366, height: 768 })
    await layoutFixture(page, role, { lessonType: 'video' })
    await page.goto(role === 'student' ? '/student/courses/1/lessons/3' : '/teacher/courses/1/lessons/3/edit')
    if (role === 'student') await expect(page.getByText('视频暂不可用')).toBeVisible()
    else await expect(page.getByRole('tablist', { name: '视频来源' })).toBeVisible()
    await noOverflow(page)
    await capture(page, testInfo)
  })
}

test('课程 Notebook 使用隔离记录显示内容', async ({ page }, testInfo) => {
  await layoutFixture(page, 'student')
  await page.goto('/student/courses/1/notebook/3')
  await expect(page.getByRole('heading', { name: 'Python 基础与函数：动手实验' })).toBeVisible()
  await expect(page.getByRole('button', { name: '运行', exact: true })).toBeVisible()
  await noOverflow(page)
  await capture(page, testInfo)
})

test('首次改密短屏显示完整表单且无业务写入', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 1366, height: 768 })
  await layoutFixture(page, 'student', { mustChange: true })
  await page.goto('/account/password')
  await expect(page.getByRole('heading', { name: '设置你的个人密码' })).toBeVisible()
  await expect(page.getByRole('button', { name: '退出登录' })).toBeInViewport()
  await noOverflow(page)
  await capture(page, testInfo)
})

for (const state of ['empty', 'failed']) {
  test(`课程列表 ${state} 状态保留筛选入口`, async ({ page }, testInfo) => {
    await layoutFixture(page, 'teacher', { [state]: true })
    await page.goto('/teacher/courses')
    if (state === 'empty') await expect(page.getByText('还没有课程', { exact: true })).toBeVisible()
    else await expect(page.getByRole('alert')).toContainText('课程暂时无法加载')
    await expect(page.getByRole('searchbox', { name: '搜索课程名称或编号' })).toBeVisible()
    await noOverflow(page)
    await capture(page, testInfo)
  })
}

test('教务选择班级后名单位于主栏且确认弹窗可取消', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 1366, height: 768 })
  await layoutFixture(page, 'admin')
  await page.goto('/admin/academics')
  await page.locator('.admin-row-title').first().click()
  await expect(page.locator('.administrative-roster').getByText('验收学员 1', { exact: true })).toBeVisible()
  await expect(page.locator('.admin-two-columns')).toHaveCount(0)
  const roster = await page.locator('.administrative-roster').boundingBox()
  expect(roster.y).toBeLessThan(300)
  await page.screenshot({ path: testInfo.outputPath('roster-detail.png'), fullPage: true })
  await page.getByRole('button', { name: '← 返回行政班列表' }).click()
  const edit = page.locator('.admin-class-list').getByRole('button', { name: '编辑 / 归档', exact: true }).first()
  await edit.click()
  const dialog = page.getByRole('dialog', { name: '编辑行政班' })
  await expect(dialog).toBeVisible()
  const box = await dialog.boundingBox()
  expect(box.y + box.height).toBeLessThanOrEqual(768)
  await page.keyboard.press('Escape')
  await expect(dialog).toHaveCount(0)
  await expect(edit).toBeFocused()
  await expect(page.locator('.admin-two-columns')).toBeVisible()
  await noOverflow(page)
  await capture(page, testInfo)
})

test('评分长题干可完整展开但不成为页面大标题', async ({ page }, testInfo) => {
  await layoutFixture(page, 'teacher')
  await page.goto('/teacher/ai-grading/1')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('作业提交 #42 · 评分详情')
  await expect(page.locator('.ai-detail-head .eyebrow')).toHaveText('评分记录 #1')
  await page.getByRole('tab', { name: '题目与评分标准' }).click()
  await expect(page.locator('.ai-prose-card .ai-prose')).toContainText('验证所有边界条件')
  await noOverflow(page)
  await capture(page, testInfo)
})

test('课程加载失败可重试恢复真实列表', async ({ page }) => {
  const options = { failed: true }
  await layoutFixture(page, 'teacher', options)
  await page.goto('/teacher/courses')
  await expect(page.getByRole('alert')).toContainText('课程暂时无法加载')
  options.failed = false
  await page.getByRole('button', { name: '重试', exact: true }).click()
  await expect(page.getByRole('button', { name: longTitle, exact: true })).toBeVisible()
  await expect(page.locator('.error-panel')).toHaveCount(0)
})

test('环境长列表滚动时不压缩重叠条目', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 1280, height: 800 })
  await layoutFixture(page, 'admin')
  await page.route('**/api/v1/environments/profiles/1', route => route.fulfill({ json: {
    id: 1, display_name: '环境 1', slug: 'env-1', status: 'active', versions: [],
    draft: { revision: 1, state: 'editing', python_version: '3.12', minimum_memory_mb: 256, python_packages: [], system_packages: [] },
  } }))
  await page.goto('/admin/environments')
  await expect(page.locator('.profile-row')).toHaveCount(12)
  const rows = await page.locator('.profile-row').evaluateAll(elements => elements.map(el => {
    const row = el.getBoundingClientRect()
    const content = el.querySelector('.profile-row-main').getBoundingClientRect()
    return { top: row.top, bottom: row.bottom, height: row.height, contentBottom: content.bottom }
  }))
  for (let i = 0; i < rows.length; i++) {
    expect(rows[i].height).toBeGreaterThanOrEqual(84)
    expect(rows[i].contentBottom).toBeLessThanOrEqual(rows[i].bottom)
    if (i) expect(rows[i].top).toBeGreaterThanOrEqual(rows[i - 1].bottom)
  }
  const panel = await page.locator('.profile-list').boundingBox()
  expect(panel.y + panel.height).toBeLessThanOrEqual(800)
  expect(panel.y + panel.height).toBeGreaterThanOrEqual(774)
  await page.evaluate(() => window.scrollTo(0, 400))
  await expect.poll(() => page.locator('.profile-list').evaluate(el => el.getBoundingClientRect().height)).toBeGreaterThan(650)
  await expect.poll(() => page.locator('.profile-list').evaluate(el => Math.abs(el.getBoundingClientRect().bottom - (window.innerHeight - 24)))).toBeLessThanOrEqual(2)
  await page.locator('.profile-row').last().scrollIntoViewIfNeeded()
  await expect(page.locator('.profile-row').last()).toBeInViewport()
  for (const [width, height] of [[1920, 1080], [1366, 768]]) {
    await page.setViewportSize({ width, height })
    await page.evaluate(() => window.scrollTo(0, 400))
    await expect.poll(() => page.locator('.profile-list').evaluate(el => Math.abs(el.getBoundingClientRect().bottom - (window.innerHeight - 24)))).toBeLessThanOrEqual(2)
    await noOverflow(page)
  }
  await noOverflow(page)
  await capture(page, testInfo)
})

test('短屏评分操作和考试配置栏保持在视口内', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 1366, height: 768 })
  await layoutFixture(page, 'teacher')
  await page.goto('/teacher/submissions/1')
  await expect(page.getByRole('button', { name: '仅发布本份', exact: true })).toBeInViewport()
  const scorePanel = await page.getByRole('complementary', { name: '教师评分' }).boundingBox()
  expect(scorePanel.y + scorePanel.height).toBeLessThanOrEqual(768)
  await capture(page, testInfo)
  await page.goto('/teacher/exams/1/edit')
  await expect(page.locator('.control-rail')).toBeVisible()
  const rail = await page.locator('.control-rail').boundingBox()
  expect(rail.y + rail.height).toBeLessThanOrEqual(768)
  const settings = page.getByRole('complementary', { name: '考试设置与发布检查' })
  expect(await settings.evaluate(el => { el.scrollTop = el.scrollHeight; return el.scrollTop > 0 })).toBe(true)
  await noOverflow(page)
})

test('考前说明和开始按钮在短屏内完整可见', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 1366, height: 768 })
  await layoutFixture(page, 'student')
  await page.route('**/api/v1/exams/1/session', route => route.fulfill({ json: {
    server_now: '2026-09-21T08:00:00Z',
    exam: { id: 1, title: '考前布局验收', duration_minutes: 30, student_status: 'ready', start_at: '2026-09-21T07:00:00Z', end_at: '2026-09-21T09:00:00Z' },
    submission: null, questions: [], saved_answers: [], visibility: {},
  } }))
  await page.goto('/student/exams/1')
  await expect(page.getByRole('heading', { name: '准备开始考试' })).toBeVisible()
  await expect(page.locator('.start-button')).toBeInViewport()
  await noOverflow(page)
  await capture(page, testInfo)
})

for (const [width, height] of [[1280, 800], [1920, 1080]]) {
  test(`系统日志滚动表头贴合容器顶边且遮住正文 ${width}`, async ({ page }, testInfo) => {
    await page.setViewportSize({ width, height })
    await layoutFixture(page, 'admin')
    await page.route('**/api/v1/admin/logs?*', route => route.fulfill({ json: {
      file: 'dai-api.log', file_size: 10240, total: 80,
      items: Array.from({ length: 80 }, (_, i) => ({
        ts: '2026-09-21T01:56:11Z', level: i % 2 ? 'ERROR' : 'INFO', logger: 'dai.main',
        message: `日志 ${i}: http_request`, exc: 'Traceback: example\n'.repeat(8),
      })),
    } }))
    await page.goto('/admin/logs')
    await expect(page.locator('.log-table tbody tr')).toHaveCount(80)
    const card = page.locator('.log-card')
    for (const scroll of [0, 100, 580]) {
      await card.evaluate((el, top) => { el.scrollTop = top }, scroll)
      await expect.poll(() => page.locator('.log-table th').first().evaluate(el => {
        const container = el.closest('.log-card')
        return Math.abs(el.getBoundingClientRect().top - container.getBoundingClientRect().top - container.clientTop)
      })).toBeLessThanOrEqual(1)
      const headersCoverContent = await page.locator('.log-table th').evaluateAll(headers => headers.every(el => {
        const r = el.getBoundingClientRect()
        return document.elementFromPoint(r.x + r.width / 2, r.y + 2) === el
      }))
      expect(headersCoverContent).toBe(true)
    }
    await noOverflow(page)
    await capture(page, testInfo)
  })
}

test('920px 以内侧栏使用抽屉，不堆叠在主内容上方', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 900, height: 800 })
  await layoutFixture(page, 'admin')
  await page.route('**/api/v1/admin/logs?*', route => route.fulfill({ json: {
    file: 'dai-api.log', file_size: 10240, total: 1,
    items: [{ ts: '2026-09-21T01:56:11Z', level: 'INFO', logger: 'dai.main', message: 'http_request' }],
  } }))
  await page.goto('/admin/logs')
  await expect(page.locator('.header .menu-btn')).toBeVisible()

  const shell = page.locator('.shell')
  const sidebar = await page.locator('.sidebar').boundingBox()
  expect(sidebar.x + sidebar.width).toBeLessThanOrEqual(1)
  const main = await page.locator('.main').boundingBox()
  expect(main.x).toBe(0)
  expect(main.width).toBeGreaterThan(880)
  const header = await page.locator('.header').boundingBox()
  expect(header.y).toBeLessThan(2)

  await page.locator('.header .menu-btn').click()
  await expect(shell).toHaveClass(/mobile-nav-open/)
  await expect(page.locator('.sidebar .nav-label').first()).toBeVisible()
  await expect(page.locator('.sidebar-close')).toBeVisible()
  await expect.poll(async () => (await page.locator('.sidebar').boundingBox()).x).toBeGreaterThanOrEqual(-1)

  await page.locator('.sidebar-close').click()
  await expect(shell).not.toHaveClass(/mobile-nav-open/)
  await page.locator('.header .menu-btn').click()
  await expect(shell).toHaveClass(/mobile-nav-open/)

  await page.locator('.sidebar .nav-item').first().click()
  await expect(shell).not.toHaveClass(/mobile-nav-open/)
  await noOverflow(page)
  await capture(page, testInfo)
})

test('日志级别菜单向下展开并支持选择、键盘和外部关闭', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 1280, height: 800 })
  await layoutFixture(page, 'admin')
  const levels = []
  await page.route('**/api/v1/admin/logs?*', route => {
    levels.push(new URL(route.request().url()).searchParams.get('level'))
    return route.fulfill({ json: { items: [], total: 0, file: 'dai-api.log', file_size: 0 } })
  })
  await page.goto('/admin/logs')
  const trigger = page.getByRole('button', { name: '日志级别', exact: true })
  const menu = page.getByRole('listbox', { name: '日志级别', exact: true })
  await trigger.click()
  await expect(menu).toBeVisible()
  const anchor = await trigger.boundingBox()
  const popup = await menu.boundingBox()
  expect(popup.y).toBeGreaterThanOrEqual(anchor.y + anchor.height)
  expect(popup.x).toBeCloseTo(anchor.x, 0)
  expect(popup.y + popup.height).toBeLessThan(800)
  await page.getByRole('option', { name: 'WARNING 及以上', exact: true }).click()
  await expect(trigger).toContainText('WARNING 及以上')
  await expect(trigger).toBeFocused()
  await expect(menu).toHaveCount(0)
  await expect.poll(() => levels.at(-1)).toBe('WARNING')
  await trigger.press('ArrowDown')
  await expect(page.getByRole('option', { name: 'WARNING 及以上', exact: true })).toBeFocused()
  await page.keyboard.press('Home')
  await page.keyboard.press('ArrowDown')
  await page.keyboard.press('Enter')
  await expect.poll(() => levels.at(-1)).toBe('ERROR')
  await trigger.click()
  await page.keyboard.press('Escape')
  await expect(menu).toHaveCount(0)
  await expect(trigger).toBeFocused()
  await trigger.click()
  await page.getByRole('heading', { name: '系统日志', exact: true }).click()
  await expect(menu).toHaveCount(0)
  await trigger.click()
  await page.keyboard.press('Tab')
  await expect(menu).toHaveCount(0)
  await trigger.click()
  await noOverflow(page)
  await capture(page, testInfo)
})

const selectRouteGroups = {
  admin: [
    ['/admin/users', 2], ['/admin/academics', 1], ['/admin/accounts', 3], ['/admin/environments', 0],
  ],
  student: [
    ['/student/assignments', 3], ['/student/feedback', 2], ['/student/courses', 0], ['/student/practice', 3], ['/student/experiments', 1],
  ],
}

test('桌面侧栏右上角箭头可收起并展开', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 1280, height: 800 })
  await layoutFixture(page, 'student')
  await page.goto('/student')
  const shell = page.locator('.shell')
  const close = page.locator('.sidebar-close')
  await expect(close).toBeVisible()

  const sidebar = await page.locator('.sidebar').boundingBox()
  const closeBox = await close.boundingBox()
  expect(closeBox.x).toBeGreaterThan(sidebar.x + sidebar.width / 2)
  expect(closeBox.y).toBeLessThan(sidebar.y + 60)
  await page.screenshot({ path: testInfo.outputPath('expanded-sidebar.png') })

  await close.click()
  await expect(shell).toHaveClass(/is-collapsed/)
  const collapsed = await page.locator('.sidebar').boundingBox()
  expect(collapsed.width).toBeLessThan(80)
  const collapsedClose = await close.boundingBox()
  expect(collapsedClose.x + collapsedClose.width).toBeLessThanOrEqual(collapsed.x + collapsed.width + 1)
  expect(Math.abs(
    (collapsedClose.x + collapsedClose.width / 2) - (collapsed.x + collapsed.width / 2),
  )).toBeLessThanOrEqual(1)
  await page.screenshot({ path: testInfo.outputPath('collapsed-sidebar.png') })

  await close.click()
  await expect(shell).not.toHaveClass(/is-collapsed/)
})

test('通知中心在平板宽度保持标题左对齐且卡片占满内容区', async ({ page }, testInfo) => {
  const notification = {
    id: 1, type: 'grading', title: 'AI 评分已完成',
    content: '你的考试编程题已评分：85.46 分', route: null,
    is_read: false, created_at: '2026-10-21T09:09:00Z',
  }
  await page.setViewportSize({ width: 900, height: 800 })
  await layoutFixture(page, 'student')
  await page.route('**/api/v1/notifications*', route => route.fulfill({
    json: { items: [notification], unread_count: 1, total: 1 },
  }))
  await page.goto('/student/notifications')
  await expect(page.getByRole('heading', { name: '通知中心' })).toBeVisible()

  const title = await page.locator('.notice-hero .ph-title').boundingBox()
  const actions = await page.locator('.hero-actions').boundingBox()
  expect(title.x).toBeLessThan(40)
  expect(title.x).toBeLessThan(actions.x)
  expect(actions.x + actions.width).toBeLessThanOrEqual(884)

  const card = await page.locator('.notice-card').boundingBox()
  const list = await page.locator('.notice-list-panel').boundingBox()
  expect(Math.abs(card.width - list.width)).toBeLessThanOrEqual(1)
  await noOverflow(page)
  await capture(page, testInfo)

  await page.setViewportSize({ width: 1280, height: 800 })
  await page.screenshot({ path: testInfo.outputPath('notifications-desktop.png') })
  await noOverflow(page)
})

test('练习作答页窄屏单列且结果区横跨整宽', async ({ page }) => {
  const practiceProblem = {
    id: 2,
    title: '两数之和',
    difficulty: 'easy',
    tags: [],
    prompt: '读入两个整数 a 和 b，计算并输出它们的和。\n\n输入格式：一行两个整数 a、b，用空格分隔。\n输出格式：一行一个整数，表示 a + b。',
    starter_code: 'def solve(data: str) -> str:\n    raise NotImplementedError',
    status: 'published',
    grading_mode: 'ai',
    time_limit_ms: 2000,
    distinct_solvers: 1,
    my_best_score: 100,
    latest_submission_id: null,
    grading_standard_updated: false,
  }
  await page.setViewportSize({ width: 900, height: 800 })
  await layoutFixture(page, 'student')
  await page.route('**/api/v1/practice/problems/2*', route => route.fulfill({ json: practiceProblem }))
  await page.goto('/student/practice/problems/2')
  await expect(page.getByRole('heading', { name: '两数之和' })).toBeVisible()

  const columnCount = () => page.locator('.problem-body').evaluate(
    el => getComputedStyle(el).gridTemplateColumns.split(' ').filter(Boolean).length,
  )
  await expect.poll(columnCount).toBe(1)
  const statement = await page.locator('.statement').boundingBox()
  const feedback = await page.locator('.feedback-wrap').boundingBox()
  expect(feedback.width).toBeGreaterThanOrEqual(statement.width - 1)
  expect(Math.abs(feedback.x - statement.x)).toBeLessThanOrEqual(1)

  await page.setViewportSize({ width: 1280, height: 800 })
  await expect.poll(columnCount).toBe(2)
  const body = await page.locator('.problem-body').boundingBox()
  const desktopFeedback = await page.locator('.feedback-wrap').boundingBox()
  expect(desktopFeedback.width).toBeGreaterThanOrEqual(body.width - 1)
})

// Teacher pages use native selects and status tabs. Native popups are rendered by the OS.
test('教师列表筛选可操作且不超出视口', async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 })
  await layoutFixture(page, 'teacher')
  for (const [path, labels] of Object.entries({
    courses: ['学期筛选', '排序'],
    assignments: ['课程筛选', '排序'],
    exams: ['考试类型筛选', '排序'],
    experiments: ['按状态筛选', '排序方式'],
    submissions: ['按实验筛选', '按课程筛选', '提交记录排序'],
    'submissions/unified': ['按教学班筛选', '按课程筛选', '按提交类型筛选', '按任务筛选', '排序'],
    'ai-grading': ['评分类型', '按课程筛选'],
  })) {
    await page.goto('/teacher/' + path)
    for (const label of labels) {
      const control = page.getByRole('combobox', { name: label, exact: true })
      await expect(control).toBeInViewport({ ratio: 1 })
      if (await control.isEnabled()) {
        await control.focus()
        await expect(control).toBeFocused()
        const choices = control.locator('option:enabled')
        if (await choices.count() > 1) {
          const value = await choices.last().evaluate(option => option.value)
          await control.selectOption(value)
          await expect(control).toHaveValue(value)
        }
      }
    }
    await noOverflow(page)
  }
})

for (const [role, routes] of Object.entries(selectRouteGroups)) {
  test(`${role} 端下拉栏逐页展开位置与视口边界`, async ({ page }) => {
    await page.setViewportSize({ width: 1366, height: 768 })
    await layoutFixture(page, role)
    for (const [path, expectedMinimum] of routes) {
      await test.step(path, async () => {
        await page.goto(path)
        const triggers = page.locator('.ds-select-trigger:visible:not(:disabled)')
        await expect.poll(() => triggers.count()).toBeGreaterThanOrEqual(expectedMinimum)
        expect(await page.locator('select:not(.ds-select-native)').count()).toBe(0)
        const count = await triggers.count()
        for (let index = 0; index < count; index += 1) {
          const current = triggers.nth(index)
          await current.click()
          const menu = page.locator('.ds-select-menu')
          await expect(menu).toBeVisible()
          const [anchor, popup] = await Promise.all([current.boundingBox(), menu.boundingBox()])
          expect(popup.x).toBeGreaterThanOrEqual(11)
          expect(popup.x + popup.width).toBeLessThanOrEqual(1355)
          expect(popup.y).toBeGreaterThanOrEqual(11)
          expect(popup.y + popup.height).toBeLessThanOrEqual(757)
          const canAlignLeft = anchor.x + popup.width <= 1355
          if (canAlignLeft) expect(Math.abs(popup.x - anchor.x)).toBeLessThanOrEqual(1)
          else expect(Math.abs((popup.x + popup.width) - 1354)).toBeLessThanOrEqual(1)
          const availableBelow = 768 - anchor.y - anchor.height - 12
          if (availableBelow >= Math.min(popup.height + 6, 180)) {
            expect(popup.y).toBeGreaterThanOrEqual(anchor.y + anchor.height)
          }
          await page.keyboard.press('Escape')
          await expect(menu).toHaveCount(0)
          await expect(current).toBeFocused()
        }
        await noOverflow(page)
      })
    }
  })
}
