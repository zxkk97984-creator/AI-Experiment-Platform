// Verified against AD39, AD43, AD45, AD47, AD81 PNGs.
// AD29/AD30/AD37/AD40/AD50 keep a left sidebar on desktop.
export const ADMIN_FULL_WIDTH_ROUTES = new Set([
  'AdminGradeDetail',
  'AdminExperimentSubmissionDetail',
  'AdminJudgeSubmissionDetail',
  'AdminAIGradingDetail',
])

export const ADMIN_PRIMARY_LINKS = [
  { key: 'overview', to: '/admin', label: '管理概览' },
  { key: 'users', to: '/admin/users', label: '用户与账号' },
  { key: 'academics', to: '/admin/academics', label: '教务管理' },
  { key: 'courses', to: '/admin/courses', label: '课程与考试' },
  { key: 'submissions', to: '/admin/submissions/unified', label: '提交与评分' },
]

export const ADMIN_PRACTICE_DROPDOWN = [
  {
    key: 'problems',
    to: '/admin/practice/problems',
    label: '公共题库',
    match: r => r.path.startsWith('/admin/practice/problems'),
  },
  {
    key: 'settings',
    to: '/admin/practice/settings',
    label: '练习设置',
    match: r => r.path.startsWith('/admin/practice/settings'),
  },
  {
    key: 'usage',
    to: '/admin/practice/usage',
    label: '用量与队列',
    match: r => r.path.startsWith('/admin/practice/usage'),
  },
  {
    key: 'appeals',
    to: '/admin/practice/appeals',
    label: '练习异议',
    match: r => r.path.startsWith('/admin/practice/appeals'),
  },
]

// Matches AD69 dropdown layout and grouping.
export const ADMIN_SYSTEM_DROPDOWN = [
  {
    key: 'environments',
    to: '/admin/environments',
    label: '环境档位',
    match: r => r.path === '/admin/environments' && (!r.query?.tab || r.query.tab === 'profiles'),
  },
  {
    key: 'builds',
    to: { path: '/admin/environments', query: { tab: 'builds' } },
    label: '构建任务',
    match: r => r.path === '/admin/environments' && r.query?.tab === 'builds',
  },
  {
    key: 'logs',
    to: '/admin/logs',
    label: '系统日志',
    match: r => r.path.startsWith('/admin/logs'),
  },
  {
    key: 'monitoring',
    to: '/admin/monitoring',
    label: '运行监控',
    match: r => r.path.startsWith('/admin/monitoring'),
  },
  {
    key: 'alerts',
    to: '/admin/alerts',
    label: '告警中心',
    match: r => r.path.startsWith('/admin/alerts'),
  },
  {
    key: 'task-recovery',
    to: '/admin/task-recovery',
    label: '任务恢复',
    match: r => r.path.startsWith('/admin/task-recovery'),
  },
  {
    key: 'ai-governance',
    to: '/admin/ai-governance',
    label: 'AI 治理与成本',
    match: r => r.path.startsWith('/admin/ai-governance'),
  },
  {
    key: 'security',
    to: '/admin/account-security',
    label: '账号安全与审计',
    dividerBefore: true,
    match: r => r.path.startsWith('/admin/account-security'),
  },
]

export const ADMIN_MODULE_SWITCHER = [
  { key: 'overview', label: '管理概览', to: '/admin' },
  { key: 'users', label: '用户与账号', to: '/admin/users' },
  { key: 'academics', label: '教务管理', to: '/admin/academics' },
  { key: 'courses', label: '课程与考试', to: '/admin/courses' },
  { key: 'submissions', label: '提交与评分', to: '/admin/submissions/unified' },
  { key: 'practice', label: '自主练习', to: '/admin/practice/problems' },
  { key: 'system', label: '系统', to: '/admin/environments' },
  { key: 'account', label: '个人中心', to: '/account/profile', dividerBefore: true },
]

function matchesAdminPath(path, prefix) {
  return path === prefix || path.startsWith(`${prefix}/`)
}

