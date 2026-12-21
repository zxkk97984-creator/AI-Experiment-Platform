<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppIcon from '../../ui/AppIcon.vue'
import { useAuthStore } from '../../../stores/auth.js'
import { useStudentContext } from '../../../stores/studentContext.js'
import { requestNavigation } from '../../../composables/useLeaveGuard.js'
import { parseApiDateTime } from '../../../utils/format.js'
import {
  STUDENT_COURSE_FILTER_ROUTES,
  STUDENT_MOBILE_LINKS,
  STUDENT_PRACTICE_LINKS,
  STUDENT_SECTION_SWITCHER,
  isStudentNavActive,
  isStudentPracticeLinkActive,
  resolveStudentSidebarMode,
} from './studentNavigation.js'

const props = defineProps({
  navOpen: { type: Boolean, default: false },
  mode: { type: String, default: '' },
})
const emit = defineEmits(['dismiss', 'open-search'])

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const context = useStudentContext()

const switcherOpen = ref(false)
const switcherBtn = ref(null)
const switcherMenu = ref(null)

const resolvedMode = computed(() => resolveStudentSidebarMode(route, props.mode))
const isHome = computed(() => route.name === 'StudentHome' || route.path === '/student')
const isCourseFilterList = computed(() => STUDENT_COURSE_FILTER_ROUTES.has(route.name))
const allCoursesSelected = computed(() => !route.query.course_id && !route.query.offering_id)
const visibleCourses = computed(() => context.visibleCourses.value)
const currentTermLabel = computed(() => (
  context.currentTerm.value?.name
  || (context.state.loading ? '正在加载学期…' : '选择学期')
))
const currentTermClosed = computed(() => (
  String(context.currentTerm.value?.status || '').toLowerCase() === 'closed'
))
const duplicateTitles = computed(() => {
  const counts = new Map()
  for (const entry of visibleCourses.value) {
    counts.set(entry.title, (counts.get(entry.title) || 0) + 1)
  }
  return counts
})
const visibleAnnouncements = computed(() => (context.announcements.value || []).slice(0, 3))
const allAnnouncementsTo = computed(() => {
  if (context.state.courseId != null) {
    return {
      path: `/student/courses/${context.state.courseId}`,
      query: { tab: 'announcements', ...(context.state.offeringId ? { offering_id: context.state.offeringId } : {}) },
    }
  }
  return '/student/notifications'
})
const activeOtherExams = computed(() => context.activeOtherCourseExams.value)
const continueLearning = computed(() => context.continueLearning.value)

const sectionTitleMap = {
  practice: '自主练习',
  feedback: '学习反馈',
  account: '个人中心',
}

function entryMeta(entry) {
  const parts = []
  if (entry.teacherName) parts.push(entry.teacherName)
  if (entry.className) parts.push(entry.className)
  else if (!entry.offeringId) parts.push('待安排教学班')
  if (entry.code && (duplicateTitles.value.get(entry.title) || 0) > 1) {
    parts.push(entry.code)
  }
  return parts.join(' · ')
}

function isEntryActive(entry) {
  if (isCourseFilterList.value) {
    if (route.query.offering_id) return String(entry.offeringId) === String(route.query.offering_id)
    return String(entry.courseId) === String(route.query.course_id)
  }
  if (context.state.courseId !== entry.courseId) return false
  if (entry.offeringId != null) return context.state.offeringId === entry.offeringId
  return context.state.offeringId == null
}

function formatShortDate(value) {
  if (!value) return ''
  const date = parseApiDateTime(value)
  if (Number.isNaN(date.getTime())) return ''
  return `${date.getMonth() + 1} 月 ${date.getDate()} 日`
}

function toggleSwitcher() {
  switcherOpen.value = !switcherOpen.value
  if (switcherOpen.value) {
    nextTick(() => {
      const target = switcherMenu.value?.querySelector('[aria-selected="true"]')
        || switcherMenu.value?.querySelector('button')
      target?.focus?.()
    })
  }
}

function closeSwitcher({ restore = false } = {}) {
  if (!switcherOpen.value) return
  switcherOpen.value = false
  if (restore) nextTick(() => switcherBtn.value?.focus?.())
}

