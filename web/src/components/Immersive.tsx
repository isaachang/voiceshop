import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { liveCaptions, play, record, stopPlayback, type Captions, type Recording } from '../audio'
import { cardKeys, normWord } from '../text'
import type { Callout, Card, Guard, Result, Thumb, TurnInput, TurnListener } from '../types'
import { ICard } from './Cards'
import { QUICK } from './Chat'
import { GuardReport } from './Guard'
import { dropSats, Orb, orb } from './Orb'

type Mic = 'idle' | 'listen' | 'busy' | 'speak'
const MIC_LABEL: Record<Mic, string> = {
  idle: 'Tap to talk, or pick one', listen: 'Listening… tap when done, or just pause', busy: 'Working on it…', speak: 'Tap to interrupt',
}
const MicIcon = () => <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><rect x="9" y="3" width="6" height="11" rx="3" /><path d="M5 11a7 7 0 0 0 14 0M12 18v3" /></svg>
const StopIcon = () => <svg width="20" height="20" viewBox="0 0 24 24" fill="currentColor"><rect x="6" y="6" width="12" height="12" rx="3" /></svg>
const StepsIcon = () => <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><path d="M8 6h13M8 12h13M8 18h13" /><circle cx="3.5" cy="6" r="1" /><circle cx="3.5" cy="12" r="1" /><circle cx="3.5" cy="18" r="1" /></svg>

const sleep = (ms: number) => new Promise(r => setTimeout(r, ms))

function pillFor(r: Result): Callout | null {
  if (r.blocked) return null   // the guard card says it, with the attack itself
  if (r.guard) return { kind: 'warn', text: `🛡️ Ignored the ${r.guard.labels.join(' / ').toLowerCase()} · searched the rest` }
  if (r.source === 'web') return { kind: 'info', text: '🌐 Not in our catalog · live results from trusted stores' }
  const w = r.callouts.find(c => c.kind === 'warn')
  if (!w) return null
  if (/children under 3/i.test(w.text)) return { kind: 'warn', text: '⚠️ Under 3: check the age grading and small parts' }
  return { kind: 'warn', text: '⚠️ ' + (w.text.length > 70 ? w.text.slice(0, 68) + '…' : w.text) }
}

