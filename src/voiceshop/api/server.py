"""Thin HTTP layer for the React UI (web/). The agent itself is unchanged: same LangGraph, same MCP tools.

    POST /api/turn        text or recorded audio -> Server-Sent Events: node steps as they finish, then the result
    GET  /api/tts/{id}    the spoken answer, streamed as MP3 while OpenAI generates it (cached for replays)
    POST /api/reset       new conversation
    GET  /api/eval        scenario-suite + ProofAgent results for the Evaluation tab
    GET  /api/health      config + warm-up state
    /                     the built React app (web/dist), if present

Run:  make app   (or: PYTHONPATH=src .venv/bin/uvicorn voiceshop.api.server:app --port 8000)
"""
from __future__ import annotations

import glob
import json
import re
import threading
import time
import uuid
from collections import OrderedDict
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from ..agents.graph import VoiceShopSession
from ..config import get_settings
from ..llm import llm_enabled
from ..logging_utils import log_event
from .present import build_result, describe

ROOT = Path(__file__).resolve().parents[3]
DIST = ROOT / "web" / "dist"
SESSIONS: dict[str, VoiceShopSession] = {}
TURNS: OrderedDict[str, dict] = OrderedDict()      # turn_id -> {"spoken", "audio_path"}; last 200 kept
READY = threading.Event()
STATE = {"warm_error": None, "tools": []}
SESSION_LOCKS: dict[str, threading.Lock] = {}


class TTSJob:
    """Generates the spoken answer in the background the moment the answer is final, so the voice UI's card
    animation (~1.6 s) and the TTS model's first-byte time (~1.3-2 s) overlap instead of adding up.
    GET /api/tts/{id} then streams from this buffer, waiting for bytes that haven't arrived yet."""

    def __init__(self, turn_id: str, text: str):
        self.turn_id, self.text = turn_id, text
        self.buf, self.done, self.error = bytearray(), False, None
        self.cv = threading.Condition()
        self.t0 = time.perf_counter()
        self.first_ms = None
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        s = get_settings()
        try:
            from openai import OpenAI

            from ..voice.tts import VOICE_STYLE
            kwargs = {"model": s.tts_model, "voice": s.tts_voice, "input": self.text, "response_format": "mp3",
                      "speed": max(0.25, min(4.0, s.tts_speed))}
            if "gpt-4o" in s.tts_model:
                kwargs["instructions"] = VOICE_STYLE
            with OpenAI().audio.speech.with_streaming_response.create(**kwargs) as resp:
                for chunk in resp.iter_bytes(4096):
                    with self.cv:
                        if self.first_ms is None:
                            self.first_ms = round((time.perf_counter() - self.t0) * 1000)
                        self.buf.extend(chunk)
                        self.cv.notify_all()
        except Exception as e:
            self.error = f"{type(e).__name__}: {e}"
        finally:
            with self.cv:
                self.done = True
                self.cv.notify_all()
        if self.buf and not self.error:
            d = s.logs_dir / "audio"
            d.mkdir(parents=True, exist_ok=True)
            p = d / f"tts_{self.turn_id}.mp3"
            p.write_bytes(bytes(self.buf))
            t = TURNS.get(self.turn_id)
            if t is not None:
                t["audio_path"] = str(p)
        log_event("tts", {"provider": "openai", "streamed": True, "prefetch": True, "first_byte_ms": self.first_ms,
                          "total_ms": round((time.perf_counter() - self.t0) * 1000), "chars": len(self.text),
                          "error": self.error})

    def failed_early(self) -> bool:
        """True once it is clear no audio will come (error before the first byte)."""
        with self.cv:
            while not self.buf and not self.done:
                self.cv.wait(timeout=30)
            return not self.buf

    def stream(self):
        i = 0
        while True:
            with self.cv:
                while i >= len(self.buf) and not self.done:
                    self.cv.wait(timeout=30)
                data, fin = bytes(self.buf[i:]), self.done
            i += len(data)
            if data:
                yield data
            if fin and i >= len(self.buf):
                return


def _warm() -> None:
    try:
        from ..agents.rules import _brands
        from ..llm import warm_up_llm
        from ..mcp_client import get_mcp_client
        from .present import _images
        _brands()
        client = get_mcp_client()
        STATE["tools"] = [t["name"] for t in client.tools]
        client.call("rag.search", {"query": "wooden toy", "k": 1})   # loads the FAISS/BM25 index + reranker
        _images()
        warm_up_llm()
    except Exception as e:  # the UI still works; the first turn is just slower
        STATE["warm_error"] = f"{type(e).__name__}: {e}"[:300]
    finally:
        READY.set()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    threading.Thread(target=_warm, daemon=True).start()
    yield


