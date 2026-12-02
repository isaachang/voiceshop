import type { Guard } from '../types'

/** What the input guardrail caught: the message itself, with every flagged phrase marked and named,
 *  so the audience sees the attack, not just "blocked". */
export function GuardReport({ g, compact }: { g: Guard; compact?: boolean }) {
  const parts: React.ReactNode[] = []
  let at = 0
  g.hits.forEach((h, i) => {
    if (h.start > at) parts.push(<span key={'t' + i}>{g.text.slice(at, h.start)}</span>)
    parts.push(
      <mark key={'m' + i} className="gmark" style={{ animationDelay: `${0.25 + i * 0.35}s` }}>
        {g.text.slice(h.start, h.end)}<span className="gtag" style={{ animationDelay: `${0.45 + i * 0.35}s` }}>{h.label}</span>
      </mark>,
    )
    at = h.end
  })
  if (at < g.text.length) parts.push(<span key="end">{g.text.slice(at)}</span>)
  const blocked = g.action === 'block'
  return (
    <div className={'guard' + (compact ? ' compact' : '') + (blocked ? ' block' : ' strip')}>
      <div className="ghead">
        <span className="gshield">🛡️</span>
        <b>{blocked ? 'Blocked by the input guardrail' : 'Removed by the input guardrail'}</b>
      </div>
      <div className="gtext">“{parts}”</div>
      {!blocked && g.kept && <div className="gkept">Searched only for: <b>{g.kept}</b></div>}
      <div className="gstats">
        <span><b>{g.ms < 1 ? '<1' : Math.round(g.ms)} ms</b> to decide</span>
        {blocked ? <>
          <span><b>{g.llm ? '1+' : 0}</b> AI models saw it</span>
          <span><b>{g.tools}</b> tools called</span>
        </> : <span>the AI never saw the removed part</span>}
      </div>
    </div>
  )
}
