<script setup>
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { basicSetup } from 'codemirror'
import { EditorState, Compartment } from '@codemirror/state'
import { EditorView, keymap, placeholder as editorPlaceholder } from '@codemirror/view'
import { python } from '@codemirror/lang-python'
import AppIcon from '../ui/AppIcon.vue'

const props = defineProps({
  modelValue: { type: String, default: '' },
  starterCode: { type: String, default: '' },
  readonly: Boolean,
  disabled: Boolean,
  label: { type: String, default: '作答代码' },
  filename: { type: String, default: '练习.py' },
  showReset: { type: Boolean, default: true },
  placeholder: { type: String, default: '在此编写 Python 代码' },
})
const emit = defineEmits(['update:modelValue', 'submit', 'reset'])

const host = ref(null)
const fullscreen = ref(false)
const editable = new Compartment()
let editor

const editing = () => [
  EditorState.readOnly.of(props.readonly || props.disabled),
  EditorView.editable.of(!props.readonly && !props.disabled),
]

onMounted(() => {
  editor = new EditorView({
    parent: host.value,
    state: EditorState.create({
      doc: props.modelValue,
      extensions: [
        basicSetup,
        python(),
        editable.of(editing()),
        editorPlaceholder(props.placeholder),
        EditorView.contentAttributes.of({ 'aria-label': props.label }),
        keymap.of([
          {
            key: 'Mod-Enter',
            run: () => {
              if (!props.readonly && !props.disabled) emit('submit')
              return true
            },
          },
        ]),
        EditorView.updateListener.of((update) => {
          if (update.docChanged && update.state.doc.toString() !== props.modelValue) {
            emit('update:modelValue', update.state.doc.toString())
          }
        }),
        EditorView.theme({
          '&': {
            height: '100%',
            fontSize: '14px',
            backgroundColor: 'var(--ws-canvas, #ffffff)',
            color: 'var(--ws-ink, #222a29)',
          },
          '&.cm-focused': {
            outline: 'none',
          },
          '.cm-scroller': {
            overflow: 'auto',
            fontFamily: 'var(--ws-font-mono, var(--font-mono))',
            lineHeight: '1.7',
          },
          '.cm-content': {
            padding: '12px 0',
            caretColor: 'var(--ws-primary, #136548)',
          },
          '.cm-gutters': {
            backgroundColor: 'var(--ws-surface-subtle, #f6f6f2)',
            color: 'var(--ws-faint, #687570)',
            borderRight: '1px solid var(--ws-border, #e1e4df)',
          },
          '.cm-activeLineGutter': {
            backgroundColor: '#eceee9',
            color: 'var(--ws-ink, #222a29)',
          },
          '.cm-activeLine': {
            backgroundColor: '#f7f8f5',
          },
          '.cm-selectionBackground, ::selection': {
            backgroundColor: '#d7e6db',
          },
          '&.cm-focused .cm-selectionBackground': {
            backgroundColor: '#cde1d2',
          },
        }),
      ],
    }),
  })
})

watch(() => props.modelValue, (value) => {
  if (editor && value !== editor.state.doc.toString()) {
    editor.dispatch({ changes: { from: 0, to: editor.state.doc.length, insert: value } })
  }
})

watch(() => [props.readonly, props.disabled], () => {
  editor?.dispatch({ effects: editable.reconfigure(editing()) })
})

watch(fullscreen, () => requestAnimationFrame(() => editor?.requestMeasure()))

onBeforeUnmount(() => editor?.destroy())

function captureSelection() {
  if (!editor) return null
  const { anchor, head } = editor.state.selection.main
  return { anchor, head }
}

function focusEditor() {
  editor?.focus()
}

function restoreFocus(selection = null) {
  if (!editor) return
  if (selection && Number.isInteger(selection.anchor) && Number.isInteger(selection.head)) {
    const max = editor.state.doc.length
    const anchor = Math.min(Math.max(0, selection.anchor), max)
    const head = Math.min(Math.max(0, selection.head), max)
    editor.dispatch({ selection: { anchor, head }, scrollIntoView: true })
  }
  editor.focus()
}

defineExpose({ focusEditor, captureSelection, restoreFocus })
</script>

<template>
  <div class="practice-editor" :class="{ fullscreen }" @keydown.esc="fullscreen = false">
    <div class="editor-toolbar">
      <div class="editor-title">
        <span class="editor-filename">{{ filename || label }}</span>
      </div>
      <div class="editor-actions">
        <span class="editor-lang">Python</span>
        <button
          v-if="!readonly && showReset"
          type="button"
          class="ws-btn ws-btn-text ws-btn-sm"
          :disabled="disabled"
          @click="emit('reset')"
        >
          重置
        </button>
        <button
          type="button"
          class="ws-icon-btn editor-fs-btn"
          :aria-pressed="fullscreen"
          :aria-label="fullscreen ? '退出全屏' : '全屏编辑'"
          :title="fullscreen ? '退出全屏' : '全屏'"
          @click="fullscreen = !fullscreen"
        >
          <AppIcon :name="fullscreen ? 'contract-left' : 'expand-right'" :size="16" aria-hidden="true" />
        </button>
      </div>
    </div>
    <div ref="host" class="editor-body" :class="{ readonly }"></div>
    <div v-if="!readonly" class="editor-hint">
      Ctrl/⌘ + Enter 提交 · Ctrl/⌘ + Z 撤销 · Tab 切换焦点
    </div>
  </div>
</template>

<style scoped>
.practice-editor {
  min-width: 0;
  overflow: hidden;
  border: 1px solid var(--ws-border, var(--border));
  border-radius: var(--ws-radius, 4px);
  background: var(--ws-canvas, var(--surface));
  transition: border-color var(--ws-duration, 150ms) ease;
}

.practice-editor:focus-within {
  border-color: var(--ws-primary, var(--accent));
}

.practice-editor.fullscreen {
  position: fixed;
  inset: 12px;
  z-index: 60;
  display: flex;
  flex-direction: column;
  box-shadow: var(--ws-shadow-dialog, 0 24px 68px rgb(16 33 26 / 22%));
}

.editor-toolbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  min-height: 40px;
  padding: 4px 10px 4px 14px;
  border-bottom: 1px solid var(--ws-border, var(--border));
  background: var(--ws-surface-subtle, var(--surface-subtle));
}

.editor-title {
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 8px;
}

.editor-filename {
  color: var(--ws-primary, var(--accent));
  font-size: 13px;
  font-weight: 600;
  font-family: var(--ws-font-mono, var(--font-mono));
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.editor-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}

.editor-lang {
  color: var(--ws-muted, var(--muted));
  font-size: 12px;
  font-family: var(--ws-font-mono, var(--font-mono));
}

.editor-fs-btn {
  width: 30px;
  height: 30px;
  min-width: 30px;
  min-height: 30px;
}

.editor-body {
  height: 380px;
  min-width: 0;
}

.editor-body.readonly {
  height: 240px;
}

.fullscreen .editor-body {
  flex: 1;
  min-height: 0;
}

.editor-hint {
  padding: 7px 14px;
  font-size: 12px;
  color: var(--ws-muted, var(--muted));
  border-top: 1px solid var(--ws-border, var(--border));
  background: var(--ws-canvas, var(--surface));
}

@media (max-width: 720px) {
  .editor-body {
    height: 280px;
  }
  .editor-toolbar {
    padding: 4px 8px 4px 12px;
  }
  .editor-fs-btn {
    width: 36px;
    height: 36px;
    min-width: 36px;
    min-height: 36px;
  }
}
</style>
