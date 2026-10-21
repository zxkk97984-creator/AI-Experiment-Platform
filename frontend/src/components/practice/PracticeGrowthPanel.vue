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
  <section class="growth-panel"><h2>成长记录</h2><p>打卡、徽章与成长曲线来自自主练习，不计入课程总评。</p>
    <p v-if="forbidden" role="alert">仅学生账号可以查看个人成长记录。</p>
    <DashboardAsyncState v-else :loading="loading" :error="error" :empty="false" @retry="load">
      <PracticeCheckinCalendar :active-dates="overview.checkin?.active_dates || []" :streak-days="overview.summary?.streak_days || 0" :today="today" />
      <PracticeBadgeWall :badges="overview.badges || []" />
      <PracticeGrowthChart :points="overview.growth || []" />
    </DashboardAsyncState>
  </section>
</template>
<style scoped>.growth-panel{display:grid;gap:20px;min-width:0}.growth-panel h2,.growth-panel p{margin:0}</style>
