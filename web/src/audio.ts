// Microphone recording with simple voice-activity detection, and speech playback with a level meter.
// Both feed a 0..1 "level" to the orb so it breathes with your voice and with its own.

let ctx: AudioContext | null = null
function audioCtx(): AudioContext {
  if (!ctx) ctx = new AudioContext()
  if (ctx.state === 'suspended') void ctx.resume()
  return ctx
}

function rms(an: AnalyserNode, buf: Uint8Array<ArrayBuffer>): number {
  an.getByteTimeDomainData(buf)
  let s = 0
  for (let i = 0; i < buf.length; i++) { const v = (buf[i] - 128) / 128; s += v * v }
  return Math.sqrt(s / buf.length)
}

// ------------------------------------------------------------------------------------ recording
export interface Recording { stop: () => void; cancel: () => void; done: Promise<Blob | null> }

/** Starts recording. Resolves with the audio when you stop, or automatically after a ~2 s pause once you
 *  have spoken (1.2 s when `ended()` says the live captions already finished the sentence).
 *  Resolves null only if the recording was silent. */
export async function record(onLevel: (l: number) => void, maxMs = 30000, ended?: () => boolean): Promise<Recording> {
  const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } })
  const ac = audioCtx()
  const src = ac.createMediaStreamSource(stream)
  const an = ac.createAnalyser()
  an.fftSize = 1024
  src.connect(an)
  const buf = new Uint8Array(an.fftSize)
  const mime = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg'].find(m => MediaRecorder.isTypeSupported(m)) || ''
  const rec = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined)
  const chunks: Blob[] = []
  rec.ondataavailable = e => e.data.size && chunks.push(e.data)

  // Voice-activity detection. Two bugs found in real use (logs/asr.jsonl, 2026-11-27) shaped this:
  //  * The noise floor used to adapt while you were talking, so your own voice raised the bar until nothing
  //    counted as speech -> the recording was dropped as "I didn't catch that". Now the floor only learns
  //    from quiet frames.
  //  * It stopped after 1.2 s of silence, which cut "find a gaming laptop that is... about $2000" in two.
  //    Now it waits for a 2 s pause, and speech has two thresholds (start loud, keep going while softer),
  //    so trailing soft words don't count as silence.
  let spoke = false, inSpeech = false, speechMs = 0, silentMs = 0, peak = 0, cancelled = false
  let noise = 0.006
  let last = performance.now()
  const t0 = last
  let timer = 0
  const done = new Promise<Blob | null>(resolve => {
    rec.onstop = () => {
      clearInterval(timer)
      stream.getTracks().forEach(t => t.stop())
      src.disconnect()
      onLevel(0)
      const dur = performance.now() - t0
      // send unless it was truly silent; the server's speech-to-text decides what was said
      const keep = !cancelled && (spoke || (peak > 0.02 && dur > 700))
      console.debug('[voiceshop] recording', { ms: Math.round(dur), speechMs: Math.round(speechMs), peak: +peak.toFixed(3),
        noise: +noise.toFixed(4), spoke, sent: keep })
      resolve(keep ? new Blob(chunks, { type: rec.mimeType || 'audio/webm' }) : null)
    }
  })
  const stop = () => { if (rec.state !== 'inactive') rec.stop() }
  const tick = () => {   // setInterval, not rAF: keeps listening even if the tab loses focus
    const now = performance.now(), dt = now - last
    last = now
    const r = rms(an, buf)
    peak = Math.max(peak, r)
    const on = Math.max(0.012, noise * 3), off = Math.max(0.008, noise * 1.8)
    inSpeech = inSpeech ? r > off : r > on
    if (inSpeech) { speechMs += dt; silentMs = 0; if (speechMs > 250) spoke = true }
    else {
      silentMs += dt
      if (r < noise * 1.6) noise = noise * 0.97 + r * 0.03     // learn the floor from quiet frames only
    }
    onLevel(Math.min(1, r * 6))
    const elapsed = now - t0
    const quiet = ended?.() ? 1200 : 2000
    if ((spoke && speechMs > 500 && silentMs > quiet) || elapsed > maxMs || (!spoke && elapsed > 10000)) stop()
  }
  rec.start(100)
  timer = window.setInterval(tick, 30)
  return { stop, cancel: () => { cancelled = true; stop() }, done }
}