function onSwitcherKey(event) {
  const items = [...(switcherMenu.value?.querySelectorAll('button:not(:disabled)') || [])]
  const index = items.indexOf(document.activeElement)
  if (event.key === 'Escape') {
    event.preventDefault()
    event.stopPropagation()
    closeSwitcher({ restore: true })
  } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault()
    if (!items.length) return
    items[(index + (event.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length]?.focus?.()
  } else if (event.key === 'Home' || event.key === 'End') {
    event.preventDefault()
    items[event.key === 'Home' ? 0 : items.length - 1]?.focus?.()
  } else if (event.key === 'Tab') {
    closeSwitcher({ restore: false })
  }
}

function chooseTerm(term) {
  const changed = context.state.termId !== term.id
  context.setTerm(term.id)
  closeSwitcher({ restore: true })
  if (changed && (isHome.value || isCourseFilterList.value)) {
    const query = { ...route.query }
    delete query.course_id
    delete query.offering_id
    router.replace({ path: route.path, query })
  }
}

function chooseSection(section) {
  closeSwitcher({ restore: false })
  emit('dismiss')
  requestNavigation(() => router.push(section.to), { actionLabel: '切换栏目' })
}

function chooseCourse(entry) {
  context.selectCourse(entry.courseId, entry.offeringId, { fetchScope: true })
  emit('dismiss')
  if (isHome.value) {
    router.replace({
      path: '/student',
      query: {
        ...route.query,
        course_id: entry.courseId,
        ...(entry.offeringId ? { offering_id: entry.offeringId } : { offering_id: undefined }),
      },
    })
  } else if (route.name === 'StudentCourseDetail' || route.name === 'StudentLesson' || route.name === 'StudentNotebook') {
    requestNavigation(() => router.push({
      path: `/student/courses/${entry.courseId}`,
      query: {
        ...(route.query.tab ? { tab: route.query.tab } : {}),
        ...(entry.offeringId ? { offering_id: entry.offeringId } : {}),
      },
    }), { actionLabel: '切换课程' })
  } else if (isCourseFilterList.value) {
    router.replace({
      path: route.path,
      query: {
        ...route.query,
        course_id: entry.courseId,
        ...(entry.offeringId ? { offering_id: entry.offeringId } : { offering_id: undefined }),
      },
    })
  } else {
    requestNavigation(() => router.push(entry.route), { actionLabel: '打开课程' })
  }
}

function chooseAllCourses() {
  context.clearCourseSelection()
  emit('dismiss')
  if (isCourseFilterList.value) {
    const query = { ...route.query }
    delete query.course_id
    delete query.offering_id
    router.replace({ path: route.path, query })
  }
}

function navigateTo(to) {
  emit('dismiss')
  requestNavigation(() => router.push(to), { actionLabel: '切换页面' })
}

function isFeedbackSubActive(kind) {
  const path = route.path || ''
  if (kind === 'feedback') return (path === '/student/feedback' && route.query.scope !== 'history') || path.startsWith('/student/submissions/')
  if (kind === 'history') return (path === '/student/feedback' && route.query.scope === 'history') || path.startsWith('/student/history/')
  if (kind === 'notifications') return path === '/student/notifications' && route.query.tab !== 'appeals'
  if (kind === 'appeals') return path === '/student/notifications' && route.query.tab === 'appeals'
  return false
}

function isAccountSubActive(tab) {
  if (tab === 'security') return route.path === '/account/profile' && route.query.tab === 'security'
  return route.path === '/account/profile' && route.query.tab !== 'security'
}

function onOutside(event) {
  if (switcherOpen.value && !switcherBtn.value?.contains(event.target) && !switcherMenu.value?.contains(event.target)) {
    closeSwitcher({ restore: false })
  }
}

function ensureLoaded() {
  if (resolvedMode.value === 'default' && auth.isStudent) {
    context.load({ userId: auth.user?.id })
    context.syncFromRoute(route)
  }
}

watch(() => route.fullPath, () => {
  closeSwitcher({ restore: false })
  if (resolvedMode.value === 'default') context.syncFromRoute(route)
})

watch(() => [resolvedMode.value, auth.user?.id ?? null], () => {
  ensureLoaded()
})

onMounted(() => {
  ensureLoaded()
  document.addEventListener('pointerdown', onOutside, true)
})

onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', onOutside, true)
})
</script>

