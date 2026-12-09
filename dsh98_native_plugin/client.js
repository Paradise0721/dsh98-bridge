/**
 * DSH-98 Bridge - Client half.
 *
 * Adds one entry to the left sidebar footer (beside Settings). Clicking it asks
 * the Host half to open the Tkinter management window through a loopback-only
 * route; the browser never spawns a process itself.
 */
window.__ModuleLoader__.load({
  id: 'dsh98-bridge',
  factory(require) {
    const React = require('react')
    const h = React.createElement
    const { useEffect, useState } = React

    const ICON = h(
      'svg',
      {
        viewBox: '0 0 24 24',
        width: 18,
        height: 18,
        'aria-hidden': true,
        fill: 'none',
        stroke: 'currentColor',
        strokeWidth: 1.6,
        strokeLinecap: 'round',
        strokeLinejoin: 'round',
        style: { flex: '0 0 auto' },
      },
      h('rect', { x: 2.5, y: 4, width: 19, height: 12.5, rx: 2 }),
      h('path', { d: 'M7 7.5c2.5 0 3.5 4.5 6 4.5s3.5-4.5 6-4.5' }),
      h('path', { d: 'M9 20.5h6M12 16.5v4' }),
    )

    function Dsh98SidebarEntry(props) {
      const wide = props?.wide !== false
      const [status, setStatus] = useState('idle')
      const [hover, setHover] = useState(false)
      useEffect(() => {
        if (status === 'idle' || status === 'opening') return undefined
        const timer = setTimeout(() => setStatus('idle'), 2600)
        return () => clearTimeout(timer)
      }, [status])

      const mark = status === 'opening' ? '…' : status === 'ok' ? '✓' : status === 'error' ? '!' : ''

      async function openManagement() {
        if (status === 'opening') return
        setStatus('opening')
        try {
          const response = await fetch('/dsh98/open-gui', { method: 'POST', headers: { 'Content-Type': 'application/json' } })
          const payload = await response.json().catch(() => ({}))
          setStatus(response.ok && payload.ok ? 'ok' : 'error')
        } catch {
          setStatus('error')
        }
      }

      return h(
        'button',
        {
          type: 'button',
          onClick: openManagement,
          onMouseEnter: () => setHover(true),
          onMouseLeave: () => setHover(false),
          title: 'DSH-98 Bridge 管理 / management',
          'aria-label': 'DSH-98 Bridge management',
          style: {
            display: 'flex',
            alignItems: 'center',
            gap: 8,
            width: '100%',
            padding: wide ? '6px 10px' : '6px',
            justifyContent: wide ? 'flex-start' : 'center',
            border: 'none',
            borderRadius: 6,
            background: hover ? 'var(--dsw-alias-bg-hover, rgba(0,0,0,0.06))' : 'transparent',
            color: 'var(--dsw-alias-text-secondary, currentColor)',
            font: 'inherit',
            fontSize: 13,
            cursor: 'pointer',
            textAlign: 'left',
            whiteSpace: 'nowrap',
            overflow: 'hidden',
          },
        },
        ICON,
        wide ? h('span', { style: { overflow: 'hidden', textOverflow: 'ellipsis' } }, 'DSH-98') : null,
        wide && mark ? h('span', { 'aria-live': 'polite', style: { marginLeft: 'auto', opacity: 0.8 } }, mark) : null,
      )
    }

    return {
      inject: ['slots'],
      apply(ctx) {
        ctx.slots.inject('sidebar.footer.action', () => ctx.slots.register(
          { name: 'sidebar.footer.action', id: 'dsh98-bridge', order: 20, label: 'DSH-98' },
          Dsh98SidebarEntry,
        ))
      },
    }
  },
})
