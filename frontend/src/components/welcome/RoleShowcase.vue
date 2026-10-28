<script setup>
import { computed, ref } from 'vue'
import AppIcon from '../ui/AppIcon.vue'
import { finalCta, roles } from '../../views/welcome/welcomeContent.js'

defineEmits(['login'])
const activeId = ref(roles[0].id)
const activeRole = computed(() => roles.find(role => role.id === activeId.value) || roles[0])
</script>

<template>
  <section id="roles" class="roles" aria-labelledby="roles-title">
    <div class="roles-inner">
      <header class="roles-head">
        <div><p>ONE PLATFORM, THREE WORKSPACES</p><h2 id="roles-title">同一平台，各自专注</h2></div>
        <span>学生、教师与管理员看到不同的工作空间，但围绕同一门课程协同。</span>
      </header>

      <div class="role-tabs" role="tablist" aria-label="选择角色工作空间">
        <button v-for="(role, index) in roles" :key="role.id" role="tab" aria-controls="role-panel" :aria-selected="activeId === role.id" :class="{ active: activeId === role.id }" @click="activeId = role.id">
          <span>0{{ index + 1 }}</span><AppIcon :name="role.icon" :size="17" /><strong>{{ role.title }}</strong><small>{{ role.subtitle }}</small>
        </button>
      </div>

      <div id="role-panel" class="role-panel" role="tabpanel" aria-live="polite">
        <div class="role-intro">
          <span class="role-icon"><AppIcon :name="activeRole.icon" :size="25" /></span>
          <p>{{ activeRole.subtitle }}</p>
          <h3>{{ activeRole.title }}工作空间</h3>
          <div class="role-desc">{{ activeRole.desc }}</div>
          <ul><li v-for="highlight in activeRole.highlights" :key="highlight">{{ highlight }}</li></ul>
        </div>
        <div class="role-tasks">
          <header><span>你的工作空间</span><small>WORKSPACE / {{ activeRole.id.toUpperCase() }}</small></header>
          <div v-for="(task, index) in activeRole.tasks" :key="task" class="role-task">
            <span>0{{ index + 1 }}</span><strong>{{ task }}</strong><AppIcon name="arrow-right" :size="15" />
          </div>
          <footer><i></i>围绕当前角色呈现最相关的功能与任务</footer>
        </div>
      </div>

      <div class="cta-section">
        <div><span>YOUR NEXT STEP</span><h2>{{ finalCta.title }}</h2><p>{{ finalCta.description }}</p></div>
        <button class="cta-btn" @click="$emit('login')">{{ finalCta.action }}<AppIcon name="arrow-right" :size="15" /></button>
      </div>
    </div>
  </section>
</template>

