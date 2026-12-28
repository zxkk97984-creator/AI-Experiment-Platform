<script setup>
// 教师只读练习排行榜：复用共用榜单组件的权限、无记录/等待重算/失败状态，不引入写操作。
import AppLayout from '../../components/layout/AppLayout.vue'
import PracticeScopeBoard from '../../components/practice/PracticeScopeBoard.vue'
</script>

<template>
  <AppLayout content-mode="list">
    <section class="ta-page practice-leaderboard">
      <header class="ta-page-head">
        <div>
          <h1 class="ta-page-title">练习排行榜</h1>
          <p class="ta-page-sub">学生自主练习 <span class="ta-sep">/</span> 只读 <span class="ta-sep">·</span> 仅展示有权查看的行政班与全平台榜单</p>
        </div>
      </header>
      <div class="teacher-board-wrap">
        <PracticeScopeBoard readonly />
      </div>
    </section>
  </AppLayout>
</template>

<style scoped>
.practice-leaderboard { min-width: 0; }
.teacher-board-wrap { min-width: 0; }
.teacher-board-wrap :deep(.practice-board-workspace) { gap: 16px; padding-top: 4px; color: var(--ta-ink); font-family: var(--ta-body-font); }
.teacher-board-wrap :deep(.podium) { gap: 0; border-radius: 0; box-shadow: none; background: transparent; border-bottom: 1px solid var(--ta-line); }
.teacher-board-wrap :deep(.podium > article) { border: 0; border-radius: 0; box-shadow: none; background: transparent; }
.teacher-board-wrap :deep(.board-empty),
.teacher-board-wrap :deep(.empty-state) { min-height: 260px; border: 0; border-radius: 0; background: transparent; color: var(--ta-muted); box-shadow: none; }
.teacher-board-wrap :deep(.btn) { min-height: 37px; border: 1px solid var(--ta-line-strong); border-radius: 4px; background: #fff; color: var(--ta-ink); box-shadow: none; }
.teacher-board-wrap :deep(.btn-primary) { border-color: var(--ta-green); background: var(--ta-green); color: #fff; }
</style>