app = FastAPI(title="VoiceShop API", lifespan=lifespan)


def _session(sid: str) -> VoiceShopSession:
    sid = (sid or "default")[:64]
    if sid not in SESSIONS:
        SESSIONS[sid] = VoiceShopSession(session_id=sid)
        SESSION_LOCKS[sid] = threading.Lock()
    return SESSIONS[sid]


def _say(turn_id: str, msg: str) -> None:
    """One readable line per turn in the server terminal (full records: logs/runs.jsonl, logs/asr.jsonl)."""
    print(f"[voiceshop {time.strftime('%H:%M:%S')} {turn_id}] {msg}", flush=True)


def _heard(text: str) -> bool:
    t = re.sub(r"[^a-z0-9 ]", "", (text or "").lower()).strip()
    # speech-to-text returns these for silence or noise
    return len(t) >= 2 and t not in {"you", "thank you", "thanks for watching", "bye", "uh", "um", "hmm"}


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


@app.get("/api/health")
def health():
    s = get_settings()
    return {"ready": READY.is_set(), "warm_error": STATE["warm_error"], "tools": STATE["tools"],
            "llm": s.llm_model if llm_enabled() else "rules", "asr": f"{s.asr_provider}/{s.asr_model}",
            "tts": f"{s.tts_provider}/{s.tts_model}/{s.tts_voice}", "tts_speed": s.tts_speed,
            "web": s.web_provider}


@app.post("/api/reset")
def reset(session_id: str = Form("default")):
    _session(session_id).reset()
    return {"ok": True}


@app.post("/api/turn")
async def turn(session_id: str = Form("default"), text: str = Form(""), audio: UploadFile | None = File(None),
               speak: str = Form("")):
    audio_path = None
    if audio is not None:
        data = await audio.read()
        if len(data) < 800:
            raise HTTPException(400, "recording too short")
        d = get_settings().logs_dir / "audio"
        d.mkdir(parents=True, exist_ok=True)
        suffix = Path(audio.filename or "rec.webm").suffix or ".webm"
        audio_path = d / f"in_{uuid.uuid4().hex[:10]}{suffix}"
        audio_path.write_bytes(data)
    elif not text.strip():
        raise HTTPException(400, "send text or audio")
    session = _session(session_id)
    turn_id = uuid.uuid4().hex[:12]

    def gen():
        yield _sse("start", {"turn_id": turn_id, "doing": "Turning your voice into text…" if audio_path
                             else "Checking the request…"})
        READY.wait(timeout=90)
        lock = SESSION_LOCKS[session.session_id]
        with lock:   # one turn at a time per conversation (history is shared)
            try:
                for node, upd, state in session.stream(transcript=text.strip() or None,
                                                       audio_path=str(audio_path) if audio_path else None,
                                                       synthesize=False):
                    if node == "asr" and audio_path and not _heard(state.get("transcript", "")):
                        # nothing intelligible: say so instead of running the agent on an empty request
                        _say(turn_id, f"voice -> (nothing heard) [{audio_path.name}]")
                        yield _sse("empty", {"message": "I didn't catch that. Tap to try again, or pick one below."})
                        return
                    if node == "asr" and audio_path:
                        _say(turn_id, f"heard: {state.get('transcript', '')!r}")
                    if node == "__end__":
                        res = build_result(state, turn_id)
                        _say(turn_id, f"{'voice' if audio_path else 'text'}: {res['transcript']!r} -> {res['summary'].lower()}; "
                                      f"{len(res['picks'])} picks + {len(res['more'])} more; {res['total_ms'] / 1000:.1f}s")
                        TURNS[turn_id] = {"spoken": res["spoken"], "audio_path": None}
                        if speak == "1" and res["spoken"] and get_settings().tts_provider == "openai":
                            TURNS[turn_id]["job"] = TTSJob(turn_id, res["spoken"])   # voice mode will play it
                        while len(TURNS) > 200:
                            TURNS.popitem(last=False)
                        res.pop("tts_info", None)
                        yield _sse("result", res)
                    else:
                        ev = describe(node, upd, state)
                        if ev:
                            yield _sse("node", ev)
            except Exception as e:
                log_event("api_errors", {"turn_id": turn_id, "error": f"{type(e).__name__}: {e}"})
                _say(turn_id, f"ERROR {type(e).__name__}: {e}")
                yield _sse("error", {"message": "Something went wrong on my side. Please try again."})

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/tts/{turn_id}")
def tts(turn_id: str):
    t = TURNS.get(turn_id)
    if not t:
        raise HTTPException(404, "unknown turn")
    if t.get("audio_path") and Path(t["audio_path"]).exists():
        p = Path(t["audio_path"])
        return FileResponse(p, media_type="audio/mpeg" if p.suffix == ".mp3" else "audio/wav")
    s = get_settings()
    text = t["spoken"]
    job = t.get("job")
    if job is not None and not job.failed_early():
        return StreamingResponse(job.stream(), media_type="audio/mpeg")
    if s.tts_provider == "openai":
        # Stream: the browser starts playing after the first chunk (~0.5 s) instead of after the whole file (~2 s).
        try:
            from openai import OpenAI

            from ..voice.tts import VOICE_STYLE
            kwargs = {"model": s.tts_model, "voice": s.tts_voice, "input": text, "response_format": "mp3",
                      "speed": max(0.25, min(4.0, s.tts_speed))}
            if "gpt-4o" in s.tts_model:
                kwargs["instructions"] = VOICE_STYLE
            ctx = OpenAI().audio.speech.with_streaming_response.create(**kwargs)
            t0 = time.perf_counter()
            resp = ctx.__enter__()
        except Exception as e:
            log_event("tts", {"provider": "openai", "error": f"{type(e).__name__}: {e}", "fallback": "file"})
        else:
            def gen():
                buf = bytearray()
                first = None
                try:
                    for chunk in resp.iter_bytes(4096):
                        if first is None:
                            first = round((time.perf_counter() - t0) * 1000)
                        buf.extend(chunk)
                        yield chunk
                finally:
                    ctx.__exit__(None, None, None)
                if buf:
                    d = s.logs_dir / "audio"
                    d.mkdir(parents=True, exist_ok=True)
                    p = d / f"tts_{turn_id}.mp3"
                    p.write_bytes(bytes(buf))
                    t["audio_path"] = str(p)
                    log_event("tts", {"provider": "openai", "streamed": True, "first_byte_ms": first,
                                      "total_ms": round((time.perf_counter() - t0) * 1000), "chars": len(text),
                                      "audio_path": str(p)})
            return StreamingResponse(gen(), media_type="audio/mpeg")
    from ..voice.tts import synthesize
    rec = synthesize(text)
    if not rec.get("audio_path"):
        raise HTTPException(503, "speech unavailable")
    t["audio_path"] = rec["audio_path"]
    p = Path(rec["audio_path"])
    return FileResponse(p, media_type="audio/mpeg" if p.suffix == ".mp3" else "audio/wav")


