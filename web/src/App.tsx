import { useCallback, useEffect, useState } from 'react'
import { getJSON } from './api'
import { stopPlayback } from './audio'
import { Chat, Composer } from './components/Chat'
import { Drawer } from './components/Drawer'
import { Eval } from './components/Eval'
import { Immersive } from './components/Immersive'
import { useTurns } from './useTurns'

const StepsIcon = () => <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><path d="M8 6h13M8 12h13M8 18h13" /><circle cx="3.5" cy="6" r="1" /><circle cx="3.5" cy="12" r="1" /><circle cx="3.5" cy="18" r="1" /></svg>

export default function App() {
  const { turns, send, running, reset } = useTurns()
  const [tab, setTab] = useState<'chat' | 'eval'>('chat')
  const [drawer, setDrawer] = useState(false)
  const [tech, setTech] = useState(false)
  const [imm, setImm] = useState<{ open: boolean; listen: boolean }>({ open: false, listen: false })
  const [picked, setPicked] = useState<string | null>(null)
  const [theme, setTheme] = useState(() => localStorage.getItem('voiceshop.theme') || 'light')
  const [ready, setReady] = useState<boolean | null>(null)

  useEffect(() => { document.documentElement.dataset.theme = theme; localStorage.setItem('voiceshop.theme', theme) }, [theme])
  useEffect(() => {   // is the backend up and warmed (index + MCP server loaded)?
    let stop = false
    const poll = () => getJSON('/api/health').then(h => { if (stop) return; setReady(h.ready); if (!h.ready) setTimeout(poll, 1500) })
      .catch(() => { if (!stop) { setReady(false); setTimeout(poll, 3000) } })
    poll()
    return () => { stop = true }
  }, [])
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === 'Escape') { if (imm.open) setImm({ open: false, listen: false }); else setDrawer(false) } }
    addEventListener('keydown', k)
    return () => removeEventListener('keydown', k)
  }, [imm.open])

  const sendText = useCallback((text: string) => { setPicked(null); setTab('chat'); void send({ text, voice: false, origin: 'chat' }) }, [send])
  const openImm = (listen: boolean) => { stopPlayback(); setPicked(null); setTab('chat'); setImm({ open: true, listen }) }
  const newChat = () => { if (running) return; stopPlayback(); setPicked(null); reset(); setTab('chat') }
  const drawerTurn = turns.find(t => t.id === picked) || turns[turns.length - 1]

  return (
    <>
      <div className={'app' + (drawer && !imm.open ? ' drawer-open' : '')}>
        <header>
          <div className="logo" onClick={newChat} title="New conversation"><span className="mini" />VoiceShop</div>
          <div className="tabs">
            <button className={tab === 'chat' ? 'on' : ''} onClick={() => setTab('chat')}>Assistant</button>
            <button className={tab === 'eval' ? 'on' : ''} onClick={() => setTab('eval')}>Evaluation</button>
          </div>
          <div className="hright">
            <span className={'pill' + (ready === false ? ' off' : '')} title={ready === false ? 'Backend not reachable or still loading' : ''}>
              <span className="dot" />{ready === false ? 'Starting up…' : 'Guardrails on'}
            </span>
            {turns.length > 0 && <button className="iconbtn" onClick={newChat} disabled={running} title="New conversation">＋ New</button>}
            <button className="iconbtn sq" onClick={() => setTheme(t => (t === 'dark' ? 'light' : 'dark'))} title="Light / dark">{theme === 'dark' ? '☀︎' : '☾'}</button>
            <button className={'iconbtn' + (drawer ? ' on' : '')} onClick={() => setDrawer(d => !d)} title="How I got this answer"><StepsIcon />Steps</button>
          </div>
        </header>
        {tab === 'chat'
          ? <Chat turns={turns} onSend={sendText} onDetails={id => { setPicked(id); setDrawer(true) }} onHero={() => openImm(true)} />
          : <Eval />}
        {tab === 'chat' ? <Composer onSend={sendText} onVoice={() => openImm(false)} disabled={running} /> : <div />}
      </div>
      <Drawer open={drawer} tech={tech} turn={drawerTurn} onClose={() => setDrawer(false)} onTech={() => setTech(t => !t)} />
      <Immersive open={imm.open} listenOnOpen={imm.listen} send={send} busy={running}
        onClose={() => setImm({ open: false, listen: false })} onSteps={() => { setPicked(null); setDrawer(d => !d) }} />
    </>
  )
}
