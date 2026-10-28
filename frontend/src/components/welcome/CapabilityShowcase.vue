<script setup>
import { computed, ref } from 'vue'
import AppIcon from '../ui/AppIcon.vue'
import CapabilityVisual from './CapabilityVisual.vue'
import { capabilities } from '../../views/welcome/welcomeContent.js'

const activeId = ref(capabilities[0].id)
const activeCapability = computed(() => capabilities.find(item => item.id === activeId.value) || capabilities[0])
</script>

<template>
  <section id="capabilities" class="cap" aria-labelledby="cap-title">
    <div class="cap-inner">
      <header class="section-head">
        <div><p>PLATFORM CAPABILITIES / 平台能力</p><h2 id="cap-title">功能围绕教学任务组织</h2></div>
        <span>不是彼此割裂的工具集合。每一项能力，都在学习路径中有明确的位置。</span>
      </header>

      <div class="cap-workspace">
        <div class="cap-tabs" role="tablist" aria-label="平台能力导览">
          <button
            v-for="(item, index) in capabilities"
            :key="item.id"
            role="tab"
            aria-controls="capability-panel"
            :aria-selected="activeId === item.id"
            :class="{ active: activeId === item.id }"
            @click="activeId = item.id"
          >
            <span class="cap-number">0{{ index + 1 }}</span>
            <span class="cap-tab-copy"><strong>{{ item.title }}</strong><small>{{ item.label }}</small></span>
            <AppIcon name="arrow-right" :size="15" />
          </button>
        </div>

        <div id="capability-panel" class="cap-panel" role="tabpanel" aria-live="polite">
          <CapabilityVisual :id="activeCapability.id" />
          <div class="cap-detail">
            <div><span>{{ activeCapability.label }}</span><h3>{{ activeCapability.title }}</h3><p>{{ activeCapability.summary }}</p></div>
            <ul><li v-for="point in activeCapability.points" :key="point"><AppIcon name="check" :size="13" />{{ point }}</li></ul>
          </div>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.cap { padding: 80px 24px 88px; background: var(--surface); scroll-margin-top: 64px; }
.cap-inner { max-width: 1280px; margin: 0 auto; }
.section-head { display: flex; align-items: flex-end; justify-content: space-between; gap: 40px; margin-bottom: 38px; }
.section-head p { margin: 0 0 10px; color: var(--accent); font-family: var(--font-mono); font-size: 9px; letter-spacing: .08em; }
.section-head h2 { margin: 0; font-size: 30px; font-weight: 650; letter-spacing: -.035em; }
.section-head > span { max-width: 400px; color: var(--muted); font-size: 12px; line-height: 1.8; }
.cap-workspace { display: grid; grid-template-columns: 310px minmax(0, 1fr); gap: 42px; align-items: start; }
.cap-tabs { border-top: 1px solid var(--border-strong); }
.cap-tabs button { display: grid; grid-template-columns: 28px minmax(0, 1fr) 18px; align-items: center; gap: 10px; width: 100%; min-height: 82px; padding: 14px 12px; border: 0; border-bottom: 1px solid var(--border); color: var(--fg); background: transparent; text-align: left; cursor: pointer; transition: background .18s ease, padding .18s ease; }
.cap-tabs button:hover { background: var(--bg); }
.cap-tabs button.active { padding-left: 18px; color: var(--accent); background: var(--accent-faint); box-shadow: inset 2px 0 var(--accent); }
.cap-number { color: var(--faint); font-family: var(--font-mono); font-size: 9px; }
.cap-tabs button.active .cap-number { color: var(--welcome-amber); }
.cap-tab-copy strong, .cap-tab-copy small { display: block; }
.cap-tab-copy strong { font-size: 14px; font-weight: 600; }
.cap-tab-copy small { margin-top: 5px; color: var(--muted); font-size: 10px; }
.cap-tabs button > :deep(.app-icon) { color: var(--faint); opacity: 0; transform: translateX(-4px); transition: opacity .18s ease, transform .18s ease; }
.cap-tabs button.active > :deep(.app-icon) { color: var(--accent); opacity: 1; transform: translateX(0); }
.cap-panel { min-width: 0; }
.cap-detail { display: grid; grid-template-columns: minmax(0, 1fr) 300px; gap: 28px; margin-top: 24px; }
.cap-detail > div > span { color: var(--accent); font-size: 10px; }
.cap-detail h3 { margin: 7px 0 8px; font-size: 18px; font-weight: 600; }
.cap-detail p { max-width: 520px; margin: 0; color: var(--muted); font-size: 12px; line-height: 1.8; }
.cap-detail ul { margin: 0; padding: 0; list-style: none; }
.cap-detail li { display: flex; align-items: flex-start; gap: 7px; padding: 6px 0; color: var(--muted); font-size: 10px; line-height: 1.5; }
.cap-detail li :deep(.app-icon) { flex-shrink: 0; margin-top: 1px; color: var(--accent); }
@media (max-width: 960px) {
  .cap-workspace { grid-template-columns: 240px minmax(0, 1fr); gap: 26px; }
  .cap-detail { grid-template-columns: 1fr; gap: 14px; }
}
@media (max-width: 760px) {
  .cap { padding: 56px 20px 64px; }
  .section-head { align-items: flex-start; flex-direction: column; gap: 14px; margin-bottom: 28px; }
  .section-head h2 { font-size: 26px; }
  .cap-workspace { grid-template-columns: 1fr; gap: 24px; }
  .cap-tabs { display: grid; grid-template-columns: repeat(4, minmax(130px, 1fr)); overflow-x: auto; border: 1px solid var(--border); border-radius: 5px; }
  .cap-tabs button { grid-template-columns: 1fr; gap: 4px; min-height: 74px; padding: 10px 12px; border-bottom: 0; border-left: 1px solid var(--border); }
  .cap-tabs button:first-child { border-left: 0; }
  .cap-tabs button > :deep(.app-icon), .cap-tab-copy small { display: none; }
  .cap-tabs button.active { padding-left: 12px; box-shadow: inset 0 -2px var(--accent); }
}
@media (max-width: 520px) {
  .cap { padding: 48px 16px 56px; }
  .section-head h2 { font-size: 24px; }
  .cap-tabs { grid-template-columns: repeat(4, minmax(112px, 1fr)); }
  .cap-detail { margin-top: 20px; }
}
@media (prefers-reduced-motion: reduce) { .cap-tabs button, .cap-tabs button > :deep(.app-icon) { transition: none; } }
</style>
