<script setup>
import { computed, ref } from 'vue'

const props = defineProps({
  code: { type: String, required: true },
  language: { type: String, default: 'python' },
  filename: { type: String, default: 'main.py' },
  // Optional explicit runtime label (e.g. "Python 3.12.13"). Never default a
  // Python version here: old submissions without a bound runtime stay "Python".
  languageLabel: { type: String, default: '' },
  version: { type: [String, Number, null], default: null },
  // Optional context line shown after the language, e.g. "本次运行环境".
  role: { type: String, default: '' },
})

const copied = ref(false)

const lines = computed(() => {
  return (props.code || '').split('\n')
})

const langLabel = computed(() => {
  const map = {
    python: 'Python',
    javascript: 'JavaScript',
    bash: 'Bash',
    shell: 'Shell',
    html: 'HTML',
    css: 'CSS',
    json: 'JSON',
    yaml: 'YAML',
    sql: 'SQL',
    text: 'Text',
  }
  const base = (props.languageLabel || '').trim() || map[props.language] || String(props.language || '').toUpperCase()
  const version = props.version == null ? '' : String(props.version).trim()
  if (!version || base.includes(version)) return base
  return `${base} ${version}`
})

async function handleCopy() {
  try {
    await navigator.clipboard.writeText(props.code)
    copied.value = true
    setTimeout(() => { copied.value = false }, 2000)
  } catch {
    const ta = document.createElement('textarea')
    ta.value = props.code
    ta.style.position = 'fixed'; ta.style.opacity = '0'
    document.body.appendChild(ta)
    ta.select()
    document.execCommand('copy')
    document.body.removeChild(ta)
    copied.value = true
    setTimeout(() => { copied.value = false }, 2000)
  }
}
</script>

<template>
  <div class="code-block" data-code-theme="light">
    <div class="cb-toolbar">
      <div class="cb-toolbar-left">
        <span v-if="filename" class="cb-filename">{{ filename }}</span>
        <span v-if="filename && (langLabel || role)" class="cb-sep" aria-hidden="true">/</span>
        <span class="cb-lang">{{ langLabel }}</span>
        <template v-if="role">
          <span class="cb-sep" aria-hidden="true">/</span>
          <span class="cb-role">{{ role }}</span>
        </template>
      </div>
      <button type="button" class="cb-copy" :aria-label="copied ? '已复制代码' : `复制${langLabel}代码`" @click="handleCopy" :class="{ copied: copied }">
        <svg v-if="!copied" width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">
          <rect x="5.5" y="5.5" width="8" height="9" rx="1" />
          <path d="M2.5 10.5V2.5h8" />
        </svg>
        <svg v-else width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">
          <path d="M3 8l3.5 3.5L13 5" />
        </svg>
        <span>{{ copied ? '已复制' : '复制' }}</span>
      </button>
    </div>

    <div class="cb-body">
      <div class="cb-gutter" aria-hidden="true">
        <span v-for="(_, i) in lines" :key="i" class="cb-ln">{{ i + 1 }}</span>
      </div>
      <pre class="cb-code"><code>{{ code }}</code></pre>
    </div>
  </div>
</template>

<style scoped>
.code-block {
  border: 1px solid var(--border);
  border-left: 3px solid var(--accent);
  border-radius: var(--radius-md);
  overflow: hidden;
  background: var(--surface);
  margin: 20px 0;
  max-width: 100%;
  box-shadow: var(--shadow-xs);
}

.cb-toolbar {
  display: flex; align-items: center; justify-content: space-between;
  padding: 10px 16px;
  background: var(--surface-sunken);
  border-bottom: 1px solid var(--border);
}

.cb-toolbar-left {
  display: flex; align-items: center; flex-wrap: wrap; gap: 6px 10px; min-width: 0;
}

.cb-filename {
  font-size: 11px; font-weight: 500;
  color: var(--muted);
  font-family: var(--font-mono);
}

.cb-lang {
  font-size: 12px; font-weight: 500;
  color: #4d5a55;
  font-family: var(--font-mono);
}
.cb-sep { color: #a0a8a3; font-size: 11px; }
.cb-role {
  font-size: 12px; font-weight: 500; color: var(--ta-green, #136548);
  font-family: var(--ta-body-font, "Noto Sans SC", "Microsoft YaHei", sans-serif);
}

.cb-copy {
  display: inline-flex; align-items: center; gap: 5px;
  padding: 4px 10px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  color: var(--muted);
  font-size: 11px; font-weight: 500;
  cursor: pointer;
  transition: all var(--duration-fast) var(--ease-out);
  flex-shrink: 0;
}
.cb-copy:hover {
  background: var(--accent-soft);
  border-color: var(--accent-soft);
  color: var(--accent);
}
.cb-copy.copied {
  color: var(--success);
  border-color: oklch(0.55 0.13 150 / 0.3);
  background: var(--success-bg);
}

.cb-body {
  display: flex;
  overflow-x: auto;
}

.cb-gutter {
  display: flex; flex-direction: column;
  width: 44px; flex-shrink: 0;
  padding: 16px 12px;
  text-align: right;
  color: var(--faint);
  user-select: none;
  border-right: 1px solid var(--border);
  background: var(--surface-sunken);
  font-family: 'JetBrains Mono', var(--font-mono);
  font-size: 13px; line-height: 1.7;
}
.cb-ln { display: block; }

.cb-code {
  flex: 1; margin: 0;
  padding: 16px 20px;
  font-family: 'JetBrains Mono', var(--font-mono);
  font-size: 13px; line-height: 1.7;
  color: var(--fg);
  white-space: pre;
  overflow-x: auto;
  tab-size: 4;
  background: transparent;
  border: none; border-radius: 0;
}
.cb-code code {
  font-family: inherit; font-size: inherit;
  color: inherit; background: none; padding: 0;
  border: none;
}
</style>
