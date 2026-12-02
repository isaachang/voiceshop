// Talks to the FastAPI backend (src/voiceshop/api/server.py).
export const SESSION_ID = (() => {
  const k = 'voiceshop.session'
  let v = sessionStorage.getItem(k)
  if (!v) { v = Math.random().toString(36).slice(2, 10); sessionStorage.setItem(k, v) }
  return v
})()

/** POST /api/turn and parse the Server-Sent Events it streams back (EventSource can't POST). */
export async function streamTurn(
  input: { text?: string; audio?: Blob; speak?: boolean },
  onEvent: (event: string, data: any) => void,
  signal?: AbortSignal,
): Promise<void> {
  const fd = new FormData()
  fd.append('session_id', SESSION_ID)
  if (input.text) fd.append('text', input.text)
  if (input.speak) fd.append('speak', '1')
  if (input.audio) {
    const ext = input.audio.type.includes('mp4') ? 'm4a' : input.audio.type.includes('ogg') ? 'ogg' : 'webm'
    fd.append('audio', input.audio, `rec.${ext}`)
  }
  const res = await fetch('/api/turn', { method: 'POST', body: fd, signal })
  if (!res.ok || !res.body) {
    let msg = `HTTP ${res.status}`
    try { msg = (await res.json()).detail || msg } catch { /* not json */ }
    throw new Error(msg)
  }
  const reader = res.body.getReader()
  const dec = new TextDecoder()
  let buf = ''
  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    buf += dec.decode(value, { stream: true })
    let i: number
    while ((i = buf.indexOf('\n\n')) >= 0) {
      const block = buf.slice(0, i)
      buf = buf.slice(i + 2)
      let ev = 'message', data = ''
      for (const line of block.split('\n')) {
        if (line.startsWith('event: ')) ev = line.slice(7)
        else if (line.startsWith('data: ')) data += line.slice(6)
      }
      if (data) onEvent(ev, JSON.parse(data))
    }
  }
}

export async function resetSession() {
  const fd = new FormData()
  fd.append('session_id', SESSION_ID)
  await fetch('/api/reset', { method: 'POST', body: fd }).catch(() => {})
}

export const getJSON = (url: string) => fetch(url).then(r => { if (!r.ok) throw new Error(String(r.status)); return r.json() })
