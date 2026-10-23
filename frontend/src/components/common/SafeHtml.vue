<script>
import { h } from 'vue'
import { sanitizeHtml } from '../../utils/sanitize.js'

export default {
  name: 'SafeHtml',
  inheritAttrs: false,
  props: {
    html: { type: String, default: '' },
    tag: { type: String, default: 'div' },
  },
  setup(props, { attrs }) {
    return () => h(props.tag, { ...attrs, innerHTML: sanitizeHtml(props.html) })
  },
}
</script>
