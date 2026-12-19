// Shared overlay stack, scroll lock, floating menu registry, and viewport positioning
// for WsDialog, WsDrawer, WsSelect, WsSearchSelect, WsActionMenu, WsDateTimeField, and WsGlobalSearch.

const layerStack = []
let scrollLockCount = 0
let previousBodyOverflow = ''
let activeFloatingClose = null

export function getOverlayTarget() {
  if (typeof document !== 'undefined' && document.getElementById('app-overlay-root')) {
    return '#app-overlay-root'
  }
  return 'body'
}

export function lockBodyScroll() {
  if (typeof document === 'undefined') return
  if (scrollLockCount === 0) {
    previousBodyOverflow = document.body.style.overflow
  }
  document.body.style.overflow = 'hidden'
  scrollLockCount += 1
}

export function unlockBodyScroll() {
  if (typeof document === 'undefined') return
  scrollLockCount = Math.max(0, scrollLockCount - 1)
  if (scrollLockCount === 0) {
    document.body.style.overflow = previousBodyOverflow
  }
}

export function pushOverlayLayer(token) {
  if (!layerStack.includes(token)) layerStack.push(token)
}

export function popOverlayLayer(token) {
  const index = layerStack.indexOf(token)
  if (index >= 0) layerStack.splice(index, 1)
}

export function isTopOverlayLayer(token) {
  return Boolean(token) && layerStack.at(-1) === token
}

export function getOverlayLayerZIndex(token, base = 1000) {
  const index = layerStack.indexOf(token)
  return base + Math.max(0, index) * 2
}

export function hasOpenOverlayLayer() {
  return layerStack.length > 0
}

export function registerFloatingMenu(closeFn) {
  if (activeFloatingClose && activeFloatingClose !== closeFn) {
    try { activeFloatingClose() } catch { /* ignore stale listener */ }
  }
  activeFloatingClose = closeFn
}

export function unregisterFloatingMenu(closeFn) {
  if (activeFloatingClose === closeFn) activeFloatingClose = null
}

export function getFocusableElements(container) {
  if (!container) return []
  const selector = [
    'button:not(:disabled)',
    '[href]',
    'input:not(:disabled):not([type="hidden"])',
    'select:not(:disabled)',
    'textarea:not(:disabled)',
    '[tabindex]:not([tabindex="-1"])',
  ].join(', ')
  const nodes = [...container.querySelectorAll(selector)].filter(
    node => !node.closest('[inert]') && !node.closest('[hidden]') && node.getAttribute('aria-hidden') !== 'true',
  )
  // Ensure strict DOM order across selector engines (e.g., jsdom/nwsapi comma lists with :not()).
  nodes.sort((a, b) => (a === b ? 0 : (a.compareDocumentPosition(b) & 4 ? -1 : 1)))
  const rendered = nodes.filter(node => node.getClientRects().length > 0)
  return rendered.length ? rendered : nodes
}

export function trapFocusInContainer(event, container) {
  const nodes = getFocusableElements(container)
  if (!nodes.length) {
    event.preventDefault()
    container?.focus?.()
    return
  }
  const first = nodes[0]
  const last = nodes.at(-1)
  const current = document.activeElement
  if (event.shiftKey) {
    if (current === first || current === container || !container?.contains(current)) {
      event.preventDefault()
      last.focus()
    }
  } else if (current === last || !container?.contains(current)) {
    event.preventDefault()
    first.focus()
  }
}

export function getViewportBounds() {
  const vv = typeof window !== 'undefined' ? window.visualViewport : null
  if (vv && Number.isFinite(vv.width) && Number.isFinite(vv.height) && vv.width > 0 && vv.height > 0) {
    return {
      left: vv.offsetLeft || 0,
      top: vv.offsetTop || 0,
      width: vv.width,
      height: vv.height,
    }
  }
  return {
    left: 0,
    top: 0,
    width: typeof window !== 'undefined' ? window.innerWidth : 1024,
    height: typeof window !== 'undefined' ? window.innerHeight : 768,
  }
}

export function computeFloatingPlacement(
  triggerEl,
  {
    width = null,
    minWidth = 180,
    maxWidth = null,
    estimatedHeight = 240,
    flipThreshold = 190,
    maxHeight = 340,
    minHeight = 120,
    gap = 6,
    edge = 12,
    align = 'left',
  } = {},
) {
  if (!triggerEl) return {}
  const rect = triggerEl.getBoundingClientRect()
  const vp = getViewportBounds()
  const availWidth = Math.max(120, vp.width - edge * 2)
  let resolvedWidth = width != null ? width : Math.max(minWidth, rect.width)
  if (maxWidth != null) resolvedWidth = Math.min(resolvedWidth, maxWidth)
  resolvedWidth = Math.min(resolvedWidth, availWidth)

  const vpBottom = vp.top + vp.height
  const vpRight = vp.left + vp.width
  const below = vpBottom - rect.bottom - edge
  const above = rect.top - vp.top - edge
  const placeAbove = below < Math.min(estimatedHeight, flipThreshold) && above > below

  const rawLeft = align === 'right' ? rect.right - resolvedWidth : rect.left
  const left = Math.max(vp.left + edge, Math.min(rawLeft, vpRight - resolvedWidth - edge))
  const availableVertical = (placeAbove ? above : below) - gap
  const resolvedMaxHeight = Math.max(minHeight, Math.min(maxHeight, availableVertical))

  if (placeAbove) {
    const bottom = Math.max(edge, window.innerHeight - rect.top + gap)
    return {
      position: 'fixed',
      left: `${Math.round(left)}px`,
      width: `${Math.round(resolvedWidth)}px`,
      top: 'auto',
      bottom: `${Math.round(bottom)}px`,
      maxHeight: `${Math.round(resolvedMaxHeight)}px`,
    }
  }
  const top = Math.max(vp.top + edge, rect.bottom + gap)
  return {
    position: 'fixed',
    left: `${Math.round(left)}px`,
    width: `${Math.round(resolvedWidth)}px`,
    top: `${Math.round(top)}px`,
    bottom: 'auto',
    maxHeight: `${Math.round(resolvedMaxHeight)}px`,
  }
}

export function bindViewportReposition(handler) {
  window.addEventListener('resize', handler)
  window.addEventListener('scroll', handler, true)
  const vv = window.visualViewport
  vv?.addEventListener?.('resize', handler)
  vv?.addEventListener?.('scroll', handler)
  return () => {
    window.removeEventListener('resize', handler)
    window.removeEventListener('scroll', handler, true)
    vv?.removeEventListener?.('resize', handler)
    vv?.removeEventListener?.('scroll', handler)
  }
}