export function resolveAdminModule(route, explicitMode = '') {
  if (explicitMode) return explicitMode
  const path = route?.path || ''
  if (matchesAdminPath(path, '/account')) return 'account'
  if (path === '/admin' || path === '/admin/') return 'overview'
  if (
    matchesAdminPath(path, '/admin/users')
    || matchesAdminPath(path, '/admin/accounts')
    || matchesAdminPath(path, '/admin/batches')
  ) return 'users'
  if (matchesAdminPath(path, '/admin/academics') || matchesAdminPath(path, '/admin/offerings')) return 'academics'
  // 考试运行保障页从运行监控进入并返回监控，归属系统模块；其余考试页面归属课程与考试。
  if (/^\/admin\/exams\/[^/]+\/assurance\/?$/.test(path)) return 'system'
  if (
    matchesAdminPath(path, '/admin/courses')
    || matchesAdminPath(path, '/admin/experiments')
    || matchesAdminPath(path, '/admin/exams')
    || matchesAdminPath(path, '/admin/assignments')
    || matchesAdminPath(path, '/admin/materials')
    || matchesAdminPath(path, '/admin/gradebook')
  ) return 'courses'
  if (
    matchesAdminPath(path, '/admin/submissions')
    || matchesAdminPath(path, '/admin/judge-submissions')
    || matchesAdminPath(path, '/admin/ai-grading')
  ) return 'submissions'
  if (matchesAdminPath(path, '/admin/practice')) return 'practice'
  if (
    matchesAdminPath(path, '/admin/environments')
    || matchesAdminPath(path, '/admin/logs')
    || matchesAdminPath(path, '/admin/monitoring')
    || matchesAdminPath(path, '/admin/alerts')
    || matchesAdminPath(path, '/admin/task-recovery')
    || matchesAdminPath(path, '/admin/ai-governance')
    || matchesAdminPath(path, '/admin/account-security')
  ) return 'system'
  return 'overview'
}

export const ADMIN_MODULE_LABELS = {
  overview: '管理概览',
  users: '用户与账号',
  academics: '教务管理',
  courses: '课程与考试',
  submissions: '提交与评分',
  practice: '自主练习',
  system: '系统',
  account: '个人中心',
}

