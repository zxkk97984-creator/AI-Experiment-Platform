// 课程封面地址工具：优先后端下发的短时签名 URL；公开封面可回退到无签名地址
//
// - `cover_url`：课程读取接口为受管 key 签发的短时地址（含 expires+sig），
//   私密/草稿/归档课程必须使用它，否则媒体端点返回 404；
// - `covers/` 开头且无 cover_url：公开已发布课程的无签名地址；
// - 其他值：历史 http(s)/协议相对/根路径 URL 或未识别相对路径，原样返回，
//   由图片加载失败回退占位图兜底。

export function getCourseCoverUrl(course) {
  const cover = course?.cover
  if (!cover) return ''
  if (course?.cover_url) return course.cover_url
  if (!cover.startsWith('covers/')) return cover
  return `/api/v1/media/course-covers/${encodeURIComponent(course.id)}?v=${encodeURIComponent(cover)}`
}
