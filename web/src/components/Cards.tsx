import { useState } from 'react'
import type { Card, Result } from '../types'

function Img({ c, cls = 'img' }: { c: Card; cls?: string }) {
  const [bad, setBad] = useState(false)
  if (c.image && !bad)
    return <div className={cls}><img src={c.image} alt="" className={c.kind === 'web' ? 'webimg' : ''} referrerPolicy="no-referrer" onError={() => setBad(true)} /></div>
  if (c.kind === 'web') return <div className={cls + ' web'}>{(c.seller || 'W')[0]}</div>
  return <div className={cls + ' noimg'}>no image</div>
}

const Arrow = () => <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M7 17 17 7M8 7h9v9" /></svg>

/** A web result opens its listing: "View at Best Buy ↗" (new tab, so the demo stays where it is). */
function GoLink({ c, asSpan }: { c: Card; asSpan?: boolean }) {
  const inner = <>View at {c.seller || 'the store'} <Arrow /></>
  return asSpan ? <span className="golink">{inner}</span>
    : <a className="golink" href={c.url!} target="_blank" rel="noopener noreferrer">{inner}</a>
}

function LiveLine({ c }: { c: Card }) {
  if (!c.live || !c.live.text) return null
  const t = c.live.url ? <a href={c.live.url} target="_blank" rel="noreferrer">{c.live.text}</a> : c.live.text
  return <div className={'live ' + c.live.kind}>{t}</div>
}

export function ProductCard({ c, i, hl, delay = 0 }: { c: Card; i: number; hl?: boolean; delay?: number }) {
  return (
    <div className={'card pop' + (hl ? ' hl' : '')} data-i={i} style={{ animationDelay: `${delay}s` }}>
      {c.top && <span className="badge">Top pick</span>}
      {c.kind === 'web' && <span className="badge web">{c.seller}</span>}
      <Img c={c} />
      <div className="body">
        {c.url ? <a className="title" href={c.url} target="_blank" rel="noreferrer" title={c.title}>{c.title}</a>
          : <div className="title" title={c.title}>{c.title}</div>}
        <div className="brand">{c.kind === 'web' ? 'Live listing' : c.brand || '—'}</div>
        <div className="price"><span className="v">{c.price}</span><span className="s">{c.price_note}</span></div>
        {c.kind === 'web' && c.url ? <GoLink c={c} /> : <LiveLine c={c} />}
        {c.reason && <div className="why">{c.reason}</div>}
        {c.warn.length > 0 && <div className="warns">{c.warn.map(w => <span key={w}>{w}</span>)}</div>}
        {c.facts.length > 0 && <div className="chips">{c.facts.map(f => <span className="chip" key={f}>{f}</span>)}</div>}
      </div>
    </div>
  )
}

function Table({ cards, nPicks }: { cards: Card[]; nPicks: number }) {
  return (
    <table className="cmp fade">
      <thead><tr><th></th><th>Product</th><th>Price</th><th>Today</th><th>Details</th></tr></thead>
      <tbody>
        {cards.map((c, i) => (
          <tr key={c.id} className={i >= nPicks ? 'extra' : ''}>
            <td>{i + 1}</td>
            <td>{c.title}{i >= nPicks && <div style={{ fontSize: 11.5 }}>more · not reviewed</div>}</td>
            <td><b>{c.price}</b></td>
            <td>{c.live?.text || '—'}</td>
            <td>{[...c.facts, ...c.warn].join(' · ') || '—'}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

/** Chat mode: the top picks, a Cards/Compare switch, and "Show more" for the rest of what the search found. */
export function CardsBlock({ r, hl }: { r: Result; hl: number | null }) {
  const [view, setView] = useState<'cards' | 'table'>('cards')
  const [open, setOpen] = useState(false)
  if (!r.picks.length) return null
  const web = r.source === 'web'
  const n = r.more.length
  const moreLabel = web ? 'More live listings · not used in the answer'
    : 'More from our catalog · not reviewed or price-checked'
  return (
    <>
      <div className="cards-head fade">
        <span className="lbl">{web ? 'Live listings from trusted stores' : 'From our catalog'} · {r.picks.length} pick{r.picks.length > 1 ? 's' : ''}</span>
        <span className="seg">
          <button className={view === 'cards' ? 'on' : ''} onClick={() => setView('cards')}>Cards</button>
          <button className={view === 'table' ? 'on' : ''} onClick={() => setView('table')}>Compare</button>
        </span>
      </div>
      {view === 'cards' ? (
        <>
          <div className="cards">{r.picks.map((c, i) => <ProductCard key={c.id} c={c} i={i} hl={hl === i} delay={i * 0.09} />)}</div>
          {n > 0 && (
            <div className={'morewrap' + (open ? ' open' : '')}>
              <div>
                <div className="more-head">{moreLabel}</div>
                <div className="cards extra">{open && r.more.map((c, i) => <ProductCard key={c.id} c={c} i={r.picks.length + i} delay={i * 0.07} />)}</div>
              </div>
            </div>
          )}
        </>
      ) : <Table cards={open ? [...r.picks, ...r.more] : r.picks} nPicks={r.picks.length} />}
      {n > 0 && (
        <button className={'showmore' + (open ? ' open' : '')} onClick={() => setOpen(o => !o)}>
          {open ? 'Show less' : `Show ${n} more`} <span className="chev">▼</span>
        </button>
      )}
    </>
  )
}

/** Voice mode card (glass). */
export function ICard({ c, cls, i }: { c: Card; cls: string; i: number }) {
  const link = c.kind === 'web' && !!c.url
  const body = (<>
      {c.top && <span className="badge">Top pick</span>}
      {c.extra && <span className="badge more" title="Found by the search but not used in the answer: not reviewed or price-checked">More · not reviewed</span>}
      {c.kind === 'web' && <span className={'badge web' + (c.extra ? ' right' : '')}>{c.seller}</span>}
      <Img c={c} />
      <div className="b">
        <div className="title" title={c.title}>{c.title}</div>
        <div className="price"><span className="v">{c.price}</span><span className="s">{c.kind === 'web' ? 'today' : 'catalog, 2020'}</span></div>
        {link ? <GoLink c={c} asSpan /> : <LiveLine c={c} />}
        {c.warn.length > 0 && <div className="warns">{c.warn.slice(0, 1).map(w => <span key={w}>{w}</span>)}</div>}
      </div>
      {link && <span className="goicon" aria-hidden="true"><Arrow /></span>}
  </>)
  const className = 'icard ' + cls + (c.extra ? ' extra' : '') + (link ? ' link' : '')
  return link
    ? <a className={className} data-i={i} href={c.url!} target="_blank" rel="noopener noreferrer"
        title={`Open ${c.title} at ${c.seller}`}>{body}</a>
    : <div className={className} data-i={i}>{body}</div>
}
