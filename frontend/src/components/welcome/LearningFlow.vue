<script setup>
defineProps({
  steps: { type: Array, required: true },
  isVisible: { type: Boolean, default: false },
})
</script>

<template>
  <section id="learning-loop" class="learning-loop" :class="{ 'loop--visible': isVisible }" aria-labelledby="loop-title">
    <div class="loop-frame">
      <header class="loop-head">
        <div><p>LEARNING LOOP / 学习路径</p><h2 id="loop-title">每一次实践，都有后续</h2></div>
        <span>从选课到复盘，学习记录与评价结果都保留在同一流程中。</span>
      </header>
      <div class="loop-track" role="list">
        <div class="loop-rail" aria-hidden="true"><div class="loop-rail-fill"></div></div>
        <div v-for="step in steps" :key="step.n" class="loop-node" role="listitem">
          <span class="node-num">{{ step.n }}</span>
          <div class="node-body"><strong class="node-title">{{ step.title }}</strong><p class="node-desc">{{ step.desc }}</p></div>
        </div>
      </div>
      <footer class="loop-note"><span>课程不是内容的终点</span><p>真正的学习发生在实践、反馈与再次尝试之间。</p></footer>
    </div>
  </section>
</template>

<style scoped>
.learning-loop { padding: 0 24px 88px; background: var(--surface); scroll-margin-top: 64px; }
.loop-frame { position: relative; overflow: hidden; max-width: 1280px; margin: 0 auto; padding: 44px 44px 30px; border-radius: 8px; color: #f4f7f5; background: var(--welcome-deep); }
.loop-frame::after { content: '05'; position: absolute; right: -12px; bottom: -54px; color: rgb(255 255 255 / 3%); font-family: var(--font-mono); font-size: 220px; font-weight: 700; line-height: 1; pointer-events: none; }
.loop-head { position: relative; z-index: 1; display: flex; align-items: flex-end; justify-content: space-between; gap: 32px; }
.loop-head p { margin: 0 0 10px; color: #b9c9c2; font-family: var(--font-mono); font-size: 9px; letter-spacing: .08em; }
.loop-head h2 { margin: 0; font-size: 30px; font-weight: 600; letter-spacing: -.03em; }
.loop-head > span { max-width: 390px; color: #b9c9c2; font-size: 12px; line-height: 1.8; }
.loop-track { position: relative; z-index: 1; display: grid; grid-template-columns: repeat(5, 1fr); margin-top: 40px; }
.loop-rail { position: absolute; top: 15px; right: 0; left: 0; height: 1px; background: rgb(255 255 255 / 14%); }
.loop-rail-fill { width: 100%; height: 100%; background: linear-gradient(90deg, #d1a367, rgb(209 163 103 / 15%)); }
.loop-node { position: relative; padding: 44px 22px 12px 0; }
.loop-node::before { content: ''; position: absolute; top: 11px; left: 0; width: 9px; height: 9px; border: 2px solid var(--welcome-deep); border-radius: 50%; background: #d1a367; box-shadow: 0 0 0 1px #d1a367; }
.node-num { position: absolute; top: 0; right: 18px; color: rgb(255 255 255 / 20%); font-family: var(--font-mono); font-size: 10px; }
.node-title { font-size: 14px; font-weight: 600; }
.node-desc { max-width: 165px; margin: 9px 0 0; color: #b9c9c2; font-size: 11px; line-height: 1.75; }
.loop-note { position: relative; z-index: 1; display: flex; align-items: center; gap: 14px; margin-top: 28px; padding-top: 20px; border-top: 1px solid rgb(255 255 255 / 10%); font-size: 10px; }
.loop-note span { color: #d1a367; }
.loop-note p { margin: 0; color: #b9c9c2; }
@media (max-width: 900px) {
  .loop-track { grid-template-columns: repeat(3, 1fr); gap: 24px 0; }
  .loop-rail { display: none; }
  .loop-node { padding-top: 34px; border-top: 1px solid rgb(255 255 255 / 14%); }
  .loop-node::before { top: -5px; }
  .node-num { top: 10px; }
}
@media (max-width: 600px) {
  .learning-loop { padding: 0 16px 56px; }
  .loop-frame { padding: 30px 22px 24px; }
  .loop-head { align-items: flex-start; flex-direction: column; gap: 14px; }
  .loop-head h2 { font-size: 25px; }
  .loop-track { grid-template-columns: 1fr; gap: 0; margin-top: 28px; }
  .loop-node { display: grid; grid-template-columns: 32px 1fr; gap: 10px; padding: 18px 0; border-top: 0; border-left: 1px solid rgb(255 255 255 / 14%); }
  .loop-node::before { top: 24px; left: -5px; }
  .node-num { position: static; padding-left: 14px; color: #d1a367; }
  .node-desc { max-width: none; }
  .loop-note { align-items: flex-start; flex-direction: column; gap: 5px; }
}
</style>