<template>
  <aside class="ws-sidebar" aria-label="学生学习上下文">
    <nav v-if="navOpen" class="ws-mobile-nav-group" aria-label="学生主导航">
      <div class="ws-mobile-nav-grid">
        <RouterLink
          v-for="link in STUDENT_MOBILE_LINKS"
          :key="link.key"
          :to="link.to"
          class="ws-side-link"
          active-class=""
          exact-active-class=""
          :class="{ 'is-active': isStudentNavActive(link.key, route) }"
          :aria-current="isStudentNavActive(link.key, route) ? 'page' : undefined"
          @click="emit('dismiss')"
        >
          {{ link.label }}
        </RouterLink>
      </div>
      <button
        type="button"
        class="ws-side-action is-primary"
        style="margin:8px 4px 0"
        @click="emit('dismiss'); emit('open-search')"
      >
        <AppIcon name="search" :size="15" aria-hidden="true" />
        搜索学习内容
      </button>
    </nav>

    <slot v-if="$slots.default" :dismiss="() => emit('dismiss')" />

    <template v-else-if="resolvedMode === 'account'">
      <div class="ws-side-switcher-wrap">
        <button ref="switcherBtn" type="button" class="ws-side-switcher" aria-haspopup="menu" :aria-expanded="switcherOpen" @click="toggleSwitcher">
          <span class="ws-side-switcher-label">{{ sectionTitleMap.account }}</span>
          <AppIcon name="chevron-down" :size="16" aria-hidden="true" />
        </button>
        <div v-if="switcherOpen" ref="switcherMenu" class="ws-menu ws-side-menu-inline" role="menu" aria-label="切换栏目" @keydown="onSwitcherKey">
          <button v-for="sec in STUDENT_SECTION_SWITCHER" :key="sec.key" type="button" role="menuitem" class="ws-menu-item" :class="{ 'is-selected': sec.key === 'account' }" @click="chooseSection(sec)">
            <span>{{ sec.label }}</span>
            <AppIcon v-if="sec.key === 'account'" name="check" :size="15" aria-hidden="true" />
          </button>
        </div>
      </div>
      <div class="ws-side-heading-row"><p class="ws-side-heading">个人设置</p></div>
      <nav class="ws-side-links" aria-label="个人设置导航">
        <button type="button" class="ws-side-link" :class="{ 'is-active': isAccountSubActive('profile') }" :aria-current="isAccountSubActive('profile') ? 'page' : undefined" @click="navigateTo('/account/profile')">个人资料</button>
        <button type="button" class="ws-side-link" :class="{ 'is-active': isAccountSubActive('security') }" :aria-current="isAccountSubActive('security') ? 'page' : undefined" @click="navigateTo({ path: '/account/profile', query: { tab: 'security' } })">账号安全</button>
      </nav>
      <div class="ws-side-rule"></div>
      <RouterLink to="/student" class="ws-side-link" @click="emit('dismiss')">返回学习首页</RouterLink>
    </template>

    <template v-else-if="resolvedMode === 'practice'">
      <div class="ws-side-switcher-wrap">
        <button ref="switcherBtn" type="button" class="ws-side-switcher" aria-haspopup="menu" :aria-expanded="switcherOpen" @click="toggleSwitcher">
          <span class="ws-side-switcher-label">{{ sectionTitleMap.practice }}</span>
          <AppIcon name="chevron-down" :size="16" aria-hidden="true" />
        </button>
        <div v-if="switcherOpen" ref="switcherMenu" class="ws-menu ws-side-menu-inline" role="menu" aria-label="切换栏目" @keydown="onSwitcherKey">
          <button v-for="sec in STUDENT_SECTION_SWITCHER" :key="sec.key" type="button" role="menuitem" class="ws-menu-item" :class="{ 'is-selected': sec.key === 'practice' }" @click="chooseSection(sec)">
            <span>{{ sec.label }}</span>
            <AppIcon v-if="sec.key === 'practice'" name="check" :size="15" aria-hidden="true" />
          </button>
        </div>
      </div>
      <div class="ws-side-heading-row"><p class="ws-side-heading">练习空间</p></div>
      <nav class="ws-side-links" aria-label="自主练习导航">
        <button
          v-for="item in STUDENT_PRACTICE_LINKS"
          :key="item.to"
          type="button"
          class="ws-side-link"
          :class="{ 'is-active': isStudentPracticeLinkActive(item, route) }"
          :aria-current="isStudentPracticeLinkActive(item, route) ? 'page' : undefined"
          @click="navigateTo(item.to)"
        >
          {{ item.label }}
        </button>
      </nav>
      <div class="ws-side-rule"></div>
      <div class="ws-side-heading-row"><p class="ws-side-heading is-strong">成绩范围</p></div>
      <p class="ws-side-note">自主练习独立计分，不计入课程总评。</p>
    </template>

    <template v-else-if="resolvedMode === 'feedback'">
      <div class="ws-side-switcher-wrap">
        <button ref="switcherBtn" type="button" class="ws-side-switcher" aria-haspopup="menu" :aria-expanded="switcherOpen" @click="toggleSwitcher">
          <span class="ws-side-switcher-label">{{ sectionTitleMap.feedback }}</span>
          <AppIcon name="chevron-down" :size="16" aria-hidden="true" />
        </button>
        <div v-if="switcherOpen" ref="switcherMenu" class="ws-menu ws-side-menu-inline" role="menu" aria-label="切换栏目" @keydown="onSwitcherKey">
          <button v-for="sec in STUDENT_SECTION_SWITCHER" :key="sec.key" type="button" role="menuitem" class="ws-menu-item" :class="{ 'is-selected': sec.key === 'feedback' }" @click="chooseSection(sec)">
            <span>{{ sec.label }}</span>
            <AppIcon v-if="sec.key === 'feedback'" name="check" :size="15" aria-hidden="true" />
          </button>
        </div>
      </div>
      <div class="ws-side-heading-row"><p class="ws-side-heading">我的记录</p></div>
      <nav class="ws-side-links" aria-label="学习记录导航">
        <button type="button" class="ws-side-link" :class="{ 'is-active': isFeedbackSubActive('feedback') }" :aria-current="isFeedbackSubActive('feedback') ? 'page' : undefined" @click="navigateTo('/student/feedback')">提交与反馈</button>
        <button type="button" class="ws-side-link" :class="{ 'is-active': isFeedbackSubActive('history') }" :aria-current="isFeedbackSubActive('history') ? 'page' : undefined" @click="navigateTo({ path: '/student/feedback', query: { scope: 'history' } })">往期提交</button>
      </nav>
      <div class="ws-side-heading-row"><p class="ws-side-heading">消息与申请</p></div>
      <nav class="ws-side-links" aria-label="消息与申请导航">
        <button type="button" class="ws-side-link" :class="{ 'is-active': isFeedbackSubActive('notifications') }" :aria-current="isFeedbackSubActive('notifications') ? 'page' : undefined" @click="navigateTo('/student/notifications')">通知中心</button>
        <button type="button" class="ws-side-link" :class="{ 'is-active': isFeedbackSubActive('appeals') }" :aria-current="isFeedbackSubActive('appeals') ? 'page' : undefined" @click="navigateTo({ path: '/student/notifications', query: { tab: 'appeals' } })">我的成绩异议</button>
      </nav>
    </template>

    <template v-else>
      <div class="ws-side-switcher-wrap">
        <button
          ref="switcherBtn"
          type="button"
          class="ws-side-switcher"
          aria-haspopup="listbox"
          :aria-expanded="switcherOpen"
          @click="toggleSwitcher"
        >
          <span class="ws-side-switcher-label">
            {{ currentTermLabel }}
            <span v-if="currentTermClosed" class="ws-side-switcher-sub">已关闭 · 只读</span>
          </span>
          <AppIcon name="chevron-down" :size="16" aria-hidden="true" />
        </button>
        <div
          v-if="switcherOpen"
          ref="switcherMenu"
          class="ws-menu ws-side-menu-inline"
          role="listbox"
          aria-label="选择学期"
          @keydown="onSwitcherKey"
        >
          <button
            v-for="term in context.state.terms"
            :key="term.id"
            type="button"
            role="option"
            class="ws-menu-item"
            :class="{ 'is-selected': term.id === context.state.termId }"
            :aria-selected="term.id === context.state.termId"
            @click="chooseTerm(term)"
          >
            <span class="ws-menu-item-copy">
              <span>{{ term.name }}</span>
              <small v-if="term.status === 'closed'">已关闭 · 只读</small>
            </span>
            <AppIcon v-if="term.id === context.state.termId" name="check" :size="15" aria-hidden="true" />
          </button>
          <p v-if="!context.state.loading && !context.state.terms.length" class="ws-help" style="padding:10px 12px">暂无可选学期</p>
        </div>
      </div>

      <div class="ws-side-heading-row">
        <p class="ws-side-heading">我的课程</p>
        <span v-if="isHome && visibleCourses.length" class="ws-side-count">{{ visibleCourses.length }}</span>
      </div>

      <div v-if="context.state.loading && !visibleCourses.length" class="ws-side-skeleton" aria-label="正在加载课程">
        <span></span><span></span><span></span>
      </div>
      <p v-else-if="context.state.failed && !visibleCourses.length" class="ws-side-note" role="alert">
        课程加载失败。<button type="button" class="ws-link" @click="context.load({ force: true })">重试</button>
      </p>
      <ul v-else-if="visibleCourses.length" class="ws-side-list">
        <li v-for="entry in visibleCourses" :key="entry.key">
          <button
            type="button"
            class="ws-side-item"
            :class="{ 'is-active': isEntryActive(entry) }"
            :aria-pressed="isEntryActive(entry)"
            @click="chooseCourse(entry)"
          >
            <span class="ws-side-item-title">{{ entry.title }}</span>
            <span v-if="entryMeta(entry)" class="ws-side-item-meta">{{ entryMeta(entry) }}</span>
          </button>
        </li>
      </ul>
      <p v-else class="ws-side-note">当前学期暂无已加入课程。</p>

      <button
        v-if="isCourseFilterList"
        type="button"
        class="ws-side-link"
        style="margin-top:6px"
        :class="{ 'is-active': allCoursesSelected }"
        :aria-pressed="allCoursesSelected"
        @click="chooseAllCourses"
      >
        全部课程
      </button>
      <RouterLink
        v-else
        to="/student/courses"
        class="ws-side-action"
        @click="emit('dismiss')"
      >
        全部课程
        <AppIcon v-if="isHome" name="arrow-right" :size="15" aria-hidden="true" />
      </RouterLink>

      <RouterLink
        v-if="activeOtherExams.length"
        :to="activeOtherExams[0].route"
        class="ws-side-alert"
        @click="emit('dismiss')"
      >
        <strong>{{ activeOtherExams[0].in_progress ? '其他课程有进行中考试' : '其他课程有临近考试' }}</strong>
        <span>{{ activeOtherExams[0].course_title ? `${activeOtherExams[0].course_title} · ` : '' }}{{ activeOtherExams[0].title }}</span>
      </RouterLink>

      <div class="ws-side-rule"></div>

      <template v-if="isHome">
        <div class="ws-side-heading-row" style="margin-top:0">
          <p class="ws-side-heading is-strong">课程公告</p>
          <RouterLink :to="allAnnouncementsTo" class="ws-link" style="font-size:12px" @click="emit('dismiss')">
            查看全部 <AppIcon name="chevron-right" :size="13" aria-hidden="true" />
          </RouterLink>
        </div>
        <div v-if="visibleAnnouncements.length" class="ws-side-links">
          <RouterLink
            v-for="notice in visibleAnnouncements"
            :key="notice.id"
            :to="allAnnouncementsTo"
            class="ws-side-notice"
            :class="{ 'is-unread': !notice.is_read }"
            @click="emit('dismiss')"
          >
            <span class="ws-side-notice-title">
              <span v-if="!notice.is_read" class="ws-side-notice-dot" aria-hidden="true"></span>
              <span>{{ notice.title }}</span>
            </span>
            <span class="ws-side-notice-meta">
              {{ [notice.author_name, formatShortDate(notice.published_at)].filter(Boolean).join('  ') }}
            </span>
          </RouterLink>
        </div>
        <p v-else class="ws-side-note">暂无有效课程公告。</p>
      </template>

      <template v-else-if="continueLearning?.route">
        <div class="ws-side-heading-row" style="margin-top:0">
          <p class="ws-side-heading is-strong">最近学习</p>
        </div>
        <RouterLink :to="continueLearning.route" class="ws-side-notice" @click="emit('dismiss')">
          <span class="ws-link" style="font-size:13px">
            {{ continueLearning.title }} <AppIcon name="arrow-right" :size="13" aria-hidden="true" />
          </span>
          <span v-if="continueLearning.subtitle" class="ws-side-notice-meta">{{ continueLearning.subtitle }}</span>
        </RouterLink>
      </template>
    </template>
  </aside>
</template>
