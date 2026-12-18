import { describe, expect, it } from 'vitest'
import {
  normalizeProgress, progressDisplay, pendingSummary, normalizeRosterRow, normalizeRosterResponse,
  filterRosterRows, buildRosterCsv, rosterFilename, triggerBlobDownload, rosterGroupLabel,
} from '../assignmentProgress.js'

const AS_OF = '2026-12-17T10:00:00Z'

describe('作业进度归一化（C01 真实进度与异常文案）', () => {
  it('读取后端新 progress 字段（含 abnormal 交叉计数）', () => {
    const p = normalizeProgress({ progress: { eligible: 60, completed: 34, partial: 6, not_started: 20, abnormal: 2, as_of: AS_OF, available: true, question_count: 3, roster_basis: 'live' } })
    expect(p).toMatchObject({ status: 'loaded', eligible: 60, completed: 34, partial: 6, notStarted: 20, anomaly: 2, asOf: AS_OF, questionCount: 3, rosterBasis: 'live' })
  })

  it('兼容旧 submitted_count/student_count，不把旧结构当失败', () => {
    const p = normalizeProgress({ submitted_count: 51, student_count: 60 })
    expect(p).toMatchObject({ status: 'loaded', eligible: 60, completed: 51, notStarted: 9, legacy: true })
  })

  it('缺失、显式不可用或报错时给出可重试的失败态而非永久占位', () => {
    expect(normalizeProgress({}).status).toBe('error')
    expect(normalizeProgress({ progress: { available: false, error: '统计服务超时' } })).toMatchObject({ status: 'error', message: '统计服务超时' })
    expect(normalizeProgress({ progress: { eligible: 'x', completed: 1 } }).status).toBe('error')
    expect(normalizeProgress({ progress: null }).message).toBe('加载失败，重试')
  })

  it('草稿/待安排/未分配学生/真实 0/失败各自有不同显示', () => {
    expect(progressDisplay({ status: 'draft' })).toMatchObject({ kind: 'not_published', text: '未发布', clickable: false })
    expect(progressDisplay({ status: 'published', offering_id: null }).text).toBe('待安排')
    const zeroScope = progressDisplay({ status: 'published', offering_id: 5, progress: { eligible: 0, completed: 0, partial: 0, not_started: 0, abnormal: 0, as_of: AS_OF } })
    expect(zeroScope).toMatchObject({ kind: 'no_scope', text: '未分配学生', clickable: true })
    const zeroSubmitted = progressDisplay({ status: 'published', offering_id: 5, progress: { eligible: 60, completed: 0, partial: 0, not_started: 60, abnormal: 0, as_of: AS_OF } })
    expect(zeroSubmitted).toMatchObject({ kind: 'loaded', text: '0 / 60 人', percent: 0, clickable: true })
    expect(progressDisplay({ status: 'published', offering_id: 5 }).text).toBe('加载失败，重试')
  })

  it('待处理摘要区分未交、部分提交、待复核、异常与已处理', () => {
    expect(pendingSummary({ status: 'draft' })).toBe('发布前检查')
    expect(pendingSummary({ status: 'published', offering_id: null })).toBe('待安排')
    expect(pendingSummary({ status: 'published', offering_id: 5, progress: { eligible: 60, completed: 34, partial: 6, not_started: 20, abnormal: 2 } })).toBe('20 人未交')
    expect(pendingSummary({ status: 'published', offering_id: 5, progress: { eligible: 10, completed: 5, partial: 3, not_started: 2, abnormal: 0 } })).toBe('2 人未交')
    expect(pendingSummary({ status: 'published', offering_id: 5, progress: { eligible: 10, completed: 7, partial: 3, not_started: 0, abnormal: 0 } })).toBe('3 人部分提交')
    expect(pendingSummary({ status: 'published', offering_id: 5, progress: { eligible: 10, completed: 7, partial: 0, not_started: 0, abnormal: 3 } })).toBe('3 人判题异常')
    expect(pendingSummary({ status: 'published', offering_id: 5, progress: { eligible: 10, completed: 10, partial: 0, not_started: 0, abnormal: 0 } })).toBe('已处理')
    expect(pendingSummary({ status: 'published', offering_id: 5, progress: { eligible: 10, completed: 7, partial: 3, not_started: 0, abnormal: 0, pending_review: 2 } })).toContain('2 份待复核')
    expect(pendingSummary({ status: 'published', offering_id: 5 })).toBe('进度不可用')
  })
})

