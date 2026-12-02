"""Speech-to-text. ASR_PROVIDER=openai (gpt-4o-mini-transcribe by default, ~2x faster than whisper-1; whisper-1 adds segment timestamps) | local (faster-whisper, offline).
Falls back to local faster-whisper if the API call fails."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from ..config import get_settings
from ..logging_utils import Timer, log_event


@lru_cache(maxsize=1)
def _local_model(name: str):
    from faster_whisper import WhisperModel
    return WhisperModel(name, device="cpu", compute_type="int8")


def _openai(path: Path, model: str) -> dict:
    from openai import OpenAI
    client = OpenAI()
    with path.open("rb") as f:
        if model.startswith("whisper"):
            r = client.audio.transcriptions.create(model=model, file=f, response_format="verbose_json",
                                                   timestamp_granularities=["segment"], language="en")
            segs = [{"start": round(s.start, 2), "end": round(s.end, 2), "text": s.text.strip()}
                    for s in (r.segments or [])]
            return {"text": r.text.strip(), "segments": segs, "language": r.language, "duration": r.duration}
        r = client.audio.transcriptions.create(model=model, file=f, response_format="json")
        return {"text": r.text.strip(), "segments": [], "language": "en", "duration": None}


def _local(path: Path, model: str) -> dict:
    segments, info = _local_model(model).transcribe(str(path), vad_filter=True, beam_size=5)
    segs = [{"start": round(s.start, 2), "end": round(s.end, 2), "text": s.text.strip()} for s in segments]
    return {"text": " ".join(s["text"] for s in segs).strip(), "segments": segs, "language": info.language,
            "language_probability": round(info.language_probability, 3), "duration": round(info.duration, 2)}


def transcribe(path: str | Path) -> dict:
    s = get_settings()
    path = Path(path)
    provider, model = s.asr_provider, s.asr_model if s.asr_provider == "openai" else s.local_whisper_model
    error = None
    with Timer() as t:
        try:
            out = _openai(path, model) if provider == "openai" else _local(path, model)
        except Exception as e:
            error = f"{type(e).__name__}: {e}"
            provider, model = "local", s.local_whisper_model
            out = _local(path, model)
    out.update(provider=provider, model=model, latency_ms=t.ms, fallback_reason=error)
    log_event("asr", {"file": path.name, **out})
    return out
