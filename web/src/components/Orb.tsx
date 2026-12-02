import { useEffect, useRef } from 'react'
import type { Thumb } from '../types'

/* Mochi, the voice-mode character. One instance; driven imperatively through `orb` (springs run in a rAF loop,
   so moods, gaze and squash/stretch never jump). Ported from design/prototype/index.html (v2.1). */

type Mode = 'idle' | 'listen' | 'think' | 'speak'
const P = { ex: 0, ey: 0, vx: 0, vy: 0, tx: 0, ty: 0, sq: 0, sqv: 0 }
const S = { mode: 'idle' as Mode, level: 0, t: 0, cls: 'orb', active: false }
const mouse = { x: 0, y: 0, t: -1e9 }
let els: { pos: HTMLDivElement; orb: HTMLDivElement; body: HTMLDivElement; eyes: HTMLDivElement } | null = null

export const orb = {
  /** mood classes: listen wide think scan tilt web alert flat shake happy */
  state(...cls: (string | false | undefined)[]) {
    const c = ['orb', ...cls.filter(Boolean)].join(' ')
    if (c !== S.cls) P.sqv += /flat/.test(c) ? -0.06 : 0.05
    S.cls = c
    if (els) els.orb.className = c
  },
  mode(m: Mode) { S.mode = m },
  level(l: number) { S.level = l },
  look(x: number, y: number) { P.tx = x; P.ty = y },
  boing(k = 0.07) { P.sqv += k },
  active(on: boolean) { S.active = on },
  /** the orb's own centre on screen */
  rect() { return els?.pos.getBoundingClientRect() },
  lookAt(el: Element | null) {
    const o = els?.pos.getBoundingClientRect()
    if (!o || !el) return
    const r = el.getBoundingClientRect()
    const dx = r.left + r.width / 2 - (o.left + o.width / 2), dy = r.top - (o.top + o.height / 2)
    const len = Math.hypot(dx, dy) || 1
    P.tx = dx / len * 20; P.ty = dy / len * 14
  },
}

if (typeof window !== 'undefined') {
  addEventListener('mousemove', e => { mouse.x = e.clientX; mouse.y = e.clientY; mouse.t = performance.now() })
  const loop = () => {
    requestAnimationFrame(loop)
    if (!els) return
    S.t += 1 / 60
    let a = 0
    if (S.mode === 'listen') a = 0.012 + S.level * 0.07
    if (S.mode === 'speak') a = S.level * 0.06
    if (S.mode === 'think') a = 0.012 * Math.sin(S.t * 3)
    els.body.style.setProperty('--amp', String(1 + a))
    if (S.active && performance.now() - mouse.t < 2500 && (S.mode === 'idle' || S.mode === 'listen') && !/happy/.test(S.cls)) {
      const o = els.pos.getBoundingClientRect(), cx = o.left + o.width / 2, cy = o.top + o.height / 2
      P.tx = Math.max(-20, Math.min(20, (mouse.x - cx) / 22)); P.ty = Math.max(-12, Math.min(12, (mouse.y - cy) / 26))
    }
    if (/\bscan\b/.test(S.cls)) { P.tx = Math.sin(S.t * 3.6) * 14; P.ty = 3 }
    P.vx += (P.tx - P.ex) * 0.06; P.vy += (P.ty - P.ey) * 0.06; P.vx *= 0.78; P.vy *= 0.78; P.ex += P.vx; P.ey += P.vy
    P.sqv += -P.sq * 0.14; P.sqv *= 0.86; P.sq += P.sqv
    const stretch = P.sq + Math.sin(S.t * 1.7) * 0.012 + (S.mode === 'listen' ? 0.012 : 0)
    els.eyes.style.setProperty('--ex', P.ex.toFixed(2) + 'px'); els.eyes.style.setProperty('--ey', P.ey.toFixed(2) + 'px')
    els.eyes.style.setProperty('--esx', (1 - Math.min(0.22, Math.abs(P.ex) / 90)).toFixed(3))
    els.body.style.setProperty('--sx', (1 - stretch * 0.9).toFixed(4)); els.body.style.setProperty('--sy', (1 + stretch).toFixed(4))
    els.body.style.setProperty('--lean', (P.ex * 0.35 + P.vx * 2).toFixed(2) + 'deg')
  }
  requestAnimationFrame(loop)
  const blink = () => setTimeout(() => {
    if (els && !/happy|flat/.test(S.cls)) { els.orb.classList.add('blink'); setTimeout(() => els?.orb.classList.remove('blink'), 130) }
    blink()
  }, 2400 + Math.random() * 2600)
  blink()
  setInterval(() => {
    if (S.mode === 'idle' && !/happy/.test(S.cls) && performance.now() - mouse.t > 2500) orb.look((Math.random() - .5) * 24, (Math.random() - .5) * 10)
  }, 1900)
}

export function Orb({ posRef, thumbs, checked }: { posRef: React.RefObject<HTMLDivElement | null>; thumbs: Thumb[]; checked: boolean }) {
  const orbRef = useRef<HTMLDivElement>(null), bodyRef = useRef<HTMLDivElement>(null), eyesRef = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (posRef.current && orbRef.current && bodyRef.current && eyesRef.current) {
      els = { pos: posRef.current, orb: orbRef.current, body: bodyRef.current, eyes: eyesRef.current }
      els.orb.className = S.cls
    }
    return () => { els = null }
  }, [posRef])
  return (
    <div className="orb" ref={orbRef}>
      <div className="orb-shadow" />
      <div className="orb-float">
        <div className="ripples"><i /><i /><i /></div>
        <div className="orbit"><i /><i /><i /></div>
        <div className="orb-tilt">
          <div className="orb-body" ref={bodyRef}>
            <div className="orb-gloss" />
            <div className="eyes" ref={eyesRef}><i className="eye" /><i className="eye" /></div>
          </div>
        </div>
        <Sats thumbs={thumbs} checked={checked} />
      </div>
    </div>
  )
}

function Sats({ thumbs, checked }: { thumbs: Thumb[]; checked: boolean }) {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const kids = [...(ref.current?.children || [])] as HTMLElement[]
    const R = 150
    const timers = kids.map((el, i) => setTimeout(() => {
      const a = (-90 + (i - (kids.length - 1) / 2) * 52) * Math.PI / 180
      el.classList.add('on')
      el.style.transform = `translate(${Math.cos(a) * R}px,${Math.sin(a) * R + 30}px) scale(1)`
    }, 60 + i * 150))
    return () => timers.forEach(clearTimeout)
  }, [thumbs])
  useEffect(() => {
    if (!checked) return
    const kids = [...(ref.current?.children || [])] as HTMLElement[]
    const timers = kids.map((el, i) => setTimeout(() => el.classList.add('checked'), i * 230))
    return () => timers.forEach(clearTimeout)
  }, [checked, thumbs])
  return (
    <div className="sats" ref={ref}>
      {thumbs.map((t, i) => (
        <div key={i + (t.image || t.letter || '')} className={'sat' + (t.image ? '' : ' letter')}>
          {t.image ? <img src={t.image} alt="" referrerPolicy="no-referrer" /> : t.letter}
          <span className={'tick' + (t.warn ? ' warn' : '')}>{t.warn ? '!' : '✓'}</span>
        </div>
      ))}
    </div>
  )
}

/** Fly the satellites down into where the cards will appear. */
export function dropSats() {
  document.querySelectorAll<HTMLElement>('.sat').forEach(x => { x.style.transform = 'translate(0,230px) scale(.2)'; x.style.opacity = '0' })
}
