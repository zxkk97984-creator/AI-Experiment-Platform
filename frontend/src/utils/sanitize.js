/**
 * HTML 安全清洗 — 基于 DOMPurify
 * 用于 v-html 前的 XSS 防护
 */
import DOMPurify from 'dompurify'

// 新窗口链接必须带 rel，防止被打开的页面通过 window.opener 反向控制当前页。
DOMPurify.addHook('afterSanitizeAttributes', (node) => {
  if (node.tagName === 'A' && node.getAttribute('target') === '_blank') {
    const tokens = new Set((node.getAttribute('rel') || '').split(/\s+/).filter(Boolean))
    tokens.add('noopener')
    tokens.add('noreferrer')
    node.setAttribute('rel', [...tokens].join(' '))
  }
})

export function sanitizeHtml(html) {
  if (!html || typeof html !== 'string') return ''
  return DOMPurify.sanitize(html, {
    ALLOWED_TAGS: ['b', 'i', 'em', 'strong', 'a', 'p', 'br', 'ul', 'ol', 'li',
      'code', 'pre', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6',
      'table', 'thead', 'tbody', 'tr', 'td', 'th',
      'span', 'div', 'img', 'blockquote', 'hr', 'sup', 'sub', 'del'],
    ALLOWED_ATTR: ['href', 'src', 'alt', 'title', 'class', 'id', 'target', 'rel'],
  })
}
