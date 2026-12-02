import { useCallback, useRef, useState } from 'react'
import { resetSession, streamTurn } from './api'
import type { NodeEvent, Result, Step, Turn, TurnInput, TurnListener } from './types'

/** The conversation: one list of turns shared by chat mode, voice mode and the Steps drawer. */
export function useTurns() {
  const [turns, setTurns] = useState<Turn[]>([])
  const busy = useRef(false)
  const [running, setRunning] = useState(false)

  const patch = (id: string, f: (t: Turn) => Turn) => setTurns(ts => ts.map(t => (t.id === id ? f(t) : t)))

  const send = useCallback(async (input: TurnInput, l: TurnListener = {}) => {
    if (busy.current) return
    busy.current = true
    setRunning(true)
    const id = Math.random().toString(36).slice(2)
    const turn: Turn = {
      id, said: input.text || '', voice: input.voice, origin: input.origin, status: 'running',
      doing: input.audio ? 'Turning your voice into text…' : 'Checking the request…', steps: [], pending: [], agents: [],
      startedAt: performance.now(),
    }
    setTurns(ts => [...ts, turn])
    try {
      let gotResult = false, empty = ''
      await streamTurn({ text: input.text, audio: input.audio, speak: input.origin === 'imm' }, (ev, data) => {
        if (ev === 'start') patch(id, t => ({ ...t, doing: data.doing }))
        else if (ev === 'node') {
          const n = data as NodeEvent
          if (n.hint.transcript !== undefined) { patch(id, t => ({ ...t, said: n.hint.transcript || '(nothing heard)' })); l.onTranscript?.(n.hint.transcript) }
          patch(id, t => applyNode(t, n))
          l.onNode?.(n)
        } else if (ev === 'result') {
          gotResult = true
          const r = data as Result
          patch(id, t => finish(t, r))
          l.onResult?.(r)
        } else if (ev === 'empty') empty = data.message
        else if (ev === 'error') throw new Error(data.message)
      })
      if (empty) {   // nothing intelligible was said: drop the blank turn instead of keeping it in the chat
        setTurns(ts => ts.filter(t => t.id !== id))
        l.onError?.(empty)
        return
      }
      if (!gotResult) throw new Error('The connection closed before the answer arrived.')
    } catch (e) {
      // fetch() throws a TypeError ("Failed to fetch" / "Load failed") when the server isn't running at all
      const msg = e instanceof TypeError
        ? "I can't reach the VoiceShop server. Make sure `make app` is running, then try again."
        : e instanceof Error ? e.message : String(e)
      patch(id, t => ({ ...t, status: 'error', error: msg, elapsed: (performance.now() - t.startedAt) / 1000 }))
      l.onError?.(msg)
    } finally {
      busy.current = false
      setRunning(false)
    }
  }, [])

  const reset = useCallback(() => { setTurns([]); void resetSession() }, [])
  return { turns, send, running, reset }
}

function applyNode(t: Turn, n: NodeEvent): Turn {
  let steps = t.steps, pending = [...t.pending, n.tech]
  if (n.display.length) {
    const fresh: Step[] = n.display.map((d, i) => {
      const tech = i === 0 ? pending : []
      return { ...d, tech, ms: tech.reduce((a, x) => a + x.ms, 0) }
    })
    steps = [...steps, ...fresh]
    pending = []
  }
  const agents = n.agent ? [...(t.agents || []), { ...n.agent, tech: n.tech }] : t.agents || []
  return { ...t, steps, pending, agents, doing: n.doing || t.doing }
}

function finish(t: Turn, r: Result): Turn {
  let steps = t.steps
  if (t.pending.length && steps.length) {
    const last = steps[steps.length - 1]
    const tech = [...last.tech, ...t.pending]
    steps = [...steps.slice(0, -1), { ...last, tech, ms: tech.reduce((a, x) => a + x.ms, 0) }]
  }
  return { ...t, steps, pending: [], result: r, status: 'done', said: t.said || r.transcript, elapsed: r.total_ms / 1000 }
}
