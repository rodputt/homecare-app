"""Áudio do WhatsApp -> texto, para a Dona Claudia entender recados de voz.

Provedor escolhido pela chave que existir (ou por TRANSCRIBE_PROVIDER):
- openai: POST /v1/audio/transcriptions, modelo gpt-transcribe (US$ 0,0045 por minuto em 12/2026);
- elevenlabs: POST /v1/speech-to-text, modelo scribe_v2.
O áudio não é guardado: só o texto segue para o bot (e para a nota, se a pessoa pediu para registrar).
TRANSCRIBE_DRY_RUN=1 devolve um texto fixo (testes e demonstração sem chave).
"""
from __future__ import annotations

import logging
import os
import time

import requests

log = logging.getLogger(__name__)
MAX_BYTES = 16 * 1024 * 1024  # ~15 min de nota de voz em opus


class TranscribeError(RuntimeError):
    pass


def provider() -> str | None:
    from .play_review import active
    if active():
        return None
    chosen = os.environ.get("TRANSCRIBE_PROVIDER", "").strip().lower()
    if chosen == "off":
        return None
    if os.environ.get("TRANSCRIBE_DRY_RUN") == "1":
        return "dry"
    if chosen in ("openai", "elevenlabs"):
        return chosen
    if os.environ.get("OPENAI_API_KEY"):
        return "openai"
    if os.environ.get("ELEVENLABS_API_KEY"):
        return "elevenlabs"
    return None


def configured() -> bool:
    return provider() is not None


def transcribe(data: bytes, mime: str = "audio/ogg", language: str = "pt") -> str:
    """Texto do áudio. Levanta TranscribeError se não houver provedor ou se a chamada falhar."""
    prov = provider()
    if prov is None:
        raise TranscribeError("transcrição não configurada")
    if not data or len(data) > MAX_BYTES:
        raise TranscribeError("áudio vazio ou grande demais")
    if prov == "dry":
        return os.environ.get("TRANSCRIBE_DRY_TEXT", "Cheguei na casa da dona Maria.")
    started = time.monotonic()
    ext = {"audio/ogg": "ogg", "audio/mpeg": "mp3", "audio/mp4": "m4a", "audio/aac": "aac",
           "audio/amr": "amr", "audio/wav": "wav"}.get((mime or "").split(";")[0].strip(), "ogg")
    files = {"file": (f"audio.{ext}", data, mime or "audio/ogg")}
    try:
        if prov == "openai":
            r = requests.post(
                os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/") + "/audio/transcriptions",
                headers={"Authorization": "Bearer " + os.environ["OPENAI_API_KEY"]},
                data={"model": os.environ.get("OPENAI_TRANSCRIBE_MODEL", "gpt-transcribe"), "language": language,
                      "response_format": "json"},
                files=files, timeout=(5, 90))
        else:
            r = requests.post(
                "https://api.elevenlabs.io/v1/speech-to-text",
                headers={"xi-api-key": os.environ["ELEVENLABS_API_KEY"]},
                data={"model_id": os.environ.get("ELEVENLABS_STT_MODEL", "scribe_v2"), "language_code": language,
                      "tag_audio_events": "false"},
                files=files, timeout=(5, 90))
    except requests.RequestException as exc:
        raise TranscribeError(f"falha de rede na transcrição: {type(exc).__name__}") from exc
    if r.status_code != 200:
        raise TranscribeError(f"transcrição HTTP {r.status_code}")
    try:
        text = str(r.json().get("text") or "").strip()
    except ValueError as exc:
        raise TranscribeError("resposta inválida da transcrição") from exc
    log.info("[AI Cost] op=transcribe provider=%s bytes=%d latency=%.1fs", prov, len(data), time.monotonic() - started)
    if not text:
        raise TranscribeError("não deu para entender o áudio")
    return text[:4000]
