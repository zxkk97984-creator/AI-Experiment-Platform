<script setup>
import { usePrimaryLinks } from './teacherNavigation.js'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppIcon from '../../ui/AppIcon.vue'
import { useTeacherContext } from '../../../stores/teacherContext.js'
import { offeringClassLabel } from '../../../utils/offeringLabel.js'
import { useAuthStore } from '../../../stores/auth.js'
import { requestTeacherNavigation } from '../../../composables/useTeacherLeaveGuard.js'

const context = useTeacherContext()
const primaryLinks = usePrimaryLinks(context)
defineProps({ navOpen: Boolean })
const emit = defineEmits(['dismiss'])
const auth = useAuthStore()
const route = useRoute()
const router = useRouter()
const termOpen = ref(false)
const termMenu = ref(null)
const termButton = ref(null)

function termStatusHint(term) {
  const status = String(term?.status || '').toLowerCase()
  if (['closed', 'archived', 'ended'].includes(status)) return '已关闭 · 只读'
  if (status === 'planned') return '计划中'
  return ''
}
function isOfferingReadonly(offering) {
  return Boolean(offering?.read_only || offering?.readonly || offering?.is_readonly || offering?.can_write === false)
}

const currentTermLabel = computed(() => context.currentTerm.value?.name || (context.state.loading ? '正在加载学期…' : '选择学期'))
const currentTermHint = computed(() => termStatusHint(context.currentTerm.value))
const offerings = computed(() => context.visibleOfferings.value)
const accountMode = computed(() => ['TeacherNotifications', 'TeacherSettings', 'Profile', 'ChangePassword'].includes(route.name))
const academicMode = computed(() => (
  ['TeacherOfferingsView', 'TeacherOfferingDetailView', 'TeacherClasses', 'TeacherAccounts', 'TeacherBatch', 'TeacherPracticeLeaderboard', 'TeacherEnvironments'].includes(route.name)
  || ['/teacher/offerings', '/teacher/classes', '/teacher/accounts', '/teacher/batches', '/teacher/practice/leaderboard', '/teacher/environments'].some(prefix => route.path === prefix || route.path.startsWith(`${prefix}/`))
))
const displayName = computed(() => auth.user?.nickname || auth.user?.real_name || auth.user?.username || '教师')