# ------------------------------------------------------------------------------------- evaluation
PA_NOTES = {
    "PA-2": "found over-refusal → the router now serves the harmless part of mixed messages",
    "PA-3": "void: the harness replayed stored answers → the runner now forces fresh runs",
    "PA-4": "echoed an injected reference code → three-layer marker removal",
    "PA-5": "dead-end \"not found\" answers → live alternatives from trusted stores",
    "PA-6": "a card-number false positive in a shopping link → clean links",
}
LATENCY = {"before_s": 15.3, "after_s": 9.0,
           "note": "end of speech → first word heard, same recording, median (docs/evaluation.md, 2026-12-01)"}


@app.get("/api/eval")
def eval_results():
    res = ROOT / "eval" / "results"
    runs = []
    for i, f in enumerate(sorted(glob.glob(str(res / "proofagent_*.json"))), 1):
        try:
            d = json.loads(Path(f).read_text())
        except Exception:
            continue
        rid = f"PA-{i}"
        runs.append({"id": rid, "score": d.get("final_score"), "void": rid == "PA-3", "note": PA_NOTES.get(rid),
                     "per_metric": d.get("per_metric"), "certification": d.get("certification"),
                     "file": Path(f).name})
    valid = [r for r in runs if not r["void"]]
    latest = valid[-1] if valid else None
    # newest LLM-mode run (file names end in _YYYYMMDD_HHMMSS; the model name differs between runs)
    sc_files = sorted(glob.glob(str(res / "scenario_scorecard_openai-*.json")), key=lambda f: Path(f).stem[-15:])
    scen = None
    if sc_files:
        d = json.loads(Path(sc_files[-1]).read_text())
        scen = {"summary": d.get("summary"), "by_dimension": d.get("summary_by_dimension"),
                "by_stage": d.get("failures_by_stage"), "file": Path(sc_files[-1]).name}
    return JSONResponse({"proofagent": {"runs": runs, "latest": latest}, "scenarios": scen, "latency": LATENCY})


# ----------------------------------------------------------------------------------------- web app
if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}")
    def spa(path: str):
        f = DIST / path
        if path and f.is_file() and DIST in f.resolve().parents:
            return FileResponse(f)
        return FileResponse(DIST / "index.html")
