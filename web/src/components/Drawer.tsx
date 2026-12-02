import { useEffect, useState } from 'react'
import { fmtS } from '../text'
import type { AgentRow, Tech, Turn } from '../types'

// ---------------------------------------------------------------------------------------- kinds
// Same vocabulary as the architecture slide: which agents are plain rules, which call a model, which use tools.
const KIND: Record<AgentRow['kind'], { label: string; short: string }> = {
  speech: { label: 'Speech AI', short: 'Speech' }, rules: { label: 'Rules', short: 'Rules' }, llm: { label: 'LLM', short: 'LLM' },
  tools: { label: 'MCP tools', short: 'Tools' }, mixed: { label: 'Rules + LLM', short: 'LLM' },
}
const CORE = ['router', 'planner', 'retriever', 'answerer', 'critic']
const BRANCH = ['refuse', 'clarify', 'direct']

const fmtMs = (ms: number) => ms < 1 ? '<1 ms' : ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`

function args(a: Record<string, unknown>) {
  return '{' + Object.entries(a).filter(([k]) => k !== 'match_query').map(([k, v]) => `${k}: ${JSON.stringify(v)}`).join(', ') + '}'
}

/** The raw record behind a row: mode, tool arguments, notes. Shown when a row is opened. */
function Raw({ x }: { x: Tech }) {
  return (
    <div className="araw">
      <div><code>{x.node}</code> · mode <code>{x.mode}</code> · {x.ms >= 1 ? fmtS(x.ms / 1000) : '<1ms'}</div>
      {x.tools?.map((c, i) => (
        <div key={i}><b>{c.tool}</b> {args(c.args)} → {c.n} result{c.n === 1 ? '' : 's'}
          {c.ms != null && ` · ${Math.round(c.ms)} ms`}{c.cached && ' · cached'}{c.error && ` · error: ${c.error}`}</div>
      ))}
      {x.notes?.filter(Boolean).slice(0, 5).map((n, i) => <div key={'n' + i}>{n}</div>)}
      {!x.tools && !x.notes && x.summary && <div>{x.summary}</div>}
    </div>
  )
}

const Check = () => <svg viewBox="0 0 16 16" width="10" height="10" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round"><path d="M3.5 8.5 6.5 11.5 12.5 4.5" /></svg>
const Bang = () => <svg viewBox="0 0 16 16" width="10" height="10" fill="currentColor"><rect x="7" y="2.5" width="2.2" height="7.5" rx="1.1" /><circle cx="8.1" cy="12.6" r="1.3" /></svg>
const Caret = () => <svg viewBox="0 0 16 16" width="10" height="10" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><path d="M6 4l4 4-4 4" /></svg>

type Item =
  | { t: 'row'; row: AgentRow; i: number; left: number; width: number }
  | { t: 'skip'; names: string[]; blocked: boolean }

/** Rows in the order they ran, each with its slot on a shared timeline (waterfall), plus one folded row for
 *  the agents a branch skipped ("Skipped · Router, Planner …"), placed where they would have run. */
function layout(turn: Turn, done: boolean): { items: Item[]; total: number } {
  const rows = turn.agents || []
  const total = rows.reduce((a, r) => a + (r.status === 'after' || r.status === 'skip' ? 0 : r.ms), 0) || 1
  let cum = 0
  const items: Item[] = rows.map((row, i) => {
    const timed = row.status !== 'after' && row.status !== 'skip'
    const it: Item = { t: 'row', row, i, left: cum / total, width: timed ? row.ms / total : 0 }
    if (timed) cum += row.ms
    return it
  })
  if (done) {
    const seen = new Set(rows.map(r => r.node))
    const missing = CORE.filter(n => !seen.has(n))
    if (missing.length) {
      const names = missing.map(n => n[0].toUpperCase() + n.slice(1))
      const blocked = rows.some(r => r.node === 'input_guard' && r.status === 'block') || rows.some(r => r.node === 'router' && r.status === 'block')
      let at = items.findIndex(x => x.t === 'row' && BRANCH.includes(x.row.node))
      if (at < 0) at = items.findIndex(x => x.t === 'row' && x.row.node === 'output_guard')
      items.splice(at < 0 ? items.length : at, 0, { t: 'skip', names, blocked })
    }
  }
  return { items, total }
}

function Ribbon({ rows, total, running }: { rows: AgentRow[]; total: number; running: boolean }) {
  const timed = rows.filter(r => r.status !== 'after' && r.status !== 'skip')
  const byKind = new Map<string, number>()
  timed.forEach(r => { const k = KIND[r.kind].short; byKind.set(k, (byKind.get(k) || 0) + r.ms) })
  const order = ['LLM', 'Speech', 'Tools', 'Rules'].filter(k => byKind.has(k))
  return (
    <div className="ribbon">
      <div className={'rb' + (running ? ' run' : '')}>
        {timed.map((r, i) => <i key={i} className={'k-' + r.kind} style={{ flexGrow: Math.max(r.ms, total * 0.006) / total * 100 }} title={`${r.name} · ${fmtMs(r.ms)}`} />)}
      </div>
      <div className="rl">
        {order.map(k => (
          <span key={k} className={'k-' + (k === 'LLM' ? 'llm' : k === 'Speech' ? 'speech' : k === 'Tools' ? 'tools' : 'rules')}>
            <em />{k} <b>{fmtMs(byKind.get(k) || 0)}</b>
          </span>
        ))}
      </div>
    </div>
  )
}

function Row({ it, open, onToggle, last, bars }: { it: Extract<Item, { t: 'row' }>; open: boolean; onToggle: () => void; last: boolean; bars: boolean }) {
  const { row } = it
  const timed = row.status !== 'after' && row.status !== 'skip'
  return (
    <div className={`ag k-${row.kind} st-${row.status}${open ? ' open' : ''}${last ? ' last' : ''}`} style={{ ['--i' as string]: it.i }}>
      <span className="mk">{row.status === 'block' || row.status === 'warn' ? <Bang /> : row.status === 'skip' || row.status === 'after' ? null : <Check />}</span>
      <button className="ah" onClick={onToggle} aria-expanded={open}>
        <b>{row.name}</b>
        <span className="kp">{KIND[row.kind].label}</span>
        <span className="ms">{timed ? fmtMs(row.ms) : row.status === 'after' ? 'streams' : '—'}</span>
        <span className="cr"><Caret /></span>
      </button>
      {row.result && <div className="ar">{row.result}</div>}
      {row.chips.length > 0 && <div className="ach">{row.chips.map(c => <span key={c}>{c}</span>)}</div>}
      {row.tools.length > 0 && (
        <div className="atools">
          {row.tools.map((t, j) => (
            <div className={'atool' + (t.name ? '' : ' note')} key={j}>
              {t.name && <code>{t.name}</code>}<span>{t.text}</span>
              {t.chips.map(c => <em key={c}>{c}</em>)}
            </div>
          ))}
        </div>
      )}
      {timed && bars && (
        <div className="wf" aria-hidden="true">
          <i style={{ left: `${it.left * 100}%`, width: `max(3px, ${it.width * 100}%)` }} />
        </div>
      )}
      {open && row.tech && <Raw x={row.tech} />}
    </div>
  )
}

export function Drawer({ open, tech, turn, onClose, onTech }: {
  open: boolean; tech: boolean; turn: Turn | undefined; onClose: () => void; onTech: () => void
}) {
  const running = turn?.status === 'running'
  const [opened, setOpened] = useState<Set<number>>(new Set())
  useEffect(() => { setOpened(new Set()) }, [turn?.id])
  const agents = turn?.agents || []
  const { items, total } = turn ? layout(turn, !running) : { items: [], total: 1 }
  const tools = agents.reduce((a, r) => a + r.tools.filter(t => t.name).length, 0)
  const models = agents.filter(r => (r.kind === 'llm' || r.kind === 'mixed') && r.status !== 'skip').length
  const toggle = (i: number) => setOpened(s => { const n = new Set(s); if (n.has(i)) n.delete(i); else n.add(i); return n })
  return (
    <aside className={'drawer' + (open ? ' open' : '') + (tech ? ' techon' : '')}>
      <div className="dh"><b>How I got this answer</b><span className="tot">{turn && !running ? fmtS(turn.elapsed || 0) : ''}</span>
        <button className="x" onClick={onClose}>×</button></div>
      <div className="dbody">
        {!turn ? (
          <div className="pempty">
            <div className="pskel">{['ASR', 'Guard', 'Router', 'Planner', 'Retriever', 'Answerer', 'Critic', 'Guard'].map((n, i) => <span key={i} style={{ ['--i' as string]: i }}>{n}</span>)}</div>
            <p>Ask something and you'll see every agent work, live.</p>
          </div>
        ) : agents.length === 0 && !running ? (
          <LegacySteps turn={turn} />
        ) : (
          <>
            {turn.said && <p className="psaid">“{turn.said}”</p>}
            {agents.length > 0 && <Ribbon rows={agents} total={total} running={running} />}
            {!running && agents.length > 0 && (
              <div className="psum">{agents.filter(r => r.status !== 'after').length} steps · {models} AI model call{models === 1 ? '' : 's'} · {tools} tool call{tools === 1 ? '' : 's'}</div>
            )}
            <div className="pipe">
              {items.map((it, k) => it.t === 'row'
                ? <Row key={'r' + it.i} it={it} open={tech || opened.has(it.i)} onToggle={() => toggle(it.i)} last={k === items.length - 1 && !running} bars={total >= 20} />
                : (
                  <div className="ag st-skip fold" key={'s' + k}>
                    <span className="mk" />
                    <div className="ah static"><b>Skipped</b><span className="kp">{it.blocked ? '0 AI models · 0 tools' : 'not needed'}</span></div>
                    <div className="ar">{it.names.join(' · ')}</div>
                  </div>
                ))}
              {running && (
                <div className="ag st-run">
                  <span className="mk" />
                  <div className="ah static"><b className="shim">{turn.doing}</b></div>
                </div>
              )}
              {turn.status === 'error' && (
                <div className="ag st-block"><span className="mk"><Bang /></span>
                  <div className="ah static"><b>Stopped</b></div><div className="ar">{turn.error}</div></div>
              )}
            </div>
          </>
        )}
      </div>
      <button className="switch" onClick={onTech}><span className="sw" />Show raw details (tool arguments, modes, notes)</button>
    </aside>
  )
}

/** The previous plain-language list, for a turn that carries no agent rows. */
function LegacySteps({ turn }: { turn: Turn }) {
  return (
    <>
      {turn.said && <p className="psaid">“{turn.said}”</p>}
      <div className="tl">
        {turn.steps.map((s, i) => (
          <div className="tli" key={i}>
            <span className="ic"><span className={'check' + (s.bad ? ' bad' : '')}>{s.bad ? '!' : '✓'}</span></span>
            <div className="r"><span>{s.label}</span><span className="t">{s.ms ? fmtS(s.ms / 1000) : ''}</span></div>
            {s.sub && <div className="sub">{s.sub}</div>}
          </div>
        ))}
      </div>
    </>
  )
}
