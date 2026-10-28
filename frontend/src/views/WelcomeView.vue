<script setup>
import { useRouter } from 'vue-router'
import AppIcon from '../components/ui/AppIcon.vue'
import { learningSteps, navLinks } from './welcome/welcomeContent.js'
import WelcomeHero from '../components/welcome/WelcomeHero.vue'
import CapabilityShowcase from '../components/welcome/CapabilityShowcase.vue'
import LearningFlow from '../components/welcome/LearningFlow.vue'
import RoleShowcase from '../components/welcome/RoleShowcase.vue'

const router = useRouter()

function goLogin() {
  router.push('/login')
}

function scrollTo(id) {
  const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches
  document.getElementById(id)?.scrollIntoView({ behavior: reduceMotion ? 'auto' : 'smooth', block: 'start' })
}
</script>

<template>
  <div class="welcome-page">
    <header class="w-nav">
      <div class="w-nav-inner">
        <button class="w-nav-brand" aria-label="返回欢迎页顶部" @click="scrollTo('welcome-top')">
          <span class="w-brand-mark">D</span><span class="w-brand-copy"><strong>人工智能</strong><small>基础实验平台</small></span>
        </button>
        <nav class="w-nav-links" aria-label="页面导航">
          <button v-for="link in navLinks" :key="link.id" @click="scrollTo(link.id)">{{ link.label }}</button>
        </nav>
        <span class="w-nav-edition">DAI / 2026</span>
        <button class="w-nav-login" @click="goLogin">进入平台<AppIcon name="arrow-right" :size="14" /></button>
      </div>
    </header>

    <main id="welcome-top">
      <WelcomeHero @explore="scrollTo('capabilities')" @login="goLogin" />
      <CapabilityShowcase />
      <LearningFlow :steps="learningSteps" :is-visible="true" />
      <RoleShowcase @login="goLogin" />
    </main>

    <footer class="w-footer">
      <div><span>人工智能基础实验平台</span><span>课程 · 实验 · 评价</span><span>© 2026 DAI Experiment Platform</span></div>
    </footer>
  </div>
</template>

<style scoped>
.welcome-page { --welcome-grid: color-mix(in srgb, var(--accent) 7%, transparent); --welcome-amber: #a66f38; --welcome-deep: #173f35; --welcome-shadow: 0 28px 70px -46px rgb(20 48 40 / 45%); min-height: 100vh; color: var(--fg); background: var(--bg); font-family: var(--font-body); -webkit-font-smoothing: antialiased; }
.welcome-page button { font-family: inherit; }
.welcome-page button:focus-visible { outline: 2px solid var(--accent); outline-offset: 3px; }
.w-nav { position: sticky; top: 0; z-index: 20; height: 64px; border-bottom: 1px solid var(--border); background: color-mix(in srgb, var(--surface) 92%, transparent); backdrop-filter: blur(14px); }
.w-nav-inner { display: flex; align-items: center; gap: 30px; max-width: 1280px; height: 100%; margin: 0 auto; padding: 0 24px; }
.w-nav-brand { display: flex; align-items: center; gap: 10px; padding: 0; border: 0; color: inherit; background: transparent; text-align: left; cursor: pointer; }
.w-brand-mark { display: grid; place-items: center; width: 30px; height: 30px; border-radius: 4px; color: var(--surface); background: var(--accent); font-family: var(--font-display); font-size: 18px; }
.w-brand-copy { display: flex; flex-direction: column; gap: 1px; }
.w-brand-copy strong { color: var(--accent); font-family: var(--font-display); font-size: 17px; line-height: 1.1; }
.w-brand-copy small { color: var(--muted); font-size: 9px; letter-spacing: .08em; }
.w-nav-links { display: flex; align-self: stretch; gap: 26px; margin-left: auto; }
.w-nav-links button { position: relative; padding: 0 2px; border: 0; color: var(--muted); background: transparent; font-size: 12px; cursor: pointer; }
.w-nav-links button:hover { color: var(--accent); }
.w-nav-links button::after { content: ''; position: absolute; right: 0; bottom: 0; left: 0; height: 2px; background: var(--accent); transform: scaleX(0); transition: transform .18s ease; }
.w-nav-links button:hover::after { transform: scaleX(1); }
.w-nav-edition { padding-left: 24px; border-left: 1px solid var(--border); color: var(--faint); font-family: var(--font-mono); font-size: 9px; }
.w-nav-login { display: inline-flex; align-items: center; gap: 6px; height: 34px; padding: 0 14px; border: 1px solid var(--accent); border-radius: var(--radius-md); color: var(--surface); background: var(--accent); font-size: 12px; font-weight: 500; cursor: pointer; }
.w-nav-login:hover { background: var(--accent-hover); }
.w-footer { border-top: 1px solid var(--border); background: var(--bg); }
.w-footer > div { display: grid; grid-template-columns: 1fr auto 1fr; gap: 16px; max-width: 1280px; margin: 0 auto; padding: 22px 24px; color: var(--faint); font-size: 10px; }
.w-footer > div > span:nth-child(2) { color: var(--muted); }
.w-footer > div > span:last-child { text-align: right; }
@media (max-width: 800px) {
  .w-nav-edition { display: none; }
}
@media (max-width: 720px) {
  .w-nav-inner { gap: 16px; padding: 0 16px; }
  .w-nav-links { display: none; }
  .w-nav-login { margin-left: auto; }
  .w-footer > div { grid-template-columns: 1fr; padding: 18px 16px; }
  .w-footer > div > span:last-child { text-align: left; }
}
@media (prefers-reduced-motion: reduce) { .w-nav-links button::after { transition: none; } }
</style>