// Grouped sidebar links per active module (AD01/AD07/AD25/AD27/AD41/AD49/AD58/AD64/AD67).
// Strictly real admin routes only (no admin proctor route, no admin assignment list route).
export const ADMIN_SIDEBAR_GROUPS = {
  overview: [
    {
      label: '当前视图',
      items: [
        { key: 'home', label: '平台概况', to: '/admin', match: r => r.path === '/admin' },
      ],
    },
    {
      label: '常用入口',
      items: [
        { key: 'users', label: '用户管理', to: '/admin/users' },
        { key: 'accounts', label: '名单与批次', to: '/admin/accounts' },
        { key: 'offerings', label: '授课安排', to: '/admin/offerings' },
        { key: 'courses', label: '课程管理', to: '/admin/courses' },
        { key: 'environments', label: '环境档位', to: '/admin/environments' },
        { key: 'logs', label: '系统日志', to: '/admin/logs' },
      ],
    },
  ],
  users: [
    {
      label: '账号管理',
      items: [
        {
          key: 'user-list',
          label: '用户目录',
          to: '/admin/users',
          match: r => r.path === '/admin/users' || (r.path.startsWith('/admin/users/') && r.path !== '/admin/users/new/edit'),
        },
        {
          key: 'user-new',
          label: '新建用户',
          to: '/admin/users/new/edit',
          match: r => r.path === '/admin/users/new/edit',
        },
      ],
    },
    {
      label: '名单与批次',
      items: [
        {
          key: 'import',
          label: '名单导入',
          to: { path: '/admin/accounts', query: { tab: 'import' } },
          match: r => r.path === '/admin/accounts' && (!r.query?.tab || r.query.tab === 'import' || r.query.tab === 'create'),
        },
        {
          key: 'reset',
          label: '批量重置',
          to: { path: '/admin/accounts', query: { tab: 'reset' } },
          match: r => r.path === '/admin/accounts' && r.query?.tab === 'reset',
        },
        {
          key: 'batches',
          label: '批次记录',
          to: { path: '/admin/accounts', query: { tab: 'batches' } },
          match: r => (r.path === '/admin/accounts' && r.query?.tab === 'batches') || r.path.startsWith('/admin/batches/'),
        },
      ],
    },
  ],
  academics: [
    {
      label: '学籍管理',
      items: [
        {
          key: 'classes',
          label: '专业与行政班',
          to: '/admin/academics',
          match: r => r.path === '/admin/academics' && (!r.query?.tab || r.query.tab === 'classes'),
        },
        {
          key: 'terms',
          label: '学期管理',
          to: { path: '/admin/academics', query: { tab: 'terms' } },
          match: r => r.path === '/admin/academics' && r.query?.tab === 'terms',
        },
        {
          key: 'migration',
          label: '旧数据归属核对',
          to: { path: '/admin/academics', query: { tab: 'migration' } },
          match: r => r.path === '/admin/academics' && r.query?.tab === 'migration',
        },
      ],
    },
    {
      label: '课程教学',
      items: [
        {
          key: 'offerings',
          label: '授课安排',
          to: '/admin/offerings',
          match: r => (r.path === '/admin/offerings' && r.query?.create !== '1') || r.path.startsWith('/admin/offerings/'),
        },
        {
          key: 'offerings-create',
          label: '新建教学班',
          to: { path: '/admin/offerings', query: { create: '1' } },
          match: r => r.path === '/admin/offerings' && r.query?.create === '1',
        },
      ],
    },
  ],
  courses: [
    {
      label: '教学内容',
      items: [
        {
          key: 'course-list',
          label: '课程管理',
          to: '/admin/courses',
          match: r => r.path.startsWith('/admin/courses') && !['materials', 'grades'].includes(r.query?.tab),
        },
        {
          key: 'experiments',
          label: '实验模块',
          to: '/admin/experiments',
          match: r => r.path.startsWith('/admin/experiments'),
        },
        {
          key: 'exams',
          label: '考试管理',
          to: '/admin/exams',
          match: r => r.path.startsWith('/admin/exams'),
        },
      ],
    },
    {
      label: '课程设置',
      items: [
        {
          key: 'materials',
          label: '课程资料',
          to: '/admin/materials',
          match: r => r.path === '/admin/materials' || (r.path.startsWith('/admin/courses/') && r.query?.tab === 'materials'),
        },
        {
          key: 'gradebook',
          label: '课程成绩簿',
          to: '/admin/gradebook',
          match: r => r.path === '/admin/gradebook' || (r.path.startsWith('/admin/courses/') && r.query?.tab === 'grades'),
        },
      ],
    },
  ],
  submissions: [
    {
      label: '提交记录',
      items: [
        {
          key: 'unified',
          label: '统一提交',
          to: '/admin/submissions/unified',
          match: r => r.path === '/admin/submissions/unified' || r.path.startsWith('/admin/judge-submissions/'),
        },
        {
          key: 'exp-sub',
          label: '实验提交',
          to: '/admin/submissions',
          match: r => r.path === '/admin/submissions' || (r.path.startsWith('/admin/submissions/') && r.path !== '/admin/submissions/unified'),
        },
      ],
    },
    {
      label: '评分复核',
      items: [
        {
          key: 'ai-grading',
          label: 'AI 评分复核',
          to: '/admin/ai-grading',
          match: r => r.path.startsWith('/admin/ai-grading') && r.query?.appeal !== '1',
        },
        {
          key: 'appeals',
          label: '成绩异议',
          to: { path: '/admin/ai-grading', query: { appeal: '1' } },
          match: r => r.path.startsWith('/admin/ai-grading') && r.query?.appeal === '1',
        },
      ],
    },
  ],
  practice: [
    {
      label: '题库',
      items: [
        {
          key: 'problems',
          label: '题目管理',
          to: '/admin/practice/problems',
          match: r => r.path === '/admin/practice/problems' || (r.path.startsWith('/admin/practice/problems/') && r.path !== '/admin/practice/problems/new'),
        },
        {
          key: 'problem-new',
          label: '新建题目',
          to: '/admin/practice/problems/new',
          match: r => r.path === '/admin/practice/problems/new',
        },
      ],
    },
    {
      label: '评测与复核',
      items: [
        {
          key: 'appeals',
          label: '练习复核',
          to: '/admin/practice/appeals',
          match: r => r.path.startsWith('/admin/practice/appeals'),
        },
        {
          key: 'settings',
          label: '练习设置',
          to: '/admin/practice/settings',
          match: r => r.path.startsWith('/admin/practice/settings'),
        },
        {
          key: 'usage',
          label: '练习用量',
          to: '/admin/practice/usage',
          match: r => r.path.startsWith('/admin/practice/usage'),
        },
      ],
    },
  ],
  system: [
    {
      label: '教学环境',
      items: [
        {
          key: 'profiles',
          label: '环境档位',
          to: '/admin/environments',
          match: r => r.path === '/admin/environments' && (!r.query?.tab || r.query.tab === 'profiles'),
        },
        {
          key: 'builds',
          label: '构建任务',
          to: { path: '/admin/environments', query: { tab: 'builds' } },
          match: r => r.path === '/admin/environments' && r.query?.tab === 'builds',
        },
        {
          key: 'packages',
          label: '库清单',
          to: { path: '/admin/environments', query: { tab: 'packages' } },
          match: r => r.path === '/admin/environments' && r.query?.tab === 'packages',
        },
        {
          key: 'resources',
          label: '训练资源与队列',
          to: { path: '/admin/environments', query: { tab: 'resources' } },
          match: r => r.path === '/admin/environments' && r.query?.tab === 'resources',
        },
      ],
    },
    {
      label: '运行监控',
      items: [
        {
          key: 'monitoring',
          label: '运行监控',
          to: '/admin/monitoring',
          match: r => r.path.startsWith('/admin/monitoring'),
        },
        {
          key: 'alerts',
          label: '告警中心',
          to: '/admin/alerts',
          match: r => r.path.startsWith('/admin/alerts'),
        },
        {
          key: 'task-recovery',
          label: '任务恢复',
          to: '/admin/task-recovery',
          match: r => r.path.startsWith('/admin/task-recovery'),
        },
        {
          key: 'ai-governance',
          label: 'AI 治理与成本',
          to: '/admin/ai-governance',
          match: r => r.path.startsWith('/admin/ai-governance'),
        },
        {
          key: 'logs',
          label: '系统日志',
          to: '/admin/logs',
          match: r => r.path.startsWith('/admin/logs'),
        },
      ],
    },
    {
      label: '安全与审计',
      items: [
        {
          key: 'security',
          label: '账号安全与审计',
          to: '/admin/account-security',
          match: r => r.path.startsWith('/admin/account-security'),
        },
      ],
    },
  ],
  account: [
    {
      label: '个人设置',
      items: [
        {
          key: 'profile',
          label: '个人资料',
          to: '/account/profile',
          match: r => r.path === '/account/profile' && r.query?.tab !== 'security',
        },
        {
          key: 'security',
          label: '账号安全',
          to: { path: '/account/profile', query: { tab: 'security' } },
          match: r => r.path === '/account/profile' && r.query?.tab === 'security',
        },
      ],
    },
  ],
}

export function isAdminItemActive(item, route) {
  if (typeof item.match === 'function') return Boolean(item.match(route))
  const target = typeof item.to === 'string' ? item.to : item.to?.path
  if (!target) return false
  return route?.path === target
}

export function resolveAdminMobileTitle(route, explicitTitle = '') {
  if (explicitTitle) return explicitTitle
  if (route?.path === '/admin') return '平台管理'
  const mod = resolveAdminModule(route)
  return ADMIN_MODULE_LABELS[mod] || '平台管理'
}
