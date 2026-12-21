import { test, expect } from '@playwright/test'
import { layoutFixture } from './fixtures/layout.js'

async function expectNoPageScroll(page) {
  const widths = await page.evaluate(() => [document.documentElement.scrollWidth, document.documentElement.clientWidth])
  expect(widths[0]).toBeLessThanOrEqual(widths[1] + 1)
}

for (const width of [390, 683, 1024, 1440]) {
  test(`E08 question 5 and B06 settings remain operable at ${width}px`, async ({page}) => {
    await page.setViewportSize({width, height: width === 683 ? 384 : 844})
    await layoutFixture(page, 'teacher')
    const questions = Array.from({length: 5}, (_, i) => ({id: i + 1, order_index: i,
      question_type: i % 2 ? 'single_choice' : 'short_answer', points: 4, prompt: '这是要在窄屏下完整操作和定位的一道测试题' + i}))
    await page.route('**/api/v1/exams/1/grades/19', route => route.fulfill({json: {
      exam: {title: '验收考试'}, student: {name: '合成学生', number: 'TEST'},
      submission: {status: 'graded', score: 0}, analysis: {question_count: 5, correct_count: 0},
      questions, answers: questions.map(q => ({...q, question_id: q.id, score: 0})),
    }}))
    await page.goto('/teacher/exams/1/grades/19')
    const jump = page.locator('.nav-question')
    await expect(jump).toHaveCount(5)
    await expectNoPageScroll(page)
    for (const btn of await jump.all()) {
      const box = await btn.boundingBox()
      expect(box.x).toBeGreaterThanOrEqual(0)
      expect(box.x + box.width).toBeLessThanOrEqual(width + 1)
    }
    const fifth = jump.filter({has: page.getByText('05', {exact: true})})
    await fifth.click()
    await expect(fifth).toHaveAttribute('aria-current','true')
    await expect(page.locator('#exam-question-5')).toBeInViewport()
    await page.goto('/teacher/courses/1/manage?tab=settings')
    const form = page.locator('#course-settings-form')
    await expect(form).toBeVisible()
    await expectNoPageScroll(page)
    const formBox = await form.boundingBox()
    expect(formBox.x + formBox.width).toBeLessThanOrEqual(width + 1)
    await expect(form.locator('input').first()).toBeEnabled()
  })
}

for (const empty of [false,true]) {
  test(`B02 Escape returns focus to invoking control (empty=${empty})`, async ({page}) => {
    await layoutFixture(page, 'teacher', {empty})
    await page.goto('/teacher/courses')
    const candidates = page.getByRole('button', {name:'创建课程',exact: true})
    await expect(candidates).toHaveCount(empty ? 2 : 1)
    const opener = empty ? candidates.last() : candidates.first()
    await opener.focus()
    await page.keyboard.press('Enter')
    const dialog = page.getByRole('dialog')
    await expect(dialog).toBeVisible()
    await expect(dialog.locator('input').first()).toBeFocused()
    await page.keyboard.press('Escape')
    await expect(dialog).toHaveCount(0)
    await expect(opener).toBeFocused()
  })
}

test('A01 opens all 13 scoped reviews; returning to item 13 keeps page and focus', async ({page}) => {
  await layoutFixture(page, 'teacher')
  const groups = [[21, 'assignment', 7], [33, 'exam', 6]].map(([id, kind, count]) => ({
    id, kind:'ai_review', task_type:kind, offering_id:1, course_id:1, status:'review_required',
    count, total:count, title:'待复核分组', route:'/teacher/ai-grading?kind='+kind+'&entry_id='+id,
  }))
  await page.route(url => url.pathname === '/api/v1/dashboard/teacher', r => {
    const scoped = new URL(r.request().url()).searchParams.get('offering_id') === '1'
    return r.fulfill({json:{
      work_items: scoped ? groups : [],
      pending_breakdown: scoped ? [
        { key: 'assignment_ai_review', count: 7 }, { key: 'exam_ai_review', count: 6 },
      ] : [],
    }})
  })
  const ids = Array.from({length:13},(_,i)=>i+1)
  const record = id => ({id, submission_id:id, student_name:'合成学生'+id, kind:'assignment', status:'review_required', question_title:'题目'+id})
  await page.route(url=>url.pathname==='/api/v1/ai-grading/grades', r=>{
    const q = new URL(r.request().url()).searchParams
    const scopeCorrect = q.get('offering_id') === '1' && !q.has('kind') && !q.has('entry_id')
    const records = scopeCorrect && q.get('status')!=='completed' ? ids : []
    const size=Number(q.get('page_size')), start=(Number(q.get('page'))-1)*size
    return r.fulfill({json:{items:records.slice(start,start+size).map(record),total:records.length}})
  })
  await page.route('**/api/v1/ai-grading/grades/13',r=>r.fulfill({json:{...record(13),mode:'active',deterministic_details:{groups:[]}}}))
  await page.goto('/teacher?offering_id=1')
  const entry=page.getByTestId('offering-review-queue')
  await expect(entry).toContainText('13')
  await entry.click()
  await expect(page).toHaveURL(/\/teacher\/ai-grading\?/)
  const rows=page.locator('tr[data-grade-id]')
  await expect(rows).toHaveCount(10)
  const one=await rows.evaluateAll(a=>a.map(x=>x.dataset.gradeId))
  await page.getByRole('button',{name:'下一页'}).click()
  await expect(rows).toHaveCount(3)
  const two=await rows.evaluateAll(a=>a.map(x=>x.dataset.gradeId))
  expect(new Set([...one,...two]).size).toBe(13)
  const last=page.locator('tr[data-grade-id="13"] .ai-row-action')
  await last.click()
  await expect(page).toHaveURL(/\/teacher\/ai-grading\/13\?/)
  await page.locator('.ai-back-link').click()
  await expect(rows).toHaveCount(3)
  await expect(last).toBeFocused()
})
