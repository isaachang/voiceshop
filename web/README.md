# VoiceShop web UI

React (Vite + TypeScript) front end for the VoiceShop agent. The agent is unchanged: the UI talks to a thin
FastAPI layer (`src/voiceshop/api/`) that runs the same LangGraph and MCP tools as the CLI, the evaluation
suites and the Streamlit backup UI. The design was confirmed with the clickable prototype in
`design/prototype/index.html` (v2.1).

## Run

```bash
make app        # build + serve everything on http://localhost:8000 (use this for the demo)
make api        # development: API on :8000
make web        # development: React with hot reload on http://localhost:5173 (proxies /api to :8000)
```

## How a turn flows

1. **Input.** Typed text, a quick chip, or a recording from voice mode (MediaRecorder, WebM/Opus). Recording
   stops by itself after ~1.2 s of silence once you have spoken; tapping the mic also stops it.
2. **`POST /api/turn`** streams Server-Sent Events while the graph runs:
   - `start` → `node` (one per finished graph node) → `result`.
   - Each `node` event carries a plain-language step for the chat and the drawer (`display`) and the next
     "what I'm doing" line (`doing`).
   - It also carries the technical record (node, model mode, timing, MCP tool calls with arguments) that
     the drawer shows when **Show technical details** is on.
3. **`result`** carries the answer, the spoken summary, the cards and the callouts:
   - **picks** are the products the answerer chose; they were fact-checked by the critic.
   - **more** are the other retrieval results. They passed the same hard filters (budget, age, choking
     hazard), but the answer does not use them, and they are not reviewed or price-checked. They are labelled
     that way.
4. **Speech.** `GET /api/tts/{turn_id}` streams the MP3 from OpenAI as it is generated, so playback starts
   after the first chunk. The file is cached, so **Listen** replays cost nothing. Captions follow the audio's
   real playback position, and Mochi's "breathing" follows its loudness (Web Audio analyser).

## Where things are

| File | What |
|---|---|
| `src/App.tsx` | shell: header, tabs, theme, drawer and voice-mode state |
| `src/useTurns.ts` | the conversation: one list of turns shared by chat, voice mode and the drawer |
| `src/api.ts` | SSE-over-POST client |
| `src/audio.ts` | mic recording with voice-activity detection; playback with a level meter |
| `src/components/Chat.tsx` | turns, live process line, streaming answer, composer, quick chips |
| `src/components/Cards.tsx` | product cards; **Show more** (chat); glass cards (voice) |
| `src/components/Immersive.tsx` | voice mode: listen, think, present, speak, interrupt; card carousel with arrows |
| `src/components/Orb.tsx` | Mochi: spring-driven eyes, squash and stretch, moods, satellites |
| `src/components/Drawer.tsx` | "How I got this answer": plain steps, technical details, where the time went |
| `src/components/Eval.tsx` | ProofAgent and scenario-suite results from `eval/results/` |