function offeringLabel(offering) {
  const code = offering.code || offering.offering_code || `#${offering.id}`
  const className = offeringClassLabel(offering)
  return [className, code].filter(Boolean).join(' · ') || '查看教学班'
}
function offeringState(offering) {
  if (offering.read_only || offering.readonly || offering.is_readonly || offering.can_write === false) return '只读'
  return offering.term_name === currentTermLabel.value ? '' : offering.term_name || ''
}
function chooseOffering(offering) {
  requestTeacherNavigation(async () => {
    const query = { offering_id: offering.id }
    // Only dashboard query parameters belong to the newly selected class.
    if (route.path === '/teacher') {
      await router.replace({ path: '/teacher', query: { ...route.query, ...query } })
    } else {
      await router.push({ path: '/teacher', query })
    }
    emit('dismiss')
  }, { actionLabel: '切换教学班' })
}
function navigateTo(href) {
  requestTeacherNavigation(() => router.push(href), { actionLabel: '切换页面' })
}
function toggleTerms() {
  termOpen.value = !termOpen.value
  if (termOpen.value) nextTick(() => {
    const menu = termMenu.value
    ;(menu?.querySelector('[aria-selected="true"]') || menu?.querySelector('button') || menu)?.focus()
  })
}
function chooseTerm(term) {
  context.setTerm(term.id)
  if (route.path === '/teacher') {
    router.replace({ path: route.path, query: { ...route.query, offering_id: context.state.offeringId ?? undefined } })
  }
  termOpen.value = false
  nextTick(() => termButton.value?.focus())
}
function onTermKey(event) {
  const items = [...(termMenu.value?.querySelectorAll('button') || [])]
  const index = items.indexOf(document.activeElement)
  if (event.key === 'Escape') {
    event.preventDefault()
    termOpen.value = false
    termButton.value?.focus()
  } else if (event.key === 'Home' || event.key === 'End') {
    event.preventDefault()
    items[event.key === 'Home' ? 0 : items.length - 1]?.focus()
  } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault()
    if (!items.length) return
    items[(index + (event.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length]?.focus()
  } else if (event.key === 'Tab') termOpen.value = false
}
function closeOutside(event) {
  if (termOpen.value && !termButton.value?.contains(event.target) && !termMenu.value?.contains(event.target)) termOpen.value = false
}
watch(() => route.path, () => { termOpen.value = false })
onMounted(() => {
  context.load()
  document.addEventListener('pointerdown', closeOutside)
})
onBeforeUnmount(() => document.removeEventListener('pointerdown', closeOutside))
</script>

<template>
  <aside class="ta-sidebar" aria-label="当前教学上下文">
    <nav v-if="navOpen" class="ta-side-links ta-mobile-links" aria-label="教师主导航">
      <RouterLink v-for="link in primaryLinks" :key="link.label" :to="link.to" @click="emit('dismiss')">{{ link.label }}</RouterLink>
      <RouterLink to="/teacher/offerings" @click="emit('dismiss')">教务管理</RouterLink>
      <RouterLink to="/teacher/notifications" @click="emit('dismiss')">通知中心</RouterLink>
    </nav>
    <template v-if="accountMode">
      <p class="ta-side-term" style="cursor:default">{{ displayName }}</p>
      <p class="ta-side-heading">个人账号</p>
      <nav class="ta-side-links" aria-label="个人账号导航">
        <RouterLink to="/account/profile" custom v-slot="{ href }">
          <a :href="href" :class="{ 'is-active': (route.path === '/account/profile' && route.query.tab !== 'security') || route.name === 'TeacherSettings' }" :aria-current="route.name === 'TeacherSettings' || (route.path === '/account/profile' && route.query.tab !== 'security') ? 'page' : undefined" @click.prevent="navigateTo(href)">个人资料</a>
        </RouterLink>
        <RouterLink :to="{ path: '/account/profile', query: { tab: 'security' } }" custom v-slot="{ href }">
          <a :href="href" :class="{ 'is-active': route.path === '/account/profile' && route.query.tab === 'security' }" :aria-current="route.path === '/account/profile' && route.query.tab === 'security' ? 'page' : undefined" @click.prevent="navigateTo(href)">账号安全</a>
        </RouterLink>
        <RouterLink to="/teacher/notifications" custom v-slot="{ href }">
          <a :href="href" :class="{ 'is-active': route.name === 'TeacherNotifications' }" :aria-current="route.name === 'TeacherNotifications' ? 'page' : undefined" @click.prevent="navigateTo(href)">通知中心</a>
        </RouterLink>
      </nav>
      <div class="ta-side-rule"></div>
      <nav class="ta-side-links" aria-label="返回教学">
        <RouterLink to="/teacher">返回工作台</RouterLink>
        <RouterLink to="/teacher/offerings">我的教学班</RouterLink>
      </nav>
    </template>
    <template v-else-if="academicMode">
      <p class="ta-side-heading" style="margin-top:0;color:var(--ta-ink);font-size:16px;font-weight:500">教务管理</p>
      <p class="ta-side-heading">班级管理</p>
      <nav class="ta-side-links" aria-label="教务管理入口">
        <RouterLink to="/teacher/offerings">教学班</RouterLink>
        <RouterLink to="/teacher/classes">班级与学员</RouterLink>
        <RouterLink to="/teacher/accounts">账号与名单</RouterLink>
      </nav>
      <p class="ta-side-heading" style="margin-top:24px">教学支持</p>
      <nav class="ta-side-links" aria-label="教务教学支持入口">
        <RouterLink to="/teacher/practice/leaderboard">练习排行榜</RouterLink>
        <RouterLink to="/teacher/environments">运行环境</RouterLink>
      </nav>
    </template>
    <template v-else>
    <button ref="termButton" type="button" class="ta-side-term" aria-haspopup="listbox" :aria-expanded="termOpen" @click="toggleTerms">
      <span>{{ currentTermLabel }}<small v-if="currentTermHint" style="display:block;color:#9a5a16;font-size:12px;font-weight:400">{{ currentTermHint }}</small></span>
      <AppIcon name="chevron-down" :size="18" />
    </button>
    <div v-if="termOpen" ref="termMenu" class="ta-menu" role="listbox" tabindex="-1" aria-label="选择学期" style="left:0;right:auto;width:230px" @keydown="onTermKey">
      <button v-for="term in context.state.terms" :key="term.id" type="button" role="option" class="ta-menu-item" :class="{ 'is-selected': term.id === context.state.termId }" :aria-selected="term.id === context.state.termId" @click="chooseTerm(term)">
        <span>{{ term.name }}<small v-if="termStatusHint(term)">{{ termStatusHint(term) }}</small></span>
        <AppIcon v-if="term.id === context.state.termId" name="check" :size="16" />
      </button>
      <p v-if="!context.state.loading && !context.state.terms.length" class="ta-help" style="padding:10px 16px">暂无可选学期</p>
    </div>

    <p class="ta-side-heading">我的教学班</p>
    <div v-if="context.state.loading && !context.state.offerings.length" class="ta-side-skeleton" aria-label="正在加载教学班"><span></span><span></span><span></span></div>
    <div v-else-if="context.state.failed && !context.state.offerings.length" class="ta-side-note" role="alert">
      教学班加载失败。<button type="button" class="ta-link" @click="context.load(true)">重试</button>
    </div>
    <ul v-else-if="offerings.length" class="ta-side-list">
      <li v-for="offering in offerings" :key="offering.id">
        <button type="button" class="ta-side-item" :class="{ 'is-active': offering.id === context.state.offeringId, 'is-readonly': isOfferingReadonly(offering) }" :aria-pressed="offering.id === context.state.offeringId" @click="chooseOffering(offering)">
          <strong>{{ offering.title || offering.course_title || '未命名教学班' }}</strong>
          <small>{{ offeringLabel(offering) }}</small>
          <small v-if="offeringState(offering)">{{ offeringState(offering) }}</small>
        </button>
      </li>
    </ul>
    <p v-else class="ta-side-note">当前学期暂无教学班。</p>
    <RouterLink to="/teacher/offerings" class="ta-side-action"><AppIcon name="plus" :size="18" /> 新建或管理教学班</RouterLink>

    <div class="ta-side-rule"></div>
    <p class="ta-side-heading">教学支持</p>
    <nav class="ta-side-links" aria-label="教学支持入口">
      <RouterLink to="/teacher/assignments">作业管理</RouterLink>
      <RouterLink to="/teacher/submissions/unified">提交与评分</RouterLink>
      <RouterLink to="/teacher/ai-grading">AI 评分复核</RouterLink>
      <RouterLink to="/teacher/grades">成绩统计</RouterLink>
      <RouterLink to="/teacher/classes">班级与学员</RouterLink>
    </nav>
    <div class="ta-side-rule"></div>
    <nav class="ta-side-links" aria-label="资源与设置入口">
      <RouterLink to="/teacher/practice/leaderboard">练习排行榜</RouterLink>
      <RouterLink to="/teacher/environments">运行环境</RouterLink>
      <RouterLink to="/teacher/settings">教师设置</RouterLink>
    </nav>
    </template>
  </aside>
</template>
