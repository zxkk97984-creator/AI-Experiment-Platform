import { describe, expect, it } from 'vitest'
import { sanitizeHtml } from '../sanitize.js'

function parse(html) {
  const template = document.createElement('template')
  template.innerHTML = html
  return template.content
}

describe('sanitizeHtml', () => {
  it('移除脚本与事件属性，保留允许的排版标签', () => {
    const html = sanitizeHtml('<p onclick="alert(1)">正文<script>alert(2)</script><strong>重点</strong></p>')
    expect(html).not.toContain('script')
    expect(html).not.toContain('onclick')
    expect(html).toContain('<strong>重点</strong>')
  })

  it('拒绝 javascript: 链接', () => {
    const html = sanitizeHtml('<a href="javascript:alert(1)">点我</a>')
    expect(html).not.toContain('javascript:')
  })

  it('target=_blank 的链接强制补 rel=noopener noreferrer', () => {
    const html = sanitizeHtml('<a href="https://example.com" target="_blank">外链</a>')
    const link = parse(html).querySelector('a')
    expect(link.getAttribute('target')).toBe('_blank')
    expect(link.getAttribute('rel')).toBe('noopener noreferrer')
  })

  it('保留原有 rel 并补充 noopener/noreferrer', () => {
    const html = sanitizeHtml('<a href="https://example.com" target="_blank" rel="nofollow">外链</a>')
    const link = parse(html).querySelector('a')
    expect(link.getAttribute('rel').split(/\s+/)).toEqual(['nofollow', 'noopener', 'noreferrer'])
  })

  it('普通链接不添加 target 或 rel', () => {
    const html = sanitizeHtml('<a href="https://example.com">普通链接</a>')
    const link = parse(html).querySelector('a')
    expect(link.hasAttribute('target')).toBe(false)
    expect(link.hasAttribute('rel')).toBe(false)
  })

  it('非字符串输入返回空串', () => {
    expect(sanitizeHtml(null)).toBe('')
    expect(sanitizeHtml(undefined)).toBe('')
    expect(sanitizeHtml(123)).toBe('')
  })
})
