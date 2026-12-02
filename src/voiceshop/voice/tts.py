"""Text-to-speech. TTS_PROVIDER=openai | macos (offline `say`) | none. Falls back to macOS `say` on error."""
from __future__ import annotations

import platform
import subprocess
import uuid
from pathlib import Path

from ..config import get_settings
from ..logging_utils import Timer, log_event

VOICE_STYLE = "Speak like a friendly, concise shopping assistant. Natural pace, warm tone."


def _audio_dir() -> Path:
    d = get_settings().logs_dir / "audio"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _openai(text: str, out: Path) -> Path:
    from openai import OpenAI
    s = get_settings()
    kwargs = {"model": s.tts_model, "voice": s.tts_voice, "input": text, "response_format": "mp3",
              "speed": max(0.25, min(4.0, s.tts_speed))}
    if "gpt-4o" in s.tts_model:
        kwargs["instructions"] = VOICE_STYLE
    r = OpenAI().audio.speech.create(**kwargs)
    out = out.with_suffix(".mp3")
    out.write_bytes(r.content)
    return out


def _macos(text: str, out: Path) -> Path:
    out = out.with_suffix(".wav")
    rate = str(int(175 * get_settings().tts_speed))  # `say` default is ~175 words per minute
    subprocess.run(["say", "-v", "Samantha", "-r", rate, "-o", str(out), "--data-format=LEI16@22050", text],
                   check=True, capture_output=True, timeout=60)
    return out


def synthesize(text: str) -> dict:
    s = get_settings()
    provider = s.tts_provider
    if provider == "none" or not text.strip():
        return {"audio_path": None, "provider": "none"}
    out = _audio_dir() / f"tts_{uuid.uuid4().hex[:10]}"
    error = None
    with Timer() as t:
        try:
            path = _openai(text, out) if provider == "openai" else _macos(text, out)
        except Exception as e:
            error = f"{type(e).__name__}: {e}"
            if platform.system() == "Darwin":
                provider, path = "macos", _macos(text, out)
            else:
                return {"audio_path": None, "provider": "none", "error": error}
    rec = {"audio_path": str(path), "provider": provider, "latency_ms": t.ms, "chars": len(text),
           "words": len(text.split()), "est_seconds": round(len(text.split()) / (2.6 * s.tts_speed), 1), "fallback_reason": error}
    log_event("tts", rec)
    return rec
