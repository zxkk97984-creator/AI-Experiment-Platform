// 与成绩册保持两位小数精度（59.99 不误显示为 60.0），整数仍保留一位。
const submissionScoreFormat = new Intl.NumberFormat('zh-CN', {
  useGrouping: false, minimumFractionDigits: 1, maximumFractionDigits: 2,
})

export function formatSubmissionScore(value) {
  if (value == null || String(value).trim() === '' || !Number.isFinite(Number(value))) return '—'
  return submissionScoreFormat.format(Number(value))
}