describe('C06 名单行归一化、分组与导出', () => {
  const apiRow = {
    student_id: 101, username: 'u101', real_name: '周子涵', student_no: '2462160102', status: 'partial',
    submitted_count: 1, question_count: 3,
    missing_questions: [{ question_id: 9, question_index: 2, title: '二分查找' }],
    abnormal: true, abnormal_count: 1,
    abnormal_questions: [{ question_id: 8, question_index: 1, title: '去重', submission_id: 5, status: 'grading_error', grading_status: 'system_error' }],
    last_submission_at: '2026-12-16T09:30:00Z', in_current_roster: true,
  }

  it('兼容后端真实字段：状态、已交题数、缺题标题、最后提交与异常交叉标记', () => {
    const row = normalizeRosterRow(apiRow, 0)
    expect(row).toMatchObject({
      studentId: 101, name: '周子涵', studentNo: '2462160102', group: 'partial',
      completedCount: 1, totalQuestions: 3, missing: ['二分查找'], abnormal: true, abnormalCount: 1,
      lastSubmissionAt: '2026-12-16T09:30:00Z',
    })
    expect(row.abnormalQuestions).toEqual(['去重'])
    expect(rosterGroupLabel(row.group)).toBe('部分提交')
  })

  it('异常是交叉标记：不覆盖已交齐/部分提交状态，但在异常分组可筛出', () => {
    const row = normalizeRosterRow({ ...apiRow, status: 'completed', submitted_count: 3 })
    expect(row.group).toBe('completed')
    expect(row.abnormal).toBe(true)
    const rows = [row, normalizeRosterRow({ ...apiRow, student_id: 102, student_no: '2462160103', status: 'not_started', submitted_count: 0, abnormal: false })]
    expect(filterRosterRows(rows, { group: 'completed' }).map((r) => r.studentId)).toEqual([101])
    expect(filterRosterRows(rows, { group: 'anomaly' }).map((r) => r.studentId)).toEqual([101])
    expect(filterRosterRows(rows, { group: 'not_started' }).map((r) => r.studentId)).toEqual([102])
    expect(filterRosterRows(rows, { group: 'all', q: '2462160102' })).toHaveLength(1)
  })

  it('整班汇总与分页字段从响应根和 summary 读取，分母不受当前筛选行影响', () => {
    const res = normalizeRosterResponse({
      group: 'not_started', page: 2, page_size: 10, total: 20, as_of: AS_OF,
      summary: { eligible: 60, completed: 34, partial: 6, not_started: 20, abnormal: 2, as_of: AS_OF, available: true },
      items: [apiRow, { ...apiRow, student_id: 102, real_name: '王雨桐', status: 'not_started', abnormal: false }],
    }, { page: 2, page_size: 10 })
    expect(res).toMatchObject({ page: 2, pageSize: 10, total: 20, asOf: AS_OF, hasServerPaging: true })
    expect(res.summary).toMatchObject({ eligible: 60, completed: 34, partial: 6, not_started: 20, anomaly: 2 })
    expect(res.items).toHaveLength(2)
  })

  it('CSV 带 BOM、转义逗号/引号/换行并按教学时区格式化最后提交', () => {
    const row = normalizeRosterRow({ ...apiRow, real_name: '周,子"涵' })
    const csv = buildRosterCsv([row])
    expect(csv.startsWith('\uFEFF')).toBe(true)
    expect(csv).toContain('"周,子""涵"')
    expect(csv).toContain('1/3')
    expect(csv).toContain('二分查找')
    expect(csv).toContain('部分提交')
    // 09:30Z → Asia/Shanghai 17:30
    expect(csv).toContain('2026-12-16 17:30')
    const filename = rosterFilename({ title: '列表/练习:1' }, 'not_started')
    expect(filename).toBe('列表_练习_1-未交名单.csv')
  })

  it('triggerBlobDownload 使用 Blob URL 与 <a download> 触发真实下载', () => {
    const originals = { create: URL.createObjectURL, revoke: URL.revokeObjectURL, click: HTMLAnchorElement.prototype.click }
    URL.createObjectURL = () => 'blob:mock'
    URL.revokeObjectURL = () => {}
    let clicked = null
    HTMLAnchorElement.prototype.click = function click() { clicked = { href: this.href, download: this.download } }
    try {
      triggerBlobDownload(new Blob(['a,b'], { type: 'text/csv' }), '名单.csv')
      expect(clicked).toEqual({ href: 'blob:mock', download: '名单.csv' })
    } finally {
      URL.createObjectURL = originals.create
      URL.revokeObjectURL = originals.revoke
      HTMLAnchorElement.prototype.click = originals.click
    }
  })
})
