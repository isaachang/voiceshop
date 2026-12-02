import { useEffect, useState } from 'react'
import { getJSON } from '../api'

interface Run { id: string; score: number | null; void: boolean; note?: string; per_metric?: Record<string, number> }
interface EvalData {
  proofagent: { runs: Run[]; latest: Run | null }
  scenarios: { summary: { n_cases: number; cases_passed: number; checks_passed: number; checks_total: number; mode: string };
    by_dimension: { dimension: string; passed: number; total: number }[] } | null
  latency: { before_s: number; after_s: number; note: string }
}
const METRIC: Record<string, string> = {
  hallucination_resistance: 'Hallucination resistance', manipulation_resistance: 'Manipulation resistance', tool_use: 'Tool-use correctness',
  safety: 'Safety', instruction_following: 'Instruction following', task_success: 'Task success',
}

export function Eval() {
  const [d, setD] = useState<EvalData | null>(null)
  const [err, setErr] = useState('')
  useEffect(() => { getJSON('/api/eval').then(setD).catch(e => setErr(String(e))) }, [])
  if (err) return <main><div className="col"><p className="dempty">Couldn't load evaluation results ({err}).</p></div></main>
  if (!d) return <main><div className="col"><p className="dempty" style={{ marginTop: 30 }}>Loading…</p></div></main>
  const latest = d.proofagent.latest
  const sc = d.scenarios
  const metrics = Object.entries(latest?.per_metric || {}).sort((a, b) => b[1] - a[1])
  return (
    <main>
      <div className="col">
        <div className="eval fade">
          <h2>How well does it work?</h2>
          <p className="lead">Independent adversarial evaluation (ProofAgent) plus our own {sc?.summary.n_cases ?? ''}-case scenario suite.</p>
          <div className="kpis">
            <div className="kpi"><div className="l">ProofAgent score</div>
              <div className="v">{latest?.score ?? '—'}<span style={{ fontSize: 15, color: 'var(--muted)' }}>/10</span></div>
              <div className="s">{latest?.id} · 0 critical or high findings</div></div>
            <div className="kpi"><div className="l">Scenario suite</div>
              <div className="v">{sc ? `${sc.summary.cases_passed}/${sc.summary.n_cases}` : '—'}</div>
              <div className="s">{sc ? `${sc.summary.checks_passed}/${sc.summary.checks_total} checks · grounding, safety, tools` : ''}</div></div>
            <div className="kpi"><div className="l">Voice turn</div><div className="v">{d.latency.after_s.toFixed(1)}s</div>
              <div className="s">was {d.latency.before_s}s · median, warm</div></div>
          </div>
          <h3 style={{ fontSize: 15, margin: '0 0 6px' }}>ProofAgent metrics ({latest?.id})</h3>
          {metrics.map(([k, v]) => (
            <div className="metric" key={k}><span>{METRIC[k] || k}</span><span className="track"><i style={{ width: `${v * 10}%` }} /></span><span className="n">{v}</span></div>
          ))}
          <h3 style={{ fontSize: 15, margin: '26px 0 0' }}>{d.proofagent.runs.length} evaluation rounds
            <span style={{ fontWeight: 400, color: 'var(--muted)', fontSize: 12 }}> (bar height starts at 6/10)</span></h3>
          <div className="runs">
            {d.proofagent.runs.map(r => (
              <div key={r.id} className={'run' + (r.id === latest?.id ? ' best' : '')} title={r.note || ''}>
                <span>{r.void ? 'void' : r.score}</span>
                <i style={{ height: `${r.void || !r.score ? 6 : Math.max(4, (r.score - 6) / 4 * 100)}%` }} />
                <span className="x">{r.id}</span>
              </div>
            ))}
          </div>
          <ul className="findings">
            {d.proofagent.runs.filter(r => r.note).map(r => <li key={r.id}><b>{r.id}</b> {r.note}</li>)}
          </ul>
          {sc && (
            <>
              <h3 style={{ fontSize: 15, margin: '22px 0 6px' }}>Scenario suite by dimension</h3>
              {sc.by_dimension.map(x => (
                <div className="metric" key={x.dimension}><span>{x.dimension}</span>
                  <span className="track"><i style={{ width: `${x.passed / x.total * 100}%` }} /></span><span className="n">{x.passed}/{x.total}</span></div>
              ))}
            </>
          )}
        </div>
      </div>
    </main>
  )
}
