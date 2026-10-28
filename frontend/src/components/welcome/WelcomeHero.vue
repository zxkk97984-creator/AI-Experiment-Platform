<script setup>
import AppIcon from '../ui/AppIcon.vue'
import WorkflowCanvas from './WorkflowCanvas.vue'
import { heroContent, heroFeatures } from '../../views/welcome/welcomeContent.js'

defineEmits(['explore', 'login'])
</script>

<template>
  <section class="hero" aria-labelledby="hero-title">
    <div class="hero-grid" aria-hidden="true"></div>
    <div class="hero-inner">
      <div class="hero-copy">
        <p class="hero-eyebrow"><span></span>{{ heroContent.eyebrow }}</p>
        <h1 id="hero-title">{{ heroContent.title }}<strong>{{ heroContent.titleAccent }}</strong></h1>
        <p class="hero-desc">{{ heroContent.description }}</p>
        <div class="hero-actions">
          <button class="btn-primary" @click="$emit('login')">{{ heroContent.primaryAction }}<AppIcon name="arrow-right" :size="15" /></button>
          <button class="btn-text" @click="$emit('explore')">{{ heroContent.secondaryAction }}<AppIcon name="chevron-down" :size="14" /></button>
        </div>
        <div class="hero-features">
          <div v-for="feature in heroFeatures" :key="feature.n">
            <span>{{ feature.n }}</span><p><strong>{{ feature.title }}</strong><small>{{ feature.description }}</small></p>
          </div>
        </div>
      </div>
      <div class="hero-workspace">
        <WorkflowCanvas />
        <p class="workspace-caption"><span>可点击的学习路径</span>课程、实验、提交与反馈彼此连接，而不是分散的工具。</p>
      </div>
    </div>
  </section>
</template>

<style scoped>
.hero { position: relative; overflow: hidden; padding: 82px 24px 76px; border-bottom: 1px solid var(--border); }
.hero-grid { position: absolute; inset: 0; pointer-events: none; background-image: linear-gradient(var(--welcome-grid) 1px, transparent 1px), linear-gradient(90deg, var(--welcome-grid) 1px, transparent 1px); background-size: 48px 48px; mask-image: linear-gradient(to right, black, transparent 58%); }
.hero::after { content: 'DAI'; position: absolute; right: -24px; bottom: -68px; color: color-mix(in srgb, var(--accent) 4%, transparent); font-family: var(--font-mono); font-size: 240px; font-weight: 700; line-height: 1; pointer-events: none; }
.hero-inner { position: relative; z-index: 1; display: grid; grid-template-columns: minmax(360px, .82fr) minmax(540px, 1.18fr); align-items: center; gap: 64px; max-width: 1280px; margin: 0 auto; }
.hero-copy { padding-bottom: 8px; }
.hero-eyebrow { display: flex; align-items: center; gap: 9px; margin: 0 0 22px; color: var(--accent); font-family: var(--font-mono); font-size: 10px; letter-spacing: .08em; }
.hero-eyebrow > span { width: 20px; height: 1px; background: var(--accent); }
.hero h1 { max-width: 520px; margin: 0; font-size: clamp(38px, 3.5vw, 52px); font-weight: 650; line-height: 1.22; letter-spacing: -.045em; }
.hero h1 strong { display: block; color: var(--accent); font-weight: inherit; }
.hero-desc { max-width: 470px; margin: 24px 0 0; color: var(--muted); font-size: 15px; line-height: 1.9; }
.hero-actions { display: flex; align-items: center; gap: 12px; margin-top: 30px; }
.hero-actions button { display: inline-flex; align-items: center; justify-content: center; gap: 8px; height: 40px; padding: 0 18px; border-radius: var(--radius-md); font-size: 13px; cursor: pointer; }
.btn-primary { border: 1px solid var(--accent); color: var(--surface); background: var(--accent); font-weight: 500; box-shadow: 0 8px 20px -14px var(--accent); transition: background .18s ease, transform .18s ease; }
.btn-primary:hover { background: var(--accent-hover); transform: translateY(-1px); }
.btn-text { border: 1px solid transparent; color: var(--fg); background: transparent; }
.btn-text:hover { color: var(--accent); background: var(--accent-faint); }
.hero-features { display: grid; grid-template-columns: repeat(2, 1fr); gap: 18px 24px; max-width: 450px; margin-top: 42px; padding-top: 24px; border-top: 1px solid var(--border-strong); }
.hero-features > div { display: flex; align-items: flex-start; gap: 10px; }
.hero-features > div > span { padding-top: 2px; color: var(--welcome-amber); font-family: var(--font-mono); font-size: 9px; }
.hero-features p { margin: 0; }
.hero-features strong, .hero-features small { display: block; }
.hero-features strong { font-size: 12px; font-weight: 600; }
.hero-features small { margin-top: 4px; color: var(--muted); font-size: 10px; }
.hero-workspace { min-width: 0; padding-top: 16px; }
.workspace-caption { display: flex; gap: 12px; margin: 28px 0 0; color: var(--faint); font-size: 10px; line-height: 1.6; }
.workspace-caption span { flex-shrink: 0; color: var(--accent); }
@media (max-width: 1080px) {
  .hero { padding-top: 64px; }
  .hero-inner { grid-template-columns: minmax(300px, .8fr) minmax(470px, 1.2fr); gap: 36px; }
  .hero h1 { font-size: 40px; }
}
@media (max-width: 900px) {
  .hero { padding: 56px 24px 64px; }
  .hero-inner { grid-template-columns: 1fr; gap: 48px; }
  .hero-copy { max-width: 620px; }
  .hero h1 { max-width: 600px; font-size: 46px; }
  .hero-desc { max-width: 580px; }
  .hero-features { max-width: 520px; }
  .hero-workspace { width: min(100%, 700px); margin: 0 auto; }
}
@media (max-width: 520px) {
  .hero { padding: 38px 16px 48px; }
  .hero-grid { background-size: 32px 32px; }
  .hero-eyebrow { margin-bottom: 18px; font-size: 9px; }
  .hero h1 { font-size: 34px; line-height: 1.28; }
  .hero-desc { margin-top: 18px; font-size: 13px; }
  .hero-actions { margin-top: 24px; }
  .hero-actions button { flex: 1; padding: 0 12px; }
  .hero-features { gap: 16px 10px; margin-top: 30px; }
  .hero-features small { line-height: 1.5; }
  .hero-inner { gap: 38px; }
  .workspace-caption { align-items: flex-start; flex-direction: column; gap: 4px; margin-top: 24px; }
}
@media (prefers-reduced-motion: reduce) { .btn-primary { transition: none; } }
</style>
