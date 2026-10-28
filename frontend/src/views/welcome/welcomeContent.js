export const heroContent = {
  eyebrow: 'DAI · 人工智能基础实验平台',
  title: '课程、实验与评价，',
  titleAccent: '连成一条学习路径。',
  description: '面向人工智能与Python课程，把章节学习、Notebook实验、作业考试和教学管理放进同一个工作空间。',
  primaryAction: '进入平台',
  secondaryAction: '看看如何学习',
}

export const heroFeatures = [
  { n: '01', title: '课程学习', description: '章节与课时清晰串联' },
  { n: '02', title: '在线实验', description: '代码、结果与报告同屏' },
  { n: '03', title: '作业考试', description: '提交、判题与反馈闭环' },
  { n: '04', title: '教学管理', description: '课程、班级与评分协同' },
]

export const navLinks = [
  { id: 'capabilities', label: '平台能力' },
  { id: 'learning-loop', label: '学习路径' },
  { id: 'roles', label: '角色入口' },
]

export const capabilities = [
  {
    id: 'course', title: '课程详情', label: '学生学习空间',
    summary: '围绕一门课程组织完整学习内容，从章节路径自然进入课时、实验、作业与考试。',
    points: ['章节路径与学习状态清晰呈现', '课程任务统一归档', '待办、反馈与公告集中查看'],
  },
  {
    id: 'notebook', title: 'Notebook实验', label: '在线实验环境',
    summary: '实验说明、代码、运行结果与实验报告按单元组织，学习过程和成果保存在一起。',
    points: ['浏览器内编写并运行Python', '保存运行结果与实验报告', '提交后进入判题和评分流程'],
  },
  {
    id: 'teacher', title: '教师工作台', label: '教学工作空间',
    summary: '把需要教师判断的事项放在前面，同时保留课程运行概况和最近提交记录。',
    points: ['集中处理待评分与AI评分复核', '查看课程、学生和提交概况', '从最近提交进入评分详情'],
  },
  {
    id: 'management', title: '课程管理', label: '教师课程管理',
    summary: '维护课程、章节与课时，并查看教学班、学生人数和课程发布状态。',
    points: ['按状态、学期和关键词筛选', '统一管理章节与教学安排', '课程设置与成绩管理自然衔接'],
  },
]

export const learningSteps = [
  { n: '01', title: '进入课程', desc: '查看章节、课时与课程安排。' },
  { n: '02', title: '学习与实践', desc: '阅读课时内容，完成Notebook实验。' },
  { n: '03', title: '提交成果', desc: '提交代码、实验报告或作业考试。' },
  { n: '04', title: '判题与评分', desc: '查看测试结果、评分与教师复核。' },
  { n: '05', title: '查看反馈', desc: '根据成绩与评语继续改进。' },
]

export const roles = [
  {
    id: 'student', icon: 'user', title: '学生', subtitle: '学习与实验',
    desc: '进入课程、完成实验与作业考试，查看自己的学习进度和成绩反馈。',
    highlights: ['课程与课时', 'Notebook实验', '练习与成绩'],
    tasks: ['继续机器学习入门课时', '完成Notebook动手实验', '查看作业成绩与教师反馈'],
  },
  {
    id: 'teacher', icon: 'course', title: '教师', subtitle: '教学与评分',
    desc: '维护课程和教学任务，处理提交、评分复核以及班级学习情况。',
    highlights: ['课程与班级', '提交与评分', '成绩统计'],
    tasks: ['复核待确认的AI评分', '发布下一章学习任务', '查看教学班学习概况'],
  },
  {
    id: 'admin', icon: 'settings', title: '管理员', subtitle: '平台与运行',
    desc: '维护用户、权限和实验运行环境，保障平台服务与教学秩序。',
    highlights: ['用户与权限', '运行环境', '系统日志'],
    tasks: ['检查实验运行环境', '维护教学班成员权限', '查看平台系统日志'],
  },
]

export const finalCta = {
  title: '准备开始下一次学习？',
  description: '使用平台账号，继续你的课程、实验或教学工作。',
  action: '登录平台',
}
