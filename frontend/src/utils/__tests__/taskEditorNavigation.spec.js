import { describe, expect, it } from 'vitest'
import { buildExamListReturnQuery, extractExamListQuery, taskEditorReturn } from '../taskEditorNavigation.js'

describe('task editor return navigation', () => {
  it.each(['https://example.com', '/teacher/exams', ['materials'], undefined])('ignores arbitrary return sources for admin exams: %j', from => {
    expect(taskEditorReturn({ role: 'admin', kind: 'exam', query: { from, return_to: 'https://example.com' } })).toEqual({
      destination: '/admin/exams', label: '返回考试列表',
    })
  })

  it.each(['https://example.com', '/teacher/assignments', ['materials'], undefined])('keeps offerings default for admin assignments: %j', from => {
    expect(taskEditorReturn({ role: 'admin', kind: 'assignment', query: { from, return_to: 'https://example.com' } })).toEqual({
      destination: '/admin/offerings', label: '返回授课安排',
    })
  })

  it.each(['-1', '0', '1.5', '1e3', '9007199254740992', ['101'], '/admin/users'])('does not carry invalid query identifiers: %j', id => {
    expect(taskEditorReturn({ role: 'admin', kind: 'assignment', query: { from: 'materials', course_id: id, offering_id: id } }).destination).toEqual({
      path: '/admin/materials', query: {},
    })
  })

  it('fills only absent valid task identifiers from the query context', () => {
    expect(taskEditorReturn({ role: 'admin', kind: 'exam', task: { course_id: 101 }, query: {
      from: 'materials', course_id: '1', offering_id: '109',
    } }).destination).toEqual({ path: '/admin/materials', query: { course_id: '101', offering_id: '109' } })
  })

  it('preserves admin and teacher exam list filters and pagination when returning from exams', () => {
    const encoded = buildExamListReturnQuery({
      tab: 'upcoming', kind: 'final', sort: 'title_asc', q: '期末', page: '2', size: '20', offering_id: '184', scope: 'all',
    })
    expect(encoded).toEqual({
      from: 'exams',
      return_tab: 'upcoming',
      return_kind: 'final',
      return_sort: 'title_asc',
      return_q: '期末',
      return_page: '2',
      return_size: '20',
      return_offering_id: '184',
      return_scope: 'all',
    })
    expect(extractExamListQuery(encoded)).toEqual({
      tab: 'upcoming', kind: 'final', sort: 'title_asc', q: '期末', page: '2', size: '20', offering_id: '184', scope: 'all',
    })
    expect(taskEditorReturn({ role: 'admin', kind: 'exam', query: encoded })).toEqual({
      destination: {
        path: '/admin/exams',
        query: { tab: 'upcoming', kind: 'final', sort: 'title_asc', q: '期末', page: '2', size: '20', offering_id: '184', scope: 'all' },
      },
      label: '返回考试列表',
    })
    expect(taskEditorReturn({ role: 'teacher', kind: 'exam', query: { from: 'exams', return_tab: 'draft', return_page: '3', offering_id: '184' } })).toEqual({
      destination: {
        path: '/teacher/exams',
        query: { tab: 'draft', page: '3', offering_id: '184' },
      },
      label: '返回考试列表',
    })
  })

  it('returns to offerings when explicitly opened from offerings or historyBack', () => {
    expect(taskEditorReturn({ role: 'admin', kind: 'exam', query: { from: 'offerings' } })).toEqual({
      destination: '/admin/offerings', label: '返回授课安排',
    })
    expect(taskEditorReturn({ role: 'admin', kind: 'exam', query: { from: 'offering', offering_id: '184' } })).toEqual({
      destination: '/admin/offerings/184', label: '返回教学班',
    })
    expect(taskEditorReturn({ role: 'admin', kind: 'exam', query: {}, historyBack: '/admin/offerings?status=active&page=2' })).toEqual({
      destination: { path: '/admin/offerings', query: { status: 'active', page: '2' } }, label: '返回授课安排',
    })
    expect(taskEditorReturn({ role: 'admin', kind: 'exam', query: {}, historyBack: '/admin/exams?tab=ended&page=2' })).toEqual({
      destination: { path: '/admin/exams', query: { tab: 'ended', page: '2' } }, label: '返回考试列表',
    })
    expect(taskEditorReturn({ role: 'admin', kind: 'exam', query: {}, historyBack: '//evil.example/admin/exams' })).toEqual({
      destination: '/admin/exams', label: '返回考试列表',
    })
    expect(taskEditorReturn({ role: 'admin', kind: 'exam', query: {}, historyBack: '/teacher/exams?tab=draft' })).toEqual({
      destination: '/admin/exams', label: '返回考试列表',
    })
  })
})
