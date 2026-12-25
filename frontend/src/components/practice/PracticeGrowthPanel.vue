<script setup>
import { ref, onMounted } from 'vue'
import { practiceSocialAPI } from '../../api/practice.js'
import { usePracticeLoad } from './usePracticeLoad.js'
import DashboardAsyncState from '../dashboard/DashboardAsyncState.vue'
import PracticeBadgeWall from './PracticeBadgeWall.vue'
import PracticeCheckinCalendar from './PracticeCheckinCalendar.vue'
import PracticeGrowthChart from './PracticeGrowthChart.vue'
const overview = ref({})
const { loading, error, forbidden, load } = usePracticeLoad(async ({ isCurrent }) => {
  const response = await practiceSocialAPI.getOverview()
  if (isCurrent()) overview.value = response.data || {}
  return response
}, { fallbackMessage: '成长记录加载失败，请稍后重试' })
const today = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Shanghai' }).format(new Date())
onMounted(load)
</script>
<template>
  <section class="growth-panel"><h2>成长记录</h2><p>徽章只统计计榜练习。普通判题和 AI 综合判题按当前有效版本合并，同题达 60 分只计一次。自主练习不计入课程总评。</p>
    <p v-if="forbidden" role="alert">仅学生账号可以查看个人成长记录。</p>
    <DashboardAsyncState v-else :loading="loading" :error="error" :empty="false" @retry="load">
      <p v-if="overview.summary?.ranked_solved_count != null">已通过 {{ overview.summary.solved_count }} 道，其中 {{ overview.summary.ranked_solved_count }} 道计入徽章进度。</p>
      <PracticeCheckinCalendar :active-dates="overview.checkin?.active_dates || []" :streak-days="overview.summary?.streak_days || 0" :today="today" />
      <PracticeBadgeWall :badges="overview.badges || []" />
      <PracticeGrowthChart :points="overview.growth || []" />
    </DashboardAsyncState>
  </section>
</template>
<style scoped>
.growth-panel { display: grid; gap: 24px; min-width: 0; }
.growth-panel > h2 { margin: 0; font: 600 20px/1.35 var(--ws-font-title, var(--font-display)); color: var(--ws-ink, var(--fg)); }
.growth-panel > p { margin: -12px 0 0; color: var(--ws-muted, var(--muted)); font-size: 13px; }
</style>
