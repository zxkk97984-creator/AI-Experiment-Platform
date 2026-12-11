import { test, expect } from '@playwright/test'
import { layoutFixture, notebook } from './fixtures/layout.js'
import { defaultConfig } from '../src/components/labs/labHelpers.js'

const required = { id: 'required', title: '数据读取', required: true, state: 'program_passed', status: 'passed', checks: [], cell_ids: ['intro', 'code'] }
const optional = { id: 'bonus', title: '拓展分析', required: false, state: 'program_passed', status: 'passed', checks: [], cell_ids: [] }
const assessment = { id: 2, version: 1, config: defaultConfig('notebook') }

test('学生 Notebook 入口提交分关实验并查看加分明细', async ({ page }) => {
  await layoutFixture(page, 'student')
  const submitted = []
  await page.route('**/api/v1/**', async route => {
    const path = new URL(route.request().url()).pathname.replace('/api/v1', '')
    const respond = json => route.fulfill({ json })
    if (path === '/experiments/records/99') return respond({ ...notebook, lab_enabled: true, progression_enabled: true })
    if (path === '/experiments/records/99/executions/active') return respond({ execution: null })
    if (path === '/labs/records/99/progression') return respond({ enabled: true, can_submit: true, can_edit: true, can_execute: true, kernel_state: 'ready', record_revision: 1, progression_revision: 5, stages: [required, optional] })
    if (path === '/experiments/records/99/submit') {
      submitted.push(route.request().postDataJSON())
      return respond({ id: 21, attempt_number: 1, submitted_at: '2026-12-08T09:00:00Z' })
    }
    if (path === '/labs/records/99/overview') return respond({
      enabled: true, assessment, attempts_used: submitted.length, max_submissions: 3, runs: [], artifacts: [],
      submissions: submitted.length ? [{ id: 21, attempt_number: 1, score: 100 }] : [],
    })
    if (path === '/labs/submissions/21') return respond({ enabled: true, history: [], grade: {
      total: 100, source: 'auto', breakdown: { required_score: 95, bonus_score: 8, max_bonus: 10, total_before_cap: 103, cap_applied: true,
        bonus_items: [{ criterion_id: 'bonus', name: '拓展分析', score: 8, max_score: 10 }] },
    } })
    return route.fallback()
  })
  await page.goto('/student/experiments/3')
  const stage = page.getByRole('region', { name: '分关学习', exact: true })
  await expect(stage.getByRole('checkbox')).toBeChecked()
  await stage.getByRole('button', { name: '提交实验', exact: true }).click()
  await expect.poll(() => submitted.length).toBe(1)
  expect(submitted[0]).toMatchObject({ expected_record_revision: 1, optional_stage_ids: ['bonus'] })
  await expect(page.getByRole('button', { name: '保存并正式提交' })).toHaveCount(0)
  await page.getByRole('button', { name: /第 1 次.*100 分/ }).click()
  await expect(page.getByRole('region', { name: '分关成绩明细' })).toContainText('最终成绩按 100 分封顶')
})

test('教师提交详情入口可放行并撤销，使用最新版本', async ({ page }) => {
  await layoutFixture(page, 'teacher')
  const decisions = []
  await page.route('**/api/v1/**', async route => {
    const path = new URL(route.request().url()).pathname.replace('/api/v1', '')
    const respond = json => route.fulfill({ json })
    if (path === '/experiments/submissions/21') return respond({
      id: 21, record_id: 99, lab_enabled: true, attempt_number: 1, student_name: '测试同学', entry_name: 'Notebook 实验', cells_snapshot: {},
    })
    if (path === '/labs/submissions/21') return respond({ enabled: true, assessment, history: [] })
    if (path === '/labs/records/99/progression') return respond({
      enabled: true, record_revision: 2, progression_revision: 7 + decisions.length,
      stages: [{ ...required, state: decisions.length === 1 ? 'teacher_confirmed' : 'available' }],
    })
    if (path === '/labs/records/99/stages/required/decisions') {
      decisions.push(route.request().postDataJSON())
      return respond({ id: decisions.length })
    }
    return route.fallback()
  })
  await page.goto('/teacher/submissions/21')
  const panel = page.getByRole('region', { name: '教师分关进度' })
  await panel.getByRole('button', { name: '确认通过' }).click()
  let dialog = page.getByRole('dialog', { name: '教师关卡决定' })
  await dialog.getByRole('textbox', { name: '原因' }).fill('检查过测试报告。')
  await dialog.getByRole('button', { name: '确认通过' }).click()
  await panel.getByRole('button', { name: '撤销确认' }).click()
  dialog = page.getByRole('dialog', { name: '教师关卡决定' })
  await dialog.getByRole('textbox', { name: '原因' }).fill('重新检查后撤销。')
  await dialog.getByRole('button', { name: '撤销确认' }).click()
  await expect(panel.getByRole('button', { name: '确认通过' })).toBeVisible()
  expect(decisions).toMatchObject([
    { action: 'confirm', expected_record_revision: 2, expected_progression_revision: 7 },
    { action: 'revoke', expected_record_revision: 2, expected_progression_revision: 8 },
  ])
  expect(decisions[0].client_request_id).not.toBe(decisions[1].client_request_id)
})
