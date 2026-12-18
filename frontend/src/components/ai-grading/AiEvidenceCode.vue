<script setup>
// F07 左侧学生代码 / 证据定位：浅色只读代码区，逐行渲染以便点击证据时定位并
// 高亮对应行。不执行、不编辑学生代码。支持通过 ref 调用 focusLine(line)。
import { computed, nextTick, ref, watch } from 'vue'
import AppIcon from '../ui/AppIcon.vue'

const props = defineProps({
  code: { type: String, default: '' },
  languageLabel: { type: String, default: 'Python' },
  role: { type: String, default: '学生代码' },
  highlightLines: { type: Array, default: () => [] },
  activeLine: { type: [Number, null], default: null },
})

const root = ref(null)
const copied = ref(false)
const lines = computed(() => String(props.code || '').split('\n'))
const highlightSet = computed(() => new Set((props.highlightLines || []).map(Number)))

async function copyCode() {
  const text = String(props.code || '')
  try {
    if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(text)
    else fallbackCopy(text)
    copied.value = true
    window.setTimeout(() => { copied.value = false }, 1800)
  } catch {
    try { fallbackCopy(text) } catch { /* copying is best-effort */ }
  }
}
function fallbackCopy(text) {
  const area = document.createElement('textarea')
  area.value = text
  area.style.position = 'fixed'
  area.style.opacity = '0'
  document.body.appendChild(area)
  area.select()
  const ok = document.execCommand('copy')
  area.remove()
  if (!ok) throw new Error('copy failed')
}

function focusLine(line) {
  if (!Number.isInteger(line) || line < 1 || line > lines.value.length) return
  nextTick(() => {
    const scroller = root.value?.querySelector?.('.ec-body')
    const target = root.value?.querySelector?.(`[data-code-line="${line}"]`)
    if (!target) return
    // Scroll ONLY vertically inside the code viewport. Block-level rows make
    // every source line an independent target; never move scrollLeft when a
    // long line extends beyond the visible code column.
    if (scroller && typeof scroller.scrollTo === 'function') {
      try {
        const scrollerRect = scroller.getBoundingClientRect()
        const targetRect = target.getBoundingClientRect()
        if (scroller.clientHeight > 0) {
          const centered = scroller.scrollTop + (targetRect.top - scrollerRect.top) -
            Math.max(0, (scroller.clientHeight - targetRect.height) / 2)
          scroller.scrollTo({ top: Math.max(0, centered), behavior: 'smooth' })
          return
        }
      } catch { /* fall through to scrollIntoView */ }
    }
    if (target && typeof target.scrollIntoView === 'function') {
      try { target.scrollIntoView({ block: 'center', inline: 'nearest', behavior: 'smooth' }) } catch { /* jsdom */ }
    }
  })
}

watch(() => props.activeLine, (line) => { if (line != null) focusLine(Number(line)) })

defineExpose({ focusLine })
</script>

<template>
  <div ref="root" class="ec" data-testid="ai-code-viewer">
    <div class="ec-head">
      <div class="ec-head-left">
        <span class="ec-lang">{{ languageLabel }}</span>
        <span class="ec-slash" aria-hidden="true">/</span>
        <span class="ec-role">{{ role }}</span>
      </div>
      <button type="button" class="ec-copy" :aria-label="copied ? '已复制代码' : '复制学生代码'" @click="copyCode">
        <AppIcon :name="copied ? 'check' : 'copy'" :size="15" />
        <span>{{ copied ? '已复制' : '复制' }}</span>
      </button>
    </div>
    <div class="ec-body" role="region" aria-label="学生代码（只读）" tabindex="0">
      <div class="ec-canvas">
        <div class="ec-gutter" aria-hidden="true">
          <span v-for="(_, index) in lines" :key="index">{{ index + 1 }}</span>
        </div>
        <div class="ec-code" role="presentation">
          <div
            v-for="(text, index) in lines"
            :key="index"
            class="ec-line"
            :class="{ 'is-evidence': highlightSet.has(index + 1), 'is-active': activeLine === index + 1 }"
            :data-code-line="index + 1"
          ><code class="ec-line-text">{{ text || ' ' }}</code></div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.ec { border: 1px solid var(--ta-line, #e1e4df); border-radius: 4px; background: #fff; overflow: hidden; max-width: 100%; }
.ec-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; min-height: 46px; padding: 9px 16px; border-bottom: 1px solid var(--ta-line, #e1e4df); background: #fafaf8; }
.ec-head-left { display: flex; align-items: center; gap: 9px; min-width: 0; color: #4d5a55; font-size: 12px; }
.ec-lang { color: #4d5a55; font-family: var(--ta-mono, Consolas, monospace); }
.ec-slash { color: #a0a8a3; }
.ec-role { color: var(--ta-green, #136548); font-weight: 500; }
.ec-copy { display: inline-flex; align-items: center; gap: 5px; min-height: 30px; padding: 0 7px; border: 0; border-radius: 4px; background: transparent; color: var(--ta-green, #136548); font-size: 12px; font-weight: 500; }
.ec-copy:hover { background: #edf4ef; }
.ec-body {
  --ec-line-h: 24.7px;
  max-width: 100%; max-height: 400px; overflow: auto; overscroll-behavior: contain;
  font-family: var(--ta-mono, Consolas, monospace); font-size: 13px; line-height: var(--ec-line-h);
  box-sizing: border-box;
}
.ec-canvas { display: flex; align-items: stretch; width: max-content; min-width: 100%; }
.ec-gutter {
  position: sticky; left: 0; z-index: 1; display: flex; flex-direction: column; flex: none;
  min-width: 50px; padding: 16px 12px 16px 8px; border-right: 1px solid #eef0ec; background: #fafaf8;
  color: #9aa39e; text-align: right; user-select: none; font-variant-numeric: tabular-nums; box-sizing: border-box;
}
.ec-gutter span { display: block; flex: none; height: var(--ec-line-h); line-height: var(--ec-line-h); }
.ec-code {
  flex: 1 0 auto; min-width: 0; padding: 16px 18px 16px 12px; color: #22302b;
  font: inherit; white-space: pre; tab-size: 4; box-sizing: border-box;
}
.ec-line {
  display: block; width: 100%; min-width: max-content; height: var(--ec-line-h); line-height: var(--ec-line-h);
  padding: 0 12px 0 6px; border-radius: 2px; white-space: pre; box-sizing: border-box;
}
.ec-line-text { display: block; margin: 0; padding: 0; border: 0; background: none; color: inherit; font: inherit; white-space: inherit; }
.ec-line.is-evidence { background: #e7f1e9; box-shadow: inset 2px 0 0 #7ea893; }
.ec-line.is-active { background: #cfe3d4; box-shadow: inset 3px 0 0 var(--ta-green, #136548); }
@media (prefers-reduced-motion: reduce) {
  .ec-body { scroll-behavior: auto; }
}
</style>
