<script setup>
import { onMounted, onBeforeUnmount, ref, watch } from 'vue'
import { basicSetup } from 'codemirror'
import { EditorState, Compartment } from '@codemirror/state'
import { EditorView, keymap, placeholder as editorPlaceholder } from '@codemirror/view'
import { python } from '@codemirror/lang-python'
const props = defineProps({ modelValue: { type: String, default: '' }, starterCode: { type: String, default: '' }, readonly: Boolean, disabled: Boolean, label: { type: String, default: '作答代码' }, placeholder: { type: String, default: '在此编写 Python 代码' } })
const emit = defineEmits(['update:modelValue', 'submit', 'reset'])
const host = ref(null), fullscreen = ref(false)
const editable = new Compartment()
let editor
const editing = () => [EditorState.readOnly.of(props.readonly || props.disabled), EditorView.editable.of(!props.readonly && !props.disabled)]
onMounted(() => {
  editor = new EditorView({ parent: host.value, state: EditorState.create({ doc: props.modelValue, extensions: [
    basicSetup, python(), editable.of(editing()), editorPlaceholder(props.placeholder),
    EditorView.contentAttributes.of({ 'aria-label': props.label }),
    keymap.of([{ key: 'Mod-Enter', run: () => { if (!props.readonly && !props.disabled) emit('submit'); return true } }]),
    EditorView.updateListener.of(update => { if (update.docChanged && update.state.doc.toString() !== props.modelValue) emit('update:modelValue', update.state.doc.toString()) }),
    EditorView.theme({ '&': { height: '100%', fontSize: '14px' }, '.cm-scroller': { overflow: 'auto', fontFamily: 'var(--font-mono)' }, '.cm-content': { padding: '12px 0' }, '.cm-gutters': { backgroundColor: 'var(--surface-subtle)', color: 'var(--muted)', borderColor: 'var(--border)' } }),
  ] }) })
})
watch(() => props.modelValue, value => { if (editor && value !== editor.state.doc.toString()) editor.dispatch({ changes: { from: 0, to: editor.state.doc.length, insert: value } }) })
watch(() => [props.readonly, props.disabled], () => editor?.dispatch({ effects: editable.reconfigure(editing()) }))
watch(fullscreen, () => requestAnimationFrame(() => editor?.requestMeasure()))
onBeforeUnmount(() => editor?.destroy())
function focusEditor() { editor?.focus() }
defineExpose({ focusEditor })
</script>
<template>
  <div class="practice-editor" :class="{ fullscreen }" @keydown.esc="fullscreen = false">
    <div class="editor-toolbar">
      <strong>{{ label }} <small>Python</small></strong>
      <div class="editor-actions">
        <button v-if="!readonly" type="button" class="btn btn-ghost btn-sm" :disabled="disabled" @click="emit('reset')">重置</button>
        <button type="button" class="btn btn-ghost btn-sm" :aria-pressed="fullscreen" @click="fullscreen = !fullscreen">{{ fullscreen ? '退出全屏' : '全屏' }}</button>
      </div>
    </div>
    <div ref="host" class="editor-body" :class="{ readonly }"></div>
    <div v-if="!readonly" class="editor-hint">Ctrl/⌘ + Enter 提交 · Ctrl/⌘ + Z 撤销 · Tab 切换焦点</div>
  </div>
</template>
<style scoped>
.practice-editor { min-width: 0; overflow: hidden; border: 1px solid var(--border); border-radius: var(--radius-lg); background: var(--surface); }
.practice-editor.fullscreen { position: fixed; inset: 12px; z-index: 50; display: flex; flex-direction: column; box-shadow: 0 0 0 100vmax #0008; }
.editor-toolbar { display: flex; justify-content: space-between; align-items: center; gap: 8px; padding: 8px 12px; border-bottom: 1px solid var(--border); background: var(--surface-subtle); }
.editor-toolbar small { color: var(--muted); font-weight: 400; margin-left: 8px; }
.editor-actions { display: flex; gap: 4px; }
.editor-body { height: 360px; min-width: 0; }
.editor-body.readonly { height: 240px; }
.fullscreen .editor-body { flex: 1; min-height: 0; }
.editor-hint { padding: 8px 12px; font-size: 12px; color: var(--muted); border-top: 1px solid var(--border); }
@media (max-width: 640px) { .editor-body { height: 260px; } .editor-toolbar { padding: 6px 8px; } .editor-hint { font-size: 11px; } }
</style>
