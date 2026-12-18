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
.teacher-board-wrap :deep(.practice-board-workspace) { gap: 0; padding-top: 4px; color: var(--ta-ink); font-family: var(--ta-body-font); }
.teacher-board-wrap :deep(.leaderboard-toolbar) { align-items: center; gap: 12px; padding: 10px 0 22px; border-bottom: 1px solid var(--ta-line); }
.teacher-board-wrap :deep(.scope-switch) { display: inline-flex; gap: 26px; }
.teacher-board-wrap :deep(.scope-switch button),
.teacher-board-wrap :deep(.board-switch button) { min-height: 40px; padding: 0 2px; border: 0; border-bottom: 2px solid transparent; border-radius: 0; background: transparent; color: #394740; font-size: 15px; }
.teacher-board-wrap :deep(.scope-switch button.active),
.teacher-board-wrap :deep(.board-switch button.active) { border-bottom-color: var(--ta-green); color: var(--ta-green); background: transparent; font-weight: 600; }
.teacher-board-wrap :deep(.toolbar-context) { display: flex; flex-wrap: wrap; gap: 12px; margin-right: auto; }
.teacher-board-wrap :deep(select),
.teacher-board-wrap :deep(.toolbar-context button),
.teacher-board-wrap :deep(.refresh) { min-height: 40px; border: 1px solid var(--ta-line-strong); border-radius: 4px; background: #fff; color: var(--ta-ink); box-shadow: none; }
.teacher-board-wrap :deep(.podium) { gap: 0; border-radius: 0; box-shadow: none; background: transparent; border-bottom: 1px solid var(--ta-line); }
.teacher-board-wrap :deep(.podium > article) { border: 0; border-radius: 0; box-shadow: none; background: transparent; }
.teacher-board-wrap :deep(.board-empty),
.teacher-board-wrap :deep(.empty-state) { min-height: 260px; border: 0; border-radius: 0; background: transparent; color: var(--ta-muted); box-shadow: none; }
.teacher-board-wrap :deep(.btn) { min-height: 37px; border: 1px solid var(--ta-line-strong); border-radius: 4px; background: #fff; color: var(--ta-ink); box-shadow: none; }
.teacher-board-wrap :deep(.btn-primary) { border-color: var(--ta-green); background: var(--ta-green); color: #fff; }
@media (max-width: 720px) {
  .teacher-board-wrap :deep(.leaderboard-toolbar) { align-items: stretch; }
  .teacher-board-wrap :deep(.scope-switch) { gap: 22px; }
  .teacher-board-wrap :deep(.toolbar-context) { width: 100%; flex-direction: column; }
  .teacher-board-wrap :deep(select) { width: 100%; min-height: 44px; }
}
</style>