// -------------------------------------------------------------------------------- live captions
export interface Captions { stop: () => void; text: () => string; settled: () => boolean }

/** Shows what you're saying while you say it, using the browser's own speech recognition (Chrome).
 *  Display only: the agent still gets your audio and our speech-to-text decides the final transcript.
 *  Returns null where the browser has no speech recognition (the UI then just says "Listening…"). */
export function liveCaptions(onText: (final: string, interim: string) => void): Captions | null {
  const SR = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition
  if (!SR) return null
  const r = new SR()
  r.lang = 'en-US'; r.continuous = true; r.interimResults = true; r.maxAlternatives = 1
  const finals: string[] = []
  let interim = '', last = 0, dead = false, stopped = false
  const clean = (s: string) => s.replace(/\s+/g, ' ').trim()
  r.onresult = (e: any) => {
    interim = ''
    for (let i = e.resultIndex; i < e.results.length; i++) {
      const x = e.results[i]
      if (x.isFinal) finals.push(clean(x[0].transcript)); else interim += x[0].transcript
    }
    last = performance.now()
    onText(clean(finals.join(' ')), clean(interim))
  }
  r.onerror = (e: any) => { if (e?.error !== 'no-speech' && e?.error !== 'aborted') dead = true }
  r.onend = () => { if (!dead && !stopped) { try { r.start() } catch { dead = true } } }   // Chrome stops after long pauses
  try { r.start() } catch { return null }
  return {
    stop: () => { stopped = true; try { r.abort() } catch { /* already stopped */ } },
    text: () => clean([...finals, interim].join(' ')),
    // the recognizer has closed the sentence (final result, nothing pending) and heard nothing since
    settled: () => !dead && finals.length > 0 && !interim && performance.now() - last > 250,
  }
}

// ------------------------------------------------------------------------------------- playback
const el = new Audio()
el.preload = 'auto'
let analyser: AnalyserNode | null = null
let playToken = 0

function hookAnalyser() {
  if (analyser) return
  try {
    const ac = audioCtx()
    const src = ac.createMediaElementSource(el)
    analyser = ac.createAnalyser()
    analyser.fftSize = 512
    src.connect(analyser)
    analyser.connect(ac.destination)
  } catch { /* no level meter; audio still plays */ }
}

export interface Playback { done: Promise<'ended' | 'stopped' | 'error'>; token: number }

/** Plays speech. onFrame gets (level 0..1, progress 0..1) every animation frame. */
export function play(url: string, estSeconds: number, onFrame?: (level: number, progress: number) => void): Playback {
  const token = ++playToken
  hookAnalyser()
  el.src = url
  const buf = new Uint8Array(analyser?.fftSize || 512)
  let raf = 0
  const done = new Promise<'ended' | 'stopped' | 'error'>(resolve => {
    const finish = (why: 'ended' | 'stopped' | 'error') => {
      cancelAnimationFrame(raf)
      el.onended = el.onerror = null
      onFrame?.(0, why === 'ended' ? 1 : -1)
      resolve(why)
    }
    el.onended = () => finish('ended')
    el.onerror = () => finish('error')
    const frame = () => {
      if (token !== playToken) { finish('stopped'); return }
      const dur = isFinite(el.duration) && el.duration > 0 ? el.duration : estSeconds
      const level = analyser ? Math.min(1, rms(analyser, buf) * 5) : 0.3 + Math.random() * 0.2
      onFrame?.(el.paused ? 0 : level, Math.min(1, el.currentTime / Math.max(0.5, dur)))
      raf = requestAnimationFrame(frame)
    }
    el.play().then(() => { raf = requestAnimationFrame(frame) }).catch(() => finish('error'))
  })
  return { done, token }
}

export function stopPlayback() {
  playToken++
  el.pause()
}

export const isPlaying = (token: number) => token === playToken && !el.paused
