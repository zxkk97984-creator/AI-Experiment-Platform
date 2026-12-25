/**
 * 统一 Markdown 安全渲染工具（S02 / T11）。
 * 与教师端 QuestionPreviewDialog / QeMarkdownEditor / LessonView 共用相同的
 * marked（GFM） + DOMPurify（sanitizeHtml）管线，保证跨端渲染一致且阻断 XSS。
 */
import { marked } from 'marked'
import { sanitizeHtml } from './sanitize.js'

const MARKDOWN_OPTIONS = Object.freeze({
  async: false,
  gfm: true,
})

/**
 * 将 Markdown 原文渲染为经过 DOMPurify 清洗的安全 HTML。
 * 空值或非字符串安全返回空字符串，绝不抛出异常。
 */
export function renderMarkdown(source) {
  if (source == null || typeof source !== 'string') return ''
  const normalized = source.replace(/\r\n?/g, '\n')
  if (!normalized.trim()) return ''
  const raw = marked.parse(normalized, MARKDOWN_OPTIONS)
  return sanitizeHtml(typeof raw === 'string' ? raw : '')
}