<style scoped>
.roles { padding: 82px 24px 64px; border-top: 1px solid var(--border); background: var(--bg); scroll-margin-top: 64px; }
.roles-inner { max-width: 1280px; margin: 0 auto; }
.roles-head { display: flex; align-items: flex-end; justify-content: space-between; gap: 32px; margin-bottom: 34px; }
.roles-head p { margin: 0 0 10px; color: var(--accent); font-family: var(--font-mono); font-size: 9px; letter-spacing: .08em; }
.roles-head h2 { margin: 0; font-size: 30px; font-weight: 650; letter-spacing: -.035em; }
.roles-head > span { max-width: 410px; color: var(--muted); font-size: 12px; line-height: 1.8; }
.role-tabs { display: grid; grid-template-columns: repeat(3, 1fr); border: 1px solid var(--border-strong); border-bottom: 0; border-radius: 7px 7px 0 0; }
.role-tabs button { display: grid; grid-template-columns: 24px 22px auto 1fr; align-items: center; gap: 8px; min-height: 58px; padding: 0 18px; border: 0; border-left: 1px solid var(--border); color: var(--muted); background: var(--surface); text-align: left; cursor: pointer; }
.role-tabs button:first-child { border-left: 0; }
.role-tabs button > span { color: var(--faint); font-family: var(--font-mono); font-size: 9px; }
.role-tabs button strong { font-size: 13px; font-weight: 600; }
.role-tabs button small { justify-self: end; font-size: 10px; }
.role-tabs button.active { color: var(--accent); background: var(--accent-faint); box-shadow: inset 0 2px var(--accent); }
.role-tabs button.active > span { color: var(--welcome-amber); }
.role-panel { display: grid; grid-template-columns: .85fr 1.15fr; min-height: 310px; border: 1px solid var(--border-strong); border-radius: 0 0 7px 7px; background: var(--surface); }
.role-intro { padding: 32px; border-right: 1px solid var(--border); }
.role-icon { display: grid; place-items: center; width: 46px; height: 46px; margin-bottom: 22px; border-radius: 6px; color: var(--accent); background: var(--accent-faint); }
.role-intro > p { margin: 0 0 7px; color: var(--accent); font-size: 10px; }
.role-intro h3 { margin: 0; font-size: 23px; font-weight: 600; letter-spacing: -.025em; }
.role-desc { max-width: 390px; margin-top: 14px; color: var(--muted); font-size: 12px; line-height: 1.8; }
.role-intro ul { display: flex; flex-wrap: wrap; gap: 7px; margin: 22px 0 0; padding: 0; list-style: none; }
.role-intro li { padding: 5px 9px; border: 1px solid var(--border); border-radius: 3px; color: var(--muted); font-size: 9px; }
.role-tasks { padding: 24px 28px; }
.role-tasks header { display: flex; align-items: center; justify-content: space-between; padding-bottom: 14px; color: var(--muted); font-size: 10px; }
.role-tasks header small { color: var(--faint); font-family: var(--font-mono); font-size: 8px; }
.role-task { display: grid; grid-template-columns: 32px minmax(0, 1fr) 20px; align-items: center; min-height: 56px; border-top: 1px solid var(--border); }
.role-task > span { color: var(--faint); font-family: var(--font-mono); font-size: 9px; }
.role-task strong { font-size: 12px; font-weight: 500; }
.role-task :deep(.app-icon) { color: var(--faint); }
.role-tasks footer { display: flex; align-items: center; gap: 6px; margin-top: 13px; color: var(--faint); font-size: 9px; }
.role-tasks footer i { width: 5px; height: 5px; border-radius: 50%; background: var(--success); }
.cta-section { position: relative; display: flex; align-items: center; justify-content: space-between; gap: 24px; overflow: hidden; margin-top: 54px; padding: 28px 30px; border: 1px solid color-mix(in srgb, var(--accent) 22%, var(--border)); border-radius: 7px; background: var(--accent-faint); }
.cta-section::after { content: ''; position: absolute; right: 190px; width: 90px; height: 90px; border: 1px solid color-mix(in srgb, var(--accent) 12%, transparent); border-radius: 50%; }
.cta-section > div > span { color: var(--accent); font-family: var(--font-mono); font-size: 8px; letter-spacing: .1em; }
.cta-section h2 { margin: 7px 0 0; font-size: 22px; font-weight: 600; letter-spacing: -.025em; }
.cta-section p { margin: 7px 0 0; color: var(--muted); font-size: 11px; }
.cta-btn { position: relative; z-index: 1; display: inline-flex; align-items: center; justify-content: center; gap: 8px; flex-shrink: 0; height: 38px; padding: 0 18px; border: 1px solid var(--accent); border-radius: var(--radius-md); color: var(--surface); background: var(--accent); font-size: 12px; font-weight: 500; cursor: pointer; }
.cta-btn:hover { background: var(--accent-hover); }
@media (max-width: 760px) {
  .roles { padding: 58px 20px 48px; }
  .roles-head { align-items: flex-start; flex-direction: column; gap: 14px; }
  .role-panel { grid-template-columns: 1fr; }
  .role-intro { padding: 26px; border-right: 0; border-bottom: 1px solid var(--border); }
}
@media (max-width: 520px) {
  .roles { padding: 48px 16px 40px; }
  .roles-head h2 { font-size: 25px; }
  .role-tabs button { grid-template-columns: 18px 1fr; gap: 5px; padding: 10px; }
  .role-tabs button > span, .role-tabs button small { display: none; }
  .role-tabs button strong { font-size: 12px; }
  .role-intro, .role-tasks { padding: 22px 18px; }
  .role-tasks header small { display: none; }
  .cta-section { align-items: flex-start; flex-direction: column; margin-top: 36px; padding: 22px; }
  .cta-section::after { display: none; }
  .cta-btn { width: 100%; }
}
</style>