export function Immersive({ open, listenOnOpen, send, busy, onClose, onSteps }: {
  open: boolean; listenOnOpen: boolean; busy: boolean
  send: (i: TurnInput, l: TurnListener) => Promise<void>; onClose: () => void; onSteps: () => void
}) {
  const immRef = useRef<HTMLDivElement>(null), posRef = useRef<HTMLDivElement>(null), capRef = useRef<HTMLDivElement>(null)
  const bottomRef = useRef<HTMLDivElement>(null), micRef = useRef<HTMLButtonElement>(null)
  const run = useRef(0)
  const recRef = useRef<Recording | null>(null)
  const [closing, setClosing] = useState(false)
  const [mic, setMic] = useState<Mic>('idle')
  const [you, setYou] = useState('')
  const [status, setStatus] = useState<React.ReactNode>('')
  const [words, setWords] = useState<string[] | null>(null)
  const [wordIdx, setWordIdx] = useState(-1)
  const [progress, setProgress] = useState<{ n: number; cur: number } | null>(null)
  const [pill, setPill] = useState<Callout | null>(null)
  const [cards, setCards] = useState<Card[]>([])
  const [nPicks, setNPicks] = useState(0)
  const [inCount, setInCount] = useState(0)
  const [thumbs, setThumbs] = useState<Thumb[]>([])
  const [checked, setChecked] = useState(false)
  const [present, setPresent] = useState(false)
  const [chips, setChips] = useState(true)
  const [full, setFull] = useState(false)
  const [guard, setGuard] = useState<Guard | null>(null)
  const [live, setLive] = useState<{ final: string; interim: string } | null>(null)
  const capsRef = useRef<Captions | null>(null)

  const alive = (tok: number) => tok === run.current
  const clearStage = () => {
    setCards([]); setInCount(0); setThumbs([]); setChecked(false); setPill(null); setYou(''); setProgress(null)
    setWords(null); setWordIdx(-1); setFull(false); setPresent(false); setGuard(null); setLive(null)
  }
  const toIdle = () => { orb.mode('idle'); setMic('idle'); setChips(true) }

  // ---------------------------------------------------------------------------------- the turn
  const submit = useCallback(async (input: { text?: string; audio?: Blob; heard?: string }, tokIn?: number) => {
    const tok = tokIn ?? ++run.current
    stopPlayback()
    clearStage(); setChips(false)
    orb.mode('think'); orb.state('think', 'scan'); orb.level(0); setMic('busy')
    // what the live captions heard stays up until our speech-to-text returns the real transcript
    setYou(input.text ? `“${input.text}”` : input.heard ? `“${input.heard}”` : '')
    setStatus(<span className="status">{input.audio ? 'Turning your voice into text…' : 'Checking the request…'}</span>)
    let result: Result | null = null, error = '', tint: string | undefined, nSteps = 0, thumbsAt = 0
    await send({ text: input.text, audio: input.audio, voice: !!input.audio, origin: 'imm' }, {
      onTranscript: t => alive(tok) && setYou(`“${t}”`),
      onNode: ev => {
        if (!alive(tok)) return
        if (ev.doing) setStatus(<span className="status">{ev.doing}</span>)
        nSteps += ev.display.length
        setProgress({ n: nSteps + 1, cur: nSteps })
        if (ev.hint.use_web) { setThumbs([{ letter: 'W' }, { letter: 'T' }, { letter: 'B' }]); setChecked(false); thumbsAt = performance.now() }
        const kinds = ev.display.map(d => d.kind)
        let delay = 0
        if (kinds.includes('notfound')) { tint = 'web'; orb.state('tilt', 'web'); orb.look(-9, 5); delay = 900 }
        if (kinds.includes('block')) { tint = 'alert'; orb.state('flat', 'shake', 'alert'); orb.mode('idle'); orb.look(0, 0) }
        // an attack was caught: show the message itself with the flagged phrases (blocked turns only;
        // a stripped message carries on to a normal search and gets a pill instead)
        if (ev.hint.guard?.action === 'block') { setGuard(ev.hint.guard); setYou(''); setPresent(true); setProgress(null) }
        const th = ev.hint.thumbs
        if (th && th.length) {
          setTimeout(() => {
            if (!alive(tok)) return
            if (kinds.includes('web')) orb.state('think', 'scan', 'web')
            setThumbs(th); setChecked(false); thumbsAt = performance.now()
            setTimeout(() => alive(tok) && setChecked(true), 650)
          }, delay)
        } else if (kinds.includes('notfound')) setTimeout(() => alive(tok) && orb.state('think', 'scan', 'web'), delay)
      },
      onResult: r => { result = r },
      onError: m => { error = m },
    })
    if (!alive(tok)) return
    const r = result as Result | null
    if (!r) {
      const missed = /didn't catch/.test(error)
      orb.state(missed ? 'tilt' : 'flat'); setProgress(null); if (missed) setYou('')
      setStatus(<span className={missed ? 'status' : 'ierr'}>{(error || 'Something went wrong.').replace(/([^.?!])$/, '$1.')}</span>)
      setTimeout(() => alive(tok) && orb.state(), 1400)
      toIdle(); return
    }
    if (thumbsAt) await sleep(Math.max(0, 1500 - (performance.now() - thumbsAt)))
    if (!alive(tok)) return
    // present: the orb floats up, the satellites fly down into the cards, the cards rise
    setProgress(null); dropSats(); setYou(''); setPill(pillFor(r))
    const ws = r.spoken.split(/\s+/).filter(Boolean)
    const all = [...r.picks, ...r.more]
    if (all.length) {
      setPresent(true); setWords(ws); setWordIdx(-1)
      await sleep(900); if (!alive(tok)) return
      setThumbs([]); setCards(all); setNPicks(r.picks.length)
      for (let i = 1; i <= all.length; i++) setTimeout(() => alive(tok) && setInCount(i), 120 + i * 140)
      await sleep(250); if (!alive(tok)) return   // start talking while the cards are still rising
    } else { setThumbs([]); if (r.blocked && r.guard) { setGuard(r.guard); setPresent(true); setWords(ws); setWordIdx(-1) } }
    // speak: karaoke captions follow the real audio; the card being talked about lifts and Mochi looks at it
    orb.mode('speak'); orb.state(r.blocked ? 'flat' : '', tint); setMic('speak'); setWords(ws)
    const cum: number[] = []
    let acc = 0
    ws.forEach(w => { acc += w.length + 1; cum.push(acc) })
    let spokeOk = false
    if (r.tts_url) {
      let lastIdx = -2
      const pb = play(r.tts_url, r.tts_est_seconds, (level, prog) => {
        orb.level(level)
        if (prog < 0) return
        const target = Math.min(1, prog + 0.03) * acc
        const idx = cum.findIndex(c => c >= target)
        const i = idx < 0 ? ws.length - 1 : idx
        if (i !== lastIdx) { lastIdx = i; setWordIdx(i) }
      })
      const why = await pb.done
      spokeOk = why === 'ended'
      if (!alive(tok)) return
    }
    if (!spokeOk) {   // no audio (or it failed): still show the captions at speaking pace
      for (let i = 0; i < ws.length; i++) {
        if (!alive(tok)) return
        setWordIdx(i); orb.level(0.3 + Math.random() * 0.4)
        await sleep(/[.,?!]$/.test(ws[i]) ? 320 : 185)
      }
    }
    if (!alive(tok)) return
    setWordIdx(ws.length)
    orb.mode('idle'); orb.level(0); orb.state('happy', r.blocked ? '' : tint); setMic('idle'); orb.look(0, 0)
    await sleep(1000); if (!alive(tok)) return
    orb.state(r.blocked ? '' : tint)
    setFull(true); setChips(true)
  }, [send])

  const startListen = useCallback(async () => {
    const tok = ++run.current
    stopPlayback(); clearStage(); setChips(false)
    orb.mode('listen'); orb.state('listen', 'wide'); orb.look(0, -7); setMic('listen')
    setYou('Listening…'); setStatus('')
    capsRef.current?.stop()
    const caps = liveCaptions((final, interim) => { if (alive(tok)) { setLive({ final, interim }); setYou('') } })
    capsRef.current = caps
    let rec: Recording
    try {
      rec = await record(l => { orb.level(l); micRef.current?.style.setProperty('--lvl', l.toFixed(3)) }, 30000,
        () => !!caps?.settled())
    } catch {
      caps?.stop()
      if (!alive(tok)) return
      orb.state(); setYou('')
      setStatus(<span className="ierr">I can't use the microphone. Allow mic access in the browser, or pick one below.</span>)
      toIdle(); return
    }
    if (!alive(tok)) { rec.cancel(); return }
    recRef.current = rec
    const blob = await rec.done
    recRef.current = null
    const heard = caps?.text() || ''
    caps?.stop(); if (capsRef.current === caps) capsRef.current = null
    micRef.current?.style.setProperty('--lvl', '0')
    if (!alive(tok)) return
    if (!blob) {
      orb.state('tilt'); setYou('')
      setStatus(<span className="status">I didn't catch that. Tap to try again, or pick one below.</span>)
      setTimeout(() => alive(tok) && orb.state(), 1200)
      toIdle(); return
    }
    void submit({ audio: blob, heard }, tok)
  }, [submit])

  const onMic = () => {
    if (mic === 'listen') { recRef.current?.stop(); return }
    if (mic === 'speak') { stopPlayback(); void startListen(); return }   // barge-in: stop talking, listen right away
    if (mic === 'idle' && !busy) void startListen()
  }

  // ---------------------------------------------------------------------------- open / close
  const flipFrom = () => {
    const b = document.getElementById('voicebtn')?.getBoundingClientRect()
    return b ? { x: b.left + b.width / 2, y: b.top + b.height / 2 } : { x: innerWidth / 2, y: innerHeight - 60 }
  }
  useEffect(() => {
    const imm = immRef.current, pos = posRef.current
    if (!imm || !pos) return
    if (open) {
      const { x, y } = flipFrom()
      imm.style.setProperty('--cx', x + 'px'); imm.style.setProperty('--cy', y + 'px')
      orb.active(true); orb.mode('idle'); orb.state(); clearStage(); setStatus(''); setMic('idle'); setChips(true)
      pos.classList.add('noanim'); pos.style.top = y + 'px'
      pos.style.transform = `translate(calc(-50% + ${x - innerWidth / 2}px),-50%) scale(.1)`
      requestAnimationFrame(() => requestAnimationFrame(() => { pos.classList.remove('noanim'); pos.style.top = ''; pos.style.transform = '' }))
      const tok = ++run.current
      const t = setTimeout(() => {
        if (!alive(tok)) return
        if (listenOnOpen) void startListen()
        else { orb.state('happy'); setTimeout(() => alive(tok) && orb.state(), 700); setStatus('Hi! What are you shopping for?') }
      }, 760)
      return () => clearTimeout(t)
    }
    // closing: shrink back into the Voice button
    run.current++
    recRef.current?.cancel(); stopPlayback(); orb.active(false); orb.mode('idle')
    const { x, y } = flipFrom()
    pos.style.top = y + 'px'
    pos.style.transform = `translate(calc(-50% + ${x - innerWidth / 2}px),-50%) scale(.1)`
    setClosing(true)
    const t = setTimeout(() => {
      setClosing(false); pos.classList.add('noanim'); pos.style.top = ''; pos.style.transform = ''
      requestAnimationFrame(() => pos.classList.remove('noanim'))
    }, 720)
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open])

  // --------------------------------------------------------------------- karaoke -> highlighted card
  const keys = useMemo(() => cardKeys(cards), [cards])
  const hl = useMemo(() => {
    if (!words || mic !== 'speak') return null
    let h: number | null = null
    for (let i = 0; i <= Math.min(wordIdx, words.length - 1); i++) {
      const w = normWord(words[i])
      // only the picks are talked about; the extra cards are never highlighted
      const hit = w.length >= 3 ? keys.slice(0, nPicks).findIndex(k => k.some(x => x === w || (x.length >= 4 && w.startsWith(x)))) : -1
      if (hit >= 0) h = hit
      if (/\?$/.test(words[i])) h = null
    }
    return h
  }, [words, wordIdx, keys, mic, nPicks])
  useEffect(() => {
    if (hl == null) { if (mic === 'speak') orb.look(0, 0); return }
    const el = document.querySelector(`.icard[data-i="${hl}"]`)
    el?.scrollIntoView({ behavior: 'smooth', inline: 'nearest', block: 'nearest' })
    setTimeout(() => orb.lookAt(el), 250)
  }, [hl, mic])

  const capMain = words ? (
    <>{words.map((w, j) => <span key={j} className={'w' + (j > wordIdx ? ' future' : '')}>{w} </span>)}</>
  ) : status

  return (
    <div ref={immRef} className={'imm' + (open ? ' open' : '') + (closing ? ' closing' : '')}>
      <div className="itop">
        <span className="ttl"><span className="dot" />Voice mode · guardrails on</span>
        <div className="right"><button className="glassbtn" onClick={onClose} title="Back to chat (Esc)">✕ Close</button></div>
      </div>

      <div className="orb-pos" ref={posRef} style={{ ['--oy' as string]: present ? '17%' : '40%', ['--os' as string]: present ? 0.44 : 1 }}>
        <Orb posRef={posRef} thumbs={thumbs} checked={checked} />
      </div>

      <div className={'cap' + (present ? ' present' : '')} ref={capRef} style={{ ['--capy' as string]: present ? '26%' : '63%' }}>
        {live && mic === 'listen'
          ? <div className="you live">{live.final}{live.final && live.interim ? ' ' : ''}<span className="interim">{live.interim}</span></div>
          : <div className="you">{you}</div>}
        <div className="main" key={words ? 'words' : String(status && (status as any).props?.children)}>{capMain}</div>
        <div className="progress">{progress && Array.from({ length: progress.n }, (_, i) => <i key={i} className={i < progress.cur ? 'done' : i === progress.cur ? 'cur' : ''} />)}</div>
        <div>{pill && <span className={'ipill ' + pill.kind}>{pill.text}</span>}</div>
        {guard && <GuardReport g={guard} compact />}
      </div>

      {cards.length > 0 && (
        <Carousel cards={cards} nPicks={nPicks} inCount={inCount} hl={hl} capRef={capRef} bottomRef={bottomRef} immRef={immRef} />
      )}

      <div className="ibottom" ref={bottomRef}>
        <div className={'iquick' + (chips ? '' : ' hide')}>
          {QUICK.map(q => <button key={q.label} className="glassbtn" disabled={busy} onClick={() => void submit({ text: q.text })}><span>{q.icon}</span>{q.label}</button>)}
        </div>
        <div className="ictl">
          {/* one way back to chat: type there, and (once an answer is in) read it in full with sources */}
          <button className={'glassbtn round tochat' + (full ? ' ready' : '')} onClick={onClose}
            title={full ? 'Type, or see the full answer with sources (chat)' : 'Type instead (back to chat)'}
            aria-label={full ? 'Type, or see the full answer with sources' : 'Type instead'}>
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><rect x="2" y="6" width="20" height="12" rx="2" /><path d="M6 10h.01M10 10h.01M14 10h.01M18 10h.01M7 14h10" /></svg>
          </button>
          <button ref={micRef} className={'bigmic ' + mic} onClick={onMic} disabled={mic === 'busy'} title={MIC_LABEL[mic]}>
            {mic === 'listen' ? <StopIcon /> : <MicIcon />}
          </button>
          <button className="glassbtn round steps" onClick={onSteps} title="Steps: what the agent did (tools, models, timings)" aria-label="Steps">
            <StepsIcon />
          </button>
        </div>
        <div className="ilabel">{MIC_LABEL[mic]}</div>
      </div>
    </div>
  )
}

/** Voice mode cards: a horizontal row you can slide (arrows, trackpad, swipe). Top picks first, then
 *  "more from the catalog" behind a divider, clearly marked as not reviewed. */
function Carousel({ cards, nPicks, inCount, hl, capRef, bottomRef, immRef }: {
  cards: Card[]; nPicks: number; inCount: number; hl: number | null
  capRef: React.RefObject<HTMLDivElement | null>; bottomRef: React.RefObject<HTMLDivElement | null>; immRef: React.RefObject<HTMLDivElement | null>
}) {
  // The frame is exactly as wide as the top picks (1-3 cards). The extra cards wait off to the right;
  // the arrow (or a swipe) slides in the next one, one card at a time.
  const GAP = 16, PAD = 8
  const wrap = useRef<HTMLDivElement>(null), row = useRef<HTMLDivElement>(null)
  const [edge, setEdge] = useState({ l: false, r: false, hiddenRight: 0 })
  const [fit, setFit] = useState({ top: 0, k: 1, width: 0 })
  const visible = Math.max(1, Math.min(3, nPicks || cards.length))

  useLayoutEffect(() => {
    const place = () => {
      const cap = capRef.current, imm = immRef.current?.getBoundingClientRect()
      const bot = bottomRef.current?.getBoundingClientRect()
      const card = row.current?.querySelector<HTMLElement>('.icard')
      if (!cap || !imm || !bot || !wrap.current) return
      // where the caption ends up (top: 26% in present mode), not where it is mid-animation
      const top = imm.height * 0.26 + cap.offsetHeight + 6
      const h = wrap.current.offsetHeight
      const avail = bot.top - imm.top - top - 8
      const w = card?.offsetWidth || 214
      setFit({ top, k: Math.max(0.6, Math.min(1, avail / h)), width: visible * w + (visible - 1) * GAP + PAD * 2 })
    }
    place()
    const t = setTimeout(place, 950)   // after the caption finishes moving up
    addEventListener('resize', place)
    return () => { clearTimeout(t); removeEventListener('resize', place) }
  }, [cards, visible, capRef, bottomRef, immRef])

  const measure = useCallback(() => {
    const r = row.current
    if (!r) return
    const right = r.scrollLeft + r.clientWidth
    const hidden = [...r.querySelectorAll<HTMLElement>('.icard')].filter(c => c.offsetLeft + c.offsetWidth / 2 > right).length
    setEdge({ l: r.scrollLeft > 8, r: right < r.scrollWidth - 8, hiddenRight: hidden })
  }, [])
  useEffect(() => { measure(); const t = setTimeout(measure, 900); return () => clearTimeout(t) }, [cards, inCount, fit.width, measure])

  const by = (dir: number) => {
    const r = row.current
    const card = r?.querySelector<HTMLElement>('.icard')
    r?.scrollBy({ left: dir * ((card?.offsetWidth || 214) + GAP), behavior: 'smooth' })
  }
  return (
    <div className="icarousel" ref={wrap}
      style={{ top: fit.top, width: fit.width || undefined, transform: `translateX(-50%) scale(${fit.k})`, transformOrigin: 'top center' }}>
      <div className="irow" ref={row} onScroll={measure}>
        {cards.map((c, i) => (
          <ICard key={c.id} c={c} i={i} cls={(inCount > i ? 'in' : '') + (hl === i ? ' hl' : hl != null ? ' dim' : '')} />
        ))}
      </div>
      <button className={'glassbtn carr l' + (edge.l ? '' : ' hide')} onClick={() => by(-1)} aria-label="Previous">‹</button>
      <button className={'glassbtn carr r' + (edge.r ? '' : ' hide')} onClick={() => by(1)} aria-label="Next">
        ›{edge.hiddenRight > 0 && <span className="count">+{edge.hiddenRight}</span>}
      </button>
    </div>
  )
}
